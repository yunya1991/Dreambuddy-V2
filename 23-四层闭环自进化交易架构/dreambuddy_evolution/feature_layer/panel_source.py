"""八维因子面板只读数据源。

从 `factor_panel_v1.db` 的 `mm_metrics(source, sub_category, metric_name,
metric_value, timestamp)` 表读取原始观测时序。

取数键（与 19-DAL / exogenous_data_bridge 口径一致）：
  **sub_category + metric_name**（不指定 source），然后按
  `FACTOR_SOURCE_POLICY` + `select_source_series` 做 source 治理。
  因子清单 entry = (sub_category, metric_name, factor_name, dimension)，
  即 entry[0]=sub_category，entry[1]=metric_name。

首期 PIT 口径（决策 1）：面板表无独立 available_at 字段，统一采用
`available_at = timestamp`（保守：观测日结束即视为对 t 决策可见），逐点
写入物化结果并带 `availability_basis` 元数据。**不宣称真实发布滞后**；
宏观 C4 后续接发布日历时升级为真实 available_at。

只读（mode=ro），不写生产库。低频/宏观保留原始发布点，不前向填充。
"""

from __future__ import annotations

import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np

from .contracts import AVAILABILITY_BASIS_TIMESTAMP_EOD

_PACKAGE_DIR = Path(__file__).resolve().parent  # .../feature_layer/
_DOMAIN_DIR = _PACKAGE_DIR.parent.parent  # .../23-四层闭环自进化交易架构/
DEFAULT_PANEL_DB = _DOMAIN_DIR / "data" / "factor_panel_v1.db"

# 过滤明显未来的异常时间戳（面板 max 含约 2027 年的脏数据）
FUTURE_TOLERANCE_SEC = 86400  # 1 天容差


def panel_db_path() -> Path:
    """面板库路径：环境变量 EIGHT_DIM_PANEL_DB 优先，否则默认 23域/data。"""
    env = os.environ.get("EIGHT_DIM_PANEL_DB")
    if env:
        return Path(env)
    return DEFAULT_PANEL_DB


@dataclass
class RawSeries:
    sub_category: str
    metric_name: str
    timestamps: np.ndarray  # int unix 秒，升序
    values: np.ndarray  # float
    available_at: np.ndarray  # = timestamps（保守口径）
    source_governance: str = "select_source_series"  # 或 "fallback_merge"
    availability_basis: str = AVAILABILITY_BASIS_TIMESTAMP_EOD

    @property
    def n(self) -> int:
        return int(self.timestamps.shape[0])


def _connect_ro(db_path: Path) -> sqlite3.Connection:
    if not db_path.exists():
        raise FileNotFoundError(f"panel db not found: {db_path}")
    return sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)


def _ts_to_int(ts) -> int:
    """timestamp 可能是 int（sqlite 直查）或 datetime（DAL repo），统一转 unix 秒。"""
    if hasattr(ts, "timestamp"):
        return int(ts.timestamp())
    return int(ts)


def load_metric_series(
    db_path: Path,
    sub_category: str,
    metric_name: str,
    as_of: Optional[int] = None,
) -> RawSeries:
    """读取单个指标的原始观测时序（升序），复用现有 source 治理口径。

    PIT 截断：仅保留 timestamp ≤ as_of；并过滤 timestamp > now+1d 的明显未来脏数据。
    """
    con = _connect_ro(db_path)
    try:
        cur = con.execute(
            "SELECT source, metric_value, timestamp FROM mm_metrics "
            "WHERE sub_category = ? AND metric_name = ? ORDER BY timestamp ASC",
            (sub_category, metric_name),
        )
        raw_rows = cur.fetchall()
    finally:
        con.close()

    # 组装成 select_source_series 期望的 (source, metric_name, value, timestamp)
    rows = [(r[0], metric_name, r[1], r[2]) for r in raw_rows if r[1] is not None]

    governance = "select_source_series"
    try:
        # 延迟导入：exogenous_data_bridge 顶层 import torch；无 torch 环境降级合并
        from dreambuddy_evolution.core.exogenous_data_bridge import select_source_series

        ts_vals = select_source_series(rows, sub_category, metric_name)
    except Exception:
        governance = "fallback_merge"
        ts_vals = sorted(
            [(_ts_to_int(r[3]), float(r[2])) for r in rows],
            key=lambda x: x[0],
        )

    # PIT 截断 + 未来脏数据过滤
    hard_cap = int(time.time()) + FUTURE_TOLERANCE_SEC
    as_of_i = int(as_of) if as_of is not None else None
    ts_list: list[int] = []
    val_list: list[float] = []
    for ts, val in ts_vals:
        ti = _ts_to_int(ts)
        if ti > hard_cap:
            continue  # 未来脏数据
        if as_of_i is not None and ti > as_of_i:
            continue  # PIT：t 时点决策只用 t ≤ as_of
        ts_list.append(ti)
        val_list.append(float(val))

    ts = np.asarray(ts_list, dtype=np.int64)
    vals = np.asarray(val_list, dtype=float)
    return RawSeries(
        sub_category=sub_category,
        metric_name=metric_name,
        timestamps=ts,
        values=vals,
        available_at=ts.copy(),
        source_governance=governance,
    )


def list_available_metrics(db_path: Path) -> list[tuple[str, str, int]]:
    """列出面板中所有 (sub_category, metric_name, 样本数)，供审计。"""
    con = _connect_ro(db_path)
    try:
        cur = con.execute(
            "SELECT sub_category, metric_name, COUNT(*) FROM mm_metrics "
            "GROUP BY sub_category, metric_name ORDER BY sub_category"
        )
        return [tuple(r) for r in cur.fetchall()]
    finally:
        con.close()
