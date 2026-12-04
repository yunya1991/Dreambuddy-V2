"""P1 RED: Shared + Specialists 残差 MoE（SPEC-DimensionMoE-20261203 §3）."""

from __future__ import annotations

import numpy as np
import pytest

torch = pytest.importorskip("torch")


DIMS = {"C1": [0, 1, 2], "C2": [3, 4], "news": [5]}


def _build(routing="shared+learned"):
    from dreambuddy_evolution.core.neural_sde_model import (
        _DimensionMoEDriftNet,
        _MoEDriftNet,
    )

    shared = _MoEDriftNet(
        n_experts=3,
        hidden_dim=16,
        sig_dim=5,
        routing="soft",
        use_cross_attention=True,
        exogenous_factor_dim=6,
        cross_attn_dim=16,
        cross_attn_heads=4,
    )
    net = _DimensionMoEDriftNet(
        shared_net=shared,
        dimension_factors=DIMS,
        n_regimes=3,
        hidden_dim=16,
        cross_attn_dim=16,
        cross_attn_heads=4,
        routing=routing,
    )
    net.eval()
    return net


def _activate_specialists(net):
    with torch.no_grad():
        for specialist in net.specialists:
            torch.nn.init.normal_(specialist.net[-1].weight, mean=0.0, std=0.1)
            torch.nn.init.normal_(specialist.net[-1].bias, mean=0.0, std=0.1)


def _inputs(batch=4):
    torch.manual_seed(7)
    y = torch.randn(batch, 1)
    log_sig = torch.randn(batch, 5)
    regime = torch.zeros(batch, 3)
    regime[:, 1] = 1.0
    factors = torch.randn(batch, 6, 1)
    return y, log_sig, regime, factors


def test_zero_init_is_exactly_shared_only():
    net = _build()
    y, log_sig, regime, factors = _inputs()
    with torch.no_grad():
        expected = net.shared_net(torch.tensor(0.0), y, log_sig, regime, None, None, factors)
        actual = net(torch.tensor(0.0), y, log_sig, regime, None, None, factors)
    assert torch.equal(actual, expected)
    for specialist in net.specialists:
        assert torch.count_nonzero(specialist.net[-1].weight) == 0
        assert torch.count_nonzero(specialist.net[-1].bias) == 0


def test_specialist_receives_only_its_dimension_factors():
    net = _build(routing="shared+equal")
    _activate_specialists(net)
    y, log_sig, regime, factors = _inputs()
    with torch.no_grad():
        net(torch.tensor(0.0), y, log_sig, regime, None, None, factors)
        before = net._last_specialist_drifts.detach().clone()
        changed = factors.clone()
        changed[:, 3:] = 100.0  # C1 只读 [0,1,2]，其他维度变化不得影响 C1
        net(torch.tensor(0.0), y, log_sig, regime, None, None, changed)
        after = net._last_specialist_drifts.detach().clone()
    assert net.specialists[0].cross_attn.last_attn_weights.shape[-1] == len(DIMS["C1"])
    assert torch.allclose(before[:, 0], after[:, 0], atol=1e-6)
    assert not torch.allclose(before[:, 1], after[:, 1], atol=1e-6)


def test_availability_mask_and_total_fallback():
    net = _build(routing="shared+equal")
    _activate_specialists(net)
    y, log_sig, regime, factors = _inputs()
    availability = torch.tensor(
        [[1.0, 0.0, 1.0], [0.0, 0.0, 0.0], [1.0, 1.0, 1.0], [0.0, 1.0, 0.0]]
    )
    with torch.no_grad():
        expected = net.shared_net(torch.tensor(0.0), y, log_sig, regime, None, None, factors)
        actual = net(
            torch.tensor(0.0),
            y,
            log_sig,
            regime,
            None,
            None,
            factors,
            dimension_availability=availability,
        )
    weights = net._last_dimension_weights
    assert weights[0, 1] == 0
    assert torch.allclose(weights[0], torch.tensor([0.5, 0.0, 0.5]))
    assert torch.count_nonzero(weights[1]) == 0
    assert torch.equal(actual[1], expected[1])


def test_disabled_dimension_supports_ablation():
    net = _build(routing="shared+equal")
    net.disabled_dimensions = {"C2"}
    y, log_sig, regime, factors = _inputs()
    with torch.no_grad():
        net(torch.tensor(0.0), y, log_sig, regime, None, None, factors)
    assert torch.count_nonzero(net._last_dimension_weights[:, 1]) == 0
    assert torch.allclose(net._last_dimension_weights.sum(dim=-1), torch.ones(4))


def test_auxiliary_losses_are_finite_nonnegative_and_differentiable():
    from dreambuddy_evolution.core.neural_sde_model import (
        dimension_moe_auxiliary_losses,
    )

    weights = torch.tensor([[0.5, 0.5], [0.5, 0.5], [0.5, 0.5], [0.5, 0.5]], requires_grad=True)
    # 两专家完全相关，diversity 应接近 1；其余损失非负。
    drifts = torch.tensor([[0.0, 0.0], [1.0, 1.0], [2.0, 2.0], [3.0, 3.0]], requires_grad=True)
    losses = dimension_moe_auxiliary_losses(weights, drifts)
    assert set(losses) == {
        "balance",
        "diversity",
        "sparse",
        "residual_l2",
        "concentration",
        "entropy",
    }
    assert all(torch.isfinite(v) and v.item() >= 0 for v in losses.values())
    assert losses["diversity"].item() == pytest.approx(1.0, abs=1e-4)
    sum(losses.values()).backward()
    assert weights.grad is not None
    assert drifts.grad is not None


def test_shared_only_ignores_nonzero_residuals():
    net = _build(routing="shared-only")
    _activate_specialists(net)
    y, log_sig, regime, factors = _inputs()
    with torch.no_grad():
        expected = net.shared_net(torch.tensor(0.0), y, log_sig, regime, None, None, factors)
        actual = net(torch.tensor(0.0), y, log_sig, regime, None, None, factors)
    assert torch.equal(actual, expected)


def test_checkpoint_round_trip_restores_dimension_moe(tmp_path):
    from dreambuddy_evolution.core.neural_sde_model import (
        NeuralSDEModel,
        _DimensionMoEDriftNet,
    )

    kwargs = {
        "device": "cpu",
        "n_regimes": 3,
        "use_moe": True,
        "moe_routing": "soft",
        "sig_dim": 5,
        "hidden_dim": 16,
        "use_cross_attention": True,
        "exogenous_factor_dim": 6,
        "cross_attn_dim": 16,
        "cross_attn_heads": 4,
    }
    model = NeuralSDEModel(**kwargs)
    model.enable_dimension_moe(DIMS)
    model._activated = True
    path = tmp_path / "dimension_moe.pt"
    model.save(str(path))

    loaded = NeuralSDEModel(**kwargs)
    assert loaded.load(str(path))
    assert loaded.use_dimension_moe is True
    assert loaded.dimension_factor_indices == DIMS
    assert isinstance(loaded.drift_net, _DimensionMoEDriftNet)
    y, log_sig, regime, factors = _inputs()
    model.drift_net.eval()
    with torch.no_grad():
        expected = model.drift_net(torch.tensor(0.0), y, log_sig, regime, None, None, factors)
        actual = loaded.drift_net(torch.tensor(0.0), y, log_sig, regime, None, None, factors)
    assert torch.allclose(actual, expected)


def test_online_trainer_combines_dimension_auxiliary_losses():
    from types import SimpleNamespace

    from dreambuddy_evolution.core.neural_sde_model import (
        dimension_moe_auxiliary_losses,
    )
    from dreambuddy_evolution.core.online_trainer import NeuralSDEOnlineTrainer

    net = _build()
    weights = torch.tensor([[0.7, 0.2, 0.1], [0.2, 0.5, 0.3]], requires_grad=True)
    drifts = torch.tensor([[0.0, 1.0, 2.0], [1.0, 0.0, -1.0]], requires_grad=True)
    net._last_dimension_weights = weights
    net._last_specialist_drifts = drifts
    trainer = NeuralSDEOnlineTrainer.__new__(NeuralSDEOnlineTrainer)
    trainer.model = SimpleNamespace(drift_net=net)
    trainer.balance_loss_weight = 0.1
    trainer.diversity_loss_weight = 0.2
    trainer.sparsity_loss_weight = 0.3
    trainer.residual_l2_weight = 0.0
    trainer.concentration_loss_weight = 0.0

    loss = trainer._dimension_moe_regularization()
    raw = dimension_moe_auxiliary_losses(weights, drifts)
    expected = 0.1 * raw["balance"] + 0.2 * raw["diversity"] + 0.3 * raw["sparse"]
    assert torch.allclose(loss, expected)
    assert set(trainer._last_dimension_moe_losses) == {
        "balance",
        "diversity",
        "sparse",
        "residual_l2",
        "concentration",
        "entropy",
    }
    trainer.residual_l2_weight = 0.4
    loss_with_penalty = trainer._dimension_moe_regularization()
    assert torch.allclose(loss_with_penalty, expected + 0.4 * raw["residual_l2"])
    trainer.concentration_loss_weight = 0.5
    loss_with_concentration = trainer._dimension_moe_regularization()
    assert torch.allclose(
        loss_with_concentration,
        expected + 0.4 * raw["residual_l2"] + 0.5 * raw["concentration"],
    )


def test_oos_dimension_routing_preserves_soft_shared_baseline():
    from types import SimpleNamespace

    from dreambuddy_evolution.scripts.oos_router_ab import _configure_routing

    model = SimpleNamespace(drift_net=_build(), moe_routing="shared+learned")
    _configure_routing(model, "shared+learned")
    assert model.drift_net.routing == "shared+learned"
    assert model.drift_net.shared_net.routing == "soft"
    _configure_routing(model, "shared-only")
    assert model.drift_net.routing == "shared-only"
    assert model.drift_net.shared_net.routing == "soft"


def test_oos_common_random_numbers_reproduce_per_origin_noise():
    from dreambuddy_evolution.scripts.oos_router_ab import _set_forecast_seed

    _set_forecast_seed(123, 41)
    first = torch.randn(4)
    _set_forecast_seed(123, 41)
    second = torch.randn(4)
    _set_forecast_seed(123, 42)
    other_origin = torch.randn(4)
    assert torch.equal(first, second)
    assert not torch.equal(first, other_origin)


def _small_dimension_model():
    from dreambuddy_evolution.core.neural_sde_model import NeuralSDEModel

    model = NeuralSDEModel(
        device="cpu",
        n_regimes=3,
        use_moe=True,
        moe_routing="soft",
        sig_dim=5,
        hidden_dim=16,
        use_cross_attention=True,
        exogenous_factor_dim=6,
        cross_attn_dim=16,
        cross_attn_heads=4,
    )
    model.enable_dimension_moe(DIMS)
    return model


def test_p1_prepare_data_preserves_shared_normalization():
    from dreambuddy_evolution.core.neural_sde_model import NeuralSDETrainer

    model = _small_dimension_model()
    model._price_mean = 123.0
    model._price_std = 4.5
    model._log_sig_mean = np.linspace(-0.5, 0.5, 5)
    model._log_sig_std = np.linspace(1.0, 2.0, 5)
    expected_mean = model._log_sig_mean.copy()
    expected_std = model._log_sig_std.copy()
    trainer = NeuralSDETrainer(model, seq_len=16, horizon=5)
    closes = np.linspace(100.0, 200.0, 100)
    factors = np.random.default_rng(7).normal(size=(100, 6))
    windows = trainer.prepare_data(
        closes, max_windows=10, regime_balance="natural", exogenous_factors=factors
    )
    assert len(windows) == 10
    assert model._price_mean == 123.0
    assert model._price_std == 4.5
    np.testing.assert_array_equal(model._log_sig_mean, expected_mean)
    np.testing.assert_array_equal(model._log_sig_std, expected_std)


def test_p1_optimizer_excludes_shared_and_diffusion_parameters():
    from dreambuddy_evolution.core.online_trainer import NeuralSDEOnlineTrainer

    model = _small_dimension_model()
    trainer = NeuralSDEOnlineTrainer(model)
    params = trainer._fine_tune_parameters()
    expected = list(model.drift_net.specialists.parameters()) + list(
        model.drift_net.gate.parameters()
    )
    assert {id(p) for p in params} == {id(p) for p in expected}
    shared = {id(p) for p in model.drift_net.shared_net.parameters()}
    diffusion = {id(p) for p in model.diffusion_net.parameters()}
    assert not ({id(p) for p in params} & (shared | diffusion))


def test_factor_normalization_is_shared_and_constant_safe():
    from dreambuddy_evolution.core.exogenous_data_bridge import (
        normalize_cross_attention_factors,
    )

    raw = np.array([[1.0, 10.0, 7.0], [3.0, 20.0, 7.0], [5.0, 30.0, 7.0]])
    normalized = normalize_cross_attention_factors(raw)
    np.testing.assert_allclose(normalized.mean(axis=0), np.zeros(3), atol=1e-12)
    np.testing.assert_allclose(normalized[:, 0], [-np.sqrt(1.5), 0.0, np.sqrt(1.5)])
    np.testing.assert_array_equal(normalized[:, 2], np.zeros(3))


def test_governance_can_forward_full_p1_ablation_gate():
    from dreambuddy_evolution.core.model_governance import _build_args

    args = _build_args("online.pt", "candidate.pt", 60, "/tmp/report.json", ablate=True)
    assert args.ablate is True
    assert args.gate_candidate == "candidate.pt"


def test_factor_normalization_fit_rows_zeroes_constant_columns():
    from dreambuddy_evolution.core.exogenous_data_bridge import (
        normalize_cross_attention_factors,
    )

    raw = np.zeros((6, 2))
    raw[3:, 0] = [1.0, 2.0, 3.0]  # 仅在测试段出现，训练段恒为 0
    raw[:, 1] = np.arange(6.0)
    normalized = normalize_cross_attention_factors(raw, fit_rows=np.arange(0, 3))
    np.testing.assert_array_equal(normalized[:, 0], np.zeros(6))
    assert normalized[:, 1].std() > 0


def test_dimension_availability_uses_raw_values_before_normalization():
    from dreambuddy_evolution.core.exogenous_data_bridge import (
        cross_attention_dimension_availability,
    )

    raw = np.zeros((5, 2))
    raw[:, 0] = [1.0, 2.0, 3.0, 4.0, 5.0]
    raw[:, 1] = [5.0, 6.0, 0.0, 7.0, 8.0]  # 第 3 行缺失
    mapping = {"D1": [0], "D2": [1]}
    availability = cross_attention_dimension_availability(raw, mapping)
    np.testing.assert_array_equal(availability[:, 0], np.ones(5))
    np.testing.assert_array_equal(availability[:, 1], [1.0, 1.0, 0.0, 1.0, 1.0])


def _trading_utility_loss():
    from dreambuddy_evolution.core.online_trainer import trading_utility_loss

    return trading_utility_loss


def test_trading_utility_is_zero_for_flat_position():
    """预测路径恒定 → 仓位恒 0 → 效用 0，且对路径可微。"""
    loss_fn = _trading_utility_loss()
    torch.manual_seed(11)
    s0 = torch.zeros(3, 1)
    path = torch.zeros(3, 20, requires_grad=True)
    targets = torch.randn(3, 20) * 0.1
    loss = loss_fn(path, targets, s0, turnover_weight=0.1, drawdown_weight=0.05)
    assert torch.isfinite(loss)
    assert abs(float(loss.detach())) < 1e-6
    loss.backward()
    assert path.grad is not None


def test_trading_utility_rewards_one_way_market():
    """预测与实现同向上涨 → 正效用（损失为负）；反向 → 负效用。"""
    loss_fn = _trading_utility_loss()
    s0 = torch.zeros(2, 1)
    trend = torch.linspace(0.0, 0.2, 20)
    targets = trend.repeat(2, 1)
    aligned = trend.repeat(2, 1).clone().requires_grad_(True)
    opposed = (-trend).repeat(2, 1).clone().requires_grad_(True)
    aligned_loss = loss_fn(aligned, targets, s0, turnover_weight=0.0, drawdown_weight=0.0)
    opposed_loss = loss_fn(opposed, targets, s0, turnover_weight=0.0, drawdown_weight=0.0)
    assert float(aligned_loss.detach()) < 0
    assert float(opposed_loss.detach()) > 0


def test_trading_utility_penalizes_turnover_under_flat_market():
    """震荡预测 + 零实现收益 → 换手惩罚使效用下降（损失上升）。"""
    loss_fn = _trading_utility_loss()
    s0 = torch.zeros(2, 1)
    oscillation = torch.tensor([0.1, -0.1] * 10).repeat(2, 1)
    targets = torch.zeros(2, 20)
    without_penalty = loss_fn(oscillation, targets, s0, turnover_weight=0.0, drawdown_weight=0.0)
    with_penalty = loss_fn(oscillation, targets, s0, turnover_weight=0.5, drawdown_weight=0.0)
    assert abs(float(without_penalty)) < 1e-6
    assert float(with_penalty) > float(without_penalty)
