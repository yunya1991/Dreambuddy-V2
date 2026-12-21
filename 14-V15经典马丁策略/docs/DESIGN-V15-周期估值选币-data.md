# DESIGN-V15-周期估值选币-data（数据消费图）

> 关联 SPEC：[SPEC-V15-周期资产配比与估值选币.md](./SPEC-V15-周期资产配比与估值选币.md)
> 生成时间：2026-12-21
> 单位约定：
> - 权重/份额类（`saa` / `target` / `deltas` / `rel_delta`）＝百分点 pp 或小数比例（SPEC-62 口径，`rel_delta=-0.085` 读作 −8.5%）
> - 估值分：`undervalued_score` ∈ [−1, +1]，**值大＝相对便宜**；`weighted_percentile` ∈ [0, 100]，**0＝便宜 100＝贵**
> - 归一化分 `V` ∈ [−1, +1]，**值大＝越该先买**
> - 系数 `k_class` ∈ [0.7, 1.3]、`k_coin` ∈ [0.8, 1.2]，无量纲
> - 金额：USDT

```mermaid
flowchart LR
  subgraph 源["数据源"]
    D1["40 域季度配比<br/>allocation_plan.json"]
    D2["11 域 BDSM 每日快照<br/>bdsm_snapshot_YYYYMMDD.json<br/>valuation_v2.composite + market_cap_percentile"]
    D3["11 域 ranker 影子<br/>coin_fundamental_shadow.jsonl"]
    D4["OKX 4H K线<br/>（原有，未变）"]
    D5["既有 /api/cycle/theory<br/>nesting_view.layers（62 域白名单）"]
    D6["14 域 v15-api<br/>GET /api/v15-ct/decisions<br/>池内币 confidence / tier / trend_signal"]
    D7["14 域动态币池<br/>data/v15_coin_pool.json（pool）"]
  end

  subgraph 采集["采集 / 归一（14 域新增，只读）"]
    C1["allocation_reader<br/>producer：14 域<br/>owner 口径：62 定义 / 40 计算"]
    C2["valuation_reader<br/>producer：14 域<br/>owner 口径：11 域 BDSM"]
    C3["coin_ranker 纯函数<br/>无 IO，零统计重算"]
  end

  subgraph 中间["中间结构（内存，不落盘）"]
    M1["k_class：单值<br/>来源 rel_delta[CRYPTO] 且 band.hit 含 CRYPTO"]
    M2["每币命中一级<br/>tier ∈ L1 L0.5 L2 L3 None<br/>V 仅在组内可比"]
    M3["ranked_coins：分级分组<br/>级序 L1 到 None，组内 V 降序，None 组原序"]
  end

  subgraph 决策["决策（14 域现有，仅 2 处改动）"]
    K1["开仓遍历顺序<br/>按 ranked_coins"]
    K2["per_coin_budget 乘 k_class 乘 k_coin<br/>夹紧后不超持仓上限"]
    K3["加仓 / 止盈 / 止损 / 币池准入<br/>【不消费本图任何字段】"]
  end

  subgraph 存储["产物键"]
    S1["data/shadow/select_YYYYMMDD.jsonl（新增）<br/>ts / quarter / k_class / coins / degraded"]
    S2["data/v15_state.json<br/>positions / per_coin_budget"]
  end

  subgraph 服务["API（本次新增 1 条）"]
    P1["GET /api/trading-ranking/cycle-valuation<br/>BFF，FAIL-OPEN 503 + degraded"]
    P2["3.1-FRONTEND/scripts/v15_cycle_valuation.py<br/>只读两 JSON，零统计重算"]
  end

  subgraph 消费["前端 /dashboard/ranking Tab2（consumer，四块 Top5）"]
    F1["P1 四周期结果（4 层）<br/>康波 库兹涅茨 朱格拉 基钦"]
    F3["P2 类别推荐 Top5 + P3 估值排名 Top5"]
    F4["P4 技术指标排名 Top5<br/>tech_conf 仅展示，不回流排序"]
  end

  subgraph 降级["降级 / fail-open 分支"]
    G1["alloc 缺失 / schema 不符 / 过期 / 未触发<br/>k_class 恒 1.0"]
    G2["快照缺失 / 损坏 / 全 disabled / 超 3 天<br/>V 全 None"]
    G3["回落原书写序<br/>与接入前逐字节等价"]
    G4["market_cap_percentile 键缺失<br/>→ L0.5 整级跳过，记 key_missing"]
  end

  D1 -->|producer 40<br/>consumer C1| C1
  D2 -->|producer 11 BDSM<br/>consumer C2| C2
  D3 -->|producer 11 ranker<br/>consumer C2，可选| C2
  D4 -->|原有链路，未变| K1

  C1 --> M1
  C2 --> M2
  M1 --> C3
  M2 --> C3
  C3 --> M3

  M3 --> K1
  M1 --> K2
  M2 --> K2
  K1 --> K3

  K1 --> S1
  C3 --> S1
  K2 --> S2

  D1 -.只读.-> P2
  D2 -.只读.-> P2
  D7 -.只读（P4/P3 币集合）.-> P2
  D6 -.只读 HTTP（影子日志缺失时 P4 回落）.-> P2
  P2 --> P1
  P1 --> F3
  P1 --> F4
  D5 --> F1
  D2 -.键缺失.-> G4

  C1 -.失败.-> G1
  C2 -.失败.-> G2
  G1 --> G3
  G2 --> G3
  G3 -->|顺序与金额等于基线| K1
  G4 --> G3
```

## 字段契约（逐段）

| 段 | 字段 | 类型 / 单位 | producer | consumer | 双源 |
|---|---|---|---|---|---|
| 周期 | `schema` = `allocation_plan.v1` | 字符串 | 40 `asset_alloc` | C1 | 否 |
| 周期 | `as_of_quarter` / `generated_at` | `2026-Q4` / ISO8601 | 40 | C1（新鲜度 ≤100 天） | 否 |
| 周期 | `saa` / `target` | dict class 到 pp | 40 | C1 | 否 |
| 周期 | `rel_delta` | dict class 到小数 | 40 | C1（取 `CRYPTO`） | 否 |
| 周期 | `band.status` / `band.hit` | `inside_band` / list | 40 | C1（门槛） | 否 |
| 周期 | `direction` / `prior_level` / `acknowledged_by` | `null` / `P1` / `null` | 40 | **禁止读取**，仅记录 | 否 |
| 估值 | `snapshot_date` | `YYYY-MM-DD` | 11 BDSM | C2（新鲜度 ≤3 天） | 否 |
| 估值 | `valuation_v2.status` | `shadow` / `disabled` | 11 BDSM | C2（门槛） | 否 |
| 估值 | `composite.composite_allowed` | bool | 11 BDSM | C2（门槛） | 否 |
| 估值 | `composite.undervalued_score` | float [−1,+1] | 11 BDSM | C2 → M2 | L1 |
| 估值 | `composite.weighted_percentile` | float [0,100] | 11 BDSM | C2（仅日志） | 否 |
| 估值 | `sector_valuation_summary.top_opportunities[].opportunity_score` | float [0,1] | 11 板块扫描 | C2 → M2 | L2 |
| 估值 | `fundamental_score` / `rank` | float [−1,+1] / S A B C | 11 ranker | C2 → M2 | L3 |
| 估值 | `market_cap_percentile.schema` / `source` | `market_cap_percentile.v1` / 字符串 | **11 域 writer（P0a）** | C2（schema 校验） | 否 |
| 估值 | `market_cap_percentile.items[].percentile` | float [0,100] **或 null** | 11 域 writer | C2 → M2 | L0.5 |
| 估值 | `market_cap_percentile.items[].samples` / `window_days` | int | 11 域 writer | C2（可用性判定） | 否 |
| API | `schema` / `degraded` / `items[]` / `k_class` | JSON 信封 | P2 | F3（零重算） | 否 |
| 四周期 | `nesting_view.layers[].name` / `phase` / `phase_deg` / `phase_half` | 枚举 / 字符串 / 度 / 半段 | 62 域 `p1b_theory_cycle.py` | F1（经 `/api/cycle/theory`） | 否 |
| 四周期 | `layers[].direction` | **恒 null** | 62 域 | **不展示** | 否 |
| 技术 | `tech_conf` / `tech_tier` | 60–80 / Tier1-16 | 14 域 `coin_ranker` 写影子日志 | F4（仅展示，AC-A22） | 否 |
| 技术 | `tech_conf` / `tech_tier` / `tech_main` | 0–100 / `S/A/B` / `trend_signal` | **14 域 v15-api `/api/v15-ct/decisions`（回落源，TTL 300s）** | F4（仅展示，AC-A22） | 影子日志优先，缺失才读 |
| 币集合 | `pool[]` | 大写币名数组（稳定序） | 14 域 `data/v15_coin_pool.json` | P2 脚本（P3 估值展示 / P4 过滤） | 池不可用回落 `V15_COINS` env |
| 中间 | `tier` | `L1 / L0.5 / L2 / L3 / None` | C3 | M3 / S1（必填） | 否 |
| 中间 | `V` | float [−1,+1]，大＝先买；**仅组内可比** | C3 | M3（组内排序）/ K2（预算系数） | 四级回落 |
| 中间 | `k_class` / `k_coin` | 无量纲 | C3 | K2 | 否 |
| 产物 | `select_*.jsonl` | NDJSON | C3 | 离线对账 | 否 |

## 四级回落与分级分组（L1 → L0.5 → L2 → L3 → 原序）

> **禁止跨级混排**（SPEC §4.3.1 / 评审 P0-1）：四个级测的不是同一件事，归一化只是形似同尺度。
> 排序必须先按 `tier` 分组（组间只比级序），再在组内按 `V` 降序；`None` 组保持原书写序。
> `k_coin` 仍只依赖本币 `V`，不跨币标准化（§4.3.2）。

| 级 | 源 | 归一公式 | 当期可用性（实测） |
|---|---|---|---|
| L1 | `valuation_v2.composite.undervalued_score` | `V = score` | ❌ 10 币全 `disabled`，`composite` 为空对象 |
| **L0.5** | 19-DAL `mm_metrics.market_cap` 分位 | `V = clamp((50−pct)/50, −1, 1)` | **✅ 6/7 币有值**：BTC 9.48 / ETH 19.12 / SOL 12.70 / UNI 22.25 / ZEC 2.77 / HYPE 60.45；LINK 50.0 判为 `None` |
| L2 | 板块 `opportunity_score` | `V = 0.5 × (s−0.3)/0.7` | ❌ `top_opportunities=[]` |
| L3 | ranker `fundamental_score` × 等级因子 | S 1.0 / A 0.8 / B 0.5 / C 0.2 | ❌ 影子 jsonl 不存在 |
| 兜底 | 无 | — | ✅ 生效中：回落原书写序 |

**L0.5 硬约束**：`pct == 50.0` 且无法证明"序列 ≥180 行 + 覆盖 ≥90 天"时，`V = None`（`reason=neutral_ambiguous`），**绝不当"估值居中"参与排序**。

**L0.5 实现方式待定**（SPEC §13.4）：方案 A＝11 域写进快照后 V15 只读（推荐）；方案 B＝V15 直读 19-DAL（需 19 域只读契约）。**禁止** V15 `import` 11 域模块（B-001）。

## 前端是否重算

**零重算**。Tab2 只渲染 API 已算好的 `k_class`、`V`、`k_coin`、`ranked`；`V` 的归一与降级判定全部在后端（C3）。
Tab1「今日热门资产」不改，仍走 `/api/trading-ranking/today`。

## 自检交叉表

| 检查 | 结论 |
|---|---|
| 每个产物键都有 producer 与 consumer | `allocation_plan.json`（40→C1/P2）、`bdsm_snapshot`（11→C2/P2）、`market_cap_percentile`（11 writer→C2）、`shadow jsonl`（11→C2）、`select_*.jsonl`（C3→P2 只读）均成对 |
| 无"前端重算"路径 | F1 只渲染；M1/M2/M3 全在后端 |
| 降级分支存在 | G1/G2/G3 覆盖 SPEC §7 九种降级码 + §13.3 L0.5 三个 `reason` |
| 图 ↔ SPEC 不一致 | 无。SPEC §4 字段与门槛、§4.3 L0.5 契约与可用性硬规则、§6 I8/I9/I10、§9 A12/A17/A18/A19 逐条对应 |
| 与 SPEC 的偏差（须评审确认） | ①SPEC §5.4 把"技术兜底"定为**回落原序**而非 `conf` 重排，本图按 SPEC 画；②`market_cap_percentile` 由 11 域写（P0a），本图已画该 producer，但**该键尚未存在于当前快照**（当期 `market_cap_percentile` 缺失 → L0.5 不可用，属预期） |
