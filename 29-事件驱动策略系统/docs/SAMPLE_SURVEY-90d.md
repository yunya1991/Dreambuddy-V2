# SAMPLE SURVEY — 90 天宏观事件样本量摸底（v0.1）

> 日期：2026-11-30　用途：为 `SPEC-29二层门禁与新闻驱动-v0.1.md` §5.7 / REVIEW P1-5 提供样本量依据
> 口径说明：本调查统计时按 11 桶（不含 `cn_equity`）；当前矩阵为 12 桶，`cn_equity` 未计入本调查样本，不影响桶内结论。
> 问题：近 90 天宏观事件（geopolitical / monetary / trade / sanctions / fiscal / financial_stability）是否足够训练首发 M1（LightGBM，门槛 ≥500 样本）？

---

## 1. 结论摘要

| 结论 | 判定 |
|---|---|
| 本地是否存在连续 90 天新闻归档 | **否**。39 语义库仅 10 天（2026-11-21→11-30）；18 新闻历史归档止于 2025-11-15，中间有约 12 个月空档 |
| 90 天"日历级"宏观事件数 | **约 11 个**（`mm_events` 实测 7–11 个/90 天），事件×11 敞口桶 ≈ **121 样本**，**不足 500** |
| 90 天"新闻级"宏观事件数 | 原始宏观新闻约 **1260 条/90 天**（18 归档实测 14.0 条/日）；语义去重后保守 **300–700 个独立事件**，× 相关桶 2–6 ≈ **600–4000 样本**，**可以 ≥500** |
| 若样本单位 = 独立事件 | 日历轨 90 天 **<500**；新闻轨可达标但依赖 12 个月空档回填 |
| 训练窗口建议 | **不要用 90 天训练**。M1 用 `mm_events` 2015–2027 全量 546 事件 × 11 桶 ≈ **6000 样本**；90 天仅作 out-of-time 验证（约 110 样本） |

**一句话**：90 天窗口不足以提供 500 个独立宏观事件；能否 ≥500 取决于"样本单位"与"是否扩窗/回填"。首发 M1 应采用"全量历史日历事件 × 资产桶"训练 + 90 天滚动验证，而不是"90 天训练"。

---

## 2. 数据源盘点（本地实测）

| # | 数据源 | 路径 | 覆盖区间 | 规模 | 关键字段 | 可用性 |
|---|---|---|---|---|---|---|
| S1 | 39 语义事件（当前管线） | `39-金融语义蒸馏系统/semantic_events.jsonl` | **2026-11-21 → 11-30（10 天）** | 11,982 行 | `timestamp/symbol/event.type/topic/importance/sentiment/importance_parts/cluster_id` | 仅 10 天；无 `source_count` |
| S2 | 39 热榜快照 | `39-金融语义蒸馏系统/hot_news.json` | 生成于 2026-11-30T05:06Z（24h 窗） | TOP50 / 全量 526 条 | 新标签 `event_class/event_type/scope/asset_class` | 最新格式，无 `MACRO` 占位 |
| S3 | 39 30 天摘要 | `39-金融语义蒸馏系统/news_digest.json` | 声明 `window_days=30`，**实际 items 仅 11-21→11-30** | items 5,248 / total 11,982（`truncated=true`） | 同 S1 + `tags/scope/source_count` | 实际仅 10 天；11-01→11-17 `coverage=0` |
| S4 | 18 新闻历史归档 | `18-数据获取中心/backfill/newsflash_history.archive.jsonl.gz` | **2022-12-31 → 2025-11-15（1,050 天）** | 141,212 条（gzip 39MB） | `published_ms/title/od_event_type/is_important` | 历史最深，但**止于 2025-11-15** |
| S5 | 宏观日历（DB） | `19-数据访问层/data/dreambuddy_core.db` → `mm_events` | **2015-01-09 → 2027-02-12** | 546 条，`quality=A` 100% | `event_type/subtype/event_time/symbols/confidence` | 最可靠；含未来日程 |

> 关键差异：S4 与 S1 之间缺少 **2025-11-16 → 2026-11-20 约 12 个月**，因此"近 90 天（2026-09→11）"的新闻历史在本地**不存在**。

---

## 3. 口径界定

"90 天"在本地对应三个互不相同的窗口，必须显式区分：

| 窗口 | 区间 | 可用数据 | 用途 |
|---|---|---|---|
| W-now | 2026-09-01 → 2026-11-30 | 仅 `mm_events` 日历（7 条），新闻缺 12 个月 | 当前 regime 验证（样本极少） |
| W-semantic | 2026-11-21 → 2026-11-30（10 天） | S1/S2/S3 | 管线质量与标签口径验证 |
| W-archive | 2025-08-17 → 2025-11-15（90 天） | S4 + S5 | 唯一可做完整 90 天新闻回放的窗口（但为 1 年前 regime） |

---

## 4. 各源统计

### 4.1 S1/S3：39 语义管线（10 天）

| 指标 | 数值 |
|---|---|
| 事件总量 | 11,982 |
| 日期跨度 | 2026-11-21 → 11-30（10 天） |
| 日均 | 1,198（11-23 峰值 4,077，含回填突发） |
| `symbol=MACRO` | 9,615（**80.3%**）；真实标的 2,367（19.7%，仅 16 个标的） |
| 事件类型 | macro_other 8,580 / product 1,043 / regulatory 683 / buyback 392 / earnings 329 / rate_decision 324 / mna 217 / fomc 172 / legal 66 / cpi 66 / dividend 46 / nfp 21 |
| importance ≥70 | 4,231（35.3%）；≥80 660（5.5%） |
| 多源印证 | `source_count` 字段缺失（全为 1）；以 `importance_parts.source≥0.8` 代理 = 5,153 |
| 强情绪 `|score|≥0.5` | 3,965 |

### 4.2 S2：热榜（新标签，2026-11-30）

| 指标 | 数值 |
|---|---|
| TOP50 中 `MACRO` 占位 | **0**（与 SPEC §2.6 旧结论"37/50"不符，旧结论已过期） |
| `scope` 分布 | macro 27 / single 18 / multi 5 |
| `asset_class` 标签 | macro 23 / index 18 / commodity 6 / equity_cn 6 / equity_us 1 |
| importance ≥70 | 50/50（TOP50 天然高）；≥80 19 |
| 事件类型前缀 | macro 20 / market 14 / corporate 8 / regulatory 4 / other 3 / geo 1 |

> 结论：新管线用 **`scope`（macro/single/multi）+ `event_class`** 表达作用域，不再用 `MACRO` 占位。矩阵路由必须优先读 `scope`，不能只看 `symbols`（macro 类新闻的 `symbols` 仍会给 JP225/US500 等代表标的）。

### 4.3 S4：18 新闻历史归档（90 天窗口 W-archive）

窗口 2025-08-17 → 2025-11-15：

| 指标 | 数值 |
|---|---|
| 总条数 | 11,658（129.5/日） |
| `is_important` | 8,507（73%） |
| 宏观类（monetary_policy/us_policy/geopolitics/us_data） | **1,260**（10.8%，14.0/日），覆盖 85/90 天 |
| 宏观重要（important） | 1,048 |
| 类型分布 | market_sentiment 7,522 / token_milestone 1,241 / crypto_regulation 1,106 / monetary_policy **936** / security_incident 279 / project_ecosystem 250 / us_policy **188** / us_data **101** / geopolitics **35** |
| 去重代理（day×type×title12） | 1,252；day×type 组合 225 |
| 关键词命中 | 美联储 756 / 降息 498 / CPI·通胀 301 / 关税 105 / 非农 45 / 加息 38 / 制裁 19 / 战争·袭击 4 |

> 解读：monetary_policy 936 条中大量是同一事件的多家转载/连续评论，**条数 ≠ 独立事件**。战争类仅 4 条，说明低概率高冲击事件在 90 天内样本极稀。

### 4.4 S5：宏观日历 `mm_events`（最可靠）

| 指标 | 数值 |
|---|---|
| 总量 | 546 条（quality=A） |
| 跨度 | 2015-01-09 → 2027-02-12 |
| 类型 | nfp 156 / macro_other 144 / cpi 144 / fomc 102 |
| 来源 | macro_calendar 444 / fed_calendar 102 |
| 密度 | 约 45/年 → **约 11/90 天** |
| 实测 90 天 | 2025-08-17→11-15：**7 条**；2026-09-01→11-30：**7 条** |

---

## 5. 样本量推算

定义：一个训练样本 =（事件 as_of 特征，资产桶，方向/收益标签）。首发 M1 是"事件 → 每个资产桶方向"，因此：

| 样本口径 | 计算 | 90 天 | 是否 ≥500 |
|---|---|---|---|
| 日历事件 × 11 桶 | 11 × 11 | **121** | ❌ |
| 日历事件（全量 546）× 11 桶 | 546 × 11 | —（跨 12.9 年） | ✅ 约 6,006 |
| 新闻宏观事件（去重保守 300）× 相关桶 2–6 | 300 × 2–6 | **600–1,800** | ✅（但窗口为 2025-08→11） |
| 新闻宏观事件（去重乐观 700）× 2–6 | 700 × 2–6 | 1,400–4,200 | ✅ |
| 近 90 天新闻事件（W-now） | 本地缺失 12 个月 | **0** | ❌ |

保守/乐观区间来源：
- 保守 = 90 天 1,260 条宏观新闻，按"同一事件平均 2–4 条转载"去重 → 315–630 个独立事件；
- 乐观 = 按 day×type×title12 代理 1,252（几乎不去重），但其中含大量评论/行情类噪声，需再用 `event_type + importance≥70 + 情绪强度` 过滤。

**判定**：
1. 若坚持"90 天、独立事件 ≥500"，**不达标**（日历 11 个；新闻去重后 300–700，处于临界）。
2. 若样本单位是"事件 × 资产桶"，**新闻轨达标、日历轨不达标**。
3. 结论与 REVIEW P1-5 一致：**90 天不足以独立支撑 M1**，必须扩窗或换口径。

---

## 6. 关键发现与风险

1. **SPEC §2.6 的"MACRO 占位 37/50"已过期**。2026-11-30 重生成的 `hot_news.json` 中 `MACRO` 占位为 0，改用 `scope=macro/single/multi` + `event_class` + `asset_class` 标签。SPEC 与 RESEARCH 需同步更新路由依据（`scope` 优先，`symbols` 仅作 single 补充）。
2. **两套资产分类不一致**：39 标签用 `macro/index/commodity/equity_cn/equity_us`；40 用 10 类（crypto/precious_metal/…/rates_credit）。矩阵模块必须显式做映射，不能直接混用。
3. **12 个月数据空档**：S4 止于 2025-11-15，S1 起于 2026-11-21。任何"近 90 天新闻回放"必须先从云端回填，否则只能做 1 年前 regime 的回放。
4. **`source_count` 缺失**：S1 无该字段，而 SPEC §5.1 的 `w_i = importance × corroboration` 依赖多源印证。短期用 `importance_parts.source` 代理；P1 需在 39 侧补回 `source_count`。
5. **低概率冲击样本极稀**：90 天内战争/袭击仅 4 条、制裁 19 条。这类事件必须走"关键词弱标签 + 人工抽检 10%"（D12），不能指望自然样本。
6. **`news_digest` 名为 30 天、实为 10 天**（`truncated=true`，11-01→11-17 coverage=0），不能当作 30 天归档使用。

---

## 7. 行动建议

| # | 建议 | 优先级 |
|---|---|---|
| 1 | M1 训练集 = `mm_events` 2015–2027 全量 546 日历事件 × 11 桶（as_of 证据包，禁止未来数据） | P0 |
| 2 | 90 天只做 out-of-time 验证与混淆矩阵，不作为训练窗口；验证样本约 110，指标以 Brier + 误平成本为主 | P0 |
| 3 | 新闻轨作为第二数据源：先回填 2025-11-16→2026-11-20 的 newsflash 历史（云端 timer / 18 回填脚本），再做 90 天窗口 | P1 |
| 4 | 矩阵路由改为 `scope` 优先：`macro` → 按 `asset_class` 标签广播；`single` → 仅该 symbol；`multi` → 逐个 symbol 解析类别 | P0（已写入 RED 测试 `test_macro_placeholder_broadcasts_not_symbol`） |
| 5 | 39 侧补 `source_count` 与 `sub_type` 结构化字段（当前靠关键词推断） | P1 |
| 6 | 更新 SPEC §2.6 与 RESEARCH §1.4 的 MACRO 占位结论 | P0（文档一致性） |

---

## 8. 复现命令

```bash
# S1：语义事件 10 天统计
python3 - <<'PY'
import json, collections
rows=[json.loads(l) for l in open('39-金融语义蒸馏系统/semantic_events.jsonl') if l.strip()]
print(len(rows), min(r['timestamp'] for r in rows), max(r['timestamp'] for r in rows))
print(collections.Counter((r.get('event') or {}).get('type') for r in rows).most_common(12))
print('MACRO', sum(1 for r in rows if r.get('symbol')=='MACRO'))
PY

# S4：90 天归档宏观事件
python3 - <<'PY'
import gzip, json, collections, datetime
rows=[]
with gzip.open('18-数据获取中心/backfill/newsflash_history.archive.jsonl.gz','rt') as f:
    for line in f:
        d=json.loads(line)
        if d.get('published_ms'): rows.append(d)
rows.sort(key=lambda x: x['published_ms'])
end=rows[-1]['published_ms']; w=[r for r in rows if r['published_ms']>=end-90*86400000]
macro={'monetary_policy','us_policy','geopolitics','us_data'}
print(len(w), sum(1 for r in w if r.get('od_event_type') in macro))
print(collections.Counter(r.get('od_event_type') for r in w).most_common())
PY

# S5：宏观日历
python3 - <<'PY'
import sqlite3, collections
c=sqlite3.connect('file:19-数据访问层/data/dreambuddy_core.db?mode=ro',uri=True)
print(c.execute('select count(*) from mm_events').fetchone())
print(collections.Counter(r[0] for r in c.execute('select event_type from mm_events')).most_common())
PY
```
