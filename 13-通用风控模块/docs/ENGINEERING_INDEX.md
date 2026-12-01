# 通用风控引擎 — 工程索引

> **版本**: v1.5.0 | **更新日期**: 2026-12-01 | **代码基线**: `78e03b6473`
> **关联**: [TECHNICAL_DESIGN.md](./TECHNICAL_DESIGN.md) · [API_SPEC.md](./API_SPEC.md) · [CHANGELOG.md](./CHANGELOG.md)

## 1. 模块定位

**模块名称**: 13-通用风控模块
**英文代号**: risk-engine
**核心职责**: 为所有交易模块提供统一的风控能力
**设计模式**: SDK 式集成，低侵入性

### 1.1 模块边界

**在交易系统中的位置：

```
交易策略层
    ↑
    通用风控引擎（本模块）
    ↑
    交易所 / 经典指标系统 / 三屏趋势 / 马丁策略 / 易经推理
    ↑
    交易所 API / 行情数据
```

---

## 2. 目录地图

```
13-通用风控模块/
├── core/                    # 核心引擎（9个模块，1500+ 行代码）
│   ├── engine.py           # RiskEngine 统一入口
│   ├── context.py          # 风控上下文与数据结构
│   ├── registry.py         # 规则注册表
│   ├── pre_trade_gate.py   # 事前门禁层
│   ├── position_sizer.py   # 仓位管理层
│   ├── exit_engine.py      # 事后离场层
│   ├── l1_assessor.py      # L1 价值-风险评估（v1.1新增）
│   ├── ml_model.py         # ML 风控模型集成（v1.1新增）
│   └── alert.py            # 飞书告警通知（v1.1新增）
├── rules/                   # 风控规则集（可插拔）
│   ├── gate_rules.py       # 7 条门禁规则
│   ├── position_rules.py   # 3 条仓位规则
│   └── exit_rules.py       # 7 条离场规则
├── scripts/                 # 运维/观察脚本
│   └── exit_shadow_runner.py  # 离场影子模式（只观察不下单）
├── docs/                    # 技术文档
│   ├── TECHNICAL_DESIGN.md  # 技术设计文档
│   ├── ENGINEERING_INDEX.md # 工程索引（本文件）
│   └── API_SPEC.md        # API 规格
├── tests/                   # 单元测试
│   ├── test_risk_engine.py # 24 个测试用例（核心引擎）
│   ├── test_exit_rules_semantics.py # 11 个测试用例（离场规则语义回归）
│   ├── test_exit_shadow_runner.py   # 3 个测试用例（影子模式）
│   └── test_l1_ml_alert.py # 27 个测试用例（L1/ML/告警）
├── README.md
└── __init__.py
```

---

## 3. 文件清单与职责

### 3.1 核心引擎层 (core/)

| 文件 | 职责 | 核心类/函数 | 行数 |
|---|---|---|---|
| engine.py | 统一入口，整合三层风控+L1+ML+告警 | RiskEngine | ~380 |
| context.py | 数据结构、上下文状态管理 | RiskContext, PositionState, Signal, ReasonCode, ExitResult | ~300 |
| registry.py | 规则注册、排序、执行 | RuleRegistry, RuleInfo, RuleCategory | ~150 |
| pre_trade_gate.py | 事前门禁层，按优先级执行门禁规则 | PreTradeGate | ~80 |
| position_sizer.py | 仓位管理层，风险预算驱动仓位计算 | PositionSizer | ~120 |
| exit_engine.py | 事后离场层，四层离场决策 | ExitEngine | ~100 |
| l1_assessor.py | L1价值-风险评估（hold_risk/MRD/L2滞回） | L1ValueRiskAssessor, ExitFeatureSet, L2HysteresisState | ~350 |
| ml_model.py | ML风控模型集成（xgb/sklearn/committee） | MLRiskModel, CommitteeModel, MLModelRegistry | ~250 |
| alert.py | 飞书告警通知（webhook/openapi/file） | RiskAlertNotifier, AlertEvent, AlertLevel | ~300 |

### 3.2 规则层 (rules/)

| 文件 | 规则数量 | 类别 |
|---|---|---|
| gate_rules.py | 7 | 门禁规则 |
| position_rules.py | 3 | 仓位规则 |
| exit_rules.py | 7 | 离场规则 |

### 3.2.1 脚本层 (scripts/)

| 文件 | 用途 | 安全边界 |
|---|---|---|
| exit_shadow_runner.py | 离场影子模式：读取 22 域持仓 → 13 域 ExitEngine 决策 → 写审计 | 只读账本、绝不下单、不写生产状态 |
| refresh_regime_cache.py | 离线刷新 54 域 L1（T13 Hurst + D-E15 ADX）→ `artifacts/regime_cache.json`（原子写、单 symbol fail-open） | 只写缓存文件、不触碰生产表/生效配置 |
| optimize_exit_params.py | 按 regime 搜索离场参数（chandelier / 止损 / 跟踪），trial 级 checkpoint 续跑 + `--detach`；输出建议 JSON（`applied:false`） | 只读 K 线、只写 artifacts；**绝不写 param_center 生效配置** |
| exit_gate_backtest.py | walk-forward 门禁回测（13 域 vs OCO，逐笔 regime 感知 + 不跨笔复利），输出 AC-7 门禁 JSON | 只读 K 线、只写 artifacts；绝不下单 |

### 3.3 测试层 (tests/)

| 文件 | 测试类 | 测试数 |
|---|---|---|
| test_risk_engine.py | TestRiskContext, TestRuleRegistry, TestRiskEngine, TestPositionState | 24 |
| test_l1_ml_alert.py | TestL1Assessor, TestMLModel, TestAlertNotifier, TestEngineIntegration | 27 |
| test_regime_adapter.py | 映射 / 缓存 / fail-open | 14 |
| test_exit_regime_config.py | merge / engine regime / RiskEngine 转发 / fail-open | 10 |
| test_chandelier_trailing.py | 多空滚动极值 / 单调性 / 保本 guard / fail-open | 7 |
| test_regime_time_exemption.py | 趋势豁免 / chop 收紧 / P0 不受影响 | 5 |
| test_exit_rules_semantics.py | 既有离场语义回归 | 11 |
| test_exit_shadow_runner.py | 影子 runner 决策/持久化 | 3 |
| test_gate_factory.py | 门禁工厂 | 10 |
| test_risk_capital_import.py | 资金导入 | 4 |
| test_refresh_regime_cache.py | 缓存构建 / 原子写 / fail-open | 4 |
| test_optimize_exit_params.py | 搜索空间 / 采样确定性 / 评估 / 续跑 / 无 param_center 副作用 | 14 |
| test_exit_gate_backtest.py | 分折 / OCO / 稳定性 / regime 感知门禁 / fail-closed | 11 |

---

## 4. 依赖关系

### 4.1 内部依赖

```
RiskEngine (engine.py)
    ├── RiskContext (context.py)
    ├── RuleRegistry (registry.py)
    ├── PreTradeGate (pre_trade_gate.py)
    ├── PositionSizer (position_sizer.py)
    ├── ExitEngine (exit_engine.py)
    ├── L1ValueRiskAssessor (l1_assessor.py)    [v1.1]
    ├── MLModelRegistry (ml_model.py)           [v1.1]
    └── RiskAlertNotifier (alert.py)            [v1.1]
           ↓
    rules/ (注册时注入)
```

### 4.2 外部依赖

- **标准库**: dataclasses, enum, typing, datetime
- **无第三方依赖** — 纯 Python 实现，零外部依赖

### 4.3 当前离场消费关系（2026-12-01 复核）

| 调用方 | 13 域入口 | 当前消费方式 |
|---|---|---|
| 13 `scripts/exit_shadow_runner.py` | `ExitEngine.check()` | 只读 22 账本；影子状态与审计，绝不下单 |
| 22 `exit_authority.py` | `RiskEngine.check_exit(exit_regime=...)` | CLOSE 全平、REDUCE 按 `reduce_frac` 部分平仓，均 reduce-only；REDUCE 按规则信号状态位去重；部署清单为 live 60s |
| 14 V15 `check_take_profit` | 独立 `ExitEngine.check()` | 默认影子；显式 live 开关 + 无 kill 时仅 CLOSE 调 V15 既有全平 |
| 23 现有离场循环 | 未收口到上述唯一入口 | 仍有独立 `EvolutionExitEngine`，不能据此宣称全仓物理收口已完成 |

**安全与验证锚点：**
- 22 默认代码开关关闭，但 systemd 清单显式 `EXIT_AUTHORITY_ENABLED=1`；kill 文件为 `22-执行引擎中心/runtime/EXIT_AUTHORITY_KILL`。
- `max_loss_stop` 盈利方向缺陷已在工作区修复，P3-only 聚合缺陷已由 `868b06e38b` 修复；两者均有 22 真实引擎假 Gateway 集成回归，详见 [TECHNICAL_DESIGN.md](./TECHNICAL_DESIGN.md)「修复状态与剩余限制」。
- 22 执行 CLOSE/REDUCE，14 的 13 结果钩子仅执行 CLOSE；RAISE_TP 尚未形成统一实盘执行契约。
- 本地验收：13 域 151/151、22 域 17/17、14 域 12/12；证据见 `acceptance_bundles/20261201_fix_13_exit_direction_p3/`。
- 云端验收：`2879055742` 已于 2026-12-01 23:45 CST 部署并重启；2 轮摘要、盈利误最大亏损 CLOSE=0、错误=0，服务 active。

---

## 5. 核心接口速查

### 5.1 RiskEngine 主要方法

| 方法 | 说明 | 返回值 |
|---|---|---|
| register_default_rules() | 注册所有默认规则 | - |
| pre_trade_check(signal, context) | 事前风控检查 | RiskCheckResult |
| calculate_position(signal, context, modifier) | 仓位计算 | PositionSizeResult |
| check_exit(position, market, context, extra, exit_regime) | 离场决策（按 regime 加载参数集） | ExitResult |
| full_pre_trade(signal, context) | 完整事前流程（门禁+仓位） | dict |
| assess_value_risk(position, features, l1_mode) | L1价值-风险评估 | L1AssessmentResult |
| load_ml_model(name, meta_path) | 加载ML模型 | bool |
| load_ml_committee(name, members) | 加载Committee模型 | bool |
| ml_predict(model_name, features) | ML模型预测 | ModelPrediction |
| alert(event) | 发送告警 | bool |
| get_alert_history(limit) | 获取告警历史 | list |
| register_rule(name, category, handler) | 注册自定义规则 | - |
| enable_rule(name) / disable_rule(name) | 启用/禁用规则 | bool |
| list_rules() | 列出所有规则 | dict |
| get_status(context) | 获取风控状态概览 | dict |

### 5.2 规则总数

| 类别 | 规则数 | 默认启用 |
|---|---|---|
| 门禁规则 (GATE) | 7 | 是 |
| 仓位规则 (POSITION) | 3 | 是 |
| 离场规则 (EXIT) | 7 | 是 |
| **总计** | **17** | - |

---

## 6. 配置参考

### 6.1 核心配置项

```python
{
    "gate": {
        "daily_drawdown_circuit_breaker": {"max_daily_drawdown_pct": 0.10},
        "leverage_cap_check": {"max_leverage": 10.0},
        "concurrent_position_limit": {"max_concurrent_positions": 5},
        "consecutive_losses_limit": {"max_consecutive_losses": 5},
        "confidence_minimum": {"confidence_hard_min": 0.2, "confidence_soft_min": 0.4},
        "drawdown_warning_degrade": {"drawdown_warn_1": 0.05, "drawdown_warn_2": 0.08},
    },
    "position": {
        "risk_per_trade_pct": 0.02,
        "max_risk_per_trade_pct": 0.05,
        "max_position_pct": 0.25,
        "default_stop_pct": 0.03,
    },
    "exit": {
        "max_loss_stop": {"max_loss_margin_pct": 0.5},
        "stop_loss_barrier": {"stop_method": "pct", "stop_loss_pct": 0.03},
        "take_profit_barrier": {"tp_method": "rr", "rr_ratio": 2.0, "stop_method": "pct"},
        "trailing_stop": {"trailing_arm_pct": 0.03, "trailing_pct": 0.02},
    }
}
```

---

## 7. 测试覆盖

| 测试类 | 测试用例数 | 覆盖范围 |
|---|---|---|
| TestRiskContext | 4 | 上下文基本功能、回撤计算、连续亏损、日度重置 |
| TestRuleRegistry | 4 | 注册获取、优先级排序、启用禁用、装饰器注册 |
| TestRiskEngine | 14 | 初始化、门禁通过/熔断/降级/连续亏损、仓位计算/调整、离场持有/止损/止盈/最大亏损、完整流程、规则列表、状态查询 |
| TestPositionState | 2 | 有效盈亏、多空判断 |
| TestExitRulesSemantics | 11 | trailing 长短/ATR 自维护激活与触发、max_loss 保证金/价格双口径、RR 与止损口径一致、P1 不入执行链 |
| TestL1Assessor | 10 | hold_risk基础/高回撤、MRD方向性/调整、ML调整、L2动作持有/平仓、滞回状态、风险预算、Regime偏移 |
| TestMLModel | 6 | 不存在文件加载、空模型预测、空Committee、注册表、注册表预测、metaJSON加载 |
| TestAlertNotifier | 7 | 事件创建、卡片构建、文本构建、告警发送、级别过滤、便捷方法、限频 |
| TestEngineIntegration | 4 | L1评估器集成、ML模型管理、告警集成、增强状态概览 |

**总测试数**: 51 (24 核心 + 27 增强)
**测试通过率**: 100%

---

## 8. 开发路线图

### Phase 1: 核心框架 ✅
- [x] 三层架构设计与实现
- [x] 规则注册表机制
- [x] 风控上下文与数据结构
- [x] 17条默认风控规则
- [x] 单元测试（24个用例）
- [x] 技术设计文档

### Phase 2: 深化与扩展 ✅
- [x] L1价值-风险评估（hold_risk 10维加权 + MRD + 风险预算 + L2滞回）
- [x] ML风控模型集成（xgb/sklearn/committee）
- [x] 风控事件告警（飞书Webhook/OpenAPI/文件日志）
- [ ] 马丁加仓策略规则
- [ ] 周线反转检测
- [ ] 风控状态持久化

### Phase 3: 系统对接
- [ ] 马丁策略对接
- [ ] 三屏趋势系统对接
- [ ] 经典指标系统对接
- [ ] 易经推理系统对接

### Phase 4: 高级特性
- [ ] ML 模型训练流水线
- [ ] 多账户统一风控
- [ ] 风控回测验证
- [ ] 风控可视化仪表盘
