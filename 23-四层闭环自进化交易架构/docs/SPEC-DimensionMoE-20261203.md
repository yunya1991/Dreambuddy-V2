# SPEC: Dimension-MoE 分维度专家重构方案（2026-12-03）

> 触发：MoE router 塌缩根因诊断（专家冗余）。本 SPEC 只解决"专家如何真正分工"，
> 不改动已上线的 soft 等权（当前最优基线），任何新结构必须过 OOS 评测台 + 上线门禁。

## 0. 诊断结论（前置证据）

| 证据 | 数值 | 结论 |
| --- | --- | --- |
| 三专家参数 cos / relL2 | 0.25 / 1.23 | 参数确实分化 |
| 三专家预测相关 | 0.966–0.972 | **方向同质，差异只在幅度** |
| 三专家 mean\|move\| | 942 / 804 / 746 | 幅度差 45–72% |
| hard 路由选择 | 2000/2000 选 E1，max_w≈0.334 | 选择恒定 |
| 同 ckpt soft vs hard MAE | 510 vs 535 | 等权优于择优 |

根因：三专家**同输入（价格签名 + 全 36 因子）、同架构、同目标**，regime 只喂 router，
没有任何机制要求分工 → 学出同一份 alpha 的不同幅度。router 并列是冗余的症状。

## 1. 系统现状（事实，2026-12-03 核查）

### 1.1 36 外生因子与 8 个子维度

| 子维度 | 语义 | 因子数 | 代表因子 | 当前 3 维映射 | 数据状态 |
| --- | --- | --- | --- | --- | --- |
| C1 | 资金面/衍生品 | 7 | etf_flow, funding_rate, OI, 清算, 交易所流入 | fundamental | 正常 |
| C2 | 情绪/叙事 | 5 | fear_greed + 4 个 fg_* | **technical（语义错配）** | 正常 |
| C3 | 链上/网络 | 6 | 活跃地址, tx, 交易所余额, 盈利筹码, hashrate | fundamental | 正常 |
| C4 | 宏观日历 | 6 | cpi/ppi/nfp surprise, cut_prob, fed_funds, fomc | macro | **4 个恒零** |
| C6 | 估值/周期 | 4 | mvrv, nupl, puell, reserve_risk | fundamental | 正常 |
| C7 | 广度/流动性 | 3 | btc_dominance, 稳定币总量, 全市场涨幅 | **technical（语义错配）** | 正常 |
| C8 | 跨市场 | 3 | dxy, vix, spx | macro | **dxy/spx 恒零** |
| news | 信息面 | 2 | news_count, total_news_records | technical | 正常 |

锚点：`core/exogenous_data_bridge.py:534-579`；映射：`core/dimension_mapping.py:12-26`。

### 1.2 已识别的结构性缺陷

1. **3 维是 8→3 的语义哈希**：C2 情绪、C7 广度被归入 technical；C1 资金流、C6 估值归入
   fundamental。A_dim/head-sum 在共识期恒为 (3/8, 3/8, 2/8)，零信息（已证）。
2. **8 维力量评估器部分空转**：`core/dimension_force_evaluator.py` 已定义
   D1/D2/D4/C6/C7/C8/NEWS，但 D2 资金流 / D4 情绪无 source 映射 → 恒 neutral
   （认知记录 VM-1794212019968）。
3. **7 个因子恒零**：cpi/ppi/nfp_surprise、cut_prob、fomc_rate_change、dxy、spx。
   → C4 6 个中 4 个死、C8 3 个中 2 个死，不能直接建"宏观专家/跨市场专家"。
4. **MoE 三专家同构**：`_MoEDriftNet` 共享 cross-attn 配置，regime 只进 router
   （`neural_sde_model.py:351-423, 495-564`）；生产训练 hard 路由、无 balance/diversity 损失。
5. **微结构信号孤立**：6 组件 resistance 向量在阻力场链路，未进入 drift 的因子空间。

## 2. 外部经验（可落地结论）

| 来源 | 关键结论 | 对本系统的含义 |
| --- | --- | --- |
| DeepSeekMoE（arXiv:2401.06066） | 细粒度专家切分 + **shared expert** + expert-level balance loss `L=Σ f_i P_i` | 专家要小而多；保留一个共享专家承接共同 alpha；必须加负载均衡损失 |
| Expert Race（arXiv:2503.16057） | router similarity loss：最小化专家间相关矩阵非对角项 | 直接针对我们的问题（corr 0.97），用损失逼分化 |
| Timmermann, Optimal Forecast Combination under Regime Switching | **存在 regime 切换时，等权组合优于估计权重** | 等权是理论正解；要让"学出来的门控"赢，必须有可辨识的专家增量 |

推论：分工必须是**架构性**的（不同输入子集），不能靠损失从同一输入"学"出来；
学出来的门控只有在"专家误差低相关"时才有意义。

## 3. 方案（三层，按风险递增）

### P0 — 分类学 SSoT + 8 维读出口（低风险，先做）

1. 新增 `DIM_SPEC`（单一事实源）：8 维 × {factor_indices, active, 语义, 数据源}；
   死因子标 `inactive`，禁止静默当 0 参与。
2. A_dim / 维度力量改为**8 维直出**，不再压 3 维；CV gate 增加 8 维通道，3 维保留兼容。
3. 修 D2（资金流）/D4（情绪）的 source 映射，消灭"恒 neutral"。
4. 收益：不改模型结构，先把"信息在哪一维"测清楚，为 P1 定专家边界。

### P1 — Shared + Specialists 残差 MoE（核心）

结构：

```
drift = d_shared(x, all_factors)
        + Σ_k g_k · Δd_k(x, factors[DIM_k])      # k ∈ active dims（首批 6 个）
```

- `E_shared`：价格签名 + 全因子（必开，承接共同 alpha，对应"shared expert"）。
- `E_k`：价格签名 + **仅第 k 维因子子集**（独立 cross-attn 或 factor-mask），
  输入不同 → 分工是架构性的，不靠学。
- `Δd_k` 最后一层 **zero-init** → 训练起点等价 shared-only，最坏不劣于基线。
- 门控 `g_k = softmax_k(MLP([regime_onehot, dim_strength_k, availability_k]))`：
  输入从 3 维 one-hot 扩到 regime + 连续维度强度 + 可用性 mask。
- 损失：`task_loss + λ_bal·Σf_iP_i + λ_div·offdiag(Corr(E_i,E_j)) + λ_sparse·|g|`
  （balance 防塌缩、div 逼分化、sparse 保可解释）。

首批活跃维（数据可用）：C1 资金、C2 情绪、C3 链上、C6 估值、C7 广度、news；
C4/C8 待数据修复后启用（或先用代理变量，不建空专家）。

### P2 — regime gating（仅当 P1 过门禁）

在 P1 基础上加 transition / 波动率 / 维度离散度作为门控输入，重训路由。
若 P1 已证明等权最优，则不做。

## 4. 评测与门禁（复用现有设施）

对赌 arms：

| arm | 含义 | 预期 |
| --- | --- | --- |
| prod(soft) | 现生产 | 基准 |
| shared-only | 单专家，无特化 | ≈ 现模型 |
| shared + equal | 固定 g_k=1/K | 应 ≥ prod（集成收益） |
| shared + learned | 学出来门控 | 必须 > 上面两者才可上线 |

指标：Sharpe、最大回撤、换手、MAE；外加**维度消融**（逐个置零专家看 ΔSharpe，证明每个维度真赚钱）。
通过条件（沿用用户硬约束）：候选必须同时优于评测台基准与在线模型；
由 `core/promotion_gate.assess_candidate` 判定，`--promote` 才写主 ckpt；
月度退化自检继续跑。

## 5. 风险与前置

| 风险 | 缓解 |
| --- | --- |
| 数据不足 → 空专家 | availability mask + 先只上 6 个活跃维 |
| 参数变多 → 过拟合（现 ckpt 仅 346KB） | 每个专家是小 MLP；λ_sparse 控激活数 |
| 评测窗口噪声 | 滚动窗口 + 维度消融 + 多 step 稳健性 |
| 退化风险 | zero-init + 门禁 + 软等权基线保底 |

## 6. 验收标准

1. P0：8 维 A_dim 有判别力（跨样本 std > 0）、D2/D4 不再恒 neutral、死因子显式 inactive。
2. P1：`shared+learned` 在 OOS 上 Sharpe 与 MDD 双优于 `shared+equal` 与 `prod`；
   专家两两预测相关 < 0.9；每个活跃维的消融 ΔSharpe > 0。
3. 门禁通过后才 promote；否则保留 soft 等权。

## 7. 参考

- 本仓 `docs/FIXLIST-cross-validation-mult-degraded-20261202.md` §8（router 塌缩全链路证据）
- DeepSeekMoE: arXiv:2401.06066；Expert Race: arXiv:2503.16057；
  Timmermann, Optimal Forecast Combination Under Regime Switching.
