# C7 `btc_dominance` 长历史源调研（只读盘点）

日期：2026-12-04
范围：23 域 `CROSS_ATTENTION_FACTOR_METRICS_P0` 中 C7 槽位 `("overview_market","btc_dominance_pct","btc_dominance","C7")`
数据基线：云端 `43.160.201.117`，`19-数据访问层/data/dreambuddy_core.db`（`file:...?mode=ro` 只读）
约束：全程未写生产库、未部署、未重启、未 commit

---

## 0. 结论摘要

**不可用，也无法由现有长序列派生。**

- 云端唯一带 `dominance` 的指标是 `panewslab/overview_market/btc_dominance_pct`：**190 条 / 27 个自然日，2026-11-05 → 2026-12-03**，约 1 个月，训练段（截止约 2026-09-18）内样本为 0。
- 全库没有任何 `coingecko` / `coinmarketcap` / `defillama` 的 dominance 长序列；`coingecko` 只有单币 `chart_*` 序列，且最早已是 **2026-08-16**。
- 「全市场总市值」长序列不存在（`panewslab/overview_market/global_market_cap_usd` 同样只有 190 条 / 2026-11-05 起），因此 `btc_mcap / total_mcap` 派生路径不成立。
- 「BTC 市值」长序列也不存在（`blockchain_info/btc_basics/market_cap_usd` 为 1,335 条 / **2026-09-28** 起）。
- 18 域归档目录中只有 OHLCV 日线（BTC 从 2017-08-17），**无任何市值/主导率归档**；`dominance_agreement.jsonl` 是新闻「主导因素一致性」评估，不是 dominance 时序。
- 结论：**保持现有 `panewslab` 短源，明确标注为短历史、仅推理侧可用；不改绑、不伪造派生列。** 36 列宽度与列序未改动。

---

## 1. mm_metrics 候选源盘点（只读）

### 1.1 全部带 `dominance` 的指标

| source | sub_category | metric_name | 条数 | 起 | 止 |
| --- | --- | --- | ---: | --- | --- |
| panewslab | overview_market | btc_dominance_pct | 190 | 2026-11-05 | 2026-12-03 |
| panewslab | cycle_signals / derivatives_spot / etf_institutional / exchanges_whales / holdings_onchain_funds / macro_us_stocks / stablecoin_rwa | btc_dominance_pct | 各 2–3 | 2026-11-05 | 2026-11-05 |

后 7 个 sub_category 只有采集首日的 2–3 条快照（同一次采集顺带写入），无时序价值。
`mm_metric_vintages` 中 `dominance` 相关记录为 0 条。

### 1.2 市值 / 全市场相关候选

| source | sub_category | metric_name | 条数 | 起 | 止 | 备注 |
| --- | --- | --- | ---: | --- | --- | --- |
| panewslab | overview_market | global_market_cap_usd | 190 | 2026-11-05 | 2026-12-03 | 短，与 dominance 同源同窗 |
| panewslab | overview_market | global_cap | 360 | 2026-11-01 | 2026-12-03 | 短 |
| panewslab | overview_market | top1_mcap | 190 | 2026-11-05 | 2026-12-03 | 短（BTC 市值） |
| coingecko | chart_bitcoin | market_cap | 4,234 | 2026-08-16 | 2026-12-03 | 短；单币，无全市场 |
| coingecko | bitcoin | market_cap_usd | 126 | 2026-10-29 | 2026-12-03 | 短 |
| blockchain_info | btc_basics | market_cap_usd | 1,335 | 2026-09-28 | 2026-12-03 | 短（约 2 个月） |
| blockchain_info | btc_basics | total_btc | 1,335 | 2026-09-28 | 2026-12-03 | BTC 供应量，短 |

`coingecko` 全量指标形态：26+ 个 `chart_{coin_id}` 的 `price/volume/market_cap`（全部 2026-08-16 起，小时级约 4,234 条/币），以及 `bitcoin`/`ethereum` 等 `*_supply/current_price_usd/market_cap_usd` 快照（2026-10-29 起）。**没有任何 `global` 类（全市场总市值）指标。**

`defillama`（63,898 条）只有 **TVL** 口径：`defillama_total/total_tvl` 3,198 条（2018-02-12 起）、各链 `historical_tvl_*`、`chains_summary`、`all_protocols`、费用类。**与市值/主导率无关。** 长历史的只有 `defillama_stablecoins/stablecoin_supply`（1,200 条，2023-08-04 起，即已接入的 `stablecoin_total`）。

### 1.3 长历史序列全集核对（MIN(timestamp) < 2025-12 且条数 > 200）

长历史只集中在：`binance`/`okx` 的 K 线（BTC/USDT 日线 3,377 条，2017-08-17 起）、`fear_greed`（2018-02-01 起）、`defillama` TVL（2018-02-12 起）、`fred` 宏观、`farside` ETF 流（2024-01-11 起）、`nasdaq`（2023-11-15 起）、`blockchain_info` 链上（2025-11-16 起）。
**其中没有一条是 dominance、BTC 市值或全市场总市值。**

### 1.4 短源的内部一致性（用于判断单位是否可比）

按自然日对 `btc_dominance_pct` 与 `top1_mcap / global_market_cap_usd × 100` 交叉校验，两者在 27 天内一致（例：2026-11-05 `60.01%` vs `59.55%`，2026-11-07 `59.95%` vs `59.96%`），说明：

- dominance 单位是百分数（约 56.7%–60.6%），与 `top1_mcap / global_market_cap_usd` 可比；
- **派生公式本身成立，但两个输入都只有 1 个月，派生不产生任何额外历史。**

---

## 2. 18-数据获取中心归档检查（云端只读 `find`/`wc`/`head`）

`/home/luke/dreambuddy/18-数据获取中心/{data,backfill}` 下全部 csv/json/jsonl/db：

| 文件 | 内容 | 范围 | 条数 |
| --- | --- | --- | ---: |
| `data/market/ohlcv/BTC_1D.csv` | OHLCV（`ts,open,high,low,close,volume,source`） | 2017-08-17 → 2026-11-14 | 3,377 |
| `data/market/ohlcv/{ETH,BNB,ADA,XRP,...}_1D.csv` | 同结构 OHLCV | 2017-08 起 | 各 ~1.5k–3.1k |
| `backfill/p3c1/btc_1h.csv` | BTC 1h OHLCV | 短（回测辅助） | 2.0 MB |
| `backfill/p3a/dominance_agreement.jsonl` | 新闻「主导因素 vs 实测维度」一致性评估 | 2026-11-09 → 2026-12-02 | 100 |

- `data/market/ohlcv/*.csv` 表头无任何市值/dominance 列（`grep -i 'dominance|market_cap'` 无命中）。
- `dominance_agreement.jsonl` 每行是新闻文档的 `dominant_factor/measured_top/agreement`，**不是 dominance 数值时序**。
- 采集器代码侧：`coingecko_collector.py` 只调用 `/coins/{id}/market_chart`（单币，带 key 上限 365 天），无 `/global` 端点；`coinmarketcap_collector.py` 只写单币 `market_cap`；云端 `mm_metrics` 中 `coinmarketcap`、`google_trends` 两个已注册源**仍然 0 条**。

**结论：归档侧没有可回填的长历史 dominance/全市场市值数据。**

---

## 3. 派生可行性判定

| 派生路径 | 所需序列 | 现状 | 是否可行 |
| --- | --- | --- | --- |
| `btc_mcap / total_mcap` | BTC 市值长 + 全市场总市值长 | BTC 市值仅 2026-09-28 起；全市场总市值仅 2026-11-05 起 | ✗ |
| 由 dominance 短序列 + 长 mcap 反推 | 至少一方长 | 两方都短 | ✗ |
| `BTC 价格 × 流通量 / 全市场总市值` | BTC 日线长 + 供应量长 + 全市场市值长 | BTC 日线 2017-08 起（可用）；`total_btc` 仅 2026-09-28 起；全市场总市值不存在 | ✗ |
| 用 Top-N 单币市值求和近似全市场 | coingecko chart_* 长序列 | 全部 2026-08-16 起，且只覆盖 26 个币（非全市场） | ✗ |

补充：即便用 BTC 日线 × 减半发行曲线自造「BTC 市值」，**分母（全市场总市值）仍无任何长序列**，无法得到 dominance；若用价格加权指数替代分母，得到的不是 dominance，属于伪造口径，明确不做。

---

## 4. 结论

1. **不存在 ≥1 年的 `btc_dominance` 数据源**：全库仅 `panewslab` 190 条 / 27 天（2026-11-05 → 2026-12-03）。
2. **不存在可派生的长序列组合**：BTC 市值、全市场总市值均无长历史；归档目录也无相关文件。
3. **不改绑**：`CROSS_ATTENTION_FACTOR_METRICS_P0` 第 600 行保持 `("overview_market","btc_dominance_pct","btc_dominance","C7")`，36 列宽度/列序不变；仅在原地补注释标注短历史状态（详见 §6）。
4. 训练段（截止约 2026-09-18）内该列仍为全 0（FAIL-OPEN 行为不变），符合「不用短历史冒充长历史」的要求。

---

## 5. 可选替代（供决策，本次未实施）

| 方案 | 内容 | 代价/风险 |
| --- | --- | --- |
| A. 保持现状 + 标注（已采用） | 继续用 `panewslab` 短源，仅推理侧有值；文档与代码注释明确「短历史、不可训练」 | 零风险；C7 仍只有 `stablecoin_total` 一条长历史列 |
| B. 回填全市场总市值 | 修复 `coinmarketcap`/`google_trends` 采集；接 CMC `/global` 历史或 CoinGecko Pro `/global/market_cap_chart` | 需 API 权限与在云端写库（属生产写入，须单独授权）；CoinGecko 免费/Pro key 的 global 历史端点仍受限，能否拿到 ≥1 年未验证 |
| C. 用价格派生「广度代理」替换该列语义 | 例如「Top-N 长历史币种中收盘价在 MA200 上方的比例」（binance 日线 2018-04 起可算），属市场宽度而非 dominance | 改变 C7 该列语义，需 SPEC/用户决策；不能叫 dominance，必须另立列名或明确标注 |
| D. 直接删除该列 | — | 改变 36 列宽度，违反硬约束，不做 |

---

## 6. 本次变更清单

| 文件 | 变更 |
| --- | --- |
| `dreambuddy_evolution/core/exogenous_data_bridge.py` | 仅新增注释（第 599–602 行前），标注 `btc_dominance` 为 panewslab 短历史（2026-11-05，190 点/27 天）、云端无 ≥1 年源、不可派生；绑定行本身未改动，列宽/列序不变 |
| `docs/RESEARCH-20261204-c7-dominance.md` | 本文档 |

未改单测、未改因子宽度、未改其他文件。

---

## 附：本次只读查询（可复现）

```bash
ssh dreambuddy-remote "sudo -n -u luke sqlite3 \
 'file:/home/luke/dreambuddy/19-数据访问层/data/dreambuddy_core.db?mode=ro' \
 \"SELECT source, sub_category, metric_name, COUNT(*), date(MIN(timestamp),'unixepoch'), date(MAX(timestamp),'unixepoch') \
   FROM mm_metrics WHERE lower(metric_name) LIKE '%dominance%' GROUP BY 1,2,3;\""

ssh dreambuddy-remote "sudo -n -u luke sqlite3 \
 'file:/home/luke/dreambuddy/19-数据访问层/data/dreambuddy_core.db?mode=ro' \
 \"SELECT source, sub_category, metric_name, COUNT(*), date(MIN(timestamp),'unixepoch'), date(MAX(timestamp),'unixepoch') \
   FROM mm_metrics WHERE source IN ('coingecko','defillama') GROUP BY 1,2,3 ORDER BY 4 DESC;\""
```
