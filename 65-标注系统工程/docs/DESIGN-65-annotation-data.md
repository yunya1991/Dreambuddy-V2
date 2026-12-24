# DESIGN — 65 标注系统 · 数据消费图

> 对应 SPEC：[SPEC-65-标注系统-v0.1.md](./SPEC-65-标注系统-v0.1.md)
> 图形形式：Mermaid `flowchart LR`（数据源 → 采集 → 存储 → 产物键 → API → 前端）
> 铁律：前端零重算；每个产物键必须有 producer 与 consumer；降级/失败分支必须显式。

```mermaid
flowchart LR
  subgraph SRC["数据源（producer · 只读 · 本次不改）"]
    A1["29 事件样本 jsonl<br/>owner: 29 域<br/>21,688 条"]
    A2["39 语义事件 jsonl<br/>owner: 39 域<br/>80,224 条"]
    A3["19 只读快照<br/>owner: 19 域"]
    A4["64 label_schema<br/>owner: 64 域"]
  end

  subgraph COL["采集（producer: 65 core）"]
    C1["taskgen<br/>分层抽样 + 配额"]
    C2["sampler<br/>事件级聚合：title 精确去重<br/>取最早 ts 定 train/test"]
    C3["schema 校验器<br/>启动即校验"]
  end

  subgraph STORE["存储（owner: 65 · SQLite WAL）"]
    T1[("tasks")]
    T2[("assignments")]
    T3[("records")]
    T4[("agreements")]
    T5[("arbitrations")]
    T6[("audit_log")]
    T7[("sessions")]
  end

  subgraph PROD["产物键（producer: 65 export）"]
    P1["gold_*.jsonl<br/>sample_count / labels"]
    P2["label_manifest.json<br/>alpha / agreement / gate"]
  end

  subgraph API["API（consumer: 前端 · 后端聚合零重算）"]
    R1["GET /api/tasks"]
    R2["GET /api/tasks/{id}"]
    R3["POST /api/tasks/{id}/label"]
    R9["POST /api/tasks/{id}/skip"]
    R4["GET /api/arbitration/queue"]
    R5["POST /api/tasks/{id}/arbitrate"]
    R6["GET /api/stats"]
    R7["GET /api/audit"]
    R8["POST /api/export"]
  end

  subgraph UI["前端消费点（65 web 单页）"]
    M1["M1 任务队列"]
    M2["M2 标注台"]
    M3["M3 仲裁台"]
    M4["M4 看板"]
    M5["M5 导出"]
  end

  A4 -->|"只读 · 缺失即 exit 2"| C3
  A1 --> C1
  A2 --> C1
  A3 --> C1
  C3 --> C1
  C1 --> C2
  C2 --> T1
  T1 --> T2
  M2 -->|"提交标注"| R3
  M2 -->|"存疑跳过"| R9
  R3 --> T3
  R9 --> T1
  R9 --> T6
  T3 --> T4
  T4 -->|"分歧"| T5
  T3 --> T6
  T5 --> T6
  T1 --> R1
  T1 --> R2
  R1 --> M1
  R2 --> M2
  T5 --> R4
  R4 --> M3
  R5 --> T5
  T3 --> R6
  T4 --> R6
  T1 --> R6
  T7 --> R6
  R6 --> M4
  T3 --> R7
  R7 --> M4
  T3 --> R8
  R8 --> PROD
  PROD --> M5
  P2 -.->|"P1 登记"| X1["64/registry<br/>consumer: 64"]

  subgraph DEG["降级 / 失败分支（显式）"]
    D1["64 schema 缺失<br/>→ 服务拒绝启动 exit 2<br/>不降级自建"]
    D2["配额不足<br/>→ blocked 不造数据"]
    D3["双标仅一方<br/>→ pending_pair 不进 α"]
    D4["门禁 fail<br/>→ not_run 只写 manifest exit 3"]
    D5["29 文件缺失<br/>→ 该源 unavailable 单源抽样"]
  end

  C3 -.-> D1
  C1 -.-> D2
  T4 -.-> D3
  R8 -.-> D4
  A1 -.-> D5
```

## 字段契约（名称 · 单位 · 来源）

| 字段 | 单位/取值 | producer | consumer | 说明 |
|---|---|---|---|---|
| `event_id` / `item_id` | str | 29 | 65 taskgen | 任务主键来源 |
| `title` | str | 29 | M2 展示 | 待标原文 |
| `forward_return_4h` / `_24h` | ratio（0.0276 = +2.76%） | 29 | 65 仲裁视图 | **盲标时不下发**，避免锚定 |
| `importance` | 0–100 分 | 29 | 65 采样分层 | 分层依据之一 |
| `event_type` / `sub_type` | 枚举（来自 64 schema） | 29 弱标签 | 65 作对照 | 非真值，需人标 |
| `sentiment.score` | −1.0–1.0 | 39（finbert） | 65 弱标签对照 | 置信 0.977 但未经校验 |
| `topic` | 11 个 canonical 值 | 39 | 65 采样分层 | 见 41 域标签契约 |
| `labels.*` | 由 64 schema 定义 | 65 records | gold 集 | 真值，人标/仲裁 |
| `confidence` | 0.0–1.0 | 65 records | gating | 低于 0.5 进复核 |
| `elapsed_ms` | 毫秒 | 65 records | M4 看板 | 单条耗时 |
| `label_source` | 6 枚举（与 64 `label_source_allowed` 一致；65 只产前 4 值） | 65 records | 门禁 | `llm_coldstart` 不得进 gold |
| `alpha` | −1.0–1.0 | core.agree | manifest / M4 | Krippendorff's α |
| `agreement_vs_auto` | 0.0–1.0 | core.gate | manifest | 一致性门 |
| `gate` | `pass`/`fail` | core.gate | manifest / M5 | 导出闸口 |

## 双源说明

29 与 39 存在**事件重叠**（同一新闻可能两边都有）。处理口径：

1. 以 `title` 做**事件级精确聚合**（实测 21,688 样本 → 3,492 事件），取最早 `ts` 决定 train/test 归属；跨源按 `event_id`/`cluster_id` 交叉去重，优先保留 29（有 `forward_return` 客观对照）；
2. 39 独有的事件（`cluster_id` 不在 29 中）作为补充样本，`source=39.semantic_events`；
3. 重叠样本在 M4 看板单列"双源重叠率"，不静默合并。

## 前端零重算（硬约束 C7）

| 统计项 | 计算位置 | 前端行为 |
|---|---|---|
| α / 逐标签一致率 | `core.agree`（后端） | 只渲染数值 |
| 进度 / 配额余量 | `core.store` 聚合 SQL | 只渲染进度条 |
| 单条耗时中位数 | 后端聚合 | 只渲染 |
| 分布直方图 | 后端出分桶结果 | 前端不自行分桶 |

## 降级分支汇总

| 分支 | 触发条件 | 行为 | 是否 fail-open |
|---|---|---|---|
| D1 | 64 `label_schema` 缺失/校验失败 | 服务拒绝启动 `exit 2` | ❌ 硬失败（不降级自建，防第二套口径） |
| D2 | 某标签可用样本 < 配额 | 状态 `blocked`，不造数据 | ❌ 保持空白 |
| D3 | 双标仅一方提交 | `pending_pair`，不进 α 与导出 | ✅ 继续收集 |
| D4 | 任一门禁 fail | 只写 manifest，不写 gold，CLI `exit 3` | ❌ 阻断导出 |
| D5 | 29 样本文件缺失 | 该源标 `unavailable`，仅从 39 单源抽样 | ✅ 降级单源并在 manifest 记录 |

## 与 SPEC 的对应关系

| SPEC 条款 | 图中位置 |
|---|---|
| §5.1 只读 64 schema | `A4 → C3`，D1 |
| §5.4 manifest 字段 | `P2` + 字段契约表 |
| §6 S1–S5 | `C1 → C2 → T1 → T3 → T4 → T5 → PROD` |
| §8 API 白名单 9 条 | `R1–R9`（`/api/tasks/{id}/skip` = R9） |
| §9 四条门禁 | D2 / D3 / D4 分支 + `agreement_vs_auto` 字段 |
| §14 C7 零重算 | 「前端零重算」表 |

---

## v0.2 增量数据链路（I-01 ~ I-06）

```mermaid
flowchart LR
  subgraph SRC["数据源（只读）"]
    E1["29.event_samples.jsonl"]
    E2["39.semantic_events.jsonl（P0 不进 gold）"]
  end

  subgraph GEN["采集/切分"]
    G1["sampler.aggregate<br/>事件聚合（精确 + **MinHash 近重复 0.9**）"]
    G2["sampler.split_of<br/>train / **embargo(48h)** / test"]
    G3["taskgen.build_tasks<br/>+ **suggestions**(rule:29.event_type_hint)"]
  end

  subgraph STORE["存储（ALTER 补列，不重建）"]
    T1[("tasks: item_json + **suggestions_json**")]
    T2[("records: labels_json + **rationale_json** + **provenance_json**")]
  end

  subgraph CALC["计算"]
    K1["agree.coincidence<br/>δ² nominal / **ordinal**"]
    K2["α（门禁） / **κ（参考值，双标注者才可算）**"]
    K3["gate.long_tail_values<br/>count<100 且占比<5%"]
  end

  subgraph PROD["产物键"]
    P1["gold-*.jsonl<br/>+ rationale"]
    P2["manifest-*.json<br/>quality{kappa, alpha_metric} + degraded"]
  end

  E1 --> G1 --> G2 --> G3 --> T1
  T1 --> T2 --> K1 --> K2 --> P1
  K3 --> P2
  K2 --> P2
  E2 -. "P0 拒绝（弱标签）" .-> P2
```

| 字段 | 位置 | 单位/类型 | 说明 |
|---|---|---|---|
| `rationale.{label}` | records / gold / 契约 | string ≤120 字 | 逐标签理由，进入 SFT 生成目标 |
| `provenance.suggestion_used` | records | string[] | 采纳了哪些建议；不改变 label_source |
| `suggestions.{label}` | tasks / 契约 | {value, confidence, by} | 只作界面提示，默认折叠 |
| `quality.alpha` | manifest | -1–1 | 不可算时 -1.0 占位 |
| `quality.kappa` | manifest | -1–1 或 null | **参考值，非门禁** |
| `quality.alpha_metric` | manifest | nominal/ordinal/mixed | 逐标签口径唯一取该值 |
| `degraded` | manifest | string | `原因;long_tail:fiscal_policy(n=70)` |

降级分支：embargo 事件 → 不进任何 split 产物（不生成任务）；单标注者 → α 不可算、κ=null；长尾取值 → 只标记 `degraded`，仍可进 gold。
