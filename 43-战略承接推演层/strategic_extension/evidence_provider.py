# -*- coding: utf-8 -*-
"""43 逐币宏观因子 — 证据装配骨架（E0）。

职责：把 `config/macro_evidence_sources.json` 的 25 子指标契约落到逐币证据：
- scope=symbol：逐币采集，写入 `coin_data`；
- scope=class：按资产类采集一次，显式复制到每个币的 `system_state`（provenance 标注
  `copied_to`，证明是复制而非逐币伪造）；
- 缺失 / 过期 / 样本不足：一律标记 `default` 等状态，**不注入 50 或替代值**，
  由发布闸门用 `default_ratio` 拦截。

E0 只定义契约与装配；真实数据源采集在 E1（道/天/地）、E2（将）、E3（法）。
只读、无副作用；任何异常 fail-open 为“全部默认”，不猜测。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

_REPO_ROOT = Path(__file__).resolve().parents[1]  # 43-战略承接推演层
DEFAULT_SOURCES_PATH = _REPO_ROOT / "config" / "macro_evidence_sources.json"

_ALLOWED_DOMAINS = ("dao", "tian", "di", "jiang", "fa")
_ALLOWED_SCOPES = ("symbol", "class", "global")
_ALLOWED_MISSING = ("default", "never")
_REQUIRED_FIELDS = (
    "id",
    "domain",
    "keys",
    "scope",
    "source",
    "field",
    "ttl_seconds",
    "min_samples",
    "missing",
)

# 阈值冻结（SPEC §6.2 / §17.5）：不提供放宽入口
FROZEN_DEFAULT_RATIO_MAX = 0.40
EXPECTED_SUBMETRIC_COUNT = 25
# 允许 1 小时时钟偏差（避免刚写入的配置因机器时差被判过期）
_CLOCK_SKEW_TOLERANCE_SECONDS = 3600


def load_sources(path: Optional[Path] = None) -> Dict[str, Any]:
    """读取并校验证据契约；任何结构/阈值漂移直接报错（不静默降级）。"""
    cfg_path = Path(path or DEFAULT_SOURCES_PATH)
    with open(cfg_path, encoding="utf-8") as fh:
        cfg = json.load(fh)

    items = cfg.get("submetrics")
    if not isinstance(items, list) or len(items) != EXPECTED_SUBMETRIC_COUNT:
        raise ValueError(f"evidence contract must declare {EXPECTED_SUBMETRIC_COUNT} submetrics")
    if float(cfg.get("default_ratio_max", -1)) != FROZEN_DEFAULT_RATIO_MAX:
        raise ValueError("default_ratio_max is frozen at 0.40")
    if not cfg.get("params_version"):
        raise ValueError("params_version is required")

    for item in items:
        missing = [f for f in _REQUIRED_FIELDS if f not in item]
        if missing:
            raise ValueError(f"submetric {item.get('id')!r} missing fields: {missing}")
        if item["domain"] not in _ALLOWED_DOMAINS:
            raise ValueError(f"bad domain {item['domain']!r}")
        if item["scope"] not in _ALLOWED_SCOPES:
            raise ValueError(f"bad scope {item['scope']!r}")
        if item["missing"] not in _ALLOWED_MISSING:
            raise ValueError(f"bad missing strategy {item['missing']!r}")
        if not isinstance(item["keys"], list) or not item["keys"]:
            raise ValueError(f"submetric {item['id']!r} keys must be non-empty list")
    return cfg


def _to_utc(value: Any) -> Optional[datetime]:
    """解析 ISO / epoch 时间戳为 UTC；失败返回 None。"""
    if value is None or value == "":
        return None
    try:
        if isinstance(value, (int, float)):
            ts = float(value)
            if ts > 1e11:
                ts /= 1000.0
            return datetime.fromtimestamp(ts, timezone.utc)
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:  # noqa: BLE001
        return None


class EvidenceProvider:
    """25 子指标证据装配器（只读；可注入配置/时间/数据源，便于测试）。"""

    def __init__(
        self,
        config_path: Optional[Path] = None,
        now: Optional[datetime] = None,
    ) -> None:
        self.config = load_sources(config_path)
        self.now = _to_utc(now) or datetime.now(timezone.utc)

    def assemble(
        self,
        symbol: str,
        asset_class: str,
        coin_data: Optional[Dict[str, Any]] = None,
        class_state: Optional[Dict[str, Any]] = None,
        source_payloads: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """按契约装配单个币的证据。

        Args:
            symbol: 币种（大写）。
            asset_class: 资产类（crypto_usdt 等）。
            coin_data: 调用方已解析的逐币值（优先，视为已核实）。
            class_state: 按资产类采集一次的系统级值（jiang/fa 等）。
            source_payloads: source_id → {"values": {...}, "as_of": ISO, "samples": int}。

        Returns:
            dict: coin_data / system_state / provenance / defaulted / default_ratio。
        """
        sym = str(symbol).strip().upper()
        coin_in = coin_data if isinstance(coin_data, dict) else {}
        class_in = class_state if isinstance(class_state, dict) else {}
        payloads = source_payloads if isinstance(source_payloads, dict) else {}

        coin_out: Dict[str, Any] = {}
        state_out: Dict[str, Any] = {}
        provenance: Dict[str, Dict[str, Any]] = {}
        defaulted = []

        for item in self.config["submetrics"]:
            keys = item["keys"]
            primary = keys[0]
            scope = item["scope"]

            if item.get("always_available"):
                provenance[primary] = {
                    "status": "available",
                    "source": item["source"],
                    "field": item["field"],
                    "scope": scope,
                    "as_of": self.now.isoformat(),
                }
                continue

            resolved = self._resolve_explicit(item, coin_in, class_in)
            status = "available"
            as_of = None
            if resolved is None:
                resolved, status, as_of = self._resolve_payload(item, payloads)

            if resolved and status == "available":
                # 维度决定消费口径：道/天/地读 coin_data；将/法读 system_state
                target = state_out if item["domain"] in ("jiang", "fa") else coin_out
                target.update(resolved)
                prov = {
                    "status": "available",
                    "source": item["source"],
                    "field": item["field"],
                    "scope": scope,
                    "as_of": as_of or self.now.isoformat(),
                }
                if scope == "class":
                    prov["copied_to"] = sym
                provenance[primary] = prov
            else:
                defaulted.append(primary)
                provenance[primary] = {
                    "status": status,
                    "source": item["source"],
                    "field": item["field"],
                    "scope": scope,
                    "as_of": as_of,
                }

        total = len(self.config["submetrics"])
        return {
            "symbol": sym,
            "asset_class": asset_class,
            "params_version": self.config["params_version"],
            "coin_data": coin_out,
            "system_state": state_out,
            "provenance": provenance,
            "defaulted": defaulted,
            "default_ratio": round(len(defaulted) / total, 4),
        }

    @staticmethod
    def _resolve_explicit(
        item: Dict[str, Any],
        coin_data: Dict[str, Any],
        class_state: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """优先使用调用方已解析值；class 级先看类级状态，再看兼容的扁平 coin_data。"""
        order = (class_state, coin_data) if item["scope"] == "class" else (coin_data, class_state)
        for source in order:
            values = {
                k: source[k] for k in item["keys"] if k in source and source.get(k) is not None
            }
            if values:
                return values
        return None

    def _resolve_payload(
        self,
        item: Dict[str, Any],
        payloads: Dict[str, Dict[str, Any]],
    ) -> "tuple[Optional[Dict[str, Any]], str, Optional[str]]":
        """按 source_id 从已采集载荷取值，并校验新鲜度与最小样本。"""
        payload = payloads.get(item["source"])
        if not isinstance(payload, dict):
            return None, "default", None

        raw_values = payload.get("values") if isinstance(payload.get("values"), dict) else {}
        values = {
            k: raw_values[k] for k in item["keys"] if k in raw_values and raw_values[k] is not None
        }
        if not values:
            return None, "default", None

        samples = payload.get("samples")
        if samples is not None and int(samples) < int(item["min_samples"]):
            return None, "insufficient_samples", str(payload.get("as_of") or "") or None

        as_of_raw = payload.get("as_of")
        as_of = _to_utc(as_of_raw)
        ttl = int(item["ttl_seconds"])
        if ttl > 0:
            if as_of is None:
                return None, "missing_timestamp", None
            age = (self.now - as_of).total_seconds()
            if age > ttl or age < -_CLOCK_SKEW_TOLERANCE_SECONDS:
                return None, "stale", as_of.isoformat()

        return values, "available", as_of.isoformat() if as_of else None
