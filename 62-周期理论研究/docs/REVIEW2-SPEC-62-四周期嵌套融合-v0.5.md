# 二轮同行评审 — SPEC-62 四周期嵌套融合 v0.5

> 评审对象：[SPEC-62-四周期嵌套融合-v0.1.md](../SPEC-62-四周期嵌套融合-v0.1.md)（内部版本 v0.5）
> 日期：2026-12-20
> 范围：**只看 v0.4 → v0.5 的改动**（P0/P1/P2 修复本身），以及修复是否引入新问题；不重复首轮已闭环项
> 方法：对每条修复问三句——①原问题真解决了吗？②新写法自己成立吗？③下游（AC / 产物 / 前端）跟上了吗？
> 首轮报告：[REVIEW-SPEC-62-四周期嵌套融合-v0.3.1.md](./REVIEW-SPEC-62-四周期嵌套融合-v0.3.1.md)

---

## 评审摘要

| 结论 | 说明 |
|---|---|
| **不通过（P0 × 2 / P1 × 5 / P2 × 5）** | 首轮 22 条**21 条真闭环、1 条部分**（C4），但 v0.5 自身新增 2 个硬错 |
| 最严重 | `PJ-003` 判据仍写 `direction=down`，而 `direction` 恒 `null` → **又一个死代码**（与首轮 E1 同类，换了个位置复发） |
| 次严重 | `ratio_ambiguous` 语义错位：数据明确**拒绝** 9 口径，却被标成"歧义" |

> 值得说的一句：v0.5 修得比 v0.4 扎实，**首轮 22 条一条都没回潮**。但两个 P0 都是"修 A 处时 B 处还留着旧写法"——问题不在判断，在**同名词跨节不一致**。

---

## 一 · P0

### P0-1（新）`PJ-003` 的判据读 `direction`，而该字段恒 `null` —— 死代码复发

**证据**

§4.6 台账 `PJ-003`：

```json
"judge": { "series": "kitchin.phase + juglar.phase", "data_status": "in_warehouse",
           "rule": "两层 direction=down 且连续 ≥2 个季度" }
```

而 `p1b_theory_cycle.py` 的产物红线是 `direction` **恒为 `null`**（`direction_policy` 明写"本产物不含任何方向量"），v0.4 也已把 `layers[].direction` 改回 `null`（C1 修复）。

**后果**：这是 `PJ-003` 的**唯一自动评分条目**（§4.6 明说"当前只有 PJ-003 可自动评分"），而它判 `direction=down`——该条件永远为假 → **永远 `pending`，永不 hit/miss** → `hit_rate` 永远 `null` → `cap_multiplier` 永远 `tier_C`。

等于说：v0.4 修好了 `PB-COMM-01` 的"veto 恒真死代码"，v0.5 又在**评分脚本**里留了一个"判据恒假死代码"，症状相反、性质相同——**静默不触发，且不报错**。

**修法**（用相位，不用方向）：

```json
"rule": "kitchin.phase ∈ {passive_destock, active_destock} 且 juglar.phase == contraction，连续 ≥2 个季度"
```

`phase` 是 p1b 真实输出字段（R15/R18 已实测 `contraction` / `active_restock`），可执行、可复现。若确实需要"下行"语义，只能读 `phase` 的**相位集合**（§2 四阶段本身就是方向的定义域），**不得**读 `direction` 数值。

**顺带**：N-AC14 应加一条"评分脚本对判据字段做**可达性检查**"：`judge.rule` 引用的字段若在产物中恒为常量（含 `null`），入库即拒绝。这与 N-AC24（veto 不得恒常量）是同一条原则——**首轮只写进了 veto，没写进 judge**。

### P0-2（新）`ratio_ambiguous` 语义错位：把"数据拒绝 9 口径"标成了"歧义"

**证据**

§4.5 定义：`两版结论不同 → ratio_ambiguous = true（只标注，不告警）`。
实测 `r = 8.38 / 52.5 = 0.1596`：

```
按 6：|0.1596/0.1667 − 1| = 0.043  → pass（差 4.3%）
按 9：|0.1596/0.1111 − 1| = 0.436  → violation（差 43.6%，超阈值 0.40）
```

**后果**：`|r/1/9 − 1| = 0.436 > 0.40` 的含义是**数据明确落在 9 口径的拒绝域内**，这不是"两版都有道理"，而是**数据支持 6 口径、拒绝 9 口径**。把它标成 `ratio_ambiguous=true`（歧义），等于把一个有方向的结论降级成"说不清"，浪费了唯一一个真正有判别力的检验。

更糟的是：这个标注在实测下**恒为 true**（r 只要不在 `[0.10, 0.156]` 就会 ambiguous，而 juglar 均长要在 3.5–8.2 年之间才落进去）。恒定标注 = 无信息，与首轮 M2 批的"一层常绿一层常红"是同一种病，只是换成了"永远ambiguous"。

**修法**：`ratio_ambiguous`（布尔）→ `ratio_verdict`（四态枚举）：

| 情形 | `ratio_verdict` | 处置 |
|---|---|---|
| 两版都 pass | `inconclusive` | 数据分不出，只标注 |
| 6 pass / 9 violation | **`supports_6`** | 标注"实测支持 1:3:6:18"，不告警 |
| 6 violation / 9 pass | **`supports_9`** | 标注"实测支持 1:3:9:18"，不告警 |
| 两版都 violation | `both_violation` | **真告警**（识别或口径有问题） |

实测落 `supports_6`。保留布尔 `ratio_ambiguous` 作兼容别名（`= ratio_verdict ∈ {supports_6, supports_9}`）会误导，建议直接删。N-AC11 按四态重写。

---

## 二 · P1

### P1-1 `kondratieff.mean_period = 52.5` 是**人工分期长度**，不是识别值——r 的分母需要交代来源与敏感性

**证据**：§4.5 的 `r` 分子（`juglar` 8.38）是 CF 带通 + Bry-Boschan 实测；分母（`kondratieff` 52.5）来自契约 `phase_table` 的人工分期（并非从数据识别）。产物 `mean_period_years` 把两者并列在同一对象里，看不出这个差别。

**后果**：①读者会以为 52.5 也是算出来的；②若康波分期口径变化（契约里 `disputed=true`，存在 2005–2019 / 2005–2016 两版，萧条期 2019–2030 / 2016–），分母会在 ~47–57 年之间浮动，`r` 随之变 0.147–0.178，`ratio_verdict` 可能在 `supports_6` 与 `inconclusive` 之间翻转——**结论不稳**。

**修法**：①字段改名区分来源 `mean_period_years.data_derived.{juglar,...}` 与 `mean_period_years.prior.{kondratieff}`；②增 `sensitivity: { denominator_range: [47, 57], verdict_stable: true/false }`，把"结论对分期口径是否敏感"显式算出来；③若 `verdict_stable=false`，`ratio_verdict` 降级为 `inconclusive`——**结论不稳时不许给结论**。

### P1-2 `windows[]` 在 §3.2 与 §4.8 **两处定义**，字段集不一致

**证据**：§3.2 的 `windows[]` 只有 `id` / `linked_prediction` / `window` / `method_source` / `score` 五项；§4.8 的 `windows.json#entries[]` 有 `anchor_long` / `anchor_mid` / `asset` / `claim` / `judge` / `inferred_by_us` / `threshold_source` / `status`。同一对象两个 schema，且 §3.2 版**没有** `anchor_long`——恰好违反 §4.8 规则 1"没有长层锚不许入库"。

**后果**：schema 校验要么通过一个残缺对象，要么把 §3.2 示例判失败；实现者会按就近的示例抄。

**修法**：§3.2 的 `windows` 改为 `"windows": "<§4.8 windows.json#entries 原样内嵌，外加派生 score>"`，或写成 `{"$ref": "#/definitions/window_entry"}` 并在 §3.2 末尾给出唯一定义；两处只能有一处写全。

### P1-3 `status` 有**两个来源**（源文件 vs `score.status`），触发条件读哪个未定

**证据**：`windows.json#entries[].status`（预注册初始态 `pending`）与 `score.status`（台账派生态）同名字段并存；`PB-COMM-01.trigger` 写"W-COMM-2029 状态转为 hit"。

**后果**：源文件 `status` 永不更新（E3 已定只读），而 `score.status` 才是活的——剧本若读源文件，**又是一个永不触发的死代码**（与 P0-1 同型）。

**修法**：源文件字段改名 `initial_status`（写入后不可改），触发与展示一律读 `score.status`；并把这条写进 N-AC21。

### P1-4 `pwd` 缺**最小样本要求**：二阶差分 + 10 年滚动 z 需要 ≈11.25 年历史

**证据**：`d_profit = Δ4q(profit_share)` 需 5 个季度；`z10` 需 40 个季度；合计从序列起点起约 **45 个季度 ≈ 11.25 年**才有第一个 `pwd`。SPEC 未写最小样本，也未说不足时 `degraded` 取什么值。

**后果**：`CP` 为季频 1947→，首个 `pwd` 约 1958；但若某序列起点更晚（如 `AHETPI` 1964→），首个值约 1975——**区间起点随输入变化而变**，而 N-AC16 要求"逐季复现"，没有起点约定就无法对齐。

**修法**：显式写 `min_obs = 45` 季度，不足 → `degraded="pwd_insufficient_history"`（与 `pwd_data_missing` 分开，两者语义不同：一个是"没数据"，一个是"数据不够长"）；产物输出 `n_window` 与 `first_valid_as_of`。

### P1-5 `W-COMM-2029` 的 `anchor_mid` 指向 `commodity_capex`，**不在四层之内**

**证据**：`"anchor_mid": { "cycle": "commodity_capex", "note": "2011 起的产能熊市于 2030 见底" }`。契约 `cycles` 只有 `kondratieff` / `kuznets` / `juglar` / `kitchin` / `halving`。

**后果**：§4.8 规则 1 要求 `anchor_mid` 必填且来自中周期，但 `commodity_capex` 不是契约条目、无 `phase` 字段、无产物来源 → 该字段无法被 schema 校验，也无法被 p1b 自动填充；而它恰恰是这个窗口唯一的"中周期锚"。

**修法**：二选一——①改用契约内条目（`juglar` 的产能/设备投资相位最接近）并在 `note` 说明"商品产能周期以朱格拉设备投资为代理"；②把 `commodity_capex` 降级为 `anchor_note`（自由文本，不参与规则 1 的必填校验），并在 `method_source` 标 `本仓推断`。推荐 ①，因为②会让"锚"退化成注释。

---

## 三 · P2

| # | 问题 | 修法 |
|---|---|---|
| P2-1 | §4.1 `phase_half` 用 `pos < 0.5` 分界，隐含**对称**假设；三线模板若引入 `asymmetry_prior`（r），峰在 `r/(1+r)`，分界应随之 | 加一句"若契约引入 `asymmetry_prior`，分界改为 `r/(1+r)`，当前 r=1.0 故等价" |
| P2-2 | `z10` 用在**二阶差分**上：`d_wage` 是"增速的同比变化"，噪声显著高于水平量，10 年（40 点）窗口的 sd 不稳 | 或延长至 20 年（80 点）并对两侧用**同一窗口**；或保留 10 年但输出 `z_sd` 便于人工判断稳定性 |
| P2-3 | `selfcheck` 阈值 0.30 与实测 `kuznets dev = 0.280` 只差 0.02——**贴边**，任何一次数据修订就会翻红 | 阈值放到 0.35，或在产物里标 `margin: 0.020` 并规定"margin < 0.05 时标 `near_threshold`，不作为告警" |
| P2-4 | N-AC12 只要求白名单含 `nesting_view`，但 §4.7/N6 还要加 `observables` | N-AC12 改为"白名单含 `nesting_view` 与 `observables`"，与 N6 对齐 |

---

## 四 · 首轮 22 条闭环复核（逐条）

| 首轮编号 | 是否闭环 | 复核方式 |
|---|---|---|
| C1 `direction` 红线 | ✅ | grep `"up"/"down"` 于 `layers[]` 为 0；`direction: null` 保留 |
| C2 `±6 月` 来源 | ✅ | §4.8 有来源声明 + `method_source` 三字段 + 规则 6 |
| E1 veto 恒常量 | ✅（但同类错误在 judge 复发 → P0-1） | `veto` 已换可变量 |
| E2 `cap` 冲突 | ✅ | `cap` 恒 5 + 封口清单表 |
| M1 算例矛盾 | ✅（但判据被 M2 整体替换） | `r=0.1596` 复算一致 |
| M2 判据退化 | ✅ | 均长比与跨度无关；selfcheck 三层 0.008–0.280 |
| M3 量纲 | ✅（残留噪声问题 → P2-2） | 两侧 `Δ4q` |
| M4 绝对值 | ✅ | `warning` / `inverse` 拆分 |
| M5 几何量声明 | ✅ | `metric_kind` / `threshold_source` |
| M6 汇总分 | ✅ | `score`/总标签已删，N-AC3 反向断言 |
| M7 主导层依据 | ✅ | 表述已改 |
| E3 单一评分源 | ✅（残留 status 双源 → P1-3） | 台账唯一写入 |
| E4 fail-open | ✅ | N-AC28 |
| E5 schema 字段 | ✅（残留 windows 双定义 → P1-2） | N-AC18 改 `window.from` |
| E6 月→季 | ✅ | 季内三月均值 |
| E7 时序 | ✅ | `to=2030-12` + N-AC26 |
| E8 上限指代 | ✅ | 两个独立字段 |
| E9 参数封口 | ✅ | 封口清单表 |
| C3 方向措辞 | ✅ | `tier_note` 改"文献口径…未验证" |
| C4 康波绕 λ=0 | ⚠ **部分** | §4.9 仍汇总全部 `in_warehouse` 条目；`PJ-002` 是康波判断，未见 `exclude_from_hit_rate` 落地 |
| C5 命名 | ✅ | 全文改「利润–工资背离度（自建代理）」 |
| C6 分母/用词 | ✅ | 全球 2% / 中国 6.4% 分标 |

**唯一未闭环：C4**（康波相关条目仍可能进 `hit_rate`）。当前因 `PJ-002` 是 `manual_evidence` 而侥幸不影响（`manual` 不入 `hit_rate`），属**未爆的雷**：一旦 `PJ-002` 补采成 `in_warehouse`，康波判断就会通过 `cap_multiplier` 影响配置。建议补 `source_cycle` 字段 + 过滤规则，或至少在 §4.9 写明"`PJ-002` 永久排除"。

---

## 五 · 修复清单

### P0（2 条，进 N1 前必修）

1. `PJ-003.judge.rule` 把 `direction=down` 改为 `phase ∈ {…}`；N-AC14 增"判据字段可达性检查"（引用的字段不得恒常量/恒 `null`）。
2. `ratio_ambiguous` → `ratio_verdict` 四态（`inconclusive` / `supports_6` / `supports_9` / `both_violation`），N-AC11 按四态重写。

### P1（5 条，N1 同期）

3. `mean_period_years` 拆分数据派生 / 先验来源 + `sensitivity.verdict_stable`（不稳则降 `inconclusive`）。
4. `windows[]` 只留一处完整定义（§4.8），§3.2 引 `$ref`。
5. `status` → `initial_status`（源文件）+ `score.status`（派生），触发只读后者。
6. `pwd` 增 `min_obs=45` 与 `degraded="pwd_insufficient_history"`、`n_window`、`first_valid_as_of`。
7. `W-COMM-2029.anchor_mid` 改用契约内 `juglar`（注明商品产能周期以设备投资为代理）。

### P2（7 条，随 v0.7 一并）

8. §4.1 补 `asymmetry_prior` 前瞻说明；9. `z10` 窗口与 `z_sd`；10. `selfcheck` 阈值或 `near_threshold`；11. N-AC12 加 `observables`；12. **补 C4**（`source_cycle` 过滤 / `PJ-002` 永久排除）。

---

## 六 · 结论

**不通过（P0 × 2）。** 但两轮加起来看，**方案本身已经稳定**：首轮 22 条无回潮，说明结构站得住；本轮两个 P0 都是"同名词跨节不一致"——`direction` 在 §4.1 改成了 `phase_half`，但 §4.6 的 judge 里还在用；`ratio_ambiguous` 的定义在 §4.5 改了含义，但命名还叫"歧义"。**判断没错，传播没做完。**

给 v0.6 的最小改动：P0-1 改一行 JSON + 一条 AC；P0-2 换一个字段名 + 四态枚举 + 重写 N-AC11。改完即可进 N1。

> 一条流程建议：以后凡"改名"（`direction`→`phase_half`、`ratio_ambiguous`→`ratio_verdict`）必须同批 `grep` 全仓旧名，把命中逐条处置——这两处 P0 都是靠 `grep direction` / `grep ambiguous` 一眼可见的，成本不到一分钟。

---

## 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.1 | 2026-12-20 | 二轮：P0×2（PJ-003 判据读恒 null 字段 / `ratio_ambiguous` 语义错位）、P1×5、P2×5；首轮 22 条逐条复核，21 闭环、C4 部分未闭环 |
