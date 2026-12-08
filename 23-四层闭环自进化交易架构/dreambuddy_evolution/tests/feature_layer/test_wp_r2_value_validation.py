"""WP-R2B：分类价值验证统计协议测试（不读取真实关联结果）。"""

import numpy as np

from dreambuddy_evolution.feature_layer.processing_registry import ProcessingSpec

DAY = 86400


def _spec(role="state", delta_min=0.10):
    return ProcessingSpec(
        factor_name="synthetic",
        transform_type="none",
        feature_role=role,
        leader_asset="BTC",
        primary_endpoint=(
            "btc_trailing_1d_log_return" if role == "state" else "btc_forward_7d_log_return"
        ),
        delta_min=delta_min,
        lag_max_days=10,
        rationale="合成测试",
    )


def _record(**overrides):
    rec = {
        "factor_name": "synthetic",
        "feature_role": "state",
        "primary_endpoint": "btc_trailing_1d_log_return",
        "n": 500,
        "ic": 0.20,
        "p": 0.01,
        "q": 0.03,
        "mde": 0.05,
        "fold_ics": [0.15, 0.18, 0.22],
        "fold_ns": [60, 60, 60],
        "roughness_ratio": 0.8,
        "lag_days": 9.5,
    }
    rec.update(overrides)
    return rec


def test_bh_fdr_golden_values():
    from dreambuddy_evolution.feature_layer import value_validation as V

    q = V.bh_fdr([0.01, 0.02, 0.5])
    np.testing.assert_allclose(q, [0.03, 0.03, 0.5])


def test_conservative_price_endpoints_exclude_feature_origin():
    from dreambuddy_evolution.feature_layer import value_validation as V

    eods = [1700000000 - 1700000000 % DAY + i * DAY + DAY - 1 for i in range(12)]
    closes = np.arange(100.0, 112.0)
    trailing = V.endpoint_values("btc_trailing_1d_log_return", eods, closes)
    forward = V.endpoint_values("btc_forward_1d_log_return", eods, closes)
    # 决策点 i=3：状态只使用到 i-1=2；前瞻从 i+1=4 开始。
    assert trailing[3] == np.log(closes[2] / closes[1])
    assert forward[3] == np.log(closes[5] / closes[4])


def test_null_block_bootstrap_breaks_pairing_and_reports_mde():
    from dreambuddy_evolution.feature_layer import value_validation as V

    x = np.arange(300.0)
    y = x.copy()
    result = V.block_bootstrap_null(x, y, boot=200, block=20, seed=42)
    assert result["p"] <= 0.02
    assert result["mde"] > 0.0
    assert result["n"] == 300


def test_state_and_forward_classification_use_role_specific_success_labels():
    from dreambuddy_evolution.feature_layer import value_validation as V

    state = V.finalize_statuses([_record()], [_spec("state")])[0]
    forward = V.finalize_statuses([_record()], [_spec("forward")])[0]
    assert state["value_validation_status"] == "state_validated"
    assert forward["value_validation_status"] == "forward_validated_historical"


def test_underpowered_association_is_insufficient_not_rejected():
    from dreambuddy_evolution.feature_layer import value_validation as V

    rec = V.finalize_statuses([_record(mde=0.20, p=0.80, ic=0.01)], [_spec()])[0]
    assert rec["value_validation_status"] == "insufficient"
    assert rec["reason"] == "mde_above_delta_min"


def test_well_powered_null_result_is_value_rejected():
    from dreambuddy_evolution.feature_layer import value_validation as V

    rec = V.finalize_statuses([_record(ic=0.01, p=0.80, fold_ics=[0.01, 0.02, 0.0])], [_spec()])[0]
    assert rec["value_validation_status"] == "value_rejected"


def test_fold_sign_and_state_quality_are_hard_gates():
    from dreambuddy_evolution.feature_layer import value_validation as V

    unstable = V.finalize_statuses([_record(fold_ics=[0.15, -0.18, -0.22])], [_spec()])[0]
    noisy = V.finalize_statuses([_record(roughness_ratio=1.1)], [_spec()])[0]
    assert unstable["value_validation_status"] == "value_rejected"
    assert unstable["reason"] == "fold_sign_unstable"
    assert noisy["value_validation_status"] == "value_rejected"
    assert noisy["reason"] == "state_quality_failed"


def test_report_discloses_pass_fail_and_insufficient_results():
    from dreambuddy_evolution.feature_layer import value_validation as V

    records = [
        _record(factor_name="pass_factor", value_validation_status="state_validated", reason=""),
        _record(
            factor_name="fail_factor",
            value_validation_status="value_rejected",
            reason="primary_endpoint_fdr",
        ),
        _record(
            factor_name="short_factor",
            value_validation_status="insufficient",
            reason="mde_above_delta_min",
        ),
    ]
    text = V.render_markdown(
        {
            "protocol": {
                "r2a_commit": "abc",
                "processing_registry_hash": "hash",
                "bootstrap": {"replicates": 1000, "block": 20, "seed": 42},
            },
            "price": {"n_days": 3},
            "results": records,
        }
    )
    assert "pass_factor" in text and "fail_factor" in text and "short_factor" in text
    assert "state_validated" in text and "value_rejected" in text and "insufficient" in text
    assert "不构成交易或生产评分依据" in text
    assert "short_factor：显著关联仍未满足预注册功效门槛" in text
