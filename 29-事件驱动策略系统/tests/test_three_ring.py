"""three_ring 单测：R1 purged K-fold OOF 生成、``ring_output.v1`` 字段、四维 support 物化、R3 消融。

硬口径覆盖：
    1. 每个事件恰好一条 OOF 概率（无重复、无遗漏；失败折只计数进 ``dropped``）；
    2. 折间隔离带 ≥ ``embargo_days``（隔离带事件从**训练集**剔除，不是从 holdout 剔除）；
    3. 同一输入两次运行结果一致（确定性）；
    4. 事件数 < ``min_events`` 时拒绝训练并给出原因（不造数据）；
    5. ``materialize_supports``：同桶同小时只算一次、缺失维 ``mask=1`` 且不把 0.5 当
       真实值、行字段齐全且严格 as_of（未来 bar 不得污染）；
    6. ``run_ablation``：A4 在 macro/micro 全 mask 时与 A3 特征等价、``head_dir`` 排除
       ``dir_proxy=0`` 的行、逐窗 p70 阈值只在 train 段内估。

测试只用合成小样本 + 注入假训练器/合成 bars，不读真实 ``ml_data`` 大文件；另有一例真实
``m1_model.train_m1`` 折训练，因 LightGBM 导入较慢，默认跳过，设
``THREE_RING_SLOW_TESTS=1`` 时启用。
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest
from event_driven import three_ring
from event_driven.three_ring import (
    SUPPORT_DIM_FIELDS,
    build_ring_output,
    materialize_supports,
    r1_oof,
    run_ablation,
)

STEP_HOURS = 12


def _make_samples(
    n_events: int,
    *,
    rows_per_event: int = 1,
    step_hours: int = STEP_HOURS,
    start: datetime | None = None,
) -> list[dict]:
    """合成事件样本（含 validate_samples 要求的必备字段，不含任何真实数据）。"""
    moment = start or datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows: list[dict] = []
    for index in range(n_events):
        event_ts = moment + timedelta(hours=step_hours * index)
        for row_index in range(rows_per_event):
            ret = 0.01 * ((index % 7) - 3) + 0.001 * row_index
            rows.append(
                {
                    "event_id": f"ev{index:04d}",
                    "asset_class": "crypto_l1l2",
                    "matrix_score": 0.5 if index % 2 else -0.5,
                    "stat": {"score": 0.0, "usable": False, "zscore": 0.0},
                    "forward_return": ret,
                    "forward_return_24h": ret,
                    "ts": event_ts.isoformat(),
                    "event_type": "monetary_policy",
                    "sub_type": "tightening",
                    "features": {},
                    "importance": 80.0,
                }
            )
    return rows


def _event_ts(rows: list[dict]) -> dict[str, datetime]:
    """事件 → 最早时间戳（与 r1_oof 的事件级口径一致）。"""
    times: dict[str, datetime] = {}
    for row in rows:
        moment = datetime.fromisoformat(row["ts"])
        current = times.get(row["event_id"])
        if current is None or moment < current:
            times[row["event_id"]] = moment
    return times


def _make_fake_trainer(calls: list | None = None, fail_when=None):
    """假折训练器：返回确定性概率；``fail_when`` 命中时模拟该折训练失败。"""

    def trainer(train_rows, holdout_rows, *, label_mode, min_events):
        if calls is not None:
            calls.append({"train_rows": list(train_rows), "holdout_rows": list(holdout_rows)})
        if fail_when is not None and fail_when(list(holdout_rows)):
            return {"proba": None, "threshold": None, "reason": "fake_failure"}
        proba = [round(0.2 + 0.6 * (index % 5) / 4.0, 6) for index in range(len(holdout_rows))]
        return {"proba": proba, "threshold": 0.02, "reason": "fake_ok"}

    return trainer


def test_each_event_has_exactly_one_oof_probability() -> None:
    """每个事件恰好一条 OOF 概率：无重复、无遗漏；多行事件按行均值聚合为一条。"""
    samples = _make_samples(48, rows_per_event=2)
    oof = r1_oof(samples, n_folds=4, embargo_days=2, min_events=20, trainer=_make_fake_trainer())

    expected = {row["event_id"] for row in samples}
    assert oof["dropped"] == 0
    assert len(oof["p_mag_oof"]) == len(expected) == 48
    assert set(oof["p_mag_oof"]) == expected
    assert set(oof["label_by_event"]) == expected
    assert all(0.0 <= value <= 1.0 for value in oof["p_mag_oof"].values())
    assert set(oof["label_by_event"].values()) <= {0, 1}
    assert len(set(oof["fold_by_event"].values())) == 4


def test_embargo_gap_between_folds() -> None:
    """折间隔离带 ≥ embargo_days：训练集事件与 holdout 区间的时间距离必须够远。"""
    embargo_days = 2
    samples = _make_samples(48)
    calls: list = []
    oof = r1_oof(
        samples,
        n_folds=4,
        embargo_days=embargo_days,
        min_events=20,
        trainer=_make_fake_trainer(calls),
    )

    gap = timedelta(days=embargo_days)
    times = _event_ts(samples)
    assert calls, "至少应有一折进入训练"
    for call in calls:
        holdout_ids = {row["event_id"] for row in call["holdout_rows"]}
        train_ids = {row["event_id"] for row in call["train_rows"]}
        assert not (holdout_ids & train_ids), "holdout 事件绝不能出现在本折训练集"
        holdout_times = [times[event_id] for event_id in holdout_ids]
        first, last = min(holdout_times), max(holdout_times)
        for event_id in train_ids:
            moment = times[event_id]
            assert (first - moment) >= gap or (
                moment - last
            ) >= gap, f"{event_id} 落在隔离带内却进了训练集"
    # 中间折必然存在被隔离带剔除的事件（否则说明隔离带没生效）
    assert sum(int(fold["n_purged"]) for fold in oof["folds"]) > 0


def test_same_input_is_deterministic() -> None:
    """同一输入两次运行结果完全一致（折划分、OOF 概率、标签、降级原因）。"""
    samples = _make_samples(40)
    first = r1_oof(samples, n_folds=3, embargo_days=1, min_events=20, trainer=_make_fake_trainer())
    second = r1_oof(samples, n_folds=3, embargo_days=1, min_events=20, trainer=_make_fake_trainer())

    assert first["p_mag_oof"] == second["p_mag_oof"]
    assert first["label_by_event"] == second["label_by_event"]
    assert first["fold_by_event"] == second["fold_by_event"]
    assert first["folds"] == second["folds"]
    assert first["degraded"] == second["degraded"]


def test_rejects_when_events_below_min_events() -> None:
    """事件数 < min_events 时拒绝训练并给出原因（不训练、不造数据）。"""
    samples = _make_samples(10)
    with pytest.raises(ValueError, match="insufficient_events"):
        r1_oof(samples, n_folds=4, embargo_days=1, min_events=20, trainer=_make_fake_trainer())
    with pytest.raises(ValueError, match="empty_samples"):
        r1_oof([], n_folds=4, min_events=20)
    with pytest.raises(ValueError, match="insufficient_events_for_folds"):
        r1_oof(
            _make_samples(6), n_folds=4, embargo_days=1, min_events=2, trainer=_make_fake_trainer()
        )


def test_failed_fold_counts_dropped_without_filling() -> None:
    """某折训练失败 → 该折事件只计入 dropped + degraded，不填默认概率。"""
    samples = _make_samples(48)
    oof = r1_oof(
        samples,
        n_folds=4,
        embargo_days=2,
        min_events=20,
        trainer=_make_fake_trainer(
            fail_when=lambda holdout: any(row["event_id"] == "ev0000" for row in holdout)
        ),
    )

    assert oof["dropped"] == 12
    assert len(oof["p_mag_oof"]) == 36
    assert "ev0000" not in oof["p_mag_oof"]
    assert any("dropped_events" in item for item in oof["degraded"])
    assert oof["folds"][0]["trained"] is False
    assert oof["folds"][0]["threshold"] is None


def test_build_ring_output_matches_spec_fields() -> None:
    """``ring_output.v1`` 必填字段齐全，且 R1 护栏恒关 shadow/live。"""
    samples = _make_samples(32)
    oof = r1_oof(samples, n_folds=4, embargo_days=1, min_events=20, trainer=_make_fake_trainer())
    ring = build_ring_output(
        oof, run_id="20261223T000000Z-r1-4f", samples_path="ml_data/synthetic.jsonl"
    )

    assert ring["schema"] == "ring_output.v1"
    assert ring["ring"] == "R1"
    assert ring["run_id"] == "20261223T000000Z-r1-4f"
    assert ring["domain"] == "29"
    assert ring["label"]["name"] == "mag"
    assert ring["label"]["horizon"] == "24h"
    assert len(ring["label"]["threshold_by_window"]) == 4
    assert ring["label"]["threshold_source"] == "train_split_p70_per_window"
    assert 0.0 <= ring["label"]["positive_rate"] <= 1.0
    assert ring["split"]["n_windows"] == 4
    assert ring["split"]["embargo_bars"] == 1
    assert ring["split"]["embargo_unit"] == "days"
    assert ring["calibration"] == {"method": "isotonic", "fit_on": "train_only"}
    assert ring["metrics"]["primary"] == "bss"
    assert len(ring["metrics"]["by_window"]) == 4
    assert ring["features"]["names"]
    assert ring["gate"] == {
        "shadow_allowed": False,
        "live_allowed": False,
        "note": "label_semantics_not_direction",
    }
    assert ring["requires_context"] == ["event_features"]
    assert isinstance(ring["degraded"], list)
    assert ring["artifact_uri"].startswith("ml_data/aux_p_mag_oof_")


@pytest.mark.skipif(
    not os.environ.get("THREE_RING_SLOW_TESTS"),
    reason="LightGBM 导入本机约 10s；默认跳过，THREE_RING_SLOW_TESTS=1 时启用",
)
def test_r1_oof_with_real_m1_trainer() -> None:
    """LightGBM 可用时，默认折训练器（复用 m1_model）也能每事件产一条合法概率。"""
    pytest.importorskip("lightgbm")
    pytest.importorskip("sklearn")

    samples = _make_samples(64, step_hours=24)
    oof = r1_oof(samples, n_folds=4, embargo_days=1, min_events=40)

    assert oof["trainer"] == "m1_model.train_m1"
    assert len(oof["p_mag_oof"]) + oof["dropped"] == 64
    assert all(0.0 <= value <= 1.0 for value in oof["p_mag_oof"].values())
    assert len(oof["thresholds"]) >= 2


# ----------------------------------------------------------------------
# T4 四维 support 物化
# ----------------------------------------------------------------------
BUCKET_START = datetime(2025, 1, 1, tzinfo=timezone.utc)
AUX_BUCKETS = ("crypto_l1l2", "fx", "us_index", "energy")


def _daily_bars(
    start: datetime,
    days: int,
    *,
    base: float,
    drift: float,
    shift_from: int | None = None,
    shift_ratio: float = 1.0,
) -> list[tuple[datetime, float, float, float, float, float]]:
    """合成日线 OHLCV bar；``shift_from`` 之后按 ``shift_ratio`` 制造「未来」剧烈变化。"""
    bars: list[tuple[datetime, float, float, float, float, float]] = []
    close = base
    for index in range(days):
        previous = close
        close = previous * (1.0 + drift * (1.0 + 0.3 * ((index % 5) - 2)))
        if shift_from is not None and index >= shift_from:
            close *= shift_ratio
        bars.append(
            (
                start + timedelta(days=index),
                previous,
                max(previous, close) * 1.002,
                min(previous, close) * 0.998,
                close,
                1_000.0 + index,
            )
        )
    return bars


def _bars_map(
    *, days: int = 260, shift_from: int | None = None, shift_ratio: float = 1.0
) -> dict[str, list]:
    """四桶合成日线（广度维至少需 3 个桶，技术维 ma200 需 ≥200 根）。"""
    return {
        bucket: _daily_bars(
            BUCKET_START,
            days,
            base=100.0 * (index + 1),
            drift=0.002 * (index + 1),
            shift_from=shift_from,
            shift_ratio=shift_ratio,
        )
        for index, bucket in enumerate(AUX_BUCKETS)
    }


def _event(event_id: str, bucket: str, moment: datetime) -> dict:
    """最小事件样本行（物化只需 event_id / 桶 / ts）。"""
    return {"event_id": event_id, "asset_class": bucket, "ts": moment.isoformat()}


def test_materialize_supports_dedups_same_bucket_hour(monkeypatch) -> None:
    """同桶同小时只调一次 aux_context；跨小时/跨桶各算一次（n_unique_keys 可核）。"""
    bars = _bars_map()
    day = datetime(2025, 8, 20, tzinfo=timezone.utc)
    samples = [
        _event("e1", "crypto_l1l2", day + timedelta(hours=3)),
        _event("e2", "crypto_l1l2", day + timedelta(hours=3, minutes=20)),
        _event("e3", "crypto_l1l2", day + timedelta(hours=3, minutes=45)),
        _event("e4", "fx", day + timedelta(hours=5)),
    ]

    calls: list[tuple[str, object]] = []
    original = three_ring.aux_context

    def counting(bucket, as_of, **kwargs):
        calls.append((bucket, as_of))
        return original(bucket, as_of, **kwargs)

    monkeypatch.setattr(three_ring, "aux_context", counting)
    cache: dict = {}
    result = materialize_supports(samples, tag="synthetic", bars_by_bucket=bars, cache=cache)

    assert len(calls) == 2, "同桶同小时的 3 个事件应只算 1 次，另加 fx 1 次"
    assert result["stats"]["n_unique_keys"] == 2 == len(cache)
    assert result["stats"]["n_rows"] == 4
    rows = {row["event_id"]: row for row in result["rows"]}
    assert (
        rows["e1"]["support_breadth"]
        == rows["e2"]["support_breadth"]
        == rows["e3"]["support_breadth"]
    )
    assert rows["e1"]["as_of"] == samples[0]["ts"]


def test_unavailable_dim_is_masked_not_treated_as_real() -> None:
    """某维不可用 → ``mask=1`` 且 ``support=0.5``；统计里不计可用、不算非中性。"""
    bars = {"crypto_l1l2": _bars_map()["crypto_l1l2"]}  # 单桶 → 广度维不足 3 桶
    samples = [_event("e1", "crypto_l1l2", datetime(2025, 8, 20, 6, tzinfo=timezone.utc))]
    result = materialize_supports(samples, tag="synthetic", bars_by_bucket=bars)
    row = result["rows"][0]

    assert row["mask_tech"] == 0 and row["support_tech"] != 0.5, "技术维应真算出来且非中性"
    assert row["mask_breadth"] == 1 and row["support_breadth"] == 0.5
    assert row["mask_micro"] == 1 and row["support_micro"] == 0.5, "微观维默认关闭"
    assert row["mask_macro"] == 1 and row["support_macro"] == 0.5
    assert row["tighten_mult_macro"] == 1.0, "宏观不可用时收紧乘数必须是不收紧的 1.0"
    assert row["available_n"] == 1
    assert any(item.startswith("breadth:") for item in row["degraded"])

    dims = result["stats"]["dims"]
    assert dims["tech"]["available_rate"] == 1.0
    assert dims["breadth"]["available_rate"] == 0.0
    assert dims["breadth"]["support_non_neutral_rate"] == 0.0
    assert dims["micro"]["available_rate"] == 0.0
    assert dims["macro"]["signal_column"] == "tighten_mult_macro"


def test_rows_have_all_fields_and_ignore_future_bars() -> None:
    """输出行含全部字段；as_of 之后的 bar 不得影响任何维（严格 PIT）。"""
    as_of = BUCKET_START + timedelta(days=200, hours=6)
    polluted = _bars_map(shift_from=201, shift_ratio=0.5)  # as_of 之后每天腰斩
    truncated = {
        bucket: [bar for bar in series if bar[0] <= as_of] for bucket, series in polluted.items()
    }
    samples = [_event("e1", "crypto_l1l2", as_of.replace(hour=6))]

    with_future = materialize_supports(samples, tag="synthetic", bars_by_bucket=polluted)
    without_future = materialize_supports(samples, tag="synthetic", bars_by_bucket=truncated)
    row = with_future["rows"][0]

    assert tuple(row) == SUPPORT_DIM_FIELDS
    assert row["as_of"] == samples[0]["ts"]
    assert row["bucket"] == "crypto_l1l2"
    assert set(row) >= {f"support_{name}" for name in three_ring.AUX_DIMS}
    assert set(row) >= {f"mask_{name}" for name in three_ring.AUX_DIMS}
    assert row["support_tech"] == without_future["rows"][0]["support_tech"]
    assert row["support_breadth"] == without_future["rows"][0]["support_breadth"]


def test_materialize_supports_rejects_empty_samples() -> None:
    """样本为空 → 抛 ``empty_samples``（不产空产物、不臆造）。"""
    with pytest.raises(ValueError, match="empty_samples"):
        materialize_supports([], tag="synthetic", bars_by_bucket=_bars_map())


# ----------------------------------------------------------------------
# T5 R3 消融（假训练器注入，不跑 LightGBM）
# ----------------------------------------------------------------------
ABLATION_START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _ablation_samples(
    n_events: int,
    *,
    step_hours: int = 24,
    returns=None,
    zero_every: int | None = None,
) -> list[dict]:
    """合成消融样本；``returns(index)`` 控制 |ret| 结构，``zero_every`` 造 ``dir_proxy=0`` 行。"""
    ret_of = returns or (lambda index: 0.01 * ((index % 7) - 3))
    rows: list[dict] = []
    for index in range(n_events):
        score = 0.5 if index % 2 else -0.5
        if zero_every and index % zero_every == 0:
            score = 0.0
        value = float(ret_of(index))
        rows.append(
            {
                "event_id": f"ab{index:04d}",
                "asset_class": "crypto_l1l2",
                "matrix_score": score,
                "stat": {"score": 0.0, "usable": False, "zscore": 0.0},
                "forward_return": value,
                "forward_return_24h": value,
                "close_cost": 0.001,
                "ts": (ABLATION_START + timedelta(hours=step_hours * index)).isoformat(),
                "event_type": "monetary_policy",
                "sub_type": "tightening",
                "features": {"vol20": 0.01 + 0.001 * (index % 5)},
                "importance": 80.0,
            }
        )
    return rows


def _ablation_supports(samples: list[dict]) -> list[dict]:
    """四维 support 行：tech/breadth 可用，macro/micro 全 mask（与真实脱敏现状同构）。"""
    rows: list[dict] = []
    for index, sample in enumerate(samples):
        rows.append(
            {
                "event_id": sample["event_id"],
                "bucket": sample["asset_class"],
                "as_of": sample["ts"],
                "support_tech": round(0.2 + 0.1 * (index % 5), 6),
                "support_breadth": round(0.3 + 0.1 * (index % 3), 6),
                "support_macro": 0.5,
                "support_micro": 0.5,
                "tighten_mult_macro": 1.0,
                "mask_tech": 0,
                "mask_breadth": 0,
                "mask_macro": 1,
                "mask_micro": 1,
            }
        )
    return rows


def _fake_p_mag(samples: list[dict]) -> dict[str, float]:
    """注入的 ``p_mag_oof``（跳过逐窗 R1，保持测试秒级）。"""
    return {sample["event_id"]: 0.4 for sample in samples}


def _make_fake_head_trainer(calls: list | None = None):
    """假头训练器：按行序给确定性概率，并记录收到的矩阵（用于特征等价/行过滤断言）。"""

    def trainer(
        x_train,
        y_train,
        x_valid,
        y_valid,
        x_test,
        *,
        feature_names,
        seed,
        calibrator="platt",
        head="",
        group="",
        window=0,
    ):
        if calls is not None:
            calls.append(
                {
                    "head": head,
                    "group": group,
                    "window": window,
                    "calibrator": calibrator,
                    "feature_names": list(feature_names),
                    "x_train": [list(row) for row in x_train],
                    "y_train": list(y_train),
                    "x_test": [list(row) for row in x_test],
                }
            )

        def pattern(count: int) -> list[float]:
            return [round(0.05 + 0.9 * ((i % 9) / 8.0), 6) for i in range(count)]

        return {
            "proba_valid": pattern(len(x_valid)),
            "proba_test": pattern(len(x_test)),
            "reason": "fake_ok",
        }

    return trainer


def test_a4_equals_a3_when_macro_micro_masked() -> None:
    """A4 在 macro/micro 全 mask 时与 A3 结构等价：多出的 5 列被训练段剪枝，指标完全一致。

    「全 mask」不得靠 0.5 占位（SPEC §3.2）：support/mask/tighten 这几列在训练段是常量
    （NaN 或单一值），必须整列剔除，于是 A4 保留列与 A3 完全相同。
    """
    samples = _ablation_samples(120)
    supports = _ablation_supports(samples)
    calls: list = []
    result = run_ablation(
        samples,
        supports,
        windows=2,
        groups=("A3", "A4"),
        dir_source="matrix",
        embargo_days=1,
        trainer=_make_fake_head_trainer(calls),
        p_mag_oof=_fake_p_mag(samples),
        min_train_events=20,
    )

    names_a3 = result["features"]["group_feature_names"]["A3"]
    names_a4 = result["features"]["group_feature_names"]["A4"]
    extra = ["support_macro", "mask_macro", "support_micro", "mask_micro", "tighten_mult_macro"]
    assert names_a4[: len(names_a3)] == names_a3
    assert names_a4[len(names_a3) :] == extra

    for window in result["metrics"]["by_window"]:
        a3 = window["groups"]["A3"]
        a4 = window["groups"]["A4"]
        assert set(extra) <= set(a4["dropped_columns"]), "全 mask 的宏观/微观列必须被剪掉"
        assert a4["features_n"] == a3["features_n"], "剪枝后 A4 保留列数应与 A3 相同"
        assert a4["bss"] == a3["bss"]
        assert a4["q_spearman"] == a3["q_spearman"]
        assert a4["coverage"] == a3["coverage"]

    mat_a3 = [c for c in calls if c["group"] == "A3" and c["head"] == "mag"][0]["x_train"]
    mat_a4 = [c for c in calls if c["group"] == "A4" and c["head"] == "mag"][0]["x_train"]
    assert len(mat_a3[0]) == len(mat_a4[0])
    assert mat_a3 == mat_a4
    assert result["verdict_flags"]["a4_vs_a3_bss_diff_pp"]["two_dim_only"] is True


def test_head_dir_excludes_zero_dir_proxy_rows() -> None:
    """``head_dir`` 只吃 ``dir_proxy≠0`` 的行；幅度头仍吃全部行。"""
    samples = _ablation_samples(120, zero_every=3)
    calls: list = []
    result = run_ablation(
        samples,
        _ablation_supports(samples),
        windows=2,
        groups=("A0",),
        dir_source="matrix",
        embargo_days=1,
        trainer=_make_fake_head_trainer(calls),
        p_mag_oof=_fake_p_mag(samples),
        min_train_events=20,
    )

    dir_calls = [c for c in calls if c["head"] == "dir"]
    mag_calls = [c for c in calls if c["head"] == "mag"]
    assert dir_calls and mag_calls
    for call in dir_calls:
        column = call["feature_names"].index("dir_proxy")
        assert call["x_train"], "方向头训练集不应为空"
        assert all(row[column] != 0 for row in call["x_train"]), "dir_proxy=0 的行必须被排除"
        assert all(row[column] != 0 for row in call["x_test"])
    mag_column = mag_calls[0]["feature_names"].index("dir_proxy")
    assert any(row[mag_column] == 0 for row in mag_calls[0]["x_train"]), "幅度头应保留零方向行"

    for window in result["metrics"]["by_window"]:
        stats = window["groups"]["A0"]
        assert stats["p0"] is not None and stats["p1"] is not None
        assert stats["dir_confirm_coverage"] is not None


def test_dir_head_suspended_when_dir_source_none() -> None:
    """``dir_source=none``（方向头挂起，2026-12-23 用户裁决）：不加方向代理列、不算 p0/p1。"""
    samples = _ablation_samples(120, zero_every=3)
    calls: list = []
    result = run_ablation(
        samples,
        _ablation_supports(samples),
        windows=2,
        groups=("A0", "A3"),
        dir_source="none",
        embargo_days=1,
        trainer=_make_fake_head_trainer(calls),
        p_mag_oof=_fake_p_mag(samples),
        min_train_events=20,
    )

    assert not [call for call in calls if call["head"] == "dir"], "方向头必须整组 skip"
    names = result["features"]["group_feature_names"]["A0"]
    assert "dir_proxy" not in names and "sem_dir_oof" not in names
    assert result["dir_source"] == "none"
    assert "dir_head_suspended" in result["degraded"]
    for window in result["metrics"]["by_window"]:
        stats = window["groups"]["A0"]
        assert stats["p0"] is None and stats["p1"] is None
        assert stats["dir_confirm_coverage"] is None
    assert "挂起" in result["verdict_flags"]["dir_head_p1_minus_p0"]["note"]


def _nearest_rank_p70(values: list[float]) -> float:
    """最近秩 p70（独立复算用，与实现口径无关的那部分由「窗 1 ≠ 整窗前 p70」保证）。"""
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(0.7 * (len(ordered) - 1))))]


def test_mag_threshold_estimated_on_train_segment_only() -> None:
    """逐窗 ``p70`` 阈值只在 train 段内估：高幅事件全落在后半段时，窗 1 阈值仍取低幅值。"""
    samples = _ablation_samples(120, returns=lambda index: 0.002 if index < 45 else 0.08)
    result = run_ablation(
        samples,
        _ablation_supports(samples),
        windows=2,
        groups=("A0",),
        dir_source="matrix",
        embargo_days=1,
        trainer=_make_fake_head_trainer(),
        p_mag_oof=_fake_p_mag(samples),
        min_train_events=20,
    )

    thresholds = result["label"]["threshold_by_window"]
    assert len(thresholds) == 2
    assert thresholds[0] == pytest.approx(0.002), "窗 1 train 段几乎全低幅，阈值不得被 test 抬高"
    assert thresholds[1] == pytest.approx(0.08), "窗 2 train 段已含足够多高幅事件"
    assert [window["mag_threshold"] for window in result["metrics"]["by_window"]] == thresholds

    # 独立复算：窗 1 阈值 == train 段 p70，且明显低于整窗 p70（整窗 p70 落在高幅区）
    slices = three_ring._window_slices(samples, three_ring._window_fractions(2))
    window_rows = slices[0]["rows"]
    split = three_ring.event_level_split(window_rows, embargo_days=1)
    train_abs = [abs(row["forward_return_24h"]) for row in split["train"]]
    assert _nearest_rank_p70(train_abs) == pytest.approx(0.002)
    assert thresholds[0] == pytest.approx(_nearest_rank_p70(train_abs))
    all_abs = [abs(row["forward_return_24h"]) for row in window_rows]
    assert _nearest_rank_p70(all_abs) == pytest.approx(0.08), "整窗 p70 会落到高幅区"
    assert thresholds[0] < _nearest_rank_p70(all_abs)


def test_r1ref_features_exclude_p_mag_and_match_a0_test_rows() -> None:
    """``R1REF``（对齐 sanity 参照组）只吃 ``FEATURE_NAMES``，评估行与 A0 完全同一批。

    背景：A0 每窗整行剔除 ``dropped_no_pmag``，test 行集合与登记基线不同，故 sanity 主判据
    改用 ``R1REF``——特征不含 ``p_mag_oof``/support/方向列，但 train/valid/test 行集合与 A0
    **同一份 mask**（同一批行、同一顺序），才算「同一批 test 行上的 R1」。
    """
    samples = _ablation_samples(120, zero_every=3)
    calls: list = []
    result = run_ablation(
        samples,
        _ablation_supports(samples),
        windows=2,
        groups=("R1REF", "A0"),
        dir_source="none",
        embargo_days=1,
        trainer=_make_fake_head_trainer(calls),
        p_mag_oof=_fake_p_mag(samples),
        min_train_events=20,
    )

    r1ref_names = result["features"]["group_feature_names"]["R1REF"]
    assert r1ref_names == list(three_ring.FEATURE_NAMES)
    assert "p_mag_oof" not in r1ref_names
    assert not [name for name in r1ref_names if name.startswith(("support_", "mask_", "tighten_"))]
    assert "dir_proxy" not in r1ref_names

    mag_calls = {(call["group"], call["window"]): call for call in calls if call["head"] == "mag"}
    assert len(mag_calls) == 4, "2 窗 × 2 组，每组幅度头只调一次"
    for window in (1, 2):
        ref_call = mag_calls[("R1REF", window)]
        a0_call = mag_calls[("A0", window)]
        assert "p_mag_oof" in a0_call["feature_names"]
        index = [a0_call["feature_names"].index(name) for name in ref_call["feature_names"]]
        projected_test = [[row[position] for position in index] for row in a0_call["x_test"]]
        projected_train = [[row[position] for position in index] for row in a0_call["x_train"]]
        assert ref_call["x_test"] == projected_test, "R1REF.test 行必须与 A0.test 行同一批同一序"
        assert ref_call["x_train"] == projected_train
        assert ref_call["y_train"] == a0_call["y_train"], "同一批 train 行 → 同一批标签"

    assert result["sanity"]["mode"] == "aligned_r1ref"
    assert result["sanity"]["reference_group"] == "R1REF"
    for row in result["sanity"]["by_window"]:
        alignment = row["row_alignment"]
        assert alignment["n_test"] == len(mag_calls[("R1REF", row["window"])]["x_test"])
        assert alignment["baseline_n_test"] == three_ring._baseline_n_test(row["window"])
        assert set(row) >= {"r1ref_bss", "baseline_bss", "delta_pp", "pass", "a0_minus_r1ref_pp"}


def test_calibrator_is_passed_through_to_heads() -> None:
    """``calibrator`` 必须透传到每一次头训练（默认 platt，与 1400d 基准同口径）。"""
    samples = _ablation_samples(120)
    calls: list = []

    default_run = run_ablation(
        samples,
        _ablation_supports(samples),
        windows=2,
        groups=("A0",),
        dir_source="none",
        embargo_days=1,
        trainer=_make_fake_head_trainer(calls),
        p_mag_oof=_fake_p_mag(samples),
        min_train_events=20,
    )
    assert default_run["calibrator"] == "platt", "默认校准器必须是 platt（R1 基准口径）"
    assert [call["calibrator"] for call in calls] == ["platt", "platt"]
    assert all(
        window["diagnostics"]["calibration"]["kind"] == "platt"
        for window in default_run["metrics"]["by_window"]
    )

    calls.clear()
    isotonic_run = run_ablation(
        samples,
        _ablation_supports(samples),
        windows=2,
        groups=("A0",),
        dir_source="none",
        embargo_days=1,
        trainer=_make_fake_head_trainer(calls),
        p_mag_oof=_fake_p_mag(samples),
        min_train_events=20,
        calibrator="isotonic",
    )
    assert isotonic_run["calibrator"] == "isotonic"
    assert {call["calibrator"] for call in calls} == {"isotonic"}

    with pytest.raises(ValueError, match="invalid_calibrator"):
        run_ablation(
            samples,
            _ablation_supports(samples),
            windows=2,
            groups=("A0",),
            dir_source="none",
            embargo_days=1,
            trainer=_make_fake_head_trainer(),
            p_mag_oof=_fake_p_mag(samples),
            min_train_events=20,
            calibrator="spline",
        )
