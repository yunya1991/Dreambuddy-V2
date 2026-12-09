"""history_regulator_source — 把 nightly 的 cycle_forecasts.json 转成门禁可用的历史调节器输入。

``cycle_forecasts.json`` 每个 forecast 已含 ``target.{event_type,bucket}`` 与 ``analog``
（hit_rate / n_eff / neighbors[].distance / baseline / degraded / availability）。
本模块把它压成 ``(event_type, bucket) -> analog`` 索引，并生成 gate 用的纯查表 provider。

只读、无 I/O 副作用、FAIL-OPEN：未命中 / 非法输入一律返回 None（调节器退化为 1.0）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Mapping

__all__ = ["build_history_index", "make_history_provider", "load_history_index"]

DEFAULT_ALIAS: dict[str, str] = {
    # 29 事件矩阵 canonical → M2 预测支持的事件类型（仅影响历史查表，不改方向）
    "monetary_policy": "fomc",
    "macro_data": "cpi",
}


def build_history_index(payload: Mapping[str, Any] | None) -> dict[tuple[str, str], dict[str, Any]]:
    """从 cycle_forecasts payload 构建 ``(event_type, bucket) -> analog`` 索引。

    同一键多次出现时保留首个（forecasts 已按事件去重，取不到更有语义的优先级）。
    """
    index: dict[tuple[str, str], dict[str, Any]] = {}
    if not isinstance(payload, Mapping):
        return index
    for item in payload.get("forecasts") or []:
        if not isinstance(item, Mapping):
            continue
        target = item.get("target") or {}
        analog = item.get("analog")
        if not isinstance(analog, Mapping):
            continue
        event_type = str(target.get("event_type") or "").strip().lower()
        bucket = str(target.get("bucket") or "").strip()
        if not event_type or not bucket:
            continue
        index.setdefault((event_type, bucket), dict(analog))
    return index


def load_history_index(path: str | Path) -> dict[tuple[str, str], dict[str, Any]]:
    """读 ``cycle_forecasts.json`` → 索引；文件缺失/损坏 → 空索引（FAIL-OPEN）。"""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return build_history_index(payload)


def make_history_provider(
    index: Mapping[tuple[str, str], dict[str, Any]],
    *,
    alias: Mapping[str, str] | None = None,
    use_default_alias: bool = True,
) -> Callable[[str, str], dict[str, Any] | None]:
    """生成 ``provider(asset_class, event_type) -> analog | None`` 查表函数。"""
    table = dict(index)
    merged_alias: dict[str, str] = {}
    if use_default_alias:
        merged_alias.update(DEFAULT_ALIAS)
    if alias:
        merged_alias.update({str(k).lower(): str(v).lower() for k, v in alias.items()})

    def provider(asset_class: str, event_type: str) -> dict[str, Any] | None:
        bucket = str(asset_class or "").strip()
        etype = str(event_type or "").strip().lower()
        if not bucket or not etype:
            return None
        hit = table.get((etype, bucket))
        if hit is None and etype in merged_alias:
            hit = table.get((merged_alias[etype], bucket))
        return hit

    return provider
