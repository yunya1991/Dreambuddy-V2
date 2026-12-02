"""test_event_signal.py — 29→42→50 标准化事件信号契约（P3）。"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from event_driven.event_signal import (
    SCHEMA_VERSION,
    build_event_signal,
    build_event_signals,
    half_life_hours,
    write_event_signal_state,
)

_NOW = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)


def _row(**overrides) -> dict:
    base = {
        "event_id": "evt-1",
        "event_type": "monetary_policy",
        "sub_type": "easing",
        "title": "美联储降息25个基点",
        "asset_class": "crypto_l1l2",
        "ts": "2026-12-02T11:00:00+00:00",
        "event_polarity": {
            "score": 0.8,
            "label": "bullish",
            "confidence": 0.7,
            "source": "news_archive",
        },
        "type_polarity_consistency": "aligned",
        "market_direction": 1,
    }
    base.update(overrides)
    return base


class TestBuildEventSignal:
    def test_aligned_signal_has_standard_fields(self):
        signal = build_event_signal(_row(), now=_NOW)
        assert signal is not None
        assert signal["source"] == "29-event"
        assert signal["direction"] == "long"
        assert signal["symbol"] == "crypto_l1l2"
        payload = signal["payload"]
        assert payload["schema_version"] == SCHEMA_VERSION
        assert payload["event_type"] == "monetary_policy"
        assert payload["bucket"] == "crypto_l1l2"
        assert payload["type_direction"] == 2
        assert payload["direction_bias"] > 0
        assert payload["type_polarity_consistency"] == "aligned"
        assert payload["polarity_market_consistency"] == "aligned"
        assert payload["half_life_h"] == 24.0
        assert payload["valid_until"] == "2026-12-03T11:00:00+00:00"

    def test_empty_or_unclassified_is_not_published(self):
        for event_type in ("", "none", "unclassified"):
            assert build_event_signal(_row(event_type=event_type), now=_NOW) is None

    def test_opposed_shrinks_without_flipping(self):
        aligned = build_event_signal(_row(), now=_NOW)
        opposed = build_event_signal(
            _row(
                event_polarity={
                    "score": 0.1,
                    "label": "bearish",
                    "confidence": 0.9,
                },
                type_polarity_consistency="opposed",
            ),
            now=_NOW,
        )
        assert aligned is not None and opposed is not None
        assert opposed["payload"]["direction_bias"] > 0
        assert opposed["payload"]["direction_bias"] < aligned["payload"]["direction_bias"]
        assert opposed["direction"] == "long"

    def test_missing_polarity_degrades_to_type_only(self):
        signal = build_event_signal(
            _row(event_polarity=None, type_polarity_consistency=None), now=_NOW
        )
        assert signal is not None
        assert signal["payload"]["type_polarity_consistency"] == "unknown"
        assert signal["payload"]["polarity_label"] == "unknown"
        assert signal["direction"] == "long"
        assert signal["confidence"] > 0.0

    def test_missing_bucket_uses_macro_symbol(self):
        signal = build_event_signal(
            _row(asset_class=None, bucket=None, type_polarity_consistency=None), now=_NOW
        )
        assert signal is not None
        assert signal["symbol"] == "MACRO"
        assert signal["payload"]["type_direction"] == 0
        assert signal["payload"]["bucket"] is None

    def test_half_life_by_event_family(self):
        assert half_life_hours("geopolitical_conflict") == 72.0
        assert half_life_hours("earnings") == 120.0
        assert half_life_hours("regulation_enforcement") == 336.0
        assert half_life_hours("unknown_type") == 24.0


class TestBatchAndState:
    def test_dedupe_keeps_stronger_bias(self):
        weak = _row(event_id="evt-weak", event_polarity={"score": 0.55, "confidence": 0.5})
        strong = _row(event_id="evt-strong", event_polarity={"score": 0.95, "confidence": 0.9})
        signals = build_event_signals([weak, strong], now=_NOW)
        assert len(signals) == 1
        assert signals[0]["payload"]["event_ids"] == ["evt-strong"]

    def test_write_state_is_atomic_json(self, tmp_path):
        signal = build_event_signal(_row(), now=_NOW)
        target = write_event_signal_state(
            [signal], tmp_path / "event_signal_state.json", as_of=_NOW
        )
        state = json.loads(target.read_text(encoding="utf-8"))
        assert state["schema_version"] == SCHEMA_VERSION
        assert state["updated_at"] == _NOW.isoformat()
        assert state["mode"] == "shadow"
        assert len(state["signals"]) == 1

    def test_technical_weight_passthrough(self):
        signal = build_event_signal(_row(technical_weight=0.7), now=_NOW)
        assert signal["payload"]["technical_weight"] == 0.7
        assert build_event_signal(_row(), now=_NOW)["payload"]["technical_weight"] is None

    def test_technical_weight_from_nested_confirm(self):
        row = _row(technical_confirm={"quality_weight": 0.35})
        signal = build_event_signal(row, now=_NOW)
        assert signal["payload"]["technical_weight"] == 0.35

    def test_position_multiplier_is_suggested_by_29(self):
        cases = ((0.7, 1.0), (0.5, 0.25), (0.3, 0.0), (0.1, 0.0))
        for weight, expected in cases:
            signal = build_event_signal(_row(technical_weight=weight), now=_NOW)
            assert signal["payload"]["suggested_position_multiplier"] == expected
        assert (
            build_event_signal(_row(), now=_NOW)["payload"]["suggested_position_multiplier"] is None
        )
