"""路线② 门控增量微调：在生产 ckpt 基础上做低 lr + EWC + 门控 CE 微调 router.

与从头重训（train_neural_sde）的区别：
  - 从【生产 ckpt】出发，低 lr(1e-5) + 少 epochs + EWC 防遗忘，不破坏已有预测能力；
  - 默认路径仅通过门控监督损失（CE router→regime）微调旧 router；
  - --dimension-moe 路径冻结 shared/diffusion 与其归一化口径，只训练残差专家和新门控；
  - 产出候选 ckpt 后自动过上线门禁（候选 vs 基准 soft vs 在线），--promote 才写主 ckpt。

用法：
  python3 -m dreambuddy_evolution.scripts.finetune_gating \
      --gating-loss-weight 0.1 --epochs 10 --output /tmp/neural_sde_gating.pt
  python3 -m dreambuddy_evolution.scripts.finetune_gating \
      --dimension-moe --epochs 1 --output /tmp/neural_sde_dimension_moe.pt
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import numpy as np

# P0 口径：增量微调必须使用真实 C4/C8 因子绑定（生产默认关闭，门禁通过后再开）
os.environ.setdefault("EVO_FACTOR_REBIND_P0", "1")

_DOMAIN = Path(__file__).resolve().parents[2]
_REPO = _DOMAIN.parent
for _p in (str(_REPO), str(_DOMAIN)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from dreambuddy_evolution.scripts.replay_shadow_backtest import (  # noqa: E402
    _build_timestamps,
    _closes_path,
    _load_closes,
)

PROD_CKPT = str(_DOMAIN / "dreambuddy_evolution" / "data" / "neural_sde_v1.pt")


def main():
    p = argparse.ArgumentParser(description="门控增量微调（生产 ckpt + EWC + 门控CE）")
    p.add_argument("--ckpt", default=PROD_CKPT)
    p.add_argument("--output", default="/tmp/neural_sde_gating.pt")
    p.add_argument("--gating-loss-weight", type=float, default=0.1)
    p.add_argument("--lr", type=float, default=None, help="学习率（P1 默认 3e-4，其余 1e-5）")
    p.add_argument("--ewc-lambda", type=float, default=1000.0)
    p.add_argument("--epochs", type=int, default=None, help="轮数（P1 默认 20，其余 10）")
    p.add_argument("--routing", default="soft")
    p.add_argument("--dimension-moe", action="store_true", help="启用 P1 shared+specialists")
    p.add_argument("--dims", default="C1,C2,C3,C6,C7,news", help="首批残差专家维度")
    p.add_argument("--balance-loss-weight", type=float, default=0.01)
    p.add_argument("--diversity-loss-weight", type=float, default=0.01)
    p.add_argument("--sparsity-loss-weight", type=float, default=0.001)
    p.add_argument(
        "--residual-l2-weight",
        type=float,
        default=None,
        help="残差幅度 L2 惩罚（P1 默认 50，其余 0）",
    )
    p.add_argument(
        "--concentration-loss-weight",
        type=float,
        default=None,
        help="门控逐样本集中度惩罚（P1 默认 0.3，其余 0）",
    )
    p.add_argument(
        "--entropy-loss-weight",
        type=float,
        default=None,
        help="门控熵加成（最大化熵、抑制 winner-take-all；P1 默认 0.1，其余 0）",
    )
    p.add_argument("--val-split", type=float, default=0.15, help="训练段尾部留出的验证比例")
    p.add_argument("--patience", type=int, default=4, help="验证集早停耐心轮数（0=关闭）")
    p.add_argument(
        "--utility-loss-weight",
        type=float,
        default=0.0,
        help="交易效用损失权重（软仓位×实现收益-换手-回撤；0=纯 MSE）",
    )
    p.add_argument("--utility-temperature", type=float, default=2.0, help="仓位映射斜率")
    p.add_argument("--utility-turnover-weight", type=float, default=0.1, help="换手惩罚权重")
    p.add_argument("--utility-drawdown-weight", type=float, default=0.05, help="回撤惩罚权重")
    p.add_argument("--ablate", action="store_true", help="P1 自动门禁包含逐维度消融")
    p.add_argument(
        "--train-frac", type=float, default=0.7, help="P1 训练段比例（其后为 OOS 禁训区）"
    )
    p.add_argument(
        "--min-coverage", type=float, default=0.8, help="P1 维度在训练段的真实覆盖率下限"
    )
    p.add_argument(
        "--dim-start-align",
        action="store_true",
        help="P0-2：按维度首个有效点对齐训练段终点，避免新维度全被推入 OOS",
    )
    p.add_argument(
        "--dim-min-train", type=int, default=720, help="维度起点对齐时每维训练段最少样本"
    )
    p.add_argument("--min-oos", type=int, default=720, help="维度起点对齐时预留 OOS 最少样本")
    p.add_argument("--promote", action="store_true", default=False)
    args = p.parse_args()
    if args.lr is None:
        args.lr = 3e-4 if args.dimension_moe else 1e-5
    if args.epochs is None:
        args.epochs = 20 if args.dimension_moe else 10
    if args.residual_l2_weight is None:
        args.residual_l2_weight = 50.0 if args.dimension_moe else 0.0
    if args.concentration_loss_weight is None:
        args.concentration_loss_weight = 0.3 if args.dimension_moe else 0.0
    if args.entropy_loss_weight is None:
        args.entropy_loss_weight = 0.1 if args.dimension_moe else 0.0

    from dreambuddy_evolution.core.btc_regime_detector import BTCRegimeDetector
    from dreambuddy_evolution.core.exogenous_data_bridge import (
        build_exogenous_factors_for_cross_attention,
        cross_attention_dimension_availability,
        normalize_cross_attention_factors,
    )
    from dreambuddy_evolution.core.neural_sde_model import NeuralSDEModel
    from dreambuddy_evolution.core.online_trainer import NeuralSDEOnlineTrainer

    model = NeuralSDEModel(device="cpu")
    if not model.load(args.ckpt):
        raise RuntimeError(f"ckpt 加载失败: {args.ckpt}")
    model._activated = True
    routing = args.routing
    if args.dimension_moe:
        from dreambuddy_evolution.core.dimension_mapping import dim_factor_indices

        selected_dims = [dim.strip() for dim in args.dims.split(",") if dim.strip()]
        available = dim_factor_indices() or {}
        missing = [dim for dim in selected_dims if not available.get(dim)]
        if missing:
            raise ValueError(f"未知或空维度: {missing}")
        # P0 对赌已证明 soft 为生产基线；P1 shared-only 必须严格复用该口径。
        model.drift_net.routing = "soft"
        model.enable_dimension_moe(
            {dim: available[dim] for dim in selected_dims}, routing="shared+learned"
        )
        routing = "shared+learned"
    print(
        f"[finetune] base ckpt={args.ckpt} moe={model.use_moe} "
        f"dimension_moe={model.use_dimension_moe} routing={model.moe_routing}"
    )

    closes_full = _load_closes(_closes_path())
    print(f"[finetune] closes_path={_closes_path()}")
    n_full = len(closes_full)
    timestamps = _build_timestamps(n_full)
    raw_factors, _ = build_exogenous_factors_for_cross_attention(
        timestamps=timestamps, factor_names=None
    )
    raw_factors = np.asarray(raw_factors, dtype=np.float64)
    regimes_full = BTCRegimeDetector().detect(closes_full)
    availability_prior = None

    if args.dimension_moe:
        # P1.1: 只用训练段拟合归一化，并把训练限制在 OOS 禁训区之前；
        # 覆盖率不足的维度直接拒绝，避免"缺失值被当成观测值"污染专家。
        train_end = max(1, int(n_full * float(args.train_frac)))
        if args.dim_start_align:
            from dreambuddy_evolution.core.dimension_mapping import (
                dim_start_aligned_train_end,
            )

            presence = cross_attention_dimension_availability(
                raw_factors, model.dimension_factor_indices or {}, None
            )
            train_end = dim_start_aligned_train_end(
                presence, args.train_frac, args.dim_min_train, args.min_oos
            )
            print(f"[finetune] dim-start-align → train_end={train_end}")
        fit_rows = np.arange(0, train_end)
        availability = cross_attention_dimension_availability(
            raw_factors, model.dimension_factor_indices or {}, fit_rows
        )
        coverage = {
            dim: round(float(availability[:train_end, k].mean()), 4)
            for k, dim in enumerate(model.drift_net.dimensions)
        }
        print(f"[finetune] train_end={train_end} coverage={coverage}")
        low = {dim: rate for dim, rate in coverage.items() if rate < float(args.min_coverage)}
        if low:
            raise SystemExit(f"[finetune] 训练段覆盖率不足，拒绝训练: {low}")
        factors = normalize_cross_attention_factors(raw_factors, fit_rows=fit_rows)
        closes = closes_full[:train_end]
        regimes = regimes_full[:train_end]
        factors_train = factors[:train_end]
        # P1.1: 训练期把原始可用性掩码传给 drift_net（z-score 前统计，按维平均）
        availability_prior = availability[:train_end].mean(axis=0)
    else:
        factors = normalize_cross_attention_factors(raw_factors)
        closes, regimes = closes_full, regimes_full
        factors_train = factors
    print(f"[finetune] closes={len(closes)} factors={factors_train.shape}")

    trainer = NeuralSDEOnlineTrainer(
        model,
        fine_tune_lr=args.lr,
        ewc_lambda=args.ewc_lambda,
        gating_loss_weight=args.gating_loss_weight,
        balance_loss_weight=args.balance_loss_weight,
        diversity_loss_weight=args.diversity_loss_weight,
        sparsity_loss_weight=args.sparsity_loss_weight,
        residual_l2_weight=args.residual_l2_weight,
        concentration_loss_weight=args.concentration_loss_weight,
        entropy_loss_weight=args.entropy_loss_weight,
        # 不劣化护栏：非 MoE 微调同样启用验证集 best-state 还原/早停。
        # 原实现仅 MoE 启用（else 0），非 MoE 总保留最后一轮，可能退化。
        val_split=args.val_split,
        patience=args.patience,
        utility_loss_weight=args.utility_loss_weight,
        utility_temperature=args.utility_temperature,
        utility_turnover_weight=args.utility_turnover_weight,
        utility_drawdown_weight=args.utility_drawdown_weight,
    )
    report = trainer.fine_tune(
        closes,
        regime_labels=regimes,
        epochs=args.epochs,
        exogenous_factors=factors_train,
        routing=routing,
        dimension_availability=availability_prior,
    )
    print(f"[finetune] report={report}")
    if report.get("status") != "ok":
        print("[finetune] 微调未成功，中止")
        return

    model.save(args.output)
    print(f"[finetune] 候选已保存 → {args.output}")

    # 上线门禁：候选 vs 基准 soft vs 在线
    from dreambuddy_evolution.core import model_governance

    gate = model_governance.gate_candidate(
        args.output, online_ckpt=PROD_CKPT, ablate=args.ablate or args.dimension_moe
    )
    print(f"[gate] promote={gate.get('promote')} reasons={gate.get('reasons')}")

    if args.promote and gate.get("promote"):
        import shutil

        shutil.copy2(args.output, PROD_CKPT)
        print(f"[gate] 门禁通过且 --promote，已写主 ckpt → {PROD_CKPT}")
    elif args.promote:
        print("[gate] 门禁未通过，保留现有主 ckpt")


if __name__ == "__main__":
    main()
