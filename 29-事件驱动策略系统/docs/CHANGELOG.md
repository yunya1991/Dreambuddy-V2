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
- `event_driven/event_gate_runner.py`：VetoState 1.1、0.75/0.55 滞回、原子写、审计、激活通知钩子。
- `event_driven/veto_reader.py`：VetoState 只读消费（fresh/hold、mode=live、方向冲突判定，FAIL-OPEN）。
- `event_driven/close_intent.py`：50-NN 逆向持仓 → reduce-only 平仓意图（类别定向、排序、限量、幂等键）。
- `event_driven/stat_baseline.py` / `event_llm_reasoner.py` / `direction_fusion.py`：统计基线公式、受约束 LLM 三重校验（schema/引用/数值，超时/限额/缓存降级）、矩阵×基线×LLM 三方融合（含冲突与影响限幅）。
- `event_driven/abc_replay.py` + `scripts/replay_abc.py`：A/B/C 对照回放框架（Brier/命中率/误平成本 + Brier 改善 ≥5% 准入判定）；样本缺失直接报错，不造合成数据。
- `event_driven/abc_sample_builder.py` + `scripts/build_event_samples.py`：P1-7 样本回填（18 归档宏观事件过滤/去重 → 矩阵桶 → 历史同类 CAR + 20d zscore → 24h 前瞻标签；严格 as_of、无新 bar 丢样本、`llm=None`）。
- **P1-7 实跑结论**（窗口 2025-08-18→2025-11-15，2203 样本）：A Brier 0.4056 → B 0.3005（−25.9%），C≡B（`brier_gain_c_vs_b=0`）→ `llm_live_allowed=False`，LLM 维持解释/审计；结果存 `runtime/replay_abc_90d.json`、样本 `ml_data/event_samples_90d.jsonl`。
- `event_driven/regime_context.py`：复用 48 四态 + 40 美林象限，确认 2 日/最短 3 日平滑，输出强度乘数（risk_off 0.85 / overheat 0.95 / stagflation 0.90；crisis 0.65 按 D15 默认关闭）；`EVENT_GATE_REGIME=1` 时接入 gate runner。
- `event_driven/regime_matrix.py`：P1-8 相位覆盖矩阵——risk_off×easing 权益转跌（−1）、crisis×战争黄金转跌（−1）、crisis×easing 加密去杠杆（−2）；整桶替换 sign、后写覆盖先写，regime 缺失/降级/未知标签完全回退静态矩阵。`event_asset_matrix.class_directions/resolve_targets` 与 `news_event_source.NewsEventSource` 增加可选 `regime_context`/`regime_provider`，默认行为不变；`EVENT_GATE_REGIME=1` 时与 gate runner 共用同一 provider。
- `event_driven/timing_vol_gate.py`：P1-9 技术指标 → timing/vol advisory——ATR 分位分级（high ×0.7 / extreme ×0.5）、追高抑制（momentum_z≥2 或 |dist_to_ma|≥3% → delay）；只写 `components["timing_vol"]`，不改 direction/targets；54 证据优先、本地 K 线纯函数兜底、缺失 FAIL-OPEN；`EVENT_GATE_TIMING=1` 时注入默认 provider。
- `event_driven/weight_calibration.py` + `scripts/calibrate_weights.py`：P1-9 权重先验与月度滚动校准——`direction_fusion` 0.4/0.4/0.2 与 `stat_baseline` 0.5/0.3/0.2 降为可覆盖先验；滚动拟合 + λ=0.15 收缩 + 边界裁剪 + 样本外 Brier ≥5% 接受门槛，产物 `runtime/weight_prior.json`。实跑 2203 样本：Brier 0.340008→0.306709（gain 9.79%）→ accepted，融合权重转为 matrix 0.23 / stat 0.57 / llm 0.20。
- `event_driven/close_intent.py` + 22 `EventVetoCloseExecutor`：REVIEW P1-6 单轮敞口比例限流——`enumerate_close_intents` 新增 `max_notional_ratio=0.30`（单轮名义 ≤ 总敞口 30%）与 `hard_cap=10`，至少平一笔避免死锁；22 默认启用，P1-11 `execution_hint` 仍可进一步收紧计数。新增 5 条 29 测试 + 1 条 22 测试。
- `event_driven/m1_model.py` + `scripts/train_m1.py`：SPEC P2-1/P2-2 轻量模型管线——事件级 70/15/15 + embargo 5 天切分、7 特征（矩阵/统计/z/事件与类别编码）、LightGBM + 等渗校准、M0/M1 Brier 对照、manifest_hash；样本门槛 <500 事件拒绝训练。新增 5 条测试。
- `event_driven/abc_sample_builder.py` + `event_driven/m1_model.py`：P2-2 特征扩展与双周期评估——新增 vol20/mom20/ma_dist/dd60/xs_dispersion（共 12 维）；24h 命中 49.55%（基准率 edge −18.2%）、4h 命中 51.9%（edge −1.0%），均未过 55% 门槛 → `shadow_allowed=False`，继续 M0；4h 产物在 `models_4h/`。
- `event_driven/abc_sample_builder.py` + `scripts/build_event_samples.py`：P2-1 双前瞻——新增 `--horizons 4,24` 与 `forward_return_4h/24h` 字段（`forward_return` 仍为 24h 主前瞻）；365 天回填得 7066 样本 / 1244 个有标签事件。`scripts/train_m1.py` 实跑：Brier M0 0.44285 → M1 校准 0.279834，但常数基准率 Brier 0.249724（edge −12.1%）、命中率 50.45% → `shadow_allowed=False`（无方向 edge，不进入 shadow）；产物 `models/event_model_v1.txt` + `model_manifest.json`。新增 1 条双前瞻测试。
- `event_driven/evidence_features.py` + `--with-evidence`：P2-2 接入 54 证据能力（D-A05/A04/A07/J05/E04/E02/G09）生成 8 列特征（z/分位/回撤/周期能量/事件研究 CAR/条件分位/波动缩放/可用数）；证据序列按日取最后收盘并截最近 420 根，严格 `as_of`、缺失 FAIL-OPEN；修复 `event_evidence_pack` 的 D-G09 入参缺失（此前 `vol_linkage` 恒 `missing_inputs`）。365d 回填 7066 样本 / 1244 事件，证据覆盖 98%+（usable_n 均值 6.98）；20 维 M1 实跑：24h Brier 0.278891 vs 基准 0.249724（edge −11.7%）、命中 52.17%；4h 0.262862 vs 0.249643（edge −5.3%）、命中 51.89% → 两周期仍未过 55% 门槛，`shadow_allowed=False`、`live_allowed=False`，继续 M0。新增 18 条测试。
- `scripts/calibrate_news_threshold.py`：阈值网格回放与误触发/抖动统计。
- 22 `event_veto.py` / `event_veto_close.py`：网关门禁消费 + 平仓执行器（撤 SL/TP、提交前复核、5min 幂等、失败重试、`event_gate_closes.jsonl` 留痕与飞书告警）。
- 47 `execution_rights.json` 注册 `event29_gate`（open=false, close_only=true）；15 `monitoring.yaml` 增加 veto 三项心跳（state P1 / audit P2 / closes P2）。

### 新增（文档）
- `docs/RESEARCH-传统金融事件驱动与周期波动-v0.1.md`：事件驱动四要素、政策底/市场底实证（中位 58 交易日）、周期相位、波动与联动、架构评估（7/10）及 P0/P1/P2 改造清单。
- `docs/CALIBRATION-news-threshold-v0.1.md`、`docs/SAMPLE_SURVEY-90d.md`。

### 测试
- 新增 271 条（P0 92 + P1 179，P1 含 P1-7 样本回填 13、P1-8 regime 矩阵 15、P1-9 timing/vol 与权重校准 27、P1-10 补 1、P1-11 vol/linkage 14、REVIEW P1-4 2、REVIEW P1-6 5、REVIEW P2-2 6、P2-1/P2-2 M1 管线 6）全部通过；22 侧平仓执行器新增 3 条亦通过；全量套件仅 `test_pulse_elasticity_trend_follow` 为存量无关失败。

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
