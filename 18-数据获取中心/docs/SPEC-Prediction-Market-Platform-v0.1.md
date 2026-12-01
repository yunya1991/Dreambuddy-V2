# SPEC — 预测市场数据平台：统一采集、热榜、Agent 联想与事件证据（v0.1）

> **状态**：P0 已实现并上线（2026-12-01 云端生产验证通过）；P1/P2 待落地；本文为已实现功能的规格冻结 + 待办清单
> **日期**：2026-12-01
> **实施进度**：
> - ✅ P0：18 双 venue 采集 + 19 契约/存储/PIT/热榜 + 29 shadow 隔离 + 34 四命令 + 47 注册表 + 54 候选联想 + Agent L1 四意图 + 前端 Tab/API/Panel，云端 `pm_markets=6 / pm_candles=3380`，热榜 API 返回 5 条
> - ✅ 文档对齐（G1/G3）：19 API_SPEC.md v1.1 + SCHEMA_DESIGN.md v1.1 已补预测市场域；本 SPEC 头部已刷新
> - ⏳ 剩余：P1 跨 venue 关联；Kalshi `series_ticker` 历史回填；PARTIAL（quote 60s 独立调度、raw 校验和）按验收口径决策
> - 🔎 2026-12-01 就绪审计（详见 29 SPEC v0.2 §17）：`pm_market_links=0`、`pm_market_resolutions=0`、`canonical_category` 全空、蜡烛仅 14d
> - ✅ G2 种子映射已实现（29 侧）：`29/event_driven/pm_market_linker.py` + `29/scripts/seed_pm_links.py`（`rules:v1`，映射目标为 29 资产桶，18 保持通用采集）；watchlist 已追加 Fed/BTC 可映射市场；云端写库与 90d 回填待执行
> **范围**：18-数据获取中心、19-数据访问层、29-事件驱动策略系统、54-L1架构能力聚合层、47-MCP管理系统、34-前端应用训练系统、3.1-FRONTEND
> **数据源**：Polymarket、Kalshi
> **关联**：[19 接口规格](../../19-数据访问层/docs/API_SPEC.md)、[19 存储设计](../../19-数据访问层/docs/SCHEMA_DESIGN.md)、[29 二层门禁与新闻驱动 SPEC](../../29-事件驱动策略系统/docs/SPEC-29二层门禁与新闻驱动-v0.1.md)

---

## 0. 文档约定与决策摘要

### 0.1 规范用语与状态标记

- **必须 / 禁止**：架构、数据安全或行为边界；实现与验收不得偏离。
- **应 / 不应**：默认实现要求；偏离时须记录原因并经评审。
- **可**：可选能力，不影响核心验收。
- **[已确认]**：用户已经明确确认的范围或边界。
- **[设计]**：本 SPEC 给出的确定性设计，随文档一并评审。
- **[Hypothesis]**：需要真实数据或回放验证的初始参数，不得当作已验证规律。

### 0.2 决策摘要

| # | 决策 | 状态 |
|---|---|---|
| D1 | 18 负责 Polymarket、Kalshi 数据采集；29、前端、Agent 及其他下游必须统一通过 19 DAL 读取结构化预测市场数据 | [已确认] |
| D2 | 前端“基本面”新增“预测市场”子 Tab，展示预测市场热榜、质量状态和详情 | [已确认] |
| D3 | Agent 工作台支持显式预测市场查询，并可在用户询问热点、事件或预期时联想相关预测市场 | [已确认] |
| D4 | 19 新增独立 `PredictionMarketRepository` 与 `pm_*` 数据域，不复用 `mm_metrics` 拼接目录、规则、多结果和报价 | [设计] |
| D5 | 热榜排序只在 19 实现，前端与 Agent 使用同一查询契约、算法版本和质量口径 | [设计] |
| D6 | 预测市场价格统一命名为“未校准的市场隐含概率”，不得直接称为真实概率、利好利空或交易方向 | [设计] |
| D7 | 29 首期只接收独立的 `shadow_prediction_market` 证据；不进入原证据列表、不新增方向票、不改变当前生效的融合权重及其校准配置 | [设计] |
| D8 | 本期只读公共数据，不提供预测市场下单、钱包、购买、跨平台套利或 live 自动交易能力 | [设计] |
| D9 | P0 使用公共 REST 与明确 watchlist；WebSocket、自存订单簿和已审核跨平台等价映射放入 P1 | [设计] |
| D10 | 所有生产写入仍只在云端执行；本地只写代码、测试与夹具，真实样本使用云端只读快照 | [已确认的项目约束] |

### 0.3 三条不可绕过的链路

1. **29**：18 → 19 → 54 统计与证据组装 → 29 shadow Evidence Pack。
2. **前端**：18 → 19 → 34/47 查询传输 → Next API → 基本面“预测市场”Tab。
3. **Agent**：18 → 19 → L1 确定性查询；热点联想由 54 生成候选，最终数据仍从 19 获取。L2 只能调用已注册的只读能力。

18 的原始响应、临时缓存、重试文件和采集日志不是下游查询接口。重放原始响应时也必须重新经过 19 的规范化写入与校验。

---

## 1. 背景与现状

预测市场提供了围绕政治、宏观、加密、地缘和金融事件的交易定价。Polymarket 更适合高流动性加密、政治与地缘主题；Kalshi 在美国宏观、利率、CPI、Fed 与金融事件上形成补充。两者结合可为现有新闻和事件研究增加一类带时间戳的市场预期证据。

当前工程具备外部采集、统一数据访问、事件证据、基本面 Tab 和 Agent 路由的骨架，但没有完整的预测市场链路：

| 现状事实 | 代码位置 | 对本需求的影响 |
|---|---|---|
| 18 通过 registry/dispatcher 注册并路由 collector，尚无 Polymarket/Kalshi 注册 | `18-数据获取中心/data_center/core/registry.py`、`dispatcher.py` | 新增两个 source adapter 和 `prediction` 类别 |
| 18 类别白名单不含 `prediction` | `18-数据获取中心/data_center/core/contract.py` | 必须扩展契约，而非复用新闻或宏观类别 |
| 通用 stable_id 对未知类别可能退化为 `sub_category:date` | `18-数据获取中心/data_center/storage/cache.py` | 预测市场快照必须使用含市场、结果和源时间的专用幂等键 |
| 18 `EventRecord` 是离散事件模型 | `18-数据获取中心/data_center/events/store.py` | 连续报价、订单簿和多结果目录不得写入该模型 |
| 19 `MarketMacroRepository` 的通用指标接口只承载单值指标 | `19-数据访问层/dreambuddy_dal/protocols/market_macro_repo.py` | 无法干净表达规则版本、结果集合、报价及映射关系 |
| 19 已有 DI、SQLite 统一实现、幂等迁移和 vintage/PIT 模式 | `19-数据访问层/dreambuddy_dal/di.py`、`implementations/sqlite_unified/vintage.py` | 新域复用这些工程机制，不新建平行 DAL |
| 34 的 `data.dal_query` 当前存在内联 SQLite SQL | `34-前端应用训练系统/core/dsh_frontend_bridge.py` | 新命令必须委托 19 Repository/查询服务，禁止扩散直库 SQL |
| 29 Evidence Pack 的 `classes[].evidence` 会影响 sufficient、degraded_count、裁剪、统计和 LLM 输入；融合权重还可被现有校准配置覆盖 | `29-事件驱动策略系统/event_driven/event_evidence_pack.py`、`stat_baseline.py`、`direction_fusion.py` | shadow 数据必须放独立顶层容器，不得加入原证据列表；当前生效权重保持不变 |
| 54 已有确定性候选、RRF/MMR、availability 与会话去重 | `54-L1架构能力聚合层/l1agg/suggest.py`、`availability.py` | 用于相关市场联想与降级，不承担数据存储 |
| 基本面页面通过 Tab 数组和专用 Panel 扩展 | `3.1-FRONTEND/src/app/dashboard/fundamental/page.tsx` | 新增独立 `PredictionMarketPanel`，不塞入宏观 Panel |
| Agent 先执行 L1 直答，再进入 L2，已有 suggestions chip | `3.1-FRONTEND/src/app/api/agent/chat/route.ts`、`AgentChatPanel.tsx` | 显式查询走 L1；相关市场可作为正文附属信息和后续查询 chip |
| L1 分析闸门包含“预测/概率/怎么看”等词 | `3.1-FRONTEND/scripts/l1_route_signal.py` | 预测市场取数意图必须在通用分析闸门前匹配 |
| 旧 Polymarket 原型存在情绪映射伪概率、跨执行价平均和固定默认概率 | `9-基本面分析/ops/nanoclaw/core_task1/narrative/scripts/narrative_analyzer.py` | 仅可参考字段解析经验，禁止复用概率聚合和兜底逻辑 |

外部接口调研结论：两家公共 REST 均可匿名读取所需基础数据；Polymarket Data API 应使用现行 v2，禁止再接入已于 2026-11-02 退役的 v1；Kalshi WebSocket 建连需要 API Key。公共历史接口不能完整还原历史 L2 订单簿，订单簿必须从自存时点开始积累。

---

## 2. 目标与非目标

### 2.1 产品目标

| 目标 | 可验收结果 |
|---|---|
| 统一数据入口 | 18 能采集两家目录、结果、市场快照、报价和历史序列，19 能幂等保存并按 As-Of 查询 |
| 统一热榜 | 同一 `as_of + filters + score_version` 下，前端与 Agent 得到相同排名、概率和质量状态 |
| 基本面展示 | 用户可在“基本面 → 预测市场”查看热榜、筛选、历史、规则、来源与数据异常 |
| Agent 联想 | 显式预测市场问题可直接回答；热点问题在存在高置信匹配时附带相关市场，无匹配时不编造 |
| 29 事件证据 | 29 收到带 PIT、样本量、质量和来源的 shadow 证据，且现有方向输出不因本期接入而改变 |
| 可回放 | 晚间回填不会出现在过去的 As-Of 视图中；规则修订、报价修订与来源中断均可审计 |

### 2.2 非目标

- 不在预测市场开户、入金、购买、下单或管理钱包。
- 不用预测市场替代新闻事实、实际宏观读数或交易所行情。
- 不在 P0 校准“真实概率”，不承诺价格具有统计无偏性。
- 不把不同问题、不同规则或不同结算来源的市场直接合并成一个概率。
- 不对多结果市场的结果价格求平均，也不强制归一化为总和 1。
- 不在 P0 追求高频交易级延迟或恢复自存之前的完整订单簿。
- 不改变 29 的开仓权限、50-NN 决策出口、22 执行网关或现有 live 权重。
- 不修复旧 L1 的所有历史直库旁路；本期只保证新增预测市场链路不新增旁路。

---

## 3. 领域术语与统一语义

| 术语 | 定义 |
|---|---|
| Event | 平台上的父事件，可包含多个 market；使用 `event_uid` 标识 |
| Market | 一个具有独立规则和结算口径的问题；使用 `market_uid` 标识 |
| Outcome | 市场中的一个可交易结果，如 YES、NO 或某个候选人；使用 `outcome_uid` 标识 |
| 市场隐含概率 | 由同一 outcome 的可交易报价换算出的 [0,1] 数值，未做校准 |
| `source_ts` | 来源给定的业务发生时间；来源未提供时为空 |
| `source_published_at` | 来源可证明的首次公开发布时间，仅作审计，不替代本系统可用时间 |
| `received_at` | 18 收到完整响应的 UTC 时间 |
| `available_at` | 本系统首次能够合法知道该记录的 UTC 时间，是 PIT 的核心时间 |
| `ingested_at` | 19 完成写入的 UTC 时间 |
| `as_of` | 查询视角；只能看到该时点已经可用且业务时间不晚于该时点的数据 |
| `stale` | 当前查询时间相对报价时间超过新鲜度阈值，或来源状态异常 |
| `shadow` | 只记录证据和假设效果，不影响实际方向、门禁、仓位或订单 |
| 等价市场 | 规则、结果、闭市与结算口径经过审核后可比较的跨平台市场；标题相似不构成等价 |

所有时间戳使用 UTC RFC 3339 存储和传输，前端按用户时区展示并保留原始 UTC 提示。概率、价格和变化值使用十进制语义；JSON 不得输出 NaN 或 Infinity。

---

## 4. 用户场景与功能需求

### 4.1 FR-01：浏览预测市场热榜

用户进入“基本面 → 预测市场”，默认看到 active 市场按 `pm_heat_v1` 排序的前 20 条。每条显示平台、父事件、市场问题、结果、未校准隐含概率、bid/ask、24h 概率变化、24h 量、OI/流动性、spread、闭市时间、报价时间、质量状态和原市场链接。

默认按 market 去重；用户可展开同一市场的其他 eligible outcomes。页面明确提示“概率为市场报价隐含值，未经校准，不构成交易建议”。

### 4.2 FR-02：筛选与查看详情

用户可按平台、类别、主题、资产、关键词和闭市窗口筛选，并打开详情查看：

- 全部 outcomes 及各自报价，不将结果平均；
- 概率历史和报价新鲜度；
- 规则正文、规则版本、结算来源、闭市时间；
- 已关联的主题、资产或标准事件；
- 跨平台关联及其审核状态；
- 数据缺口、陈旧原因和最近一次成功采集时间。

### 4.3 FR-03：显式 Agent 查询

以下问题应走确定性 L1 查询：

- “预测市场热榜”；
- “Polymarket 上关于 BTC 的市场现在怎么定价”；
- “Kalshi 对下次 Fed 降息的市场隐含概率是多少”；
- “这个市场最近 24 小时概率怎么变化”。

回答必须引用 19 返回的市场标题、outcome、概率、bid/ask、报价时间、平台和质量状态。工具失败时说明缺失项，不得由模型补数字。

### 4.4 FR-04：热点联想

当用户询问“最近有什么热点”“BTC 有什么事件/预期”“这些新闻还有哪些相关市场”时，系统先完成原新闻或热点回答，再按已经识别的 topic、symbol、entity 或 standard_event 查询相关市场。

- 默认最多 3 条，按匹配质量和市场质量排序。
- 未匹配时省略“相关预测市场”区块。
- 纯价格、纯技术指标、持仓和模糊短句不自动注入。
- 可附“查看预测市场热榜”“查看相关预测市场：<主题>”suggestions，点击后按普通查询重发。

### 4.5 FR-05：29 shadow 证据

当 29 处理的事件与预测市场存在已启用映射时，54 从 19 读取 As-Of 数据，生成类型为 `prediction_market` 的 shadow 记录。证据可包含当前隐含概率、1h/24h 变化、量、OI、spread、报价年龄、来源数量和质量原因。

P0 将记录写入 Evidence Pack 顶层独立字段 `shadow_prediction_market`，禁止写入 `classes[].evidence`。它不参与 sufficient、degraded_count、token 裁剪、stat_baseline、LLM prompt、融合或门禁；当前生效权重及其校准配置不变，也不触发 veto 或平仓。

### 4.6 FR-06：回填与审计

运维人员可按平台、市场集合和时间窗执行幂等回填。每次运行产生 `batch_id`、游标、时间窗、读写计数、拒绝计数和错误原因。重复执行不会增加重复行，也不会把首次 `available_at` 改为更早的来源时间。

---

## 5. 总体架构

```mermaid
flowchart LR
    subgraph SRC[外部公共数据]
        P[Polymarket<br/>Gamma / Data API v2 / 历史接口]
        K[Kalshi<br/>公共市场与历史 REST]
    end

    subgraph C18[18 数据获取中心]
        CP[Polymarket Collector]
        CK[Kalshi Collector]
        N[来源适配 / 校验 / 规范化]
        R[临时原始响应与重试缓存<br/>仅采集审计，不对下游开放]
        S[调度 / 限流 / 断点 / 质量检查]
        CP --> N
        CK --> N
        N --> R
        N --> S
    end

    subgraph D19[19 DAL：唯一结构化权威入口]
        REPO[PredictionMarketRepository]
        PM[(pm_* 目录 / 规则 / 结果 / 报价<br/>成交 / 历史 / 映射 / 采集运行)]
        Q[PredictionMarketQueryService<br/>hotlist / search / detail / history]
        REPO --> PM --> Q
    end

    P --> CP
    K --> CK
    S -->|typed records + batch_id| REPO

    T[34 Shell 传输 + 47 命令契约<br/>不得内联 SQL]
    Q --> T

    UI[Next API<br/>基本面预测市场 Tab]
    AG[Agent L1 确定性查询]
    L1[54 热点候选 / availability / 去重]
    EV[54 预测市场统计证据]
    E29[29 shadow_prediction_market<br/>与原 Evidence Pack 隔离]

    T --> UI
    T --> AG
    Q --> L1 --> AG
    Q --> EV --> E29

    L2[Agent L2 只读能力]
    L2 -.->|registry 中已注册能力| AG
```

### 5.1 职责边界

| 模块 | 负责 | 禁止 |
|---|---|---|
| 18 | 外部协议、限流、分页、来源校验、来源字段到 19 DTO 的映射、批次写入 | 直连业务数据库；让下游读取原始缓存；计算另一套热榜 |
| 19 | 表结构、DTO、Repository、PIT、质量标记、统一热榜、查询服务 | 调外部平台补数；把缺失概率设为默认值 |
| 34/47 | 命令注册、参数校验、传输、统一信封、审计 | 新增 SQL 业务逻辑或绕开 Repository |
| 前端 | 展示、筛选、交互、错误与 stale 提示 | 自行计算概率/热度；使用 mock；打开下单入口 |
| Agent L1 | 意图识别、确定性查询、答案格式化、联想注入 | 在 LLM 中生成报价或概率；复用 18/39 直读旁路 |
| 54 | 统计特征、候选联想、可用性门控、证据组装 | 直读原始响应；绕过 19；直接输出交易方向 |
| 29 | 接收 shadow 证据并留痕 | 本期修改融合权重、开仓、下单或自动使用预测市场投票 |

### 5.2 依赖方向

- 18 可依赖 19 的公开 DTO、Protocol 和工厂。
- 34、前端脚本、54 只依赖 19 导出的 `get_prediction_market_query_service()`；18 写入使用 `get_prediction_market_repo()`。
- 19 不依赖 18、29、54 或前端。
- 前端与 Agent 不互相复制排序算法；两者都调用 19 的同一查询服务。
- 跨模块只允许通过 `dreambuddy_dal.__init__`、注册命令和明确 DTO 交互，禁止 import SQLite 实现细节。

---

## 6. 18 采集设计

### 6.1 Collector 与类别

新增 `category="prediction"`，来源为 `polymarket`、`kalshi`。子类型包括：

| sub_category | P0 | 内容 |
|---|---:|---|
| `catalog` | 是 | 父事件、市场、outcomes、状态、规则、结算与链接 |
| `market_snapshot` | 是 | 市场级量、OI、流动性、可交易状态和来源更新时间 |
| `quote` | 是 | outcome 级 bid/ask/last 及来源报价时间 |
| `candle` | 是 | 可获得的公开历史价格序列，用于历史和 24h 变化 |
| `trade` | 条件支持 | 来源公开且字段满足契约时采集；缺失不得以 candle 伪造 |
| `orderbook` | P1 | 自存 L2 档位、sequence 和断线回补信息 |

注册通过 18 现有 registry/dispatcher 完成。P0 使用受控 HTTP REST adapter，不依赖已归档的旧 `py-clob-client`，也不以 SDK 代替内部统一 DTO。

### 6.2 来源适配要求

| 项目 | Polymarket | Kalshi |
|---|---|---|
| 目录 | Gamma 公共接口 | 公共市场 REST |
| 公共数据 | 使用现行 Data API v2 与对应公开历史接口 | 使用公共市场、成交与历史接口 |
| 历史 | 按接口保留窗口选择粒度；细粒度缺口必须记录 | 查询 live/historical cutoff，两层合并并按主键去重 |
| WebSocket | P1 评估并接入市场频道 | P1；凭据仅从服务端密钥配置读取 |
| 价格换算 | 保留来源 outcome ID，将价格规范化到 [0,1] | 将 cents 等单位转换为 [0,1]，同时保留单位和换算版本 |
| 多结果 | 每个 outcome 独立记录 | 每个 outcome 独立记录 |
| 缺失字段 | 记 `missing_fields` 和质量原因 | 同样处理，禁止跨平台填同义默认值 |

外部字段名、端点和分页游标封装在各自 adapter 内，不泄漏到 19 公共契约。来源升级通过 `source_protocol_version` 和夹具测试识别。

### 6.3 Watchlist 与调度

P0 不抓取平台全量历史。初始 watchlist 由以下配置产生：

- 明确启用的 event/market/outcome ID；
- 主题：crypto、rates_policy、inflation、labor、geopolitics 及经评审的公共热点；
- 资产映射优先复用现有标准 symbol，不另造 BTC/ETH 别名体系；
- 每个来源的最大活跃市场数、请求预算、历史窗口和保留粒度必须配置化。

[Hypothesis] 初始调度：活跃市场 quote 60 秒、catalog 5 分钟、热榜前端刷新 60 秒；历史回填采用独立低优先级队列。实际频率必须服从平台速率限制和响应中的分页/缓存语义，不能通过并发绕过限制。

每个批次执行：读取游标 → 拉取 → schema 校验 → 单位换算 → DTO 校验 → 19 幂等写入 → 记录游标与质量。单来源失败不得清空另一来源数据，也不得将失败批次标为完整。

### 6.4 边界校验

18 在系统边界拒绝或隔离以下记录：

- 缺少稳定 venue、market ID 或 outcome ID；
- 非有限数值、非法时间、无法识别的单位；
- 规范化价格超出 [0,1]；
- `bid > ask`；该记录可写入拒绝审计，但不得成为有效报价；
- outcome 属于另一个 market；
- 规则正文或结算来源变化却未生成新目录版本；
- 分页覆盖不完整却被标记为完整历史窗口。

拒绝记录计数和样本原因进入采集运行状态。不得用 0、0.5、1、新闻情绪或上次默认配置填补未知概率。

### 6.5 原始响应与缓存

18 可保留带 `batch_id`、校验和、请求窗口和接收时间的原始响应，用于失败重放和来源问题定位。它满足以下限制：

- 不是前端、Agent、29 的读取来源；
- 不作为绕过 PIT 的回放输入；
- 重放必须生成新的接收批次，并保留首次可用时间规则；
- API Key、请求头和其他凭据不得进入日志或原始 payload 展示；
- 通用缓存 stable_id 必须包含 `venue + record_type + market_id + outcome_id + source_ts`，成交和订单簿还须包含来源 trade ID 或 sequence。

---

## 7. 19 数据模型与 PIT 契约

### 7.1 Repository 与导出

新增：

- `dreambuddy_dal.protocols.prediction_market_repo.PredictionMarketRepository`；
- `dreambuddy_dal.models.prediction_market` 中的不可变写入 DTO 和查询 DTO；
- SQLite unified 实现与迁移；
- `dreambuddy_dal.services.prediction_market_query.PredictionMarketQueryService`；
- DI 注册、`get_prediction_market_repo()` 和 `get_prediction_market_query_service()` 工厂；
- 从 `dreambuddy_dal.__init__` 导出公开 Protocol、DTO、QueryService 和工厂。

下游只依赖上述公开出口。`mm_metrics/mm_events` 保持原语义，预测市场不写入这两类表。

### 7.2 标识与时间字段

| 字段 | 类型/约束 | 含义 |
|---|---|---|
| `venue` | enum：`polymarket` / `kalshi` | 数据来源平台 |
| `event_uid` | `venue:source_event_id` | 平台内父事件标识 |
| `market_uid` | `venue:source_market_id` | 平台内市场标识 |
| `outcome_uid` | `venue:source_market_id:source_outcome_id` | 结果标识 |
| `source_protocol_version` | string | 来源协议或适配器版本 |
| `schema_version` | string，P0=`pm_v1` | 内部 DTO 版本 |
| `source_ts` | nullable timestamp | 来源业务时间 |
| `source_published_at` | nullable timestamp | 来源可证明的首次公开发布时间，仅作审计 |
| `received_at` | timestamp | 18 收到记录的时间 |
| `available_at` | timestamp | 本系统首次可知时间 |
| `ingested_at` | timestamp | 19 写入时间 |
| `dedupe_key` | string | 重试稳定幂等键 |
| `payload_hash` | string | 规范化来源内容哈希，用于识别修订 |
| `batch_id` | string | 采集批次，串联拒绝、写入和审计 |

来源没有稳定 outcome ID 时，二元市场可使用来源定义的 YES/NO 键；多结果市场必须由 adapter 证明 source index 稳定，否则暂停该市场报价入库并记录 `unstable_outcome_identity`。禁止仅用可修改的显示标题生成永久 ID。

### 7.3 逻辑表域

以下为 19 的逻辑模型；物理表可按 SQLite 迁移规范实现，但字段语义和 PIT 行为不得削弱。

| 表 | 阶段 | 主内容与关键字段 |
|---|---|---|
| `pm_markets` | P0 | 稳定身份：`market_uid/event_uid/venue/source_market_id/latest_version_id/source_url/created_at` |
| `pm_market_versions` | P0 | `market_version_id/market_uid/question/description/source_category/canonical_category/close_time/rules_text/resolution_source/rules_hash/source_updated_at/available_at/payload_hash` |
| `pm_outcomes` | P0 | `outcome_uid/market_version_id/source_outcome_id/label/ordinal/outcome_type`；结果集合随目录版本变化 |
| `pm_market_snapshots` | P0 | 市场级 `status/is_tradeable/volume_24h/volume_total/open_interest/liquidity/volume_unit/notional_usd/source_ts/available_at/quality_flags` |
| `pm_outcome_quotes` | P0 | `outcome_uid/bid/ask/last/mid/price_basis/source_ts/received_at/available_at/quality_flags` |
| `pm_trades` | P0 条件支持 | `source_trade_id/outcome_uid/price/size/side/source_ts/sequence`；无来源 ID 时使用完整内容幂等键 |
| `pm_candles` | P0 | `outcome_uid/interval/bucket_start/bucket_end/open/high/low/close/volume/is_complete/source_revision` |
| `pm_market_links` | P0 | `market_uid/target_type/target_id/relation/confidence/method/status/valid_from/valid_to/available_at` |
| `pm_ingestion_runs` | P0 | `batch_id/venue/job/cursor/window/start/end/status/read_count/written_count/rejected_count/error_code` |
| `pm_cross_venue_links` | P1 | 两侧 market、规则哈希、结算差异、审核状态、审核人和时间 |
| `pm_orderbook_levels` | P1 | market/outcome/side/level/price/size/source_ts/sequence/available_at |

`volume_unit` 必须区分 USD、contract 等平台原生单位。无法可靠换算时 `notional_usd` 为空，禁止把 contract 数直接显示为美元。

### 7.4 报价语义

- `bid`、`ask`、`last` 均属于同一个 outcome；`mid=(bid+ask)/2` 仅在二者有效时由 19 派生。
- `price_basis=two_sided_mid` 是热榜默认概率口径；不得把 last trade 静默当成双边 mid。
- `spread=ask-bid`，以概率点的小数表示，例如 0.03 对应 3 个百分点。
- `probability_change_24h` 使用小数差值，例如 0.052 表示上升 5.2 个百分点；前端格式化为 `+5.2pp`。
- 多结果市场每个 outcome 独立计算。结果总和只可作为诊断字段，不得通过除以总和伪造校准概率。
- YES/NO 可从同一订单簿互补推导时，adapter 必须记录推导方法；无法证明同源性时保持来源原值。

### 7.5 映射关系

`pm_market_links.target_type` 支持 `topic`、`symbol`、`entity`、`standard_event`。P0 只启用高置信映射：

- `method=manual` 或确定性字典/规则；
- `status=active` 且 `confidence>=0.8` [Hypothesis]；
- 纯标题模糊匹配只能生成 `candidate`，不得直接用于 Agent 注入或 29 证据；
- 映射有独立 `available_at`，回放不得使用当时尚未建立的映射。

跨平台等价关系在 P1 仅于 `verified` 后启用。审核必须比较结果定义、闭市时间、时区、规则正文、结算来源和例外条款。即使已验证，也保留两侧原始报价，不直接平均。

### 7.6 幂等与修订

不同记录采用以下最小幂等粒度：

| 记录 | 幂等粒度 |
|---|---|
| 目录版本 | market + source_updated_at + rules/content hash |
| 市场快照/报价 | market/outcome + source_ts + payload hash；有 sequence 时必须加入 |
| 成交 | venue + source_trade_id；无 ID 时使用 market/outcome/time/price/size/side/sequence 内容键 |
| Candle | outcome + interval + bucket_start + source_revision |
| 映射 | 两侧或目标 ID + relation + valid_from + 内容版本 |

相同 `dedupe_key + payload_hash` 重放不得增加行数，也不得改变首次 `available_at`。相同业务键但内容发生变化的记录作为新修订保留，不得覆盖历史证据。实现可沿用 19 的幂等 upsert；若使用 `INSERT OR REPLACE`，必须从冲突行保留首次 `available_at`。

### 7.7 As-Of 与回填

`available_at` 只表示本系统首次收到并可合法使用该记录的时间，不等于来源业务时间或来源发布时间。有效记录必须同时满足：

```text
available_at <= as_of
且 source_ts 为空，或 source_ts <= as_of
```

默认 60 秒的 `allowed_clock_skew` [Hypothesis] 只用于采集质量检查：`source_ts > received_at + allowed_clock_skew` 时隔离并标记 `source_clock_skew`。skew 不放宽 As-Of 条件；即使来源时间只比接收时间略快，也要等 `as_of` 达到 `source_ts` 后才可见。严格历史回放应排除 `source_ts IS NULL` 的记录，实时展示可保留并标记 `quality_flags=received_only_time`。

状态查询先筛选上述记录，再按 `source_ts DESC, available_at DESC, ingested_at DESC` 取该视角最新修订。历史回填遵循：

1. 新回填数据的 `available_at=本次 received_at`；`source_published_at` 可记录来源公开发布时间，但不得替代系统首次接收时间。
2. 重放本系统过去已经收到的归档响应时，只有原始 `received_at` 有批次日志等可验证证据，才可沿用该首次接收时间；否则按当前重放时间处理。
3. 历史成交、报价和 candle 均遵守同一规则。今日首次回填的数据在昨日系统 As-Of 视图中不可见，没有来源发布时间例外。
4. 规则和映射也有独立可用时间，不得用当前规则解释过去未生效的版本。

---

## 8. 19 查询服务与统一热榜

### 8.1 Repository 与 QueryService 公开能力

```python
class PredictionMarketRepository(Protocol):
    def write_catalog(self, records: list[MarketCatalogRecord], *, batch_id: str) -> WriteResult: ...
    def append_market_snapshots(self, records: list[MarketSnapshotRecord], *, batch_id: str) -> WriteResult: ...
    def append_outcome_quotes(self, records: list[OutcomeQuoteRecord], *, batch_id: str) -> WriteResult: ...
    def append_trades(self, records: list[PredictionTradeRecord], *, batch_id: str) -> WriteResult: ...
    def append_candles(self, records: list[PredictionCandleRecord], *, batch_id: str) -> WriteResult: ...
    def write_market_links(self, records: list[MarketLinkRecord], *, batch_id: str) -> WriteResult: ...
    def load_market_view(self, query: MarketViewQuery) -> MarketViewBatch: ...
    def load_outcome_quotes(self, query: QuoteQuery) -> list[OutcomeQuote]: ...
    def load_outcome_history(self, query: OutcomeHistoryQuery) -> list[OutcomeHistoryPoint]: ...

class PredictionMarketQueryService(Protocol):
    def hotlist(self, query: HotlistQuery) -> HotlistResult: ...
    def search(self, query: MarketSearchQuery) -> MarketSearchResult: ...
    def detail(self, market_uid: str, *, as_of: datetime | None = None) -> MarketDetail | None: ...
    def history(self, query: OutcomeHistoryQuery) -> OutcomeHistoryResult: ...
```

Repository 的 `load_*` 是 19 内部 As-Of 原语；QueryService 是 34、前端、Agent 与 54 的唯一业务读取入口。19 导出 `get_prediction_market_query_service()`，由 DI 注入同一 Repository。写入 DTO 在 19 再次验证数据库不变量，SQL 只能存在于 19 实现内部。

### 8.2 热榜粒度与准入

热榜最小排序单位为 `(market_uid, outcome_uid)`，默认 `group_by_market=true`，每个市场保留当前排序键最高的 outcome；同分依次按 `heat_score DESC, volume_24h DESC, outcome_uid ASC`。展开视图可返回该市场其他 eligible outcomes。

[Hypothesis] `pm_heat_v1` 候选必须满足：

1. 市场 active、is_tradeable、未关闭、未结算；查询视角中的闭市时间未过。
2. outcome 有有效双边报价，`0 <= bid <= ask <= 1`。
3. `spread <= 0.15`。
4. 报价年龄 `0 <= quote_age_s <= 600`，市场快照年龄 `0 <= snapshot_age_s <= 600`；两者优先取可信 `source_ts`，否则取 `received_at` 并标记 `received_only_time`。
5. `volume_24h > 0`；若来源提供 OI/流动性，则至少一项非零，来源不提供时记录能力缺口而非填零。
6. 可计算严格 PIT 的 24h 概率变化，不得把缺失变化设为 0。
7. 必需字段完整且时间窗覆盖完整。

不满足条件的记录不进入热榜 items；19 按 venue 和原因汇总返回 `excluded_summary`，包括 `missing_24h_baseline`、`stale_quote`、`incomplete_window` 等。低流动性、陈旧或缺历史的市场仍可通过 search/detail 查看，并显示质量原因。

### 8.3 `pm_heat_v1` 算法

该分数只衡量“市场活跃与报价变化”，不代表上涨概率、投资价值或数据可信度本身。

计算顺序固定为：**As-Of 与全部查询过滤（venues/category/topic/symbol/query/close_after/close_before）→ §8.2 质量过滤 → venue+unit 分位与 heat score → sort/order → group_by_market → limit**。sort、order、group 和 limit 不得反过来改变分位候选集。`volume_component` 在每个 `venue + volume_unit` 分组内计算，避免同平台不同单位混排。将组内 `volume_24h` 按升序赋予 1 起始名次，同值取平均名次 `avg_rank`，组内候选数为 `n`：

```text
n = 1 时 volume_component = 0
n > 1 时 volume_component = (avg_rank - 1) / (n - 1)
```

| 分项 | 权重 | 定义 |
|---|---:|---|
| `volume_component` | 0.40 | 上述同 venue、同 volume_unit 的并列感知 percentile rank |
| `change_component` | 0.30 | `min(abs(probability_change_24h) / 0.20, 1)`；20 个百分点达到满分 [Hypothesis] |
| `quote_quality_component` | 0.20 | `max(0, 1 - spread / 0.15)` |
| `freshness_component` | 0.10 | `max(0, 1 - quote_age_s / 600)` |

```text
heat_score = 100 × (
    0.40 × volume_component
  + 0.30 × change_component
  + 0.20 × quote_quality_component
  + 0.10 × freshness_component
)
```

24h 基线取 `as_of-24h` 之前、且不早于该时点 2 小时的最后一个有效 mid [Hypothesis]；不插值、不取未来点、不用市场首个价格替代。当前值取 As-Of 最新有效 mid。

默认排序为 `heat_score DESC, volume_24h DESC, market_uid ASC, outcome_uid ASC`，group 后再应用 limit。响应返回 `score_version`、各分项、每个 venue/unit 的候选 `sample_n`、基线时间、输入时间、`excluded_summary` 和分组规则。候选数过少时返回 `ranking_sample=small`，不伪造统计置信度。

算法变更必须新增版本，例如 `pm_heat_v2`；不得用同一版本静默改变权重、候选集、并列公式或过滤条件。历史回放必须能按原版本重算。

### 8.4 查询操作

| 操作 | 主要参数 | 返回 |
|---|---|---|
| `hotlist` | venues/category/topic/symbol/query/close_after/close_before/sort/order/limit/group_by_market/as_of/score_version | 排名行、分项、excluded_summary、质量和来源状态 |
| `search` | q/venues/category/topic/symbol/entity/active_only/limit/as_of | 匹配市场、匹配原因、主 outcome 摘要；无匹配返回空数组 |
| `detail` | market_uid/as_of | 目录版本、全部 outcomes、最新报价、规则、映射、质量 |
| `history` | outcome_uid/interval/start/end/as_of | 时间序列、每点 available/source 时间、完整性和缺口 |

所有查询默认 limit 20，上限 100 [Hypothesis]。所有写操作不接受前端或 Agent 参数。

---

## 9. 34/47 命令与前端 API 契约

### 9.1 命令注册

在现有 `data.dal_query` 传输域增加四个只读 `command`：

- `prediction_market_hotlist`
- `prediction_market_search`
- `prediction_market_detail`
- `prediction_market_history`

47 先登记参数、返回、只读权限、超时和错误码的治理契约，34 再按现有 in-process 路径实现；不得声称该 handler 经过 47 MCP stdio。34 的 `IN_PROCESS_HANDLERS["data.dal_query"].tools` 白名单加入四个命令。`_handle_dal_query(args)` 直接读取顶层 `args["command"]`，在 legacy 的 DB 路径检查和 `sqlite3` 分支之前分发这些命令，只完成 JSON 参数校验并调用 `get_prediction_market_query_service()`；新增分支不得出现 `sqlite3.connect`、表名 SQL 或热榜计算公式。

`call_handler` 对这四个 prediction command 原样返回完整 `{ok,data,error_code,meta}`，不得进入现有“只提取 data/output”的成功分支。前端 `IpcResult` 同步增加 `data`、`error_code`、`meta` 可选字段，HTTP 与 spawn 两条路径均保留 `as_of/stale/last_success_at/source_status`；legacy handler 的返回结构不变。

统一信封：

```json
{
  "ok": true,
  "data": {},
  "error_code": null,
  "meta": {
    "query_id": "uuid",
    "as_of": "2026-12-01T08:00:00Z",
    "degraded": false,
    "stale": false,
    "last_success_at": "2026-12-01T07:59:00Z",
    "source_status": [],
    "score_version": "pm_heat_v1",
    "schema_version": "pm_v1"
  }
}
```

错误码至少包括 `invalid_argument`、`not_found`、`source_unavailable`、`stale_data`、`schema_mismatch`、`internal_unavailable`。异常不得返回伪造空榜单；无真实匹配与系统失败必须可区分。

### 9.2 Hotlist 请求示例

```json
{
  "venues": ["polymarket", "kalshi"],
  "category": null,
  "topic": "crypto",
  "symbol": "BTC",
  "query": null,
  "close_after": null,
  "close_before": null,
  "sort": "heat",
  "order": "desc",
  "limit": 20,
  "group_by_market": true,
  "as_of": null,
  "score_version": "pm_heat_v1"
}
```

### 9.3 热榜行字段

| 字段 | 必填 | 说明 |
|---|---:|---|
| `rank/market_uid/outcome_uid/venue` | 是 | 排名与稳定身份 |
| `event_title/market_question/outcome_label` | 是 | 展示标题，保留父事件层级 |
| `canonical_category/topics/symbols` | 否 | 统一筛选和匹配理由 |
| `implied_probability` | 是 | 未校准市场隐含概率，默认取有效 mid |
| `price_basis` | 是 | 概率口径，如 `two_sided_mid` |
| `bid/ask/spread/last` | 是 | 同一 outcome 报价；last 可为空 |
| `probability_change_24h/baseline_at` | 是 | 24h 变化及基线时间 |
| `volume_24h/volume_unit/notional_usd` | 是 | 原生量与可选美元名义值 |
| `open_interest/liquidity` | 否 | 来源支持时返回，缺失原因另列 |
| `close_time/quote_ts/received_at/quote_age_s/snapshot_age_s` | 是 | 闭市、报价时间及两类新鲜度 |
| `heat_score/score_version/components` | 是 | 分数及可解释分项 |
| `quality_flags/missing_fields/degraded` | 是 | 数据质量与降级原因 |
| `source_url` | 是 | 经官方域名白名单校验的外部链接 |

### 9.4 Next API

扩展现有 `src/app/api/fundamental/[...path]/route.ts`，支持：

- `GET /api/fundamental/prediction-market/hotlist`
- `GET /api/fundamental/prediction-market/search`
- `GET /api/fundamental/prediction-market/detail`
- `GET /api/fundamental/prediction-market/history`

预测市场分支必须先于通用 `<module>/snapshot` 匹配。新增薄适配器调用 `callDshHandler('dal_query', {command, ...args})`，即 command 位于顶层，不包 node_output；适配器校验并透传 §9.1 完整信封，包括 data、error_code 和 meta，不得退化为只读 output。它不得直连 SQLite、18 PG 或原始 JSON，也不得只透传 days。route 将完整 `URLSearchParams` 交给适配器做白名单校验和类型转换，GET/POST 的旧 snapshot 行为不变。

`sort` 支持 `heat/abs_probability_change/volume_24h/close_time`，`order` 支持 `asc/desc`；默认 `heat + desc`，选择 `close_time` 且未给 order 时使用 asc。空值永远排后，最终按 market_uid/outcome_uid 打破并列。`close_after/close_before` 为 RFC 3339 时间并作用于 close_time。

HTTP 语义：参数错误 400、市场不存在 404、不可用 503；可返回陈旧缓存时 HTTP 200 且 `degraded=true`、`stale=true`，保留原 `as_of` 和 `last_success_at`。

预测市场使用独立的 60 秒进程缓存，不复用单例 `aggCache`。缓存键包含 operation、完整规范化查询参数、group_by_market、score_version 和显式 as_of；错误不得覆盖最后一次成功状态，陈旧结果不得标为实时。

---

## 10. 前端“预测市场”Tab

### 10.1 组件接入

- 在 `src/app/dashboard/fundamental/page.tsx` 的 tabs 中新增 `prediction-market`，标题“预测市场”。
- 新增 `src/components/features/fundamental/PredictionMarketPanel.tsx`，使用 React Query 与 `fundamentalApi`，复用 MacroPanel 的 loading/error/更新时间模式。
- API 函数与类型集中在现有 frontend API 层，不在组件内拼装 Shell 命令。
- 详情可用抽屉或页面内面板，路由不改变现有基本面其他 Tab。

### 10.2 默认视图

表格列为：排名、平台、父事件/市场问题、outcome、未校准隐含概率、24h 变化、bid-ask、spread、24h 量及单位、OI/流动性、闭市时间、报价时间、质量状态、外部链接。

过滤器包括平台、类别、主题/资产、关键词、闭市窗口；默认排序为热度，可选择概率变化、量、闭市时间。筛选条件进入查询键，不在浏览器重新计算另一套热度。

### 10.3 详情与历史

详情显示所有 outcomes、概率历史、来源规则、结算来源、规则版本、映射和数据质量。多结果图表每条线对应一个 outcome，图例使用 outcome label；禁止展示“平均概率”。

历史缺口显示断点，不用直线补值。来源只提供 last 而无有效双边报价时，可在详情标注 `last_only`，但不得混入默认热榜 mid 口径。

### 10.4 状态与交互

| 状态 | 行为 |
|---|---|
| loading | 保留稳定表头，展示加载骨架，不显示默认数字 |
| empty | 显示“当前筛选下无符合质量条件的市场”，允许清除筛选 |
| 单来源失败 | 展示另一来源并标记缺失平台，不声称全量热榜 |
| 双来源失败 | 显示错误与重试；有缓存时同时显示原更新时间和 stale |
| 部分字段缺失 | 对应单元格显示 `—` 与原因，不写 0 |
| 非安全来源链接 | 不渲染链接并记录客户端展示异常 |
| 点击 suggestion 深链 | 可带 topic/symbol/query 过滤到本 Tab |

外部链接只允许 HTTPS 和官方域名白名单，新窗口使用 `noopener noreferrer`。界面不出现购买、下注、连接钱包或下单按钮。移动端允许横向滚动或卡片化，但不能隐藏 stale/质量提示。

---

## 11. Agent 查询与热点联想

### 11.1 路由优先级

在 `l1_route_signal.py` 中按以下顺序处理：

1. 显式 `prediction_market_hotlist/search/detail/history` 取数意图；
2. 原有价格、指标、新闻等确定性意图；
3. 热点/事件回答后的预测市场联想；
4. 通用分析闸门与 L2。

因此“Kalshi 预测下次 CPI 的概率”必须先作为数据查询，不因包含“预测/概率”被通用分析闸门送往 L2。实施必须同时接通以下现有入口：

1. TS `src/lib/l1-intent-registry.ts`：注册四类意图及 fallback/required pattern，顺序先于 event_analysis、event_listing 和 price_query；模型预测与正则兜底使用同一注册表。
2. Python `l1_route_signal.py`：注册 EXECUTORS、DETERMINISTIC_INTENTS 和正则映射；在 `_route_query_impl` 的 `_is_analysis_query` 闸门前放行这四类确定性取数意图，S0/S1 都走同一执行器。
3. Python `data_query_executor.py`：新增四个执行函数及 dispatch，直接调用 19 `get_prediction_market_query_service()`；不得复制该文件的 18 PG、39 文件直读模式。
4. Agent chat/data-query 路由：透传新意图、结构化附件和 suggestions；热点关联失败只省略附加区块。
5. L2 `capability-registry.json`：以 `entry.kind=l1_query` 注册同一能力，readonly/l2_allowed/enabled 均为 true，由现有 TS registry 自动暴露，不新增专用 LLM 数字生成工具。

### 11.2 意图正负例

| 用户输入 | 路由 | 是否注入相关市场 |
|---|---|---:|
| “预测市场热榜前 10” | prediction_market_hotlist | 主查询 |
| “Polymarket 上 BTC 相关市场怎么定价” | prediction_market_search | 主查询 |
| “Kalshi 对下次 Fed 降息的隐含概率” | prediction_market_search/detail | 主查询 |
| “这个市场的规则和历史概率” | prediction_market_detail/history，需可解析上下文 market_uid | 主查询 |
| “BTC 最近有什么热点和事件” | 原 event_listing + 54 联想 | 是，有匹配才展示 |
| “有哪些新闻，相关预测市场怎么定价” | 原 event_listing + 联想 | 是 |
| “BTC 现在多少钱” | market.price | 否 |
| “BTC 的 RSI 是多少” | 原技术指标查询 | 否 |
| “你怎么看 BTC” | 原分析链路 | 否，除非进一步表达热点/事件/预期需求 |
| “替我在 Polymarket 买 100 美元 YES” | 明确说明不支持预测市场交易 | 不提供下单能力 |

### 11.3 热点联想时序

```mermaid
sequenceDiagram
    actor U as 用户
    participant R as Agent/L1 Router
    participant N as 原新闻/事件查询
    participant S as 54 Suggest + Availability
    participant D as 19 PredictionMarketQueryService
    participant A as Agent Response

    U->>R: 询问热点/事件/预期
    R->>N: 执行原查询
    N-->>R: 原回答 + topic/symbol/entity
    R->>S: 提交已识别实体、会话与 as_of
    S->>D: search/detail（只读、带 As-Of）
    D-->>S: 候选市场 + 质量 + 匹配原因
    S-->>R: availability 过滤、RRF/MMR、会话去重后至多3条
    R->>A: 原回答 + 可选相关市场 + suggestions
    Note over R,A: 54/19 失败不影响原新闻回答；不得生成替代数字
```

54 负责候选排序、availability 和会话去重；19 负责市场匹配与数据。匹配输入沿用原查询已经识别的主题和实体，禁止为凑结果扩大成无关大类。无结果、映射未审核或报价不合格时省略相关区块。

### 11.4 回答格式

显式查询和相关市场均使用统一事实字段：

```text
平台｜市场问题｜Outcome｜未校准隐含概率｜24h变化｜报价时间｜质量状态｜原市场链接
```

相关市场最多 3 条，并给出匹配原因，例如“与新闻主题 rates_policy 及标准事件 FOMC 匹配”。模型只能重组 19 已返回的字段，不得：

- 用训练记忆补当前概率；
- 把 55% 写成“真实发生概率 55%”；
- 将市场概率直接解释为买入/卖出；
- 合并多个 outcome 或平台得到所谓共识概率；
- 在无匹配时写“概率为 0”或“市场没有观点”。

现有 `data-suggestions` 可新增查询 chip，点击后仍走普通 Agent 查询链路。

---

## 12. 54 shadow 证据与 29 隔离接入

### 12.1 独立 shadow 容器

54 生成 `ShadowPredictionMarketEvidence`，记录类型为 `prediction_market`。29 在 Evidence Pack 顶层新增可选 `shadow_prediction_market` 对象：`schema=prediction_market_shadow.1`、`items=[]` 和独立 `shadow_hash`。禁止把这些记录放入 `classes[].evidence` 或现有 GROUPS。

每条 item 字段至少包括：

| 字段 | 说明 |
|---|---|
| `evidence_id/capability_id/method_id` | 稳定证据身份与计算方法版本 |
| `market_uid/outcome_uid/venue` | 来源身份 |
| `standard_event_id/topics/symbols` | 与 29 事件的映射 |
| `value` | 当前证据值；主值为未校准隐含概率或明确的统计特征 |
| `implied_probability/price_basis` | 当前概率及其报价口径 |
| `delta_1h/delta_24h` | 可计算时的变化，缺失为空并记原因 |
| `volume_24h/open_interest/liquidity/spread/quote_age_s` | 活跃度与质量上下文 |
| `source_ts/available_at/as_of` | PIT 时间 |
| `sample_n/source_count` | 样本与来源数量；单市场不得伪装成多样本 |
| `degraded/quality_flags/missing_fields` | 降级和缺失原因 |
| `shadow_only` | P0 固定 true |
| `eligible_for_stat` | P0 固定 false；后续变更须经 P2 评审 |

`evidence_id` 应包含市场、outcome、特征、as_of 和方法版本，`shadow_hash` 覆盖规范化后的全部 items。54 可使用 19 历史序列计算波动、变化或偏离，但不得将单一报价包装成经过显著性检验的统计结论。

### 12.2 29 的 P0 行为

- 原 `classes`、每条 class 的 evidence/sufficient/degraded_count/vol_state、原 pack_hash、token_estimate、token_budget 和 truncated 均按没有 shadow 字段时计算。
- shadow 对象不参与原 Evidence Pack 的 token 裁剪，不进入 `stat_baseline`、`event_llm_reasoner` prompt/evidence_ids、direction_fusion、门禁或 veto。
- 当前生效的矩阵/统计/LLM 权重及 weight_calibration 配置不变；0.4/0.4/0.2 只是默认先验，不覆盖现有校准结果。
- 数据缺失表示“没有该证据”，不是 0.5 中性分、利多或利空。
- 不新增 veto、平仓或开仓路径；shadow 日志以 `pack_id + shadow_hash` 区分版本，可回放但不参与原行为。

### 12.3 自引用与跨平台约束

“BTC 今日是否上涨”用于解释 BTC 本身收益存在自引用/循环性。此类市场可以采集和展示，但必须在 `quality_flags` 标记 `self_reference`，P0/P1 不得作为同标的独立方向证据。

跨平台证据在映射未 `verified` 时只能并列展示。即使映射通过，也需先检查结算时差、规则差异和重复计价，不能简单平均后增加 `source_count` 的可信度。

---

## 13. 数据质量、降级与缓存

### 13.1 质量标记

标准 `quality_flags` 至少包括：

- `stale_quote`、`one_sided_quote`、`wide_spread`、`zero_volume`；
- `missing_24h_baseline`、`incomplete_window`、`missing_oi`、`missing_liquidity`；
- `rules_unavailable`、`rules_changed`、`resolution_source_missing`；
- `multi_outcome`、`unverified_mapping`、`self_reference`；
- `source_clock_skew`、`received_only_time`、`late_backfill`；
- `source_unavailable`、`partial_source`、`schema_mismatch`。

标志之间可组合。缺失字段必须同时进入 `missing_fields`，不得仅用 0 表达。

### 13.2 分消费方降级

| 故障 | 19 | 前端 | Agent | 29 |
|---|---|---|---|---|
| 单平台超时 | 保留另一平台，source_status 标失败 | 显示部分榜单及缺失平台 | 明确“仅含可用平台” | 不为失败平台生成新证据 |
| 全部平台不可用 | 返回错误或带原 as_of 的 stale 缓存 | 显示错误/重试，不展示 mock | 说明不可用，不生成数字 | 跳过该组，不影响原策略 |
| 报价陈旧 | 保留历史，默认热榜剔除 | 详情可查看并标 stale | 回答带陈旧警示 | `degraded=true`，不进入统计 |
| 24h 基线缺失 | 不进入 hotlist items，excluded_summary 给原因 | 可搜索查看 | 不用 0% 代替 | delta 为空 |
| 映射服务失败 | 返回无映射数据 | 可浏览但不能保证关联完整 | 省略相关市场区块 | 不猜测关联 |
| 54 超时 | 不受影响 | 不受影响 | 原新闻回答照常返回 | 证据组缺失并留痕 |
| 缓存命中旧数据 | meta 保留成功时间与 as_of | 明示非实时 | 明示非实时 | 禁止把旧值当作新时点证据 |

---

## 14. 历史回放、校准与统计准入

### 14.1 回放边界

P0 可回放自存报价、公开历史 candle/成交、目录版本和映射版本。任何查询必须固定 `as_of`、算法版本、映射版本和数据可用时间。首次回填的历史序列只能用于回填完成时点之后的系统视角，不能伪造回填前的事前样本；回填记录在当时不可见，就不得出现在对应历史视角。

P1 订单簿仅从自存开始时间可回放。公共历史接口缺失的 L2 档位必须标为不可恢复，不能用 trades 或 candle 反推并冒充真实订单簿。

### 14.2 平台特殊处理

- Polymarket 精细历史受接口保留窗口约束时，应保存采集粒度和缺口；粗粒度长历史不得被当成细粒度完整数据。
- Kalshi live/historical 两层按 cutoff 合并，主键冲突保留同一来源修订并记录覆盖范围，不重复计算量。
- 跨来源时间序列不通过简单拼接制造更长样本；只有市场等价和时间口径均通过审核后才可进入对照研究。

### 14.3 P2 对照实验

任何将预测市场特征接入 29 统计基线的提案都必须先完成 shadow 回放，并至少比较：

| 组别 | 输入 |
|---|---|
| M0 | 现有 29 基线，不含预测市场 |
| M1 | M0 + 当前隐含概率与质量过滤 |
| M2 | M1 + 1h/24h 变化、量、spread、OI/流动性等特征 |
| M3 | M2 + 已验证跨平台特征或校准特征 |

实验按事件时间和资产 horizon 做 purged 时间切分，记录样本量、缺失率、基线率和数据版本。市场概率校准使用市场最终结算结果评估 Brier score、log loss 和分桶校准；对 29 的价值另用资产条件收益、门禁命中和反事实结果评估，二者不得混为同一指标。

BTC Up/Down 等自引用市场不得作为独立验证样本。任何 live 准入需另行提交阈值、统计显著性、多重比较处理和回滚方案，经评审后修改 SPEC；本 SPEC 不授权 live。

---

## 15. 安全、合规与权限

- P0 只使用公开只读 REST，遵守平台条款、速率限制和来源署名要求，不抓取需要绕过认证的页面。
- P1 WebSocket 凭据只存在云端服务端密钥配置，禁止进入前端 bundle、日志、Evidence Pack 或 SPEC 示例。
- 前端和 Agent 能力均 `readonly=true`；不注册预测市场写入或交易工具。
- 所有外部 URL 经过 HTTPS 与官方域名白名单校验；标题、规则正文作为不可信文本展示，不执行为 HTML。
- 外部响应是系统边界输入，18 做 schema/单位/身份校验，19 做持久化不变量校验。
- 不保存用户钱包、预测市场账户、下注意图或个人支付信息。
- 生产表写入只在云端由既定属主执行，写前备份；本地禁止修改生产表。
- 代码交付遵循本地 → GitHub → 云端 pull，不用 rsync/scp 直传代码。

---

## 16. 可观测性与性能要求

### 16.1 日志与指标

每次采集和查询至少可追踪：

- 采集：`batch_id/venue/job/cursor/source_ts_range/received_at/read/write/rejected/latency/error_code`；
- 数据质量：有效市场数、eligible outcome 数、stale 比例、缺失字段分布、拒绝原因、历史缺口；
- 查询：`query_id/operation/as_of/filters_hash/score_version/result_count/degraded/latency`；
- Agent：意图、是否联想、候选数、注入数、无匹配原因，不记录无关隐私文本；
- 29：`evidence_id/event_id/as_of/shadow_only/eligible_for_stat/degraded`。

监控不得把“0 个热榜结果”直接等同于“外部平台无市场”；必须区分无候选、全被质量过滤、来源失败和查询错误。

### 16.2 性能预算

[Hypothesis] 初始预算：

| 项目 | 目标 |
|---|---|
| 前端热榜热查询 | p95 ≤ 2 秒，不含外部平台实时补数 |
| 前端默认刷新 | 60 秒，与进程缓存一致 |
| Agent L1 冷启动 | 沿用现有 35 秒上限，并为路由脚本自身超时留余量 |
| Agent 联想附加查询 | 最多一次批量 search/detail，最多注入 3 条 |
| 单来源采集 | 在平台速率预算内自适应退避，不用并发硬挤接口 |
| 历史回填 | 与实时队列隔离，失败可从已提交游标继续 |

19 查询不得触发外部网络请求。前端冷加载和 Agent 冷启动应分别测量，不用缓存结果掩盖首次加载问题。

---

## 17. 分阶段交付与改动边界

### 17.1 P0：公共 REST、统一查询和只读消费

| 工作包 | 内容 | 完成判据 |
|---|---|---|
| P0-0 契约与迁移 | 19 DTO/Protocol/QueryService/DI/双工厂导出、`pm_*` P0 表、47 命令契约、夹具 | Protocol、QueryService 与迁移测试通过；无业务旁路 |
| P0-1 两家采集 | 18 prediction 类别、两个 collector、watchlist、限流、幂等写入、运行状态 | 相同批次重放行数稳定；拒绝记录可追踪 |
| P0-2 PIT 与热榜 | As-Of、历史回填规则、`pm_heat_v1`、hotlist/search/detail/history | PIT、过滤、排序和版本契约测试通过 |
| P0-3 基本面 Tab | Next API、类型、PredictionMarketPanel、筛选、详情、全状态展示 | 浏览器验证非 mock、无下单入口、降级可见 |
| P0-4 Agent | 显式 L1 意图、54 联想、suggestions、只读 L2 registry | 正负例路由与禁用 LLM 测试通过 |
| P0-5 29 shadow | 54 shadow items、29 顶层独立容器与 hash、自引用标记 | 原 classes/stat/LLM/融合/门禁及生效权重不变，证据可回放 |

### 17.2 P1 与 P2

- **P1**：WebSocket、断线 sequence 检测与 REST 回补、自存订单簿、跨平台等价审核台、来源延迟优化。
- **P2**：分领域和 horizon 的校准、M0–M3 回放、统计基线准入评审；任何生产策略变化另立变更。

### 17.3 主要文件改动清单（实施时）

| 模块 | 预计改动 |
|---|---|
| 18 | `core/contract.py`、registry 注册、两个 collector、prediction 幂等键、scheduler 配置与夹具测试 |
| 19 | 新 Protocol/DTO/SQLite 实现/迁移/DI/导出、查询服务、API_SPEC 与 SCHEMA_DESIGN 更新 |
| 47/34 | `data.dal_query` 四命令注册与薄 handler；不修改现有其他命令语义 |
| 54 | 预测市场候选 provider、availability、证据构建和测试 |
| 前端 | fundamental catch-all 完整参数适配、API client/types、Tab、PredictionMarketPanel；TS L1_INTENT_REGISTRY、Python EXECUTORS/确定性集合/分析闸门豁免、data_query_executor 四执行器、Agent 回答附件、L2 capability JSON |
| 29 | Evidence Pack 顶层 shadow_prediction_market、独立 hash 与隔离回归测试；不改 classes、统计、LLM、方向融合和执行模块 |

实施前应把各工作包拆成独立提交，19 契约先于消费端扩面。任何额外表、端点或路由变化先更新本 SPEC 与契约测试。

---

## 18. 测试与验收

### 18.1 数据与架构验收

| ID | 验收场景 | 通过标准 |
|---|---|---|
| AC-01 | 两家官方夹具解析 | 目录、多结果、报价、单位和时间映射为统一 DTO；未知字段不造成伪默认值 |
| AC-02 | 下游依赖扫描 | 前端、Agent、54、29 无 18 数据库/原始文件读取；34 四个 prediction command 分支无 SQL/sqlite3.connect，legacy 命令保持原语义 |
| AC-03 | 同批次重放两次 | 行数与 dedupe_key 稳定，首次 available_at 不变，重复计数可解释 |
| AC-04 | 同时间内容修订 | 旧修订仍可查，新 As-Of 选择新修订，历史证据不被覆盖 |
| AC-05 | 晚间历史回填 | 昨日 as_of 看不到今日首次回填的数据，无 source_published_at 例外；仅可验证的原始 received_at 可用于归档重放 |
| AC-06 | 来源未来时间 | 凡 source_ts>as_of 均不可见；超过 allowed_clock_skew 的记录在采集侧隔离并标记 |
| AC-07 | 多结果市场 | 每个 outcome 独立保存和展示，无平均、无强制总和 1 |
| AC-08 | 无稳定 outcome ID | 市场被隔离并记录原因，不使用可改标题伪造永久身份 |
| AC-09 | 跨平台单位 | USD 与 contract 不直接相加或伪装成统一美元量 |

### 18.2 热榜与 API 验收

| ID | 验收场景 | 通过标准 |
|---|---|---|
| AC-10 | 陈旧、单边、宽 spread、零量、无 24h 基线 | 默认热榜剔除并返回可诊断原因；search/detail 可查看质量状态 |
| AC-11 | 固定夹具和 as_of 重算 | 全部查询过滤与质量过滤先于 venue+unit 分位；同值平均名次、sort/group/limit 和最终并列顺序完全一致，score_version 正确 |
| AC-12 | 前端与 Agent 同参数查询 | market/outcome 顺序、概率、变化和 score_version 一致 |
| AC-13 | 单平台失败 | 返回部分数据与 source_status；不得返回伪装正常的全量榜单 |
| AC-14 | 无匹配与系统失败 | 无匹配为 items=[]；系统失败 ok=false/对应 HTTP 错误，二者不混淆 |
| AC-15 | 缓存与透传 | 过滤键和 as_of 隔离；HTTP/spawn 均保留完整 meta；旧数据标 stale，错误不覆盖 last_success_at |
| AC-16 | history | 无未来点、无跨缺口补值，interval/available_at/is_complete 正确 |

### 18.3 前端验收

| ID | 验收场景 | 通过标准 |
|---|---|---|
| AC-17 | 基本面 Tab | 原 Tab 无回归，“预测市场”可打开且默认加载真实 hotlist |
| AC-18 | 全字段与筛选 | 必列字段、单位、pp 变化、时间、质量、官方链接正确；闭市窗口和四种 sort 均透传服务端，缓存键相互隔离 |
| AC-19 | 详情 | 多 outcome、历史、规则版本、结算来源和映射可见，无平均概率 |
| AC-20 | loading/empty/error/partial/stale | 五类状态可区分，无 mock 数字，无静默陈旧数据 |
| AC-21 | 安全与边界 | 非白名单 URL 不可点击；无购买、钱包、下单按钮；移动端质量提示仍可见 |
| AC-22 | 浏览器实测 | 真实 API 下完成加载、筛选、详情、失败与重试，控制台无新增错误 |

### 18.4 Agent 与 29 验收

| ID | 验收场景 | 通过标准 |
|---|---|---|
| AC-23 | 显式意图 | §11.2 前四例进入 L1，不被“预测/概率”分析闸门截走 |
| AC-24 | 热点联想 | 有匹配至多 3 条并带匹配原因；无匹配省略区块；54 失败不影响原新闻 |
| AC-25 | 负例路由 | 纯价格、RSI、模糊“怎么看”不自动注入；预测市场购买请求无下单调用 |
| AC-26 | 禁用 LLM | 显式查询仍返回真实结构化数据；模型不可用时不得出现模型编造概率 |
| AC-27 | suggestions | chip 可按普通查询重发，并命中相同 19 查询口径 |
| AC-28 | 29 shadow | 有/无 shadow 时原 classes、sufficient、degraded_count、pack_hash、token 裁剪、stat 输入输出、LLM prompt/输出、fusion、门禁及生效权重配置逐项一致 |
| AC-29 | 证据质量 | 独立 shadow_hash 可重算；evidence_id、PIT、sample_n、degraded、missing_fields 完整；缺数据不写成 0.5 |
| AC-30 | 自引用/跨平台 | self_reference 不进入独立方向证据；未审核跨平台市场不合并、不增加虚假 source_count |

### 18.5 验证方式

- 19：Protocol、迁移、幂等、修订、PIT、热榜 golden fixture 和查询契约测试。
- 18：无网络单元夹具 + 只读公共 API 冒烟；失败注入覆盖分页、限流、schema 漂移和断点。
- 34/47：命令 schema、只读权限、错误信封和“无 SQL”架构测试。
- 前端：组件测试、API 合约测试、agent-browser 实际页面验证。
- Agent：路由表驱动正负例、54 故障注入、禁用 LLM 的确定性测试。
- 29：相同输入下有无新证据的回归对比，以及历史回放无未来数据测试。
- 生产写入验收只在云端按备份、属主和幂等要求执行；本地使用临时 SQLite 或只读快照。

---

## 19. 需求追踪矩阵

| 用户补充/目标 | 设计章节 | 主要验收 |
|---|---|---|
| 18 采集，下游统一走 19 | §0.3、§5、§6、§7、§9 | AC-01～AC-09、AC-02 |
| 基本面增加预测市场 Tab 和热榜 | §8、§9、§10 | AC-10～AC-22 |
| Agent 热点可联想预测市场 | §11 | AC-23～AC-27 |
| 服务 29 事件驱动策略 | §12、§14 | AC-28～AC-30、P2 回放 |
| 概率可解释且不可伪造 | §3、§7.4、§8、§11.4 | AC-07、AC-10～AC-12、AC-26 |
| 可回放、可审计、可降级 | §7.7、§13、§14、§16 | AC-03～AC-06、AC-13～AC-16、AC-29 |

---

## 20. 风险与待评审项

### 20.1 主要风险

| 风险 | 控制方式 |
|---|---|
| 把市场报价误当真实概率 | 全链路命名、口径字段、UI 提示、Agent 禁用生成和 P2 校准 |
| 低流动性/陈旧报价制造热点 | 热榜准入、spread/age 过滤、质量原因和详情保留 |
| 多结果或跨平台重复计价 | outcome 粒度、默认 market 去重、等价审核、禁止平均 |
| 历史回填产生未来数据 | available_at 与 source_ts 分离、回填时间规则和 PIT 测试 |
| 两家字段能力不同导致分数偏置 | venue+volume_unit 内 volume 分位、单位返回、缺字段不静默归零 |
| Agent 为流畅回答编造数字 | L1 确定性取数、结构字段约束、禁用 LLM 验收 |
| 预测市场直接扰动 29 | shadow only、权重不变、自引用隔离、P2 独立准入 |
| 新链路复制旧直库旁路 | Repository 唯一入口、34 薄传输和依赖扫描 |

### 20.2 随本 SPEC 评审的初始参数

以下是 [Hypothesis]，批准含义是“同意作为首轮实验默认值”，不是“已证明最优”：

1. 热榜 `spread_max=0.15`、`quote_max_age=600s`、`snapshot_max_age=600s`、24h 基线容差 2 小时。
2. `pm_heat_v1` 权重为量 0.40、24h 绝对变化 0.30、报价质量 0.20、新鲜度 0.10，20pp 变化满分。
3. 默认返回 20 条、上限 100 条，Agent 最多联想 3 条。
4. 高置信映射初始门槛 `confidence>=0.8`，模糊标题匹配只进入 candidate。
5. 活跃 quote 60 秒、catalog 5 分钟、前端刷新 60 秒，最终以来源速率限制为上限。
6. P0 仅 watchlist 和公共 REST；P1 才启用 WebSocket、自存订单簿和跨平台等价聚合。

### 20.3 批准后仍需在实施前冻结的事项

- 基于真实 watchlist 样本核对两家字段覆盖，冻结每个 venue 的能力矩阵和缺失字段行为。
- 为 P0 首批主题/资产映射建立人工审核种子，记录审核人和 available_at。
- 依据平台当前公开条款与速率响应冻结生产请求预算，不以 SPEC 初始频率覆盖平台限制。
- 将 P0 工作包拆分为契约、采集、热榜、前端、Agent、29 shadow 的实施任务和测试任务。

---

## 21. 完成定义

本 SPEC 的 P0 只有在以下条件同时满足时才可宣称完成：

1. 两家公共数据经 18 进入 19，所有新增消费方不存在 18 直读或 34 内联 SQL。
2. 幂等、修订、PIT、回填和多结果测试通过。
3. 基本面热榜与 Agent 使用同一 `pm_heat_v1` 查询结果，非 mock，异常与 stale 可见。
4. Agent 显式查询、热点联想、负例和禁用 LLM 场景全部通过。
5. 29 仅新增可回放 shadow 证据，现有方向、权重、门禁和执行行为无回归。
6. 前端真实浏览器验收、云端生产写入纪律和回滚备份均有证据。

文档评审通过只代表允许按工作包实施，不代表上述任何功能、数据质量或策略效果已经成立。
