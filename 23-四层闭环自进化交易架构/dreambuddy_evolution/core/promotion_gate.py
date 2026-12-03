"""模型上线门禁 + 月度退化检测（评测台治理设施）.

治理规则（用户确认 2026-12-03，硬约束）：
  1. 评测台是固定设施：每月将【在线模型】与【评测台基准】(soft 等权 1/N) 对比，
     若在线模型退化 → 触发重训。
  2. 新模型上线必须同时满足：
       - 优于评测台基准（soft 等权）
       - 优于当前在线模型
     判定用 **夏普/回撤** 为主（而非仅 MAE）。

本模块为纯函数（torch-free），输入为 `oos_router_ab` 的 arm 指标 dict。
"""

from __future__ import annotations

from typing import Any, Optional

# 容差（可按需调整）：避免因噪声导致的频繁 promote/重训
DEFAULT_SHARPE_MARGIN = 0.0  # 候选夏普需严格高于对方
DEFAULT_MAE_TOL = 0.0  # 候选 MAE 允许相对对方的劣化比例（0 = 不得更差）
DEFAULT_DD_TOL = 0.005  # 候选最大回撤允许的绝对劣化（0.005 = 0.5%）
REGRESS_SHARPE_TOL = 0.05  # 月度：在线夏普低于基准超过该值判退化
REGRESS_MAE_TOL = 0.05  # 月度：在线 MAE 高于基准超过该比例判退化
REGRESS_DD_TOL = 0.01  # 月度：在线回撤比基准差超过该绝对值判退化


def _get(m: Optional[dict], key: str) -> Optional[float]:
    if not isinstance(m, dict):
        return None
    v = m.get(key)
    return float(v) if isinstance(v, (int, float)) else None


def _compare(
    candidate: dict, other: dict, *, mae_tol: float, dd_tol: float, sharpe_margin: float
) -> dict:
    """候选 vs 某一对方（基准或在线）：返回各维度是否通过."""
    c_sharpe = _get(candidate, "sharpe_per_step")
    o_sharpe = _get(other, "sharpe_per_step")
    c_mae = _get(candidate, "mae_mean")
    o_mae = _get(other, "mae_mean")
    c_dd = _get(candidate, "max_drawdown")
    o_dd = _get(other, "max_drawdown")

    checks: dict[str, Any] = {}
    if c_sharpe is not None and o_sharpe is not None:
        checks["sharpe"] = {
            "candidate": c_sharpe,
            "other": o_sharpe,
            "pass": c_sharpe > o_sharpe + sharpe_margin,
        }
    if c_mae is not None and o_mae is not None:
        checks["mae"] = {
            "candidate": c_mae,
            "other": o_mae,
            "pass": c_mae <= o_mae * (1.0 + mae_tol),
        }
    if c_dd is not None and o_dd is not None:
        # max_drawdown 为负值，越大（越接近 0）越好
        checks["max_drawdown"] = {
            "candidate": c_dd,
            "other": o_dd,
            "pass": c_dd >= o_dd - dd_tol,
        }
    return checks


def assess_candidate(
    candidate: dict,
    online: dict,
    benchmark: dict,
    *,
    sharpe_margin: float = DEFAULT_SHARPE_MARGIN,
    mae_tol: float = DEFAULT_MAE_TOL,
    dd_tol: float = DEFAULT_DD_TOL,
) -> dict:
    """上线门禁：候选必须同时优于【基准】与【在线】模型.

    Returns:
        {promote: bool, vs_benchmark: {...}, vs_online: {...}, reasons: [str]}
    """
    kw = {"mae_tol": mae_tol, "dd_tol": dd_tol, "sharpe_margin": sharpe_margin}
    vs_benchmark = _compare(candidate, benchmark, **kw)
    vs_online = _compare(candidate, online, **kw)

    reasons: list[str] = []
    promote = True
    for label, checks in (("benchmark", vs_benchmark), ("online", vs_online)):
        if not checks:
            reasons.append(f"{label}: 指标缺失，无法判定")
            promote = False
            continue
        for dim, c in checks.items():
            if not c["pass"]:
                promote = False
                reasons.append(
                    f"{label}.{dim} 未通过: candidate={c['candidate']} other={c['other']}"
                )
    if promote:
        reasons.append("候选同时优于基准与在线模型（夏普/MAE/回撤），允许 promote")
    return {
        "promote": promote,
        "vs_benchmark": vs_benchmark,
        "vs_online": vs_online,
        "reasons": reasons,
    }


def detect_regression(
    online: dict,
    benchmark: dict,
    *,
    sharpe_tol: float = REGRESS_SHARPE_TOL,
    mae_tol: float = REGRESS_MAE_TOL,
    dd_tol: float = REGRESS_DD_TOL,
) -> dict:
    """月度退化检测：在线模型相对基准是否退化（退化 → 需重训）.

    Returns:
        {regressed: bool, needs_retrain: bool, reasons: [str]}
    """
    reasons: list[str] = []
    regressed = False
    o_sharpe = _get(online, "sharpe_per_step")
    b_sharpe = _get(benchmark, "sharpe_per_step")
    if o_sharpe is not None and b_sharpe is not None and o_sharpe < b_sharpe - sharpe_tol:
        regressed = True
        reasons.append(f"在线夏普 {o_sharpe} < 基准 {b_sharpe} - {sharpe_tol}")
    o_mae = _get(online, "mae_mean")
    b_mae = _get(benchmark, "mae_mean")
    if o_mae is not None and b_mae is not None and o_mae > b_mae * (1.0 + mae_tol):
        regressed = True
        reasons.append(f"在线 MAE {o_mae} > 基准 {b_mae} * (1+{mae_tol})")
    o_dd = _get(online, "max_drawdown")
    b_dd = _get(benchmark, "max_drawdown")
    if o_dd is not None and b_dd is not None and o_dd < b_dd - dd_tol:
        regressed = True
        reasons.append(f"在线回撤 {o_dd} 差于基准 {b_dd} - {dd_tol}")
    if not reasons:
        reasons.append("在线模型未退化")
    return {"regressed": regressed, "needs_retrain": regressed, "reasons": reasons}
