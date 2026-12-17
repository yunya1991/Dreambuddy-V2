"""GDELT DOC 2.0 timeline 采集器 — 按关键词取日频新闻量与语调（免 Key）。

为什么需要（SPEC-20261217 P0-D W2）：
非加密资产类别的 ``news`` 维此前只有 GDELT ``artlist`` 模式的**文章明细**（只落计数
记录，无法成为日频序列），各类 ``news`` 维度长期 unavailable。GDELT DOC 2.0 提供
``timelinevolraw``（每日匹配文章数）与 ``timelinetone``（每日平均语调），可按类关键词
直接产出日频时间线。

端点（2026-12-17 实测）：
  ``https://api.gdeltproject.org/api/v2/doc/doc``
  * ``mode=timelinevolraw`` → ``series="Article Count"``，``value``=当日匹配文章数，
    ``norm``=当日全量文章数（不需要，不落库）；
  * ``mode=timelinetone`` → ``series="Average Tone"``，``value``=当日平均语调；
  * ``startdatetime``/``enddatetime`` 支持历史区间（实测 2022-12 → 2025-12 共
    1,079 日点完整返回，官方文档的「近 3 个月」限制并不生效）；
  * 高频调用会返回 **429**，官方限速「每 5 秒一次」且为 IP 级惩罚（实测突发后
    持续数分钟 429）：请求间隔 12s，失败按 60/180/300s 退避；回填按产品串行，
    单产品失败时先冷却 5~10 分钟再补，**禁止**连续猛试。

口径：
  * ``metrics = {"date": 交易日, "article_count": 匹配条数[, "avg_tone": 平均语调]}``；
  * ``category="finance"``（数值日频序列，非文章明细）：18 records 的去重键按
    ``sub_category:date`` 生成，日频点天然唯一；若挂在 ``news`` 类别下，无 url 的
    计数记录会互相覆盖成一条；
  * ``timestamp`` 用采集时刻（与现有 gdelt/cboe 采集器一致），回填脚本按
    「数据日 + 1d 12:00Z」重写发布点（PIT 保守）；
  * 关键词按类隔离（金/铜/油/股指/NVDA 各一条），**禁止**跨类复用同一关键词序列。

fail-open：单产品网络/解析失败返回该产品为空，不抛异常。
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import requests

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record

GDELT_DOC_API = "https://api.gdeltproject.org/api/v2/doc/doc"

# product 同时是调度/回填参数名
PRODUCTS: dict[str, dict] = {
    "GOLD": {
        "query": "gold price bullion precious metals",
        "sub_category": "GDELT_GOLD",
        "display_name": "黄金市场新闻",
    },
    "COPPER": {
        "query": "copper price industrial metals mining",
        "sub_category": "GDELT_COPPER",
        "display_name": "铜市场新闻",
    },
    "OIL": {
        "query": "crude oil price OPEC energy",
        "sub_category": "GDELT_OIL",
        "display_name": "原油市场新闻",
    },
    "EQUITY": {
        "query": "S&P 500 stocks earnings Wall Street",
        "sub_category": "GDELT_EQUITY",
        "display_name": "美股市场新闻",
    },
    "NVDA": {
        "query": "Nvidia semiconductor AI chips",
        "sub_category": "GDELT_NVDA",
        "display_name": "英伟达/半导体新闻",
    },
}

DEFAULT_DAYS = 30  # 增量窗口（日频点）
HISTORY_DAYS = 1095  # 回填窗口（3 年，与 crypto news 口径对齐）
# GDELT 限速为 IP 级：一次突发（≥4 次请求）后会连续 429 数分钟。
# 2026-12-17 云端回填实测：6s 间隔时 5 关键词仅 2~3 个成功，故加宽间隔与退避。
_RETRY_SLEEPS = (60, 180, 300)  # 429 退避秒数
_REQUEST_GAP_SEC = 12.0  # 相邻请求间隔（官方要求 ≥5 秒一次）


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat()


def _point_date(text) -> str | None:
    """timeline 点日期 → ISO 日期；兼容 ``20230101T000000Z`` / ``20230101000000``。"""
    if not text:
        return None
    digits = "".join(ch for ch in str(text) if ch.isdigit())
    if len(digits) < 8:
        return None
    try:
        return datetime.strptime(digits[:8], "%Y%m%d").strftime("%Y-%m-%d")
    except ValueError:
        return None


class GdeltTimelineCollector(BaseCollector):
    """GDELT 关键词时间线（日频新闻量 + 平均语调）。"""

    source = "gdelt_timeline"
    category = "finance"

    def is_available(self) -> bool:
        return True  # GDELT 免费，无需 Key

    def fetch(self, params: dict) -> list[DataRecord]:
        product = params.get("product")
        keys = [str(product).upper()] if product else list(PRODUCTS)
        keys = [k for k in keys if k in PRODUCTS]
        history = bool(params.get("history"))
        days = int(params.get("days") or (HISTORY_DAYS if history else DEFAULT_DAYS))
        end = datetime.now(timezone.utc)
        start = end - timedelta(days=days)
        start_text, end_text = self._window_text(start, end)

        records: list[DataRecord] = []
        for key in keys:
            cfg = PRODUCTS[key]
            counts = self._timeline(cfg["query"], "timelinevolraw", start_text, end_text)
            if not counts:
                continue
            tones = self._timeline(cfg["query"], "timelinetone", start_text, end_text)
            for day in sorted(counts):
                metrics = {"date": day, "article_count": float(counts[day])}
                if day in tones:
                    metrics["avg_tone"] = float(tones[day])
                records.append(self._build_record(cfg, metrics))
        return records

    # ------------------------------------------------------------------
    # 端点
    # ------------------------------------------------------------------
    @staticmethod
    def _window_text(start: datetime, end: datetime) -> tuple[str, str]:
        return (
            start.strftime("%Y%m%d%H%M%S"),
            end.strftime("%Y%m%d%H%M%S"),
        )

    def _timeline(
        self,
        query: str,
        mode: str,
        start_text: str,
        end_text: str,
    ) -> dict[str, float]:
        """请求单个 timeline 模式 → {ISO 日期: 数值}；429 退避重试，失败返回空。"""
        time.sleep(_REQUEST_GAP_SEC)
        params = {
            "query": query,
            "mode": mode,
            "format": "json",
            "startdatetime": start_text,
            "enddatetime": end_text,
            "timeres": "day",
        }
        for sleep_sec in (0, *_RETRY_SLEEPS):
            if sleep_sec:
                time.sleep(sleep_sec)
            try:
                resp = requests.get(GDELT_DOC_API, params=params, timeout=60)
            except requests.RequestException:
                continue
            if resp.status_code == 429:
                continue
            if resp.status_code != 200:
                return {}
            try:
                payload = resp.json()
            except ValueError:
                # GDELT 无匹配时可能返回空 body，静默降级
                return {}
            return self.parse_timeline(payload)
        return {}

    # ------------------------------------------------------------------
    # 解析
    # ------------------------------------------------------------------
    @staticmethod
    def parse_timeline(payload) -> dict[str, float]:
        """``{"timeline":[{"data":[{"date","value"}]}]}`` → {ISO 日期: 数值}。"""
        out: dict[str, float] = {}
        if not isinstance(payload, dict):
            return out
        for series in payload.get("timeline") or []:
            if not isinstance(series, dict):
                continue
            for point in series.get("data") or []:
                if not isinstance(point, dict):
                    continue
                day = _point_date(point.get("date"))
                value = point.get("value")
                if day is None or not isinstance(value, (int, float)):
                    continue
                if isinstance(value, bool):
                    continue
                out[day] = float(value)
        return out

    @staticmethod
    def _build_record(cfg: dict, metrics: dict) -> DataRecord:
        rec = DataRecord(
            source="gdelt_timeline",
            category="finance",
            sub_category=cfg["sub_category"],
            timestamp=_now_iso(),
            metrics=metrics,
            events=[],
            timeseries=[],
            raw={
                "source": "gdeltproject.org",
                "product": cfg["display_name"],
                "query": cfg["query"],
            },
        )
        validate_record(rec)
        return rec
