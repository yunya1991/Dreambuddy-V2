# SPEC — 29 事件预处理与分层验证（v0.4）

> **版本**：v0.4 | **日期**：2026-12-02 | **状态**：G1 通过（小时级桶）；G0 自动审计完成，人工标注待回填；待 G2
> **v0.4 变更**：新增 §2.6 tier5 市场情绪汇总（独立因子，非事件方向、非入训筛选器）；被来源门拒绝的 tier5 以 credibility 权重进入情绪分；不进入 M1 FEATURE_NAMES。新增 §2.7 事件内在极性与一致性校验（**代码 P0-P3 已落地；数据侧极性回填中，见 §2.7 状态说明**）。
> **v0.3 变更**：拆分「事前过滤」与「事件后确认」；tier5 来源门落地；veto 语义固化；时间契约改为 `entry_ts = decision_ts`；补 rejected pool、随机对照、policy_version、G0/G2/G3 细则。
> **评审记录**：[REVIEW-SPEC-29事件预处理与验证分层-v0.2.md](./REVIEW-SPEC-29事件预处理与验证分层-v0.2.md)
> **关联**：[TECHNICAL_DESIGN.md](./TECHNICAL_DESIGN.md) §7.7、[RESEARCH-事件作用域分层与权重-v0.1.md](./RESEARCH-事件作用域分层与权重-v0.1.md)
> **用户确认**：事件分类/强度的目的是过滤无用信息；影响范围与权重越大，所需验证越少、验证越敏感；**训练与线上都使用同一套过滤与验证**，不作为模型特征。

## 1. 目标与非目标

### 1.1 目标

1. 用「事件类型 × 作用域层级 × 权重」做**数据预处理**，筛掉无价值/低置信事件；
2. 按事件类型配套技术指标确认，权重越高确认越少、阈值越敏感；
3. 训练与线上共用同一套过滤策略，减少训练-线上分布差异；
4. 所有拒绝/入选决策可审计、可回放、可反事实评估。

### 1.2 非目标

- **不**把 tier/weight 写入 M1 `FEATURE_NAMES`；
- **不**改变方向矩阵、仓位、SL/TP 或 22 网关语义；
- **不**删除原始事件（拒绝事件仍归档，供反事实分析）；
- **不**用过滤后的样本评估过滤效果（评估必须用未过滤测试集）。

## 2. 核心设计

### 2.1 统一过滤层（两阶段，禁止混用）

`event_driven/event_prefilter.py` 是**事前**唯一入口；事件后确认沿用
`event_driven/technical_confirm.py`。训练与线上共享同一 `policy_version`。

```
原始事件 t0
  → [事前] 分类（event_scope_tier：tier/weight/family）
  → [事前] 来源可信度门（actor/credibility/多源，tier5 必过）
  → [事前] 指标门（只用 t0 及之前数据）
  → PrefilterDecision（admitted/rejected + 审计字段）
  → [事件后] technical_confirm.confirm_event(t0, horizon_h)
  → decision_ts = entry_ts（t0 后第一根 1H bar 收盘）
  → 训练样本 或 线上门禁
```

**禁止**把事前指标门称为“事件确认”；事前门只回答“是否值得进入确认”，事件后确认才回答“市场是否顺着事件方向反应”。

### 2.2 分类与权重

沿用六层：

| tier | 名称 | 权重 | 所需技术确认 | 敏感度 |
|---|---|---|---|---|
| 5 | 地缘/系统性 | 1.00 | 0（但必须过来源门） | high |
| 4 | 宏观全局 | 0.85 | 1 | high |
| 3 | 宏观局部/赛道 | 0.65 | 1 | medium |
| 2 | 微观资金流 | 0.45 | 2 | medium |
| 1 | 个别公司/项目 | 0.25 | 3 | low |
| 0 | 评价/预测/谈话 | 0.00 | 不入选 | none |

消歧规则见 RESEARCH §2；「韩国救市」按是否跨资产系统性判 3 或 5。

### 2.3 来源可信度门（高权重防谣）

tier5 不能「0 验证」直接入训/入线。必须满足：

- `actor` 权威度 ≥ 0.75（央行/部委/交易所级）**或** `source_count ≥ 2` **或** `credibility ≥ 0.75`；
- `credibility ≥ 0.4`；
- 缺失 `actor/credibility` → `rejected: missing_source_credibility`；
- 可信度不足 → `rejected: low_credibility`；
- 有可信度但单一低权威来源 → `rejected: insufficient_source`；
- 以上拒绝均进入 rejected pool，不参与方向训练，**不新增 veto**。

tier4 及以下：若显式提供 `credibility` 且 `<0.4` → 拒绝；未提供则不做来源门（不臆造）。

### 2.4 事前指标门（不是事件后确认）

按事件族配套指标，全部只用 `t0` 及之前的数据：

| family | 事前指标 |
|---|---|
| systemic_geopolitical | 波动扩张、量能放大、避险位移、跨资产离散度 |
| macro_global | 波动扩张、量能放大、利率敏感位移、跨资产离散度 |
| sector_macro | 赛道宽度、领涨幅度、量能放大 |
| micro_flow | 量能放大、持仓变化、资金费率极端、价格动量 |
| idiosyncratic | 价格缺口/偏离、量能放大、趋势一致 |
| sentiment_only | 无（直接拒绝） |

确认数 ≥ 该 tier 要求 → `admitted: confirmed`；否则 `rejected: confirmation_insufficient`。
事件后确认（MA20/量能/收益）由 `technical_confirm.confirm_event` 独立完成，使用
`decision.confirm_horizon_h` 作为 `horizon_h`，返回的 `entry_ts` 即 `decision_ts`。

**语义边界（重要）**：`event_prefilter` = **事件价值过滤**；`technical_confirm` = **影响确认 + 方向确认 + 时效确认**。当前 `confirm_event` 把三项合成一个 `confirmed`，G2 前应拆成 `impact_confirmed` / `direction_confirmed` / `timing_ok` 并保留兼容汇总。完整真值表与消融方案见 `TECHNICAL_DESIGN.md §7.7`。

### 2.5 数据缺失行为

| 场景 | 行为 | 理由 |
|---|---|---|
| 情绪档/未知类型 | 拒绝 | 无方向价值 |
| tier5 无技术数据 | 入选（但必须过来源门） | 验证更少 |
| tier5 无来源数据 | 拒绝 `missing_source_credibility` | 高权重不能免来源 |
| tier4 无技术数据 | 入选，记 `no_tech_high_weight_admit` | 验证更少 |
| tier3/2/1 无技术数据 | 拒绝，记 `no_tech_low_weight_reject` | 无法完成验证 |
| 分类异常 | 归 `unclassified` → 拒绝 | 不臆造 |

### 2.6 tier5 市场情绪汇总（独立因子，非事件方向）

tier5 事件稀疏、方向歧义大、来源噪声高，**不把单事件方向硬塞进训练**；改为市场级聚合，作为独立情绪因子评分。

**定位**：
- 市场级、非事件方向、非入训筛选器；
- 被来源门拒绝的 tier5 **不丢弃**，以 `credibility` 权重（缺失 0.4）进入情绪分；
- 不改变 `prefilter.admitted` 语义，也不进入 M1 `FEATURE_NAMES`（需独立评估通过后才议）。

**计算口径**（PIT，只用 `ts <= t`）：

```
w_i     = tier_weight(1.0) × credibility_i × classification_confidence_i
d_i     = sign(event_type, infer_sub_type(event_type, title), 宽基桶)  # 无 sub_type 先 infer
decay_i = 0.5 ^ (age_h / half_life_h)
risk_off_score = Σ(w_i·decay_i·d_i) / (Σ(w_i·decay_i) + ε)   # [-1,1]，负=风险规避
intensity      = 1 - exp(-Σ(w_i·decay_i) / scale)            # [0,1]，无符号强度
```

- half-life：地缘/贸易/制裁 72h；紧急货币/金融稳定 24h；
- 去重：`event_id` 去重；同 `(event_type, sub_type, 标题前 24 字)` 在 6h 内保留最大权重；
- 输出：`risk_off_score`、`intensity`、`breadth`、`event_count_24h/72h`、`top_contributors`；
- 现有 `sign()` 在 `sub_type is None` 时返回 0，必须先 `infer_sub_type`，否则有符号分数会大量塌成 0。

**风险与纪律**：
- 同期性：情绪分与价格同期，评估必须用滞后分数（t-1h/t-1d），禁止用当期分解释当期收益；
- 方向歧义：紧急降息等事件同时含 risk-on/risk-off，歧义事件只计 intensity，不强行给方向；
- 稀疏/零膨胀：按“有事件日 vs 无事件日”分层评估，不只看全样本 IC；
- 来源偏差：全量计入但按 credibility 加权，极端值 winsorize；
- 重复计数：聚类去重 + 衰减，避免同一冲突连续报道刷分。

**评估门禁（独立于事件级 G2）**：
1. 覆盖与分布：tier5 事件日占比、零值比例、事件族贡献；
2. 单因子：4h/24h IC、分位单调性、事件日子样本；signed/unsigned 分别评估；
3. 稳定性：4 个扩张窗 × 至少 3 个市场桶；
4. 增量：作为 regime 背景加入 vs 不加，同一 unfiltered test 对比；
5. PIT：事件时间、发布时延、无未来事件；
6. 未通过前只保留为监控指标，不改 `FEATURE_NAMES`、不改 veto。

### 2.7 事件内在极性与一致性校验（代码 P0-P3 已落地；数据侧回填中）

> **落地状态（2026-12-02）**：
>
> - **已落地**：`event_consistency`（极性/两个一致性/`direction_bias`/动作语义）、`event_prefilter.attach_polarity`、样本写入 `event_polarity`、`event_signal.v1` 与 42 适配器、50 `gate_event_signal` 审计门禁。
> - **数据侧**：现有 365d 样本 `event_polarity` 覆盖率为 0%；`backfill_archive_sentiment.py` 正在用 9 域情绪引擎回填归档，完成后重建样本并复评。
> - **已补齐（2026-12-02）**：`timing_ok` 已实现（入场滞后 ≤2h 且事件方向前 3h 未走完 ≥3%，否则拒绝时效）；`by_bucket` 通过 `aggregate_polarity_by_bucket(rows)` 输出到样本 coverage `polarity_by_bucket`，不改变单行极性。

三层必须分开，不能压成一个标签：

| 层 | 含义 | 来源 | 用途 |
|---|---|---|---|
| `event_type_direction` | 事件类型的结构性方向 | `event_asset_matrix` | 方向提案 |
| `event_polarity` | 新闻文本的利好/利空 | `sentiment.score/label`、`od_policy_sentiment_0_1` | 方向先验、样本权重 |
| `market_direction` | 市场实际确认的方向 | `technical_confirm` | 一致性校验 |

`event_polarity` 按桶记录：`score`（canonical 0..1，0.5 中性；`target.score(-1..1)` 先转 `(s+1)/2`）、`label`（`bullish|bearish|neutral`）、`confidence`、`source`、`as_of`。缺失桶写 `unknown`，不回退全局情绪。**汇总**：`aggregate_polarity_by_bucket(rows)` 按 confidence 加权输出 `{bucket: {score,label,confidence,source,as_of,n}}`，写入样本 coverage 的 `polarity_by_bucket`；单行仍保持单桶极性。

一致性拆两个字段：

- `type_polarity_consistency`：`event_type_direction` vs `event_polarity`；
- `polarity_market_consistency`：`event_polarity` vs `market_direction`；
- 取值：`aligned/opposed/type_neutral/polarity_neutral/unknown`。

`market_direction` 已由 `confirm_event` 显式输出；`impact_confirmed` / `direction_confirmed` / `timing_ok` / `market_direction` 均已实现。`timing_ok` 规则：入场滞后 ≤2h（`MAX_ENTRY_LAG_H`），且事件方向前 3h 涨跌幅未达 3%（`EXHAUSTION_MOVE`），否则判定追高/衰竭。

`quality_weight`（0..1）同时输出：`0.45*impact_score + 0.45*direction_score + 0.10*timing_score`，方向未确认 ×0.3、4h 反向 ×0.5、影响未确认 ×0.7。**29 侧**据此生成 `suggested_position_multiplier`（≥0.6→1.0、0.4-0.6→0.25、<0.4→0）并随 `event_signal.payload.technical_weight` 发布；42/50 只决定是否采纳，不在 50 定义规则。`technical_weight` **不替代** `confirmed` 审计字段。双窗口分桶显示 `weight≥0.6` 组命中 58.8%-66.1%、均值 +0.367%~+0.578%，`0.2-0.6` 组为负；建议 `weight<0.4` 不参与，`0.4-0.6` 仅观察仓。

**动作语义按消费方分开，禁止复用 `veto_action`**：

| 状态 | 29 执行（持仓保护） | 42/50 增强（方向信号） |
|---|---|---|
| `aligned` + 影响确认 | `allow_new_veto` | `direction_bias` 全量，confidence 上调 |
| `opposed`（冲突） | tier4/5：`allow_new_veto` 或 `no_new_position`；tier1-3：`skip_new_veto` + 降权 | `direction_bias` 向 0 收缩，不自动反向，交 50 矛盾评估 |
| `type_neutral` / `polarity_neutral` | `skip_new_veto` | 仅 `type_direction` 弱 bias，低 confidence |
| `market_unconfirmed` | `skip_new_veto` / `no_new_position` | 无 bias |
| `unknown` | `skip_new_veto` | 无 bias，只传 provenance |

动作词表：`allow_new_veto`=允许新增保护（拦截）；`skip_new_veto`=不新增保护（放行）；`no_new_position`=不开新仓但保留已有风控。

**42/50 下游契约**：29 不直接 import 42/50；通过 42 现有信号总线/契约输出 `event_signal`，字段含 `event_ids`、`bucket`、`type_direction`、`polarity_direction`、`market_direction`、`direction_bias`、`confidence`、两个 consistency、`as_of`、`valid_until`、`half_life_h`、`policy_version`。50 只把它当外部证据，不是硬门禁；冲突时 50 可降权/等待/反向，29 不自动反向；信号必须带过期时间。

**39→29 接口（按实际实现校正）**：读 `newsflash_weights.jsonl` 或等价 DB 表，不 import 脚本。39 当前实际字段为 `record_id`、`timestamp`、`event_type`、`tickers_hit`、`policy_sentiment`、`verify_status`、`price_move_4h`、`weight`；29 适配器按 `record_id` 关联，并附加 `newsflash_weight` / `verify_status` / `newsflash_policy_sentiment`。文档早期设计的 `event_id/bucket/polarity_score/label/entry_ts` 字段在 39 产物中不存在，不以该口径实现。39 当前 `p0` 取发布前最后一根 bar，29 必须用 `entry_ts` 重算一致性或先修 39。

纪律：一致性是 moderator，不是 hard filter；不得作为预测特征（使用 `entry_ts` 后数据）；必须按桶计算；低置信度归 `unknown`。

## 3. 时间契约（硬门禁，防前视）

```
t0                      事件发生/可知
t0                      事前过滤（分类/来源门/事前指标），输入 ts ≤ t0
t0 .. entry_ts          事件后确认窗（confirm_event，首根 1H bar 收盘前）
entry_ts = decision_ts  决策时点（confirm_event.entry_ts，严格 > t0）
entry_ts .. entry_ts+h  标签窗 / 收益评估窗
```

硬性要求：

1. 事前过滤输入的任何 bar/指标必须 `ts <= t0`；
2. 事件后确认只能使用 `ts > t0` 且 `ts <= decision_ts` 的已完成 bar；
3. `decision_ts = entry_ts`，且 `entry_ts > t0`；
4. 标签收益从 `entry_ts` 起算，不得覆盖确认窗；
5. 线上与离线使用同一时间戳口径；离线回放必须复现 `entry_ts`。

任何一条不满足 → 该实验作废，不得进入 G2。G1 审计必须逐事件验证以上 5 条。

## 4. 线上应用

### 4.1 决策位置与 veto 语义

过滤层位于「事件进入 VetoState / 门禁」之前：

- `admitted` → `veto_action=allow_new_veto`，正常进入方向/强度/veto 流程；
- `rejected` → `veto_action=skip_new_veto`，不新增 veto、不进入开仓理由，但仍写审计与 rejected pool；
- **所有决策 `preserve_existing_veto=True`**：拒绝不得清除已有 veto；
- 已有持仓的既有风控（止损/止盈）**不受**过滤层影响；
- tier4/5 禁止因「缺技术数据」被 hard reject（只允许来源门拒绝）；
- unknown 默认不新增 veto，但必须写审计并触发告警。

### 4.2 线上/训练一致性

- 共享同一 `policy_version`、同一阈值、同一分类函数；
- 线上每次决策写 `prefilter_audit`：`event_id/tier/weight/family/credibility/required/confirmed/matched/missing/decision/reason/decision_ts/policy_version`；
- 每日统计 `admit_rate_by_tier` 与 `family` 分布，偏离离线基线 >10pct 触发告警。

### 4.3 低置信度处理

`confidence_label` 由三部分组成：

- 分类置信（tier + 是否 unknown）；
- 来源置信（credibility/多源）；
- 技术确认（confirmed/required）。

`low_confidence = rejected` 或 `confirmed < required`。低置信事件只做归档与情绪评分，不进入方向训练、不触发 veto。

### 4.4 选择性偏差的处理（用户口径）

用户确认：**线上同样执行过滤**，因此训练与线上在「过滤后」条件分布上保持一致，这是本设计对分布漂移的主要回答。仍需：

1. 保留 **unfiltered shadow 评估**：线上同时记录「若不过滤会怎样」的反事实；
2. 保留 **rejected pool**：统计被拒事件的事后收益/波动，检测过度过滤；
3. 监控过滤漂移：`admit_rate`、tier 分布、family 分布、分类 unknown 率；
4. 若线上 admit_rate 与离线基线偏离 >10pct，或 rejected pool 出现持续高收益，暂停过滤并回滚 `policy_version`。

**硬约束（2026-12-02 用户确认，违反即视为未通过验收）**：

1. **「线上过滤」上线前必须完成过滤后重训**：M1 必须用过滤后的训练集重新训练并重新过 G2/G3；沿用未过滤模型直接服务过滤后流量 → G3 不通过。
2. **`policy_version` 变更必须重跑 G2/G3**：任何阈值、指标定义、分类规则或数据口径变更都视为新版本；禁止只改阈值不重评。版本号须包含代码 commit + 阈值 + 指标定义 + 数据口径的 hash。

## 5. 验收门禁（预注册）

### G0 分类审计

- 抽样 200–500 条人工标注；标注 rubric 固定写入 `docs/`，不得边标边改；
- 双人独立标注，Cohen's kappa ≥0.6；争议由第三人裁决并记录；
- 各 tier precision ≥ 0.75；tier4/5 ≥ 0.85；
- unknown 占比 ≤ 5%；
- 输出混淆矩阵、错误样例、按事件族的 precision/recall。
- 执行入口：`python3 scripts/audit_prefilter_g0_g1.py` 生成 `g0_label_sheet.csv`；人工回填 `label_tier` 后再计算 precision/kappa。
- **2026-12-02 自动审计结果**：200 条，tier4=145 / tier5=50 / tier0=5，unknown=0%，sentiment=2.5%，title 规则一致率 97%；人工 precision/kappa **待回填**。

### G1 时间对齐审计

逐事件验证 §3 的 5 条：

- 事前过滤输入 `ts <= t0`；
- 事件后确认只用 `t0 < ts <= entry_ts` 的已完成 bar；
- `entry_ts > t0` 且 `decision_ts == entry_ts`；
- 标签窗起点 `== entry_ts`，与确认窗零重叠；
- 离线回放可复现 `entry_ts`。

**G1 不通过则一票否决，不得进入 G2。**

- 执行入口：`python3 scripts/audit_prefilter_g0_g1.py --samples <样本> --out-dir ml_data/experiments`；
- G1/G2 标签必须使用 `entry_ts` + `forward_return_confirm_*`（从 entry 起算）；
- 旧 `forward_return_*` 从 `t0` 前最后一根 bar 起算，只作兼容，不得用于新实验；
- 无 `entry_ts`/confirm 标签的行按 unavailable 处理，不造数。
- **2026-12-02 结果（structured_v2）**：检查 1,854 行，`entry_ts > t0` 1,854/1,854，`entry_ts` 一致 1,854/1,854，confirm 标签一致 1,854/1,854，**G1 通过**；3,149 行因无小时级序列 unavailable（非小时桶），不计入失败。

### G2 离线对照

在同一 **unfiltered test** 上比较：

| 组 | 训练集 | 评估集 |
|---|---|---|
| A 基线 | 未过滤 | unfiltered test |
| B 过滤 | 过滤后 | unfiltered test |
| C 随机过滤 | event 级随机剔除同比例 | unfiltered test |

通过条件：

- B 的 Brier 不劣于 A（容差 +2%），且方向命中率不低于 A；
- B 优于 C（证明过滤有信息量，不是单纯减样本）；
- C 必须按 `event_id` 采样、固定 seed、至少 5 个 seed 重复并报告均值/区间；
- 按 tier 分层报告，高权重层不得出现显著退化；
- 同时报告覆盖率、veto 净收益、误拦率；
- 过滤后独立事件数 <500 时，M1 不训练，G2 判定为「样本不足」，不得硬凑。

### G3 线上 shadow

- 先只记录 `prefilter_audit`，不改变门禁行为，运行 ≥30 天；
- 统计：admit_rate_by_tier、rejected 事后表现、过滤前后 veto 净收益；
- **前置硬约束**：M1 必须已在过滤后训练集完成重训；沿用未过滤模型 → G3 直接不通过；
- **版本硬约束**：`policy_version` 每个变更都必须重跑 G2/G3，禁止只改阈值不重评；
- 通过条件：B 组净收益不低于 A；低价值事件拦截率相对 A 提升 ≥5pct 且 95% 置信区间下界 >0；未造成高权重事件漏拦；
- 通过后进入「线上执行过滤」阶段，仍保留反事实记录。

## 6. 实施阶段

| 阶段 | 内容 | 是否改变线上行为 |
|---|---|---|
| P0 | 分类器 + 审计脚本 + G0/G1 | 否 |
| P1 | 离线预处理脚本 + G2 对照 | 否 |
| P2 | 线上 shadow 记录（event_prefilter_audit） | 否 |
| P3 | 线上执行过滤（rejected 不进 veto） | 是，需 G3 通过 |
| P4 | 阈值按事件族校准、policy_version 管理 | 是，需重新过 G2/G3 |

## 7. 观测、版本与回滚

### 7.1 指标

- 过滤：`admit_rate_by_tier`、`reject_reason_counts`、`confirmed_distribution`、`credibility_distribution`、`source_count_distribution`；
- 反事实：`rejected_pool_forward_return`、`filtered_vs_unfiltered_veto_net`；
- 敏感度：`recall@FPR`（固定误报率下的召回）、`confirmation_latency_h`（t0→entry_ts）、`precision`（入选后同向占比）；
- 告警：admit_rate 偏离基线 >10pct、tier 分布漂移、unknown 率 >5%、rejected pool 收益异常。

### 7.2 `policy_version` schema

`POLICY_VERSION = sha256(canonical_json({policies, indicators, credibility_floor, source_gate}))[:12]`。

- 实现位置：`event_prefilter.POLICY_VERSION`；
- 每次决策写入审计：`policy_version / decision_stage / reason / confidence_label`；
- 任何阈值、指标、分类规则、数据口径变更 → 新 hash → 必须重跑 G2/G3；
- 线上与离线必须比对同一 hash；不一致即判定训练-服务 skew。

### 7.3 配置开关

| 开关 | 默认 | 作用 |
|---|---|---|
| `EVENT_PREFILTER_ENFORCE` | `0` | 0=只审计不过滤；1=线上执行过滤（需 G3） |
| `EVENT_PREFILTER_AUDIT` | `1` | 写 `prefilter_audit`（即使不执行过滤） |
| `EVENT_PREFILTER_POLICY` | 空 | 覆盖 `policy_version` 的期望值，不匹配则告警 |

### 7.4 回滚

`EVENT_PREFILTER_ENFORCE=0` 立即回到「只审计不过滤」，`policy_version` 保留可追溯；回滚不删除 rejected pool。

## 8. 与现有模块的关系

| 模块 | 关系 |
|---|---|
| `event_scope_tier.py` | 提供分类/权重 |
| `event_prefilter.py` | 事前唯一入口（分类/来源门/事前指标） |
| `technical_confirm.py` | 事件后确认（MA20/量能/收益），返回 `entry_ts` |
| `event_tag.py` | 提供来源可信度，tier5 来源门复用 |
| `abc_sample_builder.py` | 训练样本构建时调用 prefilter |
| `event_gate_runner.py` | 线上门禁前调用 prefilter |
| `veto_shadow.py` | 保留 unfiltered 反事实对照 |
| M1 / 方向矩阵 | **不改**；tier/weight 不进入特征 |

## 9. 待定问题

1. 各 tier/事件族的阈值需用 G2 网格校准，当前数值仅为先验；
2. tier5 来源数据：历史样本已透传 `actor/credibility/source_count`；缺失时 **fail-closed**（`missing_source_credibility`），需用 39 结构化打标重建样本后再评；
3. 事件后确认目前仅覆盖 XAU/BTC/NVDA 三个桶，其余桶 `confirm_event` 返回不可用；G2 前需盘点扩展；
4. 线上 `entry_ts` 与执行链路的实际入场时点已由 `technical_confirm` 返回；22/11 接入必须使用该时点，不得提前；
5. 过滤后独立事件数 <500 时按 G2「样本不足」处理，不硬凑。

## 10. 结论

本 SPEC 把「事件分类/强度」定位为**训练与线上共用的预处理过滤器**，而不是模型特征。核心风险不是分布漂移（线上同样过滤），而是**前视泄漏**与**过度过滤**；因此 G1 一票否决、G2 必须与随机过滤对照、G3 保留未过滤反事实。29 在 G0–G3 通过前保持 shadow。
