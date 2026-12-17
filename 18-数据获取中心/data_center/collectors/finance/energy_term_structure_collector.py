"""Brent−WTI 价差派生采集器（energy C6 own 源）。

为什么需要（SPEC-20261217 P0-D W3-C6）：
``energy`` 的 C6（估值/期限结构）首期无物化序列，维度长期灰显。Brent 与 WTI
现货价差是能源最常用的跨市场紧张度代理：Brent 升水走阔 = 非美现货紧张、出口
套利窗口打开；收窄至极低 = 美油相对过剩（内陆累库）。

源（2026-12-17 实测，免 Key，走 18 域既有 FRED CSV 通道）：
  * ``DCOILWTICO``：WTI Cushing 现货，日频，1986 起；
  * ``DCOILBRENTEU``：Brent 现货，日频，FRED 全历史自 1987-05 起（WTI 自 1986，取交集）。

纪律（SPEC §4 第 4 条）：
  * 只取两序列**交集**交易日，不裁剪、不外推单边，跨度差异写入 ``raw.lineage``；
  * ``sub_category='CL_BZ_SPREAD'``，因子指标 = ``brent_wti_spread``（USD/桶）；
    同一行另落 ``brent_usd`` / ``wti_usd`` 两条腿，供面板侧核对派生口径
    （两腿不登记因子，只作数据可追溯性）；
  * ``timestamp`` 用采集时刻（新鲜度门禁友好），回填脚本按发布点重写
    （交易日 + 1d 12:00Z，PIT 保守）。

fail-open：网络/解析异常返回空列表，不抛异常。
"""

from __future__ import annotations

from datetime import datetime, timezone

from data_center.collectors._base import BaseCollector
from data_center.collectors.chain.vix_collector import _fred_csv_text
from data_center.core.contract import DataRecord, validate_record

SUB_CATEGORY = "CL_BZ_SPREAD"
METRIC_SPREAD = "brent_wti_spread"
METRIC_BRENT = "brent_usd"
METRIC_WTI = "wti_usd"

SERIES: dict[str, str] = {"wti": "DCOILWTICO", "brent": "DCOILBRENTEU"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat()


def parse_fred_pairs(text: str) -> dict[str, float]:
    """FRED ``observation_date,{series}`` CSV → {ISO 日期: 值}；缺失值 '.' 跳过。"""
    out: dict[str, float] = {}
    for i, line in enumerate(text.strip().splitlines()):
        if i == 0:  # 表头
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 2:
            continue
        raw_date, raw_val = parts
        if not raw_date or raw_val in ("", "."):
            continue
        try:
            out[raw_date] = float(raw_val)
        except ValueError:
            continue
    return out


def build_spread_rows(
    wti: dict[str, float], brent: dict[str, float]
) -> list[tuple[str, float, float, float]]:
    """两条腿 → [(日期, 价差, Brent, WTI)]，只取交集交易日，升序。"""
    days = sorted(set(wti) & set(brent))
    return [
        (day, round(brent[day] - wti[day], 6), float(brent[day]), float(wti[day])) for day in days
    ]


class EnergyTermStructureCollector(BaseCollector):
    """Brent−WTI 价差派生采集（日频，幂等）。"""

    source = "energy_term_structure"
    category = "finance"

    def is_available(self) -> bool:
        return True  # FRED fredgraph.csv 免 Key

    def fetch(self, params: dict) -> list[DataRecord]:
        history = bool((params or {}).get("history"))
        try:
            wti = parse_fred_pairs(_fred_csv_text(SERIES["wti"]) or "")
            brent = parse_fred_pairs(_fred_csv_text(SERIES["brent"]) or "")
        except Exception:  # noqa: BLE001  fail-open
            return []
        rows = build_spread_rows(wti, brent)
        if not rows:
            return []
        lineage = {
            "wti_first": min(wti) if wti else None,
            "wti_last": max(wti) if wti else None,
            "brent_first": min(brent) if brent else None,
            "brent_last": max(brent) if brent else None,
            "overlap_points": len(rows),
        }
        if not history:
            rows = rows[-1:]
        return [self._build_record(day, spread, b, w, lineage) for day, spread, b, w in rows]

    @staticmethod
    def _build_record(
        day: str, spread: float, brent: float, wti: float, lineage: dict
    ) -> DataRecord:
        rec = DataRecord(
            source="energy_term_structure",
            category="finance",
            sub_category=SUB_CATEGORY,
            timestamp=_now_iso(),
            metrics={
                "date": day,
                METRIC_SPREAD: spread,
                METRIC_BRENT: brent,
                METRIC_WTI: wti,
            },
            events=[],
            timeseries=[],
            raw={
                "source": "fred: DCOILBRENTEU - DCOILWTICO",
                "date": day,
                "lineage": lineage,
            },
        )
        validate_record(rec)
        return rec
