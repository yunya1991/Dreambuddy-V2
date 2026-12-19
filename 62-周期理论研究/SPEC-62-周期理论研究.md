# SPEC: 62-周期理论研究 — 周期理论的唯一权威来源与理论契约

> 版本：v0.1（研究章程 + 契约定义，未落地任何计算）
> 日期：2026-12-16
> 下游：`40-周期神经网络系统`（只读消费理论契约）；40 → 42 → 43 → 50 链路不变
> 关联：[40/docs/RESEARCH-周期理论应用-v0.1.md](../40-周期神经网络系统/docs/RESEARCH-周期理论应用-v0.1.md)（工程视角快照）、[40/docs/REVIEW-周期理论应用-v0.1.md](../40-周期神经网络系统/docs/REVIEW-周期理论应用-v0.1.md)（评审决议）

## 零 · 为什么单独成域

不是因为"周期比别的理论重要"，而是因为**生命周期不同**：

| 维度 | 代码域（40） | 理论域（62） |
|---|---|---|
| 变更节奏 | 日更、可测试、可回滚 | 季度/年度人工评审，一次改版需留痕 |
| 失败代价 | 产物错 → 门禁拦截 | 口径错 → 全下游长期污染 |
| 验证方式 | 单测 + 回归 + 回放 | 文献溯源 + 反例 + 可证伪性检查 |
| 产出形态 | 运行时 JSON 产物 | 版本化契约 + 研究档案 |

把两者混在 40 的后果已被实证证明（2026-12-16 P0.5 增量检验）：**库存相位对 SPX 无增量（p=0.16–0.23）、对 BTC 60 日仅边缘（joint p=0.0499，多重检验后不显著）**。若理论资产与计算实现同域，一次验证失败会把文献沉淀一起否定；分离后，理论沉淀有效、计算被如实降级。

## 一 · 定位与 SSoT 切分（硬约束）

**62 拥有**：定义、久期口径、证据分级、相位表、口径冲突登记、文献蒸馏、资产映射的文献证据强度。
**40 拥有**：实现、验证、降级、产物、约束。

- 62 是周期理论口径的**唯一权威（SSoT）**；40 SPEC 中相关表述一律视为**下游实现说明**，冲突时以 62 契约版本为准。
- 62 **不直连** 42/43/50，不写 `macro_constraint.json`，不改任何其它域产物。
- 40 读取契约时 `fail-open`：契约缺失/过期/schema 不符 → 行为与今天完全一致（不引入新约束）。

## 二 · 边界红线（强制）

1. **不产交易信号**，不产出任何被交易链路直接消费的方向量。
2. **不做相位计算**（无脚本、无定时任务）。相位由文献/人工判定并写入契约；计算归 40 的 P1b（若获准落地）。
3. **不写 `macro_constraint.json`**，不参与 caps 包络。
4. **契约只增不改**：字段只允许新增；删除/改义必须升 major 版本并在 `deprecations[]` 留痕。
5. **"更高一级"只表达为"定义权"**，不表达为"约束权"；域编号不产生权力。

## 三 · 目录结构

```
62-周期理论研究/
├── SPEC-62-周期理论研究.md          # 本文件（定位/边界/契约/准入/验收）
├── THEORY-REGISTRY.md               # 理论条目登记：可计算 / 仅叙 / 明确拒绝 三栏
├── theory_contract.v1.json          # 机器可读理论契约（40 只读消费）
├── schemas/
│   └── theory_contract.v1.schema.json
└── docs/
    └── DISTILL-<书名>-v1.md         # 书籍蒸馏（按 THEORY-REGISTRY 优先级产出）
```

## 四 · 理论契约 `theory_contract.v1`

### 4.1 字段语义

| 字段 | 含义 | 约束 |
|---|---|---|
| `schema` / `version` | 契约标识与语义版本 | `version` 变更必须人工评审并更新 `reviewed_by`/`reviewed_at` |
| `cycles.<id>.definition` | 久期区间、驱动机制 | 必须给 `primary_source` |
| `cycles.<id>.evidence_level` | A/B/C/D | A=同行评审/官方；B=央行/机构/券商；C=研报/媒体/本仓；D=待核实 |
| `cycles.<id>.disputes[]` | 口径冲突与争议 | 必须给 `alternatives` 与来源 |
| `cycles.<id>.compute_policy.allowed` | 允许的下游用法 | 取值集：`background_label` / `phase_prior` / `modulator` / `shadow_record_only` / `none` |
| `cycles.<id>.compute_policy.forbidden` | 永久禁止用法 | 恒含 `direction_vote` |
| `cycles.<id>.methods[]` | 可计算方法（供 40 实现，62 不实现） | 必须给参数与陷阱 |
| `cycles.<id>.data_requirements[]` | 数据门槛与实测可得性 | 只写事实与实测值，不写计划 |
| `cycles.<id>.empirical` | 已知实证结论（含否证） | 必须带日期与口径 |
| `nesting` | 嵌套比例 + 一致性校验规则 | 比例仅作校验，不作相位推断 |
| `asset_mapping[]` | 周期 → 资产的文献观点 | `apply_scope ∈ {display_only, prior, modulator}` + `evidence_level` |
| `consumer_rules` | 下游必须遵守的读取规则 | 含 fail-open 与禁止项 |

### 4.2 条目准入（三栏判定）

每个理论条目必须同时给出三栏，缺一不得进契约：

- **可计算项**：有数据、有方法、有门槛、有降级链 → 可进 `compute_policy.allowed`
- **仅叙事项**：只能作为叙事/展示 → `display_only`
- **明确拒绝项**：已证伪或不可检验 → 进 `forbidden` 并写理由

### 4.3 版本与审批

- 契约修改**仅允许人工 PR**；禁止任何脚本自动改写（含 LLM 生成）。
- `version` 遵循 semver：新增条目 minor；改变已有相位/口径 major。
- 每次修改必须更新 `reviewed_by`、`reviewed_at`、`changelog[]`。
- 康波相位表独立版本号 `kd.v1`，与整体契约版本解耦。

## 五 · 四周期条目现状（以契约为准）

| 层 | 证据 | 允许用法 | 现状 |
|---|---|---|---|
| 康波（45–60y） | A（争议）/C（分期） | 仅 `background_label` | 相位表人工维护；两套起止口径并存，标 `disputed` |
| 库兹涅茨/地产（15–25y） | B | `phase_prior`（条件） | 代理 `HOUST` 1959→815 obs（约 3.3 轮，2026-12-18 已采集并回填 19 DAL）；房价仅 1987→ |
| 朱格拉（7–11y） | B | `phase_prior`（条件） | 主代理 `GPDI` 1947→（季频，已采集）；辅助 `NEWORDER` 1992→417 obs（未采集） |
| 基钦/库存（3–5y） | B | `background_label` + `shadow_record_only` | 四阶段口径中美分立；`BUSINV`/`ISRATIO` 1992→418 obs（2026-12-18 已采集并回填 19 DAL）；**2026-12-16 增量检验未通过 → 暂禁 `modulator`** |
| 基钦分支 · BTC 减半（3.8–4.2y） | C | `background_label` + `shadow_record_only` | 契约 v0.6.0（`parent_cycle=kitchin`，非独立第五周期）；**计算源=40 `scripts/halving_theory.py`（唯一，产物 `theory_cycle.json#halving`）**；11 已删除 4y 曲线与弹性边界/锚点大调整；拐点为事后识别（新高 + ≥45% 回撤），禁止价格目标；作为基钦分支不参与 1:3:6:18 嵌套 |

> `modulator` 解禁条件：控制美林象限后增量显著（多重检验后仍显著）+ 走前样本外不劣化 + 与美林相关系数 < 0.7。三项同时满足才允许升 `compute_policy.allowed`。

## 六 · 与 40 的接口时序

```
62（人工评审，季度/年度）
  └─ theory_contract.v1.json（含 kd.v1 相位表）
        ↓ 只读
40 P1b（若落地）
  ├─ 校验 schema / version / reviewed_at 新鲜度
  ├─ 按 compute_policy 决定输出形态（background_label / phase_prior / shadow）
  └─ 任何不符 → fail-open：不输出、不阻塞日更
        ↓
42 → 43 → 50（链路不变；theory_contract 永不被它们直接读取）
```

### 6.1 消费端现状（2026-12-18 复测）

| 消费端 | 引用方式 | 现状 |
|---|---|---|
| 40-周期神经网络系统 | 只读 `theory_contract.v1.json`（`scripts/p1b_theory_cycle.py`） | ✅ P1b 已落地（2026-12-18）：读契约相位表与 `compute_policy`，产出 `theory_cycle.json`；契约缺失/schema 不符/`reviewed_at` 超 180 天 → 全层降级、不输出相位、退出 0；产物**不被** P1–P4/P4b 读取（第一阶段零耦合） |
| 3.1-FRONTEND | `GET /api/theory/contract` + `GET /api/cycle/theory` + `GET /api/cycle/halving` | ✅ 只读展示：证据 Tab 呈现契约原文，曲线 Tab 呈现宏观三周期（P1b 产物）+ 减半分支（同源 `theory_cycle.json#halving`，2026-12-19 起不再读 11）；三接口均 fail-open 灰显 |
| 42 / 43 / 50 | 无 | 按 §二 红线永不直读 |

**结论（2026-12-18 更新）**：40 侧已落 P1b 引擎（`scripts/p1b_theory_cycle.py` → `theory_cycle.json`），但**仍不向交易链输出任何周期信号**——产物不被 P1–P4b 读取，且 `direction` 恒为 `null`。可输出上限仍被 `compute_policy` 锁死：康波仅 `background_label`、基钦 `background_label + shadow_record_only`、库兹涅茨/朱格拉 `phase_prior`；四周期 `forbidden` 恒含 `direction_vote`。
P3 数据已就位（HOUST 815 / BUSINV 418 / ISRATIO 418 行，云端 19 DAL 权威库写入 + 本地只读镜像待空间充足后同步），2026-12-18 首版产物实测（R18 端点修复后口径）：库兹涅茨收缩（3 轮，均长 16.08y，自 2021-05 峰后 66 个月）、朱格拉收缩（8 轮，均长 8.38y，自 2024-10 峰后 26 个月）、基钦主动补库（6 轮，均长 5.62y，影子不计权）；嵌套一致性 1 处告警（基钦 5.62y vs 期望 3.33y，偏差 68.8%，只告警不推断）。

### 6.2 前端只读展示通道（2026-12-17 落地）

- 入口（2026-12-18 起）：侧栏一级「周期」→ `/dashboard/cycle`，四 Tab（总览 / 曲线 / 证据 / 研究建议）；证据 Tab 仍为契约原文，旧 `/dashboard/cycle-theory` 重定向到 `?tab=evidence`
- 曲线 Tab（2026-12-18 P3/P4/P5；2026-12-19 减半改源）：康波相位带（契约）+ 宏观三周期（`GET /api/cycle/theory` → `theory_cycle.json`）+ 基钦分支减半（同源 `theory_cycle.json#halving`，独立卡片，不再与 11 FFT 预测混画）
- 曲线 Tab 重点节点（2026-12-18 P5，R19）：三周期卡的算法转折点（峰/谷）、结构性断点、投影时间窗、端点低置信区、数据截止点，以及康波相位块、减半分支的历史/预测分界与理论里程碑，均为可点对象（原生 `button`，键盘可达，×/Esc 关闭），点击在**卡片内**展开详情条；详情只复述产物已有字段（类型 / 时间 / 判定口径 / 该层相位 / 数据截止 / 计权状态），不做任何重算与推断。节点锚定按「最近采样点（±3 月）」对齐——库兹涅茨/朱格拉序列为降采样月份（间隔 1–3 月），按月份字符串精确匹配会静默丢节点
- `GET /api/cycle/theory` 白名单字段（P5 补）：`last_confirmed_phase` / `last_confirmed_turning_point` / `phase_months` / `confirmed` / `endpoint_low_conf_periods`，均只读透传，不新增派生量
- 原入口（2026-12-17 落地，已合并）：`/dashboard/cycle-theory`（`3.1-FRONTEND/src/lib/navigation.ts`）
- 接口：`GET /api/theory/contract`，只返回契约原文 + `version` / `reviewed_by` / `modified_at`，不返回任何派生量
- 页面：四周期 / 康波相位 / 资产映射 / 冲突与缺口 四个子 Tab；前端零统计重算，缺失即灰显
- 边界：只呈现 `compute_policy` 与 `apply_scope` 原文；资产映射一律 `display_only`
- 待签署：契约 `consumer_rules.allowed_consumers` 当前只列 40，前端作为展示层未进白名单；按 §4.3 契约只能人工 PR 修改，留待人工签署时补齐（不阻塞展示）

## 七 · 研究计划（独立研究范围：四周期全量）

| 阶段 | 内容 | 交付 |
|---|---|---|
| R1 | 文献基座：康波（Kondratieff/熊彼特/范·杜因/Solomou 反例）、库存（Kitchin/Metzler/中美四阶段）、朱格拉、库兹涅茨 | 每层「定义 + 证据 + 反例」三栏并入 registry |
| R2 | 书籍蒸馏：周金涛《涛动周期论》《人生就是一场康波》 | `docs/DISTILL-涛动周期论-v1.md`（相位表 + 映射表 + 可证伪清单） |
| R3 | 口径冲突裁决：中周期 6 vs 9、第五次康波起止、库存中美口径 | registry 冲突表 + 契约 `disputes[]` 定稿 |
| R4 | 资产映射证据强度分级：哪些只配 `display_only` | `asset_mapping[]` 完整填充 |
| R5 | 契约定稿 + schema 校验 | `theory_contract.v1.json` 过 schema + 人工评审 |
| R6 | 移交 40：40 的 P1b 若落地，只读本契约 | ✅ 完成（2026-12-18）：40 `scripts/p1b_theory_cycle.py` 只读 `theory_contract.v1.json`（`reviewed_at` 超 180 天/缺失/schema 不符 → 全层降级、不输出相位、退出 0），fail-open 已由 40 侧 15 项测试覆盖 |
| R15 | P3 数据与引擎：18 采集 HOUST/BUSINV/ISRATIO → 19 DAL；40 P1b 引擎 + 前端曲线 | 见 registry R15（2026-12-18 完成） |
| R19 | P5 曲线重点节点交互 + 丢节点修复 | 见 registry R19（2026-12-18 完成） |

## 八 · 验收标准

- **AC1** 契约通过 JSON Schema 校验，且 `forbidden` 恒含 `direction_vote`。
- **AC2** 每个条目三栏齐备，无「只叙当可算」的条目。
- **AC3** 每条争议均有 `alternatives` + 来源，不允许单一"权威相位"。
- **AC4** 40 在契约缺失/schema 不符/过期时，产物与今日完全一致（回归）。
- **AC5** 62 无任何 `.py` 运行时产物、无定时任务、不写其它域文件。
- **AC6** 契约改动 100% 经人工 PR，`reviewed_by`/`changelog` 完整。
- **AC7** 展示端只读：前端只呈现契约字段，零统计重算、不补造相位；契约缺失或解析失败时 fail-open 灰显（不报错、不推断）。

## 八-B · 验收自查（2026-12-16，契约 v0.2.0）

| AC | 标准 | 结果 | 证据 |
|---|---|---|---|
| AC1 | 契约过 JSON Schema 且 `forbidden` 恒含 `direction_vote` | ✅ 通过 | Draft2020-12 校验 0 违规；四周期 `forbidden` 均含 `direction_vote` |
| AC2 | 每条目三栏齐备，无「只叙当可算」 | ✅ 通过 | registry §1 四层均有三栏；黄金/地产映射全部 `display_only`，未进 `allowed` |
| AC3 | 争议有 `alternatives` + 来源 | ✅ 通过 | 契约 `disputes` 2 条 + registry §3 共 7 条（新增四阶段长度、三次机会节点） |
| AC4 | 契约缺失/过期时 40 产物不变 | ✅ 通过（2026-12-18 复测） | 40 P1b 已消费契约；`reviewed_at` 超 180 天 / 缺失 / schema 不符 → 全层降级、不输出相位、`exit 0`，不阻塞日更；40 侧 15 项测试覆盖 fail-open |
| AC5 | 62 无 `.py`、无定时任务、不写他域 | ✅ 通过 | 目录内仅 `.md/.json`；无 cron/launchd；对 63 卡片仅只读引用 |
| AC6 | 契约改动经人工 PR + changelog 完整 | ✅ 通过 | v0.2.0 已写 `changelog`；`reviewed_by=zhangjiangtao`（2026-12-16 人工签署，方案 A），契约定稿 |
| AC7 | 展示端只读、零重算、fail-open | ✅ 通过 | `GET /api/theory/contract` 只返回契约原文；`/dashboard/cycle-theory` 四子 Tab 只渲染契约字段；契约不可用时返回 `fail_open=true` 且页面灰显（本地与云端 `c1626fb86` 均实测） |

校验命令（无脚本落地，符合 AC5）：

```bash
cd 62-周期理论研究
python3 -c "import json,jsonschema;c=json.load(open('theory_contract.v1.json'));s=json.load(open('schemas/theory_contract.v1.schema.json'));jsonschema.Draft202012Validator(s).validate(c);print('AC1 ok', c['version'])"
```

## 九 · 失败形态与退出机制

| 失败形态 | 识别信号 | 处置 |
|---|---|---|
| 退化为文档坟场 | 12 个月内契约零变更且无下游消费 | 降级为 `2-KNOWLEDGE` 子目录，撤销域编号 |
| 变成第二个计算域 | 出现脚本/定时任务 | 立即停止，计算迁回 40 |
| 理论与计算双重实现 | 62 与 40 对同一相位给出不同值 | 以 62 为准，40 实现须引用契约版本号 |
| 契约被自动改写 | 出现脚本写入契约 | 视为红线违规，回滚 + 审计 |

## 十 · 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.1 | 2026-12-16 | 初稿：定位、SSoT 切分、红线、契约 v1 字段、四周期现状、研究计划 R1–R6、验收 AC1–AC6、退出机制 |
| v0.2 | 2026-12-16 | 落地：契约升至 v0.2.0（资产映射 5 条、distill 源切到 63）；registry R3/R4/R5 定稿；新增 §八-B 验收自查（AC1/2/3/5 通过，AC4 未触发，AC6 待人工签署） |
| v0.3 | 2026-12-16 | 契约人工签署：`reviewed_by=zhangjiangtao`，AC6 由 🟡 转 ✅；剩余唯一未闭环项为 AC4/R6（40 无消费端，未触发） |
| v0.4 | 2026-12-17 | 新增 §6.1 消费端现状（40 零引用、理论周期未接运行时、**当前不能输出周期信号**）与 §6.2 前端只读展示通道（`/dashboard/cycle-theory` + `/api/theory/contract`）；新增 AC7（展示端只读/fail-open）；AC4 证据补 2026-12-17 复测 |
| v0.5 | 2026-12-18 | 契约升 v0.3.0：新增 `halving`（BTC 4 年减半）条目，schema `cycles` 同步 required；§五 增行；R8 调研+设计稿、R9 条目落地 |
| v0.6 | 2026-12-18 | 契约升 v0.3.1：减半计算源确权为 11 域 `/api/morph/cycle`（62 只定口径、40 不重复实现）；修正实证天数 369/525/548；`consumer_rules.scope_note` 限定约束仅覆盖 62→40 链路；R10 完成 |
| v0.7 | 2026-12-18 | 前端 P1 落地：`/dashboard/cycle` 单入口四 Tab（总览/曲线/证据/研究建议），`/dashboard/cycle-theory` 重定向 `?tab=evidence`；零计算、零推断，缺数据灰显「未接入」；R11 完成 |
| v0.8 | 2026-12-18 | 契约 v0.4.0：减半归入基钦分支（`parent_cycle=kitchin` / `is_branch=true` / `kitchin.branches`）；P2 落地代理 `/api/cycle/halving`（fail-open、剔除 `price_hist`）与基钦分支曲线组件；R12 完成 |
| v0.9 | 2026-12-18 | 11 侧取窗修复 + 轨迹回填（R13）：删除二次反转、hist 取最新窗口，新增 T_A6；拉 OKX 300 根 + pipeline 回填 300 frame（DB max 2026-12-17）；API 由 731d/深度衰退修正为 971d/66.51%/恐慌 |
| v1.0 | 2026-12-18 | P3 落地（R15）：18 域 FRED 新增 HOUST/BUSINV/ISRATIO 并回填云端 19 DAL（815/418/418 行）；40 新增 `p1b_theory_cycle.py` + `config/theory_cycle_params.json` + 11 项测试，产物 `theory_cycle.json`（CF 带通 + Bry-Boschan + 端点低置信 + fail-open，direction 恒 null）；前端新增 `/api/cycle/theory` 与曲线 Tab 三行实线；契约升 v0.5.0 仅同步 data_requirements 采集状态；§6.1 消费端现状更新 |
| v1.1 | 2026-12-18 | P4 落地（R16）：P1b 产物新增 `projection`（仅时间窗口：锚点 + 均长/2 ± 均长/4，`counts_weight=false`，不含价格）；前端右端淡紫带 + 「投影 YYYY-MM ~ YYYY-MM（时间窗·不计权）」chip；43 `cycle4y_t_rel` 补 `proxy_domain=price_position_1460d` 消歧义（不改名、不动逻辑） |
| v1.2 | 2026-12-18 | 数据消费面补齐（R17）：总览四卡与分层时间轴接入 `/api/cycle/theory`（相位/轮次/均长/投影窗/一致性/数据截止）；新增 18 域 `scripts/fred_dal_refresh.sh`（幂等 + 锁 + 自动 `.backup`），云端 crontab 每日 23:20 刷新 HOUST/BUSINV/ISRATIO/GPDI → 19 DAL，P1b 次日 00:02 读到的即当日数据 |
| v1.3 | 2026-12-18 | 端点缺陷修复（R18，用户批准方案 1–3）：① 端点保护首尾对称（`guard_obs = min_phase_obs/2`），首尾各 `guard_obs` 个观测不参与极值识别——原实现只在末端防伪谷，但序列首点「恰好是窗口最大」同样会造伪峰（库兹涅茨 1959-01）；② 端点相位降级：`obs_since < confirm_obs`（`max(endpoint_low_conf_periods, guard_obs+1)`）时相位写 `undetermined_endpoint`，保留 `last_confirmed_phase` / `last_confirmed_turning_point`，前端灰显「端点未定」；③ 最短相位 = 周期中值 × 0.25（原 `band[0]×0.5/2` 对朱格拉只折算 1.75y，过松），并加 `min_half_obs = band[0]×0.4` 半周期硬校验（峰谷距过短且振幅未扩大 → 噪声）；`months_since_turn` 改真实日历月。实测相位由「扩张」纠正为「收缩」（库兹涅茨 3 轮/16.08y、朱格拉 8 轮/8.38y），测试 12→15 项全通过，`direction` 仍恒 null，门禁阈值与 §二 红线未改 |
| v1.4 | 2026-12-18 | 曲线重点节点交互（R19，P5+）：三周期卡新增可点节点（算法转折点/结构性断点/投影窗/端点低置信区/数据截止）、康波相位块与减半分支（历史-预测分界、`cycle4y.milestones` chip），点击在卡内展开详情条（只复述产物字段：类型/时间/判定口径/该层相位/数据截止/计权），原生 `button` 可键盘操作、×/Esc 关闭；修复静默丢节点（降采样月份按最近点 ±3 月对齐，库兹涅茨节点 4→6）；`/api/cycle/theory` 白名单补 `last_confirmed_phase` / `last_confirmed_turning_point` / `phase_months` / `confirmed` / `endpoint_low_conf_periods`（只读透传）；新增前端 `cycle-nodes.test.tsx` 5 例。契约未改（仍 v0.5.0），`direction` 仍恒 null |
| v1.6 | 2026-12-19 | 减半实际/偏差/有界校准（R21，见 [SPEC-62-减半实际偏差与校准-v0.1.md](./SPEC-62-减半实际偏差与校准-v0.1.md)）：契约 v0.7.0 增 `actual_deviation_calibration`；40 只读 19 DAL `BTC/USDT close_1d`，输出 `actual`（峰值/谷底/回撤）/`deviation`（min-max 形态对齐 gap）/`calibration`（δ±120d、β±0.15，改善≥10% 生效，触界 `at_bound`）；前端新增三线对齐图（理论/实际/校准+偏差面积）与校准条；预注册理论曲线不变，仍 shadow/不计权、无价格目标 |
| v1.5 | 2026-12-19 | 减半宏观迁出 11（R20，见 [SPEC-62-减半宏观迁移-40域-v0.1.md](./SPEC-62-减半宏观迁移-40域-v0.1.md)）：契约 v0.6.0，`canonical_source` 改源 40 `scripts/halving_theory.py`（参数外置 `config/halving_params.json`，PCHIP + 16 锚点），`methods` 增 `halving_aligned_pchip_theory`；40 P1b 产物 `theory_cycle.json.halving` 从指针升级为完整块（`computed_by_40=true`、`counts_weight=false`、`direction=null`、含 series/milestones/t_rel_current）；前端 `/api/cycle/halving` 改读 40 产物并拆卡（不再混画 11 FFT 预测）；11 删除 4y 曲线、轨道三弹性边界、锚点大调整及 11 个测试文件，`/api/morph/cycle_bounds` 下线；23 零改动 |
