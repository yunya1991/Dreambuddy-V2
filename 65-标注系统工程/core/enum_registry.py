"""65 · 枚举自动扩展：千问自建分类 → 契约枚举的动态扩容。

为什么需要：LLM 会把不属于固定四类的事件判成新类别（如 ``defi_governance``、
``tech_risk``）。若一律降级为 ``unknown``，等于把有效分类丢掉；若直接改契约
``values`` 并 bump 版本，所有存量任务会因跨版本冲突不可写（实测踩过）。

所以采用**扩展注册表**：契约版本不动，额外类别记在独立文件里，校验时合并。
每个新类别带状态机，保证"自动增加"不等于"自动生效"：

    pending_review（模型自动注册，入库可用、不进 gold）
        → active（人工抽检通过）
        → rejected（抽检否决，存量记录保留但不可再新增）

判据：pending 的类别不得进 gold/训练语料——未经人工确认的类别体系一旦固化，
错误会沿数据链一路放大且难追溯。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

#: 扩展表默认位置（与 64 契约同目录，便于一起备份/审计）
DEFAULT_PATH = (
    Path(__file__).resolve().parents[2]
    / "64-模型训练体系"
    / "registry"
    / "event_type_extensions.json"
)

STATUSES = ("pending_review", "active", "rejected")
#: 允许校验通过的（rejected 不再放行新数据，存量记录不回滚）
USABLE_STATUSES = ("pending_review", "active")

#: 命名规范与 llm_labeler._NOVEL_EVENT_TYPE 一致
import re  # noqa: E402 — 放在常量后以突出用途

_NAME = re.compile(r"^[a-z][a-z0-9_]{1,23}$")

#: 预设分类体系（用户 2026-12-25 拍定的六大类 + 常见子类）。
#: 与 llm_labeler.CATEGORY_HINTS 一一对应：这里是「可落库的细类」，那里是「给模型看的语义」。
#: 预注册为 active（人工拍定，不是模型臆造），避免逐条 pending 抽检的排队成本。
CATEGORY_SEED: dict[str, tuple[str, ...]] = {
    "macro_policy": (
        "monetary_policy",
        "fiscal_policy",
        "regulation",
        "central_bank_action",
        "policy_other",
    ),
    "macro_data": ("macro_data", "cpi", "nfp", "gdp", "pmi", "macro_data_other"),
    "geopolitics": (
        "geopolitics_war",
        "geopolitics_sanction",
        "geopolitics_election",
        "trade_war",
        "energy_supply",
    ),
    "tech_innovation": (
        "ai_breakthrough",
        "protocol_upgrade",
        "quantum_risk",
        "security_incident",
        "tech_risk",
    ),
    "industry_news": (
        "exchange_event",
        "fund_flow",
        "partnership",
        "industry_hack",
        "industry_personnel",
    ),
    "single_asset": (
        "token_listing",
        "token_unlock",
        "token_hack",
        "earnings",
        "project_action",
    ),
    "other": ("marketing", "social_noise"),
}


def _empty(schema_id: str) -> dict[str, Any]:
    return {"schema_id": schema_id, "updated_at": None, "items": {}}


def load(path: str | Path | None = None) -> dict[str, Any]:
    """读扩展表；文件不存在返回空表（不报错，首次注册时创建）。"""
    file = Path(path) if path else DEFAULT_PATH
    if not file.is_file():
        return _empty("")
    try:
        payload = json.loads(file.read_text(encoding="utf-8"))
    except ValueError:
        return _empty("")
    if not isinstance(payload, dict):
        return _empty("")
    payload.setdefault("items", {})
    return payload


def _save(payload: dict[str, Any], path: str | Path | None = None) -> None:
    file = Path(path) if path else DEFAULT_PATH
    file.parent.mkdir(parents=True, exist_ok=True)
    payload["updated_at"] = datetime.now().isoformat(timespec="seconds")
    tmp = file.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(file)  # 原子替换，避免半截文件


def usable_values(path: str | Path | None = None) -> set[str]:
    """可用于校验的扩展类别（active + pending_review）。"""
    payload = load(path)
    return {
        name
        for name, item in payload["items"].items()
        if str(item.get("status")) in USABLE_STATUSES
    }


def ensure_types(
    names: list[str],
    *,
    schema_id: str = "",
    source: str = "llm_auto",
    task_id: str | None = None,
    path: str | Path | None = None,
) -> list[str]:
    """把缺失的类别注册为 pending_review，返回**本次新增**的名称列表。

    幂等：已存在的类别只累加 ``n_used``，不改状态；rejected 的类别不再新增使用。
    """
    payload = load(path)
    if schema_id and not payload.get("schema_id"):
        payload["schema_id"] = schema_id
    added: list[str] = []
    for raw in names:
        name = str(raw or "").strip().lower()
        if not _NAME.match(name):
            continue
        item = payload["items"].get(name)
        if item is None:
            payload["items"][name] = {
                "status": "pending_review",
                "source": source,
                "added_at": datetime.now().isoformat(timespec="seconds"),
                "first_task_id": task_id,
                "n_used": 1,
            }
            added.append(name)
            continue
        if str(item.get("status")) == "rejected":
            continue
        item["n_used"] = int(item.get("n_used") or 0) + 1
    _save(payload, path)
    return added


def set_status(name: str, status: str, path: str | Path | None = None) -> dict[str, Any]:
    """人工抽检结论落库：active（通过）/ rejected（否决）。"""
    if status not in STATUSES:
        raise ValueError(f"非法状态: {status}（可选 {STATUSES}）")
    payload = load(path)
    item = payload["items"].get(str(name).strip().lower())
    if item is None:
        raise KeyError(f"扩展表无此类别: {name}")
    item["status"] = status
    item["reviewed_at"] = datetime.now().isoformat(timespec="seconds")
    _save(payload, path)
    return item


def seed(
    path: str | Path | None = None,
    schema_id: str = "news_event_v1",
    items: dict[str, tuple[str, ...]] | None = None,
) -> dict[str, int]:
    """预注册整套分类体系（幂等）。返回 {"added": n, "kept": n, "skipped": n}。

    预置项直接 active（人工拍定），已存在的类别不覆盖状态——避免把人工 reject 过的
    类别又自动放回来（否决必须留得住）。
    """
    payload = load(path)
    if schema_id and not payload.get("schema_id"):
        payload["schema_id"] = schema_id
    table = items or CATEGORY_SEED
    stats = {"added": 0, "kept": 0, "skipped": 0}
    now = datetime.now().isoformat(timespec="seconds")
    for category, names in table.items():
        for raw in names:
            name = str(raw or "").strip().lower()
            if not _NAME.match(name):
                stats["skipped"] += 1
                continue
            existing = payload["items"].get(name)
            if existing is not None:
                stats["kept"] += 1
                continue
            payload["items"][name] = {
                "status": "active",
                "source": "user_seed",
                "category": category,
                "added_at": now,
                "first_task_id": None,
                "n_used": 0,
            }
            stats["added"] += 1
    _save(payload, path)
    return stats


def list_items(path: str | Path | None = None) -> list[dict[str, Any]]:
    payload = load(path)
    return [{"name": name, **dict(item or {})} for name, item in sorted(payload["items"].items())]
