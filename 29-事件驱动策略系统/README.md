# 29-事件驱动策略系统

> **定位**：独立事件驱动交易系统；信号经 42 总线 `29-event` 对外发布，自身不新开仓；强度分档：中高强度**阻止反向开仓**，更高强度**平逆向仓**（仅 50-NN 受管持仓）
> **版本**：v2.0-draft | **创建日期**：2026-10-04 | **改造日期**：2026-12-01
> **状态**：🚧 v2.0 改造中，唯一事实源见 `docs/SPEC-29二层门禁与新闻驱动-v0.1.md`

## v2.0 改造摘要（2026-11-30）

| 维度 | v1.0 | v2.0 |
|---|---|---|
| 角色 | 独立子交易系统（可开仓） | 独立事件驱动系统（信号→42；自身不新开仓）+ 分档门禁 |
| 触发 | 宏观日历事件 | 宏观事件 + `news_shock`（39 新闻热度/情绪） |
| 定向 | 单一方向 | `event_type × asset_class` 矩阵，按类别分别判定 |
| 决策 | 6 维 composite | 矩阵先验 + 54 统计证据 + 受约束 LLM 建议，最终由 M1 轻量模型执行 |
| 输出 | 开仓/仓位/SL-TP | `EventSignal`（→42）+ `VetoState(targets)` + reduce-only 平仓意图 |
| 执行 | `EventDrivenTrader` | 42 发布信号；50/22 拦截开仓；22 平逆向仓（强度 ≥ close 档） |

> v1.0 `EventDrivenTrader` 的开仓能力在 v2.0 中**关闭**（`ALLOW_OPEN=False`），但事件信号仍持续产出并经 42 `29-event` 发布；平仓范围仅 50-NN 受管持仓，23 域不受影响。

> **事件源收口（2026-12-02）**：29 为**唯一事件权威**，11-event-arbitrage 已退役。每轮 `run.py gate` 由 `event_signal_publisher` 把 VetoState 投影为逐标的 `event_signal.v1` 并原子写 `runtime/event_signal_state.json`，42 优先消费；切换采用「共享开关 + 29 presence ≥80% 达标自动切」，默认仍 legacy。契约见 `1-ARCHITECTURE/v2/SPEC-20261202-事件源收口-11事件套利退役与29接管-v0.2.md`。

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
| `event_asset_matrix` | 事件 canonical 归一 + sub_type 推断 + 12 桶 sign 矩阵 |
| `news_event_source` | 39 新闻 → 类别方向/脉冲强度 + `news_sentiment_score` |
| `news_writeback` | 情绪回写 23/29 `kline_data`（仅命中桶覆盖） |
| `event_gate_runner` | VetoState 1.2、0.75/0.55 滞回、`close=0.85` 分档、原子写、审计、激活通知 |
| `veto_reader` | VetoState 只读消费（fresh/hold、mode=live、方向冲突，FAIL-OPEN） |
| `close_intent` | 50-NN 逆向持仓 → reduce-only 平仓意图（强度 ≥ `close` 档；排序/限量/幂等键） |
| `stat_baseline` | 证据包 → 统计基线分数（CAR/t 值/前瞻分位/z 分位） |
| `event_llm_reasoner` | 受约束 LLM：三重校验、超时/限额/缓存降级（仅审计；P1-7 回放 C≡B → `llm_live_allowed=False`） |
| `direction_fusion` | 矩阵 × 基线 × LLM 三方融合（冲突降级、影响限幅） |
| `abc_replay` | A/B/C 对照回放（Brier/命中率/误平成本 + LLM 准入） |
| `abc_sample_builder` | 宏观事件 + 价格 → 回放样本（严格 as_of、历史 CAR/zscore、无 LLM 历史输出时 C≡B） |
| `regime_context` | 48 四态 + 40 象限平滑与强度乘数（复用不重算） |
| `regime_matrix` | P1-8 相位覆盖：risk_off/crisis 下整桶方向翻转，缺失回退静态矩阵 |
| `timing_vol_gate` | P1-9 技术指标 → timing/vol advisory（不产方向票，缺失 FAIL-OPEN） |
| `weight_calibration` | P1-9 权重先验：滚动拟合 + 收缩 + 样本外 Brier 接受门槛 |
| `vol_linkage` | P1-11 vol_state/linkage → 单轮上限/执行倍数（β/ρ 不显著只收紧） |
| `m1_model` | P2-1/P2-2 M1 管线：事件级切分 + LightGBM + 等渗校准 + 样本门槛（<500 事件不训练） |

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
│   ├── event_asset_matrix.py      # v2.0 事件→12 桶矩阵
│   ├── news_event_source.py       # v2.0 新闻聚合
│   ├── news_writeback.py          # v2.0 情绪回写
│   ├── event_gate_runner.py       # v2.0 VetoState 状态机
│   ├── veto_reader.py             # v2.0 只读消费
│   ├── close_intent.py            # v2.0 reduce-only 平仓意图
│   ├── stat_baseline.py           # v2.0 统计基线
│   ├── event_llm_reasoner.py      # v2.0 受约束 LLM（审计）
│   ├── direction_fusion.py        # v2.0 三方融合
│   ├── abc_replay.py              # v2.0 A/B/C 回放
│   ├── abc_sample_builder.py      # v2.0 回放样本回填
│   ├── regime_context.py          # v2.0 regime 平滑与强度乘数
│   ├── regime_matrix.py           # v2.0 相位覆盖矩阵（缺失回退静态）
│   ├── timing_vol_gate.py         # v2.0 技术指标 timing/vol advisory
│   ├── weight_calibration.py      # v2.0 权重先验与滚动校准
│   ├── vol_linkage.py             # v2.0 vol_state/linkage 节奏约束
│   ├── m1_model.py                # P2 M1 LightGBM + 校准 + 样本门槛
│   ├── conviction_scorer.py       # v1.0
│   ├── event_dominance_controller.py
│   └── event_case_library.py
├── scripts/calibrate_news_threshold.py  # 阈值标定
├── scripts/replay_abc.py               # P1-7 A/B/C 回放 CLI
├── scripts/build_event_samples.py      # P1-7 样本回填 CLI
├── tests/                     # 全量套件；v2.0 新增 171 条（P0 92 + P1 79）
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
