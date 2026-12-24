# DESIGN-65-v02 架构链路图（I-01 / I-02 / I-03）

- 对应 SPEC：[SPEC-65-标注体系完善-v0.2.md](./SPEC-65-标注体系完善-v0.2.md)
- 范围：只画本次变更链路（rationale 全链路 / ordinal α / κ 参考值 / 阈值 0.67），v0.1 其余链路标「本次不改」
- 域边界：**64 定义口径（只读）→ 65 执行标注与门禁 → 64/45 消费 gold**

```mermaid
flowchart TD
  subgraph D64["64-模型训练体系（口径唯一事实源，只读）"]
    C1["contracts/label_schema.v1.json<br/>+ rationale_required<br/>+ metric(nominal|ordinal)<br/>+ quality_gate.report_kappa"]
    R1["registry/label_schema_active.json<br/>v1.1.0（supersedes 1.0.0）<br/>min_alpha 0.67 / report_kappa true"]
  end

  subgraph D65A["65 · API 层（api/server.py）"]
    A1["GET /api/schema<br/>透出 labels(含 metric/rationale_required)<br/>+ quality_gate"]
    A2["GET /api/tasks/{id}<br/>盲态白名单剥离 context<br/>（新增：只留 8 个安全键）"]
    A3["POST /records<br/>validate_labels + **validate_rationale**<br/>缺理由 → 422"]
    A4["POST /arbitrate<br/>同上校验，仲裁记录落 rationale"]
    A5["GET /api/alpha<br/>按 label.metric 分派 nominal/ordinal<br/>+ kappa 参考值"]
    A6["GET /api/disagreements<br/>records 内附 rationale（并排展示）"]
  end

  subgraph D65B["65 · 核心层"]
    S1["core/schema_guard.py<br/>+ validate_rationale()"]
    S2["core/store.py<br/>records.rationale_json<br/>（旧库 ALTER 补列）"]
    S3["core/agree.py<br/>coincidence 矩阵<br/>δ² nominal/ordinal<br/>+ cohen_kappa()"]
    S4["core/gate.py<br/>G-alpha 阈值取契约 0.67<br/>result.kappa 仅透传"]
    S5["core/export.py<br/>gold 带 rationale<br/>manifest.quality{kappa, alpha_metric}"]
  end

  subgraph D65C["65 · 前端（web/index.html，4 Tab 不变）"]
    F1["标注卡片：每标签下 rationale textarea<br/>未填禁用提交"]
    F2["一致性页：显示 metric 列 + 阈值 0.67 + κ 参考行"]
    F3["仲裁台：A/B 理由并排 + 仲裁理由"]
  end

  subgraph OUT["产物（out/）"]
    O1["gold-*.jsonl（+rationale）"]
    O2["manifest-*.json（+quality.kappa / alpha_metric）"]
  end

  C1 --> R1
  R1 --> S1
  S1 --> A1
  S1 --> A3
  S1 --> A4
  A3 --> S2
  A4 --> S2
  S2 --> S3
  S3 --> A5
  S3 --> S4
  S4 --> S5
  S5 --> O1
  S5 --> O2
  A5 --> F2
  A6 --> F3
  A1 --> F1
  A3 --> F1
  A4 --> F3

  subgraph SKIP["本次不改（明确越界点）"]
    X1["core/sampler.py（p_mag/分层/frames）"]
    X2["core/taskgen.py（stratified 注入）"]
    X3["I-05 purge+embargo 切分"]
    X4["I-06 suggestion 通道"]
    X5["I-07 MinHash 去重"]
  end
```

## 关键设计点

1. **口径不复制**：`rationale_required` / `metric` 只在 64 契约声明，65 通过 `schema_guard.load_label_schema()` 读取；65 不定义任何标签元数据。
2. **校验单点**：`validate_labels` 与 `validate_rationale` 都在 `schema_guard`，API 只是调用方；gold 导出复用同一套 records。
3. **κ 不进门禁**：`gate.evaluate()` 只把 `alpha_summary.kappa` 透传给 export，`_check_alpha` 只读 `min_alpha`。
4. **旧库兼容**：`store._migrate()` 用 `PRAGMA table_info` + `ALTER TABLE ADD COLUMN`，不重建库、不丢历史记录。
5. **盲态收紧**：context 由「黑名单剥离」改为「白名单下发」，未知新键默认不下发（防止未来预测字段泄漏）。
