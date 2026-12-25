"""Report source-local candidate coverage without publishing labels or writing files."""

import argparse
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

CLASSES = (
    "macro_policy",
    "macro_data",
    "geopolitics",
    "tech_innovation",
    "industry_news",
    "single_asset",
)
MACRO_HINTS = {
    "monetary_policy": "macro_policy",
    "fiscal_policy": "macro_policy",
    "macro_data": "macro_data",
}
HINTS_39 = MACRO_HINTS | {
    "fomc": "macro_policy",
    "rate_decision": "macro_policy",
    "cpi": "macro_data",
    "nfp": "macro_data",
    "earnings": "single_asset",
    "buyback": "single_asset",
    "dividend": "single_asset",
}


def zoned_time(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.utcoffset() is not None else None


def scan(path, source):
    legacy = source == "29"
    hints = MACRO_HINTS if legacy else HINTS_39
    events = {}
    bad = missing = 0
    earliest = latest = None
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError("expected object")
            except ValueError:
                bad += 1
                continue
            key = row.get("event_id" if legacy else "trace_id")
            if not isinstance(key, (str, int)) or isinstance(key, bool) or not str(key).strip():
                missing += 1
                continue
            event = events.setdefault(str(key), [set(), False, False, False])
            nested = row.get("event")
            hint = (
                row.get("event_type")
                if legacy
                else (nested.get("type") if isinstance(nested, dict) else None)
            )
            event[0].add(hints.get(hint) if isinstance(hint, str) else None)
            event[1] |= bool(row.get("title" if legacy else "raw"))
            event[2] |= bool(row.get("body_ref"))
            event[3] |= zoned_time(row.get("available_at")) is not None
            stamp = zoned_time(row.get("ts" if legacy else "timestamp"))
            if stamp is not None:
                earliest = stamp if earliest is None else min(earliest, stamp)
                latest = stamp if latest is None else max(latest, stamp)

    counts = Counter(dict.fromkeys(CLASSES, 0))
    unmapped = conflicting = 0
    for candidates, *_ in events.values():
        if len(candidates) > 1:
            conflicting += 1
        elif candidates == {None}:
            unmapped += 1
        else:
            counts[next(iter(candidates))] += 1
    return {
        "events": len(events),
        "candidate_counts": dict(counts),
        "unmapped": unmapped,
        "conflicting": conflicting,
        "invalid_rows": bad,
        "missing_id": missing,
        "text_events": sum(event[1] for event in events.values()),
        "body_ref_events": sum(event[2] for event in events.values()),
        "explicit_available_time_events": sum(event[3] for event in events.values()),
        "reported_time_min": earliest.isoformat() if earliest else None,
        "reported_time_max": latest.isoformat() if latest else None,
        "rights": dict.fromkeys(("storage", "external_model", "training"), "unknown"),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source29", type=Path)
    parser.add_argument("--source39", type=Path)
    args = parser.parse_args()
    sources = {"29": args.source29, "39": args.source39}
    if not any(sources.values()):
        parser.error("provide at least one source")
    try:
        results = {name: scan(path, name) for name, path in sources.items() if path is not None}
    except (OSError, UnicodeError) as exc:
        parser.error(str(exc))
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
