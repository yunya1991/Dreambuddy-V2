# SPEC：华尔街见闻深度语料接入训练链 + 训练样本告警源侧依赖（v0.1）

- 状态：待评审 → Plan
- 日期：2026-12-30
- 触发：告警 `TrainingSamplesNotGrowing`（P2，`dreambuddy-business`，source=p3b）
- 关联：`48-涌现架构/docs/tech/SPEC-EMERGENCE-FINANCIAL-ENV-v2.8.md` §8（深度文章三层抽象 G8）、`15-监控告警系统/docs/TECHNICAL_DESIGN.md` §14.6

## 1. 问题（已实测，非推测）

| # | 事实 | 证据 |
|---|---|---|
| P1 | 华尔街见闻采集自 2026-11-24 起 100% 失败 | `/tmp/collect_events_cron.log`：`circuit=OPEN rate=100%`；`bodies.jsonl` 中 `wallstreetcn` 最后一条 `date_published=2026-11-24` |
| P2 | 根因是 API 域名废弃 | `api-one.wallstcn.com` → NXDOMAIN（AliDNS 亦无解析）；`api-one-wscn.awtmt.com` → 云端 HTTP 200（列表 14058B / 快讯 90485B / 详情正文 1912 字） |
| P3 | p3a/p3b 训练语料只吃 odaily 单源 | [run_p3a](../../18-数据获取中心/scripts/run_p3a_dominance_agreement.py#L30)、[run_p3b](../../18-数据获取中心/scripts/run_p3b_news_polarity.py#L40) 的 `SRC` 均指向 `backfill/odaily_p0/contents.jsonl` |
| P4 | odaily 单源日增仅 ~5 篇 | `contents_all.jsonl` 693→698（2026-12-29~30） |
| P5 | 告警规则无源侧依赖 | `dreambuddy-monitoring.yml`：`training_samples_total == offset 3d` 单条件，源停更与链路断更不可区分 |

附带发现（本 SPEC 不修，另行立项）：云端到 `cls / jin10 / sina` 的 TCP 443 不通（无 IPv6 默认路由 + 大陆 IPv4 不可达），三源同样失效；属网络侧，改代码无效。

## 2. 目标与非目标

**目标**

1. 恢复华尔街见闻采集（host 迁移），并把深度文章纳入 48 训练样本语料。
2. 训练样本告警增加源侧依赖：**源有新增但样本不增长**才报。

**非目标**

- 不修 `cls/jin10/sina` 网络可达性（需代理或改采集位，独立立项）。
- 不改 `factor_prior` / p3c1 既有 G8 链路（`deep_factor_prior.py` 已消费 bodies，随 bodies 恢复自然受益）。
- 不改 48 `training_ingest` 契约（仍只读 p3a/p3b 产出）。

## 3. 改动点

### C1 采集器 host 迁移（18 `data_center/collectors/tradefin/wallstreetcn_collector.py`）

- 新增 `API_BASE = os.getenv("WSCN_API_BASE", "https://api-one-wscn.awtmt.com/apiv1/content")`；
  `LIVES_URL / ARTICLES_URL / DETAIL_URL` 改为由 `API_BASE` 拼接。
- `article_limit` 默认 10 → 30（深度供给提量；`known_body_ids` 保证幂等不重复抓详情）。
- 回滚：`WSCN_API_BASE` 指回旧 host，或 revert 提交。

### C2 训练语料扩源（18 `scripts/run_p3a_*.py` / `run_p3b_*.py`）

- 新增 `WSCN_CORPUS` 读取：`data_center/events/bodies.jsonl` 中
  `source=="wallstreetcn"` 且 `content_len>=300` 且 `date_published` 在最近 `WSCN_WINDOW_DAYS=30` 天且 `fetch_ok` 为真。
- 映射为 odaily 同构行：`{id: <body_id>, title, content_text, date_published, source: "wallstreetcn"}`；
  与 odaily 行按 `id` 去重后共同进入 `extract_dominance_claim` / `evaluate_claim`。
- 开关：`P3_CORPUS_WSCN`（默认 `1`，设 `0` 即完全回到单源，用于回滚与对照实验）。
- 纪律：bodies 只读；单行解析失败 FAIL-OPEN；`as_of` 仍取 `date_published[:10]`（PIT 不变）。

### C3 源侧指标（15 `exporter/business_metrics_exporter.py`）

在 `training_chain_metrics()` 新增（FAIL-OPEN，异常时不输出该指标）：

| 指标 | 口径 | 成本 |
|---|---|---|
| `dreambuddy_training_source_docs_total{source="odaily"}` | `18/backfill/odaily_p0/contents_all.jsonl` 行数 | 1MB 文件，直接计数 |
| `dreambuddy_training_source_docs_total{source="wallstreetcn"}` | `data_center/events/bodies.jsonl` 中 `source=="wallstreetcn"` 条数 | 94MB 流式扫描，**模块级 TTL 缓存 300s** |

缓存原因：Prometheus 每 15s scrape，不能每轮扫 94MB。缓存 300s 与告警 `for: 30m` / `offset 3d` 粒度匹配。

### C4 告警规则（15 `deploy/prometheus/rules/dreambuddy-monitoring.yml`）

```yaml
expr: >-
  (dreambuddy_training_samples_total == (dreambuddy_training_samples_total offset 3d))
  and
  (
    dreambuddy_training_source_docs_total{source="odaily"}
      > (dreambuddy_training_source_docs_total{source="odaily"} offset 3d)
    or
    dreambuddy_training_source_docs_total{source="wallstreetcn"}
      > (dreambuddy_training_source_docs_total{source="wallstreetcn"} offset 3d)
  )
```

语义：**源 3 天内有新增，样本 3 天零增长 → 链路断更（真问题）；源也零增长 → 语料枯竭（另一类问题，不归本条）。**
回滚：恢复单条件。

## 4. 数据契约（不变项必须保持）

- `p3a/p3b` 输出的行结构不变（新增行的 `doc_id` 来自 body_id，仍满足 `training_ingest._sample_id(source|doc_id|as_of|gate)` 幂等）。
- `bodies.jsonl` 只读，不写；`events.jsonl` 不动。
- 训练样本产物路径不变：`48-涌现架构/events/training_samples/{p3a,p3b}_samples.jsonl`（已改为 gitignore，不回滚）。

## 5. 验收

| # | 验收项 | 判据 |
|---|---|---|
| V1 | 采集恢复 | 云端 `collect_events --source wallstreetcn --days 2` 退出后 `bodies.jsonl` 中 wallstreetcn 条数增加，`rate<30%` |
| V2 | 语料扩源生效 | 云端跑一次 p3b：`p3b_summary.json` 中 `n_wscn_docs>0`（新增计数字段），`news_agreement.jsonl` 行数 > 100 |
| V3 | 样本增长 | `training_ingest` 后 `p3b_samples.jsonl` 行数 > 600（较上轮增长） |
| V4 | 指标可见 | `curl :9101/metrics \| grep training_source_docs_total` 两个 source 都有值 |
| V5 | 规则正确 | `promtool check rules` 通过；构造「源停更」场景不触发、构造「源增长且样本停滞」场景触发（可用 test yaml 静态验证） |
| V6 | 无回归 | 18 域 `pytest tests/ -k "p3 or collector or body"` 全绿；`P3_CORPUS_WSCN=0` 时 p3a/p3b 输出与改动前一致 |

## 6. 三图（评审输入）

- 架构链路图：`DESIGN-18-wscn-deep-arch.md`
- 数据消费图：`DESIGN-18-wscn-deep-data.md`
- 前端设计图：`DESIGN-18-wscn-deep-frontend.html`（本次无前端改动，仅说明 Grafana 呈现）

## 7. 已知局限

1. `KLINE_LAST_DATE="2026-10-29"` 在 p3a/p3b 中硬编码，导致 `n_as_of_after_kline_end` 统计失真（仅影响统计字段，不影响门控）。本 SPEC 不改，另记技术债。
2. 深度正文与快讯用 `content_len>=300` 近似区分（bodies 无 `subtype`）；极短深度文章会被漏掉，极长快讯会被误纳。
3. `contents.jsonl` 的 100 行窗口是 odaily 采集目标（`--target 100`），不是告警口径问题，本 SPEC 不改。
