# DESIGN-V15-下单上限 · 架构链路图

> 配套：[PLAN-V15-下单链路修复-T8T9.md](./PLAN-V15-下单链路修复-T8T9.md) T9
> 日期：2026-12-21
> 图内标注：`[本次不改]` = 仅作为消费者出现；`[新增]` = 本期新增；`[越界点]` = 跨域只读边界
> 设计门禁依据：T9 命中「改契约/计权」（资金分配输出契约 + 单笔规模计权）→ 先出三图再实现

## 1 · 主链路（配置 → 分配 → 下单）

```mermaid
flowchart TD
    subgraph CFG["配置层（.env.v15 / systemd EnvironmentFile）"]
        C1["V15_POOL_SIZE_USDT<br/>语义=floor 下限保障（非 cap）<br/>[本次不改, 仅补注释/文档]"]
        C2["V15_MAX_POSITION_USD<br/>[新增] 单笔名义上限<br/>未设/0 → 不钳制（字节等价）"]
        C3["V15_MAX_TOTAL_NOTIONAL_USD<br/>[新增] V15 全部持仓名义合计上限<br/>未设/0 → 不钳制"]
        C4["LEVERAGE=5 / BASE_POSITION_PCT=0.22<br/>[本次不改]"]
    end

    subgraph CM["lib/capital_manager.calculate_per_coin_allocation"]
        M1["预算池解析 _resolve_v15_budget_pool<br/>gross = max(pool_size, avail) × util<br/>net = gross − v15_used<br/>eff_MIN 自适应<br/>[本次不改]"] --> M2["per_coin_budget<br/>= net/剩余槽位 × combined_mult × budget_multiplier<br/>[本次不改]"]
        M2 --> M3["base_usd / addon1..4_usd<br/>= per_coin_budget × 各档 pct<br/>[本次不改]"]
        M3 --> M4["85% 缓冲缩放<br/>[本次不改]"]
        M4 --> M5{"V15_MAX_POSITION_USD > 0 ?"}
        M5 -->|否| M7["degraded = []<br/>max_position_usd = null"]
        M5 -->|是| M6["名义→保证金换算<br/>cap_margin = cap / LEVERAGE<br/>逐档 min(base_usd, cap_margin)<br/>addon1..4 同规则逐档钳制"]
        M6 --> M8{"V15_MAX_TOTAL_NOTIONAL_USD > 0 ?"}
        M7 --> M8
        M8 -->|否| M10["返回 alloc"]
        M8 -->|是| M9["剩余名义 = cap_total − v15_used×LEVERAGE<br/>≤0 → allowed=false<br/>reason=capped_by_total_notional<br/>否则逐档再按剩余保证金钳制"]
        M9 --> M10
        M6 --> M11["degraded += capped_by_max_position"]
        M11 --> M10
    end

    subgraph TR["core/v15_trader.execute_open_position"]
        T1["order_margin = base_usd × vol_mult × timing_mult<br/>order_notional = order_margin × LEVERAGE<br/>[本次不改]"] --> T2["sz = calc_lot_sz(order_notional, px, lot_sz, ct_val)"]
        T2 --> T3{"sz < lot_sz ?"}
        T3 -->|"是 → 不得放大到最小量"| T4["跳过 + 日志 below_min_notional<br/>[新增降级码]"]
        T3 -->|否| T5["_v15_place_order（市价开底仓）<br/>[本次不改]"]
        T5 --> T6["_place_addon_grid_orders<br/>再加 V15_ADDON_GRID_INTERVAL_MS 节流<br/>（T8 已实现）"]
        T6 --> T7["state.positions[coin]<br/>记录 base_usd / addon*_usd / degraded"]
    end

    subgraph SH["展示链路（只读，不下单）"]
        S1["v15-api GET /api/v15-ct/capital-allocation<br/>[扩展字段, 不新增路由]"] --> S2["前端资金面板<br/>上限徽标 + 降级码 chip"]
    end

    C2 --> M5
    C3 --> M8
    C1 --> M1
    C4 --> M3
    M10 --> T1
    M10 --> S1
    T7 -.->|下单后状态| S1
```

## 2 · 域边界与写盘产物

```mermaid
flowchart LR
    subgraph D14["14-V15经典马丁策略（本次唯一改动域）"]
        A1["lib/capital_manager.py<br/>钳制 + degraded"]
        A2["core/v15_trader.py<br/>below_min_notional 日志 + state 透传"]
        A3["lib/v15_api_server.py<br/>/capital-allocation 扩展 3 字段"]
        A4["docs/CONFIGURATION_GUIDE.md<br/>POOL_SIZE=floor 澄清"]
        A5["data/v15_state.json<br/>positions[].degraded（可选字段）"]
    end
    subgraph D22["22-执行引擎中心"]
        B1["TEE / okx_client.place_order<br/>[本次不改]"]
    end
    A1 --> A2 --> B1
    A1 --> A3
    A2 --> A5
    A4 -.->|"文档契约"| A1
```

**写盘产物**：仅 `data/v15_state.json` 的 `positions[coin]` 增加可选字段；无新产物键、无新增 API 路由、无新定时任务。

## 3 · 三态行为（上限配置 × 预算池）

| 配置 | `V15_MAX_POSITION_USD` 未设 | 设 N>0 |
|---|---|---|
| `V15_MAX_TOTAL_NOTIONAL_USD` 未设 | 旧行为逐字节等价（`degraded=[]`） | 单笔名义 ≤ N；触发记 `capped_by_max_position` |
| 设 M>0 | 单笔名义 ≤ M/剩余 | 二者取小；总名义不足 → `allowed=false` + `capped_by_total_notional` |

**语义澄清（不可再混淆）**：`V15_POOL_SIZE_USDT=40` 只会抬高 `gross` 的下界（`gross=max(pool, avail)`），余额 4065 时预算仍是 1137 量级 —— 它是 **floor，不是 cap**。要限制规模只能用新增的两个 cap 键。

## 4 · 本次不改清单

| 模块 | 原因 |
|---|---|
| `_resolve_v15_budget_pool` 预算公式 | 改口径会污染回测基线；只新增下游钳制 |
| `set_leverage` / 杠杆同步 | 上限通过缩小名义实现，不改杠杆 |
| 加仓触发价 `addon_pct × (i+1)` | 与上限正交；上限只缩每档名义 |
| TEE / `okx_client` | 下单接口零改动 |
| 前端 Tab 结构 / BFF 路由 | 仅资金面板加徽标；不改路由 |
| 40 域、11 域任何写路径 | 只读（本项目不触及） |
