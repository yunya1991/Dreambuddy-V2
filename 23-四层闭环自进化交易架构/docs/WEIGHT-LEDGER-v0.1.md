# WP1.5 唯一计权台账（F / R / HJB / N5 / ESS）

> 版本：v0.1 · 2026-12-05
> 机器可读：[weight_ledger.json](./weight_ledger.json)
> 目的：消除“同一因子在多处重复乘权”的风险，关闭 G1-U7。

## 1. 核心原则

**每个因子只在唯一 owner 处计权一次；下游只消费 owner 输出，禁止二次乘权。**

```text
State.effective_quality（质量唯一合成点）
   └→ F（方向×强度×质量）
        └→ R（反向力/不稳定性/主矛盾/不确定性/成本，各一次）
             └→ HJB（只读 R + N5 情景先验，选路径）
                  └→ d_star（只定方向）
                       └→ ESS（一致性门，非权重）
```

## 2. 唯一计权点

| 因子 | 唯一 owner | 输出字段 | 禁止再计权处 |
|---|---|---|---|
| quality / imputation_confidence / freshness | `State.effective_quality` | State | R、HJB、N5、ESS |
| direction / strength | `F` | `F[s,d,t]` | R、HJB、ESS |
| reverse_force | `R` | `R.reverse_force` | F、HJB、N5 |
| instability（加速度/曲率/跳变） | `R` | `R.instability` | F、HJB |
| contradiction_strength | `R` | `R.contradiction_strength` | N5、HJB |
| data_uncertainty | `R` | `R.data_uncertainty` | State、HJB |
| transaction_cost | `R` | `R.transaction_cost` | HJB、回测 |
| scenario_prior | `N5` | `pre_path_pc` | R、HJB 阻力项 |
| consistency | `ESS` | `consistency_gate` | F、R、HJB |
| direction_decision | `d_star` | `direction` | HJB |

## 3. 各组件职责与禁区

### F（DimensionForceEvaluator）
- 输入：`direction × strength × State.effective_quality`。
- 输出：`F[s,d,t]`。
- 禁区：不得再乘 quality/imputation；不得把 reverse_force 提前扣减。

### R（ResistanceBuilder）
- 组成：`reverse_force + instability + contradiction_strength + data_uncertainty + transaction_cost`，每项只出现一次。
- 输出：`R[path,t]`，保留非饱和诊断值。
- 禁区：不得再乘 quality；不得把 N5 主矛盾作为第二个阻力项。

### HJB（HJBPathSolver）
- 输入：`R` + `N5.scenario_priors`。
- 输出：`optimal_path`。
- 禁区：不重新估计阻力、质量或成本；不与 d_star 并行产出方向。

### N5（PrimaryContradiction）
- 输出：`pre_path_pc`（路径前主矛盾情景先验）。
- 禁区：不得作为第二个阻力项进入 R/HJB；同 tick 禁止回写状态。

### ESS（EssGate）
- 输出：`consistency_gate`，是一致性门（通过/降级/WAIT），不是评分权重。
- 禁区：不得把 F/R 再乘进门。

### d_star（DirectionDecider）
- 输出：`direction`。
- 禁区：不得与 HJB 形成第二套方向真值。

## 4. 反模式清单

1. quality 在 State 和 R 各乘一次。
2. 主矛盾强度同时进 N5 评分和 R 阻力。
3. HJB 内部再估一次交易成本。
4. ESS 把 F 的合力当权重乘入。
5. 置信度校准结果回写到 F/R，形成自强化闭环。

## 5. 验收

G1 审计读取 `docs/weight_ledger.json`，要求：
- 组件覆盖 `F/R/HJB/N5/ESS/d_star`；
- 每个组件有 `owner` 与 `forbidden_reweight`；
- `single_weight_fields` 覆盖 quality、reverse_force、contradiction_strength、transaction_cost、consistency。

满足即 `G1-U7 = PASS`。
