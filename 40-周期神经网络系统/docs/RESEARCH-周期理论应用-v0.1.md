# RESEARCH — 周期理论（康波/中周期/短周期）如何落到 40 系统（v0.1）

> 日期：2026-12-16　对象：`40-周期神经网络系统`
> 用途：回答「康波周期 / 中周期 / 短周期能否进 40、以什么口径进、怎么算、怎么展示」
> 口径：只做「背景标签 / 相位先验 / 调制乘数」，**不新增方向票**；与研究结论冲突处一律降级
> 证据分级：**A** 同行评审/官方一手；**B** 央行/大型机构/券商研报；**C** 券商复盘/媒体/本仓实现；**D** 待核实
> 前置结论（不变）：40 现有实现只有**真实周期**（FEDFUNDS 状态机）+ MA200 技术锚，`theory_cycle` 在全仓 `git log -S` 中零提交 —— 理论周期从未落地
>
> **现状更新（2026-12-17）**：理论口径 SSoT 已迁 `62-周期理论研究`（`theory_contract.v1.json` v0.2.0，`reviewed_by=zhangjiangtao`），本文件降级为 40 的工程视角快照。P1b 独立引擎**仍未实现**（40 `scripts/` 无 `theory_cycle`/P1b，日更链不读契约，全仓 `theory_contract` 引用仅 62/63/前端）；前端「理论周期」页签方案已由独立一级入口 `/dashboard/cycle-theory`（62 契约只读展示）替代。

---

## 1. 结论摘要

1. **康波（长波）不能作为可统计推断的周期使用**，只能做背景标签。A 级证据明确：Solomou(1987) 对 1856–1973 多国序列「拒绝康波分期」；Goldstein(1988) 换口径（生产领先价格 10–15 年）后「支持存在」；综述统计 15 项实证研究 **10 支持 / 5 反对**，作者本人结论是「这场争论无法收敛」[S1]。NBER 章节直言「第 4 次康波」的分期「至少可以说可疑」，因为 1970s–80s 远不如被归为萧条的 1872–83 与 1929–37 那么低迷 [S2]。
2. **样本量是硬约束**：107 年序列 × 45–60 年周期 ≈ **2 轮**。任何「康波相位 → 方向」的统计显著性都无法成立；能源消费法得到 56 年周期，作者自己也承认置信度「按科学标准很差」[S3]。
3. **可算的是基钦（3–5 年）与朱格拉（7–11 年）**，前提是「可观测代理 + 转折点算法 + 数据门槛 + 降级链」，而不是直接套理论年限。库兹涅茨（地产，15–25 年）用 `HOUST` 代理实测可过门槛（1959→，814 obs，约 3.3 轮），房价分项仅 1987→ 需降级。
4. **周金涛体系里真正可工程化的是「嵌套比例 + 相位表 + 资产映射」，不可工程化的是「拐点精确到年」**。其四周期嵌套比例在不同转述中就有分歧：`1 康波 : 3 地产 : 6 中周期 : 18 库存`[S4] vs `1 康波 : 3 地产 : 9 投资周期 : 18 库存`[S5]；第五次康波阶段起止也有 `2005–2019 衰退 / 2019–2030 萧条`[S6] 与 `2005–2016 衰退 / 2016– 萧条`[S7] 两套 —— **必须冻结一套口径并标注来源，禁止混用**。
5. **库存周期（基钦）是中国券商体系中唯一被反复交叉验证、且有明确可算规则的一层**：产成品存货同比 × 工业企业营业收入同比 → 主动补库 / 被动补库 / 主动去库 / 被动去库四阶段 [S8][S9][S10]。这个规则本身是 B 级，可直接实现。
6. **方法层面必须用「转折点算法」而不是「理论年限切片」**：Bry-Boschan(1971)/Harding-Pagan(2002) 是复刻 NBER 官方转折点的标准做法 [S11][S12]；OECD CLI 明确只提供「转折点的定性信息」而非定量幅度 [S13]；HP / 双 HP / Christiano-Fitzgerald 在准实时下的修正特征差异必须显式选择 [S14]。
7. **实时性是最大工程风险**：任何滤波/转折点都有端点偏差与事后修正，实时识别必然滞后。40 的既有红线（参数预注册、末端低置信、Walk-Forward、最近 20% 封板）正好覆盖，必须沿用。
8. **落地形态（按用户决策）**：先做**独立引擎** `P1b`（只写 `theory_cycle.json`，不动 P1–P4 结论）+ **前端新 tab**（在既有 `/dashboard/cycle` 内加「理论周期」页签）；验证 ≥1 个月且与真实周期/资产轮动的印证记录稳定后，才允许以「调制器」身份弱耦合进 P4/P4b。
9. **禁止清单**：理论周期不得产生方向票；不得进入 42 方向票（42 已明确 40-cycle 退出方向票）；不得放宽 P4b（只收紧不放松）；不得用 2019/2030 这类单点预言做规则；不得把康波相位写进 `macro_constraint.json` 的 caps 计算。

---

## 2. 四层周期口径表（冻结版初稿）

| 层 | 经典长度 | 驱动机制 | 可观测代理（本地/可补） | 最小样本门槛 | 能否方向化 | 证据 |
|---|---|---|---|---|---|---|
| 康波（长波） | 45–60 年 | 技术革命集群 + 资本积累 + 商品/价格长波 | **无可算代理**：能源消费 56 年周期 [S3] 为预印本且作者自认置信度「按科学标准很差」，仅作学术旁证、**不实现**；本仓无 200 年级别长史 | 不适用（永不通过） | **否**，仅 background_label | A（争议）/C（分期表） |
| 库兹涅茨（地产） | 15–25 年（周用 20–25） | 建筑/住宅投资、人口迁移 | 住宅投资/GDP、HOUST、PERMIT、房价指数 | ≥60 年 && ≥2.5 轮 | 弱（仅相位先验） | B |
| 朱格拉（中周期） | 7–11 年 | 设备投资/产能更新 | 设备投资分项、GPDI、产能利用率、资本品订单 | ≥40 年 && ≥3 轮 | 可（调制器级） | B |
| 基钦（库存） | 3–5 年（约 40 个月） | 库存/需求错配（梅茨勒） | 产成品存货同比 × 营收同比（中）；ISRATIO/BUSINV × 实际销售（美） | ≥20 年 && ≥4 轮 | 可（调制器级） | B |
| （参照）美林时钟 | 3–5 年 | 增长 × 通胀 | INDPRO YoY × CPI YoY | 已有 | 已实现（P2） | B |
| （参照）FEDFUNDS 真实周期 | 不定 | 政策利率 | FEDFUNDS 状态机 | 已有 | 已实现（P1） | A（本仓） |

> 长度定义交叉来源：基钦 3–5 年、尤格拉 7–11 年、库兹涅茨 15–25 年、康波 45–60 年 [S15]；朱格拉≈10 年、由设备投资驱动 [S16]；库兹涅茨≈20 年、以建筑业兴衰为标志 [S17]。

**关键取舍**：`长度` 只用于**设定带通滤波的通带**与**命名**，不用来"按年份切阶段"。切阶段一律由数据（转折点算法/代理阈值）决定，否则就是循环论证。

---

## 3. 周金涛《涛动周期论》拆解：哪些能用、哪些不能用

### 3.1 可用的部分（结构，C 级）

| 要素 | 内容 | 工程化方式 | 风险 |
|---|---|---|---|
| 四周期嵌套 | 60 年康波 ⊃ 3 个地产周期 ⊃ 每地产 2 个中周期 ⊃ 每中周期 3 个库存周期（即 3/6/18）[S4] | 作为**一致性校验器**：各层相位组合是否落在历史出现过的组合集合内 | 转述存在 9 次投资周期版本 [S5]，须固定一版 |
| 康波四阶段 | 回升 → 繁荣 → 衰退 → 萧条（熊彼特式）[S18] | 文献相位表 → 只作 background_label | 起止年份各源不一 [S6][S7] |
| 康波与资产 | 衰退期商品牛 [S18]；萧条期现金/债、回升期新技术股权（后两项为媒体外推，待原书核实） | **仅前端文献观点展示，不参与任何计算** | 不可检验，且与美林时钟重叠 |
| 「人生财富靠康波」 | 一生约 3 次大机会（2008 / 2019 / 2030 附近）[S19] | **不工程化**，仅作为叙事说明 | 单点预言不可作为规则 |
| 拐点判断 | 以商品价格/库存/美元与历史类比定位 | 全部替换为 §4 的算法口径 | 类比不可复现 |

### 3.2 必须拒绝的部分

- **精确到年的拐点预言**（如"2019 是低点"）：事后看，A 股 2019-01 的 2440 与 BTC 2018-12 的 ~3200 确实接近，但美股真正的低点在 2020-03 —— 「低点」定义（收盘/盘中、单市场/多市场）不同即结论不同，属不可复现口径。
- **把康波相位当作交易/配置的强约束**：样本 2 轮，任何回测都会过拟合。
- **"萧条期未尽 vs 回升期已启"之争**：媒体层面仍在争 [S20]，说明相位判定本身不可证伪，只能标 `disputed=true`。

### 3.3 口径冲突登记（落地前必须冻结）

| 项 | 版本 A | 版本 B | 处理 |
|---|---|---|---|
| 中周期数量/康波 | 6 个中周期 [S4] | 9 个投资周期 [S5] | 冻结 A（60/20/3 的整数嵌套自洽） |
| 第五次康波衰退期 | 2005–2019 [S6] | 2005–2016 [S7] | 冻结 A，并在产物写 `source` 与 `alternatives` |
| 第五次康波萧条期 | 2019–2030 [S6] | 2016– [S7] | 同上，且标 `disputed=true` |
| 前四次康波分期依据 | 范·杜因《创新随时间的波动》[S7] | — | 蒸馏时以原书为准，媒体转述仅作索引 |

> 结论：`theory_cycle.json` 的康波层字段必须带 `source` / `alternatives` / `disputed`，永不输出单一"权威相位"。

---

## 4. 传统金融周期识别的可复用方法（工程口径）

| 方法 | 作用 | 关键约束 | 本仓取舍 |
|---|---|---|---|
| Bry-Boschan(1971) / Harding-Pagan(2002) | 从单序列提取峰谷，复刻 NBER 转折点 | 需最小相位/最小周期长度参数；对噪声与端点敏感 [S11] | **采用**：基钦/朱格拉的转折点提取主算法 |
| 多序列共同转折点 | 从一篮子指标合成共同转折点 | 需先行/同步/滞后分类 [S21] | 采用（简化版）：库存/营收/产出三序列投票 |
| Hamilton 马尔可夫切换 | 概率化 regime（扩张/收缩） | 需足够长样本；状态数须预注册 [S12] | 暂不采用（P5/P6 之后再评估） |
| HP 滤波 / 双 HP | 去趋势取周期 | 端点偏差、λ 需预注册 [S14] | 采用（仅作辅助，产物标 `low_conf_endpoint`） |
| Christiano-Fitzgerald 带通 | 保留 6–32 季度（基钦+朱格拉）通带 | 双侧滤波非因果，实时需单侧近似 [S14] | 采用（单侧近似 + 末端 6 期低置信） |
| OECD CLI | 只给转折点定性信号 | 明确"qualitative rather than quantitative" [S13] | 参照其门禁思路，不自建 CLI |
| 库存四阶段（中/美） | 基钦相位 | 中国：产成品存货同比 × 营业收入同比 [S8][S9]；美国：库存/销售比 × 实际销售 | **采用**：基钦层主口径 |
| 减半时钟（加密） | 4 年相位 | 历史三次顶 525/546/534 天、底 406/364/366 天，机械规则（ATH 后 ≥45% 回撤）事后标注 [S22]；峰值振幅单调衰减（MVRV 5.88→4.72→3.96→2.74）[S22] | **仅相位参考**，不进入方向；与 11 域 `cycle_features.py` 的减半锚点同源但**不跨域 import** |

**方法纪律**（继承 40 SPEC §七风险 3）：参数预注册并版本化、末端低置信、Walk-Forward、最近 20% 封板、最小复杂度优先。

---

## 5. 数据门槛与可得性（本地 18 域实况）

### 5.1 已在采集（`18/data_center/collectors/macro/fred_collector.py`）

`FEDFUNDS` `RRPONTSYD` `DFII10` `T10YIE` `M2NS` `M2SL` `WALCL` `CPIAUCSL` `PPIACO` `INDPRO` `PAYEMS` `ICSA` `WTREGEN` `JTSQUR` `JTSJOL` `UNRATE` `CIVPART` `RSAFS` `RSXFS` `GDPC1` `PCEC` `GPDI` `GCE` `NETEXP` `GDPNOW` + 海外政策利率

### 5.2 缺口（按层）

| 层 | 缺什么（18 域未采集） | 实测可得性（2026-12-16 `fredgraph.csv` 免 key 逐序列核） | 处置 |
|---|---|---|---|
| 康波 | 200 年级别实际商品价格/产出 | 本仓无，且无可靠免费长史 | 不补，永久 `background_only` |
| 库兹涅茨 | `HOUST` / `PERMIT` / `CSUSHPINSA` | `HOUST` **1959-01→814 obs**（约 3.3 轮 ✓）；`CSUSHPINSA` **1987-01→477 obs**（约 2 轮 △）；`PERMIT` 未测 | 补 `HOUST` + `CSUSHPINSA`；房价分项标 `degraded` |
| 朱格拉 | 设备投资分项、`CAPUT`、资本品订单 | `CAPUT` 免 key 端点返回 HTML（不可用，需 API key）；`NEWORDER`/`AMTMNO` **1992-02→417 obs**（约 3.8 轮 ✓ 勉强过 3 轮）；`GPDI` 1947→ 可用 | 主代理 `GPDI`（1947→），辅助 `NEWORDER` |
| 基钦（美） | `BUSINV` / `ISRATIO` / `MRTSSM44000USS` | `BUSINV`/`ISRATIO` **1992-01→417 obs**（约 8.5 轮 ✓）；零售销售分项未测 | 补 2 序列即可算美版四阶段；**仅 1992 起，需标 2020-03 结构断点** |
| 基钦（中） | 工业产成品存货同比、营业收入同比 | 非 FRED，本仓零数据 | **用户重点项**：升为 P0 数据决策（见 §5.4） |
| 全域 | HY OAS 仅 2023-11 起 790 条 [S23] | 沿用 29 域 | 代理规则不变 |

> 历史深度**实测**（2026-12-16，与 29 域文档 [S23] 记载不一致处以实测为准）：`INDPRO` 1919-01→**1294 obs**、`CPIAUCSL` 1947-01→**959 obs**（1947 起；1913 起的是 `CPIAUCNS`）、`GDPC1` 1947-01→319 obs、`BUSINV`/`ISRATIO` 1992-01→417 obs、`HOUST` 1959-01→814 obs、`CSUSHPINSA` 1987-01→477 obs。
> 由此：**基钦 4 轮稳过（美版）、朱格拉 3 轮勉强过、库兹涅茨 2.5 轮可过（`HOUST` 代理）、康波永不通过**。
> 注：29 域文档中的「`INDPRO` 1922 条」「`CPIAUCSL` 1589 条」本次实测不复现，需其自身复核；本域一律以实测为准。

### 5.3 门禁规则（写死在 params，不允许运行时调）

```
kondratieff : 永远 background_only（不校验样本，直接封顶）
kuznets     : n_cycles >= 2.5 且 span >= 60y 否则 degraded / unavailable
juglar      : n_cycles >= 3   且 span >= 40y 否则 degraded
kitchin     : n_cycles >= 4   且 span >= 20y 否则 degraded
任一 available=false → 该层 direction=null，不得插补
```

### 5.4 中国库存数据接入（P0 数据决策，因库存为本次重点）

| 路径 | 内容 | 可得性 | 风险 |
|---|---|---|---|
| A. 国家统计局月度库 | 「工业企业产成品存货同比」「工业企业营业收入同比」 | 公开、免费、月度、2000→ | 口径为规模以上工业，非全经济；需自建抓取与版本留痕 |
| B. Wind / Tushare / Choice | 同口径序列 + 一致预期 | 需账号/授权 | 授权合规与成本；接口字段变动 |
| C. 券商研报二手序列 | 历史相位标注（C 级） | 免费 | 不可复现、无原始序列，只能作交叉校验 |

推荐：**A 为主、C 为交叉校验**；B 仅在已有授权时启用。三条路径都拿不到 → 库存层仅输出美版，产物标 `proxy_domain="US"`，禁止把美版相位套到加密/A 股叙事上。

---

## 6. 应用矩阵：理论周期在 40 里的「能用/不能用」

| 输出形态 | 允许？ | 消费方 | 说明 |
|---|---|---|---|
| **background_label**（康波相位，带 source/disputed） | ✅ | 前端 tab、43 战略承接叙事、39 语义 | 只读展示，不参与任何计算 |
| **phase_prior**（朱格拉/基钦相位 → 资产偏好先验；**康波禁入**） | ✅（条件） | P4 象限先验加权 | 仅当 `confidence>=medium`、控制 P2 象限后偏相关显著、且与 P2 不冲突；冲突时 P2 优先 |
| **modulator**（±5pp 仓位带 / 0.9–1.1 乘数） | ✅（第二阶段） | P4 / P4b | 独立引擎验证 ≥1 个月后开启；P4b 仍只收紧 |
| **direction_vote**（多/空方向票） | ❌ 永久禁止 | — | 42 已明确 40-cycle 退出方向票 [S24] |
| **写入 macro_constraint caps** | ❌ 禁止 | — | caps 只由 P1–P4 规则层产生 |

**与真实周期的印证关系**（SPEC §1 核心认知「预期 vs 真实」）：理论周期=预期，FEDFUNDS=真实；两者背离只降置信度、不改方向，背离事件写入 `theory_cycle.divergence` 供前端展示与 23 矛盾论参考。

---

## 7. 独立引擎设计（P1b）

### 7.1 定位与边界

```
现有：p1_real_cycle.py ──┐
      p1_ma200_anchor.py ─┼→ cycle_state.json ─→ P2 → P3 → P4 → P4b
新增：p1b_theory_cycle.py ─→ theory_cycle.json（独立产物，不被 P1–P4b 读取）
                          └→ 前端 /dashboard/cycle「理论周期」tab
```

- 独立进程、独立产物、独立参数、独立测试；**第一阶段零耦合**（P1–P4/P4b 代码不改一行）。
- 仅第二阶段（验证通过后）在 `p4_strategy_mapping.py` 增加一个**可选读取**：`theory_cycle.json` 缺失/过期/降级 → 行为与今天完全一致（FAIL-OPEN）。
- 红线：不写 `cycle_state.json`、不写 `macro_constraint.json`、不触发任何执行层。

### 7.2 产物 schema（`theory_cycle.v1`）

```json
{
  "schema": "theory_cycle.v1",
  "generated_at": "2026-12-16T00:00:00+00:00",
  "params_version": "theory_cycle_params.v1",
  "disclaimer": "周期理论为背景与先验，不构成方向判断；康波样本不足两轮，禁止统计推断",
  "cycles": {
    "kondratieff": {
      "length_years": [45, 60], "method": "literature_phase_table",
      "phase": "depression", "phase_since": "2019", "source": "S6",
      "alternatives": [{"phase": "depression", "phase_since": "2016", "source": "S7"}],
      "disputed": true, "direction": null, "confidence": "background_only",
      "n_cycles_in_history": 2.2, "gate": "background_only"
    },
    "kuznets":  { "method": "proxy_bandpass", "phase": null, "direction": null, "confidence": "degraded", "gate": "degraded", "missing": ["HOUST", "PERMIT", "CSUSHPINSA"] },
    "juglar":   { "method": "bry_boschan_bandpass", "phase": "expansion|peak|contraction|trough", "turning_point": "YYYY-MM", "months_since_turn": 0, "direction": 0, "confidence": "low|medium|high", "n_cycles": 0, "gate": "ok|degraded" },
    "kitchin":  { "method": "inventory_revenue_4phase_cn|inventory_sales_ratio_4phase_us", "proxy_domain": "CN_industrial|US", "phase": "active_restock|passive_restock|active_destock|passive_destock", "as_of_period": "YYYY-MM", "data_lag_months": 2, "months_since_turn": 0, "direction": 0, "confidence": "low|medium|high", "n_cycles": 0, "cross_check": "pmi_gap|missing", "structural_break": ["2020-03"], "gate": "ok|degraded" }
  },
  "nesting": { "ratio": "1:3:6:18", "consistent": true, "violations": [], "note": "比例仅作一致性校验，不作相位推断" },
  "divergence": { "vs_real_cycle": "none|minor|major", "vs_merrill": "none|minor|major", "detail": "" },
  "data_quality": { "coverage": {"INDPRO": {"first": "1919-01", "last": "2026-11", "n": 0}}, "degraded": [], "endpoint_low_conf": true },
  "trace": { "steps": [], "warnings": [] }
}
```

### 7.3 计算流程（伪代码）

```
1 load params（预注册，禁止运行时改）
2 取数：INDPRO / PAYEMS / GPDI / GDPC1 / CPIAUCSL / 库存缺口序列
3 每层：
   a 若 method=literature_phase_table → 读人工版本化表 config/kondratieff_phase_table.v1.json（仅允许人工 PR 升级版本；产物携带 table_version / reviewed_by / reviewed_at），置 background_only，direction=null
   b 若 method=inventory_revenue_4phase → 两序列 YoY 方向组合 → 四阶段（基钦）
   c 若 method=bry_boschan_bandpass → CF 带通(通带=该层长度) → Bry-Boschan 峰谷 → 相位
4 门禁：n_cycles / span 不达标 → degraded 或 unavailable（direction=null）
5 一致性：嵌套比例 + 与 real_cycle / merrill 的背离等级
6 原子写 theory_cycle.json（tmp + os.replace，复用 P4b 原子写惯例）
7 任何异常 → 写出 degraded 版本并退出 0（不阻塞日更管线）
```

### 7.4 参数文件（`config/theory_cycle_params.json`）

| 参数 | 初值 | 说明 |
|---|---|---|
| `kondratieff.phase_table` | 冻结版本 A（§3.3） | 含 alternatives，不参与计算 |
| `kuznets.band` | 15–25 年 | 带通通带 |
| `juglar.band` | 7–11 年 | 带通通带 |
| `kitchin.band` | 3–5 年 | 带通通带（与四阶段规则互为校验） |
| `bry_boschan.min_phase` | 层长度中值 × 0.25 | 最小相位长度（R18 由「层长度的 50%」修正，原口径对朱格拉只折算 1.75y 过松） |
| `bry_boschan.min_half_phase` | 通带下沿 × 0.4 | 半周期硬校验：峰谷距短于此且振幅未扩大 → 判为同一相位内噪声（R18 新增） |
| `bry_boschan.endpoint_guard` | `min_phase_obs / 2` | 首尾对称端点保护：首尾各若干观测不参与极值识别（R18 新增；仅防末端会把「数据起点恰好是窗口最大」误判成峰） |
| `bry_boschan.min_cycle` | 层长度下限 | 最小整周期 |
| `endpoint_low_conf_periods` | 6 | 末端低置信期数（对齐 SPEC §七-3b）；实际相位确认窗口 = `max(该值, endpoint_guard+1)`，未达则相位写 `undetermined_endpoint`（R18） |
| `gate.n_cycles` | `{kuznets:2.5, juglar:3, kitchin:4}` | 门禁 |
| `enable_modulator` | `false` | 第二阶段开关，默认关 |
| `kondratieff.table_file` | `config/kondratieff_phase_table.v1.json` | 人工版本化资产，仅 PR 升级，禁止代码内硬编码年份 |
| `kitchin.update_freq` | `monthly` | 月频更新；禁止随日更管线重算相位 |
| `kitchin.phase_confirm_n` | `2` | 连续 2 期同向才切相位（防抖动） |
| `kitchin.min_phase_months` | `6` | 最短相位持续（层长度 50%） |
| `kitchin.data_lag_months` | `2` | 相位日期回填为数据所属月，不用发布日 |
| `kitchin.deflate_revenue` | `true` | 营收优先 PPI 平减实际化，另存名义版双向披露 |
| `kitchin.cross_check` | `PMI_new_order_minus_inventory` | 交叉校验缺失 → 置信度强制降一档 |
| `kitchin.structural_break` | `["2020-03"]` | 断点后样本判「当前相位」，断点前仅用于计轮次与规则校核 |
| `modulator.max_corr_with_merrill` | `0.7` | 与 P2 象限相关系数超阈值 → 禁用调制器 |

### 7.5 测试（沿用 40 `tests/` 风格）

- `test_theory_cycle_gate.py`：样本不足 → `direction is None` 且 `gate != ok`
- `test_theory_cycle_kondratieff.py`：康波永远 `background_only`、`direction is None`、`disputed is True`
- `test_theory_cycle_kitchin.py`：四阶段映射表全覆盖（构造 4 组 YoY 方向组合）
- `test_theory_cycle_atomic.py`：写产物失败不留半文件
- `test_theory_cycle_failopen.py`：输入缺失 → 退出 0 + `degraded`

---

## 8. 前端「理论周期」Tab 信息架构

现状：`/dashboard/cycle` 只有一块 `CycleThinkingPanel`（消费 `/api/cycle`）[S25]。改造为页签结构，**不改动现有卡片**。

| 页签 | 内容 | 数据源 | 红线提示 |
|---|---|---|---|
| 真实周期（现有） | 现有 `CycleThinkingPanel` | `/api/cycle` | 不变 |
| **理论周期（新）** | 四层嵌套时间轴（康波/地产/中/库存）+ 当前相位卡 + `n_cycles`/`gate`/`evidence_level` | `/api/cycle/theory` → `theory_cycle.json` | 康波卡固定红标「背景标签·样本仅 2 轮·禁作方向依据」 |
| 嵌套一致性（新，可并入上一页签） | 比例校验结果 + 违例项 + 与真实周期/美林背离等级 | 同上 | — |
| 数据门槛（新，可并入） | 每层缺什么数据、当前 degraded 原因、补数清单 | 同上 + `data_quality` | 缺数必须显式展示，不得静默降级 |

实现约定：
- 复用 `CycleThinkingPanel` 的 `Card` 折叠卡片模式与 `confidenceBadge` 样式；新增 `TheoryCyclePanel.tsx`。
- API 侧在 `src/lib/cycle-data.ts` 增加 `readCycleArtifact("theory_cycle.json")`，新增 `app/api/cycle/theory/route.ts`（只读、`research_only: true`）。
- 时间轴渲染：横向 4 条嵌套条（康波 60y / 地产 20y / 中 10y / 库存 4y）+ 当前位置游标；只用 CSS，不引新图表库（仓内已装 recharts 3.8.1，但嵌套条用 div 更轻）。
- 禁止：前端做任何周期计算；所有相位/门禁由后端产物给出。

---

## 9. 书籍/文献蒸馏清单（分优先级）

| 优先级 | 对象 | 要提取什么 | 产出 |
|---|---|---|---|
| **P0** | 周金涛《涛动周期论：经济周期决定人生财富命运》 | 四周期嵌套比例的原始表述、康波四阶段起止、拐点判据、大类资产映射、原始预测与事后验证 | `docs/DISTILL-涛动周期论-v1.md`（相位表 + 映射表 + 可证伪清单） |
| **P0** | 《人生就是一场康波》（演讲/访谈）[S19] | 口径简化版，用于交叉校验书中表述 | 并入上表 |
| P1 | 熊彼特《经济发展理论》/《商业周期》 | 三周期源头、创新集群 | 理论溯源章节 |
| P1 | 范·杜因《创新随时间的波动》(The Long Wave in the World Economy) | 前四次康波分期依据 [S7] | 康波 phase_table 权威来源 |
| P1 | Solomou《Phases of Economic Growth 1850–1973》 | 康波否定的实证细节 | 「为何禁止统计」证据链 |
| P2 | Burns & Mitchell《Measuring Business Cycles》 | 基准周期、扩散指数 | 转折点算法思想 |
| P2 | Hamilton(1989)、Harding-Pagan(2002)、Christiano-Fitzgerald(2003) | 方法参数与陷阱 | 参数表附录 |
| P2 | Perez《技术革命与金融资本》 | 康波阶段 ↔ 泡沫/金融资本 | 叙事层（不进计算） |
| P3 | Minsky《稳定不稳定的经济》 | 明斯基时刻（11 域已在用 Minsky 周期） | 与 11 域口径对齐 |
| P3 | OECD CLI 手册 [S13]、ECRI 方法说明 | 转折点定性原则 | 门禁设计参考 |

蒸馏纪律：每本书产出「可计算项 / 仅叙事项 / 明确拒绝项」三栏；可计算项必须落到 §2 或 §7.4 的参数表，否则视为未蒸馏。

---

## 10. 分阶段落地计划

| 阶段 | 内容 | 验收 | 不改什么 |
|---|---|---|---|
| **S1（本次）** | 本调研报告评审定稿 → 冻结 §2 口径表、§3.3 冲突登记、§7.4 参数初值 | 用户确认 | 不动代码 |
| **P0.5（新增·门禁）** | 离线增量检验：控制 P2 美林象限后，基钦/朱格拉相位对 BTC/SPX 未来 20/60 日收益是否仍有边际 IC 与显著偏相关 | **通过才进 S2**；不通过 → 只交付「前端展示 + 文献相位表」，**不建 P1b 引擎** | 回放脚本留在临时目录，不进仓 |
| **S2** | 实现 `p1b_theory_cycle.py` + params + 5 个测试；接 `run_daily_pipeline.sh`（失败不阻塞） | 本地跑通；产物 `direction` 全为 null 或仅基钦/朱格拉有值；门禁正确降级 | P1–P4b 零改动 |
| **S3** | 前端 `/dashboard/cycle` 加「理论周期」页签 + `/api/cycle/theory` | 页面可读、缺数显式展示、红标到位 | 不动交易 UI |
| **S4** | 观察期 ≥3 个月（月频相位，1 个月不足以产生切换事件）：按「相位存续月数 × 资产后续 20/60 日收益」记录命中/背离 | ≥3 次相位事件或 ≥3 个月存续记录，且控制 P2 后的偏相关复核仍成立 | 仍不耦合 |
| **S5** | 若 S4 通过 → 在 P4 开 `enable_modulator`（±5pp / 0.9–1.1 乘数），P4b 不变（只收紧） | 回归：关闭开关时产物与 S2 完全一致 | 42/43/50 仍不消费 theory_cycle |

> **永久不做**：theory_cycle → 方向票；theory_cycle → macro_constraint caps；用康波相位调仓。

---

## 11. 风险登记

| 风险 | 概率 | 影响 | 缓解 |
|---|---|---|---|
| 端点偏差导致相位反复跳变 | 高 | 前端展示抖动、被误读为信号 | 末端 6 期低置信 + 相位切换需连续 2 期确认 + 最短持续期 |
| 康波相位被当成交易依据 | 中 | 违反红线 | schema 强制 `direction:null` + 前端红标 + 测试断言 |
| 口径混用（6 vs 9 中周期） | 高 | 结论不可复现 | §3.3 冻结 + `alternatives` 字段留痕 |
| 缺数静默降级 | 中 | 假阳性 | `data_quality.degraded` 必填 + 前端展示 |
| 与美林时钟重复计权 | 高 | 双重计算同一信号 | S5 调制器只在「与 P2 象限不冲突」时生效；冲突记 divergence 不生效 |
| 理论先行、验证滞后 | 中 | 造出一套好看的伪科学 | 每个可计算项必须有测试 + 门禁 + 降级链，否则不进代码 |
| 库存相位被价格扰动假切换 | 高 | 相位抖动、误判复苏/滞胀 | 营收 PPI 平减 + PMI 新订单−库存 交叉校验 + 缺校验降一档 |
| 2020 前后库存机制混算 | 高 | 当前相位被历史机制污染 | `structural_break=["2020-03"]`，当前相位只用断点后样本 |
| 月频信号被当择时用 | 中 | 下游误读为日级信号 | `update_freq=monthly` + 前端标注数据滞后 2 个月 + P4 只做月份级仓位带 |
| 增量不足仍强行落地 | 中 | 建出无人使用的引擎（装饰品） | P0.5 门禁前置；不通过只交付展示层 |

---

## 12. 参考文献

| ID | 来源 | 级别 |
|---|---|---|
| S1 | [Long Waves, Technological Innovation, and Relative Decline (International Organization)](https://www.cambridge.org/core/journals/international-organization/article/abs/long-waves-technological-innovation-and-relative-decline/AE18617B10E2627664B4C6874E8BE402) — 15 项实证 10 支持/5 反对；Solomou 拒绝康波分期 | A |
| S2 | [The Regularity of Business Cycles (NBER)](https://www.nber.org/chapters/c10379.pdf) — 「第 4 次康波」分期可疑 | A |
| S3 | [A Hard-Science Approach to Kondratieff's Economic Cycle (arXiv 2410.05285)](https://arxiv.org/pdf/2410.05285v2) — 能源消费 56 年周期，置信度差 | C（预印本） |
| S4 | [还在为买房或买股焦虑吗 看"周期天王"周金涛怎么说（新浪 2016）](http://finance.sina.cn/2016-03-23/detail-ifxqnnkr9885746.d.html) — 1:3:6:18 嵌套 | C |
| S5 | [世间再无周金涛（虎嗅）](https://www.huxiu.com/article/4813217.html) — 3 地产 / 9 投资 / 18 库存 | C |
| S6 | [京华世家·周金涛康波周期理论精要](https://www.jinghuawealth.com/news/info/1254.html) — 1982–1991/1991–2004/2005–2019/2019–2030 | C |
| S7 | [目前四大经济周期分别处于哪个阶段（东方财富研报 PDF）](https://pdf.dfcfw.com/pdf/H3_AP202007081390299373_1.pdf) — 范·杜因前四次 + 周金涛第五次 1982–1991/1991–2005/2005–2016/2016– | B/C |
| S8 | [库存周期是把握今年行情的胜负手（东方财富研报 PDF）](https://pdf.dfcfw.com/pdf/H3_AP202302211583450155_1.pdf) — 产成品存货同比 × 营业收入同比 | B |
| S9 | [库存周期与普林格时钟有什么关系（新浪财经研报）](https://stock.finance.sina.com.cn/stock/go.php/vReport_Show/kind/lastest/rptid/741779603834/index.phtml) — 四阶段判定规则 | B |
| S10 | [基钦周期：经济内涵与金融影响（金融时报）](https://www.financialnews.com.cn/ll/sx/202309/t20230911_278688.html) | B |
| S11 | [A Comparison of the Real-Time Performance of Business Cycle Dating Methods (St. Louis Fed WP 2005-021)](http://research.stlouisfed.org/wp/2005/2005-021.pdf) — Bry-Boschan + Harding-Pagan | A |
| S12 | [Estimating Turning Points Using Large Data Sets (NBER w16532)](https://www.nber.org/system/files/working_papers/w16532/w16532.pdf) | A |
| S13 | [OECD Composite Leading Indicators FAQ](https://read.oecd-ilibrary.org/en/data/insights/data-explainers/2024/04/composite-leading-indicators-frequently-asked-questions.html) — CLI 只给转折点定性信息 | A |
| S14 | [Cycle Extraction: PAT vs HP vs Christiano-Fitzgerald (OECD)](https://web-archive-storage.oecd.org/aemint-web-archive-prod/web-archive/81/81a4c9971fc8d8c1b449f6e4f3785b39787856519c3db14df75dabfb9fb40a0a.pdf) | A |
| S15 | [论长波（中国人民大学）](http://crpe.ruc.edu.cn/EN/article/downloadArticleFile.do?attachType=PDF&id=676) — 四周期长度定义 | A/B |
| S16 | [了解四大经济周期读懂经济运行规律（中国经济周刊）](http://paper.people.com.cn/zgjjzk/pc/content/202502/17/content_30061564.html) — 朱格拉≈10 年、设备投资驱动 | B |
| S17 | [中国投资者网·经济周期](https://www.investor.org.cn/xxzx/tjzl/tjnrgmjytx/bk/kj/202302/P020230316545374245330.pdf) — 库兹涅茨 15–25 年、建筑周期 | B |
| S18 | ["周期天王"20 大预言（新浪财经）](https://finance.sina.com.cn/roll/2017-05-09/doc-ifyexxhw2934791.shtml) — 康波四阶段定义 | C |
| S19 | [人生就是一场康波（新浪财经 2019）](https://finance.sina.com.cn/wm/2019-07-11/doc-ihytcitm1363640.shtml) — 三次人生机会 | C |
| S20 | [康波周期之辩：萧条期未尽 VS 回升期开启（网易）](https://www.163.com/dy/article/L7CVQS1I05568W0A.html) — 相位争议 | C |
| S21 | [什么是周期分析法（国家统计局）](https://www.stats.gov.cn/zs/tjws/tjfx/202301/t20230101_1903967.html) — 先行/同步/滞后指标法 | A |
| S22 | [Bitcoin Runs on a Clock (arXiv 2607.26188)](https://arxiv.org/pdf/2607.26188v2) + [Where Are We In The Crypto Cycle (DigitalSurge)](https://digitalsurge.com.au/media/2026/06/where-are-we-in-the-crypto-cycle-market-insights-report.pdf) — 525/546/534 天顶部、振幅衰减 | C |
| S23 | 本仓 [29/docs/RESEARCH-周期regime与三底leadlag-v0.1.md](../../29-事件驱动策略系统/docs/RESEARCH-周期regime与三底leadlag-v0.1.md) — 云端 FRED 实测深度、HY OAS 缺口 | C（实测） |
| S24 | 本仓 [42/docs/INTEGRATION-50-v0.1.md](../../42-神经网络交易协调层/docs/INTEGRATION-50-v0.1.md) — 40-cycle 已退出方向票、只记录不生效 | 本仓契约 |
| S25 | 本仓 [3.1-FRONTEND/src/app/dashboard/cycle/page.tsx](../../3.1-FRONTEND/src/app/dashboard/cycle/page.tsx) + `components/features/cycle/CycleThinkingPanel.tsx` | 本仓实现 |

---

## 13. 待用户决策

1. **P0.5 增量检验是否作为开工前置门禁**（评审决议：必须前置；不通过则不建引擎，只交付前端展示 + 文献相位表）。
2. §2 口径表与 §3.3 冲突冻结版本是否确认（推荐：版本 A = 1:3:6:18 + 2005–2019 衰退 / 2019–2030 萧条 + `disputed=true`）。
3. **中国库存数据路径选择**（§5.4）：A 国家统计局为主 + C 研报交叉校验（推荐）/ B 商业库 / 暂只做美版。
4. 18 域补数范围（按实测可补且有用）：`BUSINV`、`ISRATIO`、`HOUST`、`CSUSHPINSA`、`NEWORDER`、`AMTMNO`（`CAPUT` 免 key 不可用，需 API key 另行决策）。
