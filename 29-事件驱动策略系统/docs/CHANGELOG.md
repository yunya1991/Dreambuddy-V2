# 事件驱动策略系统 — 变更日志

> **版本**：v2.0-draft | **更新日期**：2026-11-30

## [2.0.0-draft] - 2026-11-30

### 变更
- 定位从"独立开仓子系统"改为 **42/50 的二层风控门禁 + 逆向持仓平仓执行者**；`EventDrivenTrader` 开仓链路废弃（仅保留只读评估）。
- 门禁只作用于 50-NN 开仓；平仓仅 50-NN 受管持仓；11 域模拟盘、23 域不受影响。

### 新增（代码）
- `event_driven/event_asset_matrix.py`：13 canonical × 11 桶 sign 矩阵、sub_type 推断、scope 路由。
- `event_driven/news_event_source.py`：新闻聚合方向/脉冲强度 + `news_sentiment_score`。
- `event_driven/news_writeback.py`：情绪回写 23/29 `kline_data`（单次计权、FAIL-OPEN）。
- `event_driven/event_gate_runner.py`：VetoState 1.1、0.75/0.55 滞回、原子写、审计。
- `scripts/calibrate_news_threshold.py`：阈值网格回放与误触发/抖动统计。

### 新增（文档）
- `docs/RESEARCH-传统金融事件驱动与周期波动-v0.1.md`：事件驱动四要素、政策底/市场底实证（中位 58 交易日）、周期相位、波动与联动、架构评估（7/10）及 P0/P1/P2 改造清单。
- `docs/CALIBRATION-news-threshold-v0.1.md`、`docs/SAMPLE_SURVEY-90d.md`。

### 测试
- 新增 92 条（矩阵 60 / 新闻 15 / 回写 7 / 门禁 10）全部通过；全量套件仅 `test_pulse_elasticity_trend_follow` 为存量无关失败。

### 关联 SPEC
- `SPEC-29二层门禁与新闻驱动-v0.1.md`（唯一事实源）

## [1.0.0] - 2026-10-04

### 新增
- 🎉 **独立子交易系统迁移**：从 `23-四层闭环自进化交易架构/dreambuddy_evolution/engines/` 迁出至 `29-事件驱动策略系统/`，成为独立子交易系统（与 BCRM2.0、BDSM 平级）
- 📁 建立标准目录结构：`event_driven/` 核心包 + `tests/` + `docs/` 五文档标准
- 📝 补建五文档：README / ENGINEERING_INDEX / TECHNICAL_DESIGN / API_SPEC / CHANGELOG
- 🔗 `event_driven/__init__.py` 统一导出所有公开 API

### 变更
- 生产消费者 `kline_event_handler.py` / `backtest_macro_event.py` import 路径更新为 `event_driven.*`
- 23 号原位置保留 4 个 re-export shim 兼容层（向后兼容）
- 23 号 `conftest.py` 添加 29 号目录到 sys.path

### 测试
- 114 测试全部通过（迁移后验证）
- 23 号全量回归零失败

### 迁移文件清单
| 原位置 | 新位置 |
|--------|--------|
| 23/.../engines/event_driven_strategy.py | 29/event_driven/event_driven_strategy.py |
| 23/.../engines/conviction_scorer.py | 29/event_driven/conviction_scorer.py |
| 23/.../engines/event_dominance_controller.py | 29/event_driven/event_dominance_controller.py |
| 23/.../engines/event_case_library.py | 29/event_driven/event_case_library.py |
| 23/tests/test_event_*.py (3个) | 29/tests/ |
| 23/dreambuddy_evolution/tests/test_event_signal_contract.py | 29/tests/ |
| 23/dreambuddy_evolution/tests/test_phase3_event_driven_upgrade.py | 29/tests/ |

### 关联 SPEC
- SPEC-事件驱动策略独立化-共享事件层与弹性约束.md v1.2（定位：独立子交易系统）
