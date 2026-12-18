# RESEARCH — 周期曲线与页面重构（v0.1）

> 日期：2026-12-18　对象：`/dashboard/cycle`（40 周期研究）+ `/dashboard/cycle-theory`（62 契约投影）
> 目标：把「契约元数据页」改成「周期视图」——多周期曲线、实际与投影、当前相位游标；先调研出稿，不改码
> 红线（继承 62 SPEC §二 与 40 RESEARCH §6）：不产方向票、不写 `macro_constraint` caps、62 不计算、前端零推断
> 证据分级：A=同行评审/官方一手；B=央行/机构/券商研报；C=研报复盘/媒体/本仓实现；D=待核实

---

## 一、命题与主要矛盾

**命题**：周期理论（康波 / 库兹涅茨 / 朱格拉 / 基钦 + BTC 4 年减半）能否以「实际曲线 + 前向投影」的形态进入前端，且不越过现有禁止项。

**主要矛盾**：用户要「看到曲线和预测」，而现有契约只允许 `background_label / phase_prior / shadow_record_only`，且 40 无计算端。二者之间缺的不是页面，而是**一个可审计的计算产物**（`theory_cycle.json`）与**一套不越界的投影口径**。

**次要矛盾**：
1. 康波样本约 2 轮，任何统计投影无效，只能做文献相位窗口；
2. BTC 减半周期是「事后识别的时间聚类」，不是实时预测记录；
3. 两页信息割裂：40 页有真实周期与美林象限，62 页有理论口径，用户要在两页之间自己拼接。

---

## 二、传统金融维度：周期图表的 6 条惯例

### 2.1 归一化振幅，不画价格（S1/S2）

OECD CLI 的做法是标准答案：把各分量去趋势、平滑后聚合，再把振幅缩放到与参考序列一致，**长期均值固定为 100**。100 以上且上行=扩张，以上且下行=放缓，以下且下行=收缩，以下且上行=复苏 [S2]。好处是跨周期、跨资产可比，坏处是「不是价格幅度」。

对我们的直接含义：康波/朱格拉/库兹涅茨曲线应以**归一化周期分量**为主轴（z-score 或去趋势 deviation），价格只作为背景线（log 轴），避免「画出一条价格预测线」的越界。

### 2.2 转折点用算法标记，不用年限切片（S4/S5）

Bry-Boschan 把 NBER 判定规则工程化：峰谷交替、每相位至少 6 个月、完整周期至少 15 个月 [S4]。Harding-Pagan 是其后续改良。OECD 在图上用**三角标记**标出 CLI 转折点 [S3]。

对我们的含义：朱格拉/库兹涅茨/基钦的相位不靠「理论年限切段」，靠转折点算法输出 + 低置信标记；图上转折点与相位带同层显示，用户能看到「算法认为是拐点」而不仅是「理论说该拐了」。

### 2.3 投影必须与历史严格分线型 + 置信带（S7/S8/S9）

央行体系的做法一致：**历史实线、预测虚线或中心线，外围 fan chart 由深到浅表示 30/60/90% 区间** [S7][S8]；美联储 SEP 同样用 fan chart 表达参与者预测的不确定性与风险偏斜 [S9]。

对我们的含义：
- 实际段 = 实线；投影段 = 虚线 + 置信带；
- 投影起点必须显式标注「投影起点 / 数据截止」；
- 无统计基础的（康波）不画 confidence band，只画「文献相位窗口」并用斜纹表示 disputed。

### 2.4 端点偏差必须显式降级（S5/S6）

Christiano-Fitzgerald 带通滤波在两端用单边权重近似，端点估计必然偏、且会随后续数据修订 [S5][S6]。这不是实现瑕疵，是方法属性。

对我们的含义：曲线末端 6 期统一渲染为**半透明/渐隐**，并带 `低置信（端点）` 标记；投影段与「末端实际」之间必须有视觉断点，不能让用户以为末端已确定。

### 2.5 相位用底色带 + 边界线，争议用斜纹（S10/S11/S12）

美林时钟体系的通用呈现是「四象限 + 顺时针轮动」[S10]；库存周期的通用呈现是「产成品存货同比 × 营业收入同比（或 PPI 同比 × 库存同比）四象限」[S11][S12]，图上以底色区分主动/被动补库去库。

对我们的含义：相位带用低饱和底色，边界用虚线，`disputed` 相位（康波第五轮衰退期起止两版并存）用斜纹 + 版本切换，不做单方裁决。

### 2.6 长波图必须显式标注「不可统计推断」（S13/S14）

康波的实证争议是公开事实：Slutsky-Yule 效应说明对原始价格做移动平均/变化率会制造伪周期 [S13]；Hecht 复现康德拉季耶夫的趋势提取方法后对 50 年周期提出质疑 [S14]。已有 62 契约的结论与此一致（Solomou 1987 拒绝分期、15 项研究 10 支持/5 反对）。

对我们的含义：康波曲线可以画，但**必须**带「文献相位 / 不可统计推断 / 两版口径」三重标注，且不能出现任何「预测价格」元素。

---

## 三、Crypto 维度：BTC 4 年减半周期能画到什么程度

### 3.1 可复现的事实层（C 级，但可验证）

- 减半时间固定：2012-11、2016-07、2020-05、2024-04，下一次约 2028 年（协议决定，A 级）。
- **时间聚类**：三轮回撤前高分别在减半后 369 / 525 / 548 天（2013-12-01 / 2017-12-17 / 2021-11-10，以 11 域真实日期为准）；三轮已完成熊市底在顶部后 413 / 363 / 382 天。预印本 S22 写作 525/546/534 天，与上述真实日期不符，不采用。注意该文自述：拐点由「历史新高 + ≥45% 回撤」的机械规则**事后识别**，不是实时预测记录 [S15]。
- **幅度衰减**：把各轮减半日价格归一为 1 叠加，见顶时间接近重合，但涨幅逐轮收窄 [S18]；Fidelity 亦记录三轮减半后两年回报 2964% / 922% / 348% 的递减 [S16]。

### 3.2 已被否证或不可用的口径

- Stock-to-Flow：样本外预测与实际价格缺口持续扩大，原作者斜率常数失效 [S17]。
- 彩虹带 / Pi Cycle Top / 各类固定阈值指标：在波动率压缩后阈值失效（S15 的核心论点），只能作历史注记，不得作为当前判据。

### 3.3 结论：减半周期只允许「时间相位 + 归一化价格」，不允许「价格目标」

| 输出 | 是否允许 | 依据 |
|---|---|---|
| 对齐减半日的归一化价格曲线（4 轮叠加） | ✅ 可展示 | 纯历史，可复算 [S18] |
| 「距减半第 N 天」时间游标 + 历史顶部/底部时间窗 | ✅ 可展示（shadow） | 事后识别，非实时预测 [S15] |
| 相位概率投影（顶部/底部窗口） | ⚠️ 仅 shadow_record_only | 样本 3 轮，无法统计检验 |
| 价格目标位 / 目标区间 | ❌ 禁止 | 等同方向主张，撞 `direction_vote` 红线 |
| S2F / 彩虹带 / Pi Cycle 作为当前判据 | ❌ 禁止 | 样本外失效 [S17] |

新增契约条目建议：`halving`，`evidence_level=C`，`allowed=["background_label","shadow_record_only"]`，`forbidden` 四项全禁，与基钦同档；`unlock_condition` 沿用基钦三条（多重检验显著 + 样本外不劣化 + 与美林 max|corr|<0.7）。**该条目已于 2026-12-18 经用户确认写入契约（R9/R10），并按 v0.4.0 归入基钦分支（`parent_cycle=kitchin`）；计算源确定为 11 域 `/api/morph/cycle`，40 不重复实现。**

---

## 四、本仓现状与差距

### 4.1 两页问题清单

| 问题 | `/dashboard/cycle`（40） | `/dashboard/cycle-theory`（62） |
|---|---|---|
| 没有时间轴 | 只有 6 张折叠卡片 | 只有 4 张 from→to 卡片 |
| 没有曲线 | 无 | 无 |
| 实际 vs 投影 | 无此概念 | 无此概念 |
| 当前相位参照 | 有「象限」文本，无游标 | 无 |
| 信息层级 | 执行/产物清单与周期结论同权 | 禁止项/证据等级占据主视觉 |
| 数据滞后 | 无标注 | 只在数据门槛里写 status |

### 4.2 可用数据（决定分期落地）

| 数据 | 现状 | 用途 |
|---|---|---|
| 减半周期曲线 | ✅ 11 域已算：`cycle4y_theory` / `/api/morph/cycle`（形态 level，非价格） | 减半形态曲线 + 当前相位 + 预测误差接口 |
| 康波相位表 `kd.v1` | ✅ 契约内（人工） | 相位带 + disputed |
| FRED 免 Key 端点（`fredgraph.csv`） | ✅ 仓内已有（18 域 backfill） | 后续采集 HOUST/GPDI/BUSINV/ISRATIO |
| `BUSINV` / `ISRATIO` | ⚠️ 可得未采集 | 基钦 US 口径 |
| `GPDI` | ⚠️ 契约标 collected，日更链未读 | 朱格拉 |
| `HOUST` | ⚠️ 可得未采集 | 库兹涅茨 |
| CN 产成品存货/营收同比 | ❌ 不可得 | 基钦 CN 口径降级 |
| 图表库 | ✅ recharts 3.8.1 已装 | 曲线；时间轴色带用 div/SVG 更轻 |

### 4.3 与既有设计的关系

40 RESEARCH §8 原方案是「在 `/dashboard/cycle` 内加理论周期 tab + 4 条嵌套条 + CSS 不引新库」[40 RESEARCH §8]。本轮在此基础上扩展为：**独立曲线区（recharts）+ 统一入口（合并两页）+ 投影层**。原「四周期嵌套条」保留为总览组件，不废弃。

---

## 五、交叉验证与矛盾项

| 维度 | 结论 | 评分（0-10） |
|---|---|---|
| 完整性 | 传统金融/加密/本仓数据三线覆盖；缺 github 开源实现维（无对应现成实现，属自研图表） | 8 |
| 可落地性 | 已给文件级改动清单与数据契约草案 | 8 |
| 工程适配 | 继承 fail-open、只读、零前端推断；新增产物独立文件 | 9 |
| 风险识别 | 端点偏差、事后识别、契约变更、价格预测越界均已识别 | 9 |
| 创新性 | 「用法上限可视化」——把 compute_policy 变成图上的门禁层 | 8 |

**矛盾项（必须保留）**：

1. **用户要「预测」，契约只允许 shadow/background**。处置：预测只做「时间窗口/相位概率」，不做价格；影子类投影在图上标「不计权」。
2. **康波画曲线 vs 契约禁止自算长波相位**。处置：康波曲线只画**价格背景线（log，历史）+ 人工相位带**，不画滤波分量、不画统计投影。
3. **两页合并 vs 62 与 40 的域边界**。处置：前端合并为同一入口的 Tab，但数据仍分两个 API（`/api/cycle` 与 `/api/theory/contract` + 新 `/api/cycle/theory`），域边界不破。

---

## 六、页面设计稿

### 6.1 统一信息架构（一入口 · 四 Tab）

```
侧栏「周期」→ /dashboard/cycle
├─ Tab 1 总览      当前相位 4 联 chip（基钦含减半分支）+ 多周期分层时间轴 + 一致性校验 + 与真实周期印证
├─ Tab 2 曲线      5 行小图：实际（实线）+ 投影（虚线/斜纹）+ 端点渐隐 + 转折点标记
├─ Tab 3 证据      证据等级 / 数据门槛与新鲜度 / 争议登记 / 增量检验与解禁条件
└─ Tab 4 研究建议  沿用 40 CycleThinkingPanel（美林象限 / MA200 / 板块传导 / P4 映射 / X0 / 产物）
```

`/dashboard/cycle-theory` 保留为兼容跳转（重定向到 `/dashboard/cycle?tab=evidence`），导航只保留一个「周期」入口。

### 6.2 主视图线框（总览）

```
┌──────────────────────────────────────────────────────────────────────────┐
│ 周期  ⚠️研究视图·不产方向票       契约 v0.2.0 · 数据截止 2026-12-17      │
├──────────────────────────────────────────────────────────────────────────┤
│ [总览] [曲线] [证据] [研究建议]                                          │
├──────────────────────────────────────────────────────────────────────────┤
│ 当前相位  ┌────────┬────────┬────────┬────────┬────────┐                 │
│           │康波 萧条│库兹涅茨 │朱格拉  │基钦 影子│减半 第4轮│                │
│           │2019-2030│ 待接入 │ 待接入 │ 不计权 │ 第975天 │                │
│           │ ⚠disputed│ 灰显  │ 灰显  │ 斜纹   │ 时间窗  │                │
│           └────────┴────────┴────────┴────────┴────────┘                 │
├──────────────────────────────────────────────────────────────────────────┤
│ 多周期分层时间轴（线性，横轴 1990→2035，可切换 10y/30y/全史）             │
│ 康波   ░░░回升░░░│▓▓▓繁荣▓▓▓│▒▒▒衰退▒▒▒│███萧条███│╱╱╱╱╱           │
│ 库兹涅茨 ──────────────── 未接入（灰） ─────────────────────────────    │
│ 朱格拉   ──────────────── 未接入（灰） ─────────────────────────────    │
│ 基钦     ─────── 影子记录（斜纹） ───────                                │
│ 减半   ▼2012      ▼2016      ▼2020      ▼2024        ▼2028(预计)        │
│                                              ▲ now                       │
├───────────────────────────────┬──────────────────────────────────────────┤
│ 相位组合与校验                 │ 与真实周期印证（40）                      │
│ 1:3:6:18 一致性：无违例/违例    │ 美林象限：复苏（confidence: medium）      │
│ 康波萧条 + 基钦影子：不计权     │ 理论 vs 真实：无背离记录 / N 次背离        │
└───────────────────────────────┴──────────────────────────────────────────┘
```

### 6.3 曲线区（每周期一行）

```
康波     log(商品/批发物价) ────────╲╱────  [仅背景线 + 人工相位带，无统计投影]
         相位带：回升│繁荣│衰退│萧条(斜纹 disputed)   下一相位窗口：2030(文献)
库兹涅茨 归一化带通分量 ───╱╲───╱╲───╱╲──  ▒末端低置信▒  ┄┄投影┄┄[fan]
         转折点 ▲ ▼ 由 Bry-Boschan 标记；投影虚线 + 90% 带
朱格拉   同上（GPDI 代理）
基钦     存货同比 vs 营收同比 双线 + 四象限底色；投影标「影子·不计权」
减半     4 轮归一化价格叠加（减半日=1.0）；横轴 减半后天数 0→1400
         顶部/底部历史时间窗用竖带标出；无价格目标位
```

视觉规则（对齐 3.1-FRONTEND 现有深色体系）：
- 实际：`slate-200` 实线；投影：`indigo-400` 虚线；置信带：`indigo-500/10~25` 逐层；
- 相位带：低饱和底（绿/黄/橙/红 各 8% 透明度），边界虚线；`disputed` 用 45° 斜纹；
- 端点低置信：末端 6 期 `opacity-40` + `低置信（端点）` 角标；
- 灰显：`slate-800` 底 + 「待接入」文案，不补造任何点；
- 所有数字等宽字体，标签 `text-[10px]`，与现有面板一致。

### 6.4 数据契约草案（40 P1b 产出，62 只读）

```json
{
  "schema": "theory_cycle.v1",
  "generated_at": "2026-12-17T00:00:00Z",
  "contract_version": "0.2.0",
  "data_cutoff": "2026-12-16",
  "cycles": {
    "kondratieff": {
      "mode": "background_label",
      "phase": "depression", "from": 2019, "to": 2030, "disputed": true,
      "series": null, "projection": null
    },
    "kuznets": {
      "mode": "phase_prior", "phase": null, "confidence": "none",
      "series": [], "turning_points": [], "projection": null,
      "degraded": "data_not_collected"
    },
    "juglar": { "mode": "phase_prior", "degraded": "data_not_collected" },
    "kitchin": {
      "mode": "shadow_record_only", "phase": null,
      "series": [{ "t": "1992-01", "inventory_yoy": null, "revenue_yoy": null }],
      "projection": { "phase": null, "basis": "shadow", "counts_weight": false }
    },
    "halving": {
      "mode": "shadow_record_only",
      "parent_cycle": "kitchin",
      "is_branch": true,
      "source": "11.api.morph.cycle",
      "metrics_source": "11.api.morph.metrics",
      "epoch": 4, "halving_date": "2024-04-20", "days_since": 0,
      "series": { "t_rel": [], "level": [] },
      "progress": null, "current_stage": null,
      "projection": null
    }
  },
  "consistency": { "nesting_ratio": "1:3:6:18", "violations": [] },
  "divergence": { "vs_real_cycle": [], "note": "背离只降置信度，不改方向" },
  "degraded": false
}
```

约束：
- 缺失/过期/契约版本不符 → `degraded=true`，前端灰显，行为与未接入一致（fail-open）；
- `counts_weight=false` 必须由前端显式渲染为「影子·不计权」，不能只写在 JSON 里；
- 不做任何价格目标字段（schema 层面即禁止）。

### 6.5 分期落地（先设计图验收 → 典型案例 → 全量）

| 阶段 | 内容 | 是否改码 | 依赖 |
|---|---|---|---|
| P0 | 本设计稿 + 线框评审 | 否 | 本文档 |
| P1 | 合并入口 + 4 Tab；康波相位带 + 游标；5 联 chip；证据/研究建议迁移 | 已完成（2026-12-18，R11：`/dashboard/cycle` 单入口，`/dashboard/cycle-theory` 重定向） | 契约现有字段 |
| P2 | 前端接 11 减半曲线（`/api/morph/cycle` + `/api/morph/metrics`，只读透传）+ 康波背景线；40 P1b 只做宏观三周期 | 已完成（2026-12-18，R12：代理 `/api/cycle/halving` + `CycleHalvingBranch`，归入基钦分支；11 模块实测 972d/66.58%/恐慌） | 11 服务重启到当前代码后自动出数 |
| P3 | 采集 BUSINV/ISRATIO/GPDI/HOUST → 带通 + Bry-Boschan → 实际曲线 + 端点降级 | 已完成（2026-12-18，R15：18 域新增采集 + 40 `p1b_theory_cycle.py` + 曲线 Tab 三行；R18 补端点首尾对称保护与相位降级） | 18/19 数据层 |
| P4 | 投影层（仅相位窗口/概率 + fan band），影子标注 | 已完成（2026-12-18，R16：产物 `projection` 只给时间窗 + 前端淡紫带/chip，`counts_weight=false`） | P3 + 增量检验 |
| P5 | 契约新增 `halving` 条目（v0.3） | 已完成（2026-12-18，契约 v0.3.0，R9） | 用户确认 |
| P6 | 曲线重点节点交互（转折点/断点/投影窗/端点区/截止/相位块/里程碑，点击卡内详情） | 已完成（2026-12-18，R19：调研 FRED/NBER、TradingView、AnyChart/ApexCharts 惯例后落地；顺带修复降采样序列静默丢节点） | P3+P4 |

---

## 七、风险与待验证

| 风险 | 处置 |
|---|---|
| 投影被误读为价格预测 | 曲线区禁止价格目标字段；投影仅相位/时间窗；图例固定「投影=相位窗口，非价格」 |
| 端点偏差被当成拐点 | 末端 6 期渐隐 + 「低置信（端点）」角标；转折点必须来自算法产物 |
| 减半周期过度拟合（3 轮样本） | 只允许 shadow_record_only；解禁沿用基钦三条硬条件 |
| 11 域减半策略用其定方向 | 契约 `scope_note` 限定约束仅覆盖 62→40；11 域内用法不改，但禁止被 40 引用为方向来源 |
| 43 域 `cycle4y_t_rel` 与 11 相位同名不同义 | 页面只读 11 的 `progress/current_stage`；43 字段视为价格位置代理，标注 `proxy_domain` 后才可展示 |
| 契约变更绕过评审 | `halving` 条目走人工 PR + `reviewed_by`，禁止脚本改写 |
| 两页合并破坏 40 现有使用 | `/dashboard/cycle` 原 Tab 内容整体平移到「研究建议」，URL 参数兼容 |
| 康波两版相位被单方裁决 | 相位带斜纹 + 版本切换，默认显示 kd.v1 并标 disputed |

---

## 八、验收标准（本轮）

- AC1：调研结论每条带证据等级与来源，无「只叙当可算」条目；
- AC2：设计稿含统一信息架构、主视图线框、视觉规则、数据契约草案、分期表；
- AC3：所有越界项（价格目标、方向票、caps 写入、已否证指标）在文档中被显式禁止；
- AC4：不改任何业务代码，仅新增本文件与线框稿；
- AC5：`/dashboard/cycle` 与 `/dashboard/cycle-theory` 的现有信息在设计中均有明确归位（无丢失）。

---

## 九、来源

| 编号 | 来源 | 等级 |
|---|---|---|
| S1 | [Interpreting OECD Composite Leading Indicators](https://read.oecd-ilibrary.org/content/dam/oecd/en/data/methods/Interpreting_OECD_Composite_Leading_Indicators.pdf) | A |
| S2 | [OECD CLI 技术说明（amplitude-adjusted，100 线，四相位）](https://www.oecd.org/sdd/leading-indicators/39430336.pdf) | A |
| S3 | [OECD CLI 月度发布（转折点三角标记）](https://web-archive.oecd.org/2022-07-11/637443-composite-leading-indicators-cli-oecd-07-2022.pdf) | A |
| S4 | [Bry-Boschan 转折点算法（Eurostat 技术文档）](https://ec.europa.eu/eurostat/documents/3888793/5815721/KS-AN-03-013-EN.PDF) | A |
| S5 | [Christiano-Fitzgerald, The Band Pass Filter (NBER w7257)](https://www.nber.org/system/files/working_papers/w7257/w7257.pdf) | A |
| S6 | [Stata tsfilter cf（端点单边权重）](https://www.stata.com/manuals/tstsfiltercf.pdf) | A |
| S7 | [BoE: understanding the fan chart](https://www.bankofengland.co.uk/-/media/boe/files/quarterly-bulletin/1998/the-inflation-report-projections-understanding-the-fan-chart.pdf) | A |
| S8 | [CNB: fan charts for forecast path](https://www.cnb.cz/en/monetary-policy/inflation-reports/boxes-and-annexes-contained-in-inflation-reports/Publication-of-the-forecast-consistent-interest-rate-path-and-the-use-of-fan-charts-00001) | A |
| S9 | [Fed: Guide to the Summary of Economic Projections](https://www.federalreserve.gov/monetarypolicy/guide-to-the-summary-of-economic-projections.htm) | A |
| S10 | [改良的中国投资时钟（美林时钟四象限）](https://finance.sina.cn/2021-02-02/detail-ikftssap2398270.d.html) | B |
| S11 | [库存周期四阶段（券商研报）](https://foundersc.com/u/cms/www/ZX/20230716/d49de96ba054415aa69cfa0332318ee6.pdf) | B |
| S12 | [PPI × 库存同比四象限库存周期定位](https://pdf.dfcfw.com/pdf/H3_AP202605211822651635_1.pdf) | B |
| S13 | [Kondratiev Waves 可靠性（Slutsky-Yule 效应）](https://www.investopedia.com/terms/k/kondratiev.asp) | C |
| S14 | [Are Long Waves 50 Years?（Hecht 复现）](https://barnard.edu/sites/default/files/inline-files/Hecht%20Jason%20Are%20Long%20Waves%2050%20Years.pdf) | B |
| S15 | [Bitcoin Runs on a Clock（事后识别、时间聚类）](https://arxiv.org/pdf/2607.26188) | C（预印本） |
| S16 | [Fidelity: Valuing Bitcoin（减半后回报递减）](https://www.fidelitydigitalassets.com/sites/g/files/djuvja3256/files/acquiadam/FDA_US_UK_ValuingBitcoin_1145306.3.0_V2.pdf) | B |
| S17 | [Morningstar: S2F 样本外失效](https://www.morningstar.com.au/insights/personal-finance/236029/what-is-bitcoins-scarcity-worth) | C |
| S18 | [腾讯新闻：比特币老指标还剩几个能用（对齐减半叠加图）](http://news.qq.com/rain/a/20261123A0CUKK00) | C |
| S19 | [Galaxy: Bitcoin Four-Year Cycle](https://www.galaxy.com/insights/research/bitcoin-four-year-cycle-where-is-the-bottom) | B |

内部引用：`62-周期理论研究/SPEC-62-周期理论研究.md` §二/§4.1/§6.1、`theory_contract.v1.json` v0.2.0、`THEORY-REGISTRY.md`、`40-周期神经网络系统/docs/RESEARCH-周期理论应用-v0.1.md` §6/§7/§8、`63-金融书籍蒸馏/books/theory-of-tide/DISTILL-v2.md`、`3.1-FRONTEND/src/components/features/cycle/CycleThinkingPanel.tsx`、`.../cycle-theory/TheoryContractPanel.tsx`。
