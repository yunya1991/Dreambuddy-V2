# RESEARCH — 事件作用域分层与权重（v0.1）

> **日期**：2026-12-02 | **状态**：设计口径已落地（shadow，未入 M1）
> **关联**：[TECHNICAL_DESIGN.md](./TECHNICAL_DESIGN.md) §7.7、[event_scope_tier.py](../event_driven/event_scope_tier.py)

## 1. 用户框架（逐条保留原意）

| 用户层级 | 典型事件 | 影响半径 | 先验权重 |
|---|---|---|---|
| 宏观全局性 | 美联储加息/降息、CPI 等衍生数据 | 全球资产 | 0.85 |
| 地缘/系统性（最高） | 地缘战争、中美博弈、中美宏观政策、系统性救市 | 跨资产、跨市场 | 1.00 |
| 宏观局部 | 加密行业政策、AI、存储、USDT 供应量、单市场救市 | 单一赛道/单一市场 | 0.65 |
| 微观局部 | BTC 现货 ETF 资金流、巨鲸、持仓变化 | 单资产资金面 | 0.45 |
| 个别项目/公司 | 财报、并购、回购、产品发布 | 单一标的 | 0.25 |
| 新闻评价/预测 | 分析师、创始人、交易员谈话 | 无实质价格影响 | 0.00 |

**消歧（用户示例“韩国救市”同时出现在最高与宏观局部）**：
判据是“是否跨资产系统性”，不是“是否出现‘救市’二字”。
- 跨资产、跨市场的系统性事件（银行挤兑、主权债务、全球流动性危机）→ 1.00；
- 单一国家、单一市场的稳定措施（韩国救市、单一交易所救助）→ 0.65。

## 2. 传统金融分类与证据

### 2.1 宏观全局：货币政策与宏观数据
- 事件研究法（MacKinlay, 1997）以“事件窗异常收益”度量宏观公告冲击；货币政策意外（Kuttner, 2001）通过利率期货剥离预期后仍有显著资产价格反应。
- 因此美联储决议、CPI/NFP/PPI 等属于**全球贴现率/风险溢价**冲击，权重仅次于系统性事件。
- 29 映射：`monetary_policy`、`macro_data`、全国级 `fiscal_policy`。

### 2.2 地缘/系统性：最高影响半径
- Caldara & Iacoviello 的 GPR 指数以报纸中地缘风险词频构造，战争、冲突、制裁升级会显著抬升全球风险溢价并压低股价（[GPR Index](https://www.matteoiacoviello.com/gpr.htm)、[Fed FEDS Note 2026](https://www.federalreserve.gov/econres/notes/feds-notes/how-u-s-bank-stock-prices-respond-to-geopolitical-risk-20260602.html)）。
- IMF《Global Financial Stability Report 2025》把 GPR 超过均值 2 个标准差的 event 定义为 major GPR events，并观察到跨资产同步反应（[IMF GFSR 2025](https://www.elibrary.imf.org/display/book/9798229003261/CH002.xml)）。
- 29 映射：`geopolitical_conflict`、全球性 `trade_policy`、全面 `sanctions`、系统性 `financial_stability`、紧急货币政策。

### 2.3 宏观局部：赛道政策
- 行业政策、监管框架、单一赛道供需冲击只改变该赛道的现金流/贴现率，外溢有限；GICS 行业分类与行业事件研究均以“行业内异常收益”为口径。
- 29 映射：`crypto_specific`、`regulation_enforcement`（行业级）、`policy_support/tightening`、地方级 `fiscal_policy`、单市场 `financial_stability`。

### 2.4 微观局部：资金流
- ETF 资金流与价格**同期相关**，但公开资金流数据对后续收益的增量预测力存在争议：有研究发现控制过去收益后不显著（[Concordia 2025](https://spectrum.library.concordia.ca/id/eprint/997714/)），也有研究确认长期协整关系（[Ledger 2025](https://www.ledgerjournal.org/ojs/ledger/article/download/393/331)）。
- 结论：资金流是**确认/放大**变量，不是独立的高权重驱动，故置于宏观局部下一档（0.45）。
- 29 映射：ETF 申赎、巨鲸、稳定币供应、持仓变化（标题关键词识别）。

### 2.5 个别项目/公司
- 财报后漂移（PEAD）、并购套利、回购/分红属于**标的特异性**事件，影响半径限于单一公司/代币。
- 29 映射：`earnings`、`capital_action`、`product_tech`。

### 2.6 新闻评价/预测
- 分析师推荐与媒体情绪的独立预测力弱，且更多表现为**过度反应后的反转**（[Cremers et al., JAR 2021](https://onlinelibrary.wiley.com/doi/10.1111/1475-679X.12352)；[EFM 2026](https://onlinelibrary.wiley.com/doi/10.1111/eufm.70025?af=R) 未发现媒体 hype 导致系统性过度反应）。
- 结论：只作为**市场情绪评分特征**，方向权重 0；不进入门禁的强度/方向。
- 29 映射：分析师/策略师/交易员/创始人谈话、观点/预测/点评类标题。

## 3. 事件类型 × 数据矩阵

| tier | 名称 | 典型 canonical 类型 | 关键数据 | 权重 | 特征角色 |
|---|---|---|---|---|---|
| 5 | systemic_geopolitical | geopolitical_conflict、全球 trade_policy、全面 sanctions、系统性 financial_stability、紧急 monetary_policy | GPR、油价、VIX、跨资产相关性 | 1.00 | 方向 + 强度 + 可 veto |
| 4 | macro_global | monetary_policy、macro_data、全国 fiscal_policy | FedWatch、CPI/NFP/PPI actual/forecast/surprise、DGS10 | 0.85 | 方向 + 强度 + 可 veto |
| 3 | sector_macro | crypto_specific、regulation_enforcement（行业）、policy_support/tightening、地方 fiscal、单市场 stability | 赛道政策文本、USDT 供应、行业指数 | 0.65 | 方向 + 赛道强度 |
| 2 | micro_flow | ETF 申赎、巨鲸、持仓变化、稳定币供应 | ETF flow、链上大额转账、持仓 | 0.45 | 确认/放大，不单独 veto |
| 1 | idiosyncratic | earnings、capital_action、product_tech | 财报、并购、产品发布 | 0.25 | 仅标的级 |
| 0 | sentiment_only | 分析师/创始人/交易员谈话、观点/预测 | 情绪分、来源数 | 0.00 | 只进情绪评分，方向权重 0 |

## 4. 特征与验证口径

- 特征（append-only）：`event_scope_tier`（tier/5）、`event_scope_weight`、`event_scope_sentiment_only`、`event_scope_effective_strength`（= weight × importance/100）。
- 缺失/未知类型 → 中性值 0；情绪档是**已分类**的 0 权重，不混同于 unknown。
- 预注册门禁（2026-12-02）：可分类覆盖率 ≥90%、至少 2 个层级各占 ≥10% 行、4 扩张窗 ≥3 窗改善且平均改善 >0；通过仅代表可进候选，仍需 veto 经济验收。
- 当前 365d 样本由 `MACRO_EVENT_TYPES` 过滤，仅含 4 个宏观类型；赛道/资金流/公司/情绪样本占比 <1%。**在扩大样本作用域前，不能宣称后四层已被验证**。

## 5. 参考来源

- [Caldara & Iacoviello — Geopolitical Risk Index](https://www.matteoiacoviello.com/gpr.htm)
- [Fed FEDS Note — How U.S. Bank Stock Prices Respond to Geopolitical Risk (2026)](https://www.federalreserve.gov/econres/notes/feds-notes/how-u-s-bank-stock-prices-respond-to-geopolitical-risk-20260602.html)
- [IMF GFSR 2025 — Geopolitical Risks: Implications for Asset Prices and Financial Stability](https://www.elibrary.imf.org/display/book/9798229003261/CH002.xml)
- [Concordia 2025 — The Impact of Bitcoin ETF Flows on Price Dynamics](https://spectrum.library.concordia.ca/id/eprint/997714/)
- [Ledger 2025 — From Flows to Value: Cointegration Between Bitcoin Spot ETF Assets and Bitcoin Price](https://www.ledgerjournal.org/ojs/ledger/article/download/393/331)
- [Cremers et al. 2021 — Analyst Recommendations and Mispricing (JAR)](https://onlinelibrary.wiley.com/doi/10.1111/1475-679X.12352)
- [Jacobs et al. 2026 — Media Sentiment and Price Run-Ups (EFM)](https://onlinelibrary.wiley.com/doi/10.1111/eufm.70025?af=R)
- [MarketClutch — A Taxonomy of Market Catalysts](https://marketclutch.com/the-catalyst-engine-a-master-class-in-event-driven-algorithmic-trading/)
- [Trade the Event — Corporate Events Detection for News-Based Event-Driven Trading (arXiv)](https://arxiv.org/pdf/2105.12825.pdf)
