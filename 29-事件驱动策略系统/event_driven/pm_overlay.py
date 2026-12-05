"""PM 冲突否决纯函数（SPEC-29 PM 接入事件风控 v0.1 / 评审 G2/G3）。

无 I/O、无随机、无第三方依赖。把多场加权共识 ``p_mkt`` 与系统方向 ``dir_sys``
做冲突判定，输出 ``none | tighten | block`` 否决提示。

设计原则（不可违反）：
  * PM 只增加否决，不增加开仓；只能 ``none → block/tighten``，不能解除已有封锁；
  * 缺 PM / 缺共识 / 过旧 / 单场（``N_eff<2``）/ 中性 → ``insufficient`` → ``none``（FAIL-OPEN）；
  * 阈值先验固定（0.05 / 0.10，取 N5 分桶边界），调整必须新版本 + 重跑门禁；
  * 方向映射预注册（鹰派轴）：``above/hike → +1``、``below/cut → -1``；
    ``dir_sys`` 的 ``short → +1``、``long → -1``、``neutral → 0``。同向 = 符号相同。

方向语义（为什么鹰派轴对齐 sys short）：
  PM 命题 ``above/hike`` = 鹰派 = 风险资产承压 = 系统方向 ``short``；
  ``below/cut`` = 鸽派 = 风险资产受益 = 系统方向 ``long``。
  因此把两者都映射到鹰派轴后，符号相同 = 同向（agree），符号相反 = 冲突。
"""

from __future__ import annotations

from typing import Any

__all__ = ["overlay_hint", "pm_conflict"]

# 预注册方向映射（鹰派轴）：禁止事后修改
_ACTION_SIGN = {"above": 1, "hike": 1, "below": -1, "cut": -1}
_SYS_SIGN = {"short": 1, "long": -1}

DEFAULT_GAP_BLOCK = 0.10
DEFAULT_GAP_TIGHTEN = 0.05
DEFAULT_DISP_TIGHTEN = 0.15
DEFAULT_MAX_STALE_H = 24.0
# 阈值比较容差：规避 |0.60−0.5|=0.09999999998 这类浮点边界误判
_EPS = 1e-9


def _sign(value: float) -> int:
    if value > 0:
        return 1
    if value < 0:
        return -1
    return 0


def _action_sign(action: str) -> int:
    return _ACTION_SIGN.get(str(action or "").lower(), 0)


def _sys_sign(dir_sys: str) -> int:
    return _SYS_SIGN.get(str(dir_sys or "").lower(), 0)


def pm_conflict(
    p_mkt: float | None,
    n_eff: float | None,
    disp: float | None,
    dir_sys: str,
    action: str,
    *,
    p_cons: float | None = None,
    gap_block: float = DEFAULT_GAP_BLOCK,
    gap_tighten: float = DEFAULT_GAP_TIGHTEN,
    disp_tighten: float = DEFAULT_DISP_TIGHTEN,
    quote_age_h: float | None = None,
    max_stale_h: float = DEFAULT_MAX_STALE_H,
) -> dict[str, Any]:
    """判定 PM 共识与系统方向的冲突。

    返回 ``{state, gap, dir_mkt, dir_sys, hint, reason}``；
    ``state ∈ {agree, conflict, insufficient}``，``hint ∈ {none, tighten, block}``。
    """
    action_sign = _action_sign(action)
    sys_sign = _sys_sign(dir_sys)

    # ── insufficient 优先（FAIL-OPEN）────────────────────────────────
    if p_mkt is None:
        return _result("insufficient", None, 0, sys_sign, "none", "p_mkt_missing")
    if not 0.0 < float(p_mkt) < 1.0:
        # p ∈ {0,1} = 已结算 / 非法；禁止进入（多场共识 SPEC §1.4）
        return _result("insufficient", None, 0, sys_sign, "none", "p_mkt_settled_or_invalid")
    if n_eff is None or float(n_eff) < 2.0:
        return _result("insufficient", None, 0, sys_sign, "none", "n_eff_below_2")
    if quote_age_h is not None and float(quote_age_h) > float(max_stale_h):
        return _result("insufficient", None, 0, sys_sign, "none", "quote_stale")

    p = float(p_mkt)
    mkt_sign = action_sign * _sign(p - 0.5)

    # gap：有分析师共识用 |p_mkt − p_cons|（SPEC 原始口径），否则用 |p_mkt − 0.5| 代理确信度
    if p_cons is not None:
        gap = abs(p - float(p_cons))
    else:
        gap = abs(p - 0.5)

    # ── 系统无明确方向：不做方向冲突，仅看市场内部分歧 ────────────────
    if sys_sign == 0:
        if disp is not None and float(disp) > float(disp_tighten):
            return _result("conflict", gap, mkt_sign, sys_sign, "tighten", "disp_high")
        return _result("insufficient", gap, mkt_sign, sys_sign, "none", "no_sys_direction")

    # ── action 无方向（between/exact）：不做方向冲突，仅看 disp ──────
    if action_sign == 0:
        if disp is not None and float(disp) > float(disp_tighten):
            return _result("conflict", gap, mkt_sign, sys_sign, "tighten", "disp_high")
        return _result("insufficient", gap, mkt_sign, sys_sign, "none", "action_no_direction")

    # ── 方向冲突判定 ─────────────────────────────────────────────────
    if mkt_sign == 0:
        return _result("agree", gap, mkt_sign, sys_sign, "none", "pm_neutral")
    if mkt_sign == sys_sign:
        return _result("agree", gap, mkt_sign, sys_sign, "none", "same_direction")
    # 反向（容差规避浮点边界误判）
    if gap >= float(gap_block) - _EPS:
        return _result("conflict", gap, mkt_sign, sys_sign, "block", "opposite_block")
    if gap >= float(gap_tighten) - _EPS:
        return _result("conflict", gap, mkt_sign, sys_sign, "tighten", "opposite_tighten")
    return _result("agree", gap, mkt_sign, sys_sign, "none", "opposite_small_gap")


def _result(state: str, gap, dir_mkt: int, dir_sys: int, hint: str, reason: str) -> dict[str, Any]:
    return {
        "state": state,
        "gap": gap,
        "dir_mkt": dir_mkt,
        "dir_sys": dir_sys,
        "hint": hint,
        "reason": reason,
    }


def overlay_hint(conflict: dict, *, mode: str, degraded: bool = False) -> dict[str, Any]:
    """把冲突判定转成最终否决提示，受模式门控。

    ``off/shadow`` 一律 ``none``（零决策影响）；``enforce`` 才透传 ``tighten/block``；
    非法 mode / degraded → ``none``（fail-closed，不静默变 enforce）。
    """
    if mode not in ("off", "shadow", "enforce"):
        return {"mode": "none", "reason": "invalid_mode"}
    if degraded:
        return {"mode": "none", "reason": "degraded"}
    if mode in ("off", "shadow"):
        return {"mode": "none", "reason": f"mode_{mode}"}
    # enforce
    if not isinstance(conflict, dict) or conflict.get("state") != "conflict":
        return {"mode": "none", "reason": "no_conflict"}
    hint = conflict.get("hint")
    if hint in ("tighten", "block"):
        return {"mode": hint, "reason": conflict.get("reason", "")}
    return {"mode": "none", "reason": "conflict_no_hint"}
