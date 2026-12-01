# SPEC — 29 事件驱动策略：预测市场时序特征与预期差信号（v0.2）

> **状态**：v0.2 设计冻结；**N0 按新门禁通过**（总配对 111≥100、111/111 正确；v10 重跑 105 对）；**N1 按新判据通过**（2026-12-01 用户修订为「可用分层 ≥1、n≥30 且 |IC|≥0.05」，short 层 n=89、IC=+0.1714）；**N2 实跑未通过**（同命题 2<50 场，41 个日样本 IC=+0.7632 仅作探索性参考），不进入 N3；PM 仍 shadow，不接 M1、方向融合或 live
> **日期**：2026-12-01
> **相对 v0.1 的变化**：新增 §1.4 传统做法对标、§5.0 概率校准层、§5.7 隐含分布（ladder）、§9 多 horizon 与「隐含 vs 实现」评测、§15 合理性评价；修订 H1/H2 主目标与 surprise 标准化口径
> **范围**：29-事件驱动策略系统、18-数据获取中心、19-数据访问层、54-L1架构能力聚合层、39-金融语义蒸馏系统
> **关联**：`SPEC-29预测市场时序预期差-v0.1.md`、`SPEC-29二层门禁与新闻驱动-v0.1.md`、`SPEC-Phase2-扩展事件类型与双轨制触发.md`、49-交易框架协议

---

## 0. 一句话结论

新闻是**落地结果**，预测市场是**事前市场共识**：

- 共识与落地**无差异** → 利好/利空已被定价 → 市场反应小；
- 共识与落地**差异大** → 预期差 → **波动放大**（方向次之）；
- 预测市场**时序**（隐含概率的 MA、斜率、动量、共识偏移）能**早于新闻**发现预期变化。

一句话评价：**方向合理，但 v0.1 的「用裸概率 + 原始 surprise 直接算方向」不够严谨**。传统市场用「标准化意外 + 隐含 vs 实现 + 全分布 + 事件研究窗口」来做同一件事，v0.2 把这四件事补齐后才达到可上生产的严谨度。详见 §15。

---

## 1. 背景与问题

### 1.1 现有能力（代码事实）

| 事实 | 位置 |
|---|---|
| 18 统一采集 Polymarket / Kalshi，归一化后经 19 DAL 写入 | [\_shared.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/18-数据获取中心/data_center/collectors/prediction/_shared.py)、[polymarket_collector.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/18-数据获取中心/data_center/collectors/prediction/polymarket_collector.py)、[kalshi_collector.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/18-数据获取中心/data_center/collectors/prediction/kalshi_collector.py) |
| 采集默认**关闭**，历史窗口 24h、粒度 60min | [sources.yaml](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/18-数据获取中心/config/sources.yaml#L55-L75) |
| 19 提供 pm_* 九张表（目录版本/outcome/快照/报价/成交/蜡烛/映射/采集批次） | [schema_init.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/19-数据访问层/dreambuddy_dal/implementations/sqlite_unified/schema_init.py#L372-L558) |
| 19 只读查询 hotlist / search / detail / history（严格 as-of） | [prediction_market_query.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/19-数据访问层/dreambuddy_dal/services/prediction_market_query.py) |
| 54 提供事件→市场联想 + shadow item（仅 delta_1h / delta_24h） | [l1agg/prediction_market.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/54-L1架构能力聚合层/l1agg/prediction_market.py) |
| 29 证据包已有 shadow 槽位（不参与 hash/预算/统计/融合） | [event_evidence_pack.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/29-事件驱动策略系统/event_driven/event_evidence_pack.py#L211-L231) |
| 新闻结构化打标 v2：actor / surprise / capacity / confidence | [news_taxonomy.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/39-金融语义蒸馏系统/scripts/news_taxonomy.py#L719-L829) |
| 40 维基线消融模板（4 扩张窗 / embargo 5 / 24h） | [exp_29_signal_gain.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/29-事件驱动策略系统/scripts/experiments/exp_29_signal_gain.py) |

### 1.2 现状缺口

1. 预测市场只有「瞬时水平」，没有 MA / 斜率 / 动量 / 波动 / 共识偏移，无法刻画「共识变化」。
2. 预测市场与新闻/四要素/政策割裂，没有把「事后落地」与「事前共识」相减。
3. 采集未开启、历史仅 24h，支撑不了 7d 趋势与回放。
4. 新闻侧三项（强度/四要素/政策）已测未纳入，说明单看新闻信息量不足；预测市场提供的是**事前校准**维度，不是重复。

### 1.3 上一轮结论（本 SPEC 不重复验证）

| 维度 | 覆盖率 / 问题 | 4 窗口 Δimprovement | 结论 |
|---|---|---|---|
| 新闻强度连续化 | 1/4 为正 | −0.0022 | 不纳入 |
| 事件四要素 | actor 81.9% / surprise 2.0% / capacity 32.9% | +0.0006（2/4） | 不纳入（surprise 源不足） |
| policy_clock | official 0、structured 7 且误命中 | −0.0077（2/4） | 不纳入 |
| positioning | 覆盖 17.6%（仅 crypto），与 mv r=0.956 | — | 不再试 |

### 1.4 传统金融市场怎么做同一件事（调研结论）

| 传统做法 | 核心机制 | 对本文的启示 |
|---|---|---|
| **盈利意外 SUE + PEAD** | `SUE = (实际 − 预期)/预测误差标准差`，按 SUE 分位分组；公告后有数十日漂移 | surprise 必须**标准化**成 z，不能是 ±1/±3 原始分；预测期要区分「即时反应窗口」与「漂移窗口」 |
| **宏观意外指数（Citi ESI / Fed Surprise Index）** | 实际 − 调查中位数，再除以历史预测误差标准差；多事件按贡献加权成指数；宏观意外对风险资产短期收益有稳健预测力 | 事件 surprise 要**按事件类型分别标准化**、可聚合成「意外指数」；这是 H1/H2 的成熟范式 |
| **期权隐含移动（ATM straddle / implied move）** | 事件前 ATM 跨式 ÷ 股价 = 市场定价的预期波动幅度；事件后比较实现移动 | 我们缺「隐含移动」这个量；PM 概率变化应换算成**隐含移动**，而非只留概率差 |
| **隐含 vs 实现（系统性偏误）** | 实证：隐含移动平均**高估**实现移动约 2.86pp；仅约 25% 事件实现值超过隐含值 | H2「已定价→反应小」成立，但**隐含会系统性偏高**，必须先去偏，否则 divergence 有常数偏差 |
| **风险中性密度 / Breeden–Litzenberger** | 用不同行权价期权反推**整条隐含分布**（均值/分位/偏度），而非单点 | 二元市场只有单点；若有 strike ladder 市场，应构造隐含分布（F7） |
| **事件研究法（CAR）** | 估计窗 (−250,−11) 估市场模型 → 事件窗 AR → CAR；短窗测信息含量，长窗测漂移 | 评测应用 CAR + 双窗设计，而不是只看 24h 收益 |
| **预测市场校准研究** | Kalshi/Poly 大样本：校准随**域 × 期限**变化，政治市场持续「欠自信」（价格向 50% 压缩）；两场 Brier 差异主要来自**问题构成** | 裸概率不可直接入模；需**分域分期限校准**；跨场不可直接比 |

---

## 2. 核心假设（修订）

| # | 假设 | 主代理（v0.2） | 证伪条件 |
|---|---|---|---|
| H1 | 预期差越大 → 事件后**波动/绝对反应**越强 | `pm_news_divergence` vs 前向 \|CAR\| | 相关 p>0.05 或方向相反 |
| H1b | 预期差**方向**弱于幅度 | `pm_news_align` vs 有符号 CAR | 方向 IC 不显著（可接受，不阻断） |
| H2 | 已被定价 → 反应小 | `pm_priced_in_ratio` 高 → \|CAR\| 小 | 高 priced_in 组 \|CAR\| 不显著更小 |
| H3 | 预测市场领先新闻 | 事件前 `pm_mom/slope` 已转向 | 事件前无系统性漂移 |
| H4 | 趋势翻转是早期预警 | `pm_trend_flip` 领先于新闻强度跳变 | 无时差或 PM 滞后 |
| H5 | 跨场分歧 = 不确定性 | `pm_cross_venue_disp` 高 → 波动高 | 与波动无关 |

> 修订要点：**主目标是波动（幅度），方向降为 H1b**。依据：隐含移动系统性高估实现值、预测市场存在 favorite-longshot 偏误，方向信号比幅度信号脆弱得多。

---

## 3. 设计原则与硬约束

1. **只读消费，经 19 DAL**：29/54/前端禁止直连 18 原始产物。
2. **shadow-first**：过闸门前不进 M1、不进方向融合、不进 live。
3. **PIT / 无未来**：只用 `available_at ≤ as_of ≤ t0`；`bucket_end > t0` 丢弃；resolve 结果不入特征。
4. **不造数**：缺失 → 缺失 + `degraded`，禁止零填充。
5. **不改已验证 40 维基线**：仅可选证据组增量注入。
6. **29 仍无开仓权**：只否决 + 平仓，只作用于 50-NN。
7. **可回放、可淘汰**：每特征带 `as_of / sample_n / degraded / 来源锚点`。
8. **概率先校准再使用**（v0.2 新增）：所有入模的概率必须经 F0.5 校准层或只用变化量。

---

## 4. 数据契约

### 4.1 输入源（全部来自 19）

| 数据 | 表 / 接口 | 关键字段 | 用途 |
|---|---|---|---|
| 报价 | `pm_outcome_quotes` / `service.history` | `bid/ask/last/source_ts/available_at/quality_flags` | 概率水平、spread、即时动量 |
| 快照 | `pm_market_snapshots` | `volume_24h/open_interest/liquidity/is_tradeable/status` | 权重、流动性门禁 |
| 蜡烛 | `pm_candles` | `interval/open/high/low/close/volume/is_complete` | MA/斜率/波动/动量 |
| 目录版本 | `pm_market_versions` | `question/close_time/canonical_category/source_published_at` | 生命周期、结算标签（仅训练校准） |
| 映射 | `pm_market_links` | `target_type(topic/symbol/standard_event)/confidence/status` | 事件→市场绑定 |
| 成交 | `pm_trades` | `price/size/side/source_ts` | P2 微观强度 / 操纵检测 |

### 4.2 市场→事件映射（F0，门禁）

- `pm_market_links.status='active'`、`confidence ≥ 0.8`、`valid_from ≤ as_of`；
- 市场 `status='active'`、`is_tradeable`、`close_time > as_of`；
- 报价质量：`quote_age ≤ 600s`、`spread ≤ 0.15`、非单边、非 stale；
- **流动性门（v0.2 加严）**：`volume_24h > 0`，且 `open_interest` 或 `liquidity` 不为 0；成交额低于该域历史 20 分位 → 降级（防薄市场操纵）；
- `self_reference` 命中 → 降级，P2 前不统计。

映射失败 → 无 PM 特征（不参与训练），不是零值。

### 4.3 时间窗与最小样本

| 别名 | 窗口 | 用途 | 最小桶数 |
|---|---|---|---|
| W1 | 6h | 短动量/加速度 | ≥ 6（1h） |
| W2 | 24h | 主 MA、24h 动量、波动 | ≥ 24（1h） |
| W3 | 7d | 长期基线、z 分 | ≥ 84（1h 或 2h 抽样） |
| W3+ | 14d（采集保留） | 7d 特征的回看缓冲与断档冗余 | ≥ 168（1h） |
| W4 | 30d+ | 校准与 surprise 标准化所需历史 | 按 universe 级已结算样本，见 §5.0 |

窗口不足 → 对应特征 `degraded`，不写 0。

---

## 5. 特征族定义

记 `p_t` 为隐含概率：优先 `mid=(bid+ask)/2`，回落 `last`，再回落最近 `is_complete` 蜡烛 `close`。

### 5.0 概率校准层（F0.5，v0.2 新增，所有概率先过此层）

预测市场存在 **favorite–longshot 偏误**与**分域/分期限的欠自信**（政治市场向 50% 压缩），裸概率不可直接入模。

```
logit(p)         = ln(p / (1−p))
logit(p_cal)     = a_{domain,horizon} + b_{domain,horizon} · logit(p)
p_cal            = sigmoid(logit(p_cal))
```

- `a/b` 分层拟合（样本量按「域 × 期限」cell 计）：`n ≥ 200` → logit 重校准；`30 ≤ n < 200` → isotonic；`n < 30` → 回落**全局 pooled**（跨域同期限桶）；`n < 10`（全局也不足）→ **不校准**，只允许用变化量并标 `degraded`；
- **前置依赖**：现有 `pm_*` 表只存 `pm_outcomes.label/ordinal`，**没有结算结果（winning outcome）字段**，无法拟合校准 → P0 必须先补结算结果采集（见 §10 / §13-D6）；
- **训练/校验切分严格按结算时间，禁止未来结算进入拟合**；
- 下游优先使用 `p_cal` 及基于 `p_cal` 的变化量；若校准层不可用，则**只允许用变化量**（`Δp`），不得用水平值；
- 校准质量记录 `pm_cal_a / pm_cal_b / pm_cal_n / pm_cal_brier`，作为 G-PM-0 门禁依据。

### 5.1 F1 — 概率水平（level）

| 特征 | 公式 | 含义 |
|---|---|---|
| `pm_p_mid` | `p_t`（原始） | 当前共识 |
| `pm_p_cal` | 校准后概率 | 入模用 |
| `pm_p_conviction` | `2·|p_cal − 0.5|` | 共识强度 |
| `pm_p_extreme` | `1[p_cal<0.05 或 >0.95]` | 尾部/长尾警告 |
| `pm_spread` | `ask − bid` | 摩擦成本 |

### 5.2 F2 — 时序趋势（MA / 斜率 / 动量）

| 特征 | 公式 | 窗口 |
|---|---|---|
| `pm_ma_6h / 24h / 7d` | 窗口内 `p_cal` 均值 | W1/W2/W3 |
| `pm_ma_cross` | `ma_6h − ma_24h` | W1−W2 |
| `pm_slope_24h` | (t, p_cal) OLS 斜率（每小时） | W2 |
| `pm_slope_z` | `slope_24h / (std(Δp_cal)·√n + ε)` | W2 |
| `pm_mom_1h/6h/24h/7d` | `p_cal,t − p_cal,t−k` | 对应窗 |
| `pm_accel` | `mom_6h(t) − mom_6h(t−6h)` | W1 |
| `pm_vol_24h` | `stdev(Δp_cal,1h)` | W2 |
| `pm_z_7d` | `(p_cal,t − ma_7d) / (std_7d + ε)` | W3 |

### 5.3 F3 — 共识变化（consensus dynamics）

| 特征 | 公式 | 含义 |
|---|---|---|
| `pm_consensus_shift_24h` | `p_cal,t − p_cal,t−24h`（成交量加权） | 共识迁移量 |
| `pm_consensus_velocity` | `shift_24h / 24` | 迁移速度 |
| `pm_trend_flip` | `sign(slope_24h) ≠ sign(slope_7d)` | 趋势翻转（早期预警） |
| `pm_cross_market_disp` | 同事件多 market 的 `p_cal` 标准差 | 市场内部分歧 |
| `pm_cross_venue_disp` | Poly vs Kalshi `|p_poly − p_kalshi|`（P2） | 跨场分歧 |

### 5.4 F4 — 预期差（divergence）

新闻侧先标准化（见 §6），再计算：

```
s_news    = sign(sentiment) · news_strength              ∈ [-1,1]
p_cons    = 2·p_cal,pre − 1                              ∈ [-1,1]
diverg    = s_news − p_cons                              ∈ [-2,2]
pm_news_divergence   = |diverg|
pm_news_align        = sign(diverg)
priced_in_ratio      = clamp(|Δp_cal,pre| / (|s_news|+ε), 0, 1)
pm_news_lead         = |Δp_cal,pre|                      # 事件前漂移
pm_implied_move      = κ · pm_vol_24h · √(τ/24)          # 概率→隐含移动的代理
pm_realized_gap      = |实际收益| − pm_implied_move      # 事后计算，仅评测/训练标签
pm_expected_reaction = pm_news_divergence · capacity · pm_p_conviction
```

- `Δp_cal,pre`：事件前 W2 内校准概率净变化。
- `pm_implied_move`：把共识波动映射到「预期价格移动」，对标期权 implied move；`κ` 为域系数（P2 离线拟合，P2 前固定 1，标 `degraded`）。
- `pm_realized_gap` 是**评测量**，不是预测特征，严禁进入训练矩阵。

### 5.5 F5 — 与新闻/四要素/政策的一致性

| 特征 | 定义 | 备注 |
|---|---|---|
| `pm_news_align` | `sign(s_news)·sign(p_cons)` | ±1 |
| `pm_actor_conflict` | actor 权威方向与 `p_cons` 反向取 1 | actor 覆盖 81.9%，可用 |
| `pm_surprise_conflict` | `sign(surprise_z)·sign(p_cons) < 0` 取 1 | surprise 覆盖仅 2%，**仅标记** |
| `pm_policy_align` | 政策事件是否已被 PM 提前定价 | P2 |
| `pm_four_elements_gap` | `|surprise_z|` 与 `pm_ma_cross` 一致性 | 仅诊断 |

### 5.6 F6 — 强度合成（仍 shadow）

```
pm_expectation_strength = σ( w1·pm_news_divergence + w2·|pm_consensus_shift_24h|
                           + w3·pm_p_conviction + w4·pm_slope_z + w5·capacity )
```

权重 P2 前全 0（不产方向），P3 才拟合；未过闸门整体不输出。

### 5.7 F7 — 隐含分布（ladder，v0.2 新增）

当同一事件存在多个阈值/区间市场（如「BTC 价格区间」阶梯）时，用其 `p_cal` 构造隐含 CDF：

| 特征 | 定义 | 对标 |
|---|---|---|
| `pm_implied_mean` | 由阶梯 CDF 求期望 | 风险中性期望 |
| `pm_implied_std` | 标准差 | 隐含不确定性 |
| `pm_implied_skew` | 偏度 | 尾部风险方向 |
| `pm_q10 / q50 / q90` | 分位数 | 隐含区间 |

- 无 ladder（只有二元市场）→ 全部 `degraded`，不参与统计；
- 与单点 `p_cal` 一致性检查：不一致 → 标记 `inconsistent_ladder`。

---

## 6. 新闻侧对接（预期强度 / 四要素 / 政策）

| 新闻信号 | 来源 | 映射 |
|---|---|---|
| 新闻强度 = **预期强度** | 39 `importance` × 印证（0.5/0.815/1.0） | `news_strength = importance/100 · corroboration`；带符号 → `s_news` |
| surprise（预期差） | `surprise_of`（原始 ±1/±3 或数值差） | **先标准化**：`surprise_z = surprise_raw / rolling_std(同 event_type, 90d)`（min 5），clamp ±3；不足 → 退回 beat/miss ±1 |
| capacity（承接力） | `capacity_of` 0.9/0.6/0.3 | `pm_expected_reaction` 的兑现系数 |
| actor（发布主体） | `actor_of`（81.9%） | 与共识反向 → `pm_actor_conflict` |
| quality（可信度） | `confidence` / 多源印证 | 新闻侧权重；缺失 FAIL-OPEN |
| 结构化政策 | policy_clock | 政策事件 × 利率/通胀类 PM，`pm_policy_align`（P2） |

**关键区分**：新闻强度/四要素衡量「落地这一下有多响」；PM 衡量「事前以为会多响」。相减才是预期差；且**新闻 surprise 已被实证证明是 PEAD 类漂移的主因**，所以它应作为「标准化意外」参与，而不是原始强度。

---

## 7. 对齐与防泄漏

| 风险 | 控制 |
|---|---|
| 未来蜡烛 | `bucket_end ≤ t0` 且 `is_complete` |
| 未来报价 | `source_ts ≤ as_of` 且 `available_at ≤ as_of` |
| 事件后 resolve 泄漏 | 特征只用事件前窗口；结算结果只作标签/校准 |
| 事件级泄漏 | `event_level_split` + `EMBARGO_DAYS=5`，同 `event_id` 不跨 train/test |
| 重采样偷价 | 1h 缺 → quote 序列降级，不跨桶插值 |
| 市场幸存 | 用 `pm_market_versions` 历史版本 |
| 自指市场 | `self_reference` 标记降级 |
| 校准泄漏（v0.2） | 校准参数只用**结算时间早于样本事件**的已结算市场 |

---

## 8. 输出形态

- 特征挂 `EvidencePack.shadow_prediction_market`，`schema: prediction_market_shadow.2`，`shadow_only=true`；
- 每条带 `evidence_id / as_of / sample_n / degraded / missing_fields / 来源锚点`；
- 新增 `pm_features_hash` 参与 shadow hash，不参与原 `pack_hash`。

---

## 9. 评测协议与准入闸门（v0.2 修订）

### 9.1 协议

- 数据：同一批 `event_samples_365d_ev_micro_xasset.jsonl`，追加 `pm_*`；
- 窗口：4 扩张窗 0.55 / 0.70 / 0.85 / 1.00；embargo 5；
- **多 horizon（v0.2，按系统能力定）**：M1 标签 **24h 主 / 4h 稳健性**（`m1_model._LABEL_KEYS` 仅支持这两个，不扩展）；`3d / 7d` 仅用于**事件研究 CAR 诊断**（即时窗 vs 漂移窗，对标 PEAD 双窗），不进入 M1 标签矩阵；
- 分组：`base / pm_level / pm_trend / pm_consensus / pm_divergence / pm_implied_dist / pm_all`；
- 指标：`improvement`、`brier_m1_cal`、`hit_rate`、`better_windows`、覆盖率、最大 \|Pearson r\|、**rank IC**、**CAR 分组差**。

基线（必须复现）：improvement `0.347294`、Brier(cal) `0.257349`、hit `0.564649`。

### 9.2 新增评测（对标传统做法）

| 评测 | 做法 | 对标 |
|---|---|---|
| **校准可靠性** | reliability curve + Brier 分解（reliability / resolution / uncertainty）；比较校准前后 | 预测市场校准研究 |
| **隐含 vs 实现** | 统计 `pm_implied_move` 相对实现 \|return\| 的高估幅度、实现超出隐含的比例 | 期权 implied move 实证（均值高估 ~2.86pp、~25% 超出） |
| **事件研究 CAR** | 估计窗 (−250,−11)、事件窗 (−1,+1)、漂移窗 (+2,+N)（按频率映射） | 事件研究法 |
| **横截面 IC** | `pm_news_divergence` 与未来 \|CAR\| 的 rank IC（含 Newey-West） | 因子有效性 |
| **多重检验** | BH/Bonferroni 校正（特征多） | 学术标准 |

### 9.3 准入闸门（全部满足才可入模）

| 闸门 | 条件 |
|---|---|
| G-PM-0 校准 | 校准层在 holdout 上 Brier 不劣于裸概率；favorite-longshot 斜率显著改善 |
| G-PM-1 数据就绪 | 回填 ≥ 90 天；可映射事件覆盖率报数（< 20% 只 shadow） |
| G-PM-2 非冗余 | `pm_*` 与 40 维最大 \|r\| < 0.95 |
| G-PM-3 增益 | `pm_all` better_windows ≥ 3/4 且 mean Δimprovement > 0 且 Δbrier_cal ≤ 0 |
| G-PM-4 稳健 | LOO 窗口仍为正；`pm_divergence` 组方向不反转；多重检验后仍显著 |
| G-PM-5 机制 | H1/H2 符号与量级符合先验；`pm_implied_move` 的高估偏误已解释/校正 |
| G-PM-6 抗操纵 | 仅在流动性达标样本上复现（剔除薄市场/异常大单） |

未过闸门 → 保持 shadow，记「试过不行」为负向决策；**覆盖率高不能替代增益**。

---

## 10. 分阶段落地计划（v0.2 修订）

> **已被取代（2026-12-01）**：本节 P0–P4 是 v0.2 旧计划；§17.7 幅度目标检验失败后，现行路径改为 §17.9 的 N0–N3。N0 未通过前不得推进后续阶段。

| 阶段 | 内容 | 门禁 |
|---|---|---|
| P0 数据就绪 | 开启 Poly/Kalshi；24h→**14d** 回填；补 candle；**新增结算结果（winning outcome）采集**（现有 pm_* 无结算字段，是校准前置） | G-PM-1 |
| P1 特征库 | `prediction_market_features.py`：F0.5 校准 + F1–F5 纯函数；F7 ladder | 默认 shadow |
| P1b 分布 | ladder CDF 构造与一致性检查（无数据即 degraded） | F7 可用性报数 |
| P2 离线消融 | `exp_29_pm_gain.py`；多 horizon + 校准 + 隐含/实现评测 | G-PM-0/2/3/4/5/6 |
| P3 条件入模 | 过闸门才注入 evidence group（opt-in） | 4 窗无回归 |
| P4 门禁联动 | `pm_expectation_strength` 候选（仍只否决/平仓） | 不改 29 硬边界 |

P3/P4 不在本次范围，需 G-PM 全绿后另开。

---

## 11. 验收标准（可判定）

1. 数据：开启后连续 7 天 `pm_candles` 无断档；回填幂等（`INSERT OR REPLACE`）。
2. 特征：F0.5/F1–F5 单元测试（固定 fixture → 固定输出）；PIT 测试拒未来数据/未来结算。
3. 校准：校准参数无结算期泄漏；holdout Brier 报告。
4. 缺失：窗口不足 → `degraded`，训练矩阵不入伪零值；`shadow_only` 恒 true。
5. 消融：复现 `improvement=0.347294`（±1e-6）；报覆盖率、冗余 r、G-PM 逐条结论、隐含/实现偏误。
6. 纪律：不 commit、不部署、不 live；产物落 `ml_data/experiments/`。
7. 淘汰：冗余 r≥0.95 或增益为负 → 标「不建议纳入」并写负向决策。

---

## 12. 风险与反模式（v0.2 补充）

| 风险 | 说明 | 对策 |
|---|---|---|
| favorite–longshot 偏误 | 低概率被高估、高概率被低估（方向随样本而异，需实测） | F0.5 校准 + 只用变化量兜底 |
| 隐含系统性高估 | 期权证据：隐含移动平均高估实现 ~2.86pp | 去偏；G-PM-5 强制报告 |
| 薄市场操纵 | 大单可推动价格 | 流动性门 + 抗操纵复现（G-PM-6） |
| 跨场不可比 | Brier 差异来自问题构成 | event 级对齐 + 归一化，P2 前降级 |
| 域×期限异质 | 政治市场欠自信、期限越长越偏 | 分域分期限校准 |
| 覆盖过低 | PM 并非覆盖所有标的 | 先报覆盖，<20% 只 shadow |
| 用结论替代机制 | 指标好就入模 | G-PM-5 强制 H1/H2 机制校验 |
| 无结算结果 | `pm_*` 无 winning outcome，校准不可拟合 | P0 补结算采集；否则只变化量 + degraded |

---

## 13. 六个待拍板点的最终决定（v0.2.1，按系统能力 + 最佳实践）

| # | 议题 | 决定 | 依据（系统事实 / 最佳实践） |
|---|---|---|---|
| D1 | 采集窗口 | **14 天**：在线滚动保留 24h，一次性回填 14d；未来增量按 14d 滚动 | `pm_ma_7d / pm_z_7d` 需 ≥84 个 1h 桶；14d 留 2× 断档冗余。Poly `prices-history` 支持任意 `start/end` + `bucket_seconds`，1h×14d=336 点/outcome，单页上限 10000 足够；回填任务需调大 `request_budget` |
| D2 | 新闻强度口径 | **沿用 39 `importance × corroboration` + 39 sentiment 符号**；**不采用** Sentinel 连续强度 | 上轮已验证连续强度增益弱且 76.76% 多头基准偏置；`importance` 已在 `gen_semantic_events.py` 稳定产出（corroboration 权重 0.10、source_count 映射现成） |
| D3 | 跨场 alias | **P0/P1 不做**，只做单场 `pm_cross_market_disp`；P2 满足条件再建 | 两场问题构成不同、Brier 不可直接比；无现成 alias 设施。P2 前置：单场增益过闸门 + 同一 `standard_event` 双场都有 + 人工置信 ≥0.8。在此之前 `pm_cross_venue_disp` 恒 `degraded` |
| D4 | horizon 取舍 | **M1 标签 24h 主、4h 稳健**；3d/7d **只做 CAR 漂移诊断** | `m1_model._LABEL_KEYS` 仅支持 `24h/4h`，不扩展以保护 40 维基线；PEAD 漂移用事件研究诊断即可，不必改标签 |
| D5 | 入模方式 | **独立 evidence group + opt-in**；先 `pm_divergence` **单维消融**，再 `pm_all`；不并入 15 维证据 | 保持可归因（G-PM-5 机制校验）、可回滚；沿用 `exp_29_signal_gain.py` 的 `_patch_feature_names` 机制 |
| D6 | 校准冷启动 | **先补结算结果采集**，再分层拟合：cell n≥200 logit / 30–200 isotonic / <30 全局 pooled / <10 不校准（只变化量 + degraded） | 现有 `pm_outcomes` 无 winning outcome，校准无从拟合；分层阈值避免小样本过拟合，冷启动兜底不破坏 shadow 纪律 |

> 六项决定已回写进 §4.3 / §5.0 / §9.1 / §10 / §12；本 SPEC 自此无阻塞性未决项。

---

## 14. 附：特征清单（汇总）

```
F0.5: pm_p_cal, pm_cal_a, pm_cal_b, pm_cal_n, pm_cal_brier
F1: pm_p_mid, pm_p_conviction, pm_p_extreme, pm_spread
F2: pm_ma_6h, pm_ma_24h, pm_ma_7d, pm_ma_cross, pm_slope_24h, pm_slope_z,
    pm_mom_1h, pm_mom_6h, pm_mom_24h, pm_mom_7d, pm_accel, pm_vol_24h, pm_z_7d
F3: pm_consensus_shift_24h, pm_consensus_velocity, pm_trend_flip,
    pm_cross_market_disp, pm_cross_venue_disp(P2)
F4: pm_news_divergence, pm_news_align, pm_priced_in_ratio, pm_news_lead,
    pm_implied_move, pm_expected_reaction,（评测量 pm_realized_gap）
F5: pm_actor_conflict, pm_surprise_conflict, pm_policy_align(P2), pm_four_elements_gap
F6: pm_expectation_strength（P3 起）
F7: pm_implied_mean, pm_implied_std, pm_implied_skew, pm_q10, pm_q50, pm_q90
```

---

## 15. 合理性评价（结论）

### 15.1 方向：合理

- 「新闻=落地、预测市场=事前共识、两者相减=预期差」与学术/业界一致：SUE/PEAD 用「实际−预期」分位预测漂移；Citi ESI 与 Fed Surprise Index 用「实际−调查预期/历史误差标准差」预测风险资产短期收益；期权用 implied move 与实现移动的差。**这套逻辑是被反复验证的**。
- 「用 PM 时序更早发现预期变化」与「预测市场是高频连续预期基准（Kalshi 宏观市场）」一致，方向成立，但**领先性是假设（H3）而非定论**，需证伪。
- 「29 只做门禁/平仓、shadow-first」与上轮纪律一致，工程上安全。

### 15.2 v0.1 不够严谨的地方（v0.2 已修）

| 问题 | 为什么不严谨 | v0.2 修法 |
|---|---|---|
| 直接用裸概率 `p` | 预测市场有 favorite–longshot 偏误与分域/期限欠自信 | 加 F0.5 校准层；不可校准则只用变化量 |
| surprise 用 ±1/±3 原始分 | 传统做法一律按历史预测误差标准差标准化，否则不可跨事件比较 | `surprise_z` 按 event_type 滚动标准化 |
| 主目标是方向 | 隐含移动系统性高估实现，方向比幅度脆弱 | H1 主目标改「波动/绝对反应」，方向降为 H1b |
| 只有 24h | PEAD 漂移是数十天；事件研究要分即时窗/漂移窗 | 多 horizon 4h/24h/3d/7d + 双窗评测 |
| 只有单点概率 | 传统用风险中性密度（全分布） | F7 ladder 隐含分布（均值/分位/偏度） |
| 没有「隐含 vs 实现」检验 | 不做这个就无法知道 PM 是偏乐观还是偏保守 | 新增隐含/实现偏误评测 + G-PM-5 |
| 未处理薄市场操纵 | 大单可推价 | 流动性门 + G-PM-6 |
| 跨场直接比 | 两场问题构成不同，Brier 不可直接比 | event 级对齐 + P2 前降级 |

### 15.3 总体判断

**合理，但必须把「概率校准 + 标准化意外 + 隐含/实现偏误 + 多 horizon 事件研究」四件事做进去才算达到传统金融的严谨门槛。** v0.2 已补齐这四项。风险点集中在：PM 覆盖率、校准样本量、ladder 可得性、以及「领先新闻」是否成立。建议按 P0→P2 先验证 H1/H2（幅度），方向（H1b）与领先（H3）作为加分项，不达标就保持 shadow。

---

## 16. 参考（传统做法依据）

- Decomposing Crowd Wisdom: Domain-Specific Calibration Dynamics in Prediction Markets — https://arxiv.org/pdf/2602.19520
- Kalshi and the Rise of Macro Markets (FEDS 2026-010) — https://www.federalreserve.gov/econres/feds/files/2026010pap.pdf
- Prediction market accuracy (Polymarket/Kalshi calibration, point error & Brier) — https://pdata.world/research/prediction-market-accuracy
- Do prediction markets produce well-calibrated probability forecasts? (EJ) — https://academic.oup.com/ej/article-pdf/123/568/491/26445200/ej0491.pdf
- Favorite-longshot bias overview — https://www.assymetrix.com/learn/prediction-market-accuracy-a-2026-data-guide
- The Post-Earnings Announcement Drift: An Anomalous Anomaly (SUE) — http://jkatz.caltech.edu/documents/3960/peads.pdf
- PEAD: The Role of Revenue Surprises (SUE 定义) — http://pages.stern.nyu.edu/~jlivnat/drift%20revenue%20and%20earnings.pdf
- Event Study Tools: earnings announcements two-window design — https://www.eventstudytools.com/earnings-announcements
- Caught by surprise: how markets respond to macroeconomic news — http://wp.lancs.ac.uk/fofi2020/files/2020/04/FoFI-2020-051-Amar-Soebhag-.pdf
- Surprise and Uncertainty Indexes (Fed IFDP 1093) — https://www.federalreserve.gov/PubS/ifdp/2013/1093/ifdp1093.pdf
- Citi Economic Surprise Index 构造 — https://arongroups.co/forex-articles/citi-economic-surprise-index/
- Implied move（ATM straddle ÷ 股价） — https://www.nasdaq.com/articles/implied-volatility-crush:-the-silent-trader-killer
- The Efficiency of Weekly Option Prices around Earnings Announcements — https://www.mdpi.com/1911-8074/16/5/270
- Implied vs realized earnings moves（高估 ~2.86pp） — https://earnings-watcher.com/wiki/options-implied-move-vs-actual-earnings-study-2026
- Option-implied probability densities (BoE) — https://www.bankofengland.co.uk/-/media/boe/files/quarterly-bulletin/1996/probability-distributions-of-future-asset-prices-implied-by-option-prices.pdf
- Event study methodology（AR/CAR、估计窗） — https://www.bwl.uni-mannheim.de/media/Lehrstuehle/bwl/Maug/Teaching/Bachelor/Bachelor_thesis/Event_Studies_2025.pdf
- Giving Content to Investor Sentiment (Tetlock 2007) — https://www.uts.edu.au/globalassets/sites/default/files/adg_cons2015_tetlock-journal-of-finance-2007.pdf

---

## 17. 数据就绪实测与执行结论（2026-12-01）

### 17.1 云端实测（`43.160.201.117`，`19/data/dreambuddy_core.db` 只读）

| 对象 | 实测值 | 结论 |
|---|---|---|
| `pm_markets` / `pm_outcomes` | 6 / 68 | 仅配置 watchlist 的 6 个市场，主体为美国政治与一条 NFL 串关 |
| `pm_candles` | 3380 行，10 个 outcome，**2026-11-17T03:00Z → 2026-12-01T03:07Z** | 仅 14d，够 W3 不足 W4 |
| `pm_outcome_quotes` | 68 行，仅 2026-12-01 02:42–04:02 | 无历史报价，只有 1 个时点 |
| `pm_market_links` | **0** | F0 映射门禁不过，`load_market_view(topic)` 恒空 |
| `pm_market_resolutions` | **0** | F0.5 校准不可拟合 |
| `pm_market_versions.canonical_category` | 34 行全空 | 按 `canonical_category` 检索也取不到 |
| 事件样本 `event_samples_365d_ev_micro_xasset.jsonl` | 7066 行，**2024-11-17 → 2025-11-13**；7 桶（precious_metal/crypto_l1l2/us_etf/us_index/us_stock/fx/energy） | 与 PM 数据**零时间重叠** |
| `18/backfill/newsflash_history.archive.jsonl.gz` | 止于 2025-11-13 | 样本无法重建到 PM 区间 |
| 采集任务 | `prediction-market-collect.timer` 每 5 分钟，`history_window_hours=336` | 采集链路正常，瓶颈在覆盖面与历史 |

### 17.2 三道硬阻塞（按门禁）

1. **映射缺失（G-PM-1）**：`pm_market_links=0`。且现有 watchlist 市场（习近平、民主党提名、NFL）无法映射到 29 的任何交易资产桶，映射前必须先换 watchlist。
2. **结算缺失（G-PM-0）**：`pm_market_resolutions=0`，F0.5 无法拟合；采集侧 `_resolution_from_market` 已实现，等市场到期才会产生记录。
3. **样本时效**：新闻归档止于 2025-11-13，事件样本重建不到 PM 区间；PM 只有 14d，即便重建也只有 14d 重叠，远低于 4 窗 + embargo 所需量级。

### 17.3 PIT 冲突（v0.2 新发现，必须先拍板）

- 18 SPEC §7.7 规定回填数据 `available_at=本次 received_at`；
- 19 `load_outcome_history` 强制 `available_at <= as_of`；
- 因此历史事件（as_of 在过去）看不到今天回填的 PM 蜡烛，**即使时间重叠覆盖率仍为 0**。
- 结论：离线消融必须显式引入 `research_mode`——只按 `bucket_start/source_ts <= t0` 截断，输出标 `pit_relaxed=true`，**禁止进入生产/影子门禁**。该开关属于评测工具，不改 DAL 契约。

### 17.4 消融执行结论

- 现在**不在云端跑**消融：本地已实跑，`pm_rows_with_features=0`，6 组全部 skipped，base 精确复现（0.347294 / 0.257349 / 0.564649，diff=0），产物 `ml_data/experiments/exp_29_pm_gain.json`。
- 云端已可跑（2026-12-01 完成）：补 `--pm-research-asof` 研究模式、补 19 目录 `sys.path`、把基线脚本 `exp_29_signal_gain.py` 纳入 git 并同步 `release/cloud`；结果见 §17.7（Δ=0 根因＝时间切分把 PM 覆盖段全放进 valid/test）。

### 17.5 P0 推进顺序（本 SPEC 的执行口径）

> **已被取代（2026-12-01）**：本节 1–5 的 P0 顺序不再执行，改由 §17.9 N0–N3 承接；其中「种子映射 / 回填 / 结算」仍作为 N1 的数据前置保留。

1. **种子映射**：新增 29 侧确定性规则映射器（market 文本 → `topic`=29 资产桶），只写 `method=rules:*`；强规则 `confidence=0.9`、弱规则 `0.75` 落 `candidate`、不产出 `active`。同步把 watchlist 换成可映射市场。
2. **回填**：一次性 ≥90d（Poly `prices-history` 支持任意 `start/end`；1h×90d≈2160 点），在线仍按 24h 滚动。
3. **结算**：沿用已实现采集；F0.5 冷启动允许 inline 结算（仅训练/校准标签侧）。
4. **样本**：先刷新新闻归档到当前，再重建与 PM 重叠的事件样本；重叠不足 90d 前不做 4 窗消融。
5. **消融**：加 `research_mode` 后，在云端 `venv-trading` 跑 `exp_29_pm_gain.py`，按 G-PM-0/1/2/3/4/5/6 逐条报结论。

> 硬约束：上述 1–5 全部完成前，PM 特征保持 shadow，不得进入 M1 / 方向融合 / live；不得用覆盖率替代增益结论。

### 17.6 落地记录（2026-12-01）

| 步骤 | 状态 | 落地内容 |
|---|---|---|
| 1 种子映射 | ✅ 代码完成 | `event_driven/pm_market_linker.py`（`rules:v1` 关键词规则，`active/candidate` 双档）+ `scripts/seed_pm_links.py`（经 19 Repository 写入，UTC 当日零点 `valid_from` 保证重跑幂等）+ 10 条测试；`sources.yaml` watchlist 追加 Fed 利率 6 个 + BTC 价格 3 个可映射市场（实测 24h 成交量 20万–180万美元） |
| 2 ≥90d 回填 | ✅ 云端完成 | 先 `sqlite3 .backup`（18.9GB → `19/data/backups/dreambuddy_core_pm_20261201T123340.db`），再分 7 个 14d 窗口回填 8 个新市场。**实测 Polymarket `prices-history` 单请求最多跨 15 天**（90d 一次请求 400），故 `backfill_prediction_market_history.py` 新增 `_windows()` 自动分窗（`MAX_WINDOW_DAYS=14`，3 条单测）；结果 `pm_candles` 3380 → **31,100**，覆盖 **2026-09-02T05:00Z → 2026-12-01T04:43Z** |
| 3 结算采集 | ✅ 已实现 | 18 `_resolution_from_market`（Poly `closed` + 唯一 outcome 结算价=1；Kalshi `result`）→ `pm_market_resolutions`，缺结算不造数；等市场到期自然产生（当前仍 0，因 8 个新市场未到期） |
| 4 样本重建 | ✅ 已解除 | 根因不是「新闻缺失」而是「只读轮转归档」：明文 `18/backfill/newsflash_history.jsonl` 实为 **197,020 行、2022-12-31 → 2026-11-27** 全量语料，归档 gz 才是被截断的子集。`build_event_samples.py` 已支持明文源；365d 样本 7296 行 / 1267 事件（`ml_data/event_samples_365d_pm.jsonl`），与 PM 区间重叠约 90 天 |
| 5 消融（云端） | ✅ 已跑通（结论：样本期结构不匹配） | 补 `--pm-research-asof`（PIT 放宽，输出 `pit_relaxed=true`）；补 19 目录 `sys.path`（云端 venv 未安装 `dreambuddy_dal`，原先静默 FAIL-OPEN）；基线脚本 `exp_29_signal_gain.py` 纳入 git 并同步云端。结果：base 复现（improvement 0.3669 / brier_cal 0.2535），PM 特征覆盖 **1237/7296 = 16.95%**，`implied_vs_realized` n=1175（隐含均值 0.0039 vs 实现 0.0121，67.7% 实现>隐含，与文献「隐含偏高」相反，需复核口径），但 5 个 PM 组 Δimp/Δcal 均 **精确 0.000000** |

> 环境事实：本地 19 快照仅 29 张表、**无 `pm_*` 表**，PM 相关验证只能在云端只读库或云端 `venv-trading` 执行；本地仅能跑单元测试。
>
> 已验证（本地临时库 `/tmp/pm_verify.db`）：采集 1 个 Fed 市场 → 种子映射写入 `rates_credit@0.9 active`；关键词已改为整词匹配（修掉 `defi` 命中 `defined` 的假阳性）。
> 已知限制：19 暂无 link 过期 API，规则变更后旧 `rules:*` 行需人工置 `status=inactive`；首轮落地无存量，无影响。
> 本地 `data-api.polymarket.com` SSL 被拦（2 次重试均 `UNEXPECTED_EOF`），90d 回填必须在云端执行。

### 17.7 生产写库结果与 Δ=0 根因（2026-12-01 云端实测）

**写库结果**（`19/data/dreambuddy_core.db`，写前备份 `dreambuddy_core_pm_20261201T123340.db` 18.9GB）

| 对象 | 写前 | 写后 | 备注 |
|---|---|---|---|
| `pm_markets` | 6 | **14** | 新增 5 个 Fed 利率 + 3 个 BTC 价格市场 |
| `pm_outcomes` | 68 | **210** | |
| `pm_candles` | 3,380 | **31,100** | 2026-09-02T05:00Z → 2026-12-01T04:43Z（90d 分窗回填 27,720 条） |
| `pm_market_links` | 0 | **9 active** | rates_credit 5、crypto_l1l2 3、cn_equity 1（习近平市场命中 china 关键词） |
| `pm_market_resolutions` | 0 | 0 | 新市场均未到期 |

19 查询服务验证：`search(topic='rates_credit')=5`、`crypto_l1l2=3`、`cn_equity=1`、`energy=0`，与 links 表一致（energy 无对应市场）。

**第一次 Δ=0 的根因**（已修复）

- PM 特征确实进入矩阵：覆盖率 16.95%，`pm_*` 列有真实值（`pm_implied_move` 非空 1175 行）。
- 但 `event_level_split` 按时间切 train/valid/test，**PM 只覆盖最近 ~90 天，全部落在 valid/test，train 段 PM 列恒为 0** → 树模型学到的东西与 base 完全一致 → 指标逐位相同。
- 90d PM 历史只支撑 236 个事件 < `MIN_EVENTS=500`，无法单独构成可训练窗口。

**240d 覆盖后的正式消融结果**（2026-12-01，`--pm-research-asof`，365d 样本 7296 行）

- 数据：Polymarket 仅最近 90d 有 1h 精度；更早区间改用 `interval=max` 的 12h 数据（`--fidelity-minutes 720`），`pm_candles` 新增 720m 3,268 行覆盖 **2026-04-06 → 2026-12-01**；研究模式先取 720m 再用 1h 覆盖重叠段。
- 覆盖：`pm_rows=3582/7296 = 49.1%`（`pm_p_mid`），`pm_implied_move` 16.1%；`pit_relaxed=true`。
- 逐窗（improvement / brier_m1_cal，括号为 Δ）：W1 0.3244/0.2497（±0）｜W2 0.4231/0.2523（**+0.0023/−0.0010**）｜W3 0.3381/0.2752（**−0.0333/+0.0139**）｜W4 0.3322/0.2570（**−0.0188/+0.0072**）。
- 汇总：`pm_all` Δimp **−0.0124**、Δcal **−0.0050**，better=1/4；`pm_level` −0.0062、`pm_trend` −0.0120、`pm_consensus` −0.0104、`pm_divergence` 0（`pm_implied_move` 覆盖不足）。
- 结论：PM 特征**未通过 4 窗口门槛**（仅中间窗口微弱正增益，后两窗显著负增益），按 §3 原则继续保持 shadow，不进 M1 / 方向融合 / live。

**口径与覆盖修复后（2026-12-01 第二轮）**

- 覆盖率：窗口门槛改为按实际中位间距自适应（1h 门槛不变），12h 粒度下 7d 窗口可出特征；24h 波动不足时用 7d 波动按 √(24/step) 折算（`vol_24h_from_7d`）。`pm_implied_move` 覆盖 **16.1% → 43.3%**（n=3160）。
- 口径：`pm_implied_move` 是**概率单位**、`forward_return_24h` 是**收益单位**，原先直接比大小属量纲错误（这正是「实现>隐含」的根因）。按桶 OLS 拟合 κ 折算后：均值隐含 0.00726 vs 实现 0.01155，实现>隐含占 **60.1%**（原始单位下为 34.0%，两个数都不可直接与文献比）；`rank_ic(|implied|, |realized_24h|) = 0.099`。κ 分桶差异达 10 倍（crypto 0.537 / fx 0.071），说明跨桶不可共用同一标度。
- 冗余度：PM 各特征与 base 40 维的最大 |r| ≤ 0.39（最高 `pm_p_conviction` 0.382、`pm_ma_6h` 0.361，且对应列是类别编码），**PM 与基线不冗余，问题不在信息重复**。
- 消融（同 4 窗口、同标签）：`pm_all` Δimp −0.0036 / Δcal −0.0013，better=**2/4**（W1 ±0、W2 +0.0014、W3 +0.0049、W4 −0.0205）；`pm_divergence` 首次转正（+0.0008，2/4）；`pm_level`/`pm_trend`/`pm_consensus` 仍为负。仍不达门槛。

### 17.8 架构反思：问题不在「数据不够」也不在「维度不够」

四轮实验（90d → 240d → 12h 补齐 → 口径校正）已排除三种解释：数据量不足（覆盖 49%）、特征冗余（max|r|≤0.39）、量纲错误（κ 校正后 `pm_all` 仅从 −0.0124 回到 −0.0036）。剩下的矛盾指向**架构接法**：

1. **标签与预测目标错配**：标签是资产 24h 前向收益，而 PM 定价的是「到期前是否越过阈值」。`rank_ic=0.099` 是弱但为正的证据——PM 对「幅度/阈值」有信息，对「24h 平均收益」几乎无信息。继续把 PM 塞进收益预测模型，等于用错误的因变量考核正确的因子。
2. **事件样本 vs 连续序列**：PM 的价值在「事前共识的时序变化/早期预警」，但当前把连续序列压成 14d 窗口的 20 维摘要，挂到稀疏新闻事件上，丢掉了时序结构，还在 W4（PM 最密段）引入了噪声（−0.0205）。
3. **分组结果自证**：只有 `pm_divergence`（与新闻的分歧）接近中性偏正，`pm_level/pm_trend/pm_consensus` 稳定为负。说明「PM 水平/趋势」不该进事件模型，「分歧/隐含移动」才有资格。
4. **跨桶标度不统一**：κ 跨桶差 10 倍，单一 `pm_implied_move` 列在不同资产桶上是不可比的，树模型无法自行归一。

**建议的架构调整（按性价比排序）**

| 优先级 | 调整 | 判据 |
|---|---|---|
| P0 | PM 从「事件特征」改为**独立时序信号**：在 23/54 侧按 `topic` 输出状态（regime/flip/隐含移动），29 只消费「状态 + 门禁」 | 用 horizon=h(距到期) 评估 IC/命中，而非 24h 收益 |
| P1 | 事件模型只保留 `pm_divergence`/`pm_implied_move` 两组，并按桶内 z-score 标准化后再入模 | 分组 Δimp 全部 ≥0 且 better ≥3/4 才扩组 |
| P2 | 补真正 strike ladder（同到期多行权）→ 隐含分布，替换 `κ·vol·√(τ/24)` 代理 | 隐含 vs 实现偏离收敛到文献量级 |
| P3 | 扩展 link 覆盖到有价格序列的桶（energy/precious_metal/us_index），当前有效样本几乎只有 crypto | 每桶 ≥500 事件且覆盖 ≥50% |

在 P0/P1 落地前，PM 特征维持 shadow，不参与 live。

### 17.9 第三轮：路径测试结果（P1 + 幅度目标）与架构反思 v2

**P1（桶内 z-score + 分组收敛）——不通过**

`--pm-normalize bucket` 后全线变差：`pm_level −0.0081`、`pm_trend −0.0066`、`pm_consensus −0.0151`、`pm_divergence −0.0049`、`pm_all −0.0082`（better 均 ≤1/4）。归一只改变跨桶标度，不改变「PM 水平/趋势与价格同源」这一事实，反而抹掉了桶间差异信息。P1 判定失败，不落地。

**幅度目标（H1：预期差 → 波动）——样本外不稳定**

单变量全样本 IC 曾给出 `pm_mom_1h` 0.251、`pm_trend_flip` 0.181（对 |24h 收益|），看似很强；但按同一时间切分、每窗取后 30% 留出段后：

| 窗口 | pm_mom_1h | pm_implied_move | pm_trend_flip |
|---|---|---|---|
| W1 | +0.018 | +0.048 | — |
| W2 | +0.055 | +0.044 | — |
| W3 | **−0.041** | **−0.067** | — |
| W4 | **−0.039** | +0.095 | −0.061 |

符号在窗口间翻转 ⇒ 之前的 0.25 主要是**同期共动**（PM 概率随标的价格同向变化）而非预测力。方向（brier）与幅度（IC）两条路都不成立。

**架构反思 v2：问题在「用哪类市场、匹配到哪类事件、看哪个 horizon」**

1. **市场类型错配**：可 link 的 BTC 阈值市场（"BTC 是否跌破 X"）本质是标的价格的单调平滑函数，24h 概率变化≈噪声；它们的信息在数月尺度，用 24h 标签考核必然失败。
2. **匹配层次太浅**：现在按 `topic` 关键词把新闻事件挂到资产桶上，属**主题级**匹配；"预期差"要求**命题级**配对（如 CPI 实际值 vs "CPI 高于 3%?" 市场），否则 PM 只是价格的另一份代理。
3. **缺少正交信号**：H5 的跨场分歧需要同一命题在 Polymarket 与 Kalshi 同时存在，当前 watchlist 无重叠命题，唯一可能独立于价格的信息源缺席。
4. **有效样本集中**：能进价格序列的只有 crypto 桶（rates_credit 无价格序列被样本剔除），1267 事件里真正可测的更少，4 窗口下 IC 0.03–0.05 量级无法辨别。

**修正后的下一步（取代原 P0）**

| 新优先级 | 动作 | 通过判据 |
|---|---|---|
| N0 | **命题级配对**：新闻事件 ↔ 市场问题做实体+数值+时间三元匹配（如 CPI 3.0% vs "CPI>3%?"），产出 `pm_proposition_link` | 配对准确率 ≥80%，**总配对 ≥100 对**（2026-12-01 用户下调；原为每桶 ≥200，因 Fed 每次议息仅一个实际结果而结构性不可达） |
| N1 | **按市场自身 horizon 评估**：目标改为「到期前是否越阈 / 到期收益」，用 `hours_to_expiry` 分层 | **可用分层 ≥1、n≥30 且 \|IC\|≥0.05**（2026-12-01 用户修订；原为「3 层中 ≥2 层 IC 同号且 ≥0.05」，因月度宏观市场到期天然集中在 short 分层而结构性不可达） |
| N2 | **跨场同命题**：watchlist 纳入 Polymarket/Kalshi 同题市场，产出 `pm_cross_venue_disp` | 同命题覆盖 ≥50 场，disp 与后续波动 IC ≥0.05 |
| N3 | PM 降级为**风险/仓位输入**（不设 alpha 预期），只进 timing/vol gate 的宽度调节 | 组合层面回撤或止损滑点改善 ≥5% |

在此之前，PM 维持 shadow，不写 M1、不进方向融合。

#### N0 实跑验收（2026-12-01，云端 `50328d868`）——按新门禁通过

实现为 `event_driven/pm_proposition.py` + `scripts/pm_proposition_report.py`：双侧文本归一成实体、动作、数值、期间、类型，全部确定性规则；本地与云端 **42 条测试**通过。云端只读全量 `newsflash_history.jsonl` **197,020 行**；市场侧按 gamma `economy`(100328) + `macro-indicators`(102000) 标签按月抓取 2024–2026 已结算市场并去重，共 **1,564 个市场**，抽取 **253 条市场命题**。证据为 `ml_data/experiments/pm_proposition_pairs_n0_v8.json`（v4/v6/v7 证据保留，未覆盖）。

| 实体桶 | 新闻命题 | 市场命题 | 配对数 | 市场配对率 | 全量人工审计准确率 | 每桶 ≥200 |
|---|---:|---:|---:|---:|---:|---|
| Fed | 244 | 22 | 1 | 4.55% | 1/1 = 100% | 否 |
| CPI | 68 | 115 | 10 | 8.70% | 10/10 = 100% | 否 |
| NFP | 61 | 116 | 100 | 86.21% | 100/100 = 100% | 否 |
| **合计** | **373** | **253** | **111** | **43.87%** | **111/111 = 100%** | **否** |

- 相较 v4 的 28 对，市场命题由 173 增至 253、配对数由 28 增至 111，且逐对审计全部为同命题；非农 100 对来自 23 条实际值新闻，覆盖正负增长（-9.2 万、-2.3 万已保留符号）。
- 本轮修复的正确性问题：ECB/BoE/BoJ 等非美联储市场被误配 Fed；`Fed Derivative`/票委分歧类元市场混入；「概率/预计/押注/购入/解释」类新闻被当成实际决议；非农负值丢符号；CPI 无单位时月率/年率误判；月份按日历顺序而非文本顺序解析（含 `may` 情态动词）。均已加回归测试。
- **结论**：总配对 111 ≥ 新门禁 100，且 111/111 审计为同命题，**N0 按新门禁通过**，允许进入 N1 设计与 shadow 评测。分桶样本 Fed 1 / CPI 10 / NFP 100 差异极大：Fed 每次议息只有一个实际结果，同命题配对数天然受限；CPI 受新闻侧仅 68 条命题限制。N1 必须分桶报告，Fed/CPI 结论置信度低，不得单独据此下结论。
- **门禁变更**：2026-12-01 用户确认由「每桶 ≥200 对」下调为「总配对 ≥100 对」。下调原因不是数据不足可修，而是每桶口径与 Fed 命题结构不兼容：每次议息只有一个实际结果，档位市场互斥，不能像 CPI/非农阈值阶梯那样与同一实际值同时配对。
- **下一步（N1）**：先落 `pm_proposition_link` 表（幂等写入），再按 `hours_to_expiry` 分桶评估「到期前是否越阈 / 到期收益」，分桶报告 IC；N1 未通过前仍维持 shadow。
- **仍未落地**：~~N0 约定产出的 `pm_proposition_link` 表尚未建表落库，当前只有 JSON 证据~~ → 已于 2026-12-01 落地，见下节。

#### N1 实跑（2026-12-01，云端 `de52b4d32`）——基础设施落地，按新判据通过

- **落库**：19 DAL 新增 `pm_proposition_link`（`INSERT OR REPLACE` 幂等，`link_id` 由市场 + 双侧命题 + 新闻发布时间确定性生成）。N0 v10 写入 105 行（`n0-cloud-v10`），N1 评测覆盖写入 105 行（`n1-cloud-v10`）。
- **输入**：新闻 197,020 行 → 373 条命题；gamma 已结算 1,485 个市场 → 263 条市场命题；配对 **105 对**（Fed 9 / CPI 10 / NFP 86），仍 ≥ N0 门禁 100（v8 的 111 对因抓取时点/市场下架差异变为 105，门禁结论不变）。
- **覆盖率**：105 个市场结算结果全部可得；**98/105** 可取得事件前 7d 内的 `p_pre`（clob `prices-history`）；**98/105** 新闻实际值与结算结果一致，7 条不一致配对（3 条 Fed 预期/观点类新闻、4 条非农边界/期间歧义）在 IC 计算中剔除，并保留两侧标签供审计。
- **分桶**（`hours_to_expiry` 固定 7d / 30d 边界）：short **101** / mid **4** / long **0**。
- **IC（`p_pre` vs 结算 YES，剔除不一致配对）**：

| 分层 | n | IC |
|---|---:|---:|
| short（≤7d） | 89 | **+0.1714** |
| mid（7–30d） | 3 | 不可判定（<10） |
| long（>30d） | 0 | — |

参考：`pm_mom_24h` vs 结算 YES 为 −0.1065；`p_pre` vs 到期收益（YES−买入价）为 −0.596（符号方向与「概率越高、到期收益越小」的买入价关系一致，仅作校准参考，不构成 alpha）。
- **判定**：**N1 按新判据通过**。2026-12-01 用户将判据由「3 层中 ≥2 层 IC 同号且 ≥0.05」修订为「**可用分层 ≥1、n≥30 且 \|IC\|≥0.05**」；short 层 n=89 ≥30、IC=+0.1714 ≥0.05，满足。修订理由与 N0 相同——月度宏观市场到期天然集中在 short 分层，多层同号在结构上不可达，属口径修正而非数据不足。mid/long 仍按分层披露，不参与通过条件。
- **边界**：N1 通过仅证明「事件前 PM 隐含概率对同命题结算结果有区分度」（校准/信息含量），**不等于方向 alpha**；`pm_mom_24h` 对结算 YES 为 −0.1065，方向维度未获支持。允许进入 N2（跨场同命题 `pm_cross_venue_disp`）设计；PM 仍 shadow，不接 M1、方向融合或 live，N3 才评估作为风险/仓位输入。

#### N2 实跑（2026-12-01）——不通过：同命题覆盖不足

- **实现**：新增 `scripts/pm_n2_cross_venue.py`，以 `(entity, action, value, period, kind)` 严格全等配对 Poly/Kalshi；双场 1h 价格按 UTC 小时对齐，按「场 × UTC 日」产出 `pm_cross_venue_disp = mean(|p_poly − p_kalshi|)`，目标为随后 24h Poly 连续 1h 差分标准差，计算 Spearman IC。门禁保持「覆盖 ≥50 场且 IC ≥0.05」，未接入生产特征或下游。
- **实测**：Poly 1,485 个缓存市场抽取 419 条命题；Kalshi 五个宏观系列（KXCPI/KXCPICORE/KXCPIYOY/KXFED/KXU3）442 个市场抽取 195 条命题。严格交集仅 **2 场**：2026-09/2026-10 核心 CPI 月率 `above 0.6%`；两场分别产出 18/23 个日样本，平均分歧 0.029273/0.015637，合计 **41 个样本，IC=+0.7632**。证据为 `ml_data/experiments/pm_n2_disp_local.json`。
- **覆盖根因**：Kalshi 宏观系列自 2026-09 才有样本；Poly 核心 CPI 阶梯只有最高档为 `above/or more`，其余为 `exact/below`，与 Kalshi 全阈值 `above` 仅重合 0.6 两期。U3 两侧同期间但 Poly 为 `exact`、Kalshi 为 `above`；2026 YoY 两侧分别为核心与总项，不可混配；Fed 分别为「变动 bps」与「利率上限水平」，命题不同；Kalshi 无对应 NFP 系列。不得为凑覆盖把这些口径强行配对。
- **工程修正**：补 Kalshi `CPI Core rise more than` 与 U3 句式；Poly 历史按 14 天分窗（单请求 >15 天会 400）；Kalshi `series_ticker` 缺失时由 `event_ticker` 回退；前向波动仅使用连续 1h 差分。N2 工具 9 条测试及 N0/N1 相关回归通过。
- **判定**：`verdict=insufficient_coverage`，**N2 不通过**。41 个日样本只来自 2 场，存在场内自相关，+0.7632 仅作探索性参考，不能替代 50 场覆盖门禁。不得进入 N3；PM 继续 shadow，不接 M1、方向融合或 live。后续只能选择积累同命题数据、经用户批准调整门禁，或另行设计可证伪的等价命题组合，不自动放宽。

#### 传统金融「数据意外」口径对照（N1 前置研究，2026-12-01）

- **标准意外**：`Surprise = (实际值 − 市场中位预期) / σ`，σ 取该指标历史意外的标准差，用于跨指标可比（Balduzzi et al. 2001 的标准做法，也是 Citi Economic Surprise Index 的输入）。
- **修正值不能混入实际值**：RBA 口径把「前值修正」计入本次意外，但它是独立信息。N0 配对必须排除「修正值冒充实际值」；N1 应把修正单列为字段，而不是并入 `actual`。
- **预期来源**：中文快讯常自带「预期/预测/前值」，可作为 consensus 的场内替代；缺失时需外部一致预期（Bloomberg/Wind）。N0 阶段不落 consensus，N1 前必须补齐并记录来源与时间戳。
- **事件窗口**：文献采用发布时刻附近的窄窗事件研究 `Δy = α + β·Surprise + ε`，而不是 24h 平均收益。本系统暂以 `published_ms` 近似发布时刻，N1 应改用官方发布时间并对齐时区。
- **概率 ≠ 一致预期**：Polymarket 报的是事件概率，不是数值一致预期，不能用它直接替代 consensus。N1 应把「新闻侧标准化意外」与「PM 侧隐含概率」分开建模，再检验两者对同一命题的预测力。
- **复合指数留到 N3**：Citi ESI 还按指标对现货影响加权并做时间衰减；N1 不做复合指数，N3 若把 PM 作为风险输入再借鉴。

> 上述 5 条已作为 N1 设计前置写入本节；它们不改变 N0 的验收结论（同命题精确率与样本量）。

## 18.
