"""路线②③：门控监督损失 + transition 增强输入 训练侧测试."""

from __future__ import annotations

import numpy as np
import pytest

torch = pytest.importorskip("torch")

from dreambuddy_evolution.core.neural_sde_model import (  # noqa: E402
    NeuralSDEModel,
    NeuralSDETrainer,
)


def _tiny_closes(n=1200):
    np.random.seed(42)
    return 100 * np.exp(np.cumsum(np.random.randn(n) * 0.02))


def test_gating_loss_runs_and_caches_router_logits():
    """soft + 门控损失训练应可运行，且 router logits 被缓存."""
    model = NeuralSDEModel(
        device="cpu", n_regimes=3, use_moe=True, moe_routing="soft", use_transition=True
    )
    assert model.n_transition == 3  # use_transition → n_transition = n_regimes
    trainer = NeuralSDETrainer(model, seq_len=16, horizon=5, batch_size=16, gating_loss_weight=0.5)
    closes = _tiny_closes(1200)
    regime_labels = np.random.randint(0, 3, size=len(closes))
    report = trainer.train(closes, epochs=2, regime_labels=regime_labels, regime_balance="natural")
    assert report["status"] == "ok"
    assert np.isfinite(report["final_loss"])
    assert getattr(model.drift_net, "_last_router_logits", None) is not None


def test_gating_loss_zero_weight_backward_compatible():
    """gating_loss_weight=0（默认）保持旧行为，可正常训练."""
    model = NeuralSDEModel(device="cpu", n_regimes=3, use_moe=True, moe_routing="hard")
    trainer = NeuralSDETrainer(model, seq_len=16, horizon=5, batch_size=16)
    closes = _tiny_closes(1200)
    regime_labels = np.random.randint(0, 3, size=len(closes))
    report = trainer.train(closes, epochs=1, regime_labels=regime_labels, regime_balance="natural")
    assert report["status"] == "ok"
