# RESEARCH — 事件驱动理论：可计算代理与 29 落地（v0.1）

> 日期：2026-11-30　用途：为 `SPEC-29二层门禁与新闻驱动-v0.1.md` §5/§6 提供"可计算代理"依据
> 定位：前序 `RESEARCH-传统金融事件驱动与周期波动-v0.1.md` 回答"缺什么"，本文回答"怎么算、用什么数据、怎么回放"
> 边界：只研究门禁/平仓；不改变 D1–D12；29 仍禁止开仓
## 1. 结论摘要

1. **方向与强度分离**：矩阵只给方向，四维代理只调强度；同一新闻只计权一次，禁止矩阵、23 反射性、29 news 维三重计权。
2. **surprise 已有半成品**：18 域 `cesi_history.py` 已实现 `(actual−forecast)/σ₁₂`，可复用；但 `forecast` 缺失时回退 `previous`，会把环比变化误当预期差，必须带 `quality`。
3. **credibility 可算但数据最缺**：actor 层级、90 天首次性、制度化措辞、T+5 落实四项中，当前只能稳定拿到"重复性/印证数"。
4. **capacity 是政策事件的核心**：11-27 国常会后官媒口径 ETF 净申购近 8,000 亿元、回购增持近 600 亿元；11-30 两融保证金 100%→80%。"政策底≠市场底"本质是 capacity 与 positioning 的时滞。
5. **positioning 加密侧齐全、股票侧缺失**：18 已有资金费率/OI/多空比/COT/期权；缺 ETF 份额、两融余额、A 股持仓分位。
6. **CAR 口径要对齐**：54 D-G23 是**均值调整 CAR**（估计窗 -120,-20），不是市场模型；指数级事件需补基准与 beta 传导。
7. **持有期不能只看 0.75/0.55**：滞回解决"是否激活"，持有期由半衰期 + 时间止损 + 反转信号独立治理。
8. **回放要事件时间切分**：purged walk-forward + embargo≥5 交易日 + 按 event_id 分组；指标看"避免损失−错失收益−成本"。
9. **当前样本功效不足**：BTC 24h 可评估样本仅 8–11 条，放宽阈值的结论应标"低功效"，先扩 90 天归档与跨资产池。
## 2. 事件驱动交易逻辑

### 2.1 收益来源与决策式

**符号约定（一律为「持仓空间」：正 = 对当前持仓有利）**

- `p` = 到期前出现有利路径的概率；`G = E[收益 | 有利] ≥ 0`；`L = E[亏损 | 不利] ≥ 0`（**幅度取正值**）
- `c` = 单边成本（手续费 + 滑点 + 冲击），单位为收益分数
- **方向铁律**：做空持仓遇利多新闻时，"不利" = 价格上涨。所有 `G/L` 必须由**持仓收益**（已含方向符号）计算，禁止直接用标的涨跌幅代替；做空须先取反。

```
E[R_hold]    = p·G − (1−p)·L − c
年化          = (1 + E[R_hold])^(365/h) − 1      # 要求 E[R_hold] > −1；按同分布独立复利近似
日时间价值    = E[R_hold] / h                    # 算术摊销近似（非复利），h = 持有天数
29 动作价值（平仓相对持有到期的净收益）：
AV_close     = E[避免的损失] − E[错失的收益] − 平仓增量成本
             = (1−p)·L − p·G − c_close
仅当 AV_close > 0 且 strength ≥ 0.75（on）才平仓；0.55–0.75 为滞回保持区（已激活时只保持、不平）
```

**必须避免的三种错误（本次公式审计结论）**

1. **条件概率口径混用**：原式 `P(不利>成本)·E[不利|不利]` 中概率按"超过成本"条件、期望却按"只要不利"条件，两个口径不一致，会系统性高估 `AV_close`。应统一为 `(1−p)·L`（L 为无条件条件于不利的幅度），或整体改为 `E[L·1{L>c}]`。
2. **成本重复扣减**：若 `E[R_hold]` 已含 `−c`，则 `AV_close` 只能扣**平仓相对持有到期的增量成本**（如提前平仓的额外冲击）；否则同一笔成本被扣两次，平仓被过度抑制。
3. **方向反转**：`strength` 与 `AV_close` 必须用同一个"反向"定义（与持仓方向相反的那一侧风险）；做空持仓的正收益来自下跌，`G/L` 需按持仓收益镜像。

**门槛一致性**：`strength ≥ on` 中的 strength 应取**与持仓方向相反的融合强度**，且与 `AV_close` 采用**同一持有期 h**（半衰期衰减后的强度 vs 同期收益分布），否则阈值与价值不同期。

### 2.2 三个价格来源

| 来源 | 含义 | 可计算代理 | 29 用法 |
|---|---|---|---|
| catalyst | 新信息到达 | surprise、credibility | 决定是否激活门禁 |
| mispricing | 价格未充分反映 | pre-event CAR/历史同类 CAR、priced-in ratio | 决定"追"还是"等回撤" |
| forced flow | 被动/被迫交易 | 指数权重×AUM、ETF 申赎、两融平仓、赎回 | 决定冲击方向、持续期与反转点 |

### 2.3 宏观/政策 vs 公司事件

| 维度 | 宏观/政策 | 公司（财报/并购/产品） |
|---|---|---|
| 频率 | 低（月度/事件） | 高（季度/不定期） |
| 预期基准 | 有 consensus（CPI/NFP/FOMC）；政策无 | analyst consensus / SUE |
| 信息精度 | 低（措辞、细则） | 高（数字、条款） |
| 横截面 | 广（按 beta/桶传导） | 窄（个股，不外溢） |
| 主导效应 | 公告日溢价、政策底时滞、反转 | PEAD、并购价差收敛 |
| 持仓数据 | COT/ETF/两融（滞后） | 期权 OI、空头兴趣、大宗 |
| 29 用法 | 类别级 veto+平仓，需 capacity/credibility | 只作用命中 symbol，禁止外溢 |

### 2.4 概率、时间价值、拥挤度

- **成功概率** `p ≈ clip(0.30+0.40·C+0.30·Cap,0,1)`；并购用 `p_break_even = spread/(offer−break_px)`。
- **时间价值**：日时间价值<资金成本 → 不持有；政策事件不能用"方向对"替代"路径可承受"。
- **拥挤度**：`L_eff=L·(1+λ·crowd)`；平仓冲击 `≈0.5·spread+k·σ_d·sqrt(size/ADV)·(1+crowd)`；crowd>0.8 分批。
## 3. 四维代理：定义、公式、数据、降级

### 3.1 surprise（预期差）

| 场景 | 公式 | 数据字段 | 更新 | 缺失降级 |
|---|---|---|---|---|
| 宏观数据 | `z=(actual−consensus)/σ₁₂`，σ₁₂=最近 12 次 surprise 标准差（≥6） | 18 `econ_calendar.actual/forecast`、`mm_events.payload_json` | 发布时 | `forecast` 回退 `previous` → `quality=0.3`、`abs(z)` 截断 1；无 actual → 0.5 |
| 政策/地缘 | `z_text=clip(z(importance)/2,0,1.5)×N×(1−priced_in)`；`N=1/(1+n₉₀)^0.5` | importance、published_at、90 天归档同 (actor,action,object) 计数、pre_event_return | 事件时+T+1 | 无归档 → N=0.7；无 pre-event → priced_in=0.3 |
| 财报 | `SUE=(EPS−EPS₋₄)/σ(前 8 季 surprise)` | EPS/consensus（需补）、文本"超/低于预期+幅度" | 发布时 | 仅文本 → ±0.5·置信度，标 `text_only` |

> `event_driven_strategy._score_surprise` 已消费 `actual/expected/surprise_sigma`；`cesi_history.compute_cesi` 已实现标准化。缺口是 `forecast` 质量标记与政策类无 consensus 代理。

### 3.2 credibility（可信度）
```
C = A × (0.50+0.50·N) × (0.60+0.40·I) × (0.70+0.30·F)
A: 1.0 中央/国务院/政治局；0.9 央行/证监会/汇金/财政部；0.75 部委/交易所；
   0.5 地方政府/行业协会；0.4 媒体/研报；0.2 自媒体/未署名
N=1/(1+n₉₀)^0.5；I 制度化（通稿/文件号/立法/预算/常设=1，部门表态=0.6，转述=0.3）；
F 为 T+5 落实（公告金额/ETF 流入/细则=1，部分=0.5，无=0）
```

- 数据：actor 用标题/正文关键词表；N 用 90 天 `semantic_events.jsonl` 实体+动作相似；F 由事件后 5 日回填。
- 降级：actor 缺失 → A=0.4 且只收紧；归档不可用 → N=0.7；无落实数据 → F=0.5（不惩罚）。
- 判读：C<0.4 视为"喊话"只收紧；C≥0.7 且首次 → 可提高持有窗与强度上限。

### 3.3 capacity（承接能力）

```
Cap = 0.40·Cap_size + 0.30·Cap_flow + 0.30·Persistence
Cap_size = clip(log1p(announced_amount/ADV₂₀)/log1p(10),0,1)
Cap_flow = clip(0.5+0.25·z(5d ETF/北向净流入,60d),0,1)
Persistence: ≤1d 0.2；1w 0.4；1m 0.6；6m 0.8；常设 1.0
政策专用：Δ杠杆=1/m_new−1/m_old；理论增量≈Δ杠杆×融资余额，再按流通市值归一
```

| 场景 | 数据 | 更新 | 降级 |
|---|---|---|---|
| 财政/产业 | 公告金额、项目规模、ADV₂₀ | 事件时 | 无金额 → 只用 flow/持续性，Cap≤0.5 |
| 货币/两融 | 降准×存款、降息×存量贷款、融资余额、保证金比例 | 事件/日 | 缺两融 → ETF flow 代理 |
| 救市/国家队 | ETF 净申购、回购增持、平准基金规模 | 日/周 | 缺 → 0.4 并缩短持有窗 |

> 案例锚：2026-11-27 国常会（新华社：上证 +3.73%、深成 +7.24%、创业板 +11.61%、科创综指 +14.21%；10 月以来 ETF 净申购近 8,000 亿元、回购增持近 600 亿元）；11-30 两融保证金 100%→80%（中国日报）。**用户口径"科创50 +15%、成交 2 万亿、IV 40→42"待核实。**

### 3.4 positioning（拥挤度）

```
crowd = 0.40·pct(z(非商业净持仓/OI,260d)) + 0.20·pct(funding_rate,90d)
      + 0.20·pct(ETF 份额 20d 变化) + 0.20·pct(多空账户比,90d)
crowd>0.80 拥挤多；<0.20 拥挤空；0.5 中性
```

| 市场 | 数据（现状） | 频率/滞后 | 降级 |
|---|---|---|---|
| 加密 | 18 `okx_derivatives`（funding/OI/多空比/主动买卖）、`long_short_ratio`、`deribit_options`（IV/PCR） | 分钟–日 | 缺 → 0.5，平仓分批 |
| 美股/商品 | 18 `cftc_cot`（非商业净持仓、OI） | 周/约 3 天滞后 | 缺 → 价格分位代理 |
| A 股 | 两融余额、ETF 份额、北向（需补） | 日 | 缺 → 0.5，不据此加码平仓 |
| 通用 | 价格 20d 分位、成交额分位 | 日 | 始终可用 |

**用途**：crowd 只降低"追单/满仓"倾向，不单独构成方向；crowd 高时平仓分批、放宽滑点预算。
## 4. CAR、漂移与反转

| 项 | 建议 | 说明 |
|---|---|---|
| 估计窗 | [-120,-21] 交易日 | 前置 20 日 gap 防预期污染；加密用 24h K |
| 收益模型 | 市场模型 `AR=R−α−βR_m` | 基准 BTC/SPX/CSI300；54 D-G23 是均值调整，需补基准版 |
| 事件窗 | 1d/3d/5d/20d；日内 4h/24h | 政策/地缘 1–5d；财报 5–20d |
| 聚合 | CAR→CAAR，按事件日 cluster | 重叠窗口 block bootstrap |
| 显著性 | Patell z、BMP z（D-G23 已实现） | 事件数<30 降级 `events_lt_30` |
| 多重检验 | 同族 BH FDR q=0.10；新因子 t>3 | Harvey-Liu-Zhu 门槛 |

| 日期 | 含义 | 观察窗 | 典型反应 |
|---|---|---|---|
| T_announce | 会议/通稿/表态 | [0,1]、[0,3] | 首日脉冲最大，常伴过度反应 |
| T_effective | 细则/资金/生效日 | [0,5]、[0,20] | 看 capacity 兑现；未兑现则回吐 |

| 延续（维持门禁/持有） | 反转（减仓/退出） |
|---|---|
| C≥0.7 且首次制度化 | 同口径事件 90 天内 ≥3 次且无新增资金 |
| Cap≥0.6，T+5 落实 | Cap<0.3，只有表态无落地 |
| crowd<0.80 | crowd>0.85 |
| pre-event CAR<1×历史均值 | priced-in ratio>1.2（已透支） |
| 指数级 CAR 未超 2σ | 单日 CAR>2σ 后 30m 反向 |

**实证锚**：宏观公告日溢价 1958–2009 年均 11.4bp vs 其他日 1.1bp、>60% ERP 集中于公告日；FOMC 前 24h 标普日均 +49bp（1994–2011）；PEAD 经典 60 日约 2%，2020 后大盘股 60 日约 1.99%（学位论文，待复核）；指数纳入公告日 +3–4%、生效后回吐（近年约 +1%）；政策底→市场底中位约 58 个交易日（28–134，前序调研，待核实）。
## 5. 持有期与平仓时点

| 事件类别 | 半衰期 | 建议持有窗 | 时间止损 | 反转/退出信号 |
|---|---|---|---|---|
| monetary_policy | 72h | 24–72h | 72h 或下次讲话 | 2y 收益率反向>1σ；priced-in>1 |
| macro_data | 24–48h | 4–24h | 48h | 首日>1.5×历史均值且 30m 回吐>50% |
| geopolitical escalation | 24–72h | 1–5d | 5d | 停火/和谈；油金同向破裂 |
| trade_policy / sanctions | 48–120h | 3–10d | 10d | 谈判/豁免；capacity 未落地 |
| fiscal / policy_support | 72h | 5–20d | 20d | 资金落实<50%；crowd>0.85 |
| financial_stability | 24h（急性） | 1–5d；救助 5–20d | 20d | 信用利差回落、流动性恢复 |
| crypto_specific | 12–24h | 4–24h | 24h | funding 回归、ETF 流转负 |
| earnings | 24h | 5–20d（大盘 1–5d） | 20d | 下一季预告；SUE 被修正 |
| regulation / product_tech | 24–72h | 1–5d | 5d | 上诉/和解；发货或订单证伪 |
| capital_action（并购） | 价差驱动 | 至交割/破裂 | 预计交割+10d | 监管否决、融资失败 |

**与 0.75/0.55 配合**：0.75 只决定"开始拦/平"，0.55 只决定"停止新增动作"；**持仓退出独立**——即使 S≥0.55，触发时间止损或反转信号也应平仓；S<0.55 后不再因该事件新平仓，残余风险交回 50/13。
## 6. 映射到 29 与 A/B 回放

| 代理 | 文件/字段/函数 | 现状 | 需补 |
|---|---|---|---|
| actor | `news_event_source.py` 新增 `_actor_of(item)`；`NewsTarget.actor` | 无 | 39 `hot_news` 增 `tags.actor` |
| surprise（宏观） | `event_driven_strategy._score_surprise`；复用 `18/.../cesi_history.compute_cesi` | 有 | forecast 质量标记；`mm_events.payload_json` 覆盖率核实 |
| surprise（政策） | `news_event_source._surprise_proxy`；`NewsTarget.surprise` | 无 | 90 天归档计数、pre_event_return |
| credibility | `news_event_source._credibility` → `event_gate_runner._events_payload` 写 `credibility` | 无 | actor 表、制度化词表、T+5 落实回填 |
| capacity | `news_event_source._capacity`（金额正则取 `body_ref` 正文）；`VetoState.targets[].capacity` | 无 | 公告金额、ETF 净流入、两融余额 |
| positioning | 新增 `event_positioning.py`，读 18 `okx_derivatives/long_short_ratio/cftc_cot/deribit_options`（经 19 DAL） | 采集有、策略未用 | 股票 ETF 份额、A 股两融 |
| CAR | `event_evidence_pack.py` → 54 `run_capability("D-G23", est_window=(-120,-21), event_window=(0,5))`；`stat_baseline.py` | 未接线 | 市场模型/基准 beta 版 |
| 持有/退出 | `direction_strength.py` 状态机；`event_gate_runner._target_payload` 的 `pulse.half_life_h`；`event_gate_closes.jsonl` 回填 `px_1h/4h/24h` | 部分有 | 分事件 half-life、时间止损 |
| regime | `event_asset_matrix.sign(..., regime=None)` | 静态 | `risk_on/off × easing/tightening` 标签 |

**可直接算**：importance 代理、首次性、印证数、价格分位、加密 funding/OI/多空比、COT、54 的 CAR/分位/z。
**必须补数据**：policy actor、公告金额结构化、ETF 份额/净流入、A 股两融、consensus 覆盖、A 股指数桶。

| 回放项 | 设计 |
|---|---|
| 样本 | 90 天归档（宏观约 1,260 条）+ 24h TOP50 + news_digest 10 天；按 event_id 去重 |
| 切分 | purged walk-forward：60d 训练/15d 验证/15d 测试；折间 embargo≥5 交易日；同 event_id 不跨折 |
| 对照 | A=现状；B=+surprise；C=+credibility；D=+capacity；E=+positioning；F=全量+regime |
| 标签 | 1h/4h/24h/5d 前瞻收益、MFE/MAE、是否触发 SL；平仓 `would_be_pnl`（4h 主、24h 辅） |
| 指标 | veto 精确率/召回、错失收益、净收益=避免损失−错失−成本、Brier/校准斜率、平仓避免回撤、误平成本、换手、最大回撤 |
| 门槛 | 每格 n≥30；净收益 95% block bootstrap CI>0；否则该代理只作"收紧"特征 |
| 成本 | 加密 taker 5bp+funding；股票半价差+k·σ_d·sqrt(size/ADV)；滑点随 crowd 放大 |

> 现实约束：BTC 24h 可评估样本仅 8–11 条，单资产回放功效不足；应跨 11 桶合并并优先扩 90 天归档，否则只能做描述性结论。
## 7. 证据分级

| 结论 | 等级 | 依据 |
|---|---|---|
| 事件研究估计窗/事件窗/CAAR 标准流程 | A | MacKinlay 1997；EventStudyTools |
| 宏观公告日溢价（>60% ERP 集中公告日） | A | Savor & Wilson 2013/2014 |
| FOMC 前 24h 漂移（+49bp/日） | A | Lucca & Moench 2015 |
| 货币政策 surprise 用 30 分钟窗口 | A | Kuttner 2001；Gürkaynak et al. |
| CESI 标准化 surprise 定义 | A | 美联储 IFDP 1093；St. Louis Fed |
| SUE 定义与 PEAD | A/B | Bernard & Thomas 1989；FAJ 2009 |
| 2020 后大盘股 PEAD 60 日约 1.99% | C（待复核） | HHS 学位论文 |
| 指数纳入公告 +3–4%、生效后回吐 | B/C | Swoopr、Morningstar、Petajisto |
| 政策底→市场底中位 58 交易日 | C（内部调研，待核实） | 前序 RESEARCH |
| 11-27 国常会指数涨幅、ETF 净申购 8,000 亿 | A（官方/官媒） | 新华社、中国日报 |
| 科创50 +15%、成交 2 万亿、IV 40→42 | D（用户口径，待核实） | 用户提供 |
| 拥挤度=非商业净持仓偏离/OI | B | Crowding and Factor Returns |
| GPR/EPU 新闻指数可作 regime 代理 | A | Caldara & Iacoviello 2022；Baker et al. 2016 |
| VRP=IV−RV 可预测短期收益 | A | Bollerslev, Tauchen & Zhou 2009 |
## 8. 来源

- [MacKinlay 1997 事件研究](https://moodle.bgu.ac.il/moodle/pluginfile.php/2099731/mod_resource/content/1/1997%20MacKinlay.pdf)；[Expected Return Models](https://www.eventstudytools.com/expected-return-models)；[估计窗 -120~-21 示例](https://onlinelibrary.wiley.com/doi/full/10.1002/bse.2566)
- [Savor & Wilson, JFQA 公告日溢价](https://core-cms.prod.aop.cambridge.org/core/journals/journal-of-financial-and-quantitative-analysis/article/abs/how-much-do-investors-care-about-macroeconomic-risk-evidence-from-scheduled-economic-announcements/C6A48B33065D93550C87FEB53C029A0B)；[工作论文版](http://rodneywhitecenter.wharton.upenn.edu/wp-content/uploads/2014/04/0906.pdf)
- [Lucca & Moench, Pre-FOMC Drift（NY Fed）](https://www.newyorkfed.org/research/staff_reports/sr512.html)；[论文 PDF](http://www.nber.org/confer/2013/MEs13/Lucca_Moench.pdf)
- [Kuttner 30 分钟窗口（FEDS 2012-26）](https://www.federalreserve.gov/pubs/feds/2012/201226/)；[高频识别 NBER w19260](https://www.nber.org/system/files/working_papers/w19260/revisions/w19260.rev1.pdf)
- [CESI 定义（FEDS 2013-1093）](https://www.federalreserve.gov/pubs/ifdp/2013/1093/ifdp1093.htm)；[St. Louis Fed 新闻追踪](https://files.stlouisfed.org/research/publications/es/12/ES_2012-02-01.pdf)
- [SUE 与 PEAD（FAJ 2009）](https://www.tandfonline.com/doi/pdf/10.2469/faj.v65.n4.3)；[PEAD 60 日窗口综述](https://ecmsource.com/earnings-whisper-numbers-pead-post-earnings-drift-explained/)；[2020 后大盘股 PEAD](http://arc.hhs.se/download.aspx?MediumId=6317)
- [Tetlock 2007 媒体情绪](http://www.columbia.edu/~pt2238/papers/Tetlock_Media_Sentiment_JF.pdf)；[Harvey-Liu-Zhu 2016 多重检验](https://sribd-kaizhang.github.io/quantdoc/pdf/and_the_cross-section_of_expected_returns.pdf)
- [Bollerslev et al., VRP（FEDS 2011-52）](https://www.federalreserve.gov/pubs/feds/2011/201152/index.html)；[Crowding and Factor Returns](https://acfr.aut.ac.nz/__data/assets/pdf_file/0003/634971/SSRN-id3803954.pdf)
- [指数纳入效应](https://www.getswoopr.com/stocks/corporate-actions-catalysts/index-rebalancing-and-inclusion-effects/)；[Morningstar 反转](https://www.morningstar.com/funds/index-inclusion-effect-isnt-cause-concern)；[Petajisto 需求曲线](http://www.nber.org/~confer/2005/URCs05/petajisto.pdf)
- [并购套利价差/年化公式](https://grandtetongroup.com/wp-content/uploads/2026/01/Merger-Arbitrage-lecture-note.pdf)；[AIMA 并购风险套利](https://www.aima.org/static/676da5d6-8ce4-42d7-a2c6171eac6382dc/AIMA-Canada-Strategy-Paper-Merger-Risk-2007.pdf)；[Limited arbitrage in M&A](https://www.skemabusinessacademy.com/ris/Publication%20Files/arbitrage_af05900b-acd4-44db-8210-70a9fbc3cf6c.pdf)
- [AIMA 事件驱动策略](https://www.aima.org/static/uploaded/7e0c2fa0-0584-4d28-bdd81e8dc4cb3410.pdf)；[GPR（Caldara & Iacoviello, AER 2022）](https://www.aeaweb.org/articles?id=10.1257/aer.20191823)；[EPU（Baker et al., QJE 2016）](https://www.gsb.stanford.edu/faculty-research/publications/measuring-economic-policy-uncertainty)
- [新华社 2026-11-28 稳市信号](https://english.news.cn/20261128/f93be63e37424d3fb74f1fdc138b2384/c.html)；[中国日报 2026-11-24 两融调整](https://mobile.chinadaily.com.cn/html5/2026-11/24/content_013_6b04968eed503f94b682992e.htm)
- [国常会资本市场部署（国际金融报）](https://m.sohu.com/a/1108286598_120578424/)；[国家队历次进场（央视网）](https://finance.cctv.com/2026/07/21/ARTI85WWmpukVVwhtW3QDlf3260721.shtml)
- [Forbes & Rigobon 条件相关](https://fraser.stlouisfed.org/title/working-papers-federal-reserve-bank-san-francisco-7038/testing-contagion-using-correlations-639709/fulltext)
## 9. 待确认

1. **actor 数据源**：39 新增 `tags.actor`，还是 29 侧关键词抽取？前者可复用、后者快但误判高。
2. **consensus 覆盖**：18 的 `forecast` 大量回退 `previous`，是否接受"低质量 surprise 只作收紧"？是否接入真实 consensus 源？
3. **capacity 数据**：ETF 份额/净流入、A 股两融由谁采（18 新增 collector 还是 19 外部导入）？可接受多大滞后？
4. **A 股桶**：`cn_equity` 是否拆 `cn_tech`（科创50/创业板）与 `cn_broad`？决定 11-27 类事件能否表达。
5. **持有期主口径**：平仓评估以 4h 还是 24h 为主（SPEC 建议 4h 主、24h 辅）？需与 `event_gate_closes.jsonl` 对齐。
6. **政策冷却期**：是否把"中位 58 个交易日"设为默认冷却/再入场观察窗？按交易日还是自然日？
7. **COT 滞后**：周度且约 3 天滞后，是否只作"拥挤度慢变量"、不参与当日平仓？
