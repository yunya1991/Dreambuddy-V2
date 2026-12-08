# Phase3 运动学增量基准（WP3.3/WP3.4）

- 候选冻结哈希：`e09ccdc305596c21970bfb27d2fad7ac276b3188c1e4e77f96ed473c81fda24f`（`docs/phase3_candidates.v0.1.json`）
- 数据版本：DAL `2026-12-08T15:55:40.917707+00:00`；面板 `2026-12-08T15:41:32.062084+00:00`（只读快照）
- 协议：outer WF 250/60/60，3 候选，最后 60 日仅做 conformal 校准；horizon [1, 3, 7, 14]；SPA 5 seed 平均。

## 1d 主表

| 标的 | 候选 | n | IC | 命中 | cov95 | 净Sharpe20bp | Δ vs K0 | SPA p | BH q | DSR | 判定 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| BTC | K0_price | 240 | 0.0587 | 0.45 | 0.9417 | -0.2534 | 0.0 | None | None | 0.0 | BASELINE |
| BTC | K1_price_kin | 240 | -0.0125 | 0.4833 | 0.9 | -1.3814 | -1.128 | 1.0 | 1.0 | 0.0 | NO_INCREMENT |
| BTC | K2_price_kin_regime | 240 | 0.0938 | 0.5208 | 0.8958 | 1.1181 | 1.3715 | 1.0 | 1.0 | 1.0 | NO_INCREMENT |
| ETH | K0_price | 240 | 0.0644 | 0.5 | 0.9167 | 0.4336 | 0.0 | None | None | 0.9963 | BASELINE |
| ETH | K1_price_kin | 240 | 0.0503 | 0.5 | 0.9208 | -0.5799 | -1.0135 | 1.0 | 1.0 | 0.0 | NO_INCREMENT |
| ETH | K2_price_kin_regime | 240 | 0.0544 | 0.5125 | 0.8917 | 0.851 | 0.4174 | 1.0 | 1.0 | 1.0 | NO_INCREMENT |
| SOL | K0_price | 240 | -0.0133 | 0.45 | 0.8958 | -0.1389 | 0.0 | None | None | 0.0 | BASELINE |
| SOL | K1_price_kin | 240 | 0.0548 | 0.5333 | 0.8875 | 0.712 | 0.8509 | 1.0 | 1.0 | 1.0 | NO_INCREMENT |
| SOL | K2_price_kin_regime | 240 | 0.1446 | 0.5625 | 0.9125 | 2.0824 | 2.2213 | 1.0 | 1.0 | 1.0 | NO_INCREMENT |

## 留一 ablation（1d IC 下降，>0.10 且 ≥2 标的同向即反向主导）

| 维度 | BTC | ETH | SOL |
|---|---|---|---|
| C1 | 0.0365 | 0.0273 | -0.0144 |
| C2 | 0.0 | 0.0 | 0.0 |
| C3 | 0.0409 | 0.0801 | 0.0085 |
| C4 | -0.0222 | 0.0117 | 0.0827 |
| C6 | -0.0034 | 0.0372 | 0.0148 |
| C7 | 0.0 | 0.0 | 0.0 |
| C8 | -0.0011 | 0.0252 | -0.0033 |
| news | 0.0 | 0.0 | 0.0 |

## regime 分层（1d）

- BTC K1_price_kin: 高波动 IC=-0.0891 hit=0.4409；低波动 IC=0.0319 hit=0.5102
- BTC K2_price_kin_regime: 高波动 IC=-0.0627 hit=0.4731；低波动 IC=0.1863 hit=0.551
- ETH K1_price_kin: 高波动 IC=0.0097 hit=0.5122；低波动 IC=0.0578 hit=0.4937
- ETH K2_price_kin_regime: 高波动 IC=-0.0381 hit=0.4634；低波动 IC=0.071 hit=0.538
- SOL K1_price_kin: 高波动 IC=-0.0505 hit=0.5106；低波动 IC=0.1341 hit=0.5479
- SOL K2_price_kin_regime: 高波动 IC=0.0125 hit=0.5；低波动 IC=0.2251 hit=0.6027

- PBO（CSCV 简化，K1 vs K2）：BTC=0.0、ETH=0.3333、SOL=0.6667

## §4.3 六项记分卡

| 标的 | 候选 | c1 Sharpe>0&>K0 | c2 SPA p<0.05 | c3 cov95 | c4 IC>0 | c5 ≥2 folds | c6 无反向主导 | 判定 |
|---|---|---|---|---|---|---|---|---|
| BTC | K1_price_kin | ✗ | ✗ | ✓ | ✗ | ✗ | ✓ | NO_INCREMENT |
| ETH | K1_price_kin | ✗ | ✗ | ✓ | ✓ | ✓ | ✓ | NO_INCREMENT |
| SOL | K1_price_kin | ✓ | ✗ | ✗ | ✓ | ✓ | ✓ | NO_INCREMENT |
| BTC | K2_price_kin_regime | ✓ | ✗ | ✗ | ✓ | ✓ | ✓ | NO_INCREMENT |
| ETH | K2_price_kin_regime | ✓ | ✗ | ✗ | ✓ | ✓ | ✓ | NO_INCREMENT |
| SOL | K2_price_kin_regime | ✓ | ✗ | ✓ | ✓ | ✓ | ✓ | NO_INCREMENT |

## 门禁判定（§4.3 六项，≥2/3 标的成立且无反向主导）

- K1_price_kin: **NO_INCREMENT**（{'BTC': 'NO_INCREMENT', 'ETH': 'NO_INCREMENT', 'SOL': 'NO_INCREMENT'}）
- K2_price_kin_regime: **NO_INCREMENT**（{'BTC': 'NO_INCREMENT', 'ETH': 'NO_INCREMENT', 'SOL': 'NO_INCREMENT'}）
- 反向主导维度：无
- 全局：**KILL**

> 按 SPEC §4.4「K-全部未过」：关闭八维增量方向（不再生成新假设、不启动 shadow、不进入训练）。
> 结论作用域：日频 1d_eod / 标的池 BTC+ETH+SOL / 必需数据版本见结果 JSON。

## 口径说明

- K0 与 WP2.7 不可逐位对比：WP2.7 拟合阶段用训练段相对位置索引全局特征矩阵（fold≥1 时特征与目标错位），本脚本统一用全局行号；协议、候选与门禁未变，故 K0 视为同协议重跑而非逐位复现。
- SPA 为单侧 percentile bootstrap：p = P(bootstrap mean(ΔSE) ≥ 0)，5 seed 平均；候选 MSE 不优于基线（或预测完全一致）时按负向约束直接 p=1.0。
- 运动学特征为市场级（八维），按 as-of 对齐到各标的 16:00 UTC 日频决策点；缺失=0+指示位，无 donor。
