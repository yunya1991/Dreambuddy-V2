# 事件驱动策略系统 — 技术设计（v2.1 统一技术文档）

> **文档治理**
> - 本文档是 29 域**唯一最新统一技术文档**，同时覆盖 v1 只读能力与 v2 门禁全链路。
> - `SPEC-29二层门禁与新闻驱动-v0.1.md`、`SPEC-29预测市场时序预期差-v0.2.md`、`RESEARCH-*`、`CALIBRATION-*`、`REVIEW-*` 为**设计决策与实验记录**，不再是实现依据；与本文冲突时，以本文 + 代码为准。
> - `ENGINEERING_INDEX.md` 为模块索引；如与本文冲突，以本文为准。
> - 版本：v2.4 ｜ 日期：2026-12-05 ｜ 代码基线：`a3846d6836`

> **一页结论**
> 1. 29 是**独立事件驱动系统**：事件信号经 42 `29-event` 发布，自身不新开仓；强度分档执行"阻止反向开仓（≥0.75）→ 平逆向仓（≥0.85）"。
> 2. 生产仍是 **S0 shadow**（云端实测 `mode=shadow`、`state=inactive`），只计算、只落盘、只审计，不拦单、不平仓。
> 3. 新闻轨按当前生产阈值过滤后**经常为 0 targets**；单源事件的强度上限远低于 0.75 进入阈值，这是设计取舍而非 bug。
> 4. 事件体系只有"事件类型 × 资产类别（12 桶）"，**缺少行业/赛道层**；半导体、AI 存储这类产业级利好会被压平进 `us_stock` 桶。
> 5. 本文新增 **赛道层（sector layer）设计**（§6，尚未落地），用"事件 → 赛道 → 标的"补齐 MU 类漏拦，不改变既有类别层与平仓纪律。

---

## 0. 本次改版缘起（2026-12-01）

**事故回放（北京时间）**

| 时间 | 事件 |
|---|---|
| 11-30 17:05 | 新闻：美股半导体盘前走高、SK 海力士涨超 6%，39 已识别 `MU`，情绪利好、分值 0.998 |
| 11-30 18:32:00 | 50-NN 生成 MU `short` live 决策（confidence 0.304） |
| 11-30 18:32:01 | 29 审计：`mode=shadow / state=inactive / targets=[] / events=[]` |
| 11-30 18:32:08 | 50-NN 开空 MU（0.44 @ 677.2） |

**复盘结论（五个独立失效点，缺一即漏拦）**

1. **无执行权**：S0 shadow 下 50/22 的 `enforce=false`，即使有 target 也不会拦。
2. **单源过滤清零**：`corroboration=0.5 < 0.815`，50 条热榜生产过滤后通过 0 条。
3. **产业事件被降级**：`market.movers` 落到 `unclassified`、韩国稳定基金错归监管类，均为 `tighten_only`（只收紧、不出方向）。
4. **无标的/赛道契约**：`symbol_hits` 只做诊断，未进入 VetoState；`single` scope 事件不产生 `targets`。
5. **类别强度够不到阈值**：单源新闻按现行公式 strength 约 0.1–0.2 量级，达不到 `off=0.55`。

同期 29 域已有一批重要更新（G-01~G-13、M1 跨资产特征、预测市场 v0.2 设计冻结、23 域解耦），本文一并纳入现状描述。

---

## 1. 定位与硬边界

### 1.1 定位

29 = **离散单点事件冲击的快速方向判断**，用于在主网络（42/50）之外补尾部风险缺口：

- 当事件方向强度足够高时，**否决 50-NN 的反向开仓**；
- 对 50-NN 的**反向持仓**发起 reduce-only 平仓；
- **不抢方向、不代下单、不参与 50-NN 方向投票**；事件信号只经 42 总线 `29-event` 输出，供协调/观测消费。

### 1.2 三条硬边界（不可协商）

1. **29 永久失去开仓权**（`EventDrivenTrader.ALLOW_OPEN=False`，`run.py trader` deprecated）。
2. 29 只输出 **方向 + 方向强度 + 作用域**，不输出仓位、不输出价格。
3. 门禁与平仓**只作用于 50-NN**；11 域模拟盘、23 域均不在范围。

### 1.3 域边界

| 域 | 关系 |
|---|---|
| 39 金融语义蒸馏 | 提供 `hot_news.json` / `news_digest.json`、标签与情绪；29 只读 |
| 54 能力聚合层 | 提供事件研究 CAR、分位、跨资产证据包；29 只读、严格 `as_of` |
| 48 regime | 提供 `risk_on/neutral/off/crisis` 四态；29 复用不重算 |
| 42 协调层 | `29-event` 适配器直读 `runtime/event_veto_state.json`（VetoState）发布 `event_driven` 信号；shadow 状态在 payload 标 `shadow=true`，由消费方甄别 |
| 50-NN | **第一层消费方**：决策生成前查 veto（`adapters/veto_constraint.py`） |
| 22 执行引擎 | **第二层兜底**：网关/执行器下单前查 veto（`event_veto.py`、`x1_live_executor.py`）；平仓由 `event_veto_close.py` 执行 |
| 23 自进化 | 2026-12-01 起**已移除 29 影子注入**，entry23 独立心跳，互不影响 |
| 13 通用风控 | 门禁插在 22 网关，**不进 13 规则库** |
| 15 监控告警 | 监控 VetoState 新鲜度（300s）与审计（1h） |

---

## 2. 当前生产形态（事实优先）

**云端实测（2026-12-01 04:25Z）**

| 项 | 值 |
|---|---|
| systemd 环境 | `EVENT_GATE_M1=1`、`EVENT_GATE_M1_HORIZON=24h` |
| VetoState `mode` | `shadow` |
| VetoState `state` | `inactive` |
| `reason` | `news_shock: max_strength 0.0 < off` |
| `targets` | `[]` |
| M1 | 影子推理，只写 `components.m1`，不改方向/强度 |

**结论**：代码链路已就绪，但**生产门禁尚未启用**；当前阶段只能靠审计回答"如果 live 会拦什么"。

### 2.1 灰度阶段

| 阶段 | mode | 行为 | 当前 |
|---|---|---|---|
| S0 | shadow | 只算、只写状态、只审计 | **生产中** |
| S1 | shadow + 回放 | 近 30 天新闻 + 持仓回放，统计会拦/会平/事后对错 | 部分完成（90d 回放做了 Brier/误平成本） |
| S2 | live（仅否决） | 开启 22 拦截，关闭自动平仓 | 未开始 |
| S3 | live（否决 + 平仓） | 全量 | 未开始 |

> **准入纪律**：S1 回放结论必须人工评审通过才可进 S2；S2 稳定运行后人工评审才可进 S3。**不得跳过 S2 直接开平仓。**

---

## 3. 总体架构

### 3.1 分层

```text
输入层    39 新闻/标签   54 证据包    48 regime    40 资产表    18/19 预测市场
             │              │            │            │             │
事件理解层  event_asset_matrix（归一/矩阵）  event_tag（四维）  regime_matrix（四态覆盖）
             │
聚合层     news_event_source ──► NewsTrack(targets, symbol_hits, tighten_event_ids,
             │                              policy_event_types, sentiment_score)
强度层     direction_strength（脉冲/半衰期/滞回/交接）
           stat_baseline（CAR/分位/z）→ direction_fusion（矩阵×统计×LLM）
           light_model / m1_model（影子，不改方向）
             │
输出层     event_gate_runner ──► runtime/event_veto_state.json（VetoState）
             │                   runtime/event_gate_audit.jsonl
消费层     50 veto_constraint（第一层）  22 event_veto / x1_live_executor（第二层）
           22 event_veto_close（平仓）    15 监控告警
```

### 3.2 控制流

1. 39 产出新闻 → 29 按 `NEWS_WINDOW_H=24` 取窗；
2. `event_asset_matrix` 归一事件类型、推断 sub_type、按 scope 选路由；
3. `news_event_source` 聚合出类别 `targets` 与诊断用 `symbol_hits`；
4. `event_tag` 计算 actor/surprise/credibility/capacity → `quality`、`tighten_only`；
5. `direction_strength` 叠加脉冲衰减、半衰期、时间止损、政策冷却钟、regime 乘数；
6. `event_gate_runner` 用 `0.75/0.55` 滞回生成 VetoState（含 `thresholds.close=0.85`），原子落盘 + 审计；
7. 42 `29-event` 读 VetoState 发布事件信号；50 决策前查 veto；22 下单前兜底；22 平仓执行器按 `close` 档生成 reduce-only 意图。

### 3.3 运行入口与开关

| 入口/开关 | 说明 |
|---|---|
| `python3 run.py gate [--mode shadow|live] [--loop]` | 生产门禁唯一入口 |
| `python3 run.py signal` | v1 信号评估（只读回归） |
| `python3 run.py trader` | **DEPRECATED**，29 无开仓权 |
| `EVENT_GATE_MODE` | `shadow/live`，云端用 systemd drop-in 切换，不改 unit |
| `EVENT_GATE_M1` / `EVENT_GATE_M1_HORIZON` | M1 影子推理开关与周期（24h/4h） |
| `EVENT_GATE_SHADOW_NOTIFY=0` | 关闭影子模式飞书预警（默认开启） |
| `EVENT_GATE_REGIME` / `EVENT_GATE_TIMING` | regime 覆盖 / 技术面 advisory |
| `29_EVENT_GATE_KILL=1` 或 `runtime/EVENT_GATE_KILL` | kill-switch，直接不评估 |
| `EVENT_POLICY_CLOCK=0` | 关闭政策冷却钟 |
| `EVENT_VETO_ENFORCE=0` | 22 侧应急关闭门禁（运维开关） |

---

## 4. 事件分类与映射（现状）

### 4.1 事件类型

代码基线共 **20 个 canonical 类型**（`event_asset_matrix.py:36-60`）：

`geopolitical_conflict`、`trade_policy`、`sanctions`、`monetary_policy`、`macro_data`、`fiscal_policy`、`earnings`、`regulation_enforcement`、`financial_stability`、`crypto_specific`、`capital_action`、`product_tech`、`policy_support`、`policy_tightening`、`commodity_supply`、`sovereign_credit`、`election_politics`、`market_structure`、`fund_flow`、`unclassified`。

> 旧文档写"13 canonical"，后扩至 15；v0.5（P2）再新增 5 类，共 20；以代码为准。

### 4.2 资产类别（12 桶）

`EXPOSURE_BUCKETS`（`event_asset_matrix.py:57-70`）：
`us_index`、`us_stock`、`us_etf`、`rates_credit`、`fx`、`precious_metal`、`energy`、`industrial_metal`、`crypto_l1l2`、`crypto_l3l4`、`apac_index`、`cn_equity`。

### 4.3 路由规则

| scope | 处理 | 结果 |
|---|---|---|
| `macro` / `broadcast` | `regime_class_directions` 按事件类型广播到全部类别 | 产生多类别 `targets` |
| `single` | 逐 symbol 解析，**只写 `symbol_hits`** | **不产生 `targets`，天然无法门禁** |
| `multi` | 逐 symbol 解析，同时半权重外溢到所属桶 | 产生桶级 `targets` + `symbol_hits` |

> 这是 §6 的直接动因：单标的产业新闻在当前体系里"看得见（symbol_hits）但用不上（无 target）"。

### 4.4 四维标签（G-01）

`event_tag.build_event_tag` 输出：

| 维度 | 含义 | 缺失处理 |
|---|---|---|
| `actor` | 发布主体权威度 A | 缺失 → A=0.4 且 `tighten_only=True` |
| `surprise` | 预期差 | 缺失只降 `quality`，不臆造 |
| `credibility` | 可信度 C = A × 重复性 × 制度化 × 落实 | `<0.4` → 视为喊话，`tighten_only=True` |
| `capacity` | 承接能力 Cap | 缺失回落 0.4，只降 `quality` |

`tighten_only` 语义：**证据不足，只允许收紧，不允许放行平仓**；它是一个安全标记，不是方向信号。

### 4.5 regime 覆盖与政策冷却

- **P1-8**：`regime_matrix` 在 `risk_off/crisis` 下整桶方向翻转；缺失回退静态矩阵。
- **G-04**：日级政策冷却钟。政策事件后 10 个交易日内信号衰减仍保持 `active`；60 个交易日后重新武装；60 天内重复政策事件不重置起点；方向切换即重开。

### 4.6 已知表达缺口

1. **无行业/赛道层**：半导体、AI 存储、光模块等只有 `product_tech` + `us_stock`，没有中间层。
2. **`single` scope 不出 target**：单标的新闻无法触发门禁。
3. **`symbol_hits` 未进契约**：仅供测试与诊断，VetoState/50/22 都不读。
4. **`unclassified` 恒为 `tighten_only`**：市场异动类新闻（`market.movers`）系统性失效。

### 4.7 宏观日历事件链路（2026-12-05 落地，M-A0~M-B0 + 日历闭合批）

**定位**：与新闻轨并列的第二条事件源——离散宏观事件（CPI/NFP/FOMC/PPI/零售/GDP/BOJ/ECB/拍卖）按发布窗口驱动方向与门禁强度。仅做门禁/平仓，**禁止开仓**；模型（jev）未接入前基础链路自足。

**链路**（`event_gate_runner` 每轮拉起）：
`19 DAL mm_events` → `macro_calendar_source`（归一 `_TYPE_ALIASES` + 窗口读取）→ `macro_window_tracker`（pre_event/hard_veto/release/press_conf/repricing/post_event）→ 仲裁（同日多事件按优先级）→ `rate_expectation_chain.evaluate_macro`（方向三态 + confidence + `chain_trace`）→ `macro_event_source.evaluate_gate_view`（view/component/open_block）→ `event_gate_runner` 融合落 VetoState（schema 1.3）。

- **数值注入**：`macro_dal_context` 按 `event_type` 从 `mm_metrics` 注入字段（零售 `RSAFS/RSXFS`、GDP 分项、BOJ `IRSTCI01JPM156N`、ECB `ECBDFR/ECBMLFR`、拍卖 `treasury_auction`），**全部可选默认 None + FAIL-OPEN**，不改变 P2 灰度口径。
- **字段驱动事后通道**：真实官方日历无 consensus/actual，`FIELD_DRIVEN_POST_EVENTS={boj,ecb,auction}` 仅在 `release/repricing` 阶段由注入字段直接定向（BOJ/ECB 利率变化、拍卖委托 `_liquidity_view`），事前阶段不消费利率变化；未命中回退原分发。
- **日历来源**（`mm_events` 现 4904 行）：官方 JSONL（`fed_calendar`/`macro_calendar`，窗口重建）+ `treasury` auction 派生（19 从 `mm_metrics` 同日合并，4287 行）+ `official_calendar`（18 `official_release_calendar`：Census 零售 / BEA GDP 轮次 / BOJ MPM / ECB GC，69 行）。19 sync 窗口 DELETE 豁免后两者。
- **缺口**：残余 13 场景需新源（BLS vintage / ADP / ISM 分项 / 声明纪要 NLP / 中国社融）；auction 未来日程与四家日历历史深度另排。详见 `SPEC-29宏观事件链路打通与三阶段验证-v0.1.md` §7.1。

---

## 5. 新闻轨强度计算（现状）

### 5.1 过滤门槛（生产默认）

| 参数 | 默认 | 说明 |
|---|---|---|
| `NEWS_WINDOW_H` | 24 | 聚合窗口 |
| `NEWS_MIN_IMPORTANCE` | 60 | 单条新闻门槛 |
| `NEWS_MIN_CORROBORATION` | 0.815 | 要求 ≥2 源印证 |
| `NEWS_DIR_EPS` | 0.15 | 方向判定死区 |
| `HEAT_REF` | 3.0 | 热度归一参考 |
| `STATE_TTL` | 300s | 消费方最大容忍陈旧 |
| `COOLDOWN` | 2h | 同事件平仓冷却 |

### 5.2 聚合与强度

```text
score(bucket)    = weighted_sum / weight_total          # [-1, 1]
heat(bucket)     = weight_total / HEAT_REF
strength(bucket) = |score| 经热度/印证平滑后映射到 [0, 1]
```

- **单次计权**：同一 `event_id` 只计一次，避免重复放大。
- **单源上限**：单源、重要度 60–70 的新闻，其 `strength` 上限只有 0.1–0.2 量级（本地用 11-30 原文复算验证），**达不到 `off=0.55`**。
- 该取舍是刻意的：宁可漏拦，不可误平；代价是"重大产业利好被静默"。

### 5.3 滞回与时间维度

| 机制 | 规则 |
|---|---|
| 滞回 | `max_strength ≥ on(0.75)` 进入 `active`；`< off(0.55)` 退出 |
| 脉冲 | `strength × exp(-t/τ)`，同类别出现新 `event_id` 时重置 `elapsed_h` |
| 半衰期（G-11） | `monetary 72h / geopolitical 24h / fiscal 72h / earnings 120h …`，未知 24h |
| 时间止损（G-11） | 默认 120h，超时直接退出（独立于 strength） |
| 交接（D5） | 强度跌破阈值后，影响交给宏观轨 `news` 维，参与趋势级计算 |
| 新闻轨 vs 宏观轨 | `w_shock` 线性交接，不重复计权 |

### 5.4 阈值语义

- **开仓拦截**：`target.strength ≥ 0.75`（`thresholds.on`）才拦反向开仓。
- **平仓（分档）**：`target.strength ≥ 0.85`（`thresholds.close`，先验待回放标定）才平逆向仓；旧状态（1.1）无该字段时回退 `on` 档；`tighten_only` 的 target 不参与平仓。
- **退出**：`<0.55` 解除门禁。
- 配置：`EVENT_GATE_CLOSE_ON` 可覆盖 close 档；`close` 恒取 `max(close, on)` 防止倒挂。

---

## 6. 赛道层设计（v2.1 新增，P0 已本地落地 / 生产 shadow）

> 本节描述的设计已于 2026-12-01 完成 P0 本地落地（`event_driven/sector_map.py`，schema 1.2），并随 29 域仍在 **shadow** 运行；生产云端未部署，S1' 准入评审未开始。

### 6.1 要解决的问题

2026-11-30 的 MU 事件暴露的不是"某个标的判错"，而是**事件表达层级缺失**：

- 新闻说的是"半导体/存储板块上涨、SK 海力士领涨"；
- 系统只有 `us_stock` 一个大桶，把所有美股压成一个方向；
- 产业利好要么被平均掉，要么因为单源、single scope、unclassified 而消失；
- 最终 50 的技术面做空信号无人制衡。

### 6.2 设计原则

1. **产业事件是一级信号**：赛道级利好/利空与宏观事件同级，不再只当个股附属。
2. **方向性**：利好禁空、利空禁多；不是禁止该赛道所有方向。
3. **不外溢**：只作用于赛道内已映射标的，禁止"半导体利好 → 全科技禁空"。
4. **只拦反向开仓**：默认不扩展自动平仓（平仓仍走 S3 纪律，见 §10）。
5. **不改方向票**：赛道层只回答"能不能开"，不参与 50 的方向评分。
6. **可解释**：每条赛道 target 必须携带证据（新闻 id、命中的赛道关键词、映射标的、领涨标的）。

### 6.3 赛道本体（taxonomy v0.1）

| sector_id | 中文 | 核心子类 | 说明 |
|---|---|---|---|
| `semiconductor.ai_memory` | AI 存储 | HBM / DRAM / NAND / 存储模组 | 本轮 MU 所属 |
| `semiconductor.foundry` | 晶圆代工 | 先进制程 / 成熟制程 | — |
| `semiconductor.equipment` | 半导体设备 | 光刻 / 刻蚀 / 量测 | 受出口管制影响大 |
| `semiconductor.analog_mcu` | 模拟与 MCU | 电源 / 射频 / MCU | 周期属性强 |
| `semiconductor.eda_ip` | EDA / IP | 设计工具 / 指令集 | — |
| `software.ai_infra` | AI 基础设施 | 算力云 / 推理服务 | 与半导体区分，避免混为一谈 |
| `energy.oil_gas` | 油气 | 上游 / 油服 | 复用 `energy` 桶 |
| `biotech` | 生物科技 | 创新药 / CXO | 复用 `us_etf: XBI` |

> v0.1 只落地**半导体链**（MU 事件直接相关），其余赛道先建 ID 不建映射，防止一开始摊大饼。

### 6.4 事件 → 赛道识别

按优先级取证据，命中即停：

1. **39 显式标签**：新闻 `tags.sector` / `tags.industry`（若 39 已产出，直接消费）。
2. **主体映射**：标题/正文出现赛道核心公司（如 SK 海力士、三星电子、美光、西部数据）→ 对应赛道。
3. **产品/技术关键词**：HBM、DRAM、NAND、存储涨价、扩产、缺货、AI 服务器 → `semiconductor.ai_memory`。
4. **板块表述**：半导体、芯片股、存储板块、费城半导体指数 → `semiconductor.*`。
5. 未命中 → 不生成赛道信号（**禁止猜测**）。

**叙事通道（D11，2026-12-01 新增）**：主体未命中时，允许按 `NARRATIVE_RULES` 的叙事主题定向，但必须同时命中该赛道**产品词**（`SECTOR_DEFS.keywords`）作为锚点，`credibility ≥ 0.5`；单源需 ≥3 维证据（叙事 + 产品 + 板块/供应链/领涨），多源 ≥2 维；方向由叙事规则决定，不采用新闻语气；同赛道叙事方向冲突 → `mixed`。聚合阶段主体信号优先，叙事只补空位，避免反向叙事把主体信号判成冲突丢弃。证据写入 `sector_targets.evidence.kind / narrative_ids`。

同时输出 `polarity ∈ {positive, negative, mixed}` 与 `confidence`；`mixed` 不生成禁开。

### 6.5 赛道 → 标的映射

| sector_id | core（核心敞口） | secondary（次要） | peer_evidence（仅证据，不可交易） |
|---|---|---|---|
| `semiconductor.ai_memory` | `MU` | `WDC`、`STX`、`SNDK`（若在 50 注册表） | `SKHY`（SK 海力士）、`005930.KS`（三星） |
| `semiconductor.foundry` | `TSM` | `INTC`、`GFS` | `TSMC.TW` |
| `semiconductor.equipment` | `AMAT`、`LRCX`、`KLAC` | `ASML` | `ASML.AS` |
| `semiconductor.analog_mcu` | `TXN`、`ADI`、`NXPI` | `ON`、`STM` | — |
| `semiconductor.eda_ip` | `CDNS`、`SNPS` | `ARM` | — |

约束：

- 映射表**必须与 50 注册表对齐**；不在注册表的名称只能作 `peer_evidence`，不得产生开仓/平仓动作。
- 非美股（韩股、台股）只作**领先证据**，解决"新闻主体不可交易"的问题（本次 SK 海力士即此类）。
- `secondary` 的禁开强度按 `core` 打折（建议 ×0.85，待标定）。

### 6.6 赛道强度模型（建议）

```text
sector_raw = w1·importance_norm
           + w2·polarity_confidence
           + w3·corroboration
           + w4·leader_move_norm        # 领涨标的涨幅/跌幅分位
           + w5·breadth_norm            # 赛道内被提及标的数
           - w6·staleness_penalty       # 距发布时间衰减

sector_strength = clamp(decay(t) · sector_raw, 0, 1)
```

- **独立阈值**：`sector_on / sector_off` 单独标定，**禁止直接套用类别层的 0.75/0.55**。
- **单源可用**：产业新闻天然单源，允许单源进入，但必须同时满足"主体明确 + 极性明确 + 至少 2 个证据维度（主体/产品/板块/领涨）"。
- **叙事通道**：无主体时按 D11 生成，`confidence = min(1, 0.6 + 0.15·(维度数−2) + 0.1·(min(3,source_count)−1))`；该 confidence 只表示方向可信度，仍走同一 `sector_on/off` 阈值。
- **初值建议**：`sector_on=0.65 / sector_off=0.50`，仅作回放起点；必须经 S1 回放校准后写回配置，不得凭经验上线。

### 6.7 判定优先级与作用域

```text
标的直接命中（symbol veto）  >  赛道命中（sector veto）  >  资产类别命中（class veto）
```

- 三者为"或"关系：任一命中且方向相反即拦截，`reason_code` 记录命中层级。
- 只作用于 `sig.source == "50-nn"` 且 `action ∈ OPEN_ACTIONS`。
- 平仓/减仓路径不调用赛道 veto；赛道层**不新增平仓来源**。
- `reason_code` 约定：`EVENT_SYMBOL_VETO_29`（个股）、`EVENT_SECTOR_VETO_29`（赛道）、沿用 `EVENT_VETO_29`（类别）。

### 6.8 契约扩展（VetoState schema 1.2，拟）

在 schema 1.1 基础上**只增不改**：

```json
{
  "schema_version": "1.2",
  "sector_targets": [
    {
      "sector_id": "semiconductor.ai_memory",
      "direction": "long",
      "strength": 0.71,
      "polarity": "positive",
      "symbols": ["MU", "WDC"],
      "peer_evidence": ["SKHY"],
      "event_ids": ["d74ef63edbafdc7f"],
      "evidence": {"matched": ["SKHY", "HBM", "存储板块"], "breadth": 3, "leader_move": 0.062},
      "thresholds": {"on": 0.65, "off": 0.50},
      "expires_at": "2026-12-01T09:05:12+00:00"
    }
  ]
}
```

- 旧的 `targets`（类别层）保持不变；新消费方读不到 `sector_targets` 时自动降级为旧行为（FAIL-OPEN）。
- `expires_at` 由赛道半衰期计算，消费方必须校验。
- 每条 target 必带 `evidence`，审计可追溯。

### 6.9 消费方改动点（落地清单）

| 文件 | 改动 |
|---|---|
| `29/event_driven/sector_map.py`（新增） | 赛道本体、事件→赛道、赛道→标的、强度与阈值 |
| `29/event_driven/news_event_source.py` | 产出 `sector_targets`；`single` scope 不再直接丢弃 |
| `29/event_driven/event_gate_runner.py` | 合并类别/赛道 target，写 schema 1.2 |
| `29/event_driven/veto_reader.py` | 新增 `check_sector_veto`，`evaluate_symbol_veto` 合并三层判定 |
| `50/adapters/veto_constraint.py` | 透传 match 层级与 reason_code（接口不变） |
| `22/event_veto.py`、`x1_live_executor.py` | 透传 reason_code；`EVENT_VETO_ENFORCE=0` 仍可整体关闭 |
| `22/event_veto_close.py` | **不改**（赛道层不新增平仓） |
| `15` 监控 | VetoState 增加 `sector_targets` 计数与过期告警 |

### 6.10 噪声与失效治理

| 风险 | 治理 |
|---|---|
| 单源误报 | 四要素门槛：主体明确 + 极性明确 + ≥2 证据维度 + 重要度 ≥60 |
| 叙事误映射 | 产品词锚点 + credibility ≥0.5 + 单源 ≥3 维 + 主体信号优先 |
| 赛道过宽 | 只映射 core/secondary；`peer_evidence` 不可交易 |
| 重复新闻 | 同 `event_id` 单次计权；同赛道 2h 冷却 |
| 跨市场时差 | 韩股/台股收盘后新闻按"最近收盘"处理，禁止当作实时价格证据 |
| 新闻过期 | `expires_at` + 半衰期双重校验，过期即失效 |
| 映射漂移 | 映射表随 50 注册表变动需过 CI（覆盖率测试） |
| 误拦成本 | 审计记录 `would_block`，回放统计误拦率与机会成本 |

### 6.11 验收标准（RED 先行）

| # | 用例 | 期望 |
|---|---|---|
| 1 | 11-30 17:05 原文（含 MU） | MU 空单被拦，`EVENT_SYMBOL_VETO_29` |
| 2 | 仅提 SK 海力士、不提 MU | MU 空单被拦，`EVENT_SECTOR_VETO_29` |
| 3 | 只有 MU 多单 | 不拦（同向放行） |
| 4 | 无半导体新闻 | 不拦（无 target） |
| 5 | 新闻超 24h / 超半衰期 | 不拦（过期） |
| 6 | 来源为 23 或非 50-nn | 不拦（作用域外） |
| 7 | 平仓/减仓单 | 不拦（路径外） |
| 8 | 映射标的与 50 注册表覆盖率 | ≥95%，缺失即 CI 失败 |
| 9 | 阴影回放 30 天 | 误拦率、机会成本、拦截胜率有报表 |

---

## 7. M1 轻量模型（现状）

- **定位**：把"证据包 → 方向/强度"学成参数化模型，推理期不依赖 LLM；**当前只做影子审计，不改门禁方向**。
- **特征**：30 维 = 12 项基础（矩阵/统计/z/类别编码/vol20/mom20/ma_dist/dd60/xs_dispersion）+ 3 项事件强度（`event_importance`=归档 importance/100、`event_is_important`、`event_surprise`）+ 8 项 54 证据（`ev_zscore`/`ev_percentile`/`ev_drawdown`/`ev_cycle_power`/`ev_car`/`ev_cond_pct`/`ev_vol_scale`/`ev_usable_n`）+ 7 维跨资产证据（`ev_x_corr`/`ev_x_best_corr`/`ev_x_breadth`/`ev_x_ret60`/`ev_x_matrix_corr`/`ev_x_dir_score`/`ev_x_core_mom20`）。`surprise` 暂无 actual/expected 数据源，按中性 0 占位；旧模型按 manifest 声明列兼容。
- **训练**：purged walk-forward + embargo ≥5 交易日；事件级切分；等渗校准；`<500` 有标签事件拒绝训练。
- **变体与选择（预注册）**：baseline = 去掉微观特征（缺字段按中性值），micro = 全量特征；**按 valid Brier 选择**（达标者优先，并列 baseline），**test 只用于一次性门禁**，避免周度反复看 test 造成选择泄漏；`live_allowed` 永远 false。
- **固定挑战者（预注册）**：`logreg_l1`（StandardScaler + L1 LogisticRegression，C=0.2，class_weight=balanced，等渗校准）只与 LightGBM baseline 在 **valid Brier** 比较并写入重训报告；test 指标仅记录一次，不参与选型/晋升。模型族对照（`scripts/experiments/exp_29_model_zoo.py`，expanding walk-forward）显示 24h XGBoost 略优、4h ExtraTrees 略优，但所有模型（含 LightGBM）均未跑赢常数基准率 → 保留 LightGBM 作为预注册基线，不因单月波动换族。
- **准入（双门禁）**：Brier 门禁（相对 M0 改善 ≥5% **且**赢过常数基准率 **且**命中率 >55%）**与** veto 经济门禁同时通过才 `shadow_allowed=true`。veto 门禁（模型拦截档）：`n≥30`、命中率 ≥55% 且高于规则、误拦率 ≤45%、扣除成本后净收益 >0；**2026-12-23 增补分块稳定性**：把评估窗口按时间等分成 6 块，要求**尾部连续 2 块**各自满足 `n≥30`/`hit≥0.55`/`false≤0.45`（`model_block_consecutive_blocks_ge_2`，缺字段即不达标；初版 3 块，2026-12-23 下调为 2）；平仓档样本 `n≥10` 时才参与，同样要求命中率 ≥55%、误拦率 ≤45%、净收益 >0。shadow 30 天后人工审核才可 live。
- **当前指标（2026-12-02 本地非 dry-run 重训，365d 样本 1,263 事件）**：
  - 24h valid：baseline Brier 0.244605（命中 49.81%）、micro 0.240604（命中 52.40%）→ 按 valid 选 micro；
  - 24h test：baseline 0.252929、micro 0.253781；`brier_gate=false`；
  - 挑战者 `logreg_l1` valid 0.247703 vs LightGBM baseline 0.244605 → `valid_winner=lightgbm`；test 0.253426 仅记录一次；
  - 两周期均 `shadow_allowed=False`、`live_allowed=False`，保持训练态。
- **veto 级对照（重训报告内联 `veto` 字段，样本外 test）**：24h 模型拦截 `n=113` / 命中 53.10% / 误拦 46.90% / 净收益 0.1283；规则 `n=322` / 54.97% / 45.03% / 0.5944 → 未同时满足「命中 ≥55%、命中高于规则、误拦 ≤45%」；平仓档 `n=23` / 65.22% / 34.78% / 0.0888 三项通过。综合 `veto_gate.passed=false` → **模型 veto 仍未在足够覆盖下优于规则**，继续影子记录（`components.m1.shadow_veto`）不接管。
- **周度检查 + 增量触发**：`scripts/retrain_m1_monthly.py` + `deploy/systemd/dreambuddy-m1-retrain.{service,timer}` 每周一检查；仅当新增有标签事件 ≥100 或距上次训练 ≥35 天才增量拉快讯 → 重建 365d 样本 → 训练 baseline/micro；不满足则只做轻量快讯增量拉取后跳过。达标才 `shadow_allowed=true`；不达标仅刷新 manifest/权重，`live_allowed` 恒 false。
- **影子预警（飞书）**：`event_driven/gate_alert.py` 把 VetoState 渲染为飞书卡片；inactive→active 与 active 内首次升入平仓档各发一次。影子模式默认发送，标题含「影子预警·未执行」，详情含触发原因、阈值、类别/赛道目标、**关键新闻（真实标题/重要度/方向，最多 3 条）**、M1 概率与 `shadow_veto`、审计 ID；`EVENT_GATE_SHADOW_NOTIFY=0` 可关。真实新闻元数据由 `NewsTrack.event_meta` 携带，经 `VetoState.components.news.events` 增量落盘（`title/event_type/sub_type/importance/published_at/source_count`），旧字段 `event_id/signs` 不变。
- **与赛道层关系**：赛道特征（sector one-hot、赛道宽度、领涨幅度）作为**下一批候选特征**，须先过消融再入模。

### 7.1 数据接入规划（19-DAL 为主，2026-12-02 评估）

**边界**：18 采集 → 19 存储/查询 → 29 只读消费。29 的训练/回填特征统一走 `dreambuddy_dal`：宏观/仓位/跨市场用 `get_market_macro_repo()`，预测市场用 `get_prediction_market_repo()` / `get_prediction_market_query_service()`；禁止在 29 内新增直连生产库或直读 18 原始归档的特征路径。价格序列因 19 暂无 kline/price 协议，过渡期保留 `kline_data`/CSV 只读适配，列为技术债。

**复用**：9-基本面分析 `dal_snapshot_provider.py` 已验证同一路径可读 `mm_metrics`，其字段映射（etf_flow/stablecoins/positioning/macro/intermarket/onchain/sentiment）可直接复用，29 不重复造采集。

**盘点（2026-12-02，云端生产库实测）**：

| 数据域 | 19-DAL 载体 | 云端实测 | 29 现状 | 规划 |
|---|---|---|---|---|
| 加密 OHLCV | `mm_metrics` 的 `{SYM}/USDT` | BTC 24,797（2017-08 起）、ETH 16,885、15+ 币种 | 读本地 `kline_data`/CSV | P1 切 DAL |
| 持仓/杠杆 | `mm_metrics`：`funding_rate_pct` 4,284、`long_short_ratio` 7,558、`derivatives_spot` 15,707（OI/清算/量） | 可用 | 已接 `dal_features`（未入 M1，待云端全量消融） | P0 |
| ETF/稳定币 | `etf_flow` 14,643（`total_flow` 1,040）、`stablecoins_top_10` 9,438 | 可用 | 未接 | P1 |
| 跨市场 | `DGS10` 16,724、`NASDAQCOM` 14,583、`DCOILWTICO` 10,065、`VIXCLS` 9,838、`DTWEXBGS` 5,243 | 长历史 | `ev_x_*` 由本地价派生 | P1 |
| 宏观日历 | `mm_events` **4904**（nfp/cpi/fomc/ppi + **auction 4287 / gdp 24 / ecb 17 / boj 16 / retail 12**，2026-12-05 日历闭合批）；`fedwatch` cut/hold/hike 605（约 33 天）；**`us_macro_calendar` 80 次发布/399 行**（2025-12-16→2026-11-13，actual/forecast/surprise） | 预期差已回填 | `dal_cpi/nfp/ppi_surprise` 已接样本；fedwatch 已接；宏观链路五类日历已打通（§4.7） | P0 已完成数据侧 |
| 预测市场 | `pm_markets` 14 / `pm_outcomes` 2,962 / `pm_candles` 34,460 / `pm_market_links` 9 active | 可用但覆盖窄 | 未接 | P2 |
| 情绪/链上 | `crypto_fear_greed` 7,128、`btc_basics` 10,366 | 可用 | 未接 | P2 |

**数据缺口（不得用占位冒充）**：

- ~~`cpi/nfp/ppi` 的 `actual/forecast/surprise` 在 19 为 0 行~~ → **2026-12-02 已回填**：80 次发布 / 399 个 `mm_metrics` 行，指标 `us_{cpi_yy,nfp,ppi_mm,core_*}_{actual,forecast,surprise,surprise_pct,previous}`；来源 ForexFactory 周历（只保留 actual+forecast 同时存在，缺 forecast 不入库）；`available_at=发布日 15:00 UTC`（保守 PIT）。`event_surprise` 仍保持 0 占位，29 侧改用新列，不回填旧列。
- `mm_funding_rate/mm_open_interest/mm_long_short_ratio` 专用表为空，真实数据在 `mm_metrics` 通用表（18 走 `upsert_metric`）；29 读 `query_metric_by_time`，不读空专用表。
- 本次盘点未在 `mm_metrics` 发现 `SPY/TLT/JP225` 价格序列；`us_etf/rates_credit/apac_index` 缺失属采集缺口，不得用 0 冒充。
- 本地快照 `dreambuddy_core.db` 仅 3 表（含 `mm_metrics`），无 `kline_data`/`pm_*`；本地只作代码验证，覆盖率以云端为准。

**接入优先级（预注册门禁）**：

1. **P0 positioning**：接 `funding_rate_pct`/`long_short_ratio`/`derivatives_spot` OI+清算，as_of ≤ 事件时点。**覆盖率口径（2026-12-02 用户确认修订）**：positioning 只对 `crypto_l1l2` 生效，分母取该桶行；适用桶内覆盖率 ≥30% 且 4 窗 ≥3 窗 Brier 改善才进 M1 候选。全样本口径会因加密桶仅约 15% 而结构性不可达，故不再作为 positioning 门禁。
2. **P0 议息预期差**：`fedwatch.cut/hold/hike` 作为 `monetary_policy`（63% 样本）的市场预期差代理；市场级特征，覆盖率仍按全样本 ≥30%，且 4 窗 ≥3 窗改善。当前历史仅约 33 天，需 18 回填 365d 后再消融。
3. **P0 宏观 surprise（数据已回填，门禁未过）**：`us_macro_calendar` 覆盖 96.42%（cpi 95.5%/nfp 96.4%/ppi 86.4%）；4 窗改善仅 **2/4**、均值 +0.0029 → 不进 M1；4H veto 模型 block+close 净收益约 0.34，仍低于规则 0.74（详见 §7.6）。
4. **P1 跨资产/价格**：把 `ev_x_*` 与桶收益取数从本地 CSV/DB 切到 DAL `mm_metrics`；缺序列的桶只做降级，不造数。
5. **P2 PM/预期差**：用云端 PM 拼当前 365d 样本，匹配事件 ≥300 或覆盖率 ≥20% 且 4 窗 ≥3 窗改善才进候选；N2 跨场继续关闭。
6. **P2 情绪/链上**：作为辅助特征单列消融，不与方向特征混批入模。

**纪律**：特征名 append-only；缺失写中性值并计 `available_n`；所有查询带 as_of/PIT 截断；先消融后入模；不因单月结果换模型族；positioning 与 fedwatch **分变体独立消融**，不合并判定；**校准/目标改造不作为独立改进项**（见 §7.2 成果 C-29-01/02），只接受能带来新分辨率的特征。

**落地状态（2026-12-02，P0-1/P0-2 代码完成，仍未入 M1）**：

- 新增 `event_driven/dal_features.py`：11 列（`dal_funding_z` / `dal_long_short_pct` / `dal_oi_change_7d` / `dal_liq_imbalance` / `dal_fed_cut|hold|hike` / `dal_cpi|nfp|ppi_surprise` / `dal_available_n`）；统一走 `get_market_macro_repo(backend="sqlite_unified").query_metric_by_time()`，按 `ts<=t0` 严格截断；DAL 不可用/序列缺失一律中性值且不计入 `available_n`（FAIL-OPEN，不造数）。
- 仓位特征只对 `crypto_l1l2`（BTC 聚合代理）生效，`crypto_l3l4` 不套用；fedwatch 为市场级，全桶可用但超过 7 天视为过期。
- `abc_sample_builder.build_samples(..., dal_provider=...)` 在样本行写入 `dal_features`；`scripts/build_event_samples.py --with-dal` 开启，coverage 记录 `dal_rows_ok/failed`。
- 新增 `scripts/experiments/exp_29_dal_feature_gain.py`：4 扩张窗 + embargo 5d；`positioning` / `fedwatch` / `all` 三个变体独立训练；`positioning` 覆盖率分母为 `crypto_l1l2` 行，`fedwatch` 为全样本。
- **云端旧口径实测（2026-12-02，全 DAL 合并变体）**：7,270 行 / `crypto_l1l2` 1,065 行（14.65%）；有 DAL 特征 1,353 行（全样本 18.61%）→ 旧门禁 FAIL；4 窗改善仅 1/4（W2 +0.0528，其余为负）。funding 在加密桶内 100% 覆盖，证明“全样本 30%”对只在加密桶生效的特征结构性不可达，故触发本次口径修订。
- **本地快照（修订口径）**：5,011 行 / 加密 1,262 行；positioning 适用桶内覆盖率 4.04%，fedwatch 全样本 0.20% → 均 FAIL，符合本地仅有近 24 天数据的预期。
- **P0-3 宏观 surprise（2026-12-02）**：18 新增 `backfill_macro_surprise.py`，已回填 80 次发布/399 行到 `mm_metrics`，写前自动备份；29 新增 3 列并接入样本。云端实测覆盖 **96.42%**，但 4 窗改善 **2/4**（均值 +0.0029）→ 未进 M1；veto 经济验收也未超规则。详见 §7.6。

### 7.2 1H / 基准率漂移 / 相对标签实验（2026-12-02）

**1H 两次复测（均未过门禁）**：
- 旧口径（t0 之前最后一根 bar 入场）：3,357 行 / 1,263 事件；test 校准 Brier **0.3046**、常数基准 0.2276、edge **−33.9%**、命中 37.7%、平衡准确率 47.6%。
- 新口径（事件后首根 bar 入场，持有 1 根 bar，仅接受间隔 ≤90min）：3,316 行 / 1,263 事件；test Brier **0.3154**、基准 0.2233、edge **−41.2%**、命中 62.5%，但平衡准确率仅 **52.3%**——高命中率是测试集 35.8% 上涨率下的类别偏置假象。
- 同一子集 4H 仍最优：Brier 0.2770、edge −20.5%、平衡准确率 61.9%。**结论：不采用 1H；4H 是当前数据条件下的上限，且仍未过基准率门禁。**

**A. 漂移跟踪（4H，4 个扩张窗）**：

| 变体 | edge>0 窗 | 平均 edge |
|---|---|---|
| base | 0/4 | −7.4% |
| + 最近 25% 重校准 | 0/4 | −14.6% |
| + 滚动基准率特征（20/50 事件） | 0/4 | −10.4% |
| + 基准率 + 最近 25% 重校准 | 0/4 | −18.4% |
| + 基准率 + BTC regime | 0/4 | −10.4%（与纯基准率逐窗相同） |

测试期上涨率 48.1%/47.9%/54.1%/36.0%，漂移真实存在；但重校准与基准率特征均未转正，BTC regime 特征无增量。**漂移不是主因。**

**B. 稳健目标（事件内横截面相对标签，4H）**：标签 = 该桶收益是否跑赢同事件其他桶均值；基准率稳定在 48.5%–56.5%。四窗 edge：−0.17% / −1.09% / −1.86% / −9.48%，均值 **−3.15%**，0/4 为正。相对标签基本消除漂移，但模型只到“零 skill”附近，**缺分辨率**。

**总判断**：校准/目标改造最多把模型拉回基准线，不能创造信息；瓶颈是特征分辨率。两条路线均不进 M1，29 保持 shadow。

**成果（2026-12-02 固化，后续路线须引用）**

- **C-29-01｜基准率漂移真实存在，但不是主瓶颈**：4H 测试期上涨率 36.0%–54.1%，漂移明确；但滚动重校准、滚动基准率特征、BTC regime 特征全部 0/4 窗转正（base −7.4%，最近 25% 重校准 −14.6%，基准率特征 −10.4%，基准率+重校准 −18.4%）。→ **禁止**再把“校准/重校准”当作独立改进项；只改校准的实验不再单独立项。
- **C-29-02｜4H 缺的是分辨率，不是校准技巧**：事件内横截面相对标签把基准率稳定在 48.5%–56.5%，edge 从绝对标签的 −7.4% 拉回 **−3.15%**（0/4 为正，前三窗接近 0），只能达到“零 skill”。→ 4H 下一阶段**只接受能带来新分辨率的特征**（P1 跨资产/价格、P2 PM/情绪），不再用目标改造冲门禁。
- **影响**：29 保持 shadow；1H 不采用；模型线继续以 veto 级经济验收为最终准入，消融门禁通过不等于可上线。

**P0-1 positioning 4H 复核（2026-12-02）**：覆盖率 100%（1,065/1,065 crypto）、4 窗改善 **3/4**（mean Δimprovement +0.0094）→ 过预注册门禁。但 veto 级经济对照（4H test）显示：positioning 变体 model block 净收益 **0.354**、命中 58.9%（n=90）；规则 net **0.741**、命中 49.6%（n=411）；当前模型 block net **−0.539**。positioning 把模型自身 veto 从负转正，但仍显著输给规则，**不进入 M1**。拦截样本骤降至 90，说明模型过于保守，需另行验证 margin 调整，不能直接放宽。

### 7.3 技术确认过滤器（预注册 2026-12-02，研究）

**目的**：用事件后的量价确认减少错误拦截，而不是继续改校准或目标。

**固定口径（不调参）**
- 事件方向 = `sign(matrix_score)`；
- 入场 = 事件后**首根** 1H bar 收盘（PIT，不吃事件前漂移）；
- 确认 = 做多时 `close > MA20` 且 `volume ≥ 1.5 × 前20根均量`；做空镜像；
- 出场 = `t0+4h` 及之前最后一根 bar；收益 = 出场/入场 − 1；
- 仅在确认成立时执行 veto（拦反向仓），未确认不拦；无小时线 FAIL-OPEN。

**门禁（全部满足才通过）**
- G1 命中率：确认组 > 全部事件组，且 ≥3/4 窗（每窗确认样本 ≥30）；
- G2 经济：确认组总净收益 ≥ 规则（全部事件都拦）；
- G3 覆盖：确认组行数 / 可用行数 ≥ 20%。

**状态**：`event_driven/technical_confirm.py` + `scripts/experiments/exp_29_technical_confirm.py` + 9 条单测已落地；当前仅覆盖 XAU/BTC/NVDA（小时线限制）。

**云端结果（2026-12-02，3,104 行 / 1,263 事件）**

| 组 | n | 命中率 | 总净收益 | avg_saved | avg_missed |
|---|---|---|---|---|---|
| 全部事件（规则） | 3,104 | 50.68% | **0.3669** | 0.00599 | 0.005915 |
| 确认组 | 701（22.58%） | **53.35%** | 0.2520 | 0.007159 | 0.007417 |

- 4 窗命中率提升 **4/4**；净收益优于规则 **3/4**（W4 因覆盖收缩而低于规则）；
- 但确认组 **avg_saved < avg_missed**，单次期望为负，总收益为正仅来自 53.35% 的微弱命中优势；
- 门禁：G1 PASS、G3 PASS、**G2 FAIL** → **总体不通过**。

**结论**：作为“只拦确认事件”的过滤器不成立，不进入 M1，29 保持 shadow。若继续，只能把它作为低置信度场景的辅助条件**重新预注册**，不得在看到结果后放宽 G2 或改用单次收益口径。

### 7.4 突破确认指标网格寻优（2026-12-02，探索）

**传统指标网格（1H）**：Donchian 突破（10/20/55）、Bollinger 突破（MA20±1.5/2/2.5σ）、Keltner 突破（EMA20±1.5/2/2.5 ATR）、EMA9/21 与 EMA12/26 趋势、Range Expansion（1.2/1.5/2.0 ATR）、量能 RVOL（1.0/1.2/1.5/2.0）；持有 1H/2H/4H，共 102 个配置。

**纪律**：按事件时间 70/30 切分，只在 train 排序（确认样本 ≥100、覆盖 ≥15%），test 一次性评估；要求 test 命中率高于规则、test 总净收益不低于规则、test 覆盖 ≥20%。

**结果（3,101 行 / XAU+BTC+NVDA）**：
- 34/102 配置满足 train 样本与覆盖门槛；**0 个配置通过 test**；
- train 排名靠前的均为 **EMA9/21 或 EMA12/26 + 量能**、4H 持有；test 命中率提升 +5.0~7.6 个百分点（最高 57.8% vs 规则 50.2%），但总净收益 0.21~0.38，低于规则 0.638；
- test 总净收益最高的配置是 **vol_only（RVOL≥1.0, 4H）**：命中 52.88%、净收益 0.604、覆盖 60.3%，仍低于规则 0.638。

**结论**：参数寻优能稳定提升命中率，但无法让“确认后只拦一部分”在总净收益上超过“全部拦”；瓶颈仍是确认组的单次期望与覆盖率，而不是参数。15 分钟数据在 11 域 klines 中不存在（0 个文件），本轮无法验证 15m，只能先做 1H。

### 7.5 低置信度场景的技术确认辅助（2026-12-02，探索）

**假设**：模型概率靠近 0.5 时方向信息弱，此时用事件后 MA20 + 量能 1.5× 确认作为辅助条件。

**口径**：test 集（872 行 / 564 条记录），低置信度 = `|p_up-0.5| ≤ 0.05`；对照为“低置信度全部拦”（规则代理）。

| 组 | n | 命中率 | 净收益 |
|---|---|---|---|
| 低置信度全部拦 | 126 | 60.32% | **0.3231** |
| 低置信度 + 技术确认 | 36 | **80.56%** | 0.1911 |
| 低置信度未确认 | 90 | — | 0.1320 |

- 确认组命中率 **80.56%**，是当前所有实验中最高的精度提升；
- 但确认组只覆盖 36/126，总净收益低于“全部拦”，门禁 `net_ge_low` **FAIL**；
- 未确认的 90 条仍贡献 0.132 正收益，说明“确认才拦、未确认不拦”会丢掉有效拦截；
- margin 0.08–0.15 时低置信度扩到 491 条，确认组 117 条、命中 65.81%、净 0.6338，仍低于全部拦 0.8778。

**结论**：技术确认在低置信度场景有**强精度价值**（80.6%），但**不能用作“跳过未确认拦截”的过滤器**。可行的辅助角色是：保留全部低置信度拦截，把确认结果作为**置信度标签/平仓优先级/人工复核**的输入；若要进入执行层，必须重新预注册平仓经济口径，不能复用本轮 net 门禁。

**落地（shadow 审计字段）**：VetoState 的每个 target 新增 `tech_confirm`：
`{available, confirmed, reason, vol_ratio, above_ma, entry_ts}`。
- 仅写状态与审计，**不参与方向、强度、门槛、拦截或平仓**；
- 无事件时间/无小时线/无映射桶 → `available=false`、`confirmed=null`（FAIL-OPEN）；
- 事件时间取该 target 关联事件 `published_at` 的最新值，方向取 target 方向；
- 测试见 `tests/test_tech_confirm_tag.py`。

### 7.6 宏观预期差回填与 4H 验收（2026-12-02）

**回填（18 → 19）**
- 新增 `18-数据获取中心/backfill/backfill_macro_surprise.py`：ForexFactory 周历（经只读代理）→ 美国 CPI/NFP/PPI；
- 只保留 `actual` 与 `forecast` **同时存在**的记录，缺 forecast 不入库，不用 previous 冒充；
- 80 次发布 / 399 个 `mm_metrics` 行，2025-12-16→2026-11-13；`available_at=发布日 15:00 UTC`（保守 PIT）；
- 写前自动备份（`19-数据访问层/data/backups/`），`INSERT OR REPLACE` 幂等。

**特征覆盖（云端 7,270 行）**
- `macro` 变体全样本覆盖 **96.42%**：CPI 95.5%、NFP 96.4%、PPI 86.4%。

**4H 消融（4 扩张窗）**
- `macro` 改善 **2/4** 窗、均值 **+0.0029** → 未过“≥3/4 窗”门禁，**不进 M1**；
- 校准 Brier 略好（0.2504 vs baseline 0.2547），但 test 命中率降到 **45.7%**（baseline 54.6%）。

**4H veto 经济验收（test 564 行）**

| 策略 | block n / 命中 / 净 | close n / 命中 / 净 |
|---|---|---|
| 规则 | 411 / 49.6% / **0.7407** | 0 |
| baseline M1 | 438 / 43.2% / −0.5393 | 73 / 45.2% / 0.2221 |
| M1+macro | 377 / 48.8% / **0.0486** | 75 / 62.7% / **0.2928** |

macro 把模型 block 从负转正、close 提升，但 block+close 合计约 0.34，仍远低于规则 0.74 → **不进入 M1**。

**新闻入库时延（18 `bodies.jsonl`，n=11,735）**
- 全体：中位 **698.5s（11.6min）**、p90 **1,624.8s（27.1min）**、p99 **5,689s（95min）**；≤60s 仅 5.2%，≤300s 25.3%；
- 分源中位：jin10 484s、sina 637s、odaily 966s、wallstreetcn 678s、cls 607s；
- **含义**：1H 入场天然滞后 5–27 分钟；15m 在当前时延下不可行。后续若做短周期，必须把时延作为成本/特征，而不是假设“新闻即时可见”。

**结论**：数据侧缺口已补齐（actual/forecast/surprise 可查），但宏观预期差在 4H 上没有带来可交易增益；29 继续保持 shadow，不把 macro 特征并入 `FEATURE_NAMES`。

### 7.7 事件作用域分层与预处理（2026-12-02，口径修订：预处理而非特征）

> **正式契约**：[SPEC-29事件预处理与验证分层-v0.4.md](./SPEC-29事件预处理与验证分层-v0.4.md)。训练与线上共用同一 `event_prefilter` 与 `policy_version`；线上同样过滤无价值/低置信事件，以保持训练-线上条件分布一致（SPEC §4.4）。

**定位修正（用户 2026-12-02 确认）**：事件分类与强度划分的目的是**过滤无用信息**，作为数据预处理筛选有价值事件入训；**不作为 M1 特征**。影响范围/权重越大 → 所需技术验证越少、验证越敏感；权重越低 → 验证越多、阈值越严。

**门禁语义（2026-12-02 调研确认，重要）**：本系统的“过滤”不是一件事，必须拆成四层，否则会把“没影响”“方向错”“来不及”混为一个 `rejected`。

| 层 | 回答的问题 | 主要输入 | 时点 | 代码位置 |
|---|---|---|---|---|
| **事件价值过滤** | 这个事件值不值得处理？ | 类型、影响范围、权重、来源可信度、情绪档 | 事前 `t0` 前 | `event_prefilter` |
| **影响确认** | 市场是否真的被这个事件影响了？ | 量能、波动、参与度、跨资产联动 | 事件后确认窗 | `technical_confirm.impact_confirmed` |
| **方向确认** | 影响往哪个方向？ | MA、收益符号、趋势一致性 | 事件后确认窗 | `technical_confirm.direction_confirmed` |
| **时效确认** | 这个反应还值不值得跟？ | 入场滞后、事件前 3h 是否已衰竭 | 事件后 | `technical_confirm.timing_ok`（滞后 ≤2h 且前 3h 未走 ≥3%） |

**关键修正**：

1. **技术确认 ≠ 方向确认**：量能是“影响/参与度”，不是方向；MA 是“方向验证”，不是“方向发现”；时间是“时效/衰竭”，不是方向。
2. **方向来自事件矩阵，不由技术确认发现**：`confirm_event` 的 `direction` 是输入；若事件方向为 0/歧义，技术确认无法替你产生方向。
3. **“时间”有三种含义**：确认窗长度、信息时效、反应衰竭；应分别记录，不能只写一个“时间”。
4. **“价值影响过滤”有歧义**：固定术语为“事件价值过滤”（事前筛选）与“影响确认”（事后确认市场反应）。

**门禁真值表**：

| 事件价值 | 市场影响 | 方向 | 动作 |
|---|---|---|---|
| 拒绝 | — | — | 不新增 veto，保留已有 veto |
| 入选 | 未确认 | — | 不新增 veto，记 `impact_not_confirmed` |
| 入选 | 确认 | 未确认/歧义 | 不新增 veto，记 `direction_ambiguous` |
| 入选 | 确认 | 确认 | 允许新增 veto / 进入方向决策 |
| 入选 | 确认 | 确认但时效过期 | 不新增 veto，记 `timing_expired` |

**为什么合理**：

- 职责分离：事件价值是事前、低成本、可批量；技术确认是事后、依赖行情、成本高；
- 避免循环论证：事件方向来自矩阵，技术确认只验证“市场是否顺着这个方向走”；
- 审计清晰：拒绝原因可区分 `event_value_reject` / `impact_not_confirmed` / `direction_not_confirmed` / `timing_expired`；
- 与 veto 语义一致：事件无价值 → 不新增 veto；有价值但市场没反应 → 也不贸然新增 veto。

**技术确认软权重（2026-12-02 落地）**：

`confirm_event` 除二值字段外，输出 `quality_weight ∈ [0,1]`：

```text
impact_score    = clamp((vol_ratio - 1.0) / 1.0, 0, 1)
direction_score = clamp(|entry_return| / 0.01, 0, 1)
timing_score    = 1.0 if timing_ok else 0.25
quality_weight  = 0.45*impact + 0.45*direction + 0.10*timing
                  ×0.3 (方向未确认) ×0.5 (4h 反向) ×0.7 (影响未确认)
```

- **不再用 `confirmed` 做二值硬拦截**；29 侧据此生成 `suggested_position_multiplier`（≥0.6→1.0、0.4-0.6→0.25、<0.4→0）并随 `event_signal.payload.technical_weight` 一起发布；42/50 决定是否采纳，不是 50 定义规则。
- 2026-12-02 双窗口分桶回测：`weight≥0.6` 组旧窗口命中 66.1%/均值 +0.578%，2026 窗口 58.8%/+0.367%；`0.2-0.6` 组两窗口均为负。建议 `weight<0.6` 不参与或大幅降权，`≥0.6` 才正常仓位。
- 二值 `confirmed` 仍保留供审计，但不再作为 live veto 条件。

**主要风险**：

- **重复计权**：事件权重与量能都在代理“影响”，需在消融中区分，避免双重过滤；
- **循环性**：方向来自矩阵、确认来自价格，必须保证确认只用 `t0` 后数据，且标签从 `entry_ts` 起算；
- **影响/方向混淆**：高量横盘会被误判为方向确认，必须分项输出；
- **时效口径**：确认窗越长 alpha 越少，需同时报告“确认后剩余收益”；
- **veto 语义**：方向未确认时不能简单“放行”，应按真值表保守处理。

**验证方案（2×2 消融，不能只看组合门禁）**：

| 组 | 事件价值过滤 | 影响/方向确认 |
|---|---|---|
| A | 关 | 关 |
| B | 开 | 关 |
| C | 关 | 开 |
| D | 开 | 开 |

在同一 unfiltered test 上比较 Brier、命中率、覆盖率、veto 净收益，并按 tier 分层；重点检查：价值过滤是否误杀“低权重但高影响”事件、影响确认是否只是过滤低波动样本、方向确认在“影响确认通过”子样本上是否仍有增量、时效确认是否把 alpha 等没。

**与现有代码的映射**：`event_prefilter` 当前承担“事件价值过滤”，定位正确；`technical_confirm.confirm_event` 当前把 MA、量能、时间合成一个 `confirmed`，方向是输入。后续应拆成 `impact_confirmed` / `direction_confirmed` / `timing_ok`，并保留 `confirmed = impact && direction && timing` 作为兼容汇总；这是 G2 前应完成的接口改动。

#### 7.7.1 传统金融校验：事件类型、影响范围与影响权重（2026-12-02）

**分类完整性**（传统金融事件研究口径：公司级约 78%、国家/政策级约 17%、宏观公告级为主）：

| 传统大类 | 典型事件 | 29 现有覆盖 | 结论 |
|---|---|---|---|
| 宏观公告 | CPI/PPI、就业、GDP/PMI、政策利率 | `macro_data`、`monetary_policy` | 覆盖，但 `macro_data` 需拆 `inflation/labor/growth/activity` |
| 货币沟通 | 决议、纪要、点阵图、新闻发布会、官员讲话 | `monetary_policy` | 补 `communication` 子类；发布会影响常大于声明 |
| 财政/主权 | 预算、债务上限、评级、违约、选举 | `fiscal_policy`、`financial_stability` | 缺 `sovereign_credit`、`election_politics` |
| 地缘/贸易 | 冲突、制裁、关税、出口管制 | `geopolitical_conflict`、`trade_policy`、`sanctions` | 覆盖较好 |
| 行业监管 | 监管收紧/支持、反垄断、牌照、判决 | `regulation_enforcement`、`policy_*` | 反垄断补 `sub_type` |
| 公司事件 | 财报、指引、并购、回购、分红、增发、破产 | `earnings`、`capital_action`、`product_tech` | 补 `distress_bankruptcy`、`management_change`、`equity_offering` 子类 |
| 商品供给 | OPEC、EIA 库存、供应中断 | 无独立类型 | **新增 `commodity_supply`** |
| 资金流/市场结构 | ETF 申赎、指数再平衡、期权到期、逼空、停牌 | 仅 tier2「微观资金流」 | **新增 `market_structure`、`fund_flow`** |
| 尾部/灾害 | 网络攻击、疫情、自然灾害 | `unclassified`/地缘 | 补 `disaster` 子类 |

**定稿口径**：

> **实现状态**：20 类（旧 15 + 新 5）、6 tier、12 桶、`event_prefilter`、`event_consistency`、`technical_confirm` 三层字段（含 `timing_ok`）、`macro_data` 拆分、`event_polarity` 接入 prefilter/样本与 `polarity_by_bucket` 汇总、29 `event_signal.v1`、42 适配器、50 `gate_event_signal` 审计门禁均已落地（P0-P3 + 三缺口补齐）；离线增强评估脚本已产出。**数据侧**：现有 365d 样本 `event_polarity` 仍为 0%，情绪回填/样本重建进行中。50 线上接线按“审计轨、不反向、`affects_decision=False`”执行；正式投票/门禁权重仍待评审。

- 保留原 15 个 canonical 类型，新增 5 个：`commodity_supply`、`sovereign_credit`、`election_politics`、`market_structure`、`fund_flow`；
- 其余用 `event_family` + `event_subtype` 表达，避免类型碎片化；
- `macro_data` 必须拆 `inflation/labor/growth/activity`，否则 CPI 与非农的方向和资产映射会混在一起；
- `antitrust`、`communication`、`distress_bankruptcy`、`management_change`、`equity_offering`、`supply_chain` 作为子类，不新增 canonical。

**新类型消歧（避免与现有类型重复计权）**：

| 新类型 | 作为主类型 | 降为 channel/子类 |
|---|---|---|
| `commodity_supply` | OPEC/EIA/库存/物理供应中断，且非战争/制裁直接导致 | 战争/制裁导致的供应中断：主类型仍为 `geopolitical_conflict`/`sanctions`，加 `channel=commodity_supply` |
| `sovereign_credit` | 评级、违约、主权利差跳升 | 财政预算/债务上限公告：主类型 `fiscal_policy`，加 `channel=sovereign_credit` |
| `election_politics` | 选举、政府组阁、领导人更替 | 军事冲突：`geopolitical_conflict`；政策结果：`policy_support`/`policy_tightening` |
| `market_structure` | 指数再平衡、期权到期、停牌/熔断、交易规则变更 | 监管处罚/调查：`regulation_enforcement`；ETF 资金流：`fund_flow` 子类 |
| `fund_flow` | ETF/基金申赎、巨鲸/持仓变化（tier2） | 公司回购/增发：`capital_action`；仅价格波动：不构成事件 |

**影响范围（29 的 12 个敞口桶）**：

- 29 的分析单位是 `EXPOSURE_BUCKETS` 的 12 个桶；40 仅是 `bucket_of` 的上游标的分类来源，不作为覆盖评价对象；
- 当前样本覆盖 **8/12 桶**：`crypto_l1l2`、`crypto_l3l4`、`fx`、`us_index`、`us_stock`、`energy`、`industrial_metal`、`precious_metal`；
- 未覆盖：`apac_index`、`cn_equity`、`rates_credit`、`us_etf`，不能宣称“对全资产够用”；
- 暂不拆桶，先加 `channel` 标签：`credit`（主权/信用利差）、`stablecoin_supply`（USDT 供应）、`em_equity`、`agri`；
- 只有上游确实有信用/农产品标的时，再评估拆 `rates_credit` / 新增 `agriculture`。

**影响权重**：

- 当前 tier 权重 `{0:0.00, 1:0.25, 2:0.45, 3:0.65, 4:0.85, 5:1.00}` 是**序数先验**，不是校准后的影响概率；tier=4 已按 canonical 细分（见 §7.7.1）：央行 0.95、CPI/NFP 0.93、一般宏观 0.88、财政/大宗/主权 0.85、市场结构 0.80、选举 0.75；
- 影响应按 `impact ≈ scope_prior × surprise × credibility × persistence` 估计；
- `persistence` 用事件族半衰期：地缘/贸易 72h、宏观 24h、财报 5d、监管 2w，默认 24h；缺失写默认值并标 `persistence_default`；
- `impact_beta` 用“类型 × 桶”的异常收益/成交量回归系数，365d 滚动校准；未校准时只作先验，不宣称概率；
- 权重只用于确认阈值和样本权重，不直接当概率，也不作为唯一步进表。
- **tier4 单独校准（2026-12-02）**：阈值收紧为 `vol_ratio_min=1.10`、`momentum_min=0.002`、`dispersion_min=0.006`，并新增 `required_indicators=("rate_sensitive_move","volume_spike")`——必须同时看到利率敏感资产移动与成交量放大，避免任一通用指标放行；同时修复 `vol_expansion` 把默认 `vol_regime=0.5` 当确认的问题。
  - 2026 窗口：tier4 入选 798/3,543（22.5%），入选命中 50.75%/均值 +0.129%，被拒 49.18%/-0.015%；
  - 旧窗口：入选 1,606/6,636（24.2%），命中 55.11%/+0.066%，被拒 54.31%/+0.077%；
  - 2026 四个季度中 3 个季度入选组命中不低于被拒组；2025Q4 样本仅 29 条，反向。
- **来源字段补齐（2026-12-02）**：归档原始行无 `actor/credibility/source_count`，`dedup_events` 从标题派生 actor（白宫/美联储/证监会/财政部/央行/OPEC 等），默认 `source_count=1`，仅在“多家媒体/综合报道/联合声明”等显式多源短语时置 2；`credibility` 仅由 actor 计算，不臆造。2026 窗口 actor 覆盖 0%→61.9%，tier5 入选 27→386（1.95%→27.8%），tier5 入选组均值 +0.129% vs 被拒 +0.039%。

**事件内在极性 + 一致性校验**：

三层必须分开，不能压成一个标签：

| 层 | 含义 | 来源 | 用途 |
|---|---|---|---|
| `event_type_direction` | 事件类型的结构性方向 | `event_asset_matrix` | 方向提案 |
| `event_polarity` | 新闻文本的利好/利空 | `sentiment.score/label`、`od_policy_sentiment_0_1` | 方向先验、样本权重 |
| `market_direction` | 市场实际确认的方向 | `technical_confirm` | 一致性校验 |

`event_polarity` 建议块：

```text
event_polarity: {
  score: 0..1,                 # canonical：0.5 中性；target.score(-1..1) 先转 (s+1)/2
  label: bullish|bearish|neutral,
  confidence: 0..1,
  by_bucket: {crypto_l1l2: {score,label,confidence}, us_index: {...}},  # 由 aggregate_polarity_by_bucket 汇总到 coverage.polarity_by_bucket
  source: model|rule|human|mixed,
  as_of: ts
}
```

- `news_event_source.target.score` 是 -1..1，进 `event_polarity` 前统一转 0..1；
- 中文标签映射：`利好/利多 → bullish`，`利空 → bearish`，其余 `neutral`；
- 缺失桶写 `unknown`，**不回退全局情绪**，避免把美元利好误用到黄金/加密。

一致性拆两个字段，不要用一个 `conflict` 混指：

- `type_polarity_consistency`：`event_type_direction` vs `event_polarity`，取值 `aligned/opposed/type_neutral/polarity_neutral/unknown`；
- `polarity_market_consistency`：`event_polarity` vs `market_direction`，取值同上。

`market_direction` 需由 `confirm_event` 显式输出（当前只有输入 `direction` 和 `confirmed`，没有独立方向）；建议同时输出 `impact_confirmed` / `direction_confirmed` / `timing_ok` / `market_direction`。

**动作语义（按消费方分开，禁止复用 `veto_action`）**：

| 状态 | 29 执行（持仓保护） | 42/50 增强（方向信号） | 训练 |
|---|---|---|---|
| `consistent` | `allow_new_veto` | `direction_bias` 取全量，confidence 上调 | 升权（×1.2） |
| `conflict` | tier4/5：`allow_new_veto` 或 `no_new_position`；tier1-3：`skip_new_veto` + 降权 | `direction_bias` 向 0 收缩，**不自动反向**，交 50 矛盾评估 | 降权（×0.5），保留样本 |
| `event_neutral` | `skip_new_veto` | 仅 `type_direction` 的弱 bias，低 confidence | 中性 |
| `market_unconfirmed` | `skip_new_veto` / `no_new_position` | 无 bias | 降权 |
| `ambiguous` | `skip_new_veto` | 无 bias，只传 provenance | 降权 |

动作词表：`allow_new_veto` = 允许新增保护（拦截）；`skip_new_veto` = 不新增保护（放行）；`no_new_position` = 不开新仓但保留已有风控。

**42/50 下游契约（29 不直接 import 42/50）**：

- 29 通过 42 现有信号总线/契约输出标准化 `event_signal`，42 再交给 50 矛盾评估；
- 建议字段：`signal_id`、`event_ids`、`bucket`、`event_type`、`event_family`、`tier`、`type_direction`、`polarity_direction`、`market_direction`、`direction_bias`、`confidence`、`type_polarity_consistency`、`polarity_market_consistency`、`as_of`、`valid_until`、`half_life_h`、`policy_version`、`source`；
- `direction_bias` 由 `type_direction × scope_weight × polarity_confidence × consistency_multiplier × decay` 组成，但必须同时暴露各分量，供 50 复核；
- 50 只把 29 信号当**外部证据/审计轨**，不是硬门禁、不作独立票：`50/adapters/bus_reader.gate_event_signal` 校验 schema/过期/bias 范围/tier/consistency/不反向，输出 `decision_role="audit"`、`affects_decision=False`；冲突时 50 可降低权重、等待确认或反向，但 29 不自动反向；
- 事件信号必须带 `valid_until`/`half_life_h`，过期即失效，避免旧事件长期污染方向；
- 评估在 42/50 的回测里做：方向调整命中率、增量收益、矛盾解决率、误翻转率；不要用 29 的 veto 指标代替。

**39 → 29 接口（避免直接 import 脚本）**：

- 29 读取 39 产出的 `newsflash_weights.jsonl` 或等价 DB 表，不 import `gen_newsflash_weights.py`；
- 契约字段（按 39 实际产物）：`record_id`、`timestamp`、`event_type`、`tickers_hit`、`policy_sentiment`、`verify_status`、`price_move_4h`、`weight`；29 适配器按 `record_id` 关联并附加 `newsflash_weight` / `newsflash_policy_sentiment`；
- 39 当前 `price_after` 的 `p0` 取发布时刻及之前最后一根 bar，存在前视；29 必须用 `entry_ts`（发布后第一根 bar）重算一致性，或先修 39 的 `price_after`；
- 时区统一 UTC；39 的 `datetime.fromtimestamp` 本地时区需改为 UTC。

纪律：

- 一致性是 **moderator，不是 hard filter**；不能删掉 “sell the news” 反向样本；
- 不能用一致性作为预测特征（它使用 `entry_ts` 之后的数据），只能做门禁/样本权重；
- 必须按桶计算，不能用一个全局“利好”覆盖所有资产；
- 低置信度/多源分歧 → `ambiguous`，不强行给方向。

**已有能力与复用边界**：

- 39 [`gen_newsflash_weights.py`](../39-金融语义蒸馏系统/scripts/gen_newsflash_weights.py)：`od_policy_sentiment_0_1` vs 4h 价格 → `verified/falsified/neutral/unverified`，可参考其状态机；但其 `p0` 取发布前最后一根 bar、时区为本地、情绪为全局，**不得直接复用**，按上面的 39→29 契约重算；
- 29 [`sector_map.py`](./../event_driven/sector_map.py)：`sentiment.score/label` 与标题领涨/领跌矛盾 → mixed 不生成；这是**标题内一致性**，不是市场确认；
- 29 [`news_event_source.py`](./../event_driven/news_event_source.py)：按桶输出 `score` 与 `news_sentiment_score`，是 `event_polarity.by_bucket` 的主要来源。

**验证**：在 G2 的 2×2 消融（事件价值过滤 × 影响/方向确认）上再加 `consistency` 维度（一致/冲突），比较 Brier、命中率、覆盖率、veto 净收益；重点检查冲突样本是否被误杀、一致样本是否真有增量、`event_polarity` 是否只是重复 `event_type_direction`。42/50 增强另开评估：方向调整命中率、增量收益、矛盾解决率、误翻转率，不用 29 的 veto 指标代替。



**分层与权重**：`event_driven/event_scope_tier.py` 六层（0 情绪 / 1 个股 / 2 资金流 / 3 赛道 / 4 宏观全局 / 5 地缘系统性），权重 `{0:0.00, 1:0.25, 2:0.45, 3:0.65, 4:0.85, 5:1.00}`；tier=4 内部再按 canonical 细分 `{monetary_policy:0.95, macro_data:0.88(+0.05 CPI/NFP), financial_stability:0.90, fiscal_policy:0.85, commodity_supply:0.85, sovereign_credit:0.85, market_structure:0.80, election_politics:0.75}`，并在 `EventScope.profile` 记录细分类型。研究依据与矩阵见 [RESEARCH-事件作用域分层与权重-v0.1.md](./RESEARCH-事件作用域分层与权重-v0.1.md)。

**消歧**：
- “韩国救市”按“是否跨资产系统性”判定：单一市场稳定 → tier=3；全球银行挤兑/主权债务/流动性危机 → tier=5。
- 资金流关键词（ETF 申赎、巨鲸、持仓变化）→ tier=2；但“分析师：ETF 净流入预示上涨”属于谈话 → tier=0。
- 央行/宏观数据不因“表示/预计”降级；紧急/非常规货币政策 → tier=5。

**预处理策略（`event_driven/event_prefilter.py`）**：

> 下表“所需确认数”指**影响/方向确认项数**；事件价值过滤（tier/来源门/情绪档）已在前一步完成，两者不可混为一谈。

| tier | 所需确认数 | 敏感度 | 量比阈值 | 动量阈值 | 确认窗口 |
|---|---|---|---|---|---|
| 5 地缘/系统性 | 0（直接入选） | high | 0.80 | 0.000 | 4h |
| 4 宏观全局 | 1 | high | 0.90 | 0.000 | 4h |
| 3 宏观局部 | 1 | medium | 1.10 | 0.003 | 6h |
| 2 微观资金流 | 2 | medium | 1.25 | 0.008 | 8h |
| 1 个别公司 | 3 | low | 1.50 | 0.015 | 12h |
| 0 评价预测 | 不入选 | none | — | — | — |

**配套指标（按事件族）**：
- 地缘/系统性：波动扩张、量能放大、避险位移、跨资产离散度；
- 宏观全局：波动扩张、量能放大、利率敏感位移、跨资产离散度；
- 宏观局部（赛道）：赛道宽度、领涨幅度、量能放大；
- 资金流：量能放大、持仓变化、资金费率极端、价格动量；
- 个别公司：价格缺口/偏离、量能放大、趋势一致；
- 评价预测：无指标，直接排除。

**FAIL-CLOSED 规则**：无技术数据时，tier≥4 按“验证更少”直接入选；tier≤3 因无法完成验证而不入选；情绪档始终不入选，只保留为情绪评分素材。所有阈值为先验，需回测校准。

**本地预处理实测（365d 结构化样本 5,007 行，v0.3 来源门后）**：入选 **3,419（68.28%）**，拒绝 1,588。分层：tier5 1,388（1.95%）、tier4 3,389（100%）、tier3 1（100%）、tier2 22（9.09%）、tier0 207（0%）。拒绝原因：`missing_source_credibility` 1,361、情绪档 207、确认不足 20。**tier5 仍多数被拒是 fail-closed 的预期结果**：结构化样本只覆盖部分 actor/source_count；需继续补来源字段。当前样本仍由 `MACRO_EVENT_TYPES` 过滤，只有 4 个宏观类型，过滤率偏低。

**G0/G1 审计（2026-12-02，structured_v2）**：`scripts/audit_prefilter_g0_g1.py` 生成 200 条 G0 标注表（tier4=145/tier5=50/tier0=5，unknown=0%，sentiment=2.5%，title 一致率 97%），人工 precision/kappa 待回填。G1 检查 1,854 行小时级样本：`entry_ts > t0`、`entry_ts` 一致、`forward_return_confirm_4h` 一致均为 1,854/1,854，**G1 通过**；3,149 行因非小时桶无 confirm 标签按 unavailable 处理。旧样本 1,855/1,856 标签从 `t0` 前一根 bar 起算的问题已修复：新增 `entry_ts` 与 `forward_return_confirm_*`，旧 `forward_return_*` 仅保留兼容。

**与特征消融的关系（负向结果保留）**：同一套 tier/weight 曾作为 M1 特征做 4H 消融：tier_only 3/4 窗但平均 Δimprovement −0.0236，features 2/4（−0.0172），sample_weight 2/4（−0.0258），均未过“平均改善 >0”门禁。原因是 tier/weight 是 `event_type`/`sub_type` 的确定性函数，树模型已有类别编码，单加特征无新分辨率。**因此不进入 `FEATURE_NAMES`，只作为预处理筛选器。**

**veto 规则强度对照（4H test 419 行）**：scope 权重作规则强度时 block n=190 / 命中 54.21% / net 0.3979 / close 净 0.2324；旧 importance 口径 n=144 / 54.86% / 0.2544 / 0。scope 提升覆盖与净收益，命中略降 0.65pct；模型 veto 仍远弱于规则，暂不改生产门禁，29 保持 shadow。

**产物**：`scripts/preprocess_event_samples.py` 输出筛选后 JSONL 与分层/拒绝原因报告；不训练、不写库、不改开关。

---

## 8. 预测市场（现状与 v0.3 路径）

- **状态**：v0.2 设计冻结；v0.3 **按 N0–N3 路径执行，N0 按新门禁通过**（总配对 111≥100、111/111 正确；v10 重跑 105 对；分桶 Fed/CPI/NFP=9/10/86，见 `SPEC-29预测市场时序预期差-v0.2.md` §17.9）。**N1 按新判据通过**（可用分层 ≥1、n≥30 且 |IC|≥0.05；short 层 n=89、IC=+0.1714）；**N2 实跑未通过**（同命题 2<50 场，41 个日样本 IC=+0.7632 仅作探索性参考），不进入 N3；PM 仍 shadow。
- **数据实测（2026-12-01 云端）**：`pm_markets=14`、`pm_outcomes=210`、`pm_candles=31,192(1h)+3,268(720m)`、`pm_market_links=9 active`、`pm_market_resolutions=0`。1h 覆盖 2026-09-02→12-01；12h 覆盖 2026-04-06→12-01（Polymarket 仅最近 90d 有 1h 精度）。
- **与事件样本**：改用明文 `newsflash_history.jsonl` 重建 365d 样本（7296 行 / 1267 事件），PM 覆盖 `pm_p_mid` 49.1%、`pm_implied_move` 43.3%。
- **PIT 冲突**：18 回填 `available_at=采集时刻` + 19 强制 `available_at<=as_of` ⇒ 历史 `as_of` 下 PM 永不可见；离线消融用 `research_mode`（`as_of=now` + `source_ts<=t0` 截断，输出 `pit_relaxed=true`），**禁止用于生产推理**。
- **特征**：F1 level / F2 trend / F3 consensus / F4 divergence / F5 consistency 五组（`PM_FEATURE_NAMES` append-only）；窗口门槛按实际中位间距自适应，12h 粒度下允许 7d 窗口出特征、24h 波动用 7d 折算。
- **两轮实验结论**：`pm_all` Δimp −0.0124 → **−0.0036**，better 1/4 → **2/4**，仍未过门槛；`pm_divergence` 首次转正（+0.0008，2/4）；`pm_level/trend/consensus` 稳定为负。PM 与 base 最大 |r| ≤0.39（**不冗余**）；`rank_ic(|implied|,|realized_24h|)=0.099`；κ 跨桶差 10 倍。
- **门禁关系**：**当前不接线**；N0 验收通过前，PM 不进入 VetoState 方向/强度，也不进入 M1。

### 8.1 v0.3 路径与验收判据

| 优先级 | 调整 | 接口改动 | 验收判据（测试通过才进下一步） |
|---|---|---|---|
| **N0** | 新闻事件与市场问题做**命题级配对**（实体 + 数值 + 时间），区分 CPI 核心/总项与期间，非农只取实际值 | `event_driven/pm_proposition.py` + `scripts/pm_proposition_report.py` | 配对准确率 ≥80%，每桶 ≥200 对 |
| **N1** | 按市场自身 `hours_to_expiry` 评估「到期前是否越阈 / 到期收益」 | 19 `pm_proposition_link` 落库 + `scripts/pm_n1_evaluate.py` 到期分层评测 | **可用分层 ≥1、n≥30 且 \|IC\|≥0.05**（2026-12-01 用户修订，原为 3 层中 ≥2 层同号） |
| **N2** | Polymarket/Kalshi 同题市场产出 `pm_cross_venue_disp` | 跨场同命题映射与分歧特征（N1 通过后接入） | 同命题覆盖 ≥50 场，disp 与后续波动 IC ≥0.05 |
| **N3** | PM 只作为风险/仓位输入，不设 alpha 预期 | timing/vol gate 宽度调节（N2 通过后接入） | 组合回撤或止损滑点改善 ≥5% |

> **路径变更原因（2026-12-01 实测）**：旧 P1 桶内 z-score 不通过（`pm_all` Δimp −0.0082、better 1/4）；旧 P0 前置的「幅度目标」检验也不成立，`pm_mom_1h` 对 |24h 收益| 的留出段 IC 为 +0.018/+0.055/−0.041/−0.039，符号翻转，此前全样本 0.251 属同期共动。故 P0–P3 作废，改为 N0–N3。
>
> **N0 验收结论（云端 `50328d868`，新门禁）**：197,020 行新闻抽取 373 条命题；按 gamma 宏观标签抓取 1,564 个已结算市场、253 条市场命题，最终配成 111 对；全量人工审计 111/111 正确，市场配对率 43.87%。2026-12-01 用户将门禁由「每桶 ≥200」下调为「总配对 ≥100」，故 **N0 通过**；分桶 Fed/CPI/NFP=1/10/100，Fed 因每次议息仅一个实际结果而天然受限，CPI 受新闻命题数限制，N1 必须分桶报告、不得单独据此下结论。下一步先落 `pm_proposition_link` 表，再按 `hours_to_expiry` 分桶评估；N1 未通过前 PM 仍 shadow，不接 M1、方向融合或 live。证据为 `ml_data/experiments/pm_proposition_pairs_n0_v8.json`。
>
> **N1 实跑结论（云端 `de52b4d32`，2026-12-01）**：`pm_proposition_link` 已在 19 DAL 落地（41 表），N0 v10 重跑配对 105 对（Fed 9 / CPI 10 / NFP 86，仍 ≥100）并幂等写入；N1 评测 105 对中 105 个市场可结算、98 个可取到事件前 `p_pre`、98/105 新闻实际值与结算一致（7 条不一致已剔除）。按固定 7d/30d 分桶：short 101 / mid 4 / long 0；short 层 `p_pre` vs 结算 YES 的 IC = **+0.1714**（n=89）。2026-12-01 用户将 N1 判据修订为「**可用分层 ≥1、n≥30 且 \|IC\|≥0.05**」（原 3 层同号因月度宏观市场到期集中于 short 而结构性不可达），short 层 n=89、IC=+0.1714 满足，**N1 通过**。边界：仅证明 PM 事件前概率对同命题结算有区分度，非方向 alpha（`pm_mom_24h` IC=−0.1065）；允许进入 N2 跨场同命题设计，PM 仍 shadow，不接 M1、方向融合或 live。证据为 `ml_data/experiments/pm_proposition_pairs_n0_v10.json`、`pm_proposition_n1_v10.json`。
>
> **N2 实跑结论（2026-12-01）**：新增 `scripts/pm_n2_cross_venue.py`，按 `(entity, action, value, period, kind)` 严格全等匹配，双场 1h 对齐后按日产出 `pm_cross_venue_disp`，以后续 24h Poly 连续 1h 差分标准差为实现波动。Poly 419 条命题与 Kalshi 442 市场/195 条命题仅匹配 **2 场**（2026-09/10 核心 CPI MoM above 0.6%），产出 **41 个日样本，IC=+0.7632**；因 2<50，判定 **`insufficient_coverage`，N2 不通过**。IC 仅来自 2 场且有场内自相关，只作探索性参考。缺口来自 Kalshi 宏观历史短、阶梯动作/核心总项/利率口径不一致，禁止强行配对或自行放宽门禁；N3 不启动，PM 仍 shadow。证据为 `ml_data/experiments/pm_n2_disp_local.json`。

---

## 9. 契约与下游接线

### 9.1 VetoState（`runtime/event_veto_state.json`，schema 1.1 现状）

关键字段：`schema_version`、`updated_at`、`mode`、`state ∈ {inactive,active,hold,conflict}`、`thresholds{on,off}`、`targets[]`（`asset_class/direction/strength/pulse/layers/symbols/event_ids/event_tag/tighten_only`）、`components{macro,news,m1,timing_vol,vol_linkage,positioning}`、`execution_hint`、`reason`、`audit_id`、`degraded`。

约束：

- 原子写（`.tmp` + `os.replace`）；读写双方容错半截 JSON；
- 缺失/超过 300s/解析失败 → 消费方视为 `inactive + degraded`；
- `direction=neutral` 不得触发门禁；
- `tighten_only` 的 target 不参与平仓。

### 9.2 第一层：50-NN

`50-NN主矛盾评估器/adapters/veto_constraint.py`：`match(symbol, direction)` → 命中则不产 live 单（保留 shadow/观察），`run_live.py` 记 `skipped: EVENT_VETO_29`。加载/执行异常一律放行。

### 9.3 第二层：22 网关

`22/event_veto.py` → `veto_reader.evaluate_symbol_veto`；网关顺序：`shadow → event veto → execution_rights → 13 风控 → 下单`。命中 `reason_code=EVENT_VETO_29`，`executed=false` 并审计。`EVENT_VETO_ENFORCE=0` 可整体关闭；平仓路径不调用。

### 9.4 平仓执行器

`22/event_veto_close.py`：枚举 50-NN 受管持仓 → 仅平"类别方向相反且 strength ≥0.75" → reduce-only 市价 → 单轮 ≤5、60s 一轮 → 失败重试 1 次并告警 → 写 `runtime/event_gate_closes.jsonl`（预留 1h/4h/24h 事后价格回填）。

优先级：**29 事件平仓(100) > 硬止损(80) > 止盈(50)**；提交前撤同标的同向 SL/TP，提交后复查持仓避免重复平。

### 9.5 监控

| 对象 | TTL | 级别 |
|---|---|---|
| `event_veto_state.json` | 300s | P1 |
| `event_gate_audit.jsonl` | 3600s | P2 |
| 平仓异常/失败 | 即时 | P1 |

---

## 10. 灰度、失效与治理

- **FAIL-OPEN + 30min 保持**：状态缺失/过期/解析失败时，若过去 30 分钟内曾 `active`，维持最后方向与 targets 30 分钟；否则直接放行。标记 `degraded=true` 并告警。
- **异常降级**：`mode=live` 且连续 3 轮评估异常 → 自动降 shadow 并告警（防"假门禁"）。
- **kill-switch**：`29_EVENT_GATE_KILL=1` 或存在 `runtime/EVENT_GATE_KILL` → 不评估。
- **审计轮转**：按周归档，保留 180 天。
- **成本模型（G-13）**：`cost_bps = half_spread + k·σ·√(Q/ADV)·(1+crowd)`，`k=0.10`；缺数据回退桶下限并标 degraded。
- **限额与节奏（G-05/P1-11）**：`vol_level` 决定单轮平仓数与 size 倍数；`tighten_only`/低相关时整轮跳过；只收紧不放大。

---

## 11. 现状矩阵

| 能力 | 状态 | 证据/说明 |
|---|---|---|
| 无开仓权 | ✅ 已落地 | `ALLOW_OPEN=False`、`run.py trader` deprecated |
| VetoState + 滞回 + 审计 | ✅ 已落地 | `event_gate_runner.py`，生产 shadow |
| 22 拦截接线 | ✅ 已接线 | `event_veto.py`、`trade_execution_gateway.py` |
| 自动平仓 | ✅ 代码就绪 / ❌ 未启用 | `event_veto_close.py`，等 S3 |
| 新闻轨 | ✅ 已落地 / ⚠️ 生产常 0 target | 单源过滤 + unclassified |
| 四维标签 G-01 | ✅ 已落地 | `event_tag.py` |
| 39 标签补全 G-02 | ✅ 已落地 | `39/scripts/news_taxonomy.py` |
| cn_equity 第 12 桶 G-03 | ✅ 已落地 | `EXPOSURE_BUCKETS` |
| 政策冷却 G-04 | ✅ 已落地 | `policy_clock` |
| 限额/留痕 G-05 | ✅ 已落地 | `vol_linkage` + 22 留痕 |
| 拥挤度 G-06 | ✅ 已落地 | `event_positioning.py` |
| vol_state G-07 | ✅ 已落地（IV 缺源） | `event_evidence_pack` |
| 市场模型 CAR G-08 | ✅ 已落地 | `stat_baseline.compute_market_model_car` |
| 分层回放 G-09 | ✅ 已落地 | `abc_replay.variant_scores` D/E/F |
| 发布滞后 G-10 | ✅ 已落地 | `available_at` |
| 分事件半衰期 G-11 | ✅ 已落地 | `HALF_LIFE_BY_EVENT` |
| 半衰期标定 G-12 | ✅ 已落地（样本不足时跳过） | `scripts/calibrate_half_life.py` |
| 成本模型 G-13 | ✅ 已落地 | `cost_model.py` |
| M1 轻量模型 | ⚠️ 影子，未准入 | 365d 刷新后 24h/4h edge 仍为负，`shadow_allowed=False`；月度自动重训不自动晋升 |
| 预测市场 | ⚠️ 设计冻结，数据未就绪 | links/resolutions 为 0 |
| **赛道层** | ✅ **P0 本地落地 / 生产 shadow（§6）** | `sector_map.py` |
| 标的级 veto | ❌ 未落地 | `symbol_hits` 未进契约 |
| **宏观事件链路** | ✅ **已落地 / 生产 shadow（§4.7）** | `macro_calendar_source`→`macro_window_tracker`→`rate_expectation_chain`→`macro_event_source`；`EVENT_GATE_MACRO` 启用，live 需 `EVENT_GATE_MACRO_LIVE` |
| **五类日历打通** | ✅ 已落地（2026-12-05） | mm_events 4904：auction 4287（19 派生）+ gdp 24/ecb 17/boj 16/retail 12（18 官方日历） |
| jev 裁决模型 | ❌ 未接入（设计就绪，Phase C） | §4.7 基础链路自足；`jev_adjudicator.py` 未建；SPEC §6 回退矩阵与 A/B 准入已定义 |

---

## 12. 路线图与待办

### 宏观事件链路后续（2026-12-05 状态）
- ✅ 已闭环：五类日历（auction 派生 + 四家官方日历）、字段驱动事后通道、29/19/18 三域 TDD 零回归、云端部署与真实端到端验证。
- ⬜ 残余 13 场景新源：NFP 前值修正（BLS API/ALFRED vintage）、ADP（无公开 API）、ISM 分项/服务业权重（FRED 下架）、声明/纪要措辞 NLP、中国社融跨市场映射。
- ⬜ auction 未来日程（TA_WS upcoming 接口）与四家官方日历 2015 起历史深度。
- ⬜ 23 域 `primary_contradiction_detector.MACRO_EVENT_TYPES` 为独立机制，未扩新类型（按需评估）。
- ⚠️ **jev 裁决模型（Phase C）**：`jev_adjudicator.py` **shadow 已创建**（`EVENT_GATE_JEV_SHADOW=1` 默认关；只写 `components.jev`，超时/解析失败/证据矛盾一律回退基础链路）；M-B1 首轮标定 `blocked_insufficient_data`（可定向 19 < 20），**准入未通过**，保持 shadow。详见 SPEC-29 §6 与下文 P2-12。

### P0（赛道层最小闭环）— 代码已落地，生产 shadow 观察中
1. ✅ `sector_map.py`：赛道本体 + 事件→赛道 + 赛道→标的（半导体链）。
2. ⚠️ `news_event_source` 产出 `sector_targets`；`single` scope 不再丢弃（需核对生产常 0 target）。
3. ⚠️ `veto_reader` 合并三层判定；VetoState schema 已升 1.3（宏观链路一并），赛道字段按只增不改。
4. ⚠️ 回归用例 §6.11 全绿；50 注册表覆盖率 CI（待补）。
5. ⬜ **仍在 shadow 下跑 30 天**，输出"会拦多少 / 误拦多少 / 事后对错"。

### P1
6. 赛道阈值标定（回放网格搜索，替换先验 0.65/0.50）。
7. 赛道半衰期按子行业细化。
8. 审计报表接入 15 看板。

### P2（需单独评审，不随 P0 上线）
9. 赛道层是否扩展平仓（默认否）。
10. 赛道特征进入 M1 消融。
11. PM 数据就绪后接入校准层。
12. **jev 裁决模型接入（Phase C）**：可插拔 `jev_adjudicator.py`，失败完全回退基础链路；准入硬门槛为 A/B 对照中方向正确率与平仓 CAR 净收益不劣且至少一项显著提升、误拦不升、abstain/时延在预算内；未达标永久 shadow。**前置依赖 M-B1 历史回放标定。** 当前状态（2026-12-05）：shadow 已落地并接入 `EventGateRunner`（默认关）；A/B 首轮（19 事件）审核员模式无增量（19/19 pass），盲测 16 pass/3 abstain、1h 正确率 50.0% vs 42.1%（p=0.958）但 72h 反向且样本 19<20，**准入未通过**，保持 shadow。

---

## 附录 A：v1 保留能力（只读，不参与开仓）

v1.0 的 5 维评分、脉冲算法、`EventDrivenTrader`、`ConvictionScorer`、`EventDominanceController`、`EventCaseLibrary` 代码仍在，仅用于回归与只读评估：

- 5 维：surprise 25% / priced_in 20% / real_rate 20% / resilience 15% / cross_asset 20%；
- 脉冲：`strength × exp(-t/τ)`，FOMC=3.0d、CPI=2.0d、NFP=1.5d、PPI=1.0d；
- 阶段阈值与弹性约束保留原实现。

**任何 v1 输出都不得产生 `action=open`。**

## 附录 B：关键文件

| 文件 | 职责 |
|---|---|
| `run.py` | 统一入口（gate/signal/config/test） |
| `event_driven/event_asset_matrix.py` | 事件归一、20 类型 × 12 桶矩阵、scope 路由 |
| `event_driven/event_prefilter.py` | 事前过滤、来源门、veto 语义、极性附加 |
| `event_driven/event_consistency.py` | 事件极性、两个一致性、`direction_bias` |
| `event_driven/event_signal.py` | `event_signal.v1`（29→42→50）与原子落盘 |
| `event_driven/event_signal_publisher.py` | 运行期发布：VetoState → 逐标的 `event_signal.v1`（2026-12-02） |
| `event_driven/news_event_source.py` | 新闻聚合 → NewsTrack |
| `event_driven/event_tag.py` | 四维标签与 `tighten_only` |
| `event_driven/direction_strength.py` | 脉冲/半衰期/滞回/交接 |
| `event_driven/stat_baseline.py` | 统计基线（CAR/分位/z） |
| `event_driven/direction_fusion.py` | 矩阵 × 统计 × LLM 融合 |
| `event_driven/event_gate_runner.py` | VetoState 生成与落盘 |
| `event_driven/veto_reader.py` | 只读消费与冲突判定 |
| `event_driven/close_intent.py` | 平仓意图（排序/限量/幂等） |
| `event_driven/light_model.py` / `m1_model.py` | M1 影子推理与训练 |
| `event_driven/prediction_market_features.py` | PM 特征 |
| `event_driven/regime_matrix.py` / `regime_context.py` | regime 覆盖与乘数 |
| `event_driven/vol_linkage.py` / `cost_model.py` | 节奏、限额、成本 |
| `event_driven/macro_calendar_source.py` | 宏观日历读取（19 mm_events，`_TYPE_ALIASES` 归一，不编造 consensus，FAIL-OPEN） |
| `event_driven/macro_window_tracker.py` | 事件窗口阶段（pre/hard_veto/release/press_conf/repricing/post） |
| `event_driven/rate_expectation_chain.py` | 方向三态 + confidence + `chain_trace`；`FIELD_DRIVEN_POST_EVENTS` 字段驱动事后通道；`jev_abstain` 弃权分支 |
| `event_driven/macro_event_source.py` | 宏观门禁视图（`evaluate_gate_view`：view/component/open_block） |
| `event_driven/macro_dal_context.py` | `event_type` → `mm_metrics` 字段注入（可选默认 None，FAIL-OPEN） |
| `18/data_center/collectors/tradefin/official_release_calendar.py` | Census/BEA/BOJ/ECB 官方日历采集（独立 JSONL，零侵入 EventRecord 契约） |
| `19/scripts/sync_events_to_dal.py` | JSONL→mm_events；窗口 DELETE 豁免 treasury/official_calendar；auction 派生 |
| `22/event_veto.py` | 22 网关 veto |
| `22/event_veto_close.py` | 平仓执行器 |
| `50-NN主矛盾评估器/adapters/veto_constraint.py` | 50 第一层 veto |
