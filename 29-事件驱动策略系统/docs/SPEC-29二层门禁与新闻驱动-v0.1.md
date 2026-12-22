# SPEC — 29 事件驱动策略：二层门禁与新闻驱动（v0.1）

> **历史版本提示（2026-12-02）**：本文为 v0.1 历史版本，其中“15 canonical”已过时；现行 canonical 为 **20 类**，以 [SPEC v0.4](./SPEC-29事件预处理与验证分层-v0.4.md) 与代码 `event_asset_matrix.CANONICAL_EVENT_TYPES` 为准。

> **状态**：Draft（评审中）— P0-0 / P0-1 / P0-2 / P0-3 / P0-4 / P0-5 / P0-6 / P0-7 / P0-8a **全部已落地**（见 §9 状态列）；P1-1 ~ P1-11 **全部已落地**（P1-7 完成 90 天实跑：LLM 未准入，仅审计；P1-8 静态矩阵 + regime 覆盖；P1-9 技术指标仅 advisory + 权重先验校准；P1-10 四态/四象限；P1-11 vol_state/linkage 驱动分批与限额）；**§5.8 历史周期相似度调节器** — 已落地（2026-12-09，见 §5.8.9；默认关，`EVENT_GATE_HISTORY=1` 启用）
> **日期**：2026-11-30（P0-8a 落地更新 2026-12-01；§5.8 启动 2026-12-09）
> **范围**：29-事件驱动策略系统、42-神经网络交易协调层、50-NN主矛盾评估器、22-执行引擎中心、13-通用风控模块、39-金融语义蒸馏系统、15-监控告警系统
> **关联**：[49-交易框架协议](../49-交易框架协议/SPEC.md)、`SPEC-事件驱动策略独立化-共享事件层与弹性约束.md`、`SPEC-Phase2-扩展事件类型与双轨制触发.md`

---

## 0. 决策摘要（已确认）

| # | 决策项 | 结论 |
|---|---|---|
| D1 | 门禁作用范围 | **仅拦 50-NN 的开仓单**；其他来源不受影响 |
| D2 | 逆向持仓处理 | **市价 reduce-only 立即平仓**（确定性优先） |
| D3 | 新闻接入方式 | **独立 news_shock 轨道**，不依赖宏观日历 |
| D4 | 方向强度阈值 | **0.75 进入 / 0.55 退出**（滞回，防抖） |
| D5 | 新闻轨与宏观轨关系 | **不冲突、按时效分层**：新闻轨管短期冲击（带脉冲衰减），强度跌破阈值后影响交接给宏观轨的 news 维，用于趋势级计算 |
| D6 | 平仓与留痕 | 只平 **50-NN 受管持仓**；11 域不允许下单（已核查，护栏随 P0）；23 域不受影响；29 的每次平仓**全量留痕**，供后续评估 |
| D7 | 资产区分 | 事件按 **event_type × 资产类别** 定向：只平"该类别方向逆向"的持仓，禁止"利空就平所有多单"；个股级事件不外溢到类别 |
| D8 | 平仓优先级 | 29 事件平仓 > 硬止损 > 止盈；同类内按 `强度 × 名义敞口` 降序，加密按 L4→L1；触发时撤销同标的同向挂单 |
| D9 | 统计镜像 | 引入 54-L1 能力聚合层做证据包：事件研究 CAR、分位前瞻、条件收益、周期频谱、z/分位、跨资产相关与宽度；禁止未来数据 |
| D10 | LLM 定位 | LLM 只做**情景归类 + 证据冲突仲裁 + 强度微调**，不单独构成方向票；与矩阵先验、统计基线三方融合，冲突/弃权即降级 |
| D11 | 专属模型优先 | 最终执行者是用"证据包 → 方向/强度"训练的**轻量模型（LightGBM / <2M 时序编码器）**；LLM 仅做冷启动教师与离线解释；模型缺失/异常回退统计基线 |
| D12 | 模型落地口径 | 首发直接 **M1（LightGBM）**；回放窗口**先 90 天验证再扩**；**允许 LLM 生成弱标签**，人工抽检 10% |
| D13 | 资产优先级 | **美股为主**：P0-8a 先补 `us_index/us_stock/us_etf` 的政策/事件映射与回测；`cn_equity` 降为 P1（桶设计保留，暂不本季 P0） |
| D14 | regime 粒度 | **先四态**（复用 48 `risk_on/neutral/off/crisis` × 政策轴），确认 2 日、最短 3 日；四相位后续 |
| D15 | 平仓纪律 | **保持 D2 全平 + D4 0.75/0.55**；危机 0.65 与分批平仓**暂不启用** |

三条硬边界（本 SPEC 的不可协商项）：

1. **29 永久失去开仓权**（代码层封禁 + 运行时断言）。
2. 29 只输出**方向 + 方向强度**，不输出仓位、不输出价格、不参与方向投票。
3. 门禁与平仓**只作用于 50-NN**；29 自身不成为任何标的的交易出口。

---

## 1. 背景与目标

### 1.1 问题

29 原本是"独立子交易系统"（与 BCRM2.0/BDSM 平级），自带 `EventDrivenTrader` 开仓、仓位、SL/TP、脉冲衰减离场。现状是：

- 29 已作为信号源接入 42 神经网络的信号总线（`42-神经网络交易协调层/run_bus.py` 白名单含 `29-event`）；
- 50-NN 消费总线并产出 `FinalDecisionSignal`，是真正的主决策出口；
- 29 的独立开仓链路在实际执行上已不可行（重复出口、归因混乱、影子模式下无意义）。

但 29 有主网络不具备的能力：**对突发事件的快速方向判断**（政策救市、监管突变、战争/关税、巨头事故）。这类冲击的正确用法不是"抢方向开仓"，而是：

- 当方向强度足够高时，**否决主网络的反向开仓**（例如主网络准备做空，但突发利好已出现）；
- **平掉已有逆向持仓**（例如大方向看空、持有空单，但中韩国家队入场救市，应立即了结空单）。

### 1.2 目标

1. 29 转为 **二层风控门禁（event veto gate）**：产出方向、方向强度、作用标的域、有效期。
2. 强度超阈值时：
   - 阻断 50-NN 的**反向**开仓（不放行，不改方向，不代下单）；
   - 对 50-NN 的**反向持仓**发起 reduce-only 市价平仓。
3. 新增 **news_shock 驱动轨**：把云端"新闻"tab 的热度 + 利好/利空评分，转化为可触发的方向与强度，使 29 不依赖（当前为空的）宏观日历也能工作。
4. **时效分层而非互斥**：新闻轨是"急性期"的应急判断，带脉冲衰减（复用 `compute_impulse`）；当强度回落到阈值以下，该事件的影响力**交接给宏观轨的 news 维**，参与趋势级评分。两轨共存、按 `w_shock` 连续交接，既不重复计权也不丢信息。
5. 29 的每次否决与平仓**全量留痕**（含持仓快照、成交价、事后对比所需字段），用于上线后评估门禁与平仓的实际效果。
6. **资产类别定向**：同一事件对不同资产类别方向可相反（战争利多黄金/利空加密；降息利多风险资产/利空美元），门禁按类别分别判定，只动"该类别逆向"的持仓。
7. **统计镜像 + 受约束推理**：宏观新闻事件先由 54 层生成"历史同类事件 CAR / 当前周期分位 / 跨资产联动"证据包，再由 LLM 在证据约束下做情景归类与冲突仲裁，最终与矩阵、统计基线三方融合，输出可解释、可回放的方向与强度。
4. 开仓权完全收回：29 只做"否决 + 平仓"，从风险管理角度补上主网络的尾部风险缺口。

### 1.3 非目标

- 不改造 50-NN 的方向裁决算法与权重；
- 不新增交易出口、不改变 47 执行权归属（29 只增加 close-only 能力声明）；
- 不做"事件套利"式加仓、不做择时进场；
- 不改 13 现有规则实现（门禁插在 22 网关，不进 13 规则库）。

---

## 2. 现状调研（代码事实）

### 2.1 29 现状

| 事实 | 位置 |
|---|---|
| `EventDrivenStrategy.evaluate(kline_data)` 产出 `EventSignal`（signal/strength/elasticity/event_type/phase/confidence/scores/mode） | `29-事件驱动策略系统/event_driven/event_driven_strategy.py:301-451` |
| 触发为四选一：FOMC 周期 / `|CESI|≥1.5σ` / 宏观事件 / 非宏观事件；不激活直接返回 neutral | 同上 `:326-347` |
| 评分 6 维：surprise .25 / priced_in .20 / real_rate .20 / resilience .15 / cross_asset .10 / **news .10** | 同上 `:358-367` |
| `_score_news` 读 `news_sentiment_score` ∈ [0,1]，0.5 中性；无数据 FAIL-OPEN 0.5 | 同上 `:961-985` |
| `news_sentiment_score` 全仓**没有任何生产者**，只有测试与 49 的 mock 基线注入 | `49-交易框架协议/scripts/m0_paper_baseline.py:52`、`29/tests/test_news_score.py` |
| `EventDrivenTrader` 具备开仓/仓位/SL-TP/脉冲衰减离场 | `event_driven_strategy.py:1250-1412` |
| ~~影子状态写 `23/runtime/event_driven_state.json`~~ **已退役（2026-12-01）**：23 不再构造 29 策略或写影子状态；entry23 改独立心跳 `runtime/entry23_heartbeat.json` | 历史：`23-.../engines/event_receiver.py` |

### 2.2 主网络与下单链路

| 事实 | 位置 |
|---|---|
| 42 层定位"协调不执行"，订单出口留在子系统 | `42-神经网络交易协调层/SPEC.md:12-18` |
| 42 `SignalBus` 统一 Schema 必需字段：`signal_id/source/ts/symbol/direction/confidence/horizon/risk_exposure_hint/expires_at/payload` | `42-神经网络交易协调层/signal_bus.py:26-37` |
| 29 已作为 `29-event` 源接入总线白名单 | `42/run_bus.py:36-50` |
| 50 消费总线并输出 `FinalDecisionSignal v1`，`source=50-nn` | `50-NN主矛盾评估器/SPEC.md:133-147` |
| 50 当前对 `29-event` 的规则：**自环、仅审计/一致性，不作独立方向票** | `50-NN主矛盾评估器/SPEC.md:109` |
| live 三重前置：`execution_rights.outcome=live:50-bypass` + `mandate_id` + kill-switch 关闭 | `50/SPEC.md:142` |
| 22 网关收口所有 live/paper 下单，强制经 13 `PreTradeGate` | `22-执行引擎中心/trade_execution_gateway.py:1-4` |
| `FinalDecisionSignal` 顶层执行字段：`source/symbol/direction/decision_id/action/sz/px/pos_side/sl_px/tp_px/reason/payload` | 同上 `:51-112` |
| 执行顺序：shadow 校验 → **47 execution_rights（只拦开仓，平仓永远放行）** → 13 风控 → 下单 | 同上 `:1469-1480`、`:1560-1590` |
| `_CLOSE_ACTIONS = {close, reduce, reduce_only, take_profit, stop_loss}` | 同上 `:45` |
| 平仓能力已具备：`market_close_long/short`、`reduce_position`、`_market_close` | 同上 `:159-247` |
| 标的级互斥：同一标的同时刻单出口；**开仓由 22 校验，平仓永远放行** | `49-交易框架协议/SPEC.md:377-384` |
| 13 `PreTradeGate` 支持规则注册（`register_gate(name, priority)`），但生产默认规则库为空 | `13-通用风控模块/core/pre_trade_gate.py:23-121`、`core/registry.py:41-44` |

### 2.3 新闻链路

| 事实 | 位置 |
|---|---|
| 前端"新闻"tab：`HotNewsPanel` 展示 rank/event_id/title/topic/event_type/symbols/sentiment/importance/published_at/source_url | `3.1-FRONTEND/src/components/features/news/HotNewsPanel.tsx:16-33` |
| 数据入口：`fetchModuleSnapshot('news')` → `metrics.breakdown.hot_news_top10` | 同上 `:176-187`；快照构建于 `3.1-FRONTEND/scripts/fundamental_snapshot.py:784` |
| 明细 API：`/api/news/items` → `scripts/news_items.py`（可过滤 window/topic/sentiment/min_importance） | `3.1-FRONTEND/src/app/api/news/items/route.ts:63-91`、`scripts/news_items.py:155-215` |
| 榜单生成：`gen_semantic_events.py` → `hot_news.json`（24h/TOP50），参数 `HOT_NEWS_WINDOW_H=24`、`TOP_N=50` | `39-金融语义蒸馏系统/scripts/gen_semantic_events.py:109-111、:550` |
| 情绪与影响力量化：`sentiment_label(score)` 用**带符号 score**（>阈值利好 / <-阈值利空）；`importance = 100×Σ(权重×分项)`，分项含 type/sentiment/recency/source/corroboration | 同上 `:176-183`、`:205-242` |
| 多源印证：单源 0.5 / 双源 0.815 / 三源 1.0 | 同上 `:186-190` |
| 长周期备选：`news_digest.json`（30 天，`NEWS_DIGEST_PATH` 可覆盖） | `39/scripts/gen_news_digest.py:44` |
| 39 语义事件增量采集已挂 timer（5min） | 云端 `dreambuddy-semantic-events.timer` |

### 2.4 关键结论

- **能力错配**：29 有突发事件判断力，却没有新闻数据（`news_sentiment_score` 无生产者）；新闻链路有热度/情绪，却没有进入策略。
- **权限错配**：29 仍保留开仓执行器，而主网络已单出口；必须收权。
- **可插入点明确**：22 网关是唯一开仓咽喉，且已有"平仓放行"语义，天然适合做"只拦开仓 + 放行平仓"的门禁；13 规则库为空，不宜把 29 特有逻辑塞进通用风控。

### 2.5 11 域持仓/下单能力核查（2026-11-30）

| 事实 | 位置 |
|---|---|
| 11 的 `okx_client` 固定初始化为 **`OKXSimulatedClient()`**（模拟盘，不触达交易所） | `11-易经推理系统/scripts/memory_l4/polling_trader.py:997`、`:17235` |
| 执行权默认 `evolution_only`：仅 `evolution` 标签允许下单，BCRM2/BDSM/事件驱动/洗盘/策略一律转影子、只写 `shadow_signals.jsonl` | 同上 `:908-933` |
| `--shadow-mode` 默认 **False**，本地进程未传该参数；即"仅产信号"依赖的是模拟客户端 + 执行权白名单，而非该开关 | 同上 `:17067-17072` |
| 47 `eleven_domain` 仅为说明块（`gate=EXECUTION_AUTHORITY`, `default=evolution_only`），**不参与 22 网关判定**（22 只读 `symbols/classes/defaults`） | `47-MCP管理系统/registry/execution_rights.json`、`22-执行引擎中心/trade_execution_gateway.py:601-644` |
| 22 的 `EXECUTION_RIGHTS_ENFORCE` 默认 **"0"（关闭）**；云端 entry23 显式设为 1，11 进程未设 | 同上 `:607-611` |

**结论**：11 当前不会向真实交易所下单（模拟客户端），且非 evolution 来源均转影子；但它并非"代码层无法持仓"——模拟客户端内部仍有持仓账本。为避免未来把 client 换成实盘后失守，SPEC 增加一条加固项（§7.6）：启动时校验"非模拟客户端 + `execution_authority != all`"必须拒绝启动。

**23 域**：本次明确不受影响，23 的 entry23/exit23 链路与执行权保持不变。

### 2.6 资产分类与事件类型现状

| 项 | 事实 | 位置 |
|---|---|---|
| 资产类别 | 10 类：crypto / precious_metal / industrial_metal / energy / us_index / us_etf / apac_index / us_stock / fx / rates_credit | `40-周期神经网络系统/asset_classes.py:55-187` |
| crypto 分层 | L1_anchor(BTC) / L2_major(ETH,SOL) / L3_growth(AVAX,LINK,ADA,HYPE) / L4_meme(DOGE,PEPE,WIF)，弹性依次放大 | 同上 `:86-91` |
| 标的→类别 | `SYMBOL_CLASS` / `class_of(symbol)` / `normalize_symbol` 可直接复用，不另立分类 | 同上 `:189-237` |
| A 股/A 股科技 | **无独立桶**：`apac_index` 仅覆盖日经等，科创50/创业板/沪深300 无法表达 | [RESEARCH-传统金融事件驱动与周期波动-v0.1.md](./RESEARCH-传统金融事件驱动与周期波动-v0.1.md) §6.1 |
| 29 事件类型 | 9 个宏观型（fomc/nfp/cpi/ppi/tech_upgrade/fed_speech/sec_deadline/congressional_hearing/none） | `29/.../event_driven_strategy.py:90-117` |
| 39 事件类型 | 13 个（rate_decision/fomc/cpi/nfp/earnings/guidance/regulatory/legal/mna/buyback/dividend/product/macro_other） | `39/scripts/gen_semantic_events.py:70-84` |
| 39 topic | rates_policy/inflation/labor/growth/crypto_reg/geopolitics/earnings/capital_action/tech_ai/commodities/other | 同上 `:120-160` |
| 新闻标的覆盖（新管线，2026-11-30 重生成） | `hot_news.json` TOP50 中 `MACRO` 占位 **0**；改用 `scope`：macro 27 / single 18 / multi 5；`asset_class` 标签：macro 23 / index 18 / commodity 6 / equity_cn 6 / equity_us 1 | `39/hot_news.json` 实测 |
| 新闻标的覆盖（旧归档） | `semantic_events.jsonl`（10 天 11,982 条）中 `symbol=MACRO` 占 **80.3%**（9,615 条），真实标的 19.7%（16 个标的） | 同上实测 |

**结论**：不能只用 `symbols` 定向，必须新增"事件类型（+sub_type）→ 资产类别"矩阵路由（详见 [`RESEARCH-事件类型与资产类别映射-v0.1.md`](./RESEARCH-事件类型与资产类别映射-v0.1.md)）。路由以 **`scope` 优先**：`macro` 按矩阵广播到受影响类别，`single` 只落到该 symbol，`multi` 逐 symbol 解析；新管线已无 `MACRO` 占位，`MACRO` 仅作为旧归档/回退数据的兼容标记。39 的 `asset_class`（macro/index/commodity/equity_cn/equity_us）需显式映射到 40 的 10 大类别。

---

## 3. 目标架构

```mermaid
flowchart TB
    subgraph SRC[数据源]
        N1[39 hot_news.json<br/>24h 热度/情绪/多源印证]
        N2[39 news_digest.json<br/>30d 长尾]
        M1[宏观日历<br/>fedwatch/econ/fomc]
    end

    subgraph E29[29 事件驱动域（无开仓权）]
        A1[news_event_source<br/>新闻→方向+脉冲强度]
        A2[macro_event_source<br/>趋势级 6 维 + 交接调制]
        A5[event_asset_matrix<br/>事件×资产类别矩阵]
        A6[event_evidence_pack<br/>54 统计证据包]
        A7[event_llm_reasoner<br/>受约束推理]
        A8[stat_baseline<br/>统计基线]
        A9[light_model<br/>专属轻量模型]
        A3[direction_strength<br/>分类别多方融合 + 脉冲衰减 + 交接 + 滞回]
        A4[event_gate_runner<br/>写 VetoState / 发总线 / 发平仓意图]
    end

    subgraph CTRL[主网络]
        B1[42 SignalBus<br/>intent=veto]
        B2[50-NN 决策<br/>反向开仓抑制]
    end

    subgraph EXEC[执行层]
        C1[22 TradeExecutionGateway<br/>开仓前 event veto 校验]
        C2[交易所 / reduce-only 平仓]
    end

    N1 --> A1
    N2 --> A1
    M1 --> A2
    A1 --> A5
    A5 --> A6
    A6 --> A7
    A6 --> A8
    A6 --> A9
    A7 -.->|离线蒸馏| A9
    A7 --> A3
    A8 --> A3
    A9 --> A3
    A2 --> A3
    A3 -.->|残余情绪交接| A2
    A3 --> A4
    A4 -->|VetoState JSON| C1
    A4 -->|信号| B1 --> B2
    B2 -->|开仓单| C1
    A4 -->|平仓意图| C1
    C1 -->|开仓| C2
    C1 -->|平仓永远放行| C2
```

### 3.1 组件职责

| 组件 | 新增/改造 | 职责 |
|---|---|---|
| `event_driven/news_event_source.py` | 新增 ✅ | 读 39 新闻产物，按 symbol/资产类聚合出 `direction` 与**脉冲**强度；按 `event_id` 单次计权（同新闻只计一次，矩阵先验为准）；情绪回写见 `news_writeback` |
| `event_driven/news_writeback.py` | 新增 ✅ | 把 `sentiment_for_symbol` 写入消费方 `kline_data["news_sentiment_score"]`，补齐宏观轨长期空转的 news 维；无 target / 异常 FAIL-OPEN 保留原值 |
| `event_driven/event_asset_matrix.py` | 新增 ✅ | 维护 `event_type × asset_class` 敏感度矩阵与 `sub_type` 关键词表；15 canonical × 12 桶（P0-8a 新增 `policy_support`/`policy_tightening`，美股优先，`cn_equity` 降 P1）；把新闻事件映射为"每类别带符号强度" |
| `event_driven/event_tag.py` | 新增 ✅（P0-8a） | 事件四要素标签：`actor` 权威度 / `surprise` 预期差 / `credibility` 可信度 / `capacity` 承接能力（带 `quality`）；缺 actor 或 credibility<0.4 → `tighten_only`（只收紧、不平仓）；输出 `strength_multiplier` |
| `event_driven/event_evidence_pack.py` | 新增 | 调 54 层能力，组装"事件研究 / 周期状态 / 条件前瞻 / 跨资产"四组证据，产出带 evidence_id 的结构化包 |
| `event_driven/stat_baseline.py` | 新增 | 纯统计规则基线（CAR 显著性 + 分位前瞻 + z），作为 LLM 的对照与降级兜底 |
| `event_driven/event_llm_reasoner.py` | 新增 | 受约束推理：严格 JSON、引用校验、弃权、超时降级；只做情景归类与冲突仲裁 |
| `event_driven/light_model.py` | 新增 | 加载 `models/event_model_vN` + manifest；证据包 → 每类别方向概率/强度；懒加载、失败回退基线 |
| `event_driven/model_trainer.py` | 新增（离线） | 历史回放造样本、purged 时间切分、校准、产出候选版本与 manifest |
| `event_driven/macro_event_source.py` | 改造（薄封装） | 调 `evaluate()` 的 gate 视图，接收 `w_shock` 交接权重调制 news 维，输出趋势级方向/强度 |
| `event_driven/direction_strength.py` | 新增 | 双轨融合、脉冲衰减、连续交接、0.75/0.55 滞回状态机 |
| `event_driven/event_gate_runner.py` | 新增 | 周期运行；原子写 `runtime/event_veto_state.json`；发 42 总线；对反向持仓发平仓意图 |
| `event_driven_strategy.py` | 改造 | 移除/封禁开仓路径；`EventDrivenTrader` 标记 deprecated 且 `ALLOW_OPEN=False` |
| `22/trade_execution_gateway.py` | 改造 | 新增 `_event_veto_denied(sig)`，仅作用于 `source=50-nn` 且 action∈开仓集合 |
| `50/tools/run_live.py` 等 | 改造 | 读 veto 约束，反向 live 单不生成（第一层），22 兜底（第二层） |
| `47/registry/execution_rights.json` | 改造 | 新增 `event29_gate`：`open=false, close_only=true`，不改现有出口归属 |
| `15-监控告警系统/config/monitoring.yaml` | 改造 | 新增 veto 状态心跳与 veto 事件告警 |
| `39-金融语义蒸馏系统` | 复用 | 不改造，只消费 `hot_news.json` / `news_digest.json` |

### 3.2 数据流

1. 39 每 5 分钟刷新 `hot_news.json`；
2. `event_gate_runner` 每 60s（或每根 K 线收盘）评估：新闻轨 + 宏观轨 → 融合 → 状态机；
3. 写 `event_veto_state.json`（原子替换），并发布 `intent=veto` 信号到 42 总线；
4. 50 生成决策时读取约束：若最终方向与 veto 相反且强度 ≥0.75，标记 `vetoed=true`，不产 live 单；
5. 22 网关在开仓单提交时再校验一次 veto 状态（防御纵深）；
6. `event_gate_runner` 同时枚举反向持仓，构造 `action=close` 决策交 22 执行（平仓不受门禁与执行权阻断）。

---

## 4. 契约设计

### 4.1 VetoState（`29-事件驱动策略系统/runtime/event_veto_state.json`）

```json
{
  "schema_version": "1.1",
  "updated_at": "2026-11-30T10:55:00+08:00",
  "mode": "shadow",
  "state": "active",
  "thresholds": {"on": 0.75, "off": 0.55},
  "targets": [
    {
      "asset_class": "crypto",
      "direction": "short",
      "strength": 0.83,
      "pulse": {"phase": "acute", "half_life_h": 24, "elapsed_h": 3.5, "handoff_weight": 0.95},
      "layers": ["L4_meme", "L3_growth", "L2_major", "L1_anchor"],
      "symbols": ["BTC", "ETH", "SOL", "DOGE"],
      "event_ids": ["EV-20261130-01"]
    },
    {
      "asset_class": "precious_metal",
      "direction": "long",
      "strength": 0.78,
      "pulse": {"phase": "decay", "half_life_h": 24, "elapsed_h": 9, "handoff_weight": 0.60},
      "layers": [],
      "symbols": ["XAU"]
    },
    {
      "asset_class": "energy",
      "direction": "long",
      "strength": 0.81,
      "pulse": {"phase": "acute", "half_life_h": 24, "elapsed_h": 2, "handoff_weight": 0.90},
      "layers": [],
      "symbols": ["CL"]
    }
  ],
  "components": {
    "macro": {"event_type": "none", "phase": "neutral", "available": true, "strength": 0.0},
    "news": {
      "window_h": 24,
      "events": [
        {"event_id": "EV-20261130-01", "event_type": "geopolitical_conflict", "sub_type": "escalation",
         "importance": 88.5, "source_count": 3,
         "signs": {"crypto": -2, "precious_metal": 2, "energy": 2, "us_index": -1}}
      ]
    }
  },
  "reason": "geopolitical escalation: 利空加密/利多黄金与原油（按类别定向）",
  "audit_id": "EG-20261130-105500-0001",
  "degraded": false
}
```

约束：
- **按类别输出**：`targets` 每项独立的方向/强度/脉冲，允许同时"多黄金 + 空加密"；无对应类别 target 即视为该类别无门禁。
- **脉冲刷新**：`targets[].event_ids`（可选）记录该类别当前计入的新闻事件 id；同一类别出现新 id 时脉冲重置 `elapsed_h=0`（`t` 为距最近事件的时间，见 §5.2）。
- 原子写（`.tmp` + `os.replace`），读写双方都必须容错半截 JSON；
- `state ∈ {inactive, active, hold, conflict}`；`targets` 为空即 `inactive`；
- `strength` 是该类别方向的置信度，`targets[].direction=neutral` 时不得触发门禁；
- 文件缺失/超过 300s 未更新/解析失败 → 消费方视为 `inactive + degraded`（见 §7.3）。

### 4.2 42 总线信号（`intent="veto"`）

```json
{
  "signal_id": "29-event-gate|veto|crypto|20261130T1055",
  "source": "29-event",
  "ts": "2026-11-30T10:55:00+08:00",
  "symbol": "BTC-USDT-SWAP",
  "direction": "short",
  "confidence": 0.83,
  "horizon": "hours",
  "risk_exposure_hint": "block_opposite",
  "expires_at": "2026-12-01T10:55:00+08:00",
  "payload": {
    "intent": "veto",
    "asset_class": "crypto",
    "veto_threshold": 0.75,
    "strength": 0.83,
    "event_ids": ["EV-20261130-01"],
    "reason": "geopolitical_escalation"
  }
}
```

- **每资产类别一条信号**（不是每标的一条），`symbol` 取该类锚定标的仅作路由键，`payload.asset_class` 为权威字段；42 的必填字段保持不变。
- 语义：**约束/否决**，不是方向票；50 不得据此新增方向权重（维持"不投独立票"原则，只改变"能否执行"）。
- `risk_exposure_hint` 固定 `block_opposite`，避免与现有仓位建议字段混淆。

### 4.3 22 网关门禁接口

在 `_submit_impl` 中，顺序为：shadow → **event veto** → execution_rights → 13 风控 → 下单。

```text
_event_veto_denied(sig) -> Optional[str]
  条件（全部满足才拦）：
    1. sig.source == "50-nn"
    2. sig.action in OPEN_ACTIONS（open 及其别名；close/reduce/sl/tp 不在内）
    3. veto.state == "active" 且 updated_at 在 300s 内
    4. c = class_of(sig.symbol)；targets 中存在 asset_class == c 的 target
    5. target.direction ∈ {long, short} 且 target.strength >= 0.75
    6. sig.direction 与 target.direction 相反
  命中返回 reason_code="EVENT_VETO_29"，网关 SKIP（executed=false），审计记录 asset_class/strength/event_ids
  未命中或该类别无 target → 放行（这是"不因单条利空停掉全市场"的硬闸门）
  平仓/减仓路径不调用该函数
```

补充：
- fail-open：状态文件不可用 → 放行（不阻断主网络），并打 `degraded` 标记与告警；
- 该检查在 13 之前，避免无谓的定容/风控开销。

### 4.4 平仓意图（复用 `FinalDecisionSignal`）

```json
{
  "signal_id": "29-event-gate|close|BTC-USDT-SWAP|20261130T1055",
  "decision_id": "29veto|BTC-USDT-SWAP|short|EV-20261130-01|20261130",
  "source": "29-event-gate",
  "symbol": "BTC-USDT-SWAP",
  "direction": "neutral",
  "action": "close",
  "pos_side": "short",
  "sz": null,
  "reason": "event_veto_close: 29 方向 long 强度 0.82",
  "payload": {"veto_audit_id": "EG-20261130-105500-0001", "reduce_only": true}
}
```

- `sz=null` 表示全平；实现层优先走 `market_close_short/long`（已存在）。
- 平仓不受 execution_rights 与 13 门禁阻断（`49/SPEC.md:377-384` 已约定）。

---

## 5. 方向强度算法

### 5.0 事件 → 资产类别定向（`event_asset_matrix`）

1. **归一化事件类型**：39 的 `event_type/topic` → canonical（映射见 RESEARCH §3）；39 缺失的类型（fiscal_policy / sanctions / financial_stability）用关键词补。
2. **推断 sub_type / polarity**：关键词表判定（如 加息+增长强 → `hike_growth`；战争+已发生 → `escalation`）；缺失则 `unclassified`。
3. **查矩阵**：`sign(event_type, sub_type, bucket) ∈ {-2..+2}`；矩阵为 **15 canonical × 12 敞口桶**（P0-8a 新增 `policy_support` / `policy_tightening`；10 大类别中 crypto 拆 `crypto_l1l2` / `crypto_l3l4`），完整版见 [RESEARCH §4](./RESEARCH-事件类型与资产类别映射-v0.1.md)，代码中以常量 `EVENT_ASSET_MATRIX` 维护。
4. **个股级事件**（earnings / capital_action / product_tech）只作用于 `symbols` 命中的标的，不进入类别级强度。
5. **作用域判定（`scope` 优先）**：`scope=macro`（或 `symbols` 含 `MACRO`）→ 按矩阵广播到所有 `sign≠0` 的桶；`scope=single` → 只作用命中 symbol；`scope=multi` → 逐 symbol 解析类别。新管线 `hot_news` 已无 `MACRO` 占位（0/50），`scope=macro` 占 27/50，是广播主路径；`MACRO` 仅用于兼容旧归档。
6. **降级**：`unclassified`、单源、未证实、sub_type 缺失 → 只进入"收紧集合"，不产生 `targets`。

矩阵关键行（完整版见 RESEARCH §4）：

| 事件（典型子类型） | us_index | precious_metal | energy | crypto L1/L2 | crypto L3/L4 | rates_credit |
|---|---|---|---|---|---|---|
| geopolitical_conflict(escalation) | −1 | +2 | +2 | −2 | −2 | +2 |
| monetary_policy(easing) | +2 | +2 | +1 | +2 | +2 | +2 |
| monetary_policy(tightening) | −2 | −1 | 0 | −2 | −2 | −2 |
| macro_data(CPI 超预期) | −1 | −1 | 0 | −2 | −2 | −2 |
| trade_policy(escalation) | −2 | +2 | 0/−1 | −2 | −2 | +1 |
| financial_stability(distress) | −2 | +2 | −1 | 0 | 0 | +2 |

**传统金融对齐（2026-11-30 调研结论）**

矩阵方向正确，但当前是**静态 sign**，需按以下顺序补齐（详见 [RESEARCH-传统金融事件驱动与周期波动-v0.1.md](./RESEARCH-传统金融事件驱动与周期波动-v0.1.md) §6–§7）：

1. **事件标签四要素**：`surprise`（预期差）、`credibility`（首次/重复/制度化）、`capacity`（资金量/持续性/后续工具）、`positioning`（持仓拥挤度）。当前只有 importance，无法区分"首次制度化"与"重复喊话"。
2. **regime 条件**：至少 `risk_on/risk_off × easing/tightening`；完整版为增长/通胀/流动性/信用四相位。战争在流动性危机中可能连黄金都被抛售，降息在衰退式与预防式下股债方向相反。
3. **新增 canonical**：`policy_support` / `policy_tightening`，并把 actor（国务院/汇金/证监会/央行）纳入标签。
4. **A 股桶**：新增 `cn_equity`（科创50/创业板/沪深300），否则 11-27 这类政策事件无法被矩阵表达。
5. **政策底 ≠ 市场底**：历史政策底到市场底中位约 58 个交易日（28–134），门禁需有冷却期与 re-entry 规则，禁止把政策事件直接当"市场底"满仓。
6. **波动/联动状态**：`vol_state`（IV/RV/VRP）与 `linkage`（条件相关/beta/breadth/dispersion）进入证据包；指数级事件按 beta 传导，不做无差别广播。

**regime 条件矩阵（P1-8，2026-11-30 已落地）**

`regime_matrix.py` 在静态矩阵之上叠加相位覆盖（`REGIME_OVERRIDES`，整桶替换 sign，后写覆盖先写）：

| regime | 事件 | 覆盖 | 理由 |
|---|---|---|---|
| risk_off | monetary_policy / easing | us_index / us_stock / us_etf → −1 | 衰退式降息：盈利下修压过估值扩张；贵金属/利率债维持 +2 |
| crisis | geopolitical_conflict / escalation | precious_metal → −1 | 流动性危机中去杠杆，黄金也被抛售；energy 维持 +2 |
| crisis | monetary_policy / easing | crypto_l1l2 / crypto_l3l4 → −2 | 危机中的宽松难阻风险资产去杠杆，加密弹性最高 |

`regime_context` 缺失 / `available=false` / `degraded=true` / 标签未知 → **完全回退静态矩阵**（FAIL-OPEN）。`EVENT_GATE_REGIME=1` 时 gate runner 与新闻聚合共用同一 provider；`class_directions` / `resolve_targets` / `NewsEventSource` 的 regime 参数均可选，默认行为不变。

深化调研（2026-11-30，三份并行）：
[事件驱动四维代理](./RESEARCH-事件驱动理论-可计算代理-v0.1.md) · [周期 regime 与三底](./RESEARCH-周期regime与三底leadlag-v0.1.md) · [波动联动与门禁节奏](./RESEARCH-波动联动与门禁节奏-v0.1.md) · 合流与决策清单见 [汇总](./RESEARCH-金融理论深化汇总-v0.1.md)。

### 5.1 新闻轨（`news_event_source`，按类别聚合）

输入：`39/hot_news.json`（主）；`news_digest.json`（回退/长尾）。

对每条新闻 `i` 与资产类别 `c`：

```
w_i    = (importance_i/100) × corroboration_i        # 不含时间项；时间衰减统一由 §5.2 处理
s_i(c) = sign_i(c) / 2                                   # 归一化到 [-1, 1]
S_c    = Σ(w_i × s_i(c)) / Σ(w_i)                        # 类别聚合
heat_c = min(1, Σ(w_i) / HEAT_REF)                       # HEAT_REF 默认 3.0
direction_c = long  if S_c >  +0.15
              short if S_c <  -0.15
              neutral otherwise
S0_c   = |S_c| × heat_c                                  # 脉冲初值，按 §5.2 衰减
```

- `sign_i(c)=0` 的事件对该类别不计权（保证"不因一条利空波及其他类别"）。
- **单次衰减原则**：`S0_c` 取事件首次出现时的聚合强度（不含时间项）；同一 `event_id` 的后续新闻只更新 importance / 印证数，**不重置衰减时钟**，避免 §5.1 与 §5.2 双重衰减。
- **单次计权原则（2026-11-30 调研新增）**：同一新闻只允许在一处计权——以 J1 矩阵先验为准；23 R 向量的反射性分项、29 宏观轨 news 维只能**消费**其输出（如 `news_sentiment_score`），不得再乘一次 importance/corroboration。禁止"矩阵先验 + R 反射性 + news 维"三重计权。
- 个股级事件的 `sign` 只落在命中 symbol 上，类别级 `S_c` 不增加。
- 去噪门槛：`importance ≥ 60`、`corroboration ≥ 0.815`、窗口内（默认 24h）。
- **阈值标定（2026-11-30）**：放宽到单源回放未显示方向优势（BTC 24h 误触发 54.5%–62.5%，可评估样本 8–11），故**生产保持 `corroboration ≥ 0.815`**；影子采集/离线回放用 `importance=70, corroboration=0.5`，训练样本用 `60/0.0`，详见 [CALIBRATION-news-threshold-v0.1.md](./CALIBRATION-news-threshold-v0.1.md)。
- 输出：每类别一条 `targets` 初值（`asset_class / direction / S0 / symbols`）。
- **触发频控**：单资产类别每日最多激活 3 次、全局 10 次；超限后该事件只进入"收紧集合"（禁加仓/提阈值），不产生拦截与平仓。
- 有效期：`expires_at = max(first_seen + 3×half_life_h, now + 6h)`，默认 `half_life_h=24`（ECONOMY：geopolitical 24h / trade 48h / monetary 72h / earnings 24h / crypto 12h / stability 48h）。

### 5.2 时效分层：脉冲轨与宏观轨的交接

新闻轨不是"再加一票"，而是**急性期的脉冲**；宏观轨是趋势级判定。两者按时效连续交接：

**脉冲衰减**（复用 `event_driven_strategy.compute_impulse`）：

```
S_c(t) = S0_c × 0.5 ** (t / half_life_h)      # 每个资产类别独立衰减；half_life_h 缺省 24（news_shock），可配
```

> `t` 为距**最近事件**的时间：同一类别一旦出现新 `event_id`，脉冲重置为 `t=0`（实现比对 `event_ids` 差集；旧状态缺该字段时按累加兼容）。

**三段相位**：

| 相位 | 条件 | 行为 |
|---|---|---|
| acute | S ≥ 0.75 | 新闻轨主导：门禁激活，宏观轨 news 维冻结为中性 0.5（防重复计权） |
| decay | 0.55 ≤ S < 0.75 | 双轨共同：按 `w_shock` 线性交接，门禁保持（滞回） |
| residual | S < 0.55 | 新闻轨退出：残余情绪全量写入 `news_sentiment_score`，交由宏观轨 6 维（news 10%）计算 |

**交接权重**：

```
w_shock      = clip((S_c - 0.55) / (0.75 - 0.55), 0, 1)
news_score   = (S_c + 1) / 2                             # 映射到 [0,1]，0.5 中性
news_dim     = 0.5 + (news_score - 0.5) × (1 - w_shock)
```

- `w_shock=1` → 宏观 news 维 = 0.5（不重复计权）；
- `w_shock=0` → 宏观 news 维 = 完整新闻情绪（趋势级吸收）；
- 其余 5 维权重保持不变（不重归一），因为 news 维并未移除，只被交接权重调制。

### 5.2.1 宏观轨取值

- composite 沿用现有 6 维权重，仅把 news 维替换为上式 `news_dim`；
- `direction = long if composite ≥ 0.60；short if composite ≤ 0.40；else neutral`；
- `strength = |composite - 0.5| × 2 × data_quality`；
- 事件窗口过期 / 四选一不激活 → `available=false, strength=0`（此时新闻轨仍独立可用）。

> 注：为不破坏既有契约，新增 `evaluate_gate_view(kline_data, handoff_weight)`——内部调用 `evaluate()` 后仅替换 news 维并重算 composite；原 `evaluate()` 行为不变，23 的消费与既有测试不受影响。

### 5.3 融合与滞回状态机

> **口径（REVIEW P2-1）**：本节只描述「宏观轨 + 新闻轨」的**预融合**；资产类别级的最终融合以 §5.6 三方（矩阵 / 统计 / LLM）为准。

融合输入（**每个资产类别 c 独立计算**）：`S_news(c)` 取 §5.1 的脉冲强度 `S_c(t)`（随相位衰减），`S_macro(c)` 取 §5.2.1（其 news 维已被 `w_shock(c)` 调制，不构成重复计权）：

```
if 两轨同向:
    S = clip(1 - (1-S_macro) * (1-S_news) + 0.05, 0, 1)     # 概率式合并 + 一致奖励
elif 仅一轨可用:
    S = 该轨强度
elif 两轨反向:
    S = max(S_macro, S_news) * 0.80                          # 分歧惩罚
    若两者均 ≥ 0.75 → state = conflict，direction = neutral（不动作）
```

状态机（`direction_strength`）：

```
inactive --(S ≥ 0.75 且方向非中性)--> active(direction=d, since=now)
active   --(方向不变 且 S ≥ 0.55)--> active
active   --(S < 0.55 或 方向翻转 或 now-since > 6h)--> inactive
```

附加约束：
- 最短保持 `MIN_HOLD = 30min`（防抖，期间不因瞬时回落退出）；
- 单次激活最长 `MAX_HOLD = 6h`，到期强制复评（防"永久熔断"）；
- 平仓冷却：同一 symbol + 同一 `event_id` 平仓后 `COOLDOWN = 2h` 内不重复平仓。

### 5.4 参数表（全部可配，默认值）

| 参数 | 默认 | 说明 |
|---|---|---|
| `GATE_ON` / `GATE_OFF` | 0.75 / 0.55 | 滞回阈值 |
| `PULSE_HALF_LIFE_H` | 24 | 新闻脉冲半衰期；宏观事件沿用 `EVENT_IMPULSE_TAU`（e-folding，非半衰期） |
| `HANDOFF_BAND` | 0.55–0.75 | 交接区间，`w_shock` 在此区间线性变化 |
| `CLASS_EPS` | 0.15 | 类别方向死区（`|S_c|` 低于此值判 neutral） |
| `SIGN_SCALE` | 2 | 矩阵符号归一化分母 |
| `TIGHTEN_ONLY` | true | 未证实/未分类事件只收紧、不产生 targets |
| `RATE_LIMIT_CLASS` | 3/日 | 单资产类别每日最多激活（拦截/平仓）次数 |
| `RATE_LIMIT_GLOBAL` | 10/日 | 全局每日最多激活次数；超限后只收紧不拦不平 |

### 5.5 统计证据包（`event_evidence_pack`，调用 54 层）

统一入口：`l1agg.capabilities.stats.run_capability(capability_id, **kwargs)`（`54-L1架构能力聚合层/l1agg/capabilities/stats.py:6429`），能力清单见 `capability_manifest.yaml`（94 项）。

对每个受影响类别（矩阵 `sign≠0`）取四组证据，每条带 `evidence_id / capability_id / value / as_of / sample_n`：

| 组 | 能力 | 用途 |
|---|---|---|
| 事件研究 | D-E04 `event_study` / D-G23 `event_car_significance` | 同类事件历史 CAR 路径与显著性 |
| 周期状态 | D-A05 `zscore` / D-A04 `percentile_rank` / D-A07 `drawdown` / D-J05 `cycle_spectrum` | 当前周期与风险位置 |
| 条件前瞻 | D-E02 `percentile_forward` / D-E01 `conditional_return` | 当前状态下的前瞻收益分布 |
| 跨资产 | D-E17 `class_board` / D-A11 `rolling_correlation` / D-A12 `lead_lag` / D-G04 `dispersion_breadth` | 联动结构、领先滞后、横截面强弱 |

约束：
- `as_of ≤ 事件处理时点`，**禁止未来数据**；回放按事件时间切分；
- 样本不足（54 的 `min_n`）→ 该证据标 `degraded`；缺关键证据的类别不产生 target；
- 单包 ≤2500 token；图表用 T2/T3 结构化 JSON（`visual.py` / `aggregate.py`），不传 PNG；
- 详细设计见 [RESEARCH-统计镜像与大模型推理方案-v0.1.md](./RESEARCH-统计镜像与大模型推理方案-v0.1.md)。

### 5.6 LLM 受约束推理与三方融合（`event_llm_reasoner` + `stat_baseline`）

**触发范围**：仅宏观事件（geopolitical / monetary / trade / sanctions / fiscal / financial_stability）且 `importance ≥ 70` 且 `source_count ≥ 2`；温度 0、模型版本固定、超时 30s、每日上限 50 次、按 `event_hash + pack_hash` 缓存。

**输出契约**（严格 JSON，每类别一项）：

```json
{"per_class":[{"asset_class":"crypto","direction":"short","strength":0.78,"confidence":0.72,
  "evidence_ids":["EV-...:A05","EV-...:E04"],"counter_evidence_ids":["EV-...:E17"],
  "regime_note":"...","abstain":false,"abstain_reason":""}],"global_note":"..."}
```

**校验**（任一失败 → 降级）：JSON schema；`evidence_ids ≥2` 且均存在于证据包；引用数值与提示词一致；`abstain=true` 不得带方向。

**统计基线**（`stat_baseline`，不依赖 LLM）：

```
stat_score = 0.5·tanh(CAR_t/2)·sign(hist_CAR) + 0.3·(pct_forward_5d-0.5)·2 + 0.2·(-zscore_20d/2)
```

**三方融合**（每类别）：

```
S = clip(0.40·S_matrix + 0.40·S_stat + 0.20·S_llm, -1, 1)
LLM 与基线符号冲突且 |S_llm - S_stat| > 0.25 → LLM 权重置 0
LLM abstain / 校验失败 / 超时 → S = 0.5·S_matrix + 0.5·S_stat
LLM 对最终值的影响限制在 S_stat ± 0.20 内
一致 +0.05（上限 1）；双方均 ≥0.75 且方向相反 → conflict（不拦不平）
```

融合结果再叠加 §5.1 的 `heat` 与 §5.2 的脉冲衰减，写入 `targets[]`。

**准入**：近 90 天宏观事件回放三组对照——A=矩阵先验、B=矩阵+统计基线、C=B+LLM；C 相对 B 的 Brier 改善 ≥5% 且误平成本不升，LLM 才允许参与 live；否则仅保留解释与审计角色。

**首次回放结论**（2025-08-18→2025-11-15，2203 样本）：B 相对 A 的 Brier 改善 25.9%，但历史无 LLM 输出使 C≡B（gain=0）→ `llm_live_allowed=False`，LLM 维持解释/审计角色；详见 §9 P1-7。

**技术指标 timing/vol gate 与权重先验（P1-9）**

技术指标**不产生方向票、不写入 targets**，只输出执行节奏 advisory：

| 输出 | 规则 | 作用 |
|---|---|---|
| `vol_regime` / `size_mult` | ATR 分位 ≤0.30 low / ≥0.70 high(×0.7) / ≥0.90 extreme(×0.5) | 高波动收紧执行（不改 sign） |
| `chase` | 事件方向与动量同向且 `momentum_z ≥ 2` 或 `|dist_to_ma| ≥ 3%` → `delay` | 追高抑制（仅提示） |
| 缺失/异常 | `available=false / degraded=true` 或 normal/allow/1.0 | FAIL-OPEN |

- 数据来源：54 证据（`zscore`/`drawdown`/`percentile_rank`）优先，本地 K 线纯函数兜底（ATR/RV/动量/距均线/回撤，无第三方依赖），都不可用则降级。
- 接线：`EventGateRunner(tech_provider=...)`，结果只写 `components["timing_vol"]` 供审计；`EVENT_GATE_TIMING=1` 才注入默认 provider，实际分批/限额留给 P1-11。
- 权重先验：`direction_fusion` 的 0.4/0.4/0.2 与 `stat_baseline` 的 0.5/0.3/0.2 均降为可覆盖先验。`weight_calibration` 按时间滚动拟合 → `w=(1−λ)ŵ+λ·w_prior`（λ=0.15）→ 边界裁剪 → 样本外 Brier 改善 ≥5% 才接受；样本 <200 原样返回先验。
- 产物：`scripts/calibrate_weights.py` → `runtime/weight_prior.json`；`fuse(..., weights=...)` / `compute_stat_score(..., weights=...)` 默认行为不变。
- 首次校准实跑（P1-7 的 2203 样本，holdout 441）：Brier **0.340008 → 0.306709**（gain **9.79%**）→ accepted；融合权重 `matrix 0.23 / stat 0.57 / llm 0.20`；stat 内部因无组件级样本保持先验（不造数据）。

**vol_state / linkage 与门禁节奏（P1-11）**

- 证据包新增 `vol_linkage` 组，注册 **D-G09**（波动率目标，value 取 `scale = target/realized`）；联动复用已有 `cross_asset` 组（D-A11 ρ、D-G04 breadth/dispersion）。
- `vol_linkage.py` 输出节奏，不改方向：

| 输入 | 规则 | 输出 |
|---|---|---|
| D-G09 `scale` | ≥1.25 low / ≥0.80 normal / ≥0.50 high / <0.50 extreme | `vol_level` |
| `vol_level` | high → 单轮 3、size 0.7；extreme → 单轮 2、size 0.5 | `close_batch_max` / `size_mult` |
| D-A11 `ρ` | \|ρ\| < 0.20 或缺失 | `close_allowed=false`、`tighten_only=true` |

- 接线：`EventGateRunner(rhythm_provider=...)` 只写 `components["vol_linkage"]` 与顶层 `execution_hint`；22 `EventVetoCloseExecutor` 读取 hint，`tighten_only` 时整轮跳过平仓，`close_batch_max` 只收紧不放大 `max_batch`；任一环节缺失均 FAIL-OPEN。
| `NEWS_WINDOW_H` | 24 | 新闻聚合窗口 |
| `NEWS_MIN_IMPORTANCE` | 60 | 单条新闻门槛 |
| `NEWS_MIN_CORROBORATION` | 0.815 | ≥2 源印证 |
| `NEWS_DIR_EPS` | 0.15 | 方向判定死区 |
| `HEAT_REF` | 3.0 | 热度归一参考量 |
| `MIN_HOLD` / `MAX_HOLD` | 30min / 6h | 状态保持边界 |
| `COOLDOWN` | 2h | 同事件平仓冷却 |
| `STATE_TTL` | 300s | 消费方最大容忍陈旧 |
| `CLOSE_BATCH_MAX` | 5 | 单轮最多平仓标的数 |

### 5.7 专属轻量模型（`light_model` + `model_trainer`）

- **目标**：把"证据包 → 每类别方向/强度"学成参数化模型，推理期不依赖 LLM。
- **路线**：M0 矩阵+统计基线（无 ML）→ **M1 LightGBM + 等渗校准（首发）** → M2 <2M 时序编码器 → M3 LLM 教师蒸馏；M4 小 LLM LoRA 仅在具备 GPU 时评估（当前云端 CPU-only，默认不做）。
- **特征**：事件 one-hot（type/sub_type）、54 指标（z/分位/CAR 与 t 值/前瞻分位/周期相位/相关/宽度/动量/波动/回撤）、类别 one-hot、regime 标签。当前落地 30 维：12 基础（矩阵/统计/z/类别编码/vol20/mom20/ma_dist/dd60/xs_dispersion）+ 3 事件强度（`event_importance`/`event_is_important`/`event_surprise`，surprise 暂无 actual/expected 源按 0 占位）+ 8 项 54 证据（`ev_zscore`/`ev_percentile`/`ev_drawdown`/`ev_cycle_power`/`ev_car`/`ev_cond_pct`/`ev_vol_scale`/`ev_usable_n`，见 `event_driven/evidence_features.py`）+ 7 维跨资产证据。证据序列先按日取最后收盘并截最近 420 根，严格 `as_of`，缺失取 0。
- **标签**：4h/24h 前瞻收益符号（方向）、MFE/MAE 与是否触发 SL（风险）、"29 拦截/平仓 vs 不动作"的反事实损益（动作价值，用 23 回测跑两遍生成）。
- **样本**：历史新闻回放 + 证据包（严格 `as_of`）+ K 线前瞻 → `ml_data/event_samples.jsonl`。当前实盘样本≈0，首发必须靠回放造样本。
- **训练**：purged walk-forward + embargo ≥5 交易日；regime 分层；代价敏感加权；等渗/温度校准；按事件时间切分，禁止泄漏。
- **服务**：29 进程内懒加载（复用 `14/lib/phase_d_gateway.py:194-254` 模式），推理 <10ms；模型缺失/损坏 → 回退统计基线；产物 `models/event_model_vN.*` + `model_manifest.json`（版本/特征/指标/数据窗口/git commit）。
- **准入（双门禁）**：M1 相对 M0 的 Brier 改善 ≥5% + 赢过常数基准率 + 命中率 >55%（Brier 门禁）**与** veto 经济门禁（模型拦截 n≥30、命中 ≥55% 且高于规则、误拦 ≤45%、扣成本净收益 >0；**并须尾部连续 2 个时间块各自达标**，2026-12-23 增补（初版 3 块，同日下调为 2）；平仓档 n≥10 才参与）同时通过才可 shadow；shadow 30 天达标才 live；每周离线重训，人工审核后切换。
- **预注册挑战者**：`logreg_l1` 固定挑战者只与 LightGBM baseline 在 valid Brier 比较并写入重训报告，test 只记录一次、不参与选型；模型族对照未发现可稳定跑赢常数基准率的替代族，LightGBM 保留为基线。
- **样本门槛**：有标签事件 <500 → 不训练 M1，保持 M0；500–2000 → 强正则并按「≥33 事件/特征」控制特征数（1244 事件 → ≤37 维，当前 20 维满足）；>2000 → 再评估 M2。
- 详细依据见 [RESEARCH-专属轻量模型与训练闭环-v0.1.md](./RESEARCH-专属轻量模型与训练闭环-v0.1.md)。

### 5.8 历史周期相似度调节器（`history_regulator`，2026-12-09 新增）

#### 5.8.1 问题背景

现有旧门禁 `DirectionStrength` 的融合强度（新闻轨 + 宏观轨 + 脉冲衰减 + regime 调制）**未考虑历史周期经验的可信度**——当 analog 历史响应高度一致（`hit_rate` 高、历史邻居特征接近当前事件 `distance` 低）时，信号应被更强地信任；反之历史样本稀疏或分布分歧大时，信号应被自动减弱。

融合门禁（v2）独立产出 veto，但 `open_threshold=0.75` 与校准 hit_rate 不在同一尺度，导致 6/6 信号卡壳。**不修复融合门禁阈值尺度问题**（另案处理），改为把 analog 的历史经验信号作为旧门禁 DirectionStrength 的**强度乘数调节器**——乘在旧门禁 strength 上，阈值语义不被破坏，且 FAIL-OPEN 友好。

#### 5.8.2 设计原则

| 原则 | 说明 |
|---|---|
| **调节器不决定方向，只调节强度** | 方向由现有 DirectionStrength 链（矩阵+新闻+宏观+regime）决定，历史经验只放大或缩小该方向的强度 |
| **FAIL-OPEN 为 1.0** | analog 返回值中任一信号缺失 / degraded / 样本不足时，调节器退化为 1.0，旧门禁行为完全不变 |
| **上限保护** | 综合乘数 `clamp(..., 0.5, 1.5)`——不超过 ±50% 调节幅度，避免极端历史样本扭曲门禁 |
| **只改旧门禁链** | 本次不触碰融合门禁 VetoState schema / `fusion_veto_projection` / 22 消费契约 |
| **复用现有 analog_forecast** | 不新增历史检索逻辑，直接消费 `analog_forecast()` 返回的 `hit_rate` / `n_eff` / `neighbors[].distance` |

#### 5.8.3 调节器信号来源（analog_forecast 返回值）

| 信号 | analog 返回字段 | 类型 | 含义 | 公式 |
|---|---|---|---|---|
| 历史方向一致率 | `hit_rate` | float ∈ [0,1] | k=12 邻居中方向与历史中位数一致的加权比例 | `mul_hit = 0.7 + 0.6 × hit_rate`（范围 0.7 ~ 1.3） |
| 有效独立样本数 | `n_eff` | float ≥ 0 | k 邻居按距离加权后的有效独立样本数 | `mul_neff = clip(n_eff / 8, 0.5, 1.2)` |
| 平均加权距离 | `neighbors[].distance` | float ∈ [0,1] | 当前事件特征与历史邻居的平均加权 L1 距离（归一化，0=完全相同，1=完全不同）；若 analog baseline="unconditional" 则 distance=None → 不参与调节 | `mul_dist = clip(1.0 - distance_mean, 0.5, 1.1)` |

综合乘数：

```
mul_history = clip(mul_hit × mul_neff × mul_dist, 0.5, 1.5)
```

**旧门禁方向强度合成新增一步**（在 DirectionStrength.fuse() 之后、脉冲衰减之前）：

```
strength_adjusted = clip(fused_strength × mul_history, 0.0, 1.0)
```

#### 5.8.4 FAIL-OPEN 降级表

| analog 状态 | 降级行为 |
|---|---|
| `availability="none"` 或返回 None | `mul_history = 1.0`（完全不调节） |
| `baseline="unconditional"`（样本不足，退化为无条件分布） | `mul_dist = 1.0`（无 distance 信息，只用 hit_rate × n_eff） |
| `hit_rate is None` 或 `n_eff is None` | 缺失项按 1.0 处理 |
| `degraded` 含 "low_n" / "no_data" | 整体 `mul_history` 上限降为 1.2（仍可减弱，但加强保守） |
| analog_forecast 抛异常 | 捕获 → `mul_history = 1.0`，记审计 |

#### 5.8.5 实现契约

**新模块**：`event_driven/history_regulator.py`

```python
def regulate_strength(
    base_strength: float,
    analog_result: Mapping[str, Any] | None,
    *,
    hit_rate_range: tuple[float, float] = (0.7, 1.3),      # mul_hit 范围
    neff_scale: float = 8.0,                                # n_eff / neff_scale
    neff_range: tuple[float, float] = (0.5, 1.2),          # mul_neff 范围
    dist_range: tuple[float, float] = (0.5, 1.1),          # mul_dist 范围
    overall_range: tuple[float, float] = (0.5, 1.5),       # 综合乘数范围
) -> dict[str, Any]:
    """纯函数：base_strength 乘 analog 历史经验调节系数。

    返回字典：
      adjusted_strength: float ∈ [0,1]
      multiplier: float ∈ overall_range（或 1.0 当 FAIL-OPEN）
      factors: dict[str, float]（各分量乘数，审计用）
      degraded: bool（是否发生 FAIL-OPEN 降级）
      reason: str（降级原因或 "ok"）
    """
```

**DirectionStrength 集成**：`DirectionStrength(history_provider=callable)`（构造注入），签名 `history_provider(asset_class, event_type) -> dict | None`；`evaluate(..., history_event_types={bucket: event_type})` 仅用于查表、不影响半衰期。provider 缺失 → 退化到当前行为。

**run.py gate 接线**：在 `cmd_gate()` 组装管线时，若 `EVENT_GATE_HISTORY=1`，从 nightly `runtime/cycle_forecasts.json` 构建 `(event_type,bucket)→analog` 查表 provider（`history_regulator_source`）注入 EventGateRunner；`EVENT_GATE_HISTORY_INDEX` / `EVENT_GATE_HISTORY_LOG` 可覆盖路径。默认关。

#### 5.8.6 审计与可观测性

每次 VetoState 更新新增字段：

```json
{
  "components": {
    "history_regulator": {
      "enabled": true,
      "multiplier": 1.12,
      "factors": {"hit_rate": 1.10, "n_eff": 1.02, "distance": 0.99},
      "base_strength": 0.78,
      "adjusted_strength": 0.87,
      "degraded": false,
      "reason": "ok"
    }
  }
}
```

当 `history_provider` 未启用（`EVENT_GATE_HISTORY=0` 或 analog 缺失），不写 `history_regulator` 键，VetoState schema 完全向后兼容。

#### 5.8.7 风险与缓解

| 风险 | 缓解 |
|---|---|
| 乘数方向搞反（该强的变弱） | 综合乘数上限 1.5×，下限 0.5×，极端场景受控；测试对已知场景做断言 |
| analog 历史样本稀疏时调节器抖动 | `n_eff` 自动捕获稀疏性 → `mul_neff` 自动降低调节强度 |
| pre-event 事前阶段 analog 样本不足（release_at 必须早于 as_of） | 事前 analog 本来就退化为无条件分布，hit_rate 低 → 调节器自动弱化为 0.7×，不会瞎加强 |
| analog 特征缺失（pm_implied_bps 等） | analog 已有 degraded 标记 → 调节器上限降为 1.2×；同时 distance 缺失 → mul_dist=1.0 |
| 与 regime_context 调制乘数叠加 | 综合乘数整体上限 1.5×，两者叠加不会超合理范围 |
| 与融合门禁 VetoState 语义混淆 | 本次只改旧门禁 DirectionStrength 链，不改融合门禁 VetoState schema；两条链各自独立 |

#### 5.8.8 验收标准

1. `history_regulator.py` 单元测试：regulate_strength 在 analog 正常 / degraded / None / 异常四种情况下行为正确，乘数范围合规
2. DirectionStrength 集成测试：history_provider 缺失时行为不变（零回归），启用时乘数正确应用
3. 全量 pytest 回归 0 failed
4. 云端 nightly 加 `--gate-mode live` 与不加的 VetoState 只在 `strength` 值和 `components.history_regulator` 字段上有差异，其他字段一致

#### 5.8.9 落地记录（2026-12-09）

| 层 | 文件 | 说明 |
|---|---|---|
| 纯函数 | `event_driven/history_regulator.py` | `regulate_strength(base, analog)`；hit_rate/n_eff/distance 三因子；综合乘数 clamp [0.5,1.5]；仅 `low_n/no_data` 触发降级上限 1.2，`pm_missing` 等单维缺失不误报 |
| 输入源 | `event_driven/history_regulator_source.py` | 读 `cycle_forecasts.json` → `(event_type,bucket)` 索引；`monetary_policy→fomc`、`macro_data→cpi` 别名；未命中 FAIL-OPEN |
| 强度链 | `event_driven/direction_strength.py` | `DirectionStrength(history_provider=...)`；`evaluate(..., history_event_types=...)`；`FusedClass.history_multiplier/history_regulator`；`GateEvaluation.all_classes` |
| 门禁/台账 | `event_driven/event_gate_runner.py` | `components.history_regulator`（enabled/by_bucket/applied/degraded）；每 tick 逐桶追加 `runtime/history_regulator_log.jsonl`（案例台账，复盘用） |
| 接线 | `run.py` | `EVENT_GATE_HISTORY=1` 启用；`EVENT_GATE_HISTORY_INDEX` / `EVENT_GATE_HISTORY_LOG` 可覆盖；默认关，行为不变 |
| 监控 | `scripts/build_event_cycle_health.py` | 5 类异常：`all_degraded` / `multiplier_stuck` / `log_stale` / `failopen_ratio_high`（最近 20 条 FAIL-OPEN 占比 >80%）/ `no_data`（VetoState 已启用但台账为空）；计数 `rows/degraded/failopen` |
| 日报推送 | `15-监控告警系统/scripts/fusion_daily_review.py` | 消费 health.anomalies 渲染「节点健康」；**异常摘要置顶**（标题后一行）避免 3000 字推送截断；经 `dreambuddy-fusion-review.service --push` 推飞书 |
| 复盘/进化 | `scripts/build_history_regulator_report.py` | 读台账 + 成熟案例 → `history_regulator_report.json/.md`（各桶/各事件乘数分布、最近应用复盘、反思闭环说明）；nightly 第 15 步 |
| 测试 | `tests/test_history_regulator*.py` | 单元 14 + 集成 11，共 25；全量 1905 passed / 0 failed |

**启用方式**：云端 drop-in 追加 `Environment=EVENT_GATE_HISTORY=1`（建议先 shadow 观察 `history_regulator_log.jsonl` 与 health 无异常后再评估 live）。

---

## 6. 平仓执行

### 6.0 优先级与排序

| 优先级 | 动作 | 说明 |
|---|---|---|
| 100 | **29 事件平仓** | reduce-only 市价；触发时先撤销同标的同方向 SL/TP 挂单，避免重复成交 |
| 80 | 硬止损 | 原有 SL |
| 50 | 止盈 | 原有 TP |

排序规则（同一轮内）：
1. 按 `|S_c| × 名义敞口` 降序；
2. 加密类按 `L4_meme → L3_growth → L2_major → L1_anchor`；
3. 单轮最多 5 个标的，60s 一轮，剩余排队；
4. 29 只平不反手；**与类别目标同向的持仓一律保留**（如战争时保留黄金多单，只平加密多单）。

1. **枚举**：`PositionLedger.list_domain_positions(include_closed=False)`（`22/position_ledger.py:1316`）取 `qty > 0` 的域持仓；按 `domain`/`source` 过滤出 **50-NN 受管持仓**（11 为模拟盘无真实持仓、23 域不在范围，二者均不参与平仓）。若 `domain/source` 缺失，回退用 50 注册表标的清单匹配并标 `source_inferred`。
2. **筛选**：`c = class_of(symbol)`；仅当 `targets[c].direction` 与 `position.direction` 相反且 `targets[c].strength ≥ 0.75` 时平仓；类别无 target 或方向相同 → 保留。
3. **构造**：每标的生成一条 `action=close` 决策（§4.4），`decision_id` 含 `symbol|pos_side|event_id|date`，保证幂等。
4. **提交**：`TradeExecutionGateway.submit()`；平仓不受 execution_rights/13 门禁阻断。
5. **限流**：单轮最多 `CLOSE_BATCH_MAX=5`，超出排队下一轮（60s）。
6. **失败**：重试 1 次（间隔 3s），仍失败 → 落审计 + 飞书告警，不阻塞其他标的。
7. **审计**：每次平仓记录 `veto_audit_id / position_before / order_result / latency_ms`。
8. **留痕与评估**：每次平仓另写 `runtime/event_gate_closes.jsonl`，字段包含
   `ts / symbol / pos_side / qty / entry_px / close_px / event_id / veto_strength / component / reason / audit_id`，
   并预留 `px_1h_later / px_4h_later / px_24h_later / would_be_pnl` 由离线评估任务回填，
   用于上线后回答"这次平仓是否躲过了回撤/是否误平"。该文件只追加不修改（回填字段除外），作为 29 域效果评估的数据底座。
9. **与 SL/TP 的竞态处理**（P0 必做）：
   - 提交前：若交易所侧存在同标的同方向的 SL/TP 挂单，先撤销（拿不到订单号则跳过并记录）；
   - 提交时：必须 `reduceOnly=true`，`sz` 以提交瞬间账本 `qty` 为准（`sz=null` 由执行器补全）；
   - 提交后：重新查询持仓；若已被 SL 平掉（qty=0）→ 记 `closed_by_sl` 并跳过，不重复下单；
   - 幂等键：`position_id + event_id`；同一持仓 5 分钟内至多一条平仓单，重复请求直接返回已有 `decision_id`。

---

## 7. 安全与治理

### 7.1 开仓权封禁

- `EventDrivenTrader.ALLOW_OPEN = False`；`_open_position` 直接 raise/return（保留读路径）；
- 29 `run.py trader` 子命令下线或标注 deprecated；
- 新增测试：`test_no_open_path` 遍历 29 公共 API，断言不存在可产生 `action=open` 的出口。

### 7.2 灰度

| 阶段 | mode | 行为 |
|---|---|---|
| S0 | shadow | 只算、只写状态、只审计；不拦、不平 |
| S1 | shadow + 回放 | 用近 30 天新闻 + 持仓回放，统计"会否决多少单/会平多少仓/事后是否正确" |
| S2 | live（仅否决） | 开启 22 拦截，关闭自动平仓 |
| S3 | live（否决 + 平仓） | 全量 |

S1 回放结论必须人工评审后才可进 S2。

### 7.3 失效策略

- **失效策略（FAIL-OPEN + 30min 保持）**：状态缺失/过期/解析失败时，若过去 30 分钟内曾 `active`，则**维持最后方向与 targets 30 分钟**（继续拦反向开仓、继续平已识别的逆向持仓），到期或状态恢复后按新状态执行；标记 `degraded=true` 并 15 告警 P1。若 30 分钟内从未 active，则直接放行。
  理由：避免 29 恰好激活后自身故障导致反向持仓裸奔，同时不长期拖住主网络。
- 例外：若 `mode=live` 且连续 3 轮评估异常 → 自动降级为 shadow 并告警（防"假门禁"）。

### 7.4 监控与告警（15）

```yaml
- name: event_veto_state
  path: 29-事件驱动策略系统/runtime/event_veto_state.json
  timestamp_field: updated_at
  ttl_seconds: 300
  severity: P1
- name: event_gate_audit
  path: 29-事件驱动策略系统/runtime/event_gate_audit.jsonl
  timestamp_field: ts
  ttl_seconds: 3600
  severity: P2
- name: event_gate_closes
  path: 29-事件驱动策略系统/runtime/event_gate_closes.jsonl
  timestamp_field: ts
  ttl_seconds: 86400
  severity: P2
```

事件通知：state 由 inactive→active、active 内首次升入平仓档（strength ≥ close）、或发生平仓时，推飞书；内容含触发原因、方向/强度、阈值、类别/赛道目标、**触发该方向的关键新闻（真实标题/重要度/方向，最多 3 条）**、M1 影子概率与 would_block/would_close、审计 ID。**影子模式默认也发**（标题含「影子预警·未执行」，明确未拦截/未平仓，仅供人工参考；`EVENT_GATE_SHADOW_NOTIFY=0` 可关）。

### 7.5 kill-switch

- `29_EVENT_GATE_KILL=1`（env）或 `runtime/EVENT_GATE_KILL` 文件存在 → 立即 `inactive`，只审计。
- 22 侧读取同一开关，双保险。

### 7.6 11 域下单加固

- 启动校验（两条同时满足才允许实盘）：`okx_client` 为实盘客户端时，必须显式 `--execution-authority evolution_only` **且** `EXECUTION_RIGHTS_ENFORCE=1`；否则拒绝启动（默认 `None` 会被解释为 all，必须禁止）。
- 单测：默认构造必须为 `OKXSimulatedClient`；`_execution_authority_permits` 对 `bdsm/bcrm2/event_driven/...` 等非 evolution 标签返回 False。
- 不在本 SPEC 中改造 11 的交易逻辑，只加"防未来换实盘失守"的护栏；23 域明确不动。

---

## 8. 前置依赖与现存断点

| 项 | 现状 | 对本 SPEC 的影响 |
|---|---|---|
| 云端 `datacenter-scheduler.service` | 2026-11-28 02:58 起 `failed(timeout)` | 宏观轨不可用；**news 轨可独立工作，故 P0 可先上** |
| 宏观日历表 | `fomc_calendar=0`、`econ_calendar=[]`，仅 fedwatch 有 11-27 数据 | 宏观轨长期 `available=false`，门禁实际由新闻轨驱动 |
| 状态文件读写路径分叉 | 写入 `23/runtime`，`11/data_server_fixed.py:2097` 仍读 `11/data` | 与本 SPEC 不冲突（门禁读 29 自有 runtime）；建议同批修正，避免面板误读 |
| 本地无 PG、无 data_center.db | `resolve_pg_dsn()` 返回空 | 本地只能用 mock/回放验证，联调必须在云端 |
| 11 域下单能力 | 模拟客户端 + `evolution_only` 白名单（§2.5） | 不产生真实成交；本期只加启动护栏，不改交易逻辑 |
| 23 域 | entry23/exit23 独立链路 | 不受本 SPEC 影响，不做任何改动 |

---

## 9. 实施计划（TDD）

### P0 — 新闻轨 + 状态机 + 影子（可独立上线）

| # | 任务 | 状态 | 测试（先 RED） |
|---|---|---|---|
| P0-0 | `event_asset_matrix.py`：canonical 映射 + sub_type 关键词 + **15 canonical × 12 桶**矩阵（P0-8a 扩 policy 两行；G-03 扩 cn_equity） | ✅ 已落地 | 地缘升级→crypto −/gold +/energy +；降息→crypto +/DXY −；CPI 超预期→crypto −；个股事件不外溢；unclassified 只收紧 |
| P0-1 | `news_event_source.py` + `news_writeback.py`：读 hot_news，按类别聚合方向/脉冲强度，并回写 `news_sentiment_score`；按 `event_id` 单次计权 | ✅ 已落地 | 构造 3 条新闻 → 断言各类别 direction/strength；`sign=0` 类别不受影响；MACRO 广播；空数据 → 无 targets；回写值 ∈ [0,1] |
| P0-2 | `direction_strength.py`：双轨融合 + 脉冲衰减 + 交接 + 0.75/0.55 滞回 | ✅ 已落地（`direction_strength.py` 独立模块：融合/衰减/滞回/MIN_HOLD/MAX_HOLD；宏观轨融合待 P1；脉冲按 `event_ids` 刷新） | 同向合并、反向惩罚、阈值边界 0.749/0.750、最短保持、6h 复评、`S(24h)=S0/2`、`w_shock` 边界、residual 时宏观 news 维吃满情绪、新事件刷新脉冲 |
| P0-3 | `event_gate_runner.py`：原子写 VetoState + 42 发布适配 + 平仓意图生成（只生成不提交） | ✅ 已落地（42 发布已落地：`event_signal_publisher` 于 2026-12-02 接入 `run.py gate`，每轮把 VetoState 投影为逐标的 `event_signal.v1` 写 `runtime/event_signal_state.json`；平仓意图生成由 `close_intent.py` + 22 执行器接线；激活通知 `notifier` 已接 `run.py gate`） | 状态 schema 校验；半截 JSON 容错；过期判断 |
| P0-4 | 29 开仓封禁 | ✅ 已落地（`EventDrivenTrader.ALLOW_OPEN=False`、`_open_position` 抛 `PermissionError`、`run.py` 无 trader 子命令；`tests/test_no_open_path.py` 3 例） | 断言无 open 出口；`run.py trader` 不再可开仓 |
| P0-5 | shadow 回放 | ✅ 已落地（`scripts/shadow_replay.py`：近 N 天新闻回放 → 否决/平仓/事后正确率 + gate 信号准确率 → `runtime/shadow_replay.json` + `SHADOW-REPLAY.md`；本地新闻仅覆盖 10 天，需云端更长历史复核） | 近 30 天新闻回放报告：否决单数/平仓数/事后正确率 |
| P0-6 | 11 域下单加固（§2.5 已核查，补断言） | ✅ 已落地（`11-易经推理系统/scripts/memory_l4/polling_trader.py` 启动守卫：实盘客户端未授权拒绝启动；`tests/test_p0_6_startup_guard.py` 5 例） | 默认模拟客户端；非 evolution 标签下单被拒 |
| P0-7 | `event_evidence_pack.py`：调 54 层组装四组证据 | ✅ 已落地（`event_driven/event_evidence_pack.py`：可注入 loader/runner、`as_of` 钳制、degraded 标注、token 预算裁剪、落盘留痕） | 证据可回溯、`as_of` 无未来、样本不足标 degraded、token 上限 |
| P0-8 | 传统金融对齐（美股优先，**P0-8a 已完成**）：`policy_support`/`policy_tightening` canonical + `actor/surprise/credibility/capacity` 标签（`event_tag.py`）+ 新闻单次计权校验；`us_index/us_stock/us_etf` 政策事件映射 + 回测 | ✅ 已落地（回测 `insufficient_sample`：policy 归档仅 2 条，见数据缺口注记；**G-01 已把四维接入 `news_event_source`→`event_gate_runner`→`close_intent`**：缺 actor/低可信度只收紧、不放行平仓；**G-02 已补全 39 `tags.actor` 与 sanctions/financial_stability 叶子，29 只读兼容**；**G-04 已接政策冷却钟（10/60 交易日，`EVENT_POLICY_CLOCK=0` 可关）**） | 美股桶可映射；政策事件区分首次/重复；同一新闻只计一次；缺字段降级为收紧；`cn_equity` 移至 P1 |
| P1-6 | `stat_baseline` + `event_llm_reasoner` + 三方融合 | ✅ 已落地（`stat_baseline.py` 固定公式；`event_llm_reasoner.py` 触发范围/三重校验/超时/50 次限额/缓存；`direction_fusion.py` 0.4/0.4/0.2 融合 + 冲突置零 + ±0.20 限幅 + 一致加成）。**LLM 当前仅审计角色**，待 P1-7 回放达标才允许参与 live | schema/引用/数值三重校验；弃权；超时降级；冲突降级；LLM 影响限幅（`tests/test_stat_baseline.py`、`test_event_llm_reasoner.py`、`test_direction_fusion.py` 共 27 项） |
| P1-7 | 90 天宏观事件 A/B/C 回放 | ✅ 已落地。回放框架 `event_driven/abc_replay.py` + `scripts/replay_abc.py`；样本回填 `event_driven/abc_sample_builder.py` + `scripts/build_event_samples.py`（宏观过滤/去重、历史同类 CAR + 20d zscore、严格 as_of、无新 bar 即丢样本）。**实跑窗口 2025-08-18→2025-11-15（90 天）**：宏观事件 1256 条去重 → 374 条命中矩阵 → **2203 样本**（7 个有价桶，rates_credit/apac_index 本地缺价）。结果：A Brier **0.4056** → B **0.3005**（−25.9%），C=B（历史无 LLM 输出 `llm=None`）→ `brier_gain_c_vs_b=0` → **`llm_live_allowed=False`**。结论：统计基线有效，LLM 继续仅解释/审计，待真实 shadow 采集后再评。数据局限：24h 前瞻无新 bar 丢弃 1119（周末/节假日为主）；窗口为 1 年前 regime（本地缺 2025-11-16→2026-11-20 新闻）；`pct_forward` 无历史模型输出，按 degraded 计 | Brier/命中率/误平成本；C 未达准入则 LLM 仅审计（`tests/test_abc_replay.py` 7 项 + `tests/test_abc_sample_builder.py` 13 项）；样本缺失直接报错，不造合成数据 |

### P1 — 22 拦截 + 50 抑制 + 平仓执行

| # | 任务 | 状态 | 测试 |
|---|---|---|---|
| P1-1 | 22 `_event_veto_denied`（仅 50-nn open） | ✅ 已落地（`22/event_veto.py` 统一只读消费 + 网关 `_submit_impl` 第二层 + `x1_live_executor._check` 真实 live 链路口；`EVENT_VETO_ENFORCE=0` 应急关闭） | 反向单被拦（`EVENT_VETO_29`）；同向/低强度/过期/平仓单均放行（`tests/test_event_veto_gate.py`） |
| P1-2 | 50 读 veto 约束，反向 live 单不生成 | ✅ 已落地（`50/adapters/veto_constraint.py` + `run_live.py` 第一层抑制；`vetoed` 留档；shadow 模式不抑制） | veto 生效时不产 live 单；shadow 仍落账（`tests/test_run_live.py`） |
| P1-3 | 平仓执行器（reduce-only 市价）+ 全量留痕 | ✅ 已落地（`29/event_driven/close_intent.py` 纯意图生成 + `22/event_veto_close.py` 执行器：撤销 SL/TP→网关提交→5min 幂等→失败重试 1 次→`event_gate_closes.jsonl` 留痕→飞书告警；CLI `--live/--loop`） | 单调仓、幂等、限流、失败重试与告警；每笔写 `event_gate_closes.jsonl`（`29/tests/test_close_intent.py`、`22/tests/test_event_veto_close.py`） |
| P1-4 | 47 注册 `event29_gate`（open=false, close_only） | ✅ 已落地（`47/registry/execution_rights.json` 顶层 `event29_gate` 能力声明；22 判定仍只读 `symbols/classes/defaults`） | 执行权校验不误伤其他出口（`test_execution_rights_classes.py` 全绿） |
| P1-5 | 15 监控 + 飞书 | ✅ 已落地（`15/config/monitoring.yaml` 三项产物心跳：state P1 / audit P2 / closes P2；29 激活/平仓档升级通知在 `run.py gate` 接线（live 与 shadow 都发，shadow 标题标注「未执行」并附触发原因/M1 影子意图），平仓通知在 22 执行器内） | 心跳缺失 P1；veto 激活/平仓通知 |
| P1-6 | 统计基线 + LLM 受约束推理 + 三方融合 | ✅ 已落地（`stat_baseline.py` 三因子统计基线；`event_llm_reasoner.py` 三重校验 + 超时/限额/缓存降级；`direction_fusion.py` 矩阵/统计/LLM 融合，LLM 冲突超阈值即置零；LLM 默认只审计，未准入 live） | 超时/非法 JSON/引用不存在 → 回退统计基线且不中断（`tests/test_stat_baseline.py`、`test_event_llm_reasoner.py`、`test_direction_fusion.py`） |
| P1-7 | 90 天样本回填 + A/B/C 回放准入 | ✅ 已落地（`abc_sample_builder.py` + `scripts/build_event_samples.py` 实跑 2203 样本；`abc_replay.py` + `scripts/replay_abc.py`：A Brier 0.4056 → B 0.3005（−25.9%），C≡B → `llm_live_allowed=False`，LLM 维持解释/审计） | 无时间泄漏、事件级切分、LLM 准入判定（`tests/test_abc_sample_builder.py` 13 项、`test_abc_replay.py`） |
| P1-8 | 矩阵加 regime 维度（risk_on/off × easing/tightening） | ✅ 已落地（`event_driven/regime_matrix.py`：三条相位覆盖规则——risk_off×easing 权益 → −1、crisis×战争黄金 → −1、crisis×easing 加密 → −2；整桶替换 sign、后写覆盖先写；regime 缺失/降级/未知标签完全回退静态矩阵；`class_directions`/`resolve_targets` 可选 `regime_context`、`NewsEventSource` 可选 `regime_provider`，默认行为不变；`EVENT_GATE_REGIME=1` 时与 gate runner 共用 provider） | 同一事件跨 regime 方向相反；regime 缺失回退静态矩阵（`tests/test_regime_matrix.py` 15 项） |
| P1-9 | 技术指标定位为 timing/vol gate；固定权重降为先验并滚动校准 | ✅ 已落地（`timing_vol_gate.py`：ATR 分位分级 + 追高抑制 + 执行倍数，仅 advisory，缺失 FAIL-OPEN；`EventGateRunner.tech_provider` 只写 `components["timing_vol"]`，`EVENT_GATE_TIMING=1` 才启用。`weight_calibration.py` + `scripts/calibrate_weights.py`：0.4/0.4/0.2 与 0.5/0.3/0.2 降为先验，滚动拟合 + λ=0.15 收缩 + 样本外 Brier ≥5% 接受门槛；实跑 2203 样本 Brier 0.3400→0.3067、accepted） | 技术指标不产生方向票；权重每月滚动、收缩（`tests/test_timing_vol_gate.py` 14 项 + `tests/test_weight_calibration.py` 13 项） |
| P1-10 | 复用 48 `metrics/regime.py` + 40 美林象限，29 侧只做确认/平滑与强度乘数 | ✅ 已落地（`regime_context.py`：48 四态映射、确认 2 日/最短 3 日平滑、risk_off 0.85 / overheat 0.95 / stagflation 0.90 乘数、crisis 0.65 按 D15 默认关闭；40 象限默认读取 `40-周期神经网络系统/asset_rotation.json`（`REGIME_QUADRANT_PATH` 可覆盖）；`EventGateRunner.regime_provider` 可选接入，`EVENT_GATE_REGIME=1` 才启用，默认关闭） | 四态/四相位输出可追溯；数据缺失走降级链；不重复实现（`tests/test_regime_context.py` 10 项 + gate runner 2 项） |
| P1-11 | `vol_state` + `linkage` 进入证据包并驱动门禁节奏 | ✅ 已落地（证据包新增 `vol_linkage` 组并注册 D-G09；`vol_linkage.py` 把 D-G09 scale / D-A11 ρ / D-G04 breadth 压成节奏：高波动单轮 3/2、size 0.7/0.5，β/ρ 不显著 → `close_allowed=False` 只收紧；**G-05 增 `cap_round` 30%/25.5%/15%、`on_eff` 仅 crisis+Δρ≥0.2 降 0.65、`vol_state_id/linkage_id/beta/rho`，`close_intent` 支持 tranche 与 cap_round 限流，22 平仓留痕写全字段**；`EventGateRunner.rhythm_provider` 写 `components["vol_linkage"]` 与顶层 `execution_hint`） | 高波动时分批/限额；β/ρ 不显著只收紧；方向不变（`tests/test_vol_linkage.py` 18 项 + `test_close_intent.py` G-05 2 项 + 22 `test_event_veto_close.py` 新增 3 项） |
| P1-12 | positioning（拥挤度）只调 size/分批，不产生方向 | ✅ 已落地（`event_driven/event_positioning.py`：crowd = 0.40·COT + 0.20·funding + 0.20·ETF 份额 + 0.20·多空比，缺失分量按 0.5 并在 `missing` 标注；`zone` crowded/neutral/unwound；仅输出 `size_mult`（≤1.0）与 `staged`（crowd>0.8），**无 direction**。默认 loader 只读 19 DAL `mm_metrics` 并按 as_of 截断，COT 无数据留中性，非加密桶/DB 异常 FAIL-OPEN；`EventGateRunner.positioning_provider` 可选注入，写 `state["positioning"]` 并收紧 `execution_hint`，默认行为不变） | 缺失回退 0.5、size 单调不增、拥挤分批；DAL 不可用不阻塞（`tests/test_event_positioning.py` 15 项） |
| P1-13 | 证据包增 per-class `vol_state`（RV/IV/VRP/期限结构） | ✅ 已落地（`ClassEvidence.vol_state`：RV 走 54 D-A06（价格序列，window ≤120），IV/期限结构由可选 `vol_loader` 提供；`vrp=iv−rv`、`term_structure=iv_front/iv_back−1`；缺失字段列入 `missing` 且 `degraded=True`，**不阻塞**证据包与 sufficient 判定；as_of 钳制 ≤ 事件时点；runner/iv_loader 异常 FAIL-OPEN；`vol_state` 参与 pack_hash） | 字段齐全、缺失降级不阻塞、无未来数据（`tests/test_vol_state_evidence.py` 8 项） |
| P1-14 | 市场模型 CAR（`AR=R−α−βR_m`，β 缺失回退均值调整） | ✅ 已落地（`stat_baseline.compute_market_model_car`：估计窗 `[idx-gap-est, idx-gap)` OLS 估 α/β，事件窗 AR 求和；gap=20、est=100、MIN_EST=30；β 缺失/样本不足 → 均值调整并标 `market_missing`/`insufficient_estimation`；事件窗越界 → `incomplete_event_window`；只用已给序列无未来数据） | β 路径与回退路径、无未来数据（`tests/test_market_model_car.py` 7 项） |
| P1-15 | A–F 分层回放（D=+credibility / E=+capacity / F=+positioning·regime） | ✅ 已落地（`abc_replay.variant_scores` 输出 a–f；D/E/F 在 B 上依次乘因子 `0.6+0.4·x`，crowd>0.8 ×0.6，regime risk_off 0.85/crisis 0.65/overheat 0.95/stagflation 0.90；缺失=1.0、只调强度不改方向；`evaluate_samples` 增 d/e/f 指标与 `f_by_regime`，C 准入判定不变） | 各层 Brier/命中/误平成本；C 准入不变（`tests/test_abc_replay_layers.py` 6 项） |
| P1-16 | 宏观数据发布滞后（available_at） | ✅ 已落地（`abc_sample_builder.available_at/filter_available/last_available_point`：CPI/INDPRO 自然月 +1 月（月末钳制）、FEDFUNDS 当日、未知序列 0 天且可 `overrides`；严格 `available_at ≤ t0` 无未来数据） | 发布滞后后仍无未来数据（`tests/test_available_at.py` 8 项） |
| P1-17 | 分事件半衰期 + 时间止损 + 反转退出 | ✅ 已落地（`direction_strength.HALF_LIFE_BY_EVENT`：monetary 72h/geopolitical 24h/earnings 120h，未知 24h；`TIME_STOP_H_BY_EVENT` 默认 120h；`evaluate(event_types=...)` 分类别取半衰期，超止损窗直接退出（独立于 strength），反向 ≥off 结束 streak；`FusedClass` 增 `half_life_h/time_stopped`；实例 overrides 可覆盖） | 分类型衰减、时间止损独立（`tests/test_half_life_by_event.py` 7 项） |
| P1-18 | 半衰期标定产物 | ✅ 已落地（`scripts/calibrate_half_life.py`：读 `event_gate_closes.jsonl` 网格最小 Brier，输出 `runtime/half_life_calibration.json`；坏行跳过、样本 <min_n 报 `insufficient_samples`） | 有产物、可复跑、样本不足报错（`tests/test_calibrate_half_life_script.py` 4 项） |
| P1-19 | 冲击成本模型 | ✅ 已落地（`event_driven/cost_model.py`：`cost_bps = half_spread + k·σ·√(Q/ADV)·(1+crowd)`，k=0.10；缺 ADV/σ/Q/半价差 → 回退桶下限 bps 并 degraded；`close_cost_bps` 加密 10/15bps、其他 5bps） | 单调性、缺数据不阻塞（`tests/test_cost_model.py` 8 项） |

### P2 — 标定与增强

- 用 `half_life_calibration` 回测标定新闻半衰期与阈值；
- 新闻主题聚类与多源阈值调优；
- 前端面板展示 veto 状态与最近否决/平仓记录。
- **P2-1** 样本构造器：历史新闻回放 + 54 证据包 + 4h/24h 前瞻标签 → `event_samples.jsonl`；校验无时间泄漏、事件级切分。**（✅ 已落地：`abc_sample_builder.py` 新增 `forward_return_4h/24h` 双前瞻；2026-12-01 刷新至 2025-12-02→2026-12-01：5,011 样本 / 1,263 个有标签事件；样本行新增 `importance` 供 veto 级对照使用，4h 标签覆盖 2,368 行（日线序列限制），24h 全覆盖）**
- **P2-2** M1 LightGBM + 校准 + manifest；对照 M0 基线，验证 Brier/命中/推理延迟/降级路径。**（✅ 管线完成、❌ 未准入：2026-12-01 用刷新样本重训，预注册 baseline（去微观）/micro 两变体，选择只看 valid Brier；24h valid：micro 0.23442 / 命中 58.37% 优于 baseline 0.24383 / 47.60%；但 test baseline Brier 0.25629 vs 基准率 0.24630（edge −4.06%）、micro 0.25365（edge −2.99%）；4h test baseline 0.25424 vs 0.24551（edge −3.55%）、micro 0.25955。均因 `brier_cal ≥ brier_base` 未过门禁 → `shadow_allowed=False`、`live_allowed=False`，保持训练态）**
- **P2-3** M2 小序列编码器 或 M3 LLM 教师蒸馏（按样本量与收益决定是否推进）。**（决策：维持不启动，P2-3 仍阻塞。刷新样本后 24h/4h 仍无正 edge；M2 需 ≥5k 事件，M3 蒸馏须先有可验证的方向 edge）**
- **P2-4** veto 级对照与周度增量重训闭环。**（✅ 已落地：`event_driven/veto_shadow.py` + `scripts/experiments/exp_29_veto_gain.py`；影子 `components.m1.shadow_veto` 记录规则/模型各自 would_block/would_close。**2026-12-02 起 veto 指标内联进重训报告并作为硬准入**：`_veto_gate` 要求模型拦截 n≥30、命中 ≥55% 且高于规则、误拦 ≤45%、扣成本净收益 >0（平仓档 n≥10 才参与），`shadow_allowed = brier_gate and veto_gate.passed`。当期 24h 模型 n=113/命中 53.10%/误拦 46.90%（规则 54.97%）→ 未通过；规则 close_on=0.85 单事件样本覆盖不足（importance 上限 0.8）→ 平仓档待聚合口径标定。`scripts/retrain_m1_monthly.py` + systemd 每周一检查，新增 ≥100 有标签事件或距上次 ≥35 天才重建/重训；不达标只更新 manifest/权重，绝不自动 live）**
- **P2-5** 固定挑战者对照。**（✅ 已落地：`event_driven/m1_challenger.py` 的 `logreg_l1` 只在 valid 与 LightGBM baseline 比较，test 仅记录一次；`exp_29_model_zoo.py` 模型族对照确认无稳定替代族，LightGBM 保持预注册基线）**
- **P2-6** 基本面数据统一走 19-DAL。**（规划：29 只读消费，18 采集→19 存储；宏观/仓位/跨市场用 `get_market_macro_repo()` 读 `mm_metrics`，PM 用 `get_prediction_market_repo()`。云端实测：funding 4,284 / long_short 7,558 / derivatives_spot 15,707 / etf_flow 14,643 / 加密 OHLCV 15+ 币种 / PM 14 市场·34,460 蜡烛·9 active links 可用；**cpi/nfp/ppi actual/forecast/surprise 云端仍为 0 行**，需 18 回填。接入顺序：P0 positioning + fedwatch 预期差 → P0 宏观 surprise 回填 → P1 跨资产/价格切 DAL → P2 PM 覆盖达标后消融；每步先过覆盖率与 4 窗门禁，详见 TECHNICAL_DESIGN §7.1）**

---

## 10. 验收标准

1. **权限**：静态扫描 + 运行时断言，29 无任何 open 出口。
2. **拦截正确性**：构造 50-nn 反向单，22 返回 `executed=false, reason_code=EVENT_VETO_29`；同向单 0 误杀。
3. **平仓正确性**：paper 回放中，反向持仓 100% 被平；同向持仓 0 误平；平仓延迟 <2s；幂等（重复提交只成交一次）。
4. **状态机**：0.749 不激活、0.750 激活、0.551 保持、0.549 退出；方向翻转立即退出；6h 强制复评。
5. **失效**：状态文件陈旧 300s → 放行 + 告警；连续 3 轮异常 → 自动降 shadow。
6. **冲突**：宏观多/新闻空且均 ≥0.75 → `conflict`，不拦不平，审计留痕。
7. **审计**：每条否决/平仓均可由 `audit_id` 回溯到新闻 event_id 与持仓快照。
8. **脉冲与交接**：`S(24h)≈S0/2`；`S<0.55` 时 `state=inactive` 且宏观 news 维 = 完整情绪；acute 期间宏观 news 维恒为 0.5（无重复计权）。
9. **11 域**：默认构造为 `OKXSimulatedClient`；非 evolution 标签的下单尝试被拒绝。
10. **留痕完整性**：每笔 29 平仓在 `event_gate_closes.jsonl` 有完整记录，且事后价格可回填。
11. **类别定向**：地缘升级场景 → 加密多单被平、黄金多单保留、原油多单保留；降息场景 → 加密空单被平、黄金空单按矩阵处理；无 target 类别 0 动作。
12. **不越界**：NVDA 财报 miss 只影响 NVDA，BTC/XAU/CL 无动作；`unclassified` 新闻不产生平仓。
13. **证据可回溯**：任一 target 可回溯到 ≥2 条 evidence_id；证据 `as_of` 均不晚于事件处理时点。
14. **LLM 降级**：超时/非法 JSON/引用不存在/数值不一致 → 自动回落统计基线，审计标 `llm_degraded`，门禁不中断。
15. **融合准入**：回放中 C 组 Brier 改善 ≥5% 且误平成本不高于 B 组，否则 LLM 不参与 live。
16. **模型可回退**：模型缺失/损坏/特征版本不匹配 → 自动回退统计基线，门禁不中断，审计标 `model_degraded`。
17. **训练无泄漏**：训练/回放按事件时间切分并设 embargo；同一事件不得同时出现在训练与验证。
18. **模型准入**：M1 相对 M0 的 Brier 改善 ≥5% 且误平成本不升；shadow 30 天达标后才允许 live 推理。
19. **失效保持**：29 故障后过去 30min 内曾 active → 继续维持最后方向；超时放行并告警；从未 active 则直接放行。
20. **触发频控**：单类每日 >3 次或全局 >10 次后，只收紧、不拦截不平仓。

---

## 11. 风险与回滚

| 风险 | 缓解 |
|---|---|
| 新闻误报导致误平/误拦 | 去噪门槛（importance/多源）+ 0.75 高位阈值 + S1 回放评审 + 2h 冷却 |
| 新闻数据停更（39 任务失败） | 状态 TTL 300s + degraded 放行 + 15 告警 |
| 单边行情中持续否决导致主网络"无单可开" | MAX_HOLD 6h 强制复评；方向翻转即退出；提供 kill-switch |
| 平仓风暴 | 单轮 5 标的限流 + 幂等 + 冷却 |
| 与 50 的第二层语义冲突 | 明确 veto 是"约束"非"方向票"，50 只抑制执行不改进攻方向 |
| LLM 幻觉/引用错 | schema + 引用存在性 + 数值一致性三重校验；弃权；回退统计基线；影子期 A/B/C 对照 |
| LLM 成本/时延 | 仅宏观高影响事件触发；每日上限 50；缓存；盘后批量；30s 超时降级 |
| 统计证据时间泄漏 | `as_of` 硬校验；回放严格按事件时间切分；证据包写入 `manifest_hash`（能力 min_n + manifest 版本，P1-4） |
| 54 层依赖故障 | 证据降级标记；缺关键证据的类别不产生 target；不阻塞其他类别 |

回滚：删除 22 的 veto 调用点即恢复原行为；29 侧保持 shadow 不影响任何链路。

---

## 12. 待确认项

1. **sub_type 推断准确率**：P0 用关键词表，需在 30 天回放中统计误判率；超过 10% 需先补规则再上 live 平仓。
2. **新闻作用域**：新 `hot_news` top50 已无 `MACRO` 占位（0/50），`scope` 为 macro 27 / single 18 / multi 5；旧 `semantic_events` 仍 80.3% 为 `MACRO`。需确认 `scope=macro` 广播后各类别命中是否合理，避免"宏观新闻过度触发"。
3. **评估主口径**：`would_be_pnl` 以 1h / 4h / 24h 哪个为主口径判定"是否误平"（建议 4h 主、24h 辅）。
4. **矩阵版本治理**：矩阵作为风控参数，修改需走配置版本号 + 审计；是否接受"矩阵变更必须回放验证"作为硬门禁（建议是）。
5. ~~**专属模型首发选型**~~（已确认）：直接上 M1（LightGBM）；回放窗口先 90 天验证再扩；允许 LLM 弱标签，人工抽检 10%。
6. **推理粒度**：`MACRO` 事件按"每类别一次"还是"一次多类别"调用（后者省 token，但引用校验更复杂）。
7. **统计基线权重**：`stat_score` 三项权重（CAR / 分位前瞻 / z 均值回归）需用 90 天回放标定，当前为经验初值。**（P1-9 已落地：融合权重已 90 天校准并接受；stat 内部因缺组件级样本暂保持先验，待补 `stat_components`）**
8. **regime 划分口径**：`risk_on/risk_off × easing/tightening` 用哪些指标（PMI、CPI、信用利差、流动性、VIX）与阈值？缺失时回退静态矩阵还是只收紧？**（已确认 D14：先四态复用 48，确认 2 日/最短 3 日；四相位后续；P1-8/P1-10 已落地，缺失回退静态矩阵）**
9. **A 股桶设计**：`cn_equity` 是否再拆 `cn_tech`（科创50/创业板）与 `cn_broad`（沪深300/上证）？成员与 beta 如何维护？**（已调整 D13：美股为主，`cn_equity` 降 P1；拆分待 P1 时定）**
10. **政策底冷却期**：是否把"中位 58 个交易日"作为默认冷却期/再入场观察窗？按交易日还是自然日？
11. **危机阈值**：高波动+高相关时是否允许把平仓阈值从 0.75 降至 0.65？**（已确认 D15：暂不，保持 0.75）**
12. **分批平仓**：是否允许"高波动 + 名义 >30%"时分批？**（已确认 D15：暂不，保持 D2 全平；P1-11 仅收紧单轮上限与执行倍数，不做单标的分批）**
13. **actor 打标归属**：39 为主、29 规则兜底，还是全部由 29 抽取？surprise 的 `quality` 如何标注？
14. **单轮上限口径**：`min(30% 总敞口, 5% ADV)` 是否作为默认？ADV 窗口用 20 日还是 60 日？**（已落地 P1-6：单轮名义 ≤30% 总敞口 + 硬上限 10 标的；ADV 5% 维度仍未接入，待确认）**

> 已确认项：平仓范围仅 50-NN（D6）；29 平仓优先级最高（D8）；11 护栏随 P0（P0-6）。

---

## 13. 变更清单

**新增**
- `29-事件驱动策略系统/event_driven/news_event_source.py`
- `29-事件驱动策略系统/event_driven/event_asset_matrix.py`
- `29-事件驱动策略系统/event_driven/event_evidence_pack.py`
- `29-事件驱动策略系统/event_driven/stat_baseline.py`
- `29-事件驱动策略系统/event_driven/event_llm_reasoner.py`
- `29-事件驱动策略系统/event_driven/light_model.py`
- `29-事件驱动策略系统/event_driven/model_trainer.py`（离线训练）
- `29-事件驱动策略系统/models/event_model_v{N}.*` + `model_manifest.json`
- `29-事件驱动策略系统/docs/RESEARCH-专属轻量模型与训练闭环-v0.1.md`（研究依据）
- `29-事件驱动策略系统/runtime/event_evidence/`（证据快照，按事件落盘）
- `29-事件驱动策略系统/runtime/llm_reason_audit.jsonl`（提示词/响应/校验结果）
- `29-事件驱动策略系统/docs/RESEARCH-统计镜像与大模型推理方案-v0.1.md`（研究依据）
- `29-事件驱动策略系统/docs/RESEARCH-传统金融事件驱动与周期波动-v0.1.md`（传统金融对齐依据：事件驱动/周期/波动联动/政策底实证）
- `29-事件驱动策略系统/docs/CALIBRATION-news-threshold-v0.1.md`（新闻阈值标定）
- `29-事件驱动策略系统/docs/SAMPLE_SURVEY-90d.md`（90 天样本量摸底）
- `29-事件驱动策略系统/docs/RESEARCH-事件类型与资产类别映射-v0.1.md`（研究依据）
- `29-事件驱动策略系统/event_driven/direction_strength.py`
- `29-事件驱动策略系统/event_driven/event_gate_runner.py`
- `29-事件驱动策略系统/runtime/event_veto_state.json`（运行产物，建议 gitignore）
- `29-事件驱动策略系统/runtime/event_gate_audit.jsonl`（运行产物）
- `29-事件驱动策略系统/runtime/event_gate_closes.jsonl`（运行产物，平仓评估底座）
- 对应测试：`tests/test_news_event_source.py`、`test_event_asset_matrix.py`、`test_event_evidence_pack.py`、`test_llm_reasoner_contract.py`、`test_stat_fusion.py`、`test_light_model_contract.py`、`test_dataset_no_leakage.py`、`test_direction_strength.py`、`test_event_gate_runner.py`、`test_no_open_path.py`、`test_close_audit.py`

**修改**
- `29-事件驱动策略系统/event_driven/event_driven_strategy.py`（封禁开仓；新增 gate 视图方法）
- `29-事件驱动策略系统/run.py`（trader 子命令下线）
- `22-执行引擎中心/trade_execution_gateway.py`（`_event_veto_denied` + `_submit_impl` 插点）
- `50-NN主矛盾评估器/tools/run_live.py`（veto 约束抑制）
- `50-NN主矛盾评估器/SPEC.md`（29 角色由"自环审计"改为"约束型 veto"：只抑制执行、不改方向权重）
- `47-MCP管理系统/registry/execution_rights.json`（`event29_gate` close-only）
- `15-监控告警系统/config/monitoring.yaml`（3 条 artifact）
- `11-易经推理系统/scripts/memory_l4/polling_trader.py`（仅加启动护栏，见 §7.6；不改交易逻辑）
- `29-事件驱动策略系统/README.md`、`docs/ENGINEERING_INDEX.md`、`docs/TECHNICAL_DESIGN.md`（定位更新）

**不改**
- `39-金融语义蒸馏系统`（只读消费）
- `13-通用风控模块` 规则库（门禁插在 22，避免污染通用规则）
- `23-四层闭环自进化交易架构`（entry23/exit23 链路完全不参与本 SPEC，平仓范围也不含 23）
