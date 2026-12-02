# SPEC: 43-战略承接推演层（Strategic Extension & Inference Layer）

> 版本：v1.3（独立化收尾版）
> 日期：2026-11-18
> 状态：v1.0 冻结决策不变；v1.3 按 11 域战略层删除后的实际运行状态重构文档并完成代码独立化收尾
> 运行现状（2026-11-27 云端核验）：`dreambuddy-43-strategic-publish.timer` 每 30 分钟运行；19:18 产出 `runtime/strategic_extension_signal.json`，`shadow=true`，由 42 以 `strategic_extension` 源发布；`tests/` 74 项全绿
> 运行现状（2026-12-02 本地）：逐币 shadow 发布链路（§十七）已完成 E0–E4 证据装配、54 点阵图适配（§17.7）与 regime 独立实现（§17.8），`tests/` 167 项全绿；真实全池 `published=23/24`、`rate=0.9583`、`max default_ratio=0.12`，门禁 PASS；剩余 3 项真实缺口见 §17.6
> 定位：40主神经网络的大周期承接推演层
> 来源：11-易经推理系统战略层综合调研报告-20261026 + 42协调层SPEC v1.1.3 流转4演进 + 20261028 架构调研 + 2026-11-18 独立化审计（11 域战略层删除、4 处残留清理、74 tests）

---

## 零 · 定位声明

1. **承接而非重复**：本层承接40主神经网络的大周期判定（cycle_state），经五计庙算五维合成与A3战略推演，输出 strategic_extension 信号供矛盾系统归一化裁决。**本层是40的承接推演层，不是第二套宏观系统**——宏观信号源头唯一（40），推演框架唯一（本层）。
2. **只产建议不产交易信号**：对齐40执行层既有红线——本层输出为战略建议（偏向/仓位修正/标的圈定/时机指引），不直接产生交易信号，不绕过13系统风控。
3. **单向依赖不回写**：本层只读取40产出物（cycle_state.json / fund_flow.json / washout_verdicts.json），绝不写回40系统内部状态；40产出物缺失/损坏/过期时按 fail-open 处理。
4. **独立自治**：11 域战略层已于 2026-11-18 删除，本层代码/测试/运行时不再引用 11 域任何模块，迁移代码由本层自主维护；本层不修改 40/42/23/13/50 任何系统的代码。
5. **推演链条完整**：大周期判定注入五维 → 五维合成总分 → 四档决策 → 仓位映射 → 战略指令（偏向/修正/圈定/时机），每步可审计。

### 与各系统的分工边界

| 系统 | 职责划分 |
|---|---|
| 40-周期神经网络 | 周期理论源头：大周期判定（美林时钟象限/MA200锚点/板块传导/资金流/洗盘），产出 cycle_state 等 |
| **43-本层** | 承接推演：消费40产出物，五维合成+四档决策+战略指令+战略四要素，输出 strategic_extension |
| 11-易经推理 | 仅保留自身 BCRM2.0 分支信号与 A0-A9 决策链；战略层已在 11 域删除，与 43 无代码/运行时依赖 |
| 23-自进化 | **对照链，不参与本层裁决**（2026-11-27 口径）：本层 `strategic_extension` 经 42 总线交由 50 做 NN 链矛盾裁决；23 独立运行、仅作对照实验 |
| 42-协调层 | 信号传递与参数下发：本层信号经42层SignalBus流转，source 标注 strategic_extension |
| 13-通用风控 | 风控门禁不变，本层任何输出不得放宽或绕过 |

---

## 一 · 整体架构

```
┌──────────────┐     cycle_state.json（只读）     ┌─────────────────────┐
│ 40-周期神经网络 │ ─────────────────────────────→ │  43-战略承接推演层    │
│ （大周期源头）  │   美林时钟/MA200锚点/板块传导      │                     │
│              │   fund_flow.json（资金流/聪明钱）  │ ┌─────────────────┐ │
│              │   washout_verdicts.json（洗盘）   │ │ 五维承接合成       │ │
└──────────────┘                                 │ │ 语义权重 20/25/20/ │ │
                                                 │ │ 15/20（v1.2）     │ │
┌──────────────┐   F&G + 行情分量（自建情绪通道）    │ └────────┬────────┘ │
│ 18-数据获取中心 │ ─────────────────────────────→ │          ▼          │
│ （PostgreSQL） │   sentiment_channel.py          │ ┌─────────────────┐ │
└──────────────┘                                 │ │ 四档决策+状态机    │ │
                                                 │ │ 进攻/防御/轻仓/全禁 │ │
                                                 │ │ war_state+维度否决 │ │
                                                 │ └────────┬────────┘ │
                                                 │          ▼          │
                                                 │ ┌─────────────────┐ │
                                                 │ │ 战略聚合          │ │
                                                 │ │ 四要素+语义视图    │ │
                                                 │ │ 偏向/仓位/标的/时机│ │
                                                 │ └────────┬────────┘ │
                                                 └──────────┼──────────┘
                                                            ▼
                                              strategic_extension 信号
                                              （runtime/ 原子落盘，shadow）
                                                            │
                                    ┌───────────────────────┼──────────┐
                                    ▼                       ▼          ▼
                              42协调层SignalBus      23矛盾系统归一化   13风控门禁
                              （source标注）         （vs分支实际信号）  （兜底不变）
```

---

## 二 · 五维承接映射（40产出 → 五维输入）

| 五维 | 权重 | 40系统对应产出 | 承接方式 |
|---|---|---|---|
| 道（情绪） | 30% | P3聪明钱（CFTC非商业净多+稳定币供应）+ 跨资产动量 | 替代稳定币官网口径（v1.1 已实施） |
| 天（政策/宏观周期） | 15% | P2美林时钟象限 + P1实际周期 + 跨资产流动性 | 替代/补充现有±0.7 fallback值（v1.1 已实施） |
| 地（链上/资金） | 25% | P1 MA200锚点 + 板块传导 + P3洗盘判定 | 直接注入（v1.1 已实施） |
| 将（技术/趋势） | 15% | P1数据覆盖度 + 周期置信度 | 直接注入（v1.1 已实施） |
| 法（风控） | 15% | 40执行层预注册红线参照 | 参照注入（语义不匹配项不承接，见§九） |

总分 = 道×30% + 天×15% + 地×25% + 将×15% + 法×15%（权重为固定预注册值，动态校准需版本化并保留回滚）。

**置信度校准规则**：40执行层验证指标（方向准确率/方向IC/概率校准度）达标后，其判别置信度作为五维分数的校准信号——校准度斜率 [0.85, 1.15] 为五维分数可信区间。**置信度只做分数校准，不直接修改五维权重**（权重调整走版本变更流程）。

## 三 · 三重安全机制（迁移继承，43 自主维护）

1. **war_state 状态机**：FREEZE →（连续3日总分≥60）→ 解冻中 → ACTIVE；总分<58 回冻。资产类隔离：crypto_usdt / us_stock / precious_metal 三类资产独立计算 war_state 与解冻计数器；
2. **维度否决**：道<40 或 将<40 → 仓位≤30%；法<40 → 不开新仓；地+天均<40 → 只允许对冲或空仓；**道维度一票否决**：dao<40 立即 war_state=FREEZE 并清零解冻计数器；
3. **四档决策**：≥75 进攻（仓位80-100%）｜60-74 防御（20-50%）｜50-59 轻仓防守（0-20%）｜<50 全禁 FREEZE（0%）。
4. **方向倾斜阈值（2026-11-14 起）**：总分 ≥53 → long，≤47 → short，48-52 → neutral（原 65/45）。五维为分位型评分，50 即中性；历史 721 次发布总分恒为 51，原阈值导致方向永久 neutral。方向只表达相对 50 的倾斜幅度，与四档仓位分级解耦。道维 dao<40 仍为一票否决。

**fail-open**：任何异常返回保守默认（FREEZE, cap=0.1, 仅 emergency）。

## 四 · 风险防范方案（三项）

| 风险 | 防范方案 |
|---|---|
| 角色冲突（承接者 vs 11系统组成部分） | 本层信号统一标注 source: strategic_extension；11 域战略层已删除，43 独立运行，不存在双身份/双路径叠加问题 |
| 五维权重固定 vs 动态校准矛盾 | 40置信度只做分数校准（斜率[0.85,1.15]可信区间），权重调整走版本变更流程 |
| 40产出物过期导致推演退化 | 消费cycle_state时检查时效（对齐42层TTL规则72h；实施取7×24h上限，见§九），过期时对应字段不注入、回退fallback，war_state 自动降一档（进攻→防御）而非静默使用fallback |

---

## 五 · 独立化收尾（v1.3，2026-11-18）

**背景**：11 域已于 2026-11-18 删除 14 个战略层模块（five_domain_feature_computer / strategy_algo_layer / 相关测试与验证脚本），43 域成为战略推演唯一载体。原 v1.0「过渡期双轨 + 回退 11 原链路」条款随之失效，本节记录独立化收尾结果。

**代码清理（4 处残留，已完成）**：

| # | 文件 | 原残留 | 处理 |
|---|---|---|---|
| 1 | `strategic_extension/five_domain_feature_computer.py` | `_fetch_news_72h_limit200` 无条件 `from five_domain_sqlite_reader import DEFAULT_DB_PATH`（43 独立运行时必 ImportError） | 改为本文件推导仓库根 + `18-数据获取中心/data_center.db`，存在则用作 SQLite 回退，否则 None；PG（`sentiment_channel.query_pg`）仍为主路径 |
| 2 | `strategic_extension/a3_strategy_adapter.py` | 依赖 16-调控系统 `skill_engine` / `llm_bridge`，43 内不可用（实测 ModuleNotFoundError），且 signal_publisher 未接线 | **删除文件**（467 行）；A3 语义由 `signal_publisher` 四档映射 + `strategic_elements_deriver` 战略聚合承接 |
| 3 | `strategic_extension/five_domain_feature_computer.py` | `_force_vector_shadow_compute`（约 720 行）+ `enable_force_vector` 开关 + JSONL 常量/路径 + compute() 调用点；因 43 内缺 `ForceVectorCalculator`，影子链路恒 `FV_IMPORT_ATTR_ERR` 空转 | **删除**影子方法与开关/调用点；保留 `force_vector/models.py`、`force_vector/strategic_mapper.py`（被 `test_strategic_mapper.py` 覆盖） |
| 4 | `strategic_extension/strategy_algo_layer.py` | 路径 B 死代码：`bcrm2.exit_manager` 两级导入 + 本地 ABC 兜底、`_PortfolioChainPlaceholder`、`PORTFOLIO_MODE_CHAINS`、5 个无消费方纯函数 | **删除**（约 235 行）并从 `__all__` 移除；43 内无任何消费方 |

**保留边界**：11 域 BCRM2.0、八卦力学、五角校验、A0-A9 决策链仍保留在 11 域自身；43 不再迁移、不再引用，也不向其回写任何状态。

**独立化验证**：
- `cd 43-战略承接推演层 && python -m pytest tests` → **74 passed**；
- `sys.path` 仅含 43 根时，`five_domain_feature_computer` / `strategy_algo_layer` / `signal_publisher` / `strategic_elements_deriver` / `cycle_state_adapter` / `sentiment_channel` / `domain_semantics` 全部导入成功，`compute()` 返回 3 类资产；
- 全目录检索 `memory_l4` / `five_domain_sqlite_reader` / `skill_engine` / `llm_bridge` / `bcrm2`：运行时代码零引用（仅 `docs/p3_shadow_compare.py` 保留归档脚本，缺 11 模块时打印 `[ARCHIVED]` 并优雅退出）。

## 六 · 实施路线

| 阶段 | 内容 | 退出标准 | 状态（v1.3） |
|---|---|---|---|
| P0 SPEC落定 | 本SPEC评审冻结 | 评审通过，边界确认 | ✅ 完成（v1.0） |
| P1 代码迁移 | 五计庙算+A3链路迁入43模块，双轨运行 | 迁移完成，测试通过 | ✅ 完成（14个源系统既有技术债测试已修复；双轨阶段已结束） |
| P2 五维承接 | 40产出物作为天/地/将三维输入源，替代fallback | 三维数据质量提升，fallback触发率下降 | ✅ 完成（扩展至道/天/地/将四维，见§九/§十） |
| P3 影子比对 | 43推演输出与11系统战略层并行比对 | 一致率与推演质量达标（阈值≥85%） | ✅ 完成并归档（9用例135项比对一致率100%，报告见 docs/p3_shadow_report.json；11 基线已删除，脚本仅保留历史记录） |
| P4 正式接入 | strategic_extension信号接入42层SignalBus与23矛盾系统 | source标注正确，矛盾裁决链路贯通 | ✅ 完成（42层SignalBus+总线状态落盘；23 data_pipeline 5g 注入点就绪） |
| P5 四要素推演 | 战略四要素输出+分支对比结构（见§十二） | 四要素结构化输出+分歧上报链路贯通 | ✅ 完成（strategic_elements_deriver.py 四要素+分支对比，并入信号 payload） |
| P6 独立化收尾 | 清理 11 域残留耦合与死代码，43 可独立导入/测试/发布 | 无 11 模块引用；74 tests passed；独立 import OK | ✅ 完成（2026-11-18，见§五/§十六） |

## 七 · 验收标准（v1.3 独立自洽口径）

1. 40产出物缺失/过期时，本层fail-open降级（war_state降档），不产生错误推演；
2. 本层信号source统一标注strategic_extension，不与 11 域 bcrm 信号叠加权重；
3. 五维权重保持预注册值，置信度校准不修改权重；
4. 13系统门禁在任何输出组合下不被放宽或绕过；
5. **独立运行**：43 目录内即可完成导入、测试、信号发布，不依赖 11 域任何模块；`python -m pytest tests` 全绿；
6. **发布链自洽**：`signal_publisher.publish()` 原子落盘 runtime 信号并追加四要素历史；42/23/13/50 消费方读取同一产物。

## 八 · 冻结决策记录（v1.0，2026-10-28）

| # | 开放问题 | 冻结决策 |
|---|---|---|
| 1 | P3影子比对一致率阈值 | ≥ 85% |
| 2 | 道维（情绪）供给方式 | **43模块自建情绪通道**（决策已落地：v1.2 新增 sentiment_channel.py，数据源 18 层 PostgreSQL F&G，fail-open 中性 50；不再依赖 11 S1-S3） |
| 3 | 监控告警接入 | 复用15-监控告警系统，不新建 |
| 4 | 42协调层SPEC同步修订 | 已同步（42层SPEC v1.2 第二十一章，延伸函数推演部分归属43层） |

---

## 九 · P2 五维承接实施记录（v1.1 增补，2026-10-28）

### 9.1 实施载体

新增 `strategic_extension/cycle_state_adapter.py`（只读适配器，与23系统 macro_constraint_adapter 同源同路径对齐）：
- **只读铁律**：绝不写40系统任何文件；
- **fail-open**：文件不存在/损坏/过期 → 对应字段不注入，各维度回退原有fallback值；
- **时效校验**：generated_at 超过 7×24h 视为过期，整体不注入；
- **优先级**：调用方显式字段 > 40承接字段 > 原有fallback值（承接不覆盖显式输入）；
- **开关**：环境变量 `CYCLE_STATE_BRIDGE=1` 打开（默认关闭，shadow模式，遵循代码库红线惯例）。

### 9.2 承接字段映射表（已实施）

| 40产出物 | 字段路径 | 43输入字段 | 目标维度 | 映射规则 |
|---|---|---|---|---|
| cycle_state.json | real_cycle.state | merrill_phase | 天 | hiking→STAGFLATION / cutting→RECOVERY / plateau→OVERHEAT |
| cycle_state.json | technical_anchor.assets[BTC/USDT] | ma200_distance_percentile | 地 | above=true: 0.5+dist/100（上限1.0）；false: 0.5-dist/100（下限0.0）；仅crypto_usdt类 |
| cycle_state.json | sector_transmission.regime | regime | 地 | bull_trend→trend_up / bear_trend→trend_down / 整固→ranging 等 |
| cycle_state.json | data_coverage.records + real_cycle.confidence | factor_coverage_pct | 将 | min(records/800,1.0)×置信度（high=1.0/medium=0.7/low=0.4） |
| fund_flow.json | smart_money.stablecoin_supply.usdt | stablecoin_mcap_bln / stablecoin_change_rate | 道 | circulating_usd/1e9；change_30d_pct/100 |
| fund_flow.json | smart_money.cftc_btc | policy_sentiment_score | 道 | 0.5 + (noncomm_net/open_interest)×2.0，clamp [0,1] |
| fund_flow.json | cross_asset_flow.category_momentum_pct.加密 | liquidity_score | 天 | 0.5 + 动量/100，clamp [0,1] |
| washout_verdicts.json | verdicts[BTC/USDT].label | regime | 地 | washout→ranging / weakness→trend_down；unknown不注入；洗盘判定（BTC直接判定）优先于板块传导regime |

### 9.3 法维不承接的决策记录

法维五个子指标（策略库完备性/策略适配度/风控规则/回测验证/复盘迭代）属43自身系统状态，40系统不产出策略库信息；40的 p5/p6 门禁语义是『训练前置条件』（REJECT_TRAINING/PASS）而非『回测验证结果』，语义不匹配，强行接入会污染法维评分。**决策：法维不承接，保持43自身系统状态输入。**

### 9.4 实施验证记录（2026-10-28）

- 开关关闭：测试基线 60 passed 不变，行为与迁移后完全一致；
- 开关打开（crypto_usdt类，空输入）：道 50→54、天 61（流动性注入抵消相位变化）、地 50→51、将 50→61、法保持50；
- us_stock/precious_metal 类仅承接周期相位与覆盖度（资产类差异化设计，MA200锚/资金流/洗盘仅crypto_usdt类生效）；
- 副作用修正记录：初版法维被意外影响（50→31，空system_state注入后语义改变），已修正为法维保持原始system_state，承接范围严格限定道/天/地/将四维。

---

## 十 · 扩展承接：编码器预留接口（v1.1 增补）

### 10.1 现状（2026-10-28 调研）

- 40系统 X1 门槛未满足：样本 10/100、周数 0.43/2，x1_ready=false，P5/P6 均 REJECT_TRAINING，编码器尚无可消费产出；
- 当前基线固化自12系统 LightGBM（准确率 0.75，方向IC 0.379）；
- P6 流水线（e0 token序列 → e1 基线冻结 → e2 训练 → e3 shadow → e4 分层训练 → e5 集成）已就绪。

### 10.2 预留接口

适配器已预留 `load_encoder_outputs()` 接口：当前恒返回空 dict（不伪造模型输出），X1 门槛满足、trend_classification.json 产出后接入真实路径即自动生效。

---

## 十一 · 三层矛盾判定职责边界（v1.1 增补）

### 11.1 职责矩阵

| 层 | 矛盾对象 | 判定方式 | 输出去向 |
|---|---|---|---|
| 40 主系统 | 自身预期（美林象限）vs 市场现实（六资产3月动量） | p2_divergence 背离计数 → 象限置信度降级 | 产出物自带置信度标记 |
| 43 承接层 | （当前无矛盾判定） | 优先级合并：显式>承接>fallback | 静默消解，无记录 |
| 23 自进化 | 6路径信号间矛盾（含40宏观路径C4，权重0.30） | 共振检测+4维裁决+主导性评估（contradiction_identifier）；事件驱动主矛盾检测（primary_contradiction_detector：FOMC/通胀/信贷/AI资本开支） | 主要矛盾识别 → 四层闭环自进化 |

### 11.2 43层潜在矛盾点（当前被优先级规则静默消解）

1. **周期相位矛盾**：40判定 plateau→OVERHEAT，而调用方显式提供 RECOVERY 时，显式字段直接覆盖承接字段，40判定被丢弃而非仲裁；
2. **市场结构矛盾**：洗盘判定 weakness→trend_down 与板块传导 ranging 冲突时，当前设计是洗盘判定（BTC直接判定）无条件覆盖；
3. **粒度错位**：40是月度/季度大周期视角，43是日级策略特征视角，两者对同一维度判断天然可能相反，43目前不记录该分歧。

### 11.3 增强规划（P5阶段实施）

在43承接适配器中增加**分歧记录**：40判定与调用方显式字段冲突时写入 JSONL shadow 日志，供23系统 C4 宏观维度消费，形成『40大周期约束 → 43战略承接 → 分歧上报 → 23矛盾裁决』完整链路。

---

## 十二 · 战略四要素推演（v1.1 规划，P5阶段实施）

### 12.1 定位

40提供季/周大周期特征，43承接后基于日周期特征推演四个交易要素，作为战略承接层的结构化输出：

| 要素 | 内容 | 数据来源 | 现状 |
|---|---|---|---|
| 资产类别配比 | 资金在哪种资产上更容易赚钱（三类资产横向比较） | 五维总分横向归一 | 评分已有，配比输出待建 |
| 多空方向配比 | 在哪种资产上做多/做空更容易盈利 | 道天维方向分+力向量方向 | 单一方向已有，按类分解待建 |
| 资金投入比例 | 当下市场环境激进/适中/保守 | 大周期相位+MA200锚+cap融合 | cap已有，大周期融合待建 |
| 标的选择 | 哪种标的从技术面洗盘/资金面/情绪面更具备潜力 | 洗盘判定+L1-L4轮动+情绪聚合 | 完全空白，数据已可承接 |

### 12.2 分支对比与矛盾介入

分支神经系统在同四要素维度汇总，形成对比结构：43战略层四要素 vs 分支系统同维度汇总，标注分歧点（如43看多crypto而分支看空），**分歧即『是否需要矛盾系统介入』的触发依据**，上报23系统裁决。

### 12.3 架构红线

四要素是**聚合输出而非模型直出**：神经网络（分层Encoder）输出趋势判别语义（direction/confidence/calibrated_prob），43消费该语义+40承接数据推演四要素（决策聚合层），交易决策仍归23系统三步门禁。**模型管判别，战略层管聚合，23管门禁。**

---

## 十三 · 多尺度统一时序架构对齐（v1.1 增补）

### 13.1 架构认定

季/周（40）+ 日（43）本质是同一套时序特征体系，43是更具体的日级推演——**组织上保持模块分离（独立演进/独立测试基线），算法与特征体系上统一**：token特征列、归一化口径、Walk-Forward验证协议复用40 P6同一套，避免两套口径漂移。

### 13.2 40 P6 分层机制（已实现，43对齐参照）

- 周线Encoder独立编码 → 输出作为KV上下文注入日线/1H交叉注意力（高级别弹性约束低级别）；
- 低级别判别与高级别冲突时输出降级为NEUTRAL（与40主规格L5同构）；
- token_sequence.parquet 已含 BTC/ETH/SOL 的 1W/1D/1H 三屏（2700行，18特征列，含ma200_dist_pct/above_ma200预计算）；
- E5集成红线：trend_classification 输出是L2周期判定的语义输入之一，冲突时以40 L2为高级别约束。

### 13.3 演进路径

1. **短期（X1未达标前）**：43用规则聚合推演四要素，同时输出与分支系统的对比结构供矛盾系统介入判断；**✅ 已完成（P5）**
2. **中期（X1达标、E2-E5训练完成）**：trend_classification.json 产出后，43承接适配器encoder接口自动生效，四要素推演从规则驱动升级为模型语义驱动；**◐ 接口已预留就绪（load_encoder_outputs），受 X1 门槛数据积累阻塞（样本 10/100、周数 0.43/2，需约2周自然积累），无法人工推进**
3. **长期**：四要素历史推演结果回流为训练样本，形成『推演→执行→反馈→再训练』闭环，与23系统四层闭环自进化对接；**◐ 记录机制已落地（runtime/strategic_elements_history.jsonl，随每次信号发布追加，含时间戳/信号ID/四要素/分支对比/分歧标记），数据随运行自然积累**

### 13.4 演进实施记录（2026-10-28）

1. **23 矛盾系统消费侧接入（方向1）✅**：23 系统数据管道（data_pipeline.py）新增 5g 注入点 `kline_data["strategic_extension"]`，只读 42 层总线状态（bus_state.json），对齐既有 macro_constraint 注入模式（fail-open 包裹）；shadow 信号仅透传供矛盾识别参考，不参与裁决权重；验证通过（available=True，信号完整透传含四要素）
2. **编码器语义驱动（方向2）◐**：适配器接口 load_encoder_outputs() 已预留（恒返回空，不伪造模型输出），X1 门槛满足后接入 trend_classification.json 即自动生效
3. **四要素回流训练样本（方向3）◐**：信号发布时同步追加落盘 runtime/strategic_elements_history.jsonl（fail-open 不阻断发布），首条记录已生成，数据随每日运行自然积累

---

## 十五 · 五维语义重构（v1.2，2026-10-28，方案A语义重映射层）

### 15.1 语义映射表（内部键 ↔ 交易市场语义）

| 交易市场语义 | 语义键 | 内部键 | 新权重 | 语义内容 |
|---|---|---|---|---|
| 宏观政策 | macro_policy | tian | 20% | 美林时钟/流动性周期/日历季节性/央行政策方向 |
| 技术分析 | technical | di | 25% | 市场结构regime/弹簧力场MA/盘整持续/FTD/MA200距离/洗盘判定 |
| 资金流向 | capital_flow | dao | 20% | CFTC投机头寸/稳定币供应变化/交易所净流入/板块轮动 |
| 市场情绪 | market_sentiment | jiang | 15% | 自建情绪通道：F&G恐惧贪婪指数+分量（动量/资金费率/资金流/波动率） |
| 基本面分析 | fundamental | fa | 20% | 系统质量（智信仁勇严）+ 链上基本面（NVT/MVRV/SOPR/活跃地址） |

**权重变更记录**：新权重（20/25/20/15/20）为 v1.2 版本变更值；原权重（道30/天15/地25/将15/法15）保留于 v1.0 冻结记录，回滚时恢复。

### 15.2 实施载体

- `domain_semantics.py`：语义映射层（内部键↔语义键映射 + 新权重 + 语义总分计算），内部计算键名与全部计算函数结构不变；
- `sentiment_channel.py`：自建情绪通道（落实 v1.0 冻结决策 #2），只读 18-数据获取中心 F&G 数据（fear_greed_enhanced 优先，回退 fear_greed），3 天时效校验，fail-open 中性 50；PG 密码发现顺序：`DATA_CENTER_PG_PASSWORD` → `7-产物中台/系统研究索引体系/.env` → `18-数据获取中心/.env`（DATABASE_URL，云端实际来源）；
- 信号 payload 新增 `semantic_view`：语义五维评分 + 新权重总分 + 权重表 + 语义描述 + 情绪通道结果。

### 15.3 实施验证记录（2026-10-28）

- 语义映射验证：内部五维正确转换为语义五维（capital_flow/macro_policy/technical/market_sentiment/fundamental），新权重总分计算正确；
- 情绪通道验证（v1.2.1 修正）：初验时 F&G 数据最新为 2026-10-17（SQLite 旧库），触发 fail-open 中性 50；后经排查确认『停更』为误判——18 层已于 2026-10-17 完成 SQLite → PostgreSQL 迁移（38-数据库管理系统 SPEC 方案 4），F&G 采集实际持续正常（PostgreSQL 中每小时 status=ok）；v1.2.1 将情绪通道数据源切换为 PostgreSQL 优先（回退 SQLite），切换后验证通过（available=true，实时 F&G 数据）；
- 信号发布验证：semantic_view 完整进入信号 payload；测试基线 60 passed 不变。

### 15.4 待办（v1.2 遗留）

1. ~~18-数据获取中心 F&G 采集调度停更~~（已关闭，v1.2.1）：排查确认为误判——18 层 2026-10-17 已完成 SQLite → PostgreSQL 迁移，F&G 采集持续正常；情绪通道数据源已切换为 PostgreSQL 优先并验证通过；
2. ~~语义五维的输入字段归类微调~~（已关闭，v1.2.2）：fedfunds_rate 央行政策子指标已从道维移至天维（宏观政策），道维/天维子指标数相应调整，验证通过。

---

## 十六 · 实际运行状态（v1.3，2026-11-18）

### 16.1 代码事实

| 项 | 状态 |
|---|---|
| 模块清单 | `five_domain_feature_computer` / `strategy_algo_layer` / `signal_publisher` / `strategic_elements_deriver` / `cycle_state_adapter` / `sentiment_channel` / `domain_semantics` / `force_vector/{models,strategic_mapper}` |
| 已删除 | `a3_strategy_adapter.py`；`_force_vector_shadow_compute` 及开关/JSONL；`strategy_algo_layer` 路径 B 全部死代码 |
| 测试 | `python -m pytest tests` → **74 passed**（0.3s） |
| 独立导入 | 仅以 43 根为 `sys.path` 时全部模块导入成功，`compute()` 返回 3 类资产 |
| 11 域引用 | 运行时代码零引用（`docs/p3_shadow_compare.py` 为归档脚本，缺 11 模块时优雅退出） |

### 16.2 运行时产物（`runtime/`）

| 文件 | 现状 |
|---|---|
| `strategic_extension_signal.json` | 最新信号 `sig_20261109_e89bb4c4`，ts `2026-11-09T13:29:22Z`，`expires_at 2026-11-10T13:29:22Z`（已过期），`shadow=true`，`bridge_switch=true`，三类资产 total=51 / tier=light_defense / war_state=FREEZE |
| `shadow_gate_state.json` | `{consecutive_days: 0, last_qualifying_date: null}`（影子门禁未解除，`released=false`） |
| `shadow_gate_audit.jsonl` | 每次发布追加门禁审计（bridge_on / qualifying_today / p3_ok / released / shadow） |
| `strategic_elements_history.jsonl` | 四要素历史随发布持续追加，供 23 系统训练样本积累 |

### 16.3 发布机制

- **云端**：systemd timer `dreambuddy-43-strategic-publish.timer` 每小时 :18/:48 触发 `dreambuddy-43-strategic-publish.service`（oneshot，`User=luke`，`CYCLE_STATE_BRIDGE=1`，`python -B -m strategic_extension.signal_publisher`）；
- **本地**：无调度器，需手动 `python -m strategic_extension.signal_publisher`（cwd=43-战略承接推演层）；`publish()` 采用临时文件 + `os.replace` 原子落盘，失败不阻断返回值；
- **开关**：`CYCLE_STATE_BRIDGE=1` 承接 40 产出物（云端开启）；`ODAILY_ENGINE_BOOST` / `FUND_7ENGINES_BOOST` 默认关闭。

### 16.4 下游消费方（均只读 runtime 信号）

| 系统 | 入口 | 读取方式 |
|---|---|---|
| 42-协调层 | `adapters/strategic_extension_adapter.py` | 读取 runtime 信号，source=strategic_extension 进入 SignalBus |
| 23-自进化 | `dreambuddy_evolution/adapters/data_pipeline.py`（5g 注入点） | `kline_data["strategic_extension"]`，fail-open |
| 13-通用风控 | `risk_capital/capital_allocator/constraint_envelope.py` | 四档约束包络钳位（lev/资产数/多空数/net_bias） |
| 50-主矛盾评估器 | `adapters/constraint_loader.py` | 读取约束口径 |
| 15-监控告警 | `config/monitoring.yaml` | 监控信号文件与 shadow_gate_state |

### 16.5 已知边界（本次不处理，显式记录）

1. **过期信号**：42/13 消费方只读文件与 ts，不校验 `expires_at`；云端 cron 正常运行时可覆盖，但若发布中断，过期信号仍可能被消费（修复需跨域改动，本次范围外）。
2. **影子门禁**：`shadow=true` 仍为默认状态，影子门禁解除需连续达标 + P3 门槛，本次不解除。
3. **本地 PG 凭据**：本机 `role "dreambuddy" does not exist` 导致情绪通道/新闻 PG 查询 fail-open（中性 50），属运行环境问题，非代码缺陷。
4. **力向量**：仅保留 `models.py` + `strategic_mapper.py` 纯映射与单测，不参与五维评分与信号决策。

### 16.6 复验命令

```bash
cd 43-战略承接推演层
python -m pytest tests -q                      # 74 passed
python -m strategic_extension.signal_publisher # 手动发布，检查 runtime 产物
grep -rn "memory_l4\|five_domain_sqlite_reader\|skill_engine\|llm_bridge" strategic_extension --include=*.py  # 应为空
```

---

## 十七 · P1 逐币宏观因子（2026-12-02）

### 17.1 逐币发布产物

| 产物 | 说明 |
|---|---|
| `runtime/strategic_extension_signals.jsonl` | 逐币一条，`source=43-strategic`，`role=macro_factor`、`family=40-family`、`parent=40`、`shadow=true`；payload 含 `five_scores/inputs_used/default_ratio/defaulted_submetrics/constraint_clip` |
| `runtime/strategic_extension_signals_skipped.jsonl` | 未发布币的 `skipped_reason` 与输入快照（不伪装中性） |
| `runtime/strategic_extension_signal.json` | 旧单币信号保留兼容，作为 JSONL 缺失时的回退 |

准入：上游无 `skipped_reason`、MA200/washout 至少一项有效、`default_ratio ≤ 0.40`；`confidence_final = confidence_raw × (1 - default_ratio)`；40 包络越界截断并写 `constraint_clip`。

### 17.2 42 多币发布

`42/adapters/strategic_extension_adapter.py` 优先读 JSONL（`load_43_signals`），逐个 symbol 走既有 source 别名策略；JSONL 为空/缺失时回退旧单文件，fail-open 不阻断总线。

### 17.3 覆盖率门禁与审计

`scripts/audit_coverage.py` 统计 `publish_rate`、`skipped_reason` 分布、`default_ratio` 分布；阈值冻结为可发布率 ≥0.80、`default_ratio ≤ 0.40`。

2026-12-02 真实运行观测：`published=0/24`，`by_reason={stale_klines:23, default_ratio_exceeded:1}`（BTC `default_ratio=0.88`）。根因是逐币输入目前仅覆盖 MA200/washout，25 子指标中约 22 项 fail-open；**未放宽阈值**。

### 17.4 独立证据装配（E0–E4，用户 2026-12-02 确认）

为补齐将/法维并避免直接绑定 40 中间产物，43 采用"独立证据层"：

1. **直连原始源**：允许 43 只读直连 18 DB/价格源与 11 BCRM2 模块，不消费 40 的 `cycle_state/fund_flow/washout_verdicts` 中间 JSON。
2. **将/法按资产类级采集**：系统级状态采集一次，显式复制到该池逐币；证据真实存在，不逐币伪造。
3. **黄金向量硬门禁**：43 移植 40 的算法函数必须通过固定输入/输出向量比对；不一致阻塞合并。未来专属调参必须显式升 `params_version` 并更新向量，禁止未声明漂移。该门禁不约束逐币最终信号、将/法维（40 无参考）与数据新鲜度差异。

阶段：E0 字段契约与证据骨架 → E1 道/天/地独立采集 → E2 将维（11/13/22/23）→ E3 法维（49/11/13/23）→ E4 覆盖率复跑与调参接口。

### 17.5 开关

- `STRATEGIC_PER_TOKEN_ENABLED=1` 才启用逐币发布（默认关闭，对齐 SPEC §7）；`=0` 回滚到旧单信号。
- `STRATEGIC_DEFAULT_RATIO_MAX` 固定 0.40，不提供放宽入口。

### 17.6 实施进度与实测（E0–E4，2026-12-02）

已落地文件：

| 阶段 | 文件 | 职责 |
|---|---|---|
| E0 | `strategic_extension/evidence_provider.py`、`config/macro_evidence_sources.json` | 25 子指标契约、provenance/freshness/defaulted 计量；缺失/过期/样本不足不注入 |
| E0 | `strategic_extension/golden_vectors.py`、`tests/golden/vectors_40.json` | 黄金向量加载/哈希校验/比对，不一致阻塞 |
| E1 | `strategic_extension/macro_algorithms.py` | 移植 40 的 `classify_change`/`run_state_machine`/`pct_rank`/`yoy`/`latest_common_month`/`clock_quadrant` |
| E1 | `strategic_extension/macro_collector.py` | 18 价格源（MA200 保留本地）、19 DAL 宏观、11 BCRM2 洗盘 |
| E2 | `strategic_extension/system_collector.py` | 11 绩效（20 样本门槛）、13 风控、22 运行模式；按资产类一次采集 |
| E3 | `strategic_extension/strategy_collector.py` | 23 组合库登记、23 回测摘要、23 复盘/退役（49/11 登记产物缺失） |
| E4 | `strategic_extension/per_token_pipeline.py`、`signal_publisher.py` | 类级证据逐币显式复制、接入 JSONL 发布 |

实测（阈值未放宽）：`published=23/24`、`rate=0.9583`、`max default_ratio=0.12`（regime 补齐后 0.16→0.12）、门禁 PASS；跳过 1 币为 `stale_klines`。剩余默认项为 3 项：`factor_coverage_pct`、`win_rate`、`strategy_match_pct`。**用户 2026-12-02 确认不补**——43 域核心是对代币进行宏观维度推理，这 3 项不作为验收项，不为凑覆盖追加上游产物；保持默认并由 `default_ratio` 如实计量。

### 17.7 54 点阵图适配（P1+，2026-12-02 用户确认）

`strategic_extension/matrix_view.py` 把逐币 JSONL 投影为 54 `matrix` 图契约（`spec_version=1.0`）：行=资产，列=道/天/地/将/法，`values` 只放 0-1 归一分数；缺失写 `None + unavailable`，不补 0；单元格附原始分、状态与 `defaulted`（按证据契约 submetric→domain 映射）。产物 `runtime/strategic_extension_matrix.json`。

边界：不改 54 任何契约、不写信号、不参与发布门禁；`source_capability=43-strategic`，不声称 D-E19。真实产物 23 行×5 列，`quality=good`。

### 17.8 regime 独立实现（P1+，2026-12-02 用户确认）

`strategic_extension/regime_classifier.py`：借鉴 23 的 ADX14 + 20/60 日波动率比口径，**43 单独实现，不 import/不调用 23/54/11**；不足 20 根返回 None，异常 fail-open `ranging`。映射口径：`TREND + 20日收益符号 → trend_up/trend_down`，`RANGE/CRISIS → ranging`。黄金向量 `tests/golden/vectors_23_regime.json` 为手写期望值，不依赖 23 代码生成。

与 11 洗盘事件的关系：洗盘命中时覆盖为 `ranging/trend_down`（事件态优先），否则用 43 独立判定。复跑后 24 币全部有 regime，`max default_ratio=0.16→0.12`。

### 17.9 云端逐币发布与 42/50 接线（2026-12-02 实测）

- 新增 `scripts/publish_per_token.py`：调用 `publish_per_token_with_evidence()` 生成逐币 JSONL，供 42 消费；退出码 `published>0` 为 0。
- 40 日更 `40-周期神经网络系统/scripts/run_daily_pipeline.sh` 末尾调用该 CLI（fail-open：43 失败不回滚 40，42 回退旧单文件）。
- 云端实测：24 币 `published=23/24`（SKHYNIX stale）、可发布率 `0.9583`、`max default_ratio=0.08`，门禁 PASS；42 总线 `strategic_extension` **23 条**（此前仅 1 条旧单文件）。
- 50 实测：BTC path `43-strategic D1 w=0.10`，与 `11-bcrm-tactical D3 w=0.20`、`11-bdsm C6 w=0.1575` 并存，`collision conflict=true`；40-* 仍为 G1 `w=0`。
- 边界：43 不计算 50 权重、不放宽阈值；总线沿用旧别名 `strategic_extension`，由 50 归一到 `43-strategic`。

---

## 十四 · 变更记录

| 版本 | 日期 | 变更内容 | 依据 |
|---|---|---|---|
| v1.0 | 2026-10-28 | 终审冻结版（定位/架构/五维映射/安全机制/迁移策略/路线/验收/冻结决策） | 评审通过 |
| v1.1 | 2026-10-28 | 增补：§九 P2承接实施记录（四维映射表+法维不承接决策+验证记录）；§十 编码器预留接口；§十一 三层矛盾职责边界+43层分歧上报规划；§十二 战略四要素推演规划；§十三 多尺度统一架构对齐；§六 路线表增加P5阶段与状态列 | 20261028架构调研（P2实施/扩展承接/矛盾边界梳理/四要素定位/多尺度评估） |
| v1.1a | 2026-10-28 | §六 路线表 P3 影子比对状态更新为完成（9用例135项比对一致率100%，远超85%阈值，迁移等价性验证通过） | docs/p3_shadow_report.json |
| v1.1b | 2026-10-28 | §六 路线表 P4 状态更新为43侧完成：新增 signal_publisher.py（42层统一SignalSchema，source=strategic_extension，horizon=days，shadow标记，fail-open保守默认），首份信号产出物落盘 runtime/strategic_extension_signal.json；端到端接入待42层SignalBus代码落地 | 42层SPEC §21.1/21.4 接入规范 |
| v1.1c | 2026-10-28 | §六 路线表 P4 状态更新为完成：42层落地最小SignalBus（signal_bus.py，Schema校验+链式过滤器F1/F2/F3/F5+总线状态原子落盘，纯只读汇聚）+43层Publisher适配器（adapters/strategic_extension_adapter.py）+registry.yaml接入声明；端到端验证通过（43信号发布accepted，source=strategic_extension贯通，shadow标记保留） | 42层SPEC §二/§21.1；runtime/bus_state.json |
| v1.1d | 2026-10-28 | §六 路线表 P5 状态更新为完成：新增 strategic_elements_deriver.py（四要素推演：资产配比/多空配比/资金姿态/标的排序 + 分支对比 element_comparison + 分歧检测 contradiction_trigger）；四要素结果并入 signal_publisher.py payload 随信号发布到42层总线，端到端验证通过（posture=moderate，ranking_top=AVAX/USDT，当前无分歧）；测试基线 60 passed 不变 | SPEC §十二 规划；42层 runtime/bus_state.json |
| v1.1e | 2026-10-28 | §十三 演进路径三方向实施：方向1 23系统消费侧接入完成（data_pipeline.py 5g注入点，只读42层总线，shadow透传不参与裁决权重，验证通过）；方向2 编码器接口就绪确认（受X1门槛数据积累阻塞）；方向3 四要素历史记录机制落地（strategic_elements_history.jsonl 随发布追加，训练数据积累启动）；测试基线 60 passed 不变 | SPEC §13.3/§13.4 |
| v1.1f | 2026-11-14 | 修复战略外延信号恒 neutral（721/721，total 恒 51）：方向阈值 65/45 → 53/47；将维覆盖度基准 800 → 48 个月；云端 unit 开启 CYCLE_STATE_BRIDGE=1 承接 40 真实产出物。验证：云端 total=53 → long 0.56，42 总线已透传 | SPEC §三 |
| v1.2 | 2026-10-28 | §十五 五维语义重构（方案A）：新增 domain_semantics.py（内部键↔交易市场语义映射，新权重 20/25/20/15/20）+ sentiment_channel.py（自建情绪通道，fail-open 中性 50）；signal_publisher.py payload 新增 semantic_view；测试基线 60 passed 不变 | SPEC §十五；v1.0 冻结决策 #2 |
| v1.2.1 | 2026-10-28 | §15.3/§15.4 修正与待办①关闭：F&G『停更』确认为误判（18 层 2026-10-17 已完成 SQLite → PostgreSQL 迁移，采集持续正常）；sentiment_channel.py 数据源切换为 PostgreSQL 优先（复用 18 层 sink_postgres 密码发现逻辑，不硬编码凭据），回退 SQLite；综合值缺失时回退分量均值；切换后验证通过（available=true，情绪分 58，实时 F&G）；测试基线 60 passed 不变 | 38-数据库管理系统 SPEC 方案 4；PostgreSQL metrics 实测 |
| v1.2.2 | 2026-10-28 | 同类问题排查修复 + 待办②关闭：① five_domain_feature_computer.py 的 _fetch_news_72h_limit200（7引擎 news 读取）同样读 SQLite 旧库，切换为 PostgreSQL 优先（复用 sentiment_channel.query_pg 公共查询函数），回退 SQLite，显式 db_path 保持测试语义不变；验证 news 200 条实时数据恢复；② 待办②归类微调：fedfunds_rate 央行政策子指标从道维（资金流向）移至天维（宏观政策），道维 6→5 子指标、天维 4→5 子指标等权，内部键名不变；验证移维生效（tian diff -8，dao diff 0）；测试基线 60 passed 不变 | 18 层 PG 迁移影响面排查；SPEC §15.4 待办② |
| v1.2.3 | 2026-10-29 | 发布机制变更：信号发布从手动触发改为 crontab 定时高频发布（luke 用户，每小时 18/48 分，python -m 模块方式），四要素历史（strategic_elements_history.jsonl）随发布持续追加，与分支神经网络子系统持续对齐积累训练样本；验证 cron 自动发布生效（四要素历史自动追加）；同日修复 39 层语义事件停更（trader.log 10-25 轮转导致状态错位，重置状态追回 4873 条，crontab 每小时 3/33 分 --live 增量恢复） | P5/P6 数据积累健康度检查；分支子系统对齐需求 |
| v1.3 | 2026-11-18 | 独立化收尾：11 域战略层删除后，43 清理 4 处残留（five_domain_sqlite_reader 依赖→18 层 data_center.db 本地推导；删除 a3_strategy_adapter.py；删除 Force Vector 影子计算与开关；删除 strategy_algo_layer 路径 B 死代码）；§一架构改自建情绪通道、§五重写为独立化收尾、§六/§七改自洽验收、§八决策#2 关闭、新增§十六实际运行状态；验证 74 passed + 独立导入 OK | 2026-11-18 独立化审计；11 域战略层删除（working tree） |
| v1.3.1 | 2026-11-18 | 云端部署验证修复：`sentiment_channel._discover_pg_password` 增加 `18-数据获取中心/.env`（DATABASE_URL）候选来源，修复云端 `fe_sendauth: no password supplied` 导致的情绪通道 fail-open；部署后信号发布成功、信号 ts 刷新、情绪通道恢复 | 云端 43 发布服务实测；18 层 `start_scheduler.sh` 环境导出口径 |
| v1.4 | 2026-12-02 | 新增 §十七 P1 逐币宏观因子：逐币 JSONL 发布/跳过记录、42 多币发布与单文件回退、覆盖率审计脚本、独立证据装配 E0–E4 与黄金向量硬门禁；`STRATEGIC_PER_TOKEN_ENABLED` 默认关闭；真实覆盖率门禁观测 0/24（未放宽阈值）。测试 112 passed | PLAN/SPEC-宏观约束层 v0.5；用户 2026-12-02 决策 |
| v1.5 | 2026-12-02 | 补 §17.6–17.9：E0–E4 完成、54 点阵图、regime 独立实现、云端逐币发布 CLI 与 40 日更接入；云端 23/24 发布、42 总线 23 条、50 权重 43=0.10 与 11 双源并存；测试 167+ 全绿 | 云端实测；用户 2026-12-02 接线要求 |
| v1.6 | 2026-12-02 | 修复 shadow 门禁不可达：P3 条件由读取已不存在/已过期的 `p3_shadow_compare_report.json` 改为现场复算黄金向量（新增 `p3_gate.py`）；逐币 JSONL 接入统一门禁；同周期默认输入不再清零当日计数；SKHYNIX 等新合约跳过原因优先标 `insufficient_history`；40 technical_anchor 兼容非加密基础符号键；发布 summary 增加 `constraint_status` | 43 域云端检查排查；用户 2026-12-02 确认修复 |

> v1.0 冻结决策不变；v1.1 为实施记录与架构增补，不改变v1.0任何冻结决策。后续调整继续走版本变更流程（新版本号+变更记录+评审）。
