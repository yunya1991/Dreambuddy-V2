# 传统金融基本面估值与同类处理 — 调研总结

> **版本**: v0.1 ｜ **日期**: 2026-12-13 ｜ **状态**: 调研总结
> **目的**: 用传统金融与加密同类实践校准 [BDSM 估值体系 Spec](./2026-12-13-bdsm-valuation-system-spec.md)，回答「哪些做法该采纳、哪些该改造、哪些不该用」
> **范围**: 股票/指数、商品、贵金属、利率/信用、外汇、加密协议；缺失数据处理；宏观周期定位
> **结论用途**: 直接驱动 Spec v0.2 的 9 项修订（见 §6）

---

## 0. 结论先行

1. **相对估值的关键不是「同行业」，而是「同风险、同增长、同现金流」**。Damodaran 明确：同业务的公司仍可能在风险、增长、现金流上不同，必须控制这些差异，否则百分位比较会把「高增长」误判为「高估」。
2. **倍数分布右偏，算术均值不可用**。实证（Baker & Ruback 1999；Liu et al. 2001）显示调和均值（harmonic mean）估值最准确；异质样本建议「中位数 + 调和均值」平均。
3. **横截面回归倍数（predicted multiple）优于裸百分位**。CFA 与 Damodaran 都要求用基本面（增长、利润率、风险）预测合理倍数，再看实际倍数对预测值的残差；这正好对应我们「同类别 + 自身基本面」的目标。
4. **同业选择可以用数据驱动**。Geertsema（2023）用 10-K 文本相似度构造 peer group（60 家、最少 5 家）显著优于传统行业分类；我们无 10-K 文本，可用「行业 + 规模 + 增长/利润率相似度 + 收益相关性」替代。
5. **缺失财务数据应同时利用时间序列与横截面依赖**。AEA 2023 的缺失财务数据插补研究表明，联合时序与横截面结构显著优于「横截面均值」或「沿用上期」。
6. **加密协议应使用「归属 token holder 的 revenue」而非全部 fees**。Token Terminal 口径与 DeFi vs TradFi 论文均强调：分子（市值）与分母（归属持有人的收入）必须同一索取权人。
7. **商品看曲线与库存（Theory of Storage）**：低库存→现货溢价（backwardation）→正 roll yield；高库存→contango→负 roll yield。单看价格分位会漏掉 carry。
8. **黄金的周期锚是实际利率与美元**，央行购金/ETF 流是结构性需求；不能只用股票式 PE。
9. **美林时钟有实证但样本有限**（2004 年原版基于美国 1973–2004），只能作为「低置信度先验」，不能当硬规则；这与我们「象限只做乘数、不做方向」的边界一致。
10. **反推 DCF（implied growth）适合做诊断**：从价格反解市场隐含增长，再与基本面/同业对比，能发现「预期缺口」，但不应直接作为买卖信号。

---

## 1. 传统金融基本面估值谱系

### 1.1 内在价值法

| 方法 | 核心 | 适用 | 对我们的用法 |
|---|---|---|---|
| DCF（FCFF/FCFE） | 未来现金流折现 | 有稳定现金流的公司/协议 | 不逐标的建模；只借「贴现率 + 增长」锚 |
| 反推 DCF | 由价格反解隐含增长/利润率 | 诊断预期是否合理 | 作为 `implied_growth` 诊断方法 |
| 股利折现（DDM） | 股利折现 | 高分红/银行 | 银行用 justified P/B 替代 |
| 剩余收益（RI） | 净利润 − 股权成本 | 金融股、账面价值有效 | 银行/券商类估值备选 |

### 1.2 相对估值法（Comps）

| 方法 | 核心 | 关键细节 |
|---|---|---|
| P/E、P/B、EV/EBITDA、EV/Sales、P/FCF | 价格标准化为倍数 | 分子分母索取权人一致；EV 配 EBITDA/Sales，Equity 配净利/账面 |
| PEG | P/E ÷ 增长 | 只做粗筛，不能替代回归 |
| 横截面回归倍数 | `log(multiple) = a + b·growth + c·margin + d·risk` | 用残差判贵贱；样本 ≥8 |
| 调和均值/中位数 | 类内中心 | 异质样本用「中位数 + 调和均值」平均 |
| 同业选择 | 同业务、同风险、同增长 | 数据驱动 peer group 优于行业标签 |

### 1.3 行业特殊方法

| 行业 | 方法 | 备注 |
|---|---|---|
| 银行 | justified P/B = (ROE − g)/(k − g)；RI | 不能用 EV/EBITDA |
| 保险 | P/B、ROE、内含价值 | 久期与利率敏感 |
| REITs | P/FFO、NAV | 不用 P/E |
| 周期股 | 中周期盈利（mid-cycle）、CAPE | 避免峰值盈利低估 |
| 商品 | 成本曲线、库存、期限结构、roll yield | Theory of Storage |
| 黄金 | 实际利率、美元、央行/ETF 流 | 无现金流，不用 PE |
| 外汇 | PPP/REER、利差、carry | 宏观序列为主 |
| 加密 L1 | NVT、MVRV、已实现市值 | NVT 需平滑，避免日度噪声 |
| 加密协议 | P/F、P/R、P/S（归属持有人收入） | Token Terminal 口径 |

---

## 2. 同类实践（加密/数据平台）

| 实践 | 做法 | 可借鉴点 | 风险 |
|---|---|---|---|
| Token Terminal | protocol revenue / fees，P/F、P/R | 明确定义「归属 token holder 的收入」 | 覆盖协议有限 |
| Artemis | 基本面四信号（收入稳定性、估值均值回归、TVL 增长、收入质量） | 与 BDSM 现有四信号同源 | 数据依赖强 |
| Coin Metrics | NVT、已实现市值、自由流通调整 | 平滑与口径调整 | L1 专用 |
| Glassnode | MVRV、NUPL、Puell | 周期位置 | 仅 BTC/ETH 类 |
| Messari | 估值倍数 + 赛道对比 | 赛道内比较 | 方法披露不一 |
| DeFi vs TradFi 论文（arXiv 2210.16846） | 用 multiples + DCF 对 DeFi 估值，和 TradFi 对比 | 口径对齐、可比公司 | 样本小、幸存者偏差 |

**共同教训**：

1. 分子分母必须同一索取权人；用全部 fees 会系统性低估 P/F 的分母、放大估值。
2. 单点 30d fees 周期噪声大，需 90d 中位数/年化平滑。
3. L1 与协议不能用同一倍数；跨赛道不可直接比。
4. 数据覆盖决定方法可用性，缺数据必须显式降级。

---

## 3. 缺失数据处理

| 方法 | 说明 | 适用 | 风险 |
|---|---|---|---|
| 横截面同业中位数 | 用同类已覆盖标的补 | 成员 ≥5 | 同业异质时偏差 |
| 时序插补 | 用自身历史/趋势 | 短期缺失 | 结构断点失效 |
| 时序 + 横截面联合插补 | 利用面板结构（AEA 2023） | 财务面板 | 实现复杂 |
| 贝叶斯收缩 | 向类内中位数收缩 | 小样本 | 收缩过强 → 无信息 |
| 回归/因子代理 | 用基本面/市场因子预测 | 有共同因子 | 伪相关 |
| 多重插补 | 生成多个补全样本 | 统计推断 | 计算成本 |

**我们的选择**：同类相关性 top-k + 收缩 + provenance；不做跨类；补维值不单独触发交易。与 AEA 2023 的结论一致：不能只用横截面均值或沿用上期。

---

## 4. 宏观周期定位

| 证据 | 结论 | 对我们的含义 |
|---|---|---|
| Merrill Lynch (2004)，美国 1973–2004 | 衰退债券、复苏股票、过热商品、滞胀现金依次占优 | 象限有配置含义，但样本仅美国 30 年 |
| 中国改良投资时钟研究 | 中国节奏与收益率不同，需本地化 | 不能直接套美国参数 |
| 实证批评 | 象限切换滞后、滞胀样本少 | 象限置信度分级，只做乘数 |
| 实际利率/美元与黄金 | 负相关，是周期锚 | 贵金属估值必须含实际利率 |
| 商品曲线与库存 | 低库存→backwardation→正 carry | 商品估值必须含曲线/库存 |

**结论**：美林时钟作为「低置信度先验」进入宏观乘数；同时用实际利率、美元、曲线/库存等硬变量校准，避免单靠象限。

---

## 5. 方法与本方案的映射（采纳 / 改造 / 拒绝）

| 传统做法 | 决定 | 在本方案中的落点 |
|---|---|---|
| 横截面回归倍数 | **采纳** | L2 新增 `residual_multiple`：类内回归后取残差分位 |
| 调和均值 + 中位数 | **采纳** | L1 `class_center` 用两者平均 |
| 数据驱动 peer group | **改造采纳** | 行业 + 规模 + 增长/利润率 + 收益相关性；无文本数据 |
| 质量门控（ROIC/WACC、毛利率稳定性） | **采纳** | L2 `quality` 方法；低估但质量差 → 降权/拦截 |
| 反推 DCF / implied growth | **诊断采纳** | `implied_growth` 只做诊断，不进合成分 |
| 周期正常化（mid-cycle） | **采纳** | 商品/周期股用中周期盈利；加密 fees 用 90d 中位数 |
| token holder revenue 口径 | **采纳** | `token_holder_revenue = fees × value_capture_ratio` |
| justified P/B、RI | **改造采纳** | 银行/金融股用 P/B-ROE；加密不套用 |
| DCF 逐标的建模 | **拒绝** | 数据与假设不足，只借贴现率/增长锚 |
| 跨类倍数直接比较 | **拒绝** | 违反量纲与索取权一致性 |
| 美林时钟硬规则 | **拒绝** | 只做低置信度乘数 |
| 跨类相关性补维 | **拒绝** | 违反 2026-12-05 硬约束 |
| 单点 30d fees | **改造** | 90d 中位数 + 年化，降低周期噪声 |

---

## 6. 对 Spec 的 9 项修订（v0.2）

| # | 修订 | 影响的 Spec 章节 |
|---|---|---|
| R1 | 宏观乘数从「手填象限表」升级为「贴现率 + 增长」锚：`M_fair = f(g, r_f + ERP + class_premium)`，象限只调先验 | §2.3、§4 |
| R2 | 新增 `residual_multiple`：类内横截面回归残差分位，样本 ≥8 才启用 | §4、§5 |
| R3 | `class_center` 用「中位数 + 调和均值」平均，抗右偏 | §2.1 |
| R4 | 新增 `quality` 方法（ROIC-WACC、毛利率稳定性、协议价值捕获率），低估但质量差 → 降权 | §4、§6 |
| R5 | 新增 `implied_growth` 诊断（反推 DCF），只展示不进合成分 | §4、§5 |
| R6 | 周期正常化：商品用中周期盈利、加密 fees 用 90d 中位数 | §4 |
| R7 | `mc_fees` 改为 `token_holder_revenue` 口径，避免分子分母不一致 | §4 |
| R8 | 所有合成分输出区间（bootstrap 或置信带），禁止点估计承诺 | §5 |
| R9 | 美林象限置信度折扣 + 实际利率/美元/曲线硬变量校准 | §2.3、§8 |

---

## 7. 参考文献

1. Damodaran, A. *Relative Valuation*（NYU Stern）— 倍数标准化、可比公司、风险/增长/现金流控制。https://www.stern.nyu.edu/~adamodar/pdfiles/papers/multiples.pdf
2. Damodaran, A. *Valuation Packet*（2026 更新）— 贴现率、CAPM、增长与价值驱动。https://pages.stern.nyu.edu/~adamodar/pdfiles/eqnotes/valpacket1spr26.pdf
3. Damodaran, A. *Valuing Financial Service Firms* — justified P/B 与 ROE。https://www.stern.nyu.edu/~adamodar/pdfiles/inv2Esol/ch21sol.pdf
4. CFA Institute, *Market-Based Valuation: Price and Enterprise Value Multiples* — 横截面回归预测 P/E、可比公司法。https://www.cfainstitute.org/insights/professional-learning/refresher-readings/2024/market-based-valuation-price-enterprise-value-multiples
5. CFA Institute, *Residual Income Valuation* — 剩余收益模型。https://www.cfainstitute.org/membership/professional-development/refresher-readings/residual-income-valuation
6. Baker & Ruback (1999); Liu, Nissim & Thomas (2001); Schreiner (2007) — 调和均值/中位数在倍数估值中的准确性（经 Lund 论文综述）。https://lup.lub.lu.se/luur/download?fileOId=8877532&func=downloadFile&recordOId=8877531
7. Geertsema, P. et al. (2023), *Relative Valuation with Machine Learning*, Journal of Accounting Research — 数据驱动 peer group。https://onlinelibrary.wiley.com/doi/full/10.1111/1475-679X.12464
8. AEA 2023, *Missing Financial Data* — 时序 + 横截面联合插补。https://ftp.aeaweb.org/conference/2023/program/paper/es4az7ks
9. Xu, T. et al. (2022), *DeFi versus TradFi: Valuation Using Multiples and Discounted Cash Flows* — Token Terminal 口径、P/F。https://arxiv.org/pdf/2210.16846.pdf
10. Spark, *On-Chain Bitcoin Valuation: Realized Cap, MVRV, and Beyond* — NVT 噪声与平滑。https://www.spark.money/research/bitcoin-onchain-valuation-realized-cap-models
11. IMF (2010), *How Commodity Price Curves and Inventories React to a Short-Run Scarcity Shock* — 曲线斜率与库存。https://www.elibrary.imf.org/downloadpdf/view/journals/001/2010/222/001.2010.issue-222-en.pdf
12. WisdomTree, *Commodity Investing 3.0* — Theory of Storage、carry、库存信号。https://www.wisdomtree.eu/-/media/eu-media-files/other-documents/research/whitepapers/commodity-investing-3-0-the-rise-of-factor-and-curve-aware-strategies.pdf
13. J.P. Morgan, *Is It a Golden Era for Gold?* — 实际利率与黄金反向关系。https://www.jpmorgan.com/insights/markets-and-economy/markets/golden-era-for-gold
14. Fidelity International, *The role of gold as a safe haven* — 实际利率与美元是周期锚。https://www.fidelityinternational.com/static/master/media/pdf/articles/fidelity-gmi-the-role-of-gold-as-a-safe-haven-fragmenting-world.pdf
15. Merrill Lynch (2004), *The Investment Clock* — 四象限资产轮动原始实证。https://ks3-cn-beijing.ksyun.com/attachment/114caaf9991619a15e81a0a4b590837f
16. *The Feasibility Study of Merrill Lynch Investment Clock Theory in China's Asset Allocation* — 本地化差异。https://webofproceedings.org/proceedings_series/ESSP/ASSAH%202021/DAS25146.pdf
17. Kogan et al., *Economics of Proof-of-Stake Payment Systems* — PoS 现金流估值框架。https://fetch.econ.cam.ac.uk/papers/main_3_25_2020-Kogan.pdf
18. *A Discounted Cash Flow Model for Ethereum*（2024）— 链上费用与 DCF 口径。https://thebitleaf.com/wp-content/uploads/2024/09/a-discounted-cash-flow-model-for-ethereum-september-2024.pdf
19. Investopedia, *Reverse-Engineering DCF* — 隐含增长/预期诊断。https://www.investopedia.com/articles/fundamental-analysis/09/reverse-discount-cash-flow.asp
