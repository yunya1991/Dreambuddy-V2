"""test_light_model.py — M1 在线影子推理接线（SPEC-29 §5.7 / §10 P2-1）。

契约：
    * 训练产物必须含 booster + manifest + vocab + 校准器，否则线上无法还原口径；
    * ``light_model.M1ShadowModel`` 只产概率供审计，不改 VetoState 方向/强度；
    * 模型缺失 / provider 异常一律 FAIL-OPEN（available=False），不得阻断门禁。
"""

from __future__ import annotations  # noqa: I001

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

# 测试进程里 torch/lightgbm 可能各自携带 OpenMP，允许重复加载以免 SIGABRT
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

NOW = datetime(2026, 11, 30, 5, 0, tzinfo=timezone.utc)
START = datetime(2025, 1, 1, tzinfo=timezone.utc)
CLASSES = ("crypto_l1l2", "us_index", "energy", "fx", "precious_metal")


def _samples(n_events: int) -> list[dict]:
    rows: list[dict] = []
    for index in range(n_events):
        moment = START + timedelta(days=index)
        signal = 1.0 if index % 3 == 0 else -0.5
        for offset, asset_class in enumerate(CLASSES):
            forward = 0.01 if signal > 0 else -0.008
            if offset == 0 and index % 7 == 0:
                forward = -forward
            rows.append(
                {
                    "event_id": f"EV-{index:04d}",
                    "asset_class": asset_class,
                    "matrix_score": signal,
                    "stat": {"score": signal / 2, "usable": True, "zscore": signal},
                    "llm": None,
                    "forward_return": forward,
                    "close_cost": 0.001,
                    "ts": moment.isoformat(),
                    "event_type": "monetary_policy" if index % 2 else "macro_data",
                    "sub_type": "easing" if index % 2 else "cpi_up",
                }
            )
    return rows


def _target(bucket="crypto_l1l2", direction="short", strength=0.8):
    from event_driven.news_event_source import NewsTarget

    return NewsTarget(
        asset_class=bucket,
        direction=direction,
        strength=strength,
        score=-strength if direction == "short" else strength,
        heat=1.0,
        symbols=("BTC",),
        event_ids=("EV-1",),
    )


def _track(targets=None, as_of=None):
    from event_driven.news_event_source import NewsTrack

    return NewsTrack(
        targets={t.asset_class: t for t in (targets or [])},
        symbol_hits={},
        sentiment_score=0.3,
        as_of=(as_of or NOW).isoformat(),
    )


def _runner(base, **kwargs):
    import event_driven.event_gate_runner as m

    return m.EventGateRunner(base / "event_veto_state.json", **kwargs)


# ================================================================
# A. gate 接线：只审计，不改 targets / state
# ================================================================


def test_gate_writes_m1_component_without_changing_targets(tmp_path):
    track = _track([_target()])
    baseline = _runner(tmp_path / "a").update(track, now=NOW)

    seen: dict = {}

    def provider(track_obj, moment):
        seen["moment"] = moment
        return {
            "available": True,
            "manifest_hash": "sha256:test",
            "probabilities": {
                "crypto_l1l2": {"p_up": 0.42, "coverage": 0.35, "missing": ["ev_zscore"]}
            },
        }

    state = _runner(tmp_path / "b", m1_provider=provider).update(track, now=NOW)

    assert seen["moment"] == NOW
    assert state["components"]["m1"]["available"] is True
    assert state["components"]["m1"]["probabilities"]["crypto_l1l2"]["p_up"] == 0.42
    # 方向 / 强度 / 状态完全不变
    assert state["targets"] == baseline["targets"]
    assert state["state"] == baseline["state"]


def test_gate_m1_provider_error_fail_open(tmp_path):
    def boom(track_obj, moment):
        raise RuntimeError("model exploded")

    state = _runner(tmp_path, m1_provider=boom).update(_track([_target()]), now=NOW)
    assert state["components"]["m1"]["available"] is False
    assert state["components"]["m1"]["degraded"] is True
    assert state["targets"], "门禁产物不得因 M1 异常丢失"


def test_gate_without_m1_provider_has_no_component(tmp_path):
    state = _runner(tmp_path).update(_track([_target()]), now=NOW)
    assert "m1" not in state["components"]


# ================================================================
# B. 产物持久化与在线推理（LightGBM 放子进程，规避 OpenMP 冲突）
# ================================================================


def test_train_persists_artifacts_and_online_inference(tmp_path):
    import json
    import subprocess
    import sys

    samples_path = tmp_path / "samples.jsonl"
    samples_path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in _samples(600)) + "\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "models"
    code = f"""
import json, sys
from datetime import timedelta
sys.path.insert(0, {str(Path(__file__).resolve().parents[1])!r})
from event_driven.m1_model import (
    CALIBRATOR_FILE, VOCAB_FILE, build_feature_rows, load_m1, predict_matrix, train_m1,
)
from event_driven.light_model import M1ShadowModel
from event_driven.news_event_source import NewsTarget

out = {str(out_dir)!r}
rows = [json.loads(line) for line in open({str(samples_path)!r}, encoding="utf-8") if line.strip()]
result = train_m1(rows, model_dir=out)
assert result["trained"] is True, result["reason"]
for name in ("event_model_v1.txt", "model_manifest.json", VOCAB_FILE, CALIBRATOR_FILE):
    assert (__import__("pathlib").Path(out) / name).is_file(), name

loaded = load_m1(out)
assert loaded is not None
assert isinstance(loaded["vocab"], dict) and set(loaded["vocab"]) == {{"event_type", "asset_class", "sub_type"}}
assert loaded["calibrator"] is not None  # 校准器必须可复现
scores = predict_matrix(loaded, build_feature_rows(rows[:20], loaded["vocab"]))
assert len(scores) == 20 and all(0.0 <= value <= 1.0 for value in scores)

from datetime import datetime, timezone
start = datetime(2025, 11, 1, tzinfo=timezone.utc)
prices = [(start + timedelta(days=i), 100.0 + i) for i in range(40)]
model = M1ShadowModel(out, series_loader=lambda: ({{"crypto_l1l2": prices}}, []))
target = NewsTarget(
    asset_class="crypto_l1l2", direction="short", strength=0.8, score=-0.8, heat=1.0,
)
payload = model.predict({{"crypto_l1l2": target}})
assert payload["available"] is True, payload
assert payload["calibrated"] is True
item = payload["probabilities"]["crypto_l1l2"]
assert 0.0 <= item["p_up"] <= 1.0
assert 0.0 < item["coverage"] < 1.0
assert "ev_zscore" in item["missing"]
print("LIGHT_OK")
"""
    completed = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=300
    )
    assert completed.returncode == 0, completed.stderr[-3000:]
    assert "LIGHT_OK" in completed.stdout


def test_shadow_model_missing_artifacts_fail_open(tmp_path):
    from event_driven.light_model import M1ShadowModel

    model = M1ShadowModel(tmp_path, series_loader=lambda: ({}, []))
    payload = model.predict({"crypto_l1l2": _target()})
    assert payload["available"] is False
    assert payload["reason"] == "model_unavailable"


# ================================================================
# C. 特征快照：优先读快照、过期回退、预热脚本产出
# ================================================================


def _fake_model_result() -> dict:
    return {
        "manifest": {"gate": {}},
        "vocab": {"asset_class": {"crypto_l1l2": 1}},
        "calibrator": object(),
        "booster": object(),
    }


def _full_snapshot_features() -> dict:
    from event_driven.light_model import DYNAMIC_FEATURES
    from event_driven.m1_model import FEATURE_NAMES

    return {name: 0.11 for name in FEATURE_NAMES if name not in DYNAMIC_FEATURES}


def _write_snapshot(path: Path, *, as_of: datetime, horizon: str = "24h") -> None:
    import json

    from event_driven.light_model import SNAPSHOT_SCHEMA

    features = _full_snapshot_features()
    payload = {
        "schema": SNAPSHOT_SCHEMA,
        "as_of": as_of.isoformat(),
        "horizon": horizon,
        "buckets": {
            "crypto_l1l2": {
                "features": features,
                "provided": sorted(features),
            }
        },
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_snapshot_preferred_and_raises_coverage(tmp_path, monkeypatch):
    import event_driven.light_model as lm

    _write_snapshot(tmp_path / "runtime" / "m1_features.json", as_of=NOW)

    def boom_loader():
        raise AssertionError("快照命中时不得读取价格序列")

    model = lm.M1ShadowModel(tmp_path / "models", series_loader=boom_loader)
    monkeypatch.setattr(lm.M1ShadowModel, "_model", lambda self: _fake_model_result())
    monkeypatch.setattr(lm, "predict_matrix", lambda result, rows: [0.6 for _ in rows])

    payload = model.predict({"crypto_l1l2": _target()}, now=NOW)
    assert payload["snapshot"]["used"] is True
    assert payload["snapshot"]["as_of"] == NOW.isoformat()
    item = payload["probabilities"]["crypto_l1l2"]
    assert "ev_zscore" not in item["missing"]
    assert "vol20" not in item["missing"]
    # 快照覆盖除 xs_dispersion 外的全部特征 + matrix_score（单桶无 xs_dispersion）
    from event_driven.m1_model import FEATURE_NAMES

    expected = round((len(FEATURE_NAMES) - 1) / len(FEATURE_NAMES), 4)
    assert item["coverage"] == expected
    assert payload["coverage"] == expected


def test_shadow_veto_records_rule_and_model_intents(tmp_path, monkeypatch):
    """影子阶段必须记录「规则/模型各自会拦哪一边」，供事后 veto 级对照。"""
    import event_driven.light_model as lm

    _write_snapshot(tmp_path / "runtime" / "m1_features.json", as_of=NOW)
    model = lm.M1ShadowModel(tmp_path / "models", series_loader=lambda: ({}, []))
    monkeypatch.setattr(lm.M1ShadowModel, "_model", lambda self: _fake_model_result())
    monkeypatch.setattr(lm, "predict_matrix", lambda result, rows: [0.60 for _ in rows])

    payload = model.predict({"crypto_l1l2": _target(direction="long", strength=0.80)}, now=NOW)
    shadow = payload["shadow_veto"]["crypto_l1l2"]
    # 规则：强度 0.80 ≥ on(0.75) → 拦空；但 < close_on(0.85) → 不平
    assert shadow["rule"]["block_short"] is True
    assert shadow["rule"]["block_long"] is False
    assert shadow["rule"]["close_short"] is False
    # 模型：p=0.60 ≥ 0.55 → 看多、拦空；< 0.65 → 不平
    assert shadow["model"]["direction"] == "long"
    assert shadow["model"]["block_short"] is True
    assert shadow["model"]["close_short"] is False


def test_stale_snapshot_falls_back_to_price(tmp_path, monkeypatch):
    import event_driven.light_model as lm

    stale = NOW - timedelta(hours=2)
    _write_snapshot(tmp_path / "runtime" / "m1_features.json", as_of=stale)
    prices = [(NOW - timedelta(days=39 - index), 100.0 + index) for index in range(40)]
    model = lm.M1ShadowModel(
        tmp_path / "models", series_loader=lambda: ({"crypto_l1l2": prices}, [])
    )
    monkeypatch.setattr(lm.M1ShadowModel, "_model", lambda self: _fake_model_result())
    monkeypatch.setattr(lm, "predict_matrix", lambda result, rows: [0.4 for _ in rows])

    payload = model.predict({"crypto_l1l2": _target()}, now=NOW)
    assert payload["snapshot"]["used"] is False
    item = payload["probabilities"]["crypto_l1l2"]
    assert "ev_zscore" in item["missing"]
    assert "vol20" not in item["missing"]  # 价格现算仍可用
    assert item["coverage"] < 1.0


def test_snapshot_horizon_mismatch_ignored(tmp_path, monkeypatch):
    import event_driven.light_model as lm

    _write_snapshot(tmp_path / "runtime" / "m1_features.json", as_of=NOW, horizon="4h")
    model = lm.M1ShadowModel(tmp_path / "models", series_loader=lambda: ({}, []))
    monkeypatch.setattr(lm.M1ShadowModel, "_model", lambda self: _fake_model_result())
    monkeypatch.setattr(lm, "predict_matrix", lambda result, rows: [0.5 for _ in rows])
    payload = model.predict({"crypto_l1l2": _target()}, now=NOW)
    assert payload["snapshot"]["used"] is False


def test_refresh_builds_and_writes_snapshot(tmp_path):
    import json
    import sys

    scripts_dir = str(Path(__file__).resolve().parents[1] / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import refresh_m1_features as refresh

    start = NOW - timedelta(days=80)
    series = [(start + timedelta(days=index), 100.0 + (index % 7)) for index in range(80)]
    events = [
        {
            "event_id": "E1",
            "ts": (NOW - timedelta(days=20)).isoformat(),
            "event_type": "monetary_policy",
            "title": "Fed easing",
        },
        {
            "event_id": "E2",
            "ts": (NOW - timedelta(days=15)).isoformat(),
            "event_type": "monetary_policy",
            "title": "Fed easing",
        },
        {
            "event_id": "E3",
            "ts": (NOW - timedelta(days=10)).isoformat(),
            "event_type": "monetary_policy",
            "title": "Fed easing",
        },
    ]
    vocab = {"event_type": {"monetary_policy": 2}, "asset_class": {"crypto_l1l2": 3}}

    def provider(bucket, t0, event_type, prior_dates):
        assert event_type == "monetary_policy"
        assert len(prior_dates) == 3
        return {"ev_zscore": 0.9, "ev_usable_n": 1.0}

    snapshot = refresh.build_snapshot(
        {"crypto_l1l2": series},
        events,
        horizon="24h",
        now=NOW,
        vocab=vocab,
        evidence_provider=provider,
    )
    assert snapshot["schema"] == refresh.SNAPSHOT_SCHEMA
    assert snapshot["event_context"]["event_type"] == "monetary_policy"
    bucket = snapshot["buckets"]["crypto_l1l2"]
    assert bucket["features"]["ev_zscore"] == 0.9
    assert "ev_zscore" in bucket["provided"]
    assert bucket["features"]["event_type_code"] == 2.0
    assert bucket["features"]["asset_class_code"] == 3.0
    assert bucket["stat"]["history_n"] == 3
    assert "matrix_score" not in bucket["features"]
    assert "xs_dispersion" not in bucket["features"]

    out = refresh.write_snapshot(snapshot, tmp_path / "runtime" / "m1_features.json")
    written = json.loads(Path(out).read_text(encoding="utf-8"))
    assert written["buckets"]["crypto_l1l2"]["features"]["ev_zscore"] == 0.9
    assert not Path(out + ".tmp").exists()
