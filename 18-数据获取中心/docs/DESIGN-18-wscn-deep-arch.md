# DESIGN-18-wscn-deep-arch：架构链路图

对应 SPEC：`SPEC-WSCN-DEEP-CORPUS-v0.1.md`（C1–C4）。只画本次改动链路，虚线框为**本次不改**。

```mermaid
flowchart TD
    subgraph EXT["外部源（华尔街见闻）"]
        W1["api-one-wscn.awtmt.com<br/>/content/lives（快讯）"]
        W2["api-one-wscn.awtmt.com<br/>/content/articles（深度列表）"]
        W3["api-one-wscn.awtmt.com<br/>/content/articles/{id}?extract=1（正文）"]
    end

    subgraph D18["18 域（数据获取）— 本次改动主战场"]
        C1["【C1 改】wallstreetcn_collector.py<br/>API_BASE ← WSCN_API_BASE<br/>article_limit 10→30"]
        CE["cli/collect_events.py<br/>--source wallstreetcn（cron 1,31 * * * *）"]
        BS[("data_center/events/bodies.jsonl<br/>append-only · body_id 幂等")]
        ES[("data_center/events/events.jsonl<br/>body_ref 引用")]
        C2["【C2 改】run_p3a / run_p3b<br/>新增 WSCN 语料读取 + P3_CORPUS_WSCN 开关"]
        OD[("backfill/odaily_p0/contents.jsonl<br/>odaily 100 篇窗口")]
        P3A[("backfill/p3a/dominance_agreement.jsonl")]
        P3B[("backfill/p3b/news_agreement.jsonl")]
    end

    subgraph D48["48 域（涌现架构）— 本次不改"]
        TI["metrics/training_ingest.py<br/>幂等 append-only"]
        TS[("events/training_samples/*.jsonl<br/>已 gitignore，不再被 stash 回滚")]
    end

    subgraph D15["15 域（监控告警）— 本次改动"]
        EX["【C3 改】business_metrics_exporter.py<br/>training_chain_metrics()<br/>+ training_source_docs_total{source}"]
        PR["【C4 改】prometheus rules<br/>TrainingSamplesNotGrowing + 源侧依赖"]
    end

    W1 --> C1
    W2 --> C1
    W3 --> C1
    C1 --> CE
    CE --> BS
    CE --> ES
    BS --> C2
    OD --> C2
    C2 --> P3A
    C2 --> P3B
    P3A --> TI
    P3B --> TI
    TI --> TS
    TS -. 计数 .-> EX
    BS -. 计数（TTL 300s） .-> EX
    EX --> PR

    subgraph NOC["本次不改（越界会触发评审）"]
        FP["18/deep_factor_prior.py → p3c1/factor_prior.json"]
        D40["40 域先验 / 50 overlay"]
        D39["39 语义蒸馏"]
    end
    ES -.现有链路.-> D39
    BS -.现有链路.-> FP
    FP -.现有链路.-> D40

    style C1 fill:#ffe6cc,stroke:#d79b00
    style C2 fill:#ffe6cc,stroke:#d79b00
    style EX fill:#ffe6cc,stroke:#d79b00
    style PR fill:#ffe6cc,stroke:#d79b00
    style NOC fill:#f5f5f5,stroke:#999,stroke-dasharray: 5 5
```

## 域边界与越界点

| 位置 | 判定 |
|---|---|
| 18 collector → 18 bodies/events | 同域写，允许 |
| 18 p3a/p3b 读 18 bodies | 同域读，允许（本次新增） |
| 48 ingest 读 18 p3a/p3b 产出 | 既有跨域读，**本次不改** |
| 15 exporter 只读 18/48 产物 | 只读旁路，FAIL-OPEN，**允许**（C3 新增 2 个只读计数） |
| 15 exporter 写 18/48 | **禁止** |

## 时序（每日云端）

```
02:40 odaily_backfill_cron.sh（odaily 100 篇 → contents.jsonl → contents_all）
每小时 :01/:31 collect_events（wallstreetcn 快讯+深度 → bodies/events） ← C1 修复后恢复
03:00 p3a（odaily + WSCN 深度）→ dominance_agreement.jsonl               ← C2
03:10 p3b（odaily + WSCN 深度）→ news_agreement.jsonl                     ← C2
05:00 training_ingest → training_samples/*.jsonl                          （48，不改）
15s   exporter scrape → training_source_docs_total / training_samples_total ← C3
```

## 风险与回滚

| 风险 | 回滚 |
|---|---|
| 新 host 又变 | `WSCN_API_BASE` 环境变量指回；collector 已支持注入 |
| 深度文章污染样本质量 | `P3_CORPUS_WSCN=0` 一键回单源 |
| exporter 扫 94MB 拖慢 scrape | 已加 300s TTL；异常 FAIL-OPEN 不出指标，不影响其余指标 |
| 规则误伤 | 恢复单条件 expr |
