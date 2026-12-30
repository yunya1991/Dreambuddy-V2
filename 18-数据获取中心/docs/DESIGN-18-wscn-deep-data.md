# DESIGN-18-wscn-deep-data：数据消费图

对应 SPEC：`SPEC-WSCN-DEEP-CORPUS-v0.1.md` §3 C2/C3/C4。全部字段名与单位以本文为准。

```mermaid
flowchart LR
    subgraph SRC["数据源"]
        A1["华尔街见闻 快讯<br/>lives（条 · 实时）"]
        A2["华尔街见闻 深度<br/>articles + 详情正文（条 · 实时）"]
        A3["Odaily 深度文章<br/>contents.jsonl（100 篇/轮）"]
    end

    subgraph COL["采集（18）"]
        B1["wallstreetcn_collector.fetch<br/>days=2 · live_limit=50 · article_limit=30"]:::chg
        B2["backfill_odaily_post_content.py<br/>--target 100"]
    end

    subgraph STORE["存储（18，append-only）"]
        C1[("data_center/events/bodies.jsonl<br/>字段：id / source / url / title / content_text<br/>content_len / date_published / fetched_at / fetch_ok")]
        C2[("backfill/odaily_p0/contents.jsonl<br/>odaily 本轮窗口 100 行")]
        C3[("backfill/odaily_p0/contents_all.jsonl<br/>odaily 累积库 698 行")]
    end

    subgraph P3["训练语料加工（18，本次改动）"]
        D1["run_p3a / run_p3b<br/>载入：contents.jsonl（100）<br/>+ bodies 中 source==wallstreetcn<br/>且 content_len>=300 且 近 30 天<br/>（P3_CORPUS_WSCN 默认 1）"]:::chg
        D2["产物键<br/>p3a/dominance_agreement.jsonl<br/>p3b/news_agreement.jsonl<br/>新增计数字段 n_wscn_docs"]:::chg
    end

    subgraph TR["训练样本（48）"]
        E1["training_ingest.ingest()<br/>sample_id = sha256(source|doc_id|as_of|gate)（幂等）"]
        E2[("events/training_samples/{p3a,p3b}_samples.jsonl")]
    end

    subgraph OBS["可观测（15）"]
        F1["exporter :9101/metrics<br/>training_samples_total{source}<br/>training_source_docs_total{source}"]:::chg
        F2["prometheus rule<br/>TrainingSamplesNotGrowing"]:::chg
        F3["Grafana / Alertmanager"]
    end

    A1 --> B1
    A2 --> B1
    A3 --> B2
    B1 --> C1
    B2 --> C2
    C2 --> C3
    C2 --> D1
    C1 --> D1
    D1 --> D2
    D2 --> E1
    E1 --> E2
    E2 -. 行数 .-> F1
    C3 -. 行数 odaily .-> F1
    C1 -. 条数 wallstreetcn（TTL 300s） .-> F1
    F1 --> F2
    F2 --> F3

    classDef chg fill:#ffe6cc,stroke:#d79b00
```

## producer / consumer 对照

| 产物键 | producer | consumer | 字段/单位 | 降级分支 |
|---|---|---|---|---|
| `data_center/events/bodies.jsonl` | `collect_events`（wallstreetcn/sina/cls/jin10…） | 39 语义、`deep_factor_prior`、**本次新增 p3a/p3b** | `content_len`（字符数）、`date_published`（ISO8601 带时区） | 文件缺失/单行坏 → 跳过该行（FAIL-OPEN），不隐藏其它源 |
| `backfill/odaily_p0/contents.jsonl` | `backfill_odaily_post_content.py` | p3a/p3b、`merge_odaily_contents.py` | 100 行/轮 | 缺文件 → p3a/p3b 报错退出（维持现状） |
| `backfill/odaily_p0/contents_all.jsonl` | `merge_odaily_contents.py` | `score_zh_sentiment`、**本次 exporter 计数** | 行数（篇，去重 id） | 缺文件 → exporter 不出该指标 |
| `backfill/p3a/dominance_agreement.jsonl`、`backfill/p3b/news_agreement.jsonl` | p3a/p3b | `training_ingest` | 行数（篇） | 缺文件 → ingest 记 0 并告警日志 |
| `events/training_samples/*.jsonl` | `training_ingest` | exporter | 行数（条样本） | 缺文件 → 指标 -1（现值语义） |
| `dreambuddy_training_source_docs_total{source}` | exporter（新） | Prometheus | odaily=行数；wallstreetcn=条数 | 任一读取失败 → **不输出该 label**，规则退化为不触发 |

## 告警判定真值表（C4）

| 样本 3d 增长 | 源 3d 增长 | 结论 | 是否告警 |
|---|---|---|---|
| 有 | 有 | 正常 | 否 |
| 有 | 无 | 存量消化 | 否 |
| 无 | 有 | **链路断更（真问题）** | 是 |
| 无 | 无 | 语料枯竭（本规则不覆盖） | 否 |

## 口径一致性检查

- `training_samples_total` 用的是**文件行数**，`training_source_docs_total` 也是**条/行数**，两者可比。
- `bodies.jsonl` 的 wallstreetcn 条数含快讯 + 深度；它是「源活性」信号而非「深度供给」信号，因此即使深度为 0 也会增长——规则只用于区分"源活/源死"，不用于判断语料质量。
- 缓存 300s 会让 `offset 3d` 比较引入 ≤300s 抖动，相对 3 天窗口可忽略。
