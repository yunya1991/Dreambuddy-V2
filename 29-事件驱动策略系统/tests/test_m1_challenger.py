"""m1_challenger 单元测试：logreg_l1 固定挑战者只做 valid 对照、不落盘。"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from event_driven.m1_challenger import CHALLENGER_NAME, evaluate_logreg_challenger  # noqa: E402
from event_driven.m1_model import build_feature_rows  # noqa: E402

START = datetime(2025, 1, 1, tzinfo=timezone.utc)
CLASSES = ("crypto_l1l2", "us_index", "energy", "fx", "precious_metal")


def _samples(n_events: int) -> list[dict]:
    rows: list[dict] = []
    for index in range(n_events):
        moment = START + timedelta(days=index)
        signal = 1.0 if index % 3 == 0 else -0.5
        for offset, asset_class in enumerate(CLASSES):
            forward = 0.01 if signal > 0 else -0.008
            if offset == 0 and index % 7 == 0:
                forward = -forward
            rows.append(
                {
                    "event_id": f"EV-{index:04d}",
                    "asset_class": asset_class,
                    "matrix_score": signal,
                    "stat": {"score": signal / 2, "usable": True, "zscore": signal},
                    "llm": None,
                    "forward_return": forward,
                    "close_cost": 0.001,
                    "ts": moment.isoformat(),
                    "event_type": "monetary_policy" if index % 2 else "macro_data",
                    "sub_type": "easing" if index % 2 else "cpi_up",
                }
            )
    return rows


def test_challenger_refuses_small_sample():
    result = evaluate_logreg_challenger(_samples(10))
    assert result["model"] == CHALLENGER_NAME
    assert result["trained"] is False
    assert "insufficient_samples" in result["reason"]


def test_challenger_trains_and_reports_valid_and_test():
    result = evaluate_logreg_challenger(_samples(120), horizon="24h")
    assert result["trained"] is True
    assert result["n_train"] and result["n_valid"] and result["n_test"]
    assert 0.2 <= result["threshold"] <= 0.8
    for block in ("metrics_valid", "metrics_test"):
        metrics = result[block]
        assert metrics["n"] > 0
        for key in ("brier", "brier_base", "hit_rate", "auc"):
            assert key in metrics
    # 挑战者只返回指标，不得携带任何落盘路径
    assert not any(key.endswith(("_path", "_dir")) for key in result)


def test_event_feature_mapping_uses_importance_and_defaults_surprise():
    rows = _samples(3)
    rows[0]["importance"] = 80
    rows[0]["is_important"] = True
    rows[0]["surprise"] = 0.4
    features = build_feature_rows(rows)
    assert features[0]["event_importance"] == 0.8
    assert features[0]["event_is_important"] == 1.0
    assert features[0]["event_surprise"] == 0.4
    # 缺字段按中性 0 占位，不得凭空造值
    assert features[1]["event_importance"] == 0.0
    assert features[1]["event_is_important"] == 0.0
    assert features[1]["event_surprise"] == 0.0
