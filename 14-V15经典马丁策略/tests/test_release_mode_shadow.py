import json

import release_mode_shadow as shadow


def _allocation_file(path):
    payload = {
        "schema": "v15_release_mode_allocation/v1",
        "weeks": [
            {
                "week_key": "2027W01",
                "as_of_ms": 1000,
                "valid_from_ms": 1000,
                "allocations": {
                    "BTC": {
                        "mode": "time_only",
                        "reason": "confirmed_edge_switch",
                        "selected_by": "walk_forward_realized_risk_adjusted_v1",
                        "score_edge": 0.31,
                        "eligible_modes": ["depth_only", "time_only", "joint"],
                        "pending_mode": None,
                        "confirmation_count": 2,
                        "closed_trades": 8,
                        "window_start_ms": 0,
                        "window_end_ms": 1000,
                        "scores": {"time_only": {"score": 0.8}},
                        "config_digest": {"lookback_days": 180},
                    }
                },
            }
        ],
        "latest": {"BTC": {"mode": "time_only"}},
    }
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_shadow_resolver_returns_compact_pit_selection(tmp_path):
    path = tmp_path / "allocation.json"
    _allocation_file(path)

    resolver = shadow.ReleaseModeShadowResolver(path)
    record = resolver.resolve("btc", decision_ms=1000 + 4 * 3600 * 1000)

    assert record["mode"] == "time_only"
    assert record["source"] == "weekly_allocation_shadow"
    assert record["week_key"] == "2027W01"
    assert record["reason"] == "confirmed_edge_switch"
    assert record["closed_trades"] == 8
    assert record["scores"] == {"time_only": {"score": 0.8}}
    assert "config_digest" not in record
    assert str(path) in record["allocation_file"]


def test_shadow_resolver_returns_none_before_effective_week(tmp_path):
    path = tmp_path / "allocation.json"
    _allocation_file(path)
    resolver = shadow.ReleaseModeShadowResolver(path)

    assert resolver.resolve("BTC", decision_ms=999) is None
    assert resolver.resolve("MISSING", decision_ms=2000) is None


def test_trader_shadow_hook_reads_allocation_without_changing_decision(tmp_path, monkeypatch):
    import v15_trader as trader

    path = tmp_path / "allocation.json"
    _allocation_file(path)
    trader._RELEASE_MODE_SHADOW_RESOLVERS.clear()
    monkeypatch.setattr(trader, "get_config_bool", lambda key, default=True: True)
    monkeypatch.setattr(
        trader,
        "get_config",
        lambda key, default="": str(path) if key == "V15_RELEASE_MODE_ALLOCATION_FILE" else default,
    )

    record = trader._resolve_release_mode_shadow("BTC")
    assert record["mode"] == "time_only"
    assert record["source"] == "weekly_allocation_shadow"

    monkeypatch.setattr(trader, "get_config_bool", lambda key, default=True: False)
    assert trader._resolve_release_mode_shadow("BTC") is None


def test_shadow_resolver_fails_open_on_missing_or_bad_json(tmp_path):
    missing = shadow.ReleaseModeShadowResolver(tmp_path / "missing.json")
    assert missing.resolve("BTC", decision_ms=2000) is None

    bad = tmp_path / "bad.json"
    bad.write_text("{not-json", encoding="utf-8")
    resolver = shadow.ReleaseModeShadowResolver(bad)
    assert resolver.resolve("BTC", decision_ms=2000) is None
