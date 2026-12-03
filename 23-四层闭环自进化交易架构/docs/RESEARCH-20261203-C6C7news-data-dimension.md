# C6 / C7 / news 维度「训练无效果」数据与处理诊断

日期：2026-12-03
范围：23 域 Dimension-MoE 的三个未启用维度（C6 估值/周期、C7 广度/流动性、news 信息面）
数据基线：云端 `43.160.201.117` 的 `19-数据访问层/data/dreambuddy_core.db`（只读盘点）+ 本地导出面板 `data/factor_panel_v1.db`

---

## 0. 结论摘要

「C6/C7/news 训练没有效果」不是模型结构问题，而是四类数据问题叠加：

1. **时间窗错配（主因）**：训练段截止约 2026-09-18，而这三个维度的数据几乎全部从 2026-09-28 之后才开始采集，训练段内有效样本为 0。
2. **导出范围错配**：训练面板只导出了 36 因子清单里的指标，漏掉了云端已有的 bgeometrics、deribit、mempool、defillama_stablecoins、coingecko、nasdaq、yfinance、forexfactory、odaily_newsflash 等数据。
3. **语义/归属错配**：news 当前是「全市场新闻条数」，不是 BTC 情绪极性；C7 本质是市场宽度，不应强制 BTC 化；C6 的 `bottom_*` 字段是周期信号，不等于原始 MVRV/NUPL。
4. **处理与评估错配**：当前只做训练段 z-score + 前向填充；缺少差分/分位/多周期/事件衰减/PIT 对齐，且用 20h horizon 评估慢变量。

**结论：现有证据不能说明这三个维度「没有 alpha」，只能说明它们「从未参与训练」。** 先解决数据可用性与时间对齐，再谈维度保留。

---

## 1. 为什么训练段为空（代码路径 + 数据事实）

- 价格序列 6,072 根 1h ≈ 253 天，训练段为前 70%，约到 **2026-09-18**（`finetune_gating.py --train-frac 0.7`）。
- 云端实际数据起点：
  - C6：`panewslab/cycle_signals` 与 `bgeometrics/btc_metrics` 均为 **2026-11-05** 起（约 28 天）。
  - C7：`panewslab/overview_market` **2026-11-05** 起；`stablecoin_transparency` **2026-09-28** 起；`defillama_stablecoins` **2023-08-04** 起（长历史，但未接入因子）。
  - news：`social_volume` **2026-10-06** 起；`odaily_newsflash` **2026-10-01** 起；`feedparser` **2026-11-05** 起。
- 代码路径导致「即使传进去也不会学」：
  - `normalize_cross_attention_factors(fit_rows=训练段)` 把训练段内常量列整列置 0；
  - `cross_attention_dimension_availability(...)` 判定维度在训练段不可用 → 门控权重为 0；
  - `finetune_gating.py --min-coverage 0.8` 直接拒绝覆盖率不足的维度。

因此此前「C6/C7/news 无增益」的准确表述是：**训练段没有这三类样本，专家从未获得梯度。**

---

## 2. 数据资产盘点（云端 mm_metrics 全量）

### 2.1 长历史、可直接用于训练（≥1 年）

| source | 指标数 | 起始 | 最新 | 维度归属 | 可用性 |
| --- | ---: | --- | --- | --- | --- |
| fred | 28 | 1913 | 2026-12-03 | C4/C8 宏观 | CPI/PPI/FEDFUNDS/DGS10/DXY/VIX，长历史 |
| fear_greed | 2 | 2018-02-01 | 2026-12-03 | C2 情绪 | 长历史 |
| farside | 13 | 2024-01-11 | 2026-11-13 | C1 ETF 流 | 长历史（已停更，可与 etf_flow 拼接） |
| defillama_stablecoins | 2 | 2023-08-04 | 2026-11-15 | **C7 流动性** | 稳定币总供应 2.3 年，当前未接入 |
| blockchain_info | 13 | 2025-11-16 | 2026-12-03 | C3 链上 | BTC 基础链上，长历史 |
| nasdaq | 30 | 2023-11-15 | 2026-11-13 | C7/C8 跨市场 | 美股指数/板块，已停更 |
| binance / okx | 100 / 247 | 2017 / 2023 | 2026-11-14 | 价格/衍生品 | 可用于重建更长日线价格 |
| cftc / cftc_cot | 7 / 7 | 2025-12 / 2026-10 | 2026-11/12 | C1/C7 持仓 | 短，可观察 |
| odaily_newsflash | 43,769 | 2026-10-01 | 2026-12-03 | **news** | 新闻原文，可回填事件/情绪 |

### 2.2 短期数据（≤2 月，只能做增量，不能支撑当前训练段）

| source | 起始 | 维度 | 说明 |
| --- | --- | --- | --- |
| bgeometrics | 2026-11-05（部分 09-28） | C6 | MVRV/NUPL/SOPR/Puell/MVRV-Z/realized price |
| deribit | 2026-09-28 / 11-05 | C6/C8 | BTC 期权 OI、Put/Call、max pain |
| mempool | 2026-10-06 | C3 | 内存池/手续费/难度 |
| coinglass | 2026-09-28 | C1 | 仅 `funding_rate/item_count`，非资金费率本身，不可直接用 |
| panewslab | 2026-10-03 | C6/C7 | 1,706 个指标，含 `cycle_signals`、`overview_market` |
| stablecoin_transparency | 2026-09-28 | C7 | 稳定币供应，短 |
| social_volume | 2026-10-06 | news | 全市场新闻条数 |
| long_short_ratio | 2026-10-05 | C1 | 多源混写（见 §2.4） |
| okx_derivatives | 2026-05-18 | C1 | BTC-USDT-SWAP 资金费率 |
| etf_flow | 2026-10-29 | C1 | 与 farside 重复口径 |

### 2.3 采集器已注册但 mm_metrics 无数据

- `google_trends`（scheduler 6h）与 `coinmarketcap`（scheduler 6h）在云端 `mm_metrics` 中**没有 source 记录**，需排查 FAIL-OPEN/密钥/网络。
- 这两个源对 C7（BTC 关注度、市场总市值/占比）价值高，应优先修复。

### 2.4 多源混用与 BTC 归属

- `query_metric_by_time` **只按 sub_category + metric_name 过滤，不按 source 过滤**（[market_macro_impl.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/19-数据访问层/dreambuddy_dal/implementations/sqlite_unified/market_macro_impl.py#L472-L491)）。
- 已知冲突：
  - `etf_flow/total_flow`：`farside`（2024→2026-11-13）+ `etf_flow`（2026-10-29→）混排；
  - `long_short_ratio`：`long_short_ratio`（Binance，2026-10-05→）+ `okx`（2026-05-18→11-13）+ `binance_futures`（3 条）混排；
  - `social_volume`：`social_volume` + `news_aggregator`（1 条）。
- BTC 专属 vs 市场宽度：
  - **BTC 专属**：bgeometrics、deribit BTC 期权、mempool、blockchain_info、okx funding（BTC-USDT-SWAP）、long_short_ratio（BTCUSDT）。
  - **全市场/多资产（需明确标注）**：defillama stablecoins、coingecko、nasdaq、yfinance、social_volume/odaily、panewslab overview、coinglass 聚合。
  - 结论：C7 是「广度/流动性」，用全市场与稳定币数据是正确的，不应为了「BTC 专属」而强行替换；news 必须增加 BTC 相关性过滤与情绪极性，不能继续用全市场条数。

---

## 3. 可借鉴的处理方法

### 3.1 11 域（BCRM2.0 / washout）

| 方法 | 位置 | 迁移用途 |
| --- | --- | --- |
| 多周期均线对齐评分 | `11-易经推理系统/scripts/memory_l4/bcrm2/multi_timeframe_features.py` | C6/C7 趋势结构，输出 [-1,1] |
| 滚动分位 + tanh 限幅 | 同上 | 慢变量归一化与异常值控制 |
| 减半周期相位 | `.../bcrm2/cycle_features.py` | C6 周期位置（days_since/phase/sin/cos，无需外部数据） |
| FAIL-OPEN 中性默认值 | `.../bcrm2/washout_features.py` | 短历史/缺失维度兜底 |
| runup/drawdown/MA200 门 | `.../bcrm2/washout_trigger_gate.py` | C6 regime 与阈值判定 |

### 3.2 29 域（事件驱动）

| 方法 | 位置 | 迁移用途 |
| --- | --- | --- |
| event_id 去重 + 发布时间过滤 | `29-事件驱动策略系统/scripts/retrain_m1_monthly.py` | news 去重、PIT 对齐 |
| 事件研究/CAR/half-life | `29-事件驱动策略系统/half_life_calibration/event_study.py` | news/事件 horizon 匹配评估 |
| 新闻增量采集与标准化 | `retrain_m1_monthly.py` | 回填新闻历史 |

### 3.3 40 域（宏观/周期）

| 方法 | 位置 | 迁移用途 |
| --- | --- | --- |
| regime + hysteresis | `40-周期神经网络系统/scripts/p4b_macro_constraint.py` | C6/C7 状态平滑，避免频繁跳变 |
| stale 输入按日衰减 10% | `40-周期神经网络系统/tests/test_macro_constraint.py` | 慢变量过期衰减 |

### 3.4 18 域现有处理（可直接复用）

- `18-数据获取中心/data_center/processing/news_polarity.py`：已实现 **24h 半衰期加权极性**、日度序列、新闻密度、按 BTC 次日收益校准词权重、lead-lag —— 可直接替代 `news_count_24h`。
- `.../processing/ad_filter.py`：广告/噪音过滤。
- `.../processing/event_study_hourly.py`、`npe_rules.py`、`dominance_agreement.py`、`factor_sensitivity.py`：事件窗口、规则、主导性一致性、因子敏感性。

### 3.5 传统金融通行方法（调研结论）

- **宏观惊喜（surprise）**：只在发布日记录惊喜值、其余日为零；用发布日历史的标准差做 PIT 归一化（EWMA 半衰期约 36 次发布）；用惊喜指数动量而非单次值。云端 `forexfactory/us_macro_calendar` 已有 CPI/PPI/NFP 的 actual/forecast/previous/surprise，可直接接入。[Macrosynergy](https://macrosynergy.com/research/economic-surprises-and-commodity-future-returns/)
- **新闻情绪**：指数衰减（财报类 1–3 天、宏观叙事 4–48 小时半衰期）、新颖性/去重权重、winsorize + 横截面 z-score、风险因子中性化、建模发布到入库的延迟。[ARIA](https://ariaanalyst.pro/blog/nlp-news-sentiment-stocks?lang=en)、[QuantArmy](https://quantarmy.com/courses/quant-agentic-orchestration/module-09/)
- **链上估值**：MVRV Z、NUPL 用长窗口分位而非原始水平；repo 已有方法论沉淀（`deploy/hermes/skills/trading/6-trading-screen1-framework/references/onchain-valuation-theory.md`、`miner-economics-bottom-theory.md`、`seven-dimensions-detail.md`）。
- **广度/流动性**：有界指数、稳定币净发行的变化率（Δ supply）、跨市场用收益率变化而非水平值、dominance 用 regime + hysteresis。
- **慢变量评估**：horizon 必须匹配（估值 5–20 天、广度 1–5 天、新闻 6–48 小时），不能统一用 20h。

---

## 4. 根因反思（对应你提出的 5 点）

1. **数据归属**：C6 有 BTC 专属源（bgeometrics/deribit/mempool），但历史太短；C7 本身是市场宽度，用全市场/稳定币是正确的，问题在于「把市场宽度当 BTC 方向信号」；news 用全市场条数，没有 BTC 过滤与极性。**不存在「用其他代币冒充 BTC」的系统性错误；真正的错误是把市场级变量当成 BTC 级信号使用。**
2. **数据维度不足**：云端数据比面板丰富得多；面板漏导出了 8+ 个源。同时长期历史集中在 fred/fear_greed/farside/defillama_stablecoins/nasdaq/binance/okx，C6/C7/news 的「专属长历史」确实不足，需要回填或价格派生。
3. **处理方法**：11/29/40/18 已有成熟实现（多周期、分位、事件去重、衰减、regime、PIT），当前 23 域没有复用。
4. **传统金融**：宏观惊喜、新闻衰减、估值分位、广度指标、跨市场溢出，均有标准做法，且多数可在现有数据上直接实现。
5. **为什么没训练**：训练窗截止 9/18，而三维数据 9/28 后才开始；代码会把训练段常量列置 0、门控权重为 0，等于从未训练。

---

## 5. 优化方案

### P0（先让三维「能训练」）

1. **改导出范围**：训练面板不再只导出 36 因子清单，改为按「维度源白名单」导出全量指标（至少包含 bgeometrics、deribit、mempool、defillama_stablecoins、coingecko、nasdaq、yfinance、forexfactory、odaily_newsflash）。
2. **改训练切分**：每个维度从自身数据起点开始做 walk-forward，而不是用统一的前 70%；或设置 `dim_train_start = max(全局起点的 70%, 维度首个有效点 + 最小训练样本)`。
3. **先接长历史维度**：
   - C2：fear_greed（2018→）
   - C1：farside ETF 流（2024→）
   - C3：blockchain_info（2025-11→）
   - C7：defillama_stablecoins（2023-08→）+ nasdaq（2023-11→）
   - C6：价格派生（Mayer multiple、ATH drawdown、减半相位、已实现波动分位）+ bgeometrics 增量
4. **数据治理**：DAL 查询增加 source 白名单/优先级；LSR 固定单一交易所；ETF 用 farside 历史 + etf_flow 增量去重；剔除 coinglass 的 `item_count` 伪因子；排查 google_trends/coinmarketcap 无数据。

### P1（让三维「有正确语义」）

1. **news**：odaily/feedparser 原文 → event_id 去重 → BTC 相关性过滤 → 情绪极性（复用 `news_polarity.py`）→ 指数衰减序列；horizon 6–48h；事件研究验证。
2. **C6**：MVRV Z/NUPL 用 2–4 年滚动分位或 ±3σ 截断；叠加减半相位、Mayer multiple、ATH drawdown、矿工经济（Hash Ribbon/Puell）；horizon 5–20 天；regime 条件化。
3. **C7**：稳定币净发行 z-score、BTC dominance regime（hysteresis）、Top-N 币种在 MA 上方比例（明确标注 market-wide）、NASDAQ/VIX/DXY 的收益率变化；horizon 1–5 天。
4. **PIT**：FRED 使用发布日/观测日 + 发布滞后；forexfactory 用发布时点稀疏 surprise；新闻用发布时刻而非采集时刻。

### P2（让三维「可验证、可上线」）

1. 历史回填：bgeometrics（若 API 支持历史）、deribit/coinglass（有限）、新闻历史（29 域归档）。
2. 维度级门禁：horizon 匹配的 IC/命中率 + block bootstrap + FDR 多重检验；只有通过才纳入 MoE。
3. 训练策略：维度专属训练窗、非均匀门控初始化、按维度损失权重；仍保持 shared 冻结 + 残差专家的安全结构。

---

## 6. 验收标准（建议）

- 每个启用维度在训练段至少有 90 天（慢变量）或 1,000 个小时（快变量）有效样本。
- OOS 上维度 IC 的 bootstrap 置信区间不含 0，且跨两个区间同号；命中率显著高于基准上涨率。
- 候选相对 shared soft 基线：Sharpe 不下降、最大回撤不扩大、换手不显著上升；否则继续关闭。
- 任何维度晋级前不得替换生产 checkpoint / 重启服务 / 部署云端。

---

## 7. 明确不做

- 不用跨币种/全市场数据冒充 BTC 方向信号；C7 市场宽度必须显式标注为 market-wide。
- 不在训练段无样本时强行启用维度，也不靠加大正则「制造」效果。
- 不用单一 20h horizon 评估慢变量，不忽略重叠样本与多重检验。
- 不为了「让维度更多」而接入无历史、无 PIT 保证的数据。
