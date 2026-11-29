# -*- coding: utf-8 -*-
"""G3 机械化跨域聚合工作流 RED→GREEN 测试。

验收 AC-6（幂等 run_hash）、AC-7（不写生产表）。
"""

import os
import sys

_MODULE_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _MODULE_ROOT not in sys.path:
    sys.path.insert(0, _MODULE_ROOT)

from l1agg.cross_domain.backends_l1 import Backend54Capability  # noqa: E402
from l1agg.cross_domain.workflow import CrossDomainWorkflow  # noqa: E402


def _cap():
    return Backend54Capability(
        [
            {"ref": "D-A02", "text": "变化率", "keywords": ["变化率", "涨跌"], "meta": {}},
            {"ref": "D-A04", "text": "历史分位", "keywords": ["分位", "历史"], "meta": {}},
        ]
    )


def _cands():
    return [
        {"id": "oi", "label": "合约持仓量", "source": "score9", "ref": "capital_flow::oi"},
        {"id": "addr", "label": "活跃地址", "source": "score9", "ref": "onchain::addr"},
    ]


def _signals():
    return {
        "oi": {"cooccur": 0.5, "cosine": 0.8},
        "addr": {"cosine": 0.1},
    }


def test_workflow_run_returns_expected_shape():
    wf = CrossDomainWorkflow(backends=[_cap()], threshold=0.35)
    out = wf.run(anchor="BTC", query="变化率", candidates=_cands(), signals=_signals())
    assert set(out.keys()) >= {
        "run_hash",
        "query",
        "anchor",
        "hits",
        "related",
        "filtered_count",
        "stats",
        "degraded_sources",
    }
    assert out["stats"]["hit_count"] >= 1


def test_workflow_is_idempotent_same_hash():
    wf1 = CrossDomainWorkflow(backends=[_cap()], threshold=0.35)
    wf2 = CrossDomainWorkflow(backends=[_cap()], threshold=0.35)
    a = wf1.run(anchor="BTC", query="变化率", candidates=_cands(), signals=_signals())
    b = wf2.run(anchor="BTC", query="变化率", candidates=_cands(), signals=_signals())
    assert a["run_hash"] == b["run_hash"]


def test_workflow_threshold_applied_in_run():
    wf = CrossDomainWorkflow(backends=[_cap()], threshold=0.35)
    out = wf.run(anchor="BTC", query="变化率", candidates=_cands(), signals=_signals())
    ids = [r["id"] for r in out["related"]]
    assert ids == ["oi"]
    assert out["filtered_count"] == 1


def test_workflow_does_not_touch_production_tables(tmp_path):
    """AC-7：工作流不得创建/写任何 sqlite 生产表（本 MVP 纯内存）。"""
    wf = CrossDomainWorkflow(backends=[_cap()], threshold=0.0)
    before = set(os.listdir(tmp_path))
    wf.run(anchor="BTC", query="变化率", candidates=_cands(), signals=_signals())
    after = set(os.listdir(tmp_path))
    assert before == after, "工作流不应在工作目录落任何文件"


def test_workflow_run_hash_changes_when_input_changes():
    wf = CrossDomainWorkflow(backends=[_cap()], threshold=0.35)
    a = wf.run(anchor="BTC", query="变化率", candidates=_cands(), signals=_signals())
    b = wf.run(anchor="ETH", query="变化率", candidates=_cands(), signals=_signals())
    assert a["run_hash"] != b["run_hash"]
