# SPEC：康波约束层（Kondratieff Constraint Layer）v0.1

> **状态**：draft（仅 SPEC；三图待出，评审前必须补齐）
> **日期**：2026-12-20　**归属**：40-周期神经网络系统（计算侧）　**影响面**：`asset_alloc.py` 输出 target、`allocation_plan.json` 契约、前端表 B 注记（D2 期）
> **上游依据**：`62/docs/DISTILL-涛动周期论-v1.md` §二–§四（周金涛：四周期嵌套、大周期制约次级、康波定大类资产）、`40/config/alloc_params.v2.json`（λ=美林 0.47 / 朱格拉 0.29 / 基钦 0.24 / 康波 0.0）
> **红线**：不动 λ、不改 SAA、不做参数寻优、不产方向/买卖动作、不进入 23 域门禁、缺数据 fail-open 不补造；康波约束证据等级 **C**，必须随产物与前端展示

---

## §1 背景与决策

1. 现状审计结论：系统已具备「四周期嵌套定位 + 美林象限 + 有界 TAA 配比」，但**康波 λ=0**，仅作矩阵展示与文本背景；这与周金涛「康波定大类资产、大周期制约次一级」的核心推理存在实质偏离。
2. 已评估两种对齐方式：
   - A 给康波加权重（λ>0）：需拟合权重，证据 C 级下过拟合风险高，**否决**；
   - B **约束层**：康波不参与计权，只对 TAA 结果施加「类别偏移上限/下限」，只收紧不放松，越界即回退——**本 SPEC 采用 B**。
3. 该方式可解释（"萧条期不允许大幅超配风险资产"），可回滚（配置开关），且不改变现有四层权重口径。

## §2 目标与非目标

**目标**
- 在 TAA 计算之后、现有 clamp/带宽/换手判定之前，插入可配置的康波约束层；
- 产物显式记录「本期相位、生效规则、命中类别、约束前后值」；
- 当前实况（萧条 + 现有 target）下**不改变任何 target 值**（约束只在越界时触发），保证上线零扰动。

**非目标**
- 不预测时间窗口（周金涛拐点判据不可自动，另立研究项）；
- 不调整美林/朱格拉/基钦权重、不改 SAA 基准、不引入回测寻优；
- 不新增 Tab、不改表 B 列（D2 期仅在说明卡加注记，需三图确认）；
- 不把约束命中当作交易信号或方向判断。

## §3 设计原则

| 原则 | 含义 |
|---|---|
| 只收紧 | 约束只能把 `|target−SAA|` 压小或把防御类托底，**不得**放大任何偏移 |
| 相对 SAA | 规则以「SAA ± X pp」表达，不用绝对 pp，避免 SAA 调整后规则失效 |
| 相位驱动 | 仅按康波相位（recovery/prosperity/recession/depression）选规则组；不做连续打分 |
| 可审计 | 每条命中写入 `rules_hit[]`，含规则 id、类别、约束前后值、触发原因 |
| fail-open | 康波相位缺失/证据不足/产物降级 → 不施加约束，记 `degraded` 并透传原因 |
| 证据诚实 | 配置与产物均带 `literature_evidence:"C"`，前端必须显示「文献先验，未检验」 |

## §4 约束规则（初值，待评审）

规则以「相对 SAA 的最大偏移」表达；`cap = SAA + x`，`floor = SAA − y`（防御类用 floor 托底）。

| 康波相位 | CRYPTO | US_EQ | CN_EQ | COMM | GOLD | BOND / US_SEC | CASH |
|---|---|---|---|---|---|---|---|
| **depression 萧条** | cap +2 | cap +2 | cap +2 | cap +2 | 不约束 | floor −2（不允许低于 SAA−2） | floor −4（不低于 SAA−4） |
| **recession 衰退** | cap +3 | cap +3 | cap +3 | 不约束（商品牛市） | 不约束 | 不约束 | 不约束 |
| **recovery 回升** | 不约束 | 不约束 | 不约束 | 不约束 | 不约束 | 不约束 | 不约束 |
| **prosperity 繁荣** | 不约束 | 不约束 | 不约束 | 不约束 | 不约束 | 不约束 | 不约束 |

补充约束（与 §4 叠加，均只收紧）：
- 与现有硬顶取交集：`min(康波 cap, 现有 cap 5pp, 相对 50%, crypto 20pp)`；`max(康波 floor, 现有 cash_floor 8pp)`。
- 萧条期同时要求「风险资产合计偏移 ≤ +4pp」（CRYPTO+US_EQ+CN_EQ+COMM 四类 `Σmax(0, target−SAA)`），超出按比例回退到上限。
- 每轮约束后重新归一化（Σtarget=100），归一化产生的被动偏移不得超过 ±1pp，否则整体放弃约束并记 `degraded:normalize_drift`。

## §5 契约与产物

### 5.1 新配置文件 `40/config/kondratieff_constraint.v1.json`
```json
{
  "schema": "kondratieff_constraint.v1",
  "enabled": true,
  "literature_evidence": "C",
  "source": "DISTILL-涛动周期论-v1 §二-§四",
  "phases": {
    "depression": {
      "caps":  {"CRYPTO": 2.0, "US_EQ": 2.0, "CN_EQ": 2.0, "COMM": 2.0},
      "floors": {"BOND": -2.0, "US_SEC": -2.0, "CASH": -4.0},
      "risk_budget_pp": 4.0,
      "note": "萧条期风险资产偏移收紧；现金/债券不允许低于 SAA 减 2-4pp"
    },
    "recession": {"caps": {"CRYPTO": 3.0, "US_EQ": 3.0, "CN_EQ": 3.0}, "floors": {}, "risk_budget_pp": null, "note": "商品不约束"},
    "recovery":  {"caps": {}, "floors": {}, "risk_budget_pp": null, "note": "不额外约束"},
    "prosperity":{"caps": {}, "floors": {}, "risk_budget_pp": null, "note": "不额外约束"}
  }
}
```
- `enabled=false` 时完全等价于现状（回滚开关）。
- 符号约定：`caps` 为相对 SAA 的**正向上限**（`2.0` 即 `target ≤ SAA+2pp`）；`floors` 为相对 SAA 的**负向下限**（`-2.0` 即 `target ≥ SAA−2pp`）。
- 配置缺失/解析失败 → 不启用约束，产物记 `kondratieff_constraint.status="config_missing"`。

### 5.2 `allocation_plan.json` 新增顶层字段（其余字段不变）
```json
"kondratieff_constraint": {
  "schema": "kondratieff_constraint.v1",
  "status": "applied | not_applied | config_missing | degraded",
  "phase": "depression",
  "literature_evidence": "C",
  "rules_hit": [
    {"rule": "cap", "class": "CRYPTO", "limit_pp": 12.98, "before_pp": 10.98, "after_pp": 10.98, "hit": false}
  ],
  "risk_budget": {"limit_pp": 4.0, "observed_pp": 1.73, "hit": false},
  "normalize_drift_pp": 0.0,
  "note": "文献先验（C），仅作约束，不构成方向判断"
}
```
- 语义：`target` 仍是最终份额（含义不变）；前端零重算。
- 幂等：同一 `as_of_quarter + data_cutoff` 重跑结果一致；`rules_hit` 顺序稳定排序（按 class 字母序）。

## §6 计算顺序（插入点）

```
SAA（文献先验，不改）
  → TAA（λ=美林0.47/朱格拉0.29/基钦0.24，康波0.0，不改）
  → 【新增】康波约束层（cap/floor/风险预算，只收紧）
  → 现有 clamp（±5pp / rel 50% / crypto 20pp / cash 8pp，不改）
  → 带宽 band / 换手 turnover / 约束记录
  → allocation_plan.json
```
失败边界：约束层异常 → 回退到「未约束的 TAA 结果」，`status="degraded"`，不阻断产物生成。

## §7 展示（D2 期，需三图后定稿）

- 资产配额卡「口径」行增加一句：`康波约束：萧条（文献 C）· 命中 0 项`。
- 表 B 增加注记（不新增列）：状态列旁 `· 康波` 仅当 `hit=true` 时显示。
- 免责块追加：`康波约束为文献先验（C 级），仅限制偏移上限，不构成配置推荐。`
- 若 `status≠applied`，显示灰字：`康波约束未启用/降级（原因…）`。

## §8 降级与边界

| 场景 | 行为 |
|---|---|
| 康波相位缺失（degraded） | 不施加约束，`status="degraded"`，原因透传 |
| `nesting.degraded` 非空且含 kondratieff | 同上 |
| 配置缺失/损坏 | 不施加约束，`status="config_missing"` |
| 归一化被动偏移 >1pp | 放弃本期约束，`status="degraded"`，记 `normalize_drift` |
| 约束后 target 与约束前完全一致 | `status="applied"` 且所有 `hit=false`（表示已检查无越界） |
| 历史产物兼容 | 旧产物无 `kondratieff_constraint` 字段 → 前端显示「未启用」，不补造 |

## §9 验收标准

- AC1：当前实况（萧条 + 现有 target）跑一次，`target` 与现状**逐类一致**（差值 = 0），`status="applied"`、全部 `hit=false`。
- AC2：构造 CRYPTO 越界样本（SAA+5pp），萧条期被压回 SAA+2pp，`rules_hit` 记录 before/after，且 `Σtarget=100`。
- AC3：同一输入连跑两次，产物除 `generated_at` 外完全一致（幂等、排序稳定）。
- AC4：`enabled=false` → 产物与未加约束的旧版本 target 完全一致，`status="not_applied"`。
- AC5：康波相位缺失 → `status="degraded"`，target 与基线一致，不阻断产物。
- AC6：风险预算生效（四类风险合计偏移 >4pp）→ 按比例回退，记录 `risk_budget.hit=true`。
- AC7：现有 40 测试全绿（`tests/test_asset_alloc.py` 不改断言口径，只新增用例）。
- AC8：产物与前端注记均出现 `literature_evidence:"C"` 与免责文案，且不含动作词。

## §10 风险与回滚

| 风险 | 处置 |
|---|---|
| 约束频繁触发导致 target 跳变 | 规则以 SAA 相对值表达 + 风险预算 + 只收紧；上线前对比 12 个月历史 target 模拟触发率 |
| 被误读为康波加权 | 产物与前端均标注「不计权、仅约束」；λ 保持 0 |
| 证据等级 C 被当结论 | 免责块固定 + `prior_level` 不变（P1） |
| 归一化漂移 | 漂移 >1pp 直接放弃约束 |
| 回滚 | 配置 `enabled=false` 即恢复现状，无需改代码 |

## §11 里程碑

| 阶段 | 内容 | 出口 |
|---|---|---|
| D1 | 配置 + 约束层 + 产物字段 + 测试 | AC1–AC7 全过；历史 target 零差异 |
| D2 | 前端注记（说明卡/表 B 注记） | AC8 + 三图定稿 |
| D3 | 历史触发率模拟报告（只读，不改产物） | 评审确认规则初值 |

## §12 三图（待出，评审前必须）

本 SPEC 命中强制清单：**修改计权口径（约束层影响 target）+ 新增产物键 + 新增配置契约**，评审前必须补齐：

- `docs/DESIGN-40-kondratieff-constraint-arch.md`（架构链路图：SAA→TAA→约束层→clamp→产物）
- `docs/DESIGN-40-kondratieff-constraint-data.md`（数据消费图：配置/相位/target 流转与降级分支）
- `docs/DESIGN-40-kondratieff-constraint-frontend.html`（表 B 注记与说明卡视觉稿，标示例）

评审须逐图给 P0/P1/P2 并单列「图 ↔ SPEC 不一致」。
