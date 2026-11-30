# RESEARCH — 周期框架、regime 判定与「三底」lead-lag（v0.1）

> 日期：2026-11-30　对象：`29-事件驱动策略系统`（二层门禁，只拦开仓/只平逆向）
> 用途：为 `event_asset_matrix` 增加 regime 维度、为门禁增加政策底冷却/再入场规则提供**可计算**依据
> 口径：只做「调制 / 收紧 / 降级」，不新增开仓、不产生方向票；未标定阈值写「建议初值/待标定」
> 证据分级：**A** 同行评审/官方一手；**B** 央行/大型机构研究；**C** 券商研报/媒体复盘/本仓实现；**D** 待核实
## 1. 结论摘要

1. **必须加 regime，但默认只做乘数**：静态 sign 在战争、降息、金融稳定 3 类事件会方向反转，其余只调制强度；sign 翻转须白名单 + 样本门槛（§6）。
2. **已有可复用件**：`40/scripts/p2_asset_rotation.py` 已算美林四象限（INDPRO YoY 1.5% × CPI YoY 2.5%）；`48-涌现架构/metrics/regime.py` 已算 `risk_on/neutral/off/crisis`（VIX 15/20/30 + 期限结构 + F&G）；`54` 已有 D-J05 `cycle_spectrum`。
3. **最小四态** = 48 的 `label` × 政策轴（FEDFUNDS/实际利率 3 个月变化）；29 侧只做「确认 2 日 + 最短持续 3 日」平滑，不重复实现。
4. **完整四相位可落地但有缺口**：FRED 长史在库（T10Y2Y 1976→、VIX 1990→、WALCL 2002→）；**HY OAS 仅 2023-11 起 790 条**；**PMI、盈利修正宽度缺失** → 必须给降级链（§3.4）。
5. **三底**：七轮复盘政策底→市场底 28/58/134 个交易日（最短/中位/最长）；2008、2015 均「政策底→市场底→盈利底」，2016-01 的 2638 是二次探底（§4）。
6. **政策底不能当市场底**：需「政策冷却 10 日 + 20/60 日再入场观察窗 + 二次探底重新武装」，且属**日级参数**，与 30min/6h/2h 分命名空间（§4.3）。
7. **板块轮动证据要打折**：完美预知相位的美股轮动年化仅约 2.3pp，扣成本后接近消失 → 只能做 0.8–1.2 权重乘数，不做方向票（§5）。
8. **回放现实**：`mm_events` 546 条仅 nfp/cpi/fomc/macro_other 四类（无政策/地缘/关税）；90 天窗口仅 BTC 有 K 线；A 股指数日线缺失 → 分层 CAR 先做美股指数 + BTC（§7.3）。
## 2. 周期框架对比

| 框架 | 维度/相位 | 驱动数据 | 适用边界 | 失效场景 | 本仓落地 |
|---|---|---|---|---|---|
| 美林投资时钟（2004） | 增长×通胀 → 复苏/过热/滞胀/再通胀 | 产出缺口、CPI | 3–5 年中期配置 | 零利率/QE、供给冲击、政策市 | ✅ `asset_rotation.json`（INDPRO/CPI YoY）[S1] |
| Fidelity 商业周期五阶段 | early/mid/late/recession/recovery | 信用条件、库存、盈利修正 | 美股行业相对强弱 | 周期过短、外生冲击 | ◐ 无盈利修正数据，仅作相位语义 [S2] |
| 信用/金融周期（BIS） | 信贷+房价，15–20 年 | 信贷/GDP、房价、利差 | 系统性风险/危机预警 | 短周期择时无效 | ◐ 有 HY OAS、T10Y2Y，无房价 [S3][S4] |
| 库存周期（Kitchin） | 3–5 年补库/去库 | 库存投资、PMI 新订单−库存 | 工业品/周期股 | 服务业主导、供应链重构 | ◐ 无 PMI/库存，仅 INDPRO 代理 [S5] |
| 流动性周期 | 央行扩表/缩表、美元 | WALCL、RRP、M2、DXY | 风险资产 beta | 财政主导、监管变化 | ✅ 四序列全在库（§3.2） |
| 周期频谱（D-J05） | 数据驱动主周期/强度 | 价格序列 ≥2 周期（2920 天） | 事实描述、位置参考 | 无因果、短样本 | ✅ 54 已接线，仅辅助 |

**取舍**：29 是日级门禁，选「美林四象限（慢）+ 流动性/信用（快）+ 风险偏好（48）」；BIS 金融周期只作危机背景标签。
## 3. regime 判定
### 3.1 最小可行：`risk_on/risk_off × easing/tightening` 四态

| 轴 | 主输入 | 现有实现 | 缺失回退 |
|---|---|---|---|
| 风险偏好 | 48 `label ∈ {risk_on,risk_neutral,risk_off,crisis}`（VIX 分档 + VIX3M/VIX slope + F&G 25/75） | `48-涌现架构/metrics/regime.py`、`runtime/regime/<as_of>.json` | 文件缺失/过期 → VIXCLS 收盘 + SP500/NASDAQCOM 20d 动量合成 |
| 政策方向 | FEDFUNDS 3 个月变化、DFII10 实际利率 3 个月变化 | `19 mm_metrics`（FRED） | 缺失 → `flat`（等同不调制） |

| 四态 | 判据 | 资产倾向（先验） | 对 29 的动作 |
|---|---|---|---|
| risk_on × easing | label∈{risk_on,neutral} 且 ΔFEDFUNDS≤−25bp 或 ΔDFII10≤−30bp | 股/加密/工业金属占优，黄金弱 | 乘数 ≥1.0；仅在事件本身强负时收紧 |
| risk_on × tightening | label∈{risk_on,neutral} 且 Δ≥+25bp | 盈利驱动、估值承压 | 成长类乘数 0.75，不翻转 |
| risk_off × easing | label∈{risk_off,crisis} 且宽松 | 衰退式降息：股先跌、债/黄金强 | 风险资产乘数 1.25；允许白名单翻转 |
| risk_off × tightening | label∈{risk_off,crisis} 且紧缩 | 双杀，现金/美元 | 乘数 1.25–1.5；只收紧不平仓 |

| 状态机参数 | 建议初值 | 说明 |
|---|---|---|
| 确认期 | 连续 2 个收盘日同向 | 防单日 VIX 跳变误切 |
| 最短持续 | 3 个交易日 | 未满忽略新标签（滞回） |
| 更新频率 | 每日收盘后 1 次 | 与 48 日频对齐 |
| 过期 | >3 个交易日未更新 → 不可用 | 回退 §3.4 |
| 政策轴确认 | FOMC/议息日为确认点 | 两次会议间维持，最短 10 个交易日 |
### 3.2 完整方案：增长 / 通胀 / 流动性 / 信用 四相位

| 轴 | 指标（代理） | 扩张/高位判据 | 收缩/低位判据 | 数据与历史 | 状态 |
|---|---|---|---|---|---|
| 增长 | INDPRO YoY、PAYEMS 3m 均值、CESI | INDPRO≥1.5% 且 PAYEMS 3m≥+150k | INDPRO≤0.5% 或 PAYEMS 3m≤0 | INDPRO 1922 条(1919→)、PAYEMS 1054；CESI 待确认落库 | ✅/◐ |
| 通胀 | CPI YoY、PPI YoY、T10YIE | CPI≥2.5% 且 3m Δ≥0 | CPI≤2.0% 或 3m Δ<0 | CPIAUCSL 1589、PPIACO 1999、T10YIE 5973 | ✅ |
| 流动性 | WALCL 13w Δ、RRP 4w Δ、M2SL YoY、DTWEXBGS 20d | ≥2 项为正 | ≥2 项为负 | WALCL 1987(2002→)、RRP 3369、M2SL 900、DTWEXBGS 5767 | ✅ |
| 信用 | BAMLH0A0HYM2 水平+4w Δ、T10Y2Y | OAS≤350bp 且未走阔 | OAS≥500bp 或 4w Δ≥+50bp | **HY OAS 仅 790 条(2023-11→)**；T10Y2Y 12612(1976→) | ◐ |
| 盈利修正宽度 | 分析师上调/下调家数比 | 净上调 >5% | 净下调 >5% | **本地无数据** | ❌ 待补 |

相位合成（建议初值）：`growth_score = 0.5·z(INDPRO YoY) + 0.3·z(PAYEMS 3m) + 0.2·CESI`；`inflation_score = z(CPI YoY)`；按 40 的 1.5/2.5 阈值切四象限并与 `asset_rotation.json` 对齐；流动性与信用各给 `−1/0/+1`，只用于乘数与白名单开关，不改象限名。
### 3.3 输出契约（建议 `runtime/regime_context.json`）

```json
{"as_of":"2026-11-29","quadrant":"reflation","risk_label":"risk_off","policy_stance":"easing",
 "growth":{"state":"contraction","value":-0.8,"proxy":"INDPRO_YOY"},
 "inflation":{"state":"low","value":2.1,"direction":"down"},
 "liquidity":{"score":0,"parts":{"walcl":"flat","rrp":"down","m2":"up","dxy":"up"}},
 "credit":{"state":"neutral","hy_oas":380,"t10y2y":0.35,"coverage_from":"2023-11-10"},
 "confidence":0.8,"available":["vix","cpi","indpro","t10y2y"],"degraded":false,"reason":""}
```
### 3.4 缺失数据降级链（硬规则）

1. `regime_context` 缺失/过期 >3 交易日 → 乘数全 1.0、禁翻转、`degraded=true`；
2. 单轴缺失 → 该轴中性 0，其余照常；缺失轴 ≥2 → 整体回退静态矩阵；
3. `crisis` 且无信用确认 → 乘数**封顶 1.0**（非对称保守）；
4. 2023-11 前无 HY OAS → 用 `VIX>25 且 DFII10 下行` 代理，标 `credit_proxy=true`；
5. 事件 `sub_type` 缺失 → 维持现有「只收紧、不平仓」。
## 4. 三底 lead-lag（政策底 → 市场底 → 盈利底）
### 4.1 统计分布（引用既有复盘 + 补来源）

| 轮次 | 政策底 | 市场底 | 盈利底 | 间隔（交易日） | 备注 |
|---|---|---|---|---|---|
| 2008 | 2008-09（汇金增持） | 2008-10（1664） | 2009-03 | 约 28 | 最短样本 [S6][S7] |
| 2012 | 2012-09 | 2012-12（1949） | — | 约 84 | — |
| 2015 | 2015-07-09（3373） | 2015-08-26（2850） | 2016 | 约 44 | 二次探底 2016-01 2638 [S6] |
| 2018 | 2018-10 | 2019-01 | — | 约 55（2.5 个月） | — |
| 七轮汇总 | — | — | — | **28 / 58 / 134** | 多数 30–90 [S7] |

**口径警告**：同一媒体对 2015 年给「约 6 个月」，是把 2016-01 的 2638 当市场底 [S8]；本项目必须显式区分「首次市场底」与「二次探底」，否则统计不可比。
### 4.2 条件变量如何改变间隔与路径

| 条件变量 | 观测口径 | 方向（对间隔） | 路径 | 证据 |
|---|---|---|---|---|
| 杠杆是否出清 | 两融余额/成交额/换手率分位 | 未出清 → 拉长 | 反弹→再探底 | C [S7] |
| 估值分位 | 主要指数 PE/PB 5 年分位 | 低分位 → 缩短 | 直接修复概率↑ | C |
| 信用利差 | HY OAS / 中债信用利差 | 走阔 → 拉长 | 磨底 | B [S3] |
| 政策力度/制度化 | 首次？常设？资金量？ | 强/制度化 → 缩短 | 直接修复 | C [S9] |
| 盈利修正 | 盈利底是否已现 | 仍下修 → 拉长 | 政策底≠市场底 | C [S6] |
### 4.3 编码为门禁参数（日级命名空间，勿与 30min/6h/2h 混用）

| 参数 | 建议初值 | 触发条件 | 行为 |
|---|---|---|---|
| `POLICY_COOLDOWN` | 10 个交易日 | `policy_support` 首次确认 | 冷却期内不因同一政策重复放宽、不追高 |
| `REENTRY_WATCH` | 20 / 60 个交易日两档 | 冷却结束 | 逐步提高开仓阈值，不直接取消门禁 |
| `SECOND_BOTTOM_REARM` | 60 个交易日内创新低 | 政策底后破前低 | 门禁重新武装，禁止视作市场底 |
| `STAGED_EXIT` | 先减 50%，余量等确认 | 仅 `policy_support` 且非 crisis | **与 D2「全平」冲突，见 §8-决策 4** |
| `ACUTE_FULL_CLOSE` | 立即全平 | `crisis` 或 `S≥0.75` 急性期 | 维持现有全平，不分批 |
## 5. 板块 / 风格轮动（可检验规则）
### 5.1 证据先打折

- 完美预知相位的美股行业轮动仅约 **2.3pp/年**（1948–2007）[S10]；「Myth of Sector Rotation」在完美择时下也仅 **0.11%/月**，扣成本即消失 [S10]；反方：条件于周期的行业历史夏普组合 1985–2014 年化 alpha 约 **11.9%**（三因子）[S11]。
- 结论：轮动只能做**权重乘数 0.8–1.2**，不得作为方向票，更不得新增开仓。
### 5.2 相位 → 风格先验（全部「建议初值/待标定」）

| 相位/态 | A 股风格 | 美股板块 | 加密 | 方向先验 | 证据 |
|---|---|---|---|---|---|
| recovery / risk_on×easing | 成长、小盘、券商 | 科技、工业、可选消费 | L3 增长层 > BTC | 风险资产↑ | B [S2] |
| overheat / risk_on×tightening | 顺周期、资源 | 能源、材料、工业 | BTC 为主 | 商品↑、久期↓ | B [S2] |
| stagflation / risk_off×tightening | 高股息、公用事业、必需消费 | 必需消费、医疗、公用 | 现金/稳定币 | 防御占优 | B [S2][S12] |
| reflation / risk_off×easing | 高股息先强、后切科技 | 公用事业、金融、债券 | BTC 先于山寨 | 先债后股 | C [S12] |
### 5.3 可检验规则

| # | 规则（H0：无差异） | 检验 |
|---|---|---|
| R1 | easing + risk_on：成长/科技 20d 相对红利胜率 >55% | 滚动 60 期，二项检验 + BH-FDR |
| R2 | tightening + risk_off：红利/低波 20d 相对胜率 >55% | 同上 |
| R3 | 实际利率 20d 下行 >20bp → XAU 20d 收益 >0 | 事件式 CAR，控制美元 |
| R4 | HY OAS 4w 走阔 >50bp → 加密 L4 跑输 L1 | 分层 CAR（2023-11 后） |
| R5 | DTWEXBGS 20d 升值 >2% → 新兴市场/黄金承压 | 同上 |

R1/R2 的 A 股证据多为券商复盘（C 级），须本地数据自证后才能进乘数表；R3–R5 可用 FRED 长史先验。
## 6. 矩阵 regime 调制（`event_type × regime × bucket`）
### 6.1 三段式（默认只做第 2 段）

```
R0 静态基线：sign_static = sign(event_type, sub_type, bucket)      # 现有矩阵不动
R1 乘数：    m ∈ {0.5, 0.75, 1.0, 1.25}，仅作用非零格
R2 翻转：    sign_eff = -sign_static，仅白名单 + 样本门槛（n≥100 且 |t|>2.5）
最终：       sign_eff = clip(round(sign_static × m), -2, +2)
```

**单次计权**：调制只在 J1 矩阵层或 `S_c` 聚合层二选一（建议 J1）；23/54 只消费输出，禁止二次放大（对齐 SPEC §5.1）。
### 6.2 五个典型调制示例（建议初值）

| 事件（sub_type） | regime 条件 | 动作 | 理由 |
|---|---|---|---|
| 战争 escalation | risk_off×easing | energy +2 保留；us_index −1→−2 | 避险强化 |
| 战争 escalation | `crisis` | **翻转** precious_metal +2→0/+1；rates_credit +2 保留 | 流动性危机中黄金也被抛售换美元 |
| 降息 easing | risk_off（衰退式） | **翻转** us_index +2→0/−1；债 +2、黄金 +2 保留 | 衰退式降息股跌债涨 |
| 降息 easing | risk_on（预防式） | 基线 ×1.0 | 与静态一致 |
| 关税 escalation | stagflation | industrial_metal −2 保留；energy 0→−1 | 滞胀型冲击 |
| 金融稳定 distress | risk_on / `crisis` | 乘数 0.75 / crypto +1 乘数降 0.5 | 2022 同跌 vs 2023 反向，方向不稳 |
| 财政扩张 | tightening | rates_credit −2 保留；us_index +1→0 | 供给冲击压估值 |
| 政策支持（A 股） | risk_off×easing | 需 `cn_equity` 桶 +1（**当前无桶，见 §8-决策 2**） | 2026-11-27 国常会 [S9] |
### 6.3 回退静态矩阵（硬规则）

`regime` 不可用 → `m=1.0` + 禁翻转 + `regime_used=null`；`crisis` 无信用确认 → 乘数封顶 1.0；未标定 cell（n<30）→ 只用先验乘数且禁翻转；所有输出带 `regime_meta` 供审计与回放。
## 7. 29 映射与回放
### 7.1 模块落点

| 落点 | 改动 | 说明 |
|---|---|---|
| 新增 `event_driven/regime_context.py` | 纯读、无网络、无副作用 | 读 48 `runtime/regime/<as_of>.json`、40 `asset_rotation.json`、19 `mm_metrics`、29 政策事件 |
| `event_asset_matrix.py` | 新增 `sign_with_regime(...)`，**保留 `sign()` 不变** | 向后兼容，测试可对照 |
| `news_event_source.py` | 聚合时按桶乘 `m`；频控不变（3/日/桶、10/日全局） | 不新增计权次数 |
| `event_gate_runner.py` | VetoState 增 `components.regime` 与 `targets[].regime_meta` | schema 1.1 → 1.2，读者向后兼容 |
| 22 网关 | **不改** | 仍只读 `state/targets/strength` |
### 7.2 VetoState 增量（建议）

```json
"components": {"regime": {"as_of":"2026-11-29","quadrant":"reflation","risk_label":"risk_off",
  "policy_stance":"easing","confidence":0.8,"degraded":false}},
"targets": [{"asset_class":"crypto_l1l2","direction":"short","strength":0.66,
  "regime_meta":{"cell":"risk_off×easing","multiplier":1.25,"sign_flip":false}}]
```
### 7.3 回放与验证

| 项 | 方案 |
|---|---|
| regime 重建 | 优先 19 `mm_metric_vintages`（含 `observed_at`）做 PIT；无 vintage 的按发布滞后：CPI/INDPRO +1 月、FEDFUNDS 当日、VIX 收盘 |
| 分层 CAR | `event_type × regime_cell × bucket`；宏观窗 [−1,+5] 交易日、新闻窗 [0,+24h]；基准用同桶 20d 均值 |
| 样本量 | `mm_events` 546 × 平均 2.6 桶 ≈ 1400 观测；仅 4 类事件，地缘/关税/财政为 **0** → 用 18 归档（2022-12→2025-11，141,212 条）补 |
| 统计 | 事件 cluster bootstrap；BH-FDR 控多重检验；每 cell n≥30 才出乘数 |
| 避免未来数据 | 事件对齐 T−1 收盘；regime 只用 T−1 及以前；事件窗不重叠才独立计 |
| 验收门槛 | 乘数需 n≥30；翻转需 n≥100 且 |t|>2.5；不达标回退静态 |
| 已知阻塞 | 2025 年 90 天仅 BTC 有 K 线（误触发 54.5%–62.5%，样本 8–11）；美股可用 FRED NASDAQCOM(58y)/SP500(12y)；**A 股指数日线缺失**，需补 `000300.SS/000688.SS` |
## 8. 待确认（需用户决策）

1. **四态够用，还是直接上四相位？** 四态约 2 周落地；四相位需先补 PMI/盈利修正数据。
2. **`cn_equity` 桶是否本季落地？** 不落地则 2026-11-27 类政策事件只能用 `apac_index` 近似（方向会错）。
3. **是否允许 sign 翻转？** 若允许，仅限战争/降息/金融稳定 3 个白名单且需 n≥100 标定；否则只做乘数。
4. **`policy_support` 数据源**：手工政策登记表（准但需维护）vs 39 新闻关键词 + `region=CN` 抽取（自动但噪声）；**分批平仓与 D2「全平」冲突**，是否只对非 crisis 政策型减仓开放分批？
## 9. 来源

| # | 来源 | 等级 |
|---|---|---|
| S1 | [The Investment Clock（Merrill Lynch, 2004-11-10）](https://ks3-cn-beijing.ksyun.com/attachment/114caaf9991619a15e81a0a4b590837f) | A |
| S2 | [The Business Cycle Approach to Equity Sector Investing（Fidelity）](https://www.fidelity.com/bin-public/060_www_fidelity_com/documents/fixed-income/Business_Cycle_Sector_Approach.pdf) | B |
| S3 | [The financial cycle and recession risk（BIS QR 2018-12）](https://www.bis.org/publ/qtrpdf/r_qt1812g.pdf) | B |
| S4 | [The financial cycle and macroeconomics: What have we learnt?（BIS WP 395）](https://ideas.repec.org/p/bis/biswps/395.html) | B |
| S5 | [Business cycle / Kitchin 3–5 年（Oxford Reference）](https://www.oxfordreference.com/display/10.1093/acref/9780198759430.001.0001/acref-9780198759430-e-301) | B |
| S6 | [A股历次筑底有何特征（证券之星）](https://wap.stockstar.com/detail/IG2022033000001896)｜[东方财富研报 PDF](https://pdf.dfcfw.com/pdf/H3_AP202203301555976682_1.pdf?1648664773000.pdf) | C |
| S7 | [「政策底」后「市场底」不远了？（新浪财经 2026-11-27）](https://finance.sina.com.cn/roll/2026-11-27/doc-inkaefwk5511231.shtml) | C |
| S8 | [国家队历次进场后，A股怎么走？（央视网 2026-07-21）](https://finance.cctv.com/2026/07/21/ARTI85WWmpukVVwhtW3QDlf3260721.shtml) | C |
| S9 | [国常会定调资本市场，券商最新解读（央视网 2026-11-30）](https://finance.cctv.cn/2026/11/30/ARTI3ZxtiqNpgPkYvqNCHYXV261130.shtml)｜[稳市政策与科创50（网易财经）](https://c.m.163.com/news/a/LD0583880512B07B.html) | C |
| S10 | [Sector rotation 检验（Stangl et al., 2009；二手转述）](https://indicator.trading/en/sector-rotation)｜[The Myth of Sector Rotation（ACFR）](https://acfr.aut.ac.nz/__data/assets/pdf_file/0005/294287/The-Myth-of-Sector-Rotation-non-blind.pdf) | B/C |
| S11 | [Does History Repeat Itself? Business Cycle and Industry Returns（AEA 2017）](https://www.aeaweb.org/conference/2017/preliminary/paper/7RzZBT8A) | B |
| S12 | [A股策略：重回哑铃型结构？（新浪财经研报）](https://stock.finance.sina.com.cn/stock/go.php/vReport_Show/kind/lastest/rptid/845059920104/index.phtml)｜[A股慢牛，驶入2026（新浪财经）](https://finance.sina.cn/stock/ggyj/2026-01-05/detail-inhfhavn6780933.d.html) | C |
| S13 | [Predicting U.S. Recessions（Estrella & Mishkin, 1998；SF Fed 综述）](https://www.frbsf.org/research-and-insights/publications/economic-letter/information-in-yield-curve-about-future-recessions/) | A |
| S14 | [Credit Spreads and Business Cycle Fluctuations（Gilchrist & Zakrajšek, 2012）](https://www.nber.org/papers/w17021) | A |
| S15 | [A New Approach to Nonstationary Time Series and the Business Cycle（Hamilton, 1989）](https://users.ssc.wisc.edu/~bhansen/718/Hamilton1989.pdf) | A |
| S16 | [BIS global liquidity indicators（方法说明）](https://bis.org/statistics/gli/gli_methodology.pdf) | B |
| S17 | [ISM Manufacturing PMI：50 为扩张/收缩分界](https://www.ismworld.org/supply-management-news-and-reports/reports/ism-pmi-reports/pmi/october/) | B |
| S18 | [Is the Macro Case for Bitcoin Unraveling?（Fidelity Digital Assets）](https://www.fidelitydigitalassets.com/research-and-insights/macro-case-bitcoin-unraveling)｜[M2–BTC 协整 preprint](https://www.preprints.org/manuscript/202506.1963/v2) | C/D |
| S19 | 本仓代码事实：`40/scripts/p2_asset_rotation.py`（1.5/2.5 阈值）、`40/scripts/p3_stovall_breadth.py`、`48-涌现架构/metrics/regime.py`（VIX 15/20/30、slope）、`54/l1agg/capabilities/stats.py::cycle_spectrum`（D-J05）、`19 mm_metrics`（FRED 覆盖） | C（一手） |

> 未核实：`CN_PMI`、盈利修正宽度、A 股指数日线历史（本地均未找到）；M2→BTC 因果（仅协整相关，样本内）标 D。
