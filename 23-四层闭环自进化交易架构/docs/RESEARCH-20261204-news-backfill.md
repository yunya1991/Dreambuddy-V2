# news 历史回填可行性研究（训练窗 ≥90 天覆盖）

日期：2026-12-04
范围：23 域 Dimension-MoE `news`（信息面）维度
证据来源：云端 `43.160.201.117` 全只读查询（`mode=ro` / `cat` / `wc` / 只读 python），未写入任何库
配套脚本：`23-四层闭环自进化交易架构/dreambuddy_evolution/scripts/news_backfill_dryrun.py`（默认只读 dry-run；显式 `--write` 才幂等写入）

---

## 0. 结论

**可行。** 云端 18 域存在 odaily 快讯全历史翻页归档：

- `18-数据获取中心/backfill/newsflash_history.jsonl`：**197,020 行 / 196,997 个唯一 id**，
  发布时刻 **2022-12-31 → 2026-11-27**，1,428 个自然日连续，2023-01～2026-11 **无缺失月份**、
  相邻日最大间隔 1 天（即无整天缺口）。
- 训练窗（2026-06-20 → 2026-09-18，90 天）内：**15,790 条快讯，90/90 天有数据**，
  日均最少 64 条、中位 190 条、最多 300 条。
- 模拟 24h 滚动条数（PIT：按 `published_ms` 回看 24h）：p10=83 / p50=187 / p90=243 / max=335，
  2,161 个小时网格中仅 1 个小时为零。

即：**不需要外部付费历史 API，也不需要重新抓取**；用现有归档即可把 news 覆盖从 2026-10 前推到 2022-12，
训练窗 90 天要求可稳定满足（实际可给到 1,400+ 天）。

唯一需要决策的是「口径」：23 域 news 维度当前只消费 `social_volume` 源的
`news_count_24h` / `total_news_records`（全市场 8 源新闻计数 ×100），而历史归档只有 odaily 单源原文。
因此回填的是 **odaily 单源派生的 24h 条数**，与现网 8 源口径存在约 -12% 的水平差（见 §5 风险）。

---

## 1. 云端 DAL 现状（`mm_metrics`，只读）

查询：
`ssh dreambuddy-remote "sudo -n -u luke sqlite3 'file:.../dreambuddy_core.db?mode=ro' ..."`

| source | 行数 | 文章/子类 | 最早（采集时刻，UTC） | 最新（UTC） | 说明 |
| --- | ---: | ---: | --- | --- | --- |
| `odaily_newsflash` | 277,974 | 8,950 | 2026-10-01 21:44:26 | 2026-12-03 16:57:44 | 每篇 5 个数值指标；`published_ms` 最早 2026-10-01 11:51:36 |
| `panewslab` | 58,195 | 8 | 2026-10-03 10:00:00 | 2026-12-03 13:08:21 | 行情/ETF/宏观等**指标**，非新闻原文 |
| `feedparser` | 4,830 | 1 | 2026-11-05 06:04:32 | 2026-12-03 16:58:40 | Cointelegraph.com News（title/description） |
| `social_volume` | 3,579 | 1 | 2026-10-06 01:00:00 | 2026-12-03 16:00:00 | 3 个指标各约 1,194 个小时点；`news_count_24h` 均值 215.3 |
| `news_aggregator` | 3 | 1 | 2026-10-05 16:37:44 | 2026-10-05 16:37:44 | 零星记录 |

补充：

- `odaily_newsflash` 每篇固定 5 个数值指标：`od_source_id` / `od_policy_sentiment_0_1` /
  `od_decay_hl_hrs` / `publishTimestamp` / `published_ms`。**`timestamp` 是采集批次时刻
  （4h 一批，如 21:44/02:05/06:06），`published_ms` 才是发布时刻（毫秒，最早 2026-10-01 11:51:36）。**
- **现网存在同篇重复**：PK 为 `(source, sub_category, metric_name, timestamp)`，采集器每 4h 重复回读最近一页，
  故 8,950 个 `sub_category`（8,930 个含有效发布时刻）对应 277,974 行，平均每篇约 6.2 次、单篇最多 27 次。
  这不影响本次判断（news 维度只用 `social_volume` 派生序列），但回填设计必须避免再制造重复。
- `mm_events` 仅有 `macro_calendar`(cpi/nfp/macro_other) 与 `fed_calendar`(fomc)，
  覆盖 2015 → 2027，共 548 条；这是**日历事件**，不是新闻文本，不能替代 news 维度。
- `backfill_18_records.py` 明确 `sub_category NOT LIKE 'newsflash%'`，即 odaily 原文历史上从未进 DAL，
  所以 DAL 里没有 2026-10 之前的 news 数据是「未回填」，不是「不存在」。

---

## 2. 历史归档盘点（18 / 29，只读）

| 文件 | 行数 | 唯一 id | 最早发布 | 最新发布 | 判定 |
| --- | ---: | ---: | --- | --- | --- |
| `18-数据获取中心/backfill/newsflash_history.jsonl` | 197,020 | 196,997 | 2022-12-31 14:54:31 | 2026-11-27 05:33:26 | **主用**，字段 `id/title/description/published_ms/is_important/od_event_type` |
| `18-…/backfill/newsflash_history.archive.jsonl.gz` | 141,212 | — | 2022-12-31 15:19 | 2025-11-15 11:16 | 旧快照（主文件的子集），备用 |
| `29-事件驱动策略系统/ml_data/newsflash_recent.jsonl` | 56,242 | — | 2025-11-16 15:43 | 2026-12-01 16:34 | 29 近期样本，与主文件重叠，非必需 |
| `18-…/backfill/newsflash_history.state.json` | — | — | — | — | `{"last_page": 9665}`，断点可续 |
| `18-…/backfill/p3a / p3b / odaily_p0 / en_deep_articles` | 100–500 行 | — | 2026-11 | 2026-12 | 近期一致率/敏感性产物，非历史序列 |

归档连续性核验：1,428 个有数据自然日；2023-01～2026-11 共 47 个月**全部有数据**；
相邻有数据日最大间隔 **1 天**，无整段断档；bad/malformed 行 0。

原始抓取能力仍在：`18-数据获取中心/data_center/processing/newsflash_history.py` 文档记载
odaily API `page` 翻页 limit 固定 20，`totalPage ≈ 19169`（2018-05 至今），
`scripts/backfill_newsflash_history.py` 支持 `--stop-date/--max-pages` 续跑。即使归档丢失也可重建。

---

## 3. 训练窗覆盖量化（dry-run 实测）

窗口取 `2026-06-20 → 2026-09-18`（90 天，截止对齐 `finetune_gating --train-frac 0.7`）：

```
window_articles          15,790
window_days_with_news    90 / 90
per-day min/p50/max      64 / 190 / 300
sim news_count_24h       hours=2161, zero=1, p10=83, p50=187, p90=243, max=335
verdict                  FEASIBLE: 90/90 天有新闻，15790 条可回填
```

与现网核对：归档 196,997 个 id 中 **7,585 个已在 DAL**（2026-10-01 之后），
**189,412 个唯一 id 可回填**；回填区与现网重叠段可通过 id 去重避免重复。

---

## 4. 幂等回填实现（本地测试通过，云端写入待执行）

### 4.1 目标写入形态

只补「训练窗 + 现网起点之前」的空档，不动现网行：

| 字段 | 取值 |
| --- | --- |
| `source` | `social_volume`（23 域 `FACTOR_SOURCE_POLICY` 单选白名单首选源） |
| `sub_category` | `social_volume` |
| `metric_name` | `news_count_24h`（必需）；`social_volume = news_count_24h × 100`（可选） |
| `timestamp` | **`published_ms // 1000` 向下取整到小时**，即小时桶右端，保证 PIT 只用 ≤t 的发布 |
| 值 | `count(published in (t-24h, t])` |

不建议回填 `total_news_records`：现网它是 18 sink 的累计计数（均值 3,527），
与「归档累计 19 万」口径不一致，回填会造成训练/在线分布断裂；该列在训练段保持常量 0，
`normalize_cross_attention_factors` 会自动置 0，news 维度仍由 `news_count_24h` 支撑可用性。

### 4.2 步骤（云端，写前必须备份）

1. **备份**（属主 luke）：
   `sudo -n -u luke sqlite3 /home/luke/dreambuddy/19-数据访问层/data/dreambuddy_core.db ".backup '/home/luke/dreambuddy/19-数据访问层/data/backups/dreambuddy_core.$(date +%Y%m%d-%H%M%S).db'"`
2. **只读预演**（本报告脚本）：
   `ssh dreambuddy-remote 'sudo -n -u luke python3 - --archive .../newsflash_history.jsonl --db file:...?mode=ro' < news_backfill_dryrun.py`
3. **去重**：读 `SELECT sub_category FROM mm_metrics WHERE source='odaily_newsflash' AND metric_name='od_source_id'`
   得到已有 id 集合（本次 7,585），归档中同 id 跳过；`sub_category = f"newsflash_{id}"` 作为天然 event_id。
4. **限界**：只写 `timestamp < (现网 odaily 最早采集时刻 2026-10-01 21:44:26)` 的小时桶，
   避免与现网「采集时刻作 timestamp」的行重叠；重叠段直接跳过，不做 DELETE。
5. **写入**：`INSERT OR REPLACE INTO mm_metrics(source, sub_category, metric_name, metric_value, timestamp)`
   —— PK `(source, sub_category, metric_name, timestamp)`，同一 id 同一小时桶重复执行结果不变（幂等）。
   采用 5,000 行/事务 + 单连接 executemany；完整性检查只对备份副本执行，19GB 热库跳过全量
   `integrity_check`，避免长读事务阻塞 WAL；写入后执行 20 点抽样重算校验。
6. **只读校验**：
   - `SELECT COUNT(*), MIN(timestamp), MAX(timestamp) FROM mm_metrics WHERE source='social_volume' AND metric_name='news_count_24h'`；
   - 抽样 20 个小时桶，用归档重算 24h 条数与库值比对，必须完全一致；
   - 断言 `timestamp >= published_ms//1000`（无未来信息）、`timestamp < 现网上界`（无重叠）。
7. 回填脚本须幂等、可重复执行，并挂定时任务时只补尾部缺口（同 18/19 现有 backfill 约定）。

若还要让 29/情绪链路用原文，可按篇写 `source='odaily_newsflash'` 的 5 指标行（`od_source_id`
做 id 去重），但 sentiment 需现场用 18 的 `news_polarity.flash_polarity()` /
`daily_news_series()` 计算（9 域 sentiment engine 不可用时 FAIL-OPEN → 0.5），属 P1，非训练窗必需。

---

## 5. 风险与限制

1. **口径差**：历史只有 odaily 单源（日均约 190 条），现网 `news_count_24h` 是 8 源计数
   （均值 215.3）。回填后训练段与在线段存在约 -12% 的水平阶跃；跨注意力无该列变换，
   建议对齐时按维度做滚动标准化，或接受水平差（影响小于 0 覆盖）。
2. **`total_news_records` 不可复现**：现网该值是 18 sink 的累计计数，且 18 的 sqlite `records`
   表几乎为空（仅 1 条 bgeometrics），无法反推历史；建议回填时排除该因子。
3. **PIT 依赖 `published_ms`**：归档 197k 行全部有效；DAL 现网 `published_ms` 均为毫秒、无 0 值，
   但同篇被重复采集约 6 次（见 §1）。回填以 `newsflash_<id>` 去重、小时桶作 `timestamp`，不会新增重复。
4. **归档文件 mtime 晚于内容时间**：`newsflash_history.jsonl` 于 2026-11-27 更新，但每行是 2022 起的
   真实 `published_ms`，属于离线回填产物，不存在未来信息泄漏；唯一要求是写入时按发布时刻而非采集时刻。
5. **标签/分类无历史版本**：`od_event_type` 由当前关键词表重算，回填不会改历史标签；如需一致性，
   应在回填脚本内固定同一版本的 `_classify_event_type`。
6. **不做的事**：不追改现网 2026-10 之后的 `timestamp`（采集时刻），不 DELETE 任何行，
   不在本地写生产库；全部写入仅在后续获准的云端步骤中进行。

---

## 6. 复现命令（全部只读）

```bash
# 1) news 源盘点
ssh dreambuddy-remote "sudo -n -u luke sqlite3 -header -column \
 'file:/home/luke/dreambuddy/19-数据访问层/data/dreambuddy_core.db?mode=ro' \
 \"SELECT source,COUNT(*),MIN(timestamp),MAX(timestamp) FROM mm_metrics \
   WHERE source LIKE '%news%' OR source LIKE '%social%' OR source LIKE '%odaily%' GROUP BY source;\""

# 2) 归档清点
ssh dreambuddy-remote 'wc -l "/home/luke/dreambuddy/18-数据获取中心/backfill/newsflash_history.jsonl"'

# 3) dry-run（只读，不写库）
ssh dreambuddy-remote 'sudo -n -u luke python3 - \
  --archive "/home/luke/dreambuddy/18-数据获取中心/backfill/newsflash_history.jsonl" \
  --db "file:/home/luke/dreambuddy/19-数据访问层/data/dreambuddy_core.db?mode=ro"' \
  < 23-四层闭环自进化交易架构/dreambuddy_evolution/scripts/news_backfill_dryrun.py
```
