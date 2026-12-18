# DreamBuddy-V2 五层工程护栏体系

> **版本**: v1.1 | **更新日期**: 2026-12-10
> **定位**: L1 顶层工程治理文档——定义 Agent 与人类协作产出代码时的**五层信任金字塔**：让"容易做的事"就是"对的事"。
> **设计来源**: Lauren Tan（@poteto）2026-10-16 提出的 trust pyramid（反向金字塔），并融合 Thoughtworks 的 Guides/Sensors 分层、"silent success, verbose failure" 原则。
> **与既有文档的关系**:
> - 本体系是 [ASSESSMENT-20261126-ENGINEERING-MATURITY.md](./ASSESSMENT-20261126-ENGINEERING-MATURITY.md) 的**治理落地框架**——该报告负责诊断（M1–M3 硬伤），本文档负责给出每层的门禁设计与迁移机制。两者一一对应，不重复。
> - 架构口径以 [SYSTEM_ARCHITECTURE_OVERVIEW.md](./SYSTEM_ARCHITECTURE_OVERVIEW.md) 为准；本文档只管"如何让代码产出可信"，不管系统长什么样。
> - **L2 终审以 [45-评测系统 SPEC](../45-评测系统/SPEC-评测系统.md) 为准**：45 负责评测执行、裁决与凭证签发，本体系负责把 45 接入 CI/CD 与部署门禁，不重复定义评测口径（边界见 SPEC §5.3/§13.3/§16）。
> - 文档规范见 [0-系统文档管理/1-规范体系/DOC_CLASSIFICATION.md](../0-系统文档管理/1-规范体系/DOC_CLASSIFICATION.md)。

---

## 0. 执行摘要

### 0.1 核心判断

Agent 会"复制已有代码、走最短路径"。因此**在代码层消灭一类错误，比写十条规则更持久**；而人工逐行 review 在 Agent 产出速度下基本不可能。所以投入应按金字塔从下到上**递减**：

```
┌─────────────────────────────────────────────┐
│  L4 人工 Review     ← 投入最少，只审不可逆决策  │
├─────────────────────────────────────────────┤
│  L3 Prose 规则      ← 越少越好，只留不可机器判定 │
├─────────────────────────────────────────────┤
│  L2 验证            ← CI 快检 + 45 终审，阻断式    │
├─────────────────────────────────────────────┤
│  L1 静态分析        ← 零 Token 成本，机器前置拦截  │
├─────────────────────────────────────────────┤
│  L0 代码库          ← 投入最大，让错误写不出来     │
└─────────────────────────────────────────────┘
        ↑ 投入权重最大                  投入权重最小 ↑
```

### 0.2 当前现状的根本问题

对照本仓库，**资源分配与金字塔是相反的**：prose（CLAUDE.md / SKILL / SPEC）和人工验收最重，而最能省人力的"测试阻断"和"类型检查"反而没真正上锁。

| 层 | 已有 | 关键缺口 |
|---|---|---|
| L0 代码库 | 59 域边界校验、前端路由边界 | Python 跨模块 import 无强制；100+ 顶层目录易抄错 |
| L1 静态分析 | ruff+black 双阻断、secret scan | mypy / bandit 不在 CI；前端 eslint 无配置且不进 CI；无项目自定义规则 |
| L2 验证 | 1977 个 py 测试、L0 契约阻断、59 make check 阻断；45-评测系统已有完整实现 | **ci.yml 8 处 `continue-on-error`，Quality Gate 不判 test 结果** → Python 测试实际不阻断；**45 自测 3 红且未接入任何 CI；根 `pytest --collect-only` 23 个收集错误；架构层测试（dreamos/44-C10）多头红且未接入**；无覆盖率阈值 |
| L3 Prose | CLAUDE.md 15 行硬约束 + 大量 SPEC | 规则只增不减，无"prose → 机器校验"升级机制 |
| L4 人工 Review | 验收 SKILL、三端评审、drift-guard | 无 PR 模板/摘要结构；review 发现不回流成规则 |

### 0.3 实测基线（2026-12-10，工作树既有状态）

> 本节是 v1.1 评审时实际执行测试得到的基线，**不是本体系引入的问题**，而是落地前必须先认账的现状。地基修复在 §6 的 **P0-地基** 执行；本版只记录、不修。

| 套件 | 实测结果 | 证据 |
|---|---|---|
| 45 自身测试 | ~700 通过 / **3 失败** / 2 跳过（缺 `EVAL_PG_DSN`） | `test_cli_enforce.py`：shadow 期望 PASS 实得 `SHADOW_WOULD_BLOCK`；dual-approval 得 BLOCK；全链 audit 期望 PASS 实得 BLOCK |
| 45 接入 CI | ❌ 未接入 | `.github/workflows/` 中无任何 45 job |
| 根目录 `pytest --collect-only` | ❌ **23 个收集错误，中断** | 13-风控 / 12-三屏 / 10-指标 模块导入失败 |
| 44 L0 共享契约（含 C10） | ❌ C10 棘轮红 | `test_c10_direct_gate`：白名单外新增 sqlite3 直连（15/16/19 域） |
| dreamos-tests（SACG 架构层） | ❌ 多项红 | `test_classic_pipeline_intent` 5 项、`test_sense_layer`、`test_acg_layers`、`test_multi_scenario`；且不在 `testpaths` / CI |
| ci.yml Python 测试 | ⚠️ 不阻断 | 8 处 `continue-on-error`；quality-gate 不判 test |

**结论**：当前"评测系统要过"与"架构层级要过"**均未真实成立**。因此 v1.1 把"地基全绿"设为一切阻断化改造的前置门（见 §6 P0-地基、§7 验收）。

### 0.4 体系的唯一进化指标

**prose 规则条数下降，机器可判定规则（lint/type/test/boundary）条数上升**——这是本体系是否在进化的核心信号。若两者同步增长，说明体系在退化。

---

## 1. 设计原则

1. **规则向上迁移**：能在代码层消灭的，不写成 lint；能 lint 的，不写进测试；能测试的，不写进 prose；能 prose 的，不劳烦人工 review。每发现一条重复出现的规则，必须尝试上移一层。
2. **机器优先于记忆**：违反 [CLAUDE.md](../CLAUDE.md) 的规则，不靠 recall 自觉，靠 pre-commit / CI 阻断。记忆只负责"指路"，不负责"执法"。
3. **静默成功、失败啰嗦**（silent success, verbose failure）：门禁通过时几乎不输出（省 token / 省注意力），失败时给出行号与可操作修复建议，直接喂回 Agent 自修复。
4. **单一入口、防漂移**：pre-commit、本地 `make`、CI 调用**同一套命令**，杜绝三处规则不一致。
5. **review 必须回流**：人工 review 发现的每个问题，必须归类到某一层的缺陷并转成工单，否则 review 会永远重复。
6. **ratchet 只升不降**：覆盖率、违规数、边界规则数均设地板，只允许改进，不允许倒退（存量问题不一次性清零，用 ratchet 逐步收敛）。

---

## 2. 五层设计详解

### L0 代码库 — 让错误写不出来（投入最大）

**目标**：从结构上消除错误发生的可能，使"最短路径"就是"正确路径"。

**载体**：

| 手段 | 现状 | 设计 |
|---|---|---|
| 模块边界契约 | 59 域有 `check_boundaries`，前端有 `check-route-boundary` | 引入 `import-linter`（Python）声明 3–5 条硬边界并纳入 CI：<br>① `3.1-FRONTEND` 不得直连 DB<br>② 业务域不得 import 其他域 `*_internal` / `scripts/`<br>③ `59-通用组件管理` 组件不得反向依赖主系统<br>④ 禁止新增 `sys.path.insert`（继承 C10 棘轮口径） |
| 强类型入口 | L0 契约有 schema 校验 | 核心链路（交易/风控/L0 契约）统一 pydantic schema / `Protocol`；新模块必须带契约，无契约不允许合入 |
| 脚手架优先 | `mcpctl new-shell` 已有模板 | 新组件/新 shell 必须走脚手架生成；手写目录结构由 L1 边界检查拦截 |
| 单一实现副本 | `ml_trade_service.py` 存在多副本（评估报告硬伤 #1） | 重复实现由 `engine_similarity_check`（已有）告警，超阈值（0.7）阻断；目标是巨文件单副本化 |

**硬门禁**：import-linter 边界检查 + C10 棘轮（`check_db_direct_imports.py --ratchet`）在 CI 中 `exit 1` 即阻断。

**度量**：边界规则数 ↑、边界违规数 ↓、`sys.path.insert` 新增数 = 0、重复引擎相似度超阈值数 ↓。

---

### L1 静态分析 — 零 Token 成本拦截

**目标**：在写代码阶段（pre-commit）和提交阶段（CI）用机器规则自动拦截，不消耗人工注意力。

**单一入口**：`make guard`（或 `scripts/guard.py`）= ruff + black + mypy + eslint + 边界检查 + secret scan。pre-commit、本地、CI 三处调用同一命令。

**补齐项（当前缺口）**：

| 项 | 当前 | 设计 |
|---|---|---|
| mypy | pyproject 已配 `[tool.mypy]`，但 CI 不跑 | 进 CI，采用 **ratchet**：先对核心目录（`14-*`/`13-*`/`12-*`/`11-*/core`、dreamos 核心）`disallow_untyped_defs = true`，存量豁免只减不增 |
| bandit | dev 依赖已装，CI 不跑 | 进 CI（security 扫描） |
| eslint | 3.1-FRONTEND 有 `lint` 脚本，但无配置文件且 CI 不跑 | 补 `eslint.config.js`（next 推荐 flat config），`pnpm lint` 进 CI frontend job |
| ruff 规则集 | 仅 E/F/I/W/B/C4 | 扩展：`S`（bandit）、`ASYNC`、`PTH`（pathlib）、`UP`（pyupgrade）、`SIM`；存量用 `# noqa` 豁免，新增不得豁免 |
| 自定义规则 | 无 | 从 CLAUDE.md 高频 prose 提炼 3–5 条 AST 规则（见 §5 规则台账候选） |

**硬门禁**：`ci.yml` 的 lint job 与 quality-gate 已对 ruff/black/frontend 判红；扩展为对 mypy/bandit/eslint 同样判红。

**度量**：lint 规则数 ↑、CI 拦截次数（应先升后降：升=规则生效，降=代码趋好）、pre-commit 平均耗时（目标 < 30s）。

---

### L2 验证 — 让"做完了"有证据（CI 快检 + 45 终审）

**目标**：用测试与契约证明行为正确，而非依赖 Agent 自报"完成"。L2 分两层，职责严格分离（对齐 [45 SPEC](../45-评测系统/SPEC-评测系统.md) §5.3/§13.3/§16）：

| 子层 | 角色 | 范围 | 时机 | 阻断性 |
|---|---|---|---|---|
| **L2a CI 快检** | 快速反馈 | ruff/black/mypy、核心白名单单测、L0 契约、前端 tsc/jest/boundary | 每 commit / PR | 阻断 |
| **L2b 45 终审** | 权威复核与凭证 | 45 工程类评测器（E-H1~E-H5）+ 部署/L0 沉淀前置 | 发布前 / 沉淀前 | 强制 `eval_id` PASS + 新鲜度（默认 7 天） |

**L2b 的验收口径直接采用 45 SPEC §5.3，不自拟**：

- E-H1 秘密泄露命中即失败；E-H2 依赖 CRITICAL=0、HIGH 有修复版本=0；E-H3 `commit ↔ build_digest ↔ SBOM` 三方一致；E-H4 新增行覆盖率 ≥0.80（按 `base_sha` 自算）；E-H5 无 `|| true` / `--exit-code 0` / 未登记 skip 等旁路痕迹。
- 45 与 CI 的边界沿用 SPEC §5.3"留在 CI / 必须由 45 复核"表：CI 产出并快反馈，45 复核、裁决、签发凭证；本体系不重复定义。
- **45 自身走根门禁（SPEC §2.3）**：45 自测 + 人工评审 + CHANGELOG，不调用自身评测器；**45 自测必须先全绿并接入 CI，否则终审不可信**。

**先修最大漏洞（P0-地基，见 §6）**：

1. [ci.yml](../.github/workflows/ci.yml) 的 test job 有 **8 处 `continue-on-error: true`**，且 `quality-gate` 不检查 test 结果 → 核心白名单（交易/风控/L0/59 域）改为 blocking，quality-gate 纳入 `test` 判定。
2. **45 未接入任何 CI** → 新建 `45-verify.yml`（45 自测 + 契约测试，blocking）。
3. **根 `pytest --collect-only` 23 个收集错误** → 清零后才有资格谈"全量测试"。
4. 45 自测 3 红 → 先定位并修绿。

> 地基未绿前，**禁止**把测试改 blocking（否则 CI 永久红，无法推进）。这是 v1.1 相对 v1.0 的关键修正。

**分级验证**：

| 级别 | 范围 | 时机 | 阻断性 |
|---|---|---|---|
| PR 快检 | 核心白名单单元测试 + 契约测试 + 类型检查 | 每个 PR | 阻断 |
| Nightly 全量 | 全量 pytest（含 slow/integration/e2e）+ 覆盖率 | 每日定时 | 报告（非阻断，失败开 issue） |
| 发布门禁 | 45 工程类评测（E-H1~E-H5）+ 架构层测试集 + 45 凭证新鲜度 | 发布前 | 阻断 |

**形式化 / 不变式**：

- 关键状态机（如交易订单生命周期、L0 能力注册）用 pydantic / 状态机模型 + `hypothesis` property-based 验证不变式。
- 数据契约继续用 jsonschema（L0 已有 `validate_capabilities` / `check_mcp_tool_drift`）。
- 交易链路用 golden 数据集回归（dream-harness-bridge 已有 `golden_set.json`，扩到核心策略）。

**证据包**：每次"完成"必须附**命令 + 结果**，接入现有 [dream-acceptance-verify SKILL](./skills/dream-acceptance-verify/SKILL.md) 五维验收，并保留 45 的 `eval_id + 证据包`；CI artifact 留痕。

**度量**：**45 自测通过率 = 100% 且已接入 CI**、PR 测试阻断率 = 100%（白名单）、根 collect 错误数 = 0、覆盖率 ratchet 地板 ↑、golden 回归通过率、"自报完成但无证据"的提交数 = 0。

---

### L3 Prose 规则 — 越少越好，且可退化

**目标**：prose 只保留"无法机器判定"的判断类内容（设计取舍、风险口径、领域语义），其余一律上移。

**规则准入**：

每条 prose 规则（CLAUDE.md / SPEC / SKILL 中的"必须/禁止/默认/上限/下限"）必须标注：

```
[可机器化?] 是/否
[失效条件] 什么情况下该规则不再适用
[迁移到期日] 若可机器化，最迟哪天上移到 L1/L2 并从 prose 删除
```

**单一真源 + 渐进披露**：CLAUDE.md 只放"入口 + 索引"（已基本如此），细则分层存放；避免把整份长文档塞进 Agent 上下文导致 context rot。

**度量**：prose 硬约束条数（CLAUDE.md 当前 15 行）应**下降**；已迁移到机器校验的规则数 ↑。**两者一降一升是体系进化的核心信号**。

---

### L4 人工 Review — 只花在不可逆决策

**目标**：人工注意力只投在机器无法替代的判断上，其余由 L0–L2 承担。

**人工只审三类**：

1. **高 blast radius**：多仓改动、DB schema 迁移、公共 API 变更、资金链路改动。
2. **需求歧义**：需求本身不清晰，需要人裁决方向。
3. **架构不可逆决策**：选错会造成大量返工的结构性选择。

**其余靠门禁 + 结构化摘要**：PR 模板强制填写（意图 / AC→测试→结果 / 风险 / 回滚），让 reviewer 30 秒内判断"要不要细看 diff"。

**review 回流闭环（关键）**：

每个 review 发现必须归类为以下之一，并转成对应层的工单：

| review 发现分类 | 归属层 | 转成 |
|---|---|---|
| 代码结构/边界缺陷 | L0 | 边界规则 / 重构工单 |
| 缺少 lint/类型规则 | L1 | 新增 lint 规则 |
| 缺少测试/契约 | L2 | 新增测试/契约 |
| 缺少 prose 规则 | L3 | 新增 prose（并标可机器化?） |
| 纯判断/设计取舍 | L4 | 记录决策，无需机器化 |

**度量**：review 中"本可机器化"问题（前四类）占比应**趋零**；单 PR 平均 review 时间下降。

---

## 3. 架构层验收测试集（硬要求：架构层级必须真实通过）

**定义**：架构层验收 = 下列测试集全部 PASS，且全部接入 CI 阻断；任一红即判定"架构层未过"，不得发布，也不得通过 `continue-on-error` 或移出 `testpaths` 掩盖。

| # | 测试集 | 路径 | 验什么 | 当前实测（2026-12-10） |
|---|---|---|---|---|
| A1 | L0 共享契约 + C10 | `44-三端协作架构系统/shared/tests/` | 三端共享契约；DB 直连棘轮 | ❌ C10 红（白名单外 sqlite3 直连：15/16/19 域） |
| A2 | MCP shell 契约 | `mcp_shells/` | shell 工具契约、trace_id 贯穿 | 未确认（需单独执行） |
| A3 | SACG 架构层 | `1-ARCHITECTURE/dreamos-tests/` | sense/arrange/compute、intent、reflector、compressor、budget | ❌ 多项红（classic pipeline 5 项、sense layer、acg layers、multi scenario），且不在 `testpaths`/CI |
| A4 | L0 契约 CI job | `.github/workflows/l0-contracts.yml` | capabilities/registry/drift/直接连接门 | ⚠️ 部分阻断，依赖 A1 是否绿 |
| A5 | 45 工程类评测器 | `45-评测系统/evaluators/engineering/` | 扫描/测试/diff coverage/追溯 | ⚠️ 45 自测 3 红，未接 CI |
| A6 | 前端边界与类型 | `3.1-FRONTEND`（tsc/jest/`check:boundary`） | 路由边界、类型、单测 | ✅ CI 阻断（但 eslint 未接） |

**判定**：A1–A6 全绿 = 架构层通过（release gate）。当前 **0/6 全绿**（A6 最接近）。

**接入与修复动作（在 P0-地基 执行）**：

1. `dreamos-tests` 纳入 `pyproject.toml` 的 `testpaths`，并接入 CI blocking job。
2. 逐项区分"代码 bug"与"测试断言过期"：前者修代码，后者更新断言并在 CHANGELOG 记录原因；**禁止直接删测试**。
3. C10 违规逐条处理：修复或在 `db_direct_whitelist.tsv` 显式登记并注明理由，禁止静默放过。
4. `mcp_shells/` 契约单独成 job，与 L0 契约并列阻断。

**修复顺序**：先定性（bug/过期）→ 再修绿 → 最后阻断。顺序颠倒会导致门禁长期红灯而被绕过。

---

## 4. 与工程成熟度评估 M1–M3 的对齐

本体系的落地路线与 [ASSESSMENT-20261126-ENGINEERING-MATURITY.md](./ASSESSMENT-20261126-ENGINEERING-MATURITY.md) 的 M1–M3 里程碑一一对应。**M1 的前置条件是 P0-地基（45 自测全绿 + 45 接入 CI + 根 collect 清零 + 架构层测试定性）已达成**：

| 里程碑 | 评估报告承诺 | 本体系对应动作 |
|---|---|---|
| **M1 可收集**（第 4 周） | `pytest --collect-only -q` 退出码 0；新增 `sys.path.insert` = 0 | L0 边界契约（禁新增 sys.path）+ L2 统一测试入口 |
| **M2 可阻断**（第 8 周） | 核心 5 模块测试 blocking 且绿；C10 = 0；coverage 非回归门禁生效 | L2 测试阻断改造 + L1 mypy/bandit 接入 + 覆盖率 ratchet |
| **M3 可收敛**（第 12 周） | 巨文件单副本；DEBT 自动生成新鲜度 ≤7 天；main 分支保护 | L0 单一实现副本 + L3 规则台账自动生成 + L4 PR 模板/分支保护 |

---

## 5. 规则台账（prose → 机器校验的迁移机制）

运营台账见 [`61-工程护栏工程/GUARDRAIL_REGISTRY.md`](../61-工程护栏工程/GUARDRAIL_REGISTRY.md)（已从 1-ARCHITECTURE 迁入，本文档定义其格式），登记每条可机器判定规则：

| 字段 | 说明 |
|---|---|
| `GR-ID` | 规则唯一编号，如 `GR-L1-001` |
| 层 | L0/L1/L2/L3/L4 |
| 规则内容 | 一句话 |
| 载体 | 代码结构 / ruff 规则 / mypy / pytest / import-linter / CI workflow |
| 来源 prose | 对应 CLAUDE.md / SPEC 的哪条（迁移后从 prose 删除） |
| 阻断性 | blocking / advisory |
| Owner | 负责维护的人/Agent |
| 状态 | draft / active / migrated（已上移）/ deprecated |
| 到期日 | 若为 prose，上移截止日 |

**首批候选规则**（以 45 SPEC §5.3 工程类硬性项为基线，避免两套口径漂移；P0 落地）：

| GR-ID | 层 | 规则 | 载体 | 对齐 45 |
|---|---|---|---|---|
| GR-L2-001 | L2a | 核心白名单测试必须 blocking | ci.yml quality-gate 纳入 test 结果 | E-W1 用例通过率 |
| GR-L2-002 | L2b | 新增行覆盖率 ≥0.80（按 base_sha 自算） | 45 工程类评测器 | E-H4 |
| GR-L2-003 | L2b | 秘密泄露命中即失败 | secret scan + 45 | E-H1 |
| GR-L2-004 | L2b | 依赖 CRITICAL=0；HIGH 且有修复版本=0 | 45 工程类评测器 | E-H2 |
| GR-L2-005 | L2b | commit ↔ build_digest ↔ SBOM 三方一致 | 45 工程类评测器 | E-H3 |
| GR-L2-006 | L2b | CI 无 `\|\| true` / `--exit-code 0` / 未登记 skip | 45 旁路痕迹检测 | E-H5 |
| GR-L1-001 | L1 | mypy 核心目录严格 | ci.yml 新增 mypy job（ratchet） | — |
| GR-L1-002 | L1 | eslint 前端检查 | 补 eslint.config.js + CI | — |
| GR-L0-001 | L0 | 禁止新增 `sys.path.insert` | 已有 C10 棘轮，提升为 blocking | — |
| GR-L4-001 | L4 | PR 必须填结构化摘要 | 新增 `.github/PULL_REQUEST_TEMPLATE.md` | — |

---

## 6. 落地路线图

| 阶段 | 时间 | 动作 | 对应里程碑 |
|---|---|---|---|
| **P0-地基** | 第 0–1 周 | ① 定位并修绿 45 自测 3 红<br>② 新建 `45-verify.yml`，45 自测 + 契约测试接入 CI（根门禁）<br>③ 清零根 `pytest --collect-only` 的 23 个收集错误<br>④ 架构层测试集 A1–A6 逐项定性（代码 bug / 断言过期）并修绿、接入 CI<br>⑤ C10 违规逐条修复或显式登记 | M1 前置 |
| **P0** | 第 1–2 周 | ① ci.yml Quality Gate 纳入 test（核心白名单阻断）<br>② mypy 进 CI（ratchet，核心目录）<br>③ 补 eslint 配置并进 CI<br>④ 建 `61-工程护栏工程` 模块，台账迁入（`GUARDRAIL_REGISTRY.md`）<br>⑤ 新增 PR 模板 | M1 启动 |
| **P1** | 第 3–8 周 | ① import-linter 边界契约（3–5 条）进 CI<br>② knip 死代码检测<br>③ 3–5 条自定义 lint 规则（从 CLAUDE.md 高频 prose 提炼）<br>④ 覆盖率 ratchet + nightly 全量测试 | M2 |
| **P2** | 第 9–12 周 | ① property-based / golden 回归扩到核心策略<br>② 关键状态机形式化不变式<br>③ review 回流季度复盘（度量"可机器化问题占比"）<br>④ main 分支保护生效 | M3 |

> **阶段门**：P0-地基未全绿，不进入 P0；P0 未完成，不启动 P1。禁止跳阶段（跳阶段会把门禁变成长期红灯）。

---

## 7. 验收标准（体系是否生效，可机器判定）

1. **45 通过**：45 自测 100% 绿且已接入 CI；部署/L0 沉淀强制 `eval_id` PASS + 新鲜度校验。
2. **架构层通过**：§3 的 A1–A6 全部 PASS 且全部接入 CI 阻断。
3. **测试可收集**：根目录 `pytest --collect-only -q` 退出码 0。
4. **L2a 阻断**：`ci.yml` 中核心白名单 test job 无 `continue-on-error`；quality-gate 对 `test` 失败判红。
5. **L1 覆盖**：CI 跑 ruff + black + mypy + bandit + eslint，任一失败 exit 1。
6. **L0 边界**：import-linter 边界检查在 CI 中阻断；`sys.path.insert` 新增数 = 0（ratchet）。
7. **L3 退化**：CLAUDE.md 硬约束条数较 v1.0 基线下降；已迁移规则数上升。
8. **L4 回流**：review 发现中"可机器化"问题占比 < 20%（季度度量）。
9. **进化信号**：prose 条数 ↓ 且 机器规则条数 ↑ 同时成立（任一不成立即体系退化）。

---

## 变更记录

| 版本 | 日期 | 变更内容 |
|---|---|---|
| v1.0 | 2026-12-10 | 初始版本：五层模型 + 现状盘点 + 设计详解 + 规则台账格式 + P0–P2 路线图，对齐 ASSESSMENT-20261126 的 M1–M3 |
| v1.1 | 2026-12-10 | 评审修订：① L2 拆为 CI 快检 + 45 终审，终审口径直接采用 45 SPEC §5.3 的 E-H1~E-H5；② 新增 §0.3 实测基线（45 自测 3 红、未接 CI、根 collect 23 错误、架构层多头红）；③ 新增 §3 架构层验收测试集 A1–A6 与判定；④ 路线图新增 P0-地基 并设为 P0 前置门；⑤ 规则台账首批对齐 45 硬性项；⑥ 验收标准新增 45 通过 / 架构层通过 / 可收集三项 |

---

**文档版本**: v1.1
**最后更新**: 2026-12-10
