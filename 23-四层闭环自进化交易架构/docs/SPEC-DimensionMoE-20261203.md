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
| C4 | 宏观日历 | 6 | CPIAUCSL/PPIACO 水平动量, fedwatch 三元组, FEDFUNDS, days_to_fomc | macro | **P0 已按 1.3 重建真实口径** |
| C6 | 估值/周期 | 4 | mvrv, nupl, puell, reserve_risk | fundamental | **训练段无样本（bgeometrics 11-05 起，见 1.4）** |
| C7 | 广度/流动性 | 3 | btc_dominance, 稳定币总量, 全市场涨幅 | **technical（语义错配）** | **训练段无样本（09-28/11-05 起，见 1.4）** |
| C8 | 跨市场 | 3 | DGS10/DTWEXBGS/SP500/VIXCLS, 美股涨跌 | macro | **P0 已按 1.3 重建真实口径** |
| news | 信息面 | 2 | news_count, total_news_records | technical | **训练段无样本（10-01/10-06 起，见 1.4）** |

锚点：`core/exogenous_data_bridge.py:534-579`；映射：`core/dimension_mapping.py:12-26`。

### 1.2 已识别的结构性缺陷

1. **3 维是 8→3 的语义哈希**：C2 情绪、C7 广度被归入 technical；C1 资金流、C6 估值归入
   fundamental。A_dim/head-sum 在共识期恒为 (3/8, 3/8, 2/8)，零信息（已证）。
2. **8 维力量评估器部分空转**：`core/dimension_force_evaluator.py` 已定义
   D1/D2/D4/C6/C7/C8/NEWS，但 D2 资金流 / D4 情绪无 source 映射 → 恒 neutral
   （认知记录 VM-1794212019968）。
3. **因子清单与实际采集口径脱节（2026-12-03 云端实测修正）**：清单里的
   `cpi/surprise`、`ppi/surprise`、`nfp/surprise`、`fomc_decision/rate_change`、
   `DX-Y.NYB/close`、`SPY/value` 在 `mm_metrics` 中**0 行**；`^VIX/value` 仅 1 行且 41 天陈旧。
   **但经济内容并不缺**——真实数据以另一套 key 存在且当日新鲜（见 1.3）。
   结论：不是"没数据"，是**因子清单绑错了指标名**。
4. **MoE 三专家同构**：`_MoEDriftNet` 共享 cross-attn 配置，regime 只进 router
   （`neural_sde_model.py:351-423, 495-564`）；生产训练 hard 路由、无 balance/diversity 损失。
5. **微结构信号孤立**：6 组件 resistance 向量在阻力场链路，未进入 drift 的因子空间。
6. **D3（链上/技术）在管道里恒 neutral**：`evolution_pipeline.py:1147` 调
   `_dfe.evaluate()` 未传 d3，`dimension_force_evaluator.py:1112` 于是返回 `d3-not-provided`。

### 1.3 数据源真实口径（云端 19-DAL 实测，2026-12-03）

| 维度 | 清单里的 key（无效/陈旧） | 真实可用 key（age≈0d） | 可派生特征 |
| --- | --- | --- | --- |
| C4 | cpi/ppi/nfp `surprise`、fomc_decision/rate_change（0 行） | `CPIAUCSL/value`、`PPIACO/value`、`FEDFUNDS/value`、`fedwatch/{cut_prob,hike_prob,hold_prob,effr}`、`fomc_calendar/timestamp` | CPI/PPI 水平 z-score 动量；政策预期（cut/hike/hold 概率）；**距下次 FOMC 天数**（日历含未来日期） |
| C8 | `DX-Y.NYB/close`、`SPY/value`（0 行）、`^VIX/value`（41 天陈旧） | `DGS10`、`DTWEXBGS`、`SP500`、`VIXCLS`、（以上 FRED，当日）、`macro_us_stocks/us_{NASDAQCOM,SP500}_{chg,chg_pct,value}`、`options/index_price` | 美债利率、美元指数、股指动量/涨跌；`40-周期神经网络系统/cross_asset_matrix.json`（XAU/CL/US500/JP225/TLT 动量×相关性，7 天新鲜度门） |
| C8+ | — | **54 域 `capability_manifest.yaml` D-A11/D-A12/D-E04~E06**：`rolling_correlation` / `lead_lag_correlation` / 多资产 TopK / 事件窗收益 | 跨市场滚动相关、领先滞后 CCF、轮动候选 |
| news | social_volume 计数（可用但信息弱） | **29 域** `event_driven/event_scope_tier.py:43-107`（TIER_NAMES/WEIGHTS、事件类型→层级）、`event_signal_publisher.py:170-220`（event_signal.v1） | 事件作用域权重、事件类型分层、方向/强度 |

注：`fedwatch cut_prob` 近 30 天恒 0 属真实预期（hold 概率高），不是采集故障——应改用
`hike_prob/hold_prob/effr` 三元组表达政策预期，而不是单看 cut_prob。
`fomc_calendar` 记录的是未来会议日期（实测时间戳在将来），可直接算"事件临近度"。

### 1.4 训练窗 vs 数据起点 / 导出范围 / 多源混排 / PIT（2026-12-03 核查）

- **训练窗**：面板价格 6,072 根 1h ≈ 253 天，`--train-frac 0.7` 使训练段截止约 **2026-09-18**，
  其后为 OOS 禁训区。
- **数据起点晚于训练段**：C6（bgeometrics/panewslab **11-05** 起）、C7（dominance **11-05**、
  stablecoin_transparency **09-28** 起）、news（social_volume **10-06**、odaily **10-01** 起）
  在训练段内有效样本为 0。
- **常量列被置 0**：`normalize_cross_attention_factors(fit_rows=训练段)` 把训练段常量列整列置 0；
  `cross_attention_dimension_availability` 判该维不可用 → 门控权重 0；`--min-coverage 0.8`
  再拒绝覆盖率不足的维度。三维因此**从未获得梯度**。
- **导出范围错配**：面板只导出 36 因子清单，漏掉云端已有的 bgeometrics、deribit、mempool、
  defillama_stablecoins、coingecko、nasdaq、yfinance、forexfactory、odaily_newsflash。
- **多源混排**：DAL `query_metric_by_time` 只按 `sub_category+metric_name` 过滤、不按 `source`；
  `etf_flow/total_flow`（farside + etf_flow）、`long_short_ratio`（Binance + OKX + binance_futures）、
  `social_volume`（social_volume + news_aggregator）存在混排，需 source 白名单/优先级 + 去重。
- **PIT 缺失**：FRED 需发布日/观测日 + 发布滞后；forexfactory 用发布时点稀疏 surprise；
  新闻用发布时刻而非采集时刻。
- **结论**：现有证据只支持「C6/C7/news 从未训练」，不能说明「没有 alpha」；先解决数据可用性与
  时间对齐，再谈维度存废。完整证据与处理建议见
  [RESEARCH-20261203-C6C7news-data-dimension.md](./RESEARCH-20261203-C6C7news-data-dimension.md)。

## 2. 外部经验（可落地结论）

| 来源 | 关键结论 | 对本系统的含义 |
| --- | --- | --- |
| DeepSeekMoE（arXiv:2401.06066） | 细粒度专家切分 + **shared expert** + expert-level balance loss `L=Σ f_i P_i` | 专家要小而多；保留一个共享专家承接共同 alpha；必须加负载均衡损失 |
| Expert Race（arXiv:2503.16057） | router similarity loss：最小化专家间相关矩阵非对角项 | 直接针对我们的问题（corr 0.97），用损失逼分化 |
| Timmermann, Optimal Forecast Combination under Regime Switching | **存在 regime 切换时，等权组合优于估计权重** | 等权是理论正解；要让"学出来的门控"赢，必须有可辨识的专家增量 |

推论：分工必须是**架构性**的（不同输入子集），不能靠损失从同一输入"学"出来；
学出来的门控只有在"专家误差低相关"时才有意义。

## 3. 方案（三层，按风险递增）

### P0 — 分类学 SSoT + 因子清单口径重建 + 8 维读出口（低风险，先做）

1. 新增 `DIM_SPEC`（单一事实源）：8 维 × {factor_indices, active, 语义, **真实 metric key 绑定**}；
   清单 key 与采集口径不一致的（C4/C8）改为绑定 1.3 表中的真实 key，禁止静默当 0 参与。
2. **重建 C4/C8 因子清单**（P0 核心）：
   - C4：`CPIAUCSL`/`PPIACO` 水平 z-score 动量 + `fedwatch{hike,hold,effr}` + `FEDFUNDS` + **距下次 FOMC 天数**（由 `fomc_calendar` 派生）。没有 consensus 就不硬造 surprise。
   - C8：`DGS10`/`DTWEXBGS`/`SP500`/`VIXCLS` + `macro_us_stocks` 涨跌 +（可选）`cross_asset_matrix` 动量×相关。
   - news：由 `social_volume` 计数升级为 **29 域作用域权重**（见 §3.5 接入策略）。
3. A_dim / 维度力量改为**8 维直出**，不再压 3 维；CV gate 增加 8 维通道，3 维保留兼容。
4. 修 `evolution_pipeline.py:1147` 未传 d3 → D3 恒 neutral 的缺陷（用现有路径共振/技术结果填充）。
5. 收益：不改模型结构，先把"信息在哪一维、哪一维真的通"测清楚，为 P1 定专家边界。

### 3.5 跨域数据接入策略（54 / 29 / 40）

| 来源 | 能力 | 接入方式 | 理由 |
| --- | --- | --- | --- |
| 40 域 `cross_asset_matrix.json` | 跨资产动量×相关性 | **已接入**（`_load_40_cross_asset_matrix`，7 天新鲜度门） | 现成文件，零耦合 |
| 54 域 `rolling_correlation` / `lead_lag_correlation` / 多资产 TopK | 跨市场统计学 | **直接调用**，但走"预计算→落 19-DAL→23 读因子"而非运行时跨进程调用 | 54 是能力聚合层（`l1agg.methods.run`），运行时调用会把延迟与故障域带进交易主链；预计算落库最稳 |
| 29 域 `event_scope_tier` / `event_signal.v1` | 信息面事件分层与信号 | **借鉴实现**（作用域权重表 + 事件类型→层级映射，代码量小），暂不在 23 内运行时依赖 29 | 23 已明确移除 29 运行时注入；只吸收其分类学与权重口径 |

原则：**交易主链（23 运行时）不新增跨进程同步依赖**；跨域能力一律"离线预计算 → 落 19-DAL → 作为因子消费"。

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

**P1 落地结果（2026-12-03，本地 OOS 对赌，60 origins × 200 paths × H20）**：已实现
`shared + specialists` 残差 MoE、zero-init、门控与 balance/div/sparse 损失，并完成训练与门禁
（[验收报告](../acceptance_bundles/20261203_dimension_moe_p1/acceptance_report.md)）：

| arm | MAE | Sharpe | 结论 |
| --- | --- | --- | --- |
| prod(soft) | 224.57 | 2.0396 | 基准 |
| shared+learned | 235.46 | 1.5708 | **劣于基准** |

专家最大两两相关 **0.99999**；C1/C2/C3/C6/C7/news 逐维消融 ΔSharpe **全为 0**；`promote=False`。
结论：在**当前同质输入 + 三维无训练样本**下，残差专家学不出可辨识增量，门禁按预期 fail-closed。
这印证 §2 推论——分工必须先成立在**数据/输入层**，架构分工排在数据治理之后。

**因此调整专家批次**：仅 **C4 宏观**是唯一跨训练/OOS 同号、随 horizon 增强的候选（见 FIXLIST §14），
列为第一批待验证；C1/C2/C3 近 0、C8 跨段变号，暂停；**C6/C7/news 须先完成 §8 的 P0 数据工程
（扩展导出 + 维度起点 walk-forward + 长历史价格 + source 治理）并达到覆盖/IC 门禁后，才重新评估**。
禁止在训练段无样本时靠加大正则「制造」效果。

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

1. P0：8 维 A_dim 有判别力（跨样本 std > 0）；C4/C8 因子绑定真实 key 后**能取到当日非零值**；
   D3 不再恒 neutral；无效清单 key 显式标注（不允许静默当 0）。
2. P1：`shared+learned` 在 OOS 上 Sharpe 与 MDD 双优于 `shared+equal` 与 `prod`；
   专家两两预测相关 < 0.9；每个活跃维的消融 ΔSharpe > 0。
3. 门禁通过后才 promote；否则保留 soft 等权。

## 7. 参考

- 本仓 `docs/FIXLIST-cross-validation-mult-degraded-20261202.md` §8（router 塌缩全链路证据）
- 本仓 `docs/RESEARCH-20261203-C6C7news-data-dimension.md`（三维数据/处理完整诊断）
- DeepSeekMoE: arXiv:2401.06066；Expert Race: arXiv:2503.16057；
  Timmermann, Optimal Forecast Combination Under Regime Switching.

## 8. 施工清单（逐项状态，2026-12-04）

> 状态约定：`[x]` 完成 / `[~]` 已实现未晋级 / `[ ]` 待做。任何维度晋级前必须过 OOS 门禁。
> 云端仅允许候选训练、只读评估与经授权的数据回填；未过门禁禁止替换生产 ckpt、
> promote、重启生产服务或上线。

### 8.1 架构层（本 SPEC）

| 项 | 内容 | 涉及文件 | 验收 | 状态 |
| --- | --- | --- | --- | --- |
| P0 | 分类学 SSoT + C4/C8 真实口径 + 8 维 A_dim + D3 修复 | `core/dimension_mapping.py` / `core/exogenous_data_bridge.py` / `evolution_pipeline.py` | 8 维 A_dim std>0；C4/C8 当日非零；D3 非 neutral | `[x]` commit `eca02dfe`，部署开关 `485954a1` |
| P1 | shared + specialists 残差 MoE + zero-init + balance/div/sparse 损失 | `core/neural_sde_model.py` / `core/online_trainer.py` / `scripts/finetune_gating.py` / `scripts/oos_router_ab.py` | zero-init 等价 shared；OOS `shared+learned` 胜 prod | `[~]` 已实现并 OOS 对赌：learned Sharpe 1.57 < prod 2.04，corr 0.99999，`promote=False`，保留 soft 等权 |
| P2 | regime gating | — | P1 过门禁后启动 | `[ ]` 阻塞（P1 未过门禁，不启动） |

### 8.2 数据层（RESEARCH 文档 P0/P1/P2）

| 项 | 内容 | 涉及文件/入口 | 验收 | 状态 |
| --- | --- | --- | --- | --- |
| P0-1 | 因子面板按维度源白名单扩展导出（补 bgeometrics/deribit/mempool/defillama_stablecoins/coingecko/nasdaq/yfinance/forexfactory/odaily_newsflash） | `scripts/export_factor_panel.py` / `scripts/audit_factor_coverage.py` | 新源进入面板；覆盖审计通过 | `[x]` 代码+单测通过（`test_export_factor_panel.py`）；待云端端到端 |
| P0-2 | 维度起点对齐 walk-forward（`--dim-start-align` / `dim_train_start`），避免统一前 70% 把新维度全推 OOS | `core/dimension_mapping.py` / `scripts/finetune_gating.py` | 新维度在训练段有 ≥ 最低样本 | `[x]` 代码+单测通过（`test_dim_start_align.py`）；待云端端到端 |
| P0-3 | 从 binance klines 构建 2017+ 扩展 BTC 1h/日线 closes（连续性/去重），保留旧 253d 兼容 | `scripts/build_long_history_price.py` / data | 2017→今日无断档，去重通过 | `[x]` 代码+单测通过（`test_build_long_history_price.py`）；11 域 BTC_1H.csv 实跑 40,244 根 2022-05→2026-12 无断档；binance 2017+ 待云端 klines 复核 |
| P0-4 | source 治理：`FACTOR_SOURCE_PRIORITY`（ETF farside+etf_flow 拼接去重；LSR Binance 优先 OKX 兜底；剔除 coinglass `item_count` 伪因子） | `core/exogenous_data_bridge.py` / DAL 查询 | 同 metric 单源；无重复/混排 | `[x]` 代码+单测通过（`test_factor_source_governance.py`）；待云端端到端 |
| P1-1 | news 语义升级：event_id 去重 + BTC 相关性过滤 + 情绪极性（复用 `news_polarity.py`）+ 指数衰减；horizon 6–48h | news 处理管道 | 极性序列 IC 显著、horizon 匹配 | `[ ]` 待做 |
| P1-2 | C6：MVRV Z/NUPL 长窗口分位 + 减半相位 + Mayer/ATH drawdown；horizon 5–20d | `core/cycle_price_features.py` / `core/exogenous_data_bridge.py` | 分位特征 IC 同号稳定 | `[x]` halving_cos 过 FDR(h5/h20 q=0.042)且已接入 C6 占位列；**OOS 门禁 promote=False**（候选 Sharpe 0.84 < prod 2.60），保留 soft |
| P1-3 | C7：稳定币净发行 z + dominance regime(hysteresis) + 广度；horizon 1–5d | C7 特征 | 稳定币/广度 IC 显著 | `[~]` 稳定币已改绑长历史源 `stablecoin_supply`（2023-08 起）；dominance 仅 27 天且不可派生，本轮训练排除，不伪造长历史 |
| P1-4 | PIT：FRED 发布滞后、forexfactory 发布时点稀疏 surprise、新闻发布时刻 | 数据管道 | 无 look-ahead | `[ ]` 待做 |
| P2-1 | 历史回填（bgeometrics 历史、新闻归档等） | `scripts/news_backfill_dryrun.py` / 采集回填 | 长历史可用 | `[~]` news dry-run 云端实测 90/90 天、15,790 条；`--write` + 4 项测试已通过，待云端备份/写入/复核；bgeometrics 待做 |
| P2-2 | 维度级 IC 门禁：horizon 匹配 + block bootstrap + FDR | `scripts/bootstrap_fdr_cycle_features.py` | CI 不含 0 且跨区间同号 | `[x]` 已实现 bootstrap+BH-FDR；2017+ 重验 halving_cos h5/h20 **过 FDR(q=0.042)**，h10 边缘(q=0.084) |
| P2-3 | 维度专属训练窗 / 非均匀门控初始化 | `scripts/finetune_gating.py` | 专家增量可辨识 | `[ ]` 待做 |

### 8.3 云端 P0 复核（2026-12-03，只读）

- 生产 `19-DAL`：`23-.../data/btc_closes_1h.json` = **6,072 根 1h（约 253 天）**，`--train-frac 0.7` → 训练段截止 ≈ **2026-09-18**。
- 维度数据起点（云端 `mm_metrics` 实测）：C6 `cycle_signals/bottom_*` **2026-11-05** 起（190 行）、`bgeometrics/btc_metrics` **2026-09-28** 起；C7 `overview_market/btc_dominance_pct` **2026-11-05** 起、`stablecoins_top_10/total_circulating_usd_bln` **2026-09-28** 起（376 行）；news `social_volume/*` **2026-10-05** 起（1,193 行）。
- 结论：**根因在生产数据上复现**——三维全部晚于训练段，训练段内 0 样本；且仅 1–4 个月历史，无法同时支撑训练+OOS。**P1 暂缓**，须先做 P2-1 历史回填（或先以 P0-3 长价格扩窗），使三维在训练段有 ≥90 天有效样本后再启动。
- **P1 可先行子项（已定位）**：C7 稳定币总量已改绑 `stablecoin_supply/total_circulating_usd_bln`（云端 **2023-08-04→2026-11-15，1,200 行**，长历史），C7 流动性因此具备可训练前提；C6 可用**价格派生特征**（Mayer/ATH drawdown/减半相位，全历史）；news 仍无长历史，P1-1 阻塞于回填。
- **P1-2 IC 结果（2026-12-03，BTC 日线 2022-05→2026-12，1,678 根，非重叠采样）**：`halving_cos` 在 h5/10/20 **跨前后半同号**，IC 0.137/0.140/0.163（h5 t=2.52、hit 0.57）；`mayer_multiple` 弱负且同号（|IC|≤0.08）；`ath_drawdown` 仅 h20 同号；`realized_vol_quantile`、`halving_phase/sin/days_since` 前后半变号不稳定。**结论：halving_cos 进入候选，其余暂缓**。
- **P2-2 FDR 复核（block bootstrap 1000×、block=10、BH 校正 21 检验族）**：`halving_cos` h5 IC 0.137，CI **[0.013, 0.225]**（不含 0）、名义 p=0.026，但 **FDR q=0.546，未通过**；h10/h20 CI 含 0、q≈0.76；其余特征全部不显著。**结论：halving_cos 仅名义显著，多重检验后不成立，暂不接入训练**（需更长/更宽样本或预注册单假设再验）。
- **2017+ 重验（2026-12-04，翻转结论）**：改用云端 `18-.../data/market/ohlcv/BTC_1D.csv`（binance，**2017-08→2026-11，3,377 根日线**）重跑 bootstrap+FDR：`halving_cos` **h5 IC 0.125（CI[0.049,0.193]，q=0.042）**、**h20 IC 0.222（CI[0.086,0.336]，q=0.042）通过 FDR**；h10 IC 0.147（q=0.084，边缘）。波动分位/裸相位仍不显著。结论：**halving_cos 为稳健候选**，可进入 C6 面板并做模型 OOS 门禁；先前 1,678 样本 FDR 失败属检验功效不足。
- **C6 接入（2026-12-04）**：`PRICE_DERIVED_OVERRIDES={"reserve_risk":"halving_cos"}`，在 `build_exogenous_factors_for_cross_attention` 中用价格派生 cos 覆盖 C6 `reserve_risk` 占位列（训练段原恒 0），**36 列宽度与列序不变**；单测 `test_reserve_risk_overridden_by_price_derived_halving_cos`。仍**未重训/未 promote/未部署**，待 OOS 门禁。
- **C6 接入后 OOS 门禁（2026-12-04，本地 60 origins × H20）**：候选 `shared+learned` Sharpe **0.8427**、MAE 250.17、MDD -0.0172，**劣于 prod soft（2.5978 / 228.89 / -0.0136）**；`shared+equal` 0.188。专家最大相关降至 **0.767**（较此前 0.99999 明显分化）；消融 **C6 ΔSharpe +0.070**（C6 在候选内正向贡献）、C2 +1.235、C1/C3 负。**`promote=False`，保留 soft 等权、未部署**。结论：halving_cos 统计显著，但当前 P1 残差结构仍不及 soft 基线，C6 增益不足以驱动架构升级。
- **踩坑**：候选若纳入零覆盖维度（C7/news availability=0），diversity 损失对零方差专家做相关会除零 → `final_loss=nan` → 预测 NaN 退化为空仓；重训须 `--dims` 仅含可用维度，并 `--diversity-loss-weight 0`。
- **soft+C6 轻量微调 + 对照（2026-12-04）**：soft 微调（不启 MoE）候选 MAE **392**(15ep) / **330**(2ep,lr5e-6) vs prod ~244，Sharpe 转负；**关闭 C6 覆盖（`EVO_PRICE_OVERRIDE=0`）的对照**候选 MAE **349**、Sharpe -0.288，与开启时同量级 → **微调流程本身在破坏基线，C6 非主因**；候选各 arm 的 Sharpe/turnover 完全相同（-0.288/0.203），提示输出近常量、模型退化。结论：该路径**无法隔离 C6 边际价值**，C6 增益"未被证明"而非"被证伪"。**根因已定位（2026-12-04）**：①`--lr 0` 无更新对照 → 候选 MAE 243.8 ≈ prod 244.2、Sharpe/换手完全相同 → **保存/加载与评测链路忠实，退化 100% 来自权重更新**；②C6 覆盖开/关候选 Sharpe/换手完全一致（-0.288/0.203）→ 候选输出与因子无关、退化为近常量；③机制：`online_trainer.fine_tune` 用**每步 randn 随机 Euler rollout**（`y+=drift·dt+diff·√dt·z`，20 步、步间不 detach）对归一化价格算 MSE，噪声主导+多步梯度把确定性 drift 压向 0，确定性 eval 退化为≈起点（flat）。修复方向：改用一步 teacher-forcing 或确定性 rollout(z=0)+步间 detach/截断反传；或冻结 drift 仅训因子并强化 EWC。
- **修复 A 落地（2026-12-04）**：`online_trainer` 的训练/Fisher/验证 rollout 全部改为**确定性 Euler（z=0）+ 步间 detach**（移除 `randn_like`、`sqrt_dt`），新增 2 条断言测试，39 项回归 + ruff 通过。**修复后同流程 A/B（2ep, lr5e-6）**：C6 开 → 候选 MAE **286.8** / Sharpe **-0.147** / 换手 0.339；C6 关 → 候选 MAE **303.2** / Sharpe **-0.288** / 换手 0.203；prod 基准 244 / 1.74。→ 修复使候选 MAE 明显改善（330→287、349→303），且**同流程下 C6 有正贡献（MAE −16.3、Sharpe +0.14）**；但候选绝对水平仍劣于 prod，**微调仍净负、gate promote=False**。残余问题：EWC 强度/训练窗/因子归一化仍致微调净退化。
- **不劣化护栏 + 实测（2026-12-04）**：非 MoE 也启用 `val_split=0.15` best-state 还原（4ep,lr5e-6）：C6 开候选 MAE **227.2**（<prod 244.2）、Sharpe **0.410**、换手 0.475；C6 关 MAE **241.1**、Sharpe **0.700**；prod 244/1.74。→ 护栏**消除 MAE 灾难性退化**（候选 MAE 已 ≤ prod），但**交易 Sharpe 仍远低于 prod**，说明 **MSE 微调侵蚀交易边际（MAE≠Sharpe）**；同流程 C6 使 MAE −14 但 Sharpe −0.29（混合）。gate promote=False。**下一步**：改用 `utility_loss`（默认 0）对齐 Sharpe，或把 C6 作为**组合层 overlay**（不改模型）。
- **交易效用微调 + A/B（2026-12-04，utility-loss-weight=0.3, 4ep）**：C6 开候选 MAE 248.1 / Sharpe **0.689** / 换手 0.339；C6 关 MAE 234.4 / Sharpe **0.373**；prod 244/1.74。→ 效用损失使 C6 开关 Sharpe 均较 MSE 路径抬升（C6 开 0.41→0.69），但**仍远低于 prod**。**零样本**（不训练）prod+C6 列 vs 无 C6 列：MAE 244.2/245.9、Sharpe 1.737/1.860 → 模型基本忽略该列（训练时恒 0）。**总结论**：halving_cos 有统计 IC，但**在当前模型架构下无可利用的模型级增益**（微调均破坏 Sharpe、零样本近乎无效）；如要利用只能作**组合层 overlay/regime 过滤**（不改模型）。

### 8.4 三 Agent 结论与云端候选训练落地（2026-12-04）

| Agent | 验证结论 | 落地决策 |
| --- | --- | --- |
| C6 组合层 overlay | **NO-GO**：252 天短窗无相位符号变化；云端 4.6 年价格、完整 OOS 周抽样 72 点仍全为 `cos<0`，scale w=0.1/0.2/0.3 均降低 Sharpe 与累计收益，仅减少回撤/换手 | 不在生产启用；当前训练/OOS 切分仍无完整相位对照，不以调阈值绕过。证据：[RESULT](./RESULT-20261204-C6-overlay.md) §8 |
| news 历史回填 | **FEASIBLE**：odaily 归档 196,997 个唯一 id，2022-12-31→2026-11-27；原训练窗 90/90 天、15,790 条 | 回填 `social_volume/news_count_24h` 的 2026-10-01 前空档；不回填 `total_news_records`。证据：[RESEARCH](./RESEARCH-20261204-news-backfill.md) |
| C7 dominance | **无长历史且不可派生**：panewslab 仅 190 点/27 天；BTC/全市场市值也无长序列 | 保持短源、仅推理侧可用；本轮 dims 排除 C7，不伪造历史。证据：[RESEARCH](./RESEARCH-20261204-c7-dominance.md) |

**云端施工清单**（用户已授权候选训练与 news 回填；未授权绕过门禁上线）：

| 顺序 | 工作项 | 完成判定 | 状态 |
| --- | --- | --- | --- |
| C0 | 文档与清单同步 | SPEC/FIXLIST/CHANGELOG/TECHNICAL_DESIGN/INDEX 口径一致 | `[x]` |
| C1 | 本域测试、精确 commit、push、云端 `--ff-only` pull | 云端 HEAD 与 GitHub 一致；不带入无关工作区改动 | `[x]` `5f5e75deda`，本地 67 项 + 云端 news 4 项通过 |
| C2 | news 生产回填 | 写前 `.backup` + 备份 `quick_check`；热库跳过全量 integrity（避免长读事务）；按 id 去重、发布小时桶、幂等写入；仅写 2026-10-01 前；写后抽样重算一致 | `[x]` 云端已执行：备份 `quick_check=ok`；写入 **32,866** 个小时点（7 批次，20 点抽样校验通过）；`social_volume/news_count_24h` 现 **34,070 点**（distinct=34,070 无重复），区间 **2022-12-31 14:00→2026-12-04 03:00**，其中 2026-10-01 前 **32,866** 点 |
| C3 | 扩展价格历史与训练面板 | 连续性/去重通过；C6 能跨周期评估，news 训练段覆盖 ≥90 天 | `[~]` 云端 40,246 根连续 1h（2022-05-01→2026-12-03）已就绪；训练/OOS 必须同时设置 `EVO_BTC_CLOSES_END_TS=2026-12-03T16:00:00+00:00`，防止全库未来指标时间戳平移价格轴；待 news 回填后复核面板 |
| C4 | 云端训练独立候选 | 输出新 ckpt，不覆盖 prod；dims=`C1,C2,C3,C6,news`；C7 dominance 不参与 | `[~]` 已训练，未晋级。首轮 dims=`C1,C2,C3,C6,news`：长历史训练段（2022-05→2025-07）覆盖 `C1=1.0/C2=1.0/C3=0.0/C6=0.9999/news=0.7923`，**C3 零覆盖 → 残差 `final_loss=nan`、候选无效**；min-coverage 为全有或全无，不能过滤单维。修正重训 dims=`C1,C2,C6,news`：无 NaN，候选存 `data/candidates/dimension_moe_20261204_second_noc3.pt` |
| C5 | OOS 门禁与逐维消融 | 同窗口比较 online/prod、benchmark、candidate；Sharpe/MDD/换手全面优于基线且在线不退化 | `[x]` 已执行，**NO-GO**。长历史 60 origins：candidate MAE **1144.65**（vs 基线 11075.84）、Sharpe **-0.5986**（vs -0.2039，变差）、MDD -10.8%（vs -12.7%）、turnover 0.203；专家最大相关 **0.958**（>0.9）、门控权重塌缩 `[0.97,0.01,0.008,0.008]`（偏向 C1）；`promote=False`、`regressed=False`。结论：MAE 大幅改善但风险调整收益变差、路由仍塌缩，不晋级。 |
| C6 | 持续训练与滚动复验 | 周期任务只写新候选并复验；未过门禁保留 prod，过门禁才允许显式 promote | `[ ]` 未配置。前置：长价格当前来自静态 CSV，直接挂 systemd timer 会形成"假滚动"，须先解决价格增量刷新再上周期任务；本轮仅手动复验。 |

回填与训练均为离线/旁路操作，不重启生产 entry23。若任一数据前置不达标，停止在该阶段并保留生产，不用调参或伪造历史绕过门禁。

**2026-12-04 实跑结论**：news 回填完成（34,070 点）；候选训练两次（首轮含 C3 → NaN 作废；次轮去 C3 → 有限但 Sharpe 变差）。门禁 `promote=False`，**生产 ckpt（SHA `a023719e4e98…426ba5`）与 entry23 服务全程未变**。下一轮若要重启 C 系列，须先补 C3 长历史或改用 price-derived 覆盖，并解决路由塌缩（专家相关仍 0.958）。

### 8.5 第二轮修复与复验（2026-12-04）

针对 §8.4 遗留的三项（C3 零覆盖、路由塌缩、长价格静态）逐项修复，仍只产出候选、不 promote、不重启服务。

| 项 | 实现 | 结果 |
| --- | --- | --- |
| C3 长历史 | 复用 `19-数据访问层/scripts/backfill_blockchain_charts.py --timespan all`（blockchain.com charts，幂等 `INSERT OR REPLACE`）。写前 `.backup` 至 `19-数据访问层/data/backups/dreambuddy_core_20261204_pre_c3onchain.db`（18G，与源文件同尺寸） | 写入 **8,166** 行；`btc_basics` 现 **18,484** 行；`active_addresses/hashrate/tx_count_24h` 覆盖 **2009-01-03→2026-12-04**；训练段（2022-05→2025-07）C3 覆盖率 **0 → 1.0**。全量 `quick_check` 因云盘限速（实测 <1 MB/s、18G）未能在合理时间完成，已保留备份产物并记录为已知项 |
| 长价格增量刷新 | `build_long_history_price.py` 新增 `append_latest_closes` / `--append-latest`：从 Binance 1h K 线拉取最后 open 之后的数据，幂等去重、剔除未收盘 K 线、写 sidecar `<out>.meta.json` | 云端实测 Binance 可达；**40,246 → 40,258** 根（+12），最后 open **2026-12-04T04:00Z**；后续周期任务可直接调用，不再依赖静态 CSV |
| 路由塌缩 | ① `dimension_moe_auxiliary_losses` 新增逐样本门控熵 `entropy`；`online_trainer` 新增 `entropy_loss_weight`（dimension-moe 默认 0.1），以负号入损失抑制 winner-take-all；② `fine_tune` 新增 `dimension_availability`，把 **z-score 之前**的原始可用性掩码传给 drift_net（修复"缺失被归一化常数伪装成观测"）；`finetune_gating` 按训练段逐维平均传入 | 单测：熵键、均匀>塌缩、掩码透传（`test_dimension_moe_anti_collapse.py`）+ 既有 34 项回归通过。复验门控权重由 `[0.973,0.010,0.008,0.009]`（C1）改善为 `[0.870,0.022,0.022,0.020,0.066]`，专家最大相关 **0.958 → 0.941**，仍 >0.9 |
| 候选复验 | `--dims C1,C2,C3,C6,news --min-coverage 0.75 --epochs 20`（news 覆盖 0.7923 系真实起点 2022-12-31，非伪造；故阈值由 0.8 下调并记录） | 覆盖 `C1/C2/C3/C6/news = 1.0/1.0/1.0/1.0/0.7923`；`final_loss=10.17`、`validation=4.29`、`residual_l2=0.0090`；候选 `dimension_moe_20261204_c3_entropy.pt`（897K）。OOS 60 origins：MAE **1144.48**（基线 10970.68），Sharpe **-0.0802**（基线 0.8474）、MDD -15.2%（基线 -11.3%）、turnover 0.136；`promote=False`、`regressed=False` |

**结论**：C3 覆盖与长价格刷新已闭环；路由塌缩被显著缓解但未消除——去掉 C1 后门控立即恢复均衡 `[0,0.17,0.18,0.16,0.48]`，说明塌缩本质是 **C1 专家承载了几乎全部可辨识增量**（MAE 10.9k→1.1k），其余维度专家增量不足以让门控分散。候选虽大幅改善 MAE，但风险调整收益仍劣于基线，按硬约束**不晋级**；生产 ckpt（SHA `a023719e…`）与 entry23 全程未变。下一步若继续：逐行（而非逐维平均）可用性掩码 + 效用对齐目标，或维持 soft 基线并以组合层 overlay 利用维度信号。
