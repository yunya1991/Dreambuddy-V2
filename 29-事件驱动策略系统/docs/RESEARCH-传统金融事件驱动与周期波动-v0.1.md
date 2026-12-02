# RESEARCH — 传统金融事件驱动、周期与波动联动（v0.1）

> 日期：2026-11-30　用途：为 `SPEC-29二层门禁与新闻驱动-v0.1.md` 的传统金融对齐评估提供依据
> 范围：事件驱动交易逻辑、政策底/市场底实证、周期相位、单一波动与市场联动、对 29 架构的评估
> 结论口径：本文件只做研究判断，不改变 SPEC 已确认的 D1–D12；改造项进入 SPEC §9/§12。

---

## 1. 结论摘要

1. **架构方向合理但不完整**：现有 J1–J4 覆盖了"事件 → 方向 → 统计证据 → 风控门禁"，接近传统事件驱动 + 风险覆盖层的主干，评级 **7/10**。
2. 缺失的三块传统金融核心：**事件在周期中的位置（regime）**、**事件的预期差/可信度/承接能力（surprise/credibility/capacity）**、**波动与联动结构（vol/correlation/dispersion）**。
3. 当前 `event_asset_matrix` 是**静态 sign 矩阵**，同一事件在不同周期相位方向可相反；必须升级为 `event_type × regime × asset_class`。
4. "政策底 ≠ 市场底"有稳定实证：A 股七轮复盘，政策底到市场底最短 28、最长 134 个交易日，**中位数约 58 个交易日**，多数落在 1.5–3 个月。把政策事件直接当"市场底"会系统性高估持续性。
5. 政策救市通常**压指数波动、抬风格离散**；IV 上升代表分歧扩大而非风险解除；单一标的高波动不等于市场联动，指数级事件应按 beta/相关性传导。
6. 存在**同一新闻三重计权**风险：矩阵先验、23 R 向量反射性（经回写）、29 宏观轨 news 维。传统做法要求 single source of truth，必须只计一次。

---

## 2. 传统金融的事件驱动逻辑

### 2.1 策略分类与收益来源

AIMA 将事件驱动对冲基金分为五类：并购套利、困境证券、特殊情境、激进投资、多策略事件驱动。共同点是**由特定 catalyst 而非大盘驱动价格**，收益来自：

```
catalyst（催化剂）× 错误定价 × 强制流（forced flow）
```

对应到政策事件，需要回答四个问题：

| 维度 | 传统问法 | 29 当前标签 | 影响 |
|---|---|---|---|
| surprise | 实际 vs 市场预期 | ❌ 只有 importance | 决定首日反应与后续漂移/反转 |
| credibility | 首次/重复/制度化 | ❌ 无 actor/可信度 | 决定反弹能否延续 |
| capacity | 资金量、持续时间、后续工具 | ❌ 无承接能力字段 | 决定"政策底"能否变成"市场底" |
| positioning | 谁在卖、谁被逼平仓 | ❌ 无持仓/拥挤度 | 决定二次探底深度与平仓冲击 |

### 2.2 学术证据

- **事件研究（CAR）** 是标准验证工具：估计窗 → 事件窗 → 异常收益 → 横截面聚合（MacKinlay, 1997）。
- **盈余公告后漂移（PEAD）**：盈余惊喜后价格在数周内继续同向漂移，说明事件后存在可交易的时间价值。
- **宏观公告日溢价**：Savor & Wilson (2013) 及后续更新发现，权益风险溢价很大比例集中在宏观公告日。
- **新闻情绪**：Tetlock (2007) 发现高媒体悲观先压制价格、随后**反转**；负面词汇对盈利与收益有短期预测力（Tetlock et al., 2008）。
- **技术分析**：Park & Irwin (2007) 综述 95 项现代研究，56 项正结果、20 项负结果、19 项混合；正结果多集中在较早样本期，规则在后期常失效。技术指标更适合做**时机/确认/波动状态**，不宜作为主要方向票。

### 2.3 对 29 的含义

1. "新闻不单独构成方向票 + 脉冲衰减"与文献一致；
2. 但仅有 0.75/0.55 滞回不够，必须建模**持有期、漂移与反转**；
3. 事件强度应拆成 `surprise × credibility × capacity`，而不是单一 importance；
4. 门禁的平仓动作要考虑**持仓拥挤度与流动性**，否则会在最差时点集中平仓。

---

## 3. 政策底 → 市场底：实证与纠偏

### 3.1 时间间隔

| 轮次 | 政策底 | 市场底 | 间隔 |
|---|---|---|---|
| 2008 | 2008-09（汇金增持） | 2008-10（1664 点） | 约 28 个交易日 / 40 天 |
| 2012 | 2012-09 | 2012-12（1949 点） | 约 84 个交易日 |
| 2015 | 2015-07-09（3373 点） | 2015-08-26（2850 点） | 约 44 个交易日 / 1.5 个月 |
| 2018 | 2018-10 | 2019-01 | 约 2.5 个月 |

七轮复盘：最短 28、最长 134 个交易日，**中位数约 58 个交易日**。另有研究给出"政策底领先市场底 1.5–3 个月"，与上述区间一致。

### 3.2 关键纠偏

千问框架中"2015 年救市后直至 2016 年初熔断探至 2638 点才确认市场底，滞后约 6 个月"混淆了两个底：

- **第一次市场底**：2015-08-26，2850 点，距 2015-07-09 约 1.5 个月；
- **二次探底**：2016-01 熔断后 2638 点，属于杠杆出清后的第二只脚，不是"政策底→市场底"的首次间隔。

因此三种模式不是并列分类，而是**同一状态机的三条路径**：政策底后先反弹，随后由"杠杆是否出清、估值分位、工具是否制度化"决定走二次探底、磨底修复还是直接修复。

### 3.3 三底顺序

| 轮次 | 政策底 | 市场底 | 盈利底 |
|---|---|---|---|
| 2008 | 2008-09 | 2008-10 | 2009-03 |
| 2015 | 2015-07 | 2015-08 | 2016 |

盈利底最晚，意味着政策救市后指数可能先反弹、再因盈利下修二次探底。门禁若只按"政策方向"持有，会忽略中期路径风险。

---

## 4. 周期交易逻辑

### 4.1 美林时钟与商业周期

- 美林时钟用**增长 × 通胀**四象限划分复苏/过热/滞胀/衰退，对应股票/商品/现金/债券轮动；1973–2004 美国数据与 2001–2020 中国市场均被验证有解释力。
- Fidelity 的商业周期五阶段（early / mid / late / recession / recovery）强调：**信用条件、库存、盈利修正**决定板块领涨；衰退期必需消费、公用事业、医疗相对抗跌，早周期则金融、工业、可选消费占优。

### 4.2 对矩阵的要求

同一事件在不同相位方向可相反：

| 事件 | 衰退/流动性危机 | 复苏/宽松 |
|---|---|---|
| 降息 | 衰退式降息 → 股跌、黄金涨 | 预防式降息 → 股涨、美元跌 |
| 战争/地缘 | 流动性危机中连黄金也被抛售换美元 | 避险 → 黄金、能源涨 |
| 财政扩张 | 债务上限约束 → 债券跌 | 基建/国防受益 → 股涨 |

因此矩阵至少要有 **risk_on / risk_off × easing / tightening** 两维条件；完整版用增长/通胀/流动性/信用四相位。

---

## 5. 单一波动 vs 市场联动

### 5.1 相关性上升不必然是 contagion

Forbes & Rigobon 的核心结论：危机期相关性上升，很大一部分是**异方差偏误**（volatility 上升导致条件相关被高估）；调整后，真实 contagion 比表面少，多数冲击通过常态联动传导。

### 5.2 政策救市的波动结构

- 买宽基 ETF / 提供流动性 → **压指数波动**；
- 资金从高股息切向半导体、算力 → **抬风格离散度（dispersion）**；
- IV 40→42 表示**分歧扩大**，不是风险解除；IV 与 RV 的差（方差风险溢价 VRP）才是判断"情绪修复是否过度"的指标；
- 单一标的高波动 ≠ 市场联动；个股事件不外溢的规则正确，但指数级政策事件必须按 beta/相关性传导，不能简单"广播到所有桶"。

### 5.3 对门禁的要求

门禁当前只知道"该不该拦"，不知道"现在是不是高波动、平仓会不会砸在流动性最差的时候"。需要增加：

- `vol_state`：IV、RV、VRP、VIX 分位；
- `linkage`：条件相关、beta、breadth、dispersion；
- 平仓节奏：高波动时**分批/限额**，而不是一次性全平。

---

## 6. 对 29 架构的评估

| 层 | 我们的设计 | 传统做法 | 评价 |
|---|---|---|---|
| J1 事件→资产 | 12 类 × 12 桶静态 sign | 事件 × regime × actor，按 beta 传导 | ◐ 骨架对，缺 regime/actor/capacity |
| J2 统计证据 | 54-L1 CAR/分位/条件收益 | 事件研究 + PIT + 多重检验 | ✅ 方向正确，补 PIT 与检验校正 |
| J3 技术指标 | 23 R 向量、10 指标、40 周期 | 技术分析多做时机/确认/波动状态 | ⚠ 角色未定义；固定 0.4/0.4/0.2 未校准 |
| J4 门禁 | 29 VetoState、只拦开仓 | pre-trade risk + kill switch | ✅ 合规定位对，缺 override/分级/冷却期 |

### 6.1 五个具体缺口

1. **静态矩阵**：无 regime 条件，战争/降息在不同相位会给出错误 sign。
2. **标签缺字段**：无 actor/surprise/credibility/capacity/positioning，无法区分"首次制度化"与"重复喊话"。
3. **无波动/联动状态**：无法判断平仓时点与节奏，也无法解释"指数稳、个股崩"。
4. **三重计权**：新闻同时进入矩阵先验、23 R 反射性、29 宏观 news 维，强度被放大。
5. **A 股桶缺失**：40 的 10 类中没有独立 A 股/科创50 桶（`apac_index` 主要为日经），11-27 这类事件在当前矩阵中无法正确表达。
6. **固定权重**：0.4/0.4/0.2 缺乏校准；预测组合文献建议用滚动最优权重/收缩（Bates–Granger、Timmermann）。

---

## 7. 改造清单

### P0（表达力）

| # | 改造 | 落点 |
|---|---|---|
| 1 | 新增 `cn_equity`（科创50/创业板/沪深300） | `40/asset_classes.py` + 矩阵 12 桶 |
| 2 | 新增 canonical `policy_support` / `policy_tightening` | `event_asset_matrix.py` |
| 3 | 事件标签增加 `actor / surprise / credibility / capacity` | `news_event_source.py` + 39 输出 |
| 4 | 明确新闻 single counting：只进矩阵先验，23/29 消费其输出 | `news_writeback.py` + SPEC §5.1 |
| 5 | 政策底→市场底冷却期与 re-entry 规则 | `event_gate_runner.py` |

### P1（节奏与校准）

| # | 改造 | 落点 |
|---|---|---|
| 6 | 矩阵加 regime 维度（risk_on/off × easing/tightening） | `event_asset_matrix.py` |
| 7 | 技术指标改为 timing/vol gate，不参与方向权重 | 融合层 |
| 8 | 0.4/0.4/0.2 降为先验，滚动 stacking/BMA + shrinkage | `stat_baseline` / M1 |
| 9 | 评估改 purged walk-forward + 成本敏感 | `model_trainer` / 回放 |

### P2（联动）

| # | 改造 | 落点 |
|---|---|---|
| 10 | 证据包加入 IV/RV/VRP、条件相关、breadth/dispersion | `event_evidence_pack.py` |
| 11 | 高波动下平仓分批/限额，与 vol_state 联动 | `event_gate_runner.py` / 22 |

---

## 8. 参考来源

- [Event Studies in Economics and Finance（MacKinlay, 1997）](https://moodle.bgu.ac.il/moodle/pluginfile.php/2099731/mod_resource/content/1/1997%20MacKinlay.pdf)
- [Giving Content to Investor Sentiment（Tetlock, 2007）](http://www.columbia.edu/~pt2238/papers/Tetlock_Media_Sentiment_JF.pdf)
- [More Than Words（Tetlock et al.）](http://www.columbia.edu/~pt2238/papers/TSM_More_Than_Words_02_07.pdf)
- [What Do We Know About the Profitability of Technical Analysis?（Park & Irwin, 2007）](https://onlinelibrary.wiley.com/doi/10.1111/j.1467-6419.2007.00519.x)
- [国家队历次进场后，A股怎么走？（央视网）](https://finance.cctv.cn/2026/07/21/ARTI85WWmpukVVwhtW3QDlf3260721.shtml)
- [“政策底”后“市场底”不远了（新浪财经）](https://finance.sina.com.cn/roll/2026-11-27/doc-inkaefwk5511231.shtml)
- [A股历次筑底有何特征（证券之星）](https://wap.stockstar.com/detail/IG2022033000001896)
- [复盘2008年以来A股5次政策底（财联社）](https://m.cls.cn/detail/1437989)
- [“政策底”到“市场底”（东方财富研报）](https://pdf.dfcfw.com/pdf/H3_AP202203301555976682_1.pdf?1648664773000.pdf)
- [Testing for Contagion Using Correlations（Forbes & Rigobon）](https://fraser.stlouisfed.org/title/working-papers-federal-reserve-bank-san-francisco-7038/testing-contagion-using-correlations-639709/fulltext)
- [Contagion, Currency Crises, and Cross-Country Transmission（NBER）](https://www2.nber.org/reporter/winter07/forbes.html)
- [The business cycle approach to equity sector investing（Fidelity）](https://institutional.fidelity.com/app/proxy/content?literatureURL=/943044.PDF)
- [看懂投资时钟：赢在周期（新浪财经）](https://finance.sina.com.cn/wm/2026-07-20/doc-iniimqsk8167988.shtml)
- [Hanging Tough: Event Driven Strategies（AIMA）](https://www.aima.org/static/uploaded/7e0c2fa0-0584-4d28-bdd81e8dc4cb3410.pdf)
- [Advances in Financial Machine Learning（Wiley）](https://www.wiley.com/en-au/advances-in-financial-machine-learning-p-9781119482086)
