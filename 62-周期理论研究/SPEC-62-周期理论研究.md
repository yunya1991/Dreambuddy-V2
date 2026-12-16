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
| 库兹涅茨/地产（15–25y） | B | `phase_prior`（条件） | 代理 `HOUST` 1959→814 obs（约 3.3 轮）；房价仅 1987→ |
| 朱格拉（7–11y） | B | `phase_prior`（条件） | 主代理 `GPDI` 1947→；辅助 `NEWORDER` 1992→417 obs |
| 基钦/库存（3–5y） | B | `background_label` + `shadow_record_only` | 四阶段口径中美分立；`BUSINV`/`ISRATIO` 1992→417 obs；**2026-12-16 增量检验未通过 → 暂禁 `modulator`** |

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

## 七 · 研究计划（独立研究范围：四周期全量）

| 阶段 | 内容 | 交付 |
|---|---|---|
| R1 | 文献基座：康波（Kondratieff/熊彼特/范·杜因/Solomou 反例）、库存（Kitchin/Metzler/中美四阶段）、朱格拉、库兹涅茨 | 每层「定义 + 证据 + 反例」三栏并入 registry |
| R2 | 书籍蒸馏：周金涛《涛动周期论》《人生就是一场康波》 | `docs/DISTILL-涛动周期论-v1.md`（相位表 + 映射表 + 可证伪清单） |
| R3 | 口径冲突裁决：中周期 6 vs 9、第五次康波起止、库存中美口径 | registry 冲突表 + 契约 `disputes[]` 定稿 |
| R4 | 资产映射证据强度分级：哪些只配 `display_only` | `asset_mapping[]` 完整填充 |
| R5 | 契约定稿 + schema 校验 | `theory_contract.v1.json` 过 schema + 人工评审 |
| R6 | 移交 40：40 的 P1b 若落地，只读本契约 | 40 侧 fail-open 测试通过 |

## 八 · 验收标准

- **AC1** 契约通过 JSON Schema 校验，且 `forbidden` 恒含 `direction_vote`。
- **AC2** 每个条目三栏齐备，无「只叙当可算」的条目。
- **AC3** 每条争议均有 `alternatives` + 来源，不允许单一"权威相位"。
- **AC4** 40 在契约缺失/schema 不符/过期时，产物与今日完全一致（回归）。
- **AC5** 62 无任何 `.py` 运行时产物、无定时任务、不写其它域文件。
- **AC6** 契约改动 100% 经人工 PR，`reviewed_by`/`changelog` 完整。

## 八-B · 验收自查（2026-12-16，契约 v0.2.0）

| AC | 标准 | 结果 | 证据 |
|---|---|---|---|
| AC1 | 契约过 JSON Schema 且 `forbidden` 恒含 `direction_vote` | ✅ 通过 | Draft2020-12 校验 0 违规；四周期 `forbidden` 均含 `direction_vote` |
| AC2 | 每条目三栏齐备，无「只叙当可算」 | ✅ 通过 | registry §1 四层均有三栏；黄金/地产映射全部 `display_only`，未进 `allowed` |
| AC3 | 争议有 `alternatives` + 来源 | ✅ 通过 | 契约 `disputes` 2 条 + registry §3 共 7 条（新增四阶段长度、三次机会节点） |
| AC4 | 契约缺失/过期时 40 产物不变 | ⚠️ 未触发 | 40 当前**无任何** `theory_contract` 引用（无消费端），fail-open 回归无对象；40 P1b 接入时必须补 |
| AC5 | 62 无 `.py`、无定时任务、不写他域 | ✅ 通过 | 目录内仅 `.md/.json`；无 cron/launchd；对 63 卡片仅只读引用 |
| AC6 | 契约改动经人工 PR + changelog 完整 | ✅ 通过 | v0.2.0 已写 `changelog`；`reviewed_by=zhangjiangtao`（2026-12-16 人工签署，方案 A），契约定稿 |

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
