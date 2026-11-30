# 29-事件驱动策略系统

> **定位**：主神经网络（42/50）的**二层风控门禁 + 逆向持仓平仓执行者**；不再独立开仓
> **版本**：v2.0-draft | **创建日期**：2026-10-04 | **改造日期**：2026-11-30
> **状态**：🚧 v2.0 改造中，唯一事实源见 `docs/SPEC-29二层门禁与新闻驱动-v0.1.md`

## v2.0 改造摘要（2026-11-30）

| 维度 | v1.0 | v2.0 |
|---|---|---|
| 角色 | 独立子交易系统（可开仓） | 二层门禁 + 逆向平仓执行者（**禁止开仓**） |
| 触发 | 宏观日历事件 | 宏观事件 + `news_shock`（39 新闻热度/情绪） |
| 定向 | 单一方向 | `event_type × asset_class` 矩阵，按类别分别判定 |
| 决策 | 6 维 composite | 矩阵先验 + 54 统计证据 + 受约束 LLM 建议，最终由 M1 轻量模型执行 |
| 输出 | 开仓/仓位/SL-TP | `VetoState(targets)` + reduce-only 平仓意图 |
| 执行 | `EventDrivenTrader` | 22 网关拦截开仓 / 平仓放行 |

> v1.0 的 `EventDrivenTrader` 开仓链路在 v2.0 中**废弃**（仅保留只读评估）；平仓范围仅 50-NN 受管持仓，23 域不受影响。

## 概述

事件驱动策略子交易系统，专注于**离散单点宏观事件的冲击响应**（脉冲，小时-天尺度），与趋势策略（连续价格序列的方向性判断，天-周尺度）形成互补。

**核心策略逻辑**：买预期，卖事实
- 预期阶段：市场提前消化利空 → 空头偏向
- 事件落地：利空出尽，资金反手买入 → 多头偏向
- 关键驱动：实际利率（名义利率 - 通胀预期）

## 核心能力

### v2.0（已落地）

| 模块 | 职责 |
|------|------|
| `event_asset_matrix` | 事件 canonical 归一 + sub_type 推断 + 11 桶 sign 矩阵 |
| `news_event_source` | 39 新闻 → 类别方向/脉冲强度 + `news_sentiment_score` |
| `news_writeback` | 情绪回写 23/29 `kline_data`（仅命中桶覆盖） |
| `event_gate_runner` | VetoState 1.1、0.75/0.55 滞回、原子写、审计 |

### v1.0（遗留，开仓链路已废弃）

| 模块 | 职责 |
|------|------|
| `EventDrivenStrategy` | 5 维评分策略引擎（只读评估） |
| `EventDrivenTrader` | 独立子交易系统执行器（**开仓链路废弃**） |
| `ConvictionScorer` | 6 因子置信度评分 |
| `EventDominanceController` | 宏观事件主导控制器 |
| `EventCaseLibrary` | FOMC 事件案例库 |

## 与其他子系统关系

- **初期**：独立运行，归因清晰（避免战略层式归因灾难）
- **成熟后**：通过 `SubSystemBridge.get_event_signal()` 开放接口供 BCRM2.0/自进化/战略层消费

## 目录结构

```
29-事件驱动策略系统/
├── event_driven/
│   ├── __init__.py
│   ├── event_driven_strategy.py   # v1.0 EventDrivenStrategy（只读）+ 遗留 Trader
│   ├── event_asset_matrix.py      # v2.0 事件→11 桶矩阵
│   ├── news_event_source.py       # v2.0 新闻聚合
│   ├── news_writeback.py          # v2.0 情绪回写
│   ├── event_gate_runner.py       # v2.0 VetoState 状态机
│   ├── conviction_scorer.py       # v1.0
│   ├── event_dominance_controller.py
│   └── event_case_library.py
├── scripts/calibrate_news_threshold.py  # 阈值标定
├── tests/                     # 全量套件；v2.0 新增 92 条
└── docs/                      # 五文档 + RESEARCH/CALIBRATION
```

## 快速开始

```python
from event_driven import EventDrivenStrategy, EventDrivenTrader, EventSignal

strategy = EventDrivenStrategy()
signal = strategy.evaluate(kline_data)  # 返回 EventSignal
print(signal.signal, signal.confidence)
```

## 关联文档

- [docs/README.md](./docs/README.md) — 五文档索引
- [SPEC-事件驱动策略独立化-共享事件层与弹性约束.md](../23-四层闭环自进化交易架构/SPEC-事件驱动策略独立化-共享事件层与弹性约束.md) — 架构设计 SPEC
