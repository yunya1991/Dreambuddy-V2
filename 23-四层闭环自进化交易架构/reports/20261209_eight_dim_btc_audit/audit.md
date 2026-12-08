# 八维维度内图表批判性审计 + BTC 相关性/前瞻性实证

- 日期：2026-12-09；资产范围：**仅 BTC**（其他资产类别后续按各龙头分阶段）
- 数据：与线上面板**完全同源**——直接调用 `build_eight_dim_payload`（projection.py）取 raw/dev/pct；BTC 价格取 `wp26.load_price`
- 样本：BTC 日频决策点 520 天；因子 35 个（available 27 / unavailable 8）
- 复现：`python scripts/eight_dim_btc_chart_audit.py`；明细见 `results.json`

---

## 结论速览

| 问题 | 判定 | 一句话 |
|---|---|---|
| 1. 图表化是否正确 | **不正确（表达层）** | 不同量纲因子画在同一 y 轴、Y 轴两位小数抹平小量纲、退化序列无提示、矩阵用首个因子代表整维 |
| 2. 数据处理是否科学 | **不科学（口径层）** | 频率未统一（1h/2h/4h/24h 混存）、窗口按观测数而非日历时间、日频值被复制到小时点导致 MAD=0/dev 失效、宏观无发布日历、数据陈旧 |
| 3. 与 BTC 相关性/前瞻性 | **样本足够的因子上均未通过检验** | 8 个有效因子 dev@1d IC ∈ [-0.012, 0.040]，BH q 全部 ≥0.50；C6 呈"价格领先因子"反向因果；stablecoin_total 仅弱迹象不显著 |

对"后续特征提取是否有价值"的回答：**在当前图表口径下继续做 vel/acc/curv 等运动学提取没有价值**（与 WP3.3 的 KILL 一致）。但归因主要是**数据层 + 加工层缺陷**，不能据此断言八维原始数据本身无价值。

---

## 1. 图表化问题（前端表达）

| # | 问题 | 证据 | 影响 |
|---|---|---|---|
| 1.1 | 同一维度图把不同量纲因子的 **raw 原值**画在同一 y 轴（us10y≈4、funding_rate≈1e-4、etf_total_flow≈1e8） | `EightDimBoard.tsx` DimensionChart 用 `p.raw` 多线叠加 | 只有最大量纲因子可见，其余被压成水平线，"看似在运动"的其实只有一条线 |
| 1.2 | Y 轴 `Number(v).toFixed(2)` | DimensionChart YAxis tickFormatter | funding_rate 等小数因子刻度全显示 0.00 |
| 1.3 | dev/pct 大量退化（NaN / MAD=0），前端只显示 status，不显示**有效点比例** | 实测 fg_capital_flow dev 有效点 0/33、fed_hike_prob 3/34、hashrate 19/33 | 用户看到"available"以为可评估，实际派生层是空/断线 |
| 1.4 | 八维热力矩阵取**该维第一个可用因子**的最新 dev 代表整维 | `projection.py::_build_matrix`（`f = avail[0]`） | 以偏概全：C1 的热力值实际只是 etf_total_flow 一个因子 |
| 1.5 | 可用性门槛是**观测点数 ≥250**，不是日历长度 | `materializer.py DEFAULT_MIN_VISUAL_SAMPLES=250` | 小时频 11 天即"available"，日频 100 天反被误判 unavailable（见 §2.1） |
| 1.6 | X 轴把 unix **秒**交给 recharts `scale="time"`（内部按毫秒），靠自定义 formatter 纠正显示 | DimensionChart XAxis / fmtTs | 当前显示正确但实现脆弱，建议改传毫秒 |

## 2. 数据处理问题（口径层）

### 2.1 频率混杂 + 点数门槛 = 可用性判定失真（实测）

| 因子 | 原始频率 | 面板点数门槛 | 对齐 BTC 后有效决策日 |
|---|---|---|---|
| funding_rate / long_short_ratio | 1h | ≥250 点（≈11 天即通过） | **29 / 27 天** |
| fear_greed、fg_*、news_* | 1h | 同上 | **33 天** |
| active_addresses、tx_count_24h、hashrate | 1h | 同上 | **33 天** |
| us10y / dxy_broad / vix | 1h（稀疏） | 同上 | 79–80 天 |
| cpi/ppi/fed_funds | 1h | 同上 | 519 天 |
| mvrv / nupl / puell / stablecoin_total | 24h | ≥250 点（=250 天） | 492–519 天 |
| open_interest、exchange_inflow、liq_*、btc_dominance、global_change_24h、exchange_balance_chg、reserve_risk | — | **<250 点 → unavailable** | 未评估 |

后果：短历史高频因子被放行（样本不足以做任何统计），长历史低频因子被误杀。**应改为"覆盖日历天数 ≥ N"门槛，并先统一重采样到日频。**

### 2.2 窗口按观测数而非日历时间

`registry.py`：`scale=rolling_mad(window=60, min_samples=30)`、`percentile_causal(window=60)`、`ema20`。
同一个"60"在 1h 因子上 = **2.5 天**，在 24h 因子上 = **60 天** → 跨因子的 dev/pct 时间尺度完全不可比，而图表把它们并列展示。

### 2.3 日频值被复制到小时点 → MAD=0、dev 失效

实测 dev 有效点：fg_capital_flow **0**/33、fg_funding 6/33、fed_hike_prob 3/34、hashrate 19/33。
60 观测窗口内只有 2–3 个独立日值，MAD 频繁为 0 → `status=degenerate`。**派生层不是"信号弱"，而是被加工过程毁掉。**

### 2.4 raw 无变换且不平稳，EMA+MAD 不是平稳化工具

ADF p 值（raw → dev）：cpi 0.837 → 0.063；ppi 0.884 → 0.336；**fed_funds 0.268 → 0.854（dev 更不平稳）**；mvrv 0.342 → 0.002；stablecoin 0.097 → 0.013。
传统金融做法：水平量先差分/去趋势，长期关系用协整（Engle-Granger/VECM），而不是对非平稳水平值做 EMA 偏离。

### 2.5 PIT 与数据陈旧

- `panel_source.py`：`available_at = timestamp`（宏观 C4 无发布日历），意味着把"观测时间"当"可见时间"，宏观数据存在前视风险。
- 实测决策点数据年龄中位数：cpi **13.7 天**、ppi 12.7 天、fed_funds 12.7 天（陈旧）。
- payload 的 `as_of` 取面板 MAX(timestamp)（可晚于 BTC 最后价格点），图表"数据截至"与价格截至不一致。

## 3. BTC 相关性 / 前瞻性实证

方法（传统金融口径，脚本内预注册）：Spearman IC（x_t vs BTC 未来 h 日对数收益，h=1/3/7/14）、block bootstrap(20d×1000) 单侧 p、BH-FDR（家族=全部因子×dev/d_raw×4 horizons）、前后半样本符号一致性、lead-lag k∈[-3,+3]、dev 五分位组合 Q5-Q1。

### 3.1 有统计功效的因子（有效决策日 ≥480）

| 维度 | 因子 | dev IC@1d | p | BH q | 半样本 | dev IC@7d | 最佳 lead-lag k | Q5-Q1(1d) |
|---|---|---:|---:|---:|---|---:|---:|---:|
| C1 | etf_total_flow | 0.026 | 0.279 | 0.56 | -+ | 0.023 | -2 | 36.5bp |
| C4 | cpi_z_momentum | 0.004 | 0.465 | 0.65 | -- | 0.029 | +3 | -12.9bp |
| C4 | ppi_z_momentum | 0.027 | 0.261 | 0.56 | +- | 0.121 | +2 | -0.4bp |
| C4 | fed_funds | 0.027 | 0.276 | 0.56 | -- | 0.060 | -1 | 41.8bp |
| C6 | mvrv | -0.012 | 0.695 | 0.82 | -+ | 0.042 | **-3** | 21.0bp |
| C6 | nupl | 0.006 | 0.512 | 0.65 | -+ | 0.070 | **-3** | 21.8bp |
| C6 | puell_multiple | 0.002 | 0.502 | 0.65 | -+ | 0.082 | **-3** | 23.9bp |
| C7 | stablecoin_total | 0.040 | 0.198 | 0.50 | **++** | **0.166** | -3 | 38.6bp |

判读：
- **没有任何因子的 dev 对 BTC 1d/7d 收益通过 FDR**（q 全部 ≥0.50）。
- 半样本符号仅 stablecoin_total 一致（++），其余变号 → 不稳健。
- **C6（mvrv/nupl/puell）最佳 k=-3：是 BTC 价格领先它们 3 天**，不是它们预测价格。链上估值指标由价格计算，属价格的滞后函数——这与传统金融"估值比率是价格的归一化"一致，不能当前瞻信号用。
- Q5-Q1 全为正（21–42bp）而 IC≈0：提示极端分位的非线性/波动率混杂，不能当作前瞻证据，需风险调整 + 样本外验证。

### 3.2 样本不足的因子（有效决策日 ≤80）——一律不做结论

funding_rate、long_short_ratio、fear_greed、fg_*、active_addresses、tx_count_24h、hashrate、profit_supply_pct、sth_supply_pct、fed_hike/hold_prob、us10y、dxy_broad、vix、news_*。
其中 d_raw 出现 |IC| 0.13–0.36（如 tx_count_24h -0.356、hashrate -0.305），**样本只有 32 个**，在 35 因子 × 多 horizon 的多重比较下属于必然出现的噪声，**不构成任何"有前瞻性"的证据**；vix dev IC@1d=+0.17 而 @7d=-0.25 的符号翻转同理。

## 4. 处置建议（按优先级，不启动新特征工程）

1. **先还数据债**（阻塞项）：统一重采样到日频；可用性门槛改为"日历覆盖天数"；宏观接发布日历（真实 available_at）；修复 C4 数据陈旧。
2. **修图表表达**：维度图默认画可比口径（dev 或归一化序列），raw 单因子独立小图 + 各自 y 轴；Y 轴自适应精度；每因子标注"有效点数 / 覆盖天数 / 数据年龄"；矩阵改为维度内聚合口径（如中位数）并标注聚合方法。
3. **修加工口径**：窗口改为日历窗口（如 60 天）；对日频复制序列先去重再计算；非平稳水平量先差分/去趋势，或改用协整框架。
4. **唯一值得扩样复核的线索**：stablecoin_total（7d IC 0.166、半样本 ++、五分位单调 3/4），在样本扩大 + 风险调整后重测；C6 类指标若要使用，应作为**价格的滞后确认/状态变量**，不得作为前瞻因子。
5. 在完成 1–3 之前，**冻结**基于当前 dev/pct 的一切下游特征提取（vel/acc/curv）与新候选假设。
