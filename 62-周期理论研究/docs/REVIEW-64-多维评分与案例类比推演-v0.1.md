# REVIEW · SPEC-64 多维评分与案例类比推演 v0.1

> 评审对象：[SPEC-64-多维评分与案例类比推演-v0.1.md](../SPEC-64-多维评分与案例类比推演-v0.1.md)
> 输入：SPEC + [架构图](./DESIGN-64-cycle-analog-arch.md) + [数据图](./DESIGN-64-cycle-analog-data.md) + [前端图](./DESIGN-64-cycle-analog-frontend.html)
> 日期：2026-12-21　结论：**不通过 → 已修 → CONDITIONAL PASS**（P0×3 / P1×5 / P2×2）

---

## 1. SPEC 问题

### P0（阻断）

| # | 问题 | 证据 | 后果 | 修法 |
|---|---|---|---|---|
| **S-P0-1** | **板块/龙头方法在数据上不可行**：案例库限定 `in_sample 2000-01..2014-12`，但 yfinance 板块/龙头只有约 3 年（2023→）。同相位案例 `n=0`，永远 `insufficient` | §5.1 vs §2.2 | 做出来的 A3 倾斜条里，板块与龙头**永远是空的** | 新增 §5.6 `cross_section` 截面模式：历史 <60 月的标的改做「同池截面排序」，池内前 2 名 +1 档 |
| **S-P0-2** | **σ 前视**：`σ_a` 用「全样本 H 月收益标准差」，在时点 t 不可得 | §5.3 | 强度分档含未来信息，回测虚高，不可证伪 | 改为「当期 60 期滚动 σ」 |
| **S-P0-3** | **非 8 类资产的合成规则未定义**：`grade_phase` 只由 SPEC-63 的 8 大类 matrix 推出，板块/龙头/新增加密标的没有 `grade_phase` | §6.3 | 这些标的的 `grade_final` 无法计算 → 产物缺字段或崩溃 | 加特例：`grade_final = grade_analog`、`single_source=true`，嵌套裁决仍生效 |

### P1

| # | 问题 | 修法 |
|---|---|---|
| S-P1-1 | `elapsed_norm = elapsed/72` 只对基钦成立，朱格拉周期 208 月 → 相位年龄不可比 | 按层用各自典型周期归一（基钦 72 / 朱格拉 208） |
| S-P1-2 | BH 校正的检验族未定义：跨池 150+ 检验会把所有 `q` 推到 >0.10，等于全灭 | 明确**按池内**校正（商品/加密/板块/龙头各一族） |
| S-P1-3 | `allocation_timeline` 同季度多 `rev` 的展示规则缺失 | 留 Plan：默认展示最新 `rev`，历史 `rev` 折叠 |
| S-P1-4 | `composite` 权重随相位变，跨季度不可直接比大小 | 留 Plan：`rows[]` 增 `weights_used`，时间线只做趋势不做排序 |
| S-P1-5 | 截面模式用什么指标排序未定义 | 已在 §5.6 明确用 `composite`（五维加权分） |

### P2

| # | 问题 |
|---|---|
| S-P2-1 | `leaders[]` 与 `asset_signals[]` 双份存储可能不一致 → 应规定 `leaders` 是 `asset_signals` 按 `pool=us_leader` 的视图 |
| S-P2-2 | 前端 pp 条视觉宽度与数值的比例映射未定义（示例值不等比） |

---

## 2. 图 ↔ SPEC 不一致（单列）

| # | 图 | 不一致 | 判定 |
|---|---|---|---|
| D-1 | 前端图 | A3a 里 XLB 标「截面排序 #1 / 10」，但 SPEC 原无截面模式定义 | **P0** → 已补 §5.6 |
| D-2 | 前端图 | FCX 标「中 · 未验证」，但 FCX 属 3 年龙头 → 应走截面模式，不能出「中」档 | **P1** → 已改为「截面 · 龙头池 #2/20」 |
| D-3 | 数据图 | 字段表缺 `mode` / `rank_in_pool` / `single_source` 三列 | **P1** → 已补 |
| D-4 | 架构图 | 依赖链画 `realtime → analog → predict → forecast`，而 SPEC-63 规定 `predict → forecast` | ✅ 一致，不是问题 |
| D-5 | 架构图 | R4「方法可行性」标了风险但没给修法指向 | **P1** → §5.6 已补，图内 R4 已写明 cross_section |
| D-6 | 前端图 | A3c 时间线里 2026-Q2 的 XLB 已给 +1，但当时若数据不足应显示截面态 | **P2** → 时间线列「口径」已可承载，实现时按产物渲染 |

---

## 3. 三图逐图评分

### 3.1 架构链路图

| 级别 | 条目 |
|---|---|
| P0 | 无（S-P0-1 的方法不可行在 SPEC 侧修，架构图 R4 已标注） |
| P1 | 缺「yfinance 断供」时的整块降级路径图（SPEC §九 有、图无） |
| P2 | 调度层未画季度/日更的执行差异 |

### 3.2 数据消费图

| 级别 | 条目 |
|---|---|
| P0 | 无 |
| P1 | D-3 字段表缺三列（已补）；缺 `allocation_timeline` 的 `rev` 字段 |
| P2 | 未标「案例库只含 in_sample」这一硬边界 |

### 3.3 前端设计图

| 级别 | 条目 |
|---|---|
| P0 | D-1 截面模式在 SPEC 侧缺失，图先画了（已补 SPEC） |
| P1 | D-2 FCX 档位语义错误（已改） |
| P2 | 强度徽标缺「负」的示例；`single_source` 标注未画 |

---

## 4. 修正对照（已应用）

| 原问题 | 落点 |
|---|---|
| S-P0-1 板块/龙头永远空 | SPEC §5.6 新增 `cross_section`；架构图 R4；数据图降级分支；前端 M0-A3d 第③态 |
| S-P0-2 σ 前视 | SPEC §5.3 改为滚动 σ |
| S-P0-3 非 8 类合成 | SPEC §6.3 特例 + `single_source` |
| S-P1-1 相位年龄归一 | SPEC §5.1 注释 |
| S-P1-2 BH 检验族 | SPEC §5.5 改按池内 |
| D-2 / D-3 | 前端图 FCX 行 + 数据图字段表 |

---

## 5. 判决

- **v0.1：不通过**（P0×3）。
- **修正后：CONDITIONAL PASS** —— 可进 Plan，但 Plan 的 V1 必须先落三项机器门禁：
  `cross_section` 路由（S-P0-1）、`σ 滚动化`（S-P0-2）、`single_source 合成`（S-P0-3）。
- 留 Plan：时间线 `rev` 展示、`weights_used`、`leaders` 视图化、pp 条映射规则。
- **必须提前告知用户**：板块/龙头/加密在数据补齐到 5 年以上之前，只能是「截面排序」或「样本不足」，
  **不会给出方向与强度**。这不是实现保守，是样本量的物理下限。

---

## 6 · v0.2 复核（按 RESEARCH-64 重写 §四 L2）

| # | 问题 | 判决 | 处置 |
|---|---|---|---|
| **N-P0-1** | §四 的 N1/N2/N3 是**自造量化系数**（康波萧条→上限 +1、朱格拉收缩→horizon 取 min、三周期同向→±2），周金涛原文只给定性「制约高度与表现形态」，无系数 | **成立，已修** | 全删；改为分层检索 A/B 子集 + `nesting_effect` 实测 |
| **N-P0-2** | 康波被降格为纯背景标签，丢掉唯一有文本依据的「制约」机制 | **成立，已修** | 新增 §4.2/4.3：康波阶段作为第二层检索条件，`constraint_ratio` 由数据算 |
| **N-P1-1** | 「高度」与「表现形态」混用 `grade` 一个字段 | **成立，已修** | 拆为 `constraint_ratio`（高度）/ `duration_shift_months` + `window_width_ratio`（形态），均只披露 |
| **N-P1-2** | 比例口径 6 vs 9 未处理，会误告警 | **成立，已修** | `ratio_view` 双轨 + `ratio_ambiguous` 不告警 |
| **N-P1-3** | `constraint_ratio` 若直接乘 `pp_range`，等于换个地方继续发明系数 | **成立，已加约束** | A-AC20：未 `calibrated` 前禁止参与 pp 计算 |
| **N-P2** | 前端未展示「大周期制约」，用户看不到嵌套 | **已修** | 新增 M0-A3b2「大周期制约（实测）」卡，明示 `authored_coefficient=false` |

**v0.2 判决：PASS（可进 Plan）**。唯一遗留：技术簇映射表需人工登记并由 62 域签署（A-AC19），
属内容工作而非设计缺陷。

---

## 7 · v0.3 复核（按用户「不能刻舟求剑」重写 §5.2/5.3）

**用户原话**：「历史案例索引，但是要通过多维数据的历史对比，从而形成强度对比，进而推算本次实际的预测值，不然就是纯刻舟求剑。不写理论值，只是对比基础数据维度强弱，进行强度调整。」

| # | 问题 | 判决 | 处置 |
|---|---|---|---|
| **C-P0-1** | 相似度里相位合计 0.30（基钦 0.20 + 朱格拉 0.10）且四象限硬过滤 → 检索退化为「同标签取平均」，就是刻舟求剑 | **成立，已修** | 多维强度 0.70 主导；相位降为方向二值 0.10；四象限不再精确匹配 |
| **C-P0-2** | 强度用 `median(r_i)` → 只反映历史平均，不能推出「本次」 | **成立，已修** | 改为核加权 `pred = Σw·r/Σw`；新增 `pool_equal` 对照与 `strength_adjust` |
| **C-P0-3** | 未报有效样本，1 个高相似案例即可定方向 | **成立，已修** | 新增 `n_eff = (Σw)²/Σw²`；`n_eff<5` 强制无方向 |
| **C-P1-1** | `layer_effect` 仍用「康波阶段」标签分组，等于换名字继续写理论值 | **成立，已修** | 改为「层强度三分位」；`layer_strength` 由指标实测；A-AC24 禁止读 phase 标签 |
| **C-P1-2** | 前端类比卡仍按「中位数/胜率」解释强度 | **成立，已修** | 改为 pred + 加权胜率 + n_eff + strength_adjust |
| **C-P1-3** | `strength_adjust` 若再叠加到档位，等于二次调节 | **已加约束** | 只展示，不加减档（§5.4 注） |

**v0.3 判决：PASS**。新增 4 条机器门禁（A-AC21–24）与 2 条 Plan 铁律（R11/R12）。

---

## 8 · 正式评审（终审，含成熟做法对标）

**评审输入**：SPEC v0.3 + [RESEARCH-64](./RESEARCH-64-四周期嵌套的资产影响机制-v0.1.md) + [RESEARCH-64b 成熟做法对标](./RESEARCH-64b-传统周期成熟做法对标-v0.1.md) + 三图

### 8.1 逐图评分

| 图 | P0 | P1 | P2 |
|---|---|---|---|
| 架构链路图 | 无 | 缺 yfinance 断供的整块降级路径（SPEC §九 有） | 调度层未画季度/日更差异 |
| 数据消费图 | 无 | 已补 `h_used/h_calibrated/pred_band80`；仍缺 `allocation_timeline.rev` 字段 | 未标「案例库只含 in_sample」 |
| 前端设计图 | 无 | 已补分散度条；`single_source` 标注未画 | 强度徽标缺「负」的示例 |

### 8.2 图 ↔ SPEC 一致性检查

| 检查项 | 结果 |
|---|---|
| 相似度权重（0.70/0.15/0.10/0.05）三处一致（SPEC §5.2、数据图、前端类比卡） | ✅ |
| 强度由 `pred` 而非 `median`（SPEC §5.3、前端卡、数据图字段） | ✅ |
| `n_eff` 与 `<5` 无方向（SPEC、前端四态、PLAN R11） | ✅ |
| `layer_effect` 用层强度三分位而非阶段标签（SPEC §4.2/4.3、架构图、前端 A3b2） | ✅ |
| 日期单一出口（`cycle_predict` 无日历串）（SPEC §4.3 F1、架构图依赖） | ✅ |
| `h` 标定与 `pred_band80`（SPEC §5.3.1/5.3.2、PLAN V1、数据图） | ✅ |

### 8.3 结论

- **P0：0 项**（v0.1 的 3 条、v0.2 的 2 条、v0.3 的 3 条均已关闭）
- **P1：2 项**（架构图缺 yfinance 断供路径图；数据图缺 `rev` 字段）—— 不阻断，进 Plan 时补
- **P2：3 项** —— 记录

**判决：PASS，允许进入 Plan 并开工 V0。**

三项进入实现前必须成立的机器门禁（已在 SPEC/PLAN 写死）：

| # | 门禁 | 落点 |
|---|---|---|
| G-1 | 相似度多维 ≥0.65、相位仅二值 0.10 | A-AC23 / R11 |
| G-2 | 强度必须 `pred`（核加权），必报 `n_eff`，`<5` 无方向 | A-AC21/22 |
| G-3 | `h` 经 blocked CV 标定，`n_eff` 中位 ∈[4,6] | A-AC25 / PLAN V1 出口 |

**明确不做（评审确认，不再讨论）**：共振→强度调节（违反 SPEC-62 R2/N4）、康波相位→振幅系数（`forbidden: modulator`）、单点日期（样本不足）。

---

## 9. v0.4 复核 + 实测修正（2026-12-21 收口）

### 9.1 剩余项清零

| 原编号 | 项 | 处置 | 状态 |
|---|---|---|---|
| P1-1 | 架构图缺 yfinance 断供整块降级路径 | `DESIGN-64-arch.md` 新增 **§6**（mermaid + D1/D2/D3 三条硬约束） | ✅ 已补 |
| P1-2 | 数据图缺 `allocation_timeline.rev` | `DESIGN-64-data.md` 新增 **§5.1**（`rev`/`supersedes_rev`/`params_version` 绑定） | ✅ 已补 |
| P2-1 | 架构图未画调度层季度/日更差异 | 由 §6 D1「断供不影响 predict/forecast 主链」覆盖执行语义；调度差异下沉 PLAN-64 V6 | ✅ 已解释 |
| P2-2 | 数据图未标「案例库只含 in_sample」 | `DESIGN-64-data.md` 新增 **§5.2**（含 `holdout_leak_check`） | ✅ 已补 |
| P2-3 | 前端缺强度「负」示例与 `single_source` 标注 | `DESIGN-64-frontend.html` 增两行示例 + 标注口径说明；标签平衡 101/101 通过 | ✅ 已补 |

**结论：P0=0 / P1=0 / P2=0。**

### 9.2 v0.4 新增的两处方法论更正（依据 RESEARCH-64c）

| # | 更正 | 落点 |
|---|---|---|
| 1 | 「核加权 + n_eff 是 AnEn 标准做法」为**误述**；AnEn 原始口径是 σ 归一化距离 + top-M **等权** | SPEC-64 §5.3.0 双轨；K3；A-AC27/28 |
| 2 | `pred_band80` 缺两条限定（带宽膨胀、M=8 时 10% 分位抽样误差约 ±50%）；`n_eff<15` 禁用「概率」 | SPEC-64 §5.3.2；A-AC30/31；SPEC-63 §3.4 措辞纪律 |

### 9.3 实跑逼出来的三处设计修正（非文本问题，是事实问题）

| # | 实测事实 | 修正 |
|---|---|---|
| 1 | `quadrant_path()` 的 `switches` 被 `path, since_idx, _` 丢弃，产物**零段落历史**，KM 无源 | 新增 `phase_path[]`（V2 已实现，51 段）；SPEC-63 §3.1 + P-AC20 |
| 2 | `off_sequence_rate = 0.60`——60% 的跳相不走固定循环 | 转移矩阵改 4×4 全矩阵（SPEC-63 §3.5 / PLAN-63 U1） |
| 3 | 板块 ETF 实测 28 年（XLK 7041 行），不是 3 年 | 撤销「ETF 永不可 validated」；改为逐标的按覆盖判定（SPEC-64 §2.2） |

### 9.4 仍未闭合（不属本文档项，转 PLAN）

| # | 项 | 归属 |
|---|---|---|
| 1 | V5 holdout 回测未跑 → 全资产 `tier=experimental` | PLAN-63 V5 |
| 2 | 五维评分 + 核带宽 `h` 标定未实现 → `pred_kernel=null`、`similarity=phase_pool_only` | PLAN-64 V1/V2 |
| 3 | 产能利用率 / 订单序列（CAPUTL/TCU/NEWORDER）库内不存在 | PLAN-64 V0 追加数据源 |
| 4 | V0 回填待云端执行（本地禁写生产库） | PLAN-64 V0 |

**判决：文档侧无剩余项，可提交。**




---

## 10. V1 实施记录与两处规范冲突（2026-12-21）

### 10.1 落地内容

| 项 | 位置 | 状态 |
|---|---|---|
| 五维评分核心（滚动稳健 z → tanh → 维内加权中位数） | `40/scripts/cycle_score_core.py` | ✅ 18 项单测 |
| 相似度（0.70/0.15/0.10/0.05） | 同上 `similarity()` | ✅ |
| 核加权 + 双轨（equal / kernel）+ `n_eff` + `band80` | 同上 `analog_predict()` | ✅ |
| `h` 标定（blocked，`n_eff` 中位数 ∈[4,6]，MAE 最小，兜底 0.35） | 同上 `calibrate_h()` | ✅ |
| 当期五维打分 + 综合分 | `cycle_predict.build_factors_now()` | ✅ 产物 `factors_now` |
| h 标定（真实 in_sample 案例） | `cycle_predict.build_h_calibration()` | ✅ 产物 `h_calibration` |

### 10.2 冲突一：0.5σ 地板与「中档 0.3σ」重叠

SPEC §5.3 同时给出「中档 ≥0.3σ」与「无方向 |pred|<0.5σ」，在 `[0.3σ, 0.5σ)` 冲突。
**取保守解**：0.5σ 地板优先，该区间判「无方向」，理由是不在噪声带给方向。已写入 `strength_grade()` docstring 与单测。

### 10.3 冲突二：`n_eff ∈[4,6]` 在 n=10 的案例库上结构性不可达

实跑：`n_cases=10`，六个候选 h 的 `n_eff_median` 全在 **6.73–8.83**，无一落入 [4,6]，故 `h_calibrated=false`、回退 `h=0.35`。

原因不是标定失败，而是**样本密度不够**：leave-one-out 的 train=9，而相似度被「相位年龄 0.15 + 方向二值 0.10」两项拉平（同相位段年龄恒等），`sim` 分布过窄 → 核权重几乎均匀 → `n_eff≈n`。

**结论**：`variant_selected` 恒为 `equal`，与 SPEC §5.3.0「默认等权、仅 holdout 证优才切 kernel」一致；`[4,6]` 这个带宽约束要等案例库扩到 ≥30 段（多资产、多相位）才有意义。**不调低带宽去凑通过**。

### 10.4 当期实跑结果（2026-12）

```
fund +0.325(cov 1.0) | tech +0.130(cov 1.0) | macro −0.331(cov 1.0)
senti  null(cov 0.0)  | cycle +0.806(phase_angle 36.25°)
composite 0.3447（权重按相位 active_restock 归一化，w_sum=0.85）
```
情绪维为 null 是因为 `fear_greed` / `etf_flow` 不在 `mm_metrics`，`load_series` 取不到；**按 SPEC 不插值**，权重自动重归一化并标 `weights_renormalized=true`。

---

## 11. V2 实施记录：多资产案例库与「核加权结构上不可用」的实测结论（2026-12-21）

### 11.1 落地内容

| 项 | 位置 | 说明 |
|---|---|---|
| `CASE_ASSETS` | `cycle_predict.py` | 6 类资产映射长序列：US_EQ→SPY、US_SEC→XLF、COMM→DCOILWTICO、GOLD→GLD、BOND→IEF、CN_EQ→FXI；CRYPTO/CASH **无 2014 前序列 → null，不顶替** |
| `build_case_library` | 同上 | episode × asset，按「同年同资产」去重（保留 sim 最高），`n_raw` 与 `n_cases` 都报 |
| `build_analog_assets` | 同上 | 逐资产 `pred_equal` / `pred_kernel` / `n_eff` / `w_win` / `band80` / `grade_analog` / `strength_adjust` |
| `calibrate_h_pooled` | 同上 | 按 episode 月份分折；train 取 sim 最高 M=8 |
| `rolling_sigma` | 同上 | 当期 60 期滚动 H 月 log 收益标准差（禁止全样本） |
| `core.calibrate_h(top_m=8)` | `cycle_score_core.py` | 修复：原实现对全部 train 求 n_eff，导致 `n_eff≈n` 恒真 |

### 11.2 云端实跑（2026-12，n_cases=50）

```
lib: n_cases=50  n_raw=56  assets_without_proxy=[CRYPTO, CASH]
h:   0.35  h_calibrated=false  reason=no_candidate_met_n_eff_band  folds=50
n_eff 中位数（h=0.10/0.15/0.20/0.25/0.35/0.50）: 8.0 / 8.0 / 8.0 / 8.0 / 8.0 / 8.0

US_EQ   grade=+1 中      n=8  n_eff=7.85  pred=+6.72%  adj=+1.38pp
US_SEC  grade= 0 无方向  n=8  n_eff=7.85  pred=+4.65%  adj=+1.24pp
COMM    grade=+1 中      n=8  n_eff=7.85  pred=+16.24% adj=−3.15pp
GOLD    grade= 0 无方向  n=7  n_eff=6.70  pred=+5.89%  adj=−3.04pp
BOND    grade= 0 无方向  n=8  n_eff=7.85  pred=−0.53%  adj=−0.28pp
CN_EQ   grade=+1 中      n=7  n_eff=6.70  pred=+13.09% adj=+6.36pp
CRYPTO / CASH           n=0  → null
```

### 11.3 关键结论：`n_eff ∈ [4,6]` 在 M=8 下**结构性不可达**

六个 h 的 `n_eff` 中位数全部等于 8.0（或 6.70，= 样本量本身），说明**核权重已退化为等权**：

- `sim` 的四项里，`相位年龄 0.15`、`基钦方向 0.10`、`时间距离 0.05` 在同一批案例内几乎恒定，方差只来自五维接近度 0.70 中的一小部分；
- 于是 `exp(−(1−sim)/h)` 的输入差异极小，`w_i` 趋同 → `n_eff → n`；
- `M=8` 时 `n_eff` 上界就是 8，永远落不进 `[4,6]`。

**因此不是「标定失败」，而是「核加权在本样本密度下无法与等权区分」。** 产物里 `variant_selected` 恒为 `equal`，与 SPEC §5.3.0「默认等权」一致，`h_used=0.35` 仅作留档。

**不做的两件事**：① 不把带宽改成 `[6,8]` 去凑通过——那等于改判据让结论成立；② 不用「缩小 top_m 到 4」人为制造 n_eff——那会丢掉案例、且与 M=8 的文献口径冲突。

**要真正启用 kernel，必须先让 `sim` 有区分度**：可行方向是把相似度从「恒定项 + 弱变量项」改成「全部由变量项驱动」（例如相位年龄改为按周期比例归一、时间距离改为按完整周期数），这属于 V3 的方法论改动，需重回 SPEC 评审。

### 11.4 这次真正产出的东西

`strength_adjust` 首次有真值（如 CN_EQ `+6.36pp`、COMM `−3.15pp`），它满足 SPEC 对「强度调整」的定义：**本次（按维度相似度加权）− 历史平均（等权）**，不是任何理论系数。

CRYPTO/CASH 记 null 而非用别的东西近似——加密在 2014 前不存在，现金没有「收益」概念，任何填充都会让 `grade_analog` 失真。
