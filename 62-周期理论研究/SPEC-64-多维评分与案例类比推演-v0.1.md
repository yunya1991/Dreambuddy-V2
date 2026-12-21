# SPEC：多维评分与案例类比推演（Multi-Factor Scoring & Analog Reasoning）v0.1

> 状态：**draft v0.4**（v0.1 经 [REVIEW-64](./docs/REVIEW-64-多维评分与案例类比推演-v0.1.md) 修 P0×3；v0.2 按 [RESEARCH-64](./docs/RESEARCH-64-四周期嵌套的资产影响机制-v0.1.md) 重写 §四；**v0.3 按用户 2026-12-21「不能刻舟求剑」重写 §5.2/5.3：多维强度相似度主导 0.70、相位降为方向二值粗筛 0.10、强度改用核加权 `pred` 而非历史中位数、新增 `strength_adjust` 与 `n_eff`、`layer_effect` 改用层强度三分位而非阶段标签**；**v0.4 按 [RESEARCH-64c](./docs/RESEARCH-64c-analog-ensemble成熟做法-v0.1.md) 修正类比方法论：①新增 AnEn 等权基准轨 `pred_equal`（原始 AnEn 是「σ 归一化距离 + top-M 等权」，不是核加权）；②撤回「核加权是 AnEn 标准做法」的错误表述，改标「本项目变体」；③`n_eff` 出处更正为 Kish 设计效应，AnEn 文献未用作闸门 → 改标本项目工程约定；④`pred_band80` 补「带宽膨胀」与「M=8 时离散度自身抽样误差约 ±50%」两条限定；⑤新增 MODWT 边界纪律；⑥`n_eff<15` 禁用「概率」二字改用「案例占比」**；三图：[架构](./docs/DESIGN-64-cycle-analog-arch.md)、[数据](./docs/DESIGN-64-cycle-analog-data.md)、[前端](./docs/DESIGN-64-cycle-analog-frontend.html)）
> 日期：2026-12-21　**定义**：62-周期理论研究　**实现**：40-周期神经网络系统　**展示**：3.1-FRONTEND　**数据**：18 域 / 19 DAL
> 上游：[SPEC-62 实时引擎 v0.3.2](./SPEC-62-周期实时引擎-v0.1.md)、[SPEC-62 预测引擎 v0.2](./SPEC-62-周期预测引擎-v0.1.md)、[SPEC-63 周期预测与配置 v0.2](./SPEC-63-周期预测与配置-v0.1.md)
> 一句话：**不写推演文章，而是把「推演」拆成可回测的三段计算：多维数据打分 → 四周期框架定相位 → 历史案例类比定强度；资产、方向、配置程度全部由「同相位历史案例的后续表现分布」推出。**

---

## 〇 · 用户对「推演」的定义（2026-12-21 原话）

> 「核心是**多维数据（推演基础）** + **四周期嵌套理论（周金涛理论提供的推演框架）** + **历史经验库推演辅助（历史案例相似性对比，形成不同强度对比，从而推测确定资产、方向、以及配置程度）**」

补充需求（同日）：
1. M0-A3 配置倾斜条要下沉到**具体资产类别**：股票板块 + 龙头资产；加密标的由 OKX 补充；
2. **随着时间推进，按周期推进形成资产与配额数据**（时间序列，不是单点快照）。

### 0.1 三层架构（本 SPEC 的骨架）

```
L1 多维数据层（推演基础）        L2 周期框架层（推演框架）        L3 案例类比层（推演证据）
五维打分 s ∈ [-1,1]        →     四周期「层强度」               →   多维相似案例 top-k
· 周期位置                        · 层强度 = 该层指标实测分        · 相似度 = 五维强度接近度 0.70
· 基本面                          · 相位只做方向二值粗筛            · 核加权推出本次预测值 pred_H
· 技术图表                        · 不用阶段标签做调节变量          · 强度分档 + strength_adjust
· 新闻情绪与资金                                                   · → 资产 / 方向 / 配置程度
· 美联储与宏观
```

### 0.2 与既有 SPEC 的关系（不重复造）

| 既有 | 本 SPEC 用法 |
|---|---|
| `cycle_realtime.json` | 提供 L2 相位、`phase_since`、`elapsed_months`、灵敏度三跑（**不重算**） |
| `cycle_predict.json`（SPEC-63） | 提供 `residual_months`、`p_turn_in_12m`（**不重算**） |
| `allocation_plan.json` | 提供 SAA 基准与 `matrix` 相位 delta（**只读**） |
| 本 SPEC 新增 | L1 五维打分、L3 案例库与类比、`cycle_analog.json`、`allocation_timeline.json` |
| `allocation_tilt`（SPEC-63 已定义） | **唯一倾斜出口不变**；本 SPEC 只提供 `grade_analog` 供其合成（§6.3） |

> 三方关系：`cycle_predict` 定「什么时候转」；本 SPEC 定「转了之后哪类资产、什么方向、多强」；`allocation_tilt` 只负责把两者合成成档位。

### 0.3 与用户示例推演的口径对齐（**硬约束**）

用户提供的 2027 推演认为「2025 年底触底 → 2027H1 主动补库 → 2027H2 被动补库」。引擎实测为：

| 项 | 引擎实测 | 用户示例 | 处置 |
|---|---|---|---|
| 基钦相位 | `active_restock` since **2024-05**，已 31 月 | 2027H1 才主动补库 | **以引擎为准**（用户 2026-12-21 裁决） |
| 下一转折 | anchor+51~72 月 = **2028-08 ~ 2030-05** | 2027H2 | 同上 |
| 含义 | 示例的「2027H1 主升浪」对应引擎的 **2024-05→2028 段**，整体后移约 2 年 | — | 本 SPEC 所有输出以引擎相位为锚 |

> 该裁决写入 `cycle_analog.json#alignment.phase_authority="cycle_realtime"`，前端必须在倾斜条旁标注「相位口径：引擎实测，非外部推演」。

---

## 一 · 能力边界

| 能力 | 本引擎 | 说明 |
|---|---|---|
| 五维标准化打分 | ✅ | 每维 ∈ [−1,1]，含方向定义与缺失降级 |
| 四周期相位组合 | ✅ | 康波只作背景标签，不入相似度硬过滤 |
| 历史案例检索 | ✅ | **多维强度相似度主导（0.70）**，相位仅方向二值粗筛（0.10）；top-k=8，同年去重，库只含 in_sample |
| 强度分档（强/中/弱/负） | ✅ | 由案例后续 H 月分布推出，含 `n` 与分位 |
| 资产方向 | ✅ | 仅当 `n≥5` 且 `|m|>0.5σ` 才给方向，否则「无方向」 |
| 配置程度 | ✅ | 只出档位（±1/±2）与 pp 区间，**不出绝对仓位** |
| 板块 / 龙头 / 加密标的池 | ⚠️ 分级 | 加密 3 年、板块龙头 3 年 → 上限 `experimental` |
| 配额时间序列 | ✅ | `allocation_timeline.json`，季度快照 append-only |
| 绝对仓位百分比 / 买卖动作 / 目标价 | ❌ 永久禁止 | 用户 2026-12-21 裁决「保持相对倾斜」 |
| 康波自算相位 | ❌ 永久禁止 | 只读契约（C 级），仅作背景 |
| 写回 `allocation_plan.json` / 改 `asset_alloc.py` | ❌ 禁止 | 零改动 |

---

## 二 · L1 输入：多维数据（实测 2026-12-21）

数据源：`19-数据访问层/data/dreambuddy_core.db` → `mm_metrics`，只读。序列定位与参考行规则沿用 SPEC-62 §2.4（`import cycle_realtime_core`，不重写）。

### 2.1 五维数据映射

| 维度 | 指标（实测可用） | 覆盖 | 方向定义 |
|---|---|---|---|
| **周期位置** | `cycle_realtime.layers.<l>.phase_angle_deg / elapsed_months / state` | 实时 | 相位越接近「复苏/补库起点」→ 越高分；接近「衰退/去库末端」→ 越低分 |
| **基本面** | `BUSINV` 419｜`ISRATIO` 419｜`RSAFS` 653｜`GPDI` 553｜`INDPRO` 2175｜`HOUST` 816｜`PPIACO` 1369｜`CPIAUCSL` 960｜`PAYEMS` 1054｜`UNRATE` 1180｜`GDPC1` 553｜`CIVPART` 1181｜`JTSJOL` 547｜`GDPNOW` 296 | 长 | 库存/订单/生产/就业的相对强弱 |
| **技术图表** | `NASDAQCOM` 14895｜`SP500` 3351｜`NIKKEI225` 737｜`DCOILWTICO` 10374｜`DCOILBRENTEU` 769｜`DHHNGSP` 758｜OKX 15 标的（约 3 年） | 混合 | 趋势（价 vs MA200）、相对强弱、距 52 周高/低 |
| **新闻情绪与资金** | `social_volume.news_count_24h` 34439｜`fear_greed` 4848｜`fear_greed_enhanced`（capital_flow/funding/momentum/volatility 各 1668）｜`okx_derivatives.funding_rate_pct` 3720 / `open_interest_usd` 1128｜`etf_flow`（BTC 现货 ETF 10+ 只） | 中 | 情绪极端反向、资金流顺向 |
| **美联储与宏观** | `FEDFUNDS` 871｜`DGS10` 17035｜`T10Y2Y` 12631｜`T10YIE` 5992｜`DFII10` 5991｜`WALCL` 2278｜`RRPONTSYD` 3369｜`DTWEXBGS` 6062｜`BAMLH0A0HYM2` 811｜`M2SL` 856 / `M2NS` 1653｜`ECBDFR` 10439｜`ECBMLFR` 10439 | 长 | 流动性宽松/收紧、实际利率、信用利差、曲线形态 |

### 2.2 标的池（用户 2026-12-21 裁决：加密 + 美股板块龙头）

| 池 | 标的 | 数据源 | 覆盖 | 上限 tier |
|---|---|---|---|---|
| 加密 | BTC / ETH / SOL / BNB / XRP / DOGE / ADA / AVAX / LINK / DOT / UNI / AAVE / ARB / APT / OKB | `okx` 已有 15 个（部分）；缺的由 OKX 补 | 约 3 年 | `experimental` |
| 商品 | `XAU`（OKX）｜`DCOILWTICO`｜`DCOILBRENTEU`｜`DHHNGSP` | 已有 | 3 年 / 40 年 | 长序列可 `validated` |
| 美股板块 | 10 只行业 ETF（XLK/XLE/XLB/XLI/XLV/XLF/XLU/XLP/XLY/XLC）+ COPX（铜矿） | **新增** `yahoo_long` | **实测 28 年**（XLK/XLE 1998-12-22 → 2026-12-18，7041 行；COPX 16.7 年） | 按覆盖判定，可 `validated` |
| 美股龙头 | NVDA/MSFT/AAPL/GOOGL/AMZN/META/TSLA/AVGO/AMD/MU/ANET/FCX/AA/NEM/VST/CEG/LLY/XOM/CVX/CAT | **新增** `yahoo_long` | 按上市日，多数 >20 年（CEG 2022 起 → 仅 `experimental`） | 逐标的按覆盖判定 |
| 债券/汇率 | `^TNX`（收益率，**禁止当总收益**）｜`DX-Y.NYB` | 已有 | 3 年 | `insufficient` |

> **硬规则（v0.4 修正）**：原写「板块与龙头只有 3 年、永不可 `validated`」是**基于错误的库内快照判断**。实测 `yahoo_long` 回填可达 28 年（XLK/XLE 1998-12 起 7041 行），**足以覆盖多个基钦周期**。因此改为**逐标的按可用覆盖判定**：`覆盖 ≥25 年且 n≥6` → 可 `validated`；`10–25 年` → `experimental`；`<10 年`（如 CEG 2022 起）→ `experimental` 上限且必须报 `coverage_years`。**不再有一刀切的「永不可 validated」**。

### 2.3 新增外部数据源（触发设计门禁强制项）

| 项 | 内容 |
|---|---|
| 新数据源 | 三源兜底链：`yahoo`（yfinance）→ `sina`（新浪美股日 K）→ `okx`（代币化美股） |
| 采集位置 | `18-数据获取中心/data_center/cli/backfill_yahoo_series_to_dal.py`（`--sources yahoo,sina,okx`） |
| 频率 | 日频收盘；`period="max"` 首次全量 |
| 落库（按源留痕，**不混写**） | `yahoo_long` / `sina_us` / `okx_tokenized`，均 `metric_name='close'`，`INSERT OR REPLACE` 幂等 |
| **为什么必须三源** | 2026-12-21 实测：Yahoo 对云端出口 IP 整段 `429 Too Many Requests`，39 标的全部 0 行；单源方案在云端不可用 |
| sina 实测覆盖 | XLK 5525 行（2005→今）、XLE 6529（2001）、COPX 4193（2010）、NVDA 5831（1999）、CAT 11779（1980）、CEG 1225（2022） |
| okx 实测覆盖 | 仅 `XAAPL/XMSFT/XNVDA/XTSLA` 四个现货对，历史自 2025-12 起 → 只作最后兜底，**不可用于回测** |
| 执行位置 | **仅云端** `sudo -n -u luke`，写前自动 `.backup`；本地只 `--dry-run` |
| 风险 | 三源都可能限频/改版 → 单标的失败必须 `degraded` 不阻塞其他标的 |
| **复权口径** | `close_adj`（Yahoo `auto_adjust=True`）为主；`close`（sina/okx 原始收盘）仅兜底，**分列不同 metric，禁止合并**。混写会让 20 年幅度系统性低估 |
| **日更路径** | 云端到 Yahoo / 新浪 / 东财**全不通**（实测 429 / `000` / `000`）→ 抓取前移到 GitHub Actions（`.github/workflows/price-artifact.yml`，UTC 22:40），制品入库；云端 `dreambuddy-price-import.timer`（UTC 23:20）只做 `--import-json` |
| 读取优先级 | `load_series` 按 `close_adj > value > close` 排序，同月取最后一条（即复权优先） |

---

## 三 · L1：五维打分的口径

### 3.1 标准化（每维 ∈ [−1,1]）

```
对指标 i 在 t 时点：
  z_i(t)  = (x_i(t) − rolling_median_{60}(x_i)) / rolling_MAD_{60}(x_i)   ← 稳健 z 分
  s_i(t)  = tanh(z_i(t) / 2)                                             ← 压缩到 (−1,1)
维度分 S_d(t) = 该维内各指标 s_i 的加权中位数（权重见 3.3）
```

- **只用 ≤t 的滚动窗口**（60 期），禁止全样本 z 分（前视）。
- 缺失指标不插值：该维按剩余指标重算并写 `coverage_ratio`；`coverage_ratio < 0.5` → 该维记 `null`。

### 3.2 去重（防重复计权）

同一维内若两指标 `|ρ| > 0.80`（60 期滚动），视为同一信息源 → **只保留覆盖更长、发布更及时的那条**，另一条写入 `dedup_dropped`。

必须做的三组去重（实测相关性强）：
- `PPIACO` ↔ `DCOILWTICO`（商品传导）
- `DGS10` ↔ `T10Y2Y` ↔ `DFII10`（利率族）
- `fear_greed` ↔ `fear_greed_enhanced.momentum`（情绪族）

### 3.3 相位动态计权（不是常数权重）

| 当前基钦相位 | 周期位置 | 基本面 | 技术图表 | 情绪与资金 | 美联储宏观 |
|---|---|---|---|---|---|
| `active_restock`（主动补库） | 0.30 | 0.25 | 0.15 | 0.15 | 0.15 |
| `passive_restock`（被动补库） | 0.30 | 0.15 | 0.20 | 0.20 | 0.15 |
| `active_destock`（主动去库） | 0.30 | 0.20 | 0.15 | 0.20 | 0.15 |
| `active_destock`→`passive_destock` | 0.25 | 0.15 | 0.15 | 0.20 | 0.25 |

> 权重表冻结在 `cycle_analog_params.json#weights`；改权重必须升 `params_version` 并重跑 holdout。

---

## 四 · L2：四周期嵌套（周金涛框架）——v0.2 按 RESEARCH-64 修订

> 修订依据：[RESEARCH-64-四周期嵌套的资产影响机制](./docs/RESEARCH-64-四周期嵌套的资产影响机制-v0.1.md)。
> **原 N1/N2/N3 三条硬编码裁决已全部删除**：周金涛对「大周期制约小周期」只给了一句定性——「制约**高度**与**表现形态**」，**没有系数、没有公式**；给系数就是发明理论。

### 4.1 三层作用矩阵（不同周期作用在资产的不同属性上）

| 周期 | 作用的资产属性 | 影响对象 | 可量化 | 只能定性披露 |
|---|---|---|---|---|
| 康波 50–60y | 「质」= 本轮主导技术簇；振幅包络 | 板块/龙头的**选择**；区间上限 | 技术簇→板块映射（人工登记）；`constraint_ratio`（实测） | 时点、幅度系数 |
| 库兹涅茨 15–25y | 地产链 / 利率敏感 | 地产、建材、银行 | 相位（`display_only`） | 时点 |
| 朱格拉 7–11y | 资本开支强度 | 设备、工业金属（铜）、半导体设备 | 相位 + 窗口 + 方向概率 | 幅度 |
| 基钦 3–5y | 节奏与档位 | 全资产加/减仓时机与档位 | 相位 + 剩余月数 + 季度概率 | 幅度 |

**三条使用规则**：① 康波不下场做档位，只回答「谁属于本轮技术簇」与「包络多宽（实测）」；② 朱格拉管资本开支类，不与消费板块共用一套倾斜；③ 档位的**时点**来自基钦、**对象**来自康波技术簇、**强度**来自案例子集实测，三者不互相替代。

### 4.2 分层检索：用「层强度」而不是「阶段标签」（v0.3 修订）

**先建「周期层 → 数据维度」映射**（每层用自己的指标算一个层强度 `S_layer ∈ [−1,1]`，算法与五维相同：滚动 z → tanh）：

| 周期层 | 层强度用的指标 | 语义 |
|---|---|---|
| 康波 | `BAMLH0A0HYM2`、`WALCL`、`RRPONTSYD`、`DTWEXBGS`、`T10Y2Y` | 结构性：信用、流动性、美元、曲线 |
| 库兹涅茨 | `HOUST`、`DFII10` | 地产链与真实利率 |
| 朱格拉 | `GPDI`、`INDPRO`、`DCOILWTICO` | 资本开支强度 |
| 基钦 | `BUSINV`、`ISRATIO`、`RSAFS` | 库存与终端需求 |

```
分层（不用阶段标签，用层强度三分位）：
  当期层强度 S_layer(now) 落在哪一分位 → 从候选池里取「同分位」的历史案例为 A 子集
  B 子集 = 全部候选
取用：|A| ≥ 5 → 用 A，layer_conditioned=true
      |A| < 5 → 回退 B，layer_conditioned=false，degraded_reason="layer_subset_thin"
```

> **设计原理（用户 2026-12-21）**：「不写理论值，只是对比基础数据维度强弱，进行强度调整。」
> 所以康波**不以「萧条」这个标签参与计算**，而以「结构性维度当前是 −0.62（偏弱）」参与计算。
> 标签来自 C 级文献，维度分来自实测数据——前者不可证伪，后者可回测。

### 4.3 `nesting_effect`（嵌套效应的实测形式）

```json
"layer_effect": [
  {
    "layer": "kondratieff",
    "layer_strength": -0.62,
    "tercile": "low",
    "subset_A": { "n": 6, "n_eff": 5.1, "pred_h6": 0.034, "w_win": 0.62 },
    "subset_B": { "n": 12, "n_eff": 9.4, "pred_h6": 0.091, "w_win": 0.75 },
    "constraint_ratio": 0.37,
    "evidence": "empirical_subset",
    "authored_coefficient": false
  }
]
```

| 字段 | 含义 | 铁律 |
|---|---|---|
| `layer_strength` | 该层数据维度的当期强度分（∈[−1,1]），**不是**阶段标签 | 由 §4.2 指标算出 |
| `tercile` | `low/mid/high` 三分位 | — |
| `subset_A` | 同三分位的历史案例（用核加权预测，与 §5.3 同算法） | `n_eff` 必报 |
| `constraint_ratio` | `A.pred_h6 / B.pred_h6` —— 「制约**高度**」的可测形式 | `A.n_eff<5` → `null`，**禁止默认值填补** |
| `authored_coefficient` | 恒 `false`：证明我们没有编系数 | 单测强制 |

**形态（持续时间/区间宽度）**用 `duration_shift_months` 与 `window_width_ratio` 单独表达，与「高度」分开；
两者都只披露，不参与档位计算。

**`constraint_ratio` 不参与 `pp_range` 计算**（除非将来 holdout 证明其有预测力并升 `calibrated=true`），只作前端披露与区间上限的实测参考。

### 4.4 比例口径双轨（1:3:6:18 vs 1:3:9:18）

```json
"ratio_view": {
  "schumpeter": { "juglar_per_kondratieff": 6, "kitchin_per_kondratieff": 18 },
  "zjt_media":  { "kuznets_per_kondratieff": 3, "juglar_per_kondratieff": 9, "kitchin_per_kondratieff": 18 },
  "used_for_consistency": "schumpeter",
  "disclosure": "两版并存，仅数量一致性校验使用熊彼特口径；不判定谁对"
}
```

按 6 判 `violation` 而按 9 判 `pass` → 输出 `ratio_ambiguous=true`，**不告警**。

### 4.5 技术簇映射（人工登记，可审计）

```
康波阶段 → 技术簇 → 板块池加权
每条映射必须带 authored_by + source；无来源 → 拒绝入库
用途：只影响 cross_section 的池内加权（谁是本轮主导），不参与时点、不参与 grade
```

### 4.6 明确禁止

| 禁止 | 原因 |
|---|---|
| 任何「康波阶段 → 折扣系数」硬编码 | 发明理论（A-AC15） |
| 用康波推断时点 | 创新可提前 8 年，2028–2030 是外推非原话 |
| 康波参与 `grade` | C 级证据、`counts_weight=false` |
| 用 `constraint_ratio` 直接缩放 `pp_range` | 未 calibrated 前会重演 G1 缺陷 |
| 判定 3/6/9 口径谁对 | 口径不同源，双轨披露即可 |

### 4.7 滤波选择的可引用依据（MODWT vs HP / 带通）

> 用户提出「状态空间 / HP / 带通分离周期」三条成熟路线。本仓选 MODWT+Hilbert 不是偏好，有三条硬理由（RESEARCH-64c）：

| 路线 | 缺陷 | 本仓处置 |
|---|---|---|
| HP 滤波 | ①**端点偏误**：序列末端趋势估计系统性偏离，而预测恰恰依赖末端；②**实时 vs 最终差异大**：每月重估会改写历史拐点，破坏「同一 run 可复现」；③`λ` 取值任意（月度 129600 是惯例非推导） | 不用 |
| Christiano-Fitzgerald 带通 | 双侧滤波，**末端同样不可用**，且存在 leakage；本仓仅在朱格拉/库兹涅茨这类**季频长周期**上使用，并披露 `endpoint_low_conf_periods` | 限用于长周期层 |
| MODWT（`db4`） | 无端点偏误、平移不变、可逐层分解；代价是**边界系数不可靠** | 采用 + 边界纪律（下） |

**MODWT 边界纪律（v0.4 新增，硬约束）**：
`sym`/`reflection` 延拓之外，**必须**丢弃每层 `L_j − 1` 个边界系数（`L_j = (2^j − 1)(L−1) + 1`，`db4` 的 `L=8`）再算振幅与相位；`analyzed_band_obs` 必须扣除边界后计数。违反这条会让 `band_share`/`amplitude_z` 被边界伪迹抬高——这正是「弱信号层被误判为强」的常见来源。

---

## 五 · L3：历史案例类比

### 5.1 案例表示（每个历史月一个案例）

```
case_t = {
  t,                                   # YYYY-MM
  x    = [S_cycle, S_fund, S_tech, S_sent, S_macro],   # 五维分
  phase = {kitchin, juglar},           # 硬过滤字段
  elapsed_norm = elapsed_months / 72,  # 归一化相位年龄（基钦用 72；朱格拉用 208，见 §5.2）
  fwd  = { 3: {asset: log_ret}, 6: {...}, 12: {...} }  # 后续收益（用 ≤t+H 的数据，仅回测期外可见）
}
```

- 案例库 = `in_sample 2000-01..2014-12`（估参库）；holdout 2015-01..2026-06 只用于评估，**不加入检索库**。
- 加密/板块/龙头只有 3 年 → 其案例库只能覆盖 2023→2026，`n` 必然小 → tier 直接 `experimental`。

### 5.2 相似度（**多维数据主导，相位只做粗筛**）

#### 5.2.1 v0.5 重构：四项必须全部有方差（2026-12-21）

> 触发原因（[REVIEW-64 §11](./docs/REVIEW-64-多维评分与案例类比推演-v0.1.md)）：V2 实跑发现六个候选 `h` 的 `n_eff` 中位数**全部等于 8.0（= top_m 上界）**，说明核权重退化为等权。根因不是标定，是相似度结构——`相位年龄 / 方向二值 / 时间距离` 三项在案例池内近乎恒定，只有五维项有方差。

**重构原则：任何在案例池内取值恒定的项，都不允许占权重。** 权重仍冻结为 0.70 / 0.15 / 0.10 / 0.05，**不新增系数、不改权重比例**——只把三项从「常量」换成「有方差的连续量」。

```
sim(t, now) = 0.70 · Σ_d ω_d · (1 − |S_d(t) − S_d(now)| / 2)          ← 五维强度接近度（不变）
            + 0.15 · (1 − Δφ° / 180)                                  ← 环形相位接近度（替换「年龄差/36」）
            + 0.10 · (1 − |D_t − D_now| / 2)                          ← 连续方向强度接近度（替换「二值 0/1」）
            + 0.05 · (1 − min(|Δc|, 3) / 3)                           ← 按完整周期数的距离（替换「按月数/span」）

Δφ° = 环形最小角( 360° · |age_t − age_now| / period , 360 )
Δc  = |age_t − age_now| / period
D   = 该层的方向强度分 ∈[−1,1]（基钦：BUSINV/ISRATIO/RSAFS 合成，与五维同算法）
period = cycle_realtime.layers.kitchin.period_est_months（实测，非设定值）
```

| 项 | 旧写法的问题 | 新写法为什么有方差 |
|---|---|---|
| 相位年龄 0.15 | `1 − min(\|Δage\|,36)/36`，案例 age 恒取 0 → 该项恒为 1 | 改用**环形角距**，案例段越长、当期已走 31 个月，Δφ 分布铺开 |
| 方向 0.10 | 二值 `0/1`，候选池已按方向筛过 → 恒为 1 | 改**连续强度差**，同为扩张但强度可差 0.8 |
| 时间距离 0.05 | `1 − \|Δt\|/span`，span 由案例跨度定 → 近似常数 | 改**完整周期数**，跨 1 个 vs 3 个周期可区分 |

**保留的硬门槛（不进权重，仍在候选池阶段）**：方向符号相反（扩张 vs 收缩）的案例**直接排除**，不允许靠加权压低。这是防止「反向段被当成同类」的唯一保险，去掉它就会重演刻舟求剑。

**验收判据（改完必须机器可验）**

| # | 判据 |
|---|---|
| S-1 | 案例池内四项各自的标准差必须 `> 0.01`；任一项为常量即判重构失败 |
| S-2 | `n_eff` 中位数必须落在 `[4,6]`；仍不可达则 `h_calibrated=false`，**禁止**调带宽凑通过 |
| S-3 | 权重合计必须仍为 1.00，且逐项等于 0.70/0.15/0.10/0.05 |

**为什么相位权重必须压到 0.10（用户 2026-12-21 指出）**：
若相位标签占主导（原设计 0.30 + 硬过滤四象限），检索结果就退化成「同标签案例的平均值」，
本质是刻舟求剑——两次「主动补库」的基本面、技术面、流动性强度可以完全不同。
改成五维强度占 0.70 后，真正决定「像不像」的是**数据维度的强弱组合**，不是周期名字。
四象限标签不再做精确匹配，只在候选池按**方向粗筛**，防止把反向段当同类。

去重：同一年（YYYY）只保留 `sim` 最高的 1 个案例，避免重叠样本。

### 5.3 强度：核加权推出「本次预测值」（**不是照搬历史中位数**）

```
对资产 a、持有期 H：
  w_i        = exp(−(1 − sim_i) / h)，h = 0.25          ← 核权重：越像权重越大
  n_eff      = (Σ w_i)² / Σ w_i²                        ← 有效样本数（防少数案例主导）
  pred_H(a)  = Σ w_i · r_i / Σ w_i                      ← 本次实际预测值
  pool_equal = median(r_i)                              ← 历史平均（等权，仅作对照）
  strength_adjust = pred_H − pool_equal                 ← 本次相对历史平均更强/更弱
  w_win      = Σ_{r_i>0} w_i / Σ w_i                    ← 加权胜率
  σ_a        = 该资产**当期 60 期滚动** H 月 log 收益标准差（禁止全样本 σ）

强度（用 pred_H，不用 median）：
  强     pred_H ≥ +1.0σ 且 w_win ≥ 0.70 且 n_eff ≥ 5
  中     pred_H ≥ +0.3σ 且 w_win ≥ 0.55
  弱     |pred_H| < 0.3σ
  负     pred_H ≤ −1.0σ 且 w_win ≤ 0.30
  无方向  n_eff < 5 或 |pred_H| < 0.5σ

方向：强/中 → long；负 → short；弱/无方向 → none
```

#### 5.3.0 双轨：AnEn 等权基准 `pred_equal` vs 本项目核加权 `pred_kernel`

> [RESEARCH-64c](./docs/RESEARCH-64c-analog-ensemble成熟做法-v0.1.md) 核实结论：原始 AnEn（Delle Monache / Alessandrini）**不是核加权**，而是「各维按 σ 归一化的距离 → 取 M 个最近邻 → **等权**求平均」。核权重 `exp(−(1−sim)/h)` 是本项目变体，**不得**再声称是 AnEn 标准做法。

```
M           = 8                                              ← 与 top-k 一致
pred_equal  = mean(r_i), i ∈ top-M                            ← AnEn 原始口径（等权）
pred_kernel = Σ w_i·r_i / Σ w_i,  w_i = exp(−(1−sim_i)/h)      ← 本项目变体

variant_selected = "equal" | "kernel"
默认 "equal"（成熟做法优先）
仅当 holdout 上 kernel 的 MAE 严格更小、且 n_eff 中位 ∈[4,6] 同时成立 → 才允许切 "kernel"
产物必报：pred_equal / pred_kernel / variant_selected / h_used（equal 轨也报 h 以留档）
```

#### 5.3.3 终局裁定：核加权永久关闭（2026-12-21 实测，不再讨论）

V4 逐资产分折（不截断）实测结果：

```
mode=per_asset  folds=34  truncation=none
n_eff 中位数（h=0.10→0.50）= 4.174 / 4.624 / 4.791 / 4.868 / 4.934 / 4.969   ← 全部落 [4,6]，S-2 通过
cv_mae（同序）              = 0.092645 / 0.091840 / 0.091526 / 0.091397 / 0.091268 / 0.091185
equal 基线 MAE              = 0.091037
→ kernel_admissible = false，variant_selected = equal，locked_reason = kernel_mae_not_better_than_equal
```

**关键证据不是「差一点」，而是单调性**：`h` 越大（权重越接近均匀）MAE 越小，且单调收敛到 equal 基线。
即**核加权的最优解就是等权本身**——它在这批数据上没有提供任何等权之外的信息。

**裁定（硬约束）**：

| # | 规则 |
|---|---|
| L-1 | `variant_selected` 永久为 `equal`；`pred_kernel` 仅作留档字段，**不得**参与分档、方向、`strength_adjust` |
| L-2 | `h_used` 仍报（当前 0.50），但语义是「标定得到的最优带宽」，**不代表已启用** |
| L-3 | 重开条件（全部满足才允许复议）：① 单资产案例 ≥30 段；② 案例池 `sim` 标准差不小于 0.10；③ 三资产以上 kernel MAE 同时优于 equal ≥5% |
| L-4 | 禁止通过「只对某几个资产开 kernel」「按资产挑 h」等方式局部启用——那是选择性报告 |

**为什么默认等权**：我们单次检索只有 `n=6–12`，核加权会把「相似度排序」放大成近似 one-hot，`n_eff` 掉到 2–3，等于用两个案例下结论。AnEn 敢做邻域平滑是因为它有 30–60 个成员，我们没有这个密度。

**两条硬约束（防刻舟求剑）**

| # | 约束 |
|---|---|
| K1 | 强度必须用 `pred_H`（核加权），**禁止**用 `median(r_i)` 直接当结论；`median` 只能作为 `pool_equal` 对照出现在产物里 |
| K2 | 必须报 `n_eff`；`n_eff < 5` 一律 `无方向`，即使 `pred_H` 很大（否则 1 个高相似案例就能定方向） |
| K3 | `n_eff` 是**本项目工程约定**，不是 AnEn 惯例（RESEARCH-64c 核实 AnEn 文献未把 `n_eff` 当 QC 闸门）；词表里出现「AnEn 标准」即判违规 |

**`strength_adjust` 是「强度调整」的唯一合法形式**：它等于「本次（按维度相似度加权）− 历史平均（等权）」，
所以当本次的基本面/流动性明显强于历史同相位时，`pred_H` 会自然高于 `pool_equal`——
**不需要任何理论系数**。

#### 5.3.1 核带宽 `h` 的标定（**禁止拍值**）

```
候选 h ∈ {0.10, 0.15, 0.20, 0.25, 0.35, 0.50}
对每个 h：in_sample 内 blocked 5-fold 时序交叉验证（每折 ≥ 24 月，折间不重叠）
硬约束：n_eff 中位数必须 ∈ [4, 6]        ← 既不能让 1 个案例主导，也不能退化成等权
可行域内：取 CV 预测误差（MAE vs 实际后续收益）最小的 h
兜底：全部 h 的 n_eff 中位 < 3 → h 固定 0.35 且 h_calibrated=false（披露数据不足）
      无 h 落在 [4,6] → 取最接近 5 者，h_calibrated=false
产物：h_used / h_calibrated / h_candidates_evaluated / n_eff_median_by_h
```

> 为什么先约束 `n_eff` 再比误差：只最小化误差会天然倾向 `h→0`（过拟合，1 个案例定结论）。**但「先约束有效样本再优化误差」是本项目工程约定，不是 AnEn 标准流程**（RESEARCH-64c 核实 AnEn 用固定经验带宽 + 30–60 成员，并未做 `n_eff` 可行性筛选）。
>
> **参数化换算（供对标文献）**：本项目 `w = exp(−(1−sim)/h)` 中 `h=0.25` 等价于高斯核 `h_g = 0.5`（因 `(1−sim) ∈ [0,1]`、`1−sim = d²/2`）。对外引用文献数值时必须做此换算，禁止直接比 `h`。

#### 5.3.2 预测离散度 `pred_band80`（不是置信区间）

```
pred_band80 = [q10_w, q90_w]      # 按 w_i 加权的经验分位
interpretation = "案例分散度，非预测置信区间"
band_inflation_ratio = (q90_w − q10_w) / (H 月收益的历史全样本 p80−p20 宽度)
n_members = 8
sampling_error_note = "M=8 时 10% 分位自身的抽样误差约 ±50%（RESEARCH-64c）"
```

**三条限定（v0.4 新增，RESEARCH-64c）**

1. **带宽膨胀必须披露**：只有 8 个成员时，`q10/q90` 由样本极值主导，实际的 80% 覆盖往往远高于名义 80% → 报 `band_inflation_ratio`，>1.5 时前端加「区间偏宽，仅供参考」。
2. **自身抽样误差**：`M=8` 下分位数估计的标准误约为 ±50% 量级 → 不得把 `pred_band80` 的宽度做二次解读（如「风险很大」）。
3. **措辞纪律**：`n_eff < 15` 时**禁止**出现「概率」「置信度」「胜率」三个词，一律用「案例占比」「频率」。理由：8 个案例算出的比例不是概率估计（RESEARCH-64c §4 的 spread-skill 结论）。

它衡量「相似案例之间分歧多大」，**不是**「预测的置信区间」。分散度大时 `pred` 的参考价值低——这比给一个虚假的窄区间诚实。

### 5.4 配置程度（档位，非仓位）

```
grade_analog = { 强: +2, 中: +1, 弱: 0, 负: −1, 无方向: 0 }   # 负只到 −1，避免单案例放大
pp_range = grade_analog × base_pp        # base_pp=1.0，单类上限 3pp
# v0.3：强度由 pred_H（核加权）决定；layer_effect 只披露，不缩放 pp_range（见 §4.3）
# v0.3：strength_adjust 只用于展示「本次 vs 历史平均」，不额外加减档（避免二次调节）
```

### 5.5 必须披露的偏差项

| 偏差 | 处置 |
|---|---|
| 近因偏差（近期案例相似度高） | 时间距离项只占 5%，且同年去重 |
| 幸存者偏差（资产只取现存标的） | 声明 `survivorship_bias=true` |
| 制度变化（2000 前后市场结构不同） | 案例库限定 in_sample，且前端显示「案例年代跨度」 |
| 重叠样本 | 同年去重 + H 月不重叠抽稀（可选 `stride=H`） |
| 多重比较 | **按池内**校正（商品/加密/板块/龙头各自一族），不做跨池合并；`validated` 要求 `q<0.10` |

### 5.6 截面模式 `cross_section`（板块/龙头专用，**P0 修正**）

**为什么必须有这个模式**：案例库是 `in_sample 2000-01..2014-12`，而 yfinance 板块/龙头只有约 3 年（2023→）。
若强行走跨周期类比，同相位案例数 `n=0`，**板块与龙头将永远 `insufficient`，等于白做**。

```
触发条件：该资产的可用历史 < 60 个月（<5 年）
方法：
  1. 在同一时点 t，对该池内全部标的计算 composite（五维加权分）
  2. 池内排序，取前 2 名给 grade=+1，后 2 名给 grade=−1，其余 0
  3. 不做跨周期类比，不出方向概率、不出「强」档、不出 n/win_rate
  4. tier 固定 experimental（截面排序无法 holdout 验证到周期级别）
输出字段：mode="cross_section"、rank_in_pool、pool_size、grade
禁止：把截面排序结果与跨周期类比的 grade 混合比较（两者不可比）
```

**池定义**：`commodity` / `crypto` / `us_sector` / `us_leader` 四个池，池内排序，禁止跨池。

> 截面模式的语义是「同池里谁相对更强」，不是「会涨多少」。前端必须显式标注 `截面` 徽标，避免被读成方向预测。

---

## 六 · 产物

### 6.1 `cycle_analog.v1` → `40-周期神经网络系统/cycle_analog.json`

```json
{
  "schema": "cycle_analog.v1",
  "engine_version": "cycle_analog.v1.0",
  "params_version": "cycle_analog_params.v1",
  "generated_at": "2026-12-21T00:00:00+00:00",
  "as_of_month": "2026-12",
  "status": "ok",
  "input_fingerprint": "sha256:...",
  "alignment": { "phase_authority": "cycle_realtime", "external_view_rejected": true },
  "state": {
    "phase_key": "kitchin:active_restock|juglar:contraction|kuznets:unavailable|kondratieff:depression",
    "elapsed_months": 31,
    "dimensions": {
      "cycle": { "score": 0.42, "coverage_ratio": 1.0 },
      "fundamental": { "score": 0.18, "coverage_ratio": 0.86, "dedup_dropped": ["PPIACO"] },
      "technical": { "score": 0.55, "coverage_ratio": 0.75 },
      "sentiment_flow": { "score": -0.20, "coverage_ratio": 0.60 },
      "macro_fed": { "score": 0.10, "coverage_ratio": 0.92 }
    },
    "composite": 0.24,
    "conflict": false
  },
  "analogs": [
    {
      "t": "2005-04", "sim": 0.81,
      "phase": { "kitchin": "active_restock", "juglar": "contraction" },
      "fwd": { "h6": { "US_EQ": 0.061, "GOLD": 0.042, "COMM": 0.089 } }
    }
  ],
  "layer_effect": [
    { "layer": "kondratieff", "layer_strength": -0.62, "tercile": "low",
      "subset_A": { "n": 6, "n_eff": 5.1, "pred_h6": 0.034, "w_win": 0.62 },
      "subset_B": { "n": 12, "n_eff": 9.4, "pred_h6": 0.091, "w_win": 0.75 },
      "constraint_ratio": 0.37, "evidence": "empirical_subset", "authored_coefficient": false }
  ],
  "ratio_view": {
    "schumpeter": { "juglar_per_kondratieff": 6, "kitchin_per_kondratieff": 18 },
    "zjt_media": { "kuznets_per_kondratieff": 3, "juglar_per_kondratieff": 9, "kitchin_per_kondratieff": 18 },
    "ratio_ambiguous": false
  },
  "asset_signals": [
    {
      "asset": "COMM", "pool": "commodity", "proxy": "DCOILWTICO",
      "h6": { "strength": "强", "direction": "long",
              "pred": 0.104, "pool_equal": 0.089, "strength_adjust": 0.015,
              "sigma_ratio": 1.5, "w_win": 0.78, "n": 8, "n_eff": 6.2,
              "q_value": 0.04, "tier": "validated" },
      "h12": { "strength": "中", "direction": "long",
               "pred": 0.061, "pool_equal": 0.052, "strength_adjust": 0.009,
               "sigma_ratio": 0.9, "w_win": 0.65, "n": 8, "n_eff": 6.0,
               "q_value": 0.11, "tier": "experimental" },
      "grade_analog": 2, "pp_range": [2.0, 3.0]
    },
    {
      "asset": "XLK", "pool": "us_sector", "proxy": "XLK",
      "h6": { "strength": "无方向", "direction": "none", "m": 0.008, "sigma_ratio": 0.1,
              "win_rate": 0.52, "n": 6, "q_value": 0.62, "tier": "experimental" },
      "grade_analog": 0, "pp_range": [0.0, 0.0]
    }
  ],
  "leaders": [
    { "asset": "FCX", "sector": "XLB", "h6": { "strength": "中", "m": 0.071, "n": 6, "tier": "experimental" }, "grade_analog": 1 }
  ],
  "bias_disclosure": { "survivorship_bias": true, "analog_year_span": [2000, 2014], "dedup_rule": "same_year_top1" },
  "quality": { "candidates": 62, "retrieved": 8, "warnings": [] },
  "disclaimer": "案例类比为历史相似性推断，非因果预测，非交易指令；experimental 表示样本不足，仅供参考"
}
```

### 6.2 `allocation_timeline.v1` → `40-周期神经网络系统/allocation_timeline.json`

**回答「随着时间推进形成资产与配额数据」**：季度快照序列，append-only。

```json
{
  "schema": "allocation_timeline.v1",
  "params_version": "cycle_analog_params.v1",
  "as_of_quarter": "2026-Q4",
  "rows": [
    {
      "quarter": "2026-Q3",
      "phase_key": "kitchin:active_restock|juglar:contraction",
      "composite": 0.19,
      "grades": { "COMM": 1, "GOLD": 1, "CRYPTO": -1, "US_EQ": 0 },
      "pp_ranges": { "COMM": [1.0, 2.0], "GOLD": [1.0, 2.0], "CRYPTO": [-2.0, -1.0] },
      "tier": "experimental",
      "run_hash": "sha256:..."
    },
    { "quarter": "2026-Q4", "phase_key": "...", "grades": { }, "tier": "experimental", "run_hash": "sha256:..." }
  ],
  "policy": { "append_only": true, "idempotent_key": "quarter+run_hash", "rewrite_forbidden": true }
}
```

> **只追加不重写**：同一季度重复运行写同 `run_hash` 则 no-op；若 `params_version` 变更，新行写 `rev=2`，**旧行保留**（可回看口径演进）。

### 6.3 与 `allocation_tilt`（SPEC-63）的合成规则

```
grade_phase   = SPEC-63 §3.6 由 w_eff × (delta_tgt − delta_cur) 推出的档位
grade_analog  = 本 SPEC §5.4
sign(a)       = sign(grade_phase) 与 sign(grade_analog)

若 sign 相同            → grade_final = min(|grade_phase|, |grade_analog|) · sign    ← 双重确认取小
若 sign 相反或任一为 0   → grade_final = 0（维持），并写 reason="signal_conflict"
# v0.2：删除「嵌套冲突 → clamp(−1,+1)」。嵌套效应只写 nesting_effect 披露，不改档位

特例（**P0 修正**）：资产不在 SPEC-63 的 8 大类内（板块 ETF / 龙头股 / 新增加密标的）
  → 无 grade_phase 可比 → grade_final = grade_analog
  → 写 single_source=true，且嵌套裁决（N1/N2/N3）上限仍生效
  → 前端必须标注「单源（无相位口径对照）」
```

> 设计意图：**相位规则说「该加」而历史案例说「会跌」时，宁可不加**。冲突率本身是重要诊断指标，写入 `quality.signal_conflict_rate`。

---

## 六-bis · V5 回测裁定：类比档位不得作为配置信号（2026-12-21）

holdout（2021-01~2026-06，n=66，方向样本 41）实测：

| 指标 | 值 | 判据 | 结果 |
|---|---|---|---|
| 方向命中率 | 0.6341 | ≥0.55 | 过 |
| 恒做多基线 | 0.6341 | — | **与命中率完全相同** |
| 增量（edge） | 0.0000 | ≥0.05 | **不过** |
| MAE（预测 vs 猜 0） | 0.1043 vs 0.1020 | 预测应更小 | **不过** |
| Spearman IC | 0.0274 | ≥0.15 | **不过** |

根因：① 方向硬门槛使候选池只含扩张段，`pred` 恒正（41 个方向样本全为多头），与「恒做多」不可区分；② 训练库 2000–2014 的 6 月收益强于 2021 后样本，幅度系统性高估约 2 倍。

**硬约束（与 §5.3.3 的 L-1 并列）**：

| # | 规则 |
|---|---|
| A-1 | `grade_analog` **不得**接入 `allocation_tilt` 作为信号源；当前合成路径已因 `w_eff=null` 归零，此为第二道独立保险 |
| A-2 | 前端只可作为「历史比较描述」呈现，必须标「历史分散度，非预测」，**不得**与档位/倾斜并列 |
| A-3 | 重开条件（全部满足）：反向映射经评审落地、幅度按近 10 年分年代校正、holdout `edge≥5pp` 且 `IC≥0.15` |
| A-4 | 禁止用「只展示命中率不看 edge」的方式宣称有效——命中率在长牛样本里天然偏高 |

## 七 · 回测与分级

### 7.1 流程

```
1. 案例库 = in_sample 2000-01..2014-12（估参，冻结 params + run_hash）
2. holdout 2015-01..2026-06 逐月滚动：只用 ≤t 案例检索，评估后续 H 月
3. 输出 BACKTEST-64-cycle-analog-{in_sample,holdout}.json/.md
4. 写回 validation + tier
```

### 7.2 指标与门槛

| 指标 | 定义 | `validated` | `experimental` |
|---|---|---|---|
| `analog_hit_rate` | top-k 中后续方向正确比例 | ≥ 0.60 | ≥ 0.50 |
| `strength_monotonic` | 强档后续收益 > 中档 > 弱档（秩检验 p<0.10） | 通过 | 不要求 |
| `signal_ic` | `grade_analog` 与后续 H 月收益的 Spearman IC | ≥ 0.10 | ≥ 0 |
| `brier_skill` | 方向概率 Brier skill | ≥ 0.05 | ≥ 0 |
| `tilt_ir` | 合成后组合相对 SAA 的信息比率 | ≥ 0.30 | ≥ 0 |
| `signal_conflict_rate` | 相位与类比冲突比例 | < 0.30 | < 0.50 |

`n_analogs < 5` → **强制 `insufficient`**（不出方向与档位）。

### 7.3 首版预期（非承诺）

| 池 | 预期 tier | 依据 |
|---|---|---|
| 商品（DCOILWTICO 长序列） | `experimental`，个别期限可能 `validated` | 40 年覆盖，案例 n≥8 |
| 美股宽基（NASDAQCOM） | `experimental` | 64 年，但版块口径不同 |
| 加密（OKX 3 年） | `insufficient` | 案例库仅 2023→，n<5 |
| 美股板块 / 龙头（3 年） | `insufficient` → 需 5 年以上才升 `experimental` | 3 年 ≈ 一个基钦周期 |

> **必须提前告知用户**：板块/龙头/加密在数据补齐前**出不了方向**，只会显示「样本不足」。这是数据事实，不是实现取舍。

---

## 八 · 红线（沿用 SPEC-63，不放宽）

| 禁项 | 说明 |
|---|---|
| 绝对仓位百分比（40%–50%、减半、清仓） | 只允许相对 SAA 的 pp 偏离与档位 |
| 买卖动作词（满仓进攻/止盈/止损） | 只允许 增持/减持/维持 |
| 目标价 / 入场价 / 杠杆 / 账户仓位 | 永久禁止 |
| 康波自算 | 只读契约 |
| 写回 `allocation_plan.json` / 改 `asset_alloc.py` | 零改动 |

**机器校验**：`cycle_analog.json` 与 `allocation_timeline.json` 均跑禁词正则；另加 `position_pct|target_weight_pct|full_position|all_in`。

---

## 九 · 降级

| 触发 | 降级 |
|---|---|
| 某维 `coverage_ratio < 0.5` | 该维 `null`，权重按剩余维归一化，`warnings += dim_missing` |
| `n_analogs < 5` | `insufficient`，不出方向与档位 |
| 标的无代理序列 | 该标的 `direction=none`、`tier=insufficient` |
| 相位与类比冲突 | `grade_final=0` + `reason=signal_conflict` |
| 嵌套效应子集过薄（`A.n<5`） | 回退 B 子集，`kondratieff_conditioned=false`，`constraint_ratio=null`，**不补默认系数** |
| yfinance 断供 | 板块/龙头整体 `degraded`，只保留加密与商品 |
| `cycle_realtime.json` 过期 > 1 月 | 整份 `status=degraded`，不出类比 |

---

## 十 · 验收标准（A-AC）

| # | 断言 |
|---|---|
| A-AC1 | 产物过 schema；五维分 ∈ [−1,1]；`composite` 与分维加权一致（差 ≤0.01） |
| A-AC2 | 去重规则生效：`PPIACO/DCOILWTICO` 同维只留一条，`dedup_dropped` 非空 |
| A-AC3 | 案例库只含 in_sample 月份（无 2015 后案例进入检索库） |
| A-AC4 | 硬过滤：所有返回案例的 kitchin 相位与当期一致 |
| A-AC5 | 同年去重：`analogs` 的 `t` 年份互不重复 |
| A-AC6 | `n_analogs < 5` 时 `direction="none"` 且 `tier="insufficient"` |
| A-AC7 | 强度分档阈值与 §5.3 完全一致（单测固定用例） |
| A-AC8 | `grade_final = min(|phase|,|analog|)` 在符号相同时成立；符号冲突时为 0 |
| A-AC9 | `allocation_timeline` 只追加：同季度同 `run_hash` 重跑 no-op，历史行不被改写 |
| A-AC10 | 禁词正则 0 命中（含 `position_pct|target_weight_pct|full_position|all_in`） |
| A-AC11 | `asset_alloc.py` 与 `allocation_plan.json` 哈希与签署前一致 |
| A-AC12 | 前视检查：用 t 时点数据重跑，`state` 与首次结果一致（无未来数据渗入） |
| A-AC13 | 前端：板块/龙头/加密在 `insufficient` 时**不渲染方向与档位**，只显示「样本不足」 |
| A-AC14 | 前端：倾斜条旁必须显示「相位口径：引擎实测」与「案例年代跨度」 |
| **A-AC15** | 代码内不存在「康波阶段 → 系数」硬编码（grep 无阶段到数值的映射） |
| **A-AC16** | `nesting_effect.authored_coefficient` 恒 `false`；`evidence` 恒 `empirical_subset` |
| **A-AC17** | `A.n < 5` 时 `constraint_ratio=null`，**不得**用默认值填补 |
| **A-AC18** | `ratio_view` 双轨存在；`ratio_ambiguous=true` 时一致性校验不告警 |
| **A-AC19** | 技术簇映射每行带 `authored_by` + `source`；无来源拒绝入库 |
| **A-AC20** | `constraint_ratio` 不参与 `pp_range` 计算（除非 `calibrated=true`，且 calibrated 须 holdout 证明） |
| **A-AC21** | 强度必须由 `pred`（核加权）得出；产物同时含 `pool_equal` 与 `strength_adjust`；`median` 不得作为结论字段 |
| **A-AC22** | 必报 `n_eff`；`n_eff<5` 时 `direction="none"`，即使 `pred` 很大 |
| **A-AC23** | 相似度权重常数固定为 多维 0.70 / elapsed 0.15 / 相位二值 0.10 / 时间 0.05，单测断言总和=1 且多维≥0.65 |
| **A-AC24** | `layer_effect` 的 `layer_strength` 由指标算出；代码内不得读取 `kondratieff.phase` 作为分层依据 |
| **A-AC25** | `h` 必须经 blocked CV 标定：产物含 `h_used/h_calibrated/n_eff_median_by_h`；`h_calibrated=true` 要求 `n_eff` 中位 ∈[4,6] |
| **A-AC26** | `pred_band80` 必须带 `interpretation="案例分散度，非预测置信区间"`，前端不得标为「置信区间」 |
| **A-AC27** | 产物必须同时含 `pred_equal` / `pred_kernel` / `variant_selected`；`variant_selected` 默认 `equal`，切 `kernel` 须 holdout MAE 更小且 `n_eff` 中位 ∈[4,6] |
| **A-AC28** | 文档与代码注释中不得出现「核加权是 AnEn 标准做法」；`n_eff` 必须标注为「本项目工程约定」（措辞扫描） |
| **A-AC29** | MODWT 各层算振幅/相位前必须丢弃 `L_j−1` 个边界系数；`analyzed_band_obs` 已扣除边界（单测：人为注入端点突变，相位角变化 ≤ 5°） |
| **A-AC30** | `n_eff < 15` 时产物与前端文案**禁止**出现「概率」「置信度」「胜率」，一律用「案例占比」「频率」（正则扫描） |
| **A-AC31** | `pred_band80` 必报 `band_inflation_ratio` 与 `n_members`；`band_inflation_ratio > 1.5` 时前端加「区间偏宽」提示 |

---

## 十一 · 落盘

| 类型 | 路径 |
|---|---|
| 定义 | 本文件 |
| Schema | `62-周期理论研究/schemas/cycle_analog.v1.schema.json`、`schemas/allocation_timeline.v1.schema.json` |
| Params | `40-周期神经网络系统/config/cycle_analog_params.json`（权重表/阈值/标的池/去重规则） |
| 引擎 | `scripts/cycle_analog.py`（L1+L2+L3）、`scripts/cycle_analog_core.py`（标准化/去重/相似度/分档） |
| 产物 | `40-周期神经网络系统/cycle_analog.json`、`allocation_timeline.json` |
| 回测 | `40-周期神经网络系统/docs/BACKTEST-64-cycle-analog-{in_sample,holdout}.{json,md}` |
| 三图 | `62-周期理论研究/docs/DESIGN-64-cycle-analog-{arch,data}.md` + `-frontend.html` |
| 数据侧工单 | 18 域 yfinance 标的扩展（10 行业 ETF + 14 龙头 + COPX） |

---

## 十二 · 未决（进 Plan 前必须答）

| # | 问题 | 影响 |
|---|---|---|
| U1 | ~~板块 ETF 清单与 A 股~~ → **已决议（2026-12-21 用户）**：本轮**不接 A 股**；板块池 = 10 只 SPDR 行业 ETF + COPX | 已关闭 |
| U2 | ~~龙头股 20 只如何选~~ → **已决议（2026-12-21 用户）**：按「各板块市值前 2」自动选，名单写入 params 并在每季快照里冻结当时名单（防名单漂移导致回测不可复现） | 已关闭，须在 `allocation_timeline` 存 `constituents` |
| U3 | 五维权重表由谁签署（本 SPEC 给默认值） | 是否越界到 62 理论域 |
| U4 | `confidence` 是否对用户可见为「高/中/低」三档 | 前端信息密度 |
| U5 | 案例库起点 2000-01 是否合理（加密 2013 起、板块 2023 起） | 各池 tier |
