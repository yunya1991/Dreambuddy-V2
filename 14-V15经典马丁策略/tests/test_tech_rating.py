"""技术指标评级（tech_rating）单测：K线→0-100 分，异常降级为 None。"""

import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (os.path.join(BASE, "core"), os.path.join(BASE, "lib"), BASE):
    if p not in sys.path:
        # noqa 理由：14-V15 子目录非合法包名（中文编号），测试只能以路径方式导入 lib/tech_rating
        sys.path.insert(0, p)  # noqa: guard-sys-path

import tech_rating  # noqa: E402


def _mk(bars, rising=True):
    out = []
    price = 100.0
    for i in range(bars):
        price = price * (1.004 if rising else 0.996)
        out.append(
            {"o": price, "c": price, "h": price * 1.002, "l": price * 0.998, "vol": 1000 + i}
        )
    return out


def test_uptrend_scores_above_neutral():
    r = tech_rating.rate(_mk(60, rising=True))
    assert r is not None
    assert r["score"] > 50


def test_downtrend_scores_below_neutral():
    r = tech_rating.rate(_mk(60, rising=False))
    assert r is not None
    assert r["score"] < 50


def test_insufficient_bars_returns_none():
    assert tech_rating.rate(_mk(10)) is None
    assert tech_rating.rate([]) is None


def test_accepts_fetch_candles_vol_field():
    """fetch_candles 用 vol 字段；归一化后应能正常评分。"""
    bars = _mk(60)
    for b in bars:
        b["vol"] = b.pop("vol")
    r = tech_rating.rate(bars)
    assert r is not None and 0 <= r["score"] <= 100
