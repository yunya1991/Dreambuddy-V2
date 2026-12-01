"""exp_29_pm_gain 的 P1 验收工具测试：桶内 z-score 与 IC 诊断。"""

from __future__ import annotations

import importlib.util
import statistics
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "experiments" / "exp_29_pm_gain.py"


def _load_module():
    base = _SCRIPT.parents[1]
    for path in (_SCRIPT.parent, base):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
    spec = importlib.util.spec_from_file_location("exp_29_pm_gain", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _rows(bucket: str, values: list[float], returns: list[float]) -> list[dict]:
    return [
        {
            "event_id": f"{bucket}-{index}",
            "asset_class": bucket,
            "evidence_features": {"pm_implied_move": value},
            "forward_return_24h": ret,
        }
        for index, (value, ret) in enumerate(zip(values, returns, strict=False))
    ]


def test_normalize_by_bucket_zero_mean_unit_std():
    mod = _load_module()
    rows = _rows("crypto_l1l2", [0.01, 0.02, 0.03, 0.04], [0.1, 0.2, 0.3, 0.4]) + _rows(
        "fx", [100.0, 200.0, 300.0], [0.01, 0.02, 0.03]
    )

    changed = mod._normalize_by_bucket(rows)

    assert changed == 7
    for bucket in ("crypto_l1l2", "fx"):
        values = [
            row["evidence_features"]["pm_implied_move"]
            for row in rows
            if row["asset_class"] == bucket
        ]
        assert abs(statistics.fmean(values)) < 1e-9
        assert abs(statistics.pstdev(values) - 1.0) < 1e-9


def test_ic_eval_detects_monotone_relation():
    mod = _load_module()
    rows = _rows("crypto_l1l2", [float(i) for i in range(60)], [0.001 * i for i in range(60)])

    result = mod._ic_eval(rows)

    assert result["forward_return_24h"]["pm_implied_move"] == 1.0


def test_ic_eval_skips_small_samples():
    mod = _load_module()
    rows = _rows("fx", [1.0, 2.0, 3.0], [0.1, 0.2, 0.3])

    assert mod._ic_eval(rows) == {}


def test_amplitude_eval_flags_monotone_amplitude():
    """H1：PM 动量与 |24h 前向收益| 同向时，留出段 IC 应接近 1。"""
    mod = _load_module()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = [
        {
            "event_id": f"e{index}",
            "ts": (start + timedelta(hours=index)).isoformat(),
            "asset_class": "crypto_l1l2",
            "evidence_features": {"pm_mom_1h": float(index)},
            "forward_return_24h": 0.0001 * index,
        }
        for index in range(200)
    ]

    result = mod._amplitude_eval(rows, [1.0])

    assert result["w1"]["pm_mom_1h"] == 1.0
