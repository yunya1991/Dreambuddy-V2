# 变更日志 — 通用风控引擎

> **定位**：记录每次变更的原因、内容、影响范围、验证方式与回滚策略
> **格式**：[版本] - 日期 → 变更类型（新增/修改/修复/删除）
> **版本**: v1.5.0 | **更新日期**: 2026-12-01 | **复核基线**: `78e03b6473`

---

## [离场自动训练闭环] - 2026-12-02

> **变更类型**: 新增离线训练/回放/快照生命周期 + 22 只读 provider 接线 + TDD 验收
> **范围**: 本地工作区与合成/临时目录验证；未 commit、未部署、未写生产账本、未提交真实订单。

### 新增

- `core/exit_replay.py`：只读账本 FIFO 回合重建，保留入场 lot 策略归属、时点 regime、多空 CLOSE/REDUCE、双边费用与规则 latch；censored 回合不进入门禁。OCO 基线使用 high/low 触发价，同 bar 双触发保守先止损。
- `core/exit_optimization.py`：13 域内部 `bayes_opt` 搜索，固定 seed、trial checkpoint/resume、code/data/space 隔离；严格 4 折扩张窗 walk-forward 与现役/OCO/Calmar/DD 数值门禁，不接受历史豁免。
- `core/exit_snapshots.py`：内容寻址不可变快照、P0 哈希校验、独立原子状态指针、24h+10 独立闭合回合自动晋升、60 秒只读 provider、EWMA 衰减回滚与 kill 优先。
- `scripts/exit_training_pipeline.py`：串联只读账本、历史 regime、真实引擎回放、贝叶斯训练、WF 与 shadow；22 `ExitAuthority` 从唯一开放 lot 解析策略并消费 active 快照，热路径不训练、不依赖 11 域。

### 修复与验证

- 修复趋势搜索的 `take_profit_pct` 未同步选择 `tp_method="pct"`，导致参数实际仍按 RR 口径执行的问题；先取得 RED（`KeyError: tp_method`），最小修复后 synthetic E2E 转绿。
- 合成闭环：70 样本、4 折 OOS、候选 56 个闭合评估，净收益 9.79%，优于现役 0.799% 与 OCO 2.797%；自动晋升后按衰减样本精确回滚 `previous_good`。
- 13 域完整 `tests/` exit=0；22 域 `test_exit_authority.py` 20/20 exit=0。22 全量仍有 4 个既有无关失败（11 导出别名、ledger janitor、缺失 smart-order-splitting SPEC、Gateway tee 限价），本次未修改这些模块。
- 五维证据包：`acceptance_bundles/20261202_exit_auto_training_loop/`。

---

## [TDD 修复复核] - 2026-12-01

> **变更类型**: 缺陷修复 + 集成回归 + 五维验收
> **范围**: 13 域盈亏方向；P3 聚合与 22 消费链验证。P3 修复由 `868b06e38b` 已提交，盈亏方向修复在当前工作区。

### 修复

- **盈利误触发最大亏损**：`max_loss_stop` 的保证金与旧价格口径均由 `abs(pnl)` 改为 `max(0, -pnl)`；零盈亏和盈利不再触发，真实亏损阈值行为保持不变。未配置阈值时增加“保证金 50% → 价格 20%”双兜底，并有两项深亏回归。
- **P3-only 被 HOLD 吞掉**：当前 HEAD 已有修复——HOLD 视为最低优先，任何非 HOLD 均可替换初始结果；新增 22 真实引擎 + 假 Gateway 测试，验证 trailing `CLOSE(p3)` 确实进入执行意图。
- **22 REDUCE 现状对齐**：22 已支持按 `reduce_frac` 部分平仓，并以 `rule_name` 信号状态位去重；14 的 13 结果钩子仍仅执行 CLOSE。

### TDD 与验收

- RED：13 新增 2 个方向单测、22 新增 1 个盈利集成测试，修复前均按预期失败；22 的 P3 集成测试验证已有修复通过。
- GREEN：13 `test_exit_rules_semantics.py` 15/15（含默认双兜底两项）、P3 3/3、核心引擎 24/24、22 17/17。
- 全量回归：13 **151/151**、22 **17/17**、14 **12/12**，全部 exit=0。
- 原症状复测：盈利 20%/3x 时 `closed=0`、审计为正常 `take_profit_barrier / REDUCE`；P3 场景审计为 `CLOSE(p3)` 且假网关收到 reduce-only CLOSE。
- 四文件证据包：[acceptance_report.md](../../acceptance_bundles/20261201_fix_13_exit_direction_p3/acceptance_report.md)、`repro_after.log`、`test.log`、`fix.diff`。

### 状态边界

- 本地五维验收通过；随后已按 GitHub → 云端 ff-only 部署 `ab8503c555` + `2879055742`。
- **云端验收**：2026-12-01 23:45 CST 重启 `dreambuddy-exit-authority.service`，PID `2141710`；云端 13 定向 18 项、22 集成 17 项通过，重启后 2 轮摘要/8 条决策，盈利误最大亏损 CLOSE=0、失败=0、错误=0，journal 无错误。
- 最新真实一轮 4 仓全部 HOLD，未触发 P3 真实订单；P3 执行能力由云端假 Gateway 集成回归验证。
- 历史回测模拟器仍不执行 REDUCE，该独立验证缺陷未被本次修复掩盖，仍需另行补齐并重跑。

---

## [文档对齐] - 2026-12-01

> 本节保留缺陷修复前的复核快照；两个 P0 的后续状态与 22 REDUCE 能力以上方「TDD 修复复核」为准。

> **变更类型**: 文档修正 + 风险登记（不改变代码行为）

### 修正

- 废止“13 域离场仅有影子消费者、14 域不驱动平仓”的过时描述。
- 登记当前真实接线：
  - `22-执行引擎中心/exit_authority.py` 已调用 13 域 `RiskEngine.check_exit`，仅 `CLOSE` 经 22 Gateway 提交 reduce-only 全平；
  - `deploy/systemd/dreambuddy-exit-authority.service` 配置 `EXIT_AUTHORITY_ENABLED=1`、`--live`、`--interval 60`；该清单证明部署配置具备实盘能力，本次未重新查询云端运行态；
  - 14 域 V15 默认影子，同时已有 `V15_EXIT_LIVE_ENABLED` + kill 文件控制的 `CLOSE` 实盘钩子。
- 明确 22/14 当前均不执行 13 的 `REDUCE` / `RAISE_TP`；影子 runner 仍只审计。

### 当时新发现（后续修复状态见上）

- **P0**：`max_loss_stop` 对盈亏取绝对值，盈利仓可能以“最大亏损”原因触发 `CLOSE`。
- **P0**：`ExitEngine.best_result` 以 P3 初始化且只接受严格更高优先级，单独触发的 P3 trailing `CLOSE` 最终返回 `HOLD`。
- **验证口径**：`optimize_exit_params.simulate_trades` 只执行 `CLOSE`，不执行 `REDUCE`；OCO 基线也是收盘价触发的简化模拟。既有结果不得作为 Chandelier、分批止盈或实盘安全性的验收证据。

### 复核证据

- 13 域 144 项现有测试通过；22 域 `test_exit_authority.py` 9 项通过；14 域 `test_v15_exit_shadow.py` 12 项通过。
- 使用真实 13 引擎 + 22 `ExitAuthority` + 伪持仓/假网关复现：
  - 价格盈利 20%、杠杆 3 时，返回“保证金亏损 60%”并提交一次平仓意图；
  - 仅 P3 跟踪条件满足时，`decisions=1` 但订单数为 0。
- 复现只写 `/tmp`，未连接交易所、未下真实订单。

---

## [v1.5.0] - 2026-12-01

### 离场参数优化 + 门禁回测 + v15 影子接入

#### 新增

- **离场参数优化管线**（`scripts/optimize_exit_params.py`）：按 regime 搜索参数——trend 搜 `chandelier_N[10,30]` / `chandelier_k[1.5,4.0]` / `trailing_arm_pct[1%,5%]` / `stop_loss_pct[4%,12%]`，chop 搜 `trailing_pct[1%,3%]` / `trailing_arm_pct[1%,4%]`；`seed×1_000_003+trial` 确定性采样；复用 `ExitEngine` 逐 bar 模拟；trial 级 checkpoint 原子增量写盘 + 按 `symbol/regime/seed/口径` 校验续跑；`--detach` 脱会话。**输出建议 JSON 且 `applied:false`，绝不写 param_center 生效配置**。
- **门禁回测**（`scripts/exit_gate_backtest.py`）：walk-forward 分折，13 域 vs OCO 基线（1.5% SL / 3% TP）；**逐笔开仓前 200 根尾窗因果判定 regime**（trend 用 trend 参数、否则 chop）；**不跨笔复利**回撤口径；输出 AC-7 门禁 JSON（`trend_avg_pnl_nonneg` / `drawdown_ok` / `not_worse_than_oco` / `fold_stability_ok`）。
- **regime 缓存离线刷新**（`scripts/refresh_regime_cache.py`）：54 域 L1（T13 Hurst + D-E15 ADX）→ `artifacts/regime_cache.json`，原子写、单 symbol fail-open。
- **v15 影子接入**（14 域 `core/v15_trader.py`）：`_shadow_check_exit` 使用**独立** ExitEngine（含 trend/chop 覆盖层）在 `check_take_profit` 内只读评估，写 `shadow_*` 观察字段；**绝不触发真实平仓/减仓**，异常 fail-open。

#### 验证

- 13 域 `tests/` 全部 **13 个文件**退出码 0；`test_optimize_exit_params`(14) + `test_exit_gate_backtest`(11) + `test_refresh_regime_cache`(4) 全绿。
- 门禁复测（BTC/ETH/SOL，trend+chop 最优参数）：`trend_avg_pnl_nonneg` 与 `not_worse_than_oco` 三标的**全部通过**（trend avg +2.23%/+3.73%/+1.75%）。

#### 已知限制与决策

- 门禁 `drawdown_ok`（DD 56.5%/38.9%/64.4% > 35%）与折稳定性（2/1/2 < 3）**未达标**。
- **用户决策（2026-12-01）**：因 OCO 止盈止损兜底，接受当前 DD/稳定性结果，继续推进灰度；上线必须具备一键回退（Task 10）。

---

## [v1.4.0] - 2026-12-01

### 离场统一收口：regime 分支 + Chandelier + 趋势豁免 + 16 域弃用

#### 新增

- **regime 离场参数加载**（AC-2/3）：`core/exit_engine` 新增 `merge_regime_config` / `resolve_regime_config`，`RiskEngine.check_exit` 增加 `exit_regime` 入参，按 `exit_regimes.<regime>` 深合并覆盖层加载参数、不污染基础配置；缺省/未知 fail-open 回退默认。配套 `tests/test_exit_regime_config.py` 10 项。
- **54 域 L1 → 离散 regime 适配器**（AC-1）：`core/regime_adapter` 将 T13 Hurst + D-E15 ADX 映射为 `trend`/`chop`/`default`，热路径走 `artifacts/regime_cache.json` 缓存（TTL 1h）、fail-open 降级 `default`，模块级不 import 54 域。配套 `tests/test_regime_adapter.py` 14 项。
- **Chandelier 滚动极值追踪止损**（AC-4）：`trailing_stop` 新增 `trailing_method="chandelier"`，追踪价 = N 期滚动最高/最低 ∓ k×ATR，保持单调性 + 保本 guard；窗口优先 `extra["highs"]/["lows"]`，否则自维护 `position.metadata["_px_window"]`，数据不足 fail-open。影子 runner 持久化窗口并按 symbol 透传 `exit_regime`。配套 `tests/test_chandelier_trailing.py` 7 项。
- **趋势期豁免时间类离场**（AC-5）：trend 覆盖层放宽 `max_hold_time` / `time_barrier` 到 365 天，chop/default 保持收紧；纯配置驱动不硬编码，P0 损失类离场不受影响。配套 `tests/test_regime_time_exemption.py` 5 项。

#### 弃用

- 16 域 `technical_exit_adapter` / `a9_exit_decision` / `trailing_stop` 标记弃用，离场决策统一收口 13 域（SSoT）；文件与 `run_trailing_stop_runner.sh` 路径保留不变（云端 systemd 共用）。

#### 修复

- 文档一致性：修正 `max_loss` 默认值漂移（配置示例由 `max_loss_pct: 0.10` 更正为 `max_loss_margin_pct: 0.5`，与代码口径一致）；补全 `check_exit` 的 `exit_regime` 签名与 regime 分支契约文档。

#### 验证

- 13 域 `tests/` 全部 10 个文件退出码 0；新增 36 项 + 既有回归无退化（`pct`/`atr` 旧 trailing 分支逐字节保留）。

## [v1.3.0] - 2026-12-01

### 离场参数标定（扩样 + 样本外）与影子模式观察

#### 新增

- **新增**: `scripts/exit_shadow_runner.py` — 离场影子模式（只观察、绝不下单）
  - 只读 22 域 `position_ledger.db`（`mode=ro`），标记价取 OKX 公共行情、失败回退账本最新成交价
  - 跨轮持久化 `mfe_pnl_pct` / `trailing_armed` / `trailing_stop_price` 至 `runtime/shadow/state.json`
  - 决策写 `runtime/shadow/shadow_decisions.jsonl`（`shadow=true, executed=false`）
- **新增**: `tests/test_exit_shadow_runner.py` — 3 项（只读零写入 / 审计输出 / 状态持久化）

#### 标定结论（85 笔真实回合，70/30 切分）

- 样本内（趋势期）：实际 OCO avg `+0.77%`，13 域最优 `-0.27%` → 13 域截断赢家，跑输
- 样本外（震荡期）：实际 OCO avg `-0.45%` / worst `-9.14%`，13 域最优 `+0.18%` / worst `-4.67%` → 显著降低尾部亏损
- **决策：不替换 OCO**（趋势期劣势明确）；以影子模式前向取证
- 23 域仅 9 笔，样本不足，暂不独立标定

#### 已知约束

- 50/23 域为波段持仓（实盘 12~17 天），`max_hold_time` 影子配置放宽至 30 天，正式接入前需按域标定
- 影子 runner 尚未部署云端（本地验证完成，待明确授权）

#### 验证

- `tests/test_exit_shadow_runner.py` 3 项全绿；`test_exit_rules_semantics.py` 11 项、`test_risk_engine.py` 24 项全绿
- 云端账本副本真实冒烟：9 个 50 域持仓 → 7 hold / 2 reduce，符合预期

---

## [v1.2.1] - 2026-12-01

### 离场逻辑三维排查与修复（理论 · 语义 · 回测）

#### 修复

- **修复**: `rules/exit_rules.py::trailing_stop` — 自维护跟踪状态
  - 旧实现只读 `position.mfe_pnl_pct` / `trailing_armed` / `trailing_stop_price`、从不更新，`trail_pct` 标 `noqa: F841` 未使用 → 规则永久无法激活
  - 现内部更新 MFE、激活标志与跟踪止损价（只朝有利方向收紧），支持 `trailing_method="pct"|"atr"`
- **修复**: `rules/exit_rules.py::max_loss_stop` — 杠杆语义倒置
  - 旧实现阈值 `max_loss_pct × leverage` 与 `eff_loss=|pnl_pct|×leverage` 相消，等价于价格反向 10%，10x 仓亏 50% 保证金不触发、接近强平才触发
  - 改为保证金口径 `max_loss_margin_pct`（默认 0.5）优先；兼容 `max_loss_pct` 价格口径且**不再乘杠杆**
- **修复**: `rules/exit_rules.py::take_profit_barrier` — RR 口径不一致
  - 旧实现 `tp = entry×stop_loss_pct×rr_ratio`，与 `stop_method="atr"` 的真实止损距离不符，高波动标的真实盈亏比被压到 <1
  - 改为按 `stop_method` 计算风险距离后再乘 `rr_ratio`
- **澄清**: `core/exit_engine.py` 与 `register_default_exit_rules` 文档 — 明确 P1 为建议层、不在 `check()` 链内（A9 硬约束），消除「P1 是主体」的误导

#### 新增

- **新增**: `tests/test_exit_rules_semantics.py` — 10 项语义回归用例（trailing 长短双向/ATR、max_loss 双口径、RR 一致性、P1 不入链）

#### 验证

- `tests/test_exit_rules_semantics.py` 10 项全绿；`tests/test_risk_engine.py` 24 项全绿
- 回测：15 笔真实回合（50/23 域）OKX 5m K 线 bar-by-bar 驱动真实 ExitEngine
  - 13 域（修复后）avg `-0.18%` / 胜率 `27%` / 累计 `-2.69%` / 最差 `-3.45%`
  - 22 域实际 OCO avg `-0.33%` / 胜率 `20%` / 累计 `-5.01%` / 最差 `-4.28%`

#### 影响面

- 仅 `13-通用风控模块` 内部规则实现与文档；22/16/11/14 零改动
- 13 域 `ExitEngine` 当前无生产消费者（仅 14 域实例化且只调用事前门禁），本次修复不改变任何实盘行为

#### 回滚

- `git revert` 对应提交即可；无数据结构/表结构变更，无迁移

---

## [v1.2.0] - 2026-11-14

### 13/16/22 三域整合（风控/资金/执行收口）

#### 新增

- **新增**: `core/factory.py` — 门禁唯一构造入口（fail-closed）
  - `create_gate()` 加载 7 条规则（daily_drawdown / leverage / concurrent_position / consecutive_losses / blackout / confidence_minimum / drawdown_warning）
  - 规则数 = 0 直接抛 `RuntimeError`，禁止静默放行
  - 配置源 `13/config/risk_trading.json`（两级结构 `{gate: {rule_name: params}}`）
- **新增**: `risk_capital/` 子包（自 16 迁入）
  - `capital_control/`：`CapitalControlComponent` + 4 条规则（okx_live / okx_simulated / hyperliquid / aster）
  - `capital_allocator/`：`CapitalAllocatorComponent`
  - 4 条资金规则注册进 `RuleCategory.CAPITAL`，与 GATE/POSITION/EXIT 同 registry，统一优先级/启停/审计

#### 修改

- **修改**: `core/pre_trade_gate.py` 审计字段回填
  - `RiskCheckResult.details` 新增 `rules_evaluated` / `rule_name`，可追溯每条命中规则
- **修改**: `RuleRegistry` 支持 `RuleCategory.CAPITAL`，load_defaults 一次性加载 GATE+CAPITAL

#### 兼容

- **shim**: `16-调控系统/core/capital_control/`、`16-调控系统/core/capital_allocator/` 保留 MetaPathFinder 别名 shim
  - 旧 `import capital_control` 解析到 `13/risk_capital/capital_control` 同一模块对象
  - 11 的 `polling_trader`、16 的 trailing_stop 等旧路径零改动可用

#### 验证

- `tests/test_gate_factory.py` 11 项全绿
- `tests/test_risk_capital_import.py` 4 项全绿（新旧路径同一对象、无 11 反向依赖）
- 22 全量 160 项测试通过
- 离线回放 500 条网关审计：370 条开仓中仅 20 条测试信号被拒，生产信号零误拒
- 云端 43.160.201.117 HEAD `c6f9c773f1` 部署后 `create_gate()` 加载 7 条规则，`tag_reason('x')` → `[23域]x`

#### 影响面

- 22 `trade_execution_gateway.py` 改用 `from core.factory import create_gate`，裸 `PreTradeGate()` 已被替换
- 11 `polling_trader` 域路由执行器（`DomainTaggedOkxClient` / `DomainRoutedOkxClient`）迁出到 `22/executors/domain_clients.py`，11 保留同名别名（同一对象）
- 16 `param_center` 迁出到 `4-MEMORY/9-工具与接口/param_center`，旧 `16/scripts/param_center` 保留 `__path__` 重定向 shim

---

## [v1.1.0] - 2026-07-25

### Phase 2 深化与扩展：L1 价值-风险评估 + ML 风控模型集成 + 飞书告警通知

#### 新增

- **新增**: L1 价值-风险评估器（`core/l1_assessor.py`）
  - 复现经典离场系统 `classic_exit_system.py` 的核心评估逻辑
  - `hold_risk` 10 维加权公式（dd_risk 主导 0.42 权重，含 RSI/trend/MACD/ADX/chop/atr/mom/vol/stretch 等因子）
  - MRD Score（最小阻力方向）概率评估，`p_mrd = sigmoid(mrd_score × 3)`
  - 三种评估模式：`L1Mode.HEURISTIC`（纯启发式）/ `L1Mode.MRD`（概率调整）/ `L1Mode.ML`（模型融合）
  - 风险预算序列回撤惩罚（dd 增量归一化 × 0.15 上限，窗口长度 12）
  - L2 滞回状态机（armed + confirm_n + deadband），per-coin 持久化 `L2HysteresisState`
  - Regime 分桶阈值偏移（震荡市 +0.05，低 ADX +0.03，自定义 regime 字段偏移）
  - 动作映射：CLOSE / REDUCE / HOLD，`reduce_frac` 线性插值（base=0.30, max=0.70）
  - 公开类：`L1ValueRiskAssessor`、`ExitFeatureSet`、`L1Mode`、`L2HysteresisState`、`TrendShape`、`L1AssessmentResult`
  - **影响范围**: core/l1_assessor.py, core/engine.py, __init__.py
  - **验证方式**: `tests/test_l1_ml_alert.py` 中 `TestL1Assessor`（10 个用例：hold_risk 基础/高回撤、MRD 方向性/调整、ML 调整、L2 动作持有/平仓、滞回状态、风险预算、Regime 偏移）

- **新增**: ML 风控模型集成框架（`core/ml_model.py`）
  - 支持三类模型：`sklearn_pickle`（lr/rf/xgb sklearn）、`xgb`（XGBoost Booster）、`committee`（多模型加权）
  - `MLRiskModel.load_from_meta()` 从 meta JSON 加载（与 `committee_meta.json` 格式对齐）
  - `CommitteeModel` 多模型加权集成，输出 `p_tail` / `p_move`
  - `MLModelRegistry` 模型注册表，支持 `load_model` / `load_committee` / `predict` / `list_models`
  - meta JSON 格式：`{model_type, model_path, feature_names, latest_version}`
  - 公开类：`MLRiskModel`、`CommitteeModel`、`MLModelRegistry`、`ModelPrediction`
  - **影响范围**: core/ml_model.py, core/engine.py, __init__.py
  - **验证方式**: `tests/test_l1_ml_alert.py` 中 `TestMLModel`（6 个用例：不存在文件加载、空模型预测、空 Committee、注册表、注册表预测、metaJSON 加载）

- **新增**: 飞书告警通知模块（`core/alert.py`）
  - 三种推送模式：`webhook`（轻量级，无需应用凭证）/ `openapi`（复用 `6-TRADING/scripts/feishu_notify.py`）/ `file`（本地日志兜底）
  - 三级告警：`AlertLevel.INFO`（蓝）/ `WARNING`（黄）/ `CRITICAL`（红）
  - 七类告警类别：`GATE_BLOCK` / `GATE_DEGRADE` / `EXIT_TRIGGER` / `DRAWDOWN` / `CONSECUTIVE_LOSS` / `ML_MODEL` / `SYSTEM`
  - `AlertEvent.to_card()` 构建飞书卡片消息，`to_text()` 构建纯文本
  - 级别过滤（`min_level`）+ 同类告警限频（`rate_limit_sec`，默认 60 秒）
  - 五个便捷方法：`alert_gate_block` / `alert_gate_degrade` / `alert_exit_trigger` / `alert_drawdown` / `alert_consecutive_loss`
  - 告警历史记录与查询（`get_history(limit)`）
  - OpenAPI 模块不可用时自动降级为 webhook
  - 公开类：`RiskAlertNotifier`、`AlertEvent`、`AlertLevel`、`AlertCategory`
  - **影响范围**: core/alert.py, core/engine.py, __init__.py
  - **验证方式**: `tests/test_l1_ml_alert.py` 中 `TestAlertNotifier`（7 个用例：事件创建、卡片构建、文本构建、告警发送、级别过滤、便捷方法、限频）

- **新增**: RiskEngine 增强 API
  - `assess_value_risk(position, features, l1_mode)` — L1 价值-风险评估入口，动作触发时自动调用 `alert_exit_trigger`
  - `load_ml_model(name, meta_path)` / `load_ml_committee(name, members)` — ML 模型加载
  - `ml_predict(model_name, features)` — ML 模型预测
  - `list_ml_models()` — 列出所有已注册 ML 模型
  - `alert(event)` / `get_alert_history(limit)` — 告警发送与历史查询
  - `get_status(context)` 增加 `ml_models` 与 `alert_count` 字段
  - **影响范围**: core/engine.py
  - **验证方式**: `tests/test_l1_ml_alert.py` 中 `TestEngineIntegration`（4 个用例：L1 评估器集成、ML 模型管理、告警集成、增强状态概览）

- **新增**: `__init__.py` 导出全部公开类
  - 导出 17 个公开类：`RiskEngine` / `RiskContext` / `PositionState` / `MarketSnapshot` / `Signal` / `RuleRegistry` / `L1ValueRiskAssessor` / `ExitFeatureSet` / `L1Mode` / `L2HysteresisState` / `MLRiskModel` / `CommitteeModel` / `MLModelRegistry` / `ModelPrediction` / `RiskAlertNotifier` / `AlertEvent` / `AlertLevel` / `AlertCategory`
  - `__version__ = "1.1.0"`
  - **影响范围**: __init__.py

- **新增**: 增强测试套件（`tests/test_l1_ml_alert.py`，27 个用例）
  - `TestL1Assessor`（10 个）：hold_risk 计算、MRD 评分、ML 调整、L2 滞回状态机、风险预算、Regime 偏移
  - `TestMLModel`（6 个）：模型加载、预测、Committee、注册表
  - `TestAlertNotifier`（7 个）：事件构建、卡片/文本、发送、级别过滤、便捷方法、限频
  - `TestEngineIntegration`（4 个）：L1/ML/告警与 RiskEngine 的集成
  - **影响范围**: tests/test_l1_ml_alert.py
  - **验证方式**: `python -m pytest tests/test_l1_ml_alert.py -v`（27/27 通过）

#### 修改

- **修改**: RiskEngine 初始化扩展
  - `__init__` 新增 `l1_assessor` / `ml_registry` / `alert_notifier` 三个内部组件
  - 新增 `_l2_states`（per-coin L2 滞回状态字典）与 `_dd_snapshots`（dd 快照历史）内部状态
  - 配置新增 `l1` / `alert` 子键支持
  - **影响范围**: core/engine.py
  - **验证方式**: 全部 51 个测试通过

- **修改**: 技术文档全面更新
  - `TECHNICAL_DESIGN.md` 新增第 9 章「L1 价值-风险评估」、第 10 章「ML 风控模型集成」、第 11 章「飞书告警通知」，更新版本至 v1.1
  - `ENGINEERING_INDEX.md` 核心模块从 6 个扩展至 9 个（新增 l1_assessor / ml_model / alert），测试数从 24 更新至 51，更新版本至 v1.1
  - **影响范围**: docs/TECHNICAL_DESIGN.md, docs/ENGINEERING_INDEX.md

#### 验证与回滚

- **验证方式**:
  - 核心测试：`python -m pytest tests/test_risk_engine.py -v`（24/24 通过）
  - 增强测试：`python -m pytest tests/test_l1_ml_alert.py -v`（27/27 通过）
  - 总测试数：51（24 核心 + 27 增强），通过率 100%
- **回滚策略**:
  - 回退 `__version__` 至 `"1.0.0"`
  - 移除 `core/l1_assessor.py` / `core/ml_model.py` / `core/alert.py` 三个新增模块
  - 还原 `core/engine.py` 至 v1.0 版本（移除 L1/ML/告警相关方法与内部组件）
  - 还原 `__init__.py` 导出列表至 v1.0（仅保留 RiskEngine / RiskContext / PositionState / MarketSnapshot / Signal / RuleRegistry）
  - 删除 `tests/test_l1_ml_alert.py`

---

## [v1.0] - 2026-07-15

### Phase 1 核心框架：三层风控架构 + 规则注册表 + 17 条默认规则

#### 新增

- **新增**: 三层风控架构设计与实现
  - L1 事前门禁层（`core/pre_trade_gate.py`）— 交易前检查，决定是否允许开仓
  - L2 仓位管理层（`core/position_sizer.py`）— 仓位计算，决定开多大仓位
  - L3 事后离场层（`core/exit_engine.py`）— 持仓监控，决定何时离场
  - 三层层层递进，按优先级驱动，遇硬阻断短路执行
  - **影响范围**: core/pre_trade_gate.py, core/position_sizer.py, core/exit_engine.py
  - **验证方式**: `tests/test_risk_engine.py` 中 `TestRiskEngine`（14 个用例）

- **新增**: RiskEngine 统一入口（`core/engine.py`）
  - 整合三层风控体系，提供统一、易用的风控接口
  - 核心方法：`pre_trade_check` / `calculate_position` / `check_exit` / `full_pre_trade`
  - 规则管理：`register_default_rules` / `register_rule` / `enable_rule` / `disable_rule` / `list_rules`
  - 状态查询：`get_status(context)`
  - Fail-Closed 原则，SDK 式集成，低侵入性
  - **影响范围**: core/engine.py
  - **验证方式**: `tests/test_risk_engine.py` 中 `TestRiskEngine`（14 个用例：初始化、门禁通过/熔断/降级/连续亏损、仓位计算/调整、离场持有/止损/止盈/最大亏损、完整流程、规则列表、状态查询）

- **新增**: 规则注册表机制（`core/registry.py`）
  - 可插拔的风控规则注册与管理，支持按类别（GATE / POSITION / EXIT）分组
  - 按优先级排序执行，支持启用/禁用规则
  - 装饰器式注册：`register_gate` / `register_position` / `register_exit`
  - 链式执行（`execute_chain`），遇失败可停止（`stop_on_fail`）
  - 公开类：`RuleRegistry`、`RuleInfo`、`RuleCategory`
  - **影响范围**: core/registry.py
  - **验证方式**: `tests/test_risk_engine.py` 中 `TestRuleRegistry`（4 个用例：注册获取、优先级排序、启用禁用、装饰器注册）

- **新增**: 风控上下文与数据结构（`core/context.py`）
  - `RiskContext` — 全局风控状态的单一真相源（权益、日盈亏、回撤、连续亏损、持仓、交易历史）
  - 持仓状态 `PositionState`（含 `pnl_eff` 有效收益率、`is_long` 多空判断属性）
  - 市场快照 `MarketSnapshot`、交易信号 `Signal`
  - 枚举：`Direction` / `ExitAction` / `ExitPriority` / `RiskLevel` / `ReasonCode`
  - 结果类：`RiskCheckResult`（含 `pass_result` / `fail_result` / `degrade_result` 工厂方法）、`PositionSizeResult`、`ExitResult`
  - `ReasonCode` 理由码体系与知识库 `2-KNOWLEDGE/1-TRADING/风控体系.md` 完全对齐
  - **影响范围**: core/context.py
  - **验证方式**: `tests/test_risk_engine.py` 中 `TestRiskContext`（4 个用例：上下文基本功能、回撤计算、连续亏损、日度重置）+ `TestPositionState`（2 个用例：有效盈亏、多空判断）

- **新增**: 17 条默认风控规则（`rules/`）
  - 门禁规则 7 条（`rules/gate_rules.py`）：
    - `daily_drawdown_circuit_breaker`（P0，priority=5）— 日回撤熔断
    - `leverage_cap_check`（P0，priority=10）— 杠杆上限检查
    - `concurrent_position_limit`（priority=20）— 并发仓位限制
    - `consecutive_losses_limit`（priority=25）— 连续亏损限制
    - `blackout_period_check`（priority=30）— 黑窗时段检查
    - `confidence_minimum`（priority=50）— 最低置信度检查（硬拒/软降级）
    - `drawdown_warning_degrade`（priority=60）— 回撤警告降级
  - 仓位规则 3 条（`rules/position_rules.py`）：
    - `confidence_based_adjustment`（priority=10）— 置信度仓位调整
    - `volatility_based_adjustment`（priority=20）— 波动率仓位调整
    - `max_position_cap`（priority=90）— 最大仓位限制
  - 离场规则 7 条（`rules/exit_rules.py`）：
    - `max_loss_stop`（P0，priority=5）— 最大亏损止损
    - `liquidation_buffer`（P0，priority=8）— 强平安全缓冲
    - `max_hold_time`（P0，priority=10）— 最大持仓时间
    - `stop_loss_barrier`（P2，priority=20）— 止损屏障
    - `take_profit_barrier`（P2，priority=25）— 止盈屏障
    - `time_barrier`（P2，priority=30）— 时间屏障
    - `trailing_stop`（P3，priority=35）— 跟踪止损
  - **影响范围**: rules/gate_rules.py, rules/position_rules.py, rules/exit_rules.py
  - **验证方式**: `tests/test_risk_engine.py` 全部 24 个用例

- **新增**: 单元测试套件（`tests/test_risk_engine.py`，24 个用例）
  - `TestRiskContext`（4 个）：上下文基本功能、回撤计算、连续亏损、日度重置
  - `TestRuleRegistry`（4 个）：注册获取、优先级排序、启用禁用、装饰器注册
  - `TestRiskEngine`（14 个）：初始化、门禁通过/熔断/降级/连续亏损、仓位计算/调整、离场持有/止损/止盈/最大亏损、完整流程、规则列表、状态查询
  - `TestPositionState`（2 个）：有效盈亏、多空判断
  - **影响范围**: tests/test_risk_engine.py
  - **验证方式**: `python -m pytest tests/test_risk_engine.py -v`（24/24 通过）

- **新增**: 技术文档
  - `docs/TECHNICAL_DESIGN.md` — 技术设计文档（架构设计、核心数据结构、核心模块设计、默认规则说明、使用示例、对接路径）
  - `docs/ENGINEERING_INDEX.md` — 工程索引（模块定位、目录地图、文件清单、依赖关系、核心接口速查、配置参考、测试覆盖、开发路线图）
  - **影响范围**: docs/TECHNICAL_DESIGN.md, docs/ENGINEERING_INDEX.md

- **新增**: 包入口 `__init__.py`
  - 导出核心公开类：`RiskEngine` / `RiskContext` / `PositionState` / `MarketSnapshot` / `Signal` / `RuleRegistry`
  - `__version__ = "1.0"`
  - **影响范围**: __init__.py

#### 设计特性

- **统一标准**：为所有交易模块提供一致的风控接口和规则
- **可插拔扩展**：基于注册表的规则机制，支持动态增删风控规则
- **分层架构**：事前-事中-事后三层风控，层层递进
- **Fail-Closed**：缺失数据或异常时默认拒绝，安全第一
- **SDK 集成**：Python 包形式，低侵入，零外部依赖（仅 Python 标准库）
- **理由码体系**：完整的审计追踪，每个决策都有明确原因
- **与知识库对齐**：理由码、门禁优先级与 `2-KNOWLEDGE/1-TRADING/风控体系.md` 完全一致

#### 验证与回滚

- **验证方式**: `python -m pytest tests/test_risk_engine.py -v`（24/24 通过，通过率 100%）
- **回滚策略**: v1.0 为初始版本，无需回滚

---

## 待办版本（Roadmap）

> 以下为后续规划版本，尚未实现

### Phase 3: 系统对接（待办）

- **待办**: 马丁策略对接
  - 用 `PositionSizer` 替换 `capital_manager.py` 的仓位计算
  - 用 `PreTradeGate` 替换硬编码的并发/资金检查
  - 用 `ExitEngine` 替换 `v15_trader.py` 的止损止盈逻辑
- **待办**: 三屏趋势系统对接
  - 接入 `PreTradeGate` 进行事前风控
  - 用 `PositionSizer` 的置信度调整替代内部仓位分级
  - 用 `ExitEngine` 替换 `classic_exit_system.py` 的调用
- **待办**: 经典指标系统对接
  - 逐步迁移 `classic_exit_system.py` 的规则到 `ExitEngine`
  - 统一风控状态到 `RiskContext`
  - 接入 `PreTradeGate` 增强事前风控
- **待办**: 易经推理系统对接
- **待办**: 马丁加仓策略规则
- **待办**: 周线反转检测
- **待办**: 风控状态持久化

### Phase 4: 高级特性（待办）

- **待办**: ML 模型训练流水线
  - 端到端的 p_tail / p_move 模型训练流水线
- **待办**: 多账户统一风控
  - 支持多账户、多交易所的统一风控
- **待办**: 风控回测验证
  - 在回测引擎中统一使用风控引擎
- **待办**: 风控可视化仪表盘
  - 可视化风控状态、规则触发统计

---

_维护规则：每次代码变更后必须在此文件追加变更记录_
_最后更新：2026-12-01 | 来源：13-通用风控模块（risk-engine v1.5.0，文档复核基线 78e03b6473）_
