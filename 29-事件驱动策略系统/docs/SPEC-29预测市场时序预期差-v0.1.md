# SPEC — 29 事件驱动策略：预测市场时序特征与预期差信号（v0.1）

> **状态**：Draft（待评审，未实现）
> **日期**：2026-12-01
> **范围**：29-事件驱动策略系统（消费与建模）、18-数据获取中心（采集开启与回填）、19-数据访问层（只读查询）、54-L1架构能力聚合层（联想/shadow）、39-金融语义蒸馏系统（新闻强度/四要素/政策）
> **关联**：`SPEC-29二层门禁与新闻驱动-v0.1.md`、`SPEC-Phase2-扩展事件类型与双轨制触发.md`、49-交易框架协议

---

## 0. 一句话结论

新闻是**落地结果**，预测市场是**事前市场共识**：

- 共识与落地**无差异** → 利好/利空已被定价 → 市场反应小；
- 共识与落地**差异大** → 预期差 → 波动放大、方向明确；
- 预测市场**时序**（隐含概率的 MA、斜率、动量、共识偏移）能**早于新闻**发现预期变化，刻画「市场共识及其变化」。

本 SPEC 的目标：把上面三个逻辑变成 29 域可计算、可回放、可淘汰的**特征族**，而不是再造一套开仓逻辑。预测市场信号在过闸门之前**永久处于 shadow**，只做证据与门禁，不做方向开仓。

---

## 1. 背景与问题

### 1.1 现有能力（代码事实）

| 事实 | 位置 |
|---|---|
| 18 统一采集 Polymarket / Kalshi，归一化后经 19 DAL 写入 | [\_shared.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/18-数据获取中心/data_center/collectors/prediction/_shared.py)、[polymarket_collector.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/18-数据获取中心/data_center/collectors/prediction/polymarket_collector.py)、[kalshi_collector.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/18-数据获取中心/data_center/collectors/prediction/kalshi_collector.py) |
| 采集默认**关闭**，历史窗口仅 24h、粒度 60min | [sources.yaml](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/18-数据获取中心/config/sources.yaml#L55-L75) |
| 19 提供 pm_* 九张表：目录版本/outcome/快照/报价/成交/蜡烛/映射/采集批次 | [schema_init.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/19-数据访问层/dreambuddy_dal/implementations/sqlite_unified/schema_init.py#L372-L558) |
| 19 只读查询：hotlist / search / detail / history（严格 as-of） | [prediction_market_query.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/19-数据访问层/dreambuddy_dal/services/prediction_market_query.py) |
| 54 提供「事件 → 相关预测市场」联想 + shadow item（含 delta_1h / delta_24h） | [l1agg/prediction_market.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/54-L1架构能力聚合层/l1agg/prediction_market.py) |
| 29 证据包已有 **shadow 槽位**，明确不参与 hash / token 预算 / 统计 / 方向融合 | [event_evidence_pack.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/29-事件驱动策略系统/event_driven/event_evidence_pack.py#L211-L231)、`#L940-L957` |
| 新闻结构化打标 v2：actor / surprise / capacity / confidence | [news_taxonomy.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/39-金融语义蒸馏系统/scripts/news_taxonomy.py#L719-L829) |
| 40 维基线消融模板（4 扩张窗口 / embargo 5 / 24h） | [exp_29_signal_gain.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/29-事件驱动策略系统/scripts/experiments/exp_29_signal_gain.py) |

### 1.2 现状缺口

1. **预测市场只有「瞬时水平」**：54 shadow 只给 `mid / delta_1h / delta_24h`，没有 MA、斜率、动量、波动率、共识偏移，无法刻画「共识变化」。
2. **预测市场与新闻/四要素/政策完全割裂**：没有任何特征把「事后落地」与「事前共识」放在一起算**预期差**。
3. **采集未开启、历史仅 24h**：不足以支撑 7d 趋势与 MA，也不足以回放。
4. **新闻侧三项已测但未纳入**（见 §1.3），说明「单看新闻强度/四要素/政策」信息量不足；预测市场提供的是**另一个维度的事前校准**，不是重复上一轮。

### 1.3 上一轮结论（本 SPEC 不重复验证）

| 维度 | 覆盖率 / 问题 | 4 窗口 Δimprovement | 结论 |
|---|---|---|---|
| 新闻强度连续化（派生 source_count + 印证门） | 1/4 窗口为正 | −0.0022 | 不纳入 |
| 事件四要素（39 结构化真值） | actor 81.9% / surprise 2.0% / capacity 32.9% | +0.0006（2/4） | 不纳入（surprise 源不足） |
| policy_clock（39 结构化） | official 0 条、structured 7 条误命中 | −0.0077（2/4） | 不纳入 |
| positioning | 覆盖 17.6%（仅 crypto），与 mv 相关 0.956 | — | 不再试 |

**本 SPEC 的差异化假设**：以上三项都是「新闻这侧单独发力」；预测市场的价值在**「事前共识 × 事后落地」的交叉**，以及**共识随时间的高频演化**。这要求预测市场有**时序**，而现状没有。

---

## 2. 核心交易假设（可证伪）

| # | 假设 | 可观测代理 | 证伪条件 |
|---|---|---|---|
| H1 | 预期差越大，事件后波动/方向越强 | `pm_news_divergence` 与事件后 \|CAR\| 正相关 | 相关性 p>0.05 或方向相反 |
| H2 | 共识已被定价 → 反应小 | `pm_priced_in_ratio` 高 → 事件后 \|CAR\| 小 | 高 priced_in 组 \|CAR\| 不显著更小 |
| H3 | 预测市场**领先**新闻 | 事件前 `pm_mom_*`/`pm_slope` 已转向 | 事件前无系统性漂移 |
| H4 | 共识偏移（趋势翻转）是早期预警 | `pm_trend_flip` 领先于新闻强度跳变 | 两者无时差或预测市场滞后 |
| H5 | 跨场分歧 = 不确定性 | `pm_cross_venue_disp` 高 → 波动高 | 分歧与波动无关 |

H1/H2 是核心；H3/H4 是「更早发现预期变化」；H5 为 P2 增强（依赖跨场映射）。

---

## 3. 设计原则与硬约束

1. **只读消费，经 19 DAL**：29 / 54 / 前端**禁止**直连 18 原始产物；预测市场一律经 `PredictionMarketQueryService`（`search / detail / history`）。该口径为已确认硬约束。
2. **shadow-first**：特征在过 §9 闸门前**不得进入 M1 特征集**、不得进入方向融合、不得进入 live 决策。
3. **PIT / 无未来**：任何特征只允许使用 `available_at ≤ as_of ≤ t0` 的数据；蜡烛 `bucket_end > t0` 一律丢弃；事件后 resolve 结果不得回填到事件前特征。
4. **不造数**：缺失 → 特征缺失 + `degraded=true`，**禁止零填充冒充真实值**；训练/消融时缺失样本按现有口径排除，不插补成 0。
5. **不改已验证 40 维基线**：仅以**可选证据组**增量注入，等价于 `exp_29_signal_gain.py` 的 `_patch_feature_names` 机制。
6. **29 仍无开仓权**：本 SPEC 不改变「29 只否决 + 平仓、只作用于 50-NN」的硬边界。
7. **可回放、可淘汰**：每个特征必须带 `as_of / sample_n / degraded / 来源锚点`，满足「删除后行为不变即可淘汰」的准入标准。

---

## 4. 数据契约

### 4.1 输入源（全部来自 19）

| 数据 | 表 / 接口 | 关键字段 | 用途 |
|---|---|---|---|
| outcome 报价 | `pm_outcome_quotes` / `service.history` | `bid/ask/last/source_ts/available_at/quality_flags` | 概率水平、spread、即时动量 |
| 快照 | `pm_market_snapshots` | `volume_24h/open_interest/liquidity/is_tradeable/status` | 权重、流动性门禁 |
| 蜡烛 | `pm_candles` | `interval(1m/1h/1d)/open/high/low/close/volume/is_complete` | MA / 斜率 / 波动 / 动量 |
| 目录版本 | `pm_market_versions` | `question/close_time/canonical_category/source_published_at` | 市场生命周期、避免已结算市场 |
| 映射 | `pm_market_links` | `target_type(topic/symbol/standard_event)/confidence/status` | 事件 → 市场绑定 |
| 成交 | `pm_trades` | `price/size/side/source_ts` | P2：微观成交强度（可选） |

### 4.2 市场 → 事件映射（F0，门禁而非特征）

- 只接受 `pm_market_links.status='active'` 且 `confidence ≥ 0.8` 且 `valid_from ≤ as_of` 的映射；
- 市场需 `status='active'`、`is_tradeable`、`close_time > as_of`；
- 报价质量门：`quote_age ≤ 600s`、`spread ≤ 0.15`、非单边、非 stale（复用 54 `_UNQUALIFIED_QUOTE_FLAGS`）；
- 命中 `self_reference`（问题文本直接指向该标的涨跌）→ 标记降级，P2 前不参与统计。

映射失败 → 该事件**没有 PM 特征**（不参与训练），不是零值。

### 4.3 时间窗与最小样本

| 别名 | 窗口 | 典型用途 | 最小桶数 |
|---|---|---|---|
| W1 | 6h | 短动量、加速度 | ≥ 6（1h） |
| W2 | 24h | 主 MA、24h 动量、波动 | ≥ 24（1h） |
| W3 | 7d(168h) | 长期共识基线、z 分 | ≥ 84（1h，允许 2h 抽样） |

任一窗口不足 → 对应特征 `degraded`，不写 0。

---

## 5. 特征族定义

记 `p_t` 为 outcome 的隐含概率：优先 `mid=(bid+ask)/2`，缺失回落 `last`，再缺失回落最近 `is_complete` 蜡烛 `close`。所有 `p` ∈ [0,1]，计算前不缩放，出口统一切到 float。

### F1 — 概率水平（level）

| 特征 | 公式 | 含义 |
|---|---|---|
| `pm_p_mid` | `p_t` | 当前共识概率 |
| `pm_p_conviction` | `2·|p_t − 0.5|` ∈ [0,1] | 共识强度（越接近 0/1 越笃定） |
| `pm_p_extreme` | `1[p_t<0.05 或 p_t>0.95]` | 尾部流动性警告 |
| `pm_spread` | `ask − bid` | 摩擦成本 |

### F2 — 时序趋势（technical on probability，用户明确要的 MA/斜率）

| 特征 | 公式 | 窗口 |
|---|---|---|
| `pm_ma_6h` / `pm_ma_24h` / `pm_ma_7d` | 窗口内 `p` 均值 | W1/W2/W3 |
| `pm_ma_cross` | `pm_ma_6h − pm_ma_24h` | W1−W2 |
| `pm_slope_24h` | 对 (t, p) 做 OLS 斜率，单位「每小时」 | W2 |
| `pm_slope_z` | `slope_24h / (std(Δp_1h)·√n + ε)` | W2 |
| `pm_mom_1h/6h/24h/7d` | `p_t − p_{t−k}` | 对应窗 |
| `pm_accel` | `mom_6h(t) − mom_6h(t−6h)` | W1 |
| `pm_vol_24h` | `stdev(Δp_1h)` over W2 | W2 |
| `pm_z_7d` | `(p_t − pm_ma_7d) / (stdev(p over W3)+ε)` | W3 |

### F3 — 共识变化（consensus dynamics，核心）

| 特征 | 公式 | 含义 |
|---|---|---|
| `pm_consensus_shift_24h` | `p_t − p_{t−24h}`，按 24h 成交量加权 | 共识迁移量 |
| `pm_consensus_velocity` | `consensus_shift_24h / 24` | 迁移速度 |
| `pm_trend_flip` | `sign(pm_slope_24h) ≠ sign(pm_slope_7d)` | 趋势翻转（早期预警） |
| `pm_cross_market_disp` | 同一事件下多个 market 的 `p` 标准差 | 市场内部共识分歧 |
| `pm_cross_venue_disp` | 同事件 Polymarket vs Kalshi 的 `|p_poly − p_kalshi|` | 跨场分歧（P2） |

> 跨场需要在 `pm_market_links` 上建立 event 级 alias（`venue:source_event_id` 不同源）。P2 之前该特征恒 `degraded`，不参与统计。

### F4 — 预期差 / divergence（核心交易逻辑）

先定义新闻侧「预期强度」与「落地标签」（见 §6），再计算：

```
s_news   = sign(news_sentiment) · news_strength          ∈ [-1, 1]   # 新闻隐含方向强度
p_cons   = 2·p_pre − 1                                    ∈ [-1, 1]   # 事前共识方向（p_pre = 事件前 p_t）
diverg   = s_news − p_cons                                ∈ [-2, 2]   # 有符号预期差
pm_news_divergence   = |diverg|                           # 预期差幅度
pm_news_align        = sign(diverg)                       # 落地方向 vs 共识方向
priced_in_ratio      = clamp(|Δp_pre| / (|s_news|+ε), 0, 1)  # 新闻有多少已被提前定价
pm_news_lead         = |Δp_pre|                           # 事件前预测市场漂移（前瞻性）
pm_expected_reaction = pm_news_divergence · capacity · pm_p_conviction
```

- `Δp_pre`：事件前 W2 内 `p` 的净变化（预测市场提前反应）。
- `capacity`：事件四要素里的承接力（落地 0.9 / 计划 0.6 / 讨论 0.3），落地越强，预期差越容易兑现。
- `pm_expected_reaction` 是「预期差 × 落地力 × 共识笃定度」，用于 29 方向强度候选。

### F5 — 与新闻/四要素/政策的一致性（联动）

| 特征 | 定义 | 映射 |
|---|---|---|
| `pm_news_align` | `sign(s_news) · sign(p_cons)` | 新闻方向与共识是否同向（−1 冲突 / +1 一致） |
| `pm_actor_conflict` | actor 权威方向与 `p_cons` 反向取 1 | actor 覆盖率 81.9%，可较可靠使用 |
| `pm_surprise_conflict` | `sign(surprise) · sign(p_cons)` < 0 取 1 | surprise 覆盖率仅 2%，**仅标记不统计** |
| `pm_policy_align` | 政策类事件（policy_clock 命中）时，PM 是否已提前定价 | 结构化政策，P2 |
| `pm_four_elements_gap` | `|surprise|`（clamp 3）与 `pm_ma_cross` 的一致性 | 仅诊断 |

### F6 — 强度合成（仅供门禁/方向强度候选，仍 shadow）

```
pm_expectation_strength = σ( w1·pm_news_divergence
                           + w2·|pm_consensus_shift_24h|
                           + w3·pm_p_conviction
                           + w4·pm_slope_z
                           + w5·capacity )
```

- 权重 `w` **不预设为真值**，P2 前全为 0（不产生方向），P3 才由离线实验拟合；未过闸门则整体不输出。
- 输出与 29 现有 `strength` 同域 [0,1]，但只在「证据组」内存在，不进入融合。

---

## 6. 新闻侧对接（预期强度 / 四要素 / 政策）

| 新闻信号 | 来源 | 到 PM 的映射 |
|---|---|---|
| 新闻强度 = **预期强度** | 39 `importance`（0–100）× 印证（0.5/0.815/1.0） | `news_strength = importance/100 · corroboration`；带符号 sentiment → `s_news` |
| surprise（预期差） | `news_taxonomy.surprise_of` ±1/±3 或数值差 | 作为 `s_news` 的方向修正；覆盖率低（2%）时**只做冲突标记**，不做主项 |
| capacity（承接力） | `capacity_of` 0.9/0.6/0.3 | 作为 `pm_expected_reaction` 的兑现系数 |
| actor（发布主体） | `actor_of`（覆盖 81.9%） | 权威主体与共识反向 → `pm_actor_conflict` |
| quality（可信度） | 现有 `confidence` / 多源印证 | 作为新闻侧权重；缺失 FAIL-OPEN |
| 结构化政策 | policy_clock（P1-8） | 政策事件与利率/通胀类 PM 市场交叉，`pm_policy_align`（P2） |

**关键区分**：新闻强度/四要素衡量「落地这一下有多响」；预测市场衡量「事前大家以为会多响」。两者相减才是预期差。上一轮只测了前者，本 SPEC 测的是**交叉项**。

---

## 7. 对齐与防泄漏

| 风险 | 控制 |
|---|---|
| 未来蜡烛 | `bucket_end ≤ t0` 且 `is_complete`；不完整桶丢弃 |
| 未来报价 | `source_ts ≤ as_of` 且 `available_at ≤ as_of` |
| 事件后 resolve 泄漏 | 特征只在事件前窗口计算；结算结果只可用于标签，不可入特征 |
| 事件级泄漏 | 复用 `event_level_split` + `EMBARGO_DAYS=5`，同一 `event_id` 不得跨 train/test |
| 重采样偷价 | 1h 蜡烛缺失时降级为 quote 序列，不跨桶插值 |
| 市场幸存 | 用 `pm_market_versions`（含历史版本），不只看当前 active |
| 自指市场 | `self_reference` 标记并降级，P2 前不统计 |

---

## 8. 输出形态

- 特征以「证据组」形式挂在 `EvidencePack.shadow_prediction_market` 扩展字段（`schema: prediction_market_shadow.2`），保持 `shadow_only=true`、`eligible_for_stat` 由闸门决定；
- 每条特征带 `evidence_id / as_of / sample_n / degraded / missing_fields / 来源锚点(outcome_uid|candle interval)`；
- 新增 `pm_features_hash` 参与 shadow hash，不参与原 `pack_hash`（不破坏现有回放指纹）。

---

## 9. 评测协议与准入闸门

### 9.1 协议（复用现有模板）

- 数据：与 40 维同一批 `event_samples_365d_ev_micro_xasset.jsonl`，追加 `pm_*` 证据特征；
- 窗口：4 个扩张窗 0.55 / 0.70 / 0.85 / 1.00；`embargo_days=5`；`label_horizon=24h`（附 4h）；
- 分组：`base`（40 维）/ `pm_level` / `pm_trend` / `pm_consensus` / `pm_divergence` / `pm_all`；
- 指标：`improvement`、`brier_m1_cal`、`hit_rate`、`better_windows`、覆盖率、对 40 维的最大 \|Pearson r\|。

基线（必须复现，不得漂移）：improvement `0.347294`、Brier(cal) `0.257349`、hit `0.564649`。

### 9.2 准入闸门（全部满足才可入模）

| 闸门 | 条件 |
|---|---|
| G-PM-1 数据就绪 | 开启采集并回填 ≥ 90 天；可映射事件覆盖率报数（不设虚假下限，但低于 20% 则只保留 shadow） |
| G-PM-2 非冗余 | `pm_*` 与 40 维最大 \|r\| < 0.95 |
| G-PM-3 增益 | `pm_all` 的 `better_windows ≥ 3/4` 且 `mean Δimprovement > 0` 且 `Δbrier_cal ≤ 0` |
| G-PM-4 稳健 | 留一窗口（LOO）后仍为正；`pm_divergence` 单组方向不反转 |
| G-PM-5 可解释 | H1/H2 的符号与量级符合 §2 先验；否则即使指标好也不纳入 |

未过闸门 → 保持 shadow，写入实验产物，记录「试过不行」为负向决策；**不得**以「覆盖率高」替代增益。

### 9.3 与历史结论的隔离

本 SPEC 的评测**必须**先报告 `pm_*` 特征覆盖率与 `base` 复现数值，确认基线未漂移后才看 Δ；否则结论无效。

---

## 10. 分阶段落地计划

| 阶段 | 内容 | 交付物 | 门禁 |
|---|---|---|---|
| P0 数据就绪 | 18 开启 polymarket/kalshi；历史窗口 24h→7d（趋势需要）；补 candle 回填任务 | sources.yaml 配置 + 回填脚本 + 覆盖稽核报告 | G-PM-1 |
| P1 特征库 | 新模块 `prediction_market_features.py`：F1–F5 纯函数；扩展 shadow schema v2 | 代码 + 单测 + PIT 测试 | 默认 shadow，不进 M1 |
| P2 离线消融 | `exp_29_pm_gain.py` 复用模板；输出 `pm_*` 分组实验 JSON | 实验产物 | G-PM-2/3/4/5 |
| P3 条件入模 | 过闸门才把 `pm_*` 作为 evidence group 注入 M1（opt-in） | M1 特征补丁 + 回归 | 4 窗口无回归 |
| P4 门禁联动 | 若 P3 成功，`pm_expectation_strength` 作为 29 方向强度候选（仍只否决/平仓） | 门禁接入 + 留痕 | 不改变 29 硬边界 |

P0/P1 可以先做（数据与特征），P2 决定是否值得继续；**P3/P4 不在本次范围，需 G-PM 全绿后另开**。

---

## 11. 验收标准（可判定）

1. **数据**：开启采集后连续 7 天 `pm_candles` 无断档；7d 回填脚本幂等（`INSERT OR REPLACE`）可重复执行。
2. **特征**：F1–F5 全部有单元测试（固定 fixture → 固定输出）；PIT 测试覆盖「未来蜡烛/未来报价被拒」。
3. **缺失**：任何一个窗口不足时对应特征 `degraded=true` 且**不出现在训练矩阵的伪零值**；`shadow_only` 恒 true。
4. **消融**：报告 `base` 复现 `improvement=0.347294`（±1e-6）；报告每个 `pm_*` 覆盖率与最大冗余 r；给出 G-PM 逐条结论。
5. **纪律**：不 commit、不部署、不开启 live；所有实验产物落 `ml_data/experiments/`。
6. **淘汰**：任一特征若对 40 维冗余 r≥0.95 或增益为负，直接标「不建议纳入」并写入负向决策。

---

## 12. 风险与反模式

| 风险 | 说明 | 对策 |
|---|---|---|
| 覆盖率过低 | PM 市场并非覆盖所有事件标的 | 先报覆盖率，再谈增益；低于 20% 只 shadow |
| 市场映射噪声 | `pm_market_links` 置信度不足会引入假信号 | 只认 confidence ≥0.8 + active |
| 跨场不可比 | Kalshi/Poly 结算口径不同 | 归一化到同一事件前先降级 |
| 幸存者偏差 | 已结算市场消失 | 用版本表 + 历史快照 |
| 共识非平稳 | 概率均值会漂移 | 用 z / 变化量，不用绝对水平直接入模 |
| 自指市场 | 市场直接问「BTC 会不会涨」→ 与标的同源 | `self_reference` 标记降级 |
| 用结论替代原因 | 指标好就入模，忽视 H1/H2 机制 | G-PM-5 强制机制校验 |

---

## 13. 未决问题（评审时确认）

1. **采集窗口**：7d 回填是否足够支撑 `pm_z_7d`（需 ≥84 个 1h 桶）？是否要 14d？
2. **新闻强度口径**：沿用 39 `importance × corroboration`，还是改用已验证的 Sentinel 连续强度？（上一轮连续强度增益弱）
3. **跨场 alias**：是否投入做 Polymarket↔Kalshi 事件级对齐（P2），还是先只做单场内 `pm_cross_market_disp`？
4. **label 期**：24h 为主是否覆盖「新闻落地 → 波动」的传导？是否补 4h 短窗？
5. **P3 入模方式**：作为独立证据组，还是与 match 现有 15 维证据合并？是否先做 `pm_divergence` 单维消融？

---

## 14. 附：特征清单（一处汇总）

```
F1: pm_p_mid, pm_p_conviction, pm_p_extreme, pm_spread
F2: pm_ma_6h, pm_ma_24h, pm_ma_7d, pm_ma_cross, pm_slope_24h, pm_slope_z,
    pm_mom_1h, pm_mom_6h, pm_mom_24h, pm_mom_7d, pm_accel, pm_vol_24h, pm_z_7d
F3: pm_consensus_shift_24h, pm_consensus_velocity, pm_trend_flip,
    pm_cross_market_disp, pm_cross_venue_disp(P2)
F4: pm_news_divergence, pm_news_align, pm_priced_in_ratio, pm_news_lead,
    pm_expected_reaction
F5: pm_actor_conflict, pm_surprise_conflict, pm_policy_align(P2), pm_four_elements_gap
F6: pm_expectation_strength（P3 起，闸门前权重为 0）
```
