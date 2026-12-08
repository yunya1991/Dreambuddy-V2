"""H7 回填公共工具：EOD 时间戳对齐 + 幂等写入 mm_metrics。

行结构：Row = (source, sub_category, metric_name, value, timestamp_unix_sec)
主键：(source, sub_category, metric_name, timestamp) → INSERT OR REPLACE 幂等。
仅负责 mm_metrics 写入；vintage 快照由各脚本 main() 写入后按需追加。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

DAY = 86400
Row = tuple[str, str, str, float, int]


def eod_ts(date_str: str) -> int:
    """'YYYY-MM-DD' → 该日 UTC 日末（23:59:59）的 unix 秒。

    与 A1 审计 EOD 对齐口径一致：观测日结束即对当日决策可见。
    """
    dt = datetime.strptime(date_str[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return int(dt.timestamp()) + DAY - 1


def eod_ts_from_unix(ts_sec: float) -> int:
    """任意 unix 秒 → 所在 UTC 日的日末（23:59:59）。"""
    d = datetime.fromtimestamp(float(ts_sec), tz=timezone.utc)
    base = int(d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    return base + DAY - 1


def write_rows(
    db_path: Path | str,
    rows: Iterable[Row],
    dry_run: bool = False,
) -> tuple[int, int]:
    """幂等写入 mm_metrics。返回 (新增条数, 替换条数)。

    - 跳过 value is None 的行（缺失不伪造）。
    - dry_run=True 不写库，返回 (预计写入数, 0)。
    - 替换条数 = 这批主键中写入前已存在的行数（用于幂等校验）。
    """
    valid: list[Row] = []
    for r in rows:
        s, sub, m, v, t = r
        if v is None:
            continue
        try:
            valid.append((s, sub, m, float(v), int(t)))
        except (TypeError, ValueError):
            continue
    if not valid:
        return (0, 0)
    if dry_run:
        return (len(valid), 0)

    dbp = str(db_path)
    con = sqlite3.connect(dbp)
    try:
        cur = con.cursor()
        # 统计将被替换的主键数
        keys = list({(s, sub, m, t) for (s, sub, m, _v, t) in valid})
        replaced = 0
        for i in range(0, len(keys), 400):
            chunk = keys[i : i + 400]
            cond = " OR ".join(
                ["(source=? AND sub_category=? AND metric_name=? AND timestamp=?)"] * len(chunk)
            )
            params = [x for key in chunk for x in key]
            replaced += cur.execute(
                f"SELECT COUNT(*) FROM mm_metrics WHERE {cond}", params
            ).fetchone()[0]
        before = cur.execute("SELECT COUNT(*) FROM mm_metrics").fetchone()[0]
        cur.executemany(
            "INSERT OR REPLACE INTO mm_metrics "
            "(source, sub_category, metric_name, metric_value, timestamp) VALUES (?,?,?,?,?)",
            valid,
        )
        con.commit()
        after = cur.execute("SELECT COUNT(*) FROM mm_metrics").fetchone()[0]
        new = after - before
    finally:
        con.close()
    return (new, replaced)
