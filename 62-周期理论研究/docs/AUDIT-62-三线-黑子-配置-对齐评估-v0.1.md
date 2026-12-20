# AUDIT: 三线 / 太阳黑子 / 资产配置 三文档技术对齐与金融合理性评估（v0.1）

> 日期：2026-12-20
> 对象：
> ① [SPEC-62-理论实际校正三线-v0.4.md](../SPEC-62-理论实际校正三线-v0.4.md)（v0.4.2 定稿，P0–P9）
> ② [SPEC-62-太阳黑子周期板块-v0.1.md](../SPEC-62-太阳黑子周期板块-v0.1.md)（待评审，Q0–Q5）
> ③ [SPEC-62-周期资产配置表-v0.1.md](../SPEC-62-周期资产配置表-v0.1.md)（v0.1.1，R0–R6）
> 基准：[THEORY-REGISTRY.md](../THEORY-REGISTRY.md)（v0.7）、[theory_contract.v1.json](../theory_contract.v1.json)（v0.7.0）
> 方法：三文档逐节对读 + 仓库事实核查（schema / route / 组件）+ 外部金融文献检索

---

## 〇 · 结论摘要

| 判断 | 结论 |
|---|---|
| 三个设计**方向**是否成立 | ✅ 成立：观测量化（三线）、证伪案例（黑子）、配置落地（SAA+TAA）构成"理论—检验—应用"闭环 |
| 三文档**技术对齐**是否完成 | ❌ **未完成**：6 处 P0 冲突（Tab 清单、挂载策略、API 契约缺失、p1b 改动热点、康波权重越权、registry 未登记） |
| 金融上是否**合理** | ⚠️ **两个合理、一个需降级**：三线合理；黑子合理但措辞过强；配置骨架合理但"康波参与权重"是全套设计中最弱一环 |
| 最需要立刻修的一条 | **康波相位被用于计算权重**，而契约 `allowed` 只有 `background_label`——这是三文档合读才暴露的越权风险 |

**一句话**：三个设计单看都站得住，合起来看有三处"各写各的"——前端 Tab、`theory_cycle.json` 挂载、`p1b` 改造。其中一处（康波权重）不是工程问题，是契约口径问题，必须由你裁决。

---

## 一 · 三文档事实卡

| 维度 | ① 三线 | ② 太阳黑子 | ③ 资产配置 |
|---|---|---|---|
| 产物挂载 | `theory_cycle.json.cycles.<layer>.three_line`（嵌） | `theory_cycle.json#solar`（顶层新键） | `allocation_plan.json`（**独立文件**） |
| 外层 schema | `three_line.v1` | `solar_cycle.v1` | `allocation_plan.v1` |
| 更新节拍 | 日更（`2 0 * * *`） | **月更** | **季度** |
| 数据源 | 19 DAL（FRED 序列） | NOAA SWPC | theory_cycle + merrill runtime |
| 引擎 | `scripts/three_line.py` + `astro_anchor.py`；**改 p1b** | `scripts/solar_cycle.py`；**改 p1b** | `scripts/asset_alloc.py`；**不改 p1b** |
| API | 改 `/api/cycle/theory`（`pickLayer` 白名单） | **未定义**（仅写前端模块） | 新增 `/api/cycle/allocation` |
| 前端 | `CycleMacroRows`（curves Tab 内） | `/dashboard/cycle` 新 Tab「太阳黑子」 | `CycleWorkspace` 第 5 Tab「资产配额」 |
| AC 数 | AC1–AC23 | AC1–AC12 | A1–A19 |
| 分期 | P0–P9 | Q0–Q5 | R0–R6 |
| 证据标注 | `evidence_level` A/B/C + `credibility` high/medium/low | 无 | `prior_level` P1/P2/P3 + `literature_evidence` A/B/C |
| registry 登记 | ❌ 未登记 | ❌ 未登记 | ❌ 未登记 |

**已核事实（把 B 的"待核"变成"已核"）**：40 域**没有** `theory_cycle.json` 的产物 schema 校验（全仓 `additionalProperties` 只出现在 62 契约 schema 的 L8/L44），因此 ② 的"顶层新增 `solar` 键"**不会被既有 schema 拦截**——B §十一 第 2 条待核可以关闭。

---

## 二 · 技术对齐矩阵（14 维）

| # | 维度 | 状态 | 说明 |
|---|---|---|---|
| 1 | `direction` 恒 null | ✅ 一致 | 三份都显式声明并写入 AC |
| 2 | 不进 11 域 / 不产交易指令 | ✅ 一致 | ③ 额外做了"不构成 modulator"论证 |
| 3 | 前端零统计重算 | ✅ 一致 | 三份都要求产物算好、前端只渲染 |
| 4 | 云端唯一写入口 + 三段式同步 | ✅ 一致 | 与仓库硬约束对齐 |
| 5 | 失败隔离 `exit 0` | ✅ 一致 | 各自定义 `degraded`，互不阻塞 |
| 6 | 禁用键黑名单 | ⚠️ 仅 ② 有 | ①③ 无 `economic/asset` 类禁用键断言；③ 应禁 `price_target`（它有） |
| 7 | 前端 Tab 清单 | ❌ **冲突** | 见 P0-1 |
| 8 | `theory_cycle.json` 挂载策略 | ❌ **无统一规则** | 见 P0-2 |
| 9 | `/api/cycle/theory` 白名单 | ❌ **② 缺 API 定义** | 见 P0-3 |
| 10 | `p1b_theory_cycle.py` 改造归属 | ❌ **双改热点** | 见 P0-4 |
| 11 | 隔离证明 AC 模板 | ⚠️ 口径不一 | 见 P1-1 |
| 12 | 证据等级术语 | ❌ **三套并存** | 见 P1-2 |
| 13 | 康波相位使用边界 | ❌ **越权风险** | 见 P0-5 |
| 14 | registry / 索引登记 | ❌ **全部缺失** | 见 P0-6 |

---

## 三 · P0 冲突（六条，必须裁决/修复后才能并行开工）

### P0-1 · 前端 Tab 清单没有统一投影，且 ② 的前提是错的

- **位置**：② §6.1「与既有**三线 Tab** 并列」；③ §8.1「新增第 **5** 个 Tab」
- **事实**：[CycleWorkspace.tsx](../../3.1-FRONTEND/src/components/features/cycle/CycleWorkspace.tsx) 的 `CycleTab = 'overview' | 'curves' | 'evidence' | 'research'`（**4 个**），**没有"三线 Tab"**——三线是 `curves` Tab 里的 `CycleMacroRows` 内容。
- **后果**：② 按"三线 Tab 已存在"来设计位置；③ 按"4 个 Tab → 第 5 个"计算序号。两者并行实现会得到不同的 Tab 顺序与命名，且 ② 的"并列"无从谈起。
- **修法**：先定唯一 Tab 清单（建议 6 个：`overview / curves / allocation / solar / evidence / research`），②③ 都引用该清单，不再各自相加。

### P0-2 · 三种挂载策略并存，没有判定规则

- **位置**：① 嵌入 `cycles.<layer>`；② 顶层 `solar`；③ 独立文件
- **问题**：三种做法各自有理由（① 与三线同体、② 避免被 `three_line` schema 误伤、③ 节奏不同避免日更覆盖），但**没有一条成文规则**说明"什么进 `theory_cycle.json`、什么必须独立"。半年后新人无法判断新块该怎么挂。
- **证据**：② §十一 自己把"顶层加键是否触发 schema 校验"列为待核 → 说明挂载决策当时是**未验证的**（现已核：无拦截）。
- **修法**：写进 registry §0.1 三条规则——
  1. **与周期同源、同日更** → 嵌 `cycles.<layer>` 或顶层新键（`solar` 属此类）；
  2. **节奏不同于日更**（季度） → **独立文件 + 独立 route**（`allocation_plan.json` 属此类）；
  3. **需要独立 schema 隔离、且不被三线 schema 覆盖** → 顶层新键 + 自带 `schema` 字段（`solar` 属此类）。

### P0-3 · ② 完全没有定义 API 契约

- **位置**：② §六（只有前端模块 M1–M5）
- **问题**：`solar` 在 `theory_cycle.json` 顶层，而现有 [route.ts](../../3.1-FRONTEND/src/app/api/cycle/theory/route.ts) 的 `data` 块是**白名单**（`cycles` / `nesting` / `halving` / `data_quality`），**不含 `solar`** → 前端拿不到数据，AC10 不可能通过。
- **修法**：② 补 route 改动点：`data.solar = asRecord(artifact.solar)`（逐字段透传，不计算），并补 AC「`/api/cycle/theory` 返回 `data.solar` 且字段与产物一致」。

### P0-4 · `p1b_theory_cycle.py` 是双改热点，没有统一排期

- **位置**：① §五（挂 `three_line`、`check_nesting` 归因、halving 迁移）；② §四（顶层新增 `solar` 键、失败隔离）
- **问题**：两份 SPEC 都要改同一个文件的同一段（产物装配处），且 ① 的改动量远大于 ②。并行开发必然冲突；串行开发则 ② 被 ① 阻塞（或反之）。
- **修法**（二选一，推荐 a）：
  - **a. 拆独立脚本**：新增 `p1c_solar.py` 只写 `solar` 键（读改写 + 原子写 + 校验和），p1b 不动 → ② 与 ① 完全解耦；
  - b. 统一排期：p1b 只由 ① 的 P1 改一次，同时预留 `solar` 键位（空 `null`），② 的 Q2 只填值。

### P0-5 · 康波相位被用于**计算权重**，与契约 `allowed` 冲突（最重要）

- **位置**：③ §5.1 `Δ = Σλ_k·r_k`，其中 `k` 含康波（λ=0.15）
- **契约**：`cycles.kondratieff.compute_policy.allowed = ["background_label"]`，`forbidden` 含 `phase_prior`。
- **问题**：③ §13 的辩护是"展示层确定性映射、无下游、不产概率"。这在**工程**上成立，但在**契约字面**上，"用康波相位乘以 0.15 生成数值权重"已经超出了 `background_label` 的唯一允许用法。三文档合读才暴露：① 在天文锚处反复强调"康波不可用于任何推断"（§3.10.6 甚至禁止把 `phase_quadrant` 与经济阶段并列展示），③ 却把康波阶段直接变成 +/-2pp 的配置偏离。**同一域内两套标准**。
- **后果**：若未来接执行（R6），这条会被作为"绕过 forbidden"的追溯依据；即使不接，也削弱了 ① 建立的严格性。
- **修法**（三选一，需裁决）：
  - **A. 契约新增** `display_only_allocation_reference` 到 `allowed`（人工 PR + `reviewed_by` 签署），并限定"仅展示、无执行端点、λ 上限 0.15"；
  - **B. 康波 λ 归 0**，只用可观测三层（美林 0.40 / 朱格拉 0.25 / 基钦 0.20，重归一化为 0.47/0.29/0.24），康波仅作文字背景 → **不需改契约**，且与 Solomou(1987) 的否定结论一致；
  - **C. 保持现状 + 在 ③ 显式承认"本表对康波的使用超出 `background_label` 字面，属待签署例外"**（最弱，不建议）。

### P0-6 · 三份新文档全部未登记进 registry

- **位置**：[THEORY-REGISTRY.md](../THEORY-REGISTRY.md) §4 最新到 R21（2026-12-19）
- **问题**：registry 自称"与契约为 SSoT"，但 ①（v0.4.2 定稿）、②（待评审）、③（v0.1.1）都没有 R22–R24 条目，§6 参考文献也没有三份文档新增的 20+ 条来源（含 IMF/Solomou/CXO）。**索引失效会让后续任务重复调研**。
- **修法**：补 R22/R23/R24 + §6 增 S29–S34；并在 §5 增一句"三份子 SPEC 的分期编号（P/Q/R）互不冲突，但共享 40 域 p1b，改动归属见 AUDIT §三"。

---

## 四 · P1 不一致（六条，可随实现修）

| # | 项 | 位置 | 修法 |
|---|---|---|---|
| P1-1 | **隔离证明 AC 模板不统一** | ① AC23 断言 5 个字段；② AC7 断言"three_line 逐字段相同" | 统一为模板：新增任一扩展键前后，`theory.hash / calibration.applied / credibility / period_check / period_check 三态 / counts_weight` 逐字段相同 |
| P1-2 | **证据等级三套术语** | ① `evidence_level` A/B/C；③ `prior_level` P1/P2/P3；registry `D=待核实`；CLAUDE.md `D=已证伪` | 出一张全局术语表：`literature_evidence`(A/B/C) / `prior_level`(P1–P3) / `data_quality`(high/medium/low)。**并修正仓库内部的 D 级二义**（registry 的"待核实" vs 记忆体系的"已证伪"） |
| P1-3 | **② 的"诊断夹具"指向不明** | ② §1.1 目标 3："校准识别管线（Rayleigh / 小波相干 + AR(1) 代理 + 滚动 origin）" | 三线用的是 **CF 带通 + Bry-Boschan**，不用 Rayleigh/小波相干。需明确夹具服务于谁（EXPERIMENT-E1？），否则删除该目标 |
| P1-4 | **① 与 ② 的叙事张力未写** | ① J-S 三合"唯一可用"；② SC25 预测被打穿 | 补一句：被证伪的是**太阳活动幅度预测模型**，不是**行星位置的可计算性**；两者对象不同，不互相否定 |
| P1-5 | **③ 缺"禁用键"断言** | ③ AC 无黑名单 | 补 `price_target / target_price / direction_vote / trading_signal` 出现即失败（对齐 ② AC6 风格） |
| P1-6 | **③ 的降级优先级未排序** | ③ 只写了"基钦 λ 归零" | 按证据强度排序：**若 12 季度未检出差异，优先砍康波（P0-5），其次基钦**；美林是最后才动的（证据最强） |

---

## 五 · 金融调研：三个设计是否合理

### 5.1 ① 三线（理论 / 实际 / 校正 + 预测）— **合理**

| 主张 | 外部证据 | 判断 |
|---|---|---|
| 用 CF 带通提取周期分量 | OECD 已把 CF/PAT/HP 的修正特征写成方法指南（registry S14） | ✅ 标准做法 |
| 用滚动 origin 而非样本内评估 | 预测评估的标准（Clark-West 修正 DM、滚动 origin） | ✅ 正确，且 ① 已专门修过这一条（AC4/AC15） |
| 三种失败态禁输出 forecast | 与预注册/可证伪精神一致；避免"外推错误" | ✅ 严格 |
| 覆盖率为滚动区间 | 无预测分布时 PIT 不成立，改用覆盖率 | ✅ 逻辑自洽 |
| 康波只 background_label | Solomou(1987) 明确**拒绝** 1850–1973 康波分期；K 波实测 40–70 年，"50–60" 是事后构造 | ✅ 高度一致 |

**唯一弱点**：样本（8 / 6 / 3 轮）决定了任何门禁都只能"防错"不能"证真"。① 已承认，无需改。

### 5.2 ② 太阳黑子（观测 + 证伪案例）— **合理，但措辞需降一档**

| 主张 | 外部证据 | 判断 |
|---|---|---|
| 禁止"黑子 vs S&P/BTC/GDP"叠加 | CXO Advisory：1871–2018、约 14 个太阳周，月度 r=**−0.02**（R²=0.00）、年度 r=**−0.07**（R²=0.01） | ✅ 支持，且给了可引用数字 |
| 大样本显著性可能是伪相关 | 《Stock returns and investors' mood》：大样本下太阳黑子对收益"统计显著但经济影响可忽略"，属 Type I 误差 | ✅ 强支持，可作为 M4 的学术注脚 |
| 太阳活动与经济"无已证因果" | 反面证据：巴尔干 11 国中 **8 国** 出现显著负相关（中等强度，高纬更强） | ⚠️ 需把"无任何关系"改为"**无稳健关系**"，并把该研究列为 C 级对立证据（样本小、纬度混淆、多重比较未校正、无机制） |
| SC25 预测被打穿（115 vs 160.9） | ② 已量化：+39.9%，超区间上限 28.7% | ✅ 事实清楚，是最好的"周期预测可证伪"教材 |

### 5.3 ③ 资产配置（SAA + 有界 TAA）— **骨架合理，"康波参与权重"最弱**

| 主张 | 外部证据 | 判断 |
|---|---|---|
| SAA 为锚、TAA 有限偏离 | Ibbotson & Kaplan：政策解释 ~90% 时序波动、~100% 收益水平 | ✅ 强 |
| 阈值再平衡优于日历 | Vanguard：200bps/175bps；另一白皮书：年/半年 + 5% 阈值 | ✅ 直接支撑 5pp/3pp |
| 预算中性（不长期降暴露） | AQR：CAPE 择时 Sharpe 0.37 vs 0.38，主因平均仓位 89% | ✅ 强，且 ③ 已据此加投影 |
| 不做全样本优化 | DeMiguel 2009：14 个模型无一致胜 1/N；25 资产需 ~3000 月 | ✅ 强 |
| **康波相位 → 权重** | Solomou(1987) 拒绝分期；K 波无稳定周期；仅 2 轮样本 | ❌ **最弱一环**，见 P0-5 |
| **COMM 的存在理由** | ③ 用"康波回升期商品暴涨"（C 级）作为主要理由 | ⚠️ 可换成更硬的证据：**IMF 证明 ENSO 1σ 冲击 → 2 季后商品实际价格 +3.5~4pp，解释约 20% 商品价格波动**（见下） |

**本次调研最有价值的增量（建议采用，但不必本轮实现）**

IMF 两项研究构成"天文/气候 → 商品"的**唯一硬证据链**：

- 《El Niño and World Primary Commodity Prices: Warm Water or Hot Air?》（IMF WP/00/203）：ENSO 正冲击 1σ → 商品实际价格通胀 **+3.5~4pp**（2 季后），随后 2–3 年回落；ENSO 解释约 **20%** 的商品价格波动、**10–20%** 的世界 CPI 与经济活动变动；Granger 因果显著。
- 《Fair Weather or Foul?》（IMF WP/15/78）：澳大利亚/智利/印尼/印度/日本/新西兰/南非短期产出下降；**美国/欧洲反而增长增强**（住宅投资增加）；多数国家有短期通胀压力。

这与 ① §3.10.4 的判定**完全吻合**：ENSO **不能**当"4 年周期锚"（漂移 146°–187°），但**可以**当"状态变量/短领先指标（商品通胀）"。也就是说——

> ③ 的 `COMM` 层完全可以不依赖康波叙事：它的合理依据是"商品对 ENSO/供给冲击的短期价格弹性"，而不是"康波回升期大宗暴涨"。**改用这条证据，③ 就不需要为 COMM 引用 C 级康波卡片，P0-5 的压力也随之减轻。**

---

## 六 · 合理性总评

| 设计 | 结论 | 需要改的 |
|---|---|---|
| ① 三线 | **站得住**（方法标准、失败态严格、康波边界清晰） | 无需改方法；只需补 registry 登记 |
| ② 黑子 | **站得住，措辞降一档** | "无任何关系"→"无稳健关系"；补 CXO 数字（r=−0.02 / −0.07）与 Type I 论文；补 API 契约 |
| ③ 配置 | **骨架站得住，两处要动** | ① 康波权重需裁决（P0-5）；② COMM 的理由从"康波"换成"ENSO 商品弹性"（证据从 C 升到 B） |

---

## 七 · 统一建议（可直接执行）

1. **Tab 清单一次定死**（6 个）：`overview / curves / allocation / solar / evidence / research`；②③ 都引用，不再各自编号。
2. **挂载三规则**写进 registry §0.1（同源日更→嵌/顶层；异步季度→独立文件；需 schema 隔离→顶层新键）。
3. **`p1b` 单点改造**：① 拥有 p1b 的 P1 改造权；② 改用 `p1c_solar.py` 独立写 `solar` 键。
4. **API 三件套**：`/api/cycle/theory` 补 `solar` 白名单（② 负责）；`/api/cycle/allocation` 新增（③ 负责）；两条 route 都遵守"白名单透传 + 缺失 fail-open + 零重算"。
5. **术语表统一**（literature_evidence / prior_level / data_quality），并修掉仓库内 `D` 级二义。
6. **registry 补 R22–R24 + S29–S34**。
7. **③ 的降级优先级改为**：康波 → 基钦 → 美林（按证据强度倒序砍）。

---

## 八 · 决策已定（2026-12-20 用户确认）与落地清单

| # | 问题 | **已定** |
|---|---|---|
| D1 | 康波相位能否参与权重计算 | **康波 λ = 0**（不计权，仅作文本背景）；计权三层重归一化 **美林 0.47 / 朱格拉 0.29 / 基钦 0.24** |
| D2 | `solar` 挂在哪 | **独立 `solar_cycle.json` + `/api/cycle/solar`**，引擎拆 `p1c_solar.py`，不改 `p1b` |
| D3 | 前端最终 Tab 清单 | **6 Tab**：`overview / curves / allocation / solar / evidence / research` |

### 8.1 ③ 配置表 SPEC → v0.1.2

| 位置 | 改动 |
|---|---|
| §2.3 λ 表 | 康波 0.15 → **0（`counts_weight=false`）**；其余三层 0.47 / 0.29 / 0.24（Σ=1） |
| §4 矩阵 | 康波 4 行**保留**（信息完整），但表头与图例标「背景参考·不计权」 |
| §5.1 公式 | `k` 只遍历 美林/朱格拉/基钦；康波不进入 `Σλ·r` |
| §5.3 算例 | 按新 λ 重算（见 8.4） |
| §7.2 schema | `phases` 康波条目 `lambda: 0, counts_weight: false`；`degradation_schedule` 删"康波"相关表述 |
| §9 AC-A6 | `Σλ=1` 只对**计权三层**断言；康波 λ 必须恒 0 |
| §10 / §12 | 降级优先级改为 **基钦 → 美林**（康波已不计权，无需降级） |
| §13 合规 | 删"康波不构成 phase_prior"的辩护，改为"康波不参与计算，天然不触 forbidden"（论证更硬） |
| §16 | 记 v0.1.2 |

### 8.2 ② 太阳黑子 SPEC → v0.2

| 位置 | 改动 |
|---|---|
| §三 挂载点 | 改为独立 `40-周期神经网络系统/solar_cycle.json`（顶层 `schema: solar_cycle.v1`），删除"挂在 theory_cycle.json 顶层"及其理由 |
| §四 引擎 | `p1c_solar.py` 独立读改写（原子写 + 校验和），**不改 `p1b_theory_cycle.py`**；写明"与三线 P1 改造零冲突" |
| §六 前端 | 新增 `/api/cycle/solar`（白名单透传 + 缺失 fail-open）；Tab 引用统一清单第 4 位 |
| §八 AC7 | 开关对照改为"solar 缺失/存在时 `theory_cycle.json` 逐字节相同（除 generated_at）" |
| §九 Q2 | 依赖从"Q1"改为"Q1（不再等 p1b）" |
| §十一 待核 | 关闭两条：① 已核 40 无产物 schema 拦截；② 已定 `p1c` 拆分 |
| §十二 | 记 v0.2 |

### 8.3 ① 三线 SPEC → v0.4.3（仅口径澄清，不改机制）

| 位置 | 改动 |
|---|---|
| §五 | 增一句：`solar` 由 `p1c_solar.py` 独立写，`p1b` 改造权归本 SPEC 的 P1 |
| §六 | 明确三线位于 `curves` Tab 内（**不是**独立 Tab），引用 6 Tab 统一清单 |
| §八 | 增 AC24：6 Tab 清单一致性（`CycleTab` 联合类型与 SPEC 清单逐一对应） |
| §十二 | 记 v0.4.3 |

### 8.4 重算后的当期算例（康波不计权，示例非当期）

美林滞胀 0.47 / 朱格拉收缩 0.29 / 基钦主动补库 0.24：

| 类 | ΣλΔ（raw） | Δ̃（投影） | SAA | target | rel_delta |
|---|---|---|---|---|---|
| CASH | +1.28 | +1.30 | 17 | 18.30 | +7.6% |
| CRYPTO | −1.04 | −1.02 | 12 | 10.98 | −8.5% |
| GOLD | +1.70 | +1.72 | 12 | 13.72 | +14.3% |
| US_EQ | −1.51 | −1.49 | 20 | 18.51 | −7.5% |
| US_SEC | −1.51 | −1.49 | 21 | 19.51 | −7.1% |
| CN_EQ | −0.52 | −0.50 | 9 | 8.50 | −5.6% |
| BOND | −0.13 | −0.11 | 5 | 4.89 | −2.3% |
| COMM | +1.60 | +1.62 | 4 | 5.62 | +40.4% |
| Σ | −0.13 | ≈0 | 100 | 100.00 | — |

`max_abs_delta = 1.72`（< cap 5）、`max_abs_rel = 40.4%`（< rel_cap 50%）、全部 `< 5pp` → **带宽未触发**。
> 注意 **BOND 变为 −0.11pp**：康波萧条行原本给 BOND +4（长债避险），康波退出后债券层不再被"萧条叙事"推高。这从侧面说明**康波权重确实在实质影响配置**，D1 的裁决是必要的。

### 8.5 registry 待补

- §4 新增 **R22**（三线 v0.4.2 定稿）、**R23**（太阳黑子 v0.2）、**R24**（资产配置 v0.1.2）；
- §6 新增 **S29–S34**（CXO / Type I 论文 / 巴尔干 GDP / IMF ENSO ×2 / Solomou 专著）；
- §0 新增三条：**Tab 统一清单**、**挂载三规则**、**证据术语表**（修掉 `D` 级二义）。

（裁决与落地清单见 §八 8.1–8.5，原选项表已作废。）

---

## 九 · 参考文献（本次新增，均已核可点）

| ID | 来源 | 级别 | 用于 |
|---|---|---|---|
| S29 | [CXO Advisory: Calendar Effects Research Guide — Sunspot Cycle and Stock Market Returns](https://www.cxoadvisory.com/guides/calendar-effects/) | B（机构描述性研究） | 黑子 vs S&P500：月度 r=−0.02（R²=0.00）、年度 r=−0.07（R²=0.01），1871–2018 |
| S30 | [Stock returns and investors' mood: Good day sunshine or spurious correlation?](https://isiarticles.com/bundles/Article/pre/pdf/94468.pdf) | A（期刊） | 大样本太阳黑子"显著"属 Type I / 伪相关，经济影响可忽略 |
| S31 | [Investigation of the Sunspots and GDP Nexus: The Case of Balkan Countries](http://www.ekof.bg.ac.rs/wp-content/uploads/2015/12/237-03.pdf) | C（小样本、未校正多重比较） | 对立证据：11 国 8 国显著负相关；**不构成因果** |
| S32 | [IMF WP/00/203: El Niño and World Primary Commodity Prices — Warm Water or Hot Air?](https://www.elibrary.imf.org/downloadpdf/view/journals/001/2000/203/article-A001-en.pdf) | A/B（IMF 工作论文） | ENSO 1σ → 商品实际价格 +3.5~4pp（2 季后）；解释 ~20% 商品价格波动 |
| S33 | [IMF WP/15/78: Fair Weather or Foul? The Macroeconomic Effects of El Niño](https://www.elibrary.imf.org/doc/IMF001/22476-9781475535495/22476-9781475535495/Other_formats/Source_PDF/22476-9781484345504.pdf) | A/B | 国别异质性：澳/智/印尼/印度/日/新西兰/南非产出降，美/欧增长增强，普遍短期通胀 |
| S34 | [Solomou, Phases of Economic Growth 1850–1973 — Conclusions](https://www.cambridge.org/core/books/abs/phases-of-economic-growth-1850-1973/conclusions/E31845FD217E1401DD45B2FE1D7D2CE6) | A（专著） | "证据拒绝 1850 后的康波分期"；与 registry S1 一致，可强化康波 λ 上限 |

---

## 十 · 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.1 | 2026-12-20 | 首稿：三文档事实卡（12 维）、14 维对齐矩阵、6 条 P0 + 6 条 P1、金融合理性逐条判断（新增 S29–S34）、统一建议 7 条、3 项待裁决 |
