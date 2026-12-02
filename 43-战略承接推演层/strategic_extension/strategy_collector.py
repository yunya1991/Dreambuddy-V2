# -*- coding: utf-8 -*-
"""43 法维类级证据采集（E3）。

按资产类采集一次（由 `EvidenceProvider` 显式复制到逐币）：
- 策略登记：23 组合库 `strategy_combinations/library.json`（真实登记；49/11 无产物时以
  该库为准，`implemented_strategies` 取去重后的 strategy_type/combo_id）。
- 回测摘要：23 `soft_vote_backtest_report.json` 的 baseline win_rate / max_drawdown，
  样本数取各标的 trades 合计（不足 30 由契约层判默认）。
- 复盘/退役：`evolution_snapshots.json` 存在即视为有复盘；组合库中
  ess < 0.5 且 n_samples < 30（与 23 `GeneTieredStorage.classify` 的 L2 淘汰口径一致）
  或显式 status/tier=retired 视为发生退役。

只读；缺失一律不写值（不猜 0/False 为真值，False 只在有真实产物时写出）。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

_REPO_ROOT = Path(__file__).resolve().parents[2]
GENE_DATA_DIR = _REPO_ROOT / "23-四层闭环自进化交易架构" / "dreambuddy_evolution" / "gene_data"
DEFAULT_LIBRARY = GENE_DATA_DIR / "strategy_combinations" / "library.json"
DEFAULT_BACKTEST_REPORT = GENE_DATA_DIR / "soft_vote_backtest_report.json"
DEFAULT_SNAPSHOTS = GENE_DATA_DIR / "evolution_snapshots.json"

# 契约 source_id（与 config/macro_evidence_sources.json 完全一致；与实际文件路径解耦）
LIBRARY_SOURCE = (
    "23-四层闭环自进化交易架构/dreambuddy_evolution/gene_data/" "strategy_combinations/library.json"
)
BACKTEST_SOURCE = (
    "23-四层闭环自进化交易架构/dreambuddy_evolution/gene_data/" "soft_vote_backtest_report.json"
)
REVIEW_SOURCE = "23-四层闭环自进化交易架构/dreambuddy_evolution/gene_data"

_RETIRED_ESS = 0.5
_RETIRED_SAMPLES = 30


def _read_json_any(path: Path) -> Any:
    try:
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _mtime_iso(path: Path) -> Optional[str]:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()
    except Exception:  # noqa: BLE001
        return None


def _is_retired(combo: Dict[str, Any]) -> bool:
    tier = str(combo.get("tier") or combo.get("status") or "").strip().lower()
    if tier == "retired":
        return True
    ess = combo.get("ess")
    n_samples = combo.get("n_samples")
    if isinstance(ess, bool) or not isinstance(ess, (int, float)):
        return False
    if isinstance(n_samples, bool) or not isinstance(n_samples, int):
        return False
    return ess < _RETIRED_ESS and n_samples < _RETIRED_SAMPLES


class StrategyEvidenceCollector:
    """法维类级采集器（只读、路径可注入）。"""

    def __init__(
        self,
        library_path: Optional[Path] = None,
        backtest_report_path: Optional[Path] = None,
        snapshots_path: Optional[Path] = None,
        now: Optional[datetime] = None,
    ) -> None:
        self.library_path = Path(library_path or DEFAULT_LIBRARY)
        self.backtest_report_path = Path(backtest_report_path or DEFAULT_BACKTEST_REPORT)
        self.snapshots_path = Path(snapshots_path or DEFAULT_SNAPSHOTS)
        self.now = now or datetime.now(timezone.utc)

    def collect(self) -> Dict[str, Any]:
        payloads: Dict[str, Dict[str, Any]] = {}
        library = self._library()
        library_payload = self._library_payload(library)
        if library_payload:
            payloads[LIBRARY_SOURCE] = library_payload
        backtest_payload = self._backtest_payload()
        if backtest_payload:
            payloads[BACKTEST_SOURCE] = backtest_payload
        review_payload = self._review_payload(library)
        if review_payload:
            payloads[REVIEW_SOURCE] = review_payload
        return {"source_payloads": payloads}

    def _library(self):
        data = _read_json_any(self.library_path)
        if isinstance(data, dict):
            data = data.get("combinations") or data.get("combos") or []
        return data if isinstance(data, list) else []

    def _library_payload(self, library) -> Optional[Dict[str, Any]]:
        if not library:
            return None
        implemented = []
        seen = set()
        for combo in library:
            if not isinstance(combo, dict):
                continue
            meta = combo.get("meta") if isinstance(combo.get("meta"), dict) else {}
            name = meta.get("strategy_type") or combo.get("combo_id")
            if name and name not in seen:
                seen.add(name)
                implemented.append(str(name))
        if not implemented:
            return None
        return {
            "values": {"implemented_strategies": implemented},
            "as_of": _mtime_iso(self.library_path) or self.now.isoformat(),
            "samples": len(implemented),
        }

    def _backtest_payload(self) -> Optional[Dict[str, Any]]:
        report = _read_json_any(self.backtest_report_path)
        if not isinstance(report, dict):
            return None
        results = report.get("results") if isinstance(report.get("results"), dict) else {}
        dds, wrs, trades = [], [], 0
        for item in results.values():
            if not isinstance(item, dict):
                continue
            baseline = item.get("baseline") if isinstance(item.get("baseline"), dict) else {}
            if isinstance(baseline.get("max_drawdown"), (int, float)):
                dds.append(float(baseline["max_drawdown"]))
            if isinstance(baseline.get("win_rate"), (int, float)):
                wrs.append(float(baseline["win_rate"]))
            if isinstance(item.get("trades"), int):
                trades += int(item["trades"])
        if not dds and not wrs:
            return None
        metrics: Dict[str, float] = {}
        if dds:
            metrics["max_drawdown"] = round(sum(dds) / len(dds), 4)
        if wrs:
            metrics["win_rate"] = round(sum(wrs) / len(wrs), 4)
        return {
            "values": {"backtest_metrics": metrics},
            "as_of": _mtime_iso(self.backtest_report_path) or self.now.isoformat(),
            "samples": trades,
        }

    def _review_payload(self, library) -> Optional[Dict[str, Any]]:
        snapshots = _read_json_any(self.snapshots_path)
        has_review = bool(snapshots)
        retired = any(_is_retired(c) for c in library if isinstance(c, dict))
        if not has_review and not library:
            return None
        stamps = [_mtime_iso(p) for p in (self.snapshots_path, self.library_path) if p.exists()]
        as_of = max([s for s in stamps if s], default=self.now.isoformat())
        values: Dict[str, Any] = {"has_review_cycle": has_review}
        if library:
            values["has_strategy_retirement"] = retired
        return {"values": values, "as_of": as_of, "samples": 1}
