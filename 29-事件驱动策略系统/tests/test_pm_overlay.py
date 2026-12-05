"""PM 冲突否决纯函数单测（SPEC-29 PM 接入事件风控 v0.1 / 评审 G2/G3）。

覆盖：方向映射（鹰派轴）、阈值规则、FAIL-OPEN（缺数/过旧/单场/中性）、
disp 单独触发 tighten、between/exact 只比 gap、overlay_hint 模式门控。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from event_driven.pm_overlay import overlay_hint, pm_conflict  # noqa: E402

# ── insufficient / FAIL-OPEN ──────────────────────────────────────────


def test_insufficient_when_p_mkt_missing():
    r = pm_conflict(None, n_eff=3.0, disp=0.02, dir_sys="short", action="above")
    assert r["state"] == "insufficient"
    assert overlay_hint(r, mode="enforce")["mode"] == "none"


def test_insufficient_when_p_mkt_settled():
    # p ∈ {0,1} = 已结算，禁止进入（多场共识 SPEC §1.4）
    for settled in (0.0, 1.0):
        r = pm_conflict(settled, n_eff=3.0, disp=0.02, dir_sys="short", action="above")
        assert r["state"] == "insufficient", settled


def test_insufficient_when_n_eff_below_2():
    # 单市场不构成共识，只参考（多场共识 SPEC §2.2）
    r = pm_conflict(0.8, n_eff=1.0, disp=None, dir_sys="short", action="above")
    assert r["state"] == "insufficient"


def test_insufficient_when_quote_stale():
    r = pm_conflict(
        0.8,
        n_eff=3.0,
        disp=0.02,
        dir_sys="short",
        action="above",
        quote_age_h=30.0,
        max_stale_h=24.0,
    )
    assert r["state"] == "insufficient"
    assert "stale" in r["reason"]


def test_fail_open_when_dir_sys_neutral_and_disp_low():
    # 系统无方向 + 市场内部无高分歧 → 无信号，不拦截
    r = pm_conflict(0.8, n_eff=3.0, disp=0.02, dir_sys="neutral", action="above")
    assert r["state"] == "insufficient"
    assert overlay_hint(r, mode="enforce")["mode"] == "none"


# ── agree → none ─────────────────────────────────────────────────────


def test_agree_same_direction_returns_none():
    # sys short（鹰派 +1）；action above + p_mkt=0.8 → dir_mkt 鹰派 +1 → 同向
    r = pm_conflict(0.8, n_eff=3.0, disp=0.02, dir_sys="short", action="above")
    assert r["state"] == "agree"
    assert r["dir_mkt"] == 1
    assert r["dir_sys"] == 1
    assert overlay_hint(r, mode="enforce")["mode"] == "none"


def test_agree_small_gap_despite_opposite_direction():
    # 反向但 PM 确信度太低（p_mkt 贴近 0.5）→ 无实质分歧
    r = pm_conflict(0.53, n_eff=3.0, disp=0.02, dir_sys="long", action="above")
    # p_mkt=0.53 > 0.5 → dir_mkt=+1；sys long → -1；反向；gap=|0.53-0.5|=0.03 < 0.05 → agree
    assert r["state"] == "agree"
    assert overlay_hint(r, mode="enforce")["mode"] == "none"


def test_agree_when_p_mkt_neutral():
    r = pm_conflict(0.5, n_eff=3.0, disp=0.02, dir_sys="short", action="above")
    assert r["state"] == "agree"
    assert r["dir_mkt"] == 0


# ── conflict → block / tighten ───────────────────────────────────────


def test_conflict_block_when_opposite_and_gap_ge_block():
    # sys short（+1）；action below + p_mkt=0.85 → dir_mkt = below(-1)*sign(0.35)=-1 → 反向
    # gap = |0.85-0.5| = 0.35 >= 0.10 → block
    r = pm_conflict(0.85, n_eff=3.0, disp=0.02, dir_sys="short", action="below")
    assert r["state"] == "conflict"
    assert r["dir_mkt"] == -1
    assert r["dir_sys"] == 1
    assert r["gap"] == pytest.approx(0.35)
    assert overlay_hint(r, mode="enforce")["mode"] == "block"


def test_conflict_tighten_when_opposite_and_gap_in_range():
    # sys long（-1）；action above + p_mkt=0.58 → dir_mkt=+1 → 反向
    # gap = |0.58-0.5| = 0.08 ∈ [0.05, 0.10) → tighten
    r = pm_conflict(0.58, n_eff=3.0, disp=0.02, dir_sys="long", action="above")
    assert r["state"] == "conflict"
    assert r["gap"] == pytest.approx(0.08)
    assert overlay_hint(r, mode="enforce")["mode"] == "tighten"


def test_block_threshold_boundary():
    # gap 恰好 = 0.10 → block（p_mkt=0.60, 距 0.5 = 0.10）
    r = pm_conflict(0.60, n_eff=3.0, disp=0.02, dir_sys="long", action="above")
    assert overlay_hint(r, mode="enforce")["mode"] == "block"


def test_tighten_threshold_boundary():
    # gap 恰好 = 0.05 → tighten（p_mkt=0.55）
    r = pm_conflict(0.55, n_eff=3.0, disp=0.02, dir_sys="long", action="above")
    assert overlay_hint(r, mode="enforce")["mode"] == "tighten"


# ── disp 单独触发 tighten（多场共识 §3）──────────────────────────────


def test_disp_high_triggers_tighten_when_dir_sys_neutral():
    # 系统无方向，但市场内部分歧大 → 风险 → tighten（不 block）
    r = pm_conflict(0.5, n_eff=3.0, disp=0.20, dir_sys="neutral", action="above")
    assert r["state"] == "conflict"
    assert overlay_hint(r, mode="enforce")["mode"] == "tighten"


def test_disp_below_threshold_no_signal_when_dir_sys_neutral():
    r = pm_conflict(0.5, n_eff=3.0, disp=0.10, dir_sys="neutral", action="above")
    assert r["state"] == "insufficient"


# ── between / exact：无方向，只看 disp ────────────────────────────────


def test_between_exact_no_direction_conflict():
    # action between 无鹰派方向 → dir_mkt=0 → 不做方向冲突
    # disp 低 → insufficient
    r = pm_conflict(0.7, n_eff=3.0, disp=0.02, dir_sys="short", action="between")
    assert r["dir_mkt"] == 0
    assert r["state"] == "insufficient"


def test_between_exact_disp_high_still_tighten():
    r = pm_conflict(0.7, n_eff=3.0, disp=0.25, dir_sys="short", action="exact")
    assert r["state"] == "conflict"
    assert overlay_hint(r, mode="enforce")["mode"] == "tighten"


# ── p_cons 可选第二意见：gap = |p_mkt - p_cons| ──────────────────────


def test_p_cons_gap_used_when_available():
    # p_mkt=0.8, p_cons=0.55 → gap=0.25 → block；方向：above+p_mkt>0.5 → +1，sys short → +1 同向
    # 同向 → agree（gap 大也不冲突，因为方向一致）
    r = pm_conflict(0.8, n_eff=3.0, disp=0.02, dir_sys="short", action="above", p_cons=0.55)
    assert r["state"] == "agree"
    assert r["gap"] == pytest.approx(0.25)


def test_p_cons_gap_drives_block_when_opposite():
    # p_mkt=0.55（距 0.5 仅 0.05，无 p_cons 时只够 tighten），但 p_cons=0.30 → gap=0.25 → block
    # above+p_mkt=0.55 → dir_mkt +1；sys long → -1 → 反向
    r = pm_conflict(0.55, n_eff=3.0, disp=0.02, dir_sys="long", action="above", p_cons=0.30)
    assert r["state"] == "conflict"
    assert r["gap"] == pytest.approx(0.25)
    assert overlay_hint(r, mode="enforce")["mode"] == "block"


# ── overlay_hint 模式门控 ─────────────────────────────────────────────


def test_overlay_hint_off_always_none():
    conflict = pm_conflict(0.85, n_eff=3.0, disp=0.02, dir_sys="short", action="below")
    assert overlay_hint(conflict, mode="off")["mode"] == "none"


def test_overlay_hint_shadow_always_none():
    conflict = pm_conflict(0.85, n_eff=3.0, disp=0.02, dir_sys="short", action="below")
    assert overlay_hint(conflict, mode="shadow")["mode"] == "none"


def test_overlay_hint_degraded_returns_none():
    conflict = pm_conflict(0.85, n_eff=3.0, disp=0.02, dir_sys="short", action="below")
    assert overlay_hint(conflict, mode="enforce", degraded=True)["mode"] == "none"


def test_overlay_hint_invalid_mode_fails_closed():
    # 非法 mode → none（不静默变 enforce）
    conflict = pm_conflict(0.85, n_eff=3.0, disp=0.02, dir_sys="short", action="below")
    assert overlay_hint(conflict, mode="bogus")["mode"] == "none"
