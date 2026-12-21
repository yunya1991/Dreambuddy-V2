# 数据消费图 · 荐币三组件

> 配套 SPEC：[SPEC-20261221-荐币三组件-v0.1.md](./SPEC-20261221-荐币三组件-v0.1.md)
> 用途：评审输入（三图门禁第 2 张）。标注 producer / consumer、字段单位、降级分支。

## 1. 端到端数据流

```mermaid
flowchart LR
    subgraph SRC["数据源"]
        S1["42 总线<br/>bus_state.json"]
        S2["子系统扫描<br/>ranking_subsystem_signals.json"]
        S3["周度币池<br/>coin_pool.json"]
        S4["资产池<br/>ranking_asset_pool.json"]
        S5["40 域周期<br/>cycle_state / asset_rotation / strategy_mapping"]
        S6["经济日历<br/>mm_metrics.us_macro_calendar"]
        S7["新闻快照<br/>ranking_news.json"]
        S8["赛道截面<br/>cross_asset_matrix / sector_waterline"]
        S9["技术指标<br/>OKX 日线 → 动量/MA/ATR"]
    end

    subgraph P1["扫描器"]
        SC["候选并集<br/>symbol / category / votes / price"]
    end

    subgraph P2["过滤评估器"]
        EV["五维分数<br/>每维 0-2 → 归一 0-10"]
    end

    subgraph P3["决策器"]
        DE["方向 + 星级 + 强度<br/>+ 入场/SL/TP"]
    end

    subgraph STORE["落盘产物（scheduler_data/）"]
        O1["pick_candidates.json"]
        O2["pick_scores.json"]
        O3["pick_ranking.json"]
        O4["ranking_frontend_cache.json"]
    end

    subgraph API["API"]
        A1["/api/trading-ranking/today"]
    end

    subgraph UI["前端（今日热门资产 Tab）"]
        U1["Top10 卡片<br/>星级 · 强度 · 五维明细"]
        U2["决策卡<br/>入场区间 · SL/TP · 失效线"]
        U3["空态 / 降级态"]
    end

    S1 --> SC
    S2 --> SC
    S3 --> SC
    S4 --> SC
    SC --> O1 --> EV
    S5 --> EV
    S6 --> EV
    S7 --> EV
    S8 --> EV
    S9 --> EV
    EV --> O2 --> DE
    DE --> O3 --> A1 --> O4 --> U1
    A1 --> U2
    A1 --> U3
```

## 2. 字段与单位（逐维）

| 维度 | 消费字段 | 单位 | producer | 换算/判定 |
|---|---|---|---|---|
| 宏观 | `quadrant` / `stance` / `position_band_pct` | 枚举 / 枚举 / % | 40 域 | 象限×类别方向表 → 2/1/0 |
| 宏观 | `surprise`（actual−forecast） | 百分点（pp） | 18→19 域 | 绝对值超阈值且方向不利 → 0 分 |
| 事件 | `event_type` / `direction` / `strength` / 窗口 | 枚举 / long-short / 0–1 / 小时 | 29 域 / 18 域 | 48h 内同向 → 2；反向高影响 → 0 |
| 赛道 | 3 月动量、`above_ma200` | % / 布尔 | 40 域 cross_asset_matrix | 截面前 1/3 → 2；后 1/3 → 0 |
| 赛道 | 赛道水位中位分位 | 0–100 | BDSM sector_waterline | <40 视为低估加分（加密专用） |
| 财报 | `in_earnings_window` / `surprise` | 布尔 / % | 18 域日历（P0） | 窗口外 1、窗口内 0；surprise 属 P2 |
| 技术 | `mom7/30/90`、`ma20/ma200`、`atr_pct` | % / 价格 / % | 资产池 + OKX 日线 | 三重一致 2；混合 1；破位 0 |
| 输出 | `norm_score` | 0–10（1 位小数） | 评估器 | `raw/max×10` |
| 输出 | `stars` | 0.5 星粒度 | 评估器 | 9/8/7/6 切点 |
| 输出 | `signal_strength` | 0–100（整数） | 评估器 | `norm×10` |
| 输出 | `stopLoss` / `takeProfit` / `entry.range` | 价格（本币计价） | 决策卡 | ±0.5 ATR / 2 ATR / 3 ATR |

## 3. 降级分支（每条都要可观测）

```mermaid
flowchart TB
    G1{"42 总线<br/>新鲜度 ≤48h?"}
    G1 -->|否| D1["方向票置空<br/>degraded=true"]
    G1 -->|是| OK1["票参与方向共识"]

    G2{"coin_pool<br/>≤8 天?"}
    G2 -->|否| D2["加密仅用总线/资产池<br/>不退化 mock 三币"]
    G2 -->|是| OK2["周度池参与候选"]

    G3{"资产池<br/>≤8 天?"}
    G3 -->|否| D3["商品/美股该源 0 条<br/>允许空席位"]
    G3 -->|是| OK3["动量分参与"]

    G4{"财报数据<br/>可得?"}
    G4 -->|否| D4["earnings=null<br/>missing_dims 标记"]
    G4 -->|是| OK4["窗口分 0/1"]

    G5{"可得维度<br/>≥2?"}
    G5 -->|否| D5["insufficient<br/>不评估不上榜"]
    G5 -->|是| OK5["归一评分"]

    G6{"pick_ranking.json<br/>≤24h?"}
    G6 -->|否| D6["trading_ranking 回退<br/>旧逻辑（FAIL-OPEN）"]
    G6 -->|是| OK6["新榜单直出"]
```

## 4. producer / consumer 对照

| 产物 | producer | consumer | 失效阈值 | 失效行为 |
|---|---|---|---|---|
| `bus_state.json` | 42 协调层 | 扫描器 / 决策器 | 48h | 方向票置空 |
| `ranking_subsystem_signals.json` | 子系统扫描 cron | 扫描器 / 42 publisher | 48h | 该源 0 条 |
| `coin_pool.json` | hermes-weekly | 扫描器（只读） | 8 天 | 加密候选缩小 |
| `ranking_asset_pool.json` | 资产池 producer | 扫描器 | 8 天 | 商品/美股 0 条 |
| `pick_candidates.json` | scan() | evaluate() | 当日 | 不评估 |
| `pick_scores.json` | evaluate() | decide() | 当日 | 不决策 |
| `pick_ranking.json` | decide() | `trading_ranking.py` | 24h | 回退旧逻辑 |
| `ranking_frontend_cache.json` | `trading_ranking.py` | API | 1h | 重算 |

## 5. 一份契约示例（仅字段，值为示例）

```json
{
  "generated_at": "2026-12-21T10:00:00+00:00",
  "items": [
    {
      "symbol": "AMD", "category": "index", "rank": 1,
      "score": 8.8, "stars": 4.5, "signalStrength": 88,
      "fiveDim": {"macro": 2, "event": 1, "sector": 2, "earnings": null, "tech": 2},
      "missingDims": ["earnings"],
      "direction": "long", "conflict": false,
      "decisionCard": {"entry": {"price": 0, "range": [0, 0]}, "stopLoss": 0, "takeProfit": []}
    }
  ],
  "degraded": false
}
```
