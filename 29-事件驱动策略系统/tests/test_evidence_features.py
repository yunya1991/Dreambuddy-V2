"""evidence_features 单元测试（SPEC-29 §5.7 P2-2：54 证据包 → M1 数值特征）。

覆盖：
* 特征名稳定、键完整、全为数值；
* degraded / 样本不足 → 0；partial 但样本充足仍采用主值；
* 无未来数据（loader 严格按 as_of 截断）；
* runner 异常 FAIL-OPEN（全 0，不抛）；
* provider 按桶输出，缺价桶给 0；
* 确定性（同输入同输出）。
"""

from __future__ import annotations

import math
import random
from datetime import datetime, timedelta, timezone

import pytest
from event_driven.event_evidence_pack import BUCKET_REPRESENTATIVE, build_evidence_pack
from event_driven.evidence_features import (
    EVIDENCE_FEATURE_NAMES,
    EvidenceFeatureBuilder,
    extract_features,
)
from event_driven.shadow_replay import BUCKET_LEADER

AS_OF = datetime(2026, 11, 29, 0, 0, 0, tzinfo=timezone.utc)
NOW = datetime(2026, 11, 30, 9, 0, 0, tzinfo=timezone.utc)


def _walk(n: int, start: float = 100.0, drift: float = 0.0005, vol: float = 0.01) -> list[float]:
    rng = random.Random(0)
    out = [start]
    for _ in range(n - 1):
        out.append(out[-1] * math.exp(drift + vol * rng.gauss(0, 1)))
    return out


def _dates(n: int, end: datetime = AS_OF) -> list[str]:
    return [(end - timedelta(days=n - 1 - i)).strftime("%Y-%m-%d") for i in range(n)]


def _series_bucket(n: int = 400) -> dict[str, list[tuple[datetime, float]]]:
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    prices = _walk(n)
    return {
        "crypto_l1l2": [(start + timedelta(days=i), float(px)) for i, px in enumerate(prices)],
        "precious_metal": [(start + timedelta(days=i), float(px)) for i, px in enumerate(prices)],
    }


def _envelope(cap: str, value: float, *, sample_n: int = 300, status: str = "good") -> dict:
    if cap == "D-E02":
        block = {
            "conditional_distribution": {
                "result": {"current_percentile": value, "by_horizon": [{"mean": 0.001}]}
            }
        }
    else:
        key = {
            "D-A05": "zscore",
            "D-A04": "percentile",
            "D-A07": "current_drawdown",
            "D-J05": "power_ratio",
            "D-E04": "car",
            "D-G09": "scale",
        }[cap]
        block = {key: value}
    return {
        "ok": status != "empty",
        "capability": cap,
        "intent": "x",
        "answer": "ok" if status == "good" else "降级",
        "data": {"capabilities": {cap: block}, "as_of": None},
        "quality": {
            "status": status,
            "sample_n": sample_n,
            "is_stale": False,
            "degraded_reason": None if status == "good" else "insufficient_samples",
        },
    }


def _fixed_runner(values: dict[str, float], *, sample_n: int = 300, status: str = "good"):
    def run(cap: str, kw):
        return _envelope(cap, values.get(cap, 0.0), sample_n=sample_n, status=status)

    return run


def _last_value_runner(cap: str, kw):
    """用入参序列最后一点作为标量，便于检测未来数据泄漏。"""
    series = kw.get("values") or kw.get("prices") or kw.get("series")
    if not series:
        return _envelope(cap, 0.0, sample_n=0, status="empty")
    return _envelope(cap, float(series[-1]), sample_n=len(series), status="good")


def _synthetic_loader(series_by_bucket):
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    by_bucket = {
        name: (
            [(start + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(len(rows))],
            [float(px) for _t, px in rows],
        )
        for name, rows in series_by_bucket.items()
    }
    alias: dict[str, tuple[list[str], list[float]]] = {}
    for bucket, payload in by_bucket.items():
        alias[bucket.upper()] = payload
        for symbol in (BUCKET_REPRESENTATIVE.get(bucket), BUCKET_LEADER.get(bucket)):
            if symbol:
                alias[str(symbol).upper()] = payload

    def loader(symbol, as_of):
        return alias.get(str(symbol).upper())

    return loader


# ── 特征名 / 键完整 ───────────────────────────────────────────────


def test_feature_names_are_stable():
    assert EVIDENCE_FEATURE_NAMES == (
        "ev_zscore",
        "ev_percentile",
        "ev_drawdown",
        "ev_cycle_power",
        "ev_car",
        "ev_cond_pct",
        "ev_vol_scale",
        "ev_usable_n",
        # 2026-12-01：跨资产组接入，追加在末尾（禁止插入）
        "ev_x_corr",
        "ev_x_best_corr",
        "ev_x_breadth",
        "ev_x_ret60",
        "ev_x_matrix_corr",
        "ev_x_dir_score",
        "ev_x_core_mom20",
    )


def test_extract_features_maps_pack_values():
    series = _series_bucket()
    values = {
        "D-A05": 1.5,
        "D-A04": 62.0,
        "D-A07": 0.12,
        "D-J05": 0.3,
        "D-E04": 0.021,
        "D-E02": 45.0,
        "D-G09": 0.8,
    }
    pack = build_evidence_pack(
        "evt-1",
        "monetary_policy",
        None,
        {"crypto_l1l2": 2},
        as_of=AS_OF,
        now=NOW,
        series_loader=_synthetic_loader(series),
        capability_runner=_fixed_runner(values),
        events=["2025-10-01", "2025-10-15"],
    )
    features = extract_features(pack, asset_class="crypto_l1l2")
    assert set(features) == set(EVIDENCE_FEATURE_NAMES)
    assert all(isinstance(features[name], float) for name in EVIDENCE_FEATURE_NAMES)
    assert features["ev_zscore"] == 1.5
    assert features["ev_percentile"] == 62.0
    assert features["ev_drawdown"] == 0.12
    assert features["ev_cycle_power"] == 0.3
    assert features["ev_car"] == 0.021
    assert features["ev_cond_pct"] == 45.0
    assert features["ev_vol_scale"] == 0.8
    assert features["ev_usable_n"] == 7.0


def test_extract_features_marks_missing_as_zero():
    series = _series_bucket()
    pack = build_evidence_pack(
        "evt-1",
        "monetary_policy",
        None,
        {"crypto_l1l2": 2},
        as_of=AS_OF,
        now=NOW,
        series_loader=_synthetic_loader(series),
        capability_runner=_fixed_runner({}, sample_n=5, status="partial"),
    )
    features = extract_features(pack, asset_class="crypto_l1l2")
    for name in EVIDENCE_FEATURE_NAMES[:-1]:
        assert features[name] == 0.0
    assert features["ev_usable_n"] == 0.0


def test_partial_but_enough_samples_is_used():
    """54 常把整体状态标 partial；只要样本达标且主值存在，特征仍可用。"""
    series = _series_bucket()
    pack = build_evidence_pack(
        "evt-1",
        "monetary_policy",
        None,
        {"crypto_l1l2": 2},
        as_of=AS_OF,
        now=NOW,
        series_loader=_synthetic_loader(series),
        capability_runner=_fixed_runner({"D-A05": 0.7}, sample_n=380, status="partial"),
        events=["2025-10-01"],
    )
    features = extract_features(pack, asset_class="crypto_l1l2")
    assert features["ev_zscore"] == 0.7
    assert features["ev_usable_n"] == 7.0


def test_extract_features_unknown_class_returns_zeros():
    series = _series_bucket()
    pack = build_evidence_pack(
        "evt-1",
        "monetary_policy",
        None,
        {"crypto_l1l2": 2},
        as_of=AS_OF,
        now=NOW,
        series_loader=_synthetic_loader(series),
        capability_runner=_fixed_runner({"D-A05": 1.0}),
    )
    features = extract_features(pack, asset_class="energy")
    assert all(features[name] == 0.0 for name in EVIDENCE_FEATURE_NAMES)


# ── 无未来数据 ────────────────────────────────────────────────────


def test_builder_loader_truncates_future_bars():
    series = _series_bucket()
    rows = series["crypto_l1l2"]
    t0 = rows[-1][0] + timedelta(hours=1)
    polluted = rows + [(rows[-1][0] + timedelta(days=2), 1e9)]

    clean_builder = EvidenceFeatureBuilder({"crypto_l1l2": rows}, runner=_last_value_runner)
    polluted_builder = EvidenceFeatureBuilder({"crypto_l1l2": polluted}, runner=_last_value_runner)
    clean = clean_builder.features(
        "crypto_l1l2", t0, event_type="monetary_policy", prior_event_dates=["2025-12-01"]
    )
    dirty = polluted_builder.features(
        "crypto_l1l2", t0, event_type="monetary_policy", prior_event_dates=["2025-12-01"]
    )
    assert clean == dirty
    assert clean["ev_zscore"] == pytest.approx(rows[-1][1])


# ── FAIL-OPEN ─────────────────────────────────────────────────────


def test_builder_fail_open_when_runner_raises():
    series = _series_bucket()
    t0 = series["crypto_l1l2"][-1][0] + timedelta(hours=1)

    def boom(cap, kw):
        raise RuntimeError("54 boom")

    builder = EvidenceFeatureBuilder({"crypto_l1l2": series["crypto_l1l2"]}, runner=boom)
    features = builder.features("crypto_l1l2", t0, event_type="monetary_policy")
    assert all(features[name] == 0.0 for name in EVIDENCE_FEATURE_NAMES)


# ── provider：按桶输出 / 缺价桶给 0 / 确定性 ──────────────────────


def test_provider_returns_each_target_bucket():
    series = _series_bucket()
    t0 = series["crypto_l1l2"][-1][0] + timedelta(hours=1)
    builder = EvidenceFeatureBuilder(series, runner=_fixed_runner({"D-A05": 0.9}))
    out = builder.provider(
        event_type="monetary_policy",
        sub_type=None,
        t0=t0,
        targets={"crypto_l1l2": 2, "energy": -2},
        prior_event_dates=["2025-12-01"],
    )
    assert set(out) == {"crypto_l1l2", "energy"}
    assert out["crypto_l1l2"]["ev_zscore"] == 0.9
    assert all(out["energy"][name] == 0.0 for name in EVIDENCE_FEATURE_NAMES)


def test_features_are_deterministic():
    series = _series_bucket()
    t0 = series["crypto_l1l2"][-1][0] + timedelta(hours=1)
    builder = EvidenceFeatureBuilder(series, runner=_last_value_runner)
    first = builder.features(
        "crypto_l1l2", t0, event_type="monetary_policy", prior_event_dates=["2025-12-01"]
    )
    second = builder.features(
        "crypto_l1l2", t0, event_type="monetary_policy", prior_event_dates=["2025-12-01"]
    )
    assert first == second


def test_builder_downsamples_intraday_to_daily():
    """小时级序列先按日取最后收盘，再交给 54 日线能力（控成本且口径一致）。"""

    def length_runner(cap, kw):
        series = kw.get("values") or kw.get("prices") or kw.get("series") or []
        return _envelope(cap, float(len(series)), sample_n=len(series))

    daily = _series_bucket()["crypto_l1l2"]
    window = daily[-300:]
    hourly: list[tuple[datetime, float]] = []
    for moment, close in window:
        hourly.append((moment + timedelta(hours=6), close * 0.9))
        hourly.append((moment + timedelta(hours=12), close))
    t0 = window[-1][0] + timedelta(hours=13)
    prior = [moment.strftime("%Y-%m-%d") for moment, _ in window[:120]]

    daily_builder = EvidenceFeatureBuilder({"crypto_l1l2": window}, runner=length_runner)
    hourly_builder = EvidenceFeatureBuilder({"crypto_l1l2": hourly}, runner=length_runner)
    daily_features = daily_builder.features(
        "crypto_l1l2", t0, event_type="monetary_policy", prior_event_dates=prior
    )
    hourly_features = hourly_builder.features(
        "crypto_l1l2", t0, event_type="monetary_policy", prior_event_dates=prior
    )
    assert hourly_features == daily_features
    assert hourly_features["ev_usable_n"] > 0
