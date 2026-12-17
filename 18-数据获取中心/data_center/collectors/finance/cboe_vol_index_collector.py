"""CBOE 商品隐含波动率指数采集器 — GVZ（黄金）/ OVX（原油），免 Key。

为什么需要（SPEC-20261217 P0-D W1）：
``precious_metal`` / ``energy`` 的 C2 情绪维首期无任何 own 源；VIX 属 C8 公共风险
因子，禁止当商品 C2。GVZ / OVX 是 CBOE 官方发布的**本类**期权隐含波动率指数
（黄金 / 原油），是最贴近"商品期权情绪"的免费长历史 own 源。

端点（2026-12-17 实测）：
  ``https://cdn.cboe.com/api/global/us_indices/daily_prices/{symbol}_History.csv``
  → 307 到 CDN（urllib/requests 默认跟随），``DATE,GVZ`` / ``DATE,OVX``
  自 **2009-09-18** 起、至上一交易日，单列收盘点位。

口径：
  * 指数点位为无量纲 index（恒 > 0）；
  * ``metrics['date']`` = 交易日；``timestamp`` 用采集时刻（新鲜度门禁友好，
    对齐 CBOE put/call 约定），回填脚本按发布点重写（交易日 + 1d 12:00Z，PIT 保守）。

fail-open：网络/解析异常返回空列表，不抛异常。
"""

from __future__ import annotations

import urllib.request
from datetime import datetime, timezone

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record

_CSV_URL = "https://cdn.cboe.com/api/global/us_indices/daily_prices/{symbol}_History.csv"

# symbol 同时是 CSV 文件名前缀与调度产品名
PRODUCTS: dict[str, dict] = {
    "GVZ": {"sub_category": "CBOE_GVZ", "display_name": "黄金隐含波动率指数 GVZ"},
    "OVX": {"sub_category": "CBOE_OVX", "display_name": "原油隐含波动率指数 OVX"},
}

_HEADER = {"User-Agent": "Mozilla/5.0", "Accept-Language": "en"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat()


def _history_date(text: str) -> str | None:
    """``MM/DD/YYYY`` 或 ``YYYY-MM-DD`` → ISO 日期。"""
    for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text.strip(), fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


class CboeVolIndexCollector(BaseCollector):
    """CBOE 商品隐含波动率指数（GVZ/OVX），历史全量 + 每日增量。"""

    source = "cboe_vol"
    category = "finance"

    def is_available(self) -> bool:
        return True  # 公开端点，无需 Key

    def fetch(self, params: dict) -> list[DataRecord]:
        product = params.get("product")
        keys = [str(product).upper()] if product else list(PRODUCTS)
        keys = [k for k in keys if k in PRODUCTS]
        history = bool(params.get("history"))
        records: list[DataRecord] = []
        for key in keys:
            try:
                rows = self._parse_csv(self._fetch_csv(key))
            except Exception:  # noqa: BLE001  fail-open：单产品失败不影响其他
                continue
            if not rows:
                continue
            if not history:
                rows = rows[-1:]  # 增量只落最新一个交易日（EOD 点位）
            for date_str, close in rows:
                records.append(self._build_record(PRODUCTS[key], date_str, close))
        return records

    # ------------------------------------------------------------------
    # 端点
    # ------------------------------------------------------------------
    @staticmethod
    def _fetch_csv(symbol: str) -> str:
        req = urllib.request.Request(_CSV_URL.format(symbol=symbol), headers=_HEADER)
        with urllib.request.urlopen(req, timeout=45) as resp:
            return resp.read().decode("utf-8", errors="ignore")

    # ------------------------------------------------------------------
    # 解析
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_csv(text: str) -> list[tuple[str, float]]:
        """``DATE,GVZ`` 两列历史 CSV → [(ISO 日期, 收盘点位)]，升序。

        表头为 ``DATE,{symbol}``；末列即指数点位（非正数/空值跳过）。
        """
        out: dict[str, float] = {}
        for i, line in enumerate(text.strip().splitlines()):
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 2:
                continue
            if i == 0 and parts[0].upper() == "DATE":
                continue
            day = _history_date(parts[0])
            if day is None:
                continue
            try:
                value = float(parts[-1])
            except ValueError:
                continue
            if value > 0:
                out[day] = value
        return sorted(out.items())

    @staticmethod
    def _build_record(cfg: dict, date_str: str, close: float) -> DataRecord:
        rec = DataRecord(
            source="cboe_vol",
            category="finance",
            sub_category=cfg["sub_category"],
            timestamp=_now_iso(),
            metrics={"date": date_str, "close": float(close)},
            events=[],
            timeseries=[],
            raw={
                "source": "cboe.com",
                "product": cfg["display_name"],
                "date": date_str,
            },
        )
        validate_record(rec)
        return rec
