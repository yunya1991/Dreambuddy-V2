"""main_nn_metrics 语义快照单测（15 TD §14，取自 decisions payload）。"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

_EXPORTER_DIR = Path(__file__).resolve().parents[1] / "exporter"
sys.path.insert(0, str(_EXPORTER_DIR))

from business_metrics_exporter import Collector  # noqa: E402

_CFG = Path(__file__).resolve().parents[1] / "config" / "monitoring.yaml"
_DOMAINS = Path(__file__).resolve().parents[1] / "config" / "domains.yaml"


def _decision(symbol: str, *, path_count: int, conflict: bool, locked: bool, freeze: bool) -> dict:
    paths = [
        {
            "path_id": f"ev:x:{symbol}:D3:hours:trend",
            "source": "11-bcrm-tactical",
            "direction": "long",
            "confidence": 0.9,
            "dimension": "D3",
        },
        {
            "path_id": f"ev:y:{symbol}:D1:days:trend",
            "source": "40-cycle",
            "direction": "short",
            "confidence": 0.05,
            "dimension": "D1",
        },
    ]
    return {
        "ts": datetime.now(timezone.utc).isoformat(),
        "symbol": symbol,
        "mode": "live",
        "confidence": 0.62,
        "payload": {
            "w4": {"conflict_flag": conflict, "total": 0.62, "direction": "long"},
            "dominance": {"overall_leader": "ev:y", "overall_fallback_argmax": True},
            "trigger_flap": {"locked": locked, "switches_in_window": 2},
            "constraint_freeze": freeze,
            "path_count": path_count,
            "paths": paths,
        },
    }


def test_semantic_snapshot_from_decisions(tmp_path: Path) -> None:
    runtime = tmp_path / "50-NN主矛盾评估器" / "runtime"
    runtime.mkdir(parents=True)
    rows = [
        _decision("BTC", path_count=4, conflict=True, locked=False, freeze=False),
        _decision("ETH", path_count=2, conflict=False, locked=True, freeze=True),
    ]
    (runtime / "decisions.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
    )

    metrics = Collector(tmp_path, _CFG, _DOMAINS).main_nn_metrics()
    text = "\n".join(metrics)

    assert "dreambuddy_main_nn_decision_samples 2" in text
    assert "dreambuddy_main_nn_path_count 4" in text
    assert "dreambuddy_main_nn_contradiction_present 1" in text
    assert "dreambuddy_main_nn_dominance_fallback_ratio 1.0" in text
    assert "dreambuddy_main_nn_trigger_flap_locked_ratio 0.5" in text
    assert "dreambuddy_main_nn_constraint_freeze_ratio 0.5" in text
    assert "dreambuddy_main_nn_dimension_neutral_ratio 0.5" in text
    assert "dreambuddy_main_nn_evidence_sources_ok 2" in text


def test_per_token_bus_family_and_macro_metrics(tmp_path: Path) -> None:
    """43 逐币发布、总线分源、50 家族权重/碰撞、40 宏观约束的核心监控点。"""
    now = datetime.now(timezone.utc).isoformat()
    rt43 = tmp_path / "43-战略承接推演层" / "runtime"
    rt43.mkdir(parents=True)
    per_token = [
        {"symbol": "BTC/USDT", "payload": {"default_ratio": 0.08}},
        {"symbol": "ETH/USDT", "payload": {"default_ratio": 0.12}},
    ]
    (rt43 / "strategic_extension_signals.jsonl").write_text(
        "\n".join(json.dumps(r) for r in per_token) + "\n", encoding="utf-8"
    )

    rt42 = tmp_path / "42-神经网络交易协调层" / "runtime"
    rt42.mkdir(parents=True)
    bus = {
        "generated_at": now,
        "sources": ["strategic_extension", "bdsm", "11-bcrm-tactical"],
        "signal_count": 4,
        "rejected_count": 0,
        "signals": [
            {"source": "strategic_extension"},
            {"source": "strategic_extension"},
            {"source": "bdsm"},
            {"source": "11-bcrm-tactical"},
        ],
    }
    (rt42 / "bus_state.json").write_text(json.dumps(bus), encoding="utf-8")

    rt50 = tmp_path / "50-NN主矛盾评估器" / "runtime"
    rt50.mkdir(parents=True)
    decisions = [
        {
            "ts": now,
            "symbol": "BTC-USDT-SWAP",
            "mode": "shadow",
            "confidence": 0.6,
            "payload": {
                "path_count": 2,
                "paths": [
                    {
                        "source": "43-strategic",
                        "direction": "long",
                        "confidence": 0.8,
                        "dimension": "D1",
                        "weight": 0.10,
                    },
                    {
                        "source": "11-bdsm",
                        "direction": "long",
                        "confidence": 0.8,
                        "dimension": "C6",
                        "weight": 0.15,
                    },
                ],
                "coordination_events": [{"type": "collision", "conflict": True}],
            },
        },
        {
            "ts": now,
            "symbol": "ETH-USDT-SWAP",
            "mode": "shadow",
            "confidence": 0.5,
            "payload": {
                "path_count": 1,
                "paths": [
                    {
                        "source": "11-bcrm-tactical",
                        "direction": "short",
                        "confidence": 0.8,
                        "dimension": "D3",
                        "weight": 0.20,
                    }
                ],
                "coordination_events": [],
            },
        },
    ]
    (rt50 / "decisions.jsonl").write_text(
        "\n".join(json.dumps(r) for r in decisions) + "\n", encoding="utf-8"
    )

    rt40 = tmp_path / "40-周期神经网络系统"
    rt40.mkdir(parents=True)
    (rt40 / "macro_constraint.json").write_text(
        json.dumps({"generated_at": now, "gross_cap": 1.0}), encoding="utf-8"
    )

    text = "\n".join(Collector(tmp_path, _CFG, _DOMAINS).main_nn_metrics())

    assert "dreambuddy_main_nn_strategic_per_token_present 1" in text
    assert "dreambuddy_main_nn_strategic_per_token_symbols 2" in text
    assert "dreambuddy_main_nn_strategic_publish_rate 0.0833" in text
    assert "dreambuddy_main_nn_strategic_max_default_ratio 0.12" in text
    assert "dreambuddy_main_nn_strategic_default_ratio_ok 1" in text
    assert 'dreambuddy_main_nn_bus_source_signal_count{source="43-strategic"} 2' in text
    assert 'dreambuddy_main_nn_bus_source_signal_count{source="11-bdsm"} 1' in text
    assert 'dreambuddy_main_nn_bus_source_signal_count{source="11-bcrm-tactical"} 1' in text
    assert "dreambuddy_main_nn_decision_43_coverage_ratio 0.5" in text
    assert "dreambuddy_main_nn_decision_collision_count 1" in text
    assert 'dreambuddy_main_nn_decision_source_weight{source="43-strategic"} 0.1' in text
    assert "dreambuddy_main_nn_macro_constraint_present 1" in text
    assert "dreambuddy_main_nn_macro_constraint_stale 0" in text


def test_p2_join_and_attach_ratios(tmp_path: Path) -> None:
    runtime = tmp_path / "50-NN主矛盾评估器" / "runtime"
    runtime.mkdir(parents=True)
    rows = []
    for sym, did, mode in (
        ("A", "D1", "live"),
        ("B", "D2", "live"),
        ("C", "D3", "shadow"),
        ("D", "D4", "live"),
    ):
        rec = _decision(sym, path_count=1, conflict=False, locked=False, freeze=False)
        rec["decision_id"] = did
        rec["mode"] = mode
        rows.append(rec)
    (runtime / "decisions.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
    )

    audit = tmp_path / "22-执行引擎中心" / "audit"
    audit.mkdir(parents=True)
    now = datetime.now(timezone.utc).isoformat()
    fills = [
        {
            "ts": now,
            "decision_id": "D1",
            "order_placed": True,
            "request": {"sl_pct": 1.5, "tp_pct": 3.0},
        },
        {
            "ts": now,
            "decision_id": "D2",
            "order_placed": True,
            "request": {"sl_pct": 0, "tp_pct": 0},
        },
        {
            "ts": now,
            "decision_id": "D3",
            "order_placed": True,
            "request": {"sl_pct": 1.5, "tp_pct": 3.0},
        },
    ]
    (audit / "x1_live_fills.jsonl").write_text(
        "\n".join(json.dumps(r) for r in fills) + "\n", encoding="utf-8"
    )

    text = "\n".join(Collector(tmp_path, _CFG, _DOMAINS).main_nn_metrics())

    assert "dreambuddy_main_nn_decision_fill_join_ratio 0.6667" in text
    assert "dreambuddy_main_nn_fill_sltp_attach_ratio 0.6667" in text


def test_shadow_washout_coverage_metrics(tmp_path: Path) -> None:
    shadow = tmp_path / "50-NN主矛盾评估器" / "runtime" / "shadow"
    shadow.mkdir(parents=True)
    (shadow / "contradiction_stats.json").write_text(
        json.dumps(
            {
                "washout_coverage": 0.32,
                "washout_insufficient_ohlcv": 19,
                "washout_errors": 21,
                "washout_decision_coverage": 0.8889,
                "washout_decision_symbols": 10,
                "washout_decision_labeled": 9,
                "washout_decision_covered": 8,
                "washout_decision_unavailable": 1,
                "washout_decision_errors": 1,
                "washout_decision_absent": 0,
                "washout_decision_insufficient_ohlcv": 1,
                "washout_pool_symbols": 81,
                "washout_pool_labeled": 58,
                "washout_pool_covered": 28,
                "washout_pool_unavailable": 23,
            }
        ),
        encoding="utf-8",
    )

    text = "\n".join(Collector(tmp_path, _CFG, _DOMAINS).main_nn_metrics())

    assert "dreambuddy_main_nn_shadow_washout_coverage 0.32" in text
    assert "dreambuddy_main_nn_shadow_washout_insufficient_ohlcv 19" in text
    assert "dreambuddy_main_nn_shadow_washout_errors 21" in text
    assert "dreambuddy_main_nn_shadow_washout_decision_coverage 0.8889" in text
    assert "dreambuddy_main_nn_shadow_washout_decision_symbols 10" in text
    assert "dreambuddy_main_nn_shadow_washout_decision_labeled 9" in text
    assert "dreambuddy_main_nn_shadow_washout_decision_covered 8" in text
    assert "dreambuddy_main_nn_shadow_washout_decision_unavailable 1" in text
    assert "dreambuddy_main_nn_shadow_washout_decision_errors 1" in text
    assert "dreambuddy_main_nn_shadow_washout_decision_absent 0" in text
    assert "dreambuddy_main_nn_shadow_washout_decision_insufficient_ohlcv 1" in text
    assert "dreambuddy_main_nn_shadow_washout_pool_symbols 81" in text
    assert "dreambuddy_main_nn_shadow_washout_pool_labeled 58" in text
    assert "dreambuddy_main_nn_shadow_washout_pool_covered 28" in text
    assert "dreambuddy_main_nn_shadow_washout_pool_unavailable 23" in text
    assert "dreambuddy_main_nn_shadow_stats_error 0" in text


def test_shadow_washout_coverage_absent_when_no_file(tmp_path: Path) -> None:
    # shadow 默认关闭（50_CONTRADICTION_SHADOW=0）：无产物时不得导出 coverage，
    # 否则 <0.5 告警会在影子未开启时误报。
    text = "\n".join(Collector(tmp_path, _CFG, _DOMAINS).main_nn_metrics())

    assert "main_nn_shadow_washout_coverage" not in text
    assert "main_nn_shadow_washout_insufficient_ohlcv" not in text


def test_shadow_stats_error_metric(tmp_path: Path) -> None:
    shadow = tmp_path / "50-NN主矛盾评估器" / "runtime" / "shadow"
    shadow.mkdir(parents=True)
    (shadow / "contradiction_stats.json").write_text(
        json.dumps({"status": "degraded", "error": "RuntimeError: boom"}),
        encoding="utf-8",
    )

    text = "\n".join(Collector(tmp_path, _CFG, _DOMAINS).main_nn_metrics())

    assert "dreambuddy_main_nn_shadow_stats_error 1" in text


def test_shadow_washout_alert_uses_decision_scope_and_guards_empty() -> None:
    rules_path = (
        _CFG.parent.parent / "deploy" / "prometheus" / "rules" / "dreambuddy-monitoring.yml"
    )
    doc = yaml.safe_load(rules_path.read_text(encoding="utf-8"))
    rules = {
        rule["alert"]: rule
        for group in doc.get("groups", [])
        for rule in group.get("rules", [])
        if rule.get("alert")
    }

    low = rules["MainNNShadowWashoutCoverageLow"]
    expr = str(low["expr"])
    assert "shadow_washout_decision_unavailable_ratio > 0" in expr
    assert "shadow_washout_decision_symbols >= 2" in expr
    assert "shadow_washout_decision_coverage < 0.5" not in expr
    assert "shadow_washout_decision_data_coverage < 1" not in expr
    assert "shadow_stats_error > 0" in expr
    assert "shadow_washout_coverage < 0.5" not in expr
    assert low["labels"]["severity"] == "P2"

    signal_low = rules["MainNNShadowWashoutDecisionNonUnknownLow"]
    signal_expr = str(signal_low["expr"])
    assert "shadow_washout_decision_coverage < 0.5" in signal_expr
    assert "shadow_washout_decision_labeled >= 2" in signal_expr
    assert signal_low["labels"]["severity"] == "P3"
    assert signal_low["labels"]["channel"] == "meta"

    gap = rules["MainNNShadowWashoutPoolDataGap"]
    assert "shadow_washout_pool_unavailable > 0" in str(gap["expr"])
    assert gap["labels"]["severity"] == "P3"
    assert gap["labels"]["channel"] == "meta"

    # 全池 R0 覆盖率只保留趋势观察，不再用正常 unknown 比例触发持续 P2。
    assert "MainNNShadowWashoutPoolCoverageLow" not in rules
