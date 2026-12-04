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
import statistics
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from .macro_calendar_source import default_dal_db_path

__all__ = ["MacroDalContext"]

# 宏观事件类型 → mm_metrics 指标前缀（ForexFactory 回填口径，按市场头条优先）
_EVENT_INDICATORS: dict[str, tuple[str, ...]] = {
    "nfp": ("nfp",),
    "cpi": ("cpi_yy", "cpi_mm"),
    "ppi": ("ppi_yy", "ppi_mm"),
}
_SIGMA_WINDOW = 12  # 最近 12 次发布
_MIN_SIGMA_SAMPLES = 3  # 少于 3 次不算 σ（不足以标准化）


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
        # B 阶段语义字段（fail-open：缺数据则不注入，推理链回退原 surprise_z 逻辑）
        self._inject_semantic(release, out, now)
        # 事后重定价：actual 只在公布后消费（H8），σ 用历史 surprise 标准化
        if release is not None and str(phase) in (
            "release",
            "press_conf",
            "repricing",
            "post_event",
        ):
            self._add_post_event(release, out)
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

    # ---------------------------------------------------------- B 阶段语义字段
    def _inject_semantic(self, release, out: dict, now: datetime) -> None:
        """按 event_type 从 mm_metrics 注入语义字段（fail-open：缺数据不注入）。

        对应推理链可选分支：初请 4w 拐点 / JOLTS 离职率 / 流动性通道 / NFP 供给改善。
        字段缺失时推理链自动回退原 surprise_z 逻辑，零回归。
        """
        et = str(getattr(release, "event_type", "") or "").lower() if release else ""
        if not et:
            return
        since = now - timedelta(days=400)
        if et == "jobless_claims":
            avg, prev_avg = self._rolling_mean("ICSA", 4, since)
            if avg is not None:
                out["claims_4w_avg"] = round(avg, 1)
            if prev_avg is not None:
                out["claims_4w_avg_prev"] = round(prev_avg, 1)
        elif et == "jolts":
            self._inject_pair(out, "JTSQUR", since, "quit_rate", "quit_rate_prev")
        elif et == "tga":
            self._inject_pair(out, "WTREGEN", since, "tga_balance", "tga_balance_prev")
        elif et == "rrp":
            self._inject_pair(out, "RRPONTSYD", since, "rrp_balance", "rrp_balance_prev")
        elif et == "retail_sales":
            self._inject_retail(out, since)
        elif et == "gdp":
            self._inject_gdp(out, since, release)
        elif et == "boj":
            self._inject_pair(
                out, "IRSTCI01JPM156N", since, "boj_policy_rate", "boj_policy_rate_prev"
            )
        elif et == "ecb":
            self._inject_pair(out, "ECBDFR", since, "ecb_deposit_rate", "ecb_deposit_rate_prev")
        elif et in ("qra", "auction"):
            self._inject_pair(out, "WALCL", since, "walcl", "walcl_prev")
            self._inject_pair(out, "WTREGEN", since, "tga_balance", "tga_balance_prev")
            self._inject_pair(out, "RRPONTSYD", since, "rrp_balance", "rrp_balance_prev")
            # 拍卖尾差 / 投标倍数（Treasury TA_WS，source=treasury）
            self._inject_pair(
                out,
                "treasury_auction",
                since,
                "auction_tail_bp",
                "auction_tail_bp_prev",
                metric_name="tail_bp",
            )
            self._inject_latest(
                out, "treasury_auction", since, "auction_bid_to_cover", metric_name="bid_to_cover"
            )
        elif et == "nfp":
            self._inject_pair(out, "UNRATE", since, "unemployment_rate", "unemployment_rate_prev")
            self._inject_pair(
                out, "CIVPART", since, "participation_rate", "participation_rate_prev"
            )

    # ----- batch-2 语义注入：零售 / GDP -----
    def _inject_retail(self, out: dict, since: datetime) -> None:
        """RSAFS 总量 + RSXFS 控制组环比；实际环比 = 控制组环比 − CPI 环比（缺 CPI 不注入）。"""
        rsafs_l, rsafs_p = self._last_two("RSAFS", "value", since)
        if rsafs_l is not None:
            out["retail_headline"] = rsafs_l
        headline_mom = self._mom_pct(rsafs_l, rsafs_p)
        if headline_mom is not None:
            out["retail_headline_mom"] = headline_mom
        rsxfs_l, rsxfs_p = self._last_two("RSXFS", "value", since)
        cg_mom = self._mom_pct(rsxfs_l, rsxfs_p)
        if cg_mom is not None:
            out["retail_control_group_mom"] = cg_mom
            if rsxfs_l is not None:
                out["retail_control_group"] = rsxfs_l
            cpi_l, cpi_p = self._last_two("CPIAUCSL", "value", since)
            cpi_mom = self._mom_pct(cpi_l, cpi_p)
            if cpi_mom is not None:
                out["retail_real_mom"] = round(cg_mom - cpi_mom, 4)

    def _inject_gdp(self, out: dict, since: datetime, release) -> None:
        """GDPC1/PCEC 年化环比；轮次由 release_at 距参考季末天数派生（无 release_at 则不注入）。"""
        gdp_l, gdp_p = self._last_two("GDPC1", "value", since)
        gdp_g = self._qoq_annualized(gdp_l, gdp_p)
        if gdp_g is not None:
            out["gdp_growth_pct"] = gdp_g
        cons_l, cons_p = self._last_two("PCEC", "value", since)
        cons_g = self._qoq_annualized(cons_l, cons_p)
        if cons_g is not None:
            out["gdp_consumption_pct"] = cons_g
        rnd = self._gdp_estimate_round(release)
        if rnd:
            out["gdp_estimate_round"] = rnd

    @staticmethod
    def _gdp_estimate_round(release) -> str | None:
        release_at = getattr(release, "release_at", None)
        if release_at is None:
            return None
        year, month = release_at.year, release_at.month
        q = (month - 1) // 3  # 0 → 上年 Q4；1→Q1 … 3→Q3
        if q == 0:
            ref_year, ref_q = year - 1, 4
        else:
            ref_year, ref_q = year, q
        end_month = ref_q * 3  # 3 / 6 / 9 / 12
        last_day = 31 if end_month in (3, 12) else 30
        tz = getattr(release_at, "tzinfo", None)
        q_end = datetime(ref_year, end_month, last_day, tzinfo=tz)
        days = (release_at - q_end).total_seconds() / 86400.0
        if days <= 40:
            return "advance"
        if days <= 70:
            return "second"
        return "third"

    # ----- 底层注入 helper（fail-open：缺数据不注入） -----
    def _inject_pair(
        self,
        out: dict,
        sub_category: str,
        since: datetime,
        key_latest: str,
        key_prev: str,
        *,
        metric_name: str = "value",
    ) -> None:
        latest, prev = self._last_two(sub_category, metric_name, since)
        if latest is not None:
            out[key_latest] = latest
        if prev is not None:
            out[key_prev] = prev

    def _inject_latest(
        self, out: dict, sub_category: str, since: datetime, key: str, *, metric_name: str = "value"
    ) -> None:
        latest = self._latest(sub_category, metric_name, since)
        if latest is not None:
            out[key] = latest

    @staticmethod
    def _mom_pct(latest, prev) -> float | None:
        """环比百分比 = (latest − prev) / prev × 100；prev 缺失或 ≤0 返回 None。"""
        if latest is None or prev is None or prev == 0:
            return None
        return round((latest - prev) / prev * 100.0, 4)

    @staticmethod
    def _qoq_annualized(latest, prev) -> float | None:
        """年化环比 = ((latest / prev)^4 − 1) × 100；prev 缺失或 ≤0 返回 None。"""
        if latest is None or prev is None or prev <= 0:
            return None
        return round(((latest / prev) ** 4 - 1.0) * 100.0, 4)

    def _last_two(self, sub_category: str, metric_name: str, since: datetime):
        pts = self._series(sub_category, metric_name, since)
        if len(pts) < 2:
            return None, None
        return pts[-1][1], pts[-2][1]

    def _latest(self, sub_category: str, metric_name: str, since: datetime):
        pts = self._series(sub_category, metric_name, since)
        return pts[-1][1] if pts else None

    def _rolling_mean(self, sub_category: str, window: int, since: datetime):
        pts = self._series(sub_category, "value", since)
        if len(pts) < window:
            return None, None
        avg = sum(p[1] for p in pts[-window:]) / window
        prev_avg = None
        if len(pts) >= 2 * window:
            prev_avg = sum(p[1] for p in pts[-2 * window : -window]) / window
        return avg, prev_avg

    # ---------------------------------------------------------- 事后 actual
    def _add_post_event(self, release, out: dict) -> None:
        """公布后：actual 优先取日历行，缺失再按「同 UTC 日期 + 指标」回查 mm_metrics。"""
        indicators = _EVENT_INDICATORS.get(str(getattr(release, "event_type", "") or "").lower())
        release_at = getattr(release, "release_at", None)
        if not indicators or release_at is None:
            return
        actual = getattr(release, "actual", None)
        if actual is None:
            for indicator in indicators:
                value = self._metric_on_date(f"us_{indicator}_actual", release_at.timestamp())
                if value is not None:
                    actual = value
                    break
        if actual is None:
            return
        out["actual"] = float(actual)
        expected = getattr(release, "expected", None)
        if expected is None:
            return
        sigma = self._surprise_sigma(indicators, release_at.timestamp())
        if sigma is None:
            return  # 历史不足：保留 actual 但不给 z（推理链转降级，FAIL-OPEN）
        out["surprise_sigma"] = round(sigma, 4)
        out["surprise_z"] = round((float(actual) - float(expected)) / sigma, 3)

    def _metric_on_date(self, metric_name: str, day_ts: float) -> float | None:
        if not self.db_path.is_file():
            return None
        try:
            conn = sqlite3.connect(f"file:{self.db_path.as_posix()}?mode=ro", uri=True)
            try:
                row = conn.execute(
                    "SELECT metric_value FROM mm_metrics "
                    "WHERE source='forexfactory' AND metric_name=? "
                    "AND date(timestamp,'unixepoch')=date(?,'unixepoch') "
                    "ORDER BY timestamp DESC LIMIT 1",
                    (metric_name, int(day_ts)),
                ).fetchone()
            finally:
                conn.close()
        except sqlite3.Error:
            return None
        return float(row[0]) if row and row[0] is not None else None

    def _surprise_sigma(self, indicators: tuple[str, ...], release_ts: float) -> float | None:
        """同指标最近 12 次历史 surprise 的样本标准差（排除本次发布当日）。"""
        if not self.db_path.is_file():
            return None
        for indicator in indicators:
            try:
                conn = sqlite3.connect(f"file:{self.db_path.as_posix()}?mode=ro", uri=True)
                try:
                    rows = conn.execute(
                        "SELECT metric_value FROM mm_metrics "
                        "WHERE source='forexfactory' AND metric_name=? "
                        "AND date(timestamp,'unixepoch')<date(?,'unixepoch') "
                        "ORDER BY timestamp DESC LIMIT ?",
                        (f"us_{indicator}_surprise", int(release_ts), _SIGMA_WINDOW),
                    ).fetchall()
                finally:
                    conn.close()
            except sqlite3.Error:
                continue
            values = [float(value) for (value,) in rows if value is not None]
            if len(values) < _MIN_SIGMA_SAMPLES:
                continue
            sigma = statistics.stdev(values)
            if sigma > 0:
                return sigma
        return None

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
