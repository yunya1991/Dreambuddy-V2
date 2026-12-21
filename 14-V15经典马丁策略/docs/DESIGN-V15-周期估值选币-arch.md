# DESIGN-V15-周期估值选币-arch（架构链路图）

> 关联 SPEC：[SPEC-V15-周期资产配比与估值选币.md](./SPEC-V15-周期资产配比与估值选币.md)
> 生成时间：2026-12-21
> 读法：实线＝本次新增/改动；虚线＝只读依赖或"本次不改"；点划线＝越界点（禁止路径）

```mermaid
flowchart TB
  subgraph 入口层["入口层（线程与调度不变）"]
    E1["云端 systemd timer<br/>run.py poll_light 300s"]
    E2["云端 systemd timer<br/>run.py orchestrator 900s"]
    E3["本地回测 / 影子<br/>run.py backtest"]
  end

  subgraph 上游["上游产物（跨域，只读文件，禁止 import 上游代码）"]
    U1["40 域 allocation_plan.json<br/>schema / as_of_quarter / generated_at<br/>saa / target / rel_delta / band"]
    U2["11 域 BDSM 快照<br/>bdsm_snapshot_YYYYMMDD.json<br/>valuation_v2.composite<br/>market_cap_percentile（新增键）"]
    U3["11 域 ranker 影子<br/>coin_fundamental_shadow.jsonl<br/>fundamental_score / rank"]
  end

  subgraph 新增["14 域新增（只读 + 纯函数，无副作用）"]
    N1["lib/allocation_reader.py<br/>周期层读取<br/>输出 k_class + degraded"]
    N2["lib/valuation_reader.py<br/>估值层读取<br/>输出 coin 到 V 的映射 + degraded"]
    N3["lib/coin_ranker.py<br/>纯函数，无 IO<br/>rank_coins / budget_multiplier"]
  end

  subgraph 现有["14 域现有链路（改动面 = 2 处）"]
    X1["core/v15_trader.py 主循环<br/>开仓遍历顺序<br/>【改动①】"]
    X2["lib/capital_manager.py<br/>per_coin_budget<br/>【改动②】乘系数"]
    X3["lib/token_pool_loader.py<br/>币池加载三级优先级"]
    X4["lib/symbol_mapper.py<br/>马丁准入过滤"]
  end

  subgraph 不改["本次不改（虚线，硬约束）"]
    Y1["core/v15_signal.py<br/>16 项指标 / Tier1-16 / conf 门槛"]
    Y2["加仓金字塔<br/>ADDON 档距 8% 与 5/10/20/35"]
    Y3["BTC 风向标 regime 止损"]
    Y4["分层超时 + FIX-B 硬闸"]
    Y5["止盈路径（波动率 TP + 时间衰减）"]
    Y6["币池准入（市值等级 + 上线天数）"]
  end

  subgraph 写盘["写盘产物（本次唯一新增产物键）"]
    S1["data/shadow/select_YYYYMMDD.jsonl<br/>影子对账（新增）"]
    S2["data/v15_state.json<br/>positions / per_coin_budget"]
    S3["logs/v15/v15_YYYYMMDD.log"]
  end

  subgraph 交易所["OKX 子账户（不变）"]
    A1["开仓 / 加仓 / 止盈挂单"]
  end

  subgraph 前端["3.1 前端（本次新增 1 个页内 Tab）"]
    B1["BFF /api/trading-ranking/cycle-valuation<br/>FAIL-OPEN 503 + degraded"]
    B2["scripts/v15_cycle_valuation.py<br/>P2/P3 只读 JSON，零重算<br/>P4 影子缺失回落 v15-api"]
    B5["14 域 v15-api（既有 8771）<br/>GET /api/v15-ct/decisions<br/>池内币实时技术分，TTL 300s"]
    F1["/dashboard/ranking<br/>Tab1 今日热门资产（原样）+ Tab2 周期估值策略（新增）"]
    B3["既有 /api/cycle/theory（复用不改）<br/>pickNestingView 白名单<br/>供 Tab2 的 P1 四周期"]
    B4["既有 /api/trading-ranking/today（不改）<br/>供 Tab1 今日热门资产"]
  end

  subgraph 展示["Tab2 四块 Top5（§6.1）"]
    V1["P1 四周期结果（4 层）<br/>康波 / 库兹涅茨 / 朱格拉 / 基钦"]
    V2["P2 资产类别推荐 Top5<br/>按 rel_delta 降序"]
    V3["P3 估值模块排名 Top5<br/>分级分组后取前 5"]
    V4["P4 技术指标排名 Top5<br/>按 tech_conf 降序，仅展示"]
  end

  E1 --> X1
  E2 --> X1
  E3 -.只读回测.-> N3

  U1 -.只读 JSON.-> N1
  U2 -.只读 JSON.-> N2
  U3 -.只读 JSON，可选.-> N2

  N1 --> N3
  N2 --> N3
  N3 -->|开仓顺序 ranked_coins| X1
  N3 -->|预算系数 k_class 乘 k_coin| X2

  X1 --> X3
  X1 --> X4
  X1 -.不改.-> Y1
  X1 -.不改.-> Y3
  X1 -.不改.-> Y4
  X2 -.不改.-> Y2
  X1 -.不改.-> Y5
  X3 -.不改.-> Y6

  X1 --> A1
  X1 --> S2
  X1 --> S3
  N3 --> S1

  F1 -->|GET| B1
  F1 -.复用既有 API.-> B3
  F1 -.原样.-> B4
  B1 --> B2
  B2 -.只读.-> U1
  B2 -.只读.-> U2
  N3 -.影子日志含 tech_conf.-> S1
  B2 -.影子日志缺失（云端 mode=off）时回落 HTTP 只读.-> B5

  F1 --> V1
  F1 --> V2
  F1 --> V3
  F1 --> V4
  B3 --> V1
  B1 --> V2
  B1 --> V3
  B1 --> V4

  Z1["越界点①：主循环直读 upstream JSON<br/>（禁止，必须经 reader 归一）"]
  Z2["越界点②：V15 直读 theory_contract.v1.json<br/>（禁止，contract allowed_consumers 仅 40 域）"]
  Z3["越界点③：V15 写回上游产物<br/>（禁止，只读打开）"]
  Z4["越界点④：改 ENABLE_VALUATION_V2<br/>（禁止，属 11 域开关）"]

  Z1 -.-x U1
  Z2 -.-x U2
  Z3 -.-x U1
  Z4 -.-x U2
```

## 本次不改（必须标注）

| 模块 | 现状 | 本次 |
|---|---|---|
| 入场信号 `core/v15_signal.py` | 4H 200 根 16 项指标，Tier1-16 给 conf 60-80 | 不改 |
| 开仓门槛 | `conf >= 60`、形态冷却、全局冷却、持仓数上限 | 不改 |
| 加仓金字塔 | `ADDON_PCT=8%`、5%/10%/20%/35%、MAX_ADDONS=4 | 不改（估值与周期信号不进加仓路径） |
| 止损 | BTC 风向标 regime + 分层超时 + FIX-B 硬闸 | 不改（本方案不接止损） |
| 止盈 | 波动率 TP + 时间衰减（另一份 PLAN 负责） | 不改 |
| 币池准入 | `is_supported` + `is_martin_safe(min_tier=mid, 365d)` | 不改（周期/估值不硬剔除币种） |
| 下单/挂单 | `lib/okx_client.py`、订单 tag | 不改 |
| 3.1 前端 | `/dashboard/ranking` 单视图（Top10 + 品类筛选 + RankingMonitor） | **本次引入 Tab 容器：原内容→Tab1，新增 Tab2**；Tab1 内容不改 |
| 3.1 一级导航 | `navigation.ts` 含 `ranking` | 不改（不新增入口） |

## 越界点（P0 风险）

1. **主循环直读上游 JSON**：若在 `v15_trader.py` 内直接 `json.load` 上游文件，降级逻辑会散落，且破坏"纯函数可单测"的边界 → 必须经 `*_reader.py`。
2. **V15 直读 `theory_contract.v1.json`**：该契约 `consumer_rules.allowed_consumers` 仅列 40 域，V15 读它属越权 → 只读 40 的 `allocation_plan.json`。
3. **写回上游**：任何写模式打开 `40/`、`11-易经推理系统/.workbuddy/` 都会污染其他域 → 全程只读，AC-A7 断言。
4. **改 `ENABLE_VALUATION_V2`**：启停权在 11 域，V15 不得代劳；估值全 disabled 时按降级处理，不"顺手打开"。
5. **把周期份额当交易指令**：`allocation_plan.json` 的 `direction` 恒为 `null`，`prior_level=P1`、`acknowledged_by=null`（未签署参考值）→ 只用于预算系数，不产生方向、不出价格目标。
6. **跨域写**：`market_cap_percentile` 键必须由 **11 域**写（P0a），V15 只读；若 V15 反向写快照，会污染 11 域产物并被其健康门禁判为异常。

## 自检交叉表

| 检查 | 结论 |
|---|---|
| 链路图 ↔ SPEC | SPEC §6 的 I1–I11 十一处接入点全部在图中出现：新增三模块（N1–N3）、现有两处改动（X1/X2）、BFF + 脚本 + 前端 Tab（B1/B2/F1）、11 域快照新键（U2 标注）。§1.2 七条非目标落在 `不改` 子图 |
| 数据图 ↔ SPEC | 见 [data 图](./DESIGN-V15-周期估值选币-data.md) 自检表 |
| 前端图 ↔ SPEC | 见 [frontend 图](./DESIGN-V15-周期估值选币-frontend.html) 页脚自检块 |
| 图 ↔ SPEC 冲突 | v0.2 无冲突。v0.1 的"Tab 0→0"红线已随用户决策（2026-12-21）作废，改为"页内 Tab 0→2、一级导航不变" |
