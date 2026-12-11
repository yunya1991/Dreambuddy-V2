"""C3 力量视图门控测试：只有 C3 计算 force / 价格关系，价格上下文与 live 隔离。"""

from __future__ import annotations

import sqlite3

from dreambuddy_evolution.feature_layer import projection as P

DAY = 86400
DAY0 = 1700000000 - (1700000000 % DAY)


def _seed(tmp_path):
    db = tmp_path / "panel.db"
    con = sqlite3.connect(str(db))
    con.execute(
        "CREATE TABLE mm_metrics (source TEXT, sub_category TEXT, metric_name TEXT,"
        " metric_value REAL, timestamp INTEGER)"
    )
    rows = []
    n = 300
    for i in range(n):
        ts = DAY0 + i * DAY + 3600
        # C3 hashrate（方向因子）
        rows.append(("test", "btc_basics", "hashrate", float(100 + i), ts))
        # C1 funding（其他维度，应被门控关闭力量）
        rows.append(("test", "okx_derivatives", "funding_rate_pct", float((i % 7) * 0.01), ts))
        # BTC/USDT 价格上下文
        close = 100.0 * (1.0 + 0.002 * i)
        rows.append(("test", "BTC/USDT", "close_1d", close, DAY0 + i * DAY))
        rows.append(("test", "BTC/USDT", "open_1d", close - 0.5, DAY0 + i * DAY))
        rows.append(("test", "BTC/USDT", "high_1d", close + 1.0, DAY0 + i * DAY))
        rows.append(("test", "BTC/USDT", "low_1d", close - 1.0, DAY0 + i * DAY))
    con.executemany("INSERT INTO mm_metrics VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return db


def _factors(payload):
    return [f for d in payload["dimensions"] for f in d["factors"]]


def test_only_c3_has_force(tmp_path):
    db = _seed(tmp_path)
    payload = P.build_eight_dim_payload(
        db,
        as_of=DAY0 + 300 * DAY - 1,
        min_visual_samples=10,
        force_dimensions=("C3",),
        research=False,
    )

    hash_rate = next(f for f in _factors(payload) if f["factor_name"] == "hashrate")
    funding = next(f for f in _factors(payload) if f["factor_name"] == "funding_rate")

    assert hash_rate["force"] is not None
    assert hash_rate["force"]["latest"] is not None
    assert hash_rate["price_relation"] is not None
    assert set(hash_rate["price_relation"]) == {
        "label",
        "lag_days",
        "corr",
        "stability",
        "sample_n",
        "as_of",
        "lag_curve",
        "note",
        "required_samples",
    }
    assert isinstance(hash_rate["price_relation"]["lag_curve"], list)
    # 因子从图尾部带：hash_rate 有足够历史应产出 p10/p90
    assert "raw_percentiles" in hash_rate
    # 非 C3 维度：力量与价格关系都必须为 null，语义仍保留
    assert funding["force"] is None
    assert funding["price_relation"] is None
    assert funding["semantics"] is not None


def test_price_context_and_scope(tmp_path):
    db = _seed(tmp_path)
    payload = P.build_eight_dim_payload(
        db, as_of=DAY0 + 300 * DAY - 1, min_visual_samples=10, force_dimensions=("C3",)
    )

    ctx = payload["price_context"]
    assert ctx is not None
    assert ctx["leader"] == "BTC/USDT"
    assert ctx["has_ohlc"] is True
    assert ctx["latest"]["close"] is not None
    assert ctx["series"]
    assert payload["force_scope"]["dimensions"] == ["C3"]
    assert payload["force_scope"]["research"] is False


def test_live_has_no_future_returns(tmp_path):
    db = _seed(tmp_path)
    payload = P.build_eight_dim_payload(
        db, as_of=DAY0 + 300 * DAY - 1, min_visual_samples=10, force_dimensions=("C3",)
    )
    assert all(f["research"] is None for f in _factors(payload))


def test_no_force_dimensions_skips_price_context(tmp_path):
    db = _seed(tmp_path)
    payload = P.build_eight_dim_payload(
        db, as_of=DAY0 + 300 * DAY - 1, min_visual_samples=10, force_dimensions=()
    )
    assert payload["price_context"] is None
    assert payload["force_scope"]["dimensions"] == []
    assert all(f["force"] is None for f in _factors(payload))


def test_c1_force_when_enabled(tmp_path):
    """逐维度落地：C1 加入白名单后力量与价格关系可用，未开放的 C2 仍为 null。"""
    db = _seed(tmp_path)
    payload = P.build_eight_dim_payload(
        db,
        as_of=DAY0 + 300 * DAY - 1,
        min_visual_samples=10,
        force_dimensions=("C3", "C1"),
    )

    funding = next(f for f in _factors(payload) if f["factor_name"] == "funding_rate")
    assert funding["force"] is not None
    assert funding["price_relation"] is not None

    c2 = next(d for d in payload["dimensions"] if d["dimension"] == "C2")
    assert all(f["force"] is None for f in c2["factors"])
    assert payload["force_scope"]["dimensions"] == ["C1", "C3"]


def test_c3_payload_isolation(tmp_path):
    db = _seed(tmp_path)
    payload = P.build_eight_dim_payload(
        db, as_of=DAY0 + 300 * DAY - 1, min_visual_samples=10, force_dimensions=("C3",)
    )
    assert P.assert_payload_isolation(payload) == []
