"""regime_context 单元测试（SPEC-29 P1-10：复用 48/40，只做平滑与强度乘数）。"""

from __future__ import annotations

import json

from event_driven.regime_context import (
    RegimeTracker,
    build_regime_context,
    load_latest_regime,
    load_quadrant,
    normalize_label,
    strength_multiplier,
)


def test_normalize_label_maps_48_labels():
    assert normalize_label("risk_neutral") == "neutral"
    assert normalize_label("RISK_OFF") == "risk_off"
    assert normalize_label("unknown") == "neutral"


def test_tracker_requires_two_days_and_three_observations():
    tracker = RegimeTracker()
    first = tracker.update("risk_off", as_of="2026-11-27")
    second = tracker.update("risk_off", as_of="2026-11-28")
    assert first["confirmed"] is False
    assert second["confirmed"] is False
    third = tracker.update("risk_off", as_of="2026-11-29")
    assert third["confirmed"] is True
    assert third["label"] == "risk_off"


def test_tracker_flapping_stays_neutral():
    tracker = RegimeTracker()
    for index, label in enumerate(["risk_off", "risk_on", "risk_off", "risk_on"]):
        result = tracker.update(label, as_of=f"2026-11-{20 + index}")
    assert result["confirmed"] is False
    assert result["label"] == "neutral"


def test_unavailable_regime_degrades_without_blocking():
    context = build_regime_context(None)
    assert context["available"] is False
    assert context["degraded"] is True
    assert context["strength_multiplier"] == 1.0


def test_multipliers_follow_policy():
    assert strength_multiplier("risk_on") == 1.0
    assert strength_multiplier("risk_off") == 0.85
    assert strength_multiplier("crisis") == 1.0
    assert strength_multiplier("crisis", crisis_enabled=True) == 0.65
    assert strength_multiplier("risk_off", "stagflation") == 0.765


def test_build_context_traces_sources():
    tracker = RegimeTracker()
    for day in ("2026-11-27", "2026-11-28", "2026-11-29"):
        tracker.update("risk_off", as_of=day)
    context = build_regime_context(
        {"as_of": "2026-11-29", "label": "risk_off", "confidence": 0.8},
        {"quadrant": "stagflation", "confidence": "medium"},
        tracker=tracker,
    )
    assert context["available"] is True
    assert context["label"] == "risk_off"
    assert context["quadrant"] == "stagflation"
    assert context["confirmed"] is True
    assert context["strength_multiplier"] == 0.765
    assert context["source"]["quadrant_40"].startswith("40/")


def test_load_latest_regime_skips_corrupt(tmp_path):
    (tmp_path / "2026-11-28.json").write_text(json.dumps({"label": "risk_on"}), encoding="utf-8")
    (tmp_path / "2026-11-29.json").write_text("{bad", encoding="utf-8")
    payload = load_latest_regime(tmp_path)
    assert payload is not None
    assert payload["label"] == "risk_on"
    assert payload["_source_path"].endswith("2026-11-28.json")


def test_load_quadrant_extracts_merrill_clock(tmp_path):
    path = tmp_path / "rotation.json"
    path.write_text(
        json.dumps({"merrill_clock": {"quadrant": "overheat", "confidence": "high"}}),
        encoding="utf-8",
    )
    assert load_quadrant(path)["quadrant"] == "overheat"
    assert load_quadrant(tmp_path / "missing.json") is None


def test_make_default_provider_uses_48_and_40_loaders(monkeypatch):
    import event_driven.regime_context as rc

    monkeypatch.setattr(
        rc,
        "load_latest_regime",
        lambda *_a, **_k: {"label": "risk_off", "as_of": "2026-11-29", "confidence": 0.8},
    )
    monkeypatch.setattr(
        rc,
        "load_quadrant",
        lambda *_a, **_k: {"quadrant": "stagflation", "confidence": "medium"},
    )
    context = rc.make_default_provider()()
    assert context["available"] is True
    assert context["label"] == "neutral"  # 首次观察未达 3 日确认，沿用 neutral
    assert context["strength_multiplier"] == 0.9  # neutral(1.0) × stagflation(0.9)
    assert context["quadrant"] == "stagflation"


def test_default_quadrant_path_points_to_40_rotation(monkeypatch):
    import event_driven.regime_context as rc

    captured: dict[str, object] = {}

    def _capture(path=None):
        captured["path"] = path
        return None

    monkeypatch.delenv("REGIME_QUADRANT_PATH", raising=False)
    monkeypatch.setattr(rc, "load_latest_regime", lambda *_a, **_k: None)
    monkeypatch.setattr(rc, "load_quadrant", _capture)
    rc.make_default_provider()()
    assert str(captured["path"]).endswith("40-周期神经网络系统/asset_rotation.json")
    assert rc.DEFAULT_QUADRANT_PATH.name == "asset_rotation.json"
