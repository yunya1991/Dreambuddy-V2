import json

import release_execution_policy as rep

DAY = 24 * 3600 * 1000


def _rows(n=150):
    rows = []
    for i in range(n):
        if i < n - 20:
            price = 100.0
        else:
            price = 100.0 + (i - (n - 20)) * (100.0 / 19.0)
        rows.append({"t": i * DAY, "o": price, "h": price, "l": price, "c": price})
    return rows


def test_read_active_risk_params_filters_non_risk_keys(tmp_path):
    path = tmp_path / "active_params.json"
    path.write_text(
        json.dumps(
            {
                "params": {
                    "trailing_atr_mult": 1.4,
                    "risk_gain20_threshold": 0.9,
                    "risk_heat_size_mult": 0.65,
                    "risk_heat_max_addons": "2",
                }
            }
        ),
        encoding="utf-8",
    )
    params = rep.read_active_risk_params(path)
    assert params == {
        "risk_gain20_threshold": 0.9,
        "risk_heat_size_mult": 0.65,
        "risk_heat_max_addons": "2",
    }


def test_closed_daily_rows_exclude_unclosed_candle():
    rows = _rows(3)
    decision_ms = 2 * DAY + 12 * 3600 * 1000
    closed = rep.closed_daily_rows(rows, decision_ms)
    assert len(closed) == 2
    assert rep.closed_daily_rows(rows, 3 * DAY) == rows


def test_evaluate_live_release_applies_selected_mode_and_params():
    rows = _rows()
    decision_ms = len(rows) * DAY
    result = rep.evaluate_live_release(
        coin="BTC",
        direction="LONG",
        daily_candles=rows,
        selected_mode="depth_only",
        decision_ms=decision_ms,
        asset_class="crypto",
    )
    execution = result["execution"]
    assert execution["mode"] == "depth_only"
    assert execution["active"] is True
    assert execution["size_mult"] < 1.0
    assert 1.0 <= execution["spacing_mult"] <= 3.0
    assert "COIN_SHORT_HEAT" in execution["reason_codes"]

    relaxed = rep.evaluate_live_release(
        coin="BTC",
        direction="LONG",
        daily_candles=rows,
        selected_mode="depth_only",
        risk_params={
            "risk_gain20_threshold": 5.0,
            "risk_gain50_threshold": 5.0,
            "risk_gain120_threshold": 5.0,
        },
        decision_ms=decision_ms,
    )
    assert relaxed["execution"]["active"] is False
    assert relaxed["execution"]["size_mult"] == 1.0


def test_evaluate_live_release_fails_open_on_empty_rows():
    result = rep.evaluate_live_release(
        coin="BTC",
        direction="LONG",
        daily_candles=[],
        selected_mode="joint",
        decision_ms=DAY,
    )
    assert result["execution"]["active"] is False
    assert result["execution"]["size_mult"] == 1.0
    assert result["execution"]["reason"] == "no_closed_daily_candle"


def test_effective_max_addons_takes_minimum_and_clamps():
    assert rep.effective_max_addons(4, 2, None, global_max=4) == 2
    assert rep.effective_max_addons(99, global_max=4) == 4
    assert rep.effective_max_addons(None, None, global_max=4) == 4
