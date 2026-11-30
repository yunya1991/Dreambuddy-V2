"""audit_rotation — 门禁审计按周归档、超期清理（REVIEW P2-2）。

口径：
    * 当前 ISO 周条目留在主 JSONL；
    * 早于本周但未超保留期 → 追加到 ``<stem>_archive/<year>-W<week>.jsonl``；
    * 超过 ``retain_days``（默认 180）→ 丢弃；
    * 时间无法解析 / 非 JSON 行 → 原样保留（FAIL-OPEN，不丢审计）；
    * 幂等：重复执行不会重复归档。

只处理文件，不涉及任何交易语义。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

__all__ = ["DEFAULT_RETAIN_DAYS", "rotate_audit"]

DEFAULT_RETAIN_DAYS = 180
_TIME_KEYS = ("updated_at", "ts", "created_at", "as_of")


def _parse_ts(entry: Mapping[str, Any]) -> datetime | None:
    for key in _TIME_KEYS:
        raw = entry.get(key)
        if not raw:
            continue
        try:
            parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    return None


def _week_key(moment: datetime) -> str:
    iso = moment.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def rotate_audit(
    path: str | Path,
    *,
    now: datetime | None = None,
    retain_days: int = DEFAULT_RETAIN_DAYS,
    archive_dir: str | Path | None = None,
) -> dict:
    """按周归档 + 超期清理；返回 kept/archived/dropped/archive_files。"""
    target = Path(path)
    moment = now or datetime.now(timezone.utc)
    empty = {"kept": 0, "archived": 0, "dropped": 0, "archive_files": []}
    if not target.is_file():
        return empty

    cutoff = moment - timedelta(days=max(0, int(retain_days)))
    week_start = (moment - timedelta(days=moment.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0
    )

    kept: list[str] = []
    archives: dict[str, list[str]] = {}
    archived = 0
    dropped = 0

    for line in target.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text:
            continue
        try:
            entry = json.loads(text)
        except ValueError:
            kept.append(line)
            continue
        timestamp = _parse_ts(entry) if isinstance(entry, Mapping) else None
        if timestamp is None:
            kept.append(line)
            continue
        if timestamp < cutoff:
            dropped += 1
            continue
        if timestamp < week_start:
            archives.setdefault(_week_key(timestamp), []).append(line)
            archived += 1
            continue
        kept.append(line)

    if not archives and not dropped:
        return {"kept": len(kept), "archived": 0, "dropped": 0, "archive_files": []}

    base = Path(archive_dir) if archive_dir else target.parent / f"{target.stem}_archive"
    if archives:
        base.mkdir(parents=True, exist_ok=True)
        for key, rows in archives.items():
            with (base / f"{key}.jsonl").open("a", encoding="utf-8") as handle:
                for row in rows:
                    handle.write(row + "\n")

    tmp_path = target.with_suffix(target.suffix + ".tmp")
    tmp_path.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
    os.replace(tmp_path, target)

    return {
        "kept": len(kept),
        "archived": archived,
        "dropped": dropped,
        "archive_files": sorted(f"{key}.jsonl" for key in archives),
    }
