# 架构链路图 · 荐币三组件

> 配套 SPEC：[SPEC-20261221-荐币三组件-v0.1.md](./SPEC-20261221-荐币三组件-v0.1.md)
> 用途：评审输入（三图门禁第 1 张）。虚线框为本次**不改**的既有系统，实线框为本次新增/改造。

## 1. 主链路

```mermaid
flowchart TB
    subgraph UP["上游数据源（本次不改）"]
        BUS["42 总线<br/>bus_state.json"]
        SCAN["子系统扫描<br/>ranking_subsystem_signals.json"]
        POOL["周度币池<br/>coin_pool.json"]
        ASSET["资产池<br/>ranking_asset_pool.json"]
        MACRO["40 域周期<br/>cycle_state / asset_rotation / strategy_mapping"]
        CAL["经济日历 + 新闻<br/>us_macro_calendar / ranking_news.json"]
        SECTOR["赛道截面<br/>cross_asset_matrix / sector_waterline"]
        TECH["技术指标<br/>动量 / MA / ATR 分位"]
    end

    subgraph NEW["本次新增（pick_ranking.py 单文件三段）"]
        S["① 扫描器 scan()<br/>候选并集 + 可交易性门槛<br/>删除常量兜底"]
        E["② 过滤评估器 evaluate()<br/>五维 0-2 → 归一 → ≥6 → 排序"]
        D["③ 决策器 decide()<br/>方向共识 + 星级 + 强度 + SL/TP"]
    end

    subgraph KEEP["本次改造（保留旧路径为降级）"]
        TR["trading_ranking.py<br/>优先读新产物，缺失回退旧逻辑"]
    end

    subgraph DOWN["下游（本次不改）"]
        API["/api/trading-ranking/today"]
        FE["今日热门资产 Tab<br/>新增五维明细"]
    end

    BUS --> S
    SCAN --> S
    POOL --> S
    ASSET --> S
    S -->|"pick_candidates.json"| E
    MACRO --> E
    CAL --> E
    SECTOR --> E
    TECH --> E
    E -->|"pick_scores.json"| D
    D -->|"pick_ranking.json"| TR
    TR --> API --> FE

    CARD["决策卡预计算<br/>ranking_decision_cards.json"] --> D
    NEWS["新闻 / 统计洞察<br/>ranking_news / ranking_insights"] --> D
```

## 2. 域边界与越界点

| 边界 | 允许 | 禁止（越界） |
|---|---|---|
| 42 总线 | 只读 `bus_state.json` | 改 schema、新增 publisher、写总线 |
| 子交易系统（11/12/17/23/29/40） | 只读其已发布信号/状态文件 | 调用其内部推理函数实时计算、改其内部逻辑 |
| `coin_pool.json` | 只读（V15 实盘 SSoT） | 写入、合并榜单候选进币池 |
| 18/19 域数据 | 只读落库表与采集产物 | 新增采集任务（财报源属 P2 独立立项） |
| 下单链路 | 无 | 任何下单/仓位/目标价输出 |

## 3. 组件调用方向（谁调谁）

```mermaid
flowchart LR
    PICK["pick_ranking.py"] -->|"import 只读函数"| AP["ranking_asset_pool.OkxFeed / score_symbol"]
    PICK -->|"import 只读函数"| DC["ranking_decision_card（ATR / BCRM2 / CBR）"]
    TR["trading_ranking.py"] -->|"读文件"| PICK
    PY["cron 每日一次"] --> PICK
```

- 调用方向单一：`pick_ranking.py` 只作为**消费者**引用既有模块的只读函数（`OkxFeed`、`score_symbol`、决策卡计算），不反向被引用。
- 新增依赖仅一处：`trading_ranking.py` 读 `pick_ranking.json`，写入方只有 `pick_ranking.py`。

## 4. 写盘产物

| 产物 | 生产者 | 消费者 | 新鲜度 |
|---|---|---|---|
| `scheduler_data/pick_candidates.json` | 扫描器 | 过滤评估器 | 当日 |
| `scheduler_data/pick_scores.json` | 过滤评估器 | 决策器 | 当日 |
| `scheduler_data/pick_ranking.json` | 决策器 | `trading_ranking.py` | 当日（>24h 失效回退） |
| `scheduler_data/ranking_frontend_cache.json` | `trading_ranking.py`（既有） | API | 1h（既有） |

## 5. 本次不改 / 越界点标注

- **不改**：42 总线 schema、6 个子系统的推理代码、`coin_pool.json` 生成流程、V15 执行链、`/api/trading-ranking/today` 路由与缓存机制、前端 Tab 结构。
- **越界点（仅 1 个）**：`trading_ranking.py` 的候选组装段被替换为「读新产物 + 旧逻辑回退」，属于同一文件内的收敛，不新增跨域调用。
- **风险点**：扫描器依赖 42 与子系统扫描产物的时效，若两者同时过期，榜单可能不足 10 条——按 SPEC §6 接受空席位，不回填常量。
