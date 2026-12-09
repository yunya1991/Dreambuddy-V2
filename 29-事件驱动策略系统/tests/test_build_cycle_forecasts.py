"""M2 推演构建脚本：当前事件×资产桶、三组并列结果、敏感性与幂等。"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from event_driven import event_case_store as store
from event_driven.cycle_regime import QUADRANTS

UTC = timezone.utc
AS_OF = datetime(2020, 1, 1, tzinfo=timezone.utc)


def _load_script():
    path = Path(__file__).resolve().parents[1] / "scripts" / "build_cycle_forecasts.py"
    spec = importlib.util.spec_from_file_location("build_cycle_forecasts", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_precious_metal_mapping_and_stale_guard():
    builder = _load_script()._case_builder()

    assert builder.BUCKET_SOURCES["precious_metal"] == ("XAU", "close_usd")
    assert "precious_metal" not in builder.SKIPPED_BUCKETS
    assert builder.STRICT_FRESHNESS_BUCKETS == {"precious_metal"}
    assert "crypto_l3l4" not in builder.STRICT_FRESHNESS_BUCKETS

    ref = datetime(2026, 12, 9, tzinfo=UTC)
    assert builder.price_stale_days("2026-12-08T00:00:00+00:00", ref) == 1
    assert (
        builder.price_stale_days("2026-11-12T00:00:00+00:00", ref)
        > builder.MAX_PRICE_STALENESS_DAYS
    )
    assert builder.price_stale_days(None, ref) is None


def _db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE mm_metrics (sub_category TEXT, metric_name TEXT, timestamp INTEGER, metric_value REAL)"
    )
    conn.execute(
        "CREATE TABLE mm_events (event_id TEXT, event_time INTEGER, event_type TEXT, subtype TEXT, title TEXT, source TEXT, expected REAL, actual REAL)"
    )
    for i in range(300):
        ts = int((AS_OF - timedelta(days=301 - i)).timestamp())
        conn.execute(
            ("INSERT INTO mm_metrics VALUES ('NASDAQCOM', 'value', ?, ?)"), (ts, 100.0 + i * 0.1)
        )
    release = int(datetime(2020, 1, 3, 13, 30, tzinfo=UTC).timestamp())
    conn.execute(
        "INSERT INTO mm_events VALUES (?, ?, 'cpi', '', 'CPI', 'test', NULL, NULL)",
        ("next-cpi", release),
    )
    conn.commit()
    conn.close()


def _cases() -> list[dict]:
    rows = []
    for bucket in ("us_index", "us_etf", "us_stock"):
        for i in range(20):
            release = datetime(2018, 1, 1, tzinfo=UTC) + timedelta(days=i * 10)
            case = store.new_case(
                event_type="cpi",
                release_at=release.isoformat(),
                bucket=bucket,
                phase="post",
                features={
                    "ma200_dev_pct": 0.05 + i * 0.002,
                    "vol_20d_pct_rank": 0.4,
                    "corr_cluster": None,
                },
                regime={
                    "growth": "up",
                    "inflation": "down",
                    "quadrant": "recovery",
                    "prob": {"recovery": 1.0},
                },
                outcome={
                    "car_1d": 0.001 * (i - 10),
                    "car_5d": 0.002 * (i - 10),
                    "car_20d": 0.003 * (i - 10),
                    "car_60d": 0.004 * (i - 10),
                    "label": "up" if i > 12 else ("down" if i < 8 else "neutral"),
                },
                as_of=AS_OF.isoformat(),
                features_as_of=(release - timedelta(days=1)).date().isoformat(),
            )
            rows.append(case)
    return rows


def _regime() -> dict:
    return {
        "trade_date": "2020-01-01",
        "growth": "up",
        "inflation": "down",
        "quadrant": "recovery",
        "prob": {q: float(q == "recovery") for q in QUADRANTS},
    }


def _matrix() -> dict:
    counts = {q: dict.fromkeys(QUADRANTS, 0) for q in QUADRANTS}
    counts["recovery"]["recovery"] = 20
    prob = {q: dict.fromkeys(QUADRANTS, 0.0) for q in QUADRANTS}
    prob["recovery"]["recovery"] = 1.0
    return {
        "order": list(QUADRANTS),
        "counts": counts,
        "row_n": {"recovery": 20},
        "prob": prob,
        "low_n": {q: [] for q in QUADRANTS},
    }


def test_build_cycle_forecasts_end_to_end_and_idempotent(tmp_path):
    db = tmp_path / "dal.db"
    _db(db)
    cases_path = tmp_path / "event_cases.jsonl"
    regime_path = tmp_path / "cycle_regime.jsonl"
    summary_path = tmp_path / "cycle_regime_summary.json"
    out_path = tmp_path / "cycle_forecasts.json"
    store.write_cases(cases_path, _cases())
    store.write_cases(regime_path, [_regime()])  # JSONL 写出器与结构无关
    summary_path.write_text(json.dumps({"transitions": {"p40_p60": _matrix()}}), encoding="utf-8")
    script = _load_script()
    kwargs = {
        "db_path": db,
        "cases_path": cases_path,
        "regime_path": regime_path,
        "summary_path": summary_path,
        "out_path": out_path,
        "as_of": AS_OF,
    }
    first = script.build(**kwargs)
    digest = hashlib.sha256(out_path.read_bytes()).hexdigest()
    second = script.build(**kwargs)
    payload = json.loads(out_path.read_text(encoding="utf-8"))
    assert first["targets"] == 3  # us_index + 两个 us_index 代理桶
    assert first["future_violations"] == []
    assert len(payload["forecasts"]) == 3
    for forecast in payload["forecasts"]:
        assert set(forecast) == {"target", "current", "analog", "cycle", "sensitivity"}
        assert forecast["target"]["phase"] == "pre"
        assert forecast["analog"]["n"] == 12
        assert forecast["analog"]["baseline"] == "analog"
        assert set(forecast["sensitivity"]) == {
            "baseline",
            "no_pm",
            "equal_weights",
            "no_time_decay",
        }
        assert forecast["cycle"]["method"] == "cycle_prior"
    assert digest == hashlib.sha256(out_path.read_bytes()).hexdigest()
    assert second["forecasts"] == 3
