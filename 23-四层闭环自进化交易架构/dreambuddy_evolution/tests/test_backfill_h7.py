"""H7 回填脚本测试：键映射 / 派生计算 / EOD 对齐 / 幂等写入 / dry-run。

对应 SPEC-20261208-H7数据回填方案。RED→GREEN：先断言模块与契约存在。
只读边界：测试用临时 sqlite，不碰生产库；网络获取在测试中被 mock。
"""

from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # 23-四层闭环自进化交易架构/
sys.path.insert(0, str(ROOT / "scripts"))


# ---------- 公共：临时 mm_metrics 库 ----------


def _make_empty_db(tmp_path: Path) -> Path:
    db = tmp_path / "t.db"
    con = sqlite3.connect(str(db))
    con.execute(
        "CREATE TABLE mm_metrics (source TEXT, sub_category TEXT, metric_name TEXT, "
        "metric_value REAL, timestamp INTEGER, PRIMARY KEY (source, sub_category, metric_name, timestamp))"
    )
    con.commit()
    con.close()
    return db


def _count(db: Path) -> int:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    n = con.execute("SELECT COUNT(*) FROM mm_metrics").fetchone()[0]
    con.close()
    return n


def _rows(db: Path, sub: str, metric: str) -> list[tuple]:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    out = con.execute(
        "SELECT source, metric_name, metric_value, timestamp FROM mm_metrics "
        "WHERE sub_category=? AND metric_name=? ORDER BY timestamp",
        (sub, metric),
    ).fetchall()
    con.close()
    return out


# ---------- C6 cycle_signals（Coin Metrics 派生） ----------


def _day_seq(n: int, start: str = "2023-01-01") -> list[str]:
    from datetime import datetime, timedelta

    d0 = datetime.strptime(start, "%Y-%m-%d")
    return [(d0 + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(n)]


def test_cycle_import_and_transform_keys():
    import backfill_cycle_signals as BCS  # noqa: E402

    # 给 400 天数据，让 puell 的 365 日因果 warmup 满足
    days = _day_seq(400)
    mvrv = [(d, "2.5") for d in days]
    rev = [(d, "1.0e7") for d in days]
    rows = BCS.transform_cycle(mvrv, rev)
    keys = {(r[1], r[2]) for r in rows}
    # 必须产出 catalog 冻结的 3 个键（reserve-risk 无免费源，降级不产出）
    assert ("cycle_signals", "bottom_mvrv_value") in keys
    assert ("cycle_signals", "bottom_nupl_value") in keys
    assert ("cycle_signals", "bottom_puell-multiple_value") in keys
    assert ("cycle_signals", "bottom_reserve-risk_value") not in keys
    # source 复用现有 panewslab，避免 source 治理歧义
    assert all(r[0] == "panewslab" for r in rows)


def test_cycle_nupl_equals_mvrv_minus_one():
    import backfill_cycle_signals as BCS  # noqa: E402

    mvrv = [("2024-06-01", "3.0")]
    rows = BCS.transform_cycle(mvrv, [])
    mv = [r for r in rows if r[2] == "bottom_mvrv_value"][0]
    nu = [r for r in rows if r[2] == "bottom_nupl_value"][0]
    assert abs(mv[3] - 3.0) < 1e-9  # value 在索引 3
    assert abs(nu[3] - 2.0) < 1e-9  # NUPL = MVRV - 1


def test_cycle_eod_alignment():
    import backfill_cycle_signals as BCS  # noqa: E402

    rows = BCS.transform_cycle([("2024-03-15", "1.5")], [])
    ts = rows[0][4]
    # 2024-03-15 UTC 日末 = 当日 23:59:59 的 unix 秒
    expected = int(datetime(2024, 3, 15, 23, 59, 59, tzinfo=timezone.utc).timestamp())
    assert ts == expected


def test_cycle_puell_skips_warmup_before_365d():
    import backfill_cycle_signals as BCS  # noqa: E402

    # 只给 10 天 revenue：365 日因果 SMA 不可算 → puell 不产出
    rev = [(f"2024-01-{i+1:02d}", str(1.0e7 + i * 1e5)) for i in range(10)]
    rows = BCS.transform_cycle([(d, "2.0") for d, _ in rev], rev)
    puell = [r for r in rows if r[2] == "bottom_puell-multiple_value"]
    assert len(puell) == 0


# ---------- C1 funding（Binance fundingRate） ----------


def test_funding_transform_keys_and_percent():
    import backfill_funding_history as BFH  # noqa: E402

    # Binance 原始记录：fundingTime(毫秒), fundingRate(小数)
    recs = [
        {"fundingTime": 1700000000000, "fundingRate": "0.0001"},
        {"fundingTime": 1700000000000 + 8 * 3600 * 1000, "fundingRate": "0.0002"},
    ]
    rows = BFH.transform_funding(recs)
    assert rows, "应产出至少一行"
    r0 = rows[0]
    assert r0[0] == "okx_derivatives"  # source 复用现有
    assert r0[1] == "okx_derivatives"  # sub_category 对齐 catalog
    assert r0[2] == "funding_rate_pct"  # metric 对齐 catalog
    assert abs(r0[3] - 0.01) < 1e-9  # 0.0001 → 0.01%


def test_funding_same_day_dedup_keeps_last(tmp_path):
    import backfill_common as BC  # noqa: E402
    import backfill_funding_history as BFH  # noqa: E402

    t0 = int(datetime(2024, 6, 1, 0, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
    recs = [
        {"fundingTime": t0, "fundingRate": "0.0001"},
        {"fundingTime": t0 + 8 * 3600 * 1000, "fundingRate": "0.0002"},
        {"fundingTime": t0 + 16 * 3600 * 1000, "fundingRate": "0.0003"},
    ]
    rows = BFH.transform_funding(recs)
    db = _make_empty_db(tmp_path)
    BC.write_rows(db, rows)
    got = _rows(db, "okx_derivatives", "funding_rate_pct")
    assert len(got) == 1, "同日多条 funding 应 EOD 对齐后 REPLACE 保留最后一条"
    assert abs(got[0][2] - 0.03) < 1e-9


# ---------- C7 overview_market（CoinGecko dominance） ----------


def test_overview_transform_keys():
    import backfill_overview_market as BOM  # noqa: E402

    # CoinGecko global/market_cap_chart 返回：market_cap_percentage=[[ts,{btc:..}]]
    # + market_cap_change_percentage_24h=[[ts,val]]
    mc_pct = [[1700000000000, {"btc": 52.3, "eth": 17.0}]]
    chg = [[1700000000000, 1.25]]
    rows = BOM.transform_overview(mc_pct, chg)
    keys = {(r[1], r[2]) for r in rows}
    assert ("overview_market", "btc_dominance_pct") in keys
    assert ("overview_market", "global_change24_pct") in keys
    assert all(r[0] == "panewslab" for r in rows)


# ---------- 公共写入：幂等 + dry-run ----------


def test_write_rows_idempotent(tmp_path):
    import backfill_common as BC  # noqa: E402

    rows = [("src", "sub", "m", 1.0, 1000), ("src", "sub", "m", 2.0, 2000)]
    db = _make_empty_db(tmp_path)
    n1, _ = BC.write_rows(db, rows)
    n2, rep = BC.write_rows(db, rows)  # 重跑
    assert _count(db) == 2
    assert n1 == 2 and n2 == 0, "第二次应 0 新增"
    assert rep == 2, "第二次应 2 条 REPLACE"


def test_write_rows_dry_run(tmp_path):
    import backfill_common as BC  # noqa: E402

    db = _make_empty_db(tmp_path)
    BC.write_rows(db, [("s", "sub", "m", 1.0, 1000)], dry_run=True)
    assert _count(db) == 0, "dry-run 不应写库"


def test_write_rows_skips_none(tmp_path):
    import backfill_common as BC  # noqa: E402

    db = _make_empty_db(tmp_path)
    BC.write_rows(db, [("s", "sub", "m", None, 1000), ("s", "sub", "m", 1.0, 2000)])
    assert _count(db) == 1
