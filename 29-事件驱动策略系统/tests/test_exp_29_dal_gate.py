"""exp_29_dal_feature_gain 的预注册门禁口径测试（2026-12-02 修订）。

覆盖：
* positioning 覆盖率按 crypto_l1l2 适用桶计分母；
* fedwatch 覆盖率按全样本计分母；
* 单列覆盖率分母随特征族切换；
* 分组判定：覆盖率与 4 窗改善同时达标才 passed；
* 特征注入只包含当前变体列。
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import timezone
from pathlib import Path

_SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts" / "experiments" / "exp_29_dal_feature_gain.py"
)
_UTC = timezone.utc


def _load_module():
    base = _SCRIPT.parents[1]
    for path in (_SCRIPT.parent, base):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
    spec = importlib.util.spec_from_file_location("exp_29_dal_feature_gain", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _row(bucket: str, provided: list[str], ts: str = "2026-06-01T00:00:00+00:00") -> dict:
    return {
        "event_id": f"{bucket}-{len(provided)}-{ts}",
        "asset_class": bucket,
        "ts": ts,
        "dal_features": {},
        "_dal_provided": provided,
    }


def test_coverage_denominator_uses_applicable_bucket():
    mod = _load_module()
    rows = [
        _row("crypto_l1l2", ["dal_funding_z"]),
        _row("crypto_l1l2", ["dal_funding_z"]),
        _row("crypto_l1l2", ["dal_long_short_pct"]),
        _row("crypto_l1l2", []),
        _row("us_index", ["dal_fed_cut"]),
        _row("us_index", []),
    ]
    coverage = mod.compute_coverage(rows)

    positioning = coverage["groups"]["positioning"]
    assert positioning["scope"] == "crypto_l1l2"
    assert positioning["denominator_rows"] == 4
    assert positioning["rows_with_feature"] == 3
    assert positioning["coverage_ratio"] == 0.75

    fedwatch = coverage["groups"]["fedwatch"]
    assert fedwatch["scope"] == "all"
    assert fedwatch["denominator_rows"] == 6
    assert fedwatch["coverage_ratio"] == 0.1667

    assert coverage["per_feature"]["dal_funding_z"] == 0.5
    assert coverage["per_feature"]["dal_long_short_pct"] == 0.25
    assert coverage["per_feature"]["dal_fed_cut"] == 0.1667


def _coverage(groups: dict[str, dict]) -> dict:
    return {"groups": groups}


def _group(scope: str, ratio: float) -> dict:
    return {
        "scope": scope,
        "coverage_ratio": ratio,
        "coverage_gate_passed": ratio >= 0.30,
    }


def _summary(better: int, total: int = 4) -> dict:
    return {
        "better_windows": better,
        "total_windows": total,
        "better_windows_passed": better >= 3,
    }


def test_verdict_positioning_passes_with_applicable_coverage():
    mod = _load_module()
    coverage = _coverage(
        {
            "positioning": _group("crypto_l1l2", 0.75),
            "fedwatch": _group("all", 0.05),
            "macro": _group("all", 0.95),
            "all": _group("all", 0.18),
        }
    )
    ablation = {
        "summary": {
            "positioning": _summary(3),
            "fedwatch": _summary(1),
            "macro": _summary(2),
            "all": _summary(1),
        }
    }
    verdict = mod.build_verdict(coverage, ablation)
    assert verdict["groups"]["positioning"]["passed"] is True
    assert verdict["groups"]["fedwatch"]["passed"] is False
    assert verdict["eligible_for_m1_candidate"] is True
    assert "positioning" in verdict["verdict"]


def test_verdict_rejects_when_better_windows_insufficient():
    mod = _load_module()
    coverage = _coverage(
        {
            "positioning": _group("crypto_l1l2", 0.75),
            "fedwatch": _group("all", 0.05),
            "macro": _group("all", 0.95),
            "all": _group("all", 0.18),
        }
    )
    ablation = {
        "summary": {
            "positioning": _summary(2),
            "fedwatch": _summary(1),
            "macro": _summary(2),
            "all": _summary(1),
        }
    }
    verdict = mod.build_verdict(coverage, ablation)
    assert verdict["eligible_for_m1_candidate"] is False
    assert verdict["groups"]["positioning"]["passed"] is False


def test_verdict_rejects_when_positioning_coverage_insufficient():
    mod = _load_module()
    coverage = _coverage(
        {
            "positioning": _group("crypto_l1l2", 0.10),
            "fedwatch": _group("all", 0.05),
            "macro": _group("all", 0.95),
            "all": _group("all", 0.10),
        }
    )
    ablation = {
        "summary": {
            "positioning": _summary(4),
            "fedwatch": _summary(1),
            "macro": _summary(2),
            "all": _summary(1),
        }
    }
    verdict = mod.build_verdict(coverage, ablation)
    assert verdict["eligible_for_m1_candidate"] is False
    assert "覆盖率" in verdict["verdict"]


def test_with_features_injects_only_variant_columns():
    mod = _load_module()
    row = {
        "event_id": "e1",
        "asset_class": "crypto_l1l2",
        "ts": "2026-06-01T00:00:00+00:00",
        "dal_features": {
            "dal_funding_z": 1.2,
            "dal_long_short_pct": 0.8,
            "dal_oi_change_7d": 0.1,
            "dal_liq_imbalance": -0.2,
            "dal_fed_cut": 0.6,
            "dal_fed_hold": 0.3,
            "dal_fed_hike": 0.1,
            "dal_available_n": 7.0,
        },
    }
    positioning = mod._with_features(row, mod.POSITIONING_FEATURES)
    evidence = positioning["evidence_features"]
    assert set(evidence) == set(mod.POSITIONING_FEATURES)
    assert evidence["dal_funding_z"] == 1.2
    assert "dal_fed_cut" not in evidence

    fedwatch = mod._with_features(row, mod.FEDWATCH_FEATURES)
    assert set(fedwatch["evidence_features"]) == set(mod.FEDWATCH_FEATURES)


def test_parse_ts_normalises_to_utc():
    mod = _load_module()
    parsed = mod._parse_ts("2026-06-01T00:00:00+08:00")
    assert parsed is not None
    assert parsed.astimezone(_UTC).hour == 16
