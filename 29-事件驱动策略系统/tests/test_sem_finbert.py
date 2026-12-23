"""sem_finbert 单测：暴露映射与评估口径（不加载模型，注入语气表）。"""

from __future__ import annotations

from event_driven.sem_finbert import direction_from_tone, evaluate


def test_direction_from_tone_exposure_and_macro_prior():
    # 风险资产直连、避险反转、fx 弃权
    assert direction_from_tone("Positive", 0.9, "crypto_l1l2", "other")[0] == 1
    assert direction_from_tone("Negative", 0.8, "us_index", "other")[0] == -1
    assert direction_from_tone("Positive", 0.8, "precious_metal", "other")[0] == -1
    assert direction_from_tone("Negative", 0.8, "precious_metal", "other")[0] == 1
    assert direction_from_tone("Positive", 0.9, "fx", "cpi") == (0, 0.0)
    # 中性弃权
    assert direction_from_tone("Neutral", 0.99, "crypto_l1l2", "cpi") == (0, 0.0)
    # 宏观先验反转：CPI 语气正 → 风险资产利空
    assert (
        direction_from_tone("Positive", 0.9, "crypto_l1l2", "cpi", variant="macro_invert")[0] == -1
    )
    assert direction_from_tone("Positive", 0.9, "crypto_l1l2", "cpi", variant="direct")[0] == 1
    # 宏观反转对避险资产 = 回到直连
    assert (
        direction_from_tone("Positive", 0.9, "precious_metal", "cpi", variant="macro_invert")[0]
        == 1
    )


def _returns(index: int) -> float:
    """四循环：大正 / 大负 / 小正 / 小负｜小的两个进死区，只留大的两个参与方向评估。"""
    return (0.05, -0.05, 0.001, -0.001)[index % 4]


def _tone(index: int) -> str:
    return ("Positive", "Negative", "Neutral", "Neutral")[index % 4]


def _rows():
    rows = []
    for index in range(40):
        event_id = f"e{index}"
        title = f"标题{index}"
        for bucket, ret in (("crypto_l1l2", _returns(index)),):
            rows.append(
                {
                    "event_id": event_id,
                    "ts": f"2024-01-{index // 2 + 1:02d}T00:00:00+00:00",
                    "title": title,
                    "event_type": "other",
                    "asset_class": bucket,
                    "forward_return_24h": ret,
                }
            )
    return rows


def test_evaluate_reports_accuracy_coverage_and_baseline():
    rows = _rows()
    # 语气与真实方向一致（大正→Positive、大负→Negative），小的走中性弃权
    titles = {f"标题{i}": (_tone(i), 0.9 if _tone(i) != "Neutral" else 0.1) for i in range(40)}
    result = evaluate(rows, variant="direct", titles=titles, close_cost=0.001)
    assert result["trained"] is True
    summary = result["summary"]
    assert summary["mean_coverage"] > 0.5
    assert summary["mean_accuracy"] >= 0.99  # 死区外方向全对
    # 全部标 Neutral → 全部弃权，覆盖率为 0
    neutral = {f"标题{i}": ("Neutral", 0.99) for i in range(40)}
    empty = evaluate(rows, variant="direct", titles=neutral, close_cost=0.001)
    assert empty.get("trained") is False or empty["summary"]["mean_coverage"] == 0.0
