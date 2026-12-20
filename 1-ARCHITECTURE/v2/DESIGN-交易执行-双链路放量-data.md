# DESIGN · 双链路放量 — 数据消费图（v0.2）

> 配套：[SPEC-20261220-双链路放量参数统一放大-v0.2.md](./SPEC-20261220-双链路放量参数统一放大-v0.2.md)
> v0.2 修订：补 13 PACA 的 Kelly / 冷启动双分支（P1-4）；权益降级标 ⚠；登记 `margin_usdt`。

```mermaid
flowchart LR
    S1["18 数据获取中心<br/>K线/行情"] --> S2["23 DataPipelineAdapter<br/>atr_pct / vol_5 / vol_20"]
    S2 --> S3["特征键<br/>kline.atr_pct、vol_ratio"]
    S3 --> S4["ripple_engine<br/>vol_threshold"]
    S3 --> S5["decision_signal<br/>SL/TP: ×ATR、硬顶 0.45/lev"]
    S5 --> S6["FinalDecisionSignal<br/>payload.notional_usdt(USDT)<br/>payload.leverage(倍, 新增)"]

    S6 --> R1["22 Gateway._place_order<br/>notional→sz 换算"]
    R1 --> R2["22 PositionLedger<br/>notional = qty×px×ct_val"]
    R2 --> R3["持仓快照 by_class/by_symbol/gross"]
    R3 --> R4["23 used_notional_fn<br/>域隔离过滤"]
    R4 --> S4
    R1 --> R5["set_leverage 回读<br/>before/after_lever"]
    R5 --> S7["验收账本<br/>gateway.jsonl / x1_live_fills.jsonl / chain_events"]

    N1["50 evidences"] --> N2["make_decision<br/>position_pct(0~100)"]
    N2 --> N3["22 risk_bridge<br/>notional_usdt / leverage"]
    N3 --> N4{"13 PACA 分支"}
    N4 -- "币不在缓存<br/>冷启动" --> N5["default_pct 0.20 × expansion"]
    N4 -- "币在 all_trades 缓存<br/>Kelly 路径" --> N6["Kelly 输出 0.06 ~ 0.50"]
    N5 --> N7["final_position_pct(0~1)"]
    N6 --> N7
    N7 --> N8["x1 payload<br/>notional_usdt / margin_usdt / leverage"]
    N8 --> N9["live_order_bridge<br/>contracts = notional/(px×ct_val)"]
    N9 --> R5

    C1["16 capital_allocator.json<br/>default 0.20 / min 0.06 / max 0.50"] --> N4
    C2["22 live_symbols.json<br/>cap 1000 / floor 400 / min_margin 80U"] --> N3
    C3["40 macro_constraint.json<br/>leverage_cap 7.0 / per_symbol 0.30"] --> N3
    C4["23 entry_loop 配置<br/>budget 4000 / max 1500 / lev 档位"] --> S6

    D1["降级：40 缺失/stale<br/>→ FAIL-OPEN 不收紧"] --> N3
    D2["降级：set_leverage 失败<br/>→ 按 min(声明,3) 预检 + 记录"] --> R5
    D3["降级：atr_pct 缺失<br/>→ 只用类别下限 SL/TP"] --> S5
    D4["⚠ 降级：权益不可用<br/>→ DEFAULT_EQUITY=10000（会直接放大/缩小金额）"] --> N4

    F1["验收看板（单文件 HTML）<br/>示例值，非产品页面"] -. "只读" .-> S7
```

## 字段与单位契约（v0.2 补 `margin_usdt`）

| 字段 | 单位 | 产生点 | 消费点 | 本次是否改口径 |
|------|------|--------|--------|----------------|
| `notional_usdt` | USDT 名义 | 23 entry_loop / 13 PACA | 22 网关 sz 换算 | 否（只改取值） |
| `position_pct`(50) | 0~100 百分数 | 50 make_decision | 13 方向偏置钳位 | 否 |
| `final_position_pct` | 0~1 小数 | 13 PACA（冷启动或 Kelly） | 22 定容 | 否 |
| `leverage` | 倍数（3/5/7） | 杠杆档位映射（新增） | set_leverage / 保证金预检 | **是：新增 23 侧字段** |
| `margin_usdt` | USDT 保证金 | 22 x1 | 审计 / 验收 | 是（随金额翻倍） |
| `atr_pct` | 百分比 | 23 特征层 / 50 适配器 | SL/TP | 否 |
| `vol_ratio` | 无量纲倍数 | 23 特征层 | ripple 门槛 | 否（只改阈值） |

## 判读（v0.2）

1. **50 的金额有两条路径**：冷启动 `default_pct=20%`，缓存命中走 Kelly（6%~50%）。翻倍对存量币的效果必须按币统计，不能看全局均值。
2. **权益降级 D4 是 ⚠**：`10000` 兜底会让 Kelly/default 的百分比直接乘出一个错误金额，比普通降级危险，验收要单列 `equity_source=fallback` 的订单。
3. **`margin_usdt` 入账**：放量后保证金才是真实约束，必须以交易所回读杠杆算出的保证金与审计值对账。
4. 降级全部 FAIL-OPEN，表现为「部分标的没放大」——验收按标的统计放大命中率。
