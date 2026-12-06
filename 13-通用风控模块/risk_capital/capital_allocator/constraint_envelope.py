# R1b: 约束包络读取器（40 宏观约束 / 43 strategic_extension 信号 -> 四档约束钳位）。
#
# 设计约束（SPEC v0.4 §3.6 / §3.8 / §4.5；PLAN P0-5）：
#   * 建议制：约束只钳位 position_pct 建议，不拦截开仓
#   * 单一权威：40 为唯一宏观约束权威；43 仅在 40 不可用且自身 shadow=false 时 fallback
#   * 43 shadow=true 必须忽略（P0 止血：修复 13 被 shadow 信号钳位的实权泄漏）
#   * 只收紧：cap_effective = min(既有上限, 40 caps, 43 fallback)，任何路径不得放大
#   * fail-safe：40 失效时保持上次确认并收紧，不得回退为“无约束”
#   * 降级回退：文件缺失/损坏且从未有过约束 -> 返回 None（不新增约束，沿用 13 既有硬红线）
#   * 缓存复用：43 包络读取缓存（默认 600s）
from __future__ import annotations

import json
import math
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

_ALLOC_DIR = Path(__file__).resolve().parent  # capital_allocator
_PROJECT_DIR = _ALLOC_DIR.parent.parent.parent  # dreambuddy-v2

DEFAULT_SIGNAL_PATH = (
    _PROJECT_DIR / "43-战略承接推演层" / "runtime" / "strategic_extension_signal.json"
)
DEFAULT_MACRO_PATH = _PROJECT_DIR / "40-周期神经网络系统" / "macro_constraint.json"

# N6（SPEC-M1 M11）：SSoT 总线版本戳校验。
# 16 约束包络的 SSoT 为 42 信号总线（source=43-strategic）；文件为本地镜像。
# 当文件 ts 与总线 ts 不一致时，取保守值（caps 取 min，net_bias 取 abs 更小）+ degraded。
DEFAULT_BUS_PATH = _PROJECT_DIR / "42-神经网络交易协调层" / "runtime" / "bus_state.json"
_BUS_SOURCE = "43-strategic"
_BUS_ASSET_CLASS = "crypto_usdt"

# 约束包络五字段（与 43 层 signal_publisher / 50 层 constraint_loader 口径一致）
_CONSTRAINT_FIELDS = (
    "leverage_cap",
    "asset_count_cap",
    "long_count_cap",
    "short_count_cap",
    "net_bias",
)

# 杠杆基准档：attack 档 leverage_cap=5 -> 不额外钳位
_LEVERAGE_BASE = 5.0

_MACRO_SCHEMA = "macro_constraint.v1"
_STALE_TIGHTEN_RATIO_PER_DAY = 0.10


def _env_flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def _parse_ts(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _as_degraded(value: Any) -> list:
    """统一 degraded 形态：list 原样，True -> version_mismatch，其他 -> []。"""
    if isinstance(value, list):
        return list(value)
    if value is True:
        return ["version_mismatch"]
    return []


def _finite(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


class ConstraintEnvelopeReader:
    # 读取 40 宏观约束与 43 层信号主类（crypto_usdt）的四档约束包络。
    # 降级语义：任何异常/缺失 -> get_envelope() 返回 None，调用方保持现有行为。
    # N6：额外与总线做版本戳校验，不一致时取保守值 + degraded=True。

    def __init__(
        self,
        signal_path: Optional[Path] = None,
        cache_ttl: int = 600,
        bus_path: Optional[Path] = None,
        macro_path: Optional[Path] = None,
    ) -> None:
        self._signal_path = Path(signal_path) if signal_path else DEFAULT_SIGNAL_PATH
        self._bus_path = Path(bus_path) if bus_path else DEFAULT_BUS_PATH
        self._macro_path = Path(macro_path) if macro_path else None
        self._cache_ttl = int(cache_ttl)
        self._lock = threading.Lock()
        self._cached: Optional[Dict[str, Any]] = None
        self._cached_ts: float = 0.0
        # fail-safe：最近一次确认有效的 40 约束（用于文件缺失时保持 + 收紧）
        self._last_good_macro: Optional[Dict[str, Any]] = None

    # ------------------------------------------------------------------
    # 公开 API
    # ------------------------------------------------------------------

    def get_envelope(self) -> Optional[Dict[str, Any]]:
        # 返回当前约束包络；降级时返回 None。
        # 优先级：40 宏观约束 > 43 fallback（43 shadow=true 直接跳过）。
        with self._lock:
            now_ts = time.time()
            if self._cached is not None and (now_ts - self._cached_ts) < self._cache_ttl:
                return self._cached
            envelope = self._build_envelope()
            if envelope is not None:
                self._cached = envelope
                self._cached_ts = now_ts
            return envelope

    def get_macro_constraint(self) -> Optional[Dict[str, Any]]:
        # 只读 40 宏观约束（归一化后）。缺失/损坏且无 last-good -> None。
        return self._read_40_constraint()

    def leverage_pct_cap(self, max_pct: float) -> Optional[float]:
        # 杠杆钳位映射：pct_cap = max_pct * leverage_cap / 5（attack=5 -> 不额外限）。
        # 40 生效时用 40 杠杆；否则用 43 fallback 杠杆。降级返回 None。
        env = self.get_envelope()
        if env is None:
            return None
        macro = env.get("macro")
        if _env_flag("MACRO_CONSTRAINT_ENFORCE", False) and isinstance(macro, dict):
            leverage_cap = _finite(macro.get("leverage_cap"))
        else:
            leverage_cap = _finite(env.get("leverage_cap"))
        if leverage_cap is None or leverage_cap <= 0:
            return None
        return max_pct * leverage_cap / _LEVERAGE_BASE

    def apply_position_cap(
        self,
        final_pct: float,
        max_pct: float,
        *,
        use_leverage_cap: bool = True,
    ) -> tuple[float, Dict[str, Any]]:
        """只收紧：返回 (约束后 pct, 审计字段)。

        优先级 40 > 43；ENFORCE=false 时 40 只记录不生效，43 保持既有 fallback 行为。
        use_leverage_cap=False：消费方自行控制实际杠杆（如 22 直接下单杠杆），
        不再用 ``pct × leverage_cap / 5`` 折算仓位，避免与真实杠杆重复收紧。
        此时 40 只保留 ``per_symbol_pct``（cap_pct）约束，其余交给实仓暴露天花板。
        """
        cap_before = float(final_pct)
        new_pct = cap_before
        audit: Dict[str, Any] = {
            "cap_source": None,
            "cap_before": cap_before,
            "cap_after": cap_before,
            "constraint_ref": None,
            "stale": None,
            "degraded": [],
        }
        env = self.get_envelope()
        if env is None:
            return new_pct, audit

        macro = env.get("macro")
        enforce = _env_flag("MACRO_CONSTRAINT_ENFORCE", False)
        if enforce and isinstance(macro, dict):
            cap40 = _finite(macro.get("cap_pct"))
            if cap40 is not None and cap40 > 0:
                new_pct = min(new_pct, cap40)
            if use_leverage_cap:
                lev40 = _finite(macro.get("leverage_cap"))
                if lev40 is not None and lev40 > 0:
                    new_pct = min(new_pct, max_pct * lev40 / _LEVERAGE_BASE)
            audit.update(
                cap_source="40-macro-constraint",
                constraint_ref=macro.get("constraint_ref"),
                stale=macro.get("stale"),
                degraded=_as_degraded(macro.get("degraded")),
            )
        else:
            lev43 = _finite(env.get("leverage_cap"))
            if lev43 is not None and lev43 > 0:
                new_pct = min(new_pct, max_pct * lev43 / _LEVERAGE_BASE)
            audit.update(
                cap_source="43-fallback",
                constraint_ref=env.get("constraint_ref"),
                stale=bool(env.get("stale")) if isinstance(macro, dict) else False,
                degraded=_as_degraded(env.get("degraded")),
            )
            if isinstance(macro, dict):
                # 40 可用但 ENFORCE 关闭：只记录，不参与钳位
                audit["cap_source"] = "40-macro-constraint"
                audit["macro_available"] = True
                audit["macro_enforced"] = False

        audit["cap_after"] = new_pct
        return new_pct, audit

    def apply_direction_bias(
        self, direction: str, confidence: float, asset_class: str
    ) -> tuple[float, Dict[str, Any]]:
        """方案 A：单笔方向幅度 clamp（消费点 13）。只收紧不放大。

        口径与 43 signal_publisher._clip_to_envelope 一致：
          net = +confidence(long) / -confidence(short)，clamp 到 [lo, hi]，返回 abs(clamped)。
        ENFORCE=true 才真压；false 只记 would_be_after 审计（实盘 shadow 语义）。
        40 缺失 / 该资产类未配 range → 不约束，返回原值（FAIL-OPEN）。
        """
        conf_before = float(confidence)
        audit: Dict[str, Any] = {
            "bias_source": None,
            "bias_before": conf_before,
            "bias_after": conf_before,
            "range": None,
            "asset_class": asset_class,
            "constraint_ref": None,
            "stale": None,
            "degraded": [],
            "enforced": False,
        }
        env = self.get_envelope()
        if env is None:
            return conf_before, audit
        macro = env.get("macro")
        if not isinstance(macro, dict):
            return conf_before, audit

        ranges = macro.get("direction_bias_range") or {}
        rng = ranges.get(asset_class) if isinstance(ranges, dict) else None
        # 40 可用但该类未配 range → 不约束，仍记录来源便于审计
        if not (isinstance(rng, tuple) and len(rng) == 2):
            audit.update(
                constraint_ref=macro.get("constraint_ref"),
                stale=macro.get("stale"),
                degraded=_as_degraded(macro.get("degraded")),
            )
            return conf_before, audit

        lo, hi = float(rng[0]), float(rng[1])
        if direction == "long":
            net = conf_before
        elif direction == "short":
            net = -conf_before
        else:
            net = 0.0
        clamped = min(max(net, lo), hi)
        clipped_conf = round(abs(clamped), 6)
        enforce = _env_flag("MACRO_CONSTRAINT_ENFORCE", False)
        audit.update(
            bias_source="40-macro-constraint",
            range=[lo, hi],
            constraint_ref=macro.get("constraint_ref"),
            stale=macro.get("stale"),
            degraded=_as_degraded(macro.get("degraded")),
            enforced=enforce,
        )
        if enforce:
            audit["bias_after"] = clipped_conf
            return clipped_conf, audit
        # shadow：只记录 would_be，不真压
        audit["would_be_after"] = clipped_conf
        return conf_before, audit

    def leverage_cap(self) -> Optional[float]:
        """有效杠杆上限（40 优先，ENFORCE=false 时回落 43 既有语义）。缺失→None。"""
        env = self.get_envelope()
        if env is None:
            return None
        macro = env.get("macro")
        if _env_flag("MACRO_CONSTRAINT_ENFORCE", False) and isinstance(macro, dict):
            cap = _finite(macro.get("leverage_cap"))
        else:
            cap = _finite(env.get("leverage_cap"))
        if cap is None or cap <= 0:
            return None
        return cap

    def apply_exposure_caps(
        self,
        notional: float,
        equity: float,
        *,
        symbol: str,
        asset_class: Optional[str],
        direction: str,
        positions: Optional[Dict[str, Any]],
    ) -> tuple[float, Dict[str, Any]]:
        """实仓暴露天花板：per_symbol / per_class / gross / concentration。

        口径与 23 asset_class_quota.apply_elastic_constraints 一致：
        ``cap = equity × pct``，``room = max(0, cap - 已用)``，逐项取 min（只收紧）。
        FAIL-OPEN：实仓快照缺失（旧 plain dict / 无 by_symbol）或权益不可用 → 不收紧。
        ENFORCE=false → 只记 would_be_notional，不改变名义（shadow 语义）。
        """
        n_before = float(notional)
        n = n_before
        audit: Dict[str, Any] = {
            "source": None,
            "enforced": False,
            "notional_before": n_before,
            "notional_after": n_before,
            "clamps": [],
            "rooms": {},
            "constraint_ref": None,
            "stale": None,
            "degraded": [],
        }
        env = self.get_envelope()
        if env is None:
            audit["degraded"].append("envelope_unavailable")
            return n_before, audit
        macro = env.get("macro")
        if not isinstance(macro, dict):
            return n_before, audit
        audit.update(
            source="40-macro-constraint",
            constraint_ref=macro.get("constraint_ref"),
            stale=macro.get("stale"),
            degraded=_as_degraded(macro.get("degraded")),
        )
        pos = positions if isinstance(positions, dict) else {}
        if not isinstance(pos.get("by_symbol"), dict):
            audit["degraded"] = list(audit["degraded"]) + ["positions_unavailable"]
            return n_before, audit
        eq = _finite(equity)
        if eq is None or eq <= 0:
            audit["degraded"] = list(audit["degraded"]) + ["equity_unavailable"]
            return n_before, audit

        base_symbol = str(symbol or "").upper().replace("/", "-").split("-")[0]
        by_symbol = pos.get("by_symbol") or {}
        by_class = pos.get("by_class") or {}
        by_direction = pos.get("by_direction")
        if not isinstance(by_direction, dict):
            by_direction = {}

        # (名称, 天花板, 已用)：只收集 40 明确给出的字段
        rooms: list = []
        # _normalize_40 把 caps.per_symbol_pct 归一化为 cap_pct；兼容两种键名
        pct = _finite(macro.get("per_symbol_pct"))
        if pct is None:
            pct = _finite(macro.get("cap_pct"))
        if pct is not None and pct > 0:
            rooms.append(("per_symbol", eq * pct, _finite(by_symbol.get(base_symbol)) or 0.0))
        per_class = macro.get("per_class_pct")
        if asset_class and isinstance(per_class, dict):
            pct = _finite(per_class.get(asset_class))
            if pct is not None and pct > 0:
                rooms.append(("per_class", eq * pct, _finite(by_class.get(asset_class)) or 0.0))
        pct = _finite(macro.get("gross_exposure_pct"))
        if pct is not None and pct > 0:
            rooms.append(("gross", eq * pct, _finite(pos.get("gross")) or 0.0))
        cap = _finite(macro.get("concentration_cap"))
        if cap is not None and cap > 0:
            rooms.append(("concentration", eq * cap, _finite(by_direction.get(direction)) or 0.0))

        enforce = _env_flag("MACRO_CONSTRAINT_ENFORCE", False)
        for name, room_cap, used in rooms:
            room = max(0.0, room_cap - used)
            audit["rooms"][name] = {
                "cap": round(room_cap, 2),
                "used": round(used, 2),
                "room": round(room, 2),
            }
            if n > room + 1e-9:
                audit["clamps"].append(f"{name}:{n:.2f}->{room:.2f}")
                n = room

        audit["enforced"] = enforce
        if not enforce:
            audit["would_be_notional"] = round(max(0.0, n), 6)
            audit["notional_after"] = n_before
            return n_before, audit
        n = max(0.0, n)
        audit["notional_after"] = round(n, 6)
        return n, audit

    # ------------------------------------------------------------------
    # 内部：组合 40 / 43
    # ------------------------------------------------------------------

    def _build_envelope(self) -> Optional[Dict[str, Any]]:
        env43 = self._read_signal()  # 43 shadow/role 已校验
        macro = self._read_40_constraint()
        if env43 is None and macro is None:
            return None

        merged: Dict[str, Any] = dict(env43) if env43 else {}
        if macro is not None:
            merged["cap_source"] = "40-macro-constraint"
            merged["constraint_ref"] = macro.get("constraint_ref")
            merged["stale"] = macro.get("stale")
            merged["degraded"] = list(macro.get("degraded") or [])
            merged["macro"] = macro
            merged["per_symbol_pct"] = macro.get("cap_pct")
            merged["gross_exposure_pct"] = macro.get("gross_exposure_pct")
            merged["macro_leverage_cap"] = macro.get("leverage_cap")
            merged["version_mismatch"] = False
            if env43 is not None:
                ref43 = env43.get("constraint_ref")
                ref40 = macro.get("constraint_ref")
                if ref43 and ref40 and ref43 != ref40:
                    merged["version_mismatch"] = True
                    merged["degraded"] = list(merged["degraded"]) + ["version_mismatch"]
                    # §4.5：版本不一致时 caps 取 min（保守）
                    lev43 = _finite(env43.get("leverage_cap"))
                    lev40 = _finite(macro.get("leverage_cap"))
                    if lev43 is not None and lev40 is not None:
                        merged["leverage_cap"] = min(lev43, lev40)
        else:
            merged["cap_source"] = "43-fallback"
            merged["stale"] = False
            # 保留 43 文件/总线版本戳校验产生的 degraded（bool 形态兼容）
            merged["degraded"] = merged.get("degraded")
            merged["version_mismatch"] = bool(merged.get("version_mismatch", False))
        return merged

    # ------------------------------------------------------------------
    # 内部：40 宏观约束
    # ------------------------------------------------------------------

    def _resolve_macro_path(self) -> Path:
        if self._macro_path is not None:
            return self._macro_path
        env_path = os.environ.get("MACRO_CONSTRAINT_PATH")
        return Path(env_path) if env_path else DEFAULT_MACRO_PATH

    def _read_40_constraint(self) -> Optional[Dict[str, Any]]:
        # 主开关默认关闭：关闭时 13 不引入任何 40 约束（回落 43 既有包络语义）。
        if not _env_flag("MACRO_CONSTRAINT_ENABLED", False):
            return None
        path = self._resolve_macro_path()
        try:
            if not path.exists():
                return self._macro_failsafe()
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return self._macro_failsafe()

        macro = self._normalize_40(data)
        if macro is None:
            return self._macro_failsafe()

        if macro["stale"]:
            # 40 已在生成侧按 TTL 衰减收紧；消费方保持其 caps，不再二次衰减。
            if not _env_flag("MACRO_CONSTRAINT_FAILSAFE", True):
                return None
            return macro

        self._last_good_macro = dict(macro)
        return macro

    @staticmethod
    def _normalize_40(data: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(data, dict) or data.get("schema") != _MACRO_SCHEMA:
            return None
        caps = data.get("caps")
        if not isinstance(caps, dict):
            return None
        per_symbol = _finite(caps.get("per_symbol_pct"))
        if per_symbol is None or per_symbol <= 0:
            return None

        generated_at = data.get("generated_at")
        expires_at = data.get("expires_at")
        expires_dt = _parse_ts(expires_at)
        expired = expires_dt is None or expires_dt <= datetime.now(timezone.utc)

        degraded = list(data.get("degraded") or [])
        if expired:
            degraded.append("expired")

        per_class = {
            key: _finite(value)
            for key, value in (caps.get("per_class_pct") or {}).items()
            if _finite(value) is not None
        }
        # direction_bias_range：顶层 {asset_class: [lo, hi]}，归一化为 {class: (lo, hi)}
        direction_bias: Dict[str, tuple] = {}
        raw_db = data.get("direction_bias_range") or {}
        if isinstance(raw_db, dict):
            for cls, rng in raw_db.items():
                if isinstance(rng, (list, tuple)) and len(rng) == 2:
                    lo, hi = _finite(rng[0]), _finite(rng[1])
                    if lo is not None and hi is not None and lo <= hi:
                        direction_bias[str(cls)] = (lo, hi)
        return {
            "cap_pct": per_symbol,
            "gross_exposure_pct": _finite(caps.get("gross_exposure_pct")),
            "leverage_cap": _finite(caps.get("leverage_cap")),
            "concentration_cap": _finite(caps.get("concentration_cap")),
            "per_class_pct": per_class,
            "direction_bias_range": direction_bias,
            "constraint_ref": (
                "{}@{}".format(_MACRO_SCHEMA, generated_at) if generated_at else None
            ),
            "generated_at": generated_at,
            "expires_at": expires_at,
            "source": "40-macro-constraint",
            "stale": bool(data.get("stale")) or expired,
            "degraded": degraded,
        }

    def _macro_failsafe(self) -> Optional[Dict[str, Any]]:
        """40 缺失/损坏：保持上次确认并收紧；从未有过约束 -> None。"""
        if not _env_flag("MACRO_CONSTRAINT_FAILSAFE", True):
            return None
        last = self._last_good_macro
        if not last:
            return None

        days = self._days_since(last.get("generated_at"))
        factor = (1.0 - _STALE_TIGHTEN_RATIO_PER_DAY) ** days
        hold = dict(last)
        hold["cap_pct"] = last["cap_pct"] * factor
        if last.get("gross_exposure_pct") is not None:
            hold["gross_exposure_pct"] = last["gross_exposure_pct"] * factor
        if last.get("concentration_cap") is not None:
            hold["concentration_cap"] = last["concentration_cap"] * factor
        if last.get("leverage_cap") is not None:
            hold["leverage_cap"] = max(1.0, last["leverage_cap"] * factor)
        hold["per_class_pct"] = {
            key: value * factor for key, value in (last.get("per_class_pct") or {}).items()
        }
        # direction_bias 向 0 收缩（factor<1：hi 降、lo 升，区间收窄）
        if last.get("direction_bias_range"):
            hold["direction_bias_range"] = {
                cls: (lo * factor, hi * factor)
                for cls, (lo, hi) in last["direction_bias_range"].items()
            }
        hold["stale"] = True
        hold["degraded"] = list(last.get("degraded") or []) + [f"failsafe_hold_decay_{days}d"]
        return hold

    @staticmethod
    def _days_since(timestamp: Any) -> int:
        ts = _parse_ts(timestamp)
        if ts is None:
            return 1
        hours = (datetime.now(timezone.utc) - ts).total_seconds() / 3600.0
        if hours <= 0:
            return 1
        return max(1, math.ceil(hours / 24.0))

    # ------------------------------------------------------------------
    # 内部：43 信号
    # ------------------------------------------------------------------

    def _read_signal(self) -> Optional[Dict[str, Any]]:
        # 读取 43 层信号文件，提取 crypto_usdt 主类约束包络。
        # P0 止血：shadow=true 或 role=constraint 的信号不得作为约束来源。
        # N6：读取后与总线做版本戳校验，不一致时取保守值 + degraded=True。
        try:
            if not self._signal_path.exists():
                return None
            data = json.loads(self._signal_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return None
            if data.get("shadow") is True:
                return None
            if data.get("role") == "constraint":
                return None

            file_envelope, file_ts = self._extract_envelope(data)
            if file_envelope is None:
                return None
            file_envelope["constraint_ref"] = self._signal_constraint_ref(data)

            # ── N6：总线版本戳校验 ──
            # 仅当文件与总线都有版本戳时才比对；文件无 ts → 直接用文件（旧格式/无版本信息）
            if file_ts is None:
                return file_envelope
            bus_envelope, bus_ts = self._read_bus_envelope()
            if bus_envelope is None or bus_ts is None:
                # 总线不可用 → 回退文件包络
                return file_envelope
            if file_ts == bus_ts:
                # 一致 → 直接用文件包络
                return file_envelope

            # 不一致 → 取保守值 + degraded
            return self._conservative_merge(file_envelope, bus_envelope)
        except (OSError, ValueError, AttributeError, TypeError):
            return None

    @staticmethod
    def _signal_constraint_ref(data: Any) -> Optional[str]:
        if not isinstance(data, dict):
            return None
        payload = data.get("payload") or {}
        ref = data.get("constraint_ref") or (
            payload.get("constraint_ref") if isinstance(payload, dict) else None
        )
        return ref if isinstance(ref, str) else None

    @staticmethod
    def _extract_envelope(data: Any) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
        """从信号 dict 提取 crypto_usdt 约束包络 + ts。返回 (envelope, ts)。"""
        if not isinstance(data, dict):
            return None, None
        ts = data.get("ts")
        payload = data.get("payload") or {}
        group = (payload.get("per_asset_class") or {}).get(_BUS_ASSET_CLASS)
        if not isinstance(group, dict):
            return None, None
        envelope: Dict[str, Any] = {"tier": group.get("tier")}
        for field in _CONSTRAINT_FIELDS:
            value = group.get(field)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return None, None  # 任一字段缺失/非法 -> 整体降级
            envelope[field] = value
        return envelope, ts

    def _read_bus_envelope(self) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
        """从 42 总线读取 43-strategic 的 crypto_usdt 约束包络 + ts。"""
        try:
            if not self._bus_path.exists():
                return None, None
            data = json.loads(self._bus_path.read_text(encoding="utf-8"))
            signals = data.get("signals") if isinstance(data, dict) else None
            if not isinstance(signals, list):
                return None, None
            for sig in signals:
                if not isinstance(sig, dict) or sig.get("source") != _BUS_SOURCE:
                    continue
                # P0 止血：shadow 信号不得成为约束来源
                if sig.get("shadow") is True:
                    continue
                if sig.get("role") == "constraint":
                    continue
                envelope, ts = self._extract_envelope(sig)
                if envelope is not None:
                    envelope["constraint_ref"] = self._signal_constraint_ref(sig)
                    return envelope, ts
            return None, None
        except (OSError, ValueError, AttributeError, TypeError):
            return None, None

    @staticmethod
    def _conservative_merge(file_env: Dict[str, Any], bus_env: Dict[str, Any]) -> Dict[str, Any]:
        """文件与总线不一致时取保守值：caps 取 min，net_bias 取 abs 更小。"""
        merged: Dict[str, Any] = {"tier": file_env.get("tier")}
        for field in _CONSTRAINT_FIELDS:
            fv = file_env.get(field)
            bv = bus_env.get(field)
            if field == "net_bias":
                # 方向偏置：abs 更小 = 更保守（更接近中性）
                if fv is None:
                    merged[field] = bv
                elif bv is None:
                    merged[field] = fv
                else:
                    merged[field] = fv if abs(float(fv)) <= abs(float(bv)) else bv
            else:
                # 杠杆/数量上限：取 min = 更保守
                if fv is None:
                    merged[field] = bv
                elif bv is None:
                    merged[field] = fv
                else:
                    merged[field] = min(float(fv), float(bv))
        merged["constraint_ref"] = file_env.get("constraint_ref") or bus_env.get("constraint_ref")
        merged["degraded"] = True
        merged["version_mismatch"] = True
        return merged
