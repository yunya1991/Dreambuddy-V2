"""jev A/B 对照测试（SPEC-29 §6.3）。

A = 基础链路（evaluate_macro）；B = 基础 + jev 审核员。
判定口径：
    * pass / unavailable → 保持基础方向（unavailable 完全回退）
    * block / abstain → 不产生方向（拦截该次裁决）
    * 指标：覆盖、方向正确率、误拦、平仓收益代理、弃权率、时延
    * 样本不足 → blocked_insufficient_data；无显著提升 → inconclusive
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from event_driven.jev_adjudicator import JevAdjudicator


def _mod():
    import importlib.util

    path = Path(__file__).resolve().parents[1] / "scripts" / "ab_compare_jev.py"
    spec = importlib.util.spec_from_file_location("ab_compare_jev", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _row(event_id: str, aligned: float, *, strength: float = 0.9, horizon: float = 24.0):
    return {
        "event_id": event_id,
        "event_type": "nfp",
        "release_at": "2026-01-02T13:30:00+00:00",
        "direction": "short",
        "strength": strength,
        "confidence": 0.8,
        "horizon_h": horizon,
        "aligned": aligned,
    }


def test_derive_b_direction():
    mod = _mod()
    assert mod.derive_b_direction("long", "pass") == "long"
    assert mod.derive_b_direction("long", "unavailable") == "long"
    assert mod.derive_b_direction("long", "block") == "neutral"
    assert mod.derive_b_direction("short", "abstain") == "neutral"
    # 盲测：用模型自判方向
    assert mod.derive_b_direction("short", "pass", "long", blind=True) == "long"
    assert mod.derive_b_direction("short", "pass", "neutral", blind=True) == "neutral"


def test_build_evidence_blind_hides_base_conclusion():
    mod = _mod()
    event = {
        "event_type": "nfp",
        "phase": "repricing",
        "direction": "long",
        "strength": 0.8,
        "confidence": 0.8,
        "surprise_z": -1.2,
        "open_block": "none",
        "chain_trace": ["direction=long"],
    }
    blind = mod.build_evidence(event, blind=True)
    assert "direction" not in blind["macro"]
    assert "strength" not in blind["macro"]
    assert blind["macro"]["surprise_z"] == -1.2
    assert "rule_chain_trace" not in blind
    normal = mod.build_evidence(event)
    assert normal["macro"]["direction"] == "long"
    assert normal["rule_chain_trace"] == ["direction=long"]


def test_blind_direction_used_in_metrics():
    mod = _mod()
    rows = [
        {
            "event_id": "e1",
            "event_type": "nfp",
            "direction": "short",
            "strength": 0.9,
            "horizon_h": 24.0,
            "mean_return": -0.02,  # 市场下跌：A(short) 正确
            "aligned": 0.02,
        }
    ]
    decisions = {"e1": {"verdict": "pass", "b_direction": "long", "latency_ms": 10.0}}
    report = mod.compare_rows(
        rows, decisions, horizons=(24.0,), close_threshold=0.85, min_events=1, seed=7
    )
    horizon = report["horizons"][0]
    assert horizon["A"]["mean_aligned"] == 0.02
    assert horizon["B"]["mean_aligned"] == -0.02  # 模型改判 long → 逆势
    assert horizon["B"]["changed_direction"] == 1
    assert horizon["B"]["changed_right"] == 0


def test_block_improves_and_gate_passes():
    mod = _mod()
    rows = []
    decisions = {}
    for index in range(10):
        event_id = f"e{index}"
        if index < 5:
            rows.append(_row(event_id, 0.02))
            decisions[event_id] = {"verdict": "pass", "latency_ms": 100.0}
        else:
            rows.append(_row(event_id, -0.03))
            decisions[event_id] = {"verdict": "block", "latency_ms": 120.0}
    report = mod.compare_rows(
        rows, decisions, horizons=(24.0,), close_threshold=0.85, min_events=10, seed=7
    )
    horizon = report["horizons"][0]
    assert horizon["A"]["mean_aligned"] < 0
    assert horizon["B"]["mean_aligned"] > 0
    assert horizon["B"]["coverage"] == 0.5
    assert horizon["B"]["blocked"] == 5
    assert horizon["B"]["blocked_when_base_right"] == 0
    assert horizon["p_improve"] >= 0.9
    assert report["gate"]["passed"] is True
    assert report["status"] == "pass"


def test_unavailable_falls_back_to_base():
    mod = _mod()
    rows = [_row("e1", 0.02), _row("e2", -0.01), _row("e3", 0.03)]
    decisions = {
        f"e{index}": {"verdict": "unavailable", "error": "timeout", "latency_ms": 50.0}
        for index in (1, 2, 3)
    }
    report = mod.compare_rows(
        rows, decisions, horizons=(24.0,), close_threshold=0.85, min_events=3, seed=7
    )
    horizon = report["horizons"][0]
    assert horizon["B"]["coverage"] == 1.0
    assert horizon["B"]["unavailable_rate"] == 1.0
    assert horizon["B"]["mean_aligned"] == horizon["A"]["mean_aligned"]
    assert report["status"] == "inconclusive"


def test_abstain_blocks_direction():
    mod = _mod()
    rows = [_row("e1", 0.02), _row("e2", 0.01)]
    decisions = {key: {"verdict": "abstain", "latency_ms": 80.0} for key in ("e1", "e2")}
    report = mod.compare_rows(
        rows, decisions, horizons=(24.0,), close_threshold=0.85, min_events=2, seed=7
    )
    horizon = report["horizons"][0]
    assert horizon["B"]["coverage"] == 0.0
    assert horizon["B"]["abstain_rate"] == 1.0
    assert horizon["B"]["blocked"] == 2
    assert horizon["B"]["accuracy_covered"] is None


def test_insufficient_sample_blocked():
    mod = _mod()
    rows = [_row("e1", 0.02)]
    decisions = {"e1": {"verdict": "pass", "latency_ms": 10.0}}
    report = mod.compare_rows(
        rows, decisions, horizons=(24.0,), close_threshold=0.85, min_events=10, seed=7
    )
    assert report["status"] == "blocked_insufficient_data"


def _make_db(path: Path, *, events: int = 6) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "CREATE TABLE mm_metrics (timestamp INTEGER, sub_category TEXT, "
            "metric_name TEXT, metric_value REAL, source TEXT)"
        )
        base = 1767225600
        rows = []
        for index in range(events):
            release_ts = base + index * 30 * 86400
            rows.append(
                (release_ts, "forexfactory", "us_nfp_surprise", float(index + 1), "forexfactory")
            )
            rows.append((release_ts, "SP500", "value", 100.0 + index, "local"))
            rows.append((release_ts + 86400, "SP500", "value", 101.0 + index, "local"))
        conn.executemany(
            "INSERT INTO mm_metrics (timestamp, sub_category, metric_name, metric_value, source) "
            "VALUES (?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()
    finally:
        conn.close()


def test_cli_mock_writes_report(tmp_path):
    mod = _mod()
    db = tmp_path / "snapshot.db"
    _make_db(db, events=6)
    out_json = tmp_path / "ab.json"
    out_md = tmp_path / "ab.md"
    code = mod.main(
        [
            "--db",
            str(db),
            "--llm",
            "mock",
            "--min-events",
            "2",
            "--horizons",
            "24",
            "--out",
            str(out_json),
            "--out-md",
            str(out_md),
        ]
    )
    assert code == 0
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["llm"]["mode"] == "mock"
    assert payload["inputs"]["events"] >= 2
    assert payload["status"] in {"inconclusive", "blocked_insufficient_data", "pass"}
    assert out_md.exists()


def test_adjudicator_wrapper_uses_real_parse():
    """确认 mock 走的是真实 JSON 解析（引用为空是合法子集）。"""
    mod = _mod()
    adjudicator = mod.make_mock_adjudicator()
    decision = adjudicator.adjudicate({"direction": "long"}, {"macro": {}})
    assert decision.verdict == "pass"
    assert isinstance(adjudicator, JevAdjudicator)
