# DESIGN · 双链路放量 — 架构链路图（v0.2）

> 配套：[SPEC-20261220-双链路放量参数统一放大-v0.2.md](./SPEC-20261220-双链路放量参数统一放大-v0.2.md)
> v0.2 修订：修正 23 出口链路（P0-1）；新增跨域杠杆冲突边（P0-3）；`set_leverage` 落点改为网关侧。
> 图例：实线=现存调用；虚线=本次新增接线；`[不改]`=本次不动；`⚠`=越界/风险点。

```mermaid
flowchart TB
    subgraph L23["23 域 · 自进化（阶段1 灰度）"]
        A1["entry_runner"] --> A2["EvolutionEntryLoop._size<br/>budget/min/max/leverage"]
        A2 --> A3["_apply_quota<br/>40 弹性约束"]
        A3 -. "shadow 跳过（待取证 P0-5）" .-> A4["build_entry_decision<br/>payload.notional_usdt"]
        A4 -. "新增 payload.leverage" .-> A5["22 Gateway.submit"]
        A5 --> A6["Gateway._place_order"]
        A6 -. "新增：set_leverage（20 行处）<br/>EVOLUTION_SET_LEVERAGE" .-> A7["tee_core.execute_market_compat"]
        A7 --> A8["okx_client.place_order"]
        A8 --> A9[("OKX 交易所")]
        A10["ripple_engine<br/>vol_ratio 门槛"] --- A2
        A11["decision_signal<br/>SL/TP ATR × 硬顶 0.45/lev"] --- A4
        A12["[不改] 闸门顺序 / FTC 轨道 / 域隔离"] --- A2
    end

    subgraph L50["50 → 13 → 22 链 · 主神经网络（阶段2）"]
        B1["50 make_decision<br/>position_pct 0~100"] --> B2["22 risk_bridge.precheck"]
        B2 --> B3["13 PreTradeGate<br/>GATE 规则"]
        B3 --> B4["13 CapitalAllocator PACA<br/>冷启动 default_pct / 缓存 Kelly"]
        B4 --> B5["40 ConstraintEnvelope<br/>leverage_cap / per_symbol_pct"]
        B5 --> B6["22 x1_live_executor<br/>MAX_LEVERAGE / notional cap"]
        B6 --> B7["live_order_bridge<br/>set_leverage + place_order"]
        B7 --> B8[("OKX 交易所")]
        B9["50 volatility.resolve_sl_tp_pct<br/>2.5×ATR / 9.5% / 19%"] --- B1
        B10["[不改] 50 方向/评分/权重"] --- B1
        B11["[不改] 11 BDSM/BCRM 参数<br/>独立进程、共用账户"] -. "⚠ 同 instId 杠杆可能互相覆盖" .-> B8
    end

    subgraph GOV["治理与观测"]
        C1["16 capital_allocator.json<br/>default/min/max/exposure"]
        C2["22 live_symbols.json<br/>cap/floor/min_margin"]
        C3["40 macro_constraint_params.json<br/>leverage_cap 3.0→7.0"]
        C4["22 order_gates.json [不改]"]
        C5["gateway.jsonl / chain_events<br/>含 set_leverage before/after"]
    end

    C1 --- B4
    C2 --- B6
    C3 --- B5
    C4 --- B6
    B7 --- C5
    A6 --- C5

    A5 == "⚠ 跨域：23 经 22 网关单出口" ==> B6
    A6 -. "⚠ 新增 set_leverage 前须查他域持仓<br/>同 instId+posSide 沿用原杠杆" .-> B7
    A9 -. "⚠ 23/50/11 共用一个交易所账户<br/>域隔离只解决配额，不解决总敞口" .- B8
```

## 关键判读（v0.2）

1. **23 的下单出口是 `Gateway._place_order → tee_core → okx_client`**，与 50 的 `live_order_bridge` 完全两条线。给 23 加杠杆必须落在网关侧（或 entry_loop 提交前），改 `live_order_bridge` 对 23 无效。
2. **A6 → B7 的虚线是本次最大新增风险**：`set_leverage` 作用域是 `instId + posSide`，23 与 50 共用账户，后调用者覆盖前者。裁决三条见 SPEC §5.3。
3. **40 包络（B5）仍是影子**：`leverage_cap` 改 7.0 只对齐口径，需 §5.0 云取证后才能断言是否已生效。
4. **溢出点**：域隔离不覆盖账户总敞口；放量后账户级保证金占用是唯一真实护栏（验收 <70%）。
