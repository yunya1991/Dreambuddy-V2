"""P0.1 NeuralSDEOnlineTrainer: 在线学习 / 滚动重训.

解决 T7 OOS 根因 1: 数据分布漂移 (2024 与 2017-2023 分布不同).

策略: 在线 fine-tune (低 lr) + 定期 full retrain + EWC 防遗忘.

EWC (Elastic Weight Consolidation):
  - 在 fine-tune 前, 用旧数据计算 Fisher 信息矩阵 F 和最优参数 θ*
  - fine-tune 时, 总 loss = task_loss + (ewc_lambda/2) * Σ F_i * (θ_i - θ*_i)^2
  - 防止灾难性遗忘: 对旧任务重要的权重 (高 F) 受到更强保护
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Optional

import numpy as np

from .neural_sde_model import NeuralSDEModel, NeuralSDETrainer

logger = logging.getLogger(__name__)


def trading_utility_loss(
    path: Any,
    targets: Any,
    s0: Any,
    temperature: float = 2.0,
    turnover_weight: float = 0.1,
    drawdown_weight: float = 0.05,
    eps: float = 1e-6,
):
    """可微交易效用损失（返回负效用，越小越好）.

    把路径 MSE 目标替换为「软仓位 × 实现收益 - 换手惩罚 - 回撤惩罚」：

      r_pred_t = path_t - s0          (归一化价格差, 与真实收益成正比)
      pos_t    = tanh(temperature * r_pred_t / scale)
      utility  = mean(pos_t * Δr_real_t)
                 - turnover_weight * mean(|pos_t - pos_{t-1}|)
                 - drawdown_weight * mean(max_drawdown(cum_pnl))

    path/targets 均为模型内部归一化价格（同一仿射变换），差值保留真实收益
    的符号与相对幅度，可直接用于仓位决策；targets/s0 会被 detach。

    Args:
        path: (B, H) 预测价格路径（需要梯度）
        targets: (B, H) 实现价格（无梯度）
        s0: (B, 1) 路径起点价格
        temperature: 仓位映射斜率
        turnover_weight: 换手惩罚权重
        drawdown_weight: 回撤惩罚权重
        eps: 数值下限

    Returns:
        scalar tensor（负效用；零仓位/零收益时为 0）
    """
    import torch

    path = torch.as_tensor(path)
    targets = torch.as_tensor(targets, dtype=path.dtype).detach()
    s0 = torch.as_tensor(s0, dtype=path.dtype).detach()
    if path.size(1) < 2:
        return path.sum() * 0.0

    r_pred = path - s0
    r_real = targets - s0
    scale = r_pred.detach().abs().mean().clamp_min(eps)
    positions = torch.tanh(float(temperature) * r_pred / scale)

    step_positions = positions[:, 1:]
    step_real = torch.diff(r_real, dim=1)
    pnl = step_positions * step_real

    turnover = (positions[:, 1:] - positions[:, :-1]).abs().mean()
    cumulative_pnl = torch.cumsum(pnl, dim=1)
    running_max = torch.cummax(cumulative_pnl, dim=1).values
    drawdown = (running_max - cumulative_pnl).clamp_min(0.0)
    drawdown_penalty = drawdown.max(dim=1).values.mean()

    utility = (
        pnl.mean() - float(turnover_weight) * turnover - float(drawdown_weight) * drawdown_penalty
    )
    return -utility


class NeuralSDEOnlineTrainer:
    """Neural SDE 在线学习器.

    混合策略: 在线 fine-tune (低 lr) + 定期 full retrain (每季度) + EWC 防遗忘.

    Args:
        base_model: 已训练的 NeuralSDEModel
        fine_tune_lr: fine-tune 学习率 (默认 1e-5, 比训练 lr 小 10x)
        rolling_window: 滑动训练窗口大小 (默认 2y = 24*365*2 points)
        ewc_lambda: EWC 正则化强度 (默认 1000.0)
        retrain_interval_days: full retrain 间隔天数 (默认 90 = 每季度)
    """

    def __init__(
        self,
        base_model: NeuralSDEModel,
        fine_tune_lr: float = 1e-5,
        rolling_window: int = 24 * 365 * 2,
        ewc_lambda: float = 1000.0,
        retrain_interval_days: int = 90,
        gating_loss_weight: float = 0.0,
        balance_loss_weight: float = 0.0,
        diversity_loss_weight: float = 0.0,
        sparsity_loss_weight: float = 0.0,
        residual_l2_weight: float = 0.0,
        concentration_loss_weight: float = 0.0,
        entropy_loss_weight: float = 0.0,
        val_split: float = 0.0,
        patience: int = 0,
        utility_loss_weight: float = 0.0,
        utility_temperature: float = 2.0,
        utility_turnover_weight: float = 0.1,
        utility_drawdown_weight: float = 0.05,
    ):
        self.model = base_model
        self.fine_tune_lr = float(fine_tune_lr)
        self.rolling_window = int(rolling_window)
        self.ewc_lambda = float(ewc_lambda)
        self.retrain_interval_days = int(retrain_interval_days)
        # 路线②：增量微调时的门控监督损失权重（CE router→regime，默认 0 向后兼容）
        self.gating_loss_weight = float(gating_loss_weight)
        self.balance_loss_weight = float(balance_loss_weight)
        self.diversity_loss_weight = float(diversity_loss_weight)
        self.sparsity_loss_weight = float(sparsity_loss_weight)
        # P1.1: 残差幅度约束与验证集早停（防止残差专家拟合单条已实现路径）
        self.residual_l2_weight = float(residual_l2_weight)
        self.concentration_loss_weight = float(concentration_loss_weight)
        # P1 反塌缩：门控熵加成（越大越均匀，负号入损失）
        self.entropy_loss_weight = float(entropy_loss_weight)
        self.val_split = float(val_split)
        self.patience = int(patience)
        # P2: 交易效用微调（软仓位 × 实现收益 - 换手 - 回撤，默认 0 = 纯 MSE）
        self.utility_loss_weight = float(utility_loss_weight)
        self.utility_temperature = float(utility_temperature)
        self.utility_turnover_weight = float(utility_turnover_weight)
        self.utility_drawdown_weight = float(utility_drawdown_weight)
        self._last_dimension_moe_losses: dict[str, float] = {}

        # EWC 状态: Fisher 信息和最优参数 (full retrain 后更新)
        self._fisher: dict[str, Any] = {}
        self._optimal_params: dict[str, Any] = {}
        # 上次 full retrain 的权重备份 (FAIL-OPEN 回退)
        self._last_full_retrain_state: Optional[dict] = None

        self._torch = __import__("torch") if self.model.is_available else None

    # ------------------------------------------------------------------
    # 滑动窗口
    # ------------------------------------------------------------------
    def _apply_rolling_window(self, closes: np.ndarray) -> np.ndarray:
        """截断过旧数据, 只保留最近 rolling_window 个点.

        防止分布漂移: 过旧数据与当前分布差异大, 会干扰 fine-tune.
        """
        closes = np.asarray(closes, dtype=np.float64).ravel()
        if len(closes) > self.rolling_window:
            return closes[-self.rolling_window :]
        return closes

    # ------------------------------------------------------------------
    # EWC (Elastic Weight Consolidation)
    # ------------------------------------------------------------------
    def _compute_fisher(
        self,
        closes: np.ndarray,
        regime_labels: Optional[np.ndarray] = None,
        n_samples: int = 200,
    ) -> dict[str, Any]:
        """计算 Fisher 信息矩阵 (对角线近似).

        F_i = E[(∂log p(y|x)/∂θ_i)^2]

        简化: 用 MSE loss 的梯度平方近似 (回归任务).
        采样 n_samples 个窗口计算梯度平方的期望.

        Returns:
            dict: param_name → Fisher diagonal tensor
        """
        if not self.model.is_available:
            return {}

        torch = self._torch
        model = self.model

        fisher = {name: torch.zeros_like(p) for name, p in model.drift_net.named_parameters()}

        closes = self._apply_rolling_window(closes)
        if len(closes) < 100:
            return fisher

        # 随机采样 n_samples 个窗口
        seq_len = 64
        horizon = 20
        n_valid = len(closes) - seq_len - horizon
        if n_valid <= 0:
            return fisher

        indices = np.random.choice(n_valid, min(n_samples, n_valid), replace=False)

        model.drift_net.eval()
        for idx in indices:
            inp = closes[idx : idx + seq_len]
            tgt = closes[idx + seq_len : idx + seq_len + horizon]
            # 归一化
            price_mean = float(np.mean(inp))
            price_std = float(np.std(inp)) if np.std(inp) > 0 else 1.0
            inp_norm = (inp - price_mean) / price_std
            tgt_norm = (tgt - price_mean) / price_std

            y = torch.tensor([[inp_norm[-1]]], dtype=torch.float32)
            targets = torch.tensor([tgt_norm], dtype=torch.float32)

            # 前向
            log_sig_t = None
            regime_onehot = None
            model._current_log_sig = log_sig_t
            model._current_regime = regime_onehot
            model._current_transition = None

            path = torch.zeros(1, horizon)
            for t_step in range(horizon):
                # 修复 A：Fisher 估计同样确定性 + 步间 detach（避免多步梯度污染）
                drift = model.f(float(t_step), y)
                pred = y + drift
                path[:, t_step] = pred.squeeze(-1)
                y = pred.detach()

            model._current_log_sig = None
            model._current_regime = None
            model._current_transition = None

            # MSE loss
            loss = torch.nn.functional.mse_loss(path, targets)
            model.drift_net.zero_grad()
            loss.backward()

            # 累积梯度平方
            for name, p in model.drift_net.named_parameters():
                if p.grad is not None:
                    fisher[name] += p.grad.detach() ** 2

        # 平均
        for name in fisher:
            fisher[name] /= len(indices)

        return fisher

    def _ewc_loss(self, fisher: dict[str, Any], optimal_params: dict[str, Any]) -> Any:
        """计算 EWC 正则化 loss.

        EWC_loss = (λ/2) * Σ F_i * (θ_i - θ*_i)^2

        Args:
            fisher: param_name → Fisher diagonal tensor
            optimal_params: param_name → 最优参数 tensor (full retrain 后保存)

        Returns:
            scalar tensor (EWC loss)
        """
        if not fisher or not optimal_params:
            return self._torch.tensor(0.0)

        torch = self._torch
        loss = torch.tensor(0.0)
        for name, p in self.model.drift_net.named_parameters():
            if name in fisher and name in optimal_params:
                f = fisher[name]
                theta_star = optimal_params[name]
                loss = loss + (f * (p - theta_star) ** 2).sum()
        return loss * 0.5 * self.ewc_lambda

    def _save_optimal_params(self) -> None:
        """保存当前权重作为 EWC 的最优参数 θ* (full retrain 后调用)."""
        if not self.model.is_available:
            return
        self._optimal_params = {
            name: p.detach().clone() for name, p in self.model.drift_net.named_parameters()
        }

    def _backup_full_retrain_state(self) -> None:
        """备份当前权重 (FAIL-OPEN: 在线训练失败时回退)."""
        if not self.model.is_available:
            return
        self._last_full_retrain_state = {
            name: p.detach().clone() for name, p in self.model.drift_net.named_parameters()
        }

    def _restore_full_retrain_state(self) -> None:
        """回退到上次 full retrain 的权重 (FAIL-OPEN)."""
        if not self.model.is_available or self._last_full_retrain_state is None:
            return
        with self._torch.no_grad():
            for name, p in self.model.drift_net.named_parameters():
                if name in self._last_full_retrain_state:
                    p.copy_(self._last_full_retrain_state[name])
        logger.warning("[NeuralSDE-Online] FAIL-OPEN: 回退到上次 full retrain 权重")

    # ------------------------------------------------------------------
    # P1 Dimension-MoE 辅助损失
    # ------------------------------------------------------------------
    def _fine_tune_parameters(self):
        if getattr(self.model, "use_dimension_moe", False):
            return list(self.model.drift_net.specialists.parameters()) + list(
                self.model.drift_net.gate.parameters()
            )
        return list(self.model.drift_net.parameters()) + list(self.model.diffusion_net.parameters())

    def _dimension_moe_regularization(self):
        drift_net = self.model.drift_net
        zero = next(drift_net.parameters()).new_tensor(0.0)
        total_weight = (
            self.balance_loss_weight
            + self.diversity_loss_weight
            + self.sparsity_loss_weight
            + self.residual_l2_weight
            + self.concentration_loss_weight
            + getattr(self, "entropy_loss_weight", 0.0)
        )
        if total_weight <= 0 or not hasattr(drift_net, "auxiliary_losses"):
            return zero
        if (
            getattr(drift_net, "_last_dimension_weights", None) is None
            or getattr(drift_net, "_last_specialist_drifts", None) is None
        ):
            return zero
        losses = drift_net.auxiliary_losses()
        self._last_dimension_moe_losses = {
            name: float(value.detach()) for name, value in losses.items()
        }
        residual = losses.get("residual_l2")
        if residual is not None:
            self._last_dimension_moe_losses["residual_l2"] = float(residual.detach())
        concentration = losses.get("concentration")
        if concentration is not None:
            self._last_dimension_moe_losses["concentration"] = float(concentration.detach())
        entropy = losses.get("entropy")
        return (
            self.balance_loss_weight * losses["balance"]
            + self.diversity_loss_weight * losses["diversity"]
            + self.sparsity_loss_weight * losses["sparse"]
            + (self.residual_l2_weight * residual if residual is not None else zero)
            + (
                self.concentration_loss_weight * concentration
                if concentration is not None
                else zero
            )
            # 熵是"越大越好" → 以负号加入损失，抑制 winner-take-all 塌缩
            - (getattr(self, "entropy_loss_weight", 0.0) * entropy if entropy is not None else zero)
        )

    # ------------------------------------------------------------------
    # 在线 fine-tune
    # ------------------------------------------------------------------
    def fine_tune(
        self,
        new_closes: np.ndarray,
        regime_labels: Optional[np.ndarray] = None,
        epochs: int = 10,
        exogenous_factors: Optional[np.ndarray] = None,
        routing: Optional[str] = None,
        dimension_availability: Optional[np.ndarray] = None,
    ) -> dict[str, Any]:
        """增量 fine-tune 现有权重 (低 lr, 少 epochs + EWC 防遗忘).

        Args:
            new_closes: 新数据窗口 close 序列
            regime_labels: 可选 regime 标签 (与 new_closes 等长)
            epochs: fine-tune 轮数 (默认 10, 远少于 full retrain)
            exogenous_factors: 可选 (N, n_factors) 外生因子时序 (P1+ Cross-Attention),
                               None → zero context (FAIL-OPEN)
            dimension_availability: 可选 (n_dims,) 原始可用性掩码（z-score 之前统计）。
                               None → 由归一化因子推断（旧行为，会把缺失当观测）

        Returns:
            report dict (status, n_windows, final_loss)
        """
        if not self.model.is_available:
            return {"status": "skipped", "reason": "torch not available"}

        torch = self._torch
        closes = self._apply_rolling_window(new_closes)

        # 路线②：router 微调用 soft（让所有 expert 得梯度，学 regime 判别、防塌缩）
        if routing and getattr(self.model, "drift_net", None) is not None:
            if getattr(self.model, "use_dimension_moe", False):
                self.model.drift_net.shared_net.routing = "soft"
            self.model.drift_net.routing = routing
            self.model.moe_routing = routing

        if len(closes) < 100:
            return {"status": "skipped", "reason": "insufficient data"}

        # 如果还没有 Fisher 信息, 先用当前数据计算 (首次 fine-tune)
        if not self._fisher:
            logger.info("[NeuralSDE-Online] 首次 fine-tune, 计算 Fisher 信息...")
            self._fisher = self._compute_fisher(closes, regime_labels)
            self._save_optimal_params()
            self._backup_full_retrain_state()

        # 构建训练器 (低 lr)
        trainer = NeuralSDETrainer(
            model=self.model,
            lr=self.fine_tune_lr,
            seq_len=64,
            horizon=20,
            batch_size=64,
            loss_type="mse",
        )

        # 准备数据
        from .neural_sde_model import MIN_SAMPLES_FOR_ACTIVATION

        windows = trainer.prepare_data(
            closes,
            regime_labels=regime_labels,
            regime_balance="natural",
            exogenous_factors=exogenous_factors,
        )
        if len(windows) < MIN_SAMPLES_FOR_ACTIVATION:
            return {"status": "insufficient_samples", "n_windows": len(windows)}

        # EWC fine-tune 循环
        trainable = self._fine_tune_parameters()
        optimizer = torch.optim.Adam(
            trainable,
            lr=self.fine_tune_lr,
        )

        # P1.1: 时间留出验证集（prepare_data 结果按时间排序，取尾部）
        val_windows = []
        if self.val_split > 0 and len(windows) >= 20:
            n_val = max(1, int(len(windows) * self.val_split))
            val_windows = windows[-n_val:]
            windows = windows[:-n_val]

        np.random.shuffle(windows)
        total_loss = 0.0
        total_utility = 0.0
        n_batches = 0
        bs = trainer.batch_size
        dt = 1.0

        best_val = float("inf")
        best_state = None
        stale_epochs = 0

        for epoch in range(epochs):  # noqa: B007
            for i in range(0, len(windows), bs):
                batch = windows[i : i + bs]
                if not batch:
                    continue
                batch_size = len(batch)

                # 兼容 4-tuple (inp, tgt, log_sig, reg) / 5-tuple (含 factor_vec)
                sample = batch[0]
                n_fields = len(sample)
                has_factors = n_fields >= 5
                if has_factors:
                    s0_arr = np.array([[inp[-1]] for inp, _, _, _, _ in batch], dtype=np.float32)
                    tgt_arr = np.array([tgt for _, tgt, _, _, _ in batch], dtype=np.float32)
                    log_sig_arr = np.array([ls for _, _, ls, _, _ in batch], dtype=np.float32)
                    regime_arr = np.array([reg for _, _, _, reg, _ in batch], dtype=np.int64)
                    factor_arr = np.array([f for _, _, _, _, f in batch], dtype=np.float32)
                else:
                    s0_arr = np.array([[inp[-1]] for inp, _, _, _ in batch], dtype=np.float32)
                    tgt_arr = np.array([tgt for _, tgt, _, _ in batch], dtype=np.float32)
                    log_sig_arr = np.array([ls for _, _, ls, _ in batch], dtype=np.float32)
                    regime_arr = np.array([reg for _, _, _, reg in batch], dtype=np.int64)
                    factor_arr = None

                s0_t = torch.tensor(s0_arr)
                y = s0_t
                targets = torch.tensor(tgt_arr)
                log_sig_t = torch.tensor(log_sig_arr)

                n_regimes = getattr(self.model, "n_regimes", 3)
                if n_regimes > 0:
                    regime_clamped = np.clip(regime_arr, 0, n_regimes - 1)
                    regime_onehot = torch.zeros(batch_size, n_regimes)
                    regime_onehot.scatter_(1, torch.tensor(regime_clamped).unsqueeze(1), 1.0)
                else:
                    regime_onehot = None

                # P1+: exogenous_factors 上下文 (batch_size, n_factors, 1)
                factor_t = None
                if factor_arr is not None and factor_arr.size > 0:
                    factor_t = torch.tensor(factor_arr, dtype=torch.float32)
                    if factor_t.dim() == 1:
                        factor_t = factor_t.view(batch_size, -1)
                    if factor_t.dim() == 2:
                        factor_t = factor_t.unsqueeze(-1)

                self.model._current_log_sig = log_sig_t
                self.model._current_regime = regime_onehot
                self.model._current_transition = None
                self.model._current_exogenous_factors = factor_t
                # P1.1: 原始可用性掩码（z-score 之前），None → 旧行为（由因子推断）
                if dimension_availability is not None:
                    av = np.asarray(dimension_availability, dtype=np.float32).ravel()
                    self.model._current_dimension_availability = (
                        torch.tensor(av, dtype=torch.float32)
                        .unsqueeze(0)
                        .expand(batch_size, -1)
                        .contiguous()
                        if av.size
                        else None
                    )

                path = torch.zeros(batch_size, trainer.horizon)
                for t_step in range(trainer.horizon):
                    # 修复 A：确定性 Euler（z=0）+ 步间 detach。
                    # 原随机 rollout（每步 randn、步间不 detach）会让噪声主导梯度，
                    # 把确定性 drift 压向 0，导致 eval 退化为"预测不动"。
                    drift = self.model.f(float(t_step), y)
                    pred = y + drift * dt
                    path[:, t_step] = pred.squeeze(-1)
                    y = pred.detach()

                self.model._current_log_sig = None
                self.model._current_regime = None
                self.model._current_transition = None
                self.model._current_exogenous_factors = None
                self.model._current_dimension_availability = None

                # task loss + EWC loss
                task_loss = torch.nn.functional.mse_loss(path, targets)
                ewc_loss = self._ewc_loss(self._fisher, self._optimal_params)
                loss = task_loss + ewc_loss

                # 路线②：门控监督损失（CE router→regime），鼓励专家按 regime 特化
                if self.gating_loss_weight > 0 and getattr(self.model, "use_moe", False):
                    logits = getattr(self.model.drift_net, "_last_router_logits", None)
                    if logits is not None and logits.size(0) == batch_size and n_regimes > 0:
                        reg_target = torch.tensor(regime_clamped, dtype=torch.long)
                        loss = loss + self.gating_loss_weight * torch.nn.functional.cross_entropy(
                            logits, reg_target
                        )

                if getattr(self.model, "use_dimension_moe", False):
                    loss = loss + self._dimension_moe_regularization()

                if self.utility_loss_weight > 0:
                    utility_loss = trading_utility_loss(
                        path,
                        targets,
                        s0_t,
                        temperature=self.utility_temperature,
                        turnover_weight=self.utility_turnover_weight,
                        drawdown_weight=self.utility_drawdown_weight,
                    )
                    loss = loss + self.utility_loss_weight * utility_loss
                    total_utility += float(utility_loss.item())

                optimizer.zero_grad()
                loss.backward()
                torch.nn.utils.clip_grad_norm_(trainable, 1.0)
                optimizer.step()

                total_loss += float(loss.item())
                n_batches += 1

            if val_windows:
                val_loss = self._evaluate_windows(val_windows, trainer, dimension_availability)
                if val_loss < best_val - 1e-9:
                    best_val = val_loss
                    best_state = [p.detach().clone() for p in trainable]
                    stale_epochs = 0
                else:
                    stale_epochs += 1
                    if self.patience > 0 and stale_epochs >= self.patience:
                        logger.info("[P1.1] 验证集连续 %d 轮未改善，早停", stale_epochs)
                        break

        if best_state is not None:
            with torch.no_grad():
                for param, saved in zip(trainable, best_state, strict=True):
                    param.copy_(saved)

        avg_loss = total_loss / max(n_batches, 1)
        residual_mean_abs = None
        specialist_drifts = getattr(self.model.drift_net, "_last_specialist_drifts", None)
        if specialist_drifts is not None:
            residual_mean_abs = float(specialist_drifts.detach().abs().mean())
        return {
            "status": "ok",
            "n_windows": len(windows),
            "final_loss": avg_loss,
            "epochs": epochs,
            "ewc_lambda": self.ewc_lambda,
            "dimension_moe_losses": self._last_dimension_moe_losses,
            "dimension_residual_mean_abs": residual_mean_abs,
            "validation_loss": best_val if best_state is not None else None,
            "utility_loss": (
                total_utility / max(n_batches, 1) if self.utility_loss_weight > 0 else None
            ),
        }

    def _evaluate_windows(
        self, windows: list[tuple], trainer, dimension_availability: Optional[np.ndarray] = None
    ) -> float:
        """P1.1: 固定噪声种子下的验证集 MSE，用于早停选择."""
        torch = self._torch
        if not windows:
            return float("inf")
        bs = trainer.batch_size
        dt = 1.0
        total = 0.0
        count = 0
        torch_state = torch.get_rng_state()
        np_state = np.random.get_state()
        torch.manual_seed(1234)
        np.random.seed(1234)
        with torch.no_grad():
            for i in range(0, len(windows), bs):
                batch = windows[i : i + bs]
                batch_size = len(batch)
                n_fields = len(batch[0])
                has_factors = n_fields >= 5
                if has_factors:
                    s0_arr = np.array([[inp[-1]] for inp, _, _, _, _ in batch], dtype=np.float32)
                    tgt_arr = np.array([tgt for _, tgt, _, _, _ in batch], dtype=np.float32)
                    log_sig_arr = np.array([ls for _, _, ls, _, _ in batch], dtype=np.float32)
                    regime_arr = np.array([reg for _, _, _, reg, _ in batch], dtype=np.int64)
                    factor_arr = np.array([f for _, _, _, _, f in batch], dtype=np.float32)
                else:
                    s0_arr = np.array([[inp[-1]] for inp, _, _, _ in batch], dtype=np.float32)
                    tgt_arr = np.array([tgt for _, tgt, _, _ in batch], dtype=np.float32)
                    log_sig_arr = np.array([ls for _, _, ls, _ in batch], dtype=np.float32)
                    regime_arr = np.array([reg for _, _, _, reg in batch], dtype=np.int64)
                    factor_arr = None

                y = torch.tensor(s0_arr)
                targets = torch.tensor(tgt_arr)
                log_sig_t = torch.tensor(log_sig_arr)
                n_regimes = getattr(self.model, "n_regimes", 3)
                if n_regimes > 0:
                    regime_clamped = np.clip(regime_arr, 0, n_regimes - 1)
                    regime_onehot = torch.zeros(batch_size, n_regimes)
                    regime_onehot.scatter_(1, torch.tensor(regime_clamped).unsqueeze(1), 1.0)
                else:
                    regime_onehot = None
                factor_t = None
                if factor_arr is not None and factor_arr.size > 0:
                    factor_t = torch.tensor(factor_arr, dtype=torch.float32)
                    if factor_t.dim() == 1:
                        factor_t = factor_t.view(batch_size, -1)
                    if factor_t.dim() == 2:
                        factor_t = factor_t.unsqueeze(-1)

                self.model._current_log_sig = log_sig_t
                self.model._current_regime = regime_onehot
                self.model._current_transition = None
                self.model._current_exogenous_factors = factor_t
                # P1.1: 原始可用性掩码（z-score 之前），None → 旧行为（由因子推断）
                if dimension_availability is not None:
                    av = np.asarray(dimension_availability, dtype=np.float32).ravel()
                    self.model._current_dimension_availability = (
                        torch.tensor(av, dtype=torch.float32)
                        .unsqueeze(0)
                        .expand(batch_size, -1)
                        .contiguous()
                        if av.size
                        else None
                    )
                path = torch.zeros(batch_size, trainer.horizon)
                for t_step in range(trainer.horizon):
                    # 修复 A：确定性 Euler（z=0）+ 步间 detach。
                    # 原随机 rollout（每步 randn、步间不 detach）会让噪声主导梯度，
                    # 把确定性 drift 压向 0，导致 eval 退化为"预测不动"。
                    drift = self.model.f(float(t_step), y)
                    pred = y + drift * dt
                    path[:, t_step] = pred.squeeze(-1)
                    y = pred.detach()
                self.model._current_log_sig = None
                self.model._current_regime = None
                self.model._current_transition = None
                self.model._current_exogenous_factors = None
                self.model._current_dimension_availability = None
                total += float(torch.nn.functional.mse_loss(path, targets)) * batch_size
                count += batch_size
        torch.set_rng_state(torch_state)
        np.random.set_state(np_state)
        return total / max(count, 1)

    # ------------------------------------------------------------------
    # Full retrain (每季度)
    # ------------------------------------------------------------------
    def full_retrain(
        self,
        closes: np.ndarray,
        regime_labels: Optional[np.ndarray] = None,
        epochs: int = 200,
    ) -> dict[str, Any]:
        """从头完整训练 (每季度调用).

        用滑动窗口内的全部数据从头训练, 然后更新 Fisher/最优参数.

        Args:
            closes: 训练数据 close 序列
            regime_labels: 可选 regime 标签
            epochs: 训练轮数 (默认 200)

        Returns:
            report dict
        """
        if not self.model.is_available:
            return {"status": "skipped", "reason": "torch not available"}

        closes = self._apply_rolling_window(closes)

        # 重置模型 (从头训练)
        torch = self._torch
        for p in self.model.drift_net.parameters():
            if p.dim() > 1:
                torch.nn.init.xavier_uniform_(p)
            else:
                torch.nn.init.zeros_(p)

        trainer = NeuralSDETrainer(
            model=self.model,
            lr=1e-4,
            seq_len=64,
            horizon=20,
            batch_size=64,
            loss_type="mse",
        )

        report = trainer.train(
            closes,
            epochs=epochs,
            regime_labels=regime_labels,
            regime_balance="natural",
        )

        if report.get("status") == "ok":
            # 更新 EWC 状态
            self._fisher = self._compute_fisher(closes, regime_labels)
            self._save_optimal_params()
            self._backup_full_retrain_state()
            logger.info("[NeuralSDE-Online] Full retrain 完成, Fisher/最优参数已更新")

        return report

    # ------------------------------------------------------------------
    # retrain 调度
    # ------------------------------------------------------------------
    def should_retrain(
        self,
        current_time: datetime,
        last_retrain_time: datetime,
    ) -> bool:
        """判断是否需要 full retrain (间隔阈值).

        Args:
            current_time: 当前时间
            last_retrain_time: 上次 full retrain 时间

        Returns:
            True 如果距离上次 retrain 超过 retrain_interval_days
        """
        delta_days = (current_time - last_retrain_time).total_seconds() / 86400.0
        return delta_days >= self.retrain_interval_days
