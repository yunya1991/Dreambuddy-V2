"""P0-1 测试：40 全局宏观约束生成器（macro_constraint.v1）。

覆盖验收点：
- --dry-run 输出合法 schema；
- 缺输入 stale=true 且 caps 不放开；
- 过期输入按 TTL 衰减收紧；
- 连续 2 期 hysteresis；
- 单日变化限幅 ±10%；
- 原子写（无残留 .tmp）。

全部用例离线执行，不依赖 40 现网产出物。
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

_40_ROOT = Path(__file__).resolve().parent.parent
_40_SCRIPTS = _40_ROOT / "scripts"
if str(_40_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_40_SCRIPTS))

import p4b_macro_constraint as mc  # noqa: E402

PARAMS = mc.load_params()
NOW = datetime(2026, 12, 2, tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def make_cycle(*, conf: str = "high", gen: datetime = NOW, btc_above: bool = True) -> dict:
    return {
        "generated_at": _iso(gen),
        "real_cycle": {"state": "cutting", "confidence": conf},
        "technical_anchor": {
            "generated_at": _iso(gen),
            "assets": {"BTC/USDT": {"above": btc_above, "ma200": 100.0}},
        },
    }


def make_transmission(*, regime: str = "bull_trend", gen: datetime = NOW) -> dict:
    return {"generated_at": _iso(gen), "state": "expanding", "regime": regime}


def make_washout(*, weakness_ratio: float = 0.0, gen: datetime = NOW) -> dict:
    n = 10
    n_weak = int(round(weakness_ratio * n))
    verdicts = {}
    for i in range(n):
        label = "weakness" if i < n_weak else "unknown"
        verdicts[f"SYM{i}"] = {"label": label, "confidence": 0.5}
    return {"generated_at": _iso(gen), "verdicts": verdicts}


def make_rotation(*, gen: datetime = NOW) -> dict:
    return {"generated_at": _iso(gen), "merrill_clock": {"quadrant": "recovery"}}


def make_inputs(
    *,
    conf: str = "high",
    regime: str = "bull_trend",
    weakness_ratio: float = 0.0,
    gen: datetime = NOW,
) -> dict:
    return {
        "cycle_state": make_cycle(conf=conf, gen=gen),
        "sector_transmission": make_transmission(regime=regime, gen=gen),
        "washout_verdicts": make_washout(weakness_ratio=weakness_ratio, gen=gen),
        "asset_rotation": make_rotation(gen=gen),
    }


def build(inputs: dict, prev: dict | None = None, now: datetime = NOW) -> dict:
    return mc.build_constraint(inputs=inputs, params=PARAMS, prev=prev, now=now)


# ── 1. schema ────────────────────────────────────────────────────


def test_build_schema_valid():
    r = build(make_inputs())
    assert r["schema"] == "macro_constraint.v1"
    for key in (
        "generated_at",
        "expires_at",
        "source_version",
        "regime",
        "caps",
        "per_class_allocation",
        "direction_bias_range",
        "confidence",
        "stale",
        "degraded",
        "inputs",
        "constraint_state",
        "hysteresis",
    ):
        assert key in r
    alloc = r["per_class_allocation"]
    assert isinstance(alloc, dict) and len(alloc) > 0
    caps = r["caps"]
    for key in (
        "gross_exposure_pct",
        "per_class_pct",
        "per_symbol_pct",
        "leverage_cap",
        "concentration_cap",
    ):
        assert key in caps
    assert isinstance(caps["per_class_pct"], dict)
    assert 0.0 <= r["confidence"] <= 1.0
    assert r["stale"] is False
    assert r["regime"]["real_cycle_state"] == "cutting"
    assert r["regime"]["btc_ma200_above"] is True
    assert r["regime"]["sector_regime"] == "bull_trend"


def test_build_is_deterministic():
    assert build(make_inputs()) == build(make_inputs())


# ── 2. 缺输入 fail-safe：stale=true 且 caps 不放开 ────────────────


def test_missing_inputs_stale_and_caps_not_loosened():
    prev = build(make_inputs())  # risk_on
    r = build({}, prev=prev)
    assert r["stale"] is True
    assert "cycle_state_missing" in r["degraded"]
    assert r["caps"]["gross_exposure_pct"] <= prev["caps"]["gross_exposure_pct"]
    for cls, cap in r["caps"]["per_class_pct"].items():
        assert cap <= prev["caps"]["per_class_pct"][cls] + 1e-9
    assert r["caps"]["leverage_cap"] <= prev["caps"]["leverage_cap"]


def test_stale_without_prev_uses_most_restrictive():
    r = build({})
    assert r["stale"] is True
    assert r["degraded"]
    neutral_gross = PARAMS["states"]["neutral"]["gross_exposure_pct"]
    assert r["caps"]["gross_exposure_pct"] <= neutral_gross


def test_expired_inputs_decay_previous_caps():
    prev = build(make_inputs())  # fresh risk_on at NOW
    old = NOW - timedelta(hours=72)
    r = build(make_inputs(gen=old), prev=prev)
    assert r["stale"] is True
    assert any("stale" in d for d in r["degraded"])
    # TTL 衰减：至少收紧 10%/日
    assert r["caps"]["gross_exposure_pct"] <= prev["caps"]["gross_exposure_pct"] * 0.9 + 1e-9


# ── 3. hysteresis：连续 2 期同向证据才切换 ────────────────


def test_hysteresis_requires_two_periods():
    prev = build(make_inputs(conf="high", regime="bull_trend"))
    assert prev["constraint_state"] == "risk_on"

    bear = make_inputs(conf="low", regime="bear_trend")
    r1 = build(bear, prev=prev)
    assert r1["constraint_state"] == "risk_on"
    assert r1["hysteresis"]["candidate_state"] == "risk_off"
    assert r1["hysteresis"]["candidate_count"] == 1

    r2 = build(bear, prev=r1, now=NOW + timedelta(days=1))
    assert r2["constraint_state"] == "risk_off"
    assert r2["caps"]["gross_exposure_pct"] < prev["caps"]["gross_exposure_pct"]


def test_weakness_ratio_tightens_caps():
    r = build(make_inputs(conf="medium", regime="bull_trend", weakness_ratio=0.8))
    neutral_gross = PARAMS["states"]["neutral"]["gross_exposure_pct"]
    assert r["constraint_state"] in ("defensive", "risk_off")
    assert r["caps"]["gross_exposure_pct"] <= neutral_gross


# ── 4. 单日变化限幅 ±10% ─────────────────────────────────────────


def test_daily_change_limit_tightening_capped():
    prev = build(make_inputs(conf="high", regime="bull_trend"))
    prev["hysteresis"] = {"candidate_state": "risk_off", "candidate_count": 1}
    r = build(make_inputs(conf="low", regime="bear_trend"), prev=prev)
    assert r["constraint_state"] == "risk_off"
    assert r["caps"]["gross_exposure_pct"] == pytest.approx(
        prev["caps"]["gross_exposure_pct"] * 0.9, abs=1e-9
    )


def test_daily_change_limit_loosening_capped():
    prev = build(make_inputs(conf="low", regime="bear_trend"))
    assert prev["constraint_state"] == "risk_off"
    prev["hysteresis"] = {"candidate_state": "risk_on", "candidate_count": 1}
    r = build(make_inputs(conf="high", regime="bull_trend"), prev=prev)
    assert r["constraint_state"] == "risk_on"
    assert r["caps"]["gross_exposure_pct"] == pytest.approx(
        prev["caps"]["gross_exposure_pct"] * 1.1, abs=1e-9
    )


# ── 5. 参数表冻结 ────────────────────────────────────────────────


def test_params_table_frozen():
    for state in ("risk_on", "neutral", "defensive", "risk_off"):
        assert state in PARAMS["states"]
        cfg = PARAMS["states"][state]
        for key in (
            "gross_exposure_pct",
            "per_class_pct",
            "per_symbol_pct",
            "leverage_cap",
            "concentration_cap",
        ):
            assert key in cfg
    assert 0 < PARAMS["max_daily_change_pct"] <= 0.10
    assert PARAMS["hysteresis_periods"] == 2
    # 越防守的状态，总暴露上限越低
    gross = [
        PARAMS["states"][s]["gross_exposure_pct"]
        for s in (
            "risk_on",
            "neutral",
            "defensive",
            "risk_off",
        )
    ]
    assert gross == sorted(gross, reverse=True)


# ── 6. CLI：dry-run + 原子写 ─────────────────────────────────────


def _write_inputs(base: Path, inputs: dict) -> None:
    mapping = {
        "cycle_state": "cycle_state.json",
        "sector_transmission": "sector_transmission.json",
        "washout_verdicts": "washout_verdicts.json",
        "asset_rotation": "asset_rotation.json",
    }
    for key, fname in mapping.items():
        (base / fname).write_text(json.dumps(inputs[key]), encoding="utf-8")


def test_dry_run_does_not_write(tmp_path):
    base = tmp_path / "40"
    base.mkdir()
    _write_inputs(base, make_inputs())
    out = base / "macro_constraint.json"
    result = mc.main(
        [
            "--base",
            str(base),
            "--output",
            str(out),
            "--params",
            str(_40_ROOT / "config" / "macro_constraint_params.json"),
            "--now",
            NOW.isoformat(),
            "--dry-run",
        ]
    )
    assert result["schema"] == "macro_constraint.v1"
    assert not out.exists()


def test_pipeline_runs_constraint_after_strategy_mapping():
    pipeline = (_40_SCRIPTS / "run_daily_pipeline.sh").read_text(encoding="utf-8")
    assert "p4b_macro_constraint.py" in pipeline
    assert pipeline.index("p4_strategy_mapping.py") < pipeline.index("p4b_macro_constraint.py")


def test_main_atomic_write_no_tmp_leftover(tmp_path):
    base = tmp_path / "40"
    base.mkdir()
    _write_inputs(base, make_inputs())
    out = base / "macro_constraint.json"
    mc.main(
        [
            "--base",
            str(base),
            "--output",
            str(out),
            "--params",
            str(_40_ROOT / "config" / "macro_constraint_params.json"),
            "--now",
            NOW.isoformat(),
        ]
    )
    assert out.exists()
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["schema"] == "macro_constraint.v1"
    assert not list(base.glob("*.tmp*"))


def test_plan_a_caps_20261212():
    """方案A（用户确认 2026-12-12）：弱市 defensive 也保留 50% gross / 3x 杠杆，提升资金利用率。"""
    d = PARAMS["states"]["defensive"]
    assert d["gross_exposure_pct"] == pytest.approx(0.50)
    assert d["per_class_pct"] == {
        "crypto_usdt": 0.25,
        "us_stock": 0.18,
        "precious_metal": 0.12,
    }
    assert d["per_symbol_pct"] == pytest.approx(0.18)
    assert d["leverage_cap"] == pytest.approx(3.0)
    assert d["concentration_cap"] == pytest.approx(0.35)


def test_params_version_bump_skips_daily_limit():
    """参数表版本升级时跳过 ±10%/日限幅，新 per_symbol 基线立即生效。"""
    inputs = make_inputs(gen=NOW - timedelta(days=1))
    prev = {
        "generated_at": _iso(NOW - timedelta(days=1)),
        "params_version": "1.0.0",
        "caps": {
            "gross_exposure_pct": 0.35,
            "per_class_pct": {"crypto_usdt": 0.2, "us_stock": 0.12, "precious_metal": 0.1},
            "per_symbol_pct": 0.06,
            "leverage_cap": 2.0,
            "concentration_cap": 0.3,
        },
    }
    r = build(inputs, prev=prev, now=NOW)
    # 以参数表为唯一事实源，避免每次调参都要改断言
    assert r["caps"]["per_symbol_pct"] in [s["per_symbol_pct"] for s in PARAMS["states"].values()]
