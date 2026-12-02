# RESEARCH — 事件类型 × 资产类别映射与门禁动作（v0.1）

> 日期：2026-11-30　用途：为 `SPEC-29二层门禁与新闻驱动-v0.1.md` §5 提供研究依据
> 结论口径：门禁只允许**减少敞口**的动作；任何"新增敞口"（反手、买波动率、行业轮动）一律不映射。

---

## 1. 结论摘要

1. **不能用"利空=平所有多单"**。同一事件对股、债、美元、黄金、原油的方向经常相反；甚至存在"坏消息利好加密"（流动性/降息预期，如 2023-03 SVB）。
2. 判定必须三维：**event_type × asset_class × polarity(sub_type)**。缺 sub_type 时降级为"只收紧、不平仓"。
3. 我们已有现成分类：`40-周期神经网络系统/asset_classes.py:55-187` 定义 10 大资产类别（含 crypto 的 L1–L4 分层），`class_of(symbol)` 可直接复用。
4. **数据现实（2026-11-30 重测）**：新 `39/hot_news.json` TOP50 已无 `MACRO` 占位（0/50），改用 `scope=macro/single/multi`（27/18/5）+ `event_class` + `asset_class` 标签；旧 `semantic_events.jsonl` 中 `symbol=MACRO` 仍占 80.3%。因此路由必须 **`scope` 优先**：`macro` 按 `event_class`/矩阵广播，`single` 只作个股级补充，`symbols` 不能单独作为作用域依据。
5. `39` 现有 event_type 仅 13 个（rate_decision/fomc/cpi/nfp/earnings/guidance/regulatory/legal/mna/buyback/dividend/product/macro_other），**缺少 fiscal_policy / trade_policy / sanctions / financial_stability / crypto_specific 细分**，需在 P0 用关键词补，P1 回补 39 的 topic 规则。

---

## 2. 现状事实

| 项 | 事实 | 位置 |
|---|---|---|
| 资产类别 | 10 类：crypto / precious_metal / industrial_metal / energy / us_index / us_etf / apac_index / us_stock / fx / rates_credit | `40/asset_classes.py:55-187` |
| crypto 分层 | L1_anchor(BTC) / L2_major(ETH,SOL) / L3_growth(AVAX,LINK,ADA,HYPE) / L4_meme(DOGE,PEPE,WIF) | 同上 `:86-91` |
| 反查工具 | `SYMBOL_CLASS`、`class_of(symbol)`、`normalize_symbol` | 同上 `:189-237` |
| 29 事件类型 | 9 个（fomc/nfp/cpi/ppi/tech_upgrade/fed_speech/sec_deadline/congressional_hearing/none）+ 半衰期 | `29/event_driven_strategy.py:90-117` |
| 39 事件类型 | 13 个（见 §1.5），TYPE_WEIGHT 最高 rate_decision 1.0、fomc/cpi/nfp 0.95 | `39/scripts/gen_semantic_events.py:70-84` |
| 39 topic | rates_policy / inflation / labor / growth / crypto_reg / geopolitics / earnings / capital_action / tech_ai / commodities / other | 同上 `:120-160` |
| symbols 形态 | 新管线：真实标的 + `scope`（macro/single/multi）；旧归档：真实标的或 `MACRO` 占位 | `39/hot_news.json`、`39/semantic_events.jsonl` 实测 |

---

## 3. 事件分类体系（canonical）

第 1 层 `event_type`（11 个），第 2 层 `sub_type`，第 3 层方向由矩阵给出：

| canonical | sub_type 示例 | 39 映射来源 | 判定关键词 |
|---|---|---|---|
| `geopolitical_conflict` | escalation / de_escalation | geopolitics | 战争/袭击/空袭/封锁/入侵/停火 |
| `trade_policy` | escalation / relief | geopolitics | 关税/贸易战/出口管制/实体清单/反倾销 |
| `sanctions` | new / relief | geopolitics | 制裁/冻结/SWIFT/禁运 |
| `monetary_policy` | easing / tightening / hike_growth | rates_policy/rate_decision/fomc | 降息/加息/点阵图/鲍威尔/欧央行/日央行 |
| `macro_data` | cpi_up/cpi_down/nfp_strong/nfp_weak | inflation/labor/growth/cpi/nfp/macro_other | CPI/PCE/非农/PMI/GDP/社融 |
| `fiscal_policy` | expansion / austerity / debt_ceiling | （39 缺失，关键词补） | 减税/预算/债务上限/基建/财政刺激 |
| `earnings` | beat / miss / guidance_cut | earnings/guidance | 财报/业绩/指引/预警/EPS |
| `regulation_enforcement` | restrictive / legitimizing | regulatory/legal/crypto_reg | SEC/DOJ/诉讼/调查/罚款/牌照/ETF 批准 |
| `financial_stability` | distress / rescue | （39 缺失） | 挤兑/违约/流动性/救助/暴雷 |
| `crypto_specific` | etf_approval / upgrade / breach / exchange_distress | crypto_reg | ETF/升级/黑客/被盗/交易所/稳定币脱锚 |
| `capital_action` | mna / buyback / dividend / rating | capital_action/mna/buyback/dividend | 收购/回购/分红/减持/评级 |
| `product_tech` | launch / supply | product/tech_ai | 新品/芯片/算力/AI |
| `unclassified` | — | other 且无关键词命中 | —（**只收紧，不平仓**） |

> 兼容：29 既有的 fomc/nfp/cpi/ppi/fed_speech 等类型保留，作为 canonical 的别名映射，不改既有脉冲半衰期。

---

## 4. 事件 × 资产类别 敏感度矩阵

图例：`+2/+1` 强/弱利多，`−2/−1` 强/弱利空，`0` 低相关；美债列为**长端价格**（+=收益率下行）。表中的方向对应"典型子类型"（地缘=升级、货币政策=宽松/紧缩镜像、CPI=超预期）。时滞与持续性见 §5。

> 代码口径：矩阵以 **12 个敞口桶**维护（10 大类别中 crypto 拆 `crypto_l1l2` / `crypto_l3l4`，并含 `cn_equity`），桶名与 `event_asset_matrix.EXPOSURE_BUCKETS` 一致；每行必须覆盖全部 12 桶。

| 事件（典型子类型） | us_index | us_stock | us_etf | rates_credit | fx(DXY) | precious_metal | energy | industrial_metal | crypto L1/L2 | crypto L3/L4 | apac_index |
|---|---|---|---|---|---|---|---|---|---|---|---|
| geopolitical_conflict(escalation) | −1 | −1（军工+） | −1（XLE+） | +2 | +1 | +2 | +2（涉产油） | −1 | −2 | −2 | −1 |
| geopolitical_conflict(de_escalation) | +1 | +1 | +1 | −1 | −1 | −1 | −1 | +1 | +2 | +2 | +1 |
| trade_policy(escalation) | −2 | −2 | −1 | +1（滞胀） | +1 | +2 | 0/−1 | −2 | −2 | −2 | −2 |
| sanctions(new) | 0 | 0 | 0 | +1 | +1 | +1 | +2（涉油） | −1 | 0/−1 | −1 | −1 |
| monetary_policy(easing) | +2 | +2 | +2 | +2 | −1 | +2 | +1 | +1 | +2 | +2 | +2 |
| monetary_policy(tightening) | −2 | −2 | −2 | −2 | +1 | −1 | 0 | −1 | −2 | −2 | −2 |
| monetary_policy(hike_growth) | +1 | +1 | +1 | −1 | +1 | −1 | +1 | +1 | 0 | 0 | +1 |
| macro_data(CPI 超预期) | −1 | −2 | −1 | −2 | +1 | −1 | 0 | −1 | −2 | −2 | −1 |
| macro_data(NFP 强) | −1 | −1 | −1 | −2 | +1 | −1 | +1 | 0 | −1 | −2 | −1 |
| fiscal_policy(expansion) | +1 | +1 | +1（国防/基建） | −2（供给） | 0/−1 | +1 | +1 | +1 | +1 | +1 | 0 |
| earnings(miss，指数级) | −1 | −2（权重股） | −1（SMH） | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| regulation_enforcement(restrictive) | −1 | −1 | −1 | 0 | 0 | 0 | 0 | 0 | −1 | −2 | 0 |
| regulation_enforcement(legitimizing) | 0 | +1（COIN/MSTR） | +1 | 0 | 0 | 0/−1 | 0 | 0 | +2 | +1 | 0 |
| financial_stability(distress) | −2 | −2 | −2（银行） | +2 | 0/−1 | +2 | −1 | −1 | 0（方向不稳，不下注） | 0 | −1 |
| crypto_specific(etf_approval) | 0 | +1（COIN/MSTR） | 0 | 0 | 0 | 0/−1 | 0 | 0 | +2 | +1 | 0 |
| crypto_specific(breach/交易所) | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | −2 | −2 | 0 |
| crypto_specific(upgrade) | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | +2（仅相关代币） | +2 | 0 |
| idiosyncratic_scandal(个股) | 0 | −2（仅该股） | 0 | 0 | 0 | 0 | 0 | 0 | 0 | −2（托管/交易所外溢） | 0 |
| capital_action(mna/buyback) | 0 | +1（仅该股） | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| product_tech(launch) | 0 | +1（仅该股） | +1（SMH） | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| unclassified | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

---

## 5. 传导逻辑与关键分叉

1. **地缘=避险 vs 风险**：只有触及产油国/航运才把 energy 拉到 +2；否则原油仅脉冲。crypto 在极端 risk-off 中与纳指同向下跌（2022-02），但在"美元流动性危机"中可能反向（2023-03）。
2. **政策方向由原因决定，不由符号决定**：加息若因增长强（hike_growth），股可涨；因通胀失控（tightening）则股跌。必须用 sub_type 区分，不能只看"加息"二字。
3. **关税/制裁是滞胀型冲击**：股跌 + 通胀升 + 债券可能跌（收益率上行），不能套"股跌债涨"模板。
4. **财报三级外溢**：个股 → 行业（SMH）→ 指数（仅权重股）。个股级事件只作用于该 symbol，绝不外溢到全市场。
5. **丑闻外溢由杠杆/托管关系决定**：FTX（交易所）传染全币圈；单一公司丑闻不外溢。
6. **加密内部弹性差 3–5 倍**：同一利空，L4 meme 跌幅显著大于 BTC（FTX 期间 SOL −60% vs BTC −20%），平仓优先级应 L4→L1。

---

## 6. 经典案例（事实）

| 事件 | 时间 | 市场反应 |
|---|---|---|
| 俄乌冲突 | 2022-02 | Brent 破 $100（3/7 触 $130）；标普/纳指跌；黄金、美元、美债涨 |
| SVB 银行危机 | 2023-03 | 10Y 收益率 3.9%→约 3.4%；黄金 Q1 +9.2%；纳指上涨；BTC $20k→$28k（降息预期） |
| 日元套息平仓 | 2024-08-05 | 日经 −12.4%、KOSPI −8.8%、VIX 飙升，数日收复 |
| 中美关税 | 2018–19 | 关税宣布日标普累计 −11.5%；2018Q4 标普 −13.5% |
| 加息周期 | 2022 | 纳指 −33%、DXY 114、黄金走平、BTC −64% |
| Meta 财报暴雷 | 2022-02 | 单日 −26%（个股级，未拖垮指数） |
| FTX 破产 | 2022-11 | BTC 月内约 −20%、SOL 约 −60%（山寨显著更差） |

来源：BIS Bulletin No.90、BIS Quarterly Review 2024-09、World Gold Council 2023-03、NY Fed Liberty Street Economics（中美关税）、St. Louis Fed Review（俄乌）、FOMC Minutes 2023-03-22。

---

## 7. 对冲与应对 → 门禁可映射动作

| 传统动作 | 可映射 | 映射方式 |
|---|---|---|
| 降杠杆 / de-gross | ✅ | 提高开仓门槛、禁加仓、降单笔上限 |
| 减风险资产敞口 | ✅ | 对"该资产类别为强负"的持仓做 reduce-only 平仓 |
| 久期/美元/黄金对冲 | ⚠️ | 系统无对冲腿，只能减风险敞口，不能买替代资产 |
| 买波动率/期权 | ❌ | 无期权腿，且属新增敞口 |
| 行业轮动 | ❌ | 等于新开仓，越权 |
| staged exit | ⚠️ | 与"确定性优先"冲突，采用全平（对齐 D2） |
| 事件后反手 | ❌ | 禁止；门禁只减不增 |

---

## 8. 门禁落地规则（研究结论 → 工程口径）

1. **按类别定向**：`class_of(symbol)` 取类别；`scope=macro`（或旧数据 `symbols` 含 `MACRO`）的新闻按事件矩阵广播到多个类别，不落到任何具体 symbol；`scope=single` 只作用于命中 symbol。
2. **类别方向**：`S_c = Σ_i(w_i × sign_i(c)) / Σ_i w_i`，`w_i = (importance/100) × corroboration × 0.5^(age/hl)`；`|S_c| ≥ 0.15` 才判方向，`|S_c| ≥ 0.75` 才触发门禁。
3. **只平"该类别逆向"**：多头持仓 × 类别方向 short → 平；多头 × 类别方向 long → 保留（例：战争时保留黄金多单、只平加密多单）。
4. **个股级事件只作用于该 symbol**：earnings/scandal/capital_action 不外溢到类别。
5. **降级规则**：`unclassified`、单源、未证实、sub_type 缺失 → **只收紧（禁加仓/提阈值），不触发平仓**。
6. **平仓优先级**：29 事件平仓 > 硬止损 > 止盈；同类别内按 `|S_c| × 名义敞口` 降序，加密按 L4→L1；单轮 ≤5 标的，60s 一轮；触发时撤销同标的同方向挂单，避免重复成交。
7. **禁止项**：不反手、不新开、不对冲买腿、不改 50 的方向裁决。

---

## 9. 待补调研

- 39 的 topic=other 占比 35/50，需扩充关键词规则（尤其 fiscal_policy / financial_stability / sanctions）。
- 新闻 sub_type 目前无结构化字段，P0 用关键词表推断，P1 可在 39 侧直接产出。
- 各事件半衰期（news 类）需用 30 天回放标定，初值：geopolitical 24h、trade_policy 48h、monetary_policy 72h、earnings 24h、crypto_specific 12h、financial_stability 48h。
- **regime 条件、actor/surprise/credibility/capacity 标签、A 股桶缺失、波动/联动状态**：见 [RESEARCH-传统金融事件驱动与周期波动-v0.1.md](./RESEARCH-传统金融事件驱动与周期波动-v0.1.md) §6–§7。
