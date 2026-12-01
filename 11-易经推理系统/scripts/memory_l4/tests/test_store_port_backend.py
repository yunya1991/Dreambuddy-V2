"""FV_STORE_BACKEND 读后端切换测试 — 默认 sqlite 行为不变，postgres 走 PG 读。

覆盖：
- store_available：sqlite 要求文件存在；postgres 不要求
- _pg_query：SQL/参数生成（%s 占位、LIMIT 参数化、order_by 白名单校验）
- 4 个读取助手：postgres 分支返回契约与 sqlite 一致；异常 FAIL-OPEN
- 默认 sqlite：绝不调用 PG
"""

import importlib  # noqa: I001
import sys
from pathlib import Path

import pytest

_L4_DIR = Path(__file__).resolve().parent.parent
if str(_L4_DIR) not in sys.path:
    sys.path.insert(0, str(_L4_DIR))

from force_vector import _store_port as sp  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_module():
    """套件内其他用例可能污染 sys.modules，每个用例前从源码重载一次。"""
    global sp
    sp = importlib.reload(sp)
    yield


# ---------------------------------------------------------------------------
# 假 psycopg2（记录 SQL/参数，返回预置行）
# ---------------------------------------------------------------------------


class _FakeCursor:
    def __init__(self, sink):
        self._sink = sink
        self.description = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params):
        self._sink["sql"] = sql
        self._sink["params"] = params
        self.description = [(c,) for c in self._sink["columns"]]

    def fetchall(self):
        return self._sink["rows"]


class _FakeConn:
    def __init__(self, sink):
        self._sink = sink

    def cursor(self):
        return _FakeCursor(self._sink)

    def close(self):
        self._sink["closed"] = True


class _FakePsycopg2:
    def __init__(self, sink):
        self._sink = sink
        self.connect_params = None

    def connect(self, **kwargs):
        self.connect_params = kwargs
        return _FakeConn(self._sink)


def _install_fake_pg(monkeypatch, *, rows, columns):
    sink = {"rows": rows, "columns": columns, "sql": "", "params": [], "closed": False}
    fake = _FakePsycopg2(sink)
    monkeypatch.setitem(sys.modules, "psycopg2", fake)
    return sink, fake


# ---------------------------------------------------------------------------
# store_available / store_backend
# ---------------------------------------------------------------------------


class TestStoreAvailable:
    def test_default_sqlite_requires_existing_file(self, monkeypatch, tmp_path):
        monkeypatch.delenv("FV_STORE_BACKEND", raising=False)
        assert sp.store_backend() == "sqlite"
        assert sp.store_available(str(tmp_path / "missing.db")) is False
        existing = tmp_path / "data_center.db"
        existing.write_text("")
        assert sp.store_available(str(existing)) is True

    def test_postgres_does_not_require_local_file(self, monkeypatch, tmp_path):
        monkeypatch.setenv("FV_STORE_BACKEND", "postgres")
        assert sp.store_backend() == "postgres"
        assert sp.store_available(str(tmp_path / "missing.db")) is True


# ---------------------------------------------------------------------------
# _pg_query：SQL 生成与安全校验
# ---------------------------------------------------------------------------


class TestPgQuery:
    def test_sql_and_params(self, monkeypatch):
        sink, fake = _install_fake_pg(
            monkeypatch, rows=[("m", "t", "r")], columns=["metrics", "timeseries", "raw"]
        )
        monkeypatch.setenv("DATA_CENTER_PG_HOST", "10.0.0.1")
        monkeypatch.setenv("DATA_CENTER_PG_PASSWORD", "secret")
        out = sp._pg_query(
            filters={"source": "coingecko", "sub_category": "bitcoin"},
            columns="metrics, timeseries, raw",
            order_by="id DESC",
            limit=1,
        )
        assert out == [{"metrics": "m", "timeseries": "t", "raw": "r"}]
        assert sink["sql"] == (
            "SELECT metrics, timeseries, raw FROM records"
            " WHERE source = %s AND sub_category = %s ORDER BY id DESC LIMIT %s"
        )
        assert sink["params"] == ["coingecko", "bitcoin", 1]
        assert sink["closed"] is True
        assert fake.connect_params["host"] == "10.0.0.1"
        assert fake.connect_params["password"] == "secret"

    def test_invalid_order_by_rejected(self):
        with pytest.raises(ValueError):
            sp._pg_query(order_by="id DESC; DROP TABLE records")

    def test_invalid_column_rejected(self):
        with pytest.raises(ValueError):
            sp._pg_query(columns="metrics, (SELECT 1)")


# ---------------------------------------------------------------------------
# 读取助手：postgres 分支
# ---------------------------------------------------------------------------


class TestFetchersPostgres:
    def test_fetch_latest_record(self, monkeypatch, tmp_path):
        monkeypatch.setenv("FV_STORE_BACKEND", "postgres")
        _install_fake_pg(
            monkeypatch, rows=[("{}", "[]", "{}")], columns=["metrics", "raw", "timeseries"]
        )
        row = sp.fetch_latest_record(
            str(tmp_path / "missing.db"),
            "bdsm_uniswap",
            "bdsm",
            None,
            switch="CRYPTO",
            columns="metrics, raw",
        )
        assert row == {"metrics": "{}", "raw": "[]"}

    def test_fetch_latest_record_empty(self, monkeypatch, tmp_path):
        monkeypatch.setenv("FV_STORE_BACKEND", "postgres")
        _install_fake_pg(monkeypatch, rows=[], columns=["metrics"])
        assert (
            sp.fetch_latest_record(
                str(tmp_path / "missing.db"), "x", None, None, switch="CRYPTO", columns="metrics"
            )
            is None
        )

    def test_fetch_latest_record_fail_open(self, monkeypatch, tmp_path):
        monkeypatch.setenv("FV_STORE_BACKEND", "postgres")

        def _boom(**_kwargs):
            raise RuntimeError("pg down")

        monkeypatch.setattr(sp, "_pg_query", _boom)
        assert (
            sp.fetch_latest_record(
                str(tmp_path / "missing.db"), "x", None, None, switch="CRYPTO", columns="metrics"
            )
            is None
        )

    def test_fetch_all_records(self, monkeypatch, tmp_path):
        monkeypatch.setenv("FV_STORE_BACKEND", "postgres")
        _install_fake_pg(monkeypatch, rows=[("a",), ("b",)], columns=["metrics"])
        rows = sp.fetch_all_records(
            str(tmp_path / "missing.db"),
            "fred",
            "macro",
            "DGS10",
            switch="METAL",
            columns="metrics",
        )
        assert rows == [{"metrics": "a"}, {"metrics": "b"}]

    def test_fetch_chart_timeseries_json(self, monkeypatch, tmp_path):
        monkeypatch.setenv("FV_STORE_BACKEND", "postgres")
        _install_fake_pg(monkeypatch, rows=[("[1,2]",)], columns=["timeseries"])
        out = sp.fetch_chart_timeseries_json(
            "bitcoin", str(tmp_path / "missing.db"), switch="VALUATION"
        )
        assert out == "[1,2]"

    def test_fetch_newsflash_rows(self, monkeypatch, tmp_path):
        monkeypatch.setenv("FV_STORE_BACKEND", "postgres")
        _install_fake_pg(monkeypatch, rows=[("m", "e", "r")], columns=["metrics", "events", "raw"])
        rows = sp.fetch_newsflash_rows(str(tmp_path / "missing.db"), switch="TIMELINE")
        assert rows == [("m", "e", "r")]


# ---------------------------------------------------------------------------
# 默认 sqlite：不走 PG
# ---------------------------------------------------------------------------


class TestDefaultSqliteNeverUsesPg:
    def test_fetch_latest_record_sqlite(self, monkeypatch, tmp_path):
        monkeypatch.delenv("FV_STORE_BACKEND", raising=False)

        def _boom(**_kwargs):
            raise AssertionError("postgres branch must not be used")

        monkeypatch.setattr(sp, "_pg_query", _boom)
        db = tmp_path / "data_center.db"
        import sqlite3

        conn = sqlite3.connect(str(db))
        conn.execute(
            "CREATE TABLE records (id INTEGER PRIMARY KEY, source TEXT, category TEXT, "
            "sub_category TEXT, metrics TEXT, timeseries TEXT, raw TEXT)"
        )
        conn.execute(
            "INSERT INTO records (source, category, sub_category, metrics) VALUES (?,?,?,?)",
            ("coingecko", "coin", "bitcoin", '{"market_cap_usd": 1}'),
        )
        conn.commit()
        conn.close()
        row = sp.fetch_latest_record(
            str(db), "coingecko", "coin", "bitcoin", switch="CRYPTO", columns="metrics"
        )
        assert row == {"metrics": '{"market_cap_usd": 1}'}
