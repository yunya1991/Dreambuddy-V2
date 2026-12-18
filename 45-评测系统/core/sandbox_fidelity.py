# -*- coding: utf-8 -*-
"""R2 沙箱逼真度自检门禁：沙箱必须是生产的「平行世界」，否则拒绝其验证结果。

对沙箱启动清单做三组断言（三态裁决 pass/reject/insufficient-evidence）：

1. **数据一致性**：沙箱数据集 hash 必须等于生产快照 hash（同一份数据副本）；
2. **成本模型**：手续费 > 0、滑点 ≥ 0、资金费口径已声明，缺项/负成本即拒；
3. **PIT 合规**：数据层已核验无未来函数（no_future_rows）、embargo ≥ label horizon。

任一硬失败 → ``reject``（沙箱结果不可信，不得作为晋级证据）；证据不足 → ``insufficient``。
对应评审 R2「沙箱逼真度缺少自检脚本」。台账 SSoT：61-工程护栏工程/GUARDRAIL_REGISTRY.md。
"""

from __future__ import annotations

import math
from typing import Any

VERSION = "r2-sandbox-fidelity.v1"


class SandboxFidelityError(ValueError):
    """清单结构非法（执行错误，非三态语义拒绝）。"""


def judge(manifest: Any) -> dict[str, Any]:
    if not isinstance(manifest, dict):
        raise SandboxFidelityError("清单必须是 JSON 对象")
    sandbox_id = manifest.get("sandbox_id")
    if not isinstance(sandbox_id, str) or not sandbox_id.strip():
        raise SandboxFidelityError("sandbox_id 必须为非空字符串")

    checks: dict[str, str] = {}
    reasons: list[str] = []

    # 1) 数据一致性
    prod_hash = _dig(manifest, "production_snapshot", "dataset_hash")
    sandbox_hash = _dig(manifest, "sandbox_data", "dataset_hash")
    if not isinstance(prod_hash, str) or not prod_hash.strip():
        checks["data_identity"] = "insufficient-evidence"
        reasons.append("r2_prod_hash_missing")
    elif not isinstance(sandbox_hash, str) or not sandbox_hash.strip():
        checks["data_identity"] = "insufficient-evidence"
        reasons.append("r2_sandbox_hash_missing")
    elif sandbox_hash != prod_hash:
        checks["data_identity"] = "reject"
        reasons.append("r2_data_mismatch")
    else:
        checks["data_identity"] = "pass"

    # 2) 成本模型
    cost = manifest.get("cost_model")
    if not isinstance(cost, dict):
        checks["cost_model"] = "insufficient-evidence"
        reasons.append("r2_cost_model_missing")
    else:
        fee = cost.get("fee_rate")
        slip = cost.get("slippage_bps")
        funding = cost.get("funding_included")
        sub_reject = False
        if _num(fee) is None or _num(slip) is None or not isinstance(funding, bool):
            checks["cost_model"] = "insufficient-evidence"
            reasons.append("r2_cost_model_incomplete")
        else:
            if fee <= 0:
                sub_reject = True
                reasons.append("r2_fee_nonpositive")
            if slip < 0:
                sub_reject = True
                reasons.append("r2_slippage_negative")
            checks["cost_model"] = "reject" if sub_reject else "pass"

    # 3) PIT 合规
    pit = manifest.get("pit")
    if not isinstance(pit, dict):
        checks["pit"] = "insufficient-evidence"
        reasons.append("r2_pit_missing")
    else:
        verified = pit.get("verified")
        no_future = pit.get("no_future_rows")
        embargo = pit.get("embargo_bars")
        horizon = pit.get("label_horizon_bars")
        if verified is not True or not isinstance(no_future, bool):
            checks["pit"] = "insufficient-evidence" if verified is None else "reject"
            reasons.append("r2_pit_unverified" if verified is None else "r2_pit_failed")
        elif no_future is False:
            checks["pit"] = "reject"
            reasons.append("r2_future_rows")
        elif not (_is_int(embargo) and _is_int(horizon)):
            checks["pit"] = "insufficient-evidence"
            reasons.append("r2_pit_window_missing")
        elif embargo < horizon:
            checks["pit"] = "reject"
            reasons.append(f"r2_embargo_insufficient:{embargo}<{horizon}")
        else:
            checks["pit"] = "pass"

    values = set(checks.values())
    if "reject" in values:
        verdict = "reject"
    elif "insufficient-evidence" in values:
        verdict = "insufficient-evidence"
    else:
        verdict = "pass"

    return {
        "version": VERSION,
        "sandbox_id": sandbox_id.strip(),
        "verdict": verdict,
        "allowed": verdict == "pass",
        "reasons": reasons,
        "checks": checks,
        "input": manifest,
    }


def _dig(raw: dict[str, Any], *keys: str) -> Any:
    cur: Any = raw
    for key in keys:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _is_int(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, int)
