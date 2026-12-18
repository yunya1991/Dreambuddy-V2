# -*- coding: utf-8 -*-
"""A-2：GR-F3 首次登记 baseline floor 须有 CLI 入口（人确认 approved_by，不可静默覆盖）。

覆盖 `api.cli floor-create`：接收 candidate JSON + approved_by → 复用
BaselineFloorRegistry.create 写 floor YAML；dry-run 不落盘；缺授权/覆盖/参数非法 fail-closed。
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
import yaml
from api.cli import EXIT_ERROR, EXIT_PASS, main
from core.incremental_value import BaselineFloorRegistry

CANDIDATE = {
    "run_id": "bt-oka-20261213-baseline",
    "metrics": {
        "cumulative_trade_return": {
            "value": -0.1164,
            "ci_lower": -0.15,
            "ci_upper": -0.08,
            "n": 213,
        }
    },
    "source": {"system": "OKA", "opt_id": "baseline", "data_hash": "b2589e995694"},
}


def _write(tmp_path: Path, name: str, payload: dict) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _run(tmp_path: Path, candidate: dict, *extra: str) -> tuple[int, str, Path]:
    out = io.StringIO()
    out_path = tmp_path / "oka-floor.yaml"
    code = main(
        [
            "floor-create",
            "--candidate",
            str(_write(tmp_path, "candidate.json", candidate)),
            "--out",
            str(out_path),
            "--strategy-id",
            "oka-journal-live",
            "--approved-by",
            "user:luke",
            "--directions",
            "cumulative_trade_return=gte",
            *extra,
        ],
        out=out,
    )
    return code, out.getvalue(), out_path


def test_floor_create_writes_registry_with_approved_by(tmp_path: Path) -> None:
    code, stdout, out_path = _run(tmp_path, CANDIDATE)
    assert code == EXIT_PASS, stdout
    assert out_path.is_file()
    registry = BaselineFloorRegistry.load(out_path)
    assert registry.strategy_id == "oka-journal-live"
    assert registry.approved_by == "user:luke"
    metric = registry.metrics["cumulative_trade_return"]
    assert metric["value"] == pytest.approx(-0.1164)
    assert metric["direction"] == "gte"
    assert metric["min_n"] == 100
    body = yaml.safe_load(out_path.read_text(encoding="utf-8"))
    assert body["version"] == "incremental-value-floor.v1"
    assert body["history"][0]["kind"] == "initial"


def test_floor_create_dry_run_does_not_write(tmp_path: Path) -> None:
    code, stdout, out_path = _run(tmp_path, CANDIDATE, "--dry-run")
    assert code == EXIT_PASS, stdout
    assert not out_path.exists()
    payload = json.loads(stdout)
    assert payload["dry_run"] is True
    assert payload["metrics"]["cumulative_trade_return"]["value"] == pytest.approx(-0.1164)


def test_floor_create_requires_approved_by(tmp_path: Path) -> None:
    out = io.StringIO()
    out_path = tmp_path / "oka-floor.yaml"
    code = main(
        [
            "floor-create",
            "--candidate",
            str(_write(tmp_path, "candidate.json", CANDIDATE)),
            "--out",
            str(out_path),
            "--strategy-id",
            "oka-journal-live",
            "--directions",
            "cumulative_trade_return=gte",
        ],
        out=out,
    )
    assert code == EXIT_ERROR
    assert not out_path.exists()
    assert "approved" in out.getvalue()


def test_floor_create_rejects_overwrite(tmp_path: Path) -> None:
    _run(tmp_path, CANDIDATE)
    out_path = tmp_path / "oka-floor.yaml"
    mtime_before = out_path.stat().st_mtime
    out = io.StringIO()
    code = main(
        [
            "floor-create",
            "--candidate",
            str(_write(tmp_path, "candidate2.json", CANDIDATE)),
            "--out",
            str(out_path),
            "--strategy-id",
            "oka-journal-live",
            "--approved-by",
            "user:luke",
            "--directions",
            "cumulative_trade_return=gte",
        ],
        out=out,
    )
    assert code == EXIT_ERROR
    assert out_path.stat().st_mtime == mtime_before


def test_floor_create_rejects_bad_direction(tmp_path: Path) -> None:
    out = io.StringIO()
    out_path = tmp_path / "oka-floor.yaml"
    code = main(
        [
            "floor-create",
            "--candidate",
            str(_write(tmp_path, "candidate.json", CANDIDATE)),
            "--out",
            str(out_path),
            "--strategy-id",
            "oka-journal-live",
            "--approved-by",
            "user:luke",
            "--directions",
            "cumulative_trade_return=sideways",
        ],
        out=out,
    )
    assert code == EXIT_ERROR
    assert not out_path.exists()


def test_floor_create_run_id_defaults_to_candidate(tmp_path: Path) -> None:
    code, _stdout, out_path = _run(tmp_path, CANDIDATE)
    assert code == EXIT_PASS
    registry = BaselineFloorRegistry.load(out_path)
    assert registry.run_id == CANDIDATE["run_id"]
