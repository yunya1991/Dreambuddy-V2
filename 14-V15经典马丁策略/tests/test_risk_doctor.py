"""只读 risk-doctor 全币快照与落盘保留策略测试。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
for _p in (_ROOT, _ROOT / "lib"):
    sp = str(_p)
    if sp not in sys.path:
        sys.path.insert(0, sp)  # noqa: guard-sys-path

import risk_doctor as rd  # noqa: E402

DAY = 86_400_000


def _candles(n: int = 200, end_ts: int = 1_700_000_000_000) -> list[dict]:
    rows = []
    for i in range(n):
        if i < 120:
            price = 120.0 - 45.0 * (i / 119.0)
        else:
            price = 75.0 + 30.0 * ((i - 120) / 79.0)
        ts = end_ts - (n - 1 - i) * DAY
        rows.append(
            {
                "ts": ts,
                "o": price + 0.2,
                "h": price + 1.5,
                "l": price - 1.2,
                "c": price,
                "v": 1000.0,
            }
        )
    return rows


def _bundle() -> dict:
    daily = _candles()
    return {
        "daily_candles": daily,
        "weekly_candles": [],
        "index_daily_candles": daily,
        "index_weekly_candles": [],
    }


def test_evaluate_coin_snapshot_contains_policy_cycle_and_release():
    as_of = 1_700_000_000_000 + DAY * 2
    snap = rd.evaluate_coin_risk_snapshot(
        "BTC",
        candle_bundle=_bundle(),
        as_of_ms=as_of,
        cycle_loaded={
            "payload": None,
            "payload_present": False,
            "reason_codes": ["CYCLE_FILE_MISSING"],
            "path": "/tmp/cycle.json",
        },
        allocation_selection={"mode": "joint"},
        optimized_risk_params={},
        mode="enforce",
    )

    assert snap["coin"] == "BTC"
    assert snap["asset_class"] == "crypto"
    assert snap["risk_params"]["schema_version"] == "martin_risk_params.v1"
    assert snap["policy_decision"]["schema"] == "martin_risk_policy_decision.v1"
    assert snap["cycle_assessment"]["status"] == "unavailable"
    assert "CYCLE_FILE_MISSING" in snap["cycle_assessment"]["reason_codes"]
    assert snap["release_layer"]["execution_mode"] == "enforce"
    assert snap["release_layer"]["execution"]["mode"] == "joint"
    assert snap["applied_risk_params"] == {}
    assert snap["data_sources"]["range_source"] in {"okx_index", "swap"}


def test_run_risk_doctor_writes_latest_and_isolates_coin_errors(tmp_path):
    def candle_provider(coin):
        if coin == "BAD":
            raise RuntimeError("market down")
        return _bundle()

    result = rd.run_risk_doctor(
        coins=["BTC", "BAD"],
        output_dir=tmp_path,
        candle_provider=candle_provider,
        cycle_file=tmp_path / "missing-cycle.json",
        allocation_file=tmp_path / "missing-allocation.json",
        include_macro=False,
        as_of_ms=1_700_000_000_000 + DAY * 2,
    )

    latest = tmp_path / "latest.json"
    assert latest.exists()
    payload = json.loads(latest.read_text(encoding="utf-8"))
    assert payload["schema"] == "v15_risk_doctor_snapshot.v1"
    assert set(payload["coins"]) == {"BTC", "BAD"}
    assert payload["coins"]["BAD"]["error"]
    assert payload["summary"]["evaluated"] >= 1
    assert payload["summary"]["errors"] == 1
    assert result["output_path"] == str(latest)
    timestamped = list(tmp_path.glob("risk_doctor_*.json"))
    assert len(timestamped) == 1


def test_get_risk_context_rejects_coin_outside_scope(tmp_path):
    try:
        rd.get_risk_context(
            "DOGE",
            allowed_coins=["BTC"],
            candle_provider=lambda _coin: _bundle(),
            state_file=tmp_path / "state.json",
            cycle_file=tmp_path / "cycle.json",
        )
    except ValueError as exc:
        assert "COIN_NOT_IN_SCOPE" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_get_risk_context_caches_until_ttl(tmp_path):
    calls = []

    def provider(coin):
        calls.append(coin)
        return _bundle()

    cache = {}
    kwargs = {
        "allowed_coins": ["BTC"],
        "candle_provider": provider,
        "state_file": tmp_path / "state.json",
        "cycle_file": tmp_path / "cycle.json",
        "cache": cache,
    }
    first = rd.get_risk_context("BTC", now_ms=1_700_000_000_000, **kwargs)
    second = rd.get_risk_context("BTC", now_ms=1_700_000_030_000, ttl_sec=60, **kwargs)
    third = rd.get_risk_context("BTC", now_ms=1_700_000_090_000, ttl_sec=60, **kwargs)

    assert first is second
    assert len(calls) == 2
    assert third["coin"] == "BTC"
    assert first["policy_decision"]["schema"]


def test_run_risk_doctor_prunes_old_timestamped_files(tmp_path):
    for i in range(30):
        old = tmp_path / f"risk_doctor_2027010{i:02d}T000000Z.json"
        old.write_text("{}", encoding="utf-8")

    rd.run_risk_doctor(
        coins=["BTC"],
        output_dir=tmp_path,
        candle_provider=lambda _coin: _bundle(),
        include_macro=False,
        as_of_ms=1_700_000_000_000 + DAY * 2,
        retention=3,
    )

    timestamped = sorted(tmp_path.glob("risk_doctor_2*.json"))
    assert len(timestamped) == 3
