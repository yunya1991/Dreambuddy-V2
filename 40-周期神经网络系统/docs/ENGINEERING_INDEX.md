# 40-周期神经网络系统 — 工程索引

> 更新日期：2026-12-02　对应主规格：`SPEC.md` v0.10
> 定位：本文件只做「到哪找 + 谁是入口」，设计细节以 SPEC 与 docs 为准。

## 1. 文档地图

| 文档 | 内容 |
|---|---|
| [SPEC.md](../SPEC.md) | 主规格：五层传导、产出物、边界红线、实施阶段、变更记录 |
| [docs/TECHNICAL_DESIGN-macro-constraint.md](./TECHNICAL_DESIGN-macro-constraint.md) | P4b 全局宏观约束层：输入/输出、schema v1、四档参数、fail-safe、消费方 |
| [docs/SPEC_encoder_trend_classifier.md](./SPEC_encoder_trend_classifier.md) | P6 Encoder 趋势判别模型（三屏 token → UP/DOWN/NEUTRAL） |
| [docs/SPEC_execution_layer.md](./SPEC_execution_layer.md) | 独立执行层（路 3 验证场） |
| [docs/PROPOSAL-E2-PREREG-CHANGE-v0.1.md](./PROPOSAL-E2-PREREG-CHANGE-v0.1.md) | E2 预注册变更（重训后通过同口径基线） |
| [docs/RESEARCH-周期理论应用-v0.1.md](./RESEARCH-周期理论应用-v0.1.md) | 康波/中周期/短周期调研（**工程视角快照**）：口径表、可算代理与数据门槛、应用矩阵、P1b 设计。口径 SSoT 已迁 [62-周期理论研究](../../62-周期理论研究/SPEC-62-周期理论研究.md) 契约 v0.5.0；**P1b 已实现**（[scripts/p1b_theory_cycle.py](../scripts/p1b_theory_cycle.py) → `theory_cycle.json`，日更链 fail-open 挂载、不被 P1–P4b 读取，`direction` 恒 null；R18 起端点保护首尾对称 + 端点相位降级 `undetermined_endpoint`）；前端入口 `/dashboard/cycle?tab=curves`（只读展示；R19 起重点节点可点，卡内详情只复述产物字段） |
| [docs/REVIEW-周期理论应用-v0.1.md](./REVIEW-周期理论应用-v0.1.md) | 同行评审：4 角色 + Devil's Advocate（4/5 让步）+ 7 模式清单；7 Major / 5 Minor，决议「修改后接受」，前置 P0.5 增量门禁 |
| [ASSET-CLASS-MAP.md](../ASSET-CLASS-MAP.md) | 资产类别映射 |

跨域契约（不在本域）：

- `1-ARCHITECTURE/v2/SPEC-20261202-宏观约束层与逐币宏观因子-v0.4.md`（正文 v0.10）— 40 约束 / 43 逐币 / 13·22·23·50 消费关系。

## 2. 脚本入口（scripts/）

| 阶段 | 脚本 | 产物 |
|---|---|---|
| P1 | `p1_real_cycle.py` / `p1_ma200_anchor.py` | `cycle_state.json` |
| P2 | `p2_asset_rotation.py` / `p2_divergence.py` | `asset_rotation.json` |
| P3 | `p3_sector_transmission.py` / `p3_resonance_matrix.py` / `p3_washout_integration.py` 等 | 板块传导 / 共振 / `washout_verdicts.json` |
| P4 | `p4_strategy_mapping.py` | `strategy_mapping.json` |
| **P4b** | **`p4b_macro_constraint.py`** | **`macro_constraint.json`（`macro_constraint.v1`）** |
| P5 | `p5_gate.py` / `p5_statistical_learning.py` | `p5_model_status.json` |
| P6 | `p6_e0_token_sequence.py` → `p6_e2_train_encoder.py` → `p6_e3_shadow_run.py` → `p6_e5_integrate.py` | token 序列 / `encoder_trend_model.pt` / `shadow_status.json` |
| 日更 | `run_daily_pipeline.sh`（cron 版 `run_daily_pipeline_cron.sh`） | 串联 P1–P4 + p4b，每步硬超时 |
| 48 反馈 | `adapter_48_feedback.py` / `consume_48_feedback.py` / `refresh_48_feedback.py` | 48 反馈接入 |

## 3. 关键产物与口径

| 产物 | 口径 |
|---|---|
| `macro_constraint.json` | schema `macro_constraint.v1`、`source_version=40-p1p4`；只收紧；TTL 30h；stale 每 24h 收紧 10%；从未有约束落 `risk_off` |
| `e2_training_report.json` | P6 E2 Walk-Forward 5 折 + holdout；当前 WF acc 0.364 / IC 0.150（C1 基线 0.342 / -0.008），`e2_passed=true` |
| `shadow_status.json` | P6 E3 shadow：`ready=false`（n_predictions=9、span_weeks=0，需 ≥4 周） |
| `p5_gate_status.json` / `p6_gate_status.json` | 预注册门禁状态（禁止放宽） |

## 4. 测试

`tests/`：`test_macro_constraint.py`（P4b）、`test_m1_resonance_matrix.py`、`test_p1_cross_asset.py`、`test_p3_*` 等。

## 5. 依赖关系

- 上游：`18-数据获取中心`（FRED / yfinance / ccxt）、`39-金融语义蒸馏系统`、`21-特征工程中心`。
- 下游：`42`（信号总线）→ `43`（战略承接）→ `50`（矛盾评估）；`13`/`22`/`23` 消费 `macro_constraint.json`。
