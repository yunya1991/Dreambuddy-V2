# DESIGN-研究双轨走势取数口径 · 数据消费图

对应 SPEC：[SPEC-20261225-研究双轨走势取数口径-v0.1.md](./SPEC-20261225-研究双轨走势取数口径-v0.1.md)

```mermaid
flowchart LR
    subgraph 数据源
      A1["OKX /api/v5/market/ticker"]
      A2["18 数据获取中心<br/>ccxt hour bars / daily bars"]
      A3["宏观快照 gold 字段"]
    end

    subgraph 采集与存储
      B1["L0 market.ticker<br/>实时、不落库"]
      B2["19 DAL mm_metrics<br/>BTC/USDT last/high/low/open/close_1d"]
      B3["L0 宏观快照"]
    end

    subgraph 取数能力
      C1["market.price<br/>→ price 数据集"]
      C2["market.technical_indicator<br/>→ technical 数据集（P1 新增）"]
      C3["fetchMacroSnapshot<br/>→ gold 数据集（P0 条件化）"]
    end

    subgraph 底座产物
      D1["ReportBlock 当前价格与关键位<br/>价格 USD / 报价时间"]
      D2["ReportBlock 趋势与技术面<br/>MA/RSI/MACD/ATR/BOLL/量比/支撑压力"]
      D3["filled[] / missing[]<br/>missing 只含 required 未覆盖"]
    end

    subgraph 消费
      E1["A 轨 prompt【数据底座】"]
      E2["数据：已用 X；缺口 Y"]
      E3["AgentChatPanel 文本流"]
    end

    A1 --> B1 --> C1 --> D1
    A2 --> B2 --> C2 --> D2
    A3 --> B3 --> C3
    C3 --> D1
    C1 --> D3
    C2 --> D3
    D1 --> E1
    D2 --> E1
    D3 --> E2
    E1 --> E3
    E2 --> E3
```

## 字段与单位

| 数据集键 | 字段 | 单位 | 来源标注 |
|---|---|---|---|
| `price` | `value` / `as_of` / `supports` / `resistances` | USD（加密 USDT） | `L1 market.price（BTC）` |
| `technical`（新） | `bar` / `sample_n` / `span` / `close` / `ma20` / `ma60` / `price_vs_ma20` / `rsi14` / `rsi_zone` / `macd(dif,dea,cross)` / `atr14` / `atr_pct` / `boll(upper,mid,lower,pctb)` / `vol_ratio` / `support` / `resistance` / `support_dist` / `resistance_dist` / `support_touches` / `resistance_touches` | 价格为 USD；`*_pct`/`pctb`/`vol_ratio` 为比值 | `DAL mm_metrics（dal_mm_metrics）` |
| `gold` | `value` / `as_of` | USD/oz | `L1 宏观快照 gold` |

## 降级分支

| 条件 | 行为 |
|---|---|
| 标的非加密（NVDA 等） | `technical` 不取，`trend_structure` 为 optional → 不入 missing |
| L0 candles 无 OHLC | 技术块缺 ATR/支撑压力，块内 note 标注 `no_ohlc` |
| 技术指标 gate ≠ ok | 不产出技术块，`notes` 记录原因；`technical` 非必需 → 不入 missing |
| 非贵金属标的 | 不取 `gold`，不出现「黄金报价」 |
| `scenarios` 无数据源 | optional → 不入 missing（P0 修复点） |

## 口径冲突处理（重点）

`price.value` 为实时 OKX 报价，`technical.close` 为日线最后收盘（如 2026-12-23），两者天然不同。
技术块 note 固定输出：`技术指标基于日线收盘（最后观测 {span_end}），与实时报价不同源、时点不同`。
A 轨允许同时引用两者，因为二者均在底座内、且已标注时点。
