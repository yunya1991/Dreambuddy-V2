"""65 · 推理链裁决：把 LLM 的 claims 与真实跨资产收益对齐。

角色划分（用户 2026-12-25 确认，硬约束）：
- **千问 loop 负责标注与写推理**（产出可检验断言 claims）；
- **跨资产市场结果只当裁判**（验证推理链是否被兑现），不承担预测；
- 产出带 ``rationale_verified`` 的语料，后期用于训练；预测另叠信息维度。

关键：这里判的不是「方向预测准不准」，而是「推理链里说的传导是否被市场兑现」。
兑现率不过半的推理链不得进蒸馏语料（学它等于学错机制）。
"""

from __future__ import annotations

from typing import Any

#: flat 断言的容差：|收益| ≤ 该值算「持平」。按标的波动差异不宜统一，故用参数化默认值。
DEFAULT_FLAT_TAU = 0.002

#: 判定档位
VERDICTS = ("verified", "partially_verified", "unverified", "not_verifiable")


def verify_claims(
    claims: list[dict[str, Any]],
    returns: dict[str, float | None],
    flat_tau: float = DEFAULT_FLAT_TAU,
) -> dict[str, Any]:
    """逐条断言判定兑现，返回兑现率与裁决档位。

    ``hit=None`` 表示「不可验证」（该资产当日无数据），不计入分母——不把缺数据当失败。
    """
    detail: list[dict[str, Any]] = []
    for claim in claims or []:
        asset = str(claim.get("asset") or "").upper()
        expect = str(claim.get("expect") or "").lower()
        value = returns.get(asset)
        if value is None:
            detail.append(
                {"asset": asset, "expect": expect, "ret": None, "hit": None, "reason": "missing"}
            )
            continue
        ret = float(value)
        if expect == "up":
            hit = ret > flat_tau
        elif expect == "down":
            hit = ret < -flat_tau
        else:
            hit = abs(ret) <= flat_tau
        detail.append(
            {
                "asset": asset,
                "expect": expect,
                "ret": round(ret, 6),
                "hit": bool(hit),
                "reason": None,
                "mechanism": claim.get("mechanism") or "",
                "horizon": claim.get("horizon") or "",
            }
        )

    verifiable = [item for item in detail if item["hit"] is not None]
    hit_count = sum(1 for item in verifiable if item["hit"])
    rate = hit_count / len(verifiable) if verifiable else None
    if not verifiable:
        verdict = "not_verifiable"
    elif hit_count == len(verifiable):
        verdict = "verified"
    elif rate is not None and rate >= 0.5:
        verdict = "partially_verified"
    else:
        verdict = "unverified"

    return {
        "n_claims": len(detail),
        "n_verifiable": len(verifiable),
        "n_hit": hit_count,
        "hit_rate": round(rate, 4) if rate is not None else None,
        "verdict": verdict,
        "detail": detail,
    }
