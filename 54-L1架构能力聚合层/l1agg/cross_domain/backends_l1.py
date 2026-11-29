# -*- coding: utf-8 -*-
"""V1 跨域检索后端 adapter + 多后端调度（SPEC-54-L1跨域协同聚合 §3.1）。

四个新后端（cap54/sem39/score9/rel23）统一实现 `search(query, top_k)`，
复用既有 FAIL-OPEN 语义：单后端异常只标 degraded，全失败返回
`all_sources_unavailable`，不伪装空成功。

MVP 用「静态语料 + 关键词匹配」实现：真实数据由各域在接线时注入 items
（54 manifest / 39 蒸馏 / 9 评分 / 23 关系表），本层不采集、不写库。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .envelope import make_envelope, make_hit, normalize_scores


class StaticCorpusBackend:
    """静态语料 + 关键词匹配后端（可被子类固定 name）。

    items: [{ref, text, keywords: [..], meta: {...}}]
    """

    name = "static"

    def __init__(self, items: Optional[List[Dict[str, Any]]] = None) -> None:
        self._items = list(items or [])

    def _score(self, query: str, item: Dict[str, Any]) -> float:
        q = (query or "").lower()
        keywords = [str(k).lower() for k in (item.get("keywords") or [])]
        if keywords:
            matched = sum(1 for k in keywords if k and k in q)
            return matched / len(keywords)
        text = str(item.get("text") or "").lower()
        return 1.0 if text and text in q else 0.0

    def search(self, query: str, top_k: int) -> List[Dict[str, Any]]:
        hits: List[Dict[str, Any]] = []
        for item in self._items:
            score = self._score(query, item)
            if score <= 0:
                continue
            hits.append(
                make_hit(
                    str(item.get("text") or item["ref"]),
                    self.name,
                    score,
                    item["ref"],
                    item.get("meta"),
                )
            )
        hits.sort(key=lambda h: -h["score"])
        return normalize_scores(hits)[: max(0, int(top_k))]


class Backend54Capability(StaticCorpusBackend):
    """54 能力出口（capability_manifest.yaml 的 intent/notes）。"""

    name = "cap54"

    def __init__(self, items: Optional[List[Dict[str, Any]]] = None) -> None:
        super().__init__(items)


class Backend39Semantic(StaticCorpusBackend):
    """39 金融语义蒸馏输出的主题/情绪/实体标签。"""

    name = "sem39"

    def __init__(self, items: Optional[List[Dict[str, Any]]] = None) -> None:
        super().__init__(items)


class Backend9Score(StaticCorpusBackend):
    """9 基本面模块评分/阶段。"""

    name = "score9"

    def __init__(self, items: Optional[List[Dict[str, Any]]] = None) -> None:
        super().__init__(items)


class Backend23Relation(StaticCorpusBackend):
    """23 四维闭环关系评估（relationship_eval）关系强度。"""

    name = "rel23"

    def __init__(self, items: Optional[List[Dict[str, Any]]] = None) -> None:
        super().__init__(items)


class CrossDomainSearch:
    """多后端 fanout + FAIL-OPEN + ref 去重（保留高分，合并来源）。"""

    def __init__(self, backends: Optional[List[Any]] = None) -> None:
        if backends is None:
            backends = [
                Backend54Capability(),
                Backend39Semantic(),
                Backend9Score(),
                Backend23Relation(),
            ]
        self._backends = list(backends)

    def search(
        self,
        query: str,
        top_k: int = 5,
        sources: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        per_source: Dict[str, List[Dict[str, Any]]] = {}
        degraded: List[str] = []
        for be in self._backends:
            if sources and be.name not in sources:
                continue
            try:
                per_source[be.name] = be.search(query, top_k)
            except Exception:  # noqa: BLE001 — 单后端失败只标 degraded
                degraded.append(be.name)

        if not per_source:
            return make_envelope(
                query,
                [],
                degraded_sources=degraded,
                degraded=True,
                meta={
                    "reason": "all_sources_unavailable",
                    "error_code": "all_sources_unavailable",
                },
            )

        seen: Dict[str, Dict[str, Any]] = {}
        for src, hits in per_source.items():
            for h in hits:
                key = h["ref"]
                if key not in seen or h["score"] > seen[key]["score"]:
                    merged = dict(h)
                    merged["sources"] = [src]
                    seen[key] = merged
                elif src not in seen[key].get("sources", []):
                    seen[key]["sources"].append(src)

        merged_hits = sorted(seen.values(), key=lambda h: -h["score"])[: max(0, int(top_k))]
        return make_envelope(
            query,
            merged_hits,
            degraded_sources=degraded,
            meta={"per_source": {s: len(v) for s, v in per_source.items()}},
        )
