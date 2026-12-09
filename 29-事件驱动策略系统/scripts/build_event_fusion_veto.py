#!/usr/bin/env python3
"""把融合信号投影为独立 VetoState；默认 shadow，绝不隐式覆盖现有门禁文件。"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from event_driven.fusion_gate_engine import evaluate_signals  # noqa: E402
from event_driven.fusion_veto_projection import project_veto_state  # noqa: E402

DEFAULT_FUSION = BASE_DIR / "runtime" / "event_fusion_state.json"
DEFAULT_CALIBRATION = BASE_DIR / "runtime" / "event_fusion_gate_calibration.json"
DEFAULT_SHADOW_OUT = BASE_DIR / "runtime" / "event_fusion_veto_state.shadow.json"
DEFAULT_LIVE_OUT = BASE_DIR / "runtime" / "event_fusion_veto_state.json"
DEFAULT_AUDIT = BASE_DIR / "runtime" / "event_fusion_gate_audit.jsonl"
CALIBRATION_SCHEMA = "event_fusion_gate_calibration.v1"


def _load(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _audit_id(payload: dict[str, Any]) -> str:
    material = json.dumps(
        {
            "mode": payload.get("mode"),
            "updated_at": payload.get("updated_at"),
            "counts": payload.get("counts"),
            "targets": [
                {"forecast_id": row.get("forecast_id"), "strength": row.get("strength")}
                for row in payload.get("targets") or []
            ],
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


def _append_audit(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        for line in reversed(path.read_text(encoding="utf-8").splitlines()[-5:]):
            if not line.strip():
                continue
            try:
                if json.loads(line).get("audit_id") == record["audit_id"]:
                    return
            except ValueError:
                continue
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def build(
    *,
    fusion_path: str | Path = DEFAULT_FUSION,
    calibration_path: str | Path = DEFAULT_CALIBRATION,
    out_path: str | Path | None = None,
    audit_path: str | Path | None = DEFAULT_AUDIT,
    now: datetime | None = None,
    live: bool = False,
    enforce_layers: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    fusion = _load(fusion_path)
    calibration = _load(calibration_path)
    if not isinstance(fusion, dict) or not isinstance(calibration, dict):
        raise ValueError("invalid_projection_input")
    if calibration.get("schema_version") != CALIBRATION_SCHEMA:
        raise ValueError("invalid_gate_calibration_schema")
    scores = calibration.get("scores")
    if not isinstance(scores, dict):
        raise ValueError("invalid_gate_calibration_scores")
    if live and calibration.get("mode") != "live":
        raise ValueError("live_calibration_required")

    mode = "live" if live else "shadow"
    if out_path is not None:
        target_path = Path(out_path)
    else:
        target_path = DEFAULT_LIVE_OUT if live else DEFAULT_SHADOW_OUT
    moment = now or datetime.now(timezone.utc)
    layers: dict[str, Any] | None = None
    if enforce_layers:
        layers = evaluate_signals(fusion, scores, now=moment)
        approved = layers["approved"]
        fusion = {
            **fusion,
            "signals": [
                signal
                for signal in fusion.get("signals") or []
                if str((signal.get("payload") or {}).get("forecast_id") or signal.get("signal_id"))
                in approved
            ],
        }
        scores = approved
    payload = project_veto_state(
        fusion,
        scores,
        now=moment,
        mode=mode,
    )
    if not dry_run:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = target_path.with_suffix(target_path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(target_path)
        if audit_path is not None:
            _append_audit(
                Path(audit_path),
                {
                    "audit_id": _audit_id(payload),
                    "as_of": payload["updated_at"],
                    "mode": payload["mode"],
                    "counts": payload["counts"],
                    "rejections": payload["rejections"],
                    "targets": payload["targets"],
                    "calibration_n": calibration.get("n"),
                    "coverage": calibration.get("coverage"),
                    "output": str(target_path),
                    "layers": {
                        "enabled": bool(enforce_layers),
                        "rejected": (layers or {}).get("rejected", {}),
                        "decisions": (layers or {}).get("decisions", []),
                    },
                },
            )
    return {
        "mode": mode,
        "counts": payload["counts"],
        "rejections": payload["rejections"],
        "out": str(target_path),
        "audit": str(audit_path) if (audit_path and not dry_run) else None,
        "layers": (layers or {}).get("rejected") if enforce_layers else None,
        "written": not dry_run,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="29 融合预测 → 22 VetoState 受控投影")
    parser.add_argument("--fusion", default=str(DEFAULT_FUSION))
    parser.add_argument("--calibration", default=str(DEFAULT_CALIBRATION))
    parser.add_argument("--out", default=None)
    parser.add_argument("--audit", default=str(DEFAULT_AUDIT))
    parser.add_argument("--no-audit", action="store_true")
    parser.add_argument(
        "--live", action="store_true", help="需 live 校准文件，默认写 live 门禁文件"
    )
    parser.add_argument(
        "--enforce-layers",
        action="store_true",
        help="启用 phase/质量/语义/强度分层判定后再投影（默认关闭）",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = build(
            fusion_path=args.fusion,
            calibration_path=args.calibration,
            out_path=args.out,
            audit_path=None if args.no_audit else args.audit,
            live=args.live,
            enforce_layers=args.enforce_layers,
            dry_run=args.dry_run,
        )
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "reason": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
