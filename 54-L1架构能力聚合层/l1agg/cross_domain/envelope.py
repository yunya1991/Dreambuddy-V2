# -*- coding: utf-8 -*-
"""统一信封（V1）：跨域检索/联想的统一返回结构 + 契约校验。

硬约束（ADR-C3）：每条 hit / related 必须携带非空 ref（来源锚点），
禁止无锚点黑箱，保证结果可追溯、可核验。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def make_hit(
    text: str,
    source: str,
    score: float,
    ref: str,
    meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """构造单条命中；text/source/ref 任一为空即契约违规。"""
    if not ref:
        raise ValueError("hit.ref 不能为空（证据必须可追溯）")
    if not text:
        raise ValueError("hit.text 不能为空")
    if not source:
        raise ValueError("hit.source 不能为空")
    return {
        "text": text,
        "source": source,
        "score": float(score),
        "ref": ref,
        "meta": dict(meta or {}),
    }


def normalize_scores(hits: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """单后端内 min-max 归一（跨后端不混合，避免量纲不可比）。"""
    if not hits:
        return hits
    scores = [h["score"] for h in hits]
    lo, hi = min(scores), max(scores)
    if hi == lo:
        v = 1.0 if hi > 0 else 0.0
        for h in hits:
            h["score"] = v
        return hits
    span = hi - lo
    for h in hits:
        h["score"] = round((h["score"] - lo) / span, 4)
    return hits


def make_envelope(
    query: str,
    hits: List[Dict[str, Any]],
    *,
    related: Optional[List[Dict[str, Any]]] = None,
    anchor: Optional[Dict[str, Any]] = None,
    degraded_sources: Optional[List[str]] = None,
    quality: Optional[Dict[str, Any]] = None,
    meta: Optional[Dict[str, Any]] = None,
    degraded: bool = False,
) -> Dict[str, Any]:
    """装配统一信封；不做校验（由 validate_envelope 单独强制）。"""
    return {
        "query": query,
        "anchor": anchor,
        "hits": list(hits or []),
        "related": list(related or []),
        "degraded_sources": list(degraded_sources or []),
        "quality": quality or {"status": "ok"},
        "degraded": bool(degraded),
        "meta": dict(meta or {}),
    }


def validate_envelope(env: Dict[str, Any]) -> bool:
    """校验契约；任一条缺失 text/source/score/ref 或 ref 为空即抛 ValueError。"""
    problems: List[str] = []
    for bucket in ("hits", "related"):
        for item in env.get(bucket) or []:
            for key in ("text", "source", "score", "ref"):
                if key not in item:
                    problems.append(f"{bucket} 条目缺少 {key}")
            if not item.get("ref"):
                problems.append(f"{bucket} 条目 ref 为空")
    if problems:
        raise ValueError("envelope 契约违规: " + "; ".join(sorted(set(problems))))
    return True
