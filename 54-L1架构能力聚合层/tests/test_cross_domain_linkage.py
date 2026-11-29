# -*- coding: utf-8 -*-
"""V2 跨域联想聚合（三信号打分 + 阈值过滤）RED→GREEN 测试。

验收 AC-4（可复现）、AC-5（阈值/min_n 过滤生效）。
"""

import os
import sys

import pytest

_MODULE_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _MODULE_ROOT not in sys.path:
    sys.path.insert(0, _MODULE_ROOT)

from l1agg.cross_domain.linkage import assess_relations, cosine  # noqa: E402


def _cand(cid, label="x", source="cap54", ref=None, sample_n=None):
    d = {"id": cid, "label": label, "source": source, "ref": ref or f"ref::{cid}"}
    if sample_n is not None:
        d["sample_n"] = sample_n
    return d


def test_cosine_basic():
    assert cosine([1, 0, 0], [1, 0, 0]) == pytest.approx(1.0)
    assert cosine([1, 0, 0], [0, 1, 0]) == pytest.approx(0.0)
    assert cosine([0, 0], [1, 0]) is None  # 零向量不可比


def test_weighted_score_and_reason():
    cands = [_cand("oi"), _cand("addr")]
    signals = {
        "oi": {"cooccur": 0.5, "cosine": 0.8, "graph": 0.0},
        "addr": {"cooccur": 0.0, "cosine": 0.2, "graph": 0.0},
    }
    out = assess_relations("BTC", cands, signals=signals, threshold=0.0)
    rel = {r["id"]: r for r in out["related"]}
    # oi = 0.4*0.5 + 0.4*0.8 = 0.52 ; addr = 0.4*0.2 = 0.08
    assert rel["oi"]["score"] == pytest.approx(0.52, abs=1e-6)
    assert rel["addr"]["score"] == pytest.approx(0.08, abs=1e-6)
    assert "cooccur" in rel["oi"]["reason"] and "cosine" in rel["oi"]["reason"]
    # 排序：高分在前
    assert [r["id"] for r in out["related"]] == ["oi", "addr"]


def test_threshold_filters_low_score():
    cands = [_cand("oi"), _cand("addr")]
    signals = {
        "oi": {"cosine": 0.9},
        "addr": {"cosine": 0.1},
    }
    out = assess_relations("BTC", cands, signals=signals, threshold=0.35)
    ids = [r["id"] for r in out["related"]]
    assert ids == ["oi"]
    assert out["filtered_count"] == 1
    assert out["filtered"][0]["id"] == "addr"
    assert out["filtered"][0]["filter_reason"] == "low_score"


def test_min_n_filters_insufficient_sample():
    cands = [_cand("oi", sample_n=10), _cand("addr", sample_n=300)]
    signals = {"oi": {"cosine": 0.9}, "addr": {"cosine": 0.9}}
    out = assess_relations("BTC", cands, signals=signals, threshold=0.0, min_n=250)
    ids = [r["id"] for r in out["related"]]
    assert ids == ["addr"]
    assert any(
        f["id"] == "oi" and f["filter_reason"] == "insufficient_sample" for f in out["filtered"]
    )


def test_reproducible_same_input_same_order():
    cands = [_cand("a"), _cand("b"), _cand("c")]
    signals = {
        "a": {"cosine": 0.5},
        "b": {"cosine": 0.5},
        "c": {"cosine": 0.5},
    }
    first = assess_relations("BTC", cands, signals=signals, threshold=0.0)
    second = assess_relations("BTC", cands, signals=signals, threshold=0.0)
    assert [r["id"] for r in first["related"]] == [r["id"] for r in second["related"]]


def test_related_items_carry_ref_and_label():
    cands = [_cand("oi", label="合约持仓量", source="score9")]
    out = assess_relations("BTC", cands, signals={"oi": {"cosine": 0.9}}, threshold=0.0)
    r = out["related"][0]
    assert r["ref"] == "ref::oi"
    assert r["label"] == "合约持仓量"
    assert r["source"] == "score9"
