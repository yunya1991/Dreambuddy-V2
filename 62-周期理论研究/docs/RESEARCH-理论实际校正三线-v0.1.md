# RESEARCH — 周期三线（理论 / 实际 / 校正预测）与跨周期嵌套校正（v0.1）

> 日期：2026-12-19　对象：`/dashboard/cycle` 曲线 Tab（40 P1b `theory_cycle.json`）与云端同页
> 命题：周期视图是否应补齐「理论值 / 实际值 / 校正预测值」三条不同颜色的曲线；校正用什么算法；下级（库存）周期能否校准上级（中/长）周期的拐点位置
> 口径：只做形态/相位，不做价格目标、不产方向票；证据分级 **A**=同行评审/官方一手，**B**=央行/机构/研报，**C**=复盘/媒体/本仓实现，**D**=待核实

---

## 一、问题与现状诊断

### 1.1 用户判断成立

三条线目前**只在减半分支存在**：宏观三层（库兹涅茨 / 朱格拉 / 基钦）只有一条「实际」（CF 带通分量）+ 一个「均长外推时间窗」。理论值与校正预测值缺失。

### 1.2 实测现状（本地 `theory_cycle.json`，2026-12-19T14:59Z，契约 v0.7.0）

| 层 | 理论值 | 实际值 | 校正预测值 | 判定 |
|---|---|---|---|---|
| 康波 | 人工相位带（无数值曲线） | 无 | 无 | 按契约只允许 `background_label`，**不补曲线** |
| 库兹涅茨 | 无 | CF 带通 480 点 / 3 轮 / 均长 16.08y | 仅「均长/2 ± 均长/4」时间窗 | 缺 2/3 |
| 朱格拉 | 无 | 320 点 / 8 轮 / 8.38y | 同上 | 缺 2/3 |
| 基钦 | 无 | 库存同比 + 销售同比 406 点 / 6 轮 / 5.62y | 相位窗 | 缺 2/3 |
| 减半（基钦分支） | PCHIP 预注册曲线 | 收盘 970 天归一 | 有界相位 δ + 幅度 β | 唯一齐三线 |

### 1.3 已暴露的三个缺陷（实测，不是推测）

1. **校准触界被当成"已生效"**：减半 `calibration.at_bound=true`（δ=+120d、β=+0.15 双双顶界），`improvement_pct=57.7`、`credibility=low`。触界意味着「理论模板与实际严重错位」，现在页面却渲染成"校准已生效"，容易被读成"理论被验证"。
2. **一致性违例不传导**：基钦均长 5.62y 超出 3–5y，`nesting.consistent=false`（偏差 68.8%），但 `degraded=false`、`gate=ok`，页面只在小字里提一句。
3. **三线口径不统一**：减半用 min-max 形态 + 天为单位；宏观层用 CF 分量 + 月为单位；配色、评估指标、可信度分级都不同源，用户无法横向比较"这一层理论靠不靠得住"。

---

## 二、传统金融的「三条线」：六个正统范式

### 2.1 NBER 参考周期形态 = 理论线的原始定义 [S20][S21]

Burns-Mitchell《Measuring Business Cycles》把每轮周期切成 9 个阶段（初谷 / 扩张三段 / 峰 / 收缩三段 / 终谷），取各阶段的**平均 standing**，全周期均值恒定为 100。这样既消除轮间趋势，又保留轮内趋势，得到「参考周期形态」[S21]。

含义：**"理论值"不是一条随手画的正弦，而是"相位对齐后的典型形态"**；尺度必须统一（100 或 z-score），否则三条线不可比。

### 2.2 OECD CLI：归一化 + 幅度调整 + 领先期优化 = 校正线的工业实现 [S22][S23]

- 归一化：减均值、除以平均绝对偏差、加 100 [S22]；
- **幅度调整（amplitude adjusted）**：把合成指标的幅度重标定到去趋势参考序列的幅度，这是 OECD 首选形式，也是做领先期优化的形式 [S22][S23]；
- **领先期优化**：以互相关峰值与中位 lead 定标，目标 lead 6–9 个月且方差小 [S22]；
- 转折点：简化 Bry-Boschan（本仓已用）。

含义：**「幅度校正 β + 相位校正 δ」是正统组合**，与减半分支现有实现同构——差别在于我们缺"幅度标准化"和"多序列共同校准"。

### 2.3 状态空间 / 随机循环：理论=先验，实际=观测，校正=后验 [S24][S25][S26]

- Clark (1987) UC 模型：产出 = 随机趋势 + 随机循环，MLE/Kalman 分离 [S24]；
- Eurostat：多变量 UC + 共同循环 ≈ 带通，且**各序列的 cycle shift（相位差）作为参数同时估计** [S25]；
- Harvey / Steel / Trimbur（Bayesian）：**允许把"周期时长的先验观念"写进 prior**，后验给出循环与转折点 [S26]。

含义：三线可以获得严格的统计学身份——理论线是 prior（文献周期先验），实际线是观测，校正线是后验/一步预测。这比"三条线各自拍一个规则"更可辩护。

### 2.4 实时 vs 修正（vintage）：实际线必须标口径 [S27]–[S31]

- Orphanides (2001)：用修正后数据评估政策规则会系统性误导，实时信息才可操作 [S27]；
- Orphanides–van Norden / Norges Bank：实时缺口与最终估计差异大 [S28]；
- IMF WP/19/200：实时缺口才是政策相关口径 [S29]；
- 欧元区：实时缺口与最终估计相关系数平均仅 0.44，含事后信息的滤波估计 0.66 [S30]；
- BoC SWP 2016-28：实时修正性质可改善但不可消除 [S31]。

含义：实际线必须标 `real_time`，并记录后续修订；**不能把实时 CF 分量当"事实"**。

### 2.5 后处理再校准（MOS / EMOS）：校准必须自带校准检验 [S32][S33]

- MOS：用观测对模型输出做回归（偏差校正）[S32]；
- EMOS：均值 = 线性回归（偏差校正加权），方差 = c + d·S²；用 **PIT / rank histogram** 检验 calibration，用 **CRPS** 打分 [S33]。

含义：只换一条线的不是校准。**必须引入 PIT/KS 作为可信度依据**，而不只看 MAE 改善。

### 2.6 预测组合与实时评估 [S34][S35]

Bridge / MIDAS / DFM nowcasting 的标准做法是**伪实时（pseudo real-time）滚动回测** + HLN 修正的 Diebold-Mariano 检验 [S34][S35]。

含义：校正预测值必须做滚动 origin 的样本外评估，并与 naive（persistence / 均长外推）比较；DM 检验防止"改善是噪声"。

### 2.7 明确不做：HP 滤波当理论 [S36][S37]

Hamilton (2018)：HP 用未来信息、端点伪动态、λ 无数据依据，随机游走上会造出「可预测的伪周期」[S36][S37]。

含义：沿用 CF 带通 + 端点降级；**理论线不得用 HP 趋势冒充**。

---

## 三、跨周期嵌套：上级拐点能否被下级校准

### 3.1 理论出处（用户提出的关系是正统的）

- 熊彼特「三周期嵌套」：一个康波长波内含 **6 个朱格拉（7–10y）与 18 个基钦（3–4y）** 短波，即 **1 朱格拉 ≈ 3 基钦** [S38][S39]。本仓契约参数 `nesting.ratio = 1:3:6:18` 与此一致。
- 熊彼特自述其"第三次近似"就是三个同时运行的周期叠加图 [S39]。
- 但 NBER 综述同时指出：数据**不支持**「主要/次要周期成组出现的严格周期性」，单轮振幅、时长、扩散度差异极大 [S38]。

**结论**：嵌套是**先验结构**，不是已被证实的周期律。必须作为"待检验假设 + 显著才启用"，不能硬套。

### 3.2 三条可检验假设（H1–H3）

| 假设 | 表述 | 检验 | 不通过处置 |
|---|---|---|---|
| **H1 数量嵌套** | 一个朱格拉内基钦峰（或谷）数 ≈ 3 | 按确认转折点计数，均值与 [2,4] 区间比较 | 该项 `supported=false`，禁用下级校准 |
| **H2 峰值对齐** | 朱格拉峰值落在本轮内三个基钦峰值之一 | 命中率 vs 随机基线 1/3，bootstrap p 值 | 同上 |
| **H3 相位锁定** | 相位差 Δθ = θ_j − θ_k/3 的圆分布集中度显著 | circular concentration R + Rayleigh/bootstrap 检验 [S40] | 同上 |

样本约束（实测）：库兹涅茨 3 轮 / 朱格拉 8 轮 / 基钦 6 轮。H2 的样本量约 8 次事件，**只能做弱证据**，因此设计上必须"默认关闭、显著才开"。

### 3.3 「中周期最高点在三个高点中的任意一个」怎么用

用户观察的关键点在于：**峰值不是固定落在第 2 个基钦峰，而是三者之一**。因此正确的产物不是"预测第几个"，而是：

1. 列出本轮内三个基钦峰作为**候选集**；
2. 给三个候选各自一个**概率**（依据：距均长偏差、下级峰值振幅、锁相残差）；
3. 每确认一个基钦峰，就**收缩候选集**（已过去且未被选中的候选降权），上级相位窗随之收窄。

这在统计上等价于「离散状态上的贝叶斯更新」：先验是均长外推窗，似然来自下级转折点确认，后验是收窄后的窗口 + 候选概率。相比现有"均长/2 ± 均长/4"的固定窗，**信息更多、可解释、可复盘**。

### 3.4 学术支撑：跨尺度相位同步是可测的

Bruzda (2015) 用连续小波分解欧洲 GDP/IP 周期，逐尺度计算**幅度相关**与**相位锁定（phase locking）**，发现 1987 年后多国相位锁定显著增强 [S40]。小波相位-频率斜率还用于给出 lead/lag 的时滞估计 [S41]。

含义：H3 有成熟的度量工具（circular statistics + wavelet coherence），**不必发明新指标**；但要注意跨尺度相位关系随时间漂移（[S40] 显示前后样本差异大），所以要**滚动窗口重估**，不能一次定死。

### 3.5 红线

- 跨周期校正只输出「上级拐点时间窗 + 候选概率」，**不输出方向、不输出价格**；
- 基钦/减半仍 `counts_weight=false`，上级周期也不能因为下级"确认"就提升计权；
- 康波仍禁止滤波/自算相位，**不做康波被下级校准**（只有人工相位表）；
- H1–H3 任一不显著 → 该层退回独立模型（现状），并在页面上显式写"嵌套关系未通过检验"。

---

## 四、三线的可审计定义

| 线 | 定义 | 输入 | 看当期数据？ | 用途 | 禁止 |
|---|---|---|---|---|---|
| **理论 T(t)** | 契约先验模板：周期 P 取带通中点、相位锚 φ 取最近确认转折点、幅度归一 1σ | 契约 + 历史转折点 | **否** | 先验参考、可预注册 | 不得拟合当期、不得出目标价 |
| **实际 A(t)** | CF 带通分量（real-time），末端 6 期低置信 | DAL 观测 | 是 | 观测口径 | 不得当"事实"，须标实时 |
| **校正 C(t)** | `C = w·(α + β·T(t−δ)) + (1−w)·A_naive`，δ/β/w 有界 | T、A、naive | 是 | 后验路径 | 不得越界、不得无检验生效 |
| **预测 F(t+h)** | C 的后验路径 + 残差分位带（fan） | C、残差 | 是 | 相位窗/形态 | h ≤ P/4，不给价格/方向 |

**可区分性三问**（必须能回答，否则该层不画校正线）：

1. T 与 0 有无差异（理论是否有形态）；
2. C 是否优于 T（校正是否真的改善）；
3. C 是否优于 naive（是否胜过"上期值/均长外推"）。

---

## 五、算法候选与取舍

| 方法 | 优点 | 缺点 | 本项目结论 |
|---|---|---|---|
| 谐波模板 + 相位/幅度网格搜索 | 可解释、无样本量要求、与减半同构 | 形状过于对称 | **P1 采用**（理论线 + 横向校正） |
| NBER 平均形态模板（reference-cycle pattern） | 正统、形状真实 | 需 ≥3 轮，仅勉强够 | **P2 作对照/稳健性** |
| Kalman/UC 随机循环（含 P 先验） | 统计最正规、天然支持实时更新 [S24][S26] | 端点处理复杂，易与"理论"混同 | **P3 可选升级** |
| EMOS / PIT 校准评估 | 有严格检验 [S33] | 只评不产路径 | **P1 作为评估器** |
| 跨尺度锁相 + 候选概率 | 信息增量最大（用户提案） | 样本极少（8 次事件） | **P2，显著才启用** |
| 深度学习/大模型预测 | — | 样本 <20 轮，必然过拟合 | **不做** |

---

## 六、契约兼容性

| 层 | allowed | 三线可否画 | 说明 |
|---|---|---|---|
| 康波 | `background_label` | ❌ 数值曲线 | 只保留人工相位带 + 可选 log 价格背景 |
| 库兹涅茨 | `phase_prior` + `background_label` | ✅ | 相位先验允许，数值线属形态展示 |
| 朱格拉 | `phase_prior` + `background_label` | ✅ | 同上 |
| 基钦 | `background_label` + `shadow_record_only` | ✅ 但必须标"不计权" | `counts_weight=false` 显式渲染 |
| 减半 | `background_label` + `shadow_record_only` | ✅ 已有 | 统一到同一三线 schema |

不改任何 `allowed/forbidden`；若需新增 `three_line_protocol` 字段，走人工 PR + `reviewed_by`。

---

## 七、缺口清单（→ SPEC 输入）

| 编号 | 缺口 | 优先级 |
|---|---|---|
| G1 | 宏观三层无理论线 | P0 |
| G2 | 宏观三层无校正预测线（只有时间窗） | P0 |
| G3 | 校准触界未降级、被当"已生效"展示 | P0（缺陷修复） |
| G4 | 一致性违例不传导到 gate/confidence | P0（缺陷修复） |
| G5 | 三线尺度/配色/评估指标不统一 | P1 |
| G6 | 无 PIT/DM/naive 对照，无法判断校准真伪 | P1 |
| G7 | 无跨周期嵌套检验与候选概率 | P2 |
| G8 | 实际线未标 real_time / 未跟踪修订 | P1 |
| G9 | 云端产物版本与数据截止未纳入验收 | P1 |

---

## 八、来源

| 编号 | 来源 | 等级 |
|---|---|---|
| S20 | [Burns & Mitchell, Measuring Business Cycles（参考周期形态，均值=100）](https://www.nber.org/chapters/c2979.pdf) | A |
| S21 | [NBER：九阶段平均 standing 与轮间/轮内趋势处理](http://www.nber.org/chapters/c10377.pdf) | A |
| S22 | [OECD System of Composite Leading Indicators（归一化/Bry-Boschan/lead 6–9 月）](https://core.ac.uk/download/pdf/24068280.pdf) | A |
| S23 | [OECD CLI FAQ（amplitude adjusted 为首选形式）](https://read.oecd-ilibrary.org/en/data/insights/data-explainers/2024/04/composite-leading-indicators-frequently-asked-questions.html) | A |
| S24 | [NBER w26750：Clark (1987) UC 模型与趋势-循环分解](https://www.nber.org/papers/w26750.pdf) | A |
| S25 | [Eurostat：随机共同循环模型（含 cycle shift 联合估计）](https://ec.europa.eu/eurostat/documents/3888793/5829057/KS-AN-03-056-EN.PDF/a5e9513d-d35c-4006-9f2a-1d5c4dbfecdd) | A |
| S26 | [Harvey/Steel/Trimbur：Bayesian Trends and Cycles（周期时长可作先验）](https://repub.eur.nl/pub/6913/EI2005-27.pdf) | A |
| S27 | [Orphanides, Monetary Policy Rules Based on Real-Time Data](http://legacy.bfistage.com/wp-content/uploads/2.pdf) | A |
| S28 | [Norges Bank：实时产出缺口（因子模型，实时 vs 最终）](https://www.norges-bank.no/globalassets/upload/english/publications/working-papers/2008/norges_bank_working_paper_2008_23.pdf) | A |
| S29 | [IMF WP/19/200：欧洲实时产出缺口的信息含量](https://www.elibrary.imf.org/view/journals/001/2019/200/article-A001-en.xml) | A |
| S30 | [Barrell/Hurst/Mitchell：实时与最终缺口相关 0.44 / 滤波 0.66](https://ec.europa.eu/economy_finance/events/2006/workshop220906/barrell_hurst_mitchell_en.pdf) | B |
| S31 | [BoC SWP 2016-28：实时缺口的修正性质](https://www.bankofcanada.ca/wp-content/uploads/2016/06/swp2016-28.pdf) | A |
| S32 | [Glahn 2009：MOS 不确定性估计（PIT 直方图）](https://www.weather.gov/media/mdl/Glahn2009MOSUncertainty.pdf) | B |
| S33 | [Gneiting et al. 2005：EMOS 与最小 CRPS、PIT/rank histogram](https://sci-hub.box/storage/zero/2241/3847d766aa567ef817d125075512dda1/gneiting2005.pdf) | A |
| S34 | [Bundesbank：MIDAS 与 bridge equations](https://www.bundesbank.de/resource/blob/703856/08713df26804d95c5fc4e0a94d18bada/472B63F073F071307366337C94F8C870/2014-10-21-dkp-26-data.pdf) | A |
| S35 | [nowcast：伪实时回测 + HLN 修正 Diebold-Mariano](https://charlescoverdale.github.io/nowcast/) | B |
| S36 | [Hamilton 2018：Why You Should Never Use the Hodrick-Prescott Filter](https://econweb.ucsd.edu/~jhamilto/hp.pdf) | A |
| S37 | [Cambridge 2024：Hamilton 回归滤波 vs HP 再检验](https://www.cambridge.org/core/services/aop-cambridge-core/content/view/77F7518BE922781DC9EE963516732615/S136510052400018Xa.pdf/div-class-title-is-the-hamilton-regression-filter-really-superior-to-hodrick-prescott-detrending-div.pdf) | A |
| S38 | [NBER w3863：熊彼特"多波同时运行"及数据对严格周期性的质疑](https://www.nber.org/papers/w3863.pdf) | A |
| S39 | [金泽大学 DP：熊彼特第三次近似（1 康波 = 6 朱格拉 = 18 基钦）](https://econ.w3.kanazawa-u.ac.jp/common/doc/DiscussionPaper/23.pdf) | B |
| S40 | [Bruzda 2015：欧洲商业周期的幅度与相位同步（小波，相位锁定）](https://moscow.sci-hub.se/4494/e5f3e02a5e37094a7f3f8a285d6e1093/bruzda2015.pdf) | B |
| S41 | [小波相位-频率斜率给出 lead/lag 时滞](https://www.worldscientific.com/doi/suppl/10.1142/8431/suppl_file/8431_chap01.pdf) | B |

内部引用：[RESEARCH-周期曲线与页面重构-v0.1.md](./RESEARCH-周期曲线与页面重构-v0.1.md) §二/§六、[SPEC-62-减半实际偏差与校准-v0.1.md](../SPEC-62-减半实际偏差与校准-v0.1.md)、[theory_contract.v1.json](../theory_contract.v1.json)、`40-周期神经网络系统/scripts/p1b_theory_cycle.py`、`40-周期神经网络系统/scripts/halving_theory.py`、`3.1-FRONTEND/src/components/features/cycle/CycleMacroRows.tsx`、`.../CycleHalvingBranch.tsx`。

---

## 九、结论

1. 三线应补齐，且**理论线必须"不看当期数据"**，否则它和校正线无法区分；
2. 校正的正统做法是「相位 δ + 幅度 β + 组合权重 w」的有界部分调整，**必须配样本外评估与 PIT 检验** [S22][S33]；
3. 用户提出的跨周期嵌套校正**有理论出处（1 朱格拉 ≈ 3 基钦）[S38][S39]**，且可用锁相/候选概率实现，但样本只有约 8 次事件，**必须"显著才启用"**；
4. 现有两处缺陷（触界当生效、违例不传导）应在同一轮修复，否则三线只会把错误放大。
