# 阶段 1 步1：23 域金额翻倍灰度探针

日期：2026-12-20　脚本：[stage1_sizing_probe.py](../../../../../23-四层闭环自进化交易架构/diagnostics/stage1_sizing_probe.py)

## 1. 参数（仅 env，未改代码默认）

```
EVOLUTION_BUDGET_PER_COIN=4000
EVOLUTION_MIN_NOTIONAL=400
EVOLUTION_MIN_NOTIONAL_PROBE=400
EVOLUTION_MAX_NOTIONAL_CRYPTO_USDT=1500
EVOLUTION_MAX_NOTIONAL_US_STOCK=1000
EVOLUTION_MAX_NOTIONAL_PRECIOUS_METAL=500
（EVOLUTION_MAX_NOTIONAL 回退值仍 750；explore_margin_cap 仍 300）
```

## 2. 结果（equity=2000，price=100）

| 标的 | 类 | 档 | u_open | 状态 | notional | 3x 保证金 | 7x 保证金 |
|---|---|---|---|---|---|---|---|
| BTC | crypto_usdt | standard | 1.0 | sized | **1500** | 500 | 214 |
| BTC | crypto_usdt | standard | 0.5 | sized | **1500** | 500 | 214 |
| BTC | crypto_usdt | probe | 0.05 | **blocked** | 200 | — | — |
| CVX | crypto_usdt | standard | 1.0 | sized | **900** | 300 | 129 |
| AAPL | us_stock | standard | 1.0 | sized | **1000** | 333 | 143 |
| GLD | precious_metal | standard | 1.0 | sized | **500** | 167 | 71 |

SL/TP（ATR 1%）：

| 档 | 当前 | 阶段 1 目标 |
|---|---|---|
| probe | sl 4.0% / tp 12.0% | sl ≈5.0%（地板 5%） |
| standard | sl 4.5% / tp 13.5% | sl ≈5.0% |
| trend | sl 5.0% / tp 15.0% | sl ≈5.5% |

## 3. 结论

1. 按类上限全部生效：crypto 1500（原 750）、us_stock 1000、metal 500。
2. 探索币仍被 300U 保证金上限锁住（300×3=900），未因翻倍而失控——符合预期。
3. **probe 档小仓位会被直接拒绝**：u_open=0.05 只算出 200U < 地板 400U，`gate=floor_rejected`。这是地板翻倍的必然副作用：小置信度探针单数量会减少，属预期行为，但需在灰度观察时确认「探针不足导致信号覆盖率下降」是否可接受。
4. **金额翻倍单独上线不会生效**：23 的类配额取自 40 共享配额，T0.1 已测出 crypto 剩余约 621U。必须与步3（40 配额放宽）同批部署，否则 1500 上限够不到。
5. u_open=0.5 即撞 1500 上限（0.375 起顶满），与 SPEC P1-1 判断一致：翻倍后「预算 4000」形同虚设，真实约束是类上限与类配额。

## 4. 下一步（步2/步3）

- 步2：杠杆档位 `mode=tiered` 参数与本地模拟（不下发交易所）。
- 步3：40 类配额放宽（risk_on: crypto 0.70 / 股票 0.40 / 金属 0.20；neutral: 0.55/0.32/0.16）+ 方向比 0.85 + gross 0.90。**与步1同批才能看到放量效果。**

## 5. 运行方式

```bash
cd 23-四层闭环自进化交易架构
PYTHONPATH=. python3 diagnostics/stage1_sizing_probe.py
```
