"""L3 编排触发判据测试（SPEC §8：样本增量 / 时间周期 / 漂移 / 人工 + 同 spec 24h 冷却）。

全部纯函数、不碰网络与文件；`criteria.lock.json` 只读默认值，测试用显式 criteria 覆写。
"""

from __future__ import annotations

import json

import pytest

NOW = "2026-12-23T12:00:00+08:00"


def _state(**overrides):
    base = {
        "spec_hash": "spec-29-m1",
        "last_run_at": "2026-12-01T00:00:00+08:00",
        "last_run_spec_hash": "spec-29-m1",
        "labeled_samples": 1500,
        "last_trained_samples": 1200,
        "psi": 0.05,
        "now": NOW,
    }
    base.update(overrides)
    return base


def _criteria(**overrides):
    base = {
        "version": 1,
        "min_sample_delta": 100,
        "max_days_since_train": 35,
        "psi_threshold": 0.25,
        "cooldown_hours": 24,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------- 单类触发


def test_never_trained_triggers_time(orch_mod):
    result = orch_mod.should_run(_state(last_run_at=None, last_run_spec_hash=None))
    assert result["should_run"] is True
    assert "time" in result["triggers"]
    assert any("从未训练" in reason for reason in result["reasons"])


def test_time_trigger_boundary(orch_mod):
    # 距上次 22 天（2026-12-01 → 2026-12-23）= 不够 35 天
    result = orch_mod.should_run(
        _state(last_run_at="2026-12-01T12:00:00+08:00", last_trained_samples=1500)
    )
    assert "time" not in result["triggers"]

    old = orch_mod.should_run(
        _state(last_run_at="2026-11-01T12:00:00+08:00", last_trained_samples=1500)
    )
    assert "time" in old["triggers"]
    assert old["days_since_train"] == pytest.approx(52.0, abs=0.01)


def test_sample_delta_trigger(orch_mod):
    hit = orch_mod.should_run(
        _state(last_run_at="2026-12-20T00:00:00+08:00"),
        _criteria(cooldown_hours=0),
    )
    assert "sample_delta" in hit["triggers"]

    miss = orch_mod.should_run(
        _state(last_run_at="2026-12-20T00:00:00+08:00", labeled_samples=1280),
        _criteria(cooldown_hours=0),
    )
    assert "sample_delta" not in miss["triggers"]
    assert miss["sample_delta"] == 80


def test_sample_delta_unknown_when_no_baseline(orch_mod):
    result = orch_mod.should_run(
        _state(last_trained_samples=None, last_run_at="2026-12-01T00:00:00+08:00")
    )
    assert "sample_delta" not in result["triggers"]
    assert result["sample_delta"] is None


def test_drift_requires_human_confirmation(orch_mod):
    raw = orch_mod.should_run(
        _state(last_run_at="2026-12-20T00:00:00+08:00", psi=0.4, drift_confirmed=False),
        _criteria(cooldown_hours=0),
    )
    assert "drift" not in raw["triggers"]
    assert any("验证单" in reason for reason in raw["reasons"])

    confirmed = orch_mod.should_run(
        _state(last_run_at="2026-12-20T00:00:00+08:00", psi=0.4, drift_confirmed=True),
        _criteria(cooldown_hours=0),
    )
    assert "drift" in confirmed["triggers"]
    assert confirmed["should_run"] is True


def test_manual_overrides_cooldown(orch_mod):
    result = orch_mod.should_run(_state(last_run_at="2026-12-23T11:00:00+08:00", manual=True))
    assert result["should_run"] is True
    assert result["triggers"] == ["manual"]
    assert result["cooldown"]["active"] is False


# ---------------------------------------------------------------- 冷却


def test_cooldown_blocks_same_spec_within_24h(orch_mod):
    result = orch_mod.should_run(
        _state(
            last_run_at="2026-12-23T10:00:00+08:00",
            labeled_samples=2000,
        )
    )
    assert result["triggers"]  # 样本增量本应触发
    assert result["should_run"] is False
    assert result["cooldown"]["active"] is True
    assert result["skipped_by_cooldown"] is True
    assert any("冷却" in reason for reason in result["reasons"])


def test_cooldown_does_not_apply_to_different_spec(orch_mod):
    result = orch_mod.should_run(
        _state(
            last_run_at="2026-12-23T10:00:00+08:00",
            last_run_spec_hash="spec-old",
            labeled_samples=2000,
        )
    )
    assert result["cooldown"]["active"] is False
    assert result["should_run"] is True


def test_cooldown_expires_after_window(orch_mod):
    result = orch_mod.should_run(
        _state(last_run_at="2026-12-22T00:00:00+08:00", labeled_samples=2000)
    )
    assert result["cooldown"]["active"] is False
    assert result["should_run"] is True


# ---------------------------------------------------------------- 无人触发 / 非法输入 / 复算


def test_no_trigger_means_no_run(orch_mod):
    result = orch_mod.should_run(
        _state(last_run_at="2026-12-20T00:00:00+08:00", labeled_samples=1250, psi=0.05)
    )
    assert result["should_run"] is False
    assert result["triggers"] == []


def test_missing_spec_hash_rejected(orch_mod):
    with pytest.raises(ValueError):
        orch_mod.should_run(_state(spec_hash=""))


def test_bad_timestamp_rejected(orch_mod):
    with pytest.raises(ValueError):
        orch_mod.should_run(_state(last_run_at="2026/12/23"))


def test_bad_criteria_rejected(orch_mod):
    with pytest.raises(ValueError):
        orch_mod.should_run(_state(), _criteria(min_sample_delta=0))


def test_decision_is_recomputable(orch_mod):
    first = orch_mod.should_run(_state(labeled_samples=2000))
    second = orch_mod.should_run(_state(labeled_samples=2000))
    assert first == second


def test_naive_datetime_assumed_shanghai(orch_mod):
    naive = orch_mod.should_run(_state(last_run_at="2026-12-23T10:00:00"))
    aware = orch_mod.should_run(_state(last_run_at="2026-12-23T10:00:00+08:00"))
    assert naive["cooldown"]["active"] is True
    assert naive["days_since_train"] == aware["days_since_train"]


# ---------------------------------------------------------------- criteria.lock


def test_criteria_lock_is_versioned(orch_mod, tmp_path):
    lock = tmp_path / "criteria.lock.json"
    lock.write_text(
        json.dumps(
            {
                "version": 3,
                "orchestrator": _criteria(cooldown_hours=48),
                "monitor": {"version": 3},
            }
        ),
        encoding="utf-8",
    )
    criteria = orch_mod.load_criteria(lock)
    assert criteria["version"] == 3
    # 36h < 48h：只有读到 lock 里的 48h 才会判冷却
    result = orch_mod.should_run(
        _state(last_run_at="2026-12-22T00:00:00+08:00", labeled_samples=2000), criteria
    )
    assert result["cooldown"]["active"] is True
    assert result["cooldown"]["cooldown_hours"] == 48


def test_default_criteria_lock_exists(orch_mod):
    criteria = orch_mod.load_criteria(orch_mod.DEFAULT_CRITERIA_PATH)
    assert criteria["min_sample_delta"] >= 1
    assert criteria["max_days_since_train"] >= 1
    assert 0 < criteria["psi_threshold"] < 1
    assert criteria["cooldown_hours"] >= 0
