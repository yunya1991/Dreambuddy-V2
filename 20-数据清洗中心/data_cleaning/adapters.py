"""Adapters: DataRecord ←双向→ CleanedDF。

设计（Spec§C4）：
  · records_to_cleaned_df(records) → 把若干 DataRecord 按三类（timeseries/metrics/events）
    规范化并 concat 为统一 DataFrame（加 asset 列、timestamp 统一）。
  · cleaned_df_to_records(df) → 把清洗后 DataFrame 还原为 DataRecord。
  · 统一：CleanedDF = DataFrame + 其来源 SilverRecord 指针。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Iterable, List
from uuid import uuid4

import pandas as pd
from data_center.core.contract import DataRecord  # type: ignore

from data_cleaning.contract import AdapterMeta, CleanedDF

__all__ = ["records_to_cleaned_df", "cleaned_df_to_records"]


# ---------------------------------------------------------------------------
# T7 · Record → DF
# ---------------------------------------------------------------------------
def records_to_cleaned_df(records: Iterable[DataRecord]) -> CleanedDF:
    """标准化 DataRecord 列表 → CleanedDF。

    规则：
      1. 每条 DataRecord 转换为一个 DataFrame 片段，加 asset 列（metrics["asset"] → ""）。
      2. 合并片段：同一列多的先上，缺失列补 NaN。
      3. 返回 CleanedDF(records=[SilverRecord...], df=df)。
    """
    records = list(records)
    if not records:
        return CleanedDF(records=[], df=pd.DataFrame(), primary_key_count=0)

    silver_records: list[AdapterMeta] = []
    dfs: List[pd.DataFrame] = []
    for rec in records:
        # 1) 确定 asset：metrics 里有就拿，否则空串或 fallback
        asset = (rec.metrics.get("asset") if isinstance(rec.metrics, dict) else None) or ""
        fetched_at = rec.timestamp  # ISO str

        # 2) 根据 payload 决定片段
        if rec.category in ("finance", "chain") and rec.timeseries:
            frag = pd.DataFrame(rec.timeseries)
            # FIX 2026-11-05: 保留 metrics 扁平指标（bgeometrics mvrv/sopr/nupl、
            # panewslab bottom_* 等），否则指标名在 DF 往返中丢失，还原后只剩 {asset, value}
            if isinstance(rec.metrics, dict) and rec.metrics:
                for _k, _v in rec.metrics.items():
                    if _k not in frag.columns:
                        if isinstance(_v, bool):
                            frag[_k] = "true" if _v else "false"
                        elif _v is None or isinstance(_v, (str, int, float)):
                            frag[_k] = _v
                        else:
                            try:
                                frag[_k] = json.dumps(_v, ensure_ascii=False, default=str)
                            except Exception:
                                frag[_k] = str(_v)
        elif rec.category == "news" and rec.events:
            frag = pd.DataFrame(rec.events)
            # ★ FIX 2026-10-09: news 类需保留 metrics（od_policy_sentiment_0_1/od_event_type/
            #   od_is_important/od_decay_hl_hrs/od_tickers_hit_csl）和 raw（tickers_hit/title/description），
            #   否则 Silver 清洗后事件驱动 compute_coin_event_positive_strength 永远返回 0 → 无持仓。
            if isinstance(rec.metrics, dict) and rec.metrics:
                for _k, _v in rec.metrics.items():
                    if _k not in frag.columns:
                        # 长度+类型保护（FIX 2026-10-19）：
                        #   - bool → "true"/"false" 字符串（契约仅允许 number/string，RSS guidislink 场景）
                        #   - 标量直接赋值，容器/序列统一转 JSON 字符串
                        #   - 避免 tuple/set 等序列与 frag 行数不匹配抛 ValueError（CoinTelegraph tags 场景）
                        if isinstance(_v, bool):
                            frag[_k] = "true" if _v else "false"
                        elif _v is None or isinstance(_v, (str, int, float)):
                            frag[_k] = _v
                        else:
                            try:
                                frag[_k] = json.dumps(_v, ensure_ascii=False, default=str)
                            except Exception:
                                frag[_k] = str(_v)
            if isinstance(rec.raw, dict) and rec.raw:
                for _k, _v in rec.raw.items():
                    if _k not in frag.columns:
                        # 容器/序列统一转 JSON 字符串（tickers_hit/tags 等），长度+类型保护
                        if isinstance(_v, bool):
                            frag[_k] = "true" if _v else "false"
                        elif _v is None or isinstance(_v, (str, int, float)):
                            frag[_k] = _v
                        else:
                            try:
                                frag[_k] = json.dumps(_v, ensure_ascii=False, default=str)
                            except Exception:
                                frag[_k] = str(_v)
        else:
            # macro 或 fallback：metrics 扁平 → 1行
            row = dict(rec.metrics) if isinstance(rec.metrics, dict) else {}
            # FRED 的 rec.timestamp 按契约是采集时间；metrics.date 才是观测期。
            # 不覆盖 timestamp，避免月度数据在质量门禁眼中变成过期数据。
            if rec.source == "fred":
                observation_date = row.get("date")
                if not (isinstance(observation_date, str) and observation_date.strip()):
                    observation_date = None
                    timeseries = rec.timeseries or []
                    if len(timeseries) == 1:
                        point = timeseries[0]
                        if isinstance(point, dict) and point.get("date"):
                            observation_date = point["date"]
                    if observation_date is None and isinstance(rec.raw, dict):
                        latest = rec.raw.get("latest")
                        if isinstance(latest, dict):
                            observation_date = latest.get("date")
                if isinstance(observation_date, str) and observation_date.strip():
                    row["observation_ts"] = observation_date.strip()
            row.setdefault("fetched_at", fetched_at)
            frag = pd.DataFrame([row])

        frag["asset"] = asset
        frag["fetched_at"] = fetched_at
        frag["source"] = rec.source
        frag["sub_category"] = rec.sub_category

        # timestamp 统一：有则用，否则 fallback fetched_at
        if "timestamp" not in frag.columns:
            frag["timestamp"] = fetched_at

        # 类型化 timestamp 列（但保留原始语义，DF 内可为 object/str）
        dfs.append(frag)
        # AdapterMeta：记录原始 DataRecord 引用信息（Pipeline 出口再映射到 SilverRecord）
        sr = AdapterMeta(
            source=rec.source,
            category=rec.category,
            sub_category=rec.sub_category,
            asset=str(asset),
            fetched_at=fetched_at,
            data={
                "timeseries": rec.timeseries,
                "metrics": rec.metrics,
                "events": rec.events,
            },
            schema_version=getattr(rec, "schema_version", "1.0"),
            record_id=str(uuid4()),
        )
        silver_records.append(sr)

    df = pd.concat(dfs, ignore_index=True, sort=False) if dfs else pd.DataFrame()
    # primary_key：(source, category, sub_category, asset, timestamp)
    pk_cols = [
        c for c in ("source", "category", "sub_category", "asset", "timestamp") if c in df.columns
    ]
    pk_count = len(df.drop_duplicates(subset=pk_cols)) if pk_cols else len(df)
    return CleanedDF(records=silver_records, df=df, primary_key_count=pk_count)


# ---------------------------------------------------------------------------
# T8 · DF → Record
# ---------------------------------------------------------------------------
def cleaned_df_to_records(
    df: pd.DataFrame,
    *,
    source: str,
    category: str,
    sub_category: str,
    asset_col: str = "asset",
    timestamp_col: str = "timestamp",
) -> list[DataRecord]:
    """把 CleanedDF.df（按 asset 分组）→ 多个 DataRecord，每组 1 个。

    规则：
      · category="news" → events（多行）
      · category="finance/chain" + 有多行且有 close/volume 等 → timeseries
      · 否则（macro、1行、无时序列）→ metrics 扁平
      · timestamp 列还原为 ISO str
    """
    if df is None or df.empty:
        return []

    # 归一 timestamp 列 → ISO str（pandas.Timestamp / datetime / str → 字符串）
    work = df.copy()
    if timestamp_col in work.columns:
        work[timestamp_col] = work[timestamp_col].apply(_to_iso_str)
    # asset 列可能有 NaN（resample/ffill 引入），统一成空串避免分组空
    if asset_col in work.columns:
        work[asset_col] = work[asset_col].where(work[asset_col].notna(), "").astype(str)

    records: list[DataRecord] = []
    # 关键：按 sub_category 分组 → 每组一条 DataRecord（异质 news/macro，避免不同指标共用一个 sub_category 时丢失）
    # 缺少 sub_category 列时 fallback 按 asset 分组（原行为）
    if "sub_category" in work.columns:
        # 先把 sub_category 内 NaN → ""，避免被 groupby 丢弃
        work["sub_category"] = (
            work["sub_category"].where(work["sub_category"].notna(), "").astype(str)
        )
        group_assets = list(
            work[["sub_category", asset_col]].drop_duplicates().itertuples(index=False, name=None)
        )
        group_filter = lambda sub, a: (work["sub_category"] == sub) & (  # noqa: E731
            work[asset_col] == a
        )  # noqa: E731
    else:
        assets = work[asset_col].unique() if asset_col in work.columns else [""]
        group_assets = [(None, a) for a in assets]  # sub=None 作为不分组标记
        group_filter = lambda sub, a: (  # noqa: E731
            (work[asset_col] == a) if asset_col in work.columns else True
        )  # noqa: E731

    for sub, asset in group_assets:
        grp = work[group_filter(sub, asset)]
        if grp.empty:
            continue
        grp_cols = set(grp.columns)
        grp = grp.reset_index(drop=True)
        # 实际 sub_category（sub=None 时用上层参数；否则用 group 内值）
        grp_sub_category = sub if sub else sub_category

        # title/importance 仅在 news 类别作为 event 字段排除；
        # 其他类别（web/macro/finance/chain）应保留在 metrics 中
        _event_excluded = {"title", "importance"} if category == "news" else set()
        metrics_cols = {
            c
            for c in grp_cols
            if c not in {"timestamp", "source", "sub_category", "fetched_at", asset_col}
            and c not in _event_excluded
        }
        # FIX 2026-11-07: timeseries 结构列 {metric, date, value} 泄漏进 metrics
        # （bgeometrics 等带 timeseries 的 chain 记录，DF 往返后 metrics 混入
        #   语义不明的 value 键）。检测到 metric 列即表明来自 timeseries 结构，
        #   将三个结构列排除，防止泄漏。不影响非 timeseries 来源的合法 value 指标
        #   （如 fear_greed 的 value，其 DF 中无 metric 列）。
        if "metric" in grp_cols:
            metrics_cols -= {"metric", "date", "value"}
        if category == "news":
            # events 流
            ev_cols = [
                c
                for c in ("timestamp", "title", "importance", "event_type", "published_ms")
                if c in grp_cols
            ]
            events = grp[ev_cols].to_dict(orient="records") if ev_cols else []
            metrics = {asset_col: asset}
            if metrics_cols:
                sample = grp.iloc[0]
                for c in metrics_cols & set(sample.index):
                    metrics[c] = sample[c]
            # ★ FIX 2026-10-09: 还原 raw（tickers_hit/title/description/...）供事件驱动策略使用
            raw = {}
            for _rk in (
                "tickers_hit",
                "title",
                "description",
                "tags",
                "newsUrl",
                "publishTimestamp",
            ):
                if _rk in grp_cols:
                    _val = grp.iloc[0][_rk]
                    if isinstance(_val, str) and _rk == "tickers_hit":
                        # records_to_cleaned_df 中 list 被 json.dumps 为字符串，这里还原
                        try:
                            raw[_rk] = json.loads(_val)
                        except (json.JSONDecodeError, TypeError):
                            raw[_rk] = _val
                    else:
                        raw[_rk] = _val if not (isinstance(_val, float) and pd.isna(_val)) else ""
            records.append(
                DataRecord(
                    source=source,
                    category=category,
                    sub_category=grp_sub_category,
                    timestamp=_first_iso(grp, timestamp_col),
                    metrics=metrics,
                    events=events,
                    timeseries=[],
                    raw=raw,
                )
            )
        elif category in ("finance", "chain") and {
            "timestamp",
            "close",
            "volume",
            "open",
            "high",
            "low",
        } & grp_cols >= {"timestamp", "close"}:
            # 时序类（OHLCV）：timeseries = timestamp + 其余数值列
            ts_cols = [timestamp_col] + sorted(metrics_cols)
            timeseries = (
                grp[ts_cols]
                .rename(
                    columns={timestamp_col: "timestamp"},
                )
                .to_dict(orient="records")
            )
            metrics = {asset_col: asset}
            # 把分组内首行的其他扁平字段塞进 metrics （如 pair）
            first = grp.iloc[0]
            for c in metrics_cols:
                if c not in {"close", "open", "high", "low", "volume"}:
                    v = first[c]
                    if not _is_nan(v):
                        metrics[c] = v
            records.append(
                DataRecord(
                    source=source,
                    category=category,
                    sub_category=grp_sub_category,
                    timestamp=_first_iso(grp, timestamp_col),
                    metrics=metrics,
                    events=[],
                    timeseries=timeseries,
                    raw={},
                )
            )
        else:
            # macro/默认：按行扁平化 metrics（通常1行）
            for _, row in grp.iterrows():
                metrics = {asset_col: asset}
                for c in metrics_cols:
                    v = row[c]
                    if _is_nan(v):
                        continue
                    if isinstance(v, (int, float, str, bool)):
                        metrics[c] = v
                    else:
                        metrics[c] = str(v)
                records.append(
                    DataRecord(
                        source=source,
                        category=category,
                        sub_category=grp_sub_category,
                        timestamp=(
                            _to_iso_str(row[timestamp_col])
                            if timestamp_col in grp_cols
                            else datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                        ),
                        metrics=metrics,
                        events=[],
                        timeseries=[],
                        raw={},
                    )
                )
    return records


# ---------------------------------------------------------------------------
# 内部小工具
# ---------------------------------------------------------------------------
def _to_iso_str(v) -> str:
    # FIX 2026-10-19: 时区缺陷——原实现把 naive 本地时间直接加 Z 后缀，
    # 导致记录时间超前 8 小时（本地 UTC+8）。现统一转 UTC 后再格式化。
    if isinstance(v, pd.Timestamp):
        dt = v.to_pydatetime()
        if dt.tzinfo is None:
            dt = dt.astimezone()  # naive → 本地时区
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(v, datetime):
        dt = v
        if dt.tzinfo is None:
            dt = dt.astimezone()  # naive → 本地时区
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(v, str):
        return v
    return str(v)


def _first_iso(df: pd.DataFrame, ts_col: str) -> str:
    if ts_col not in df.columns or df.empty:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return _to_iso_str(df.iloc[0][ts_col])


def _is_nan(v) -> bool:
    # 数组/list/ndarray 等容器类型：pd.isna 会返回数组导致布尔歧义，
    # 先按类型短路——容器本身不是 NaN 标量，返回 False 由调用方按类型处理
    if isinstance(v, (list, tuple, set, dict)):
        return False
    try:
        r = pd.isna(v)
    except Exception:  # noqa: BLE001
        return False
    if hasattr(r, "item"):
        try:
            return bool(r.item())
        except Exception:  # noqa: BLE001
            return False
    if isinstance(r, bool):
        return r
    # pd.isna 返回了数组（如 numpy 数组元素）：视为非 NaN 标量
    return False
