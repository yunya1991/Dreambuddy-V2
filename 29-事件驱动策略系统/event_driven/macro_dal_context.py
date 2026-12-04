"""macro_dal_context — 宏观推理链的默认数据上下文（FedWatch 概率变化 / 实际利率 / 通胀预期）。

SPEC: docs/SPEC-29宏观日历预期门禁-v0.1.md §4.2、M9（v0.2）
M-A1：把「政策利率预期」这一中介变量接入 ``MacroEventSource``，替换空调用。

数据源（19 DAL ``mm_metrics``，只读）：
    * ``sub_category='fedwatch'``，metric ∈ {hike_prob, cut_prob, hold_prob, effr}，值域 0–1
    * ``sub_category='DFII10' / 'T10YIE'``，metric='value'（%）

口径：
    * ``prob_change_7d = Δhike_prob − Δcut_prob``（基线 = 7 天前最近点）。
      正 = 紧缩预期升温（利空风险资产），负 = 宽松预期升温。加息/降息周期通用。
    * 基线跨度 < ``min_baseline_h``（默认 24h）时**不产出概率变化**
      （历史不足不得伪造趋势，由推理链转入低置信）。
    * ``dfii10_delta_5d_bp = (最新 − 5 天前最近点) × 100``。
    * 新鲜度：fedwatch 陈旧（>3h）→ ``degraded=True``（主证据失效，tighten_only）；
      FRED 陈旧 → 仅 ``dfii10_stale=True``、不提供确认值（不单独降级整轨，见 SPEC §7.1 细化）。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from .macro_calendar_source import default_dal_db_path

__all__ = ["MacroDalContext"]


class MacroDalContext:
    def __init__(
        self,
        db_path: str | Path | None = None,
        *,
        prob_max_age_h: float = 3.0,
        fred_max_age_h: float = 48.0,
        prob_baseline_days: float = 7.0,
        rate_baseline_days: float = 5.0,
        min_baseline_h: float = 24.0,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.db_path = Path(db_path) if db_path else default_dal_db_path()
        self.prob_max_age_h = float(prob_max_age_h)
        self.fred_max_age_h = float(fred_max_age_h)
        self.prob_baseline_days = float(prob_baseline_days)
        self.rate_baseline_days = float(rate_baseline_days)
        self.min_baseline_h = float(min_baseline_h)
        self.now_fn = now_fn or (lambda: datetime.now(timezone.utc))

    # ---------------------------------------------------------- 底层读取
    def _series(
        self, sub_category: str, metric_name: str, since: datetime
    ) -> list[tuple[float, float]]:
        if not self.db_path.is_file():
            return []
        try:
            conn = sqlite3.connect(f"file:{self.db_path.as_posix()}?mode=ro", uri=True)
            try:
                rows = conn.execute(
                    "SELECT timestamp, metric_value FROM mm_metrics "
                    "WHERE sub_category=? AND metric_name=? AND timestamp>=? "
                    "ORDER BY timestamp",
                    (sub_category, metric_name, int(since.timestamp())),
                ).fetchall()
            finally:
                conn.close()
        except sqlite3.Error:
            return []
        return [(float(ts), float(val)) for ts, val in rows if val is not None]

    @staticmethod
    def _baseline(points: list[tuple[float, float]], latest_ts: float, days: float):
        """基线 = days 天前最近点；无则取最早点（由调用方检查跨度）。"""
        if not points:
            return None
        target = latest_ts - days * 86400.0
        before = [p for p in points if p[0] <= target]
        return before[-1] if before else points[0]

    # ---------------------------------------------------------- 主入口
    def __call__(self, release=None, phase: str = "") -> dict:
        now = self.now_fn()
        now_ts = now.timestamp()
        out: dict = {"context_as_of": now.isoformat()}
        since = now - timedelta(days=max(self.prob_baseline_days, self.rate_baseline_days) + 45)

        hikes = self._series("fedwatch", "hike_prob", since)
        cuts = self._series("fedwatch", "cut_prob", since)
        latest_ts = max([p[0] for p in hikes + cuts], default=0.0)
        if latest_ts:
            age_h = (now_ts - latest_ts) / 3600.0
            out["fedwatch_age_h"] = round(age_h, 2)
            if age_h > self.prob_max_age_h:
                out["degraded"] = True  # 主证据失效：FAIL-OPEN（tighten_only）
                out["degraded_reason"] = "fedwatch_stale"
                return out
            change, span_h = self._prob_change(hikes, cuts, latest_ts)
            out["prob_baseline_span_h"] = round(span_h, 1)
            if change is not None and span_h >= self.min_baseline_h:
                out["prob_change_7d"] = round(change, 4)
            else:
                out["prob_history_short"] = True  # 历史不足 → 推理链保持低置信
                out["prob_change_7d"] = 0.0
            if hikes:
                out["hike_prob"] = self._norm(hikes[-1][1])
            if cuts:
                out["cut_prob"] = self._norm(cuts[-1][1])

        dfii = self._series("DFII10", "value", since)
        if dfii:
            age_h = (now_ts - dfii[-1][0]) / 3600.0
            if age_h > self.fred_max_age_h:
                out["dfii10_stale"] = True  # 不用陈旧利率做方向确认
            else:
                out["dfii10"] = dfii[-1][1]
                base = self._baseline(dfii, dfii[-1][0], self.rate_baseline_days)
                if base and (dfii[-1][0] - base[0]) >= self.min_baseline_h * 3600.0:
                    out["dfii10_delta_5d_bp"] = round((dfii[-1][1] - base[1]) * 100.0, 2)
        t10yie = self._series("T10YIE", "value", since)
        if t10yie and (now_ts - t10yie[-1][0]) / 3600.0 <= self.fred_max_age_h:
            out["t10yie"] = t10yie[-1][1]
        return out

    @staticmethod
    def _norm(value: float) -> float:
        """概率归一到 0–1（兼容百分制历史数据）。"""
        return value / 100.0 if value > 1.5 else value

    def _prob_change(self, hikes, cuts, latest_ts):
        """返回 (Δhike − Δcut, 基线跨度小时)；任一侧缺数据则只用另一侧。"""
        changes: list[float] = []
        spans: list[float] = []
        for series, sign in ((hikes, 1.0), (cuts, -1.0)):
            if not series:
                continue
            base = self._baseline(series, latest_ts, self.prob_baseline_days)
            if base is None:
                continue
            changes.append(sign * (self._norm(series[-1][1]) - self._norm(base[1])))
            spans.append((series[-1][0] - base[0]) / 3600.0)
        if not changes:
            return None, 0.0
        return sum(changes), max(spans)
