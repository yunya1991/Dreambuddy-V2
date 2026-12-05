"""G-12 半衰期标定脚本单元测试（scripts/calibrate_half_life.py）。

口径（SPEC P2）：
    * 读 `event_gate_closes.jsonl`（veto_strength / elapsed_h / would_be_pnl）；
    * 网格搜索半衰期，取 Brier 最小；样本不足直接报错，不伪造；
    * 输出 json（可复跑）。

本文件为 RED 阶段：脚本不存在时失败。
"""

from __future__ import annotations  # noqa: I001

import importlib.util
import json
from pathlib import Path

import pytest


def _mod():
    path = Path(__file__).resolve().parents[1] / "scripts" / "calibrate_half_life.py"
    spec = importlib.util.spec_from_file_location("calibrate_half_life", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _rows_for_true_half_life(half_life_h: float = 24.0, per_bucket: int = 10):
    """按 true half-life 生成可复现样本：每桶前 round(p·n) 条为正例。"""
    rows = []
    for elapsed in (0.0, 6.0, 12.0, 24.0, 48.0, 72.0):
        p = 0.5 ** (elapsed / half_life_h)
        positives = round(p * per_bucket)
        for index in range(per_bucket):
            rows.append(
                {
                    "veto_strength": 1.0,
                    "elapsed_h": elapsed,
                    "would_be_pnl": 0.01 if index < positives else -0.01,
                }
            )
    return rows


def test_calibration_recovers_true_half_life():
    mod = _mod()
    result = mod.calibrate(_rows_for_true_half_life(24.0), grid=(6.0, 12.0, 24.0, 48.0, 120.0))
    assert result["best_half_life_h"] == 24.0
    assert result["n"] == 60
    assert result["best_brier"] <= min(g["brier"] for g in result["grid"])


def test_insufficient_samples_raises():
    mod = _mod()
    with pytest.raises(ValueError) as excinfo:
        mod.calibrate(_rows_for_true_half_life(24.0)[:5], min_n=30)
    assert "insufficient_samples" in str(excinfo.value)


def test_invalid_rows_skipped():
    mod = _mod()
    rows = _rows_for_true_half_life(24.0) + [
        {"veto_strength": None, "elapsed_h": 1.0, "would_be_pnl": 0.01},
        {"veto_strength": 0.5, "elapsed_h": 1.0, "would_be_pnl": None},
    ]
    result = mod.calibrate(rows)
    assert result["n"] == 60


def test_cli_writes_json(tmp_path):
    mod = _mod()
    closes = tmp_path / "closes.jsonl"
    with closes.open("w", encoding="utf-8") as handle:
        for row in _rows_for_true_half_life(24.0):
            handle.write(json.dumps(row) + "\n")
    out = tmp_path / "calib.json"
    code = mod.main(["--closes", str(closes), "--out", str(out)])
    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["best_half_life_h"] == 24.0
    assert payload["n"] == 60
    # 无 shadow 标记 → 推断为 live，可用于准入
    assert payload["source"] == "live"
    assert payload["admission_eligible"] is True


def test_shadow_source_is_reference_only():
    """影子平仓反事实样本可标定，但不能替换先验/准入。"""
    mod = _mod()
    rows = _rows_for_true_half_life(24.0)
    for row in rows:
        row["shadow"] = True
    result = mod.calibrate(rows)
    assert result["source"] == "shadow"
    assert result["admission_eligible"] is False


def test_cli_source_override_shadow(tmp_path):
    mod = _mod()
    closes = tmp_path / "closes.jsonl"
    with closes.open("w", encoding="utf-8") as handle:
        for row in _rows_for_true_half_life(24.0):
            handle.write(json.dumps(row) + "\n")
    out = tmp_path / "calib.json"
    code = mod.main(["--closes", str(closes), "--out", str(out), "--source", "shadow"])
    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["source"] == "shadow"
    assert payload["admission_eligible"] is False
