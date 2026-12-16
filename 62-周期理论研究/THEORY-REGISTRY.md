# THEORY-REGISTRY — 周期理论条目登记

> 版本：v0.2（2026-12-16，R1 文献基座迁入 / R2 蒸馏已完成）　权威性：本文件与 `theory_contract.v1.json` 为周期理论口径的 SSoT
> 规则：每条理论必须三栏齐备（可计算 / 仅叙 / 明确拒绝），缺一不入契约（SPEC §4.2）
> 证据分级：**A** 同行评审/官方一手；**B** 央行/机构/券商；**C** 研报/媒体/本仓；**D** 待核实

## 0. 来源说明（重要）

本 registry 的文献结论由 `40/docs/RESEARCH-周期理论应用-v0.1.md` 迁入并经同行评审（`40/docs/REVIEW-周期理论应用-v0.1.md`）。原始文献编号 S1–S25 见 §6。
**周金涛体系**：综述层 `docs/DISTILL-涛动周期论-v1.md`（归档），证据层已迁至 `63-金融书籍蒸馏`（14 张卡 + `DISTILL-v2.md`，L4 公开研报 2 篇 + 访谈 1 篇）；证据等级一律 C，原书 10 项待核仍未全解。

## 1. 四周期条目

### 1.1 康波（长波，45–60 年）

- **定义**：技术革命集群 + 资本积累 + 商品/价格长波驱动；四阶段（回升→繁荣→衰退→萧条）
- **可计算项**：**无**。样本约 2 轮，任何滤波/FFT/统计推断无效
- **仅叙事项**：文献相位表（`kd.v1`）、资产映射的文献观点（衰退期商品牛等，C 级，仅展示）
- **研报级证据（R2/v2，63 域卡片）**：①嵌套比例本人原话「包含 3 个房地产周期、6 个中周期、18 个库存周期」（tot-001/U1）；②四阶段长度 10/20/10/10（tot-004/U1）；③第五次康波繁荣止于 2004 美国增长高点、2005 起确认衰退（tot-002/U3 表 1）；④康波=长期总价格水平的升/降（tot-006/U2）
- **明确拒绝**：
  - 康波相位 → 方向票 / 仓位先验 / 调制器（不可检验）
  - 用能源消费 56 年周期作"可算代理"（预印本，作者自认置信度差）
  - "2019/2030 人生三次机会"作规则（单点预言，口径不可复现）
  - 以「康波商品价格最低点」判定衰退→萧条的转换点（tot-008/U2；最低点无品种/名义实际口径）
- **争议**：中周期 6 vs 9；第五次康波衰退期 2005–2019 vs 2005–2016；四阶段长度 10/20/10/10 vs 回升 20 年（均标 `disputed`，不据此断言单一权威相位）
- **文献基座**：Kondratieff 长波假说（价格与产出长波）→ 熊彼特三周期（创新集群）→ 范·杜因四阶段分期（前四次康波依据）；Solomou(1987) 明确拒绝 1856–1973 康波分期；Goldstein(1988) 以生产领先价格 10–15 年重算后转为支持；综述统计 15 项实证 **10 支持 / 5 反对** 且结论「争论不会收敛」；NBER 章节指「第 4 次康波」分期「至少可以说可疑」
- **反例 / 证伪线索**：①1970s–80s 的低迷程度显著轻于被同类归为萧条的 1872–83 与 1929–37，分期不成立；②同一"支持"结论依赖 10–15 年可变滞后才达显著，属事后拟合；③能源消费 56 年周期的置信度被原作者自评为「按科学标准很差」（预印本，不采信）
- **证据**：A（实证争议：Solomou 1987 否定、15 项研究 10:5、NBER 指第 4 次康波可疑）+ C（分期表）

### 1.2 库兹涅茨 / 地产（15–25 年）

- **定义**：住宅/建筑投资、人口迁移驱动
- **可计算项**：`HOUST`（1959→814 obs，约 3.3 轮）为主代理；`CSUSHPINSA`（1987→477 obs，约 2 轮）为辅
- **仅叙事项**：建筑周期与城镇化叙事
- **明确拒绝**：方向票
- **文献基座**：Kuznets(1930) 15–25 年平均约 20 年，以建筑业兴衰为标志（亦称建筑/房地产周期）
- **反例 / 证伪线索**：人口迁移与城镇化阶段差异导致跨国外推不可比；房价序列短（1987→）易把单轮上行误判为"周期"
- **证据**：B
- **状态**：数据未接入，契约允许 `phase_prior`（条件），实际未启用

### 1.3 朱格拉（中周期，7–11 年）

- **定义**：设备投资/产能更新驱动
- **可计算项**：`GPDI`（1947→，季频）主代理 + `NEWORDER`（1992→417 obs）辅助；CF 带通 + Bry-Boschan
- **仅叙事项**：资本开支周期与利率/信贷条件的关系
- **明确拒绝**：方向票；`CAPUT` 缺失时不得声称"产能利用率相位"
- **文献基座**：Juglar(1862)《法国、英国、美国的商业恐慌与其周期的再现》，以固定资产更新/设备投资解释 7–11 年波动
- **反例 / 证伪线索**：投资周期受利率与信贷条件调制，"长度"并不稳定；用 GPDI 总量代理会混入住宅分项
- **证据**：B
- **状态**：未实现；`CAPUT` 免 key 不可达

### 1.4 基钦 / 库存（3–5 年）

- **定义**：库存与需求错配（梅茨勒机制）；四阶段：被动去库→主动补库→被动补库→主动去库
- **可计算项（两套，禁止混用）**：
  - CN：工业企业产成品存货同比 × 营业收入同比（营收需 PPI 平减）—— 数据本仓为零
  - US：库存/销售比（`ISRATIO`）× 销售变动（`BUSINV/ISRATIO`）—— 1992→417 obs，约 8.5 轮
- **仅叙事项**：库存周期与商品价格拐点的先后关系
- **明确拒绝**：
  - 方向票；`modulator`/`phase_prior`（增量检验未通过，见 §2）
  - 把美版相位套到加密/A 股叙事（`proxy_domain` 不同）
- **文献基座**：Kitchin 3–5 年库存周期；Metzler 库存加速机制；中国券商四阶段口径（产成品存货同比 × 工业企业营业收入同比）；美版为库存/销售比 × 销售变动
- **反例 / 证伪线索**：①两序列均为名义值，PPI 大幅波动期会假切换；②2020-03 供应链重构造成结构断点；③本仓实证：控制美林象限后对 SPX 无增量、对 BTC 60 日仅边缘且样本外 MAE 更差
- **证据**：B（研报交叉验证）
- **状态**：允许 `background_label` + `shadow_record_only`（只记录、不计权）

## 2. 实证登记（含否证）

| 日期 | 检验 | 样本 | 结果 | 后果 |
|---|---|---|---|---|
| 2026-12-16 | 库存四阶段相位对前瞻收益的增量（控制 P2 美林象限，HAC） | 美版 1994–2026，月度；SPX 404 / BTC 147 | SPX 20d p=0.226、SPX 60d p=0.162、BTC 20d p=0.333、BTC 60d p=0.0499（4 组合多重检验不显著） | 禁止 `modulator` / `phase_prior` |
| 2026-12-16 | 走前样本外（BTC 60d，n_oos=97） | 2018-09→2026-09 | 符号准确率 60.8% vs 纯美林 54.6%；MAE 0.259 vs 0.245（更差）；corr 0.279 vs 0.283 | 仅允许影子记录；解禁需重测 |

> 解禁三条件（缺一不可）：多重检验校正后仍显著 + 走前样本外不劣化（含 MAE）+ 与美林 max|corr| < 0.7。

## 3. 口径冲突登记

| 项 | 版本 A（采用） | 版本 B | 处置 |
|---|---|---|---|
| 康波内中周期数量 | 6（1:3:6:18） | 9 次投资周期 | 冻结 A，B 记 `alternatives` |
| 第五次康波衰退期 | 2005–2019 | 2005–2016 | 并存 + `disputed=true` |
| 第五次康波萧条期 | 2019–2030 | 2016– | 同上 |
| 前四次康波分期依据 | 范·杜因《创新随时间的波动》 | 媒体转述 | 以原书为准 |
| 库存阶段判据 | CN 双同比增速 | US 库存销售比 | 分 method + proxy_domain |
| 康波四阶段长度 | 回升 10 / 繁荣 20 / 衰退 10 / 萧条 10（U1，tot-004） | 回升 20 年（S18 转述） | 并存，待原书；两版和值均在 45–60 年内，不影响长度区间 |
| 三次财富机会节点 | 1999 / 2009 / 2019（U1，tot-013） | 2008 / 2019 / 2030（S19，tot-003） | 两条均为单点预言，**均拒绝作规则**；仅登记不裁决 |

## 4. 待研究（R1–R6，见 SPEC §七）

| 编号 | 任务 | 状态 |
|---|---|---|
| R1 | 四层文献基座（定义/证据/反例） | **完成**（v0.2，§1 各层已补文献基座 + 反例） |
| R2 | 周金涛《涛动周期论》《人生就是一场康波》蒸馏 | **v2 完成（L4）**：证据层 14 张卡迁入 63 域，`DISTILL-v2.md`；10 项待核 0 全解 / 6 部分 / 3 未解（美林改造、地产判定、局限声明），原书到手前证据上限锁 C |
| R3 | 口径冲突裁决定稿 | **定稿**：§3 共 7 条（新增四阶段长度、三次机会节点），待人工签署 |
| R4 | 资产映射证据强度分级 | **完成**：契约 `asset_mapping` 5 条，全部 `display_only`（新增 2 条黄金映射，card_ref 指向 63 卡） |
| R5 | 契约定稿 + schema 校验 | **定稿**：v0.2.0 过 schema 0 违规；`reviewed_by=zhangjiangtao`（2026-12-16 人工签署），AC6 闭环 |
| R6 | 移交 40：fail-open 回归 | **阻塞**：40 当前无任何 `theory_contract` 引用（无消费端），fail-open 回归无法执行；待 40 P1b 落地后启动 |

## 5. 与 40 域文档的关系

- `40/docs/RESEARCH-周期理论应用-v0.1.md` 是**工程视角快照**（含数据实测、引擎设计、前端设计），不是口径 SSoT。
- 二者冲突时以本 registry + 契约为准；40 侧相关段落应在 R6 时改为引用本域契约版本号。

## 6. 参考文献

| ID | 来源 | 级别 | 用途 |
|---|---|---|---|
| S1 | [Long Waves, Technological Innovation, and Relative Decline (International Organization)](https://www.cambridge.org/core/journals/international-organization/article/abs/long-waves-technological-innovation-and-relative-decline/AE18617B10E2627664B4C6874E8BE402) | A | 15 项实证 10 支持/5 反对；Solomou 拒绝康波分期 |
| S2 | [The Regularity of Business Cycles (NBER)](https://www.nber.org/chapters/c10379.pdf) | A | 第 4 次康波分期可疑；1970s–80s 低迷程度不匹配 |
| S3 | [A Hard-Science Approach to Kondratieff's Cycle (arXiv 2410.05285)](https://arxiv.org/pdf/2410.05285v2) | C（预印本） | 能源消费 56 年周期，仅作旁证、不采信 |
| S4 | [周金涛访谈（新浪 2016）](http://finance.sina.cn/2016-03-23/detail-ifxqnnkr9885746.d.html) | C | 1:3:6:18 嵌套比例 |
| S5 | [世间再无周金涛（36氪/虎嗅 2025）](https://www.36kr.com/p/3579473486068864) | C | 3 地产/9 投资/18 库存；2016 预判与"四年之约" |
| S6 | [周金涛康波周期理论精要（京华世家）](https://www.jinghuawealth.com/news/info/1254.html) | C | 1982–1991 / 1991–2004 / 2005–2019 / 2019–2030 |
| S7 | [四大经济周期阶段（东方财富研报 PDF）](https://pdf.dfcfw.com/pdf/H3_AP202007081390299373_1.pdf) | B/C | 前四次依范·杜因；第五次 1991–2005 / 2005–2016 / 2016– |
| S8 | [库存周期是把握今年行情的胜负手（东方财富研报）](https://pdf.dfcfw.com/pdf/H3_AP202302211583450155_1.pdf) | B | 产成品存货同比 × 营业收入同比 |
| S9 | [库存周期与普林格时钟（新浪财经研报）](https://stock.finance.sina.com.cn/stock/go.php/vReport_Show/kind/lastest/rptid/741779603834/index.phtml) | B | 四阶段判定规则 |
| S10 | [基钦周期：经济内涵与金融影响（金融时报）](https://www.financialnews.com.cn/ll/sx/202309/t20230911_278688.html) | B | 基钦周期与四阶段 |
| S11 | [Business Cycle Dating Methods 实时表现（St. Louis Fed WP 2005-021）](http://research.stlouisfed.org/wp/2005/2005-021.pdf) | A | Bry-Boschan / Harding-Pagan |
| S12 | [Estimating Turning Points Using Large Data Sets (NBER w16532)](https://www.nber.org/system/files/working_papers/w16532/w16532.pdf) | A | 大数据集转折点估计 |
| S13 | [OECD CLI FAQ](https://read.oecd-ilibrary.org/en/data/insights/data-explainers/2024/04/composite-leading-indicators-frequently-asked-questions.html) | A | CLI 只给转折点定性信息 |
| S14 | [Cycle Extraction: PAT vs HP vs CF（OECD）](https://web-archive-storage.oecd.org/aemint-web-archive-prod/web-archive/81/81a4c9971fc8d8c1b449f6e4f3785b39787856519c3db14df75dabfb9fb40a0a.pdf) | A | 滤波方法与修正特征 |
| S15 | [论长波（中国人民大学）](http://crpe.ruc.edu.cn/EN/article/downloadArticleFile.do?attachType=PDF&id=676) | A/B | 四周期长度定义 |
| S16 | [了解四大经济周期（中国经济周刊）](http://paper.people.com.cn/zgjjzk/pc/content/202502/17/content_30061564.html) | B | 朱格拉≈10 年、设备投资驱动 |
| S17 | [中国投资者网·经济周期](https://www.investor.org.cn/xxzx/tjzl/tjnrgmjytx/bk/kj/202302/P020230316545374245330.pdf) | B | 库兹涅茨 15–25 年、建筑周期 |
| S18 | [「周期天王」20 大预言（新浪财经）](https://finance.sina.com.cn/roll/2017-05-09/doc-ifyexxhw2934791.shtml) | C | 康波四阶段定义（衰退 10 年/萧条 10 年/回升 20 年） |
| S19 | [人生就是一场康波（新浪财经 2019）](https://finance.sina.com.cn/wm/2019-07-11/doc-ihytcitm1363640.shtml) | C | 三次人生机会 2008/2019/2030 |
| S20 | [康波周期之辩（网易）](https://www.163.com/dy/article/L7CVQS1I05568W0A.html) | C | 萧条未尽 vs 回升已启 |
| S21 | [什么是周期分析法（国家统计局）](https://www.stats.gov.cn/zs/tjws/tjfx/202301/t20230101_1903967.html) | A | 先行/同步/滞后指标法 |
| S22 | [Bitcoin Runs on a Clock (arXiv 2607.26188)](https://arxiv.org/pdf/2607.26188v2) | C | 减半时钟 525/546/534 天；振幅衰减 |
| S23 | [29/docs/RESEARCH-周期regime与三底leadlag-v0.1.md](../29-事件驱动策略系统/docs/RESEARCH-周期regime与三底leadlag-v0.1.md) | C（实测） | 云端 FRED 深度（部分数字与 2026-12-16 实测不符，以实测为准） |
| S24 | [42/docs/INTEGRATION-50-v0.1.md](../42-神经网络交易协调层/docs/INTEGRATION-50-v0.1.md) | 契约 | `40-cycle` 已不作方向票来源 |
| S25 | [3.1-FRONTEND/src/app/dashboard/cycle/page.tsx](../3.1-FRONTEND/src/app/dashboard/cycle/page.tsx) | 本仓实现 | 前端周期研究页现状 |
| U1 | [「周期天王」周金涛专访（每经/新浪转载 2016-03-23）](http://finance.sina.cn/2016-03-23/detail-ifxqnnkr9885746.d.html) | C（公开媒体） | 四阶段长度 10/20/10/10；1:3:6:18 原话；大周期制约次级；三次机会 1999/2009/2019 |
| U2 | [康波中的价格波动（中信建投研报 PDF 2015-09-16）](https://xqdoc.imedao.com/15fa624a63c4d53fd0fddfec.pdf) | C（券商研报） | 康波=价格波动；商品双头；2016–2018 转换点；第三库存周期波段 |
| U3 | [康波体系下的黄金价格（中信建投策略深度 PDF 2016-08-16）](http://pdf.dfcfw.com/pdf/H3_AP201608170017131284_1.pdf) | C（券商研报） | 黄金三层逻辑；五轮康波分期表（第五波为周金涛划分） |
