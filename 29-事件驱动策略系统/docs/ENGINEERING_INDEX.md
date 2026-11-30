# 事件驱动策略系统 — 工程索引

> **版本**：v2.0-draft | **更新日期**：2026-11-30
> **模块定位**：主神经网络（42/50）的二层风控门禁 + 逆向平仓执行者（不再独立开仓）
> **事实源**：`docs/SPEC-29二层门禁与新闻驱动-v0.1.md`
> **状态**：SPEC v0.1 已评审；P0-0/P0-1/P0-3 与新闻回写已落地（92 条新增测试通过），P0-4 起待开工

## 1. 模块概览

事件驱动策略子交易系统：v1.0 为独立开仓子系统；**v2.0 改为主神经网络（42/50）的二层风控门禁 + 逆向持仓平仓执行者**，专注离散单点宏观事件与 `news_shock` 的冲击响应。

## 1.1 v2.0 已落地模块（2026-11-30）

| 文件 | 职责 |
|------|------|
| `event_driven/event_asset_matrix.py` | 39→canonical 归一、sub_type 推断、13 canonical × 11 桶 sign 矩阵、scope 路由 |
| `event_driven/news_event_source.py` | 新闻按类别聚合方向/脉冲强度，输出 `NewsTrack` 与 `news_sentiment_score` |
| `event_driven/news_writeback.py` | 情绪回写 `kline_data`（仅命中桶覆盖，FAIL-OPEN） |
| `event_driven/event_gate_runner.py` | VetoState schema 1.1、0.75/0.55 滞回、原子写、审计 JSONL |
| `scripts/calibrate_news_threshold.py` | 新闻阈值网格回放与误触发/抖动统计 |

## 2. 核心文件

| 文件 | 职责 | 行数 |
|------|------|------|
| `event_driven/event_driven_strategy.py` | EventDrivenStrategy + EventDrivenTrader + EventSignal + compute_impulse | ~1250 |
| `event_driven/conviction_scorer.py` | ConvictionScorer 6 因子置信度评分 | ~300 |
| `event_driven/event_dominance_controller.py` | EventDominanceController 主导控制 + 降档安全 | ~400 |
| `event_driven/event_case_library.py` | EventCaseLibrary FOMC 案例库 + 自学习 | ~350 |

## 3. 公开 API

### 3.1 策略核心

| 类/函数 | 说明 |
|---------|------|
| `EventDrivenStrategy` | 5 维评分策略引擎 |
| `EventDrivenTrader` | 独立子交易系统执行器 |
| `EventSignal` | 事件信号契约（frozen dataclass） |
| `compute_impulse(event_type, days_since, strength)` | 单点脉冲指数衰减函数 |
| `neutral_event_signal()` | 中性信号工厂 |

### 3.2 置信度

| 类 | 说明 |
|----|------|
| `ConvictionScorer` | 6 因子加权置信度评分 |
| `ConvictionResult` | 评分结果（含 filter_level / position_params） |

### 3.3 主导控制

| 类 | 说明 |
|----|------|
| `EventDominanceController` | 宏观事件主导控制器（双层门控 + 降档） |
| `DominanceDecision` | 主导控制决策 |

### 3.4 案例库

| 类 | 说明 |
|----|------|
| `EventCaseLibrary` | FOMC 事件案例库（检索 + 统计 + 学习） |
| `EventCase` | 单个事件案例 |

## 4. 关键常量

| 常量 | 说明 |
|------|------|
| `PHASE_THRESHOLDS` | 阶段动态信号阈值（pre/event/repricing） |
| `EVENT_IMPULSE_TAU` | 事件脉冲 e-folding 时间常数 τ（fomc=3.0, cpi=2.0, nfp=1.5, ppi=1.0 天；t=τ 保留 36.8%） |
| `PHASE_POSITION_MULT` | 阶段仓位乘数 |
| `ELASTICITY_TREND_FOLLOW/MEAN_REVERT/NONE` | 弹性系数常量 |

## 5. 测试

| 测试文件 | 覆盖 |
|----------|------|
| `tests/test_event_driven_strategy.py` | EventDrivenStrategy 5 维评分 |
| `tests/test_event_signal_contract.py` | EventSignal 契约 + EventDrivenTrader |
| `tests/test_phase3_event_driven_upgrade.py` | Phase 3 升级（脉冲/阈值/5维修订） |
| `tests/test_event_case_library.py` | EventCaseLibrary |
| `tests/test_event_dominance_controller.py` | EventDominanceController |
| `tests/test_event_asset_matrix.py` | v2.0 矩阵：canonical/sub_type/11 桶/MACRO 广播/个股不外溢 |
| `tests/test_news_event_source.py` | v2.0 新闻聚合：方向/强度/去噪/作用域/情绪回写 |
| `tests/test_news_writeback.py` | v2.0 回写：命中桶覆盖、无 target 保留、缓存、FAIL-OPEN |
| `tests/test_event_gate_runner.py` | v2.0 VetoState：schema/滞回/原子写/损坏与过期容错/审计 |

**测试结果**：v2.0 新增 92 条全部通过；全量套件仅 `test_pulse_elasticity_trend_follow` 为存量无关失败（2026-11-30）。

## 6. 依赖关系

### 内部依赖
- 4 个核心文件均为纯标准库依赖，无相互 import

### 外部消费者
- `23-四层闭环自进化交易架构/dreambuddy_evolution/engines/kline_event_handler.py` — 路径发现层注入事件路径
- `23-四层闭环自进化交易架构/dreambuddy_evolution/scripts/backtest_macro_event.py` — 回测脚本
- `23-四层闭环自进化交易架构/dreambuddy_evolution/adapters/data_pipeline.py` — v2.0 可选调用 `news_writeback`（无 target 时保留 SentimentBridge 原值）

### 兼容层
- `23-四层闭环自进化交易架构/dreambuddy_evolution/engines/` 下保留 4 个 re-export shim，向后兼容

## 7. 迁移记录

2026-10-04：从 `23-四层闭环自进化交易架构/dreambuddy_evolution/engines/` 迁出至本目录，成为独立子交易系统。
2026-11-30：v2.0 二层门禁改造；落地 `event_asset_matrix` / `news_event_source` / `news_writeback` / `event_gate_runner`，v1.0 `EventDrivenTrader` 开仓链路废弃（仅保留只读评估）。
