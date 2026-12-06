"""40 宏观约束适配器（23 侧 caps 接入）测试。

契约：SPEC v0.4 §3.7 / PLAN P3-1。
默认 shadow：只输出 caps 供观测，不改变实盘定容；MACRO_CONSTRAINT_ENFORCE=true 才切 live。
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dreambuddy_evolution.adapters import macro_constraint_adapter as mca


def _iso(hours: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


def _macro_file(tmp_path: Path, *, stale: bool = False, per_class=None) -> Path:
    payload = {
        "schema": "macro_constraint.v1",
        "generated_at": _iso(-1),
        "expires_at": _iso(23),
        "source_version": "40-p1p4",
        "caps": {
            "gross_exposure_pct": 0.60,
            "per_class_pct": per_class
            or {"crypto_usdt": 0.35, "us_stock": 0.20, "precious_metal": 0.15},
            "per_symbol_pct": 0.10,
            "leverage_cap": 3.0,
            "concentration_cap": 0.40,
        },
        "regime": {"real_cycle_state": "cutting", "confidence": "medium"},
        "confidence": 0.6,
        "stale": stale,
        "degraded": [],
    }
    path = tmp_path / "macro_constraint.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _patch(monkeypatch, path: Path) -> None:
    monkeypatch.setattr(mca, "_MACRO_CONSTRAINT_PATH", str(path))
    # 隔离生产 cycle_state.json：否则真实文件会让缺失用例读到上下文视图，测试非 hermetic
    monkeypatch.setattr(
        mca, "_CYCLE_STATE_PATH", str(Path(path).parent / "_missing_cycle_state.json")
    )
    monkeypatch.delenv("MACRO_CONSTRAINT_PATH", raising=False)
    monkeypatch.delenv("MACRO_CONSTRAINT_ENFORCE", raising=False)


def test_40_caps_shadow_by_default(monkeypatch, tmp_path):
    path = _macro_file(tmp_path)
    _patch(monkeypatch, path)

    out = mca.load_macro_constraint("crypto_usdt")

    assert out["available"] is True
    assert out["source"] == "40-macro-constraint"
    assert out["mode"] == "shadow"
    assert out["aggregate_position_cap_pct"]["crypto_usdt"] == 0.35
    assert out["per_class_cap"]["us_stock"] == 0.20
    assert out["band_upper_pct"] == 35.0
    assert out["exposure_hint"] == 1.0
    assert out["allocation"] == {"crypto_usdt": 1.0}
    assert out["leverage_cap"] == 3.0
    assert out["stale"] is False


def test_enforce_env_switches_mode_live(monkeypatch, tmp_path):
    path = _macro_file(tmp_path)
    _patch(monkeypatch, path)
    monkeypatch.setenv("MACRO_CONSTRAINT_ENFORCE", "true")

    out = mca.load_macro_constraint("crypto_usdt")

    assert out["mode"] == "live"


def test_missing_40_file_keeps_context_only(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path / "missing.json")

    out = mca.load_macro_constraint("crypto_usdt")

    assert out["available"] is False
    assert out["mode"] == "shadow"
    assert "aggregate_position_cap_pct" not in out


def test_expired_40_marks_stale(monkeypatch, tmp_path):
    path = _macro_file(tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["expires_at"] = _iso(-1)
    path.write_text(json.dumps(payload), encoding="utf-8")
    _patch(monkeypatch, path)

    out = mca.load_macro_constraint("crypto_usdt")

    assert out["stale"] is True
    assert "expired" in out["degraded"]


def test_entry_runner_wires_macro_constraint_fn():
    src = (
        Path(__file__).resolve().parents[1] / "dreambuddy_evolution" / "scripts" / "entry_runner.py"
    ).read_text(encoding="utf-8")
    assert "macro_constraint_fn=load_macro_constraint" in src
    # 定容输入必须接线：资产分类与已用名义，否则 caps 对所有标的退化为同一类、used 恒 0
    assert "asset_class_fn=_coarse_asset_class" in src
    assert "used_notional_fn=lambda: _positions_snapshot(" in src


def _macro_file_full(tmp_path: Path) -> Path:
    """含 per_class_allocation + direction_bias_range 的完整 macro_constraint（defensive 档）。"""
    payload = {
        "schema": "macro_constraint.v1",
        "generated_at": _iso(-1),
        "expires_at": _iso(23),
        "source_version": "40-p1p4",
        "caps": {
            "gross_exposure_pct": 0.35,
            "per_class_pct": {
                "crypto_usdt": 0.20,
                "us_stock": 0.12,
                "precious_metal": 0.10,
            },
            "per_symbol_pct": 0.06,
            "leverage_cap": 2.0,
            "concentration_cap": 0.30,
        },
        "per_class_allocation": {
            "crypto_usdt": 0.40,
            "us_stock": 0.30,
            "precious_metal": 0.30,
        },
        "direction_bias_range": {"crypto_usdt": [-0.3, 0.2]},
        "regime": {},
        "confidence": 0.85,
        "stale": False,
        "degraded": [],
    }
    path = tmp_path / "macro_full.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_adapter_outputs_real_allocation_weights(monkeypatch, tmp_path):
    """per_class_allocation 必须透传给消费方（替代旧的 {cls:1.0} 硬编码）。"""
    path = _macro_file_full(tmp_path)
    _patch(monkeypatch, path)
    monkeypatch.setenv("MACRO_CONSTRAINT_ENFORCE", "true")

    out = mca.load_macro_constraint("crypto_usdt")

    assert out["mode"] == "live"
    alloc = out["allocation"]
    assert alloc["crypto_usdt"] == 0.40
    assert alloc["us_stock"] == 0.30
    assert alloc["precious_metal"] == 0.30


def test_adapter_outputs_direction_bias_range_normalized(monkeypatch, tmp_path):
    """direction_bias_range 解析为 {cls: (lo, hi)}（与 13 constraint_envelope 同口径）。"""
    path = _macro_file_full(tmp_path)
    _patch(monkeypatch, path)

    out = mca.load_macro_constraint("crypto_usdt")
    rng = out["direction_bias_range"]["crypto_usdt"]
    assert tuple(rng) == (-0.3, 0.2)


def test_adapter_all_macro_caps_present(monkeypatch, tmp_path):
    """7 字段全部出现在 adapter 输出。"""
    path = _macro_file_full(tmp_path)
    _patch(monkeypatch, path)

    out = mca.load_macro_constraint("crypto_usdt")
    for key in (
        "per_symbol_pct",
        "gross_exposure_pct",
        "leverage_cap",
        "concentration_cap",
        "per_class_allocation",
        "direction_bias_range",
        "per_class_cap",
    ):
        assert key in out, f"missing {key}"
