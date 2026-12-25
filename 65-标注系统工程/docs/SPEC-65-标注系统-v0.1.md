# SPEC — 65 域 标注系统（v0.1）

> **定位**：标注**执行层**——把 64 域定义的标签口径落成可操作的标注任务、人工标注台、双标仲裁与产物导出。
> **不定义口径、不训练模型、不碰生产数据。**
> **状态**：SPEC 草案（待三图与评审）
> **前置依赖**：64 域需先增补 `contracts/label_schema.v1.json`（本 SPEC §13）

---

## 0. 结论摘要

| 结论 | 内容 |
|---|---|
| 是否新域 | 是，65 域，编号此前空闲 |
| 与 64 的关系 | 64 定口径（A），65 执行标注（R）；65 只读 64 契约，不派生第二套标签定义 |
| P0 范围 | 任务生成 → 标注台 → 双标 → 仲裁 → 导出（六件事） |
| 首个目标 | 1,500 条人工金标 + 一批带血缘的 `label_manifest` |
| 技术形态 | 本地 FastAPI（`127.0.0.1:8098`）+ 单页前端 + SQLite |
| 硬门禁 | α ≥ 0.75、自动标签 vs 金标一致率 ≥ 0.85、每标签 ≥ 200、无时间泄漏；不过门禁不得导出 |

---

## 1. 背景与问题

### 1.1 现状盘点（本地实测，2026-12-24）

| 资产 | 路径 | 规模 | 标签来源 | 问题 |
|---|---|---|---|---|
| 事件样本（含标签） | `29-事件驱动策略系统/ml_data/experiments/event_samples_1400d_ev_micro_1h_labels.jsonl` | 21,688 条 / 31 字段 | 规则 + 行情结果反推（`forward_return_4h/24h`） | 已有 `llm` 字段但**全为 `None`**，从未填过 |
| 语义事件 | `39-金融语义蒸馏系统/semantic_events.jsonl` | 80,224 条 / 16 字段 | `finbert-tone-chinese` 打分（置信 0.977） | 单一模型的弱标签，未经验证 |
| 快讯 + 情感 | `29-事件驱动策略系统/ml_data/newsflash_refresh_365d.jsonl`、`.sentiment.jsonl` | 55,999 / 56k | 模型弱标注 | 同上 |
| RL 样本 | `23-四层闭环自进化交易架构/dreambuddy_evolution/gene_data/shadow_rl_samples.jsonl` | 482,342 条 / 5 字段 | 行情结果反推（`state/action/reward`） | 数值型，非文本 SFT 格式 |
| 认知记忆 | `4-MEMORY/data/cognitive_memory.db` | 5,739 条（3,623 条 C 级） | `verify` 成功/失败 | 可做偏好对候选，但无偏好对产物 |

**共性缺口**：无人工金标集、无标注工具、无一致率统计、无血缘 manifest。数据很多，但没有一条能回答"这批标签是谁给的、准不准、能不能复算"。

### 1.2 问题定义（本 SPEC 要解决的）

| 编号 | 问题 | 后果 |
|---|---|---|
| P1 | 弱标签被当成真标签 | 用 finbert 结果训 4B，模型上限 = finbert |
| P2 | 无一致性与泄漏校验 | 脏数据训完才发现，返工成本最高 |
| P3 | 无血缘 manifest | 训练结论不可复算，与 64 域"结论不可比"同源 |
| P4 | 人工标注无工具 | 1,500 条金标靠手工文件编辑，不可规模化、无法双盲 |

---

## 2. 目标与非目标

### 2.1 目标

- **G1** 提供可用标注台：单条卡片式（原文 / 上下文 / 标签候选 / 快捷键），单条 ≤ 20 秒
- **G2** 双盲双标 + 仲裁，自动计算 Krippendorff's α
- **G3** 产出带血缘的 `gold_*.jsonl` 与 `label_manifest.json`
- **G4** 质量门禁前移：α / 一致率 / 配额 / 泄漏四项在**导出前**校验

### 2.2 非目标（明确划外）

| 不做 | 归属 |
|---|---|
| 定义标签取值域与判定规则 | 64 域 `label_schema.v1.json` |
| 生产标签内容（finbert / 规则 / 蒸馏） | 39 域 |
| 模型训练与编排 | 各应用域 + 64 编排 |
| 模型评测与晋升门禁 | 45 域 |
| 外部众包标注员管理、标注计件结算 | 不做 |

---

## 3. 职责边界（RACI）

| 事项 | 65 标注系统 | 64 模型训练 | 39 语义蒸馏 | 45 评测 | 18/19 数据 |
|---|---|---|---|---|---|
| 标签口径（取值域/判定规则） | C（只读消费） | **A/R** | C | I | I |
| 待标样本来源 | **R** | I | **R**（内容） | I | C |
| 标注执行与双标 | **A/R** | I | I | I | I |
| 一致率/α/泄漏校验 | **R** | A（门槛定义） | I | C | I |
| 金标集导出与血缘 | **R** | A（登记） | I | C | I |
| 模型训练 | 不做 | A（编排） | R（各域） | C | I |
| 模型评测与晋升 | 不做 | C | I | **A/R** | I |

依赖方向单向：**65 → 64**（读契约）、**65 ← 39/29/23/19**（只读数据）。禁止反向。

---

## 4. 目录骨架

```
65-标注系统工程/
├── spec/
│   └── label_schema.consumer.md      # 只读消费 64 契约的说明与校验器入口
├── contracts/
│   ├── annotation_task.v1.json
│   ├── annotation_record.v1.json
│   ├── label_manifest.v1.json
│   └── examples/
├── core/
│   ├── taskgen.py                    # 分层抽样 + 配额 + 时间切分
│   ├── sampler.py                    # 去重（MinHash）+ 泄漏检查
│   ├── agree.py                      # Krippendorff's α / 一致率
│   ├── gate.py                       # 四条门禁
│   ├── export.py                     # gold_*.jsonl + label_manifest.json
│   └── store.py                      # SQLite DAO
├── api/
│   └── server.py                     # FastAPI，127.0.0.1:8098
├── web/
│   └── index.html                    # 单页标注台（M1–M5）
├── scripts/
│   ├── annotate.py                   # CLI：task-gen / audit / export
│   └── audit_labels.py               # 只读体检存量弱标签
├── runtime/                          # SQLite 与中间产物（不入库）
├── out/                              # gold_*.jsonl / label_manifest.json
├── tests/
└── docs/
    ├── SPEC-65-标注系统-v0.1.md       # 本文件
    ├── DESIGN-65-annotation-arch.md
    ├── DESIGN-65-annotation-data.md
    └── DESIGN-65-annotation-frontend.html
```

---

## 5. 契约定义（L0，唯一强制）

### 5.1 LabelSchema（**由 64 定义，65 只读**）

65 **不定义**标签 schema。启动时必须读取 64 的**生效口径实例** `registry/label_schema_active.json`，并以其 schema 定义 `contracts/label_schema.v1.json` 校验；两者任一缺失 → 服务拒绝启动（`exit 2`），实例不符合 schema → 同样 `exit 2`，不提供"临时自建 schema"的降级。

> 实现澄清（2026-12-24）：64 的 `contracts/label_schema.v1.json` 是 **schema 定义**（`$id`/`properties`），本身不含口径取值；生效口径实例按 64 既有约定落在 `registry/`（台账目录），文件为 `label_schema_active.json`。65 同时读这两个文件，缺一不可。

必需字段（对 64 的接口要求）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `schema_id` / `schema_version` | str | 版本号参与 manifest 血缘 |
| `labels[].name` | str | 标签名 |
| `labels[].values` | array | 取值域（含 `unknown` / `abstain`） |
| `labels[].decision_rule` | str | 判定规则文本，进标注手册 |
| `labels[].multi` | bool | 是否多选 |
| `as_of_policy` | enum `strict`/`relaxed` | 禁止未来数据 |
| `units` | obj | 单位声明（如 `horizon=24h`） |

### 5.2 AnnotationTask v1

```json
{
  "task_id": "T-20261224-000001",
  "schema_id": "news_event_v1",
  "schema_version": "1.0.0",
  "item": {
    "item_id": "311248",
    "source": "29.event_samples",
    "text": "MakerDAO发布新提议，以提高Compound D3M债务上限",
    "context": { "event_type_hint": "fiscal_policy", "as_of": "2023-01-29T00:53:34+00:00" },
    "objective_hint": { "forward_return_4h": 0.005, "forward_return_24h": 0.0276 }
  },
  "assignments": ["A", "B"],
  "status": "pending",
  "created_at": "2026-12-24T10:00:00+08:00"
}
```

**规则**：`objective_hint` 默认**对标注员隐藏**（`blind=true` 时不下发），避免锚定；仅在仲裁视图展示。

### 5.3 AnnotationRecord v1

```json
{
  "record_id": "R-20261224-000001",
  "task_id": "T-20261224-000001",
  "annotator": "A",
  "labels": { "event_type": "fiscal_policy", "direction": "positive", "importance": 3 },
  "confidence": 0.8,
  "elapsed_ms": 12400,
  "label_source": "human_double",
  "created_at": "2026-12-24T10:01:00+08:00"
}
```

`label_source` 取值**必须与 64 契约 `label_source_allowed` 的 6 值枚举完全一致**：`human_double` / `human_single` / `arbitrated` / `llm_coldstart` / `rule` / `market_outcome`。
65 自身只产前 4 值（人标与仲裁）；`rule` 与 `market_outcome` 由各域产出，65 只读并作对照，不重复生成。
**硬规则**：`llm_coldstart` 的记录不得进入 gold 集，只能作为待人审队列（对齐 64 域 C10）。

### 5.4 LabelManifest v1

```json
{
  "manifest_id": "LM-20261224-01",
  "schema_id": "news_event_v1",
  "schema_version": "1.0.0",
  "schema_hash": "sha256:...",
  "dataset": {
    "dataset_id": "gold_news_event_1500",
    "sample_count": 1500,
    "snapshot_hash": "sha256:...",
    "time_range": { "start": "2023-01-01", "end": "2025-06-30", "boundary": "exclusive-start" }
  },
  "quality": {
    "alpha": 0.81,
    "agreement_vs_auto": 0.87,
    "per_label_counts": { "event_type": 1500, "direction": 1500 },
    "leakage_check": "pass",
    "dedup_removed": 37
  },
  "gate": "pass",
  "created_at": "2026-12-24T18:00:00+08:00"
}
```

`gate` 为 `fail` 时，`export` 仍写出 manifest 供排查，但**不写 `gold_*.jsonl`**，CLI 退出码 3。

---

## 6. 流水线（L1，五段）

| 段 | 输入 | 处理 | 输出 | 失败行为 |
|---|---|---|---|---|
| S1 任务生成 | 64 `label_schema` + 只读样本源 | **事件级聚合**（`title` 精确去重，取最早 `ts`）+ 分层配额 + 只取 train 池 + 时间切分校验 | `annotation.db::tasks` | 配额不足 → `blocked`，不造数据（沿用 64 S1 纪律） |
| S2 标注 | `tasks` | 标注台单条卡片；双盲下发 | `annotation.db::records` | 超时 5 分钟自动存草稿 |
| S3 双标比对 | A/B 两份 records | 自动算 α 与逐标签一致率 | `annotation.db::agreements` | 任一方缺失 → `pending_pair`，不进统计 |
| S4 仲裁 | 分歧任务 | 并排对比 + 四选一 | `records(label_source=arbitrated)` | 仲裁人 = 双标人之一 → 拒绝提交 |
| S5 导出 | 全部 records | 四条门禁 → 写 gold + manifest | `out/gold_*.jsonl`、`out/label_manifest.json` | 门禁失败 → exit 3，仅写 manifest |

---

## 7. 台账（L2，SQLite）

| 表 | 关键列 | 说明 |
|---|---|---|
| `tasks` | task_id, schema_version, item_id, source, status, created_at | 状态机 `pending → assigned → labeled → arbitrated → exported` |
| `assignments` | task_id, annotator, assigned_at, blind | 双盲分配 |
| `records` | record_id, task_id, annotator, labels_json, confidence, elapsed_ms, label_source | 标注结果 |
| `agreements` | task_id, alpha_item, agree_bool, decided_at | 双标比对结果 |
| `arbitrations` | task_id, arbiter, final_labels_json, reason, decided_at | 仲裁 |
| `sessions` | session_id, annotator, started_at, ended_at, item_count | 用于统计单条耗时 |
| `audit_log` | ts, actor, action, payload_hash | 所有写操作留痕，不可改 |

---

## 8. 编排（L3）

| 入口 | 形态 | 说明 |
|---|---|---|
| CLI 生成任务 | `python3 65-标注系统工程/scripts/annotate.py gen --quota 1500 --today 20261225` | 幂等：按 `(schema_id, schema_version)` 计数，同口径已存在则跳过（exit 0）；仅存在旧口径任务时允许写入并提示隔离；`--force` 才追加 |
| CLI 审计 | `python3 65-标注系统工程/scripts/annotate.py audit` | 输出 α / 一致率 / 分布 / 泄漏报告；只统计生效口径任务 |
| CLI 导出 | `python3 65-标注系统工程/scripts/annotate.py export --out <dir>` | 过门禁才写 gold；退出码 0/1/2/3；gold 只收生效口径记录 |
| 标注台服务 | `python3 65-标注系统工程/scripts/annotate.py serve --port 8098 --auth runtime/annotators.json` | `127.0.0.1:8098`，仅本机监听 |
| 定时任务 | **P0 不挂** | 标注是人类节奏，不做自动触发；P1 再评估 |

API 路由（白名单，仅本机；下表为**实现口径**，2026-12-25 与 `api/server.py` 逐条核对）：

| 方法 | 路由 | 用途 |
|---|---|---|
| GET | `/` | 单页标注台静态页 |
| GET | `/api/health` | 健康检查（schema_id/version/hash、db、鉴权开关） |
| GET | `/api/schema` | 透出生效口径（labels / metric / quality_gate） |
| GET | `/api/tasks?status=&annotator=&limit=` | 拉取任务队列（blind 时剥离 `objective_hint`，context 走白名单） |
| GET | `/api/tasks/{id}?annotator=` | 单条任务详情（同上剥离规则） |
| POST | `/api/tasks/{id}/records` | 提交标注（缺 rationale 返回 422） |
| POST | `/api/tasks/{id}/skip` | 存疑跳过（带原因） |
| POST | `/api/tasks/{id}/arbitrate` | 提交仲裁（仲裁人 = 双标人之一需 `conflict_of_interest=true` 并留痕） |
| GET | `/api/disagreements?arbiter=` | 仲裁队列（分歧列表，附双方 rationale/provenance） |
| GET | `/api/alpha` | 逐标签 α（按 metric 分派 nominal/ordinal）+ κ 参考值 |
| GET | `/api/annotator-profiles` | 标注员画像（进度/耗时/一致率） |
| GET | `/api/progress?annotator=` | 单标注员进度 |
| GET | `/api/dashboard` | 看板：任务/指派/状态/耗时（按生效口径计数） |
| GET | `/api/quality` | 门禁快照（四条门禁 + gold 数 + has_records） |

> 与 v0.1 草案的偏差（2026-12-25 追认）：提交路由为 `/records`（非 `/label`）；`/api/arbitration/queue` → `/api/disagreements`；`/api/stats` → `/api/progress` + `/api/dashboard` + `/api/quality`；`/api/audit` 与 `/api/export` **前端不提供**，审计与导出只在 CLI（C6 导出门禁不可由页面绕过）。

**前端零重算**：所有统计（α、进度、配额）由后端计算，前端只渲染。

---

## 9. 质量门禁（四条，导出前强制）

| 门 | 判据 | 失败处置 |
|---|---|---|
| G-α | 双标 **Krippendorff's α** ≥ **0.75**（非 Cohen's κ；α 支持多标注者与缺失） | 退回改标注手册 + 重标分歧标签，不导出 |
| G-agree | 自动/存量标签 vs 金标一致率 ≥ **0.85** | 该自动标签不得进训练集（记入 manifest 的 `rejected_sources`） |
| G-quota | **两级**：标签级 `min_samples_per_label ≥ 200` **且** 取值级 `min_samples_per_value ≥ 50`，并覆盖全部取值 | 长尾类补标或标注合并，不导出 |
| G-leak | 时间切分（train ≤ 2025-06 / test ≥ 2025-07）+ MinHash 去重 + `as_of` 严格 | 有泄漏 → 整批重生成任务 |

**配额自洽算式（2026-12-24 按实测数据重算）**：29 事件样本 21,688 条经 `title` 精确聚合后为 **3,492 个唯一事件**（平均每事件 6.2 个资产变体）；按最早 `ts` 归属，train(<2025-07) **2,036** / test **1,456**。P0 的 1,500 条**全部取自 train 池**，分配：

| event_type | train 池 | P0 配额 | 占池比 | 依据 |
|---|---|---|---|---|
| monetary_policy | 1,783 | 1,275 | 71% | 按比例分配的主体 |
| macro_data | 175 | 175 | 100% | 全取（池仅 175，需保住稀缺类） |
| fiscal_policy | 78 | 50 | 64% | 取下限 50，满足 `min_samples_per_value` |
| **合计** | **2,036** | **1,500** | 74% | 每取值均 ≥50 ✅，标签级 1,500 ≥ 200 ✅ |

**test 集（1,456 事件）在 P0 不标注**，仅作为留出集防泄漏：G-leak 校验它未被抽入任务。P1 再补 test 标注。

**标注单位是事件，不是样本**：同一 `title` 的 6.2 个资产变体合并为 1 条任务，`item.context.asset_classes` 列出该事件覆盖的资产类。这是防泄漏的硬口径——按样本切分会让同一新闻同时出现在 train 与 test。

**任务数与标签样本数的换算**：1 条任务承载全部 `mandatory` 标签（当前 3 个），因此 `任务数 = 每个 mandatory 标签的样本数`；`non-mandatory` 标签单独计数，不摊入任务数。前端 M4 的配额列显示的是标签级样本数，不是任务数，两者在 P0 数值相等但语义不同，需在界面上标注清楚。

---

## 10. P0 交付范围

| 编号 | 交付物 | 验收标准 |
|---|---|---|
| D1 | `contracts/` 三份契约 + examples | JSON Schema 校验通过，与 64 风格一致 |
| D2 | S1 任务生成 | 从 29 事件样本生成 1,500 条任务，配额与切分符合门禁 |
| D3 | 标注台 M1/M2 | 单条 ≤ 20 秒完成；快捷键可用；刷新不丢草稿 |
| D4 | 双标 + M3 仲裁台 | α 自动计算；仲裁人冲突时拒绝提交 |
| D5 | M4 看板 | 进度 / α / 配额 / 耗时四项，全部后端计算 |
| D6 | 导出 + manifest | 门禁通过写 gold；不通过 exit 3 且只写 manifest |
| D7 | 单测 | 覆盖 α 计算、门禁四分支、盲标剥离、去重/泄漏 |

---

## 11. 推进阶段

| 阶段 | 内容 | 退出条件 |
|---|---|---|
| P0 | D1–D7 | 产出 1,500 条金标 + 一份 `gate=pass` 的 manifest |
| P1 | 审计存量弱标签（finbert 8 万条 / 规则 2 万条）出准确率报告；登记到 64 `registry` | 报告落盘，给出"可复用/需重标"结论 |
| P2 | 主动学习选题：用 4B 模型不确定度挑最难样本（只挑样本，不产标签） | 单条标注信息量提升可量化 |

---

## 12. 风险与待决

| 风险 | 影响 | 缓解 |
|---|---|---|
| 64 的 `label_schema.v1.json` 尚未存在 | 阻塞 S1 | 列为 P0-pre，先在 64 补契约（不写代码也能定） |
| α 长期偏低 | 门禁永远不过 | 先改标注手册与边界案例，再补标；禁止下调门槛 |
| 标注人力不足 | P0 周期拉长 | 首批只做 2 个标签（`event_type`、`direction`），不做全量 |
| 标签体系后续变更 | 已标数据返工 | `schema_version` 进 manifest，跨版本不混训 |
| 单机 SQLite 并发 | 双人同时标注写冲突 | WAL 模式 + 单写入队列；P0 需 **≥4 人**（双标 2 人 + 仲裁 1 人独立 + 1 人替补），3 人无法满足 C5 |

---

## 13. 前置依赖：需 64 域增补的契约

65 启动的硬前置。建议 64 新增 `contracts/label_schema.v1.json`，字段见 §5.1；同时 64 SPEC 增补一章「数据与标注口径」，明确：

1. `label_schema` 是标签定义的**唯一事实源**，任何域不得自建第二套；
2. 45 门禁前移的接口：65 产出的 `label_manifest.quality` 作为训练准入的输入之一；
3. C10（LLM 只做冷启动弱标注）在标注侧的落地口径即 §5.3 的 `label_source` 枚举。

---

## 14. 硬约束清单（C1–C10）

| 编号 | 约束 |
|---|---|
| C1 | 标签定义唯一源是 `64/contracts/label_schema.v1.json`（schema）+ `64/registry/label_schema_active.json`（生效实例）；**禁止** 65 自建或派生第二套 |
| C2 | **禁止**写 19 生产库与 29/23/39 任何文件；只读消费 |
| C3 | `label_source` 必须真实；LLM 结果**禁止**标记为 `human_*` |
| C4 | 双标必须**盲标**：A/B 互不可见，`blind=true` 时不下发 `objective_hint` |
| C5 | 仲裁人不得与双标人完全重合（至少 1 名未参与该条标注者） |
| C6 | 门禁不过**禁止**导出 `gold_*.jsonl`；只写 manifest 供排查 |
| C7 | 前端零重算：α/进度/配额一律后端出，前端不聚合 |
| C8 | 服务只监听 `127.0.0.1:8098`，**禁止**公网暴露或加反向代理 |
| C9 | P0 **不引入**任何 LLM 自动打标；P2 若引入须遵守 64 C10（仅冷启动 + 离线解释） |
| C10 | 前端设计稿中一切非实测数字必须标"示例"，禁止伪装为产物 |
