"""华尔街见闻深度正文 → p3a/p3b 训练语料补充（SPEC-WSCN-DEEP-CORPUS v0.1 §3 C2）。

背景：p3a/p3b 原本只吃 `backfill/odaily_p0/contents.jsonl`（odaily 单源 ~5 篇/天），
华尔街见闻深度文章正文虽已落 `data_center/events/bodies.jsonl`，却从未进入训练语料。

纪律：
  1. 只读 bodies.jsonl，不写；
  2. 输出与 odaily contents 行同构（id/title/content_text/content_len/date_published/fetch_ok）；
  3. `P3_CORPUS_WSCN=0` 一键关闭（回滚 / 对照实验）；
  4. 失败率优先：缺文件、坏行、字段异常一律跳过（FAIL-OPEN），不影响 odaily 语料。
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_REPO = Path(__file__).resolve().parents[3]
BODIES_PATH = _REPO / "18-数据获取中心" / "data_center" / "events" / "bodies.jsonl"

SOURCE = "wallstreetcn"
# bodies 无 subtype 字段：用正文长度近似区分「深度长文」与「快讯短讯」
MIN_CONTENT_LEN = 300
WINDOW_DAYS = 30


def _enabled() -> bool:
    return str(os.getenv("P3_CORPUS_WSCN", "1")).strip().lower() not in {"0", "false", "no"}


def _parse_iso(value: Any) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def load_wscn_deep_rows(
    bodies_path: Path | None = None,
    *,
    days: int = WINDOW_DAYS,
    min_len: int = MIN_CONTENT_LEN,
    now: datetime | None = None,
) -> list[dict]:
    """返回 bodies.jsonl 中近 `days` 天的华尔街见闻深度正文（odaily 同构行）。"""
    if not _enabled():
        return []
    path = Path(bodies_path or BODIES_PATH)
    if not path.is_file():
        logger.warning("bodies.jsonl 不存在，跳过华尔街见闻深度语料: %s", path)
        return []

    now = now or datetime.now(timezone.utc)
    start = now - timedelta(days=days)
    rows: list[dict] = []
    bad = 0
    try:
        with path.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    bad += 1
                    continue
                if not isinstance(rec, dict) or rec.get("source") != SOURCE:
                    continue
                if rec.get("fetch_ok") is False:
                    continue
                text = str(rec.get("content_text") or "")
                if len(text) < min_len:
                    continue
                published = _parse_iso(rec.get("date_published"))
                if published is None or not (start <= published <= now):
                    continue
                rows.append(
                    {
                        "id": rec.get("id"),
                        "title": str(rec.get("title") or "")[:80],
                        "content_text": text,
                        "content_len": len(text),
                        "date_published": str(rec.get("date_published") or ""),
                        "fetch_ok": True,
                        "source": SOURCE,
                    }
                )
    except OSError as exc:  # FAIL-OPEN：语料补充失败不得影响主链
        logger.warning("bodies.jsonl 读取失败（降级为 odaily 单源）: %s", exc)
        return []

    if bad:
        logger.warning("bodies.jsonl 存在 %d 行解析失败（已跳过）", bad)
    return rows
