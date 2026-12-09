#!/usr/bin/env python3
"""归档融合 shadow 快照（幂等，供上线前与基线做配对对比）。"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_RUNTIME = BASE_DIR / "runtime"
SNAPSHOT_FILES = (
    "event_fusion_state.json",
    "event_scenario_evidence.json",
    "event_fusion_gate_calibration.json",
    "event_fusion_veto_state.json",
    "event_fusion_veto_state.shadow.json",
    "event_fusion_consistency.json",
    "event_veto_state.json",
    "cycle_forecasts.json",
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def archive(
    *,
    runtime_dir: str | Path = DEFAULT_RUNTIME,
    day: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    runtime = Path(runtime_dir)
    moment = now or datetime.now(timezone.utc)
    label = day or moment.astimezone(timezone.utc).date().isoformat()
    target = runtime / "history" / label
    target.mkdir(parents=True, exist_ok=True)

    copied = []
    for name in SNAPSHOT_FILES:
        source = runtime / name
        if source.is_file():
            shutil.copy2(source, target / name)
            copied.append(name)
    if not copied:
        return {"archived": False, "day": label, "reason": "no_snapshot_files"}

    record = {
        "day": label,
        "as_of": moment.astimezone(timezone.utc).isoformat(),
        "files": {name: _sha256(target / name) for name in copied},
    }
    index = runtime / "history" / "index.jsonl"
    kept = []
    if index.is_file():
        for line in index.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("day") != label:
                kept.append(row)
    kept.append(record)
    kept.sort(key=lambda row: str(row.get("day")))
    index.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in kept) + "\n", encoding="utf-8"
    )
    return {"archived": True, "day": label, "files": sorted(copied), "path": str(target)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="归档融合 shadow 快照")
    parser.add_argument("--runtime", default=str(DEFAULT_RUNTIME))
    parser.add_argument("--day", default=None)
    args = parser.parse_args(argv)
    result = archive(runtime_dir=args.runtime, day=args.day)
    print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
