# Dream OS 工程索引 v2.6.0

> **文档层级**: L1 — 系统级 SSoT（单真源）
> **版本**: v2.6.0
> **更新日期**: 2026-10-11
> **维护者**: Dream OS Core Team
> **关联文档**: [SYSTEM_ARCHITECTURE_OVERVIEW.md](../../SYSTEM_ARCHITECTURE_OVERVIEW.md) | [TECHNICAL_DESIGN.md](./TECHNICAL_DESIGN.md)

---

## 0. 使用规则

### 0.1 SSoT 层级

| 层级 | 文档 | 权威范围 |
|------|------|----------|
| L0 | `/ENGINEERING_INDEX.md` | 全局工程索引 |
| **L1（本文档）** | `1-ARCHITECTURE/dreamos/docs/ENGINEERING_INDEX.md` | **Dream OS 系统级工程索引** |
| L2 | 各子模块 README / 代码注释 | 文件级实现细节 |

### 0.2 变更流程

1. 修改代码 → 同步更新本文档对应章节
2. 架构变更 → 先更新 [SYSTEM_ARCHITECTURE_OVERVIEW.md](../../SYSTEM_ARCHITECTURE_OVERVIEW.md)，再同步本文档
3. 新增模块 → 在 §3 系统索引中增加条目

### 0.3 必读入口

| 角色 | 推荐入口 |
|------|----------|
| 新开发者 | §1 系统概览 → §2 目录结构 → §3.1 SACG 四层内核 |
| 节点开发者 | §3.4 节点体系 → §3.3 适配器框架 → §3.2 Registry |
| 应用开发者 | §3.6 应用层 → §3.7 CLI 工具 → §5 接口速查 |
| 运维/部署 | §7 部署运维 → §6 配置管理 |

---

## 1. 系统概览

### 1.1 系统定位

Dream OS 是 Dreambuddy-v2 的**意图驱动 AI 操作系统内核**，采用"OS内核 + 能力域层 + 应用层"的三层架构设计。

**核心设计哲学：纯编排层，不重复建设能力**——OS 内核只负责"调度"（意图识别、图编排、节点执行、状态存储），所有具体业务能力通过节点或适配器接入，不改核心代码。

#### 双重身份

Dream OS 具有双重身份，需要明确区分：

| 身份 | 定位 | 范围 |
|------|------|------|
| **操作系统内核** | 通用意图驱动编排框架 | SACG 四层 + Registry + Adapters + Budget + Evolution |
| **交易系统底座** | 交易能力域 + 交易应用 | 22个交易节点 + TradingAgent + AutoTrader |

**关键认知**：交易系统不是 Dream OS 的"外部应用"，而是当前最成熟、最核心的**内建能力域**。操作系统内核提供编排骨架，交易节点填充血肉，两者共同构成当前可用的交易系统。未来可扩展其他能力域（知识管理、数据分析等）。

### 1.2 核心特性

| 特性 | 说明 |
|------|------|
| **意图驱动** | 从自然语言到意图识别再到图编排执行，三层递进 |
| **图是一等公民** | 所有执行以图结构组织，可追溯、可压缩、可展开 |
| **SACG 四层架构** | Sense感知 → Arrange编排 → Compute执行 → GraphStore存储 |
| **节点即能力** | 22个内置节点 + 适配器动态扩展，节点通过 Registry 管理 |
| **适配器框架** | 支持 Function / SKILL / API 三种适配器，统一抽象为 Node |
| **自我进化** | 三层反思闭环 + 经验提炼 + 差距分析 + 优化建议 |
| **预算管控** | 三级预算（lean/standard/full）+ 全局 Token 管控 + 降级策略 |
| **上下文压缩** | G层原生支持状态压缩、历史回放、检查点回滚 |

### 1.3 技术栈

| 层次 | 技术 |
|------|------|
| 语言 | Python 3.10+ |
| 核心框架 | 自研 SACG 架构 |
| 节点体系 | 自研 Registry + BaseNode 抽象 |
| 适配器 | FunctionAdapter / SkillAdapter / APIAdapter |
| LLM 接入 | 统一 LLMClient 抽象（支持多后端） |
| 状态管理 | State + NodeResult + GraphStore |
| 配置管理 | YAML + 环境变量 |
| 测试框架 | pytest |
| 包结构 | `dreamos` Python 包 |

### 1.4 关键指标

| 指标 | 值 |
|------|-----|
| 内核版本 | v2.1.0 |
| 核心代码文件 | ~140个（含能力域根级模块 + 子包 + 测试） |
| 内置节点数 | 30+（A系列10 + A3b + C系列原4 + C系列经典管线9 + F系列5 + G系列2 + BDSM/BCRM2/CMartinV15/SubsystemAdapter） |
| 适配器类型 | 3种（Function / SKILL / API） |
| 意图类型 | 6种标准 + 可扩展 |
| 市场场景 | 36种（趋势×3 × 波动率×4 × 动量×3） |
| 编排模式 | 5种（c_chain / c_f_chain / full_chain / f_chain / c_g_chain） |
| 预算模式 | 3档（lean/standard/full） |
| 测试套件 | 6类（核心冒烟/根级扩展/节点级/回测/感知层/编排优化） |
| 案例库子系统 | 2类（洗盘反转 + 拉盘砸盘反转） |

---

## 2. 目录结构

```
1-ARCHITECTURE/dreamos/
├── docs/                         # 系统文档（L1级SSoT）
│   ├── ENGINEERING_INDEX.md      # 工程索引（本文档）
│   ├── TECHNICAL_DESIGN.md       # 技术设计文档
│   ├── API_SPEC.md               # API 规范
│   ├── CHANGELOG.md              # 变更日志
│   ├── TRADING_ORCHESTRATION_PLAN.md # 交易编排计划
│   ├── PHASED_DIALOGUE_MODE.md   # 分阶段对话模式
│   ├── DREAM_OS_KERNEL_DIAGNOSIS_A8_ONEIROLOGY_20260806.md
│   └── proposals/                # 设计提案
│       ├── DESIGN-20260919-DREAMOS-KERNEL-ENHANCEMENT.md
│       ├── SPEC-20260919-SUBSYSTEM-UNIFIED-ORCHESTRATION.md
│       ├── PROP-20260810-scheduler-paths.md
│       └── PROP-20260810-cmartin-node.md
│
├── core/                         # 操作系统内核层（SACG 四层）
│   ├── __init__.py
│   ├── sense/                    # S层 — 感知/意图识别（通用）
│   │   ├── __init__.py
│   │   ├── intent_engine.py      # 意图引擎主入口
│   │   ├── types.py              # 意图类型定义
│   │   ├── token_budget.py       # Token预算管理（单周期）
│   │   ├── scenario_classifier.py # 场景分类器
│   │   ├── capability_router.py  # 能力路由器（S层接入能力域）
│   │   ├── complexity_classifier.py # 复杂度分类器
│   │   ├── test_intent_recognition_capability.py
│   │   ├── test_dialogue_state.py
│   │   ├── recognizers/          # 识别器集合
│   │   │   ├── __init__.py
│   │   │   ├── base.py           # 识别器基类
│   │   │   ├── rule_based.py     # 规则识别器（零Token）
│   │   │   ├── llm_based.py      # LLM识别器
│   │   │   ├── dynamic.py        # 动态意图识别器
│   │   │   └── test_llm_based_prompt.py
│   │   ├── dialogue_intent/      # 对话意图子系统
│   │   │   ├── __init__.py
│   │   │   ├── classifier.py     # 对话意图分类器
│   │   │   ├── taxonomy.py       # 意图分类体系
│   │   │   ├── slots.py          # 槽位定义
│   │   │   ├── multi_intent.py   # 多意图解析
│   │   │   └── test_multi_intent.py
│   │   └── evaluators/           # 意图评估器
│   │       ├── __init__.py
│   │       ├── intent_evaluator_agent.py # 意图评估Agent
│   │       ├── test_evaluator_escalation.py
│   │       └── test_intent_evaluator_agent.py
│   │
│   ├── arrange/                  # A层 — 图编排（通用）
│   │   ├── __init__.py
│   │   ├── graph_planner.py      # 图规划器主入口
│   │   ├── types.py              # 编排类型定义
│   │   ├── node_selector.py      # 节点选择器
│   │   ├── budget_allocator.py   # 预算分配器
│   │   ├── execution_graph.py    # 执行图（顺序图/条件图）
│   │   └── optimizers/           # 编排优化器
│   │       ├── __init__.py
│   │       ├── orchestration_optimizer_agent.py # 编排优化Agent
│   │       └── test_orchestration_optimizer_agent.py
│   │
│   ├── compute/                  # C层 — 执行（通用）
│   │   ├── __init__.py
│   │   ├── graph_executor.py     # 图执行器主入口
│   │   ├── types.py              # 执行类型定义
│   │   ├── node_runner.py        # 节点运行器
│   │   ├── reflector.py          # 反射决策器
│   │   ├── aggregator.py         # 结果聚合器
│   │   ├── trace_replay.py       # 执行轨迹回放
│   │   ├── param_optimizer.py    # 参数优化器
│   │   ├── hermes_reflector.py   # Hermes 反射器（反思闭环）
│   │   ├── health_checker.py     # 健康检查器
│   │   ├── circuit_breaker.py    # 熔断器
│   │   ├── doc_sync_trigger.py   # 文档同步触发器
│   │   ├── case_ingest_gate.py   # 案例入库门禁
│   │   ├── auto_bugfix.py        # 自动Bug修复
│   │   └── canary_registry.py    # 金丝雀注册表
│   │
│   ├── graph_store/              # G层 — 图存储（通用）
│   │   ├── __init__.py
│   │   ├── store.py              # 图存储主入口
│   │   ├── types.py              # 存储类型定义
│   │   ├── checkpointer.py       # 检查点管理器
│   │   ├── compressor.py         # 上下文压缩器
│   │   └── history.py            # 历史回放器
│   │
│   ├── capability/               # 能力域内核组件（CapabilityRegistry + Router）
│   │   ├── __init__.py
│   │   ├── registry.py           # CapabilityRegistry 能力域注册表
│   │   └── router.py             # CapabilityRouter 能力域路由器
│   │
│   ├── artifact/                 # 产物存储内核组件
│   │   ├── __init__.py
│   │   └── store.py              # ArtifactStore 产物存储
│   │
│   ├── scheduler/                # 调度内核组件
│   │   └── dynamic_evaluator.py  # 动态评估器
│   │
│   └── memory/                   # 记忆扩展模块（通用）
│       ├── __init__.py
│       ├── execution_feedback.py # 执行反馈收集器（驱动进化）
│       ├── orchestration_memory.py # 编排记忆表（场景-编排映射）
│       ├── scenario_backtester.py # 场景回测器
│       └── evaluation_memory.py # 评估记忆
│
├── registry/                     # 节点注册表（通用）
│   ├── __init__.py
│   ├── base.py                   # BaseNode 基类
│   ├── node_registry.py          # 节点注册表
│   ├── decorators.py             # 注册装饰器
│   ├── loader.py                 # 节点加载器
│   └── version_manager.py        # 版本管理器
│
├── adapters/                     # 适配器框架（通用）
│   ├── __init__.py
│   ├── base.py                   # 适配器基类 + AdapterRegistry
│   ├── function_adapter.py       # 函数适配器
│   ├── skill_adapter.py          # SKILL适配器
│   ├── api_adapter.py            # API适配器
│   ├── test_skill_governance_loader.py
│   ├── test_skill_dual_channel.py
│   └── test_skill_adapter_boundary.py
│
├── capabilities/                 # 能力域层（业务逻辑与内核物理分离）
│   ├── __init__.py               # 能力域根包入口
│   └── trading/                  # 交易能力域（旗舰内建能力）
│       ├── __init__.py           # TradingCapability 能力域定义
│       ├── evaluator.py          # **交易分析评估器**（核心组件）
│       │                          # ── 交易能力域根级模块 ──
│       ├── coin_selector.py      # 币种筛选器
│       ├── cognitive_reviewer.py # 认知审查器
│       ├── exchange_capabilities.py # 交易所能力封装
│       ├── freqtrade_signal_adapter.py # Freqtrade 信号适配器
│       ├── free_fundamental_provider.py # 免费基本面数据提供者
│       ├── free_market_feed.py   # 免费行情数据源
│       ├── fundamental_injector.py # 基本面注入器
│       ├── hedge_executor.py     # 对冲执行器
│       ├── hyperliquid_adapter.py # Hyperliquid 交易所适配器
│       ├── loss_diagnoser.py     # 亏损诊断器
│       ├── market_enrichment.py  # 行情增强器
│       ├── multi_scenario_simulation.py # 多场景模拟
│       ├── orchestrator_v2.py    # 编排器 v2
│       ├── run_evaluation.py     # 评估运行入口
│       ├── scenario_pattern_optimizer.py # 场景模式优化器
│       ├── signal_router.py      # 信号路由器
│       ├── signal_smoother.py    # 信号平滑器
│       ├── stats_utils.py        # 统计工具
│       ├── strategy_types.py     # 策略类型定义
│       ├── v15_executor.py       # V15 执行器
│       └── yijing_signal_generator.py # 易经信号生成器
│       │
│       ├── nodes/                # 交易节点（A/C/F/G 系列 + 扩展节点）
│       │   ├── __init__.py       # 注册入口 register_all()
│       │   ├── a0_contradiction.py
│       │   ├── a1_deep_research.py
│       │   ├── a2_comprehensive.py
│       │   ├── a3_strategy.py
│       │   ├── a3b_bull_bear_debate.py  # 多空辩论节点
│       │   ├── a4_gate.py
│       │   ├── a5_execution.py
│       │   ├── a6_regime_monitor.py
│       │   ├── a7_practice_gate.py
│       │   ├── a8_unity.py
│       │   ├── a9_exit_strategy.py
│       │   ├── c1_tech_scan.py
│       │   ├── c2_momentum.py
│       │   ├── c3_volatility.py
│       │   ├── c5_exit_system.py
│       │   ├── c0_env_scan.py        # 环境扫描（C系列扩展）
│       │   ├── c1_symbol_filter.py   # 标的筛选（C系列扩展）
│       │   ├── c2_signal_detect.py   # 信号检测（C系列扩展）
│       │   ├── c3_backtest_verify.py # 回测验证（C系列扩展）
│       │   ├── c4_risk_assess.py     # 风险评估（C系列扩展）
│       │   ├── c5_param_optimize.py  # 参数优化（C系列扩展）
│       │   ├── c6_plan_generate.py   # 计划生成（C系列扩展）
│       │   ├── c7_exec_monitor.py    # 执行监控（C系列扩展）
│       │   ├── c8_perf_attribution.py # 绩效归因（C系列扩展）
│       │   ├── bdsm_node.py          # BDSM 节点
│       │   ├── bcrm2_node.py         # BCRM2 节点
│       │   ├── c_martin_v15.py       # CMartin V15 节点
│       │   ├── subsystem_adapter_nodes.py # 子系统适配节点
│       │   ├── f1_news.py ~ f5_macro_analysis.py
│       │   ├── g1_risk_control.py / g2_governance.py
│       │   └── tests/            # 节点级测试
│       │       ├── __init__.py
│       │       ├── test_node_runner.py
│       │       ├── test_node_registry.py
│       │       ├── test_l3_self_repair.py
│       │       ├── test_l4_self_iteration.py
│       │       ├── test_health_checker.py
│       │       ├── test_canary_registry.py
│       │       ├── test_contract_api.py
│       │       ├── test_classic_pipeline_e2e.py
│       │       ├── test_classic_pipeline_real_e2e.py
│       │       ├── test_c0_c8_skeleton.py
│       │       ├── test_c0_env_scan_real.py ~ test_c8_perf_attribution_real.py
│       │       └── test_a4_gate.py
│       │
│       ├── entry_strategy/       # 入场策略子包
│       │   ├── __init__.py
│       │   ├── entry_module_selector.py   # 入场模块选择器
│       │   ├── entry_module_adapter.py    # 入场模块适配器
│       │   └── entry_module_backtester.py # 入场模块回测器
│       │
│       ├── exit_strategy/        # 出场策略子包
│       │   ├── stop_take_profit.py        # 止盈止损
│       │   ├── exit_module_selector.py    # 出场模块选择器
│       │   ├── exit_module_adapter.py     # 出场模块适配器
│       │   └── exit_module_backtester.py  # 出场模块回测器
│       │
│       ├── evaluators/           # 评估器子包
│       │   ├── __init__.py
│       │   ├── l4_stats_adapter.py        # L4 统计适配器
│       │   ├── dynamic_orchestrator.py    # 动态编排器
│       │   └── backtest_fine_tuner.py     # 回测微调器
│       │
│       ├── observation/          # 观察子包
│       │   ├── cross_account_observer.py      # 跨账户观察器
│       │   ├── subsystem_capability_evaluator.py # 子系统能力评估器
│       │   └── reports/         # 观察报告产物
│       │
│       ├── strategies/           # 策略配置（链路、阈值）
│       ├── reports/              # 报告产物
│       ├── execution/            # 实盘执行层
│       │   ├── __init__.py
│       │   └── auto_trader.py    # AutoTrader 自动化交易
│       └── backtest/             # 回测引擎
│           ├── __init__.py
│           ├── engine.py         # DreamOSBacktester
│           ├── backtrader_adapter.py # Backtrader 适配器
│           ├── backtest_reports/ # 回测报告产物
│           └── tests/
│               ├── __init__.py
│               └── test_backtrader_adapter.py
│
├── nodes/                        # ⚠️ 向后兼容层（已迁移到 capabilities/trading/nodes/）
│   └── __init__.py               # 重新导出 capabilities.trading.nodes 的 API
│
├── evolution/                    # 自我进化引擎（通用）
│   ├── __init__.py
│   ├── engine.py                 # 进化引擎主入口
│   ├── types.py                  # 进化类型定义
│   ├── lesson_distiller.py       # 经验教训提炼器
│   ├── gap_analyzer.py           # 知行差距分析器
│   ├── node_optimizer.py         # 节点优化建议器
│   ├── exploration_policy.py     # 探索策略（ε-greedy/UCB）
│   │                              # ── Washout（洗盘反转）案例库 ──
│   ├── washout_case_library.py          # 洗盘案例库
│   ├── washout_reversal_case_library.py # 洗盘反转案例库
│   ├── washout_reversal_genome.py       # 洗盘反转基因组
│   ├── washout_classifier.py            # 洗盘分类器
│   ├── washout_ending_detector.py      # 洗盘结束检测器
│   ├── washout_bayesian_updater.py     # 洗盘贝叶斯更新器
│   │                              # ── Pump-Dump（拉盘砸盘反转）案例库 ──
│   ├── pump_dump_reversal_case_library.py # 拉盘砸盘反转案例库
│   ├── pump_dump_reversal_genome.py        # 拉盘砸盘反转基因组
│   └── pump_dump_ending_detector.py        # 拉盘砸盘结束检测器
│
├── budget/                       # 预算管理（通用）
│   ├── __init__.py
│   ├── global_budget.py          # 全局预算管理器
│   └── cost_tracker.py           # 成本追踪器
│
├── apps/                         # 应用层：交易应用
│   ├── __init__.py
│   ├── trading_agent/            # TradingAgent 交易智能体
│   │   ├── __init__.py
│   │   └── agent.py              # TradingAgent 主类
│   ├── api_server.py             # API 服务
│   └── cli.py                    # CLI 入口
│
├── cli/                          # CLI 工具：交易专用命令
│   ├── __init__.py
│   ├── __main__.py               # python -m dreamos.cli
│   ├── app.py                    # CLI 主应用
│   ├── base.py                   # 命令基类 + 上下文
│   ├── commands.py               # 基础命令
│   ├── repl.py                   # 交互式 REPL
│   ├── scheduler.py              # 调度器（通用框架）
│   ├── scheduler_commands.py     # 调度命令
│   ├── auto_commands.py          # 自动化命令
│   ├── auto_scheduler.py         # 自动调度器（交易专用）
│   ├── auto_trader.py            # 自动交易器（交易专用）
│   ├── bcrm2_scheduler.py        # BCRM2 调度器（交易专用）
│   ├── dreamos_full_scheduler.py # 全量调度器
│   ├── run_bcrm2_hourly.py       # BCRM2 每小时运行
│   ├── dreamos_backtester.py     # DreamOS 回测器
│   ├── run_dynamic_evaluator.py  # 动态评估器运行入口
│   ├── daily_briefing.py         # 每日简报
│   ├── mood_board.py             # 情绪面板
│   ├── coin_pool_sync.py         # 币池同步
│   ├── orchestration_commands.py # 编排命令
│   ├── analyze_commands.py       # 分析命令
│   ├── start_scheduler.py        # 启动调度器
│   ├── evolution_test.py         # 进化测试
│   ├── stress_test.py            # 压力测试（7场景 × 500轮）
│   ├── multi_scenario_stress_test.py  # 多场景模拟压力测试（36场景全覆盖）
│   ├── scheduler_data/           # 调度器数据
│   │   ├── scheduler_jobs.json
│   │   ├── scheduler_history.json
│   │   ├── briefings/            # 简报产物
│   │   └── mood_boards/          # 情绪面板产物
│   └── backtest_reports/         # 回测报告产物
│
├── shared/                       # 共享基础组件（通用）
│   ├── __init__.py
│   ├── state.py                  # State / NodeResult / NodeStatus
│   ├── interfaces.py             # Node / Graph / Edge / Registry / Adapter 接口
│   ├── capability.py             # Capability 能力域共享抽象
│   ├── errors.py                 # 错误码 + OSError
│   ├── llm_client.py             # LLM 客户端抽象
│   ├── event_writer.py           # 事件写入器（产物事件流）
│   └── utils.py                  # 工具函数集合
│
├── config/                       # 配置
│   ├── nodes.yaml                # 节点配置
│   └── intent_routing.yaml       # 意图路由配置
│
├── data/                         # 运行时数据
│   ├── graph_store/              # G层检查点持久化（ckpt_*.json）
│   ├── cognitive_lessons.json    # 认知经验沉淀
│   └── automation_reports/       # 自动化报告脚本与产物
│       ├── run_health_check.py   # 健康检查脚本
│       ├── run_final_report.py    # 最终报告脚本
│       ├── run_evolution.py       # 进化运行脚本
│       ├── run_doc_memory_sync.py # 文档记忆同步脚本
│       ├── run_auto_fix.py        # 自动修复脚本
│       └── dreamos_*_20260807.*   # 报告产物
│
├── scheduler_data/               # 调度器产物（顶层）
│   └── artifacts/                # 调度产物
│       ├── briefing/             # 简报产物（briefing_*.json）
│       ├── chart/                # 图表产物
│       ├── report/               # 报告产物
│       ├── insight_card/         # 洞察卡片产物
│       ├── mood_board/           # 情绪面板产物
│       └── bull_bear_debate/     # 多空辩论产物
│
├── logs/                         # 运行日志
│   ├── scheduler.log             # 调度器日志
│   ├── scheduler.lock            # 调度器锁文件
│   ├── dreamos_launchd.log       # launchd 服务日志
│   └── sacg_result_*.json        # SACG 执行结果
│
├── tests/                        # 测试套件（根级，扩展测试）
│   ├── conftest.py               # pytest 配置
│   ├── test_capability_registry_e2e.py  # 能力域注册 E2E
│   ├── test_p0_reflector_recall.py      # 反射回滚 P0
│   ├── test_hedge_strategy.py           # 对冲策略
│   ├── test_yijing_signal_generator.py  # 易经信号
│   ├── test_v15_executor.py             # V15 执行器
│   ├── test_signal_router.py            # 信号路由
│   ├── test_paper_full_chain.py          # 全链路模拟
│   ├── test_orchestrator_v2.py           # 编排器 v2
│   ├── test_phase7_closed_loop.py        # Phase7 闭环
│   ├── test_p1_3_real_fill_guard.py      # 真实成交守卫
│   ├── test_market_enrichment.py         # 行情增强
│   ├── test_p2_position_reconciliation.py # 持仓对账
│   ├── test_coin_selector.py            # 币种筛选
│   └── test_cognitive_reviewer.py       # 认知审查
│
├── dreamos-tests/                # 原测试套件（兄弟目录，核心冒烟）
│   ├── test_smoke.py             # 冒烟测试
│   ├── test_sense_layer.py       # 感知层测试
│   ├── test_acg_layers.py        # ACG层测试
│   ├── test_multi_scenario.py    # 多场景测试
│   └── test_cross_cutting.py     # 横切关注点测试
│
├── README.md                     # 子系统 README
├── __init__.py                   # 包入口（v2.0.0）
└── com.dreambuddy.dreamos.plist  # launchd 配置
```

---

## 3. 系统索引

### 3.1 SACG 四层内核

#### 3.1.1 S层 — 感知/意图识别

**主入口**: `core/sense/intent_engine.py` → `IntentEngine`

| 组件 | 文件 | 职责 |
|------|------|------|
| IntentEngine | `intent_engine.py` | 意图引擎主入口，组合多识别器，管理Token预算 |
| TokenBudgetManager | `token_budget.py` | 单周期Token预算管理 |
| ScenarioClassifier | `scenario_classifier.py` | 36 场景分类器（趋势×波动率×动量三维分类） |
| RuleBasedRecognizer | `recognizers/rule_based.py` | 规则识别器（零Token，关键词匹配） |
| LLMBasedRecognizer | `recognizers/llm_based.py` | LLM识别器（高置信度，消耗Token） |
| DynamicIntentRecognizer | `recognizers/dynamic.py` | 动态意图识别器（基于历史反馈） |
| IntentType | `types.py` | 6种标准意图类型枚举 + 可扩展 |

**6种标准意图**:
- `TREND_FOLLOWING` — 趋势跟随
- `MEAN_REVERSION` — 均值回归
- `FUNDAMENTAL_PLAY` — 基本面驱动
- `BREAKOUT` — 突破
- `KNOWLEDGE_MATCH` — 知识库匹配
- `UNCERTAIN` — 不确定/需要澄清

**36 种市场场景分类**（三维笛卡尔积）:
- 趋势方向：BULL / BEAR / NEUTRAL（3种）
- 波动率等级：LOW / NORMAL / HIGH / EXTREME（4种）
- 动量加速度：ACCELERATING / DECELERATING / EXHAUSTION（3种）
- 场景 ID 格式：`{TREND}_{VOLATILITY}_{MOMENTUM}`，如 `BULL_NORMAL_ACCELERATING`

**执行流程**:
```
规则识别（零Token）
    ↓ 置信度 >= threshold ?
┌───┴───┐
是       否
↓        ↓
直接返回  Token预算充足 ?
         ┌───┴───┐
         是       否
         ↓        ↓
      LLM识别   降级返回
         ↓
     结果融合
         ↓
     最终输出
```

#### 3.1.2 A层 — 图编排

**主入口**: `core/arrange/graph_planner.py` → `GraphPlanner`

| 组件 | 文件 | 职责 |
|------|------|------|
| GraphPlanner | `graph_planner.py` | 图规划器主入口，输出ExecutionPlan |
| NodeSelector | `node_selector.py` | 节点选择器（按意图/链/优先级选节点） |
| BudgetAllocator | `budget_allocator.py` | 预算分配器（给各节点分配Token预算） |
| SequentialGraph | `execution_graph.py` | 顺序执行图 |
| ConditionalGraph | `execution_graph.py` | 条件执行图 |
| ExecutionPlan | `types.py` | 执行计划数据结构 |

**执行流程**:
```
IntentResult (from S层)
    ↓
确定链路 (A/C/F)
    ↓
NodeSelector 选节点
    ↓
BudgetAllocator 分配预算
    ↓
构建 ExecutionGraph
    ↓
输出 ExecutionPlan → 写入 state.plan
```

**标准链路配置**（`STANDARD_CHAINS`）:
- A链：A0 → A1 → A2 → A3 → A4 → A5 → A6 → A7 → A8 → A9
- C链：C1 → C2 → C3 → C5
- F链：F1 → F2 → F3 → F4 → F5

**编排记忆表**（`core/memory/orchestration_memory.py` → `OrchestrationMemory`）:
- 存储 36 场景 × 5 种编排模式的最优映射
- 四级降级查询：L0精确匹配 → L1趋势×波动率 → L2仅趋势 → L3默认c_chain
- 5 种编排模式：c_chain / c_f_chain / full_chain / f_chain / c_g_chain

#### 3.1.3 C层 — 执行

**主入口**: `core/compute/graph_executor.py` → `GraphExecutor`

| 组件 | 文件 | 职责 |
|------|------|------|
| GraphExecutor | `graph_executor.py` | 图执行器主入口，输出ExecutionReport |
| NodeRunner | `node_runner.py` | 节点运行器（执行单个节点，支持重试） |
| Reflector | `reflector.py` | 反射决策器（每步后决定下一步动作） |
| Aggregator | `aggregator.py` | 结果聚合器（多节点结果融合） |
| TraceReplay | `trace_replay.py` | 执行轨迹回放（复盘/调试） |
| ParamOptimizer | `param_optimizer.py` | 参数优化器（Ray Tune 等搜索） |
| HermesReflector | `hermes_reflector.py` | Hermes 反射器（反思闭环驱动进化） |
| HealthChecker | `health_checker.py` | 健康检查器（节点/子系统健康度） |
| CircuitBreaker | `circuit_breaker.py` | 熔断器（异常累积时熔断降级） |
| DocSyncTrigger | `doc_sync_trigger.py` | 文档同步触发器（变更后自动同步文档） |
| CaseIngestGate | `case_ingest_gate.py` | 案例入库门禁（4 维价值评估） |
| AutoBugfix | `auto_bugfix.py` | 自动 Bug 修复（症状→根因→修复） |
| CanaryRegistry | `canary_registry.py` | 金丝雀注册表（灰度发布/回滚） |

**反射决策动作**（`ReflectAction`）:
- `CONTINUE` — 继续下一节点
- `REDO` — 重做当前节点
- `INSERT` — 插入新节点
- `JUMP` — 跳转到指定节点
- `TERMINATE` — 提前终止

**执行流程**:
```
Graph.get_entry()
    ↓
NodeRunner.run(node, state)
    ↓
Reflector.decide(result, state)
    ↓
┌───┴───────────────────┐
CONTINUE   REDO  INSERT  JUMP  TERMINATE
↓          ↓     ↓       ↓     ↓
next_node  redo  insert  jump  aggregate
↓
...循环...
↓
Aggregator.aggregate(state)
↓
ExecutionReport
```

#### 3.1.4 G层 — 图存储

**主入口**: `core/graph_store/store.py` → `GraphStore`

| 组件 | 文件 | 职责 |
|------|------|------|
| GraphStore | `store.py` | 图存储主入口，整合三大子系统 |
| Checkpointer | `checkpointer.py` | 状态检查点（保存/回滚） |
| ContextCompressor | `compressor.py` | 上下文压缩器（State过大时自动压缩） |
| HistoryReplay | `history.py` | 历史回放器（历史查询/模式识别/回放） |

**核心能力**:
- 执行中自动保存检查点（max 50个）
- State 超过阈值自动压缩（默认 10000 tokens）
- 执行完成后记录历史（max 200条）
- 支持历史模式识别和回放
- 支持检查点回滚

---

### 3.2 Registry — 节点注册表

**主入口**: `registry/node_registry.py` → `NodeRegistry`

| 组件 | 文件 | 职责 |
|------|------|------|
| NodeRegistry | `node_registry.py` | 节点注册表（唯一真相源） |
| BaseNode | `base.py` | 节点基类（所有节点的父类） |
| register_node | `decorators.py` | 装饰器方式注册节点 |
| NodeLoader | `loader.py` | 节点加载器（从配置/目录批量加载） |
| VersionManager | `version_manager.py` | 节点版本管理器 |

**设计原则**:
- **单一真相源**: 一个 node_id 只能注册一次
- **线程安全**: 基本操作加 RLock
- **可观测**: `list_nodes()` / `summary()` 提供注册表视图
- **动态可扩展**: 支持运行时动态注册和注销

**BaseNode 核心接口**:
```python
class BaseNode(Node):
    node_id: str           # 节点唯一ID
    name: str              # 节点名称
    chain: str             # 所属链路 (A/C/F/G)
    tags: List[str]        # 标签
    version: str           # 版本号

    def execute_core(self, state: State) -> NodeResult:
        """核心执行逻辑，子类实现"""
        ...
```

---

### 3.3 适配器框架

**主入口**: `adapters/base.py` → `AdapterRegistry`

| 适配器 | 文件 | 适配目标 |
|--------|------|----------|
| FunctionAdapter | `function_adapter.py` | 本地 Python 函数 → FunctionNode |
| SkillAdapter | `skill_adapter.py` | SKILL.md 技能描述 → SkillNode |
| APIAdapter | `api_adapter.py` | HTTP API 接口 → APINode |

**设计理念**: 将外部能力统一包装为 Node，使 OS 内核无需关心能力的具体实现方式。

**AdapterRegistry 使用**:
```python
reg = AdapterRegistry()
reg.register(FunctionAdapter())
reg.register(SkillAdapter())
reg.register(APIAdapter())

node = reg.to_node({"type": "function", "handler": my_func})
node = reg.to_node({"type": "skill", "skill_path": "path/to/skill"})
node = reg.to_node({"type": "api", "url": "https://api.example.com"})
```

---

### 3.4 节点体系

**主入口**: `capabilities/trading/nodes/__init__.py` → `register_all(registry)`

**能力域入口**: `capabilities/trading/__init__.py` → `TradingCapability`

**向后兼容**: `nodes/__init__.py` → 重新导出 `capabilities.trading.nodes` 的 API

> 节点体系在原 A/C/F/G 四系列基础上大幅扩展：新增 C 系列经典管线节点（C0-C8）、子系统适配节点与专用节点。节点测试位于 `capabilities/trading/nodes/tests/`。

#### 3.4.1 A系列 — 决策链（10个节点）

| 节点 | 文件 | 名称 | 职责 |
|------|------|------|------|
| A0 | `capabilities/trading/nodes/a0_contradiction.py` | 矛盾论分析 | 识别市场主要矛盾和次要矛盾 |
| A1 | `capabilities/trading/nodes/a1_deep_research.py` | 深度调研 | 多维度深度调研，收集信息 |
| A2 | `capabilities/trading/nodes/a2_comprehensive.py` | 综合分析 | 综合各维度信息，形成判断 |
| A3 | `capabilities/trading/nodes/a3_strategy.py` | 策略制定 | 制定具体交易策略 |
| A3b | `capabilities/trading/nodes/a3b_bull_bear_debate.py` | 多空辩论 | 多空双方逻辑辩论与举证 |
| A4 | `capabilities/trading/nodes/a4_gate.py` | 决策门禁 | 风险收益评估，决定是否执行 |
| A5 | `capabilities/trading/nodes/a5_execution.py` | 执行规划 | 制定详细执行计划 |
| A6 | `capabilities/trading/nodes/a6_regime_monitor.py` | 市态监控 | 监控市场状态变化 |
| A7 | `capabilities/trading/nodes/a7_practice_gate.py` | 实践门禁 | 实践验证门禁 |
| A8 | `capabilities/trading/nodes/a8_unity.py` | 统一升华 | 理论实践统一，经验升华 |
| A9 | `capabilities/trading/nodes/a9_exit_strategy.py` | 离场策略 | 制定离场策略 |

#### 3.4.2 C系列 — 技术分析链

C 系列包含原技术分析链（C1/C2/C3/C5）与经典管线扩展节点（C0-C8，命名与原节点不同，承担环境扫描→标的筛选→信号检测→回测验证→风险评估→参数优化→计划生成→执行监控→绩效归因的完整管线）。

| 节点 | 文件 | 名称 | 职责 |
|------|------|------|------|
| C1 | `capabilities/trading/nodes/c1_tech_scan.py` | 技术扫描 | 多周期技术指标扫描 |
| C2 | `capabilities/trading/nodes/c2_momentum.py` | 动量分析 | 动量指标分析（RSI/MACD/KDJ等） |
| C3 | `capabilities/trading/nodes/c3_volatility.py` | 波动率分析 | 波动率分析（ATR/Bollinger等） |
| C5 | `capabilities/trading/nodes/c5_exit_system.py` | 离场系统 | 技术面离场决策 |
| C0 | `capabilities/trading/nodes/c0_env_scan.py` | 环境扫描 | 经典管线：市场环境扫描 |
| C1' | `capabilities/trading/nodes/c1_symbol_filter.py` | 标的筛选 | 经典管线：标的池筛选 |
| C2' | `capabilities/trading/nodes/c2_signal_detect.py` | 信号检测 | 经典管线：交易信号检测 |
| C3' | `capabilities/trading/nodes/c3_backtest_verify.py` | 回测验证 | 经典管线：策略回测验证 |
| C4 | `capabilities/trading/nodes/c4_risk_assess.py` | 风险评估 | 经典管线：风险评估 |
| C5' | `capabilities/trading/nodes/c5_param_optimize.py` | 参数优化 | 经典管线：参数优化 |
| C6 | `capabilities/trading/nodes/c6_plan_generate.py` | 计划生成 | 经典管线：执行计划生成 |
| C7 | `capabilities/trading/nodes/c7_exec_monitor.py` | 执行监控 | 经典管线：执行监控 |
| C8 | `capabilities/trading/nodes/c8_perf_attribution.py` | 绩效归因 | 经典管线：绩效归因 |

#### 3.4.3 F系列 — 基本面链（5个节点）

| 节点 | 文件 | 名称 | 职责 |
|------|------|------|------|
| F1 | `capabilities/trading/nodes/f1_news.py` | 新闻分析 | 新闻情绪与影响分析 |
| F2 | `capabilities/trading/nodes/f2_flow_analysis.py` | 资金流分析 | 资金流向分析 |
| F3 | `capabilities/trading/nodes/f3_valuation.py` | 估值分析 | 估值模型分析 |
| F4 | `capabilities/trading/nodes/f4_onchain_data.py` | 链上数据 | 链上数据分析 |
| F5 | `capabilities/trading/nodes/f5_macro_analysis.py` | 宏观分析 | 宏观经济分析 |

#### 3.4.4 G系列 — 治理链（2个节点）

| 节点 | 文件 | 名称 | 职责 |
|------|------|------|------|
| G1 | `capabilities/trading/nodes/g1_risk_control.py` | 风控 | 风险控制检查 |
| G2 | `capabilities/trading/nodes/g2_governance.py` | 治理 | 合规治理审查 |

#### 3.4.5 扩展节点 — 子系统适配与专用节点

| 节点 | 文件 | 名称 | 职责 |
|------|------|------|------|
| BDSM | `capabilities/trading/nodes/bdsm_node.py` | BDSM 节点 | 波段择时专用节点 |
| BCRM2 | `capabilities/trading/nodes/bcrm2_node.py` | BCRM2 节点 | BCRM2 推理专用节点 |
| CMartinV15 | `capabilities/trading/nodes/c_martin_v15.py` | CMartin V15 | CMartin V15 策略节点 |
| SubsystemAdapter | `capabilities/trading/nodes/subsystem_adapter_nodes.py` | 子系统适配节点 | 桥接外部子系统（11/13 等）为节点 |

---

### 3.5 自我进化引擎

**主入口**: `evolution/engine.py` → `EvolutionEngine`

| 组件 | 文件 | 职责 |
|------|------|------|
| EvolutionEngine | `engine.py` | 进化引擎主入口，输出EvolutionReport |
| LessonDistiller | `lesson_distiller.py` | 经验教训提炼（从历史中提取模式） |
| GapAnalyzer | `gap_analyzer.py` | 知行差距分析（预期 vs 实际） |
| NodeOptimizer | `node_optimizer.py` | 节点优化建议器 |
| ExecutionFeedbackCollector | `core/memory/execution_feedback.py` | 执行反馈收集器（驱动编排优化） |
| ExplorationPolicy | `exploration_policy.py` | 探索策略（ε-greedy/UCB，平衡探索与利用） |

**案例库子系统**（evolution/ 下的反模式案例库，支撑 CBR/KNN 案例推理）:

| 组件 | 文件 | 职责 |
|------|------|------|
| WashoutCaseLibrary | `washout_case_library.py` | 洗盘案例库 |
| WashoutReversalCaseLibrary | `washout_reversal_case_library.py` | 洗盘反转案例库 |
| WashoutReversalGenome | `washout_reversal_genome.py` | 洗盘反转基因组（因子定义） |
| WashoutClassifier | `washout_classifier.py` | 洗盘分类器 |
| WashoutEndingDetector | `washout_ending_detector.py` | 洗盘结束检测器 |
| WashoutBayesianUpdater | `washout_bayesian_updater.py` | 洗盘贝叶斯更新器 |
| PumpDumpReversalCaseLibrary | `pump_dump_reversal_case_library.py` | 拉盘砸盘反转案例库 |
| PumpDumpReversalGenome | `pump_dump_reversal_genome.py` | 拉盘砸盘反转基因组 |
| PumpDumpEndingDetector | `pump_dump_ending_detector.py` | 拉盘砸盘结束检测器 |

**进化触发源**:
1. **orchestration_optimization** — 执行反馈驱动的编排优化（主要触发源）
   - 触发条件1：连续 3 笔方向准确率 < 50%
   - 触发条件2：夏普比率偏差 > 30%
   - 优化策略：切换到含风控的编排模式（c_g_chain）

2. **历史数据驱动** — G 层历史数据分析（LessonDistiller）

**进化流程**:
```
G层历史数据 + 执行反馈
    ↓
LessonDistiller → 提炼经验教训
    ↓
GapAnalyzer → 分析知行差距
    ↓
NodeOptimizer → 生成优化建议
    ↓
_check_orchestration_optimization → 编排优化
    ↓
EvolutionReport（教训 + 差距 + 建议 + 编排更新）
```

---

### 3.6 应用层

#### 3.6.1 Trading Agent

**主入口**: `apps/trading_agent/agent.py` → `TradingAgent`

将 S-A-C-G 四层内核串联为完整的交易 Agent：

```
用户输入 + 市场数据
    ↓
S层 (IntentEngine) → 识别交易意图
    ↓
A层 (GraphPlanner) → 编排执行图
    ↓
C层 (GraphExecutor) → 执行节点
    ↓
G层 (GraphStore) → 持久化 + 历史记录
    ↓
返回最终结果（action + confidence + reasoning）
```

**核心特性**:
- 节点可插拔：通过 Registry 管理，新增节点不影响 Agent
- 预算全局管控：GlobalBudgetManager 统一分配
- 状态可追溯：GraphStore 保存每个周期的完整快照
- 自我进化：历史数据驱动 Evolution 持续优化

#### 3.6.2 API Server

**文件**: `apps/api_server.py`

提供 HTTP API 服务，支持远程调用 Dream OS 能力。

#### 3.6.3 CLI

**文件**: `apps/cli.py` + `cli/` 目录

命令行交互入口，支持 REPL 模式和多种子命令。

---

### 3.7 CLI 工具

**主入口**: `cli/app.py` → `CLIApp`

#### 3.7.1 核心命令

| 命令 | 文件 | 说明 |
|------|------|------|
| repl | `repl.py` | 交互式 REPL（默认入口） |
| scheduler | `scheduler.py` | 任务调度器 |
| auto | `auto_commands.py` | 自动化命令集 |
| orchestration | `orchestration_commands.py` | 编排相关命令 |
| analyze | `analyze_commands.py` | 分析命令 |
| start-scheduler | `start_scheduler.py` | 启动调度器 |

#### 3.7.2 自动化工具

| 工具 | 文件 | 说明 |
|------|------|------|
| auto_scheduler | `auto_scheduler.py` | 自动调度器 |
| auto_trader | `auto_trader.py` | 自动交易器（完整自动化交易闭环） |
| bcrm2_scheduler | `bcrm2_scheduler.py` | BCRM2 调度器 |
| dreamos_full_scheduler | `dreamos_full_scheduler.py` | 全量调度器（整合多调度任务） |
| run_bcrm2_hourly | `run_bcrm2_hourly.py` | BCRM2 每小时运行入口 |
| dreamos_backtester | `dreamos_backtester.py` | DreamOS 回测器 |
| run_dynamic_evaluator | `run_dynamic_evaluator.py` | 动态评估器运行入口 |
| daily_briefing | `daily_briefing.py` | 每日简报生成 |
| mood_board | `mood_board.py` | 情绪面板生成 |
| coin_pool_sync | `coin_pool_sync.py` | 币池同步工具 |
| evolution_test | `evolution_test.py` | 进化测试 |
| stress_test | `stress_test.py` | 压力测试（7种场景 × 500轮） |
| multi_scenario_stress_test | `multi_scenario_stress_test.py` | 多场景模拟压力测试（36场景全覆盖，5类测试指标） |

**AutoTrader 核心能力**:
- 36 场景分类 + 编排记忆四级降级
- 双交易所支持（Hyperliquid / OKX）
- dry_run 模拟交易模式
- 交易反馈自动回写 + 进化引擎触发
- 最小交易间隔保护（30 分钟）
- G1 风控门禁强制检查

#### 3.7.3 调度器

**主类**: `cli/scheduler.py` → `DreamOSScheduler`

**特性**:
- Cron 表达式配置定时任务
- 多币种批量扫描
- 任务状态管理（running/paused/stopped/error）
- 执行历史记录
- 线程安全设计

#### 3.7.4 调度器数据

| 文件 | 说明 |
|------|------|
| `scheduler_data/scheduler_jobs.json` | 调度任务配置（默认 5 分钟扫描 8 个主流币种） |
| `scheduler_data/scheduler_history.json` | 调度历史记录 |

**默认调度配置**:
```json
[
  {
    "name": "scan_main",
    "cron_expr": "*/5 * * * *",
    "enabled": true,
    "symbols": ["BTC", "ETH", "SOL", "AVAX", "LINK", "ARB", "OP", "MATIC"]
  }
]
```

---

### 3.8 预算管理

**主入口**: `budget/global_budget.py` → `GlobalBudgetManager`

| 组件 | 文件 | 职责 |
|------|------|------|
| GlobalBudgetManager | `global_budget.py` | 全局预算管理器（跨周期） |
| CostTracker | `cost_tracker.py` | 成本追踪器 |
| TokenBudgetManager | `core/sense/token_budget.py` | 单周期预算（S层内） |

**预算模式（3档）**:

| 模式 | per_cycle | per_day | per_month | 适用场景 |
|------|-----------|---------|-----------|----------|
| lean | 3,000 | 30,000 | 500,000 | 极简模式，测试用 |
| standard | 6,000 | 60,000 | 1,000,000 | 标准模式，默认 |
| full | 10,000 | 100,000 | 2,000,000 | 全功能模式 |

**降级策略**:
1. 预算充足 → 正常执行
2. 预算预警 → 减少可选节点
3. 预算紧张 → 跳过 LLM 识别，纯规则模式
4. 预算耗尽 → 切换到经典指标系统（零 Token）

---

### 3.9 共享基础组件

**目录**: `shared/`

| 组件 | 文件 | 职责 |
|------|------|------|
| State | `state.py` | 全局状态容器 |
| NodeResult | `state.py` | 节点执行结果 |
| NodeStatus | `state.py` | 节点状态枚举 |
| interfaces | `interfaces.py` | 核心接口（Node/Graph/Edge/Registry/Adapter） |
| Capability | `capability.py` | Capability 能力域共享抽象 |
| ErrorCode | `errors.py` | 错误码枚举 |
| OSError | `errors.py` | OS 异常类 |
| LLMClient | `llm_client.py` | LLM 客户端抽象 |
| EventWriter | `event_writer.py` | 事件写入器（产物事件流） |
| utils | `utils.py` | 工具函数（Timer/safe_json/retry/chunk等） |

---

### 3.10 交易能力域根级模块与子包

> `capabilities/trading/` 在原 `evaluator.py` + `nodes/` + `execution/` + `backtest/` 基础上新增大量根级模块与子包，覆盖数据接入、信号处理、执行、评估与观察。

#### 3.10.1 根级模块（`capabilities/trading/`）

| 组件 | 文件 | 职责 |
|------|------|------|
| CoinSelector | `coin_selector.py` | 币种筛选器 |
| CognitiveReviewer | `cognitive_reviewer.py` | 认知审查器 |
| ExchangeCapabilities | `exchange_capabilities.py` | 交易所能力封装 |
| FreqtradeSignalAdapter | `freqtrade_signal_adapter.py` | Freqtrade 信号适配器 |
| FreeFundamentalProvider | `free_fundamental_provider.py` | 免费基本面数据提供者 |
| FreeMarketFeed | `free_market_feed.py` | 免费行情数据源 |
| FundamentalInjector | `fundamental_injector.py` | 基本面注入器 |
| HedgeExecutor | `hedge_executor.py` | 对冲执行器 |
| HyperliquidAdapter | `hyperliquid_adapter.py` | Hyperliquid 交易所适配器 |
| LossDiagnoser | `loss_diagnoser.py` | 亏损诊断器 |
| MarketEnrichment | `market_enrichment.py` | 行情增强器 |
| MultiScenarioSimulation | `multi_scenario_simulation.py` | 多场景模拟 |
| OrchestratorV2 | `orchestrator_v2.py` | 编排器 v2 |
| RunEvaluation | `run_evaluation.py` | 评估运行入口 |
| ScenarioPatternOptimizer | `scenario_pattern_optimizer.py` | 场景模式优化器 |
| SignalRouter | `signal_router.py` | 信号路由器 |
| SignalSmoother | `signal_smoother.py` | 信号平滑器 |
| StatsUtils | `stats_utils.py` | 统计工具 |
| StrategyTypes | `strategy_types.py` | 策略类型定义 |
| V15Executor | `v15_executor.py` | V15 执行器 |
| YijingSignalGenerator | `yijing_signal_generator.py` | 易经信号生成器 |

#### 3.10.2 入场策略子包（`entry_strategy/`）

| 组件 | 文件 | 职责 |
|------|------|------|
| EntryModuleSelector | `entry_module_selector.py` | 入场模块选择器 |
| EntryModuleAdapter | `entry_module_adapter.py` | 入场模块适配器 |
| EntryModuleBacktester | `entry_module_backtester.py` | 入场模块回测器 |

#### 3.10.3 出场策略子包（`exit_strategy/`）

| 组件 | 文件 | 职责 |
|------|------|------|
| StopTakeProfit | `stop_take_profit.py` | 止盈止损 |
| ExitModuleSelector | `exit_module_selector.py` | 出场模块选择器 |
| ExitModuleAdapter | `exit_module_adapter.py` | 出场模块适配器 |
| ExitModuleBacktester | `exit_module_backtester.py` | 出场模块回测器 |

#### 3.10.4 评估器子包（`evaluators/`）

| 组件 | 文件 | 职责 |
|------|------|------|
| L4StatsAdapter | `l4_stats_adapter.py` | L4 统计适配器 |
| DynamicOrchestrator | `dynamic_orchestrator.py` | 动态编排器 |
| BacktestFineTuner | `backtest_fine_tuner.py` | 回测微调器 |

#### 3.10.5 观察子包（`observation/`）

| 组件 | 文件 | 职责 |
|------|------|------|
| CrossAccountObserver | `cross_account_observer.py` | 跨账户观察器 |
| SubsystemCapabilityEvaluator | `subsystem_capability_evaluator.py` | 子系统能力评估器 |

#### 3.10.6 内核能力域组件（`core/capability/`、`core/artifact/`、`core/scheduler/`）

| 组件 | 文件 | 职责 |
|------|------|------|
| CapabilityRegistry | `core/capability/registry.py` | 能力域注册表（能力域动态注册/路由） |
| CapabilityRouter | `core/capability/router.py` | 能力域路由器 |
| ArtifactStore | `core/artifact/store.py` | 产物存储（briefing/chart/report 等产物读写） |
| DynamicEvaluator | `core/scheduler/dynamic_evaluator.py` | 动态评估器（调度内核） |

---

### 3.11 测试体系

Dream OS 测试分布在三处：`dreamos-tests/`（核心冒烟）、`tests/`（根级扩展测试）、`capabilities/trading/nodes/tests/`（节点级测试）与 `capabilities/trading/backtest/tests/`（回测测试）。

#### 3.11.1 核心测试套件（`dreamos-tests/`，兄弟目录）

| 测试文件 | 测试范围 |
|----------|----------|
| `test_smoke.py` | 冒烟测试 — 核心抽象 import / 基本流程 |
| `test_sense_layer.py` | 感知层测试 — 意图识别 / 预算管理 |
| `test_acg_layers.py` | ACG层测试 — 编排/执行/存储 |
| `test_multi_scenario.py` | 多场景测试 — 多种意图场景端到端 |
| `test_cross_cutting.py` | 横切关注点测试 — Registry/Evolution/Budget |

#### 3.11.2 扩展测试套件（`tests/`，根级）

| 测试文件 | 测试范围 |
|----------|----------|
| `conftest.py` | pytest 配置与 fixtures |
| `test_capability_registry_e2e.py` | 能力域注册 E2E |
| `test_p0_reflector_recall.py` | 反射回滚 P0 |
| `test_hedge_strategy.py` | 对冲策略 |
| `test_yijing_signal_generator.py` | 易经信号生成 |
| `test_v15_executor.py` | V15 执行器 |
| `test_signal_router.py` | 信号路由 |
| `test_paper_full_chain.py` | 全链路模拟盘 |
| `test_orchestrator_v2.py` | 编排器 v2 |
| `test_phase7_closed_loop.py` | Phase7 闭环 |
| `test_p1_3_real_fill_guard.py` | 真实成交守卫 |
| `test_market_enrichment.py` | 行情增强 |
| `test_p2_position_reconciliation.py` | 持仓对账 |
| `test_coin_selector.py` | 币种筛选 |
| `test_cognitive_reviewer.py` | 认知审查 |

#### 3.11.3 节点级测试（`capabilities/trading/nodes/tests/`）

| 测试文件 | 测试范围 |
|----------|----------|
| `test_node_runner.py` | 节点运行器 |
| `test_node_registry.py` | 节点注册表 |
| `test_l3_self_repair.py` | L3 自修复 |
| `test_l4_self_iteration.py` | L4 自迭代 |
| `test_health_checker.py` | 健康检查器 |
| `test_canary_registry.py` | 金丝雀注册表 |
| `test_contract_api.py` | 契约 API |
| `test_classic_pipeline_e2e.py` | 经典管线 E2E |
| `test_classic_pipeline_real_e2e.py` | 经典管线真实 E2E |
| `test_c0_c8_skeleton.py` | C0-C8 骨架 |
| `test_c0_env_scan_real.py` ~ `test_c8_perf_attribution_real.py` | C0-C8 各节点真实测试 |
| `test_a4_gate.py` | A4 决策门禁 |

#### 3.11.4 回测测试（`capabilities/trading/backtest/tests/`）

| 测试文件 | 测试范围 |
|----------|----------|
| `test_backtrader_adapter.py` | Backtrader 适配器 |

#### 3.11.5 感知层测试（`core/sense/`）

| 测试文件 | 测试范围 |
|----------|----------|
| `core/sense/test_intent_recognition_capability.py` | 意图识别能力 |
| `core/sense/test_dialogue_state.py` | 对话状态 |
| `core/sense/recognizers/test_llm_based_prompt.py` | LLM 识别器 prompt |
| `core/sense/dialogue_intent/test_multi_intent.py` | 多意图解析 |
| `core/sense/evaluators/test_evaluator_escalation.py` | 评估器升级 |
| `core/sense/evaluators/test_intent_evaluator_agent.py` | 意图评估 Agent |

#### 3.11.6 编排优化测试（`core/arrange/optimizers/`）

| 测试文件 | 测试范围 |
|----------|----------|
| `test_orchestration_optimizer_agent.py` | 编排优化 Agent |

**运行方式**:
```bash
cd 1-ARCHITECTURE
# 核心冒烟
python -m pytest dreamos-tests/ -v
# 扩展测试
python -m pytest dreamos/tests/ -v
# 节点级测试
python -m pytest dreamos/capabilities/trading/nodes/tests/ -v
```

---

## 4. 系统间依赖关系

### 4.1 内部模块依赖

```
                    ┌─────────────────────┐
                    │   shared/（共享基础）  │
                    └─────────┬───────────┘
                              │
          ┌───────────────────┼───────────────────┐
          ↓                   ↓                   ↓
   ┌─────────────┐   ┌─────────────┐   ┌─────────────┐
   │  registry/  │   │  adapters/  │   │  budget/    │
   └──────┬──────┘   └─────────────┘   └──────┬──────┘
          │                                   │
          ↓                                   ↓
   ┌───────────────────────────────────────────────┐
   │              core/ (SACG 四层 + Capability层)   │
   │  sense → arrange → compute → graph_store      │
   │  + capability/ (CapabilityRegistry + Router)  │
   └──────────────┬────────────────────────────────┘
                  ↓
           ┌─────────────┐    ┌─────────────┐
           │capabilities/│    │ evolution/  │
           │  (trading)  │    └─────────────┘
           └──────┬──────┘
                  ↓
           ┌─────────────┐
           │  apps/      │
           │  cli/       │
           └─────────────┘
```

### 4.2 外部系统依赖

| 外部系统 | 依赖方式 | 用途 |
|----------|----------|------|
| LLM API | 通过 `LLMClient` 抽象 | 意图识别、节点执行、反思决策 |
| 易经推理系统 (11) | 节点调用 + 数据交互 | BCRM 推理引擎、L4 记忆 |
| 经典指标系统 (10) | 降级 fallback | 预算耗尽时切换到零 Token 模式 |
| 通用风控 (13) | G1 节点调用 | 风险控制检查 |
| SKILL 体系 | SkillAdapter | 动态接入 SKILL 能力 |
| 产物中台 (7) | 产物读写 | 结果持久化和查询 |

### 4.3 数据流

#### 4.3.1 主执行数据流

```
用户输入 + 市场数据
    │
    ▼
┌─────────┐
│ S层     │  IntentEngine
│ 感知    │  → 规则识别 → LLM识别 → 结果融合
└────┬────┘
     │ IntentResult
     ▼
┌─────────┐
│ A层     │  GraphPlanner
│ 编排    │  → 选节点 → 分配预算 → 构建执行图
└────┬────┘
     │ ExecutionPlan + Graph
     ▼
┌─────────┐
│ C层     │  GraphExecutor
│ 执行    │  → 逐节点执行 → 反射决策 → 结果聚合
└────┬────┘
     │ ExecutionReport
     ▼
┌─────────┐
│ G层     │  GraphStore
│ 存储    │  → 检查点 → 压缩 → 历史记录
└────┬────┘
     │
     ▼
 最终结果
```

#### 4.3.2 进化数据流

```
G层历史数据
    │
    ▼
┌─────────────┐
│ Evolution   │  EvolutionEngine
│ 进化引擎     │  → 提炼教训 → 差距分析 → 优化建议
└──────┬──────┘
       │ EvolutionReport
       ▼
  Registry 更新 / 节点优化
```

---

## 5. 关键接口速查

### 5.1 内核主接口

| 接口 | 位置 | 说明 |
|------|------|------|
| `IntentEngine.recognize()` | `core/sense/intent_engine.py` | S层意图识别入口 |
| `GraphPlanner.plan()` | `core/arrange/graph_planner.py` | A层图规划入口 |
| `GraphExecutor.execute()` | `core/compute/graph_executor.py` | C层图执行入口 |
| `GraphStore.checkpoint()` | `core/graph_store/store.py` | G层检查点保存 |
| `GraphStore.record()` | `core/graph_store/store.py` | G层历史记录 |

### 5.2 Registry 接口

| 接口 | 位置 | 说明 |
|------|------|------|
| `NodeRegistry.register()` | `registry/node_registry.py` | 注册节点 |
| `NodeRegistry.get()` | `registry/node_registry.py` | 获取节点 |
| `NodeRegistry.list_nodes()` | `registry/node_registry.py` | 列出节点（可过滤） |
| `register_node` 装饰器 | `registry/decorators.py` | 装饰器方式注册 |

### 5.3 应用层接口

| 接口 | 位置 | 说明 |
|------|------|------|
| `TradingAgent.run()` | `apps/trading_agent/agent.py` | 交易Agent主入口 |
| `TradingAgent.run_cycle()` | `apps/trading_agent/agent.py` | 单周期执行 |
| `CLIApp.run()` | `cli/app.py` | CLI 主入口 |

### 5.4 适配器接口

| 接口 | 位置 | 说明 |
|------|------|------|
| `AdapterRegistry.to_node()` | `adapters/base.py` | 根据配置生成 Node |
| `BaseAdapter.can_handle()` | `adapters/base.py` | 判断是否能处理配置 |
| `BaseAdapter.to_node()` | `adapters/base.py` | 转换为 Node |

---

## 6. 配置管理

### 6.1 配置层级

```
优先级（从高到低）:
1. 代码传入参数（运行时最高优先级）
2. 环境变量（.env / export）
3. YAML 配置文件（config/nodes.yaml）
4. 默认值（代码内定义）
```

### 6.2 主要配置项

| 配置项 | 默认值 | 说明 | 位置 |
|--------|--------|------|------|
| budget_mode | "standard" | 预算模式 (lean/standard/full) | 各入口参数 |
| llm_trigger_threshold | 0.55 | 规则置信度低于此值触发LLM | `core/sense/intent_engine.py` |
| clarify_threshold | 0.35 | 置信度低于此值需要澄清 | `core/sense/intent_engine.py` |
| max_checkpoints | 50 | 最大检查点数量 | `core/graph_store/store.py` |
| max_history | 200 | 最大历史记录数 | `core/graph_store/store.py` |
| auto_compress | True | 是否自动压缩 | `core/graph_store/store.py` |
| compress_threshold | 10000 | 压缩阈值（tokens） | `core/graph_store/store.py` |
| max_retries | 2 | 节点最大重试次数 | `core/compute/graph_executor.py` |
| max_steps | 20 | 最大执行步数 | `core/compute/graph_executor.py` |

### 6.3 节点配置

**文件**: `config/nodes.yaml`

通过 YAML 配置节点元数据、依赖关系、优先级等，支持动态加载。

金融/进化硬门禁节点 `G3_promotion_gate`（chain G）调用 45 `evalctl promotion advance|rollback`（子进程，不跨域 import）。`state.extra["promotion"]` 传参：`action`（advance/rollback）、`state_path` 或 `proposal_id`、`target`、`evidence_path`、`confirmed_by`、`out_path`、`reason`/`to`（回退）。结果：rc=0 SUCCESS；缺人确认 PARKED/waiting_for_human；证据不足 PARKED/async_tool；reject/rc=4 FAILED 且 `outputs.hard_gate_blocked=true`。`GraphExecutor` 对该标记在反射前直接 `stop_reason=error` 终止，禁止跳过；`GATE_NODES` 已包含该节点（额外检查点 + tripwire 评估）。规划侧新增 `EVOLUTION_PROMOTION` 标准链（`core/arrange/types.py`，仅含该节点）：显式传 `recommended_chain="EVOLUTION_PROMOTION"` 即可由 `GraphPlanner` 构图，不改变 A/C/F/G 既有链路；意图识别自动路由待接。

### 6.4 意图路由配置

**文件**: `config/intent_routing.yaml`

配置意图到链路/节点集合的路由规则，支持场景条件分支。

---

## 7. 部署与运行

### 7.1 运行模式

| 模式 | 入口 | 说明 |
|------|------|------|
| Python 包 | `import dreamos` | 作为库嵌入其他系统 |
| CLI | `python -m dreamos.cli` | 命令行交互 |
| REPL | `dreamos repl` | 交互式会话 |
| API Server | `apps/api_server.py` | HTTP API 服务 |
| Trading Agent | `apps/trading_agent/agent.py` | 交易Agent应用 |
| launchd | `com.dreambuddy.dreamos.plist` | macOS 后台服务 |

### 7.2 快速开始

```python
# 1. 作为库使用
from dreamos.apps.trading_agent import TradingAgent

agent = TradingAgent(budget_mode="standard")
result = agent.run(
    user_input="BTC 现在怎么看？",
    market_data={"price": 65000, "rsi14": 45},
)
print(result["action"], result["confidence"])
```

```bash
# 2. CLI 方式
cd 1-ARCHITECTURE
python -m dreamos.cli repl
```

### 7.3 launchd 部署

**配置文件**: `com.dreambuddy.dreamos.plist`

```bash
# 安装
launchctl load com.dreambuddy.dreamos.plist

# 启动
launchctl start com.dreambuddy.dreamos

# 查看状态
launchctl list | grep dreambuddy
```

### 7.4 日志与状态

| 类型 | 位置 |
|------|------|
| 调度器日志 | `logs/scheduler.log` + `logs/scheduler.lock` |
| launchd 服务日志 | `logs/dreamos_launchd.log` |
| SACG 执行结果 | `logs/sacg_result_*.json` |
| 调度历史 | `cli/scheduler_data/scheduler_history.json` |
| G层历史 | GraphStore 内存 / 可配置持久化目录 |
| 检查点持久化 | `data/graph_store/ckpt_*.json` |
| 认知经验沉淀 | `data/cognitive_lessons.json` |
| 调度产物 | `scheduler_data/artifacts/{briefing,chart,report,insight_card,mood_board,bull_bear_debate}/` |
| 自动化报告 | `data/automation_reports/`（脚本 + 产物） |

---

## 8. 性能基准

### 8.1 单周期性能估算

| 预算模式 | 预估Token消耗 | 预估耗时 | 说明 |
|----------|--------------|----------|------|
| lean（纯规则） | ~500 | ~1s | 规则识别 + 最小节点集 |
| standard | ~4,000-6,000 | ~10-30s | 标准链路 + 部分LLM节点 |
| full | ~8,000-10,000 | ~30-60s | 全链路 + 全部LLM节点 |

### 8.2 可扩展性

| 维度 | 扩展方式 |
|------|----------|
| 新增节点 | 继承 BaseNode → 放入 capabilities/<domain>/nodes/ → 自动注册 |
| 新增适配器 | 继承 BaseAdapter → 注册到 AdapterRegistry |
| 新增意图 | 调用 `register_intent_type()` |
| 新增应用 | 组合 SACG 四层 + 自定义节点集 |

---

## 9. 技术债务索引

| ID | 描述 | 优先级 | 影响范围 |
|----|------|--------|----------|
| D01 | 节点实现多为骨架，缺少完整业务逻辑 | P0 | capabilities/trading/nodes/ 全部30+节点 |
| D02 | 缺少完整的端到端集成测试 | P1 | 测试体系 |
| D03 | G层持久化存储未完全实现（内存为主） | P1 | graph_store/ |
| D04 | 进化引擎沙箱验证未接入真实回测（简化版） | P1 | evolution/engine.py _sandbox_validate |
| D05 | 缺少生产级监控和告警 | P2 | 运维体系 |
| D06 | API Server 实现不完整 | P2 | apps/api_server.py |
| D07 | 多租户/多会话隔离未实现 | P3 | 架构层 |
| D08 | 文档与实际代码实现存在偏差 | P1 | 文档体系 |
| D09 | 编排优化策略单一（仅切换到c_g_chain） | P2 | evolution/engine.py |
| D10 | ✅ 已解决：场景回测器已完整实现（数据加载→滑窗→场景分类→5模式节点链执行→模拟交易→评分→写入记忆），由 `evolution/engine.py` `_sandbox_validate` 和 `dreamos_backtester.py` 实际调用 | - | core/memory/scenario_backtester.py |

---

## 10. 快速导航

### 10.1 按系统角色

| 你想... | 直接去 |
|---------|--------|
| 理解整体架构 | §1 系统概览 + §2 目录结构 |
| 理解操作系统 vs 交易系统 | §1.1 系统定位（双重身份） |
| 开发新节点 | §3.2 Registry + §3.4 节点体系 |
| 接入新能力域 | §3.3 适配器框架 + §3.6 能力域设计 |
| 开发新应用 | §3.7 应用层 |
| 理解执行流程 | §3.1 SACG四层内核 |
| 自动交易系统 | §3.7.2 自动化工具 + §3.7.3 调度器 |
| 场景分类与编排 | §3.1.1 S层 + §3.1.2 A层编排记忆 |
| 进化优化 | §3.5 自我进化引擎 |
| 部署运维 | §7 部署与运行 |
| 排查问题 | §5 关键接口速查 + §6 配置管理 |

### 10.2 按文件入口

| 找什么 | 去哪里 |
|--------|--------|
| OS内核入口 | `dreamos/__init__.py` |
| S层入口 | `core/sense/intent_engine.py` |
| 36场景分类 | `core/sense/scenario_classifier.py` |
| 能力路由器 | `core/sense/capability_router.py` |
| 对话意图子系统 | `core/sense/dialogue_intent/classifier.py` |
| 意图评估Agent | `core/sense/evaluators/intent_evaluator_agent.py` |
| A层入口 | `core/arrange/graph_planner.py` |
| 编排优化Agent | `core/arrange/optimizers/orchestration_optimizer_agent.py` |
| 编排记忆表 | `core/memory/orchestration_memory.py` |
| 评估记忆 | `core/memory/evaluation_memory.py` |
| C层入口 | `core/compute/graph_executor.py` |
| Hermes反射器 | `core/compute/hermes_reflector.py` |
| 健康检查器 | `core/compute/health_checker.py` |
| 熔断器 | `core/compute/circuit_breaker.py` |
| 自动Bug修复 | `core/compute/auto_bugfix.py` |
| G层入口 | `core/graph_store/store.py` |
| 能力域注册表 | `core/capability/registry.py` |
| 产物存储 | `core/artifact/store.py` |
| 动态评估器 | `core/scheduler/dynamic_evaluator.py` |
| 执行反馈收集 | `core/memory/execution_feedback.py` |
| 进化引擎 | `evolution/engine.py` |
| 洗盘案例库 | `evolution/washout_case_library.py` |
| 拉盘砸盘案例库 | `evolution/pump_dump_reversal_case_library.py` |
| 节点列表 | `capabilities/trading/nodes/__init__.py` |
| 经典管线C0-C8 | `capabilities/trading/nodes/c0_env_scan.py` ~ `c8_perf_attribution.py` |
| 能力域入口 | `capabilities/trading/__init__.py` |
| **交易分析评估器** | `capabilities/trading/evaluator.py` |
| 币种筛选器 | `capabilities/trading/coin_selector.py` |
| 信号路由器 | `capabilities/trading/signal_router.py` |
| 编排器v2 | `capabilities/trading/orchestrator_v2.py` |
| 入场策略子包 | `capabilities/trading/entry_strategy/` |
| 出场策略子包 | `capabilities/trading/exit_strategy/` |
| 评估器子包 | `capabilities/trading/evaluators/` |
| 观察子包 | `capabilities/trading/observation/` |
| 应用入口 | `apps/trading_agent/agent.py` |
| 自动交易器 | `capabilities/trading/execution/auto_trader.py` |
| 回测引擎 | `capabilities/trading/backtest/engine.py` |
| Backtrader适配器 | `capabilities/trading/backtest/backtrader_adapter.py` |
| 调度器 | `cli/scheduler.py` |
| 全量调度器 | `cli/dreamos_full_scheduler.py` |
| DreamOS回测器 | `cli/dreamos_backtester.py` |
| 每日简报 | `cli/daily_briefing.py` |
| 情绪面板 | `cli/mood_board.py` |
| CLI入口 | `cli/app.py` |
| 意图路由配置 | `config/intent_routing.yaml` |
| 检查点持久化 | `data/graph_store/` |
| 调度产物 | `scheduler_data/artifacts/` |
| 核心测试入口 | `dreamos-tests/test_smoke.py` |
| 扩展测试入口 | `tests/conftest.py` |
| 节点级测试 | `capabilities/trading/nodes/tests/` |

---

## 11. 变更日志

| 版本 | 日期 | 变更内容 |
|------|------|----------|
| v2.6 | 2026-10-11 | **全量目录扫描补全**：移除 v2.5 漂移告警占位符，基于 `find`/Glob 实际扫描结果全量补全索引。新增内容：(1) `core/compute/` 9 个执行增强模块（trace_replay/param_optimizer/hermes_reflector/health_checker/circuit_breaker/doc_sync_trigger/case_ingest_gate/auto_bugfix/canary_registry）；(2) `evolution/` 洗盘/拉盘砸盘案例库 9 文件 + exploration_policy；(3) 新目录 `core/artifact/`、`core/capability/`、`core/scheduler/`、`core/sense/{dialogue_intent,evaluators}/`、`core/arrange/optimizers/`、`capabilities/trading/{entry_strategy,exit_strategy,evaluators,observation,reports}/`、`data/`、`logs/`、`scheduler_data/`、`tests/`、`docs/proposals/`；(4) C 系列经典管线节点 C0-C8 + BDSM/BCRM2/CMartinV15/subsystem_adapter 扩展节点；(5) 21 个交易能力域根级模块；(6) 新增 §3.10（根级模块与子包）、§3.11（六类测试体系）、§6.4（意图路由配置）、§7.4（日志/产物位置）；(7) §10.2 文件入口从 18 条扩充到 49 条；(8) §3.9 共享组件补 capability.py/event_writer.py。版本 v2.5.0→v2.6.0。 |
| v2.5 | 2026-10-11 | 添加索引漂移告警占位符（临时止损措施），标记 v2.4 基线后未登记的新增模块，等待全量补全 |
| v2.4 | 2026-07-21 | **交易分析评估器（核心新增）**：新增 `TradingAnalysisEvaluator` 实现亏损原因分析（10类）、模块能力评估（5维）、模块回测、编排推荐；EvolutionEngine 整合评估器，新增 `analyze_trades()` / `evaluate_module_capabilities()` / `recommend_orchestration()` 方法；更新技术文档明确"分析评估→模块回测→节点编排"核心理念 |
| v2.3 | 2026-07-21 | **物理分离，逻辑集成**：交易节点从 `nodes/` 迁移到 `capabilities/trading/nodes/`；新增 CapabilityRegistry + CapabilityRouter 内核组件；AutoTrader 和回测引擎迁移到 `capabilities/trading/execution/` 和 `backtest/`；更新所有文档路径和依赖关系图；旧 `nodes/` 保留为向后兼容层 |
| v2.2 | 2026-07-21 | 完善系统定位：明确操作系统内核 vs 交易系统的双重身份；引入能力域层概念；更新系统边界为三层边界模型；明确内核层/交易能力域/应用层的职责边界；更新目录结构注释 |
| v2.1 | 2026-07-15 | 新增 36 场景分类系统、编排记忆表与四级降级、执行反馈收集器、进化引擎编排优化机制、自动交易器（AutoTrader）完整链路、DreamOSScheduler 调度器与默认配置、更新技术债务索引、补充快速导航入口 |
| v2.0 | 2026-07-14 | 新建完整系统级工程索引，覆盖 SACG 四层、Registry、适配器、节点体系、进化引擎、应用层、CLI、预算管理、测试体系 |
