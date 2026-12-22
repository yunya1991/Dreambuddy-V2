# SPEC — 29 美股子板块细分与事件推演（v0.2）

> **日期**：2026-12-22　**状态**：Draft（评审修订中，见 [REVIEW](./REVIEW-SPEC-29美股子板块细分与事件推演-v0.1.md)）
> **v0.2 修订（评审 P0）**：①美股子板块改为**强制显式登记、禁止继承**（修 P0-1 跨族外溢）；②`trade_policy` 关键词补「芯片/技术/半导体管制」，作为案例 C1 的前置依赖（P0-2）；③门禁落点改为**新增** `check_sub_sector_veto`（D1/D5）；④子板块沿用 29 `on/off`，不新建阈值文件（D2/P1-3）；⑤空态补 `conflict` / `unregistered`（D3/P1-4）；⑥同向双归属取 `max`（P1-2）。
> **触发**：用户观察到「美国会通过芯片管制法案」在 29 事件推演看板显示「美股无影响」，要求禁止 AI 股开多，并把美股拆为进攻型 AI 全产业链 / 防御股（银行、消费、医疗），同时细拆大宗商品与避险资产。
> **用户已确认四项口径（2026-12-22）**：
> 1. 落地层级 = **新增子板块层**（12 个敞口桶不动，契约只增不改）；
> 2. 美股口径 = **攻防二分 + 可交易池**（只对 OKX 实际可交易标的归类）；
> 3. 商品/避险 = **大宗三拆 + 避险独立组**（能源拆原油/天然气、工业金属拆铜/铝/锂、贵金属拆金/银；避险单列黄金/美债/日元/美元）；
> 4. 方向口径 = **按板块分档**（同一新闻对不同板块可给出相反或中性结论）。
> **关联**：[SPEC-29二层门禁与新闻驱动-v0.1.md](./SPEC-29二层门禁与新闻驱动-v0.1.md)、[SPEC-29赛道层事件禁开-v0.1.md](./SPEC-29赛道层事件禁开-v0.1.md)、[SPEC-29-A类B类事件裁决与统一阈值时间半径-v0.1.md](./SPEC-29-A类B类事件裁决与统一阈值时间半径-v0.1.md)
> **代码基线**：`event_driven/event_asset_matrix.py`（12 桶矩阵）、`event_driven/event_arbiter_adapter.py:361 build_asset_impacts`、`event_driven/veto_reader.py:316 check_sector_veto`、`event_driven/sector_map.py`（现有 5 个半导体赛道）

---

## 0. 问题定义

### 0.1 现象

前端事件推演看板 `AssetImpactBoard` 只渲染 12 个桶，未返回的桶显示「无影响」。美股仅有 `us_index / us_etf / us_stock` 三个桶，因此：

- 「NVDA 该禁多」与「JPM 不该禁」在同一桶内无法区分，只能整桶拦或整桶放；
- 只要新闻未进入有方向的路径（`scope=single` 未命中 / `sub_type` 解析失败 / 事件被误判为 `product_tech`），整个美股三桶同时显示「无影响」，与事实不符。

### 0.2 已核实事实

| 事实 | 位置 |
|---|---|
| 12 个敞口桶，美股三桶各 1 个 | `event_asset_matrix.py:65-78` |
| `trade_policy.escalation` 对美股已有强方向（us_index=-2, us_stock=-2, us_etf=-1） | `event_asset_matrix.py:381-395` |
| 未登记 `sub_type` → `is_tighten_only=True` → 全桶 0 | `event_asset_matrix.py:1206-1213` |
| 只有 6 个桶可拦开仓（crypto×2、us_index、us_etf、us_stock、precious_metal） | `rate_expectation_chain.py:49-57` |
| 现有赛道层仅 5 个半导体子赛道，不含银行/消费/医疗，且以「新闻主体命中」驱动 | `sector_map.py:73-198` |
| 可交易美股个股 28 只、ETF 8 只 | `22-执行引擎中心/config/live_symbols.json` |
| 华尔街见闻快讯 + 深度文章正文已在采集范围 | `18-数据获取中心/data_center/collectors/tradefin/wallstreetcn_collector.py:1-12` |

### 0.3 根因

**分类粒度不足**（不是矩阵缺方向，也不是没抓新闻）。类别层只能表达「美股整体」，无法表达「板块内分化」。

---

## 1. 目标与非目标

### 1.1 目标

1. 在 12 桶之下新增**子板块层**，把 `us_stock / us_etf / energy / industrial_metal / precious_metal` 下钻；
2. 建立 **event_type × sub_type × 子板块** 方向矩阵，实现「芯片管制 → AI 链禁多、银行放行」；
3. VetoState 新增 `sub_sector_targets`（门禁用）与 `sub_sector_impacts`（前端用），**12 桶 `asset_impacts` 保持不变**；
4. 前端事件推演看板支持「资产族 → 子板块」两级展开，并对「无影响」给出原因码，消除误导。

### 1.2 非目标

- 不改 12 桶定义、不改 `asset_impacts` 字段语义（旧前端零改动）；
- 不改 22 域下单网关、不改 50-NN 注册表、不改 M1 训练标签；
- 不新增开仓能力（子板块层只做「拦截/收紧」，沿用「29 永不开仓」）；
- 不为无标的的板块编造门禁动作（消费/公用/铝/锂/日元/美元只做推演展示并标 `no_tradable_member`）。

---

## 2. 子板块清单（按可交易池，SSoT = 40 `asset_classes.py` + 22 `live_symbols.json`）

### 2.1 美股个股（父桶 `us_stock`，28 只）

| 子板块 id | 名称 | 属性 | 成员 | 可拦截 |
|---|---|---|---|---|
| `us_ai_compute` | AI 算力与半导体 | 进攻 | NVDA, AMD, AVGO, TSM, ASML, MU, ARM | 是 |
| `us_ai_platform` | AI 云与平台 | 进攻（核心） | MSFT, GOOGL, AMZN, META, AAPL, NFLX | 是 |
| `us_growth_theme` | 高 β 主题成长 | 进攻 | TSLA, DELL | 是 |
| `us_crypto_equity` | 加密权益代理 | 高 β | COIN, MSTR, HOOD, CRCL | 是 |
| `us_financials` | 银行与资管 | 防御/价值 | JPM, GS, V, BRKB, IBKR | 是 |
| `us_energy_equity` | 能源股 | 价值/通胀对冲 | XOM, CVX, OXY | 是 |
| `us_industrials` | 工业 | 周期 | GE | 是 |

### 2.2 美股 ETF（父桶 `us_etf`，8 只）

| 子板块 id | 名称 | 成员 | 可拦截 |
|---|---|---|---|
| `us_etf_broad` | 宽基 ETF | SPY, QQQ, IWM | 是 |
| `us_etf_semi` | 半导体 ETF | SMH | 是 |
| `us_etf_energy` | 能源 ETF | XLE | 是 |
| `us_etf_health` | 医疗 ETF | XLV, XBI | 是 |
| `us_etf_nuclear` | 核能/铀 ETF | URNM | 是 |
| `us_etf_financials` | 金融 ETF | —（XLF 非 live） | 否 `no_tradable_member` |
| `us_etf_consumer` | 消费 ETF | — | 否 `no_tradable_member` |

> 消费/公用个股当前无 OKX 永续，**不虚构成员**；仅在推演看板保留空板块并标注原因。后续纳入标的时只改 members 表。

### 2.3 大宗商品

| 子板块 id | 名称 | 父桶 | 成员 | 可拦截 |
|---|---|---|---|---|
| `energy_crude` | 原油 | energy | CL, BZ, USO | 否（观察桶） |
| `energy_gas` | 天然气 | energy | NG | 否（观察桶） |
| `metal_gold` | 黄金 | precious_metal | XAU | 是 |
| `metal_silver` | 白银 | precious_metal | XAG | 是 |
| `metal_pgm` | 铂/钯 | precious_metal | XPT, XPD | 是 |
| `metal_copper` | 铜 | industrial_metal | XCU | 否（观察桶） |
| `metal_aluminum` | 铝 | industrial_metal | — | 否 `no_tradable_member` |
| `metal_lithium` | 锂 | industrial_metal | — | 否 `no_tradable_member` |

> `energy / industrial_metal` 在 `RISK_BUCKETS` 之外，子板块继承「只观察不拦」；若后续升级为可拦桶，只改 `RISK_BUCKETS` 与开关，不改矩阵语义。

### 2.4 避险资产（跨桶独立组）

| 子板块 id | 名称 | 父桶 | 成员 | 可拦截 |
|---|---|---|---|---|
| `haven_gold` | 黄金避险 | precious_metal | XAU（与 `metal_gold` 双归属） | 是 |
| `haven_treasury` | 美债避险 | rates_credit | TLT | 否（观察桶） |
| `haven_jpy` | 日元避险 | fx | — | 否 `no_tradable_member` |
| `haven_usd` | 美元避险 | fx | —（DXY 无永续） | 否 `no_tradable_member` |

**双归属规则**：一个标的可属多个子板块（XAU → `metal_gold` + `haven_gold`）。当两个子板块方向相反时，按 §5.3 冲突规则放行并告警，不猜方向。

---

## 3. 事件 × 子板块矩阵

### 3.1 登记原则（防矩阵爆炸）

1. **只登记「类别内方向不一致」的格子**；未登记的子板块**继承父桶方向**（`inherit=true`），不放大、不缩小；
2. 值域沿用 `-2..+2`，语义与类别层一致（|2|=强，|1|=弱，0=中性）；
3. 已登记格子必须给出 `reason`（用于前端可解释）；
4. 矩阵只作用于可交易子板块；`no_tradable_member` 板块不产生 target。

### 3.2 必须登记差异的事件族（v0.1 首批 7 族）

| event_type.sub_type | us_ai_compute | us_ai_platform | us_financials | us_energy_equity | metal_gold | metal_copper | 说明 |
|---|---|---|---|---|---|---|---|
| `trade_policy.escalation` | **-2** | -1 | **0** | 0 | **+1** | -1 | 芯片管制/出口管制/关税升级：打 AI 链，不打银行 |
| `sanctions.new` | -1 | 0 | 0 | 0 | +1 | -1 | 制裁：能源/贵金属偏多，科技链轻度受损 |
| `monetary_policy.tightening` | **-2** | -2 | **0** | 0 | -2 | -1 | 加息压成长估值；银行净息差不被打击（不给 +1，避免过度自信） |
| `macro_data.cpi_up` | -2 | -2 | 0 | **+1** | -1 | -1 | 通胀超预期：压成长，利多能源股 |
| `financial_stability.distress` | -1 | -1 | **-2** | -1 | **+2** | -1 | 银行暴雷：首打金融，黄金避险 |
| `regulation_enforcement.restrictive` | -1 | **-2** | **0** | 0 | 0 | 0 | 反垄断/数据监管：打平台不打银行 |
| `product_tech.launch` / `.supply` | **+2** / +1 | +1 | 0 | 0 | 0 | 0 | 产品/算力利好只作用于 AI 链 |

其余事件族（`geopolitical_conflict`、`fiscal_policy`、`election_politics`、`market_structure`、`fund_flow`、`policy_support`、`policy_tightening`、`commodity_supply`、`sovereign_credit`、`crypto_specific`、`earnings`、`capital_action`）v0.1 **不登记差异**，全部继承父桶方向；P1 按回放结果再扩。

### 3.3 ETF 映射

子板块矩阵按「个股子板块」定义，ETF 通过成员反查继承：`us_etf_semi` 继承 `us_ai_compute`，`us_etf_energy` 继承 `us_energy_equity`，`us_etf_health` 无对应个股子板块 → 继承父桶 `us_etf`，`us_etf_broad` 继承父桶。映射表显式写在 `SUB_SECTOR_DEFS[].inherit_from`，禁止隐式推断。

### 3.4 美股显式登记要求（v0.2，修 P0-1）

美股子板块（`us_stock` 7 个 + `us_etf` 7 个）的 `inherit_allowed=false`，首批 7 个事件族 × 14 个子板块 = **98 格必须显式登记**（允许登记 0）。未登记 → `block_side=none` + `reason=unregistered`，不拦不放。

理由：`trade_policy.escalation` 对 `us_stock` 是 -2，若允许继承，`us_crypto_equity`（COIN/MSTR）会被误拦多；芯片管制与加密权益无因果。商品/避险子板块同质性强，`inherit_allowed=true`，可继承父桶方向。

| 子板块族 | `inherit_allowed` | 未登记时 |
|---|---|---|
| `us_stock` / `us_etf` | `false` | `block_side=none`，`reason=unregistered` |
| `energy` / `industrial_metal` / `precious_metal` | `true` | 继承父桶方向，`inherit=true` |
| `haven_*` | `true` | 继承父桶方向，`inherit=true` |

---

## 4. 判定语义

### 4.1 计算顺序

```
事件（39/29）→ canonical_event_type → infer_sub_type
  → 类别层 12 桶方向（现有，不变）
  → 子板块层方向（本 SPEC 新增）
  → 子板块目标（拦哪侧 / 只收紧）
  → VetoState.sub_sector_targets（门禁）+ sub_sector_impacts（前端）
```

### 4.2 继承与覆盖（v0.2）

| 条件 | 行为 |
|---|---|
| 子板块已登记该 event_type×sub_type | 使用登记值（`inherit=false`） |
| 未登记 + `inherit_allowed=true` + 父桶方向非 0 | 继承父桶方向与 strength 原值（`inherit=true`，不衰减） |
| 未登记 + `inherit_allowed=false`（美股） | `value=0`、`block_side=none`、`reason=unregistered`（不拦不放） |
| 父桶方向为 0（`tighten_only`） | 子板块全部 0，`block_side=none`，前端标 `tighten_only` |
| 子板块 `no_tradable_member` | 不产 target，只产 impact 展示行 |

### 4.3 门禁优先级与落点（v0.2）

```
symbol_targets > sub_sector_targets > sector_targets（赛道层）> 类别层
```

- **落点**：22 侧**新增** `veto_reader.check_sub_sector_veto(view, symbol, direction)`，在现有 `check_sector_veto` 返回 None 之后调用一次；**不改** `check_sector_veto` 内部逻辑（D1/D5）；
- 子板块命中且方向与订单相反、`strength ≥ on(0.75)` → `EVENT_SUB_SECTOR_VETO_29`；
- 子板块命中方向与订单相同 → 放行（不豁免其他层）；
- 子板块层与类别层同向时，**以子板块 strength 为准**（细粒度覆盖），审计记 `shadowed_class`；
- 子板块层仅对 `RISK_BUCKETS` 内的父桶生效；父桶不可拦时子板块也 `blockable=false`。

**tier 口径（P2 实施补充）**：政策/制裁/金融稳定/监管四族（`trade_policy`、`sanctions`、`financial_stability`、`regulation_enforcement`）在子板块层固定按 `tier1` 处理。原因：它们不是宏观日历事件，若沿用 `macro_tier()` 会落到 `tier3`，被 `_effective_impact_action` 一律降级为 `tighten`，子板块层将永远无法拦截——与「禁止 AI 股开多」的目标冲突。

### 4.4 冲突（v0.2）

- 同一标的同时命中两个方向相反的子板块 → 该标的子板块层放行 + 置 `conflicts` 记录与告警；
- 同一标的同时命中两个**同向**子板块（如 XAU → `metal_gold` + `haven_gold`）→ 取 `strength = max(两条)`，`reason` 合并（P1-2）；
- 顶层 `state` 不变（沿用赛道层先例，避免局部冲突连坐全局）；
- `tighten_only` 的子板块永不参与拦截。

### 4.5 阈值（v0.2）

v0.1 **沿用** 29 现有 `on=0.75 / off=0.55`（滞回），**不新建** `sub_sector_thresholds.json`（D2/P1-3）。P1 有 30 天回放后再单独标定。

### 4.6 开关与上线

| 环境变量 | 值 | 行为 |
|---|---|---|
| `EVENT_SUB_SECTOR_MODE` | `off`（默认） | 完全不计算，输出空数组，旧行为字节一致 |
| | `shadow` | 计算并写入 `sub_sector_*`，门禁不消费，仅审计与前端展示 |
| | `live` | 门禁消费（需同时 `ALLOW_LIVE`，沿用现有护栏） |
| `EVENT_SUB_SECTOR_KILL` | `1` | 立即回退 shadow/off，保留审计 |

上线路径：off → shadow 至少 14 天回放 → 用户确认 → live。

---

## 5. 契约

### 5.1 VetoState schema 1.5（只增不改）

```json
{
  "schema_version": "1.5",
  "sub_sector_targets": [
    {
      "sub_sector_id": "us_ai_compute",
      "parent_bucket": "us_stock",
      "direction": "short",
      "strength": 0.82,
      "event_type": "trade_policy",
      "sub_type": "escalation",
      "inherit": false,
      "symbols": ["NVDA", "AMD", "AVGO", "TSM", "ASML", "MU", "ARM"],
      "expires_at": "2026-12-23T02:00:00+00:00"
    }
  ],
  "components": {
    "arbiter": {
      "sub_sector_impacts": [
        {
          "sub_sector_id": "us_ai_compute",
          "name": "AI 算力与半导体",
          "parent_bucket": "us_stock",
          "direction": "short",
          "value": -2,
          "sensitivity": 1.0,
          "block_side": "long",
          "blockable": true,
          "inherit": false,
          "tradable": true,
          "members": 7,
          "reason": "trade_policy.escalation → 出口管制压制AI芯片需求",
          "expires_at": "2026-12-23T02:00:00+00:00"
        }
      ]
    }
  }
}
```

### 5.2 字段规则

| 字段 | 规则 |
|---|---|
| `sensitivity` | `abs(value)/2`，与 12 桶口径一致 |
| `block_side` | value<0 → `long`；value>0 → `short`；0 → `none` |
| `blockable` | 父桶 ∈ RISK_BUCKETS 且 `tradable=true` |
| `members` | 该子板块在 22 live 注册表中的成员数（0 即 `no_tradable_member`） |
| `expires_at` | `min(事件 t0 + 半衰期, 生成时刻 + 24h)`，与赛道层一致 |

### 5.3 API 透传

- `3.1-FRONTEND/scripts/fundamental_snapshot.py` 的 `event-reasoning` 响应 `current` 增加 `sub_sector_impacts`；
- 不改现有 `asset_impacts`；
- 响应缺失该字段时前端按「未启用」展示，不报错。

### 5.4 审计

`event_gate_audit.jsonl` 每条新增：

```json
{
  "sub_sector": {
    "mode": "shadow",
    "targets": 7,
    "inherit": 5,
    "registered": 2,
    "no_tradable_member": 4,
    "conflicts": []
  },
  "layer": "sub_sector",
  "would_block": ["NVDA:long", "AMD:long"]
}
```

---

## 6. 前端

### 6.1 结构

事件推演看板 `AssetImpactBoard` 由「5 个资产族 × 12 桶平铺」升级为「资产族 → 子板块」两级：

- 一级：资产族（加密 / 美股 / 商品 / 避险 / 利率外汇 / 亚太中国），显示族级汇总（命中板块数/总板块数、最强方向）；
- 二级：子板块卡片，显示方向、拦哪侧、`inherit` 标记、成员数、到期时间、原因；
- 保留 12 桶视图作为「兼容模式」切换项。

### 6.2 空态与降级（必须区分，禁止统一显示「无影响」）

| 状态 | 展示 | 原因码 |
|---|---|---|
| 无活跃事件 | `无活跃事件` | `no_active_event` |
| 事件存在但本板块继承父桶 0 | `继承父桶中性` | `inherit_zero` |
| `tighten_only` | `仅收紧 · 不拦` | `tighten_only` |
| `no_tradable_member` | `无可交易标的 · 仅推演` | `no_tradable_member` |
| 子板块未启用 | `子板块层未启用（off）` | `layer_disabled` |
| 双归属方向冲突 | `双归属方向冲突 · 已放行` | `conflict` |
| 美股子板块未登记 | `未登记 · 不拦不放` | `unregistered` |

### 6.3 免责块

固定文案：「板块方向为事件矩阵的预期影响，非价格预测；不构成投资建议。」单位：方向为符号（-2..+2），敏感度为绝对值占比（0–1），强度/置信度为 0–1。

设计稿见 [DESIGN-29-us-sector-frontend.html](./DESIGN-29-us-sector-frontend.html)。

---

## 7. 验收

### 7.1 典型案例（必须逐条通过）

| # | 输入 | 期望 |
|---|---|---|
| C1 | 「美国会通过芯片管制法案」→ `trade_policy.escalation` | `us_ai_compute` 拦多、`us_etf_semi` 拦多、`us_financials` 不拦、`metal_gold` 观察偏多 |
| C2 | 美联储加息 → `monetary_policy.tightening` | AI 链三板块拦多、`us_financials` 不拦、`metal_gold` 拦多 |
| C3 | 地区银行暴雷 → `financial_stability.distress` | `us_financials` 拦多、`haven_gold` 偏多、`us_ai_compute` 轻度拦多 |
| C4 | 平台反垄断 → `regulation_enforcement.restrictive` | `us_ai_platform` 拦多、`us_financials` 不拦 |
| C5 | `sub_type` 缺失 | 全部子板块 `tighten_only`，不产 target，前端显示「仅收紧」 |
| C6 | `EVENT_SUB_SECTOR_MODE=off` | `asset_impacts` 与改造前逐字节一致（回归黄金标准） |

### 7.2 回归

- `29` 域现有测试全绿（`tests/test_event_arbiter_live.py`、`tests/test_rate_expectation_chain.py` 等）；
- 22 `check_sector_veto` 行为不变（子板块层在 shadow 下不参与判定）；
- 前端 `current.asset_impacts` 渲染不变。

### 7.3 数据质量门

- 22 live 注册表成员覆盖率：所有 `members` 必须能在 `live_symbols.json` 找到，否则 CI 失败；
- 矩阵登记格子必须有 `reason`，否则 CI 失败；
- 子板块成员并集必须等于父桶成员并集（不允许一只标的既不在任何子板块也不在 `no_tradable_member` 说明中）。

---

## 8. 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 板块归属主观 | 门禁误拦/漏拦 | SSoT 只取 40 members；归属改动需附 30 天回放影响评估 |
| 矩阵格子爆炸 | 维护成本 | 只登记差异格；美股首版 98 格显式（7 族 × 14 板块），商品/避险允许继承 |
| 双归属（XAU）方向冲突 | 推演自相矛盾 | §4.4 冲突放行 + 告警；同向取 max |
| 继承跨族外溢 | 误拦无关板块 | §3.4 美股 `inherit_allowed=false`，未登记即不拦不放 |
| shadow 期过长导致用户等不到效果 | 体验 | shadow 14 天 + 每日回放报表，达标即提请 live |

**前置依赖（P0-2，已在 2026-12-22 完成）**：实际修复比初稿更深，共三处：

1. `_TRADE_POLICY_TERMS` 补「芯片管制 / 半导体管制 / 技术管制 / 管制法案 / 出口限制 / 技术封锁 / 芯片禁令」等组合词（禁止单字「芯片」入表）；
2. `canonical_event_type` 新增**标题强命中覆盖**：命中强术语时优先判 `trade_policy`，覆盖上游 raw 把「芯片出口管制法案」误标为 `product` / `regulatory` 的映射（回放发现 raw 映射优先级高于关键词，仅补关键词无效）；
3. `infer_sub_type(trade_policy)` 补「管制/限制/禁令/封锁/反倾销/反补贴/终裁/日落复审/停滞/破裂」→ `escalation`；问卷类标题在 raw 无法归一化时统一 `unclassified`（不产方向）。

回放验证（本地 5806 条真实事件）：`trade_policy` 命中 58 条，`sub_type` 无缺失（54 escalation + 4 relief），芯片管制系列全部命中；含「芯片」但判为非贸易/产品的 15 条经人工核对均为工商变更/财报/行情，归类合理。

**已知限制**：`us_etf_broad` 含 QQQ（科技权重高），整体继承父桶会低估芯片管制影响；v0.1 接受，P1 拆 `us_etf_tech`。

---

## 9. 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.1 | 2026-12-22 | 初稿：四项口径确认、26 个子板块清单（美股个股 7 + 美股 ETF 7 + 商品 8 + 避险 4）、8 族差异矩阵、VetoState 1.5 契约、前端两级结构、6 条验收案例 |
| v0.2 | 2026-12-22 | 评审修订：美股强制显式登记（P0-1）、`trade_policy` 关键词前置依赖（P0-2）、门禁落点 `check_sub_sector_veto`（D1/D5）、阈值沿用（D2）、空态补 2 类（D3）、同向双归属取 max（P1-2）、已知限制 QQQ |
