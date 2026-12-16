"""Shadow-only FTC lifecycle review on a temporary copy of state.

This command never changes tracks in the source database.  It is intentionally
not scheduled and does not install a policy into ``ftc_meta``.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from dreambuddy_evolution.adapters.ftc_orchestrator import FTCOrchestrator

CANDIDATE_POLICY_VERSION = "candidate-online-shadow-v1"

# Unapproved starting point for offline/shadow discussion only.  Promotion
# requires both execution and direction evidence; demotion also requires the
# same minimum samples so a tiny losing streak cannot kill a track.
CANDIDATE_POLICY: dict[str, Any] = {
    "version": CANDIDATE_POLICY_VERSION,
    "enabled": False,
    "mode": "shadow_review",
    "approval_status": "candidate_not_approved_for_real_transition",
    "rules": [
        {
            "rule_id": "candidate_explore_to_mixed",
            "from": "explore",
            "to": "mixed",
            "min_n_live_execution": 30,
            "min_n_live_direction": 60,
            "min_execution_ess": 0.55,
            "min_direction_ess": 0.52,
            "min_execution_h": 0.52,
            "min_direction_h": 0.52,
        },
        {
            "rule_id": "candidate_mixed_to_exploit",
            "from": "mixed",
            "to": "exploit",
            "min_n_live_execution": 50,
            "min_n_live_direction": 100,
            "min_execution_ess": 0.60,
            "min_direction_ess": 0.55,
            "min_execution_h": 0.52,
            "min_direction_h": 0.52,
        },
        {
            "rule_id": "candidate_exploit_to_mixed_underperformance",
            "from": "exploit",
            "to": "mixed",
            "min_n_live_execution": 30,
            "min_n_live_direction": 60,
            "max_execution_h": 0.45,
            "max_direction_h": 0.45,
        },
        {
            "rule_id": "candidate_mixed_to_discard_persistent_failure",
            "from": "mixed",
            "to": "discard",
            "min_n_live_execution": 50,
            "min_n_live_direction": 100,
            "max_execution_h": 0.40,
            "max_direction_h": 0.40,
        },
    ],
}


def review_on_copy(
    state_path: str | Path,
    policy: dict[str, Any],
) -> dict[str, Any]:
    """Back up state, then run the mutable orchestrator only on the copy."""
    source_path = Path(state_path)
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    with tempfile.TemporaryDirectory(prefix="ftc-shadow-review-") as tmp:
        copy_path = Path(tmp) / "ftc_state.sqlite3"
        source = sqlite3.connect(f"file:{source_path}?mode=ro", uri=True)
        target = sqlite3.connect(copy_path)
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()
        orchestrator = FTCOrchestrator(state_path=copy_path)
        orchestrator._store.set_meta("ftc_lifecycle_policy", policy)
        stats = orchestrator.promote_demote(shadow=True)
        decisions = orchestrator._store.list_lifecycle_decisions(limit=10000)
        recent = [item for item in decisions if item.get("rule_version") == policy.get("version")]
        return {
            "source_state": str(source_path),
            "source_modified": False,
            "policy_version": policy.get("version"),
            "mode": "shadow_review",
            "stats": stats,
            "decisions": [
                {
                    "ftc_id": item["ftc_id"],
                    "from_track": item["from_track"],
                    "to_track": item["to_track"],
                    "reason": item["reason"],
                    "n_live_execution": item["n_live_execution"],
                    "n_live_direction": item["n_live_direction"],
                    "details": item["details"],
                }
                for item in recent
            ],
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-db", required=True)
    parser.add_argument(
        "--policy-json",
        default="",
        help="Optional approved/candidate policy JSON; defaults to built-in candidate.",
    )
    parser.add_argument("--output", default="", help="Optional report JSON path")
    args = parser.parse_args(argv)
    policy = (
        json.loads(Path(args.policy_json).read_text(encoding="utf-8"))
        if args.policy_json
        else CANDIDATE_POLICY
    )
    report = review_on_copy(args.state_db, policy)
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
