# -*- coding: utf-8 -*-
"""G3 机械化跨域聚合工作流（SPEC-54-L1跨域协同聚合 §4）。

流程：collect(V1 跨域检索) → aggregate(V2 三信号联想) → filter(阈值/min_n)
→ 产出带 run_hash 的报告。同输入 → 同 run_hash（幂等），纯内存不写生产表。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List, Optional

from .backends_l1 import CrossDomainSearch
from .linkage import assess_relations


def _canonical(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class CrossDomainWorkflow:
    """跨域协同聚合工作流（V1 + V2 MVP）。"""

    def __init__(
        self,
        backends: Optional[List[Any]] = None,
        *,
        weights: Optional[Dict[str, float]] = None,
        threshold: float = 0.35,
        min_n: int = 0,
    ) -> None:
        self._search = CrossDomainSearch(backends)
        self._weights = weights
        self._threshold = threshold
        self._min_n = min_n

    def run(
        self,
        *,
        anchor: str,
        query: str,
        candidates: List[Dict[str, Any]],
        signals: Dict[str, Dict[str, float]],
        top_k: int = 5,
    ) -> Dict[str, Any]:
        env = self._search.search(query, top_k=top_k)
        link = assess_relations(
            anchor,
            candidates,
            signals=signals,
            weights=self._weights,
            threshold=self._threshold,
            min_n=self._min_n,
        )

        report: Dict[str, Any] = {
            "query": query,
            "anchor": anchor,
            "hits": env["hits"],
            "related": link["related"],
            "filtered": link["filtered"],
            "filtered_count": link["filtered_count"],
            "degraded_sources": env["degraded_sources"],
            "weights": link["weights"],
            "threshold": self._threshold,
            "min_n": self._min_n,
            "stats": {
                "hit_count": len(env["hits"]),
                "related_count": len(link["related"]),
                "filtered_count": link["filtered_count"],
            },
        }
        report["run_hash"] = hashlib.sha256(
            _canonical(
                {
                    "query": query,
                    "anchor": anchor,
                    "hits": [(h["ref"], h["score"]) for h in env["hits"]],
                    "related": [(r["id"], r["score"]) for r in link["related"]],
                    "filtered": [f["id"] for f in link["filtered"]],
                    "weights": link["weights"],
                    "threshold": self._threshold,
                    "min_n": self._min_n,
                }
            ).encode("utf-8")
        ).hexdigest()
        return report
