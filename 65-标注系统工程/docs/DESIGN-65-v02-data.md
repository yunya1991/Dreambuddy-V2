# DESIGN-65-v02 数据消费图（I-01 / I-02 / I-03）

- 数据源 → 采集 → 存储 → 产物键 → API → 前端，标注 producer/consumer、字段与单位、降级分支
- 唯一单位口径来源：64 `label_schema.units`

```mermaid
flowchart LR
  subgraph SRC["数据源（只读）"]
    S1["29.event_samples.jsonl<br/>事件级样本"]
    S2["39.semantic_events.jsonl<br/>P0 不纳入 gold"]
  end

  subgraph GEN["采集/生成（本次不改）"]
    G1["core/sampler.py<br/>事件聚合"]
    G2["core/taskgen.py<br/>产出 annotation_task"]
  end

  subgraph STORE["存储（本次改）"]
    D1[("runtime/annotation.db<br/>tasks / assignments")]
    D2[("records<br/>labels_json<br/>**rationale_json** NOT NULL DEFAULT '{}'")]
    D3[("agreements / arbitrations<br/>audit_log（只追加）")]
  end

  subgraph CALC["计算（本次改）"]
    C1["core/agree.py<br/>coincidence 矩阵"]
    C2["α：metric=nominal → δ²∈{0,1}<br/>metric=ordinal → δ²=(Σ_{g=c..k}n_g−(n_c+n_k)/2)²"]
    C3["κ：仅 2 标注者且标注员组合唯一<br/>否则 null（参考值）"]
    C4["core/gate.py<br/>G-alpha 阈值 = schema.min_alpha = 0.67"]
  end

  subgraph PROD["产物键（out/）"]
    P1["gold-news_event_v1-YYYYMMDD.jsonl<br/>task_id/text/context/labels/**rationale**/label_source"]
    P2["manifest-YYYYMMDD.json<br/>quality.alpha / **quality.kappa** / **quality.alpha_metric**"]
  end

  subgraph API["API（本次改）"]
    A1["/api/schema → labels[].metric, rationale_required, quality_gate"]
    A2["/api/alpha → per_label/per_label_metric/overall/kappa"]
    A3["/api/disagreements → records[].rationale"]
  end

  subgraph FE["前端（本次改）"]
    F1["标注页：rationale textarea（≤120 字）"]
    F2["一致性页：metric 列 + α + κ 参考"]
    F3["仲裁页：A/B rationale 并排"]
  end

  S1 --> G1 --> G2 --> D1
  S2 -. "P0 拒绝（弱标签）" .-> P2
  D1 --> D2
  D2 --> C1 --> C2 --> C4
  D2 --> C3
  C4 --> P1
  C3 --> P2
  C4 --> P2
  D1 --> A1
  C2 --> A2
  C3 --> A2
  D2 --> A3
  A1 --> F1
  A2 --> F2
  A3 --> F3
```

## 字段与单位

| 字段 | 位置 | 类型/单位 | 说明 |
|---|---|---|---|
| `rationale.{label}` | records.rationale_json / gold / contract | string ≤120 字 | 逐标签理由，进入 SFT 生成目标 |
| `labels.importance` | records.labels_json | `score_1_5`（1–5） | ordinal，**不换算**，禁止隐式归一 |
| `label.metric` | 64 契约 | `nominal` / `ordinal` | 决定 α 距离函数；65 只读 |
| `quality.alpha` | manifest | -1–1 | α 不可算时 `-1.0` 占位 + degraded 说明 |
| `quality.kappa` | manifest | -1–1 或 null | 双标注者才可算；**参考值非门禁** |
| `quality.alpha_metric` | manifest | nominal/ordinal/mixed | 逐标签口径唯一时取该值，否则 mixed |
| `min_alpha` | 64 契约 | 0.67 | 65 G-alpha 直接读取，不硬编码 |

## 降级分支

| 场景 | 行为 | 可见信号 |
|---|---|---|
| 单标注者（无对偶） | α=None → G-alpha `applicable=false, pass=true` | `result.degraded=single_annotator`；manifest alpha=-1.0 |
| 多标注者但非恰好 2 人 | κ=None | manifest `quality.kappa=null` |
| 边际退化（取值全同） | α=1.0（无分歧时）/None | `alpha_summary.insufficient` 列出标签 |
| 缺 rationale | API 422，不落库 | 前端禁用提交 + 文案「待填理由」 |
| 旧库缺 rationale_json 列 | 启动自动 ALTER 补列 | 无（历史记录 rationale 为空对象） |

## 数据一致性约束

1. `record.rationale` 的键必须是 64 契约中定义的标签名，否则 422（防字段漂移）。
2. `rationale_required` 只对「本次提交了该标签值」的标签强制，未选标签不强制。
3. `manifest.schema_hash` 随 64 契约内容变化，v1.0.0→v1.1.0 已变化，历史 manifest 不可与 v1.1.0 gold 混训。
