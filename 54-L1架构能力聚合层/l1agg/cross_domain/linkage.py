# -*- coding: utf-8 -*-
"""V2 跨域联想聚合（SPEC-54-L1跨域协同聚合 §3.1）。

三信号线性加权：score = w_co·cooccur + w_sem·cosine + w_graph·graph_dist。
阈值过滤对齐传统关联规则 min_support（附录 A.1）+ 54 能力级 min_n / quality 门禁。
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

DEFAULT_WEIGHTS: Dict[str, float] = {"cooccur": 0.4, "cosine": 0.4, "graph": 0.2}
_SIGNAL_ORDER = ("cooccur", "cosine", "graph")


def cosine(a: List[float], b: List[float]) -> Optional[float]:
    """余弦相似度；长度不等或任一为零向量返回 None（不可比）。"""
    if not a or not b or len(a) != len(b):
        return None
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return None
    return dot / (na * nb)


def assess_relations(
    anchor: str,
    candidates: List[Dict[str, Any]],
    *,
    signals: Dict[str, Dict[str, float]],
    weights: Optional[Dict[str, float]] = None,
    threshold: float = 0.35,
    min_n: int = 0,
) -> Dict[str, Any]:
    """对候选集做三信号加权打分 + 阈值/样本过滤，返回 related + filtered。

    Args:
        anchor: 锚点 id（资产/指标/主题）。
        candidates: [{id, label, source, ref, sample_n?}]。
        signals: {candidate_id: {cooccur, cosine, graph}}，缺失信号按 0 处理。
        threshold: 关联分下限，低于即过滤（filter_reason=low_score）。
        min_n: 样本下限，candidate.sample_n < min_n 即过滤（insufficient_sample）。
    """
    w = dict(DEFAULT_WEIGHTS)
    if weights:
        w.update(weights)

    related: List[Dict[str, Any]] = []
    filtered: List[Dict[str, Any]] = []
    for cand in candidates:
        cid = str(cand["id"])
        sig = signals.get(cid) or {}
        sample_n = cand.get("sample_n")
        if min_n and sample_n is not None and sample_n < min_n:
            filtered.append({**cand, "filter_reason": "insufficient_sample"})
            continue
        score = round(
            sum(w.get(k, 0.0) * float(sig.get(k, 0.0) or 0.0) for k in _SIGNAL_ORDER),
            6,
        )
        if score < threshold:
            filtered.append({**cand, "score": score, "filter_reason": "low_score"})
            continue
        reason = "+".join(k for k in _SIGNAL_ORDER if float(sig.get(k, 0.0) or 0.0) > 0) or "none"
        related.append(
            {
                "id": cid,
                "label": cand.get("label", cid),
                "source": cand.get("source", ""),
                "ref": cand.get("ref", ""),
                "score": score,
                "reason": reason,
                "signals": dict(sig),
            }
        )

    related.sort(key=lambda r: (-r["score"], r["id"]))
    return {
        "anchor": anchor,
        "related": related,
        "filtered": filtered,
        "filtered_count": len(filtered),
        "weights": w,
        "threshold": threshold,
        "min_n": min_n,
    }
