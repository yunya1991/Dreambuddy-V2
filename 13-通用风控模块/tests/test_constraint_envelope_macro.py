"""P0-6：13 约束包络 40 宏观约束接入 + 43 shadow 止血回归。

覆盖五类（PLAN P0-6）：
  1. shadow 泄漏：43 `shadow=true` 不得成为 cap 来源；
  2. fail-safe：40 失效时保持/收紧，不得回退无约束（含 last-good 衰减）；
  3. 只收紧：`final_pct = min(final_pct, cap40)`，绝不放大；
  4. 版本不一致：43 constraint_ref 与 40 不一致时取 min + degraded；
  5. 审计字段：cap_source / cap_before / cap_after / constraint_ref / stale / degraded。
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent  # 13-通用风控模块/
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from risk_capital.capital_allocator.constraint_envelope import (  # noqa: E402
    ConstraintEnvelopeReader,
)

# ── 构造工具 ──────────────────────────────────────────────────────


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _write_43(
    path: Path,
    *,
    tier: str = "light_defense",
    leverage_cap: float = 2,
    shadow: bool = False,
    role: str | None = None,
    constraint_ref: str | None = None,
    ts: str | None = None,
) -> Path:
    group = {
        "tier": tier,
        "leverage_cap": leverage_cap,
        "asset_count_cap": 4,
        "long_count_cap": 3,
        "short_count_cap": 3,
        "net_bias": 0.0,
    }
    signal = {
        "source": "strategic_extension",
        "ts": ts or _iso(_now()),
        "shadow": shadow,
        "payload": {"per_asset_class": {"crypto_usdt": group}},
    }
    if role is not None:
        signal["role"] = role
    if constraint_ref is not None:
        signal["payload"]["constraint_ref"] = constraint_ref
    path.write_text(json.dumps(signal), encoding="utf-8")
    return path


def _write_40(
    path: Path,
    *,
    per_symbol_pct: float = 0.10,
    gross_exposure_pct: float = 0.50,
    leverage_cap: float = 2,
    direction_bias_range: dict | None = None,
    generated_at: datetime | None = None,
    expires_at: datetime | None = None,
    stale: bool = False,
    degraded: list | None = None,
) -> Path:
    now = _now()
    generated_at = generated_at or (now - timedelta(hours=1))
    expires_at = expires_at or (now + timedelta(hours=23))
    data = {
        "schema": "macro_constraint.v1",
        "generated_at": _iso(generated_at),
        "expires_at": _iso(expires_at),
        "caps": {
            "gross_exposure_pct": gross_exposure_pct,
            "per_class_pct": {"crypto_usdt": 0.35},
            "per_symbol_pct": per_symbol_pct,
            "leverage_cap": leverage_cap,
            "concentration_cap": 0.40,
        },
        "direction_bias_range": dict(direction_bias_range or {}),
        "stale": stale,
        "degraded": list(degraded or []),
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _env_off(monkeypatch, macro_path: Path, *, enforce: bool = False, failsafe: bool = True):
    monkeypatch.setenv("MACRO_CONSTRAINT_ENABLED", "1")
    monkeypatch.setenv("MACRO_CONSTRAINT_PATH", str(macro_path))
    if enforce:
        monkeypatch.setenv("MACRO_CONSTRAINT_ENFORCE", "1")
    else:
        monkeypatch.delenv("MACRO_CONSTRAINT_ENFORCE", raising=False)
    monkeypatch.setenv("MACRO_CONSTRAINT_FAILSAFE", "1" if failsafe else "0")


# ── 1. shadow 泄漏 ────────────────────────────────────────────────


def test_43_shadow_is_ignored_entirely(tmp_path, monkeypatch):
    macro = tmp_path / "macro_missing.json"
    _env_off(monkeypatch, macro)
    sig = _write_43(tmp_path / "sig.json", shadow=True, leverage_cap=2)
    reader = ConstraintEnvelopeReader(signal_path=sig, cache_ttl=0)

    assert reader.get_envelope() is None
    assert reader.leverage_pct_cap(0.25) is None

    final_pct, audit = reader.apply_position_cap(0.30, 0.25)
    assert final_pct == 0.30  # 无任何约束，不得钳位
    assert audit["cap_source"] != "43-fallback"


def test_43_shadow_not_used_even_when_40_present(tmp_path, monkeypatch):
    macro = _write_40(tmp_path / "macro.json", per_symbol_pct=0.10)
    _env_off(monkeypatch, macro, enforce=False)
    sig = _write_43(tmp_path / "sig.json", shadow=True, leverage_cap=2)
    reader = ConstraintEnvelopeReader(signal_path=sig, cache_ttl=0)

    env = reader.get_envelope()
    assert env is not None
    assert "tier" not in env  # 43 包络被跳过
    assert env["cap_source"] == "40-macro-constraint"

    final_pct, audit = reader.apply_position_cap(0.30, 0.25)
    assert audit["cap_source"] != "43-fallback"
    # ENFORCE 关闭：40 只记录不生效
    assert final_pct == 0.30


def test_43_role_constraint_is_rejected(tmp_path, monkeypatch):
    _env_off(monkeypatch, tmp_path / "macro_missing.json")
    sig = _write_43(tmp_path / "sig.json", shadow=False, role="constraint")
    reader = ConstraintEnvelopeReader(signal_path=sig, cache_ttl=0)
    assert reader.get_envelope() is None
    assert reader.leverage_pct_cap(0.25) is None


# ── 2. fail-safe 保持/收紧 ────────────────────────────────────────


def test_macro_disabled_switch_skips_40_entirely(tmp_path, monkeypatch):
    macro = _write_40(tmp_path / "macro.json", per_symbol_pct=0.01)
    monkeypatch.setenv("MACRO_CONSTRAINT_PATH", str(macro))
    monkeypatch.delenv("MACRO_CONSTRAINT_ENABLED", raising=False)  # 默认关闭
    monkeypatch.setenv("MACRO_CONSTRAINT_ENFORCE", "1")
    sig = _write_43(tmp_path / "sig.json", shadow=True)
    reader = ConstraintEnvelopeReader(signal_path=sig, cache_ttl=0)
    assert reader.get_macro_constraint() is None
    assert reader.get_envelope() is None


def test_40_missing_without_previous_has_no_new_constraint(tmp_path, monkeypatch):
    _env_off(monkeypatch, tmp_path / "macro_missing.json")
    sig = _write_43(tmp_path / "sig.json", shadow=True)
    reader = ConstraintEnvelopeReader(signal_path=sig, cache_ttl=0)
    assert reader.get_macro_constraint() is None
    assert reader.get_envelope() is None


def test_40_expired_holds_caps_and_marks_stale(tmp_path, monkeypatch):
    now = _now()
    macro = _write_40(
        tmp_path / "macro.json",
        per_symbol_pct=0.05,
        leverage_cap=2,
        generated_at=now - timedelta(days=2),
        expires_at=now - timedelta(hours=1),
    )
    _env_off(monkeypatch, macro, enforce=True, failsafe=True)
    sig = _write_43(tmp_path / "sig.json", shadow=True)
    reader = ConstraintEnvelopeReader(signal_path=sig, cache_ttl=0)

    final_pct, audit = reader.apply_position_cap(0.20, 0.25)
    assert final_pct <= 0.05 + 1e-9  # 只收紧，不放宽
    assert audit["cap_source"] == "40-macro-constraint"
    assert audit["stale"] is True


def test_40_missing_after_good_read_holds_and_tightens(tmp_path, monkeypatch):
    macro = _write_40(
        tmp_path / "macro.json",
        per_symbol_pct=0.10,
        leverage_cap=2,
        generated_at=_now() - timedelta(days=2),
    )
    _env_off(monkeypatch, macro, enforce=True, failsafe=True)
    sig = _write_43(tmp_path / "sig.json", shadow=True)
    reader = ConstraintEnvelopeReader(signal_path=sig, cache_ttl=0)

    first = reader.get_macro_constraint()
    assert first is not None
    assert first["stale"] is False

    macro.unlink()
    second = reader.get_macro_constraint()
    assert second is not None  # last-good 保持
    assert second["stale"] is True
    assert second["cap_pct"] <= first["cap_pct"] + 1e-9  # 只收紧
    assert any("failsafe" in d for d in second["degraded"])


def test_40_failsafe_disabled_returns_none(tmp_path, monkeypatch):
    now = _now()
    macro = _write_40(
        tmp_path / "macro.json",
        generated_at=now - timedelta(days=2),
        expires_at=now - timedelta(hours=1),
    )
    _env_off(monkeypatch, macro, enforce=True, failsafe=False)
    sig = _write_43(tmp_path / "sig.json", shadow=True)
    reader = ConstraintEnvelopeReader(signal_path=sig, cache_ttl=0)
    assert reader.get_macro_constraint() is None


# ── 3. 只收紧 ────────────────────────────────────────────────────


def test_40_only_tightens_and_never_loosens(tmp_path, monkeypatch):
    macro = _write_40(tmp_path / "macro.json", per_symbol_pct=0.05, leverage_cap=2)
    _env_off(monkeypatch, macro, enforce=True)
    sig = _write_43(tmp_path / "sig.json", shadow=True)
    reader = ConstraintEnvelopeReader(signal_path=sig, cache_ttl=0)

    tight, _ = reader.apply_position_cap(0.20, 0.25)
    assert abs(tight - 0.05) < 1e-9

    already_low, _ = reader.apply_position_cap(0.02, 0.25)
    assert abs(already_low - 0.02) < 1e-9  # 不得放大

    assert abs(reader.leverage_pct_cap(0.25) - 0.10) < 1e-9  # 0.25 * 2 / 5


def test_40_record_only_when_enforce_off(tmp_path, monkeypatch):
    macro = _write_40(tmp_path / "macro.json", per_symbol_pct=0.05)
    _env_off(monkeypatch, macro, enforce=False)
    sig = _write_43(tmp_path / "sig.json", shadow=True)
    reader = ConstraintEnvelopeReader(signal_path=sig, cache_ttl=0)

    final_pct, audit = reader.apply_position_cap(0.20, 0.25)
    assert final_pct == 0.20  # 只记录不生效
    assert audit["cap_source"] == "40-macro-constraint"


# ── 4. 版本不一致取 min ──────────────────────────────────────────


def test_version_mismatch_takes_min_and_degrades(tmp_path, monkeypatch):
    macro = _write_40(tmp_path / "macro.json", per_symbol_pct=0.10, leverage_cap=2)
    _env_off(monkeypatch, macro, enforce=False)
    macro_ref = "macro_constraint.v1@" + json.loads(macro.read_text())["generated_at"]
    sig = _write_43(
        tmp_path / "sig.json",
        shadow=False,
        leverage_cap=4,
        constraint_ref="macro_constraint.v1@OLD",
    )
    reader = ConstraintEnvelopeReader(signal_path=sig, cache_ttl=0)

    env = reader.get_envelope()
    assert env is not None
    assert env["version_mismatch"] is True
    assert "version_mismatch" in env["degraded"]
    assert abs(env["leverage_cap"] - 2) < 1e-9  # min(4, 2)
    assert abs(reader.leverage_pct_cap(0.25) - 0.10) < 1e-9

    # 版本一致时不标记
    sig2 = _write_43(tmp_path / "sig2.json", shadow=False, leverage_cap=4, constraint_ref=macro_ref)
    reader2 = ConstraintEnvelopeReader(signal_path=sig2, cache_ttl=0)
    env2 = reader2.get_envelope()
    assert env2["version_mismatch"] is False


def test_43_file_bus_mismatch_without_40_is_safe(tmp_path, monkeypatch):
    """43 文件/总线版本不一致 + 无 40：保守合并不得抛错（degraded 兼容 bool）。"""
    monkeypatch.delenv("MACRO_CONSTRAINT_ENABLED", raising=False)
    monkeypatch.delenv("MACRO_CONSTRAINT_ENFORCE", raising=False)
    sig = _write_43(
        tmp_path / "sig.json", shadow=False, leverage_cap=4, ts="2026-12-02T00:00:00+00:00"
    )
    bus = tmp_path / "bus.json"
    bus_sig = {
        "source": "43-strategic",
        "ts": "2026-12-02T01:00:00+00:00",
        "shadow": False,
        "payload": {
            "per_asset_class": {
                "crypto_usdt": {
                    "tier": "defend",
                    "leverage_cap": 2,
                    "asset_count_cap": 4,
                    "long_count_cap": 3,
                    "short_count_cap": 3,
                    "net_bias": 0.0,
                }
            }
        },
    }
    bus.write_text(json.dumps({"signals": [bus_sig]}), encoding="utf-8")
    reader = ConstraintEnvelopeReader(signal_path=sig, bus_path=bus, cache_ttl=0)

    env = reader.get_envelope()
    assert env is not None
    assert abs(env["leverage_cap"] - 2) < 1e-9  # min(4, 2)
    final_pct, audit = reader.apply_position_cap(0.20, 0.25)
    assert final_pct <= 0.20
    assert isinstance(audit["degraded"], list)


# ── 5. 审计字段 ──────────────────────────────────────────────────


def test_audit_fields_complete(tmp_path, monkeypatch):
    macro = _write_40(tmp_path / "macro.json", per_symbol_pct=0.08, leverage_cap=2)
    _env_off(monkeypatch, macro, enforce=True)
    sig = _write_43(tmp_path / "sig.json", shadow=True)
    reader = ConstraintEnvelopeReader(signal_path=sig, cache_ttl=0)

    final_pct, audit = reader.apply_position_cap(0.30, 0.25)
    for key in ("cap_source", "cap_before", "cap_after", "constraint_ref", "stale", "degraded"):
        assert key in audit
    assert audit["cap_source"] == "40-macro-constraint"
    assert audit["cap_before"] == 0.30
    assert abs(audit["cap_after"] - 0.08) < 1e-9
    assert audit["constraint_ref"].startswith("macro_constraint.v1@")
    assert audit["stale"] is False
    assert isinstance(audit["degraded"], list)
    assert abs(final_pct - 0.08) < 1e-9


# ── 6. direction_bias_range（方案 A：单笔方向幅度 clamp，消费点 13）──


def _bias_reader(tmp_path, monkeypatch, direction_bias_range, *, enforce=True):
    macro = _write_40(
        tmp_path / "macro.json",
        per_symbol_pct=0.10,
        leverage_cap=2,
        direction_bias_range=direction_bias_range,
    )
    _env_off(monkeypatch, macro, enforce=enforce)
    sig = _write_43(tmp_path / "sig.json", shadow=True)
    return ConstraintEnvelopeReader(signal_path=sig, cache_ttl=0)


def test_direction_bias_long_clamped_to_hi(tmp_path, monkeypatch):
    """long +0.7 超出 hi=0.4 → 截到 0.4（只收紧不放大）。"""
    reader = _bias_reader(tmp_path, monkeypatch, {"crypto_usdt": [-0.2, 0.4]}, enforce=True)
    clipped, audit = reader.apply_direction_bias("long", 0.7, "crypto_usdt")
    assert abs(clipped - 0.4) < 1e-9
    assert audit["bias_source"] == "40-macro-constraint"
    assert audit["bias_before"] == 0.7
    assert audit["bias_after"] == 0.4
    assert audit["range"] == [-0.2, 0.4]
    assert audit["asset_class"] == "crypto_usdt"
    assert audit["enforced"] is True


def test_direction_bias_short_clamped_to_lo(tmp_path, monkeypatch):
    """short -0.5 低于 lo=-0.3 → net 截到 -0.3，返回 abs=0.3。"""
    reader = _bias_reader(tmp_path, monkeypatch, {"crypto_usdt": [-0.3, 0.2]}, enforce=True)
    clipped, audit = reader.apply_direction_bias("short", 0.5, "crypto_usdt")
    assert abs(clipped - 0.3) < 1e-9
    assert audit["bias_after"] == 0.3


def test_direction_bias_in_range_unchanged(tmp_path, monkeypatch):
    """范围内不动（long +0.3 ∈ [-0.2,0.4]），但仍记录审计。"""
    reader = _bias_reader(tmp_path, monkeypatch, {"crypto_usdt": [-0.2, 0.4]}, enforce=True)
    clipped, audit = reader.apply_direction_bias("long", 0.3, "crypto_usdt")
    assert abs(clipped - 0.3) < 1e-9
    assert audit["bias_after"] == 0.3


def test_direction_bias_no_range_for_class_is_noop(tmp_path, monkeypatch):
    """资产类无 range（40 未配置）→ 不约束，返回原值。"""
    reader = _bias_reader(tmp_path, monkeypatch, {"crypto_usdt": [-0.2, 0.4]}, enforce=True)
    clipped, audit = reader.apply_direction_bias("long", 0.9, "us_stock")
    assert clipped == 0.9
    assert audit["bias_source"] is None


def test_direction_bias_enforce_off_record_only(tmp_path, monkeypatch):
    """ENFORCE=false：只记录 would_be，不真压（实盘 shadow 语义）。"""
    reader = _bias_reader(tmp_path, monkeypatch, {"crypto_usdt": [-0.2, 0.4]}, enforce=False)
    clipped, audit = reader.apply_direction_bias("long", 0.7, "crypto_usdt")
    assert clipped == 0.7  # 不生效
    assert audit["enforced"] is False
    assert audit.get("would_be_after") == 0.4


def test_direction_bias_40_missing_is_noop(tmp_path, monkeypatch):
    """40 缺失/未启用 → 无约束，返回原值。"""
    monkeypatch.delenv("MACRO_CONSTRAINT_ENABLED", raising=False)
    monkeypatch.delenv("MACRO_CONSTRAINT_ENFORCE", raising=False)
    sig = _write_43(tmp_path / "sig.json", shadow=True)
    reader = ConstraintEnvelopeReader(signal_path=sig, cache_ttl=0)
    clipped, audit = reader.apply_direction_bias("long", 0.7, "crypto_usdt")
    assert clipped == 0.7
    assert audit["bias_source"] is None


def test_direction_bias_failsafe_tightens_range(tmp_path, monkeypatch):
    """40 缺失后 last-good 衰减：range 向 0 收紧（hi 降、lo 升）。"""
    macro = _write_40(
        tmp_path / "macro.json",
        per_symbol_pct=0.10,
        leverage_cap=2,
        direction_bias_range={"crypto_usdt": [-0.2, 0.4]},
        generated_at=_now() - timedelta(days=2),
    )
    _env_off(monkeypatch, macro, enforce=True, failsafe=True)
    sig = _write_43(tmp_path / "sig.json", shadow=True)
    reader = ConstraintEnvelopeReader(signal_path=sig, cache_ttl=0)
    reader.get_macro_constraint()  # 建立 last-good
    macro.unlink()
    clipped, audit = reader.apply_direction_bias("long", 0.7, "crypto_usdt")
    # 衰减后 hi < 0.4（向 0 收缩），故裁剪后严格小于 0.4
    assert clipped < 0.4 - 1e-9
    assert audit["stale"] is True
    assert any("failsafe" in d for d in audit["degraded"])


# ── 7. 实仓暴露天花板（per_symbol / per_class / gross / concentration）──


def _rich_positions(by_symbol: dict, by_class: dict, *, long: float = 0.0, short: float = 0.0):
    return {
        "by_symbol": dict(by_symbol),
        "by_class": dict(by_class),
        "by_direction": {"long": long, "short": short},
        "gross": round(sum(by_symbol.values()), 6),
    }


def test_position_cap_can_delegate_leverage_to_consumer(tmp_path, monkeypatch):
    """use_leverage_cap=False：消费方自行控制实际杠杆时，只保留 per_symbol 0.06。"""
    macro = _write_40(tmp_path / "macro.json", per_symbol_pct=0.06, leverage_cap=2)
    _env_off(monkeypatch, macro, enforce=True)
    sig = _write_43(tmp_path / "sig.json", shadow=True)
    reader = ConstraintEnvelopeReader(signal_path=sig, cache_ttl=0)

    legacy_pct, _ = reader.apply_position_cap(0.10, 0.10)
    faithful_pct, _ = reader.apply_position_cap(0.10, 0.10, use_leverage_cap=False)
    assert abs(legacy_pct - 0.04) < 1e-9  # 0.1 × 2/5
    assert abs(faithful_pct - 0.06) < 1e-9  # per_symbol 6%


def test_leverage_cap_reads_40_when_enforced(tmp_path, monkeypatch):
    macro = _write_40(tmp_path / "macro.json", leverage_cap=2)
    _env_off(monkeypatch, macro, enforce=True)
    sig = _write_43(tmp_path / "sig.json", shadow=True)
    reader = ConstraintEnvelopeReader(signal_path=sig, cache_ttl=0)
    assert reader.leverage_cap() == 2


def test_exposure_caps_clamp_per_symbol_room(tmp_path, monkeypatch):
    """equity 10000 × 6% = 600，已用 500 → 新单最多 100。"""
    macro = _write_40(tmp_path / "macro.json", per_symbol_pct=0.06)
    _env_off(monkeypatch, macro, enforce=True)
    sig = _write_43(tmp_path / "sig.json", shadow=True)
    reader = ConstraintEnvelopeReader(signal_path=sig, cache_ttl=0)

    notional, audit = reader.apply_exposure_caps(
        1000.0,
        10000.0,
        symbol="BTC-USDT-SWAP",
        asset_class="crypto_usdt",
        direction="long",
        positions=_rich_positions({"BTC": 500.0}, {"crypto_usdt": 500.0}),
    )
    assert notional == 100.0
    assert audit["rooms"]["per_symbol"]["room"] == 100.0
    assert audit["enforced"] is True
    assert audit["source"] == "40-macro-constraint"


def test_exposure_caps_use_class_gross_concentration(tmp_path, monkeypatch):
    """三类天花板同时生效，取最小 room（此处均为 100）。"""
    macro = _write_40(
        tmp_path / "macro.json",
        per_symbol_pct=0.50,
        gross_exposure_pct=0.50,
    )
    _env_off(monkeypatch, macro, enforce=True)
    sig = _write_43(tmp_path / "sig.json", shadow=True)
    reader = ConstraintEnvelopeReader(signal_path=sig, cache_ttl=0)

    notional, audit = reader.apply_exposure_caps(
        1000.0,
        10000.0,
        symbol="BTC-USDT-SWAP",
        asset_class="crypto_usdt",
        direction="long",
        positions=_rich_positions(
            {"BTC": 4900.0},
            {"crypto_usdt": 3400.0},  # per_class 0.35 → 3500，room 100
            long=3900.0,  # concentration 0.40 → 4000，room 100
        ),
    )
    assert notional == 100.0
    assert audit["rooms"]["per_class"]["room"] == 100.0
    assert audit["rooms"]["gross"]["room"] == 100.0
    assert audit["rooms"]["concentration"]["room"] == 100.0


def test_exposure_caps_shadow_records_would_be_only(tmp_path, monkeypatch):
    macro = _write_40(tmp_path / "macro.json", per_symbol_pct=0.06)
    _env_off(monkeypatch, macro, enforce=False)
    sig = _write_43(tmp_path / "sig.json", shadow=True)
    reader = ConstraintEnvelopeReader(signal_path=sig, cache_ttl=0)

    notional, audit = reader.apply_exposure_caps(
        1000.0,
        10000.0,
        symbol="BTC-USDT-SWAP",
        asset_class="crypto_usdt",
        direction="long",
        positions=_rich_positions({"BTC": 500.0}, {"crypto_usdt": 500.0}),
    )
    assert notional == 1000.0  # shadow 不生效
    assert audit["would_be_notional"] == 100.0
    assert audit["enforced"] is False


def test_exposure_caps_failopen_without_rich_positions(tmp_path, monkeypatch):
    macro = _write_40(tmp_path / "macro.json", per_symbol_pct=0.06)
    _env_off(monkeypatch, macro, enforce=True)
    sig = _write_43(tmp_path / "sig.json", shadow=True)
    reader = ConstraintEnvelopeReader(signal_path=sig, cache_ttl=0)

    notional, audit = reader.apply_exposure_caps(
        1000.0,
        10000.0,
        symbol="BTC-USDT-SWAP",
        asset_class="crypto_usdt",
        direction="long",
        positions={"crypto_usdt": 500.0},  # 旧 plain dict，无 by_symbol
    )
    assert notional == 1000.0
    assert "positions_unavailable" in audit["degraded"]
