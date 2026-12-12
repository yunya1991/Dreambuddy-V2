# 八维因子历史源矩阵（冻结）

- **日期**：2026-12-11
- **版本**：v0.1（冻结）
- **归属**：23 域八维特征工程 · 数据层夯实（Task 1 交付物）
- **用途**：18 个 `insufficient_calendar_days` 因子的历史源可行性终审，是所有回填决策的唯一依据（矩阵冻结前不得实跑任何回填）。
- **探测方式**：只读网络探测（云端 `43.160.201.117` 执行，不写生产库）+ 生产库只读查询。探测脚本存档于 `/tmp/probe_sources{1..9}.py`（执行时的云端副本），关键输出见本文证据栏。
- **判定口径**：`backfillable` = 有免费/已注入 key 的历史端点可拉到 ≥250 天；`derivable` = 用已有数据可因果重算且前缀不变；`no_source` = 二者皆不成立，诚实保持 `unavailable`。

## 0. 结论速览

**18 个 unavailable 因子全部判定 `no_source`（在当前免费源 + 云端已注入 key 的条件下），无一可通过回填翻为 `available`。** 根因不是算不出来，而是**原始历史数据不存在**：
- 衍生品/交易所类（C1/C3 多数）依赖 CoinGlass，云端 `COINGLASS_API_KEY` 未注入，无 key 端点 500/404；
- 情绪增强 4 因子依赖 feargreedchart.com，该站**无历史端点**（仅当前快照）；
- 宏观预期 2 因子（fedwatch）的 CME 历史概率序列不免费；
- 储备风险（reserve_risk）数学上等价于已有的 mvrv 因子，重复落库无意义且 `CapRealUSD` 非免费；
- 新闻累计（total_news_records）的生产新闻库仅 31 天历史；
- long_short_ratio 最接近门槛（差 44 天），但 OKX 仅回溯 180 天、Binance 仅 30 天，均无法越过采集器起始日 2026-05-18。

**因此「回填翻可用」的候选集为空。** 本阶段能做实的「数据做牢」价值落在三处：
1. **PIT 降险**（Task 4）：6 个 pit_unsafe 宏观因子经 FRED ALFRED 补 `release_ts/vintage` → `pit_unsafe=false`（ALFRED 已实测可达，云端有 `FRED_API_KEY`）。
2. **C3 覆盖率**（Task 5）：active_addresses / tx_count_24h / hashrate 覆盖率 ~0.5 → ≥0.90（Coin Metrics 社区版 + blockchain.info 已实测免费且长历史）。
3. **可观测**（Task 6/7）：健康端点 + 前端健康面板，让 35 因子的充足度/健康度一眼可见，并标注无源因子的自愈日期。

无源因子不伪造不插值，由采集器自然累积，预计自愈日期见 §2 末列。

## 1. Open Questions 闭环（spec.md §Open Questions 全部关闭）

| # | 问题 | 结论 | 证据 |
|---|---|---|---|
| OQ1 | 云端 `COINGECKO_API_KEY` 是否已注入？ | **未注入** | probe #6：`ENV COINGECKO_API_KEY=<unset>`；`/home/luke/dreambuddy/18-数据获取中心/.env` 与 `config/.env` 均无该 key。→ C7 overview_market 无法补历史（CoinGecko 历史端点本身也 404）。 |
| OQ2 | CoinGlass 免费层历史端点最远回溯 + 限流？ | **无 key，端点不可用** | probe #6：`ENV COINGLASS_API_KEY=<unset>`；probe #1-3 无 key 请求 CoinGlass 返回 500/404。→ C1 衍生品（OI/清算）、C3 交易所净流入/余额变动均不可补。 |
| OQ3 | feargreedchart.com 是否提供 `since` 历史端点？ | **否** | probe #3：`action=history` → HTTP 400 "unknown action"。仅 `action=crypto` 返回当前快照。→ fg_momentum/volatility/capital_flow/funding 4 因子无历史可补。 |
| OQ4 | 18 层新闻库最早记录日期？ | **2026-11-09（仅 31 天）** | probe #8：生产新闻库在 postgres `data_center.records`（非 dreambuddy_core.db），`category='news'` 共 7571 条，`ts_min=2026-11-09`。→ total_news_records 无法补到 250 天。 |
| OQ5 | reserve_risk 派生口径（realized cap 还是 LTH-MVRV）？ | **不派生** | reserve_risk ≡ price / realized_price ≡ MVRV（数学恒等），已有 `mvrv` 因子覆盖此信号；Coin Metrics `CapRealUSD` 非免费（probe #1-2：HTTP 403）。重复落库会冗余并污染特征矩阵。→ 判定 no_source（跳过），不新建派生脚本。 |
| OQ6 | 健康端点路由归属？ | **独立 `/api/visual/eight-dim/health`** | 不改变现有 `/api/visual/overview` 契约；Task 6 实施。 |

## 2. 18 因子冻结矩阵

> span/gap 基于 as_of=2026-12-10 的面板快照。自愈日期 = 采集器持续每日运行、无缺口时，`n_calendar_days` 自然越过 250 的预计日期（first + 249d，四舍五入到日）。

| # | 维度 | 因子 | sub_category / metric_name | 起始 | span | gap | 判定 | 历史源探测结论 | 自愈日期（若无回填） |
|---|---|---|---|---|---|---|---|---|---|
| 1 | C1 | long_short_ratio | long_short_ratio / long_short_ratio | 2026-05-18 | 206 | 44 | **no_source** | OKX `long-short-account-ratio` 仅回溯 180 天（first=2026-06-14，短于现有 206 天）；Binance `globalLongShortAccountRatio` 仅 30 天（first=2026-11-11）；CoinGlass 无 key。无一能越过采集器起始日 2026-05-18。probe #4/#7/#9。 | ~2027-01-23 |
| 2 | C1 | open_interest | derivatives_spot / fut_open_interest_usd | 2026-11-05 | 35 | 215 | **no_source** | 依赖 CoinGlass（`COINGLASS_API_KEY` 未注入）；panewslab 采集器仅当前值。probe #6。 | ~2027-07-14 |
| 3 | C1 | exchange_inflow_24h | exchanges_whales / ex_summary_inflowUsd24h | 2026-11-05 | 35 | 215 | **no_source** | 同 #2，CoinGlass 无 key。 | ~2027-07-14 |
| 4 | C1 | liq_long_24h | derivatives_spot / fut_liq_long_24h_usd | 2026-11-05 | 35 | 215 | **no_source** | 同 #2。 | ~2027-07-14 |
| 5 | C1 | liq_short_24h | derivatives_spot / fut_liq_short_24h_usd | 2026-11-05 | 35 | 215 | **no_source** | 同 #2。 | ~2027-07-14 |
| 6 | C2 | fg_momentum | fear_greed_enhanced / momentum | 2026-09-28 | 73 | 177 | **no_source** | feargreedchart.com 无历史端点（`action=history`→400），仅当前快照；其 components 为专有计算，不可从 alternative.me 长历史可逆推导。probe #3。注：basic `fear_greed`（alternative.me，2018 起 3231 天）已在 17 可用中。 | ~2027-06-06 |
| 7 | C2 | fg_volatility | fear_greed_enhanced / volatility | 2026-09-28 | 73 | 177 | **no_source** | 同 #6。 | ~2027-06-06 |
| 8 | C2 | fg_capital_flow | fear_greed_enhanced / capital_flow | 2026-09-28 | 73 | 177 | **no_source** | 同 #6。 | ~2027-06-06 |
| 9 | C2 | fg_funding | fear_greed_enhanced / funding | 2026-09-28 | 73 | 177 | **no_source** | 同 #6。 | ~2027-06-06 |
| 10 | C3 | exchange_balance_chg | exchanges_whales / ex_bal_BTC_chg30d_pct | 2026-11-05 | 35 | 215 | **no_source** | 依赖 CoinGlass 无 key。 | ~2027-07-14 |
| 11 | C3 | profit_supply_pct | utxo_age_distribution / profit_supply_pct | 2026-10-05 | 66 | 184 | **no_source** | Coin Metrics 社区版 `SplyProfitPct`/`SplyLossPct` → HTTP 400（不在免费集）；panewslab 仅当前值。probe #1-2。 | ~2027-06-13 |
| 12 | C3 | sth_supply_pct | utxo_age_distribution / short_term_holder_supply_pct | 2026-10-05 | 66 | 184 | **no_source** | Coin Metrics `SplySTHPct`/`SplyLTHPct` → HTTP 400。probe #1-2。 | ~2027-06-13 |
| 13 | C4 | fed_hike_prob | fedwatch / hike_prob | 2026-10-29 | 42 | 208 | **no_source** | CME FedWatch 历史概率时间序列不免费；postgres `data_center.records` 中 `source='cme'` 仅 109 条（当前快照）；Investing.com 仅当前值。probe #8。 | ~2027-07-07 |
| 14 | C4 | fed_hold_prob | fedwatch / hold_prob | 2026-10-29 | 42 | 208 | **no_source** | 同 #13。 | ~2027-07-07 |
| 15 | C6 | reserve_risk | cycle_signals / bottom_reserve-risk_value | 2026-11-05 | 35 | 215 | **no_source（跳过）** | reserve_risk = price/realized_price ≡ MVRV，已由 `mvrv` 因子（2013 起，可用）覆盖；`CapRealUSD` 非免费（403）。重复落库冗余且污染矩阵。不新建派生脚本。probe #1-2 + 数学恒等。 | ~2027-07-14（但建议不移除注册，保留候选） |
| 16 | C7 | btc_dominance | overview_market / btc_dominance_pct | 2026-11-05 | 35 | 215 | **no_source** | CoinGecko 历史端点 `/global/total_market_cap?days=365` → 404，且 `COINGECKO_API_KEY` 未注入；无其他免费长历史源。probe #1-2/#6。 | ~2027-07-14 |
| 17 | C7 | global_change_24h | overview_market / global_change24_pct | 2026-11-05 | 35 | 215 | **no_source** | 同 #16。 | ~2027-07-14 |
| 18 | news | total_news_records | social_volume / total_news_records | 2026-10-05 | 66 | 184 | **no_source** | 生产新闻库 postgres `data_center.records` 的 `category='news'` 仅 31 天（2026-11-09 起，7571 条）；无免费历史新闻源能提供 250 天的系统摄入语义重算。probe #8。 | ~2027-06-13 |

## 3. 已确认**可用**的免费长历史源（供 Task 4/5 复用，勿重复探测）

| 源 | 端点 | 免费 | 历史长度 | 用途 | 证据 |
|---|---|---|---|---|---|
| Coin Metrics 社区版 | `community-api.coinmetrics.io/v4/timeseries/asset-metrics` | 是 | 2010 起 | C3 覆盖修复：`AdrActCnt`/`TxCnt`/`HashRate`/`PriceUSD`/`CapMrktCurUSD`/`SplyCur` 等 | probe #1-2（200 + 长历史） |
| blockchain.info 图表 | `api.blockchain.info/charts/{chart}?timespan=all` | 是 | 2009 起 | C3 覆盖修复：`market-cap`/`hash-rate`/`n-transactions`/`n-unique-addresses` | probe #1-2（200，2009 起）；H7 §7.7 已在用（btc_basics 2.6M 行） |
| FRED ALFRED | `api.stlouisfed.org/fred/series/observations`（带 `realtime_start/end`） | 是（需免费 key） | 各序列自起始 | Task 4 PIT vintage：6 宏观因子的 `release_ts`/`vintage` | probe #7：`FRED_API_KEY` 已在 `18-数据获取中心/config/.env`，status=200，CPIAUCSL 返回 876 条带 realtime 窗口的观测 |
| alternative.me F&G | `api.alternative.me/fng/?limit=0` | 是 | 2018-02-01 起 | 已被 basic `fear_greed` 因子使用（在 17 可用中）；不用于 enhanced 4 因子 | probe #9：3231 条 |
| Deribit DVOL | `www.deribit.com/api/v2/public/get_volatility_index_data?currency=BTC&resolution=1D` | 是（无 key） | **2021-03-24 起**，单请求 ≤1000 行 | **C2 扩容（2026-12-12）**：`dvol_btc` 长历史情绪波动骨架；`backfill_deribit_dvol.py` 分段 900 天回填 | 2026-12-12 probe：first=2021-03-24，返回 `[ts,open,high,low,close]` |

非免费/不可用：Coin Metrics `CapRealUSD`/`SplyAct1d`（403）、`SplyProfitPct`/`SplyLossPct`/`SplySTHPct`/`SplyLTHPct`/`CapMVRVLongTerm` 等（400，不在社区集）；CoinGlass（无 key）；CoinGecko 历史（404 + 无 key）；feargreedchart（无历史端点）。

## 4. 对 spec.md Assumptions 的证伪记录

spec.md §Assumptions 的 4 条假设经 Task 1 探测**全部证伪**，按 spec 预定口径「若 Task 1 探测证伪，则降级并标注」处理：

| Assumption | 证伪结果 | 处置 |
|---|---|---|
| 至少 long_short_ratio 可补到 250 天 | 否（OKX 180d / Binance 30d 均短于采集器起始） | 降级：保持 unavailable，标注自愈 ~2027-01-23 |
| CoinGlass 免费层提供 >250 天历史 | 否（无 key，端点不可用） | 降级：C1/C3 衍生品/交易所 6 因子保持 unavailable，标注需 CoinGlass key（P2 付费选项） |
| reserve_risk 可由 realized cap 因果派生 | 否（等价 mvrv；CapRealUSD 非免费） | 降级：跳过派生，不重复落库 |
| 18 层新闻库历史留存 ≥250 天 | 否（仅 31 天） | 降级：total_news_records 保持 unavailable，标注自愈 ~2027-06-13 |

## 5. 后续可选的付费/外部升级路径（P2，不在本阶段实施）

若要主动让以下因子提前翻可用，需注入对应 key/源（独立立项评估 ROI）：
- **CoinGlass API key** → 解锁 C1 open_interest/liq_*/exchange_inflow + C3 exchange_balance_chg（6 因子，起始 2026-11-05 仍需等累积，除非 CoinGlass 提供 >250 天历史）。
- **CoinGecko Pro key** + 正确历史端点 → 解锁 C7 btc_dominance/global_change_24h（需确认端点可达）。
- **feargreedchart 历史订阅 / 或自研 enhanced 4 因子的因果重算公式并验证** → 解锁 C2 fg_* 4 因子。
- **CME FedWatch 历史数据授权** → 解锁 C4 fed_hike/hold_prob。
- **新闻历史回溯源**（如 GDELT 全量历史，但语义与系统摄入不同，需重定义 total_news_records）→ 解锁 total_news_records。

以上均不进入本阶段实施；本阶段只做 PIT（Task 4）、C3 覆盖（Task 5）、可观测（Task 6/7）。

## 6. 证据存档

- 探测脚本：云端执行副本 `/tmp/probe_sources1.py` ~ `/tmp/probe_sources9.py`（只读，未写生产库）。
- 关键输出：
  - OKX LSR：`code=0 count=180 first=2026-06-14`（probe #4）
  - Binance LSR：`status=200 count=30 first=2026-11-11`（probe #9）
  - feargreedchart history：HTTP 400 "unknown action"（probe #3）
  - Coin Metrics `CapRealUSD`：HTTP 403；`SplyProfitPct` 等：HTTP 400（probe #1-2）
  - alternative.me F&G：`count=3231 first=2018-02-01`（probe #9）
  - postgres `data_center.records` news：`n=7571 ts_min=2026-11-09`（probe #8）
  - FRED ALFRED：`status=200 observations=876`（probe #7，CPIAUCSL realtime 窗口）
  - 生产库 LSR：`mm_metrics metric='long_short_ratio' count=1654 min=2026-05-18`（probe #7）
