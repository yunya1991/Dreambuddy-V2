# DESIGN-V15-动态币池 · 架构链路图

> 配套：[SPEC-V15-动态币池-季度刷新.md](./SPEC-V15-动态币池-季度刷新.md) v0.5
> 日期：2026-12-21
> 图内标注：`[本次不改]` = 仅作为消费者出现；`[越界点]` = 跨域只读边界

## 1 · 主链路（季度写入 → 每日运行）

```mermaid
flowchart TD
    subgraph S1["季度刷新（人工触发，写盘需确认）"]
        T1["cron / 手动<br/>scripts/refresh_coin_pool.py"] --> T2["读 40 域 config/asset_universe.json<br/>asset_universe.v1 · crypto 23 + us_stock 28 [越界点: 只读 JSON]"]
        T2 --> T3["R1 宽池过滤<br/>is_supported(okx) ∩ is_martin_safe<br/>（crypto / us_stock 各跑一遍）"]
        T3 --> T4["R2 估值过滤（仅 crypto）<br/>lib/valuation_reader.py<br/>tier∈{L1,L0.5} 且 V≥min_v"]
        T3 --> T4S["R2-stock 不施加<br/>val_uncovered"]
        T4 --> T5["R3 技术否决<br/>近 20 日 tech_conf 中位数 ≥ 60（不排序）"]
        T5 --> T6["R4 配额<br/>crypto 15 席（tier 组序, V 降序）"]
        T4S --> T6S["R4-stock<br/>us_stock 5 席（tech_conf 降序）<br/>技术分源: v15-api /decisions?symbols="]
        T6 --> T7["R5 持仓并入<br/>pool = 稳定序(selected ∪ carried_over)"]
        T6S --> T7S["watchlist<br/>（美股仅展示/排名）"]
        T7 --> T8{"dry-run 差异<br/>人工确认"}
        T8 -->|拒绝| T9["不写盘<br/>保留上一版"]
        T8 -->|"--apply --approved-by"| T10["写 data/v15_coin_pool.json<br/>pool + watchlist + quota<br/>旧池归档 pool_history/&lt;旧季度&gt;.json"]
    end

    subgraph S2["V15 运行时（每轮 poll）"]
        U1["token_pool_loader<br/>优先级: pool.json > V15_COINS env > registry > 硬编码<br/>只读 pool（watchlist 不读）"] --> U2["COINS<br/>(FILTERED_COINS)"]
        U2 --> U3["_iterate_coins()<br/>mode=off 返回原序"]
        U3 --> U4["开仓分支<br/>budget_multiplier=k_class×k_coin×k_global"]
        U2 --> U5["manage_all_positions<br/>for coin in COINS [本次不改]"]
        U4 --> U6["lib/capital_manager<br/>calculate_per_coin_allocation"]
        U6 --> U7["下单（云端唯一写入口）"]
    end

    subgraph S3["展示链路（只读，不下单）"]
        V1["v15-api _decisions_coins()<br/>pool ∪ watchlist（去重）"]
        V2["BFF v15_cycle_valuation.py<br/>P3=加密货币 · P4=并集"]
        V3["前端 Tab2 P4<br/>asset_class 徽标（美股/币）"]
    end

    T10 -.->|"次日生效"| U1
    T10 -.->|"展示生效"| V1 --> V2 --> V3
```

## 2 · 域边界与写盘产物

```mermaid
flowchart LR
    subgraph D40["40-周期神经网络系统"]
        A1["config/asset_universe.json<br/>asset_universe.v1（导出产物）"]
        A2["asset_classes.py<br/>SSoT（14 域不直读）"]
    end
    subgraph D11["11-易经推理系统"]
        B1["BDSM 快照<br/>valuation_v2"]
    end
    subgraph D14["14-V15经典马丁策略"]
        C1["scripts/refresh_coin_pool.py<br/>(新增)"]
        C2["lib/coin_ranker.py<br/>[本次不改]"]
        C3["lib/valuation_reader.py<br/>[本次不改]"]
        C4["data/v15_coin_pool.json<br/>(新增产物键)"]
        C5["data/pool_history/*.json<br/>(旧池归档, archive)"]
        C6["core/v15_trader.py<br/>[仅 loader 层改动]"]
    end
    A2 -->|"同域导出"| A1
    A1 -->|"只读 JSON<br/>[越界点 B-001]"| C1
    B1 -->|"C3 已封装"| C3 --> C1
    C2 --> C1
    C1 --> C4
    C1 --> C5
    C4 --> C6
```

## 3 · 三态行为（与既有 `V15_SELECT_MODE` 正交）

| 池来源 | `SELECT_MODE=off` | `=shadow` | `=on` |
|---|---|---|---|
| 无池文件（今天） | 原行为，零 IO | 读上游只记日志 | 按系数施加 |
| 有池文件（新增） | COINS 变新池，仍不读排序上游 | 同左 + 影子日志 | 同左 + 系数/排序 |

`mode=off` 的字节等价口径修正为：**同 COINS 输入下逐字节等价**。池文件变更属配置输入变化，不算回归。

**池顺序语义（P0-2 修法）**：`pool` 一律按 40 域 `crypto.members` 的**声明序**存储，季度名次只写进 `selected[].rank`。因此换池只改变"哪些币在池内"，不改变"既有币的遍历先后"——`mode=off` 的开仓优先级不会被季度排序悄悄重排。

## 4 · 本次不改清单

| 模块 | 原因 |
|---|---|
| `manage_all_positions` 的 `for coin in COINS` | 由 R5 在写入侧兜住持仓，避免动核心循环 |
| `v15_signal.py` 的 16 层门槛 | 与选币正交 |
| 加仓 / 止盈 / 离场 / 止损 | 硬约束：不接止损、不收缩已持仓 |
| 前端 Tab2 / BFF | 本期仅 P4 行加资产类别徽标；不改 Tab 结构、不改 BFF 路由 |
| 11 域、40 域任何写路径 | 只读 |
