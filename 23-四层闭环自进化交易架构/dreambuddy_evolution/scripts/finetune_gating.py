"""路线② 门控增量微调：在生产 ckpt 基础上做低 lr + EWC + 门控 CE 微调 router.

与从头重训（train_neural_sde）的区别：
  - 从【生产 ckpt】出发，低 lr(1e-5) + 少 epochs + EWC 防遗忘，不破坏已有预测能力；
  - 仅通过门控监督损失（CE router→regime）让 router 学 regime 判别、专家特化；
  - 产出候选 ckpt 后自动过上线门禁（候选 vs 基准 soft vs 在线），--promote 才写主 ckpt。

用法：
  python3 -m dreambuddy_evolution.scripts.finetune_gating \
      --gating-loss-weight 0.1 --epochs 10 --output /tmp/neural_sde_gating.pt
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
    _load_closes,
)

PROD_CKPT = str(_DOMAIN / "dreambuddy_evolution" / "data" / "neural_sde_v1.pt")


def main():
    p = argparse.ArgumentParser(description="门控增量微调（生产 ckpt + EWC + 门控CE）")
    p.add_argument("--ckpt", default=PROD_CKPT)
    p.add_argument("--output", default="/tmp/neural_sde_gating.pt")
    p.add_argument("--gating-loss-weight", type=float, default=0.1)
    p.add_argument("--lr", type=float, default=1e-5)
    p.add_argument("--ewc-lambda", type=float, default=1000.0)
    p.add_argument("--epochs", type=int, default=10)
    p.add_argument("--routing", default="soft")
    p.add_argument("--promote", action="store_true", default=False)
    args = p.parse_args()

    from dreambuddy_evolution.core.btc_regime_detector import BTCRegimeDetector
    from dreambuddy_evolution.core.exogenous_data_bridge import (
        build_exogenous_factors_for_cross_attention,
    )
    from dreambuddy_evolution.core.neural_sde_model import NeuralSDEModel
    from dreambuddy_evolution.core.online_trainer import NeuralSDEOnlineTrainer

    model = NeuralSDEModel(device="cpu")
    if not model.load(args.ckpt):
        raise RuntimeError(f"ckpt 加载失败: {args.ckpt}")
    model._activated = True
    print(f"[finetune] base ckpt={args.ckpt} moe={model.use_moe} routing={model.moe_routing}")

    closes = _load_closes(_DOMAIN / "data" / "btc_closes_1h.json")
    n = len(closes)
    ts = _build_timestamps(n)
    factors, _ = build_exogenous_factors_for_cross_attention(timestamps=ts, factor_names=None)
    factors = np.asarray(factors, dtype=np.float64)  # prepare_data 内部归一化
    regimes = BTCRegimeDetector().detect(closes)
    print(f"[finetune] closes={n} factors={factors.shape}")

    trainer = NeuralSDEOnlineTrainer(
        model,
        fine_tune_lr=args.lr,
        ewc_lambda=args.ewc_lambda,
        gating_loss_weight=args.gating_loss_weight,
    )
    report = trainer.fine_tune(
        closes,
        regime_labels=regimes,
        epochs=args.epochs,
        exogenous_factors=factors,
        routing=args.routing,
    )
    print(f"[finetune] report={report}")
    if report.get("status") != "ok":
        print("[finetune] 微调未成功，中止")
        return

    model.save(args.output)
    print(f"[finetune] 候选已保存 → {args.output}")

    # 上线门禁：候选 vs 基准 soft vs 在线
    from dreambuddy_evolution.core import model_governance

    gate = model_governance.gate_candidate(args.output, online_ckpt=PROD_CKPT)
    print(f"[gate] promote={gate.get('promote')} reasons={gate.get('reasons')}")

    if args.promote and gate.get("promote"):
        import shutil

        shutil.copy2(args.output, PROD_CKPT)
        print(f"[gate] 门禁通过且 --promote，已写主 ckpt → {PROD_CKPT}")
    elif args.promote:
        print("[gate] 门禁未通过，保留现有主 ckpt")


if __name__ == "__main__":
    main()
