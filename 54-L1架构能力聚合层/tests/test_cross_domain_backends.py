# -*- coding: utf-8 -*-
"""L1 跨域检索贯通（V1）RED→GREEN 测试。

验收 AC-1（单后端 FAIL-OPEN）、AC-2（全失败 all_sources_unavailable）、
AC-3（统一信封契约）、AC-4（ref 去重取高分）。
"""

import os
import sys

import pytest

_MODULE_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _MODULE_ROOT not in sys.path:
    sys.path.insert(0, _MODULE_ROOT)

from l1agg.cross_domain.envelope import (  # noqa: E402
    make_envelope,
    make_hit,
    validate_envelope,
)


def _items(*triples):
    return [
        {"ref": ref, "text": text, "keywords": list(kw), "meta": {}} for ref, text, kw in triples
    ]


# ── AC-3 统一信封契约 ──────────────────────────────────────────


def test_make_hit_requires_ref_text_source():
    with pytest.raises(ValueError):
        make_hit(text="x", source="cap54", score=1.0, ref="")
    with pytest.raises(ValueError):
        make_hit(text="", source="cap54", score=1.0, ref="D-A01")
    with pytest.raises(ValueError):
        make_hit(text="x", source="", score=1.0, ref="D-A01")


def test_validate_envelope_rejects_hit_without_ref():
    bad = make_envelope("q", hits=[{"text": "x", "source": "s", "score": 1.0, "ref": ""}])
    with pytest.raises(ValueError):
        validate_envelope(bad)


def test_validate_envelope_accepts_good_envelope():
    env = make_envelope(
        "资金费率",
        hits=[make_hit("资金费率", "cap54", 0.9, "D-A02")],
        related=[{**make_hit("持仓量", "score9", 0.6, "capital_flow::oi"), "reason": "cosine"}],
    )
    validate_envelope(env)  # 不抛异常即通过


# ── AC-1 / AC-2 多后端调度 FAIL-OPEN ──────────────────────────


class _Boom:
    name = "boom"

    def search(self, query, top_k):
        raise RuntimeError("backend down")


def test_single_backend_failure_is_degraded_not_fatal():
    from l1agg.cross_domain.backends_l1 import Backend54Capability, CrossDomainSearch

    cap = Backend54Capability(_items(("D-A02", "变化率", ["变化率", "涨跌"])))
    search = CrossDomainSearch([cap, _Boom()])
    env = search.search("变化率")
    assert "boom" in env["degraded_sources"]
    assert "cap54" not in env["degraded_sources"]
    assert env["hits"], "可用后端仍应返回结果"
    assert env["hits"][0]["ref"] == "D-A02"


def test_all_backends_fail_returns_all_sources_unavailable():
    from l1agg.cross_domain.backends_l1 import CrossDomainSearch

    env = CrossDomainSearch([_Boom()]).search("x")
    assert env["hits"] == []
    assert env.get("degraded") is True
    assert env["meta"]["error_code"] == "all_sources_unavailable"


def test_ref_dedupe_keeps_highest_score_and_merges_sources():
    from l1agg.cross_domain.backends_l1 import (
        Backend9Score,
        Backend54Capability,
        CrossDomainSearch,
    )

    # 同一 ref 出现在两个后端
    cap = Backend54Capability(_items(("K1", "资金费率", ["资金费率"])))
    score = Backend9Score(_items(("K1", "资金费率评分", ["资金费率"])))
    env = CrossDomainSearch([cap, score]).search("资金费率")
    refs = [h["ref"] for h in env["hits"]]
    assert refs.count("K1") == 1
    merged = next(h for h in env["hits"] if h["ref"] == "K1")
    assert set(merged["sources"]) == {"cap54", "score9"}


def test_cross_domain_backend_names_are_stable():
    from l1agg.cross_domain import backends_l1 as b

    assert b.Backend54Capability.name == "cap54"
    assert b.Backend39Semantic.name == "sem39"
    assert b.Backend9Score.name == "score9"
    assert b.Backend23Relation.name == "rel23"
