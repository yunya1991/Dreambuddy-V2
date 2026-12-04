"""P1 反塌缩：门控熵正则 + 训练期可用性掩码透传.

背景（SPEC §8.4 C5）：候选门控权重塌缩到 `[0.97,0.01,0.008,0.008]`，
balance/concentration 损失不足以阻止 winner-take-all；同时 fine_tune 从未把
原始可用性掩码传给 drift_net，缺失维度被归一化后的常数偏移伪装成"有观测"。
"""

from __future__ import annotations

import numpy as np
import pytest

torch = pytest.importorskip("torch")


def test_auxiliary_losses_expose_entropy_and_reward_uniform_routing():
    """均匀路由的门控熵必须高于塌缩路由；否则熵正则无梯度可用."""
    from dreambuddy_evolution.core.neural_sde_model import (
        dimension_moe_auxiliary_losses,
    )

    torch.manual_seed(0)
    drifts = torch.randn(8, 4) * torch.tensor([1.0, 2.0, 3.0, 4.0])
    uniform = torch.full((8, 4), 0.25)
    collapsed = torch.tensor([[0.97, 0.01, 0.01, 0.01]] * 8)

    losses_uniform = dimension_moe_auxiliary_losses(uniform, drifts)
    losses_collapsed = dimension_moe_auxiliary_losses(collapsed, drifts)

    assert "entropy" in losses_uniform
    assert float(losses_uniform["entropy"]) > float(losses_collapsed["entropy"])


def test_fine_tune_passes_dimension_availability_mask(monkeypatch):
    """fine_tune(dimension_availability=...) 必须让 drift_net 看到原始掩码."""
    from dreambuddy_evolution.core.neural_sde_model import NeuralSDEModel
    from dreambuddy_evolution.core.online_trainer import NeuralSDEOnlineTrainer

    model = NeuralSDEModel(device="cpu", n_regimes=3)
    model._activated = True
    model._sample_count = 5000

    seen: list[np.ndarray] = []
    original_f = model.f

    def _capture_f(t, y):
        if model._current_dimension_availability is not None:
            seen.append(model._current_dimension_availability.detach().cpu().numpy().copy())
        return original_f(t, y)

    monkeypatch.setattr(model, "f", _capture_f)

    closes = np.cumsum(np.random.randn(2000)) + 50000.0
    regimes = np.zeros(2000, dtype=int)
    trainer = NeuralSDEOnlineTrainer(base_model=model, fine_tune_lr=1e-5)
    report = trainer.fine_tune(
        closes,
        regime_labels=regimes,
        epochs=1,
        dimension_availability=np.array([1.0, 0.0, 1.0]),
    )

    assert report["status"] == "ok"
    assert seen, "fine_tune 未把可用性掩码传入 drift_net"
    assert np.allclose(seen[0][0], np.array([1.0, 0.0, 1.0]))
    assert model._current_dimension_availability is None
