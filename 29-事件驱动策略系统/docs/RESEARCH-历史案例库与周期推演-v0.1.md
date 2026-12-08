# RESEARCH — 历史案例库与历史周期推演（v0.1）

> 日期：2026-12-07　用途：为 `SPEC-29历史案例库与历史周期推演-v0.1.md` 提供依据
> 命题：把“每次事件推演的判断 + 真实结果”沉淀为可检索案例库，并按历史周期/相似状态给出**带区间的对照推演**，形成可校准的闭环，而不是追求单次预测正确。

---

## 1. 结论摘要

1. **目标不是更准，而是可校准**。每次输出必须留下 `prediction → outcome` 记录，才能计算 Brier / CRPS / 命中率，并逐季校准。没有回写，案例库只是日志。
2. 传统金融可拆成四层，正好对应四个面板：**周期 regime（美林 2×2 + 状态转移）→ 事件研究（CAR/条件收益）→ 估值位置（MA200/分位/ERP/CAPE）→ 结构（相关性/lead-lag/波动）**。
3. 宏观样本小、状态漂移，**历史类比（analog）比参数化点预测更稳妥**：检索相似历史片段，输出未来路径的经验分布（分位带），比单点回归更抗过拟合。
4. 美联储的公开图表体系可直接映射为前端面板：收益率曲线、通胀与 nowcast、就业/Sahm、金融条件 NFCI、政策路径（FedWatch/预测市场）、SEP 点阵（季度）。
5. 本仓库已有约 60% 底座：`event_case_library`、`half_life_calibration`（事件研究 + Optuna）、54-L1 的 `D-E04/D-G23/D-E01/D-E02/D-A11/D-J05/D-J24`、9 域 `dimension_history`、`cycle-predictor.ts` 的美林转移矩阵。真正缺口是：**长历史回填、as-of 特征快照、统一案例 schema、校准看板、前端子 tab**。

---

## 2. 传统金融方法（4 维之一）

### 2.1 周期 regime

| 方法 | 用途 | 采用方式 |
|---|---|---|
| 美林投资时钟（growth × inflation 四象限） | 资产轮动的先验 | 只作**先验/乘数**，不作方向票；四象限资产表现热力图 |
| Markov 状态转移（Hamilton） | 相位切换概率、持续期 | 用历史频数转移矩阵 + Laplace 平滑；P1 再上 HMM 平滑 |
| 领先指标组合（收益率曲线、PMI 新订单、初请、NFCI） | 相位前瞻 | 只进“相位概率”，不直接产生交易信号 |

**已知冲突**：美林时钟被批评为“事后划分容易、实时识别难”。结论：必须输出**相位概率 + 置信度**，并保留“无法判定”状态，禁止硬贴象限。

### 2.2 事件研究

- 标准做法：估计窗（如 -120~-20 日）→ 事件窗（0~+1/+5/+20/+60 日）→ 计算异常收益 AR/CAR，并按事件类型、资产桶聚合。
- 小样本需报 `n`、均值、胜率、t 统计量；样本 <8 只展示不推断。
- 现有 `half_life_calibration/event_study.py` 已实现 CAR/胜率/样本数，可直接复用；54-L1 `D-E04`（event_study）与 `D-G23`（CAR 显著性）是权威统计入口。

### 2.3 估值与位置

| 指标 | 适用 | 数据现实 |
|---|---|---|
| 价格/MA200 偏离度及历史分位 | 全资产 | K 线即可，P0 必做 |
| 60/250 日收益分位、回撤、20 日波动分位 | 全资产 | K 线即可，P0 |
| PE/ERP/CAPE | 美股指数 | 需外部长历史（Shiller/FRED），P1 |
| 实际利率（10Y TIPS） | 黄金/成长股 | FRED `DFII10`，P1 |
| MVRV/NUPL、资金费率 | 加密 | 现有数据未必齐全，缺则显式 `null` |

**已知冲突**：CAPE 对 1~3 年择时能力弱。结论：估值只做**分位/位置**，不单独产生方向。

### 2.4 相关性与结构

- 滚动 60 日相关矩阵、lead-lag 相关、相关性聚类（risk_on/risk_off 分化）。
- 54-L1 `D-A11`（rolling_correlation）与 `D-J24`（correlation_network）可直接调用；前端做热力图与“当前相关性 vs 历史分位”。
- 相关性在危机期会突变，必须标注“结构不稳定”而不是给静态结论。

### 2.5 预测图表（对标美联储）

| 美联储/官方图表 | 本系统对应 | 数据源 |
|---|---|---|
| 收益率曲线（10Y-2Y、10Y-3M） | 衰退领先面板 | FRED `T10Y2Y`/`T10Y3M` |
| 通胀走势与 nowcast | CPI/PCE YoY + 克利夫兰 nowcast | FRED + Cleveland Fed |
| 就业与 Sahm 规则 | UNRATE + `SAHMREALTIME` | FRED |
| 金融条件指数 | NFCI/ANFCI + 高收益利差 | FRED `NFCI`/`BAMLH0A0HYM2` |
| 政策路径/点阵 | 预测市场隐含 bps + SEP 点阵 | 现有 `pm_*` + 季度 SEP |
| 工业产出/产能利用 | 周期位置 | FRED `INDPRO`/`TCU` |

---

## 3. 历史类比与校准方法（4 维之二：可计算代理）

1. **相似案例检索（analog / kNN）**：把当前状态编码为向量（regime 独热、surprise z、PM 隐含 bps、MA200 z、波动分位、相关性簇），检索历史 top-k；用时间衰减 + regime 硬匹配，输出未来 1/5/20/60 日收益的经验分位。
   - 参考：CRAFT（条件 regime 类比预测，重采样完整未来路径）、相似性宏观预测（相似状态优于全样本）。
2. **收缩**：top-k 的经验分布向无条件分布做贝叶斯收缩，样本 <8 时直接退化到无条件并标 `low_n`。
3. **校准**：方向用 Brier/log-loss，区间用 CRPS/pinball，另出可靠性曲线与 ECE；必须 walk-forward，禁止全样本拟合后再回看。
4. **准入门槛**：先 shadow 记录 ≥50 个事件、Brier 相对基线改善 ≥5%，才允许进入门禁“参考”，且仍不直接下单。

---

## 4. 本仓库现状（4 维之三、四）

| 已有 | 位置 | 可复用点 |
|---|---|---|
| 事件案例库 | `event_driven/event_case_library.py` | `EventCase` 字段、按日期去重、relief/reversal 统计、历史加息周期种子 |
| 事件研究/半衰期 | `half_life_calibration/event_study.py`、`calibrator.py` | CAR、胜率、Optuna 校准 |
| 统计能力 | 54-L1 `capability_manifest.yaml` `D-E04/D-G23/D-E01/D-E02/D-A11/D-J05/D-J24` | 事件研究、CAR 显著性、条件收益、分位前瞻、滚动相关、周期频谱、相关网络 |
| 维度历史 | 9 域 `dimension_history.py` + `/fundamental/history/<module>` | trend/mean-revert z/regime switch/pct_rank |
| 美林相位 | `6-TRADING/.../v3-scenario-sim/cycle-predictor.ts` | 四象限、领先指标、转移概率结构 |
| 宏观意外值 | 18 域 `backfill_macro_surprise.py` | CPI/NFP/PPI 的 actual/forecast/surprise，365 天 |
| 预测市场 | 19 域 `pm_*` 表 | 隐含 bps、概率时序 |

**缺口**：
1. 历史深度不足（宏观意外值仅 365 天；需 FRED 长序列与资产长历史）；
2. 没有 as-of 的特征快照，容易未来函数；
3. 案例 schema 只覆盖 FOMC/黄金，未覆盖 12 个资产桶与 CPI/NFP/PMI 等；
4. 没有预测记录表与校准看板；
5. 前端无“历史周期推演”子 tab。

---

## 5. 交叉验证（5 维评分）

| 维度 | 评分 | 说明 |
|---|---|---|
| 完整性 | 8.5 | 覆盖传统金融/工程实现/仓库现状/数据缺口 |
| 可落地性 | 8.5 | 复用 54-L1 与既有案例库，新增面收敛 |
| 工程适配 | 8.0 | 只读影子、as-of、FAIL-OPEN 与现有门禁兼容 |
| 风险识别 | 8.0 | 小样本、漂移、未来函数、相关性突变均已列 |
| 创新性 | 7.5 | analog + 校准闭环，非新模型堆叠 |
| **综合** | **8.1 / 10** | 进入 SPEC；P0 先解决数据与 as-of，算法后置 |

**矛盾项**：
- 传统金融强调“周期可解释”，工程侧样本不足以稳定估计 → 采用“概率 + 分位带 + 低样本降级”。
- 美联储点阵是季度低频，预测市场是高频 → 政策路径面板以 PM 为主、SEP 作背景，不混为同一口径。

---

## 6. 可落地结论

1. 新建 **案例库 + 特征快照 + 预测记录/结果** 三张逻辑表（P0 先 JSONL，P1 迁 DAL）。
2. 计算全部走 54-L1 与既有 `event_study`，29 只做编排与组装，禁止另写统计实现。
3. 前端新增 `?tab=cycle`，展示“现状输出 / 历史类比 / 周期先验 / 校准诊断”四块，并明确标注“影子、不参与实盘”。
4. Agent 只消费确定性层产出的紧凑上下文（regime、top-k 统计、分位区间、校准误差），不得自行发明方向。

---

## 7. 参考来源

- Federal Reserve, FOMC Minutes (2026-09-16)：通胀与政策背景（PCE 3.8%、核心 3.4%）。
- Philadelphia Fed, Survey of Professional Forecasters 2026Q1：专业预测者通胀路径。
- Federal Reserve 2026 Stress Test Scenarios：利率路径基准。
- CRAFT: Conditional Regime Analog Forecasting with Trajectories (arXiv 2608.09534)。
- A Note on Testing AR and CAR for Event Studies (UZH working paper)。
- A similarity-based approach for macroeconomic forecasting (JRSS-A 2020)。
- 本仓库既有：`RESEARCH-传统金融事件驱动与周期波动-v0.1.md`、`RESEARCH-周期regime与三底leadlag-v0.1.md`、`RESEARCH-金融理论深化汇总-v0.1.md`、`SPEC-29-PM准确性与预期差-N4-v0.1.md`。
