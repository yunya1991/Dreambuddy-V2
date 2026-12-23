"""R2 语义方向环单测（SPEC §7.3）。

锁定的口径（每条对应 SPEC 一行，改动即视为改预注册）：
    * 死区 θ_a **逐资产、只在传入（train）行上**估计，test 改分布不影响 θ；
    * ``dead_zone`` 与 ``missing_threshold`` 两种 ``y=0`` 必须可区分（后者是降级，不是中性样本）；
    * 某资产样本不足 → 走常数基频并标 ``degraded``，不得假装训过文本模型；
    * 4 窗评估里 test 行不参与 θ 与词表拟合；
    * OOF 同标题事件必落同一折（标题是事件指纹，跨折即泄漏）；
    * 判据 G1–G7 的 pass/fail 两路可判，G7 只作诊断。
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from event_driven.r2_semantic import (
    build_label_rows,
    dead_zone_thresholds,
    direction_of,
    directional_metrics,
    fit_asset_models,
    majority_model,
    oof_directions,
    oof_metrics,
    percentile,
    predict_p_up,
    run_windows,
    verdict,
)

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "r2_semantic.py"


def _row(event_id: str, ts: str, asset: str, ret: float | None, title: str, score: float = 0.0):
    return {
        "event_id": event_id,
        "ts": ts,
        "asset_class": asset,
        "forward_return_24h": ret,
        "title": title,
        "matrix_score": score,
        "close_cost": 0.001,
    }


def _toy_rows(n_events: int = 40, assets: tuple[str, ...] = ("crypto_l1l2", "us_index")):
    """造一份「文本里有方向信号」的小样本：涨的字样 → 正收益。

    收益幅度随事件变化（0.010~0.022），否则同幅样本会让 ``θ_a = p25(abs(ret))`` 等于
    幅度本身、把全部行判成死区（这本身是设计上的退化行为，另见单测说明）。
    """
    rows = []
    for index in range(n_events):
        day = datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(days=index)
        ts = day.strftime("%Y-%m-%dT%H:%M:%S+00:00")
        up = index % 2 == 0
        # 标题唯一（标题=事件指纹，OOF 按标题分组）；共享的「降息/加息超预期」片段携带信号
        title = ("美联储降息超预期" if up else "美联储加息超预期") + f"第{index}报"
        magnitude = 0.010 + 0.001 * (index % 12)
        for asset in assets:
            ret = magnitude if up else -magnitude
            rows.append(_row(f"e{index}", ts, asset, ret, title))
    return rows


def test_percentile_linear_interpolation():
    assert percentile([1.0, 2.0, 3.0, 4.0], 0.0) == 1.0
    assert percentile([1.0, 2.0, 3.0, 4.0], 1.0) == 4.0
    assert percentile([1.0, 2.0, 3.0, 4.0], 0.5) == pytest.approx(2.5)
    assert percentile([], 0.25) is None


def test_dead_zone_thresholds_are_per_asset_and_train_only():
    train = [
        _row("e1", "2024-01-01T00:00:00+00:00", "crypto_l1l2", 0.010, "a"),
        _row("e2", "2024-01-02T00:00:00+00:00", "crypto_l1l2", -0.030, "b"),
        _row("e3", "2024-01-03T00:00:00+00:00", "crypto_l1l2", 0.020, "c"),
        _row("e4", "2024-01-04T00:00:00+00:00", "crypto_l1l2", -0.040, "d"),
        _row("e5", "2024-01-05T00:00:00+00:00", "fx", 0.001, "e"),
        _row("e6", "2024-01-06T00:00:00+00:00", "fx", -0.0005, "f"),
        _row("e7", "2024-01-07T00:00:00+00:00", "fx", 0.0003, "g"),
        _row("e8", "2024-01-08T00:00:00+00:00", "fx", -0.0002, "h"),
    ]
    thresholds = dead_zone_thresholds(train)
    assert set(thresholds) == {"crypto_l1l2", "fx"}
    # 逐资产分位（crypto 的 |ret| = .01/.03/.02/.04 → p25 = .0175）
    assert thresholds["crypto_l1l2"] == pytest.approx(0.0175, abs=1e-9)
    assert thresholds["fx"] < 0.001
    # 「只在 train 估」由调用方保证：本函数只对传入行负责，多喂一行就该变
    polluted = train + [_row("t9", "2024-06-01T00:00:00+00:00", "crypto_l1l2", 9.9, "x")]
    assert dead_zone_thresholds(polluted)["crypto_l1l2"] != thresholds["crypto_l1l2"]


def test_build_label_rows_separates_dead_zone_from_missing_threshold():
    thresholds = {"crypto_l1l2": 0.01}
    rows = [
        _row("e1", "2024-01-01T00:00:00+00:00", "crypto_l1l2", 0.05, "up"),
        _row("e2", "2024-01-02T00:00:00+00:00", "crypto_l1l2", -0.05, "down"),
        _row("e3", "2024-01-03T00:00:00+00:00", "crypto_l1l2", 0.004, "flat"),
        _row("e4", "2024-01-04T00:00:00+00:00", "fx", 0.05, "no-theta"),
        _row("e5", "2024-01-05T00:00:00+00:00", "crypto_l1l2", None, "no-ret"),
    ]
    labeled = build_label_rows(rows, thresholds)
    assert [row["y"] for row in labeled] == [1, -1, 0, 0, 0]
    assert [row["reason"] for row in labeled] == [
        "",
        "",
        "dead_zone",
        "missing_threshold",
        "missing_return",
    ]


def test_fit_falls_back_to_prior_when_asset_rows_too_few():
    train = _toy_rows(20, assets=("crypto_l1l2", "fx"))
    fitted = fit_asset_models(train, min_asset_rows=1000)
    assert fitted["models"] == {}
    assert any(item.startswith("crypto_l1l2:fallback_prior") for item in fitted["degraded"])
    probabilities = predict_p_up(fitted, train[:2])
    assert len(probabilities) == 2
    assert all(0.0 <= value <= 1.0 for value in probabilities)


def test_fit_and_predict_learns_obvious_text_signal():
    train = _toy_rows(60, assets=("crypto_l1l2",))
    fitted = fit_asset_models(train, min_asset_rows=10)
    assert "crypto_l1l2" in fitted["models"]
    up = [_row("x1", "2024-12-01T00:00:00+00:00", "crypto_l1l2", 0.02, "美联储降息超预期")]
    down = [_row("x2", "2024-12-02T00:00:00+00:00", "crypto_l1l2", -0.02, "美联储加息超预期")]
    assert predict_p_up(fitted, up)[0] > predict_p_up(fitted, down)[0]


def test_majority_model_is_constant_per_asset():
    labeled = build_label_rows(_toy_rows(10, assets=("crypto_l1l2",)), {"crypto_l1l2": 0.001})
    model = majority_model(labeled)
    assert model["p_up"]["crypto_l1l2"] in (0.0, 1.0)


def test_directional_metrics_skips_auc_when_only_signs_given():
    labeled = [
        {"event_id": "e1", "bucket": "a", "y": 1},
        {"event_id": "e2", "bucket": "a", "y": -1},
        {"event_id": "e3", "bucket": "a", "y": 0},
    ]
    metrics = directional_metrics([], labeled, predicted_sign=[1, 1, 1])
    assert metrics["accuracy"] == pytest.approx(0.5)
    assert metrics["auc"] is None
    assert metrics["coverage"] == pytest.approx(2 / 3, abs=1e-6)


def test_run_windows_does_not_fit_thresholds_on_test_rows():
    rows = _toy_rows(80, assets=("crypto_l1l2", "us_index"))
    base = run_windows(rows, windows=2, min_asset_rows=10)
    flipped = [
        (
            {**row, "forward_return_24h": -row["forward_return_24h"]}
            if row["ts"] >= "2024-02-01"
            else row
        )
        for row in rows
    ]
    after = run_windows(flipped, windows=2, min_asset_rows=10)
    trained_before = [w for w in base["by_window"] if w["trained"]]
    trained_after = [w for w in after["by_window"] if w["trained"]]
    assert len(trained_before) == len(trained_after) >= 1
    for before_window, after_window in zip(trained_before, trained_after, strict=False):
        assert before_window["thresholds"] == after_window["thresholds"]
    # 标签翻转后准确率必须变差（说明评估确实用了 test 标签，而不是读训练集）
    accs_before = [w["model"]["metrics"]["accuracy"] for w in trained_before]
    accs_after = [w["model"]["metrics"]["accuracy"] for w in trained_after]
    assert sum(accs_before) / len(accs_before) > sum(accs_after) / len(accs_after)


def test_oof_keeps_same_title_in_one_fold():
    rows = []
    # 同一标题出现在两个相隔很远的时刻 → 必须落同一折
    rows += [
        _row("a1", "2024-01-05T00:00:00+00:00", "crypto_l1l2", 0.018, "同一个标题"),
        _row("a2", "2024-01-06T00:00:00+00:00", "crypto_l1l2", 0.016, "同一个标题"),
    ]
    for index in range(40):
        month = 1 + index % 12
        magnitude = 0.010 + 0.001 * (index % 12)
        rows.append(
            _row(
                f"b{index}",
                f"2024-{month:02d}-{10 + index % 18:02d}T00:00:00+00:00",
                "crypto_l1l2",
                magnitude if index % 2 == 0 else -magnitude,
                f"标题{index}",
            )
        )
    result = oof_directions(rows, n_folds=4, embargo_days=0, min_asset_rows=10)
    folds = {
        str(row["event_id"]): int(row["fold"])
        for row in result["rows"]
        if str(row["event_id"]) in {"a1", "a2"}
    }
    assert len(folds) >= 1
    assert len(set(folds.values())) == 1  # 同标题 → 同折


def test_oof_metrics_aligns_on_event_and_bucket():
    labels = [
        {"event_id": "e1", "bucket": "crypto_l1l2", "y": 1},
        {"event_id": "e2", "bucket": "crypto_l1l2", "y": -1},
    ]
    oof_rows = [
        {"event_id": "e1", "bucket": "crypto_l1l2", "sem_dir_oof": 1, "p_up_oof": 0.8},
        {"event_id": "e2", "bucket": "crypto_l1l2", "sem_dir_oof": -1, "p_up_oof": 0.2},
        {"event_id": "e3", "bucket": "crypto_l1l2", "sem_dir_oof": 1, "p_up_oof": 0.6},
    ]
    metrics = oof_metrics(oof_rows, labels)
    assert metrics["accuracy"] == pytest.approx(1.0)
    assert metrics["n"] == 2
    assert metrics["dropped_no_label"] == 1


def test_verdict_passes_only_when_all_gates_hit():
    def _window(acc: float, base: float, coverage: float = 0.75, auc: float = 0.58):
        return {
            "trained": True,
            "model": {"metrics": {"accuracy": acc, "coverage": coverage, "auc": auc}},
            "baselines": {"b0d_multi_majority": {"accuracy": base}},
            "top_features": ["非农", "CPI"],
        }

    good = [_window(0.58, 0.539) for _ in range(4)]
    oof = {
        "accuracy": 0.58,
        "n": 4000,
        "auc": 0.58,
        "long_hit": 0.57,
        "short_hit": 0.55,
    }
    assert verdict(good, oof)["verdict"] == "pass"

    bad = [_window(0.54, 0.539) for _ in range(4)]
    result = verdict(bad, oof)
    assert result["verdict"] == "fail"
    assert "g1_mean_gain" in result["reasons"]


def test_verdict_marks_time_confound_but_keeps_it_diagnostic():
    def _window(acc: float, features: list[str]):
        return {
            "trained": True,
            "model": {"metrics": {"accuracy": acc, "coverage": 0.75, "auc": 0.58}},
            "baselines": {"b0d_multi_majority": {"accuracy": 0.539}},
            "top_features": features,
        }

    windows = [
        _window(0.52, ["只有第一窗", "CPI"]),
        _window(0.52, ["CPI"]),
        _window(0.52, ["CPI"]),
        _window(0.52, ["CPI"]),
    ]
    result = verdict(
        windows, {"accuracy": 0.52, "n": 4000, "auc": 0.58, "long_hit": 0.52, "short_hit": 0.52}
    )
    assert result["flags"]["g7_time_confound"]["suspect"] is True
    assert result["flags"]["g7_time_confound"]["single_window_features"] == ["只有第一窗"]
    assert result["verdict"] == "fail"  # 因 G1/G2 本身不成立


def test_direction_of_gives_vote_and_confidence():
    assert direction_of(0.8) == (1, pytest.approx(0.6))
    assert direction_of(0.2)[0] == -1
    assert direction_of(0.5)[1] == pytest.approx(0.0)


def test_cli_artifacts_written(tmp_path: Path):
    """走真实入口 ``python3 -m scripts.r2_semantic``（脚本内 import ``scripts.r1_gate``
    在 pytest 的 sys.path 下会被其他域的 ``scripts`` 遮蔽，故用子进程验证真实调用方式）。"""
    samples = tmp_path / "samples.jsonl"
    rows = _toy_rows(80, assets=("crypto_l1l2", "us_index"))
    samples.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8"
    )
    out = tmp_path / "r2.json"
    oof = tmp_path / "oof.jsonl"
    command = [
        sys.executable,
        "-m",
        "scripts.r2_semantic",
        "--samples",
        str(samples),
        "--out",
        str(out),
        "--run-dir",
        str(tmp_path / "runs"),
        "--oof-out",
        str(oof),
        "--windows",
        "2",
        "--folds",
        "2",
        "--min-asset-rows",
        "10",
    ]
    completed = subprocess.run(
        command,
        cwd=str(SCRIPT_PATH.parents[1]),
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert completed.returncode == 0, completed.stderr[-2000:]
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["schema"] == "r2_semantic.v1"
    assert payload["verdict"]["verdict"] in {"pass", "fail"}
    assert payload["read_only"] is True
    assert oof.is_file() and oof.read_text(encoding="utf-8").strip()


def test_interception_compare_rewards_correct_direction_and_aggregates_by_event():
    """§7.5：R1 定「要拦」，R2 定「拦哪一侧」；方向对 → 放行侧净收益为正，反之转负。"""
    from event_driven.r2_semantic import interception_compare

    labels, oof_rows, raw_rows, p_mag = [], [], [], {}
    for index in range(24):
        event_id = f"e{index}"
        ret = 0.03 if index % 2 == 0 else -0.03
        p_mag[event_id] = 0.9  # 全部落在 S 内
        for asset in ("crypto_l1l2", "us_index", "fx"):
            labels.append(
                {"event_id": event_id, "bucket": asset, "y": 1 if ret > 0 else -1, "ret": ret}
            )
            oof_rows.append(
                {
                    "event_id": event_id,
                    "bucket": asset,
                    "sem_dir_oof": 1 if ret > 0 else -1,  # 方向全对
                    "p_up_oof": 0.9 if ret > 0 else 0.1,
                }
            )
            raw_rows.append(
                {
                    "event_id": event_id,
                    "asset_class": asset,
                    "matrix_score": 0.0,
                    "close_cost": 0.001,
                }
            )

    result = interception_compare(
        oof_rows, labels, raw_rows, p_mag_by_event=p_mag, tau_hi=0.5, close_cost=0.001
    )
    block = result["strata"]["tau_hi"]
    passed = block["strategies"]["r2"]["passed"]
    assert passed["n_rows"] == 72 and passed["n_events"] == 24  # 事件级聚合生效
    assert passed["net_bps"] > 0 and passed["p_net"] < 0.05
    assert block["strategies"]["r2"]["blocked"]["mean_bps"] < 0
    assert block["answers"]["i1_net_positive_significant"] is True
    assert block["answers"]["i2_blocked_side_negative"] is True
    # 方向整体反转 → 放行侧必须转负
    flipped = [dict(row, sem_dir_oof=-row["sem_dir_oof"]) for row in oof_rows]
    worse = interception_compare(
        flipped, labels, raw_rows, p_mag_by_event=p_mag, tau_hi=0.5, close_cost=0.001
    )
    assert worse["strata"]["tau_hi"]["strategies"]["r2"]["passed"]["net_bps"] < 0
    assert worse["strata"]["tau_hi"]["answers"]["i1_net_positive_significant"] is False


def test_interception_compare_qmatch_stratum_uses_coverage_quantile():
    from event_driven.r2_semantic import interception_compare

    labels, oof_rows, raw_rows, p_mag = [], [], [], {}
    for index in range(20):
        event_id = f"e{index}"
        p_mag[event_id] = index / 20.0
        ret = 0.03 if index % 2 == 0 else -0.03
        labels.append(
            {"event_id": event_id, "bucket": "crypto_l1l2", "y": 1 if ret > 0 else -1, "ret": ret}
        )
        oof_rows.append(
            {"event_id": event_id, "bucket": "crypto_l1l2", "sem_dir_oof": 1, "p_up_oof": 0.6}
        )
        raw_rows.append({"event_id": event_id, "asset_class": "crypto_l1l2", "matrix_score": 0.0})

    result = interception_compare(
        oof_rows,
        labels,
        raw_rows,
        p_mag_by_event=p_mag,
        tau_hi=0.99,
        coverage_high=0.30,
        close_cost=0.001,
    )
    assert result["strata"]["tau_hi"]["n_rows"] == 0  # 原值层为空（τ 太高）
    matched = result["strata"]["qmatch"]
    assert 0.2 <= matched["coverage"] <= 0.35
    assert matched["n_rows"] == 6  # 20 * 30%
