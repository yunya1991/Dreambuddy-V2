"""registry：模型登记与 champion/challenger 别名解析。

口径（SPEC §15.3）：
- **晋升只认别名**，不使用 stage 字段做晋升依据（MLflow 2.9 起已弃用 Staging/Production）；
- ``promotion_state`` 仅审计留痕，与别名冲突时**以别名为准**并产生告警；
- 别名指向不存在模型必须报错，禁止静默降级。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

REGISTRY_VERSION = 1
ALIASES = ("champion", "challenger")
ALIAS_AUDIT_STATE = {"champion": "live", "challenger": "candidate"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def empty_registry() -> dict:
    return {
        "version": REGISTRY_VERSION,
        "aliases": dict.fromkeys(ALIASES),
        "alias_history": {alias: [] for alias in ALIASES},
        "models": {},
    }


def load_registry(path: Path | str) -> dict:
    target = Path(path)
    if not target.is_file():
        return empty_registry()
    payload = json.loads(target.read_text(encoding="utf-8"))
    registry = empty_registry()
    registry["version"] = payload.get("version", REGISTRY_VERSION)
    for key in ("aliases", "alias_history", "models"):
        registry[key].update(payload.get(key) or {})
    return registry


def save_registry(path: Path | str, registry: dict) -> None:
    """原子写：先写临时文件再替换，避免半截 JSON 破坏台账。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, target)


def register_model(
    registry: dict,
    model_id: str,
    *,
    manifest_path: str,
    domain: str,
    tier: int,
    promotion_state: str = "candidate",
) -> None:
    if not model_id:
        raise ValueError("model_id 不能为空")
    if not (isinstance(domain, str) and len(domain) == 2 and domain.isdigit()):
        raise ValueError(f"domain 必须是两位域号，当前 {domain!r}")
    if tier not in (1, 2, 3):
        raise ValueError(f"tier 只能是 1/2/3，当前 {tier!r}")
    registry["models"][model_id] = {
        "manifest_path": manifest_path,
        "domain": domain,
        "tier": tier,
        "promotion_state": promotion_state,
        "registered_at": _now(),
    }


def switch_alias(registry: dict, alias: str, model_id: str) -> None:
    if alias not in ALIASES:
        raise ValueError(f"未知别名: {alias}（只支持 {ALIASES}）")
    if model_id not in registry["models"]:
        raise ValueError(f"模型未登记，禁止别名指向: {model_id}")

    current = registry["aliases"].get(alias)
    if current and current.get("model_id") != model_id:
        registry["alias_history"].setdefault(alias, []).append(current["model_id"])

    registry["aliases"][alias] = {"model_id": model_id, "switched_at": _now()}
    registry["models"][model_id]["promotion_state"] = ALIAS_AUDIT_STATE[alias]


def resolve(registry: dict, alias: str) -> dict:
    if alias not in ALIASES:
        raise ValueError(f"未知别名: {alias}（只支持 {ALIASES}）")
    entry = registry["aliases"].get(alias)
    if not entry:
        raise ValueError(f"别名 {alias} 尚未设置，禁止静默回退到默认模型")

    model_id = entry["model_id"]
    model = registry["models"].get(model_id)
    if model is None:
        raise ValueError(f"别名 {alias} 指向未登记模型 {model_id}，registry 已损坏，需人工修复")
    return {
        "alias": alias,
        "model_id": model_id,
        "manifest_path": model["manifest_path"],
        "domain": model["domain"],
        "tier": model["tier"],
        "promotion_state": model["promotion_state"],
        "switched_at": entry.get("switched_at"),
    }


def rollback(registry: dict, alias: str) -> dict:
    """回退到上一次别名指向的模型；无历史时拒绝。"""
    if alias not in ALIASES:
        raise ValueError(f"未知别名: {alias}（只支持 {ALIASES}）")
    history = registry["alias_history"].get(alias) or []
    if not history:
        raise ValueError(f"别名 {alias} 没有回退历史")

    previous = history.pop()
    if previous not in registry["models"]:
        raise ValueError(f"回退目标未登记: {previous}")
    registry["aliases"][alias] = {"model_id": previous, "switched_at": _now()}
    registry["models"][previous]["promotion_state"] = ALIAS_AUDIT_STATE[alias]
    return resolve(registry, alias)


def validate_registry(registry: dict) -> list[str]:
    """返回告警列表；不抛异常，供巡检/前端展示。"""
    warnings: list[str] = []
    for alias in ALIASES:
        entry = registry["aliases"].get(alias)
        if not entry:
            continue
        model_id = entry.get("model_id")
        model = registry["models"].get(model_id)
        if model is None:
            warnings.append(f"别名 {alias} 指向未登记模型 {model_id}")
            continue
        expected = ALIAS_AUDIT_STATE[alias]
        if model.get("promotion_state") != expected:
            warnings.append(
                f"模型 {model_id} 审计状态 {model.get('promotion_state')} "
                f"与别名 {alias} 期望 {expected} 不一致，以别名为准"
            )
    return warnings
