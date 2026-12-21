# DESIGN-V15-下单上限 · 数据消费图

> 配套：[PLAN-V15-下单链路修复-T8T9.md](./PLAN-V15-下单链路修复-T8T9.md) T9
> 日期：2026-12-21
> 口径：所有金额单位 = USDT；`margin`=保证金，`notional`=名义（=margin×LEVERAGE）

## 1 · 数据流（源 → 存储 → 产物键 → API → 前端）

```mermaid
flowchart LR
    subgraph SRC["数据源（只读）"]
        D1["OKX 账户余额<br/>total_eq / avail_balance"]
        D2["data/v15_state.json<br/>positions[].per_coin_budget"]
        D3[".env.v15 / systemd EnvironmentFile<br/>V15_POOL_SIZE_USDT<br/>V15_MAX_POSITION_USD（新）<br/>V15_MAX_TOTAL_NOTIONAL_USD（新）"]
    end

    subgraph CALC["计算（lib/capital_manager）"]
        E1["_resolve_capital_budget()<br/>mode=dynamic|fixed"]
        E2["_resolve_v15_budget_pool()<br/>gross / used / net / eff_MIN"]
        E3["per_coin_budget"]
        E4["base_usd / addon1..4_usd"]
        E5["T9 钳制闸<br/>cap_margin = MAX_POSITION_USD / LEVERAGE<br/>capped_by_max_position"]
        E6["T9 总名义闸<br/>rest = MAX_TOTAL_NOTIONAL − v15_used×LEVERAGE<br/>capped_by_total_notional"]
    end

    subgraph STORE["存储 / 产物键"]
        F1["alloc（内存返回体）<br/>+ degraded[]<br/>+ max_position_usd<br/>+ max_total_notional_usd<br/>+ base_usd_before_cap"]
        F2["data/v15_state.json<br/>positions[coin].base_usd / addon*_usd<br/>positions[coin].degraded（可选新增）"]
        F3["logs/v15/v15_YYYYMMDD.log<br/>开仓行 / 钳制行 / below_min_notional 行"]
    end

    subgraph API["API（不新增路由）"]
        G1["GET /api/v15-ct/capital-allocation<br/>+ position_caps{max_position_usd,<br/>max_total_notional_usd, degraded[]}"]
        G2["GET /api/v15-ct/decisions<br/>[本次不改]"]
    end

    subgraph FE["前端"]
        H1["资金面板：上限徽标<br/>「单笔上限 40 / 生效中」"]
        H2["降级 chip：capped_by_max_position<br/>capped_by_total_notional<br/>below_min_notional"]
    end

    D1 --> E1 --> E2
    D2 --> E2
    D3 --> E2
    D3 --> E5
    D3 --> E6
    E2 --> E3 --> E4 --> E5 --> E6 --> F1
    F1 --> F2
    F1 --> F3
    F1 --> G1 --> H1
    F1 --> G1 --> H2
    G2 -.->|"决策列表（不变）"| H1
```

## 2 · 字段契约表（producer → consumer）

| 字段 | producer | consumer | 类型/单位 | 缺省 | 示例（示例值） |
|---|---|---|---|---|---|
| `V15_POOL_SIZE_USDT` | `.env.v15` | `_resolve_v15_budget_pool` | float / USDT，**floor** | 200 | `40`（仅抬高下界，不是上限） |
| `V15_MAX_POSITION_USD` | `.env.v15` | `calculate_per_coin_allocation` | float / 名义 USDT | 0=不钳制 | `40` → 保证金上限 8（5x） |
| `V15_MAX_TOTAL_NOTIONAL_USD` | `.env.v15` | `calculate_per_coin_allocation` | float / 名义 USDT | 0=不钳制 | `200` |
| `alloc.degraded` | `calculate_per_coin_allocation` | `v15_trader` / API | list[str] | `[]` | `["capped_by_max_position"]` |
| `alloc.max_position_usd` | 同上 | API | float \| None | `None` | `40.0` |
| `alloc.max_total_notional_usd` | 同上 | API | float \| None | `None` | `200.0` |
| `alloc.base_usd_before_cap` | 同上 | 日志/审计 | float / 保证金 | 等于 `base_usd` | `40.58` |
| `alloc.base_usd` | 同上 | `execute_open_position` | float / 保证金 | — | `8.0`（钳制后） |
| `positions[coin].degraded` | `execute_open_position` | 前端/复盘 | list[str] | 缺省=无 | `["capped_by_max_position"]` |
| 日志码 `below_min_notional` | `execute_open_position` | 人工排查 | str | — | 钳制后 sz<lot_sz |

## 3 · 降级分支（FAIL-OPEN 与硬放弃）

```mermaid
flowchart TD
    A["alloc 返回"] --> B{"allowed ?"}
    B -->|"false: capped_by_total_notional"| Z1["本轮不开仓<br/>日志记 total_notional_exhausted"]
    B -->|"false: 其它原因"| Z2["沿用旧日志"]
    B -->|是| C["order_notional = base_usd×vol_mult×timing_mult×LEVERAGE"]
    C --> D{"sz ≥ lot_sz ?"}
    D -->|否| Z3["跳过，不放大到最小量<br/>日志 below_min_notional<br/>（不得悄悄成交）"]
    D -->是| E["市价开底仓"]
    E --> F["挂加仓网格（T8 节流）"]
    F --> G["state 落盘"]
```

**单位易错点（必须按此实现）**：
- `LEVERAGE=5` 时 `notional = margin × 5`；`V15_MAX_POSITION_USD=40` 对应 `base_usd ≤ 8`。
- 钳制比较全部用 **notional**；落盘 `base_usd` 仍是 **margin**（避免下游二次×5 导致反向放大）。

## 4 · 幂等 / 可审计

- 钳制为纯函数（输入 alloc 数值 → 输出 alloc），无 IO、无随机，可重复计算。
- `base_usd_before_cap` 常驻返回体（未钳制时等于 `base_usd`），供审计对比。
- 未设上限时所有新增键取值为 `[] / None / 等于原值`，不改变既有数值字段。
