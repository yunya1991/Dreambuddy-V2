# SPEC：周期定位与窗口引擎（Cycle Forecast Engine）v0.2

> 状态：**draft v0.2**（按首轮评审 P0×6 / P1×11 全修；评审、Plan、实现仍未开始）
> 日期：2026-12-21　**定义/契约**：62-周期理论研究　**实现**：40-周期神经网络系统　**展示**：3.1-FRONTEND　**消费**：见 §5
> 首轮评审：[REVIEW-SPEC-62-周期预测引擎-v0.1](./docs/REVIEW-SPEC-62-周期预测引擎-v0.1.md)（P0×6 / P1×11 / P2×8）
> 复审：[REVIEW2-SPEC-62-周期预测引擎-v0.2](./docs/REVIEW2-SPEC-62-周期预测引擎-v0.2.md)（P0 6/6、P1 11/11 关闭；允许进入 Plan，附 C1–C4）
> 本轮用户决策（2026-12-21）：① **新增季度 systemd timer** 生成产物；② **窗口 SOT 归引擎**（旧前端算术降为兼容层）；③ **P0+P1 全修后再复审**
> 上游证据：[DISTILL-涛动周期论-v1](./docs/DISTILL-涛动周期论-v1.md)（综述层，C）、[DISTILL-v2](../63-金融书籍蒸馏/books/theory-of-tide/DISTILL-v2.md)（研报证据层，C）
> 上游口径：[theory_contract.v1.json](./theory_contract.v1.json)（v0.7.0）、[SPEC-62-四周期嵌套融合-v0.1](./SPEC-62-四周期嵌套融合-v0.1.md)（v0.7）、[SPEC-62-周期资产配置表-v0.1](./SPEC-62-周期资产配置表-v0.1.md)（v0.1.2）、[SPEC-KONDRATIEFF-CONSTRAINT-v0.1](../40-周期神经网络系统/docs/SPEC-KONDRATIEFF-CONSTRAINT-v0.1.md)（v0.1，draft）
> 用户目标（原话）：「把周金涛的所有理论逻辑，整理抽象成一个周期预测引擎，结合四周期嵌套 + 美林时钟等，给出时间窗口、对应资产、以及资产配比，从而输出，后期可以供下游适用」
> 一句话：**把理论拆成 14 条可审计规则，装配成 7 层引擎；引擎只组装既有产物，唯一新增计算是「窗口归一化」；产物 `cycle_forecast.v1` 以只读契约供下游。**

---

## 〇 · 能力边界（先说不做什么，再说做什么）

| 能力 | 本引擎 | 现状依据 | 说明 |
|---|---|---|---|
| 四周期相位定位 | ✅ 具备 | `theory_cycle.json#cycles` | 康波人工分期、其余三层带通/库存识别 |
| 四层嵌套关系 | ✅ 具备 | `theory_cycle.json#nesting`（比例校验；`nesting_view` 兼容） | 比例一致性校验；不含方向与统计相关 |
| 美林时钟（基线） | ✅ 具备（代理） | `runtime/merrill_dual_run_*.json` | `indpro_cpi_proxy`，`proxy=true` |
| 周金涛「改造美林」 | ❌ **未复原** | DISTILL §三 #4 未解 | 原书规则缺失，**禁止臆造**；引擎只做「基线象限 + 康波档位标签」 |
| 时间窗口（日历/持续期） | ⚠️ 部分 | 康波 phase_table、三层 `projection.window` | 只给「典型窗口」，**不是拐点预测** |
| 时间窗口（预注册+到期评分） | ❌ 未实现（0 条） | `windows.json`/`predictions_ledger` 未落地（N5/N7） | 产物显式给 `preregistered_window="not_implemented"` |
| 精确拐点日期 / 价格目标 | ❌ 永久拒绝 | 契约 `forbidden` + DISTILL §五.3 | 任何 `point_date`/`next_turn`/`target_price` 一律视为缺陷 |
| 资产映射 | ⚠️ 部分 | 契约 `asset_mapping` 5 条；8 类缺房地产、美元 | 缺口显式登记，不补造 |
| 资产配比 | ✅ 具备（有界参考） | `allocation_plan.json`（SAA+有界 TAA） | 引擎**只读透传**，不重算 |
| 方向票 / 交易指令 | ❌ 永久禁止 | 契约红线 + 用户硬约束 | 下游 23/11 禁止消费 |

> **命名与实质的差距**：产品名可叫「周期预测引擎」，但产物内必须同时出现 `capability.point_turn="unavailable"` 与 `not_a_forecast=true`。名称不构成能力声明。

---

## 一 · 理论抽象：周金涛逻辑 → 14 条规则

> **覆盖声明（v0.2 收紧）**：本表是**本轮覆盖清单**，不是「原书全部命题」的完备性证明。覆盖对象 = `DISTILL v1/v2` 中可提取且能落到工程层的主张；原书正文未取得（证据上限 C），原书独有的三项（改造美林规则、地产判定方法、作者局限声明）单列为 `unresolved`，不得用推断填充。

| ID | 理论主张（转述） | 证据锚 | 工程状态 | 落层 | 工程化方式 | 禁止用法 |
|---|---|---|---|---|---|---|
| R01 | 四周期嵌套 1 康波 : 3 地产 : 6 中周期 : 18 库存 | tot-002 / U1 | `computable` | L2 | 均长比 + 层内自洽校验 | 不得由比例反推相位或时长 |
| R02 | 大周期制约次一级周期的「高度与表现形态」 | tot-001 / U1 | `display_only` | L2 | 定性档位 `tier` + 固定文案 | 不得转成 multiplier / cap_pct / 振幅系数 |
| R03 | 康波四阶段资产偏好：回升→新技术股权；繁荣→风险资产；衰退→商品；萧条→现金/债券 | DISTILL §三；tot-004/006 | `display_only` | L5 | `asset_map` 文献主张 + 证据 C | 不进 λ、不进 target、不产方向票 |
| R04 | 「每一次萧条都是滞胀的展开，滞胀之后是消灭通胀」 | DISTILL §三 | `rejected` | — | 仅叙事 | 不得作为规则或状态机 |
| R05 | 改造美林时钟：以增长×通胀四象限叠加康波/中周期约束 | DISTILL §三 #4 **未解** | `unresolved` | L3 | 基线象限 + 相位标签 | 禁止臆造改造规则、权重、阈值 |
| R06 | 拐点判据 = 商品价格低点 × 库存周期开启 × 政策与流动性 | DISTILL §四.3 | `rejected` | —（surrogate: L4 预注册） | 只允许人工预注册窗口 + 到期评分 | 不得自动判拐点、不得输出具体日期 |
| R07 | 历史类比法（逐品种比对过去 50 年） | DISTILL §四.2 | `rejected` | — | 不入引擎 | 类比对象选择本身主观 |
| R08 | 康波中的房地产周期（库兹涅茨）定位 | tot-012 / DISTILL §二 | `partial` | L1/L5 | HOUST 带通求相位；资产映射缺 | 不得用房价分项冒充；无 REITs 类不得造 |
| R09 | 黄金三层逻辑：长期信用对冲 → 中期产能周期 → 短期风险偏好 | tot-009/010/011 | `display_only` | L5 | 文本 claim + 证据 C | 不得转成黄金择时或目标价 |
| R10 | 美元破百的全球影响 | DISTILL §一（章名） | `display_only` | L5 | 无美元大类 → 登记 gap | 不得造 DXY 权重或币种方向 |
| R11 | 精确到年的拐点预言（2018/2019/2030） | DISTILL §五.3 | `rejected` | — | 仅入人工预注册台账 | 不得作规则、不得作回测标签 |
| R12 | 「人生三次机会」2008/2019/2030（另有 1999/2009/2019 版） | tot-013 / S19 | `rejected` | — | 仅叙事，两版并存 | 不得作规则 |
| R13 | 库存四阶段（主动/被动 × 补/去库） | tot-007/008 | `shadow_only` | L1 | 仅 `shadow_record_only` 相位标签 | 禁止 modulator / phase_prior / 计权 |
| R14 | 主导层随观察窗口变化（1y 基钦 / 3y 朱格拉 / 10y 库兹涅茨 / 30y 康波） | RESEARCH-62-四周期嵌套 | `computable` | L2 | `dominance_by_horizon` 四档 | 不得输出单一主导层 |

**状态枚举（6 值，机器可读）**：`computable | partial | shadow_only | display_only | unresolved | rejected`。
**统计**：computable 2（R01/R14）· shadow_only 1（R13）· partial 1（R08）· display_only 4（R02/R03/R09/R10）· unresolved 1（R05）· rejected 5（R04/R06/R07/R11/R12）。合计 14。
**落层规则**：`rejected` 的 `landing_layer` 必须为 `null`；允许 `surrogate`（如 R06 → `L4.preregistered`），但 surrogate **不是**计权或预测路径。

**SSoT 落盘**：`62/config/cycle_engine_rules.v1.json`（E0 交付），字段 `id / statement / source_ref / evidence_level / engineering_status / landing_layer / surrogate / forbidden_uses / note`。引擎产物只引用 `rule_set_version` 与规则分组，**不在代码里隐式承载理论**。

---

## 二 · 引擎分层与数据流

```
L0 理论规则层        62/config/cycle_engine_rules.v1.json（SSoT，版本化，人工签署）
        ↓ 只读（所有层的准入依据）
L1 周期相位层        40/theory_cycle.json#cycles（康波/库兹涅茨/朱格拉/基钦 + halving 分支）
        ↓ 只读
L2 嵌套关联层        40/theory_cycle.json#nesting（比例校验；存在 nesting_view 时兼容透传）
        ↓ 只读
L3 时钟层            40/runtime/merrill_dual_run_*.json（象限）+ L2 constraint.tier（相位标签）
        ↓ 归一化（唯一新增计算）
L4 窗口层            62 契约 phase_table + 三层 projection.window + 预注册 windows.json（可缺）
        ↓ 只读
L5 资产映射层        theory_contract#asset_mapping + alloc_params.matrix 行名称（display_only）
        ↓ 只读
L6 配比层            40/allocation_plan.json（SAA / TAA / target / constraints / band / turnover）
        ↓ 组装
L7 输出契约层        40/cycle_forecast.json（schema=cycle_forecast.v1）→ /api/cycle/forecast
```

**装配原则（硬约束）**

1. **不重算**：L1–L3、L5–L6 全部读既有产物；引擎内不存在第二套相位识别、第二套 λ、第二套 clamp。
2. **唯一新增计算 = L4 归一化**：把四种窗口来源统一成同一 schema，并打质量/状态标签；不做插值、不做外推、不拟合。
3. **缺输入不补造**：任一上游缺失 → 对应块 `degraded`，其余块照常输出，进程 `exit 0`。
4. **窗口 SOT 唯一**：`cycle_forecast.windows` 是窗口唯一事实源；前端旧 `cycle-window.ts` 降为布局适配器，不再从 `projection.window` 做日期算术。
5. **调度唯一**：新增 `dreambuddy-cycle-forecast.timer`（季度）一个定时任务，不新增其他 timer/service。

---

## 三 · 各层规格

### 3.1 L1 周期相位层

**输入**：`40/theory_cycle.json`（`cycles.kondratieff / kuznets / juglar / kitchin` + `halving`）。

**输出**（每个周期一条）：

```json
{ "cycle": "kitchin", "phase": "active_restock", "phase_since": "2024-09",
  "as_of_period": "2026-10", "data_lag_months": 2,
  "method": "inventory_sales_ratio_4phase_us", "mode": "shadow_record_only",
  "confidence": "medium", "evidence_level": "B",
  "counts_weight": false, "direction": null, "source": "theory_cycle.json" }
```

规则：

- `direction` **必须为 `null`**（透传，不新增）；引擎不得出现 `"up"/"down"/"long"/"short"`。
- `counts_weight` 由上游决定：康波恒 `false`；基钦当前 `false`（shadow）；引擎不得改写。
- **逐层 `as_of_period` 与 `data_lag_months` 必须透传**（v0.2 修 P1-2）：顶层 `data_cutoff` 只是最旧输入，不代表每一层都更新到当月。
- 上游 `degraded` 非空 → 该条 `phase=null` 且块内 `degraded` 记录原因，**不沿用上一次相位**。
- `halving` 作为 `kitchin.branch` 并列输出，`counts_weight=false`，只给时间窗（见 L4）。

### 3.2 L2 嵌套关联层

**输入**：`theory_cycle.json#nesting`（当前为 `ratio / implied_cycle_years / violations / consistent / note`）；若上游提供 `nesting_view`（`layers / pairs / constraint`）则优先透传。

**输出**：当前产物原样透传 `ratio / implied_cycle_years / violations / consistent / note`，并派生 `constraint_tier`（无 `nesting_view` 时为 `null`）、`ratio_verdict`（`consistent | violated | inconclusive`）与 `dominance_by_horizon`（R14 四档）。**不做二次计算、不重排 pairs、不重算 ratio**。

- `constraint.tier` 是 L3 时钟层的输入之一；`constraint.evidence_level="C"` 必须随产物。
- `nesting_view` 缺失 → `nesting.status="unavailable"`，L3 的相位标签退化为 `tier=null`，不阻断。

### 3.3 L3 时钟层（含「改造美林」的诚实边界）

**输入**：最新 `runtime/merrill_dual_run_*.json` + `nesting_view.constraint`。

**输出**：

```json
"clock": {
  "merrill": { "quadrant": "stagflation", "method": "indpro_cpi_proxy", "proxy": true,
               "dual_run_agree": false, "as_of": "2026-12-13" },
  "phase_tag": { "tier": "strong", "source_cycle": "kondratieff", "source_phase": "depression",
                 "effect": "tag_only" },
  "modified_merrill": {
    "status": "unresolved",
    "implemented_as": "baseline_quadrant_plus_phase_tag",
    "reason": "DISTILL §三 #4：改造规则未取得原书；不得臆造",
    "missing_evidence": "改造美林时钟专章正文"
  }
}
```

规则：

- **象限来自基线美林**（增长/通胀四象限，代理口径），不因康波相位改判象限。
- 康波只作为**标签**（`phase_tag.effect="tag_only"`），不产生系数；若 `SPEC-KONDRATIEFF-CONSTRAINT` 落地，约束结果在 L6 的 `allocation.kondratieff_constraint` 中体现，**仍不改象限**。
- `modified_merrill.status` 在当前证据下**只能是 `unresolved`**；升级必须先完成原书核对并新开 `cycle_forecast.v2`。
- `capability` 必须单列 `modified_merrill="unavailable"`，不得用 `clock="available_proxy"` 掩盖。

### 3.4 L4 窗口层（四类窗口，禁止点预测）

**SOT 声明（v0.2 新增）**：本层产物 `cycle_forecast.windows` 是窗口的**唯一事实源**。现有 `3.1-FRONTEND/src/lib/cycle-window.ts` 从 `theory_cycle.projection.window` + 契约 `phase_table` 做日期算术，E2 期必须改为「只消费本产物窗口 + 纯布局裁剪」；E-AC15 断言前端不再读 `projection.window`。

**四种窗口来源**

| kind | 来源 | 语义 | 是否"未来日期" | 证据 |
|---|---|---|---|---|
| `phase_calendar` | 契约 `phase_table` | 当前相位的文献起止区间（如萧条 2019–2030） | 区间来自文献分期；月粒度为本仓换算 | C |
| `duration_window` | p1b `projection.window` | 以最近转折点为锚 + 历史均长/2 ± 均长/4 的**典型持续期** | 本仓基于历史的统计窗口，非拐点预言 | B（方法）/ C（窗口） |
| `historical_cluster` | 契约 `halving.methods` | 3 轮样本的时间聚类（减半后 500–560 天等） | 只作背景带，禁止外推 | C || `preregistered` | `40/config/windows.json` | 人工预注册、可到期评分的窗口 | 允许，但必须挂判据与台账 | C（人工） |

**统一 entry schema（唯一定义处）**

```json
{
  "id": "W-KD-PHASE-05",
  "kind": "phase_calendar",
  "cycle": "kondratieff",
  "phase": "depression",
  "from": "2019-01",
  "to": "2030-12",
  "unit": "month",
  "granularity": "year_to_month",
  "horizon_months": 143,
  "months_remaining": 48,
  "asset_classes": ["CASH", "BOND", "GOLD"],
  "asset_class_origin": "本仓映射",
  "basis": "contract.phase_table(kd.v1)",
  "method_source": "原文",
  "citation": "theory_contract.v1.json#/cycles/kondratieff/phase_table",
  "inferred_by_us": false,
  "evidence_level": "C",
  "confidence": "low",
  "disputed": true,
  "counts_weight": false,
  "window_quality": "calendar_only",
  "status": "open",
  "judge": null,
  "note": "文献分期区间，非本仓预测；月起止为本仓按年换算（原文仅到年）；两版分期并存，禁止据此断言单一权威拐点"
}
```

**字段定义**

- `horizon_months` = 窗口总月数（`to` 与 `from` 的月差，即 `to−from`）；`months_remaining` = 相对产物 `as_of_month` 的剩余月数（已结束为 0；未开始时为 `to−as_of`，含等待期）。
- `granularity ∈ {year, year_to_month, month, day}`；`year_to_month` 表示原文只到年、月起止为本仓换算。
- `window_quality ∈ {calendar_only, duration_frequency, historical_cluster, preregistered}`（来源质量，不含评分）。
- `status ∈ {scheduled, open, expired, pending, hit, miss, not_scored}`（v0.2 修 P1-1；v0.3 前置补 `scheduled`）：`scheduled` 未到 `from`、`open` 当期在窗口内、`expired` 已过 `to`、`pending/hit/miss` 仅预注册窗口、`not_scored` 非预注册且未评分。

**硬规则**

1. **禁止键**：产物任何层级不得出现 `point_date` / `next_turn` / `target_price` / `expected_return`。
2. **每条窗口必须有** `kind / basis / method_source / inferred_by_us / evidence_level / counts_weight=false / window_quality / status / asset_class_origin`；`method_source="原文"` 必须带 `citation`，否则只能写 `"本仓推断"`。
3. **`asset_classes` 只能取 8 类枚举**；无文献映射时给 `[]` 并写 `note`，**不得硬凑**；类归属一律 `asset_class_origin="本仓映射"`（契约只给 claim，不给类）。
4. **`duration_window` 不得标注为"预测拐点"**：`note` 固定为「历史均长/2 ± 均长/4 的典型持续期，非拐点预言」。
5. **`preregistered` 缺失时**输出 `"preregistered_available": false`，不生成占位条目。
6. **窗口不进入 L6**：`asset_alloc.py` 不得读取 `cycle_forecast.json`（双向隔离断言）。
7. **`historical_cluster` 用日偏移表达（v0.3 前置修正）**：减半窗口是「减半后 N 天」而非日历月，`from/to=null`、`unit="day_offset"`、`offset_days:[min,max]`；不得把日偏移硬换算成月份。此时 `horizon_months`/`months_remaining` 为 `null`。

**当前实况（2026-12）**

| 层 | kind | 窗口 | 状态 | 备注 |
|---|---|---|---|---|
| 康波 | `phase_calendar` | 2019-01 → 2030-12 | open | `disputed=true`；月起止为本仓换算 |
| 库兹涅茨 | `duration_window` | 2025-05 → 2033-06 | open | 锚 2021-05，均长 16.08 年；起点已过 |
| 朱格拉 | `duration_window` | 2026-11 → 2031-01 | open | 锚 2024-10，均长 8.38 年 |
| 基钦 | `duration_window` | 2028-03 → 2031-01 | scheduled | 锚 2026-10，shadow |
| 减半 | `historical_cluster` | 顶部窗 369–548 天；底部窗 782–930 天（减半后） | not_scored | 样本 3 轮，只作背景 |
| 预注册 | `preregistered` | —（0 条） | not_scored | N5/N7 未落地 |

### 3.5 L5 资产映射层

**输入**：契约 `asset_mapping`（5 条）+ `alloc_params.matrix.rows[].name`（行名称，仅文案）。

**输出**：

```json
{ "cycle": "kondratieff", "phase": "depression", "asset": "CASH", "label": "现金/稳定币",
  "claim": "现金/债券占优",
  "claim_origin": "原文",
  "class_mapping_origin": "本仓映射",
  "evidence_level": "C", "apply_scope": "display_only",
  "source_ref": "theory_contract.v1.json#/asset_mapping/3",
  "note": "契约只给 claim，不给 8 类归属；类归属为本仓映射" }
```

规则：

- **两个来源必须分开（v0.2 修 P0-3）**：`claim_origin` 描述 claim 文本来源（`原文` / `本仓推断`）；`class_mapping_origin` 描述 claim → 8 类的归属，**恒为 `本仓映射`**，不得写"原文"。
- `apply_scope` 恒 `display_only`；**不得**出现权重、建议仓位、买入/卖出措辞。
- **缺口登记（6 条，含预注册未实现）**：房地产（无 REITs 类）、美元（无 DXY 类）、中国商品（无对应类）、人民币资产（无对应类）、改造美林规则（未复原）、预注册窗口（未实现）。
- 资产映射与 L6 的 `deltas` **不互相推导**：映射是文献主张，配比是规则化偏离；两者并列展示，禁止拼成"因为看多所以加仓"的因果链。

### 3.6 L6 配比层

**输入**：`40/allocation_plan.json`（唯一配比来源）。

**输出**：原值**完整透传**（v0.2 修 P2-1）`saa / target / deltas / taa_raw / taa_neutral / constraints`（含 `iterations / clamped / clamped_rel / scale_factor / hard_clipped`）/ `band / turnover / degradation_schedule / prior_level / literature_evidence / saa_version / params_version / run_hash / idempotency_key`；追加 `as_of_quarter` 与 `source_generated_at`。

规则：

- **逐字段相等**：`target[c]` 与 `allocation_plan.json` 差值必须 `≤1e-9`（E-AC4）。
- **约束层命名对齐（v0.2 修 P1-7）**：直接沿用 `SPEC-KONDRATIEFF-CONSTRAINT` 的 `kondratieff_constraint` 字段名；未实现时 `"kondratieff_constraint": null`、`"kondratieff_constraint_status": "not_implemented"`，不得用 L2 的 `tier` 冒充。
- 配比缺失/过期 → `allocation.status="unavailable|stale"`，其余块照常；前端灰显，不补造历史值。
- 引擎**不产出** `suggested_action` / `rebalance_order` / `trade_list`。

---

## 四 · 输出契约 `cycle_forecast.v1`

**挂载**：`40-周期神经网络系统/cycle_forecast.json`（原子写），schema：`62/schemas/cycle_forecast.v1.schema.json`。

```json
{
  "schema": "cycle_forecast.v1",
  "engine_version": "cycle_forecast.v1.0",
  "rule_set_version": "jwz_rules.v1",
  "generated_at": "2026-12-21T02:10:00+00:00",
  "as_of_quarter": "2026-Q4",
  "as_of_month": "2026-12",
  "data_cutoff": "2026-10",
  "status": "ok",
  "not_a_forecast": true,
  "degraded": [],
  "stale_inputs": [],
  "stale_reasons": [],

  "capability": {
    "phase_position": "available",
    "nesting": "available",
    "clock": "available_proxy",
    "modified_merrill": "unavailable",
    "window": "partial",
    "preregistered_window": "not_implemented",
    "point_turn": "unavailable",
    "asset_map": "partial",
    "allocation": "available",
    "direction_vote": "forbidden"
  },

  "phases": [
    { "cycle": "kondratieff", "phase": "depression", "phase_from": "2019", "phase_to": "2030",
      "as_of_period": null, "data_lag_months": null,
      "mode": "background_label", "confidence": "background_only", "disputed": true,
      "evidence_level": "C", "counts_weight": false, "direction": null },
    { "cycle": "kuznets", "phase": "contraction", "turning_point": "2021-05",
      "as_of_period": "2026-11", "data_lag_months": null,
      "mode": "phase_prior", "confidence": "medium", "evidence_level": "B",
      "counts_weight": false, "direction": null },
    { "cycle": "juglar", "phase": "contraction", "turning_point": "2024-10",
      "as_of_period": "2026-12", "data_lag_months": null,
      "mode": "phase_prior", "confidence": "medium", "evidence_level": "B",
      "counts_weight": false, "direction": null },
    { "cycle": "kitchin", "phase": "active_restock", "phase_since": "2024-09",
      "as_of_period": "2026-10", "data_lag_months": 2,
      "mode": "shadow_record_only", "confidence": "medium", "evidence_level": "B",
      "counts_weight": false, "direction": null }
  ],

  "nesting": { "schema": "nesting_summary.v1", "ratio": "1:3:6:18",
               "consistent": false, "constraint_tier": null,
               "ratio_verdict": "violated",
               "dominance_by_horizon": { "1y": "kitchin", "3y": "juglar", "10y": "kuznets", "30y": "kondratieff" } },

  "clock": {
    "merrill": { "quadrant": "stagflation", "method": "indpro_cpi_proxy", "proxy": true, "dual_run_agree": false },
    "phase_tag": { "tier": null, "source_cycle": "kondratieff", "source_phase": "depression", "effect": "tag_only" },
    "modified_merrill": { "status": "unresolved", "implemented_as": "baseline_quadrant_plus_phase_tag",
                          "reason": "改造规则未取得原书，禁止臆造" }
  },

  "windows": [
    { "id": "W-KD-PHASE-05", "kind": "phase_calendar", "cycle": "kondratieff", "phase": "depression",
      "from": "2019-01", "to": "2030-12", "unit": "month", "granularity": "year_to_month",
      "horizon_months": 143, "months_remaining": 48,
      "asset_classes": ["CASH", "BOND", "GOLD"], "asset_class_origin": "本仓映射",
      "basis": "contract.phase_table(kd.v1)", "method_source": "原文", "inferred_by_us": false,
      "evidence_level": "C", "confidence": "low", "disputed": true, "counts_weight": false,
      "window_quality": "calendar_only", "status": "open", "judge": null }
  ],
  "preregistered_available": false,

  "asset_map": [
    { "cycle": "kondratieff", "phase": "depression", "asset": "CASH", "label": "现金/稳定币",
      "claim": "现金/债券占优", "claim_origin": "原文", "class_mapping_origin": "本仓映射",
      "evidence_level": "C", "apply_scope": "display_only",
      "source_ref": "theory_contract.v1.json#/asset_mapping/3" }
  ],
  "gaps": [
    { "item": "房地产（REITs）", "status": "class_missing", "impact": "库兹涅茨层无法映射到可配资产" },
    { "item": "美元指数（DXY）", "status": "class_missing", "impact": "R10 仅能叙事" },
    { "item": "中国商品", "status": "class_missing", "impact": "无对应资产类，不映射" },
    { "item": "人民币资产", "status": "class_missing", "impact": "无对应资产类，不映射" },
    { "item": "改造美林时钟规则", "status": "evidence_missing", "impact": "clock.modified_merrill 恒 unresolved" },
    { "item": "预注册窗口", "status": "not_implemented", "impact": "无到期评分，window_quality 最高只到 duration_frequency" }
  ],

  "allocation": {
    "status": "available",
    "as_of_quarter": "2026-Q4",
    "saa_version": "saa.v2",
    "params_version": "alloc_params.v2",
    "saa": { "CASH": 17.0, "CRYPTO": 12.0, "GOLD": 12.0, "US_EQ": 20.0, "US_SEC": 21.0, "CN_EQ": 9.0, "BOND": 5.0, "COMM": 4.0 },
    "target": { "CASH": 18.29625, "CRYPTO": 10.97625, "GOLD": 13.71625, "US_EQ": 18.50625, "US_SEC": 19.50625, "CN_EQ": 8.49625, "BOND": 4.88625, "COMM": 5.61625 },
    "deltas": { "CASH": 1.29625, "CRYPTO": -1.02375, "GOLD": 1.71625, "US_EQ": -1.49375, "US_SEC": -1.49375, "CN_EQ": -0.50375, "BOND": -0.11375, "COMM": 1.61625 },
    "constraints": { "cap": 5.0, "rel_cap": 0.5, "invariant": 8.0, "crypto_cap": 20.0, "cash_floor": 8.0,
                     "budget_neutral": "absolute_pp", "iterations": 2, "clamped": [], "clamped_rel": [],
                     "scale_factor": 1.0, "hard_clipped": [] },
    "band": { "trigger_pp": 5.0, "destination_pp": 3.0, "status": "inside_band" },
    "turnover": { "est_annual_pct": 0.0, "limit_pct": 20.0, "alarm": false },
    "kondratieff_constraint": null,
    "kondratieff_constraint_status": "not_implemented",
    "run_hash": "sha256:24cb484b…"
  },

  "rules": {
    "version": "jwz_rules.v1",
    "effective": ["R01", "R02", "R03", "R08", "R09", "R13", "R14"],
    "unresolved": ["R05"],
    "rejected": ["R04", "R06", "R07", "R11", "R12"],
    "not_triggered": []
  },

  "disclaimer": "本产物为周期定位与规则化参考，不含方向判断、价格目标或交易指令；窗口为历史典型区间，不是拐点预测；康波证据等级 C，样本不足两轮。"
}
```

**版本策略**：`v1` 内只允许**增字段**（patch/minor）；删除字段、改语义、改枚举 → `cycle_forecast.v2`。下游按 `schema` 主版本判断兼容。

---

## 五 · 下游消费规则（只读契约）

> **独立输出契约**：其他域接入以 [CONTRACT-62-cycle_forecast-consumer-v1.md](./CONTRACT-62-cycle_forecast-consumer-v1.md) 为准（机器可读 [JSON](./config/cycle_forecast_consumer_contract.v1.json)，自检 `tests/test_forecast_consumer_contract.py`）。本节为摘要；如有冲突，以契约文件为准。

| 消费方 | 允许读取 | 用途 | 禁止 |
|---|---|---|---|
| 3.1-FRONTEND | 全量（白名单 `/api/cycle/forecast`） | 只读渲染，零重算 | 前端重算窗口/配比；本地缓存冒充产物 |
| 15-监控告警系统 | **不接入**（已直读 `allocation_plan.json`） | — | 引擎产物作为告警依赖或触发源 |
| 62-周期理论研究 | 全量 | 研究、复盘、报告 | 反向写入 40 产物 |
| 23-交易架构 / 11-易经 / 6-TRADING | **禁止** | — | 不得 import、不得读文件、不得经 API 间接消费 |
| 42 / 43 / 50 | **禁止直接读取** | — | 如需承接叙事，只能由 62 出报告，不得读引擎产物（沿用契约 `consumer_rules.must_not`） |
| 任何脚本 | `macro_constraint.caps` | — | **禁止写入**（硬约束） |

**API 白名单（v0.2 新增，E-AC7 依据）**

| 允许返回 | 禁止返回 |
|---|---|
| `schema / engine_version / rule_set_version / generated_at / as_of_quarter / as_of_month / data_cutoff / status / not_a_forecast / degraded / stale_inputs / stale_reasons / capability / phases / nesting / clock / windows / preregistered_available / asset_map / gaps / rules / allocation / disclaimer` | 输入文件绝对路径、`source_digest` 明文、内部调试字段、上一版权重历史 |

**可消费性判定**

```
usable_for_engine_context = status == "ok" and stale_reasons == [] and stale_inputs == []
API 读时校验：产物 allocation.run_hash == 当前 allocation_plan.json#run_hash
              且 schema 可解析 且 generated_at 未超 180 天
不满足 → status="stale"，stale_reasons 增 "allocation_hash_mismatch" / "artifact_expired"
产物缺失 / schema 不符 → API 返回 not_ready（API 态，不落盘）
```

**FAIL-OPEN**：产物缺失 / schema 不符 / `generated_at` 超 180 天 → 下游忽略并保持未接入行为；前端显示「未就绪」，**不补造相位、不沿用旧值**。

---

## 六 · 生成与调度（v0.2 改为新增季度 timer）

```
日更   p1b_theory_cycle.py → theory_cycle.json（含 nesting_view）      [本次不改]
季度   asset_alloc.py --as-of YYYY-Qn → allocation_plan.json           [本次不改，仍人工/既有方式]
新增   dreambuddy-cycle-forecast.timer → cycle_forecast.py --write     [本次新增，唯一新定时任务]
手工   cycle_forecast.py --as-of 2026-Q4 --dry-run（只打印，不落盘）
```

- **新增文件恰好两个**：`deploy/systemd/dreambuddy-cycle-forecast.service`、`deploy/systemd/dreambuddy-cycle-forecast.timer`；不新增其他 timer/service（E-AC11）。
- **调度**：`OnCalendar=*-01,04,07,10-01 08:40:00`（每季度首月 1 日，晚于 08:20 的配额漂移告警），`Persistent=true`；`ExecStart` 调 `cycle_forecast.py --write`。
- **与人工配比的时序风险**：`asset_alloc.py` 仍可能人工执行；若 timer 先跑、allocation 未刷新 → 产物 `status="stale"`（`allocation_hash_mismatch` 或年龄超限），下游灰显，**不阻断**。
- **幂等**：同输入重跑，除 `generated_at` 外逐字节一致；`as_of_quarter` 缺省取 `allocation_plan.as_of_quarter`；显式 `--as-of` 与 allocation 不一致 → **硬失败**（`status="degraded"`、`degraded:["as_of_conflict"]`，不生成 target 快照），不使用任一方的静默覆盖。
- **输入新鲜度**：`theory_cycle` >45 天、`allocation_plan` >130 天、`merrill` >45 天 → `stale_inputs[]`，`status="stale"`。

---

## 七 · 前端（D2，`curves` 下第三子页「引擎输出」）

| 模块 | 内容 | 数据 | 空态/降级 |
|---|---|---|---|
| M1 能力与状态条 | 10 项能力徽标（含 `modified_merrill=unavailable`）+ `status` + `stale_reasons` | `capability` / `status` | 产物缺失 → 整页「未就绪」灰卡；降级时仍显示「拐点预测 不可用」「改造美林 未复原」 |
| M2 窗口总表 | 层 / 相位 / 起止 / 类型 / 质量 / **状态（open/expired）** / 剩余月 / 证据 / 是否计权 | `windows[]` | `windows=[]` → 「无窗口」 |
| M3 资产映射表 | 文献主张 + 证据 + `display_only` + **类归属（本仓映射）** + 缺口徽标 | `asset_map[]` / `gaps[]` | `asset_map=[]` → 空态卡；缺口行显示「无对应资产类」 |
| M4 配比摘要 | SAA vs target vs 偏离（pp），带宽/换手；口径行注明 `SAA+有界 TAA，P1`；约束状态绑定 `kondratieff_constraint_status` | `allocation` | 缺失 → 「配比未就绪」 |
| M5 规则与缺口 | `rules.effective / unresolved / rejected` + `gaps` | `rules` / `gaps` | 恒显示 |

- **Tab 总数保持 6**（红线）；本页是 `curves` 的第 3 个子页，`CycleSub` 类型扩 `'engine'`。
- 单位：配比 `%`、偏离 `pp`、窗口 `YYYY-MM`（月）、持续期 `个月`。
- 固定免责块：`本页为周期定位与规则化参考，不含方向判断、价格目标或交易指令；窗口为历史典型区间，不是拐点预测。`
- 现有 `cycle-window.ts` 在 E2 期改为「只接收 engine windows 的布局裁剪器」，不得再从 `projection.window` 做日期算术。

---

## 八 · 降级与边界

| 场景 | 行为 |
|---|---|
| `theory_cycle.json` 缺失/损坏 | `phases=[]`、`status="degraded"`、`degraded:["theory_cycle_missing"]`；仍输出其余块，`exit 0` |
| `nesting_view` 缺失 | `nesting.status="unavailable"`；`clock.phase_tag=null`；不阻断 |
| 美林运行时缺失 | `clock.merrill=null`；`capability.clock="unavailable"`；不沿用旧象限 |
| `allocation_plan.json` 缺失 | `allocation.status="unavailable"`；不重算、不补造 |
| `windows.json` 缺失 | `preregistered_available=false`；只输出其余三类窗口 |
| **`cycle_engine_rules.v1.json` 缺失**（v0.2 新增 P1-6） | `rule_set_version=null`、`degraded:["rules_missing"]`；**不得用代码内硬编码规则顶替**；其余块照常 |
| **allocation `run_hash` 不一致**（v0.2 新增 P0-6） | `status="stale"`、`stale_reasons:["allocation_hash_mismatch"]`；`usable_for_engine_context=false` |
| 输入过期 | `status="stale"` + `stale_inputs[]`；`usable_for_engine_context=false` |
| 契约 `reviewed_at` 超 180 天 | 沿用契约 fail-open：相位块标 `contract_stale=true`，不采用契约新增内容 |
| 任一上游 `direction≠null` | **视为上游缺陷**：`degraded:["direction_leak"]`，并丢弃该字段（不向下游传播方向） |

---

## 九 · 验收标准（E-AC）

| AC | 判据 | 方式 |
|---|---|---|
| E-AC1 | `cycle_forecast.json` 存在且过 `cycle_forecast.v1` schema；7 个顶层块齐全 | jsonschema |
| E-AC2 | 全产物 grep `point_date`/`next_turn`/`target_price`/`expected_return` = 0；每条窗口含 `kind/basis/method_source/inferred_by_us/evidence_level/counts_weight=false/window_quality/status/asset_class_origin/granularity`；`windows[].note`/`asset_map[].claim`/`disclaimer` 不含「必然/一定/将会涨/目标价」 | grep + 单测 |
| E-AC3 | `asset_map[].apply_scope` 恒 `display_only`；`claim_origin` 与 `class_mapping_origin` 均必填；`class_mapping_origin` 恒 `本仓映射`（不得为"原文"）；无权重/买卖措辞 | 单测 + grep |
| E-AC4 | `allocation.target/deltas/constraints` 与本轮 `allocation_plan.json` 逐字段差 ≤1e-9；`kondratieff_constraint` 原样透传或 `null`+状态 | 单测（对照） |
| E-AC5 | 全产物不存在方向量：`direction` 恒 `null`，无 `up/down/long/short` 键值 | 单测 |
| E-AC6 | 任一上游缺失（含规则台账）→ 对应块降级、其余块完整、进程 `exit 0` | 单测（缺文件注入） |
| E-AC7 | `/api/cycle/forecast` 返回字段与 §5 白名单完全一致，无绝对路径与调试字段 | 集成测试 |
| E-AC8 | `23`/`11`/`15` 对 `cycle_forecast` 的 import 与文件读取计数为 0；无 `macro_constraint.caps` 写入 | grep |
| E-AC9 | 规则台账 14 条全部落在 6 值枚举内；`rejected` 的 `landing_layer=null`，允许 `surrogate`（R06 → `L4.preregistered`）；R05 无数值参数 | 单测（schema + 域枚举） |
| E-AC10 | 同输入重跑，除 `generated_at` 外逐字节一致 | 单测（幂等） |
| E-AC11 | `deploy/systemd` **恰好新增** `dreambuddy-cycle-forecast.{service,timer}` 两个文件，无其他新增 timer/service；`asset_alloc.py` 零改动 | git diff |
| E-AC12 | 前端只渲染产物字段（`cycle_forecast` 派生计算 0 处）；Tab 数仍为 6；降级时「拐点预测 不可用」「改造美林 未复原」徽标仍显示 | 单测 + 类型断言 |
| E-AC13 | 产物 `disclaimer` 与 `not_a_forecast=true` 恒存在；`capability.point_turn=="unavailable"` 且 `capability.modified_merrill=="unavailable"` | 单测 |
| E-AC14 | 构造 `allocation.run_hash` 不一致 → 产物/API `status="stale"`，`stale_reasons` 含 `allocation_hash_mismatch`，`usable_for_engine_context=false` | 单测（篡改注入） |
| E-AC15 | 前端对 `projection.window` 的引用为 0；窗口 `from/to/status` 只来自 `cycle_forecast.windows`；`cycle-window.ts` 若保留，只允许像素/裁剪布局计算，禁止从 projection 推导窗口日期 | grep + 单测 |
| E-AC16 | `window_quality` 与 `status` 枚举正交且取值合法；`from/to` 非空时 `horizon_months` 与月差自洽（误差 0）、`months_remaining` 与 `as_of_month` 自洽；`historical_cluster` 必须用 `offset_days` 且 `from/to=null` | 单测 |
| E-AC17 | `phases[]` 每条含 `as_of_period` 键（康波允许 `null`）；基钦 `data_lag_months=2` 与上游一致；顶层 `data_cutoff` 取最旧输入 | 单测（对照） |

---

## 十 · 风险与回滚

| # | 风险 | 处置 |
|---|---|---|
| R1 | 「预测引擎」被读成会预测拐点 | `capability.point_turn=unavailable` + `not_a_forecast=true` + 固定免责块 + E-AC13 |
| R2 | `duration_window` 被当成拐点日期 | 窗口只到月、`note` 固定「非拐点预言」；不输出 `point_date`（E-AC2） |
| R3 | 资产映射被当成推荐 | `display_only` + `class_mapping_origin=本仓映射` + 与 `deltas` 不互相推导（E-AC3） |
| R4 | 引擎成为第二套计算源，与 p1b/asset_alloc 漂移 | 只读透传 + 逐字段相等（E-AC4）+ `run_hash` 校验（E-AC14）+ `asset_alloc` 反向引用为 0（E-AC11） |
| R5 | 下游把 window 接进交易 | 消费白名单 + 23/11/15 引用计数断言（E-AC8） |
| R6 | 过期输入被当当期 | `stale_inputs/stale_reasons` + `usable_for_engine_context=false`；前端灰显原因码 |
| R7 | 规则台账与代码脱钩 | `rule_set_version` 版本化 + E-AC9；改规则必须升版本并留 changelog |
| R8 | 改造美林被"补全"成臆造规则 | `modified_merrill.status` 枚举仅 `unresolved`；升级须原书核对 + `v2` |
| R9 | 新 timer 在 allocation 未刷新时先跑 | 产物标 `stale`，下游灰显；不阻断、不补造；必要时人工重跑 |
| R10 | 窗口 SOT 迁移导致旧页面数值变化 | E2 先做一致性对照（同一窗口两处数值相等），灰测通过后删旧算术 |
| 回滚 | 停用 timer + 停止生成产物 | 下游 fail-open 显示「未就绪」；删除两个 systemd 文件即恢复现状 |

---

## 十一 · 分期

| 阶段 | 内容 | 域 | 出口 |
|---|---|---|---|
| **E0** | 本 SPEC v0.2 + 规则台账 `config/cycle_engine_rules.v1.json` + 三图 + 复审 | 62 | 复审 P0 清零；图↔SPEC 清单闭环 |
| **E1** | `cycle_forecast.py` + `cycle_forecast.json` + schema + 单测（E-AC1–E-AC6、E-AC9–E-AC11、E-AC13、E-AC14、E-AC16、E-AC17）+ systemd 两个文件 | 40 + deploy | 当前实况跑通，`target` 零差异；timer 手动 start 一次成功 |
| **E2** | `/api/cycle/forecast` 白名单 + `curves` 第三子页（M1–M5）+ 旧 `cycle-window.ts` 降为布局适配器 | 3.1 | E-AC7 / E-AC12 / E-AC15 |
| **E3** | 下游治理复核：15 保持不接入；23/11/6 引用为 0；42/43/50 禁止读取 | 62 + 15 | E-AC8 全绿（不新增告警类型） |
| **E4** | 原书核对 3 项（改造美林 / 地产判定 / 局限声明）→ 证据升级评估 | 62+63 | 决定是否开 `cycle_forecast.v2` |

> E1 之前不得实现 L4 之外的任何"增强预测"；E3 不得把 `windows` 变成告警触发源。

---

## 十二 · 三图（评审输入，已同步 v0.2）

命中强制清单：**新增产物键（`cycle_forecast.v1`）+ 新增 API 路由 + 新增前端子页 + 跨域消费 + 新增配置文件 + 新增定时任务**。

- [DESIGN-62-cycle-forecast-arch.md](./docs/DESIGN-62-cycle-forecast-arch.md)（架构链路图）
- [DESIGN-62-cycle-forecast-data.md](./docs/DESIGN-62-cycle-forecast-data.md)（数据消费图）
- [DESIGN-62-cycle-forecast-frontend.html](./docs/DESIGN-62-cycle-forecast-frontend.html)（前端设计图，单文件）

评审须逐图给 P0/P1/P2，并单列「图 ↔ SPEC 不一致」；Plan 必须引用三图路径。

**Plan**：[PLAN-62-周期预测引擎-v0.1](./PLAN-62-周期预测引擎-v0.1.md)（E0–E4）。

**出图自检交叉表（v0.2）**

| 检查 | 判据 | 结果 |
|---|---|---|
| 链路图 ↔ SPEC | 7 层、2 入口（CLI/timer）、1 产物、API 校验节点、3 下游、禁止区均在图中；`contract.phase_table → L4` 存在；L4 与 L6 无连线 | 通过 |
| 数据图 ↔ SPEC | §4 的 8 个产物块均有 producer/consumer；`DS1 → G1`（phase_table）存在；`run_hash 不一致` 分支存在；15 既有直读路径标虚线；无前端重算 | 通过 |
| 前端图 ↔ SPEC | Tab 数 = 6；子页第 3 个；M1–M5 与 §7 一一对应；含 `open/expired`、类归属、改造美林徽标、三态空态、免责块、单位、示例标注 | 通过 |

---

## 十三 · 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.1 | 2026-12-21 | 首稿：能力边界表；理论抽象 14 条；7 层组装；四类窗口；改造美林 unresolved；资产映射缺口；配比透传；`cycle_forecast.v1` 契约；下游白名单；E-AC1–E-AC13；E0–E4 分期；三图 |
| **v0.2** | **2026-12-21** | **首轮评审 P0×6 / P1×11 全修**：**P0-1** 改为新增季度 systemd timer（用户批准），E-AC11 改为"恰好两个新文件"；**P0-2** 窗口 SOT 归引擎，前端 `cycle-window.ts` 降为布局适配器（E-AC15）；**P0-3** 拆 `claim_origin` / `class_mapping_origin`，类归属恒「本仓映射」；**P0-4** 规则状态改 6 值枚举 + `surrogate`，统计重算；**P0-5** 15 告警改为不接入（删除原 E3 依赖）；**P0-6** 增 `run_hash` 校验与 `stale_reasons`（E-AC14）。P1：窗口增 `open/expired`、`granularity`、`months_remaining`（P1-1/3）；相位逐层 `as_of_period`/`data_lag_months`，`data_cutoff` 取最旧（P1-2，E-AC17）；capability 增 `modified_merrill`（P1-4）；API 白名单表（P1-5）；规则台账缺失降级（P1-6）；约束字段统一 `kondratieff_constraint`（P1-7）；`window_quality` 与 `status` 正交（P1-8）；三图补 `phase_table → L4` 与 hash 分支（P1-9）；gaps 统一 5 条（P1-10）；E-AC2 增措辞词表（P1-11）。P2：constraints 完整透传、`usable_for_engine_context` 改名、`not_ready` 说明、`effect=tag_only`、降级徽标断言、`CycleSub` 扩 `engine`、字段 description、覆盖声明收紧 |
