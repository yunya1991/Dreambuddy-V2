"""event_veto_close — 29 事件门禁平仓执行器（reduce-only 市价 + 全量留痕）。

SPEC: 29-事件驱动策略系统/docs/SPEC-29二层门禁与新闻驱动-v0.1.md §4.4 / §6 / §7.4

职责：
    1. 读取 VetoState（29 ``veto_reader``，FAIL-OPEN）；
    2. 用 29 ``close_intent`` 从 50-NN 受管持仓生成平仓意图；
    3. 经 ``TradeExecutionGateway`` 提交（平仓不受执行权/13 门禁阻断）；
    4. 限流（单轮 ≤5）、同持仓 5min 幂等、失败重试 1 次（3s）；
    5. 每笔成功平仓写 ``29-.../runtime/event_gate_closes.jsonl``（只追加），
       失败写 ``event_gate_close_audit.jsonl`` 并推飞书告警。

kill-switch：``29_EVENT_GATE_KILL=1`` 或 ``runtime/EVENT_GATE_KILL`` 文件存在 → 整轮跳过。
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
_29_DIR = REPO_ROOT / "29-事件驱动策略系统"
DEFAULT_STATE_PATH = _29_DIR / "runtime" / "event_veto_state.json"
DEFAULT_CLOSES_PATH = _29_DIR / "runtime" / "event_gate_closes.jsonl"
DEFAULT_AUDIT_PATH = _29_DIR / "runtime" / "event_gate_close_audit.jsonl"
DEFAULT_SHADOW_PATH = _29_DIR / "runtime" / "event_gate_close_shadow.jsonl"
KILL_FILE = _29_DIR / "runtime" / "EVENT_GATE_KILL"

DISABLED_ENV_VALUES = ("0", "off", "false", "no")
DEFAULT_ADV_RATIO = 0.05
_close_intent: Any = None
_candles_module: Any = None


def _base_symbol(inst_id: str) -> str:
    """BTC-USDT-SWAP → BTC（54 K 线 OHLC 子类按基币映射）。"""
    text = str(inst_id or "").strip().upper()
    for sep in ("-", "/", ":", "_"):
        if sep in text:
            text = text.split(sep, 1)[0]
            break
    return text


def _default_adv_provider(symbol: str) -> float | None:
    """54 日线近 20 日平均成交量（volume_usd，已含价格）作为 ADV 名义额。

    FAIL-OPEN：54 不可用 / 无 volume → None（不施加 ADV 限流）。
    """
    global _candles_module
    if _candles_module is None:
        try:
            path = REPO_ROOT / "54-L1架构能力聚合层" / "l1agg" / "candles.py"
            spec = importlib.util.spec_from_file_location("_l1agg_candles_22", path)
            if spec is None or spec.loader is None:
                raise ImportError("l1agg.candles spec unavailable")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            _candles_module = module
        except Exception:  # noqa: BLE001
            _candles_module = False
    if not _candles_module:
        return None
    try:
        cset = _candles_module.load(_base_symbol(symbol), bar="1d", days=30)
    except Exception:  # noqa: BLE001
        return None
    volumes: list[float] = []
    for value in cset.volume:
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if number > 0:
            volumes.append(number)
    tail = volumes[-20:]
    if not tail:
        return None
    return sum(tail) / len(tail)


def _load_close_intent() -> Any:
    """按文件路径加载 29 close_intent（不触发 event_driven 包重依赖）。"""
    global _close_intent
    if _close_intent is not None:
        return _close_intent or None
    try:
        path = _29_DIR / "event_driven" / "close_intent.py"
        spec = importlib.util.spec_from_file_location("_event_close_intent_22", path)
        if spec is None or spec.loader is None:
            raise ImportError("close_intent spec unavailable")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _close_intent = module
    except Exception:  # noqa: BLE001 — 意图生成不可用 → 不平仓（FAIL-OPEN）
        _close_intent = False
    return _close_intent or None


def _default_alert(level: str, message: str, details: dict | None = None) -> None:
    """默认推 15 飞书；凭证缺失/导入失败静默（不阻断平仓主流程）。"""
    try:
        _15 = REPO_ROOT / "15-监控告警系统"
        if str(_15) not in sys.path:
            sys.path.insert(0, str(_15))
        import feishu_alert  # noqa: PLC0415

        feishu_alert.send_alert(
            "trading", level, message, details=details or {}, system="event-gate"
        )
    except Exception:  # noqa: BLE001
        pass


def _float_or_none(value: Any) -> float | None:
    try:
        if value in (None, ""):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _tail_lines(path: Path, max_bytes: int = 262_144) -> list[str]:
    """读取 JSONL 尾部若干行（用于进程重启后的幂等恢复）。"""
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            if size > max_bytes:
                handle.seek(size - max_bytes)
                handle.readline()  # 丢弃可能被截断的首行
            data = handle.read()
    except OSError:
        return []
    return data.decode("utf-8", errors="ignore").splitlines()


class EventVetoCloseExecutor:
    """把 29 VetoState 的逆向持仓转为 reduce-only 平仓单。"""

    def __init__(
        self,
        gateway: Any,
        ledger: Any,
        *,
        state_path: str | Path | None = None,
        closes_path: str | Path | None = None,
        audit_path: str | Path | None = None,
        shadow_path: str | Path | None = None,
        registry_path: str | Path | None = None,
        alert_fn: Callable[[str, str, dict], None] | None = None,
        max_batch: int = 10,
        notional_ratio: float | None = 0.30,
        hard_cap: int = 10,
        adv_provider: Callable[[str], float | None] | None = None,
        adv_ratio: float | None = DEFAULT_ADV_RATIO,
        ledger_domain: str = "50",
        idempotent_window_s: float = 300.0,
        retry_interval_s: float = 3.0,
        sleep_fn: Callable[[float], None] = time.sleep,
        allowed_keys: set[str] | None = None,
        shadow: bool | None = None,
    ) -> None:
        self.gateway = gateway
        self.ledger = ledger
        self.state_path = Path(state_path) if state_path else DEFAULT_STATE_PATH
        self.closes_path = Path(closes_path) if closes_path else DEFAULT_CLOSES_PATH
        self.audit_path = Path(audit_path) if audit_path else DEFAULT_AUDIT_PATH
        self.shadow_path = Path(shadow_path) if shadow_path else DEFAULT_SHADOW_PATH
        # 成功平仓注册表：同一持仓/同一决策只平一次，避免账本未及时更新时每 5min 重复下单+刷告警
        self.registry_path = (
            Path(registry_path)
            if registry_path
            else self.audit_path.parent / "event_gate_close_registry.json"
        )
        self.alert_fn = alert_fn if alert_fn is not None else _default_alert
        self.max_batch = max(0, int(max_batch))
        self.notional_ratio = None if notional_ratio is None else float(notional_ratio)
        self.hard_cap = max(0, int(hard_cap))
        # ADV：单轮名义 ≤ adv_ratio × 候选标的近 20 日均量（名义额）；provider 缺失 FAIL-OPEN
        self.adv_provider = adv_provider if adv_provider is not None else _default_adv_provider
        self.adv_ratio = None if adv_ratio is None else float(adv_ratio)
        self._adv_cache: dict[str, float | None] = {}
        self.ledger_domain = str(ledger_domain)
        self.idempotent_window_s = float(idempotent_window_s)
        self.retry_interval_s = float(retry_interval_s)
        self.sleep_fn = sleep_fn
        # H4：None=读 env（env 未设→不过滤=生产；env 设空串→零平仓）；非 None=显式覆盖
        self._allowed_keys_override = allowed_keys
        # P2 影子模式：只枚举 would-close 写日志，绝不提交（None=读 env）
        self._shadow_override = shadow
        # M-A2 受控注入缓存：env EVENT_VETO_CLOSE_INJECT_VIEW 未设→None（走真实 VetoState）
        self._injected_resolved = False
        self._injected_cache: dict | None = None
        self._recent: dict[str, datetime] = {}
        self._closed_registry: dict[str, dict] | None = None
        self._primed = False

    # ---------------------------------------------------------- 主入口

    def run_once(self, now: datetime | None = None) -> dict:
        moment = now or datetime.now(timezone.utc)
        if self._killed():
            return {"ok": True, "skipped": "kill_switch", "closed": 0}

        if str(os.getenv("EVENT_VETO_ENFORCE", "1")).lower() in DISABLED_ENV_VALUES:
            return {"ok": True, "skipped": "veto_disabled", "closed": 0}

        view = self._load_view(moment)
        injected = self._load_injected_view()
        if injected is not None:
            view = injected
        if not view.get("enforce"):
            return {
                "ok": True,
                "skipped": "not_enforcing",
                "reason": view.get("reason") or view.get("state"),
                "closed": 0,
            }

        hint = self._execution_hint()
        if hint and not bool(hint.get("close_allowed", True)):
            return {
                "ok": True,
                "skipped": "tighten_only",
                "reason": hint.get("reason") or "vol_linkage_insignificant",
                "closed": 0,
            }
        max_batch = self._effective_max_batch(hint)

        try:
            positions = self.ledger.list_domain_positions(domain=self.ledger_domain)
        except Exception as exc:  # noqa: BLE001 — 账本不可用 → 本轮不平
            self._alert("P1", f"29 事件门禁平仓读取持仓失败: {exc}", {"error": str(exc)})
            return {"ok": False, "error": f"ledger:{exc}", "closed": 0}

        module = _load_close_intent()
        if module is None:
            return {"ok": True, "skipped": "intent_unavailable", "closed": 0}

        if self._shadow_enabled():
            # 影子：忽略白名单，枚举"本会平哪些仓"，写独立日志后返回，绝不提交
            shadow_intents = module.enumerate_close_intents(
                view,
                positions,
                now=moment,
                max_batch=max_batch,
                max_notional_ratio=self.notional_ratio,
                hard_cap=self.hard_cap,
                max_adv_ratio=self.adv_ratio,
                adv_by_symbol=self._adv_map(positions),
                allowed_keys=None,
            )
            records = [self._write_shadow(intent, view, moment) for intent in shadow_intents]
            return {
                "ok": True,
                "shadow": True,
                "would_close": len(records),
                "intents": records,
            }

        intents = module.enumerate_close_intents(
            view,
            positions,
            now=moment,
            max_batch=max_batch,
            max_notional_ratio=self.notional_ratio,
            hard_cap=self.hard_cap,
            max_adv_ratio=self.adv_ratio,
            adv_by_symbol=self._adv_map(positions),
            allowed_keys=self._resolve_allowed_keys(),
        )
        self._prime_recent(moment)

        results: list[dict] = []
        closed = 0
        failed = 0
        for intent in intents:
            decision_id = str(intent.get("decision_id") or "")
            last = self._recent.get(decision_id)
            if last is not None and (moment - last).total_seconds() < self.idempotent_window_s:
                results.append({"decision_id": decision_id, "skipped": "idempotent"})
                continue
            if self._already_closed(intent):
                results.append({"decision_id": decision_id, "skipped": "already_closed"})
                continue
            self._recent[decision_id] = moment

            if not self._still_open(intent):
                # 提交前持仓已消失（被 SL/TP 或人工平掉）→ 记 closed_by_sl 并跳过（SPEC §6.9）
                self._write_audit(
                    {
                        "ts": moment.isoformat(),
                        "event": "closed_by_sl",
                        "symbol": intent.get("symbol"),
                        "pos_side": intent.get("pos_side"),
                        "decision_id": decision_id,
                    }
                )
                results.append({"decision_id": decision_id, "skipped": "closed_by_sl"})
                continue

            outcome = self._submit_with_retry(intent)
            if outcome["executed"]:
                closed += 1
                record = self._write_close(intent, outcome, moment)
                self._record_closed(intent, record)
                self._alert(
                    "P2",
                    f"29 事件门禁平仓成交: {intent['symbol']} {intent['pos_side']}",
                    {
                        "symbol": intent["symbol"],
                        "pos_side": intent["pos_side"],
                        "qty": intent.get("sz"),
                        "veto_strength": intent["payload"].get("veto_strength"),
                        "event_ids": intent["payload"].get("event_ids"),
                        "audit_id": intent["payload"].get("veto_audit_id"),
                        "close_px": record.get("close_px"),
                    },
                )
            else:
                failed += 1
                self._write_audit(
                    {
                        "ts": moment.isoformat(),
                        "event": "close_failed",
                        "symbol": intent.get("symbol"),
                        "pos_side": intent.get("pos_side"),
                        "qty": intent.get("sz"),
                        "decision_id": decision_id,
                        "attempts": outcome["attempts"],
                        "reason": outcome.get("reason"),
                        "reason_code": outcome.get("reason_code"),
                        "veto_audit_id": intent["payload"].get("veto_audit_id"),
                    }
                )
                self._alert(
                    "P1",
                    f"29 事件门禁平仓失败: {intent.get('symbol')} {intent.get('pos_side')}",
                    {
                        "symbol": intent.get("symbol"),
                        "pos_side": intent.get("pos_side"),
                        "decision_id": decision_id,
                        "reason": outcome.get("reason"),
                        "reason_code": outcome.get("reason_code"),
                    },
                )
            results.append(
                {
                    "decision_id": decision_id,
                    "symbol": intent.get("symbol"),
                    "executed": outcome["executed"],
                    "reason": outcome.get("reason"),
                }
            )

        return {
            "ok": failed == 0,
            "closed": closed,
            "failed": failed,
            "intents": len(intents),
            "results": results,
        }

    # ---------------------------------------------------------- 提交

    def _load_closed_registry(self) -> dict[str, dict]:
        """成功平仓注册表（容错读取；损坏 → 空表，不阻断平仓）。"""
        if self._closed_registry is not None:
            return self._closed_registry
        try:
            payload = json.loads(self.registry_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = {}
        entries = payload.get("closed") if isinstance(payload, dict) else {}
        self._closed_registry = entries if isinstance(entries, dict) else {}
        return self._closed_registry

    def _already_closed(self, intent: dict) -> bool:
        """同一决策/同一持仓已成功平过 → 跳过，避免账本未刷新时每 5min 重复下单+刷告警。

        仓位数量变大或开仓价变化 → 视为新仓，允许再次平仓。
        """
        decision_id = str(intent.get("decision_id") or "")
        entry = self._load_closed_registry().get(decision_id)
        if not isinstance(entry, dict):
            return False
        qty_now = _float_or_none(intent.get("sz"))
        qty_then = _float_or_none(entry.get("qty"))
        if qty_now is not None and qty_then is not None and qty_now > qty_then + 1e-9:
            return False
        before = intent.get("payload") if isinstance(intent.get("payload"), dict) else {}
        position = (
            before.get("position_before") if isinstance(before.get("position_before"), dict) else {}
        )
        px_now = _float_or_none(position.get("avg_entry"))
        px_then = _float_or_none(entry.get("entry_px"))
        if px_now is not None and px_then is not None and abs(px_now - px_then) > 1e-9:
            return False
        return True

    def _record_closed(self, intent: dict, record: dict) -> None:
        registry = self._load_closed_registry()
        decision_id = str(intent.get("decision_id") or "")
        if not decision_id:
            return
        payload = intent.get("payload") if isinstance(intent.get("payload"), dict) else {}
        registry[decision_id] = {
            "symbol": intent.get("symbol"),
            "pos_side": intent.get("pos_side"),
            "qty": record.get("qty"),
            "entry_px": record.get("entry_px"),
            "close_px": record.get("close_px"),
            "event_ids": payload.get("event_ids") or [],
            "audit_id": record.get("audit_id"),
            "closed_at": record.get("ts"),
        }
        if len(registry) > 5000:
            newest = sorted(
                registry.items(),
                key=lambda item: str((item[1] or {}).get("closed_at") or ""),
                reverse=True,
            )[:5000]
            registry.clear()
            registry.update(dict(newest))
        self._save_closed_registry()

    def _save_closed_registry(self) -> None:
        payload = {
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "closed": self._closed_registry or {},
        }
        try:
            self.registry_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.registry_path.with_name(self.registry_path.name + ".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.registry_path)
        except OSError:
            pass

    def _still_open(self, intent: dict) -> bool:
        """提交前复核持仓是否仍存在（避免 SL/TP 已平后重复下单）。"""
        try:
            positions = self.ledger.list_domain_positions(domain=self.ledger_domain)
        except Exception:  # noqa: BLE001 — 复核失败按仍在持处理，交给网关兜底
            return True
        symbol = str(intent.get("symbol") or "")
        pos_side = str(intent.get("pos_side") or "")
        for position in positions or []:
            if (
                str(position.get("inst_id") or "") == symbol
                and str(position.get("pos_side") or "").lower() == pos_side
                and float(position.get("qty") or 0.0) > 0
            ):
                return True
        return False

    def _submit_with_retry(self, intent: dict) -> dict:
        attempts = 0
        last: dict = {
            "executed": False,
            "reason": "not_submitted",
            "reason_code": "",
            "attempts": 0,
        }
        for attempt in range(2):
            attempts += 1
            self._cancel_sltp(intent)
            started = time.monotonic()
            try:
                result = self.gateway.submit(intent)
                executed = bool(getattr(result, "executed", False))
                reason = str(getattr(result, "reason", "") or "")
                reason_code = str(getattr(result, "reason_code", "") or "")
                order_result = getattr(result, "order_result", None)
            except Exception as exc:  # noqa: BLE001 — 提交异常按失败处理并重试
                executed = False
                reason = f"submit_exc:{exc}"
                reason_code = "SUBMIT_EXC"
                order_result = None
            last = {
                "executed": executed,
                "reason": reason,
                "reason_code": reason_code,
                "order_result": order_result,
                "attempts": attempts,
                "latency_ms": int((time.monotonic() - started) * 1000),
            }
            if executed:
                break
            if attempt == 0:
                try:
                    self.sleep_fn(self.retry_interval_s)
                except Exception:  # noqa: BLE001 — 测试注入的 sleep 失败不影响重试
                    pass
        return last

    def _cancel_sltp(self, intent: dict) -> None:
        """提交前撤销同标的 SL/TP 条件单，避免重复成交（SPEC §6 第 9 条）。"""
        fn = getattr(self.gateway, "cancel_algo_orders", None)
        if not callable(fn):
            return
        try:
            fn(intent.get("symbol"), source="29-event-gate")
        except Exception:  # noqa: BLE001 — 撤单失败不阻断平仓（拿不到订单号则跳过）
            pass

    def _adv_map(self, positions: list[dict]) -> dict[str, float]:
        """候选持仓的 ADV 名义额（按 inst_id 缓存；provider 缺失/异常 → 跳过）。"""
        out: dict[str, float] = {}
        for position in positions or []:
            symbol = str(position.get("inst_id") or position.get("symbol") or "")
            if not symbol:
                continue
            if symbol not in self._adv_cache:
                try:
                    self._adv_cache[symbol] = self.adv_provider(symbol)
                except Exception:  # noqa: BLE001 — ADV 不可用不阻断平仓（FAIL-OPEN）
                    self._adv_cache[symbol] = None
            value = self._adv_cache[symbol]
            if value is not None and value > 0:
                out[symbol] = float(value)
        return out

    # ---------------------------------------------------------- 落盘

    def _write_shadow(self, intent: dict, view: dict, moment: datetime) -> dict:
        """影子留痕：记录"本会平"的仓，不提交、不落正式 closes。"""
        payload = intent.get("payload") or {}
        before = payload.get("position_before") or {}
        elapsed_h = _float_or_none(payload.get("elapsed_h"))
        record = {
            "ts": moment.isoformat(),
            "shadow": True,
            "symbol": intent.get("symbol"),
            "pos_side": intent.get("pos_side"),
            "qty": intent.get("sz"),
            "entry_px": before.get("avg_entry"),
            "asset_class": payload.get("asset_class"),
            "event_id": (payload.get("event_ids") or [None])[0],
            "veto_strength": payload.get("veto_strength"),
            # G-12：半衰期标定留痕（事件距平仓小时数 + 事件时刻）
            "elapsed_h": elapsed_h,
            "event_time": self._event_time_iso(moment, elapsed_h),
            "decision_id": intent.get("decision_id"),
            "reason": intent.get("reason"),
            "audit_id": payload.get("veto_audit_id") or view.get("audit_id"),
        }
        self._append_jsonl(self.shadow_path, record)
        return record

    def _write_close(self, intent: dict, outcome: dict, moment: datetime) -> dict:
        payload = intent.get("payload") or {}
        before = payload.get("position_before") or {}
        order_result = outcome.get("order_result") or {}
        elapsed_h = _float_or_none(payload.get("elapsed_h"))
        record = {
            "ts": moment.isoformat(),
            "symbol": intent.get("symbol"),
            "pos_side": intent.get("pos_side"),
            "qty": intent.get("sz"),
            "entry_px": before.get("avg_entry"),
            "close_px": self._close_px(order_result),
            "event_id": (payload.get("event_ids") or [None])[0],
            "veto_strength": payload.get("veto_strength"),
            # G-12：半衰期标定留痕（事件距平仓小时数 + 事件时刻）
            "elapsed_h": elapsed_h,
            "event_time": self._event_time_iso(moment, elapsed_h),
            "component": payload.get("component"),
            # G-05：vol/linkage 执行留痕（回放底座）
            "cap_round": payload.get("cap_round"),
            "tranche": payload.get("tranche", 1),
            "vol_state_id": payload.get("vol_state_id"),
            "linkage_id": payload.get("linkage_id"),
            "beta": payload.get("beta"),
            "rho": payload.get("rho"),
            "reason": intent.get("reason"),
            "audit_id": payload.get("veto_audit_id"),
            "decision_id": intent.get("decision_id"),
            "latency_ms": outcome.get("latency_ms"),
            "order_result": order_result,
            # 事后评估字段：由离线任务回填（SPEC §6 第 8 条）
            "px_1h_later": None,
            "px_4h_later": None,
            "px_24h_later": None,
            "would_be_pnl": None,
        }
        self._append_jsonl(self.closes_path, record)
        return record

    @staticmethod
    def _event_time_iso(moment: datetime, elapsed_h: float | None) -> str | None:
        """由「距离事件小时数」反推事件时刻（标定需要事件时间轴）。"""
        if elapsed_h is None or elapsed_h < 0:
            return None
        try:
            return (moment - timedelta(hours=float(elapsed_h))).isoformat()
        except (TypeError, ValueError, OverflowError):
            return None

    @staticmethod
    def _close_px(order_result: dict) -> float | None:
        for key in ("avg_px", "avgPx", "fillPx", "fill_px", "px", "price"):
            value = order_result.get(key)
            if value not in (None, ""):
                try:
                    return float(value)
                except (TypeError, ValueError):
                    continue
        return None

    def _write_audit(self, record: dict) -> None:
        self._append_jsonl(self.audit_path, record)

    @staticmethod
    def _append_jsonl(path: Path, record: dict) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass  # 留痕失败不阻断主流程（FAIL-OPEN）

    def _prime_recent(self, moment: datetime) -> None:
        """进程重启后从 closes 尾部恢复 5min 幂等窗口。"""
        if self._primed:
            return
        self._primed = True
        for line in _tail_lines(self.closes_path):
            try:
                record = json.loads(line)
            except ValueError:
                continue
            decision_id = str(record.get("decision_id") or "")
            if not decision_id:
                continue
            try:
                closed_at = datetime.fromisoformat(str(record.get("ts")).replace("Z", "+00:00"))
            except (TypeError, ValueError):
                continue
            if closed_at.tzinfo is None:
                closed_at = closed_at.replace(tzinfo=timezone.utc)
            if (moment - closed_at).total_seconds() < self.idempotent_window_s:
                self._recent.setdefault(decision_id, closed_at)

    # ---------------------------------------------------------- 开关/告警

    def _killed(self) -> bool:
        if os.getenv("29_EVENT_GATE_KILL") == "1":
            return True
        return KILL_FILE.exists()

    def _resolve_allowed_keys(self) -> set[str] | None:
        """H4 白名单解析（SPEC §4.2）。

        优先级：构造器显式覆盖 > env。
        - 覆盖非 None → 用覆盖值（测试/注入优先）；
        - env ``EVENT_VETO_CLOSE_WHITELIST`` 未设置 → None（生产：不过滤，全量 50-NN 逆向仓）；
        - env 设置（含空串）→ 逗号分隔 ``inst_id:pos_side`` 解析为集合；
          空串 → 空集合 → 零平仓（灰度武装前的安全默认）。
        """
        if self._allowed_keys_override is not None:
            return set(self._allowed_keys_override)
        raw = os.getenv("EVENT_VETO_CLOSE_WHITELIST")
        if raw is None:
            return None
        return {part.strip() for part in raw.split(",") if part.strip()}

    def _shadow_enabled(self) -> bool:
        """P2 影子模式：构造器覆盖优先，其次 env ``EVENT_VETO_CLOSE_SHADOW``。"""
        if self._shadow_override is not None:
            return bool(self._shadow_override)
        return str(os.getenv("EVENT_VETO_CLOSE_SHADOW", "0")).lower() not in DISABLED_ENV_VALUES

    def _load_injected_view(self) -> dict | None:
        """M-A2 受控注入（SPEC §4.2 末注）。

        env ``EVENT_VETO_CLOSE_INJECT_VIEW`` 指向一个 JSON 文件时，返回该 dict 作为
        平仓 view，**完全替代**真实 VetoState（含 execution_hint），用于驱动 L/S/N 用例
        而不污染生产判定路径（29 gate timer 仍每 60s 写真实 VetoState）。
        未设置 / 文件缺失 / 损坏 / 非 dict → None → 走真实 VetoState，生产零影响。
        """
        if self._injected_resolved:
            return self._injected_cache
        self._injected_resolved = True
        path = os.getenv("EVENT_VETO_CLOSE_INJECT_VIEW")
        result: dict | None = None
        if path:
            try:
                data = json.loads(Path(path).read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    result = data
            except (OSError, ValueError):
                result = None
        self._injected_cache = result
        return result

    def _execution_hint(self) -> dict:
        """读取 execution_hint（P1-11 节奏约束）；缺失/损坏 → {}。

        注入优先：env EVENT_VETO_CLOSE_INJECT_VIEW 生效时，完全采用注入 view 的
        execution_hint（缺失 → {}，不回退真实文件，保持「注入完全替代真实态」语义）。
        """
        injected = self._load_injected_view()
        if injected is not None:
            hint = injected.get("execution_hint")
            return hint if isinstance(hint, dict) else {}
        try:
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        hint = payload.get("execution_hint") if isinstance(payload, dict) else None
        return hint if isinstance(hint, dict) else {}

    def _effective_max_batch(self, hint: dict) -> int:
        """hint 只能收紧、不能放大单轮平仓上限。"""
        limit = self.max_batch
        raw = hint.get("close_batch_max") if isinstance(hint, dict) else None
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return limit
        return min(limit, value) if value >= 0 else limit

    def _load_view(self, moment: datetime) -> dict:
        try:
            import event_veto  # noqa: PLC0415

            return event_veto.load_view(self.state_path, now=moment)
        except Exception:  # noqa: BLE001 — 消费异常 → 本轮不执行
            return {"enforce": False, "reason": "view_error"}

    def _alert(self, level: str, message: str, details: dict) -> None:
        if self.alert_fn is None:
            return
        try:
            self.alert_fn(level, message, details)
        except Exception:  # noqa: BLE001 — 告警失败不影响平仓
            pass


# ---------------------------------------------------------------- CLI


def _build_runtime() -> tuple[Any, Any]:
    """构造真实执行栈（凭证必需）；凭证缺失直接抛错，避免"假平仓"。"""
    from credentials import load_okx_config  # noqa: PLC0415
    from executors.okx_client import OKXSimulatedClient  # noqa: PLC0415
    from position_ledger import PositionLedger  # noqa: PLC0415
    from trade_execution_gateway import TradeExecutionGateway  # noqa: PLC0415

    cfg = load_okx_config()
    if not cfg or not cfg.get("api_key"):
        raise RuntimeError("缺少 OKX 凭证（22 credentials.load_okx_config 为空）")
    raw = OKXSimulatedClient(cfg)
    ledger = PositionLedger()
    gateway = TradeExecutionGateway(okx_client=raw, ledger=ledger)
    return gateway, ledger


def main(argv: list[str] | None = None) -> int:
    import argparse  # noqa: PLC0415

    parser = argparse.ArgumentParser(description="29 事件门禁平仓执行器")
    parser.add_argument("--once", action="store_true", help="执行一轮后退出")
    parser.add_argument("--loop", action="store_true", help="按 interval 循环执行")
    parser.add_argument("--interval", type=int, default=60, help="循环间隔秒（默认 60）")
    parser.add_argument("--live", action="store_true", help="真正提交订单；默认只打印待平意图")
    parser.add_argument(
        "--shadow",
        action="store_true",
        help="影子：枚举 would-close 写日志，绝不提交（优先于 --live）",
    )
    args = parser.parse_args(argv)

    if args.shadow:
        from position_ledger import PositionLedger  # noqa: PLC0415

        executor = EventVetoCloseExecutor(None, PositionLedger(), shadow=True)
        print(json.dumps(executor.run_once(), ensure_ascii=False))
        return 0

    if not args.live:
        # 演练：只读状态与持仓，打印会平哪些仓，不触碰网关
        from position_ledger import PositionLedger  # noqa: PLC0415

        probe = EventVetoCloseExecutor(None, None)
        view = probe._load_view(datetime.now(timezone.utc))
        module = _load_close_intent()
        positions = PositionLedger().list_domain_positions(domain="50")
        intents = (
            module.enumerate_close_intents(
                view, positions, allowed_keys=probe._resolve_allowed_keys()
            )
            if module
            else []
        )
        print(
            json.dumps(
                {"enforce": view.get("enforce"), "intents": intents}, ensure_ascii=False, indent=2
            )
        )
        return 0

    gateway, ledger = _build_runtime()
    executor = EventVetoCloseExecutor(gateway, ledger)

    def _tick() -> dict:
        summary = executor.run_once()
        print(json.dumps(summary, ensure_ascii=False))
        return summary

    if args.loop:
        while True:
            _tick()
            time.sleep(max(1, args.interval))
    _tick()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
