"""P0 · event_boost 数据源桥接：PG 优先 / sqlite 回退 TDD（RED → GREEN）

背景：生产 polling_trader 读 sqlite `18-数据获取中心/data_center.db`（空壳，仅 1 条 bgeometrics、
0 条 odaily_newsflash），但 18 的 datacenter-scheduler 实际写入 Docker PG `data_center.records`
（odaily_newsflash 5120 条、新鲜）。桥接错位导致 event_boost 恒为 0 → event_arbitrage 子池永不触发。

修复：_polling_get_coin_event_positive_strength 增加「PG 优先、失败/空回退 sqlite、最终 FAIL-OPEN 0.0」
通路。PG 行形状与 sqlite 完全一致（metrics/events/raw/timestamp 均为 text），下游解析零改动。
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
# 注意：不把 scripts/memory_l4 插进 sys.path——该目录下嵌套了一个 scripts/ 子包，
# 会遮蔽 11 顶层的 scripts 包，导致 `from scripts.memory_l4...` 解析失败。
# 用完整包路径导入，让 scripts 命中 11-易经推理系统/scripts。
for _p in (
    ROOT,
    os.path.abspath(os.path.join(ROOT, os.pardir, "18-数据获取中心")),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from scripts.memory_l4 import polling_trader as pt_mod  # noqa: E402
from scripts.memory_l4.polling_trader import (  # noqa: E402
    _polling_get_coin_event_positive_strength,
)


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _pg_row(ts_ms: int, sentiment: float = 0.95, important: bool = True, coin: str = "CRCL"):
    """构造与 PG records 表同形的行：(metrics TEXT, events TEXT, raw TEXT, timestamp TEXT)。"""
    metrics = json.dumps(
        {
            "od_event_type": "token_milestone",
            "od_policy_sentiment_0_1": sentiment,
            "od_is_important": "true" if important else "false",
            "od_decay_hl_hrs": 24,
            "od_tickers_hit_csl": coin,
        }
    )
    events = json.dumps(
        [
            {
                "event_type": "token_milestone",
                "importance": 2 if important else 1,
                "published_ms": ts_ms,
            }
        ]
    )
    raw = json.dumps({"tickers_hit": [coin]})
    return (metrics, events, raw, _iso(ts_ms))


class _FakeCursor:
    def __init__(self, rows):
        self._rows = rows
        self.last_sql = None

    def execute(self, sql, params=None):
        self.last_sql = sql

    def fetchall(self):
        return list(self._rows)


class _FakeConn:
    def __init__(self, rows):
        self._rows = rows
        self.closed = False

    def cursor(self):
        return _FakeCursor(self._rows)

    def close(self):
        self.closed = True


def _fake_connect_factory(rows):
    """返回一个 connect(dsn) → _FakeConn 的工厂，记录调用次数。"""
    state = {"calls": []}

    def _connect(dsn, **kwargs):
        state["calls"].append(dsn)
        return _FakeConn(rows)

    _connect.state = state
    return _connect


# =========================================================================
# 1. 集成：PG 优先（无 override 时，PG 有行则用 PG，不依赖 sqlite）
# =========================================================================
class TestEventBoostPGPriority:
    @pytest.fixture(autouse=True)
    def _clear_override(self):
        had = hasattr(pt_mod, "_P1_C14_TEST_DB_OVERRIDE")
        orig = getattr(pt_mod, "_P1_C14_TEST_DB_OVERRIDE", None)
        if had:
            delattr(pt_mod, "_P1_C14_TEST_DB_OVERRIDE")
        yield
        if had:
            pt_mod._P1_C14_TEST_DB_OVERRIDE = orig
        elif hasattr(pt_mod, "_P1_C14_TEST_DB_OVERRIDE"):
            delattr(pt_mod, "_P1_C14_TEST_DB_OVERRIDE")

    def test_pg_rows_used_when_sqlite_absent(self, monkeypatch):
        """PG 返回 3 条有效近一周事件 → strength>0，records_in_db=3（PG），即使 sqlite 不存在。"""
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        rows = [
            _pg_row(now_ms - 3 * 3_600_000, 0.95, True),  # 3h 前有效
            _pg_row(now_ms - 5 * 24 * 3_600_000, 0.92, False),  # 5d 有效
            _pg_row(now_ms - 200 * 3_600_000, 0.95, True),  # 200h 超龄→被G3-A丢弃
        ]
        fake_connect = _fake_connect_factory(rows)
        monkeypatch.setattr(pt_mod, "_event_boost_pg_dsn", lambda: "postgresql://u:p@h/db")
        # 用真实 fetch 但注入 fake connect（本地无 psycopg2）：先捕获真实引用再 monkeypatch，
        # 避免 wrapper 内通过 pt_mod 属性查找命中自身导致无限递归。
        real_fetch = pt_mod._event_boost_pg_fetch

        def _fetch_with_fake(dsn, connect=None):
            return real_fetch(dsn, connect=fake_connect)

        monkeypatch.setattr(pt_mod, "_event_boost_pg_fetch", _fetch_with_fake)

        strength, dbg = _polling_get_coin_event_positive_strength("CRCL")
        assert dbg.get("records_in_db") == 3, f"应读 PG 3 条，dbg={dbg}"
        assert dbg.get("hit", 0) >= 2, f"3h+5d 两条应命中，dbg={dbg}"
        assert strength > 0.0, f"PG 有效事件应 strength>0，得 {strength}"
        assert fake_connect.state["calls"], "PG connect 应被调用"

    def test_pg_empty_falls_back_to_sqlite(self, monkeypatch, tmp_path):
        """PG 返回空 → 回退 sqlite；override 走 sqlite 路径。"""
        # 用 override 模拟 sqlite 有数据，同时 PG 为空
        db = tmp_path / "odaily.db"
        import sqlite3

        conn = sqlite3.connect(str(db))
        conn.execute(
            "CREATE TABLE records (id INTEGER PRIMARY KEY, source TEXT, timestamp TEXT, "
            "metrics TEXT, events TEXT, raw TEXT)"
        )
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        r = _pg_row(now_ms - 3 * 3_600_000, 0.95, True)
        conn.execute(
            "INSERT INTO records(source,timestamp,metrics,events,raw) VALUES (?,?,?,?,?)",
            ("odaily_newsflash", r[3], r[0], r[1], r[2]),
        )
        conn.commit()
        conn.close()
        pt_mod._P1_C14_TEST_DB_OVERRIDE = str(db)
        monkeypatch.setattr(pt_mod, "_event_boost_pg_dsn", lambda: "postgresql://u:p@h/db")
        monkeypatch.setattr(pt_mod, "_event_boost_pg_fetch", lambda dsn, connect=None: [])
        strength, dbg = _polling_get_coin_event_positive_strength("CRCL")
        assert dbg.get("records_in_db") == 1, f"PG 空应回退 sqlite 1 条，dbg={dbg}"
        assert strength > 0.0

    def test_pg_error_fail_open_to_zero(self, monkeypatch):
        """PG 抛异常 + sqlite 不存在 → FAIL-OPEN 返回 0.0，不崩。"""
        monkeypatch.setattr(pt_mod, "_event_boost_pg_dsn", lambda: "postgresql://u:p@h/db")

        def _boom(dsn, connect=None):
            raise RuntimeError("pg down")

        monkeypatch.setattr(pt_mod, "_event_boost_pg_fetch", _boom)
        strength, dbg = _polling_get_coin_event_positive_strength("CRCL")
        assert strength == 0.0
        assert isinstance(dbg, dict)

    def test_override_skips_pg_entirely(self, monkeypatch, tmp_path):
        """设置 _P1_C14_TEST_DB_OVERRIDE 时，即使 PG DSN 存在也完全跳过 PG（不调用 PG connect）。"""
        db = tmp_path / "odaily.db"
        import sqlite3

        conn = sqlite3.connect(str(db))
        conn.execute(
            "CREATE TABLE records (id INTEGER PRIMARY KEY, source TEXT, timestamp TEXT, "
            "metrics TEXT, events TEXT, raw TEXT)"
        )
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        r = _pg_row(now_ms - 3 * 3_600_000, 0.95, True)
        conn.execute(
            "INSERT INTO records(source,timestamp,metrics,events,raw) VALUES (?,?,?,?,?)",
            ("odaily_newsflash", r[3], r[0], r[1], r[2]),
        )
        conn.commit()
        conn.close()
        pt_mod._P1_C14_TEST_DB_OVERRIDE = str(db)

        pg_called = {"v": False}

        def _dsn():
            pg_called["v"] = True
            return "postgresql://u:p@h/db"

        monkeypatch.setattr(pt_mod, "_event_boost_pg_dsn", _dsn)
        strength, dbg = _polling_get_coin_event_positive_strength("CRCL")
        assert pg_called["v"] is False, "override 存在时不应解析/调用 PG"
        assert dbg.get("records_in_db") == 1


# =========================================================================
# 2. 单元：_event_boost_pg_dsn 解析（env 覆盖 / 密码文件 / 无配置→None）
# =========================================================================
class TestEventBoostPGDsnResolver:
    def test_env_dsn_override_wins(self, monkeypatch):
        monkeypatch.setenv("EVENT_BOOST_PG_DSN", "postgresql://x:y@1.2.3.4/db")
        assert pt_mod._event_boost_pg_dsn() == "postgresql://x:y@1.2.3.4/db"

    def test_no_config_returns_none(self, monkeypatch):
        monkeypatch.delenv("EVENT_BOOST_PG_DSN", raising=False)
        monkeypatch.delenv("DATA_CENTER_PG_PASSWORD", raising=False)
        # 指向不存在的密码文件
        monkeypatch.setattr(pt_mod, "_EVENT_BOOST_PG_ENV_PATHS", ("/nonexistent/x.env",))
        assert pt_mod._event_boost_pg_dsn() is None

    def test_password_file_builds_dsn(self, monkeypatch, tmp_path):
        monkeypatch.delenv("EVENT_BOOST_PG_DSN", raising=False)
        monkeypatch.delenv("DATA_CENTER_PG_PASSWORD", raising=False)
        f = tmp_path / ".dreambuddy-pg.env"
        f.write_text('export DATA_CENTER_PG_PASSWORD="secret123"\n', encoding="utf-8")
        monkeypatch.setattr(pt_mod, "_EVENT_BOOST_PG_ENV_PATHS", (str(f),))
        dsn = pt_mod._event_boost_pg_dsn()
        assert dsn is not None
        assert "secret123" in dsn
        assert "@127.0.0.1:5432/data_center" in dsn


# =========================================================================
# 3. 单元：_event_boost_pg_fetch 取行（注入 fake connect，无需 psycopg2）
# =========================================================================
class TestEventBoostPGFetch:
    def test_fetch_returns_rows_and_closes(self):
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        rows = [_pg_row(now_ms - 3_600_000)]
        fake_connect = _fake_connect_factory(rows)
        got = pt_mod._event_boost_pg_fetch("postgresql://u:p@h/db", connect=fake_connect)
        assert len(got) == 1
        assert got[0][0] == rows[0][0]  # metrics 文本一致
        assert fake_connect.state["calls"] == ["postgresql://u:p@h/db"]

    def test_fetch_sql_targets_odaily_order_by_id(self):
        captured = {}

        class _Cur:
            def execute(self, sql, params=None):
                captured["sql"] = sql

            def fetchall(self):
                return []

        class _Conn:
            def cursor(self):
                return _Cur()

            def close(self):
                pass

        pt_mod._event_boost_pg_fetch("dsn", connect=lambda d, **k: _Conn())
        assert "source='odaily_newsflash'" in captured["sql"]
        assert "ORDER BY id DESC" in captured["sql"]
        assert "LIMIT 400" in captured["sql"]
