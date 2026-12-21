# RESEARCH — Analog Ensemble 成熟做法：8 个问题的外部调研（v0.1）

> 任务：为「历史相似案例 → 核加权 → 有效样本量 → 分位区间」补齐成熟方法论
> 对标：[SPEC-64 v0.3](../SPEC-64-多维评分与案例类比推演-v0.1.md) §5.3、[RESEARCH-64b §3](./RESEARCH-64b-传统周期成熟做法对标-v0.1.md)
> 检索日期：2026-12-21　性质：只做外部调研，不改 SPEC / 代码　口径：找不到就写「未找到可靠出处」

---

## 〇 · 四句话结论

1. **AnEn 原始定义里既没有核权重、也没有 `h`。** Delle Monache 等 2013 是「按各预测变量自身标准差归一化的加权欧氏距离 → 取 M 个最近邻 → 等权经验分布」。核加权是变体，**`h` 必须自己标定并如实披露**。
2. **AnEn 文献的经验成员数是 30–60，低于 30 明显变差。** 我们案例池 n=6–12，低一个数量级，只能给「分档」，**不应出现「概率」字样**。
3. **`n_eff=(Σw)²/Σw²` 出处是 Kish 设计效应，但 AnEn 文献没有把它当质量门禁**——我们写的 `n_eff∈[4,6]` 是工程约定，须改口径。
4. **集成离散度只能当「相对分散度」**：BMA 方差分解说明仅用成员离散度会漏掉组内方差，小样本下还系统性偏窄。现有「案例分散度，非置信区间」表述对，但要补「未含带宽膨胀 + M=8 时离散度本身约 ±50% 抽样误差」。

---

## 一 · 逐问题问答

### Q1 · AnEn 标准做法是什么

**结论**：三步。① 在"预报+实况"齐全的历史期里为当前预报找 M 个最相似预报；② 取这些日期的**实况**（不是预报）当成员；③ 成员集合即预测分布，概率用 rank 经验频率而非拟合分布。

相似度关键细节：距离不是裸欧氏距离，而是**每个预测变量先除以其历史标准差 σ_j**（无量纲化）再加权求和。原文用 21 成员（与 21 成员 REPS 对照）。

- [Delle Monache et al. 2013, *Probabilistic Weather Prediction with an Analog Ensemble*, MWR 141](https://journals.ametsoc.org/downloadpdf/journals/mwre/141/10/mwr-d-12-00281.1.pdf)
- [AnEn 三步流程的复述（arXiv:1909.11865）](https://arxiv.org/html/1909.11865v1)
- [Junk et al. 2015, Predictor-weighting strategies（M = M 个最近邻的表述）](https://pdfs.semanticscholar.org/1718/cb3e3edd568018f52cab6267611c014d89d7.pdf)

**对我们的影响**：距离须先按各维 σ 归一化再合成，否则方差大的维度（如"周期位置"）会天然主导距离。

### Q2 · 核带宽 `h` 怎么选

**结论**：三种做法文献里都有，**无统一标准**。

- 原始 AnEn 不用 `h`（等权 top-M）。
- 核估计变体给 `Pr(X̂^i|X*)=K[Ψ(X*,X̂^{i*}),σ]`，`σ` 为核宽，但论文未给统一取值规则。
- 把成员离散度当密度平滑时，标准规则是 Silverman `h=1.06σn^{-1/5}`：n=8 → `0.80σ`；n=30 → `0.54σ`。

**定量关系**（KDE 标准性质，可推导）：高斯核平滑后方差 = 数据方差 + `h²`，即 **`h` 会直接抬高报告的分散度**，`pred_band80` 会被带宽撑宽，必须在语义里交代。

参数化陷阱：我们是 `w_i=exp(−(1−sim_i)/h)`，把 `d²=2(1−sim)` 看成距离即等价于高斯核 `exp(−d²/2h_g²)`，故 **`h=0.25` 相当于 `h_g=0.5`**，不能直接与文献 `h` 对比。

- [Messner & Mayr 2011, MWR 139（kernel estimate 公式 Eq.7，σ 为核宽）](https://journals.ametsoc.org/downloadpdf/view/journals/mwre/139/6/2010mwr3542.1.pdf)
- [Sheather 2004, *Density Estimation*（Silverman 规则 1.06σn^{-1/5}）](https://sites.stat.washington.edu/courses/stat527/s14/readings/Sheather_StatSci_2004.pdf)
- [Alessandrini et al. 2015, Applied Energy（AnEn + 平滑成连续 PDF 的一支）](http://geoinf.psu.edu/publications/2015_AppliedEnergy_AnEn-solar_Alessandrini.pdf)

**对我们的影响**：`h` 的单位须与距离定义绑定声明；`h=0.25` 要标注"本参数化下的 0.25，等于高斯带宽 0.5"，避免评审混比。

### Q3 · 有效样本量 `n_eff=(Σw)²/Σw²`

**结论**：这是 **Kish 设计效应**的倒数。`deff_K=1+CV²(w)=n·Σw_i²/(Σw_i)²`，故 `n_eff=n/deff=(Σw)²/Σw²`，即"不等权样本的等效等权样本量"，满足 `Var(ȳ_w)≈σ²/n_eff`。

**AnEn 文献里是否用它做质量控制**：检索未命中——**未找到可靠出处**。故「`n_eff∈[4,6]` 是 AnEn 标准做法」**不成立**，是我们的工程约定（SPEC §5.3.1 与 RESEARCH-64b §3.1 现有写法需改）。

- [Kish deff 与 n_eff 的推导（ASA proceedings）](https://ww2.amstat.org/meetings/proceedings/2013/data/assets/handouts/309806_83344.pdf)
- [Kish 有效样本量专文（arXiv:2602.20912，含 n_eff=(Σw)²/Σw² 与 Var=σ²/n_eff）](https://arxiv.org/pdf/2602.20912v3)

**对我们的影响**：`n_eff` 与门槛保留，但语义从"文献标准"降为"自定义工程约定"并加字段标注（见 §二-2）。

### Q4 · 集成离散度能不能当置信区间

**结论**：**不能**，但也不是毫无信息——正确说法是"与误差正相关的相对量"。

三条支撑：
1. Delle Monache 2013 认定 AnEn 的 spread-skill "much better"，但分箱后仍有**二阶条件偏差**（低 spread 欠散、高 spread 过散），并明确归因为"**21 成员 + 有限历史样本的抽样效应**"——离散度本身带抽样噪声。
2. BMA 的理论分解：预测方差 = **组间方差 + 组内方差**；"仅基于集成离散度的预测区间只含第一项、不含第二项"，这是集成系统性欠散的理论解释。
3. 近期实证：spread **排序能力接近最优，但幅度系统性偏小**，普通流量下误差约为 spread 的 2 倍、极端处 4 倍（个别场景 18 倍）。

- [Delle Monache et al. 2013 §3（dispersion diagram / binned spread-skill / 条件偏差归因）](https://journals.ametsoc.org/view/journals/mwre/141/10/mwr-d-12-00281.1.xml)
- [Raftery et al. 2005, *Using BMA to Calibrate Forecast Ensembles*（组间/组内方差分解）](https://discovery.researcher.life/download/article/9eaae3c9ea7e379ca82eb8d50298cb11/full-text)
- [*Ranked Right, Sized Wrong: Ensemble Spread Fails Silently at Extremes*（arXiv:2610.20947）](https://arxiv.org/pdf/2610.20947)

**对我们的影响**：`interpretation` 沿用「案例分散度，非预测置信区间」**正确**，但需补两句限定（带宽膨胀 + M=8 抽样误差）；`pred_band80` 不得作门禁或仓位缩放输入。

### Q5 · 类比预测的已知失效模式

**结论**：文献明确点到 5 条。

| # | 失效模式 | 出处要点 |
|---|---|---|
| 1 | **找不到近邻**：历史不够长时"接近的类比"根本不存在 | 评估报告："close analogs are not expected without a much longer observational record" |
| 2 | **极端/稀有事件条件偏差**：右尾系统性负偏差，需专门做 conditional bias correction | MWR 147(2019) 与 AR 概率预报论文均以此为前提 |
| 3 | **维度灾难 / 距离集中**：维度升高后最近邻与最远邻距离趋同，排序失效 | Beyer et al. 1999 距离集中定理 |
| 4 | **少数维度主导**：裸距离被方差大的变量支配，必须显式加权；加权优化能"显著改进"评分 | Junk et al. 2015 摘要 |
| 5 | **非平稳性 / 制度变化**：类比隐含同分布假设，制度切换后不再适用 | 与 SPEC-64 §5.5 的"制度变化"声明一致 |

- [NAP, *Assessment of I2I Climate Prediction*（Observed Analogs 的局限）](https://www.nap.edu/read/12878/chapter/4)
- [Alessandrini 2019 及 AR 论文（AnEn 极端事件条件负偏差）](https://journals.ametsoc.org/view/journals/mwre/150/1/MWR-D-21-0106.1.xml)
- [Beyer et al. 1999, *When Is 'Nearest Neighbor' Meaningful?*（转述）](https://perso.uclouvain.be/michel.verleysen/papers/benelux04df.pdf)
- [Junk et al. 2015（预测变量加权的必要性）](https://pdfs.semanticscholar.org/1718/cb3e3edd568018f52cab6267611c014d89d7.pdf)

**对我们的影响**："技术图表""新闻情绪"波动最大，不归一化会吞掉"周期位置"的信号；某维长期缺失（如加密早期无基本面）会让距离结构静默改变 → 应"缺失即降级"而非补 0。

### Q6 · 金融领域的 analog-based forecasting

**结论**：**无"AnEn + 资产收益"的同行评审标准范式**。三类证据成熟度不同：

1. **检索增强型（预印本）**：宏观指标与新闻情绪嵌入同一相似空间，推理时检索"宏观制度相似"时段。17 年 S&P 500 训练、AAPL/XOM 2024 样本外，结论是**缩小了 CV 与 OOD 的差距**。
2. **轨迹重采样型（预印本）**：CRAFT 用前向/后向累计收益轨迹 + 变点分割 + 分段聚类得"制度标签"，按兼容度重采样**完整未来路径**，保留横截面与多期依赖。
3. **能源市场（同行评审，最成熟）**：AnEn 已用于**能源需求**与**日前市场最优报价**，是价格/收益类应用里最接近金融的一支。

- [History Rhymes: Macro-Contextual Retrieval for Robust Financial Forecasting（arXiv:2511.09754）](https://arxiv.org/html/2511.09754v1/)
- [CRAFT: Conditional Regime Analog Forecasting with Trajectories（arXiv:2608.09534）](https://arxiv.org/abs/2608.09534v1)
- [MWR 147(2019) 摘要（AnEn 已用于 energy demand、day-ahead 最优报价）](https://journals.ametsoc.org/view/journals/mwre/147/7/mwr-d-19-0006.1.xml)

**对我们的影响**：三个例子的共同点是**先做制度/状态分层，再在层内找类比**，而不是全局找最近邻。我们用「相位硬过滤 + 层强度三分位」是同一逻辑，SPEC 里可写"做法一致"，不可写"已验证有效"。

### Q7 · Bry-Boschan / BBQ 的标准参数

**结论**：

| 频率 | 局部极值窗 K | 最短相位 | 最短完整周期 |
|---|---|---|---|
| **月度（BB 1971 原版）** | K=5 个月 | 5 个月（部分实现用 6） | 15 个月（部分实现 16） |
| **季度（Harding-Pagan BBQ）** | k=2 季 | 2 季 | 5 季 |

R 侧标准实现是 `BCDating::BBQ(y, mincycle = 5, minphase = 2)`（**仅季度**，默认即 5/2）。`bcp` 是贝叶斯变点包，**不属 BB 家族**，别混用。

- [Bry & Boschan 1971, *Programmed Selection of Cyclical Turning Points*（NBER，15 个月规则）](https://www.nber.org/system/files/chapters/c2148/c2148.pdf)
- [Harding & Pagan, *Dissecting the Cycle*（K=5 的局部峰定义）](http://fmwww.bc.edu/repec/es2000/1164.pdf)
- [Harding-Pagan 综述（BB 月度参数与 BBQ k=2 / 2 / 5）](https://opus.lib.uts.edu.au/bitstream/10453/16825/1/2009007603.pdf)
- [R: BCDating::BBQ 文档（mincycle=5, minphase=2）](https://search.r-project.org/CRAN/refmans/BCDating/html/BBQ.html)

**对我们的影响**：月度数据不能搬 BBQ 的 (2,5)；应落 `minphase=5`（保守 6）、`mincycle=15`、`K=5`，产物报 `bb_params`。

### Q8 · HP / 带通 / 状态空间的已知缺陷

**结论**：四条独立缺陷，都指向——**不要用 HP 做实时相位**。

1. **端点偏差**：末端滤波值与其他位置非常不同，且带伪动态。
2. **双边滤波使用未来值**：HP 周期项按构造是未来实现值的函数，"能预测未来"是滤波器产物而非数据性质；改单边滤波虽消除前视，但单边趋势及其隐含周期**仍可由自身滞后值预测**，依旧伪动态。
3. **λ 与实际不符**：MLE 估出的 `σ_c²/σ_v²` 对常见宏观序列远小于 1600。
4. **实时 vs 最终差异大**：产出缺口的实时值（quasi-real，Orphanides & van Norden 2002 口径）与最终值差异显著；带通类滤波旁瓣泄漏还会**制造数据里不存在的周期**。

**为什么选 MODWT 可引用**：①任意样本长度 ②平移不变（移位不改变小波系数，DWT 会变）③多分辨率零相位、特征时间对齐 ④小波方差估计渐进更有效。**代价**：默认 `boundary="periodic"` 把序列当环形，边界系数会吃到"窗口另一端"的值 → 必须 `boundary="reflection"` 或丢弃每层前 `L_j−1` 个边界系数。

- [Hamilton 2018, *Why You Should Never Use the Hodrick-Prescott Filter*（UCSD 全文）](https://econweb.ucsd.edu/~jhamilto/hp.pdf)
- [同文 NBER w23429（四条缺陷的正式表述）](https://www.nber.org/system/files/working_papers/w23429/w23429.pdf)
- [Orphanides & van Norden 口径的实时/最终产出缺口（Norges Bank WP 2008/23）](https://www.norges-bank.no/globalassets/upload/english/publications/working-papers/2008/norges_bank_working_paper_2008_23.pdf)
- [MODWT 四项性质（含平移不变）](https://www.tandfonline.com/doi/full/10.1080/23322039.2023.2203432)
- [R: wavelets::modwt 的 boundary=periodic / reflection](https://search.r-project.org/CRAN/refmans/wavelets/html/modwt.html)

**对我们的影响**：MODWT 滚动重估 + CF 仅离线基准已对，但**边界处理纪律没写进文档**——这正是相对 HP 的核心优势，须显式写出并进产物字段。

---

## 二 · 我们方案需要改的具体点

1. **改写"这是 AnEn 标准做法"的口径**。SPEC-64 §5.3.1 与 RESEARCH-64b §3.1 都这么写，文献不支持（Q3）。改为「本项目工程约定（AnEn 原始方法不含核权重与 n_eff 门禁）；先约束 n_eff 再比误差是为防 `h→0` 过拟合」。
2. **`n_eff` 加字段级语义**。产物中 `n_eff` 旁增 `n_eff_semantics="engineering_convention"`，口径表里不与 Kish 的"调查抽样设计效应"混谈；门槛 [4,6] 与 `n_eff<5 → 无方向` 不变。
3. **距离定义写"逐维除 σ_j"**。SPEC §5.3 只写"五维强度接近度 0.70"，未说归一化。应写明 `d² = Σ_j (s_j^cur − s_j^case)²/σ_j²`（σ_j 取 in_sample 该维标准差）再映射 sim。
4. **`h` 标注改成"参数化绑定 + 等价换算"**。写清 `w_i=exp(−(1−sim_i)/h)`、`h=0.25` 等价高斯 `h_g=0.5`；标定流程注释改为"自定义流程，非 AnEn 标准"；候选集补 `h=0.75`（Silverman n≈8 的 0.80σ 量级）覆盖平滑端。
5. **`pred_band80` 补两条限定**，其余不变：①"未扣除核带宽平滑的方差膨胀（高斯核下 + h²）"；②"成员数小时分散度本身带抽样误差，相对标准误 ≈ √(2/(M−1))，M=8 约 0.53"。前端并列显示 `M` 与"分散度估计误差约 ±50%"。
6. **案例池规模、拐点参数、边界纪律落表**。①`n<30` 不出现概率/置信度字样（AnEn 经验成员数下限 30）；②月度 BB 取 `minphase=5（保守 6）/ mincycle=15 / K=5`，禁止沿用 BBQ 季度默认 (2,5)；③MODWT 用 `boundary="reflection"` 或丢弃每层 `L_j−1` 个边界系数，产物报 `boundary_dropped`。

---

## 三 · 参考文献

1. Delle Monache, L., Eckel, F.A., Rife, D.L., Nagarajan, B., Searight, K. (2013). *Probabilistic Weather Prediction with an Analog Ensemble.* MWR 141, 3498–3516. <https://journals.ametsoc.org/downloadpdf/journals/mwre/141/10/mwr-d-12-00281.1.pdf>
2. Junk, C., Delle Monache, L., Alessandrini, S., Cervone, G., von Bremen, L. (2015). *Predictor-weighting strategies for probabilistic wind power forecasting with an analog ensemble.* Meteorol. Z. 24(4). <https://pdfs.semanticscholar.org/1718/cb3e3edd568018f52cab6267611c014d89d7.pdf>
3. Alessandrini, S., Delle Monache, L., Sperati, S., Cervone, G. (2015). *An analog ensemble for short-term probabilistic solar power forecast.* Applied Energy 157. <http://geoinf.psu.edu/publications/2015_AppliedEnergy_AnEn-solar_Alessandrini.pdf>
4. *Probabilistic Forecasting using Deep Generative Models*（AnEn 三步流程复述，arXiv:1909.11865）. <https://arxiv.org/html/1909.11865v1>
5. Messner, J.W., Mayr, G.J. (2011). *Probabilistic Forecasts Using Analogs in the Idealized Lorenz96 Setting.* MWR 139. <https://journals.ametsoc.org/downloadpdf/view/journals/mwre/139/6/2010mwr3542.1.pdf>
6. Sheather, S.J. (2004). *Density Estimation.* Statistical Science（Silverman 规则 `h=1.06σn^{-1/5}`）. <https://sites.stat.washington.edu/courses/stat527/s14/readings/Sheather_StatSci_2004.pdf>
7. Kish, L. 设计效应与有效样本量（ASA proceedings 推导）. <https://ww2.amstat.org/meetings/proceedings/2013/data/assets/handouts/309806_83344.pdf>
8. *A Corrected Welch–Satterthwaite Equation. And: What You Always Wanted to Know About Kish's Effective Sample Size*（arXiv:2602.20912）. <https://arxiv.org/pdf/2602.20912v3>
9. Raftery, A.E., Gneiting, T., Balabdaoui, F., Polakowski, M. (2005). *Using Bayesian Model Averaging to Calibrate Forecast Ensembles.* MWR 133. <https://discovery.researcher.life/download/article/9eaae3c9ea7e379ca82eb8d50298cb11/full-text>
10. *Ranked Right, Sized Wrong: Ensemble Spread Fails Silently at Streamflow Extremes*（arXiv:2610.20947）. <https://arxiv.org/pdf/2610.20947>
11. National Academies (2010). *Assessment of Intraseasonal to Interannual Climate Prediction and Predictability*, Ch.2（Observed Analogs 的局限）. <https://www.nap.edu/read/12878/chapter/4>
12. Alessandrini, S. (2019) 等. *Improving the Analog Ensemble Wind Speed Forecasts for Rare Events.* MWR 147. <https://journals.ametsoc.org/view/journals/mwre/147/7/mwr-d-19-0006.1.xml>
13. Beyer, K., Goldstein, J., Ramakrishnan, R., Shaft, U. (1999). *When Is "Nearest Neighbor" Meaningful?* ICDT（距离集中，转述见 UCLouvain 幻灯片）. <https://perso.uclouvain.be/michel.verleysen/papers/benelux04df.pdf>
14. *History Rhymes: Macro-Contextual Retrieval for Robust Financial Forecasting*（arXiv:2511.09754，预印本）. <https://arxiv.org/html/2511.09754v1/>
15. *CRAFT: Conditional Regime Analog Forecasting with Trajectories*（arXiv:2608.09534，预印本）. <https://arxiv.org/abs/2608.09534v1>
16. Bry, G., Boschan, C. (1971). *Cyclical Analysis of Time Series: Selected Procedures and Computer Programs*, NBER. <https://www.nber.org/system/files/chapters/c2148/c2148.pdf>
17. Harding, D., Pagan, A. *Dissecting the Cycle*（K=5 局部峰定义）. <http://fmwww.bc.edu/repec/es2000/1164.pdf>
18. Harding, D., Pagan, A. *Business cycle measurement*（BB 月度与 BBQ 季度参数对照）. <https://opus.lib.uts.edu.au/bitstream/10453/16825/1/2009007603.pdf>
19. R `BCDating::BBQ`（mincycle=5, minphase=2，仅季度）. <https://search.r-project.org/CRAN/refmans/BCDating/html/BBQ.html>
20. Hamilton, J.D. (2018). *Why You Should Never Use the Hodrick-Prescott Filter.* Review of Economics and Statistics. <https://econweb.ucsd.edu/~jhamilto/hp.pdf> / NBER w23429 <https://www.nber.org/system/files/working_papers/w23429/w23429.pdf>
21. Norges Bank WP 2008/23（Orphanides & van Norden 2002 实时/最终产出缺口口径）. <https://www.norges-bank.no/globalassets/upload/english/publications/working-papers/2008/norges_bank_working_paper_2008_23.pdf>
22. *An investigation of financial contagion between cryptocurrency and equity markets*（MODWT 四项性质列举）. <https://www.tandfonline.com/doi/full/10.1080/23322039.2023.2203432>
23. R `wavelets::modwt`（boundary = periodic / reflection）. <https://search.r-project.org/CRAN/refmans/wavelets/html/modwt.html>
