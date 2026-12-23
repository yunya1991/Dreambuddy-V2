"""T5 RED — 7 域只读反向登记测试（先红后绿）。

重点不是"能不能扫到文件"，而是三件事：
1) 目标域文件在运行前后 hash 完全不变（只读可验证）；
2) 产物缺失只记缺口，绝不臆造；
3) dry-run 不写 registry。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest


def _write(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    path.write_text(text, encoding="utf-8")


def _fake_root(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    _write(
        root / "29-事件驱动策略系统" / "models" / "model_manifest.json",
        {
            "version": 4,
            "data_window": {"first_day": "2024-01-01"},
            "threshold_policy": "weak_band",
            "gate": {"live_allowed": False},
            "metrics_valid": {"brier_m1_cal": 0.21},
        },
    )
    _write(
        root
        / "23-四层闭环自进化交易架构"
        / "dreambuddy_evolution"
        / "data"
        / "promotion_gate_report.json",
        {"gate": "promotion", "n_origins": 60},
    )
    _write(root / "40-周期神经网络系统" / "p5_model_status.json", {"trained": True})
    return root


def _seed_registry(tmp_path: Path) -> Path:
    path = tmp_path / "registry.json"
    _write(
        path,
        {
            "version": 1,
            "aliases": {"champion": None, "challenger": None},
            "alias_history": {"champion": [], "challenger": []},
            "models": {},
        },
    )
    return path


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------- 扫描与覆盖


def test_scan_29_detects_four_dimensions(backfill_mod, tmp_path):
    root = _fake_root(tmp_path)
    scan = backfill_mod.scan_domain(root, "29", backfill_mod.DOMAIN_SPECS["29"])
    assert scan["artifact_count"] == 1
    assert scan["coverage"] == {
        "manifest": True,
        "split": True,
        "calibration": True,
        "gate": True,
    }
    assert scan["gaps"] == []


def test_missing_domain_is_gap_not_invention(backfill_mod, tmp_path):
    root = _fake_root(tmp_path)
    scan = backfill_mod.scan_domain(root, "11", backfill_mod.DOMAIN_SPECS["11"])
    assert scan["artifact_count"] == 0
    assert any("未发现任何可用产物" in gap for gap in scan["gaps"])
    assert scan["coverage"]["manifest"] is False


def test_scan_40_manifest_only(backfill_mod, tmp_path):
    root = _fake_root(tmp_path)
    scan = backfill_mod.scan_domain(root, "40", backfill_mod.DOMAIN_SPECS["40"])
    assert scan["coverage"]["manifest"] is True
    assert scan["coverage"]["gate"] is False  # 只有 trained 字段，不算门禁证据


# ---------------------------------------------------------------- 只读与落盘


def test_readonly_snapshot_unchanged(backfill_mod, tmp_path):
    root = _fake_root(tmp_path)
    report = backfill_mod.run_backfill(
        root=root,
        registry_path=_seed_registry(tmp_path),
        out_path=None,
        domains=["29", "23", "40"],
        dry_run=True,
    )
    assert report["readonly"]["unchanged"] is True
    assert report["readonly"]["files_checked"] == 3


def test_dry_run_does_not_modify_registry(backfill_mod, tmp_path):
    root = _fake_root(tmp_path)
    registry_path = _seed_registry(tmp_path)
    before = _sha(registry_path)
    backfill_mod.run_backfill(
        root=root,
        registry_path=registry_path,
        out_path=None,
        domains=["29"],
        dry_run=True,
    )
    assert _sha(registry_path) == before


def test_register_writes_models(backfill_mod, tmp_path):
    root = _fake_root(tmp_path)
    registry_path = _seed_registry(tmp_path)
    report = backfill_mod.run_backfill(
        root=root,
        registry_path=registry_path,
        out_path=None,
        domains=["29", "23", "40"],
        dry_run=False,
    )
    payload = json.loads(registry_path.read_text(encoding="utf-8"))
    assert set(payload["models"]) == set(report["registered_model_ids"])
    assert len(payload["models"]) == 3
    assert payload["models"]["29-models"]["domain"] == "29"
    assert payload["models"]["29-models"]["tier"] == 1


def test_report_written_and_parseable(backfill_mod, tmp_path):
    root = _fake_root(tmp_path)
    out_path = tmp_path / "reports" / "coverage.json"
    backfill_mod.run_backfill(
        root=root,
        registry_path=_seed_registry(tmp_path),
        out_path=out_path,
        domains=["29", "23", "40"],
        dry_run=False,
    )
    payload = json.loads(out_path.read_text(encoding="utf-8"))
    assert payload["summary"]["covered_domains"] == 3
    assert payload["summary"]["selected_domains"] == 3


def test_summary_counts_gaps(backfill_mod, tmp_path):
    root = _fake_root(tmp_path)
    report = backfill_mod.run_backfill(
        root=root,
        registry_path=_seed_registry(tmp_path),
        out_path=None,
        dry_run=True,
    )
    assert report["summary"]["selected_domains"] == 7
    assert report["summary"]["covered_domains"] == 3
    assert report["summary"]["gap_count"] > 0


def test_unknown_domain_rejected(backfill_mod, tmp_path):
    with pytest.raises(ValueError):
        backfill_mod.run_backfill(
            root=_fake_root(tmp_path),
            registry_path=_seed_registry(tmp_path),
            out_path=None,
            domains=["99"],
            dry_run=True,
        )
