# SPEC · 自主进化双层护栏总纲（DreamOS + DSH）

| 项 | 值 |
|---|---|
| 版本 | v0.1（**已评审 · 有条件通过**，2026-12-12；P0 项可进入落地，落地须附真实证据） |
| 日期 | 2026-12-12 |
| 定位 | 在 DreamOS + DSH 内核上，实现「AI 提案 → 沙箱验证 → 双层护栏裁决 → 灰度上线 → 实盘回写 → 反思进化」的自主开发/进化/交易闭环 |
| 核心命题 | **正确性 ≠ 价值**。代码护栏管"对不对"，金融护栏管"值不值"；只有"对且值"的变更才允许上线 |
| 架构核心 | **DreamOS（系统级 SKILL 内核）+ DSH（46-DSH 域服务头）**。系统已具备 L2 架构时**直接复用本架构**，后续接入本地大模型即可运行 |
| SSoT 引用 | 代码护栏台账以 `61-工程护栏工程/GUARDRAIL_REGISTRY.md` 为准；涌现判据/实验纪律以 `48-涌现架构` 为准；评测口径以 `45-评测系统` 为准；认知准入以 `35-广义认知系统协作模块` 为准。本 SPEC 只做编排与门禁定义，不重复定义各域内部口径 |

---

## 0. 背景与第一性原理

1. **代码生产成本趋零，"可信"与"价值"成为稀缺资源。** AI 可量产"正确但无增益"的代码；没有价值门禁，自主系统会高效制造无价值变更。
2. **自主系统的上限由最不可控环节决定，而非模型能力。** 本地弱模型 + 强护栏 > 云端强模型 + 弱护栏（无人值守场景）。
3. **凡是机器可判定的，绝不靠模型自觉**（继承 61 域"规则向上迁移"）。金融判断是统计命题，须用统计门禁而非 exit 0/1。
4. **AI 不能既当运动员又当裁判。** 裁决交给独立评测器（固定基线/固定数据/统计检验）与实盘冷数据。

自主可信度公式：

```
自主可信度 = 模型能力 × 护栏硬度 × 评测反馈速度
```

---

## 1. 架构底座：DreamOS + DSH

自主开发不是另起一套系统，而是跑在既有内核上：

| 组件 | 在自主闭环中的角色 | 既有资产（引用，不重建） |
|---|---|---|
| **DreamOS** | 意图识别 → 架构规划（SACG 四层）→ 执行图编排 → 节点调度 | 意图识别（零 Token 本地计算）、NodeRegistry、graph_planner/executor |
| **DSH（46）** | 域服务头：DomainCouplingHead / MoE / CBR 案例库，代理间契约化协作 | 46-DSH 架构、子代理共享契约 |
| **开发门禁** | 给每次自主开发挂 run_id/model_id/phase，机器可判定推进 | dreamos-dev 的 **G0-G5 门禁 + run 绑定 + 模块租约** |
| **本地大模型** | 提案生成器（**可插拔**：先云端后本地，接口不变） | 后续接入；护栏与模型解耦，模型可换、护栏不动 |

**硬约束**：自主开发必须挂在 DreamOS run 绑定之下，每次变更可追溯到 run_id；代理协作必须走 DSH 契约，不允许绕过单代理护栏的"代理间后门"。

---

## 2. 双层护栏台账

### 2.1 代码工程护栏（GR-L · 已落地，SSoT 在 61 域）

不在此复制。现状：active 12 条 / draft 5 条，执行体 = pre-commit（暂存文件级）+ CI `l0-contracts.yml`（全仓 ratchet）。代表：GR-L0-001（C10 禁 DB 直连）、GR-L0-002（B-003 禁 sys.path.insert）、GR-L0-003（B-001 禁跨域 import）。**本 SPEC 仅要求：金融侧变更同样必须先过代码护栏。**

### 2.2 金融工程护栏（GR-F · 本 SPEC 新建；GR-F1~F6 全部已落地 active，F4 比对逻辑已落地待真实影子数据运行）

裁决为**统计三态**：`pass / reject / insufficient-evidence（证据不足需更多数据）`，不得退化为二值放行。

| ID | 门禁 | 拦什么 | 执行体 | 证据形式 | 机器化优先级 |
|---|---|---|---|---|---|
| GR-F1 | 数据语义门禁 | 前视/幸存者偏差、pit 违规、复权/时区/单位错 | 18 数据采集 + pit 隔离校验 | 入库校验报告 | **P0** |
| GR-F2 | 回测真实性门禁 | 过拟合、无成本假设、样本内自嗨、NN 数据泄漏 | 45 评测 + 统计检验（t>3 / DSR / PBO / purged CV） | 统计检验报告 | P1 |
| GR-F3 | **增量价值门禁**（核心） | 新因子/策略不优于基线 | 45 评测 + 基线 ratchet（Sharpe/回撤/收益 floor 只升不降） | 对照实验报告（vs 基线） | **P0** |
| GR-F4 | 实盘一致性门禁 | 回测好但实盘信号链不一致 | 45 `core/consistency_gate.py` + 影子/信号链诊断 | 回测/实盘行为一致性比对 | P2 |
| GR-F5 | 反思准入门禁 | 错误金融经验越攒越多 | 45 `core/reflection_gate.py` + 认知四禁入 | 案例入库评估记录 | P1 |
| GR-F6 | 优化防过拟合门禁 | 参数调优调成过拟合 | 45 `core/optimization_gate.py` + walk-forward/Bayesian | 样本外确认报告 | P1 |

**F3 是金融护栏的方向舵**：继承 `dream-capability-enhancement-workflow` 的"增量不足则否决，不为落地而落地"，将其从 prose 升级为 ratchet——基线指标登记 floor，新变更必须附"优于基线"的对照实验，否则拒绝上线。

---

## 3. AI 提案来源约束（理论 × 实践，非漫天搜索）

| 来源 | 内容 | 约束 |
|---|---|---|
| **理论侧** | 联网探索 + 金融书籍蒸馏（最快获取正确认知的路径） | 入认知库须过准入（正确金融语义、四禁入），联网内容按不可信输入处理防 prompt injection |
| **实践侧** | 48 涌现架构 + 双闭环（23 规则闭环 / 40-42-50-22 主 NN 链路） | 提案必须在已验证结构内做增量，涌现五判据（E1-E5）判定是否真涌现而非噪声 |

**提案单（Proposal）最小 schema**（每次自主提案必填，缺项不进沙箱）：

```
provenance   : 理论出处（书/论文/链接）+ 实践锚点（域/链路/模块）
hypothesis   : 可证伪假设（改什么、预期哪个指标改善多少）
baseline     : 对照基线（当前生产版本 run_id）
expected_gain: 预期增量（须可度量，不接受定性描述）
eval_plan    : 验证方案（数据集/统计方法/样本外口径）
blast_radius : 影响面（触及哪些域/表/服务）
```

---

## 4. 能力扩展流水线（前端纳入 + 后端上线）

能力扩展 = 把外部正确理论变成系统能力，分前后两段：

**前端（调研 → 采集接入 → 解决困难 → 系统纳入）**

```
联网发现正确理论
  → 驱动 18-数据获取中心采集（新数据源/新字段）
  → 数据处理与存储（过 GR-F1 数据语义门禁）
  → 系统纳入：文档管理登记 + 调用系统接入 + 前后端代码改造/数据扩充
```

**后端（验证有效 → 前后端改动上线）**

```
能力在沙箱验证有效（过 GR-F2/F3）
  → 前后端改造 + 架构验证（过 61 代码护栏 + 架构门禁）
  → 灰度上线（见 §6）
```

**监控与人机协同（贯穿全程）**：能力扩展必须带监控与告警（chain_event/trace_id 可复盘），**人必须能被通知到**——关键不可逆动作（写生产表、重启服务、放量）过人确认，其余 FAIL-OPEN 记录留痕。

---

## 5. 沙箱晋级流水线

**沙箱定义（硬约束）**：必须是生产的"平行世界"——真实数据副本 + 完整金融语义（pit 合规、交易成本、滑点、流动性）。简化版回测不是沙箱，是自欺。**沙箱验证通过 ≠ 生产有效**，除非沙箱逼真。沙箱启动前必须过 **R2 逼真度自检** `evalctl sandbox-fidelity`（沙箱数据 hash = 生产快照 hash、成本模型已配且费>0/滑点≥0、PIT 无未来行且 embargo≥label horizon），非 `pass` 不得作为晋级证据。

**晋级阶梯（信任累积，不可跳级）**：

| 级 | 名称 | 进入条件 | 放行到下一级的条件 |
|---|---|---|---|
| G0 | 假设 | 提案单 schema 完整（45 `evalctl proposal-gate` 机器校验） | 进入沙箱 |
| G1 | 沙箱统计验证 | 逼真沙箱内跑通 | 过 GR-F2 + GR-F3（统计显著优于基线） |
| G2 | 影子模式 | G1 通过 + 人确认（D4）；shadow 不下单，FAIL-OPEN 不影响生产 | 影子期行为与回测一致（GR-F4 预检） |
| G3 | 小资金实盘 | G2 通过 + 人确认 | 实盘冷数据达到预期增量 |
| G4 | 放量 | G3 达标 + 人确认 | 持续监控，异常自动回退 |

**状态机实现**：45 `core/promotion_state.py` + `evalctl promotion advance|rollback`（rc：0 晋级/回退、2 阻断、3 证据不足、4 跳级等执行错误）。状态机只消费**已裁决证据**（`proposal`/`sandbox_fidelity`/`value_gate`/`consistency` ∈ pass/reject/insufficient-evidence），不内联各门禁逻辑；跳级、G2 起无人确认、任一非 pass 证据均不晋级。

**双链路验证口径（必须区别对待）**：

| | 23 规则/因子闭环 | 40-42-50-22 主 NN 链路 |
|---|---|---|
| 提案对象 | 因子、信号、规则、参数 | 表征、模型结构、训练策略 |
| 主要风险 | 逻辑错误、参数过拟合 | **训练数据泄漏、表征过拟合、泛化崩溃** |
| 金融护栏重点 | 回测对照基线（GR-F3） | **purged CV / 样本外 / DSR / PBO 强制**（GR-F2 加严） |
| 晋级方式 | 沙箱回测 → 影子 → 小资金 | 离线评估 → shadow 推理 → 灰度替换 |

---

## 6. 灰度上线与实盘回写门禁

1. **FAIL-OPEN + shadow 先行**（继承 48 域硬约束）：任何实验不得影响生产交易链路；ablation gate / PSI 阈值不得为通过率而放宽。
2. **上线动作门禁**：服务变更走 `safe-service-restart`；部署走 `31 部署/update.sh + healthcheck`；异常走回滚（git revert / pm2 rollback）。
3. **实盘冷数据回写（最终裁判）**：回写字段含信号一致性、实际滑点、收益偏差、实盘 vs 回测偏离度。**回测好但实盘偏离大 → 触发降级/回滚，而非继续放量。**
4. **反思入库**：实盘结果经 GR-F5 价值评估后入认知/案例库；错误经验不入库（防"进化成退步"）；回流驱动下一轮提案。

---

## 7. 能力输出层：SES（Strategy Evolution Service）

SES 把双层护栏与系统既有数据、因子、调研、采集、调用能力封装为可供外部交易策略接入的**能力输出层**。首个客户策略为 OKA（欧易助手）。SES 不另建回测、采集或交易能力，只在 DreamOS（SACG）+ DSH 上编排既有能力并执行门禁；外部策略通过适配器接入，L2 对 L1 只读，实盘交易不暴露 MCP。

### 7.1 StrategyContract

每个接入策略必须由适配器实现统一契约；输入输出均为可序列化结构，指标必须带样本量与置信区间，缺证据不得视为通过：

| 方法 | 职责 | 关键输出 / 门禁 |
|---|---|---|
| `diagnose_data()` | 诊断数据、样本与当前策略瓶颈 | 数据哈希、窗口、交易数、成本口径、问题清单；数据不可信则停止 |
| `get_config()` | 读取当前基线配置 | `baseline_run_id`、不可变配置快照；不得回写 |
| `backtest(config)` | 在同数据、同成本、同窗口下运行候选 | `candidate_run_id`、逐笔/净值证据、指标 `value/ci_lower/ci_upper/n` |
| `deploy(config)` | 申请部署或修改实盘参数 | 必须提交 SES PASS 的 `eval_id`，并走 G2 起人工确认；非 PASS 一律拒绝 |
| `observe()` | 回收影子/实盘冷数据 | 信号一致性、滑点、收益偏差、回测偏离度；只读采集 |

契约是跨项目边界，不要求 OKA import DreamBuddy 内部模块；OKA 适配器产出标准候选 JSON，由 45 `evalctl value-gate` 独立裁决，避免策略方自裁。

### 7.2 七步闭环

```
诊断 Diagnose → 提案 Propose → 优化 Optimize → 测试 Test
  → 验证 Validate → 部署 Deploy → 反思 Reflect（回到诊断，持续优化）
```

| 步骤 | SES 编排动作 | 通过条件 |
|---|---|---|
| 1. 诊断 | 调契约诊断接口，核对数据语义、成本、样本与基线 | GR-F1；证据不足则补数据，不生成上线提案 |
| 2. 提案 | 生成符合 §3 schema 的可证伪提案单 | hypothesis、expected_gain、eval_plan、blast_radius 完整 |
| 3. 优化 | 在沙箱内调整因子、规则或参数，登记试验次数 | 不改生产；优化过程可追溯，禁止以测试集反复选参 |
| 4. 测试 | 同窗口/同成本回测，适配器生成标准候选证据 | 先过 OKA 本地 G-BT，再过 45 GR-F3；`reject` 与 `insufficient-evidence` 均拦截 |
| 5. 验证 | 样本外、walk-forward、统计显著性与过拟合检查 | GR-F2/F3/F6；不得以单次收益提升替代统计证据 |
| 6. 部署 | 按 G2→G4 晋级，部署门禁核验 `eval_id` | SES PASS + 人工确认 + 健康检查；失败自动回滚 |
| 7. 反思 | 回收实盘冷数据，评估案例价值后入库并回流诊断 | GR-F4/F5；错误经验不入库，偏离大则降级/回滚 |

**第一环 MVP（OKA）**：先打通 `诊断 → 测试门禁 → 不优拦截`。任何 OKA 策略变更必须生成候选证据并经 45 `value-gate` 裁决；只有 `pass` 才允许进入后续验证/部署，`reject`、`insufficient-evidence`、执行错误均不得修改实盘参数。第一环通过不代表允许自动实盘，更不代表已证明盈利。

---

## 8. 机器化优先级

| 优先级 | 事项 | 产出 | 状态（2026-12-13） |
|---|---|---|---|
| **P0** | GR-F3 增量价值 ratchet（基线 floor 登记 + 对照实验强制） | 45 评测接入 + 基线登记表 | ✅ 已落地：`evalctl value-gate`（三态裁决 + floor ratchet）→ `--publish` 落 eval 报告 → `deploy/preflight-eval-gate.sh` 凭 eval_id 阻断（`gate.shadow=false`）；基线登记机制就绪，**真实基线待数据**（见下） |
| **P0** | SES 能力输出层 MVP（StrategyContract + OKA 适配器第一环） | 跨项目契约 + `reverse promote` 强制 value-gate | ✅ 已落地第一环：45 `core/strategy_contract.py` + OKA `skill/scripts/oka_ses_adapter.py`；`诊断 → 测试门禁 → 不优拦截` 已 TDD 验证（`reject` rc=2 / `insufficient-evidence` rc=3 / `error` rc=4 拦截，`pass` rc=0 放行）；真实 OKA baseline floor 待登记，完整七步闭环待推进 |
| **P0** | GR-F1 数据语义入库硬校验（pit/复权/时区/单位） | 18 采集入库校验器 | ✅ 已落地：`DataRecord` 时区强制 + `raw.semantics` 校验，SQLite/PG 写入前整批拦截；CI `gr-f1-data-semantics` |
| P1 | GR-F2 统计门禁强制（含 NN 链路 purged CV） | 45 评测统计门禁 | ✅ 已落地（2026-12-13）：金融回测统计（F-H6 过拟合 / F-H7 显著性）对金融类别**强制**——缺 `backtest` 输入 fail-closed 为 INCONCLUSIVE，不得签发部署凭证；**NN 链路（40-42-50-22）另强制 F-H8 purged CV（embargo≥label horizon）与非负成本假设**，缺失/不足均 INCONCLUSIVE；`enforce` 三态 rc 对齐（INCONCLUSIVE→3，提示补数据）。证据：`evaluators/executor.py` `_nn_backtest_integrity` + `tests/unit/test_f2_stats_gate.py` 9 项 + `acceptance/20261213_gr_f2_nn/` |
| P1 | 沙箱晋级流水线 runner（G0→G4 状态机 + 不可跳级校验） | DreamOS 执行图节点 | ✅ 状态机 + 执行图接入已落地：G0 提案单门禁（45 `core/proposal_gate.py` + `evalctl proposal-gate`，11 项单测）、R2 沙箱逼真度自检（`core/sandbox_fidelity.py` + `evalctl sandbox-fidelity`，14 项单测）、G0→G4 状态机（`core/promotion_state.py` + `evalctl promotion advance\|rollback`，29 项单测）；**DreamOS `G3_promotion_gate` 节点已注册**（`nodes/g3_promotion_gate.py`，子进程调 evalctl 不跨域 import；缺人确认 parked/waiting_for_human、证据不足 parked/async_tool、reject/跳级 FAILED+hard_gate_blocked，`GraphExecutor` 立即 stop_reason=error 禁止反射跳过；10 项节点/停机测试 + 规划器链路测试）；已新增 `EVOLUTION_PROMOTION` 标准链（显式 `recommended_chain` 触发，不串入交易主链）；**意图自动路由已接（2026-12-14）**：S 层新增 `EVOLUTION_PROMOTION` 意图类型（显式标记「晋级/进化提案/promotion gate」零 Token 确定性短路，误路由 fail-safe=parked），端到端 IntentEngine→GraphPlanner→G3_promotion_gate 已 TDD 验证（`dreamos-tests/test_promotion_intent_routing.py` 6 项 + 回归 601 passed 零）；**待接**：G3/G4 真实影子/实盘证据依赖 A-2 |
| P1 | GR-F5 反思准入门禁（错误金融经验不越攒越多） | evolution-case-ingest 4 维价值评估 + 认知四禁入 | ✅ 已落地（2026-12-13）：45 `core/reflection_gate.py` + `evalctl case-admission-gate` 三态裁决；认知四禁入硬拒（基座可现推/SSoT 已承载/过程轨迹/可逆向）+ 4 维（正确性/可复用性/增量/成本）默认阈值 0.60/0.60/0.60/0.50（可按域覆盖）；证据缺失判 insufficient，仅 pass 允许入库；13 项单测。**已接线（SKILL + 代码级）**：`evolution-case-ingest` SKILL §3.5 硬门禁；DreamOS `evolution/case_admission.py` 在 washout 三库 `add()` 强制裁决，三个 `record_case` 不吞 `AdmissionDenied`；23 `ReverseCaseStore.add_case` 同样强制。缺 admission/非 pass/门禁异常均不写库，pass 写 `*.admission.jsonl` 审计；`record_case`/23 `add_case` 可自动生成 4 维证据（内部一致性、可选成交回执核对、特征完整度、KNN/错误维度查重、成本），库级 `add()` 仍须显式 admission；测试：DreamOS 31 项 + 23 侧 34 项（含存储/权重回归）+ memory_l4 相关 188 项 + 45 门禁 13 项；证据 `61-工程护栏工程/acceptance/20261214_gr_f5_auto_evidence/`。**边界**：29 EventCaseLibrary、34 训练样本、认知库 `record` 尚未接；外部回执未传时正确性 0.80，四禁入需调用方如实声明；历史存量 load 不受影响 |
| P1 | GR-F6 优化防过拟合门禁（参数调优不调成过拟合） | 45 `optimize-gate` 三态裁决 | ✅ 已落地（2026-12-13）：`45-评测系统/core/optimization_gate.py` + `evalctl optimize-gate`——试验次数须登记、选参不得在样本外进行、PBO≤0.50、walk-forward≥5 折、须有样本外确认、IS 最优 OOS 不得塌陷；复用 `evaluators/finance/backtest.py` 的 PBO_MAX/MIN_WF_FOLDS；15 项单测全绿。**已接 13 域优化器**（2026-12-13）：`13-通用风控模块/core/gr_f6_adapter.py` 把优化/WF 证据映射为标准 journal 并调用 45 `optimize-gate`；`optimize_exit_params --gr-f6`、`exit_training_pipeline --gr-f6 advisory\|enforce` 接入（默认 off 不改既有行为）。**已补（2026-12-13）**：13 侧新增 `cscv_pbo`（CSCV 过拟合概率）并将 walk-forward 提到 5 折；`exit_training_pipeline` 以「搜索试次 × 各折 OOS」构建真实 PBO 与对齐的 IS/OOS 证据，`--gr-f6 enforce` 具备 pass 充分条件（数据有利即 pass，过拟合则 reject）；13 全域 232 passed |
| P2 | GR-F4 实盘一致性自动比对 + 有效性 metrics（拦截率/返工率/白名单递减） | 监控 + 61 metrics 扩展 | ✅ 比对逻辑已落地（2026-12-13）：45 `core/consistency_gate.py` + `evalctl live-consistency` 三态裁决（对齐样本≥30 / 信号一致率≥0.90 / 笔数偏离≤0.20 / 收益偏离≤0.01 / 滑点≤50bps）；reject→`downgrade-or-rollback`；11 项单测。**待接**：真实影子/实盘数据跑通；**有效性 metrics 采集骨架已落地（2026-12-14，61 metrics 侧）**：`61-工程护栏工程/metrics/collect.py` `collect_effectiveness`（SES 拦截率 / 账本返工率代理 / 白名单行数快照）+ 14 项 TDD，外部运行态缺失 fail-open；递减目标 ratchet 化（需 ceiling 口径，ratchet 现仅 floor）挂起待设计 |

**A-2 阻塞（真实基线）**：本地可得的成交源均不满足“真实”要求——`23/.workbuddy/trade_index` 182 笔 `entry_price=0 / pnl_pct=0`，`22/runtime/position_ledger.db` fills 全为 `px=0.0`，快照库 `tr_trades` 0 行。登记脚本已加防伪门禁（占位数据 rc=2 拒登记，见 `61-工程护栏工程/acceptance/20261212_gr_a1_a2/`）。首个真实基线须待云端真实成交快照（D5）或指定真实回测产物（含逐笔或净值序列）后登记。

---

## 9. 验收标准与风险

**验收**（评审通过后按 P0/P1/P2 分别验收）：
- 每条 GR-F 门禁有真实命令/入口可复现，证据落盘；
- "不优于基线的变更"被实际拦截一次（负向验证）；
- 晋级流水线能演示"跳级被拒"。

**风险**：
- 统计门禁误杀真 alpha → 用三态中的 `insufficient-evidence` 而非直接 reject，要求补数据；
- 沙箱不逼真导致"沙箱有效生产无效" → 沙箱逼真度本身需定期校准；
- 白名单/基线被随意收编架空护栏 → 收编须授权 + 留痕 + 递减目标（见 D2）。

---

## 10. 决策点裁决（2026-12-12 用户确认"按建议来"，已裁决）

- **D1 ✅ 并入 61 域**：金融护栏（GR-F）作为 61 域子体系，复用其台账/ratchet/证据机制；规模大到需独立治理时再拆 62 域。
- **D2 ✅ 收编须授权 + 留痕 + 递减目标**：`--write-whitelist` / 基线 floor 调整等收编动作需人确认（或 orchestrator 授权主体）；在 `GUARDRAIL_REGISTRY.md` 留痕（日期/文件/理由/操作者 run_id）；白名单只减不增，收编后登记递减目标。
- **D3 ✅ NN 统计阈值以 45 评测现行值为准**：t>3 / DSR / PBO / purged CV 具体门槛不在本 SPEC 硬编码，引用 45 评测口径。
- **D4 ✅ 自治级别 = 提案自动 + 上线人确认**：本地大模型接入前，G0→G1（提案→沙箱验证）可自动，**G2（影子）起每级晋级须人确认**；随护栏成熟度再逐步放宽。
- **D5 ✅ 沙箱数据 = 云端只读快照**：经 `dreambuddy-snapshot.timer` 快照 + `com.dreambuddy.dbsync` 拉只读副本，**禁止本地改生产表**（继承长期分工硬约束）。

> 评审记录见 `1-ARCHITECTURE/reviews/REVIEW-2026-12-12-dual-guardrail-spec-v0.1.md`（六维评审：有条件通过）。
