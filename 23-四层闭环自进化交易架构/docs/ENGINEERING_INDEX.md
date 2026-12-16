# 23-四层闭环自进化交易架构 — 工程索引

> **版本**: v1.18 | **更新日期**: 2026-12-15
> **定位**: 模块级工程索引（L2），对齐 [DOC_STANDARD.md](../../0-系统文档管理/1-规范体系/DOC_STANDARD.md)

---

## 1. 模块定位

| 属性 | 值 |
|------|-----|
| 模块编号 | 23 |
| 模块名称 | 四层闭环自进化交易架构 |
| 核心职责 | 观察→推断→实验→反思→回馈四层闭环自进化交易策略 |
| 主入口 | `dreambuddy_evolution/evolution_pipeline.py` (EvolutionPipeline)、`dreambuddy_evolution/engines/kline_event_handler.py` (KlineEventHandler) |
| 依赖关系 | 上游：18 数据获取中心（`data_center.compat.market_compat.fetch_candles`）、OKX 行情、SentimentEngine、40 周期神经网络（`macro_constraint.v1` 宏观约束唯一权威，默认 shadow）、43 战略层（war_state/five_scores/position_band：优先读取的事实源之一；默认 role=shadow，不作硬约束；仅 `EVOLUTION_43_MACRO_MODE=live` 时参与约束，40 `macro_constraint.per_class_pct` 仍是唯一约束权威）；执行：22 `TradeExecutionGateway`/`PositionLedger`；反馈：22 成交结果 → 23 `TradeSettlementBridge`。已与 11 域解耦（不 import、不写 11 路径） |
| 文档状态 | ✅完整（SPEC 11 份，其中 v0.1 已归档；文档四件套 + 案例库） |

---

## 2. 目录地图

```
23-四层闭环自进化交易架构/
├── docs/                               # 文档目录
│   ├── ENGINEERING_INDEX.md            # 本文件
│   ├── ARCH-20261204-23域设计架构与信号决策梳理.md # 最新架构基线 + 冲突裁决（§16）+ 探索闭环（§18）
│   ├── TRADING_FRAMEWORK_AND_SIGNAL_FLOW.md # 交易主链 SSoT
│   ├── RESULT-20261204-P0P1-生产推理回放基线.md # 生产/回放基线
│   ├── TECHNICAL_DESIGN.md             # 技术设计（仅基因三层准入）
│   ├── API_SPEC.md                     # 接口规格
│   ├── CHANGELOG.md                    # 变更日志
│   ├── SPEC-DimensionMoE-20261203.md   # 分维度专家重构方案（含 §8 施工清单）
│   ├── SPEC-20261210-代币池G2两层聚类与相关分析-v0.2.md # G2 代币池（已落地 v0.2.1）：类内 G2 + 跨类 G1、TLT 真实价格、逐序列 stale、P3 后端
│   ├── RESEARCH-20261203-C6C7news-data-dimension.md # C6/C7/news 数据诊断
│   ├── RESULT-20261204-C6-overlay.md # C6 组合层 overlay 回测（NO-GO）
│   ├── RESEARCH-20261204-news-backfill.md # news 历史回填可行性与幂等方案
│   ├── RESEARCH-20261204-c7-dominance.md # C7 dominance 长历史源核查
│   ├── RESEARCH-20261212-C2情绪叙事扩容调研评估-v0.1.md # C2 扩容调研（DVOL/期权/榜单）
│   ├── SPEC-20261212-C2情绪叙事扩容-v0.2.md # C2 扩容 SPEC（面板解耦 + 8 因子）
│   ├── PLAN-20261212-C2情绪叙事扩容实施-v0.2.md # C2 扩容 T0–T9 实施计划
│   ├── FIXLIST-cross-validation-mult-degraded-20261202.md # 交叉验证降级问题清单
│   └── entry_bcrm_soft_weight_design.md # BCRM软权重设计
├── dreambuddy_evolution/
│   ├── engines/                        # 引擎层（核心逻辑）
│   │   ├── kline_event_handler.py     # K线事件处理器（双起点+三层仓位+SL/TP）
│   │   ├── ripple_engine.py            # 涟漪扩散引擎（外察式RI）
│   │   ├── reflection_engine.py        # 反思引擎（CS一致性+ESS奖惩）
│   │   ├── reflection_scanner.py       # 反思学习扫描器（内省式RI）
│   │   ├── trade_index_builder.py     # 系统级交易索引库
│   │   ├── trade_settlement_bridge.py # 平仓反思桥接器
│   │   ├── modifiers.py                # 三修饰子（情绪/资金流/叙事）
│   │   ├── tight_coupling_orchestrator.py # 紧耦合编排器（7步闭环）
│   │   ├── regime_gate.py              # 市场状态路由闸门（TREND/RANGE/CRISIS）
│   │   ├── pattern_detector.py        # 形态检测器（头肩顶等）
│   │   ├── deep_reasoning_engine.py   # 深度推理引擎（Phase2 AGI）
│   │   ├── meta_cognition_gate.py     # 元认知门（Phase5 Conformal）
│   │   ├── entry_signal_governor.py   # 入场信号治理器
│   │   ├── trend_following/            # 趋势跟踪引擎（Donchian+正金字塔）
│   │   │   └── trend_following_engine.py
│   │   ├── grid_trading/               # 网格交易引擎（ATR自适应间距）
│   │   │   └── grid_trading_engine.py
│   │   └── exit_engine/                # 独立离场决策引擎
│   │       ├── exit_engine.py          # EvolutionExitEngine
│   │       ├── exit_decision.py        # ExitDecision 数据类
│   │       └── exit_strategy_params.py # 离场策略参数基因
│   ├── core/                           # 核心计算层
│   │   ├── resistance_vector.py        # L1 5维阻力向量
│   │   ├── level0_path_cost.py         # Level0 路径代价 d*
│   │   ├── strategy_gene.py            # L2 策略基因库（ESS）
│   │   ├── shadow_rl.py                # L3 影子RL追踪器
│   │   ├── shadow_rl_trainer.py        # L3 ShadowRL训练器（REINFORCE+Thompson）
│   │   ├── bellman_tracker.py          # L4 Bellman V(s) 追踪器
│   │   ├── causal_engine.py            # 因果推断引擎（Phase2 AGI）
│   │   ├── causal_sample_store.py      # 因果 ATE 双源样本库（A2）
│   │   ├── shadow_activation_gate.py   # Shadow 自动放量门禁（状态入口，O(1)）
│   │   ├── shadow_ate_evaluator.py     # Shadow ATE 评估器（含 DML，仅子进程调用）
│   │   ├── counterfactual_evaluator.py # 反事实评估器（Phase2 AGI）
│   │   ├── signature_engine.py         # 签名方法引擎（Phase2.5 AGI）
│   │   ├── path_integral.py            # 路径积分引擎（Phase2.5 AGI）
│   │   ├── neural_sde_model.py        # Neural SDE 连续时间建模（Phase2 AGI）
│   │   ├── uncertainty_quantifier.py  # 不确定性量化（Conformal Prediction）
│   │   ├── regime_classifier.py        # 市场状态分类器
│   │   ├── strategy_synthesizer.py     # 策略合成器（Decision Transformer）
│   │   ├── transfer_learner.py         # 迁移学习器
│   │   ├── garch_fallback.py           # GARCH 波动率兜底
│   │   ├── ess_ema.py                  # ESS EMA 平滑
│   │   ├── exit_sample_generator.py   # 离场样本生成器
│   │   ├── exit_rl_policy.py           # 离场RL策略
│   │   └── exit_reward_calculator.py   # 离场奖励计算器
│   ├── adapters/                       # 数据适配层（20+ 文件，详见 §3.3）
│   ├── execution/                      # 执行层（23 自持，不依赖 11）
│   │   ├── entry_loop.py               # 开仓闸门/定容/SL/TP + 22 网关提交
│   │   ├── exit_loop.py                # 持仓巡检/离场决策/sz 解析/幽灵仓回调
│   │   ├── decision_signal.py          # FinalDecisionSignal 构造与分发
│   │   ├── outbox.py                   # 发件箱幂等状态机
│   │   ├── chain_events.py             # N/E 节点事件
│   │   ├── exploration_decision_store.py # 快照/allocation/finalize/ε、shadow horizon、未归因 fill 队列与日审计
│   │   ├── settlement_service.py       # 22逐lot归因消费、全平唯一finalize、ESS/FTC补偿
│   │   ├── ftc_feedback.py             # FTC影子方向horizon与执行反馈同步队列
│   │   └── ledger_guards.py            # 账本一致性守卫
│   ├── scripts/                        # 脚本
│   │   ├── entry_runner.py             # 23 独立开仓进程入口（18 数据 → pipeline → 22）
│   │   ├── exit_runner.py              # 23 独立离场进程入口（对账 → SL/TP 补挂 → 平仓补偿/学习重试）
│   │   ├── exploration_audit.py       # 决策链/日汇总/旧快照与旧账本只读审计
│   │   ├── ftc_lifecycle_review.py     # FTC 候选阈值仅在源库副本上影子评审
│   │   ├── shadow_backtest.py          # 影子验证回测引擎
│   │   ├── shadow_ate_eval.py          # Shadow ATE 评估子进程入口（隔离 DML）
│   │   ├── train_neural_sde.py         # Neural SDE 训练脚本
│   │   ├── fetch_btc_close.py          # BTC 收盘价拉取
│   │   └── train_exit_policy.py        # 离场策略训练
│   ├── gene_data/                      # 策略基因数据
│   │   ├── candidates/                 # Layer 0 候选基因
│   │   ├── shadow_validation/          # Layer 1 影子验证（3104 样本）
│   │   ├── strategy_genes/             # Layer 2 实盘基因（条件+动作+versions版本快照+audit_log）
│   │   ├── strategy_combinations/      # 组合库+ESS评分
│   │   └── schemas/                    # JSON Schema
│   ├── tests/                          # 测试套件（202 个 test_*.py，用例数按 pytest 收集为准）
│   ├── evolution_pipeline.py           # 四层闭环pipeline编排器
│   ├── weights.py                      # 权威权重唯一源
│   └── alert_bridge.py                 # Lark告警桥接
├── SPEC-数据管线打通与能力落地.md        # 数据管线SPEC
├── SPEC-金融思维链层FTC设计.md          # FTC设计SPEC
├── SPEC-AGI升级蓝图.md                  # AGI升级蓝图（5 Phase）
└── SPEC-趋势跟踪正金字塔与网格策略落地.md # 趋势跟踪+网格SPEC
```

**代码统计（2026-12-04 实测）**：`engines/` 58 个 `.py`（含子包），`core/` 82 个，`adapters/` 28 个，`tests/` 202 个 `test_*.py`。

---

## 3. 文件清单与职责

### 3.1 引擎层（engines/）

| 文件 | 类/函数 | 职责 | 关键方法 |
|------|---------|------|----------|
| `kline_event_handler.py` | `KlineEventHandler` | K线收盘事件核心处理器 | `on_kline_close()`, `_trigger_build_position()`, `_store_pre_trade_snapshot()` |
| `ripple_engine.py` | `RippleEngine` | 涟漪扩散引擎（外察式RI） | `detect_ripple_source()`, `compute_ri()`, `get_ri_action()` |
| `reflection_engine.py` | `ReflectionEngine` | 后验反思引擎（CS一致性→ESS奖惩） | `create_snapshot()`, `calculate_cs()`, `apply_reward()` |
| `reflection_scanner.py` | `ReflectionScanner` | 反思学习扫描器（内省式RI） | `scan()`, `get_coin_stats()` |
| `trade_index_builder.py` | `TradeIndexBuilder` | 系统级交易索引库构建器 | `_discover_sources()`, `get_trades()`, `build_index()` |
| `trade_settlement_bridge.py` | `TradeSettlementBridge` | 平仓反思桥接器 | `store_snapshot()`, `retrieve_snapshot()`, `on_trade_settled()` |
| `modifiers.py` | `apply_all_modifiers` 等 | 三修饰子（情绪/资金流/叙事） | `apply_sentiment_modifier()`, `apply_capital_modifier()` |
| `tight_coupling_orchestrator.py` | `TightCouplingOrchestrator` | 紧耦合7步闭环编排器 | `observe()`, `hypothesize()`, `experiment()`, `measure()`, `reflect()`, `learn()`, `feedback()` |
| `regime_gate.py` | `RegimeGateSwitch` | 市场状态路由闸门 | `detect_regime()`, `route_strategy()` |
| `pattern_detector.py` | `PatternDetector` | 形态检测器（头肩顶等） | `detect_head_shoulders()` |
| `deep_reasoning_engine.py` | `DeepReasoningEngine` | 深度推理引擎（Phase2 AGI） | `reason()` |
| `meta_cognition_gate.py` | `MetaCognitionGate` | 元认知门（Phase5 Conformal） | `check_confidence()` |
| `entry_signal_governor.py` | `EntrySignalGovernor` | 入场信号治理器 | `govern()` |
| `trend_following/trend_following_engine.py` | `TrendFollowingEngine`, `DonchianChannel`, `ATRStopCalculator`, `PyramidingPositionSizer` | 趋势跟踪+正金字塔加仓 | `evaluate()`, `calc_stop()`, `calc_position_size()` |
| `grid_trading/grid_trading_engine.py` | `GridTradingEngine`, `GridParameterCalculator`, `GridRiskGate` | 网格交易（ATR自适应间距） | `evaluate()`, `calc_params()`, `check_risk()` |
| `exit_engine/exit_engine.py` | `EvolutionExitEngine` | 独立离场决策引擎 | `decide()`, `adjust_sl_tp()` |
| `exit_engine/exit_decision.py` | `ExitDecision` | 离场决策数据类 | `action`, `reason`, `sl`, `tp` |
| `exit_engine/exit_strategy_params.py` | `ExitStrategyParams` | 离场策略参数基因 | `sl_mult`, `tp_rr`, `trailing_arm` |

### 3.2 核心计算层（core/）

| 文件 | 类/函数 | 职责 | 关键方法 |
|------|---------|------|----------|
| `resistance_vector.py` | `ResistanceVector` | L1 5维阻力向量计算器 | `calculate()` |
| `level0_path_cost.py` | `compute_d_star()`, `compute_g_diag()` | Level0 路径代价计算 | `compute_d_star()` |
| `strategy_gene.py` | `load_gene_library()`, `calculate_ess()`, `top_combinations_by_ess()` | L2 策略基因加载+ESS排序 | `load_gene_library()`, `calculate_ess()` |
| `shadow_rl.py` | `ShadowRLTracker` | L3 影子RL样本追踪+Phase3自动激活 | `record()`, `get_stats()`, `is_phase3_activated()` |
| `shadow_rl_trainer.py` | `ShadowRLTrainer`, `SimplePolicy` | L3 RL训练器（REINFORCE+Thompson+gmax变异） | `train_policy()`, `mutate_gmax()`, `thompson_sample()`, `select_best_gene()` |
| `bellman_tracker.py` | `BellmanVTracker` | L4 Bellman V(s) TD(0)更新 | `td_update()`, `get_ess_adjustment()` |
| `causal_engine.py` | `CausalEngine` | 因果推断引擎（Phase2 AGI） | `estimate_ate()` |
| `causal_sample_store.py` | `CausalSampleStore`, `build_ate_samples` | 因果 ATE 双源样本库（源A live/源B bootstrap，绝不混合；A2） | `build_ate_samples()` |
| `shadow_activation_gate.py` | `ShadowActivationGate` | Shadow 自动放量门禁（7自然日+态A→自动放量；原子写+reconcile；FAIL-OPEN） | `record()`, `evaluate()`, `maybe_activate()`, `reconcile_from_disk()` |
| `shadow_ate_evaluator.py` | `evaluate_and_record` | Shadow ATE 评估器（含 DML；仅子进程调用） | `evaluate_and_record()` |
| `counterfactual_evaluator.py` | `CounterfactualEvaluator` | 反事实评估器（Phase2 AGI） | `evaluate()` |
| `signature_engine.py` | `SignatureEngine` | 签名方法引擎（Phase2.5 AGI） | `compute_signature()` |
| `path_integral.py` | `PathIntegralEngine` | 路径积分引擎（Phase2.5 AGI） | `integrate()` |
| `neural_sde_model.py` | `NeuralSDEModel` | Neural SDE 连续时间建模（Phase2 AGI） | `train()`, `simulate()` |
| `uncertainty_quantifier.py` | `UncertaintyQuantifier` | 不确定性量化（Conformal Prediction） | `conformal_predict()` |
| `regime_classifier.py` | `RegimeClassifier` | 市场状态分类器 | `classify()` |
| `strategy_synthesizer.py` | `StrategySynthesizer` | 策略合成器（Decision Transformer） | `synthesize()` |
| `transfer_learner.py` | `TransferLearner` | 迁移学习器 | `transfer()` |
| `garch_fallback.py` | `GARCHFallback` | GARCH 波动率兜底 | `predict_volatility()` |
| `ess_ema.py` | `ESSEMA` | ESS EMA 平滑 | `smooth()` |
| `exit_sample_generator.py` | `ExitSampleGenerator` | 离场样本生成器 | `generate()` |
| `exit_rl_policy.py` | `ExitRLPolicy` | 离场RL策略 | `decide()` |
| `exit_reward_calculator.py` | `ExitRewardCalculator` | 离场奖励计算器 | `calculate()` |
| `contradiction_identifier.py` | `PrimaryContradictionIdentifier` | 经典矛盾系统主矛盾识别（过去因果链：Granger+结构断裂+弹性约束+矛盾转化检测） | `identify()`, `get_primary_contradiction()` |
| `granger_pipeline_adapter.py` | `GrangerPipelineAdapter` | G_dim 过去主矛盾：价格序列派生3维因子→Granger因果 | `derive_three_dim_factors()`, `check_causality()` |
| `attention_aggregator.py` | `AttentionAggregator` | A_dim 现在主矛盾：NeuralSDE cross-attention 权重聚合到3维 | `aggregate()`, `get_primary_dimension()` |
| `attention_shadow.py` | `compute_a_dim_shadow` | A_dim shadow 诊断（attention 维度 vs identifier 维度一致性） | `compute_a_dim_shadow()` |
| `cross_validation_gate.py` | `CrossValidationGate` | 过去×现在交叉识别：G_dim(Granger) vs A_dim(attention) → 一致boost/分歧penalty/质变检测/head调整 | `compare()` |
| `dimension_mapping.py` | `map_dimension` | 矛盾维度↔3维因子空间映射（technical/fundamental/macro） | `map_dimension()` |
| `contradiction_shift_accumulator.py` | `ContradictionShiftAccumulator` | 矛盾转化累计器（质变检测触发 shift） | `record()`, `should_shift()` |

### 3.3 适配层（adapters/）

| 文件 | 类 | 职责 |
|------|-----|------|
| `data_pipeline.py` | `DataPipelineAdapter` | 统一数据管线装配器 |
| `okx_market.py` | `OKXMarketAdapter` | OKX行情适配（K线+Ticker+持仓） |
| `data_center.py` | `DataCenterAdapter` | data_center.db衍生品数据 |
| `sentiment_bridge.py` | `SentimentBridge` | SentimentEngine情绪桥接 |
| `ess_provider.py` | `ESSDirectionProvider` | ESS方向提供器 |
| `subsystem_bridge.py` | `SubSystemBridge` | 子交易系统信号桥接（43/42 优先） |
| `indigenous_factors.py` | `IndigenousFactorProvider` | 23 自产因子（BCRM 方向/BDSM 估值/BTC regime/方向态），不读取 11 |
| `coin_scanner.py` | `CoinScanner` | 50币池扫描+美股代币配额 |
| `cognitive_bridge.py` | `CognitiveBridge` | 认知记忆系统桥接（Phase3） |
| `capital_rotation.py` | `CapitalRotationAdapter` | 资金轮动检测 |
| `traditional_finance.py` | `TraditionalFinanceBridge` | 传统金融信号（Regime/Kelly/Vol） |
| `ftc_gene_innovation.py` | `GeneInnovationEngine` | L2 基因创新引擎（候选生成+回测验证+写入） |
| `ftc_evolution_bridge.py` | `FTCEvolutionBridge` | 质变事件→基因创新桥接（run_gene_innovation） |
| `gene_version_manager.py` | `GeneVersionManager` | 基因库版本控制（snapshot/rollback/list_versions） |
| `gene_audit_gate.py` | `GeneAuditGate` | 三级审核门禁（Schema+统计+相对提升） |

### 3.4 执行层（execution/ + scripts/ 入口）

| 文件 | 类/入口 | 职责 | 关键方法/参数 |
|------|---------|------|---------------|
| `execution/entry_loop.py` | `EvolutionEntryLoop` | 开仓闸门、定容、SL/TP 下限、22 网关提交 | `run_symbol()`, `_check_gates()`, `_size()` |
| `execution/exit_loop.py` | `EvolutionExitLoop` | 持仓巡检、离场决策、RL 覆盖、`sz` 解析与 lotSz 对齐 | `run()`, `_resolve_close_sz()`, `_lot_sz()` |
| `execution/decision_signal.py` | `EvolutionSignalDispatcher` / `build_*_decision` | v1.2 信号构造、outbox 分发、审计落盘 | `dispatch()`, `build_entry_decision()`, `build_exit_decision()` |
| `execution/outbox.py` | `default_outbox()` | `decision_id` 幂等、重试、卡单检测 | SQLite 状态机 |
| `execution/exploration_decision_store.py` | `ExplorationDecisionStore` | upstream 首次不可变快照、execution 绑定、逐 lot allocation、finalize/学习/ε 状态 | `get_or_create()`, `record_allocation()`, `try_finalize()`, `pending_*()` |
| `execution/settlement_service.py` | `ExplorationSettlementService` | 22 close fills 恢复、数量核对、主 ESS 与 FTC 独立补偿 | `recover_close_fills()`, `recover_pending()`, `consume_close_result()` |
| `execution/chain_events.py` | `emit_stage()` | N/E 节点时间线 | `new_trace_id()`, `emit_stage()` |
| `execution/ledger_guards.py` | 账本一致性守卫 | 开仓前账本/交易所一致性检查 | — |
| `scripts/entry_runner.py` | `main()` | 独立开仓进程（`--interval 300 --pool-mode dynamic --scan-top 8`） | `entry23` service |
| `scripts/exit_runner.py` | `main()` | 独立离场进程（`--interval 60`）：SL/TP 补挂 → 22 对账 → 巡检 → 结算反馈 | `exit23` service |
| `scripts/exploration_audit.py` | `main()` | 只读查询 upstream/execution 决策链、日汇总及旧快照/22 账本归因覆盖率；数据库不存在时不创建 | `chain`, `summary`, `legacy-snapshots`, `legacy-ledger` |
| `scripts/ftc_lifecycle_review.py` | `review_on_copy()` / `main()` | 将源库只读备份到临时副本后运行候选生命周期策略，输出 would 迁移建议；源库零写入、不装 policy、不接定时任务 | `--state-db`, `--policy-json`, `--output` |

> 部署与单一 owner 语义见 [TRADING_FRAMEWORK_AND_SIGNAL_FLOW.md §6.4](./TRADING_FRAMEWORK_AND_SIGNAL_FLOW.md#64-部署与单一-owner)；
> 公共执行（账本/对账/SL-TP 补挂/幽灵仓）归属见 [22 TD §7](../../22-执行引擎中心/docs/TECHNICAL_DESIGN.md#7-统一持仓账本与执行兜底2026-11-18)。

---

## 4. 核心流程索引（N0–N15 / E0–E6）

> 交易主链语义、三类信号与关联键见 [TRADING_FRAMEWORK_AND_SIGNAL_FLOW.md](./TRADING_FRAMEWORK_AND_SIGNAL_FLOW.md)；监控指标与告警见 [15 TD §13](../../15-监控告警系统/docs/TECHNICAL_DESIGN.md#13-分类监控模型与-23-交易链路逐节点监控v27)。

链路三段：**推理段 N0–N9（trace_id）→ 信号段 N10–N13（decision_id/chain_id）→ 执行/回报段 N14–N15（order_id/fill_id）**。平仓为并行支链 E0–E6。

### 4.1 开仓链路 N0–N15

| 节点 | 环节 | 代码入口 | 输出（关键字段） | 关联键 |
|---|---|---|---|---|
| N0 | 数据就绪 | `scripts/entry_runner.py`、18 `data_center.db`、19 DAL | `market_data{kline_data,funding_rate,oi}` | `(symbol,kline_ts)` |
| N1 | 引擎调度 | `engines/kline_event_handler.py` `on_kline_close` | `trace_id`、`action`、`d_star`、`ri` | `trace_id` |
| N2 | L1 阻力向量 | `core/resistance_vector.py` `calculate` | `R_up/R_down/R_smooth/R_flow/R_reflexivity/quality_score` | `trace_id` |
| N3 | 高阶因子调制 | `evolution_pipeline._apply_high_order_factors` | 调制后 R 向量 | `trace_id` |
| N4 | 路径发现 | `_discover_paths` / `PathDiscoveryService` | `paths[]`、`path_scores`、`optimal_path` | `trace_id` |
| N5 | 主矛盾识别 | 生产：`core/contradiction_identifier.py` `identify`；事件检测器：`engines/primary_contradiction_detector.py`（默认关，单列，不属生产主链） | `primary_contradiction{dimension,direction,strength}` | `trace_id` + `path_info` 返回值 |
| N6 | 矛盾 Transformer 交叉验证 | `core/cross_validation_gate.py` | `cross_validation{confidence_mult,shift_signal,divergence_count,degraded_mode}` | `trace_id` + `path_info` 返回值 |
| N7 | 统计验证 | `_select_optimal_path` | `statistical_validation{validated,best_score,score_gap,low_conviction}` | `trace_id` |
| N8 | d* 与动作决策 | `compute_d_star` + `aligned`；生产路径 validated 时由 `engine_router` 覆盖为 full `long/short`，回放 `run_symbol` 在 `d_star=WAIT` 时覆盖为 `light_*` | `d_star`、`action`、`tier`、`reason_category`；进入 N10 由 `action` 决定，不是 `d_star` | `trace_id` |
| N9 | L3/L4 记录 | `shadow_rl.record`、`bellman.td_update` | L3 样本、`l4_v` | `(symbol,ts)` |
| N10 | 首个信号构造 | `engines/result_aggregator.py` → `build_entry_decision` | v1.2 信号、`decision_id #1`、payload 12 字段 | `chain_id` 起点 |
| N11 | 23 闸门/定容/配额 | `execution/entry_loop.py` `_check_gates`/`_size` | `tier`、`u_open`、`notional_usdt`、拦截原因 | `chain_id` |
| N12 | 最终信号 + 审计 | `entry_loop._dispatch` → `build_entry_decision` | `decision_id #2`、`payload.upstream_decision_id/chain_id` | `upstream_decision_id`→`decision_id` |
| N13 | 发件箱状态机 | `execution/outbox.py` | `pending/submitting/submitted/filled/failed`、attempts | `decision_id` |
| N14 | 22 网关 → 13 风控 → 下单 | `22/trade_execution_gateway.submit`、13 `PreTradeGate` | `ExecutionResult{ok,executed,reason_code,order_result}` | `decision_id` |
| N15 | 回报/对账/反馈 | 成交回报 → `TradeSettlementBridge` → L3/L4 | `filled_sz/avg_px/pnl`、反馈样本 | `decision_id`→`order_id/fill_id` |

#### 4.1.1 只读回放工具（N0–N8，跳过 N9）

| 工具 | 入口 | 覆盖范围 | 说明 |
|---|---|---|---|
| d_star 完整链路回放 | `scripts/replay_dstar_pipeline.py` | N0–N8 | 走 `EvolutionPipeline.run_symbol`，记录多路径评分、`optimal_path`、`d_star`、`action`；**注意：`run_symbol` 与生产 `on_kline_close` 不等价**（Level0 时机、对齐对象、覆盖仓位不同，见 ARCH §12），不能把回放结果直接当生产证据 |
| 模型门禁回放 | `scripts/oos_router_ab.py` | 模型代理面 | SDE 方向/MAE/Sharpe，非生产决策链 |
| Shadow 回放 | `scripts/replay_shadow_backtest.py` | 历史 shadow | 消费既有 shadow 记录 |

> 回放统一用 `run_symbol(persist=False)`：**不写 N9（ShadowRL/Bellman）**，不回写市场因子缓存；`persist=False` 已贯通 CrossValidationGate 与质变积累器。`replay_dstar_pipeline.py` 使用独立 `state_root`，与只读 `gene_root` 分离，回放目录下不创建 `cv_gate_state.json`、`quality_change_log.jsonl` 或 `shadow_rl_samples.jsonl`；`d_star` 口径必须用 `--wait-mode/--wait-margin` 对齐目标环境（云端 drop-in：`auto/0.15`）。

### 4.2 平仓链路 E0–E6

| 节点 | 环节 | 代码入口 | 输出（关键字段） | 关联键 |
|---|---|---|---|---|
| E0 | 持仓同步/对账 | `exit_runner.run_once` → `gateway.reconcile_ledger()` → `exit_loop.run` | 交易所→22 账本补缺/校正/关陈旧行；`pos{inst_id,pos_side,entry_price,upl_ratio,position_usdt,age}` | `inst_id+pos_side` |
| E1 | 离场决策 | `engines/exit_engine/exit_engine.decide` | `decision{action,reason,confidence,params}` | 平仓 `trace_id` |
| E2 | RL 覆盖 | `_apply_rl_override` | 修正后 action | 平仓 `trace_id` |
| E3 | 影子记录 | `_record_shadow` | shadow 样本、reward | `symbol` |
| E4 | 平仓信号构造 | `build_exit_decision` + `_resolve_close_sz`/`_lot_sz` | `decision_id`、`action=close/reduce`、`sz`（交易所→账本→名义回退，按 lotSz 向下对齐） | 平仓 `chain_id` |
| E5 | 提交/风控/成交 | `EvolutionSignalDispatcher.dispatch` → 22 → 13 | `executed/reason_code/order_result` | `decision_id` |
| E6 | 部分减仓刷新/全平清理/落账 | `_refresh_partial_size`、`_cleanup_engine_state`、`on_closed`；幽灵仓 `on_ghost` → `gateway.close_ghost_position` | 剩余仓位、PnL、反馈样本、`exchange_sltp`（真实成交回填）/`ghost_exchange_flat`（无成交可回填） | `decision_id` |

### 4.3 紧耦合 7 步闭环（TightCouplingOrchestrator）

```
① 观察        ② 推断        ③ 实验        ④ 测量
observe()  →  hypothesize() → experiment() → measure()
  ↓             ↓              ↓             ↓
RippleEngine  RI阈值表     Level0 d*+对齐   TP/SL结算

⑤ 反思        ⑥ 学习        ⑦ 回馈
reflect()  →  learn()    →  feedback()
  ↓             ↓              ↓
CS一致性      ESS delta      ESS→下一轮
```

### 4.4 四层 Pipeline（生产 vs 回放）

**生产 `on_kline_close`**：`L1 → Level0 compute_d_star → N4 路径发现 → N5/N6/N7 _select_optimal_path → D1 默认按 ESS 第一策略方向对齐 → action → L3/L4`。

**回放 `run_symbol`**：`L1 → N4 路径发现 → N5/N6/N7 _select_optimal_path → Level0 compute_d_star → D1 默认按 ESS 第一策略方向对齐 → action → L3/L4`。

> 两条链的 Level0 时机仍不同，但**默认都不再按 optimal_path 覆盖 WAIT**；`enable_dstar_path_override=True` 才启用兼容覆盖。R1/R2 已在本地落地：`persist=False` 贯通 CrossValidationGate/质变积累器，门禁状态按 symbol 隔离，真实回放使用独立 `state_root` 实现零共享写入，见 [ARCH §16.5](./ARCH-20261204-23域设计架构与信号决策梳理.md#165-当前有效的剩余事项2026-12-05-代码复核)。历史链差异见 [ARCH §12](./ARCH-20261204-23域设计架构与信号决策梳理.md#12-简化架构-vs-生产链-vs-回放链2026-12-04-交叉验证)。
>
> **交叉识别环节**（不是 `_run_cross_validation` 方法，而是 `_select_optimal_path` 内的内联块）：
> - **G_dim（过去）**：`GrangerPipelineAdapter` 从价格序列派生 3 维因子 → Granger 因果检验 → 过去主矛盾维度
> - **A_dim（现在）**：`AttentionAggregator` 从 `NeuralSDE` cross-attention 权重聚合 → 现在主矛盾维度
> - **CrossValidationGate**：一致→`confidence_mult × 1.15`；分歧→`× 0.9` + `divergence_count++`；分歧累计+结构断裂→`quality_change.detected`（矛盾转化）→ head_multipliers 调整
> - **返回值透传**：pc/cv/elastic/statistical_validation 写入 `path_info`，不再仅依赖 `_last_*` 私有属性

---

## 5. 配置参数索引

| 文件 | 作用 | 关键参数 |
|------|------|----------|
| `weights.py` | 权威权重唯一源 | `WEIGHTS["ESS"]={H:0.4,S:0.4,N_ratio:0.2}`, `FALLBACK_VALUES={RI:0.29,...}` |
| `kline_event_handler.py` | 三层仓位门槛 | `PROBE_THRESHOLD=0.50`, `STANDARD_THRESHOLD=0.60`, `TREND_THRESHOLD=0.70`（代码实测；0.55 属 `get_ri_action` 的 RI 动作阈值，不是 tier） |
| `ripple_engine.py` | 涟漪检测门槛 | `vol_ratio_threshold=2.0`, `liq_change_threshold=0.30` |
| `reflection_scanner.py` | 反思学习门槛 | `MIN_WIN_RATE=0.55`, `MAX_HISTORY_DAYS=90` |
| `trade_index_builder.py` | 索引库配置 | `CACHE_TTL=300`, `DISCOVERY_CACHE_TTL=3600`, `MAX_SCAN_DEPTH=5`；成交源为 22 `runtime/position_ledger.db` 的 `fills`（`close/reduce/reduce_only`） |
| `adapters/subsystem_bridge.py` | 自产因子开关 | `EVOLUTION_INDIGENOUS_FACTORS`（默认 on） |
| `deploy/dreambuddy-entry23.service` | 开仓进程 | `--interval 600 --pool-mode dynamic --scan-top 10 --max-pool 10`, `EVOLUTION_ENTRY23_ENABLED=on` |
| `deploy/dreambuddy-exit23.service` | 平仓进程 | `--interval 60`；每轮 SL/TP 补挂 + 22 对账 |

---

## 6. 测试体系

**总计**：202 个 `test_*.py`（2026-12-04 实测）；用例数按 pytest 收集为准，不再沿用旧的 52 文件/692 用例口径。

| 文件 | 测试内容 |
|------|----------|
| `test_kline_event_handler.py` | K线事件处理器双起点+三层仓位 |
| `test_tight_coupling.py` | 紧耦合7步闭环 |
| `test_evolution_pipeline.py` | 四层Pipeline |
| `test_resistance_vector.py` | L1 5维阻力向量 |
| `test_strategy_gene.py` | 策略基因加载+ESS |
| `test_weights.py` | 权重一致性+敏感性 |
| `test_data_pipeline.py` | 数据管线装配 |
| `test_okx_market.py` | OKX行情适配 |
| `test_data_center_adapter.py` | data_center适配 |
| `test_sentiment_bridge.py` | 情绪桥接 |
| `test_ess_provider.py` | ESS方向提供器 |
| `test_subsystem_bridge.py` | 子系统桥接 |
| `test_trade_settlement_bridge.py` | 平仓反思桥接 |
| `test_capital_rotation.py` | 资金轮动 |
| `test_cognitive_bridge.py` | 认知桥接 |
| `test_narrative_adapter.py` | 叙事适配 |
| `test_ripple_provider.py` | 涟漪数据提供 |
| `test_modifiers.py` | 三修饰子 |
| `test_v3_backtest.py` | V3回测 |
| `test_trend_following_engine.py` | 趋势跟踪引擎（Donchian+ATR+金字塔） |
| `test_grid_trading_engine.py` | 网格交易引擎（ATR间距+硬止损） |
| `test_regime_gate_switch.py` | RegimeGate路由（TREND/RANGE/CRISIS） |
| `test_evolution_exit_engine.py` | 独立离场引擎 |
| `test_evolution_exit_engine_bcrm_reduce.py` | BCRM反向信号减仓 |
| `test_evolution_entry_bcrm_soft_weight.py` | BCRM软权重入场 |
| `test_exit_sample_generator.py` | 离场样本生成 |
| `test_exit_rl_policy.py` | 离场RL策略 |
| `test_shadow_rl_trainer.py` | ShadowRL训练器（变异+采样+Beta） |
| `test_train_policy.py` | train_policy REINFORCE训练 |
| `test_shadow_bidirectional.py` | 双向回测（long+short） |
| `test_donchian_dynamic_direction.py` | Donchian动态方向突破 |
| `test_shadow_trend_grid.py` | 趋势+网格基因回测 |
| `test_trend_grid_genes.py` | 趋势+网格基因入库 |
| `test_p0_dynamic_direction.py` | P0 方向动态化 |
| `test_p1_weight_adjustment.py` | P1 权重调整 |
| `test_p2_new_signals.py` | P2 新信号（颈线跌破等） |
| `test_p3_adx_threshold.py` | P3 ADX阈值调整 |
| `test_causal_engine.py` | 因果推断引擎 |
| `test_causal_sample_store.py` | 因果 ATE 双源样本库（双源/优先级/退化/缓存/503 不变式） |
| `test_contradiction_identifier.py` | 主矛盾识别 + 因果 ATE 三态门禁（v5 契约） |
| `test_shadow_activation_gate.py` | Shadow 自动放量门禁（#1-#12 + spawn 正/反向） |
| `test_shadow_ate_evaluator.py` | Shadow ATE 评估器（态A 记录 / 无样本） |
| `test_shadow_gate_wiring.py` | Shadow 门禁接线（reconcile / identify 调用） |
| `test_counterfactual_transfer.py` | 反事实评估+迁移 |
| `test_signature_path_integral.py` | 签名方法+路径积分 |
| `test_neural_sde_model.py` | Neural SDE 模型 |
| `test_uncertainty_meta_cognition.py` | 不确定性量化+元认知 |
| `test_deep_reasoning_engine.py` | 深度推理引擎 |
| `test_strategy_synthesizer.py` | 策略合成器 |
| `test_pattern_detector.py` | 形态检测器 |
| `test_rotation_signal_scanner.py` | 轮动信号扫描 |
| `test_ess_adaptive.py` | ESS自适应 |
| `test_pipeline_integration.py` | P0 RegimeGate+策略引擎接入 pipeline |
| `test_p1_integration.py` | P1 PatternDetector+weight 接入 |
| `test_p2_cbr_extension.py` | P2 CBR 扩展（pattern+case_type） |
| `test_p3_agi_pipeline.py` | P3 AGI 模块懒初始化接入 |
| `test_gene_governance.py` | 基因创新治理（版本快照/回滚+三级审核门禁） |
| `test_cross_validation_gate.py` | 交叉验证门（质变检测+head调整） |
| `test_cv_pipeline_integration.py` | 交叉验证门接入 pipeline |
| `test_cv_full_integration.py` | 交叉验证全链路集成 |

**运行命令**：
```bash
cd 23-四层闭环自进化交易架构 && python -m pytest dreambuddy_evolution/tests/ -v
```

---

## 7. 技术债务

| 债务项 | 严重程度 | 说明 | 状态 |
|--------|----------|------|------|
| RegimeGateSwitch 未接入 pipeline | — | ✅ 已接入 evolution_pipeline._discover_paths | **已解决** |
| TrendFollowingEngine/GridTradingEngine 未接入 | — | ✅ 路由路径已接入 pipeline | **已解决** |
| ShadowRLTrainer 未接入决策 | — | ✅ 实例已接入 pipeline | **已解决** |
| PatternDetector 未接入 regime | — | ✅ TOP_DROP 路由已接入 | **已解决** |
| 基因 weight 未参与回测 | — | ✅ load_gene_weight/calc_weighted_pnl/should_trade 已接入 | **已解决** |
| ShadowRL Phase3 | — | ✅ 已激活（3104样本≥2000，REINFORCE训练+Thompson+gmax变异） | **已解决** |
| CBR 案例库未结构化 | — | ✅ CBRCase/CBRQuery 新增 pattern+case_type，相似度权重已加 | **已解决** |
| Phase2 因果+签名 | — | ✅ CausalEngine/SignatureEngine/PathIntegralEngine 懒初始化接入 pipeline | **已解决** |
| Phase2.5 Neural SDE | — | ✅ NeuralSDEModel 已实现，可通过 pipeline 扩展接入 | **已解决** |
| Phase3 策略合成 | — | ✅ StrategySynthesizer 已实现，可通过 pipeline 扩展接入 | **已解决** |
| Phase5 元认知 | — | ✅ MetaCognitionGate/UncertaintyQuantifier 懒初始化接入 pipeline | **已解决** |
| 23 依赖 11 域 | — | ✅ 已解耦：因子自产（`indigenous_factors.py`）、交易索引改读 22 账本、K 线路走 18；不 import 11 | **已解决**（2026-11-18） |
| 11 `polling_trader` 内嵌 23 方法体 | 低 | `_check_evolution_kline_signal` 等已由 `YIJING_23_ENABLED` 默认关闭，方法体待云端稳定观察后物理删除 | **待清理** |
| 回放链与生产链分裂/只读隔离 | **P1** | D1 默认行为已统一为 ESS 对齐，但 Level0 时机仍不同；`persist=False` 已贯通门禁/积累器，真实 replay 使用独立 `state_root`，三类状态文件零写入（ARCH §16.5 R2） | **只读隔离本地已闭环；链结构差异仍保留** |
| `d_star` 路径覆盖 | — | D1 已落地：默认 ESS 对齐、`enable_dstar_path_override=False`；full/light_* 仅为显式开关下的兼容行为 | **默认行为已解决** |
| Dominance promotion 证据 | P1 | 解析台账与 shadow report 已实现；尚需累积满足门槛的独立样本，不能把“有日志”当作“可 promote” | **样本累积中** |
| wait 代价量纲/F4 语义 | P1 | D2 已决策保留 old，真实生产配置重测结论稳定；F4 三处口径仍不可横向比较，`auto/0.15` 需独立验证 | **D2 已闭环；F4 待样本** |
| HJB `v_adjust` 恒 0 | — | D4 已上线 `normalize_total_cost=1-exp(-cost/H)`，全链传 `r_vector` | **已解决** |
| Q5 结构断裂字典误判 | P2 | 只接受字面布尔 `True`；字符串、整数、列表及非布尔 `detected` 均按无断裂处理（ARCH §16.5 R5） | **本地已解决；生产生效归 R6** |
| CrossValidationGate 状态作用域 | **P1** | baseline/head/divergence/SPRT/冷却状态按 symbol 隔离，schema v2 可重载；旧顶层混合状态不泄漏给具体标的（ARCH §16.5 R1） | **本地已解决；生产生效归 R6** |
| Q2 状态恢复边界 | **P1** | 跨轮累积/重载/mean reversion 已生效；非法状态丢弃或 clamp，所有下游 head 限制在 `[0.1,2.0]`（ARCH §16.5 R4） | **本地已解决；生产生效归 R6** |
| 质变日志/Q1 readiness | **P1** | 日志路径、审计字段与 Q1 schema 已对齐；R6 跟进接通写健壮性（写前建父目录、写失败 WARNING）+ Q1 报告调度（`deploy/dreambuddy-cv-q1.{service,timer}`）；30 条真实积累器日志测试通过；云端仍无真实事件/Q1 报告（ARCH §16.5 R3/R6） | **代码链路已接通；R6 生产验收待部署 + 真实事件** |
| SPRT 真实降级一致率样本采集 | **P1** | 原 `_degraded_with_sprt` 只更新内存聚合量、不落地原始样本，无法用真实分布校准；现写 `state_root/sprt_agreement_samples.jsonl`，`persist=False` 与回放隔离（ARCH §16.5 R6） | **采集链路已接通；生产样本待部署 + 事件累积** |
| D1 数据充分性 FAIL-OPEN 守卫 | **P1** | 空/短 close（<30 根）时阻力向量退化为 fallback 0.5、`d_star` 方向为噪声，原可触发全仓；现降级为 `light_*`，消除相邻回归 flaky（ARCH §16.5） | **本地已解决；相邻回归 flaky 已消除** |

详见 [DEBT_INDEX.md](../../DEBT_INDEX.md)。

---

## 8. 快速导航

| 目标 | 路径 |
|------|------|
| 最新架构基线/冲突裁决 | [ARCH-20261204-23域设计架构与信号决策梳理.md](./ARCH-20261204-23域设计架构与信号决策梳理.md)（§16 为调研裁决；§16.5 记录 R1–R5 与 D1 守卫本地证据、R6 代码链路已接通与生产证据待部署） |
| 交易主链 SSoT | [TRADING_FRAMEWORK_AND_SIGNAL_FLOW.md](./TRADING_FRAMEWORK_AND_SIGNAL_FLOW.md) |
| 技术设计（仅基因准入） | [TECHNICAL_DESIGN.md](./TECHNICAL_DESIGN.md) |
| 接口规格 | [API_SPEC.md](./API_SPEC.md) |
| 变更日志 | [CHANGELOG.md](./CHANGELOG.md) |
| 数据管线SPEC | [SPEC-数据管线打通与能力落地.md](../SPEC-数据管线打通与能力落地.md) |
| FTC设计SPEC | [SPEC-金融思维链层FTC设计.md](../SPEC-金融思维链层FTC设计.md) |
| AGI升级蓝图 | [SPEC-AGI升级蓝图.md](../SPEC-AGI升级蓝图.md) |
| 趋势跟踪+网格SPEC | [SPEC-趋势跟踪正金字塔与网格策略落地.md](../SPEC-趋势跟踪正金字塔与网格策略落地.md) |
| Dimension-MoE SPEC | [SPEC-DimensionMoE-20261203.md](./SPEC-DimensionMoE-20261203.md) |
| C6/C7/news 数据诊断 | [RESEARCH-20261203-C6C7news-data-dimension.md](./RESEARCH-20261203-C6C7news-data-dimension.md) |
| C6 overlay 回测 | [RESULT-20261204-C6-overlay.md](./RESULT-20261204-C6-overlay.md) |
| news 历史回填 | [RESEARCH-20261204-news-backfill.md](./RESEARCH-20261204-news-backfill.md) |
| C7 dominance 数据核查 | [RESEARCH-20261204-c7-dominance.md](./RESEARCH-20261204-c7-dominance.md) |
| 架构总览 | [四层闭环进化架构-最小阻力路径总览.md](../../2-KNOWLEDGE/1-TRADING/四层闭环进化架构-最小阻力路径总览.md) |
| 项目文档索引 | [0-系统文档管理/INDEX.md](../../0-系统文档管理/INDEX.md) |

---

**文档版本**: v1.18（2026-12-15：同步探索决策/批次归因/结算补偿审计与 FTC 副本影子生命周期评审入口；生产部署、云端灰度与真实迁移阈值仍未验收）
**最后更新**: 2026-12-15
