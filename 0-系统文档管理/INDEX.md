# 全项目文档索引 — INDEX

> **版本**: v2.33 | **更新日期**: 2026-12-23
> **定位（视角 B）**: **文档导航中枢，不是架构内容本身**。由 0-系统文档管理 维护，告诉你「到哪里找什么文档」。
> **架构唯一事实源（SSoT）**: 所有架构争议以 [1-ARCHITECTURE/SYSTEM_ARCHITECTURE_OVERVIEW.md](../1-ARCHITECTURE/SYSTEM_ARCHITECTURE_OVERVIEW.md) **v4.5** 为准（L0/L1/L2 三层 + L2 内部新 SACG + 认知 C1-C4 + 置信度门控）。被取代的旧架构文档已加「已归档」横幅，禁止作为实现依据。
> **维护**: 每次新增/删除文档时同步更新；由 `4-工具与自动化/doc_coverage.py` 自动校验（已建成）

---

## 🎯 视角 B 文档分层模型（重要！）

```
0-系统文档管理/                    ← 你在这里：导航中枢（地图 + 规范 + 治理）
├── 告诉你「文档有哪些、到哪找」    （SYSTEM_MAP / ARCHITECTURE_MAP / TOPIC_MAP）
├── 告诉你「文档该怎么写」          （DOC_STANDARD / DOC_CLASSIFICATION / 5 套模板）
└── 告诉你「文档债有哪些、怎么治」  （DOC_DEBT_INDEX / DOC_LIFECYCLE / QUALITY_AUDIT）

1-ARCHITECTURE/                    ← 架构主入口（SSoT 所在地）
└── SYSTEM_ARCHITECTURE_OVERVIEW.md v4.5  ← ★ 唯一架构事实源
    ├── L0/L1/L2 三层能力架构 + L2 内部新 SACG（S认知规划/A OKR验收/C执行驱动/G压缩沉淀）
    ├── 三大思维链 + 图结构压缩 BAC + 动态执行引擎
    ├── 认知系统 C1-C4 + 记忆进化 + 置信度门控
    └── 文档权威性与弃用指引（第16章）

各子系统 10/11/12/13/14/16-xxx/    ← 子系统级 5 文档标准
    └── README / ENGINEERING_INDEX / TECHNICAL_DESIGN / API_SPEC / CHANGELOG
```

---

## L0 — 顶层元文档

| 文档 | 路径 | 职责 |
|------|------|------|
| 项目入口 | [README.md](../README.md) | 极简入口，指向 0号系统 |
| 文档管理中枢 | [0-系统文档管理/README.md](./README.md) | 文档体系的元层管理（本目录说明） |
| 文档规范 | [0-系统文档管理/1-规范体系/DOC_STANDARD.md](./1-规范体系/DOC_STANDARD.md) | 文档编写规范 + 5 套模板 |
| 文档分类 | [0-系统文档管理/1-规范体系/DOC_CLASSIFICATION.md](./1-规范体系/DOC_CLASSIFICATION.md) | L0-L4 分级 + A/B/C 质量分级 |
| 技术债（代码） | [DEBT_INDEX.md](../DEBT_INDEX.md) v2.4 | 103 项代码债全景 + 8 分类 + 4 优先级 + 修复路线图 |
| 文档债 | [0-系统文档管理/3-文档治理/DOC_DEBT_INDEX.md](./3-文档治理/DOC_DEBT_INDEX.md) | 文档类债务登记与跟踪 |
| 贡献指南 | [CONTRIBUTING.md](../CONTRIBUTING.md) | 项目贡献流程 |

---

## L1 — 顶层架构与治理

| 文档 | 路径 | 职责 | 状态 |
|------|------|------|------|
| ★ **架构总览（SSoT）** | [1-ARCHITECTURE/SYSTEM_ARCHITECTURE_OVERVIEW.md](../1-ARCHITECTURE/SYSTEM_ARCHITECTURE_OVERVIEW.md) **v4.5** | **架构唯一事实源**：L0/L1/L2 三层 + L2 内部新 SACG + 认知 C1-C4 + 置信度门控 + 文档权威性指引 | ✅ 定稿 |
| ★ **三大业务闭环链 SPEC** | [1-ARCHITECTURE/SPEC-20261113-THREE-BUSINESS-CLOSED-LOOPS.md](../1-ARCHITECTURE/SPEC-20261113-THREE-BUSINESS-CLOSED-LOOPS.md) **v0.3.2** | 交易链/涌现链/执行链目标架构、权限矩阵、跨链事件与 join、能力包、MCP 投影、P0-P3 与 G-BCL-0—5；v0.2.0 关闭 4 项 P0，v0.3.0 补齐 P1-03~06，v0.3.1 登记 D1 缺口，v0.3.2 裁决 DEC-BCL-06=B+C 并落地契约 | 🔍 待复评 |
| **链能力包登记表** | [1-ARCHITECTURE/registry/capability_packages.yaml](../1-ARCHITECTURE/registry/capability_packages.yaml) **v0.1.0** | 6 条链能力包（全部 draft）+ mcp_projection；配套 `scripts/bcl_gate_check.py`（G-BCL 判定）、`fixtures/cross_chain_event.sample.json`、`36-通信系统层/signal_type_mapping.yaml` | ✅ Phase 0 已验证 |
| ★ **三大业务闭环链 评审** | [1-ARCHITECTURE/REVIEW-20261113-THREE-BUSINESS-CLOSED-LOOPS.md](../1-ARCHITECTURE/REVIEW-20261113-THREE-BUSINESS-CLOSED-LOOPS.md) **v1.0** | 条件通过；4 项 P0 阻断、10 项 P1、4 项 P2；DEC-BCL-01—05 裁决建议（3 接受 / 2 有条件接受） | 🔍 需复评 |
| ★ **三大业务闭环链 施工计划** | [1-ARCHITECTURE/PLAN-20261113-THREE-BUSINESS-CLOSED-LOOPS.md](../1-ARCHITECTURE/PLAN-20261113-THREE-BUSINESS-CLOSED-LOOPS.md) **v0.4.0** | Phase 0—6、16 个任务卡、5 个放行检查点、8 项风险；Phase 0 完成，Phase 1 契约已打通（B+C），G-BCL-1 仍 FAIL（执行层停在 X0 无成交） | 🟡 施工中 |
| **3+3 架构模块映射** | [1-ARCHITECTURE/3+3架构模块映射.md](../1-ARCHITECTURE/3+3架构模块映射.md) **v1.1** | L0/L1/L2 × 三大能力链模块归属，并链接三大业务闭环链编排 SPEC | 🟡 持续维护 |
| **五层工程护栏体系** | [1-ARCHITECTURE/ENGINEERING_GUARDRAIL_SYSTEM.md](../1-ARCHITECTURE/ENGINEERING_GUARDRAIL_SYSTEM.md) **v1.1** | Agent/人类协作产出代码的五层信任金字塔（代码库→静态分析→验证→prose→人工review），投入权重递减；L2 拆为 CI 快检 + 45 评测系统终审（终审口径采用 45 SPEC E-H1~E-H5）；含 §0.3 实测基线、§3 架构层验收测试集 A1–A6、P0-地基 前置门与规则台账；对齐 ASSESSMENT-20261126 的 M1–M3 | 📝 待评审 |
| **Rust 热点评估与试点 SPEC** | [1-ARCHITECTURE/v2/SPEC-20261129-RUST-热点评估与试点-v0.1.md](../1-ARCHITECTURE/v2/SPEC-20261129-RUST-热点评估与试点-v0.1.md) **v0.1** | Python 大脑 + Rust 肌肉 + 语言无关契约；首个试点=54 MERS 统计核(PyO3)；含实测基线(N=100k：rolling_volatility 184.8ms)、候选热点 P0/P1/P2、前置条件(G-LANG/Arrow IPC)、迁移纪律；规划已确认未改生产码 | 🟡 规划（试点 S2） |
| （历史归档）旧模块化架构 | [1-ARCHITECTURE/WORKBUDDY_OS_MODULAR_ARCHITECTURE.md](../1-ARCHITECTURE/WORKBUDDY_OS_MODULAR_ARCHITECTURE.md) v1.1 | TS 视角早期设计，仅作迁移参考，**所有决策以 v4.5 为准** | 📦 已归档（已加横幅） |
| （历史归档）旧总览 | [1-ARCHITECTURE/README.md](../1-ARCHITECTURE/README.md) | 描述旧"六大核心系统"，与实际子系统目录 10-16 不匹配 | 📦 已被 v4.2 取代（已加横幅） |
| 治理章程 | [2-GOVERNANCE/GOVERNANCE_CHARTER.md](../2-GOVERNANCE/GOVERNANCE_CHARTER.md) | 系统根本大法（宪法级） | ✅ |
| 治理系统 | [2-GOVERNANCE/GOVERNANCE_SYSTEM.md](../2-GOVERNANCE/GOVERNANCE_SYSTEM.md) | 六部门 + 双中台 + 四层合规体系设计 | 🟡 部分 |
| 合规规则 | [2-GOVERNANCE/COMPLIANCE_RULES.md](../2-GOVERNANCE/COMPLIANCE_RULES.md) | 合规检查清单 | 🟡 部分 |
| 审计日志 | [2-GOVERNANCE/AUDIT_LOGS.md](../2-GOVERNANCE/AUDIT_LOGS.md) | 审计记录 | ⚠️ |
| ★ **环境变量与密码登记表** | [0-系统文档管理/ENV_REGISTRY.md](./ENV_REGISTRY.md) **v1.2** | **全系统密钥唯一查询入口**：云端 16 处 env/凭据位置 + 变量总表 + 现存问题；只登记路径不存明文 | ✅ 实测 |
| 知识库入口 | [2-KNOWLEDGE/INDEX.md](../2-KNOWLEDGE/INDEX.md) | 交易/技术/理论领域知识库 | ✅ |
| 记忆系统架构 | [4-MEMORY/MEMORY_SYSTEM_ARCHITECTURE.md](../4-MEMORY/MEMORY_SYSTEM_ARCHITECTURE.md) v5.0 · [4-MEMORY/6-应用记忆索引/MEMORY_INTERFACE_SPEC.md](../4-MEMORY/6-应用记忆索引/MEMORY_INTERFACE_SPEC.md) | 双层架构（总记忆+应用记忆）+ 7+2 接口契约 + 贝叶斯进化 v5 | 🟡 参考 SSoT v4.5 第7章（认知 C1-C4） |
| 业务管理 | [5-BUSINESS/BUSINESS_SYSTEM.md](../5-BUSINESS/BUSINESS_SYSTEM.md) | 业务运营系统设计 | ⚠️ |
| 交易中台 | [6-TRADING/TRADING_SYSTEM.md](../6-TRADING/TRADING_SYSTEM.md) | A0-A9 交易流水线与 SKILL 引擎 | 🟡 |
| 前端系统 (3.0) | ~~3-FRONTEND/FRONTEND_SYSTEM.md~~ v3.0 | 3.0 旧前端已删除（2026-11-13），替代为 3.1-FRONTEND | ❌ 已删除 |
| ★ **前端系统 (3.1)** | [3.1-FRONTEND/docs/v3-frontend-architecture.md](../3.1-FRONTEND/docs/v3-frontend-architecture.md) **v3.1** | **3.1 前端技术文档**：L0/L1/L2 意图路由 + 56页面+100+组件+12Store+96+API+P0-P3已全部完成（§3.2 旧 SACG 已更新指向 SSoT v4.2） | ✅ 已实现 |
| 前端系统 README | [3.1-FRONTEND/README.md](../3.1-FRONTEND/README.md) | 3.1 项目说明、快速开始、目录结构 | ✅ |
| ★ **3.1 前端改建 SPEC** | [3.1-FRONTEND/docs/SPEC-20261111-前端交互内核与设计系统改建.md](../3.1-FRONTEND/docs/SPEC-20261111-前端交互内核与设计系统改建.md) **v0.1.0** | 交互内核（part/ToolCard/PlanCard）+ 设计 token + 壳层合一，P0/P1/P2 与 A1-A10 验收 | 📝 待评审 |
| ★ **SPEC-A 唯一壳收口与流式传输治理** | [3.1-FRONTEND/docs/SPEC-20261111-A-唯一壳收口与流式传输治理.md](../3.1-FRONTEND/docs/SPEC-20261111-A-唯一壳收口与流式传输治理.md) **v0.1.0** | Agent/Board 归位 + 任务流/monitor 流单例 + REST 传输统一 + 构建门禁，G1-G6/T-A1~T-A7 | 📝 待评审 |
| ★ **SPEC-B 交互内核与会话可用性** | [3.1-FRONTEND/docs/SPEC-20261111-B-交互内核与会话可用性.md](../3.1-FRONTEND/docs/SPEC-20261111-B-交互内核与会话可用性.md) **v0.1.0** | AgentPart/PartRenderer/ToolCard/PlanCardView + 会话持久化/虚拟化/输入器/⌘K，G-B1~G-B8 | 📝 待评审 |
| ★ **SPEC-C 契约与传输治理** | [3.1-FRONTEND/docs/SPEC-20261111-C-契约与传输治理.md](../3.1-FRONTEND/docs/SPEC-20261111-C-契约与传输治理.md) **v0.1.0** | 信封/错误码/SSE v1/PlanCard 漂移/Query/鉴权/认知-DSH 代理/边界门禁，G-C1~G-C8 | 📝 待评审 |
| ★ **SPEC 新闻模块独立与头条外链** | [3.1-FRONTEND/docs/SPEC-20261115-新闻模块独立与头条外链.md](../3.1-FRONTEND/docs/SPEC-20261115-新闻模块独立与头条外链.md) **v0.2.0** | 新闻 tab 提升为与基本面同级的 `/dashboard/news` 一级入口 + Top3 头条 `source_url` 外链（含 http(s) 守卫），G1~G6；零后端/零契约变更 | ✅ 已实施 |
| ★ **DESIGN 经济日历与预测市场独立** | [3.1-FRONTEND/docs/DESIGN-20261205-经济日历与预测市场模块独立-v0.1.md](../3.1-FRONTEND/docs/DESIGN-20261205-经济日历与预测市场模块独立-v0.1.md) **v0.1** | 经济日历/预测市场/事件推理从基本面拆为一级入口 `/dashboard/calendar-events`（3 子 tab：总览/预测市场/推演）+ 旧深链重定向；后端零契约变更。设计图 [SVG](../3.1-FRONTEND/docs/DESIGN-20261205-经济日历与预测市场模块独立-v0.1.svg) | ✅ 已实施 |
| ★ **L0 接口规范（含 As-Of 回放）** | [34-前端应用训练系统/L0-接口规范-fetchContext.md](../34-前端应用训练系统/L0-接口规范-fetchContext.md) **v0.3** | 10 scope 收敛 + `datacenter.series` 登记 + §6 As-Of vintage 语义（`observed_at <= as_of`、fail-closed、回填限制） | ✅ 已实施 |
| ★ **L0/L1/L2 路由边界与认知裁决** | [34-前端应用训练系统/SPEC-v1.4-L0L1L2-路由边界与认知裁决.md](../34-前端应用训练系统/SPEC-v1.4-L0L1L2-路由边界与认知裁决.md) **v1.4-r4** | L1 四闸能力边界 + 数据类/语义类双通道（`channel` 字段）+ 认知裁决下移 + 10 条判定表 + A1-A11 门禁 + §7.1 E1 策略对比实验（**已执行：0/54 通过硬门 → 不切换策略**）+ §9.3 E2 复合检测（D5 规则 78.8%/2.0%）与建议器实盘（报告 [E1-REPORT.md](../34-前端应用训练系统/eval-results/20261116/E1-REPORT.md) / [E2-REPORT.md](../34-前端应用训练系统/eval-results/20261116/E2-REPORT.md)） | 📝 待复审 |
| ★ **L1 意图训练模式** | [34-前端应用训练系统/SPEC-v1.6-L1意图训练模式.md](../34-前端应用训练系统/SPEC-v1.6-L1意图训练模式.md) **v1.0** | T0 四源数据+状态机+防泄漏 / T1 阈值·margin·uplift 校准 / T2 三层评测（in-dist·OOD·holdout，bootstrap+McNemar）/ T3 G1–G8 发布门禁+快照回滚；以 OOD 替代 378/378 自证 | 📝 待评审 |
| ★ **SKILL 编排主 SPEC** | [1-ARCHITECTURE/specs/DREAMOS_SKILL_ORCHESTRATION_SPEC.md](../1-ARCHITECTURE/specs/DREAMOS_SKILL_ORCHESTRATION_SPEC.md) | HC-1~HC-9 硬约束 + 三路径编排 + M2五组件 + 8.1 F1-F20 | ✅ 落地中 |
| ★ **SKILL 模仿进化 SPEC** | [1-ARCHITECTURE/specs/SKILL_IMITATION_EVOLUTION_SPEC.md](../1-ARCHITECTURE/specs/SKILL_IMITATION_EVOLUTION_SPEC.md) **v0.3** | 路径B模仿+路径C联网兜底+ImitationCounter+token埋点 | ✅ 172/172 GREEN |
| ★ **广义认知系统协作** | [35-广义认知系统协作模块/README.md](../35-广义认知系统协作模块/README.md) · [INDEX.md](../35-广义认知系统协作模块/INDEX.md) | 跨系统协作设计 SSoT：SPEC 收敛 + 协作接口契约 + PoE 统一框架（纯文档统筹层，不含代码） | ✅ v1.6（契约治理已落地） |
| ★ **L2 系统架构能力总纲** | [1-ARCHITECTURE/specs/SPEC-SYSTEM-ARCH-CAPABILITY-v1.0.md](../1-ARCHITECTURE/specs/SPEC-SYSTEM-ARCH-CAPABILITY-v1.0.md) **v1.2.6** | 四平面 + 一生态；SACG/DSH 挂载；不确定性裁决 U0–U3；认知/残差/进化；GateFlow 与 Agent 治理 | ✅ 定稿（P0–P2.5 全闭环） |
| ★ **架构能力落地清单** | [1-ARCHITECTURE/specs/TASKS-20261118-系统架构能力落地清单.md](../1-ARCHITECTURE/specs/TASKS-20261118-系统架构能力落地清单.md) **v1.0** | W0–W5 分波任务、进度标注、验收证据、归档结论 | ✅ 已归档 |
| ★ **工作门禁制度调研** | [46-DSH架构/docs/tech/RESEARCH-GATE-INSTITUTIONS-v0.1.md](../46-DSH架构/docs/tech/RESEARCH-GATE-INSTITUTIONS-v0.1.md) **v0.2** | 管理制度 ↔ 飞书 ↔ GateFlow 对照；12 条流程校验；反模式 | ✅ 调研完成 |

---

## L2 — 子系统文档（9 个交易子系统）

> 每个子系统遵循 [DOC_STANDARD.md](./1-规范体系/DOC_STANDARD.md) 规范，5 文档齐全。

### 10-经典指标系统

| 文档 | 路径 | 版本 |
|------|------|------|
| README | [10-经典指标系统/README.md](../10-经典指标系统/README.md) | - |
| 工程索引 | [10-经典指标系统/docs/ENGINEERING_INDEX.md](../10-经典指标系统/docs/ENGINEERING_INDEX.md) | v1.1 |
| 技术设计 | [10-经典指标系统/docs/TECHNICAL_DESIGN.md](../10-经典指标系统/docs/TECHNICAL_DESIGN.md) | v2.0 |
| 接口规格 | [10-经典指标系统/docs/API_SPEC.md](../10-经典指标系统/docs/API_SPEC.md) | v1.1 |
| 变更日志 | [10-经典指标系统/docs/CHANGELOG.md](../10-经典指标系统/docs/CHANGELOG.md) | v1.1 |

### 11-易经推理系统

| 文档 | 路径 | 版本 |
|------|------|------|
| README | [11-易经推理系统/README.md](../11-易经推理系统/README.md) | - |
| 工程索引 | [11-易经推理系统/docs/ENGINEERING_INDEX.md](../11-易经推理系统/docs/ENGINEERING_INDEX.md) | v3.6 |
| 技术设计 | [11-易经推理系统/docs/TECHNICAL_DESIGN.md](../11-易经推理系统/docs/TECHNICAL_DESIGN.md) | v4.6.1 |
| 接口规格 | [11-易经推理系统/docs/API_SPEC.md](../11-易经推理系统/docs/API_SPEC.md) | v2.9 |
| 变更日志 | [11-易经推理系统/docs/CHANGELOG.md](../11-易经推理系统/docs/CHANGELOG.md) | v4.5.0 |

### 12-三屏趋势系统

| 文档 | 路径 | 版本 |
|------|------|------|
| README | [12-三屏趋势系统/README.md](../12-三屏趋势系统/README.md) | - |
| 工程索引 | [12-三屏趋势系统/docs/ENGINEERING_INDEX.md](../12-三屏趋势系统/docs/ENGINEERING_INDEX.md) | v4.0.0 |
| 技术设计 | [12-三屏趋势系统/docs/TECHNICAL_DESIGN.md](../12-三屏趋势系统/docs/TECHNICAL_DESIGN.md) | v4.0 |
| 接口规格 | [12-三屏趋势系统/docs/API_SPEC.md](../12-三屏趋势系统/docs/API_SPEC.md) | v4.0.0 |
| 变更日志 | [12-三屏趋势系统/docs/CHANGELOG.md](../12-三屏趋势系统/docs/CHANGELOG.md) | v4.0.0 |

### 13-通用风控模块

| 文档 | 路径 | 版本 |
|------|------|------|
| README | [13-通用风控模块/README.md](../13-通用风控模块/README.md) | - |
| 工程索引 | [13-通用风控模块/docs/ENGINEERING_INDEX.md](../13-通用风控模块/docs/ENGINEERING_INDEX.md) | v1.5.0 |
| 技术设计 | [13-通用风控模块/docs/TECHNICAL_DESIGN.md](../13-通用风控模块/docs/TECHNICAL_DESIGN.md) | v1.5.0（2026-12-01 复核） |
| 接口规格 | [13-通用风控模块/docs/API_SPEC.md](../13-通用风控模块/docs/API_SPEC.md) | v1.5.0 |
| 变更日志 | [13-通用风控模块/docs/CHANGELOG.md](../13-通用风控模块/docs/CHANGELOG.md) | v1.5.0 + 文档对齐 |
| 13/16/22 整合 SPEC | [13-通用风控模块/docs/SPEC-20261114-13-16整合与执行器收口.md](../13-通用风控模块/docs/SPEC-20261114-13-16整合与执行器收口.md) | v1.0 |

### 14-V15经典马丁策略（标杆）

| 文档 | 路径 | 版本 |
|------|------|------|
| README | [14-V15经典马丁策略/README.md](../14-V15经典马丁策略/README.md) | - |
| 工程索引 | [14-V15经典马丁策略/docs/ENGINEERING_INDEX.md](../14-V15经典马丁策略/docs/ENGINEERING_INDEX.md) | v5.1 |
| 技术设计 | [14-V15经典马丁策略/docs/TECHNICAL_DESIGN.md](../14-V15经典马丁策略/docs/TECHNICAL_DESIGN.md) | v5.1 |
| 接口规格 | [14-V15经典马丁策略/docs/API_SPEC.md](../14-V15经典马丁策略/docs/API_SPEC.md) | v3.1 |
| 变更日志 | [14-V15经典马丁策略/docs/CHANGELOG.md](../14-V15经典马丁策略/docs/CHANGELOG.md) | v5.1 |

### 16-调控系统

| 文档 | 路径 | 版本 |
|------|------|------|
| README | [16-调控系统/README.md](../16-调控系统/README.md) | - |
| 工程索引 | [16-调控系统/docs/ENGINEERING_INDEX.md](../16-调控系统/docs/ENGINEERING_INDEX.md) | v2.0 |
| 技术设计 | [16-调控系统/docs/TECHNICAL_DESIGN.md](../16-调控系统/docs/TECHNICAL_DESIGN.md) | v2.0 |
| 接口规格 | [16-调控系统/docs/API_SPEC.md](../16-调控系统/docs/API_SPEC.md) | v2.0 |
| 变更日志 | [16-调控系统/docs/CHANGELOG.md](../16-调控系统/docs/CHANGELOG.md) | v2.0 |

### 17-V4波浪策略系统

| 文档 | 路径 | 版本 |
|------|------|------|
| README | [17-v4-wave-strategy/README.md](../17-v4-wave-strategy/README.md) | v1.0 |
| 工程索引 | [17-v4-wave-strategy/docs/ENGINEERING_INDEX.md](../17-v4-wave-strategy/docs/ENGINEERING_INDEX.md) | v1.0 |
| 技术设计 | [17-v4-wave-strategy/docs/TECHNICAL_DESIGN.md](../17-v4-wave-strategy/docs/TECHNICAL_DESIGN.md) | v1.0 |
| 接口规格 | [17-v4-wave-strategy/docs/API_SPEC.md](../17-v4-wave-strategy/docs/API_SPEC.md) | v1.0 |
| 变更日志 | [17-v4-wave-strategy/docs/CHANGELOG.md](../17-v4-wave-strategy/docs/CHANGELOG.md) | v1.0 |

### 23-四层闭环自进化交易架构

| 文档 | 路径 | 版本 |
|------|------|------|
| 技术设计 | [23-四层闭环自进化交易架构/docs/TECHNICAL_DESIGN.md](../23-四层闭环自进化交易架构/docs/TECHNICAL_DESIGN.md) | v1.17 |
| 接口规格 | [23-四层闭环自进化交易架构/docs/API_SPEC.md](../23-四层闭环自进化交易架构/docs/API_SPEC.md) | v1.1 |
| 变更日志 | [23-四层闭环自进化交易架构/docs/CHANGELOG.md](../23-四层闭环自进化交易架构/docs/CHANGELOG.md) | v1.55 |
| SPEC（数据层夯实） | [SPEC-20261211-八维数据层夯实-v0.1.md](../23-四层闭环自进化交易架构/docs/SPEC-20261211-八维数据层夯实-v0.1.md) | v0.1（已实施，云端 `8502774fd0`） |
| 数据源矩阵（八维） | [DATASOURCE-20261211-八维因子历史源矩阵-v0.1.md](../23-四层闭环自进化交易架构/docs/DATASOURCE-20261211-八维因子历史源矩阵-v0.1.md) | v0.1（冻结） |
| SPEC（C2 情绪叙事扩容） | [SPEC-20261212-C2情绪叙事扩容-v0.2.md](../23-四层闭环自进化交易架构/docs/SPEC-20261212-C2情绪叙事扩容-v0.2.md) | v0.2（T0–T6 已实施） |
| PLAN（C2 情绪叙事扩容） | [PLAN-20261212-C2情绪叙事扩容实施-v0.2.md](../23-四层闭环自进化交易架构/docs/PLAN-20261212-C2情绪叙事扩容实施-v0.2.md) | v0.2 |
| RESEARCH（C2 情绪叙事扩容） | [RESEARCH-20261212-C2情绪叙事扩容调研评估-v0.1.md](../23-四层闭环自进化交易架构/docs/RESEARCH-20261212-C2情绪叙事扩容调研评估-v0.1.md) | v0.1 |
| ★ 交易主链 SSoT | [TRADING_FRAMEWORK_AND_SIGNAL_FLOW.md](../23-四层闭环自进化交易架构/docs/TRADING_FRAMEWORK_AND_SIGNAL_FLOW.md) | v1.6 |
| 架构与信号决策 | [ARCH-20261204-23域设计架构与信号决策梳理.md](../23-四层闭环自进化交易架构/docs/ARCH-20261204-23域设计架构与信号决策梳理.md) | v0.15（§17 总架构对齐） |
| 八维动态力学 SPEC | [SPEC-20261205-八维动态力学与最小阻力闭环-v0.2.md](../23-四层闭环自进化交易架构/SPEC-20261205-八维动态力学与最小阻力闭环-v0.2.md) | v0.2（CONDITIONAL） |
| 八维动态力学 Plan | [PLAN-20261205-八维动态力学与最小阻力闭环-v0.2.md](../23-四层闭环自进化交易架构/PLAN-20261205-八维动态力学与最小阻力闭环-v0.2.md) | v0.2（待确认，仅 Phase 1 只读） |
| 八维方案评审 | [SPEC-REVIEW-20261205-八维动态力学闭环-v0.2.md](../23-四层闭环自进化交易架构/docs/SPEC-REVIEW-20261205-八维动态力学闭环-v0.2.md) | CONDITIONAL |
| 八维闭环架构图 | [ARCH-20261205-八维动态力学闭环.svg](../23-四层闭环自进化交易架构/docs/ARCH-20261205-八维动态力学闭环.svg) | v0.2（规划目标态） |
| SPEC | `2-KNOWLEDGE/_analysis/SPEC-交易知识构建双通道方案.md`（目录被 gitignore，本地草稿） | v1.0（已完成） |
| SPEC（Dimension-MoE） | [23-四层闭环自进化交易架构/docs/SPEC-DimensionMoE-20261203.md](../23-四层闭环自进化交易架构/docs/SPEC-DimensionMoE-20261203.md) | 2026-12-04（含云端候选训练清单） |
| C6/C7/news 数据诊断 | [23-四层闭环自进化交易架构/docs/RESEARCH-20261203-C6C7news-data-dimension.md](../23-四层闭环自进化交易架构/docs/RESEARCH-20261203-C6C7news-data-dimension.md) | 2026-12-03 |
| C6 overlay 回测 | [23-四层闭环自进化交易架构/docs/RESULT-20261204-C6-overlay.md](../23-四层闭环自进化交易架构/docs/RESULT-20261204-C6-overlay.md) | 2026-12-04（NO-GO） |
| news 历史回填 | [23-四层闭环自进化交易架构/docs/RESEARCH-20261204-news-backfill.md](../23-四层闭环自进化交易架构/docs/RESEARCH-20261204-news-backfill.md) | 2026-12-04（FEASIBLE） |
| C7 dominance 数据核查 | [23-四层闭环自进化交易架构/docs/RESEARCH-20261204-c7-dominance.md](../23-四层闭环自进化交易架构/docs/RESEARCH-20261204-c7-dominance.md) | 2026-12-04（无长历史） |
| SPEC（做空疏通） | [23-四层闭环自进化交易架构/docs/SPEC-自进化系统做空能力疏通探讨.md](../23-四层闭环自进化交易架构/docs/SPEC-自进化系统做空能力疏通探讨.md) | v0.2（执行层集成完成 2026-10-09） |
| REA设计增强任务 | [23-四层闭环自进化交易架构/docs/REA设计增强任务清单.md](../23-四层闭环自进化交易架构/docs/REA设计增强任务清单.md) | v1.0（T2.1-T2.3完成 2026-10-10） |
| SPEC（金融逆向推导） | [23-四层闭环自进化交易架构/docs/SPEC-金融逆向推导子系统.md](../23-四层闭环自进化交易架构/docs/SPEC-金融逆向推导子系统.md) | v0.1（P0 ReverseDeriver完成 2026-10-10） |
| Evidence-First增强 | [4-MEMORY/docs/Evidence-First增强任务清单.md](../4-MEMORY/docs/Evidence-First增强任务清单.md) | v1.0（T1.1-T1.4完成 2026-10-10） |
| 33-REA逆向解析工程（核心SPEC） | [33-REA逆向解析工程/SPEC.md](../33-REA逆向解析工程/SPEC.md) | v0.1（P0核心完成 2026-10-10） |
| ★ PoE 设计哲学 | [33-REA逆向解析工程/DESIGN-PHILOSOPHY-PoE.md](../33-REA逆向解析工程/DESIGN-PHILOSOPHY-PoE.md) | **v1.1**（AI 编码时代的工程证明协议，已通过同行评审） |
| ★ PoE 假设验证 | [33-REA逆向解析工程/HYPOTHESIS-VERIFICATION-PoE.md](../33-REA逆向解析工程/HYPOTHESIS-VERIFICATION-PoE.md) | v1.1（w1权重+门禁阈值可证伪性验证，含统计合规性） |
| ★ PoE 同行评审 | [33-REA逆向解析工程/PEER-REVIEW-PoE.md](../33-REA逆向解析工程/PEER-REVIEW-PoE.md) | v1.0（四角色评审+7模式阻断，决议：修改后接受） |
| PoE 工程实践复现器 SPEC | [33-REA逆向解析工程/SPEC-工程实践复现器.md](../33-REA逆向解析工程/SPEC-工程实践复现器.md) | v0.3（设计决策还原+演化叙事+方法论抽象+AI审计） |
| PoE 工程实践复现器 TASKS | [33-REA逆向解析工程/TASKS-工程实践复现器.md](../33-REA逆向解析工程/TASKS-工程实践复现器.md) | v1.0（8任务，依赖链已规划） |
| ★ SPEC-33-D REA as L0 MCP | [33-REA逆向解析工程/SPEC-33-D-REA作为L0MCP的工程开发协作.md](../33-REA逆向解析工程/SPEC-33-D-REA作为L0MCP的工程开发协作.md) | v0.1.0（P0+P1 已落地，301 passed） |
| ★ SPEC-33-E LLM 混合层 | [33-REA逆向解析工程/SPEC-33-E-LLM混合层-假设生成与PoE裁判.md](../33-REA逆向解析工程/SPEC-33-E-LLM混合层-假设生成与PoE裁判.md) | v0.1.1（🚧 P0 已落地：假设契约+PoE裁判+cognitive_hint；P1/P2 待开工） |
| ★ SPEC-33-F REA 能力增强 | [33-REA逆向解析工程/SPEC-33-F-REA能力增强.md](../33-REA逆向解析工程/SPEC-33-F-REA能力增强.md) | v0.2.0（📝 待评审；含上游核实 §0.6，20 任务 P0/P1/P2） |
| ★ SPEC-33-G 反思进化与分层自更新 | [33-REA逆向解析工程/SPEC-33-G-反思进化与策略晋级.md](../33-REA逆向解析工程/SPEC-33-G-反思进化与策略晋级.md) | v0.4.2（🟡 部分落地；L2-1~L2-12 + §2.11.8 权限切分 + §2.11.9 测量审计；17 任务；ADR-001 灰度） |
| SKILL dream-rea-architecture-query | `.trae/skills/dream-rea-architecture-query/SKILL.md` | v1.0.0（何时调用/token纪律/认知闭环） |

### 49-交易框架协议

| 文档 | 路径 | 版本 |
|------|------|------|
| SPEC（交易契约域 SSoT） | [49-交易框架协议/SPEC.md](../49-交易框架协议/SPEC.md) | v0.14.3 |
| ADR-0001 契约冻结 | [49-交易框架协议/docs/adr/ADR-0001-freeze-trading-contracts-v1.md](../49-交易框架协议/docs/adr/ADR-0001-freeze-trading-contracts-v1.md) | accepted |
| ADR-0002 双决策链 | [49-交易框架协议/docs/adr/ADR-0002-dual-decision-chain.md](../49-交易框架协议/docs/adr/ADR-0002-dual-decision-chain.md) | accepted |
| 双决策链终审报告 | [49-交易框架协议/docs/reviews/REVIEW-2026-11-08-dual-chain-final.md](../49-交易框架协议/docs/reviews/REVIEW-2026-11-08-dual-chain-final.md) | 2026-11-08（通过，P1×3 已回填） |
| 开关注册表 | [49-交易框架协议/docs/SWITCH_REGISTRY.md](../49-交易框架协议/docs/SWITCH_REGISTRY.md) | v1 |

### 50-NN主矛盾评估器

| 文档 | 路径 | 版本 |
|------|------|------|
| SPEC | [50-NN主矛盾评估器/SPEC.md](../50-NN主矛盾评估器/SPEC.md) | v0.2.1（2026-11-27 回填：云端每 5 分钟运行、285 测试全绿；70 标的 `live:50-bypass`，BTC/ETH/SOL 归 23-gateway；paper 与 live 双轨记录） |
| SPEC-M4 | [50-NN主矛盾评估器/SPEC-M4-48信号消费与因子先验接入.md](../50-NN主矛盾评估器/SPEC-M4-48信号消费与因子先验接入.md) | v0.7（40 因子先验 overlay 已上线云端：coef 0.10 / 单笔 ≤100 USDT / attribution 归因） |

### 52-LobeHub 协议集成

| 文档 | 路径 | 版本 |
|------|------|------|
| SPEC（协议层 SSoT） | [52-lobehub协议集成/SPEC.md](../52-lobehub协议集成/SPEC.md) | v0.12.0（Phase 0/1/3/4/4.5/4.6/5.1 已实施；Phase 5 限量；桥已常态运转；Phase 2 待定） |
| 使用说明 README | [52-lobehub协议集成/README.md](../52-lobehub协议集成/README.md) | v0.12.0（目录/快速开始/环境变量/已知限制） |
| 工程文档（五文档标准） | [52-lobehub协议集成/docs/](../52-lobehub协议集成/docs/) | ENGINEERING_INDEX / TECHNICAL_DESIGN / API_SPEC / CHANGELOG（5/5 齐全） |
| 架构调研与评审 | [52-lobehub协议集成/REVIEW-20261111-LobeHub代码架构调研与SPEC评审.md](../52-lobehub协议集成/REVIEW-20261111-LobeHub代码架构调研与SPEC评审.md) | 2026-11-11（R1-R9 已闭环） |
| 协议层能力件 | [3.1-FRONTEND/src/lib/agent/](../3.1-FRONTEND/src/lib/agent/) | mcp-client / providers / plancard / plan-variant / distill-outbox（各带 vitest） |
| 脑暴编排器 | [52-lobehub协议集成/orchestrator/](../52-lobehub协议集成/orchestrator/) | router r9-v1 / scoring（T1 跨侧 + G4 三档）/ domain_eval / adjudicator / live_policy（95 tests） |
| 实盘出关 ADR | [52-lobehub协议集成/decisions/ADR-001-脑暴出关.md](../52-lobehub协议集成/decisions/ADR-001-脑暴出关.md) | 2026-11-11（已采纳灰度：auditor + 1 次/周 + 只执行 dispatch 胜方） |
| 蒸馏桥 | [52-lobehub协议集成/bridge/distill_bridge.py](../52-lobehub协议集成/bridge/distill_bridge.py) | 20 tests；积压已消化（52 写 / 36 去重）；每日守护 `ops/supervisor.py` |

### 54-L1架构能力聚合层

| 文档 | 路径 | 版本 |
|------|------|------|
| 母 SPEC（L1 能力聚合层） | [54-L1架构能力聚合层/SPEC-54-L1架构能力聚合层.md](../54-L1架构能力聚合层/SPEC-54-L1架构能力聚合层.md) | v1.46（S1–S3 已落地；能力登记表扩至 D-G 组；MERS/Discovery 与二维 T2 待开） |
| L1 跨域协同聚合 SPEC | [54-L1架构能力聚合层/SPEC-54-L1跨域协同聚合-v0.1.md](../54-L1架构能力聚合层/SPEC-54-L1跨域协同聚合-v0.1.md) | v0.1（三链能力地图对齐看板；V1 跨域检索/V2 联想聚合/G3 工作流 MVP 18 测试全过；附录含关联规则/协同过滤/ANN/LTR 调研） |
| 统计图表化 SPEC（T1–T4 图 + L1 三层） | [54-L1架构能力聚合层/SPEC-54-统计图表化能力.md](../54-L1架构能力聚合层/SPEC-54-统计图表化能力.md) | v0.22（P0 六项 + L1D-03…09 + L1X-01…04 + DOC-01/02 全部验收；L1S-03…06 四项待办：新闻出口/制品落盘/T4 消费/状态刷新） |
| 能力卡片全景接入 SPEC（消费侧） | [54-L1架构能力聚合层/SPEC-54-能力卡片全景接入.md](../54-L1架构能力聚合层/SPEC-54-能力卡片全景接入.md) | v1.0（94 项 schema + `op=resolve` 装配器 + R3b 持久化 + R6 60s 缓存/日聚合分档 P95 报表/5 分钟告警 + AC1–AC10 全绿；常驻 resolve worker 热请求 0.05s；AC2 六型取证归档 `acceptance_bundles/20261116_spec54_ac2/`） |
| 剩余能力放开与产物落盘 SPEC | [54-L1架构能力聚合层/SPEC-54c-剩余能力放开与产物落盘.md](../54-L1架构能力聚合层/SPEC-54c-剩余能力放开与产物落盘.md) | v0.1（E14/G21/G23/A14/A16 全部 `code=ok`；E19 `lights_latest.json`+`lights_daily.jsonl`、K02 `reports/discovery/20261117-0150/` 已落盘；矩阵 ok 82→87；云端双实例取证） |
| 卡片动态推荐 SPEC | [54-L1架构能力聚合层/SPEC-54d-卡片动态推荐.md](../54-L1架构能力聚合层/SPEC-54d-卡片动态推荐.md) | v0.1（默认「推荐卡片」tab 6 张价格信号卡；`card_recommender.py` 回测打分 + `GET/POST /api/visual/cards/recommend` 动态刷新；云端 20 日胜率 50.6%–54.7%，n=644–1747，6 卡 resolve 全 ok） |
| 延续性统计分析 SPEC（T0） | [54-L1架构能力聚合层/SPEC-54-延续性统计分析模块.md](../54-L1架构能力聚合层/SPEC-54-延续性统计分析模块.md) | v1.6（T0 已实现，T2/D-E14 一维首版） |
| 技术设计 | [54-L1架构能力聚合层/docs/TECHNICAL_DESIGN.md](../54-L1架构能力聚合层/docs/TECHNICAL_DESIGN.md) | 门禁/信封/能力层分工 |
| 方法库 SSoT | [54-L1架构能力聚合层/docs/METHOD_LIBRARY.md](../54-L1架构能力聚合层/docs/METHOD_LIBRARY.md) | 方法编号 I35–I39 冲突已修正 |
| 能力清单（可见性） | [54-L1架构能力聚合层/capability_manifest.yaml](../54-L1架构能力聚合层/capability_manifest.yaml) | 48 出口（含 D-E15–D-E19 交易层出口与并行线 D-G16/G19/G20/G23、D-J02/J04），`visibility: public\|internal`（ADR-V14） |
| 评审报告 | [54-L1架构能力聚合层/SPEC评审报告-统计图表化能力-v0.1.md](../54-L1架构能力聚合层/SPEC评审报告-统计图表化能力-v0.1.md) | 2026-11-15（有条件通过 4.38/5） |
| **L1 交易层 SPEC（双维度）** | [54-L1架构能力聚合层/SPEC-54-L1交易层.md](../54-L1架构能力聚合层/SPEC-54-L1交易层.md) | v0.16（交易链路闭环 + 前端图表；五类龙头资产池 v2 核心 8 + 扩展 20 标的 / chart_weights·light_weights / D-E15–E19 / **§4.0 方法基座硬约束** / LT-G1–G13；P0-0…P0-5 + P1-2 已落地；v0.11–v0.16：`calibrate_light` 阈值标定 + `light_history` 45 期池化 + I39→`cycle` + D-E11/foresight 收益口径修复 + `conflict` VIX 旗标接线 + **LTL-16 关闭：行级合成口径阈值 `0.764706/0.572400` 已回写** + **v0.16 I36 接线（证据 + `forward_dispersion_wide`，不进轴）与 inertia 触顶排查结论**；LTL-09/10/11/15/18 待开） |
| L1 交易层资产池配置 | [54-L1架构能力聚合层/config/asset_pool.yaml](../54-L1架构能力聚合层/config/asset_pool.yaml) | v2（核心 8 锚定 + `extended_anchors` 20 + 五类 `view_class` + `pools.default(12)/extended` + per-anchor `history.min_rows`） |
| L1 交易层图表权重 | [54-L1架构能力聚合层/config/chart_weights.yaml](../54-L1架构能力聚合层/config/chart_weights.yaml) | `cw-1.0.0`（成员权重 12 / 五类 views / light_weights 4 轴 / 阈值 `lit=0.764706`·`warm=0.572400`（2026-11-15 行级合成标定）；默认 `on`，与交易 axis_weights 三权分立） |
| L1 交易层聚合图表 | [54-L1架构能力聚合层/l1agg/capabilities/aggregate.py](../54-L1架构能力聚合层/l1agg/capabilities/aggregate.py) | `D-E16` 聚合曲线（rebase→加权→EMA26，逐点 coverage）+ `D-E17` 类别看板（固定 19 列） |
| L1 交易层点亮投影 | [54-L1架构能力聚合层/l1agg/capabilities/lights.py](../54-L1架构能力聚合层/l1agg/capabilities/lights.py) | `D-E19` 轴级点亮（五档 `lit/warm/dim/conflict/unavailable`，轴值零重算，`data.lights` 随信封） |
| L1 交易层资金流导图 | [54-L1架构能力聚合层/l1agg/capabilities/flow.py](../54-L1架构能力聚合层/l1agg/capabilities/flow.py) | `D-E18` 资金流向导图（`flow` 边 5 键 + `meta.flows[]`；无流数据降级 `corr`-only，不伪造边） |
| L1 批量回放与复盘表 | [54-L1架构能力聚合层/l1agg/trading/batch.py](../54-L1架构能力聚合层/l1agg/trading/batch.py) | `batch_replay` 多标的回放汇总（不合并组合信号）+ `review_table` 按类复盘 6 列（内部视图） |
| L1 交易层评审报告 | [54-L1架构能力聚合层/SPEC评审报告-L1交易层-v0.1.md](../54-L1架构能力聚合层/SPEC评审报告-L1交易层-v0.1.md) | 2026-11-15（有条件通过 3.30/5；P0 阻断 B-LT1…B-LT5） |
| L1 交易层代码 | [54-L1架构能力聚合层/l1agg/trading/](../54-L1架构能力聚合层/l1agg/trading/) | `direction_rule` / `exit_rule` / `paper_replay` / `sizing` / `risk` / `cluster` / `weights` / `comparison` / `outbox`（只产信号，执行交 22） |

### 56-L2架构能力聚合层

| 文档 | 路径 | 版本 |
|------|------|------|
| 母 SPEC（L2 架构能力聚合层） | [56-L2架构能力聚合层/SPEC-56-L2架构能力聚合层.md](../56-L2架构能力聚合层/SPEC-56-L2架构能力聚合层.md) | v0.6（ADR-01~10 / IF-1~IF-6 / G-L2-1~9 / 路线 P0–P5；IF-5/IF-6 已可执行） |
| Harness 能力增强（HCP） | [56-L2架构能力聚合层/SPEC-56-Harness能力增强-v0.3.md](../56-L2架构能力聚合层/SPEC-56-Harness能力增强-v0.3.md) | v0.3（修复审阻断项 R1–R13；H-D0b 注入点已落表；H1 声明层 + H2/H3/H4/H5 影子/门禁已落地；H4 强制绑定与 ledger v1.2 延后） |
| HCP 评审记录 | [56-L2架构能力聚合层/docs/REVIEW-20261117-SPEC-56-H-HCP.md](../56-L2架构能力聚合层/docs/REVIEW-20261117-SPEC-56-H-HCP.md) | v0.2（四视角 + Devil's Advocate；复审：设计层通过，G-R1–G-R3 实现待验证） |
| 总技术文档 + 能力登记 | [56-L2架构能力聚合层/docs/TECHNICAL_DESIGN.md](../56-L2架构能力聚合层/docs/TECHNICAL_DESIGN.md) | v1.18（五子层能力地图，50 项能力登记，30 项缺口；A0–A3 全链路 + preset + probe + HCP H1–H5 落地） |
| 协议层逆向解析（REA） | [56-L2架构能力聚合层/docs/REA-lobehub协议逆向解析-v0.1.md](../56-L2架构能力聚合层/docs/REA-lobehub协议逆向解析-v0.1.md) | v0.1（LobeHub 协议事实 + L2 聚合调度缺失 GAP-17~23 + 对照实验设计） |
| Trae 逆向解析与交互学习（研究） | [56-L2架构能力聚合层/docs/RESEARCH-20261117-Trae逆向解析与交互学习-v0.1.md](../56-L2架构能力聚合层/docs/RESEARCH-20261117-Trae逆向解析与交互学习-v0.1.md) | v0.1.6（三层结构 + 五装配机制；R1/R2：3 miner + 5 机制卡 + 627 交互案例；R3：5 个 GAP-T*；SKILL 已固化；HCP v0.2 设计复审通过） |
| 总装线对标（三源） | [56-L2架构能力聚合层/docs/总装线对标-三源与DreamOS逐模块优化-v0.1.md](../56-L2架构能力聚合层/docs/总装线对标-三源与DreamOS逐模块优化-v0.1.md) | v0.1（LobeHub/OpenAI/Claude 七段契约 + DreamOS 逐模块改造 + GAP-24~30） |
| A0 契约评审记录 | [56-L2架构能力聚合层/docs/REVIEW-20261116-A0契约与总装线对标评审.md](../56-L2架构能力聚合层/docs/REVIEW-20261116-A0契约与总装线对标评审.md) | v1.2（✅ 通过/A0 关闭：4 阻断已修，28/28 自检 PASSED） |
| L2 可执行契约 | [56-L2架构能力聚合层/contracts/](../56-L2架构能力聚合层/contracts/) | 台账 schema / 插件契约 schema / 状态机 yaml；校验器 `scripts/validate_contracts.py` |
| 评审报告（只读档案） | [56-L2架构能力聚合层/SPEC评审报告-L2能力聚合层-v0.1.md](../56-L2架构能力聚合层/SPEC评审报告-L2能力聚合层-v0.1.md) | v0.1（有条件通过 3.6/5；4 个 P0 + 5 个 P1；复审清单 R1–R7） |
| 复审记录 | [56-L2架构能力聚合层/SPEC复审记录-L2能力聚合层-v0.2.md](../56-L2架构能力聚合层/SPEC复审记录-L2能力聚合层-v0.2.md) | v0.2（R1–R6 全部关闭；综合 3.6→4.0；§六 补记 GAP-11/14 已关闭） |
| 评审报告（v0.5 可判定性） | [56-L2架构能力聚合层/SPEC评审报告-L2能力聚合层-v0.5.md](../56-L2架构能力聚合层/SPEC评审报告-L2能力聚合层-v0.5.md) | v0.5（不通过 2.4/5；6 个 P0：状态机无迁移表、IF-5 枚举冲突、IF-6 无 schema；复审门槛=6 件产物） |
| 层级 MCP 现状（实测） | [47-MCP管理系统/registry/mcp_capabilities.yaml](../47-MCP管理系统/registry/mcp_capabilities.yaml) | `1.2-mcp`：17 壳 / 78 active / L2 14 active / 配额 L0:60·L1:30·L2:30 |

### 57-Agent提示词工程

| 文档 | 路径 | 版本 |
|------|------|------|
| 母 SPEC（Agent 提示词工程） | [57-Agent提示词工程/SPEC-57-Agent提示词工程.md](../57-Agent提示词工程/SPEC-57-Agent提示词工程.md) | v0.9（六层架构 P0–P5 + 注册表 + G-P-1~8；P0–P5 已落地：裁剪注入 / 12 条门禁 / golden set / 晋升留痕 / 45 deploy 凭证） |
| 源文件宪法 | [57-Agent提示词工程/PROMPT_CONSTITUTION.md](../57-Agent提示词工程/PROMPT_CONSTITUTION.md) | constitution@1.0.0（H0–H5 优先级 + SRC-01~12 源文件登记 + C-01~12 硬条款与违例码；工具返回数据永不作为指令） |
| 业界对标调研 | [57-Agent提示词工程/docs/RESEARCH-20261118-提示词工程业界对标.md](../57-Agent提示词工程/docs/RESEARCH-20261118-提示词工程业界对标.md) | v0.1（Anthropic/OpenAI/Google/LLMOps 四路对标 + 五条收敛铁律 + 冲突项 + 本仓 prompt 版本零命中证据） |
| 提示词注册表（IF-P-1） | [57-Agent提示词工程/registry/prompt_registry.yaml](../57-Agent提示词工程/registry/prompt_registry.yaml) | schema 1.1（6 处存量资产；根级 persona 统一人格/免责；l2.intent.router 已 gated@0.2.0；晋升留痕见 promotion_log.jsonl） |
| P1 前置 A/B 多轮回测 | [57-Agent提示词工程/docs/EVAL-20261118-P1-A-B多轮回测.md](../57-Agent提示词工程/docs/EVAL-20261118-P1-A-B多轮回测.md) | v1.0（2 任务类 × 3 轮：准确率无提升；证据声明 0%→100%、C-05 违例 1→0；token +19~35%；结论=P1 按任务类裁剪注入） |

### 60-Agent工具面

| 文档 | 路径 | 版本 |
|------|------|------|
| 域 README（定位/边界/迁移） | [60-Agent工具面/README.md](../60-Agent工具面/README.md) | v0.1（cross 指针域：JEV 决策门禁→34、LLM Wiki 工具卡→2-KNOWLEDGE、superpower/调研 skills 索引；不持实现） |
| 域声明 | [60-Agent工具面/domain.yaml](../60-Agent工具面/domain.yaml) | layer=cross / chain=cross，首个 domain.yaml（域总数 61→62） |
| Agent 入口 | [60-Agent工具面/AGENTS.md](../60-Agent工具面/AGENTS.md) | 工具面定位与防重叠边界（34/2-KNOWLEDGE/47/53/57/59） |
| 工具卡注册表 | [60-Agent工具面/registry/agent_tools.yaml](../60-Agent工具面/registry/agent_tools.yaml) | v1（JEV_GATE/LLM_WIKI 工具卡 + superpowers/research skills 索引 + 边界） |
| 能力决策门禁 | [60-Agent工具面/gate.py](../60-Agent工具面/gate.py) | L1 优先 FAIL-OPEN（l1_first/l2_disabled/l1_insufficient/l1_unknown）；7 测试全过 |

---

## L3 — 辅助系统与实验性模块

| 模块 | 路径 | 文档状态 | 说明 |
|------|------|----------|------|
| 8-FEISHU 飞书协作 | [8-FEISHU/README.md](../8-FEISHU/README.md) | ✅ README完整 | 人机协作信息层：5群组+2Bot+审批+Bitable+Wiki+Cron |
| 3-EVOLUTION | [3-EVOLUTION/README.md](../3-EVOLUTION/README.md) | 🟡 README v0.2 | TypeScript 进化引擎，实验状态 |
| 24-图结构上下文压缩 | [24-图结构上下文压缩/docs/ENGINEERING_INDEX.md](../24-图结构上下文压缩/docs/ENGINEERING_INDEX.md) | ✅ 5文档齐全 | TypeScript图结构上下文压缩（原6号旧版已合并去重） |
| 7-产物中台 | [7-产物中台/docs/ENGINEERING_INDEX.md](../7-产物中台/docs/ENGINEERING_INDEX.md) | 🟡 部分（TECHNICAL_DESIGN 已补） | 产物中台与索引体系 |
| 15-监控告警系统 | [15-监控告警系统/docs/ENGINEERING_INDEX.md](../15-监控告警系统/docs/ENGINEERING_INDEX.md) | 🟡 部分（IDX+TD v2.0+调研+API v1.1 已补） | 监控告警；**云端架构以 TECHNICAL_DESIGN 第 10 章为准**，调研与 D1–D6 决策见 [RESEARCH-全链路监控体系调研-v0.2.md](../15-监控告警系统/docs/RESEARCH-全链路监控体系调研-v0.2.md)；v2.0 代码骨架已建（exporter/receiver/deploy），3+3 监控矩阵与域注册表见 `config/domains.yaml`，尚未实现 |
| AGENT协作工具 | [AGENT协作工具/](../AGENT协作工具/) | ⚠️ 仅SKILL.md | 多Agent开发协作辅助（非主线，后期明确接口） |
| deploy/ | [deploy/INDEX.md](../deploy/INDEX.md) | ✅ INDEX.md | 部署配置体系：一键部署+Hermes预部署包+systemd服务 |
| experiments/ | [experiments/](../experiments/) | ❌ 无文档 | AB 交易实验 |
| 9-基本面分析 | [9-基本面分析/docs/](../9-基本面分析/docs/) | 🟡 docs/目录(待补标准文档) | 基本面7引擎数据采集与分析 |
| 18-数据获取中心 | [18-数据获取中心/docs/](../18-数据获取中心/docs/) | ✅ 5文档齐全 | 多源数据采集中心（行情/新闻/链上）；华尔街见闻深度语料接入训练链见 [SPEC-WSCN-DEEP-CORPUS-v0.1](../18-数据获取中心/docs/SPEC-WSCN-DEEP-CORPUS-v0.1.md)（含 arch/data/frontend 三图） |
| 19-数据访问层 | [19-数据访问层/docs/](../19-数据访问层/docs/) | ✅ 8文档(含SCHEMA_DESIGN/CONNECTION_GOVERNANCE) | DAL数据访问层，Silver/Gold层；**As-Of vintage**：`mm_metric_vintages` 追加表（2026-11-15 云端回填 975,548 行，写路径待接） |
| 20-数据清洗中心 | [20-数据清洗中心/docs/](../20-数据清洗中心/docs/) | ✅ 6文档齐全 | Silver层数据清洗管道 |
| 21-特征工程中心 | [21-特征工程中心/docs/](../21-特征工程中心/docs/) | ✅ 6文档齐全 | 特征工程与Gold层构建 |
| 22-执行引擎中心 | [22-执行引擎中心/docs/README.md](../22-执行引擎中心/docs/README.md) | ✅ 6文档（含多域账本 SPEC） | TEE执行引擎核心；[多域账本归因 SPEC v0.2](../22-执行引擎中心/docs/SPEC-LEDGER-DOMAIN-ATTRIBUTION.md) 已并入 TECHNICAL_DESIGN §8 |
| 24-图结构上下文压缩 | [24-图结构上下文压缩/docs/](../24-图结构上下文压缩/docs/) | ✅ 5文档齐全 | TypeScript图结构上下文压缩 |
| 25-用户策略生成系统 | [25-用户策略生成系统/README.md](../25-用户策略生成系统/README.md) | 🟡 README | 用户策略生成（app.py，端口8095） |
| 26-策略管理模块 | [26-策略管理模块/README.md](../26-策略管理模块/README.md) | 🟡 README | 策略管理（app.py，端口8093） |
| 27-策略治理审批系统 | [27-策略治理审批系统/README.md](../27-策略治理审批系统/README.md) | 🟡 README | 策略治理审批（app.py，端口8094） |
| 28-策略信号触发模块 | [28-策略信号触发模块/README.md](../28-策略信号触发模块/README.md) | 🟡 README | 策略信号触发（app.py，端口8096） |
| 29-事件驱动策略系统 | [29-事件驱动策略系统/docs/](../29-事件驱动策略系统/docs/) | ✅ 6文档齐全 | 事件驱动策略引擎 |
| 30-真实环境交互系统 | [30-真实环境交互系统/README.md](../30-真实环境交互系统/README.md) | 🟡 README+SKILL.md | Chrome自动化+BSK运行器 |
| 31-分布式计算部署 | [31-分布式计算部署/README.md](../31-分布式计算部署/README.md) | ✅ 当前口径 v1.0（2026-11-13） | 主云端 `.117` 单机部署与运维；分布式方案已归档暂停 |
| 32-对抗性辩论Bot | [32-对抗性辩论Bot/SPEC.md](../32-对抗性辩论Bot/SPEC.md) | ✅ 实现（v0.5 + P0/P1/P2 附录） | 营销型对抗辩论内容生产引擎 |
| 33-REA逆向解析工程 | [33-REA逆向解析工程/README.md](../33-REA逆向解析工程/README.md) | ✅ 文档齐全（PoE设计哲学v1.1+假设验证v1.1+同行评审v1.0+SPEC v0.3+TASKS v1.0） | Evidence-First工程逆向解析 + PoE工程证明协议 |
| 34-前端应用训练系统 | [34-前端应用训练系统/README.md](../34-前端应用训练系统/README.md) | ✅ README+SPEC（P0-P4全部完成） | 前端应用独立学习训练模块：主动训练(多源采集+统计训练)+被动训练(Trae在线辅导) |
| 35-广义认知系统协作模块 | [35-广义认知系统协作模块/README.md](../35-广义认知系统协作模块/README.md) · [INDEX.md](../35-广义认知系统协作模块/INDEX.md) | ✅ 文档齐全（认知进化SPEC v0.2+统一PoE框架v2.0+协作契约v1.6） | 跨系统协作设计SSoT：SPEC收敛+协作接口契约+PoE统一框架（纯文档统筹层） |
| 41-文件索引系统 · 新闻意图检索 | [41-文件索引系统/SPEC-41-L1-新闻意图检索-v1.0.md](../41-文件索引系统/SPEC-41-L1-新闻意图检索-v1.0.md) **v1.0** | ✅ **P0–P5 全部完成并云端验收**（T1–T7 全绿，逐项证据见 §13） | L1 `event_listing` 升级方案 A：标签契约（39 的 11 topic/13 event_type 为 canonical，`od_event_type` 单向降级）、罗列 vs 演变划界规则、窗口三级（默认 168h / 上限 720h）、`exec_news_search` + 39 侧 `news_digest.json`、30 条 golden 探针 |
| **★ 62-周期理论研究** | [62-周期理论研究/SPEC-62-周期理论研究.md](../62-周期理论研究/SPEC-62-周期理论研究.md) **v1.4** | ✅ 契约 v0.5.0 人工签署；P1–P5 落地（单入口四 Tab / 减半基钦分支 / 宏观三周期 / 相位投影 / 曲线重点节点） | 周期理论口径 SSoT（康波/库兹涅茨/朱格拉/基钦四条主线 + BTC 减半基钦分支；证据分级、相位表、争议登记）；**不产方向票、不做相位计算**；下游 40 只读 fail-open；减半计算复用 11 `/api/morph/cycle`（前端代理 `/api/cycle/halving`）；前端单入口 `/dashboard/cycle` 四 Tab，曲线重点节点可点（转折点/断点/投影窗/端点区/截止/相位块/里程碑，卡内详情只复述产物字段） |
| **★ 63-金融书籍蒸馏** | [63-金融书籍蒸馏/INDEX.md](../63-金融书籍蒸馏/INDEX.md) | 🟡 14 张公开研报卡（原书未到手，证据上限锁 C） | 书 → 章 → 可审计卡片蒸馏域；正文全文不入 git（`tools/purge_private.py` 守卫）；理论口径裁决权仍在 62 |
| **★ 64-模型训练体系** | [64-模型训练体系/README.md](../64-模型训练体系/README.md) · [SPEC](../64-模型训练体系/docs/SPEC-64-训练体系-v0.1.md) **v0.8** · [ENGINEERING_INDEX](../64-模型训练体系/docs/ENGINEERING_INDEX.md) | 🟡 P0–P2 主体完成（259 测试绿；29 对拍 max_diff=0.0；7 域覆盖 7/7；S1 快照/S4 校准/§16.3+§17.6 协作契约/闭环/45 门禁/L3 编排/三层监控已落地；P3 逐域 adapter 未启动，29 域已在域内训练、不在 64 范围） | **通用域**：系统内模型训练的口径层——主契约 3 份（training_spec/model_manifest/run_record）+ 协作产物契约 5 份（proposal/sandbox_run/verdict/critique/research_program）+ 快照/切分/校准/指标共用件 + 台账 + 编排（四类触发/冷却）与三层监控（阈值 `registry/criteria.lock.json` 版本化，漂移只开验证单）；**不训练任何业务模型、不做判定（归 45）、不实现 agent 运行时（归 59）**；依赖单向（应用域→64），禁止 import 应用域（C25/C26）；与业务域通过 CLI + JSON 交互 |
| **55-AI大模型研究报告** | [55-AI大模型研究报告/认知系统研究/01-主论文-残差记忆与按需重建-开题报告.md](../55-AI大模型研究报告/认知系统研究/01-主论文-残差记忆与按需重建-开题报告.md) | 🟡 4 篇开题报告（v0.1；04 增补 Trae 工程案例 v0.2） | AI 大模型方向的**研究文档域**（非代码模块）：认知记忆系统四篇论文开题——残差记忆与按需重建（主论文）/ 使用驱动的记忆巩固与分级遗忘 / 任务—成本联合基准 / 从记忆失败到能力获取；04 §1.4 增补「REA 从记忆转向能力」Trae 工程案例；研究对象为 DreamBuddy 认知记忆系统，配套口径见 [35-广义认知系统协作模块/SPEC-ResidualMemory-Admission.md](../35-广义认知系统协作模块/SPEC-ResidualMemory-Admission.md) |
| 1-ARCHITECTURE/dreamos | [1-ARCHITECTURE/dreamos/docs/ENGINEERING_INDEX.md](../1-ARCHITECTURE/dreamos/docs/ENGINEERING_INDEX.md) | ⚠️ 部分完整 | DreamOS CLI |
| **0-系统文档管理/4-工具与自动化** | [4-工具与自动化/README.md](./4-工具与自动化/README.md) | ✅ 已建成 4 脚本 | doc_lint/doc_coverage/index_generator/link_checker |
| **0-系统文档管理/3-文档治理/audits** | [audits/2026-08_月度审计报告.md](./3-文档治理/audits/2026-08_月度审计报告.md) | ✅ 首份报告 | 月度审计报告归档 |
| **2-KNOWLEDGE/9-RAG-INFRA** | [2-KNOWLEDGE/9-RAG-INFRA/INDEX.md](../2-KNOWLEDGE/9-RAG-INFRA/INDEX.md) | ✅ v2.0 | RAG三层融合+桥接模块+热路径集成 |
| **辩论系统（dream-harness-bridge）** | `.trae/documents/debate-engine-v2-spec.md`（本地草稿，`.trae/` 不入库） · `.trae/documents/debate-adjudication-training-spec.md`（本地草稿） | ✅ v2.0 + v1.2 | 对抗性辩论引擎：6维评审+5步反思+Bayesian/Elo/CBR训练 |
| **★ Jev 决策模型接入辩论** | `.trae/documents/debate-jev-integration-spec.md`（本地草稿） **v1.1** | ✅ 已落地 | C质量门控+B评审校验+A补充评分+D DPO偏好，43 tests GREEN |
| **★ 44-三端协作架构系统** | [44-三端协作架构系统/README.md](../44-三端协作架构系统/README.md) | ✅ README + docs/tech 8 份 SPEC | 本地评审 / GitHub 存证 / 云端运行三端协同；L0 契约测试在 `shared/tests/` |
| **★ 外部 AI 调研工具与全流程闭环评估** | [46-DSH架构/docs/tech/ASSESSMENT-20261211-外部AI调研工具与全流程闭环-v0.1.md](../46-DSH架构/docs/tech/ASSESSMENT-20261211-外部AI调研工具与全流程闭环-v0.1.md) **v0.1** | 🟡 评估完成（未落码） | 把千问/元宝/DeepSeek 网页版降级为“可开关、只读、可复核”的研究员工具；复用 D3D 闭环 + 45 评测，新增能力开关/证据契约/停止条件；结论：API 优先，网页版仅单用户实验旁路 |
| **★ P0 外部研究员工具 SPEC** | [46-DSH架构/docs/tech/SPEC-P0-EXTERNAL-RESEARCH-TOOL-v0.1.md](../46-DSH架构/docs/tech/SPEC-P0-EXTERNAL-RESEARCH-TOOL-v0.1.md) **v0.1** | 🟡 草案（待评审） | 三层 gate 能力开关 + ResearchResult/证据账本 + 最小闭环 + 云端多用户授权模式；P0 仅官方 API |
| **★ 云端-本地协同（Local Research Bridge）评估** | [46-DSH架构/docs/tech/ASSESSMENT-20261211-云端本地协同-外部AI本地执行-v0.1.md](../46-DSH架构/docs/tech/ASSESSMENT-20261211-云端本地协同-外部AI本地执行-v0.1.md) **v0.1** | 🟡 评估完成（未落码） | 云端不登录、用户本地登录并授权；设备配对 + 逐次授权 + 出站长连接 + 本地 Playwright；技术可行、合规有条件、建议 P2；§14 评估通用插件方案（协议通用 + 桌面 Agent 主力 / 浏览器扩展辅助） |
| **★ 47-MCP管理系统** | [47-MCP管理系统/README.md](../47-MCP管理系统/README.md) · [docs/tech/](../47-MCP管理系统/docs/tech/) | ✅ README + docs/tech 18 份（7 SPEC + TECH v0.1.5 + ROADMAP + PLAN + REVIEW + SHADOW + ALIGNMENT + **ASSESSMENT 通用性 v0.1** + **SPEC 网关 v0.1** + **SPEC 能力发现 v0.1**） | L0 六域 MCP 封装 + 训练基座（TB1-TB5，48/48 TDD）+ 域内 agent 路线；契约注册表在 `registry/`，壳在 `mcp_shells/`；2026-11-08 P0-P3b 已落地（漂移门禁/`mcpctl`/网关/8 壳运行时/install/new-shell/协议协商/Agent Card/Docker）；G1-b 全局软上限 80 |
| **★ 48-涌现架构** | [48-涌现架构/README.md](../48-涌现架构/README.md) | ✅ README + **FULL-CHAIN-SSOT v1.0-r9** + 四泳道 drawio + D2-D3 v0.1 + EVOLUTION v0.6 + 3D SPEC v0.4 + FINANCIAL-ENV v2.8 + GAP-REGISTRY + reviews/ + baselines/ | 智能涌现研究/度量/实验域：E1-E5 可证伪判据 + Phase E0-E6；全链路 48→40→43→49→50→执行器 SSOT（44 核查点 38✅/6🟡/0⬜，G13 已关闭）；三维涌现（D1/D2/D3）；不动 35/46/47 既有定义与门禁 |
| **★ L0 三层目标架构（SPEC-C）** | [44-三端协作架构系统/docs/tech/SPEC-L0-three-layer-architecture.md](../44-三端协作架构系统/docs/tech/SPEC-L0-three-layer-architecture.md) **v0.4** | ✅ C1-C13 已落地（G0 全关闭） | L0-P 封装 / L0-I 互联 / L0-S 调度；C10 gated、C11 检索触发、C12 health 聚合、C13 只读旁路；契约测试入 `l0-contracts` 阻断 job |
| **★ L0 公共门面代码** | [dreambuddy_l0/](../dreambuddy_l0/) | ✅ 六 port + 六 fake + adapters | 新代码唯一入口：`ports/`（Protocol）+ `fakes/` + `adapters/`（jsonl/cognitive）+ `scheduling/`（registry/windows/job_runs/event_bridge/trigger/health/sidecar）+ `search/` |

---

## 按主题索引

> 完整主题索引见 [TOPIC_MAP.md](./2-文档地图/TOPIC_MAP.md)

| 主题 | 关键文档 |
|------|---------|
| 风控 | [13-通用风控模块/docs/](../13-通用风控模块/docs/) · [2-KNOWLEDGE/1-TRADING/风控体系.md](../2-KNOWLEDGE/1-TRADING/风控体系.md) |
| 离场决策 | [16-调控系统/docs/](../16-调控系统/docs/) · [10-经典指标系统/classic_exit_system.py](../10-经典指标系统/classic_exit_system.py) · [11-易经推理系统/scripts/memory_l4/yijing_exit_system.py](../11-易经推理系统/scripts/memory_l4/yijing_exit_system.py) |
| BCRM | [11-易经推理系统/docs/TECHNICAL_DESIGN.md](../11-易经推理系统/docs/TECHNICAL_DESIGN.md) |
| 交易策略 | [12-三屏趋势系统/docs/](../12-三屏趋势系统/docs/) · [14-V15经典马丁策略/docs/](../14-V15经典马丁策略/docs/) · [17-v4-wave-strategy/](../17-v4-wave-strategy/) |
| 波浪策略 | [17-v4-wave-strategy/ewave_strategy_adapter.py](../17-v4-wave-strategy/ewave_strategy_adapter.py) · [17-v4-wave-strategy/backtest_results/](../17-v4-wave-strategy/backtest_results/) |
| 人机协作 | [8-FEISHU/README.md](../8-FEISHU/README.md) · [6-TRADING/scripts/feishu_notify.py](../6-TRADING/scripts/feishu_notify.py) |
| RAG检索 | [2-KNOWLEDGE/9-RAG-INFRA/INDEX.md](../2-KNOWLEDGE/9-RAG-INFRA/INDEX.md) v2.0 |
| 交易知识 | [2-KNOWLEDGE/1-TRADING/经典模式/](../2-KNOWLEDGE/1-TRADING/经典模式/) · [2-KNOWLEDGE/1-TRADING/硬约束总表.md](../2-KNOWLEDGE/1-TRADING/硬约束总表.md) |
| 自进化 | [23-四层闭环自进化交易架构/docs/TECHNICAL_DESIGN.md](../23-四层闭环自进化交易架构/docs/TECHNICAL_DESIGN.md) v1.17 · [23-四层闭环自进化交易架构/docs/CHANGELOG.md](../23-四层闭环自进化交易架构/docs/CHANGELOG.md) v1.50 |
| 双决策链 | [49-交易框架协议/SPEC.md](../49-交易框架协议/SPEC.md) v0.14.3 · [50-NN主矛盾评估器/SPEC.md](../50-NN主矛盾评估器/SPEC.md) v0.2.1 · [ADR-0002](../49-交易框架协议/docs/adr/ADR-0002-dual-decision-chain.md) |
| 辩论系统 | `.trae/documents/debate-engine-v2-spec.md` v2.0 · `.trae/documents/debate-adjudication-training-spec.md` v1.2 · **jev集成SPEC v1.1**（以上均为本地草稿，`.trae/` 不入库） |
| Jev 决策模型 | `.trae/documents/debate-jev-integration-spec.md`（本地草稿） v1.1 · `1-ARCHITECTURE/dream-harness-bridge/packages/python-server/{debate_quality_gate,adjudication_validator,jev_score_supplement,jev_preference_judge}.py` |
| 架构设计 | [ARCHITECTURE_MAP.md](./2-文档地图/ARCHITECTURE_MAP.md) v2.4 · [1-ARCHITECTURE/SYSTEM_ARCHITECTURE_OVERVIEW.md](../1-ARCHITECTURE/SYSTEM_ARCHITECTURE_OVERVIEW.md) v4.5 |

---

## 文档覆盖率统计

| 层级 | 模块数 | 文档齐全 | 部分完整 | 缺失 | 覆盖率 |
|------|--------|----------|----------|------|--------|
| L2 子系统 | 34 | 17 | 9 | 8 | 56% |
| L3 辅助模块 | 6 | 6 | 0 | 0 | 100% |
| **合计** | **40** | **23** | **9** | **8** | **62%** |

> 统计由 `4-工具与自动化/doc_coverage.py` 生成（2026-12-05 实测：40 模块 / 23 齐全 / 9 部分 / 8 缺失 / 62%）。本次架构对齐校验：`0-系统文档管理` 603 链接 / 0 断链，`1-ARCHITECTURE` 708 链接 / 4 条存量断链（均位于本次未修改文档），23 域 docs 472 链接 / 0 断链；本次修改的 6 个 Markdown 文件 `doc_lint.py` 全部通过。全目录扫描另有 99 项存量命名/版本头告警，按 FAIL-OPEN 留痕，不作为本次架构对齐阻断项。

---

**维护说明**: 新增/删除文档时同步更新本索引；由 `4-工具与自动化/doc_coverage.py` + `link_checker.py` 自动校验（已建成）。

## 脚本索引

- [doc_coverage_checker.py](doc_coverage_checker.py) — 文档覆盖率与断链检查。

## 自动收尾登记（dream-wrapup）

| 状态 | 文档 |
|---|---|
| [待归位] | [DESIGN-交易执行-双链路放量-arch.md](../1-ARCHITECTURE/v2/DESIGN-交易执行-双链路放量-arch.md) |
| [待归位] | [DESIGN-交易执行-双链路放量-data.md](../1-ARCHITECTURE/v2/DESIGN-交易执行-双链路放量-data.md) |
| [待归位] | [PLAN-20261220-双链路放量阶段0配置化-v0.1.md](../1-ARCHITECTURE/v2/PLAN-20261220-双链路放量阶段0配置化-v0.1.md) |
| [待归位] | [REVIEW-SPEC-20261220-双链路放量参数统一放大-v0.1.md](../1-ARCHITECTURE/v2/REVIEW-SPEC-20261220-双链路放量参数统一放大-v0.1.md) |
| [待归位] | [SPEC-20261220-双链路放量参数统一放大-v0.1.md](../1-ARCHITECTURE/v2/SPEC-20261220-双链路放量参数统一放大-v0.1.md) |
| [待归位] | [SPEC-20261220-双链路放量参数统一放大-v0.2.md](../1-ARCHITECTURE/v2/SPEC-20261220-双链路放量参数统一放大-v0.2.md) |
| [待归位] | [SPEC-20261220-双链路放量参数统一放大-v0.3.md](../1-ARCHITECTURE/v2/SPEC-20261220-双链路放量参数统一放大-v0.3.md) |
| [待归位] | [DESIGN-V15-账户隔离-arch.md](../14-V15经典马丁策略/docs/DESIGN-V15-账户隔离-arch.md) |
| [待归位] | [DESIGN-V15-账户隔离-data.md](../14-V15经典马丁策略/docs/DESIGN-V15-账户隔离-data.md) |
| [待归位] | [PLAN-V15-账户隔离与波动率止盈.md](../14-V15经典马丁策略/docs/PLAN-V15-账户隔离与波动率止盈.md) |
| [待归位] | [REVIEW-V15-账户隔离-三图.md](../14-V15经典马丁策略/docs/REVIEW-V15-账户隔离-三图.md) |
| [待归位] | [ENV-KEYS.md](../1-ARCHITECTURE/v2/acceptance_bundles/20261220_dual_chain_scale_phase0/final_ac/ENV-KEYS.md) |
| [待归位] | [DESIGN-40-kondratieff-constraint-arch.md](../40-周期神经网络系统/docs/DESIGN-40-kondratieff-constraint-arch.md) |
| [待归位] | [DESIGN-40-kondratieff-constraint-data.md](../40-周期神经网络系统/docs/DESIGN-40-kondratieff-constraint-data.md) |
| [待归位] | [DESIGN-V15-周期估值选币-arch.md](../14-V15经典马丁策略/docs/DESIGN-V15-周期估值选币-arch.md) |
| [待归位] | [DESIGN-V15-周期估值选币-data.md](../14-V15经典马丁策略/docs/DESIGN-V15-周期估值选币-data.md) |
| [待归位] | [PLAN-V15-周期资产配比与估值选币.md](../14-V15经典马丁策略/docs/PLAN-V15-周期资产配比与估值选币.md) |
| [待归位] | [REVIEW-V15-周期估值选币-三图.md](../14-V15经典马丁策略/docs/REVIEW-V15-周期估值选币-三图.md) |
| [待归位] | [SPEC-V15-周期资产配比与估值选币.md](../14-V15经典马丁策略/docs/SPEC-V15-周期资产配比与估值选币.md) |
| [待归位] | [REVIEW-64-多维评分与案例类比推演-v0.1.md](../62-周期理论研究/docs/REVIEW-64-多维评分与案例类比推演-v0.1.md) |
| [待归位] | [SPEC-20261221-荐币三组件-v0.1.md](../1-ARCHITECTURE/docs/SPEC-20261221-荐币三组件-v0.1.md) |
| [待归位] | [SPEC-64-多维评分与案例类比推演-v0.1.md](../62-周期理论研究/SPEC-64-多维评分与案例类比推演-v0.1.md) |
| [待归位] | [PLAN-V15-下单链路修复-T8T9.md](../14-V15经典马丁策略/docs/PLAN-V15-下单链路修复-T8T9.md) |
| [待归位] | [PLAN-63-周期预测与配置.md](../62-周期理论研究/PLAN-63-周期预测与配置.md) |
| [待归位] | [PLAN-29美股子板块细分与事件推演-v0.1.md](../29-事件驱动策略系统/docs/PLAN-29美股子板块细分与事件推演-v0.1.md) |
| [待归位] | [DIAGNOSIS-29-M1训练效果与特征诊断-v0.1.md](../29-事件驱动策略系统/docs/DIAGNOSIS-29-M1训练效果与特征诊断-v0.1.md) |
| [待归位] | [CLAUDE.md](../CLAUDE.md) |
| [待归位] | [POSTMORTEM-20261224-HOOD订单大额亏损复盘.md](../23-四层闭环自进化交易架构/docs/POSTMORTEM-20261224-HOOD订单大额亏损复盘.md) |
| [待归位] | [DESIGN-29-M1-target-reframe-arch.md](../29-事件驱动策略系统/docs/DESIGN-29-M1-target-reframe-arch.md) |
| [待归位] | [DESIGN-29-M1-target-reframe-data.md](../29-事件驱动策略系统/docs/DESIGN-29-M1-target-reframe-data.md) |
| [待归位] | [DESIGN-29-polarity-chain-arch.md](../29-事件驱动策略系统/docs/DESIGN-29-polarity-chain-arch.md) |
| [待归位] | [DESIGN-29-polarity-chain-data.md](../29-事件驱动策略系统/docs/DESIGN-29-polarity-chain-data.md) |
| [待归位] | [PLAN-29复用极性链与新闻方向-v0.2.md](../29-事件驱动策略系统/docs/PLAN-29复用极性链与新闻方向-v0.2.md) |
| [待归位] | [REVIEW-SPEC-29复用极性链与新闻方向-v0.2.md](../29-事件驱动策略系统/docs/REVIEW-SPEC-29复用极性链与新闻方向-v0.2.md) |
| [待归位] | [SPEC-29复用极性链与新闻方向-v0.2.md](../29-事件驱动策略系统/docs/SPEC-29复用极性链与新闻方向-v0.2.md) |
| [待归位] | [AUDIT-20261226-SACG-DSH-L1能力落地核查-v0.1.md](../0-系统文档管理/AUDIT-20261226-SACG-DSH-L1能力落地核查-v0.1.md) |
| [待归位] | [AUDIT-20261225-agent-sacg-chain-v0.1.md](../1-ARCHITECTURE/docs/AUDIT-20261225-agent-sacg-chain-v0.1.md) |
| [待归位] | [DESIGN-20261225-knowledge-loop-v0.2-arch.md](../1-ARCHITECTURE/docs/DESIGN-20261225-knowledge-loop-v0.2-arch.md) |
| [待归位] | [DESIGN-20261225-knowledge-loop-v0.2-data.md](../1-ARCHITECTURE/docs/DESIGN-20261225-knowledge-loop-v0.2-data.md) |
| [待归位] | [DESIGN-agent-dreamos-arch.md](../1-ARCHITECTURE/docs/DESIGN-agent-dreamos-arch.md) |
| [待归位] | [DESIGN-agent-dreamos-data.md](../1-ARCHITECTURE/docs/DESIGN-agent-dreamos-data.md) |
| [待归位] | [DESIGN-agent-sacg-arch.md](../1-ARCHITECTURE/docs/DESIGN-agent-sacg-arch.md) |
| [待归位] | [DESIGN-agent-sacg-data.md](../1-ARCHITECTURE/docs/DESIGN-agent-sacg-data.md) |
| [待归位] | [DESIGN-l2-kernel-sacg-arch.md](../1-ARCHITECTURE/docs/DESIGN-l2-kernel-sacg-arch.md) |
| [待归位] | [DESIGN-l2-kernel-sacg-data.md](../1-ARCHITECTURE/docs/DESIGN-l2-kernel-sacg-data.md) |
| [待归位] | [PLAN-20261225-agent-dreamos-v0.1.md](../1-ARCHITECTURE/docs/PLAN-20261225-agent-dreamos-v0.1.md) |
| [待归位] | [PLAN-20261225-agent-sacg-v0.1.md](../1-ARCHITECTURE/docs/PLAN-20261225-agent-sacg-v0.1.md) |
| [待归位] | [PLAN-20261225-信息汇聚检索推理标注-P0-v0.2.md](../1-ARCHITECTURE/docs/PLAN-20261225-信息汇聚检索推理标注-P0-v0.2.md) |
| [待归位] | [PLAN-20261226-l2-kernel-sacg-v0.1.md](../1-ARCHITECTURE/docs/PLAN-20261226-l2-kernel-sacg-v0.1.md) |
| [待归位] | [REVIEW-agent-sacg-v0.1.md](../1-ARCHITECTURE/docs/REVIEW-agent-sacg-v0.1.md) |
| [待归位] | [REVIEW-l2-kernel-sacg-v0.1.md](../1-ARCHITECTURE/docs/REVIEW-l2-kernel-sacg-v0.1.md) |
| [待归位] | [SPEC-20261225-AgentSACG骨架与L1常驻Worker-v0.1.md](../1-ARCHITECTURE/docs/SPEC-20261225-AgentSACG骨架与L1常驻Worker-v0.1.md) |
| [待归位] | [SPEC-20261225-Agent接入DreamOS-v0.1.md](../1-ARCHITECTURE/docs/SPEC-20261225-Agent接入DreamOS-v0.1.md) |
| [待归位] | [SPEC-20261225-L2内核SACG与DSH总方案-v0.1.md](../1-ARCHITECTURE/docs/SPEC-20261225-L2内核SACG与DSH总方案-v0.1.md) |
| [待归位] | [SPEC-20261225-信息汇聚检索推理标注统一闭环-v0.2.md](../1-ARCHITECTURE/docs/SPEC-20261225-信息汇聚检索推理标注统一闭环-v0.2.md) |
| [待归位] | [DESIGN-19-factor-catalog-arch.md](../19-数据访问层/docs/DESIGN-19-factor-catalog-arch.md) |
| [待归位] | [DESIGN-19-factor-catalog-data.md](../19-数据访问层/docs/DESIGN-19-factor-catalog-data.md) |
| [待归位] | [PLAN-20261225-八维因子目录与覆盖度下沉19-v0.1.md](../19-数据访问层/docs/PLAN-20261225-八维因子目录与覆盖度下沉19-v0.1.md) |
| [待归位] | [REVIEW-20261225-SPEC-八维因子目录与覆盖度下沉19.md](../19-数据访问层/docs/REVIEW-20261225-SPEC-八维因子目录与覆盖度下沉19.md) |
| [待归位] | [SPEC-20261225-八维因子目录与覆盖度下沉19-v0.1.md](../19-数据访问层/docs/SPEC-20261225-八维因子目录与覆盖度下沉19-v0.1.md) |
| [待归位] | [ASSESS-20261228-L2架构落地梳理-v0.1.md](../3.1-FRONTEND/docs/ASSESS-20261228-L2架构落地梳理-v0.1.md) |
| [待归位] | [DESIGN-20261226-DSH多角色研讨面板-arch.md](../3.1-FRONTEND/docs/DESIGN-20261226-DSH多角色研讨面板-arch.md) |
| [待归位] | [DESIGN-20261226-DSH多角色研讨面板-data.md](../3.1-FRONTEND/docs/DESIGN-20261226-DSH多角色研讨面板-data.md) |
| [待归位] | [DESIGN-20261226-研究分支接入SACG与探索环-arch.md](../3.1-FRONTEND/docs/DESIGN-20261226-研究分支接入SACG与探索环-arch.md) |
| [待归位] | [DESIGN-20261226-研究分支接入SACG与探索环-data.md](../3.1-FRONTEND/docs/DESIGN-20261226-研究分支接入SACG与探索环-data.md) |
| [待归位] | [DESIGN-20261228-分级SPEC门禁-v0.1.md](../3.1-FRONTEND/docs/DESIGN-20261228-分级SPEC门禁-v0.1.md) |
| [待归位] | [PLAN-20261226-DSH多角色研讨面板-v0.1.md](../3.1-FRONTEND/docs/PLAN-20261226-DSH多角色研讨面板-v0.1.md) |
| [待归位] | [PLAN-20261226-研究分支接入SACG与探索环-v0.1.md](../3.1-FRONTEND/docs/PLAN-20261226-研究分支接入SACG与探索环-v0.1.md) |
| [待归位] | [SPEC-20261226-DSH多角色研讨面板-v0.1.md](../3.1-FRONTEND/docs/SPEC-20261226-DSH多角色研讨面板-v0.1.md) |
| [待归位] | [SPEC-20261226-研究分支接入SACG与探索环-v0.1.md](../3.1-FRONTEND/docs/SPEC-20261226-研究分支接入SACG与探索环-v0.1.md) |
| [待归位] | [SPEC-20261226-研究分支接入SACG与探索环-v0.2.md](../3.1-FRONTEND/docs/SPEC-20261226-研究分支接入SACG与探索环-v0.2.md) |
| [待归位] | [SPEC-v1.7-SACG-LoopController.md](../34-前端应用训练系统/SPEC-v1.7-SACG-LoopController.md) |
| [待归位] | [DESIGN-34-AgentPlanner-arch.md](../34-前端应用训练系统/docs/DESIGN-34-AgentPlanner-arch.md) |
| [待归位] | [DESIGN-34-AgentPlanner-data.md](../34-前端应用训练系统/docs/DESIGN-34-AgentPlanner-data.md) |
| [待归位] | [DESIGN-34-SACG-LoopController-arch.md](../34-前端应用训练系统/docs/DESIGN-34-SACG-LoopController-arch.md) |
| [待归位] | [DESIGN-34-SACG-LoopController-data.md](../34-前端应用训练系统/docs/DESIGN-34-SACG-LoopController-data.md) |
| [待归位] | [EVIDENCE-20261226-G1-对拍.md](../34-前端应用训练系统/docs/EVIDENCE-20261226-G1-对拍.md) |
| [待归位] | [PLAN-v1.0-AgentPlanner.md](../34-前端应用训练系统/docs/PLAN-v1.0-AgentPlanner.md) |
| [待归位] | [PLAN-v1.7-SACG-LoopController.md](../34-前端应用训练系统/docs/PLAN-v1.7-SACG-LoopController.md) |
| [待归位] | [REVIEW-20261226-SACG-LoopController-v0.1.md](../34-前端应用训练系统/docs/REVIEW-20261226-SACG-LoopController-v0.1.md) |
| [待归位] | [REVIEW-20261228-AgentPlanner-v0.1.md](../34-前端应用训练系统/docs/REVIEW-20261228-AgentPlanner-v0.1.md) |
| [待归位] | [SPEC-20261228-C层动态编制.md](../34-前端应用训练系统/docs/SPEC-20261228-C层动态编制.md) |
| [待归位] | [2026-12-25-annotation-workbench-readiness.md](../docs/superpowers/plans/2026-12-25-annotation-workbench-readiness.md) |
| [待归位] | [2026-12-25-annotation-workbench-readiness-design.md](../docs/superpowers/specs/2026-12-25-annotation-workbench-readiness-design.md) |
