"""FRED macro collector — 迁移自 flow_collector.py 的 fetch_fred_* 四序列，并为
易经推理五计庙算扩展：M2/WALCL 联储资产负债表/CPI/PPI/工业产出。

用 fredapi 库薄封装替代手写 HTTP，产出统一 DataRecord。
无 FRED_API_KEY 时降级走 fredgraph.csv 免 Key 端点（2026-11-06 修复：Key 丢失导致 13 个任务静默失败）。
"""

from __future__ import annotations

import os
from datetime import datetime, timezone

import requests
from fredapi import Fred

from data_center.collectors._base import BaseCollector
from data_center.core.contract import DataRecord, validate_record
from data_center.core.errors import RateLimitError


class FredCollector(BaseCollector):
    source = "fred"
    category = "macro"

    # 原 flow_collector 4 序列 + 易经推理五维需求新增 5 序列
    # D1：FEDFUNDS 央行利率；D2：M2NS/M2SL M2；D3：WALCL 联储总资产
    # D4：CPIAUCSL CPI；D5：PPIACO PPI；D6：INDPRO 工业产出（美林增长 proxy）
    SERIES = (
        "FEDFUNDS",
        "RRPONTSYD",
        "DFII10",
        "T10YIE",  # 原有
        "M2NS",
        "M2SL",
        "WALCL",
        "CPIAUCSL",
        "PPIACO",
        "INDPRO",  # 五维需求新增
        "PAYEMS",  # NFP 非农就业
        # B 阶段 gap 数据（SPEC-29 §5.2）：初请 4 周均值、TGA、JOLTS 离职率/职位空缺
        "ICSA",  # 初请失业金人数（周频，4 周均值由序列派生）
        "WTREGEN",  # Treasury General Account（TGA 余额，流动性通道）
        "JTSQUR",  # JOLTS 离职率（领先信号）
        "JTSJOL",  # JOLTS 职位空缺
        # B 阶段劳动力市场分项（SPEC-29 §5.2 nfp.unemployment_participation）
        "UNRATE",  # 失业率
        "CIVPART",  # 劳动参与率
        # B 方案 batch-2 扩源（SPEC-29 §7.1 仍需新源，FRED fredgraph.csv 免 Key 全可达）：
        # 零售控制组/名义实际拆分、GDP 分项与估计轮次、海外央行映射
        "RSAFS",  # 零售总量（名义）
        "RSXFS",  # 零售除餐饮（控制组代理）
        "GDPC1",  # 实际 GDP（年化环比由注入层派生）
        "PCEC",  # 个人消费支出（GDP 消费分项）
        "GPDI",  # 私人国内投资（GDP 投资分项）
        "GCE",  # 政府消费与投资（GDP 政府分项）
        "NETEXP",  # 净出口（GDP 净出口分项）
        "GDPNOW",  # 亚特兰大联储 GDPNow 即时预测
        "ECBDFR",  # ECB 存款便利利率
        "ECBMLFR",  # ECB 主要再融资利率
        "IRSTCI01JPM156N",  # 日本央行政策目标利率
        # 62 理论周期 P3（SPEC-62 R15）：库兹涅茨 / 基钦 代理序列，月频全历史
        "HOUST",  # 新屋开工（千套，1959-01→）库兹涅茨主代理，约 3.3 轮
        "BUSINV",  # 企业库存总额（百万美元，1992-01→）基钦库存侧
        "ISRATIO",  # 库存/销售比（1992-01→）基钦销售侧（销售 = BUSINV / ISRATIO）
    )

    def __init__(self, config: dict | None = None):
        super().__init__(config)
        self._api_key = (config or {}).get("api_key") or os.environ.get("FRED_API_KEY", "").strip()

    _CSV_BASE = "https://fred.stlouisfed.org/graph/fredgraph.csv"

    def is_available(self) -> bool:
        # fredgraph.csv 免 Key 端点始终可用（2026-11-06）
        return True

    def _fetch_csv(self, series_id: str) -> list:
        """免 Key 降级: fredgraph.csv 端点，返回 [(date_str, value), ...] 全量历史。"""
        resp = requests.get(self._CSV_BASE, params={"id": series_id}, timeout=30)
        resp.raise_for_status()
        lines = resp.text.strip().splitlines()
        if len(lines) < 2:
            return []
        out = []
        for line in lines[1:]:
            parts = line.split(",")
            if len(parts) != 2:
                continue
            date_str, val_str = parts[0].strip(), parts[1].strip()
            if not date_str or val_str in ("", "."):
                continue
            try:
                out.append((date_str, float(val_str)))
            except ValueError:
                continue
        return out

    def fetch(self, params: dict) -> list[DataRecord]:
        """采集 FRED 序列。

        Args:
            params: {"series": "CPIAUCSL", "historical": false}
                    historical=True 时返回全量历史数据点（每月一条 DataRecord），
                    否则只返回最新值（默认行为，向后兼容）。
        """
        series_id = params["series"]
        historical = params.get("historical", False)

        if not self._api_key:
            # 免 Key 降级: fredgraph.csv（全量历史，天然覆盖 historical 模式）
            rows = self._fetch_csv(series_id)
            if not rows:
                return []
            if not historical:
                rows = rows[-1:]  # 默认模式只取最新值（全量历史会触发质量门禁拦截）
            records = []
            for date_str, val in rows:
                if historical:
                    try:
                        from dateutil import parser as _parser

                        dt = _parser.parse(date_str).replace(tzinfo=timezone.utc)
                        ts_iso = dt.isoformat()
                    except Exception:
                        ts_iso = datetime.now(timezone.utc).astimezone().isoformat()
                else:
                    # 默认模式 timestamp 用当前时间，对齐 fredapi 路径（新鲜度门禁友好）
                    ts_iso = datetime.now(timezone.utc).astimezone().isoformat()
                rec = DataRecord(
                    source="fred",
                    category="macro",
                    sub_category=series_id,
                    timestamp=ts_iso,
                    # date 必须进 metrics: stable_id 对 macro 取 sub_category:metrics.date,
                    # 缺 date 会导致全批历史记录同 dedupe_key 被 DUPLICATE_DETECTED 拦截
                    metrics={"value": val, "date": date_str},
                    events=[],
                    timeseries=[],
                    raw={
                        "series_id": series_id,
                        "date": date_str,
                        "value": val,
                        "via": "fredgraph_csv",
                    },
                )
                validate_record(rec)
                records.append(rec)
            return records

        fred = Fred(api_key=self._api_key)
        try:
            series = fred.get_series(series_id)
        except Exception as e:
            msg = str(e).lower()
            if "429" in msg or "rate" in msg or "limit" in msg:
                raise RateLimitError(f"FRED 限流 {series_id}: {e}") from e
            raise

        series = series.dropna()
        if series.empty:
            return []

        if historical:
            # 全量历史模式：每月一条 DataRecord，timestamp 为数据日期
            records = []
            for ts, val in series.items():
                date_str = str(ts.date() if hasattr(ts, "date") else ts)
                try:
                    dt = ts.to_pydatetime() if hasattr(ts, "to_pydatetime") else None
                    if dt is None:
                        from dateutil import parser as _parser

                        dt = _parser.parse(date_str)
                    ts_iso = dt.replace(tzinfo=timezone.utc).isoformat()
                except Exception:
                    ts_iso = datetime.now(timezone.utc).astimezone().isoformat()

                rec = DataRecord(
                    source="fred",
                    category="macro",
                    sub_category=series_id,
                    timestamp=ts_iso,
                    metrics={"value": float(val)},
                    events=[],
                    timeseries=[],
                    raw={"series_id": series_id, "date": date_str, "value": float(val)},
                )
                validate_record(rec)
                records.append(rec)
            return records

        # 默认模式：只取最新值（向后兼容）
        latest_ts = series.index[-1]
        latest_date = str(latest_ts.date() if hasattr(latest_ts, "date") else latest_ts)
        latest_val = float(series.iloc[-1])

        rec = DataRecord(
            source="fred",
            category="macro",
            sub_category=series_id,
            timestamp=datetime.now(timezone.utc).astimezone().isoformat(),
            metrics={"value": latest_val, "date": latest_date},
            events=[],
            timeseries=[{"date": latest_date, "value": latest_val}],
            raw={
                "series_id": series_id,
                "latest": {"date": latest_date, "value": latest_val},
                "count": int(len(series)),
            },
        )
        validate_record(rec)
        return [rec]
