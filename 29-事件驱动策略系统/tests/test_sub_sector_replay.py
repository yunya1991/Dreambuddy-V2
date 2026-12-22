"""sub_sector_replay 对照回放测试。"""

from __future__ import annotations

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
if str(BASE) not in sys.path:
    # 29 域根目录含中文，非合法包名；与同目录既有测试一致（B-003 可审计豁免）
    sys.path.insert(0, str(BASE))  # noqa: guard-sys-path

from event_driven.sub_sector_replay import (  # noqa: E402
    MIN_HIT_GAIN,
    evaluate_samples,
    sub_sector_score,
)


def test_trade_policy_escalation_us_stock_negative():
    score, weight = sub_sector_score("trade_policy", "escalation", "us_stock")
    assert score is not None
    assert score < 0
    assert weight == 28  # 美股个股 7 个子板块成员合计（7+6+2+4+5+3+1）


def test_trade_policy_escalation_us_etf_negative():
    score, weight = sub_sector_score("trade_policy", "escalation", "us_etf")
    assert score is not None
    assert score < 0
    assert weight > 0


def test_crypto_bucket_has_no_sub_sector():
    score, weight = sub_sector_score("news_shock", None, "crypto_l1l2")
    assert score is None
    assert weight == 0


def test_rate_decision_keeps_us_bank_neutral():
    score, _ = sub_sector_score("rate_decision", "hike", "us_stock")
    assert score is not None


def _sample(bucket_score: float, forward: float, event_type="trade_policy", sub_type="escalation"):
    return {
        "asset_class": "us_stock",
        "event_type": event_type,
        "sub_type": sub_type,
        "matrix_score": bucket_score,
        "forward_return": forward,
    }


def test_split_subset_prefers_correct_side():
    rows = []
    # 桶级看多(+0.8)但细分看空(-weight)：实际下跌 → 细分对
    for _ in range(20):
        rows.append(_sample(0.8, -0.02))
    # 桶级看空(-0.8)且细分看空：实际下跌 → 两者都对
    for _ in range(20):
        rows.append(_sample(-0.8, -0.02))
    out = evaluate_samples(rows, min_n=10, threshold=0.0)
    assert out["split"]["n"] == 20
    assert out["split"]["a_bucket"]["hit_rate"] == 0.0
    assert out["split"]["s_sub_sector"]["hit_rate"] == 1.0
    assert out["sub_sector_replay_allowed"] is True


def test_insufficient_split_samples_not_allowed():
    rows = [_sample(0.8, 0.02) for _ in range(5)]
    out = evaluate_samples(rows, min_n=30)
    assert out["sub_sector_replay_allowed"] is False
    assert any("insufficient_split_samples" in r for r in out["reasons"])


def test_no_gain_blocks_admission():
    rows = []
    # 分歧但实际上涨 → 桶级对、细分错
    for _ in range(40):
        rows.append(_sample(0.8, 0.02))
    out = evaluate_samples(rows, min_n=10, threshold=0.0)
    assert out["split"]["hit_gain"] < MIN_HIT_GAIN
    assert out["sub_sector_replay_allowed"] is False


def test_uncovered_samples_counted():
    rows = [
        {
            "asset_class": "crypto_l1l2",
            "event_type": "news_shock",
            "matrix_score": -0.5,
            "forward_return": 0.01,
        },
        _sample(-0.8, -0.01),
    ]
    out = evaluate_samples(rows)
    assert out["uncovered"] == 1
    assert out["covered"] == 1
