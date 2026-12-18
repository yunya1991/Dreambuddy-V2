# 前瞻情景估值的理论依据与评审边界

本参考只沉淀可复用方法，不为 BTC、ETH、SOL 或其他具体资产提供目标价。用户提供的 2026-12-18 行情和链上数据未在本轮逐项核验，不能作为长期默认参数。

## 1. 传统估值经验

### 1.1 情景分析不是三个随意目标价

Damodaran 将最佳/最可能/最差情景视为概率估值的简化形式，并强调输出各情景结果，而不是只用一个预期值掩盖不确定性。决策树适用于离散、可分阶段决策的风险；模拟适用于能明确建模输入分布及相关性的场合。三者都要求输入有经济依据，不能用宽泛区间代替分析。

来源：

- NYU Stern, [Probabilistic Valuation: Scenario Analysis, Decision Trees and Simulations](https://pages.stern.nyu.edu/~adamodar/pdfiles/DSV2/Ch3.pdf)

落地要求：每个情景必须有一致的宏观、经营、供应和估值路径；保留情景分布和驱动因素，不只保留加权目标价。

### 1.2 周期资产先正常化，再讨论偏离

Damodaran 对周期和商品公司的核心建议是：试图精确预测下一轮周期往往危险，应先把盈利和现金流跨周期正常化，再处理当前周期位置。McKinsey 的周期估值方法同样强调正常周期情景、过去周期的长期趋势，以及具有经济逻辑的其他情景和概率。

来源：

- Damodaran, [Ups and Downs: Valuing Cyclical and Commodity Companies](https://www.stern.nyu.edu/~adamodar/pdfiles/papers/commodity.pdf)
- McKinsey, [How to value cyclical companies](https://www.mckinsey.com/capabilities/strategy-and-corporate-finance/our-insights/how-to-value-cyclical-companies)

落地要求：手续费、DEX 成交量、TVL、稳定币活动和利润率不能在景气顶部直接年化。必须保留当期值、正常化窗口和正常化失效条件。

### 1.3 概率主观且敏感，必须展示敏感性

McKinsey 对高增长科技公司的研究明确指出，情景概率不可观察且高度主观；悲观情景概率变化可能显著改变估值。另一份风险溢价研究建议用多情景现金流并以未调整资本成本估值后加权，避免在现金流和折现率中重复计入同一风险。

来源：

- McKinsey, [Valuing high-tech companies](https://www.mckinsey.com/capabilities/strategy-and-corporate-finance/our-insights/valuing-high-tech-companies)
- McKinsey, [Avoiding a risk premium that unnecessarily kills your project](https://www.mckinsey.com/~/media/McKinsey/Business%20Functions/Strategy%20and%20Corporate%20Finance/Our%20Insights/Avoiding%20a%20risk%20premium%20that%20unnecessarily%20kills%20your%20project/Avoiding%20a%20risk%20premium%20that%20unnecessarily%20kills%20your%20project.pdf)

落地要求：不得把 30/50/20 当成行业标准；必须做概率和关键假设敏感性，并说明风险是否已反映在情景现金流、目标倍数或折现率中。

### 1.4 倍数必须在增长、风险和盈利能力之后比较

传统相对估值并不是“同赛道就能给相同倍数”。倍数差异需要由增长、利润率、风险和资本回报解释。BDSM 已有横截面残差、质量门控和类内中心，应继续用于“当前贵不贵”，不能被远期目标市值替代。

项目内已有更完整的传统金融调研：

- `docs/superpowers/specs/2026-12-13-traditional-finance-valuation-research.md`

## 2. 加密资产的特殊修正

### 2.1 费用、协议收入和代币持有者收入不是同一口径

Grayscale 在 2026-10 的研究中区分了费用、供应方成本、协议收益、代币分配和新增发行，并给出 Tokenholder Yield 与 Adjusted Earnings Yield 的口径：

- Tokenholder Yield =（质押奖励 + 回购 − 发行）/ 流通市值；
- Adjusted Earnings Yield = 总收益 / 流通市值 − 流通供应通胀。

来源：

- Grayscale Research, [Bringing Rigor to Crypto Asset Valuations](https://www.grayscale.com/the-stack/bringing-rigor-to-crypto-asset-valuations)

落地要求：P/F 的分子必须与最终归属于代币持有者的现金流或回购口径一致；质押名义奖励必须与通胀、解锁和验证成本一起呈现。上述公式是研究口径，不应不经数据核验直接成为 BDSM 生产公式。

### 2.2 货币数量方程不能机械使用

交换方程 `MV=PQ` 可以作为货币需求的组织框架，但速度 `V` 是均衡结果，会随支付技术、投机需求、质押和结算方式变化。Kogan 等的 PoS 定价模型还表明，交易需求、验证/质押需求、费用、新增代币和持有回报应联合决定代币价值，不能把交易量直接当成代币收入。

来源：

- Kogan et al., [Economics of Proof-of-Stake Payment Systems](https://files.econ.cam.ac.uk/conf/fetch/papers/main_3_25_2020-Kogan.pdf)
- [Improving the Equation of Exchange for Cryptoasset Valuation Using Empirical Data](https://arxiv.org/pdf/2403.04914)

落地要求：使用 `M=PQ/V` 时必须分别解释实际经济活动、价格水平、速度和可流通供应量；不得把高 TPS、高 DEX 成交量或低 TVL 直接映射为目标市值。

### 2.3 流通量、总供应量和 FDV 不可混用

当前价格乘流通量得到流通市值；完全稀释估值使用假定全部解锁后的供应。未来目标价也必须说明使用哪一种供应口径。解锁、团队/投资人份额、基金会金库、销毁和质押锁定可能显著改变实际可流通量。

现有仓库的 CoinGecko 采集器已包含 `circulating_supply`、`total_supply`、`max_supply` 字段，但“采集过字段”不等于“具备可用于 PIT 回测的完整历史与解锁数据”。实施 SPEC 前仍需核查 DAL 实际覆盖、时间戳和修订历史。

## 3. 概率预测与风险评分

### 3.1 校准和锐度要分别评估

Gneiting、Balabdaoui 和 Raftery 提出概率预测的目标是在校准前提下最大化锐度；可靠性图、Brier 分数等用于诊断不同方面。严格适当评分规则鼓励预测者报告真实信念，但单次或少量结果不能证明校准。

来源：

- Gneiting, Balabdaoui & Raftery (2007), [Probabilistic Forecasts, Calibration and Sharpness](https://academic.oup.com/jrsssb/article/69/2/243/7109375)
- [Evaluating Probabilistic Classifiers: The Triptych](https://arxiv.org/pdf/2301.10803.pdf)

落地要求：固定预测事件、 horizon、概率和结果判定；积累样本后计算 Brier/RPS、可靠性和相对 climatology 基准。未达到样本要求时只能标记 `uncalibrated`。

### 3.2 压力损失、VaR 和 ES 是不同概念

巴塞尔市场风险框架中的预期短缺（ES）使用 97.5% 单尾置信水平，并考虑流动性期限；它是在明确模型、样本和期限下的风险度量。三个主观情景的熊市端点损失不能冒充 ES，概率加权收益除以该端点损失也不是 Sharpe。

来源：

- Basel Committee, [Minimum capital requirements for market risk](https://www.bis.org/bcbs/publ/d352.pdf)
- Basel Framework, [Calculation of RWA for market risk MAR33](https://www.bis.org/committees/bcbs/basel-framework/81333/chapter-no-footnotes.pdf)

落地要求：保留压力端点损失、条件情景损失、亏损情景概率和敏感性；只有在数据和模型足够时才另算 VaR/ES、波动率、最大回撤和 Sharpe/Sortino。

## 4. 对 GPT 2027 BTC/ETH/SOL 报告的最终方法判定

可复用：统一市值—供应—价格链、显式稀释、三情景、横截面比较、跟踪指标。

必须修正：

1. 目标市值缺少从正常化基本面到估值倍数的可复算方程；
2. TVL、DEX、RWA、稳定币与代币现金流之间的联系未量化；
3. 30/50/20 概率未校准且缺少共同宏观路径与敏感性；
4. 风险收益比分母只取熊市端点，不能称为 Sharpe 或独立排名依据；
5. 供应、质押收益、解锁、成本、税费和情景间相关性处理不足；
6. 技术路线未转化为激活概率、采用率、费用或风险折价；
7. 缺少事前预注册、到期结果判定和概率评分。

因此，该报告可作为“主观情景假设样例”，不能作为已验证估值模型或 BDSM 交易依据。

## 5. 与 BDSM 的理论分工

- 当前相对估值：历史分位、peer、残差、质量、数据新鲜度和证据置信度；
- 前瞻情景估值：正常化基本面、未来供应、条件目标市值、概率、回报和尾部风险；
- 风险/组合层：相关性、波动率、流动性、最大回撤、仓位和共同因子暴露；
- 决策层：只有在前瞻模型通过预注册和增量价值检验后，才可作为额外证据，不直接接管交易。

这三层不可相互替代。低历史估值分位不保证未来回报，高前瞻目标价也不证明当前相对估值便宜。
