"""三层监控：system / data / model（SPEC §15.6）。

口径：
- system 异常 → 降级 ``fallback`` 并告警（保命优先，不等人工）；
- data 异常 → 只开验证单，**不直接重训**；
- model 退化 → 开验证单 + **人工确认后**才允许重训（与 §8 漂移触发对齐）；
- 阈值必须版本化，唯一来源 ``registry/criteria.lock.json`` 的 ``monitor`` 段。

本模块纯函数：输入指标快照 + 阈值，输出分层判定与工单，不读写外部状态、不发通知。
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Sequence

BASE = Path(__file__).resolve().parents[1]
DEFAULT_THRESHOLDS_PATH = BASE / "registry" / "criteria.lock.json"

DEFAULT_THRESHOLDS = {
    "version": 1,
    "system": {"max_load_ms": 2000.0, "max_latency_p95_ms": 500.0, "max_error_rate": 0.01},
    "data": {"max_missing_rate": 0.05, "psi_warn": 0.1, "psi_block": 0.25},
    "model": {
        "max_primary_degradation": 0.1,
        "max_calibration_drift": 0.05,
        "max_regime_degradation": 0.15,
    },
}

LAYER_ORDER = ("system", "data", "model")


def load_thresholds(path: Path | str = DEFAULT_THRESHOLDS_PATH) -> dict:
    """读取 criteria.lock 的 ``monitor`` 段（版本取文件级 version）。"""
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(f"criteria.lock 不存在: {target}")
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("criteria.lock 顶层必须是对象")
    section = data.get("monitor")
    thresholds = dict(section) if isinstance(section, dict) else dict(data)
    thresholds["version"] = data.get("version", thresholds.get("version", 1))
    _validate_thresholds(thresholds)
    return thresholds


def _validate_thresholds(thresholds: dict) -> None:
    if not isinstance(thresholds, dict):
        raise ValueError("thresholds 必须是对象")
    for layer in LAYER_ORDER:
        section = thresholds.get(layer)
        if not isinstance(section, dict):
            raise ValueError(f"thresholds 缺层: {layer}")
        for key, value in section.items():
            if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
                raise ValueError(f"thresholds.{layer}.{key} 必须是非负数值")
    if thresholds["data"]["psi_block"] < thresholds["data"]["psi_warn"]:
        raise ValueError("psi_block 必须 ≥ psi_warn")


def population_stability_index(
    expected: Sequence[float], actual: Sequence[float], epsilon: float = 1e-6
) -> float:
    """PSI = Σ (a% − e%) · ln(a% / e%)；输入为分箱占比或计数，内部归一到占比。"""
    if len(expected) != len(actual):
        raise ValueError("expected 与 actual 分箱数不一致")
    if not expected:
        raise ValueError("分箱不能为空")
    for name, values in (("expected", expected), ("actual", actual)):
        for value in values:
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                raise ValueError(f"{name} 含非数值")
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} 必须是非负有限数")
    total_e = float(sum(expected))
    total_a = float(sum(actual))
    if total_e <= 0 or total_a <= 0:
        raise ValueError("分箱总和必须为正")
    psi = 0.0
    for exp_value, act_value in zip(expected, actual, strict=True):
        exp_share = max(exp_value / total_e, epsilon)
        act_share = max(act_value / total_a, epsilon)
        psi += (act_share - exp_share) * math.log(act_share / exp_share)
    return psi


def _number(metrics: dict, key: str) -> float | None:
    value = metrics.get(key)
    if value is None:
        return None
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError(f"metrics.{key} 必须是数值")
    return float(value)


def _breach(layer: str, metric: str, value, threshold, action: str, human: bool) -> dict:
    return {
        "layer": layer,
        "metric": metric,
        "value": value,
        "threshold": threshold,
        "action": action,
        "requires_human_confirmation": human,
    }


def evaluate(metrics: dict, thresholds: dict | None = None) -> dict:
    """返回 ``ok`` / 分层判定 / 工单 / 动作；未提供的指标视为「该指标无遥测」直接跳过。"""
    if not isinstance(metrics, dict):
        raise ValueError("metrics 必须是对象")
    thresholds = thresholds if thresholds is not None else DEFAULT_THRESHOLDS
    _validate_thresholds(thresholds)

    layers: dict[str, dict] = {
        layer: {"ok": True, "breaches": [], "warnings": []} for layer in LAYER_ORDER
    }
    tickets: list[dict] = []
    actions: list[str] = []

    # --- system：保命优先，直接降级 ---
    sys_cfg = thresholds["system"]
    system_checks = (
        ("load_ms", sys_cfg["max_load_ms"]),
        ("latency_p95_ms", sys_cfg["max_latency_p95_ms"]),
        ("error_rate", sys_cfg["max_error_rate"]),
    )
    for metric, limit in system_checks:
        value = _number(metrics, metric)
        if value is None:
            continue
        if value > limit:
            layers["system"]["ok"] = False
            layers["system"]["breaches"].append(metric)
            tickets.append(_breach("system", metric, value, limit, "fallback", False))
    if layers["system"]["breaches"] and "fallback" not in actions:
        actions.append("fallback")

    # --- data：只开验证单 ---
    data_cfg = thresholds["data"]
    missing = _number(metrics, "missing_rate")
    if missing is not None and missing > data_cfg["max_missing_rate"]:
        layers["data"]["ok"] = False
        layers["data"]["breaches"].append("missing_rate")
        tickets.append(
            _breach(
                "data", "missing_rate", missing, data_cfg["max_missing_rate"], "open_ticket", False
            )
        )
    if metrics.get("schema_changed") is True:
        layers["data"]["ok"] = False
        layers["data"]["breaches"].append("schema_changed")
        tickets.append(_breach("data", "schema_changed", True, False, "open_ticket", False))
    psi = _number(metrics, "feature_psi")
    if psi is not None:
        if psi > data_cfg["psi_block"]:
            layers["data"]["ok"] = False
            layers["data"]["breaches"].append("feature_psi")
            tickets.append(
                _breach("data", "feature_psi", psi, data_cfg["psi_block"], "open_ticket", False)
            )
        elif psi > data_cfg["psi_warn"]:
            layers["data"]["warnings"].append("feature_psi")
    if layers["data"]["breaches"] and "open_ticket" not in actions:
        actions.append("open_ticket")

    # --- model：开验证单 + 人工确认后才重训 ---
    model_cfg = thresholds["model"]
    primary = _number(metrics, "primary_metric")
    baseline = _number(metrics, "baseline_metric")
    if primary is not None and baseline is not None:
        higher_is_better = bool(metrics.get("higher_is_better", False))
        degradation = baseline - primary if higher_is_better else primary - baseline
        if degradation > model_cfg["max_primary_degradation"]:
            layers["model"]["ok"] = False
            layers["model"]["breaches"].append("primary_metric")
            tickets.append(
                _breach(
                    "model",
                    "primary_metric",
                    round(degradation, 6),
                    model_cfg["max_primary_degradation"],
                    "open_ticket",
                    True,
                )
            )
    for metric, limit in (
        ("calibration_drift", model_cfg["max_calibration_drift"]),
        ("regime_degradation", model_cfg["max_regime_degradation"]),
    ):
        value = _number(metrics, metric)
        if value is not None and value > limit:
            layers["model"]["ok"] = False
            layers["model"]["breaches"].append(metric)
            tickets.append(_breach("model", metric, value, limit, "open_ticket", True))
    if layers["model"]["breaches"] and "open_ticket" not in actions:
        actions.append("open_ticket")

    return {
        "ok": not tickets,
        "layers": layers,
        "tickets": tickets,
        "actions": actions,
        "thresholds_version": thresholds.get("version", 1),
    }
