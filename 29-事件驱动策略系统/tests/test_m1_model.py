"""m1_model 单元测试（SPEC-29 §5.7 P2-1/P2-2：M1 LightGBM + 校准 + 准入）。

硬口径：
    * 有标签事件 <500 → 不训练 M1，保持 M0（样本门槛，禁止硬凑）；
    * 按事件时间切分 + embargo ≥5 天，禁止泄漏；
    * M1 相对 M0 Brier 改善 ≥5% 才可 shadow；shadow 30 天后才 live。

本文件为 RED 阶段：模块不存在时全部测试应失败。
"""

from __future__ import annotations  # noqa: I001

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

# 测试进程里 torch/lightgbm 可能各自携带 OpenMP，允许重复加载以免 SIGABRT
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

START = datetime(2025, 1, 1, tzinfo=timezone.utc)
CLASSES = ("crypto_l1l2", "us_index", "energy", "fx", "precious_metal")


def _mod():
    import event_driven.m1_model as m

    return m


def _samples(n_events: int) -> list[dict]:
    rows: list[dict] = []
    for index in range(n_events):
        event_id = f"EV-{index:04d}"
        moment = START + timedelta(days=index)
        signal = 1.0 if index % 3 == 0 else -0.5
        for offset, asset_class in enumerate(CLASSES):
            forward = 0.01 if signal > 0 else -0.008
            if offset == 0 and index % 7 == 0:
                forward = -forward  # 少量噪声
            rows.append(
                {
                    "event_id": event_id,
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


def test_gate_refuses_training_below_500_events(tmp_path):
    result = _mod().train_m1(_samples(400), model_dir=tmp_path)
    assert result["trained"] is False
    assert "insufficient_events" in result["reason"]
    assert result["manifest"]["gate"]["min_events"] == 500
    assert not (tmp_path / "event_model_v1.txt").exists()


def _mag_samples(n_events: int = 520) -> list[dict]:
    """幅度标签样本：|24h 收益| 在 1–10 bp 间均匀铺开（正例率 ≈30%）。"""
    rows = _samples(n_events)
    for index, row in enumerate(rows):
        sign = 1.0 if row["matrix_score"] >= 0 else -1.0
        row["forward_return"] = sign * 0.001 * (1 + index % 10)
    return rows


def test_mag_label_threshold_comes_from_train_split_only():
    """幅度标签：阈值 = 训练集 p70，且只在 train 估计（无泄漏），写 manifest。"""
    result = _mod().train_m1(_mag_samples(), model_dir=None, label_mode="mag")
    derivation = result["manifest"]["label_derivation"]
    assert derivation["mode"] == "mag"
    assert derivation["threshold_source"] == "train_split_p70"
    assert 0.004 < derivation["threshold"] < 0.011
    assert 0.2 <= derivation["train_positive_rate"] <= 0.4


def test_non_direction_labels_never_pass_shadow_gate():
    """幅度/元标记与方向闸门不同源：必须硬性 shadow_allowed=False，禁止被当方向信号。"""
    for mode in ("mag", "meta"):
        result = _mod().train_m1(_mag_samples(), model_dir=None, label_mode=mode)
        gate = result["manifest"]["gate"]
        assert gate["shadow_allowed"] is False
        assert gate["live_allowed"] is False
        assert gate["note"] == "label_semantics_not_direction"


def test_meta_label_is_net_of_close_cost():
    meta = _mod().meta_label_for
    assert meta({"matrix_score": 1.0, "forward_return": 0.01, "close_cost": 0.02}) == 0
    assert meta({"matrix_score": 1.0, "forward_return": 0.01, "close_cost": 0.001}) == 1
    assert meta({"matrix_score": -1.0, "forward_return": -0.01, "close_cost": 0.001}) == 1
    assert meta({"matrix_score": -0.5, "forward_return": 0.01, "close_cost": 0.001}) == 0


def test_feature_rows_are_numeric_and_complete():
    rows = _mod().build_feature_rows(_samples(10))
    assert rows
    names = _mod().FEATURE_NAMES
    for row in rows:
        # 入模特征必须齐备；P1 候选（来源门/即时冲击）也会一并产出，供消融按名取列。
        assert set(names) <= set(row)
        assert all(isinstance(row[name], (int, float)) for name in row)


def test_event_level_split_has_no_leakage():
    samples = _samples(600)
    split = _mod().event_level_split(samples, embargo_days=5)
    assert split["train"] and split["valid"] and split["test"]
    train_ids = {row["event_id"] for row in split["train"]}
    valid_ids = {row["event_id"] for row in split["valid"]}
    test_ids = {row["event_id"] for row in split["test"]}
    assert not (train_ids & valid_ids)
    assert not (valid_ids & test_ids)
    assert not (train_ids & test_ids)
    assert split["train_last_ts"] + timedelta(days=5) <= split["valid_first_ts"]
    assert split["valid_last_ts"] + timedelta(days=5) <= split["test_first_ts"]


def test_validate_samples_rejects_missing_fields():
    bad = _samples(2)
    bad[0].pop("forward_return")
    ok, reason = _mod().validate_samples(bad)
    assert ok is False
    assert "forward_return" in reason


def test_feature_names_include_evidence_columns():
    from event_driven.evidence_features import EVIDENCE_FEATURE_NAMES

    assert set(EVIDENCE_FEATURE_NAMES) <= set(_mod().FEATURE_NAMES)


def test_feature_rows_default_evidence_to_zero():
    from event_driven.evidence_features import EVIDENCE_FEATURE_NAMES

    rows = _mod().build_feature_rows(_samples(5))
    assert rows
    for row in rows:
        for name in EVIDENCE_FEATURE_NAMES:
            assert row[name] == 0.0


def test_feature_rows_read_evidence_values():
    samples = _samples(1)
    samples[0]["evidence_features"] = {"ev_car": 0.02, "ev_usable_n": 3}
    row = _mod().build_feature_rows(samples)[0]
    assert row["ev_car"] == pytest.approx(0.02)
    assert row["ev_usable_n"] == pytest.approx(3.0)


def test_train_m1_end_to_end_and_manifest(tmp_path):
    # LightGBM 原生库与全量套件里其它 OpenMP 运行时可能冲突，放到独立子进程执行
    import subprocess

    samples_path = tmp_path / "samples.jsonl"
    samples_path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in _samples(600)) + "\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "models"
    code = f"""
import json, sys
sys.path.insert(0, {str(Path(__file__).resolve().parents[1])!r})
from event_driven.m1_model import train_m1, predict_proba
rows = [json.loads(line) for line in open({str(samples_path)!r}, encoding="utf-8") if line.strip()]
result = train_m1(rows, model_dir={str(out_dir)!r})
assert result["trained"] is True, result["reason"]
manifest = result["manifest"]
assert manifest["n_events"] == 600
assert manifest["metrics"]["brier_m1_cal"] >= 0
# 变体选择只看 valid；test 仅用于一次性门禁
assert manifest["metrics_valid"]["brier_m1_cal"] >= 0
assert manifest["metrics_valid"]["brier_base"] >= 0
assert manifest["manifest_hash"].startswith("sha256:")
assert manifest["gate"]["live_allowed"] is False
assert manifest["gate"]["hit_rate_min"] == 0.55
scores = predict_proba(result, rows[:60])
assert len(scores) == 60 and all(0.0 <= value <= 1.0 for value in scores)
# 可选样本权重（默认 None 不改变行为；显式开启时记录 key 与零权重数）
rows[0]["event_scope_weight"] = 0.0
result_weighted = train_m1(rows, model_dir=None, sample_weight_key="event_scope_weight")
assert result_weighted["trained"] is True, result_weighted["reason"]
weighting = result_weighted["manifest"]["sample_weighting"]
assert weighting["key"] == "event_scope_weight"
assert weighting["n_zero_weight"] == 1
print("M1_OK")
"""
    completed = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=300
    )
    assert completed.returncode == 0, completed.stderr[-2000:]
    assert "M1_OK" in completed.stdout

    assert (out_dir / "event_model_v1.txt").exists()
    saved = json.loads((out_dir / "model_manifest.json").read_text(encoding="utf-8"))
    assert saved["manifest_hash"].startswith("sha256:")
    assert saved["trained"] is True
