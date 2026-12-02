# -*- coding: utf-8 -*-
"""43 将维类级证据采集（E2）。

按资产类采集一次，由 `EvidenceProvider` 显式复制到逐币 `system_state`：
- 11 绩效：最新 `daily_summary_*.json` 的 overall.win_rate / profit_factor；
  样本数（total_trades）作为 `samples` 交给契约层做最小样本门槛，0/小样本不注入。
- 13 风控：risk_trading.json 的 gate 规则；仓位上限由并发仓位数推导
  `position_pct = 1 / max_concurrent_positions`（真实配置，不猜）；止损规则由
  exit 配置/规则文件的实际存在决定。
- 22 运行模式：venue / EVOLUTION_SIGNAL_MODE → auto_execute（live 才为 True）。

只读；任何文件缺失 fail-open 为缺失（不写 0、不写 50）。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATS_DIR = _REPO_ROOT / "11-易经推理系统" / ".workbuddy" / "memory_l4" / "stats"
DEFAULT_RISK_CONFIG = _REPO_ROOT / "13-通用风控模块" / "config" / "risk_trading.json"
DEFAULT_EXIT_RULES = _REPO_ROOT / "13-通用风控模块" / "rules" / "exit_rules.py"
DEFAULT_MODE_CONFIG = _REPO_ROOT / "22-执行引擎中心" / "x1_paper_config.json"
DEFAULT_EXIT_CONFIG = _REPO_ROOT / "13-通用风控模块" / "config" / "exit.json"

DAILY_SOURCE = "11-易经推理系统/runtime/daily_summary.json"
RISK_SOURCE = "13-通用风控模块/config/risk_trading.json"
EXIT_SOURCE = "13-通用风控模块/config/exit.json"
MODE_SOURCE = "22-执行引擎中心/runtime"

_MIN_SAMPLES_FIELD = "total_trades"
_VALID_MODES = ("live", "paper", "shadow")


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        if not path.exists():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _mtime_iso(path: Path) -> Optional[str]:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()
    except Exception:  # noqa: BLE001
        return None


def _find_stop_loss(node: Any) -> bool:
    if isinstance(node, dict):
        if "stop_loss_barrier" in node:
            return True
        return any(_find_stop_loss(v) for v in node.values())
    if isinstance(node, list):
        return any(_find_stop_loss(v) for v in node)
    return False


class SystemEvidenceCollector:
    """将维类级采集器（只读、依赖可注入）。"""

    def __init__(
        self,
        stats_dir: Optional[Path] = None,
        risk_config_path: Optional[Path] = None,
        exit_rules_path: Optional[Path] = None,
        mode_config_path: Optional[Path] = None,
        exit_config_path: Optional[Path] = None,
        mode: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> None:
        self.stats_dir = Path(stats_dir or DEFAULT_STATS_DIR)
        self.risk_config_path = Path(risk_config_path or DEFAULT_RISK_CONFIG)
        self.exit_rules_path = Path(exit_rules_path or DEFAULT_EXIT_RULES)
        self.mode_config_path = Path(mode_config_path or DEFAULT_MODE_CONFIG)
        self.exit_config_path = Path(exit_config_path or DEFAULT_EXIT_CONFIG)
        self.mode = mode
        self.now = now or datetime.now(timezone.utc)

    def collect(self) -> Dict[str, Any]:
        payloads: Dict[str, Dict[str, Any]] = {}
        daily = self._daily_payload()
        if daily:
            payloads[DAILY_SOURCE] = daily
        risk = self._risk_payload()
        if risk:
            payloads[RISK_SOURCE] = risk
        exit_payload = self._exit_payload()
        if exit_payload:
            payloads[EXIT_SOURCE] = exit_payload
        mode = self._mode_payload()
        if mode:
            payloads[MODE_SOURCE] = mode
        return {"source_payloads": payloads}

    def _daily_payload(self) -> Optional[Dict[str, Any]]:
        try:
            files = sorted(self.stats_dir.glob("daily_summary_*.json"))
        except Exception:  # noqa: BLE001
            return None
        if not files:
            return None
        data = _read_json(files[-1])
        overall = data.get("overall") if isinstance(data.get("overall"), dict) else {}
        values = {
            k: overall[k] for k in ("win_rate", "profit_factor") if overall.get(k) is not None
        }
        if not values:
            return None
        return {
            "values": values,
            "as_of": data.get("generated_at") or _mtime_iso(files[-1]),
            "samples": int(overall.get(_MIN_SAMPLES_FIELD) or 0),
        }

    def _risk_payload(self) -> Optional[Dict[str, Any]]:
        cfg = _read_json(self.risk_config_path)
        if not cfg:
            return None
        gate = cfg.get("gate") if isinstance(cfg.get("gate"), dict) else {}
        values: Dict[str, Any] = {
            "risk_rules": {
                "drawdown_limit": "daily_drawdown_circuit_breaker" in gate,
                "position_cap": "concurrent_position_limit" in gate,
                "leverage_cap": "leverage_cap_check" in gate,
                "consecutive_losses": "consecutive_losses_limit" in gate,
            }
        }
        limit = (gate.get("concurrent_position_limit") or {}).get("max_concurrent_positions")
        try:
            limit_val = float(limit)
        except (TypeError, ValueError):
            limit_val = 0.0
        if limit_val > 0:
            values["position_pct"] = round(1.0 / limit_val, 4)
        return {
            "values": values,
            "as_of": _mtime_iso(self.risk_config_path) or self.now.isoformat(),
            "samples": 1,
        }

    def _exit_payload(self) -> Optional[Dict[str, Any]]:
        cfg = _read_json(self.exit_config_path)
        if cfg:
            has_stop = _find_stop_loss(cfg)
            as_of = _mtime_iso(self.exit_config_path)
        elif self.exit_rules_path.exists():
            try:
                has_stop = "stop_loss_barrier" in self.exit_rules_path.read_text(encoding="utf-8")
            except Exception:  # noqa: BLE001
                return None
            as_of = _mtime_iso(self.exit_rules_path)
        else:
            return None
        return {
            "values": {"has_stop_loss": has_stop},
            "as_of": as_of or self.now.isoformat(),
            "samples": 1,
        }

    def _mode_payload(self) -> Optional[Dict[str, Any]]:
        cfg = _read_json(self.mode_config_path)
        mode = self.mode or os.environ.get("EVOLUTION_SIGNAL_MODE")
        if not mode:
            venue = cfg.get("venue") if isinstance(cfg, dict) else None
            mode = venue
        if not mode:
            return None
        mode_val = str(mode).strip().lower()
        if mode_val not in _VALID_MODES:
            return None
        return {
            "values": {"auto_execute": mode_val == "live"},
            "as_of": _mtime_iso(self.mode_config_path) or self.now.isoformat(),
            "samples": 1,
        }
