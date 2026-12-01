# SPEC — 29 赛道层事件禁开（sector_event_veto）v0.1

> **状态**：已评审（有条件通过）；P0 已落地并部署云端（shadow，未开启拦截）
> **日期**：2026-12-01
> **范围**：29-事件驱动策略系统、50-NN 主矛盾评估器、22-执行引擎中心、39-金融语义蒸馏系统、15-监控告警系统
> **关联**：[TECHNICAL_DESIGN.md](./TECHNICAL_DESIGN.md) v2.1 §6、[SPEC-29二层门禁与新闻驱动-v0.1.md](./SPEC-29二层门禁与新闻驱动-v0.1.md)、[39 SPEC-新闻多维标签与事件分类体系](../39-金融语义蒸馏系统/docs/SPEC-20261130-新闻多维标签与事件分类体系.md)
> **前置硬边界**：29 永久无开仓权；只作用于 50-NN 开仓；只输出"能否执行"，不参与方向评分。

---

## 0. 决策摘要（待确认）

| # | 决策项 | 结论 |
|---|---|---|
| D1 | 赛道范围 | v0.1 **只落半导体链**（ai_memory / foundry / equipment / analog_mcu / eda_ip），其余赛道只建 ID 不建映射 |
| D2 | 判定层级 | 标的 > 赛道 > 类别，三者**或**关系；层级只用于审计归因，不改变拦截语义 |
| D3 | 作用域 | **只拦 50-NN 反向开仓**；不新增平仓来源，不改 23/11 |
| D4 | 阈值 | 赛道独立阈值，先验 `on=0.65 / off=0.50`；必须回放标定后写 `runtime/sector_thresholds.json`，禁止直接套用 0.75/0.55 |
| D5 | 单源可用性 | 允许单源，但必须同时满足：**主体实体明确**（`entities` 命中赛道主体，不要求发布方 `actor`）+ 极性明确 + **≥2 个独立证据维度**；否则不生成 |
| D6 | 标的敞口 | v0.1 只有 `core` 标的参与禁开；`secondary`/`peer_evidence` **不参与**（避免未标定的打折系数） |
| D7 | 契约 | VetoState 升 schema 1.2，**只增不改**；新增 `symbol_targets` 与 `sector_targets` |
| D8 | 灰度 | 仍在 S0 shadow 跑满 30 天 + 准入门槛达标后，才允许人工评审进 S2；S3 不随本 SPEC |
| D9 | 映射治理 | 赛道→标的映射与 50 注册表覆盖率 **≥95%**，缺失即 CI 失败 |
| D10 | 时效 | 赛道冷却 2h；`expires_at = min(赛道半衰期, 24h)`；过期即失效 |
| D11 | 赛道叙事事件 | 新增**叙事通道**：无主体但叙事主题明确时（ai_capex / mem_tight / mem_weak / node_ramp / export_control / equip_orders / analog_destock），必须命中赛道**产品词锚点**、credibility ≥0.5、单源需 ≥3 维证据；方向由叙事规则决定，不随新闻语气；**主体信号优先**，叙事只补赛道空位 |
| D12 | M1 / 方向融合 | 本轮**不接**：叙事证据只在 `sector_targets.evidence.kind/narrative_ids` 暴露，作为后续 M1 消融候选；接入须另立门禁（30 天 shadow + 样本外 Brier 改善 ≥5% + 用户显式批准） |

---

## 1. 背景与问题

### 1.1 事故回放

| 时间（北京） | 事实 |
|---|---|
| 2026-11-30 17:05 | 新闻：美股半导体盘前走高、SK 海力士涨超 6%；39 已识别 `MU`，情绪利好 0.998 |
| 2026-11-30 18:32:00 | 50-NN 产出 MU `short` live 决策 |
| 2026-11-30 18:32:01 | 29 审计：`mode=shadow / state=inactive / targets=[] / events=[]` |
| 2026-11-30 18:32:08 | 实际开空 MU |

### 1.2 为什么现有体系拦不住

| # | 断点 | 现状 |
|---|---|---|
| 1 | 无执行权 | S0 shadow，50/22 的 `enforce=false` |
| 2 | 单源过滤 | `corroboration=0.5 < 0.815`，50 条热榜通过 0 条 |
| 3 | 产业事件被降级 | `market.movers` → `unclassified`，韩国稳市 → 监管类，均为 `tighten_only` |
| 4 | 无赛道/标的契约 | `symbol_hits` 未进 VetoState；`single` scope 不出 `targets` |
| 5 | 强度够不到 | 单源 strength 约 0.1–0.2，远低于 0.55 |

### 1.3 本 SPEC 的定位

在**不改变**现有类别层、不改变平仓纪律的前提下，新增"赛道层"中间表达：

> 事件 → 赛道（sector）→ 赛道内 core 标的 → 反向开仓禁开。

它解决的是**表达粒度**问题，不是放宽证据标准。

---

## 2. 目标与非目标

### 2.1 目标

1. 产业级利好/利空（存储、代工、设备等）能形成**方向明确**的赛道信号。
2. 赛道信号能阻断 50-NN 对该赛道 core 标的的**反向开仓**。
3. 每条拦截可解释：新闻 id、命中证据、映射标的、强度、阈值。
4. 全链路可回放、可标定、可灰度。

### 2.2 非目标

- 不新增开仓、不代下单、不做事件套利；
- 不扩展自动平仓（现有类别层平仓纪律不变）；
- 不改 50 的方向算法与权重；
- 不做全行业大而全分类（v0.1 只半导体链）；
- 不接预测市场（PM 独立 SPEC）。

---

## 3. 术语与本体

| 术语 | 定义 |
|---|---|
| `sector` | 行业/赛道（如 `semiconductor.ai_memory`），与 `asset_class` 正交 |
| `core` | 赛道核心敞口标的，可产生禁开动作 |
| `peer_evidence` | 同业证据标的（如 SK 海力士），**只作证据，不可交易** |
| `polarity` | 新闻对赛道的极性：`positive / negative / mixed` |
| `evidence_dimension` | 独立证据维度：主体 / 产品技术 / 板块表述 / 领涨标的 / 供应链 |
| `sector_strength` | 赛道方向强度 `[0,1]`，独立于类别层 strength |

### 3.1 赛道本体 v0.1

| sector_id | 中文 | 产品/技术关键词 | 主体（含 peer） |
|---|---|---|---|
| `semiconductor.ai_memory` | AI 存储 | HBM、DRAM、NAND、存储涨价、存储芯片、AI 服务器内存 | MU、WDC、STX、SNDK；SKHY、三星电子 |
| `semiconductor.foundry` | 晶圆代工 | 先进制程、3nm/2nm、代工、晶圆厂 | TSM、INTC、GFS；TSMC.TW |
| `semiconductor.equipment` | 半导体设备 | 光刻机、刻蚀、量测、半导体设备 | AMAT、LRCX、KLAC、ASML |
| `semiconductor.analog_mcu` | 模拟与 MCU | 电源管理、射频、MCU、模拟芯片 | TXN、ADI、NXPI、ON、STM |
| `semiconductor.eda_ip` | EDA / IP | EDA、IP 授权、芯片设计工具 | CDNS、SNPS、ARM |

> 映射表以代码 `event_driven/sector_map.py` 为准；上表为可读视图。新增/调整必须过 CI 覆盖率检查。

### 3.2 赛道叙事规则 v0.1（D11）

叙事事件描述"赛道级故事线"而非单一公司事实，常见于无明确主体的产业新闻（如"AI 服务器需求带动 DRAM 涨价"）。

| rule_id | 方向 | 触发词（示例） | 适用赛道 |
|---|---|---|---|
| `ai_capex` | long | 资本开支 / 资本支出 / CAPEX / 数据中心 / 算力 / AI服务器 / 云计算 / 军备竞赛 | ai_memory、foundry、equipment |
| `mem_tight` | long | 涨价 / 供不应求 / 缺货 / 减产 / 合约价上涨 / 供应紧张 | ai_memory |
| `mem_weak` | short | 降价 / 走跌 / 合约价下跌 / 去库存 / 库存调整 / 库存高企 / 砍单 / 需求疲软 | ai_memory |
| `node_ramp` | long | 2nm / 3nm / 先进制程 / 量产 / 良率 / 先进封装 / CoWoS | foundry |
| `export_control` | short | 出口管制 / 实体清单 / 禁令 / 限制出口 / 许可证 / 制裁 | equipment、eda_ip |
| `equip_orders` | long | 设备订单 / 订单积压 / 订单回暖 | equipment |
| `analog_destock` | short | 去库存 / 库存调整 / 需求疲软 / 砍单 | analog_mcu |

生成门槛（全部满足）：

1. 命中 ≥1 条叙事规则（同一赛道内多条规则方向必须一致，否则视为 `mixed` 不生成）；
2. 命中该赛道**产品词**（`SECTOR_DEFS[sector].keywords`）作为锚点，禁止仅凭"半导体板块"外溢；
3. `credibility ≥ 0.5`（比主体通道 0.4 更严）；
4. 单源（`source_count<2`）时证据维度 ≥3（叙事 + 产品 + 板块/供应链/领涨），多源时 ≥2；
5. 与标题涨跌方向冲突 → `mixed` 不生成。

方向由叙事规则决定，**不采用新闻语气**：例如"内存涨价推高下游成本"对下游是利空语气，但对存储赛道是 `long`。


---

## 4. 设计

### 4.1 数据流

```text
39 hot_news.json（top50）+ news_digest.json（窗口内近期）
    ▸ item 字段：title / tags / entities(role,confidence) / symbols / scope /
                  sentiment / importance / source_count / published_at
    ▸ 两路按 event_id 去重，hot_news 优先
        │
        ├─► 既有类别层 news_event_source（不改语义）
        │
        └─► 赛道分类器 sector_map.classify(item)
                 │  输出 SectorSignal(sector_id, polarity, confidence, evidence, leader)
                 ▼
            sector_map.aggregate(窗口内信号)
                 │  输出 sector_targets[]（direction/strength/expires_at）
                 ▼
            event_gate_runner（合并类别 + 赛道 + 标的，写 VetoState 1.2）
                 ▼
      veto_reader.evaluate_symbol_veto（三层判定）
                 ▼
        50 veto_constraint（第一层） / 22 event_veto（第二层）
```

### 4.2 事件 → 赛道识别

**输入字段（现状可用）**：`hot_news` item 的 `title`、`tags.event_class/event_type/topics`、`entities[]`（含 `role`、`confidence`）、`symbols`、`scope`、`sentiment`、`importance`、`source_count`。

> 已核实：`hot_news.json` 由 `39/scripts/gen_semantic_events.py:525` 生成，item 含 `tags/entities/symbols/scope`；`tags.sector` **尚未实现**，故 v0.1 不依赖该字段。

**识别优先级（命中即停，记录命中维度）**：

| 顺序 | 规则 | 证据维度 |
|---|---|---|
| 1 | `entities[].role ∈ {subject, object, peer}` 且名称/代码命中赛道主体表 | 主体 |
| 2 | 标题/正文命中赛道产品技术关键词（如 HBM、DRAM、存储芯片） | 产品技术 |
| 3 | 标题命中板块表述（半导体、芯片股、存储板块、费城半导体） | 板块 |
| 4 | 标题命中供应链关系（扩产、缺货、涨价、断供）且主体属于该赛道 | 供应链 |
| 5 | 未命中 | 不生成（禁止猜测） |

**极性判定**：

```text
polarity = sign(sentiment.score - 0.5) 与标题涨跌词一致 → positive/negative
两者冲突 → mixed（不生成禁开）
方向词缺失且 score ∈ [0.45, 0.55] → mixed
```

**scope 处理（修复 `single` 被丢弃）**：

- `macro/broadcast`：按既有类别逻辑，不生成赛道信号（避免宏观事件被包装成赛道）；
- `single`：仅当命中赛道规则且满足 D5 时，生成赛道信号；否则维持"只写 `symbol_hits`"；
- `multi`：逐 symbol 映射，同时生成赛道信号。

**叙事通道（D11，新增）**：

- 在主体通道之外，对**无主体命中本赛道**的新闻执行叙事识别；主体通道已命中该赛道时，叙事只作为附加证据（`dimensions += narrative`），不单独计权；
- 叙事信号要求：命中 `NARRATIVE_RULES` + 赛道产品词锚点 + credibility ≥0.5；
- 单源叙事（`source_count<2`）必须 ≥3 维证据；多源叙事 ≥2 维即可；
- 叙事方向由规则决定，与新闻语气解耦；同赛道多条叙事规则方向相反 → `mixed` 不生成；
- `macro/broadcast` 不作为叙事通道的排除条件（叙事本身常为产业级），但**必须**满足上述锚点与证据门槛；
- 聚合时主体信号优先：同一赛道已有主体信号，叙事信号不参与方向投票，避免叙事噪声把主体信号判成冲突丢弃。

**tighten_only 继承（安全，但不误伤市场异动）**：

- 赛道层**不继承**"`actor` 缺失"导致的 `tighten_only`：市场异动类新闻（如 `market.movers`）天然无发布主体，若一刀切会永久失效；
- 仅以下两种情形禁止生成赛道 target：
  1. `credibility < 0.4`（喊话级）；
  2. `polarity == mixed`（方向矛盾）；
- 主体缺失的补偿门槛：必须命中 **≥2 个独立证据维度**（产品技术 / 板块 / 领涨 / 供应链），且 `polarity_confidence ≥ 0.6`；
- `tighten_only` 仍原样写入审计，供回放评估"放宽了多少"。

> 依据：11-30 原文为 `market.movers`，`actor` 缺失但主体（SKHY）、板块（半导体）、领涨（+6.2%）三维度齐全；若继承 `tighten_only` 则 A1/A2 必然不成立，与设计目标自相矛盾。

### 4.3 赛道 → 标的映射

| 约束 | 规定 |
|---|---|
| core 才参与 | 只有 core 标的进入 `sector_targets.symbols` |
| peer 仅证据 | `peer_evidence` 写入 `evidence.peers`，不产生任何订单动作 |
| 注册表对齐 | core 必须存在于 50 注册表；覆盖率 <95% → CI 失败 |
| 非美股 | 韩股/台股只作领先证据；按"最近收盘"处理，禁止当实时价格 |
| 变更流程 | 映射改动需附回放影响评估（至少 30 天） |

> 已核实：`MU` 出现在 50 的 control fixtures（如 `50-NN主矛盾评估器/fixtures/control_snapshots/control_baseline-001.json:2655`）；开工前仍需以**正式注册表**复核全部 core 标的。

### 4.4 赛道强度

```text
raw = 0.30·importance_norm
    + 0.25·polarity_confidence
    + 0.15·corroboration_norm
    + 0.15·leader_move_norm
    + 0.15·breadth_norm

sector_strength = raw · exp(-ln2 · age_h / half_life_h)
```

| 分量 | 定义 | 缺失处理 |
|---|---|---|
| `importance_norm` | `importance/100`，截断 [0,1] | 缺失 → 0.5 |
| `polarity_confidence` | `0.6·min(1, 2·|sentiment.score−0.5|) + 0.4·mean(entities[].confidence)` | 任一缺失 → 用可用项替代；全缺 → 不生成 |
| `corroboration_norm` | `min(source_count,3)/3` | 缺失 → 1/3 |
| `leader_move_norm` | 领涨标的涨跌幅：2%/4%/6% → 0.3/0.6/1.0，封顶 1.0 | 缺失 → 权重按比例重分配 |
| `breadth_norm` | 赛道内被提及 core+peer 数：1→0.4、2→0.7、≥3→1.0 | 缺失 → 0.4 |
| `half_life_h` | 赛道半衰期：ai_memory 24h、foundry 48h、equipment 36h、analog_mcu 36h、eda_ip 48h | 缺失 → 24h |

**阈值**：

- 先验 `sector_on=0.65 / sector_off=0.50`（滞回，防抖）；
- 标定：用 30 天新闻回放网格搜索，目标函数 = 拦截胜率 − λ·误拦率，λ=1.0；
- 标定产物 `runtime/sector_thresholds.json`，启动时读取；缺失回退先验并标 `degraded`。

### 4.5 衰减与过期

- `expires_at = min(发布时间 + half_life, 生成时刻 + 24h)`；
- 同一赛道出现新 `event_id` → 重置脉冲起点（与类别层一致，单次计权）；
- 过期 target 由 runner 剔除，并写审计 `expired=true`；
- **写入/移除阈值**：`sector_strength ≥ on(0.65)` 才写入 `sector_targets`；已存在的 target 仅在 `< off(0.50)` 或过期时移除（滞回，防抖）。

### 4.6 判定规则（veto_reader）

```text
输入：symbol, order_direction, view(VetoState 1.2)

1. 若 view.mode != live 或 !enforce → 放行（S0/S1 行为不变）
2. 若 view.state == conflict → 放行 + 告警（不猜方向）
3. 标的层：symbol_targets 中 symbol 命中且 direction 与订单相反且 strength ≥ on
   → veto, layer=symbol, reason=EVENT_SYMBOL_VETO_29
4. 赛道层：sector_map.sectors_of(symbol) ∩ sector_targets 命中，方向相反且 strength ≥ 赛道 on
   → veto, layer=sector, reason=EVENT_SECTOR_VETO_29
5. 类别层：沿用现有 check_veto → reason=EVENT_VETO_29
6. 都未命中 → 放行
```

**冲突处理**：

- 同一 symbol 同时命中"赛道 long"与"类别 short"：**赛道优先**（细粒度覆盖粗粒度），审计记录 `shadowed_class=short`；
- 同一 symbol 命中两个方向相反的赛道 target：**只把赛道层标记为 conflict**（`components.sector.conflict=true`），赛道层本轮放行 + 告警 P1；**顶层 `state` 不变**，类别层照常工作（避免赛道冲突连坐全局门禁）；
- `tighten_only` 的 target 永不进入 1–5 任一步的拦截判定。

### 4.7 审计字段

`event_gate_audit.jsonl` 每条新增：

```json
{
  "sector": {"sector_id": "semiconductor.ai_memory", "polarity": "positive",
             "strength": 0.71, "evidence": {"matched": ["SKHY", "HBM"], "dimensions": 2,
             "breadth": 3, "leader_move": 0.062}},
  "layer": "sector",
  "would_block": ["MU:short"],
  "expired": false
}
```

---

## 5. 契约

### 5.1 VetoState schema 1.2（只增不改）

```json
{
  "schema_version": "1.2",
  "symbol_targets": [
    {"symbol": "MU", "direction": "long", "strength": 0.78,
     "event_ids": ["d74ef63edbafdc7f"], "expires_at": "2026-12-01T09:05:12+00:00",
     "evidence": {"matched": ["MU"], "dimensions": 2}}
  ],
  "sector_targets": [
    {"sector_id": "semiconductor.ai_memory", "direction": "long", "strength": 0.71,
     "polarity": "positive", "symbols": ["MU"], "peer_evidence": ["SKHY"],
     "event_ids": ["d74ef63edbafdc7f"],
     "evidence": {"matched": ["SKHY", "HBM", "存储板块"], "dimensions": 3,
                  "breadth": 3, "leader_move": 0.062},
     "thresholds": {"on": 0.65, "off": 0.50},
     "expires_at": "2026-12-01T09:05:12+00:00"}
  ],
  "targets": [ "...schema 1.1 原样保留..." ]
}
```

`components` 新增（不影响 1.1 字段语义）：

```json
{
  "components": {
    "sector": {"available": true, "conflict": false, "degraded": false,
               "thresholds": {"on": 0.65, "off": 0.50}, "as_of": "..."},
    "macro": {}, "news": {}, "m1": {}
  }
}
```

> 赛道冲突只体现在 `components.sector.conflict`；顶层 `state` 仍由类别层决定，避免赛道层故障拖垮整体门禁。

兼容性：

| 组合 | 行为 |
|---|---|
| 新 29（1.2）+ 旧 50/22 | 旧代码忽略未知字段，读 `targets` 正常工作 |
| 旧 29（1.1）+ 新 50/22 | 新代码读不到 `sector_targets` → 跳过赛道层，FAIL-OPEN |
| `schema_version` 缺失 | 按 1.1 处理 |

### 5.2 50-NN 第一层

- `50-NN主矛盾评估器/adapters/veto_constraint.py` 接口不变，`match()` 返回体新增 `layer/reason_code`；
- `tools/run_live.py` 的 `skipped` 记录 `reason_code`（`EVENT_SECTOR_VETO_29` 等）；
- 仍只在生成 live 决策时调用；shadow/观察不受影响。

### 5.3 22 第二层

- `22/event_veto.py` 透传 `layer/reason_code`；网关顺序不变：`shadow → event veto → execution_rights → 13 → 下单`；
- `EVENT_VETO_ENFORCE=0` 仍可整体关闭；
- 平仓路径（`event_veto_close.py`）**不调用**赛道层。

### 5.4 15 监控

| 对象 | 规则 |
|---|---|
| `sector_targets` 数量 | >5 个/轮 → P2 告警（疑似过度触发） |
| 赛道 `components.sector.conflict=true` | P1 告警 |
| 赛道 target 伪造过期 | `expires_at < now` 仍被消费 → P1 |

---

## 6. 安全、失效与噪声

### 6.1 失效策略

- 任何异常（映射缺失、新闻读取失败、解析失败）→ 该赛道不生成，**FAIL-OPEN**；
- VetoState 缺失/超过 300s → 消费方 `inactive + degraded`；
- 赛道目标过期 → 不参与判定；
- 连续 3 轮评估异常且 `mode=live` → 自动降 shadow + 告警（沿用现有机制）。

### 6.2 误拦控制

| 风险 | 控制 |
|---|---|
| 单源误报 | D5：主体+极性+≥2 证据维度 |
| 赛道过宽 | v0.1 只 5 个半导体 sector；核心词表封闭 |
| 重复计数 | 同 `event_id` 单次计权；同赛道 2h 冷却 |
| 方向歧义 | `mixed` 不生成；双向前后矛盾 → conflict 放行 |
| 叙事误映射 | 产品词锚点 + 单源 ≥3 维 + credibility ≥0.5 + 主体信号优先 |
| 映射漂移 | CI 覆盖率 ≥95% |
| 时差 | 韩/台股按最近收盘，不作实时证据 |

### 6.3 kill-switch

- 赛道层独立开关 `EVENT_SECTOR_VETO=0`（默认 1），可单独关闭而不影响类别层；
- 全局 `29_EVENT_GATE_KILL` 仍最高优先级。

---

## 7. 灰度与准入

### 7.1 阶段

| 阶段 | 行为 |
|---|---|
| S0' | shadow 下生成 `sector_targets`，只审计 `would_block`，不拦 |
| S1' | 30 天回放 + shadow 实跑，输出拦截/误拦/机会成本报表，人工评审 |
| S2' | 开启赛道层拦截（仅 50-NN 开仓），仍不平仓 |
| S3' | 不在本 SPEC 范围（若扩展平仓需另立 SPEC） |

### 7.2 准入指标（S1' → S2'）

| 指标 | 门槛 |
|---|---|
| 映射覆盖率（core 在 50 注册表） | ≥95% |
| 拦截胜率（拦截后 4h 价格方向与订单相反） | ≥55% |
| 误拦率（被拦订单本会盈利） | ≤40% |
| 触发频次 | ≤3 赛道事件/日（P95） |
| 新闻→VetoState 更新延迟 | P95 ≤10 分钟 |
| 非 50-nn 订单被拦 | 必须为 0 |
| 平仓被赛道层影响 | 必须为 0 |

> 任一门槛不达标 → 不进入 S2'，继续 shadow 并修规则。

### 7.3 M1 / 方向融合准入（D12）

用户确认的门禁（2026-12-01），**未通过前不得进入 M1 特征集或方向票**：

| 目标 | 门槛 | 评估口径 |
|---|---|---|
| M1 消融 | 样本外 Brier 相对改善 **≥5%**，且 4 个扩张窗中 **≥3 窗**不劣于基线 | 叙事特征仅由样本自身 `title` 推导（PIT 安全）；`train_m1` 24h 标签 + embargo |
| direction_fusion | 叙事分数与 matrix / stat 的最大 **\|r\| < 0.30**，且增量 Brier > 0 | 历史样本 `llm` 为空，LLM 路不可用；fusion 为研究代理（0.5/0.5 + 叙事 0.15） |
| 覆盖率前置 | 叙事覆盖 ≥5% 且覆盖样本 ≥100，否则 `insufficient_coverage` | 不训练、不造数 |

**实跑结果（2026-12-01，`ml_data/event_samples_365d.jsonl` 7,066 条）**：

- 叙事覆盖 **0/7,066 = 0.0%** → `m1=insufficient_coverage`、`fusion=insufficient_coverage`；
- **不接 M1、不进方向融合**，保持 veto 证据用途；根因是 M1 样本全集以宏观/加密/ETF 事件为主，标题不含半导体产品锚点；
- 证据：`ml_data/experiments/exp_29_sector_narrative_gain.json`；工具：`scripts/experiments/exp_29_sector_narrative_gain.py`（9 条单测）。
- 后续若要评估，只能先积累半导体赛道样本或另立样本口径，不得放宽覆盖率门禁。

---

## 8. 验收（RED 先行）

| # | 用例 | 期望 |
|---|---|---|
| A1 | 11-30 17:05 原文（含 MU 与 SK 海力士） | 至少 `sector_targets` 生成；MU 空单被拦，`layer=symbol` 优先（两者都命中时只审计一次） |
| A2 | 仅提 SK 海力士/存储涨价，不提 MU | `sector_targets` 生成；MU 空单被拦（`EVENT_SECTOR_VETO_29`） |
| A3 | 仅"半导体板块普涨"无主体 | 不生成（缺主体维度） |
| A4 | `credibility<0.4` 或 `polarity=mixed` 的新闻 | 不生成赛道 target（`actor` 缺失不在此列，按 §4.2 补偿规则） |
| A5 | 只有 MU 多单 | 放行（同向） |
| A6 | 无相关新闻 | 放行（无 target） |
| A7 | 新闻超过半衰期 | 放行（过期） |
| A8 | 来源为 23 或非 50-nn | 放行（作用域外） |
| A9 | 平仓/减仓单 | 放行（路径外） |
| A10 | `single` scope 且命中赛道 | 生成赛道信号（不再丢弃） |
| A11 | 赛道 long 与类别 short 冲突 | 赛道优先，审计 `shadowed_class` |
| A12 | 两个相反赛道 target | 赛道层放行并告警；`components.sector.conflict=true`；顶层 state 与类别层不受影响 |
| A13 | schema 1.1 旧状态文件 | 新读端正常降级，不报错 |
| A14 | 无主体叙事（"AI服务器需求爆发…DRAM 供不应求"） | 生成 `ai_memory` long，`evidence.kind=["narrative"]`，不产生 `symbol_targets` |
| A15 | 叙事词命中但无赛道产品锚点（"AI 资本开支上修"） | 不生成（缺产品锚点） |
| A16 | 单源叙事仅 2 维证据 | 不生成；补板块词达 3 维后生成 |
| A17 | 叙事方向冲突（"DRAM 供不应求但合约价走跌"） | 不生成（`mixed`） |
| A18 | 主体 long 信号 + 反向叙事 short 信号 | 保留主体 long，叙事被丢弃（主体优先，不判赛道 conflict） |

---

## 9. 前置任务（编码前必须完成）

| # | 任务 | 产出 |
|---|---|---|
| T0-1 | 导出 50 正式注册表，核对 5 个赛道的 core 标的 | `runtime/sector_registry_check.json` + 覆盖率 |
| T0-2 | 测量"新闻发布时间 → 29 可读"的延迟分布（近 30 天） | P50/P95 报表；P95>10min 则先修采集时延 |
| T0-3 | 用 11-30 原文跑通离线复现，确认四个失效点均可被新链路覆盖 | 复现脚本 + 对照输出 |
| T0-4 | 定义 `sector_terms` 词表（中英别名、产品词、板块词） | `event_driven/sector_terms.py` 或 JSON |
| T0-5 | 39 字段契约确认（`entities.role/confidence` 可用；`tags.sector` 未实现） | 契约备忘；`tags.sector` 列入 39 P1 |

---

## 10. 变更清单（文件级）

| 文件 | 类型 | 改动 |
|---|---|---|
| `29/event_driven/sector_map.py` | 新增 | 赛道本体、事件→赛道、赛道→标的、强度与阈值 |
| `29/event_driven/sector_terms.py`（或 JSON） | 新增 | 词表与别名 |
| `29/event_driven/news_event_source.py` | 修改 | 产出 `sector_targets`/`symbol_targets`；`single` 升级规则 |
| `29/event_driven/event_gate_runner.py` | 修改 | 合并三层 target、schema 1.2、审计字段 |
| `29/event_driven/veto_reader.py` | 修改 | 三层判定、冲突处理、layer/reason_code |
| `29/run.py` | 修改 | `EVENT_SECTOR_VETO` 开关；阈值文件加载 |
| `50/adapters/veto_constraint.py` | 修改 | 透传 layer/reason_code（接口兼容） |
| `50/tools/run_live.py` | 修改 | skipped 记录 reason_code |
| `22/event_veto.py`、`x1_live_executor.py` | 修改 | 透传 reason_code |
| `22/event_veto_close.py` | 不改 | 平仓路径不含赛道层 |
| `15` 监控配置 | 修改 | 新增赛道告警 |
| `29/tests/test_sector_map.py` 等 | 新增 | 见 §8 |

---

## 11. 任务拆分

### P0（本 SPEC 范围）
- [x] T0-1 注册表覆盖率：core 经 22 `live_symbols.json` 裁剪为 MU/TSM/ASML/ARM（analog_mcu 暂无可交易 core）
- [x] T0-2 时延初测：本地快照 generated_at 与最新 published 相差 0.83h；云端 P95 分布待补
- [x] T0-3 11-30 原文离线复现：类别 targets 为空，赛道 target 命中 `semiconductor.ai_memory`（0.6745），MU 空单被拦
- [x] T0-4 词表：内置于 `event_driven/sector_map.py`（封闭 5 赛道，中英别名）
- [x] T0-5 39 字段契约：`entities(role,confidence)` 可用；`tags.sector` 未实现，列入 39 P1
- [x] `sector_map.py` + 词表 + 单测（`tests/test_sector_map.py` 10 条）
- [x] `news_event_source` 产出赛道/标的 target
- [x] `event_gate_runner` 写 schema 1.2 + `components.sector`
- [x] `veto_reader` 三层判定 + 冲突/过期处理（`tests/test_sector_veto.py` 12 条）
- [x] 赛道叙事通道（D11）：`NARRATIVE_RULES` + 主体优先 + `evidence.kind/narrative_ids`（`tests/test_sector_narrative.py` 10 条）
- [x] 10 天语料回放（2026-11-21~12-01，13,505 条去重）：主体 21 条 target / 13 条过 0.65；叙事新增 2 条候选（equipment long，0.60/0.40），**0 条过阈值、0 条移除既有主体 target**
- [x] 50/22 透传 `layer/reason_code`
- [x] §8 全部 RED 用例转 GREEN（29 域全量回归通过）
- [x] D12 门禁评估脚本 + 365d 实跑：`exp_29_sector_narrative_gain`，覆盖 0/7066 → `insufficient_coverage`，不接 M1/方向融合
- [ ] shadow 30 天报表脚本（`sector_veto_report`，待接入）

### P1
- [ ] 阈值网格标定，替换先验
- [ ] 赛道半衰期按子行业细化
- [ ] 39 输出 `tags.sector` 后切换为优先字段
- [ ] 15 看板：赛道拦截明细

### P2
- [ ] 赛道层扩展平仓（另立 SPEC）
- [ ] 赛道特征进入 M1 消融（D12：需 30 天 shadow + 样本外 Brier 改善 ≥5% + 用户显式批准）
- [ ] 二级赛道（设备/材料细分）

---

## 12. 风险登记

| # | 风险 | 影响 | 缓解 |
|---|---|---|---|
| R1 | 新闻时延 >10min，利好已兑现 | 拦不住或拦晚 | T0-2 先测；必要时提高新闻采集频次 |
| R2 | 误拦导致放弃盈利空单 | 负 alpha | S1' 准入门槛；只拦反向开仓 |
| R3 | 赛道词表覆盖不足 | 漏拦 | 用 30 天回放补词表；39 sector 落地后切换 |
| R4 | 与类别层方向冲突 | 判定歧义 | 赛道优先 + conflict 放行 + 审计 |
| R5 | 映射维护滞后 | 新标的漏拦 | CI 覆盖率 + 变更评审 |
| R6 | 过度触发（每日多赛道） | 交易受限 | 频控 ≤3/日；超限只审计不拦 |

---

## 13. 待确认问题

1. D4 阈值先验 `0.65/0.50` 是否接受作为回放起点？
2. D6 是否接受 v0.1 只做 `core`、暂不做 `secondary` 打折？
3. 赛道层是否需要在 S2' 就给出"每日最多拦截 N 单"的硬上限（建议 N=5）？
4. `peer_evidence`（韩股/台股）是否需要接入行情用于 `leader_move_norm`，还是先用新闻文本涨跌幅？
5. 赛道层直读 `news_digest.json` 是否可接受（窗口 7 天、含 `entities`），还是坚持只用 `hot_news` top50？前者召回更高，后者口径更单一。
6. 叙事词表是否需要扩到 39 `tags.topics` 之外的细分主题（当前 39 的 `tech_ai` 词表不含"存储/内存/DRAM"，叙事识别只能走 29 关键词）？建议列为 39 P1。
7. 叙事通道单源门槛（≥3 维）是否过严？10 天回放仅 2 条候选；若放宽到 2 维，需同时评估误映射率后再定。

---

## 附录 A：与现有能力的关系

| 现有能力 | 关系 |
|---|---|
| 类别层 `targets` | 保留不动；赛道层是更细粒度补充 |
| `tighten_only` | **部分继承**：`credibility<0.4` / `polarity=mixed` 禁止生成；`actor` 缺失不直接否决，由 ≥2 证据维度补偿 |
| `symbol_hits` | 由诊断字段升级为 `symbol_targets` 的输入之一 |
| 政策冷却钟 | 赛道层不参与政策冷却（政策事件走类别层） |
| 平仓纪律 | 不变；赛道层不新增平仓 |
| M1 | 不受影响；赛道特征后续作为候选 |
| 预测市场 | 不受影响 |

## 附录 B：30 天 shadow 报表字段

`runtime/sector_veto_report.json`：
`window / triggers / would_block / blocked_by_sector / blocked_by_symbol / hit_rate_4h / false_block_rate / opportunity_cost_bps / latency_p50 / latency_p95 / conflict_days / per_sector_breakdown`
