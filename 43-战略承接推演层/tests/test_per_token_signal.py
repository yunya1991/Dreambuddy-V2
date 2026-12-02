# -*- coding: utf-8 -*-
"""P1-4：逐币信号发布（signal_publisher.build_per_token_signal / publish_per_token）。

覆盖：schema 字段、覆盖率折扣、default_ratio 门禁、skipped_reason 传播、
40 包络截断（constraint_clip）、JSONL 逐币落盘与跳过统计。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from strategic_extension import signal_publisher  # noqa: E402

_NOW = datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _isolate_shadow_gate(tmp_path, monkeypatch):
    """逐币发布现在会调用统一 shadow 门禁，测试禁止写真实 runtime。"""
    monkeypatch.setattr(signal_publisher, "_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(signal_publisher, "_GATE_STATE_PATH", str(tmp_path / "state.json"))
    monkeypatch.setattr(signal_publisher, "_GATE_AUDIT_PATH", str(tmp_path / "audit.jsonl"))


class _StubPerTokenComputer:
    """逐币计算桩：直接返回预设 scores/default_ratio。"""

    def __init__(self, scores=None, default_ratio=0.2):
        self._scores = scores or {"dao": 60, "tian": 60, "di": 60, "jiang": 60, "fa": 60}
        self._default_ratio = default_ratio
        self.calls = []

    def compute_for_symbol(self, coin_data, asset_class, system_state=None, symbol=None):
        self.calls.append((symbol, asset_class))
        return {
            "symbol": symbol,
            "asset_class": asset_class,
            "scores": dict(self._scores),
            "default_ratio": self._default_ratio,
            "defaulted_submetrics": [],
            "fa_unavailable": False,
        }


def _data(symbol="ETH", skipped_reason=None, ma200=True, washout=True, kline=True):
    return {
        "symbol": symbol,
        "pair": f"{symbol}/USDT",
        "asset_class": "crypto_usdt",
        "coin_data": {"ma200_distance_percentile": 0.6, "regime": "ranging"},
        "inputs": {
            "ma200": {
                "available": ma200,
                "source": "local_ma200",
                "bars": 200,
                "as_of": "2026-12-02T00:00:00+00:00",
            },
            "washout": {
                "available": washout,
                "source": "40-washout",
                "label": "washout",
                "regime": "ranging",
                "as_of": "2026-12-02T00:00:00+00:00",
            },
            "kline": {
                "available": kline,
                "path": "x.csv",
                "bars": 500,
                "last_ts": 1764547200,
                "stale": False,
            },
        },
        "skipped_reason": skipped_reason,
        "generated_at": _NOW.isoformat(),
    }


def test_signal_schema_fields():
    sig, skipped = signal_publisher.build_per_token_signal(
        _data(), computer=_StubPerTokenComputer(), now=_NOW
    )
    assert skipped is None
    assert sig["source"] == "43-strategic"
    assert sig["role"] == "macro_factor"
    assert sig["family"] == "40-family"
    assert sig["parent"] == "40"
    assert sig["symbol"] == "ETH/USDT"
    assert sig["horizon"] == "days"
    assert sig["shadow"] is True
    assert sig["constraint_ref"].startswith("macro_constraint.v1@")
    payload = sig["payload"]
    assert set(payload["five_scores"]) == {"dao", "tian", "di", "jiang", "fa"}
    assert payload["default_ratio"] == 0.2
    assert payload["constraint_clip"] is None
    assert set(payload["inputs_used"]) >= {"ma200", "washout"}


def test_confidence_discounted_by_default_ratio():
    """confidence_final = raw × (1 - default_ratio)，raw=0.7（total=60）。"""
    sig, _ = signal_publisher.build_per_token_signal(
        _data(), computer=_StubPerTokenComputer(default_ratio=0.2), now=_NOW
    )
    assert sig["direction"] == "long"
    assert sig["confidence"] == 0.56


def test_default_ratio_gate_skips():
    sig, skipped = signal_publisher.build_per_token_signal(
        _data(), computer=_StubPerTokenComputer(default_ratio=0.5), now=_NOW
    )
    assert sig is None
    assert skipped["skipped_reason"] == "default_ratio_exceeded"
    assert skipped["default_ratio"] == 0.5
    assert skipped["symbol"] == "ETH/USDT"


def test_upstream_skipped_reason_propagates():
    sig, skipped = signal_publisher.build_per_token_signal(
        _data(skipped_reason="insufficient_history"), computer=_StubPerTokenComputer(), now=_NOW
    )
    assert sig is None
    assert skipped["skipped_reason"] == "insufficient_history"


def test_no_macro_inputs_skips():
    sig, skipped = signal_publisher.build_per_token_signal(
        _data(ma200=False, washout=False), computer=_StubPerTokenComputer(), now=_NOW
    )
    assert sig is None
    assert skipped["skipped_reason"] == "no_macro_inputs"


def test_direction_bias_not_clipped_in_43():
    """direction_bias 消费点统一在 13 执行 envelope：43 不再裁剪逐币方向幅度。"""
    constraint = {
        "schema": "macro_constraint.v1",
        "generated_at": "2026-12-02T00:00:00+00:00",
        "caps": {"per_symbol_pct": 0.1},
        "direction_bias_range": {"crypto_usdt": [-0.1, 0.1]},
    }
    sig, _ = signal_publisher.build_per_token_signal(
        _data(),
        computer=_StubPerTokenComputer(default_ratio=0.0),
        constraint=constraint,
        now=_NOW,
    )
    # 43 退出消费：confidence 保持原始 0.7（range [-0.1,0.1] 本应截到 0.1）
    assert sig["confidence"] == 0.7
    assert sig["payload"]["constraint_clip"] is None
    # constraint_ref / inputs_used 仍记录（仅引用版本，不消费方向约束）
    assert "macro_constraint" in sig["payload"]["inputs_used"]
    assert sig["constraint_ref"] == "macro_constraint.v1@2026-12-02T00:00:00+00:00"


def test_publish_per_token_writes_jsonl(tmp_path):
    out = tmp_path / "signals.jsonl"
    skipped_out = tmp_path / "skipped.jsonl"
    datas = [
        _data("ETH"),
        _data("BTC"),
        _data("SOL", skipped_reason="insufficient_history"),
        _data("DOGE"),
    ]
    summary = signal_publisher.publish_per_token(
        datas=datas,
        output_path=str(out),
        skipped_output_path=str(skipped_out),
        computer=_StubPerTokenComputer(default_ratio=0.5),
        now=_NOW,
    )
    lines = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines() if x]
    skipped = [json.loads(x) for x in skipped_out.read_text(encoding="utf-8").splitlines() if x]

    assert summary["total"] == 4
    assert summary["published"] == 0
    assert summary["skipped"] == 4
    assert summary["by_reason"]["default_ratio_exceeded"] == 3
    assert summary["by_reason"]["insufficient_history"] == 1
    assert lines == []
    assert {s["skipped_reason"] for s in skipped} == {
        "default_ratio_exceeded",
        "insufficient_history",
    }


def test_publish_per_token_one_line_per_publishable_symbol(tmp_path):
    out = tmp_path / "signals.jsonl"
    skipped_out = tmp_path / "skipped.jsonl"
    datas = [_data("ETH"), _data("BTC"), _data("SOL", skipped_reason="no_asset_class")]
    summary = signal_publisher.publish_per_token(
        datas=datas,
        output_path=str(out),
        skipped_output_path=str(skipped_out),
        computer=_StubPerTokenComputer(default_ratio=0.0),
        now=_NOW,
    )
    lines = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines() if x]
    assert summary["published"] == 2
    assert summary["skipped"] == 1
    assert [s["symbol"] for s in lines] == ["ETH/USDT", "BTC/USDT"]
    assert all(s["shadow"] is True for s in lines)


def test_publish_per_token_follows_unified_gate(tmp_path, monkeypatch):
    monkeypatch.setattr(
        signal_publisher,
        "_shadow_gate_decision",
        lambda *a, **k: (
            False,
            {
                "qualifying_today": True,
                "consecutive_days": 7,
                "p3_rate": 1.0,
                "p3_ok": True,
                "p3_source": "golden-vectors",
            },
        ),
    )
    out = tmp_path / "signals.jsonl"
    signal_publisher.publish_per_token(
        datas=[_data("ETH"), _data("BTC")],
        output_path=str(out),
        skipped_output_path=str(tmp_path / "skipped.jsonl"),
        computer=_StubPerTokenComputer(default_ratio=0.0),
        now=_NOW,
    )
    lines = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines() if x]
    assert lines and all(s["shadow"] is False for s in lines)
    assert all(s["payload"]["shadow_gate"]["p3_ok"] is True for s in lines)


def test_publish_gate_fields(tmp_path):
    summary = signal_publisher.publish_per_token(
        datas=[_data("ETH"), _data("BTC"), _data("SOL")],
        output_path=str(tmp_path / "s.jsonl"),
        skipped_output_path=str(tmp_path / "k.jsonl"),
        computer=_StubPerTokenComputer(default_ratio=0.0),
        now=_NOW,
    )
    assert summary["publish_rate"] == 1.0
    assert summary["gate"]["publish_rate_ok"] is True
    assert summary["gate"]["default_ratio_ok"] is True
    assert summary["gate"]["max_default_ratio"] == 0.40


def _load_audit_module():
    script = Path(__file__).resolve().parents[1] / "scripts" / "audit_coverage.py"
    spec = importlib.util.spec_from_file_location("audit_coverage", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_audit_coverage_gate(tmp_path):
    audit_mod = _load_audit_module()
    signals_path = tmp_path / "signals.jsonl"
    skipped_path = tmp_path / "skipped.jsonl"
    published = [
        {"symbol": "ETH/USDT", "payload": {"default_ratio": 0.1}},
        {"symbol": "BTC/USDT", "payload": {"default_ratio": 0.2}},
        {"symbol": "SOL/USDT", "payload": {"default_ratio": 0.0}},
        {"symbol": "DOGE/USDT", "payload": {"default_ratio": 0.3}},
    ]
    skipped = [{"symbol": "XRP/USDT", "skipped_reason": "insufficient_history"}]
    signals_path.write_text("\n".join(json.dumps(r) for r in published) + "\n", encoding="utf-8")
    skipped_path.write_text("\n".join(json.dumps(r) for r in skipped) + "\n", encoding="utf-8")

    report = audit_mod.audit(str(signals_path), str(skipped_path))
    assert report["available"] is True
    assert report["published"] == 4
    assert report["skipped"] == 1
    assert report["publish_rate"] == 0.8
    assert report["by_reason"] == {"insufficient_history": 1}
    assert report["default_ratio"]["max"] == 0.3
    assert report["gate"]["ok"] is True

    bad = audit_mod.audit(str(signals_path), str(skipped_path), min_rate=0.9)
    assert bad["gate"]["ok"] is False


def test_audit_coverage_unavailable(tmp_path):
    audit_mod = _load_audit_module()
    report = audit_mod.audit(str(tmp_path / "none.jsonl"), str(tmp_path / "none2.jsonl"))
    assert report["available"] is False
