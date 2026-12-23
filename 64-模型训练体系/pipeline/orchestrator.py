"""L3 编排：决定「该不该重训」，不决定「跑什么」（SPEC §8）。

四类触发（任一命中即可跑）：
- ``sample_delta``：新增有标签样本 ≥ ``min_sample_delta``（29 域现用 100）
- ``time``：距上次训练 ≥ ``max_days_since_train``（沿用 29 的 35 天）；从未训练也算
- ``drift``：输入分布 PSI 超阈值，且验证单已人工确认（未确认只提示，不重训，见 §15.6）
- ``manual``：CLI 显式触发，不参与冷却

冷却：同一 ``spec_hash`` 距上次运行 < ``cooldown_hours`` 时跳过；换 spec 视为新实验，不受冷却。
阈值唯一版本源是 ``registry/criteria.lock.json``（禁止运行时动态调）。
本模块是纯函数：不读时钟以外的外部状态、不写盘、不调用训练。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
DEFAULT_CRITERIA_PATH = BASE / "registry" / "criteria.lock.json"

TZ = timezone(timedelta(hours=8))
TRIGGERS = ("manual", "sample_delta", "time", "drift")

FALLBACK_CRITERIA = {
    "version": 1,
    "min_sample_delta": 100,
    "max_days_since_train": 35,
    "psi_threshold": 0.25,
    "cooldown_hours": 24,
}


def load_criteria(path: Path | str) -> dict:
    """读取 criteria.lock 的 ``orchestrator`` 段（版本取文件级 version，保证同源）。"""
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(f"criteria.lock 不存在: {target}")
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("criteria.lock 顶层必须是对象")
    section = data.get("orchestrator")
    criteria = dict(section) if isinstance(section, dict) else dict(data)
    criteria["version"] = data.get("version", criteria.get("version", 1))
    _validate_criteria(criteria)
    return criteria


def _validate_criteria(criteria: dict) -> None:
    if not isinstance(criteria, dict):
        raise ValueError("criteria 必须是对象")
    for field in ("min_sample_delta", "max_days_since_train", "psi_threshold", "cooldown_hours"):
        if field not in criteria:
            raise ValueError(f"criteria 缺字段: {field}")
        if not isinstance(criteria[field], (int, float)) or isinstance(criteria[field], bool):
            raise ValueError(f"criteria.{field} 必须是数值")
    if criteria["min_sample_delta"] < 1:
        raise ValueError("min_sample_delta 必须 ≥1（禁止零样本触发）")
    if criteria["max_days_since_train"] < 1:
        raise ValueError("max_days_since_train 必须 ≥1")
    if not 0 < criteria["psi_threshold"] < 1:
        raise ValueError("psi_threshold 必须在 (0,1)")
    if criteria["cooldown_hours"] < 0:
        raise ValueError("cooldown_hours 不能为负")


def _parse_ts(value: str, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 必须是非空 ISO 时间字符串")
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError as error:
        raise ValueError(f"{field} 不是合法 ISO 时间: {value!r}") from error
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=TZ)
    return parsed.astimezone(timezone.utc)


def should_run(state: dict, criteria: dict | None = None) -> dict:
    """返回决策：``should_run`` / ``triggers`` / ``reasons`` / ``cooldown`` / 审计数值。"""
    if not isinstance(state, dict):
        raise ValueError("state 必须是对象")
    spec_hash = state.get("spec_hash")
    if not isinstance(spec_hash, str) or not spec_hash.strip():
        raise ValueError("state.spec_hash 必填")

    criteria = criteria if criteria is not None else load_criteria(DEFAULT_CRITERIA_PATH)
    _validate_criteria(criteria)

    now = _parse_ts(state["now"], "now") if state.get("now") else datetime.now(timezone.utc)
    manual = bool(state.get("manual"))

    triggers: list[str] = []
    reasons: list[str] = []

    last_run_raw = state.get("last_run_at")
    last_run = _parse_ts(last_run_raw, "last_run_at") if last_run_raw else None

    hours_since: float | None = None
    days_since: float | None = None
    if last_run is None:
        triggers.append("time")
        reasons.append("从未训练过，首次重训")
    else:
        seconds = (now - last_run).total_seconds()
        if seconds < 0:
            raise ValueError("last_run_at 晚于 now，状态时间异常")
        hours_since = seconds / 3600
        days_since = round(hours_since / 24, 6)
        if days_since >= criteria["max_days_since_train"]:
            triggers.append("time")
            reasons.append(
                f"距上次训练 {days_since:.1f} 天 ≥ {criteria['max_days_since_train']} 天"
            )

    sample_delta: int | None = None
    labeled = state.get("labeled_samples")
    last_labeled = state.get("last_trained_samples")
    if labeled is not None and last_labeled is not None:
        sample_delta = int(labeled) - int(last_labeled)
        if sample_delta < 0:
            raise ValueError("labeled_samples 小于 last_trained_samples，样本口径异常")
        if sample_delta >= criteria["min_sample_delta"]:
            triggers.append("sample_delta")
            reasons.append(f"新增有标签样本 {sample_delta} ≥ {criteria['min_sample_delta']}")
    elif last_run is not None:
        reasons.append("缺上次训练样本数，样本增量不可判（不据此触发）")

    psi = state.get("psi")
    if psi is not None:
        if not isinstance(psi, (int, float)) or isinstance(psi, bool) or psi < 0:
            raise ValueError("psi 必须是非负数值")
        if psi > criteria["psi_threshold"]:
            if state.get("drift_confirmed"):
                triggers.append("drift")
                reasons.append(f"输入分布 PSI={psi:.3f} 超阈值且验证单已确认")
            else:
                reasons.append(
                    f"输入分布 PSI={psi:.3f} 超阈值 {criteria['psi_threshold']}，"
                    "但未开验证单/未人工确认，不直接重训（SPEC §15.6）"
                )

    if manual:
        triggers = ["manual"]
        reasons.append("人工显式触发（不受冷却限制）")

    last_spec_hash = state.get("last_run_spec_hash")
    spec_hash_same = last_run is not None and last_spec_hash in (None, spec_hash)
    cooldown_active = (
        not manual
        and spec_hash_same
        and hours_since is not None
        and hours_since < criteria["cooldown_hours"]
    )

    skipped_by_cooldown = False
    should = bool(triggers)
    if cooldown_active and should:
        should = False
        skipped_by_cooldown = True
        reasons.append(
            f"同 spec 距上次运行 {hours_since:.1f}h < 冷却 {criteria['cooldown_hours']}h，跳过"
        )
    elif not should:
        reasons.append("无任何触发条件命中（样本增量/时间/漂移均未达阈值，且非人工）")

    return {
        "spec_hash": spec_hash,
        "should_run": should,
        "triggers": triggers,
        "reasons": reasons,
        "sample_delta": sample_delta,
        "days_since_train": days_since,
        "cooldown": {
            "active": cooldown_active,
            "hours_since_last_run": round(hours_since, 6) if hours_since is not None else None,
            "spec_hash_same": spec_hash_same,
            "cooldown_hours": criteria["cooldown_hours"],
        },
        "skipped_by_cooldown": skipped_by_cooldown,
        "criteria_version": criteria.get("version", 1),
    }
