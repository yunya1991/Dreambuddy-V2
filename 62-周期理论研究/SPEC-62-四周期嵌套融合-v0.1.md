# SPEC: 四周期嵌套融合方案（内部三线 × 外部关联）

> 版本：**v0.7**（v0.6 + 三轮复核 **P1×3 / P2×6 全修**：窗口起点对齐 `phase_table` / `windows` 恢复数组类型 / `baseline` 去重 / `min_obs` off-by-one / `supports_9` 注 / 徽标覆盖 / N-AC28 措辞 / AC 编号约定）
> 日期：2026-12-20
> 状态：**N1 已交付 · N2 已落地**（2026-12-20）— N1：`p1b_theory_cycle.py` 输出 `nesting_view`（15 项测试全绿）；N2：`/api/cycle/theory` 白名单 + 「四周期嵌套理论」双子页（[PLAN-62-N2](./PLAN-62-N2-四周期嵌套前端-v0.1.md)）。三轮评审：[REVIEW](./docs/REVIEW-SPEC-62-四周期嵌套融合-v0.3.1.md)（22 条）、[REVIEW2](./docs/REVIEW2-SPEC-62-四周期嵌套融合-v0.5.md)（12 条）、[REVIEW3](./docs/REVIEW3-SPEC-62-四周期嵌套融合-v0.6.md)（P1×3 / P2×6）
> 上游调研：[RESEARCH-62-周金涛四周期嵌套-v0.1.md](./docs/RESEARCH-62-周金涛四周期嵌套-v0.1.md)
> 上游口径：[SPEC-62-理论实际校正三线-v0.4.md](./SPEC-62-理论实际校正三线-v0.4.md)（v0.4.3）、[SPEC-62-周期资产配置表-v0.1.md](./SPEC-62-周期资产配置表-v0.1.md)（v0.1.2）、[theory_contract.v1.json](./theory_contract.v1.json)
> 定位：**扩展，不是新体系** —— 复用三线的相位与产物，不新建周期定义、不改契约

---

## 〇 · 一句话方案

用户要的三件事，落地方式是：

| 诉求 | 已有 | 本 SPEC 新增 |
|---|---|---|
| **内部周期：理论 / 实际 / 修正预测** | ✅ 三线 SPEC 已实现（P0–P9） | **不动**，只作为嵌套层的输入 |
| **外部四周期关联运行** | ⚠️ 三线 §3.8 只有"探索性 H1–H3"，不进任何门禁 | **`nesting_view`**：相位共振矩阵 + 主导层 + 双口径一致性 |
| **大周期弹性约束小周期** | ❌ 无 | **`constraint`**：定性档位 + 固定文案，**无系数、无数值、display_only** |
| **量变推动质变（技术驱动）** | ❌ 无 | **`transition_log`**：质变**事后**确认台账（append-only），**不做时点预测** |

**关键取舍**：把"约束"做成**文案与档位**，不做成系数。因为周金涛原话只有「制约……高度、表现形态」，**没有任何系数**（RESEARCH §1.2）；谁给系数谁就是在发明理论，且会直接撞上契约的 `forbidden: modulator`。

---

## 一 · 目标与非目标

### 1.1 目标

1. 在 `theory_cycle.json` 新增 `nesting_view`，输出四层相位的**几何关联**（同段 / 异段 / 主导；文中"共振"仅作几何共位的简称，不含量化或方向含义）。
2. 输出**约束提示**：按大周期相位给出定性档位与固定文案，服务"上涨预期管理"。
3. 建立**质变台账**：记录已发生的技术范式切换，供事后归因。
4. 并行校验 `1:3:6:18`（熊彼特）与 `1:3:9:18`（周金涛）的**双口径**一致性（按均长比判定；两版永久并存，**不裁决**——"解决"不在目标内）。
5. 全部输出 `display_only`，不进三线门禁、不进配置权重、不进 11 域。

### 1.2 非目标（硬禁止）

- ❌ 用康波相位**调制**任何小周期的振幅/周期（契约 `forbidden: modulator`）；
- ❌ 输出任何"约束系数"（`factor` / `multiplier` / `cap_pct`）；
- ❌ **无条件**预测下一次质变时点（允许**预注册 + 到期评分**，见 §4.6；区别在于预注册必须先写判据与到期日，事后不得改）；
- ❌ 改动三线的 `applied` / `credibility` / `forecast` 语义；
- ❌ 改动配置表的 `ΣλΔ` 计算（康波 λ 保持 0）；
- ❌ 新增前端 Tab（维持 6 Tab 清单）。

---

## 二 · 四层视图模型

```
L0 理论解释层（不可计算，仅叙事）
   量（时间累积）→ 质（技术范式切换），依据 Perez 五阶段，仅用于事后归因
        ↑ 只解释，不参与任何数值
L1 相位层（可计算，已存在）
   康波（人工分期） / 库兹涅茨 / 朱格拉 / 基钦 —— 各自的 phase + phase_deg （+ phase_half 几何分段；direction 恒 null）
        ↓ 只读，不重算
L2 关联层（可计算，本 SPEC 新增）
   共振矩阵（4×4） + 主导层（按视角） + 双口径一致性
        ↓ 只描述，不调制
L3 约束层（display_only，本 SPEC 新增）
   定性档位（strong/medium/weak） + 固定文案 + 质变台账
```

> **为什么 L0 不能下探到 L2/L3**：一旦"量变质变"进入数值，就必须回答"下一次质变在何时"，而这正是被证伪的部分（RESEARCH §三）。

---

## 三 · 产物设计

### 3.1 挂载点

`theory_cycle.json` **顶层新增键 `nesting_view`**，由 `p1b_theory_cycle.py` 输出（p1b 改造权归三线 SPEC，见其 §五"产物边界"）。

**为什么并入而不是独立文件**：嵌套视图与三线**同源同日更**（都读四层相位），符合 AUDIT §5.1 挂载规则①；它不引入新数据源、不需要独立 cron。

### 3.2 Schema（`nesting_view.v1`）

```json
{
  "schema": "nesting_view.v1",
  "generated_at": "...",
  "display_only": true,
  "not_for_execution": true,
  "degraded": null,

  "layers": [
    { "cycle": "kondratieff", "phase": "depression", "phase_deg": 300.0, "phase_half": "second",
      "direction": null, "period_years": 52.5, "source": "phase_table", "disputed": true },
    { "cycle": "kuznets", "phase": "contraction", "phase_deg": 200.0, "phase_half": "second",
      "direction": null, "period_years": 20.0, "source": "bandpass+ledger", "credibility": "medium" },
    { "cycle": "juglar", "phase": "contraction", "phase_deg": 210.0, "phase_half": "second",
      "direction": null, "period_years": 9.0, "source": "bandpass+ledger", "credibility": "medium" },
    { "cycle": "kitchin", "phase": "active_restock", "phase_deg": 40.0, "phase_half": "first",
      "direction": null, "period_years": 3.5, "source": "inventory_sales", "credibility": "low" }
  ],

  "resonance": {
    "metric_kind": "geometric",
    "threshold_source": "convention",
    "pairs": [
      { "a": "kondratieff", "b": "kuznets", "same_half": true,  "pos_gap": 0.278, "label": "同段" },
      { "a": "kondratieff", "b": "juglar",  "same_half": true,  "pos_gap": 0.250, "label": "同段" },
      { "a": "kondratieff", "b": "kitchin", "same_half": false, "pos_gap": 0.722, "label": "异段" },
      { "a": "kuznets",     "b": "juglar",  "same_half": true,  "pos_gap": 0.028, "label": "强共位" },
      { "a": "kuznets",     "b": "kitchin", "same_half": false, "pos_gap": 0.444, "label": "异段" },
      { "a": "juglar",      "b": "kitchin", "same_half": false, "pos_gap": 0.472, "label": "异段" }
    ]
  },

  "dominance_by_horizon": {
    "1y": "kitchin", "3y": "juglar", "10y": "kuznets", "30y": "kondratieff"
  },

  "constraint": {
    "tier": "strong",
    "source_cycle": "kondratieff",
    "source_phase": "depression",
    "note": "当前康波萧条期。按周金涛口径「大周期制约次一级周期的高度与形态」，历史上同相位下小周期上行的幅度与持续时间是否受抑，本仓样本仅 n=2，**不足以判断**；证据 C。若出现超预期上行，应优先归因于技术节奏提前，而非周期规律。",
    "historical_n": 2,
    "evidence_level": "C"
  },

  "ratio_check": {
    "ratio_contract": "1:3:6:18",
    "ratio_kondratieff_variant": "1:3:9:18",
    "basis": "mean_period_ratio",
    "mean_period_years": {
      "data_derived": { "juglar": 8.38, "kuznets": 16.08, "kitchin": 5.62 },
      "prior":        { "kondratieff": 52.5 }
    },
    "ratio_observed": 0.1596,
    "expected_by_6": 0.1667,
    "expected_by_9": 0.1111,
    "tolerance": 0.40,
    "verdict_by_6": "pass",
    "verdict_by_9": "violation",
    "ratio_verdict": "inconclusive",
    "ratio_verdict_raw": "supports_6",
    "sensitivity": {
      "denominator_range": [45.0, 60.0],
      "r_range": [0.140, 0.186],
      "verdict_stable": false,
      "flip_at_years": 53.9,
      "note": "康波长度 ≥53.9 年时按 9 判 violation；45–53.9 年则 9 也 pass → 点估计的 supports_6 不稳，降为 inconclusive"
    },
    "selfcheck_tolerance": 0.35,
    "selfcheck": {
      "kuznets": { "counts": 3, "implied_years": 48.24, "span_years": 67.0, "dev": 0.280, "margin": 0.070, "near_threshold": false },
      "juglar":  { "counts": 8, "implied_years": 67.04, "span_years": 79.0, "dev": 0.151, "margin": 0.199, "near_threshold": false },
      "kitchin": { "counts": 6, "implied_years": 33.72, "span_years": 34.0, "dev": 0.008, "margin": 0.342, "near_threshold": false }
    }
  },

  "windows": [],

  "tech_regime": {
    "current": "information",
    "cluster": ["半导体", "互联网", "移动通信"],
    "next_candidate": "AI / 算力（推定，无原书依据）",
    "evidence_level": "C"
  }
}
```

> `windows` 在产物里是**数组**（v0.7 修正，三轮 P1-2：v0.6 误写成字符串，会让 N-AC1 的 schema 校验因类型不符失败）。元素 schema **唯一定义在 §4.8**（`window_entry`），此处只留空数组占位，不重复定义；产物内嵌 entries 原样 + 派生 `score`。

### 3.3 质变台账（独立 append-only）

`40-周期神经网络系统/config/transition_log.json`：

```json
{
  "schema": "transition_log.v1",
  "entries": [
    { "id": "TR-1", "year": 1982, "tech_cluster": "信息技术",
      "phase_from": "depression", "phase_to": "recovery",
      "confirmed_at": "2026-12-20", "approved_by": "zhangjiangtao",
      "evidence": "周金涛分期表（契约 kd.v1）；Perez 转折点", "note": "事后确认，非预测" }
  ]
}
```

- **只增不改**，人工签署（`approved_by` 必填）；
- 用途仅限**事后归因**（"这次质变由哪个技术簇驱动"），**不得**用于推算下一次时点（N-AC8 断言）。

---

## 四 · 算法

### 4.1 相位位置与半段（**不产生方向量**）

```
pos         = phase_deg / 360                  # 归一化位置 [0,1)
phase_half  = "first" if pos < 0.5 else "second"   # 仅几何分段：周期前半 / 后半
direction   = null                             # 恒为 null，与 p1b 产物一致（契约红线）
pos_gap(a,b)= |pos_a − pos_b|                  # 直接比较"各自在自身周期的位置"
```

> **为什么叫 `phase_half` 而不是 `direction`**：`p1b_theory_cycle.py` 的产物红线是「不含任何方向量，`direction` 恒为 null」。若在这里用 `pos < 0.5` 反推 `"up"/"down"`，等于在 display 层重新造了一个方向字段，既违反红线，又会让下游（配置表 / 前端）读成方向票。`phase_half` 只描述"在自身周期的前半还是后半"，**不表示涨跌**。
>
> 也不做角度换算：两层周期长度不同（52.5 年 vs 9 年），换算成同一角度没有意义。比较"相对位置"才有解释力。
>
> **前瞻约束（v0.6，二轮 P2-1）**：`pos < 0.5` 的分界隐含**对称**假设。若三线模板将来引入 `asymmetry_prior`（`r = P_up/P_down`），峰位在 `pos = r/(1+r)`，本分界必须同步改为 `r/(1+r)`。当前契约无该字段、`r` 缺省 1.0，故等价；但实现须从契约读 `r` 而非硬编码 0.5。

### 4.2 共位矩阵（`same_half`，几何量）

```
对 4 层两两配对（恰 6 对）：
  same_half = (phase_half_a == phase_half_b)     # 是否落在各自周期的同一半段
  strong    = same_half and pos_gap < 0.15       # 0.15 为约定常量，无文献出处
  label     = "强共位" | "同段" | "异段"
```

> **不输出汇总分（v0.5 修正，评审 M6）**：v0.4 曾给 `score = (Σsame_half ? +1 : −1)/6` 与"强/弱共位"总标签，已删除。两个理由：①4 层两两配对**共享节点**，6 对不是独立观测，取平均没有统计含义；②`(康波,基钦)` 与 `(朱格拉,基钦)` 的周期长度比差 6 倍（约 15× vs 2.6×），等权相加会让最弱的一对与其他等价。汇总成一个 [−1,+1] 的数字，必被读成"共振度指标"——那正是我们不想给的。**只给 6 条对，不给总分。**

> **术语声明（不得省略）**：「共振」在本 SPEC 中一律是**几何共位**的简称——只说"两层各自走到自己周期的第几段"，**不构成任何方向主张、不表示统计相关性、不预示后续走势**。`pos_gap` 的两端 0 点分别由各自台账 φ 定义，不共享日历锚，故 `0.15` 为**本仓约定阈值**（产物写 `metric_kind="geometric"` / `threshold_source="convention"`）。

### 4.3 主导层（按视角，不按"最大周期"）

| 视角 | 主导层 | 依据 |
|---|---|---|
| 1 年 | 基钦 | 1 年窗口内**只有基钦能完成一个可辨识的阶段转换**（其余层 1 年走不到自身阶段的 1/3） |
| 3 年 | 朱格拉 | 与"库存 → 设备投资"的传导时滞匹配 |
| 10 年 | 库兹涅茨 | 地产/建筑周期 |
| 30 年 | 康波 | 仅作长期背景 |

> **不做"单一主导层"判断**：四层叠加时，"谁是主导"取决于观察窗口，给单一答案必然误导。

### 4.4 约束档（无系数）

```
tier = {
  "depression": "strong",
  "recession":  "strong",
  "recovery":   "medium",
  "prosperity": "weak"
}[kondratieff.phase]

# tier 只决定：前端颜色 + 文案模板 + 是否显示"预期管理"提示条
# tier 不产生任何数值，不进入任何计算
```

**固定文案模板**（`note`，不得改写）：

```
当前康波{phase}期。按周金涛口径「大周期制约次一级周期的高度与形态」，
本段小周期上行应视为{tier_note}；历史上同相位样本仅 n={n}，证据 C。
若出现超预期上行，优先归因于技术节奏提前，而非周期规律。
```

`tier_note`（**只转述文献口径 + 未验证声明，不得写成断言**）：strong → "文献口径认为上行高度受抑（本仓未验证）"；medium → "文献口径认为上行幅度有限（本仓未验证）"；weak → "文献未见明显抑制（本仓未验证）"。

### 4.5 双口径一致性（v0.5：判据改为**均长比**，消除跨层退化）

v0.4 用「轮数比」判定（`counts.juglar/6`），分母隐含"康波 1 轮"，而各层可用跨度差异极大（`BUSINV` 1992→ 仅 34 年、`GPDI` 1947→ 79 年）——同一阈值必然退化成"一层常绿、一层常红"（评审 M2）。v0.5 改用**均长比**：只比较两层各自实测的平均周期长度，与样本跨度无关。

```
ratio_observed = mean_period.juglar / mean_period.kondratieff      # 无量纲，与跨度无关
按 6 判：|ratio_observed / (1/6) − 1| > 0.40 → violation
按 9 判：|ratio_observed / (1/9) − 1| > 0.40 → violation
```

**四态结论（v0.6 修正，二轮 P0-2）**

v0.5 用布尔 `ratio_ambiguous`，把"两版结论不同"一律叫"歧义"——这是**语义错位**：一版 pass、一版 violation 的含义不是"说不清"，而是"数据偏向 pass 的那版"。改为四态：

| 情形 | `ratio_verdict` | 能否下结论 |
|---|---|---|
| 两版都 pass | `inconclusive` | 不能（数据分不出） |
| 6 pass / 9 violation | `supports_6` | 能（若敏感性稳定） |
| 6 violation / 9 pass | `supports_9` | 能（若敏感性稳定）——**但见下方"近乎不可达"注** |
| 两版都 violation | `both_violation` | **真告警**（识别或口径有问题） |

**再叠加敏感性（v0.6 新增，二轮 P1-1）**

> **`supports_9` 近乎不可达（v0.7 补注，三轮 P2-2）**：契约 juglar 带通 7–11 年、康波 45–60 年 → `r ∈ [0.117, 0.244]`；按 9 pass 需 `r ≤ 0.156`，只有 `juglar≈7 年 且 康波≈45 年`（双边界）才碰得到。含义很直接：在这个框架里 **9 口径只能被证伪，几乎不可能被支持**——所以四态里的 `supports_9` 只作枚举完整性保留，不应期待它出现。

`r` 的**分母**是 `kondratieff` 均长，它来自契约人工分期的中点 `(45+60)/2 = 52.5`——**不是识别值**。契约里康波分期本身 `disputed=true`（2005–2019 / 2005–2016 两版），所以分母应在契约区间 `[45, 60]` 内扫一遍：

```
若 r 在 [45,60] 全区间给出的 ratio_verdict 一致 → verdict_stable = true，采用该结论
否则 → verdict_stable = false，无论点估计得出什么，一律降为 inconclusive
```

**实测（R15/R18 + v0.6 复算）**

- 点估计：`r = 8.38 / 52.5 = 0.1596` → 按 6 差 **4.3%**（pass）、按 9 差 **43.6%**（violation）→ 原始 `supports_6`；
- 敏感性：分母 45→60 时 `r ∈ [0.140, 0.186]`；按 6 全区间 pass（稳定），按 9 只在 `r > 0.156`（即分母 **< 53.9 年**）时 violation，分母 ≥53.9 年则 9 也 pass → **结论翻转**；
- 因此 `verdict_stable = false` → **`ratio_verdict = "inconclusive"`**（原始判断另存 `ratio_verdict_raw = "supports_6"`，供追溯，不用于展示结论）。

> 这一条是二轮评审直接改出来的结果：v0.5 说"实测支持 6 口径"，加上敏感性后只能说"**若康波长度不足 53.9 年则偏向 6 口径，否则两版分不出**"。**结论不稳时不许给结论**——这比给一个漂亮但脆的 `supports_6` 诚实。

**可分辨区间**（r 的 violation 域，供实现者直接查表）

| 版本 | violation 区间 |
|---|---|
| 按 6 | `r < 0.100` 或 `r > 0.233` |
| 按 9 | `r < 0.067` 或 `r > 0.156` |

**层内自洽（与 6/9 口径无关）**

```
implied_years(layer) = counts[layer] × mean_period[layer]
dev(layer)           = |implied_years − span_years| / span_years
dev ≤ 0.30              → normal
0.30 < dev ≤ 0.35       → near_threshold=true，只标注不告警
dev > 0.35              → suspicious=true（该层识别可疑，告警）
```

阈值由 0.30 放宽到 **0.35**（二轮 P2-3）：实测库兹涅茨 `dev = 0.280` 与 0.30 只差 0.02，任何一次数据修订就会翻红——阈值贴边等于假告警。同时输出 `margin = 0.35 − dev` 与 `near_threshold`。

实测 `dev`：库兹涅茨 0.280（`3 × 16.08 = 48.24` vs 67，margin 0.070）／朱格拉 0.151（`8 × 8.38 = 67.04` vs 79）／基钦 0.008（`6 × 5.62 = 33.72` vs 34）——**三层全部 pass**，说明识别管线没问题，问题只在口径比。

> 阈值（0.40 / 0.35）均为本仓约定（无文献出处），产物写 `threshold_source="convention"`；改动须新开 `ratio_check.v2`。

---

### 4.6 预注册预测台账（v0.2 新增）

**动因**：v0.1 的"不做时点预测"过于保守——它把"可证伪的预注册预测"和"不可证伪的事后叙事"一起否掉了。周金涛框架真正的价值恰恰在于**它敢给窗口**（2018–2019 商品价格低点、2019 大底），而这些是**可以打分的**。正确做法不是禁止预测，而是**禁止无判据的预测**。

**独立文件**：`40-周期神经网络系统/config/predictions_ledger.json`（append-only，人工预注册）。

```json
{
  "schema": "predictions_ledger.v1",
  "entries": [
    { "id": "PJ-001", "author": "周金涛", "source": "《大宗商品周期研究》2016-01-20",
      "claim": "商品价格低点在 2018–2019 年之间",
      "horizon_end": "2019-12-31",
      "judge": { "series": "PCOPPUSDM（FRED 全球铜价，月频）", "data_status": "manual_evidence",
                 "evidence_url": "https://fred.stlouisfed.org/series/PCOPPUSDM",
                 "rule": "2018-01→2019-12 区间最低点落在窗口内" },
      "status": "hit", "scored_at": "2020-01-15", "note": "铜价低点 2019-12/2020-03，人工比对判 hit；manual，不进 hit_rate" },

    { "id": "PJ-002", "author": "周金涛", "source": "中信建投研报（2011 商品产能周期熊市）",
      "claim": "商品产能周期熊市延续至 2030 才开启新产能周期（产能口径，非价格口径）",
      "horizon_end": "2030-12-31",
      "source_cycle": "kondratieff",
      "exclude_from_hit_rate": true,
      "judge": { "series": "全球铜矿资本开支 / 新增产能", "data_status": "manual_evidence",
                 "rule": "2030 前未出现产能周期级别扩张" },
      "status": "pending" },

    { "id": "PJ-003", "author": "推演（千问/用户，2026-12）", "source": "四周期框架外推",
      "claim": "2027–2028 库存周期与朱格拉向下共振",
      "horizon_end": "2028-12-31",
      "source_cycle": "kitchin+juglar",
      "judge": { "series": "kitchin.phase + juglar.phase", "data_status": "in_warehouse",
                 "rule": "kitchin.phase ∈ {passive_destock, active_destock} 且 juglar.phase == contraction，连续 ≥2 个季度" },
      "status": "pending" },

    { "id": "PJ-004", "author": "推演（千问/用户）", "source": "AI 泡沫论",
      "claim": "2028 前后 AI 相关资产出现 ≥20% 估值修正",
      "horizon_end": "2028-12-31",
      "judge": { "series": "NVDA/QQQ 日线最大回撤", "data_status": "needs_collection",
                 "rule": "从阶段高点回撤 ≥20%" },
      "status": "pending" },

    { "id": "PJ-005", "author": "推演（千问/用户）", "source": "商品产能周期",
      "claim": "2029–2030 商品进入产能周期上行（约 10 年）",
      "horizon_end": "2030-12-31",
      "judge": { "series": "CRB/铜价 + 矿端资本开支", "data_status": "needs_collection",
                 "rule": "价格与资本开支同时转向上行 ≥4 个季度" },
      "status": "pending" }
  ],
  "scoreboard": {
    "auto":   { "hit": 0, "miss": 0, "pending": 1, "hit_rate": null, "counts_weight": true },
    "manual": { "hit": 1, "miss": 0, "counts_weight": false }
  }
}
```

**四条硬规则**

1. **判据必须标明可评分方式**（`judge.data_status` 三态，缺一即 schema 失败）：
   - `in_warehouse`：判据所需序列**已在 18/19 仓内** → `score_predictions.py` 自动评分，**无人工介入**；
   - `needs_collection`：序列未入仓 → 必须先完成采集（列为分期任务）才能评分；**采集完成前 `status` 只能是 `pending`**，禁止人工直接判 hit/miss；
   - `manual_evidence`：无标准公开可得序列（如"矿端资本开支"）→ 允许人工评分，但必须填 `evidence_url` + `approved_by`，**且单列 `manual_hit` / `manual_miss`，不计入 `hit_rate`**（人工判断不得污染 `cap_multiplier`）；
   写不出 `judge.series` 或 `data_status` 的预测**不允许入库**；

**当前五条的评分可行性（诚实标注，不冒充"仓内可算"）**

| PJ | `judge.series` | `data_status` | 说明 |
|---|---|---|---|
| PJ-001 | `PCOPPUSDM`（FRED 全球铜价） | `manual_evidence` | 铜价序列未入仓，低点由公开数据人工比对；已判 `hit`，**不进 `hit_rate`** |
| PJ-002 | 全球铜矿资本开支 / 新增产能 | `manual_evidence` | 无标准公开序列，只能人工留证 |
| PJ-003 | `kitchin.phase` + `juglar.phase` | `in_warehouse` | 直读 40 P1b 产物，可自动评分 |
| PJ-004 | NVDA / QQQ 最大回撤 | `needs_collection` | 18 域有 yfinance 采集器，但仓内尚无连续日线回撤序列，须先补采 |
| PJ-005 | CRB / 铜价 | `needs_collection` | 须先落 CRB 指数或铜价序列；"矿端资本开支"部分转 `manual_evidence` |

> 结论：当前**只有 PJ-003 可自动评分**。因此 `hit_rate` 在短期内样本极小（n<3），按 §4.9 只能落在 `tier_C`（`cap_multiplier=0.50`）——这是正确且保守的结果，不应为了"看起来有命中率"而把人工判断混进来。
2. **预注册后不得修改** `claim` / `judge` / `horizon_end`；修订只能新开 `PJ-xxx-r2` 并保留旧条；
3. **到期自动评分**：由 `scripts/score_predictions.py` 读判据打分，人工只签 `approved_by`，不得直改 `status`；
4. **预测不进入配置权重**：`asset_alloc.py` 不得读 `predictions_ledger.json`（N-AC15）；
5. **判据字段必须"可达"（v0.6 新增，二轮 P0-1）**：`judge.rule` 引用的字段，必须是产物里**真实存在且取值可变**的字段。反例（v0.5 实际写错的那条）：`PJ-003` 判据写 `direction=down`，而 p1b 的 `direction` **恒为 `null`**（`direction_policy` 红线）→ 条件永远为假 → 这是唯一可自动评分的条目**永不触发**，`hit_rate` 永远 `null`。判据只能用 `phase`（四阶段本身就是方向的定义域）这类真实字段。与 N-AC24（veto 不得引用恒常量）是**同一条原则**，v0.6 起同时约束 `veto` 与 `judge`（N-AC14b）；
6. **康波相关条目不参与 `hit_rate`（v0.6 新增，补首轮 C4）**：条目须标 `source_cycle`；`source_cycle="kondratieff"` 或 `exclude_from_hit_rate=true` 的条目**不进入** `hit_rate` 与 `cap_multiplier` 计算。理由：康波 λ=0 是已定裁决，若康波判断对了就能多偏 2.5pp，等于绕过 λ=0。`PJ-002` 已按此标记（永久排除）。

**为什么这样处理 2028–2030**

| 千问主张 | 处理 | 理由 |
|---|---|---|
| 2027–2028 库存+朱格拉向下共振 | **PJ-003 入库** | 2 年内可验，且我们**已有**两层相位序列，能自动判定 |
| 2028 AI 资产估值修正 | **PJ-004 入库** | 可用回撤阈值判定 |
| 2029–2030 商品产能周期启动 | **PJ-005 入库** | 5 年可验，判据是资本开支而非价格 |
| "AI 算力每翻倍铜需求成倍增加" | ❌ **不入库**（证据不支持） | 美银/IEA：2030 年 AI 数据中心占**全球**铜需求约 **2%**、占**中国**铜需求 **6.4%**（两个不同分母，不可相加/互推），基数小；缺口主因是**电网扩容**而非 AI 本身 |
| "15% 渗透率临界点" | ❌ **不入库**（无出处） | 罗杰斯创新扩散临界点为 16%，"15%"未找到来源 |
| "幽灵 GDP"（效率升但购买力缩） | ⏸ **登记为观察指标**，不入台账 | 概念有价值（媒体转述，无学术定义），但需先定义可观测代理——即 §4.7 的「利润–工资背离度」`pwd`，留 N5 |

> **判断原则**：能在 5 年内判定的进台账，但要**标清谁来判**——仓内已有序列的标 `in_warehouse`（自动评分），序列公开但未采集的标 `needs_collection`（先补采再评），只能人工留证的标 `manual_evidence`（单列、不计权）；连证据都拿不到的（"AI→铜成倍""15% 渗透率"）进叙事或观察清单，不入台账。这既尊重"周金涛是准的"这一判断，也避免把印象当结论。

### 4.7 利润–工资背离度（**自建代理**，N5 落地，可监测）

> **命名纪律（评审 C5）**：「幽灵 GDP」出自卖方/媒体转述，**本仓未取得任何一手定义，不是既有经济学指标**。产品与文档一律用「利润–工资背离度」，副标可注"媒体所称'幽灵 GDP'（该概念无学术定义）"。

**要测什么**：AI 降本使企业利润上升，但被替代的劳动力工资不涨，导致"产出增长、购买力萎缩"的错配。

```
profit_share = CP / GDP                    # FRED: CP（企业利润，税后）, GDP（名义）
wage_growth  = yoy(AHETPI_q)               # AHETPI 月频 → 季内三月均值 AHETPI_q，再取同比

d_profit = Δ4q(profit_share)               # 利润份额的同比变化（pp）
d_wage   = Δ4q(wage_growth)                # 工资增速的同比变化（pp，即二阶差分）
pwd      = z10(d_profit) − z10(d_wage)     # 两侧同为"变化率的变化"，同阶、无量纲

warning  = pwd ≥  1.5 且连续 2 个季度      # 利润在加速、工资在减速
inverse  = pwd ≤ −1.5 且连续 2 个季度      # 利润在减速、工资在加速（不是幽灵 GDP，不进 veto）
```

> **为什么两侧都取"变化率"（v0.5 修正，评审 M3）**：v0.4 用 `z10(profit_share)`（**水平**比）减 `z10(wage_growth)`（**增速**）——量纲不同阶，且 `profit_share` 长期有结构性上移（1947→ 约 8%→12%），`z10` 会把它读成"持续偏离历史"，即使工资增速完全正常，`pwd` 也长期偏正。**这会让指标在结构变化期自证成立**，恰好与"该警惕了"的叙事同向。改为两侧都取同比变化后，长期趋势被消掉，`pwd` 只在"利润率加速 + 工资减速"时才为正。产物写 `detrend_method="yoy_diff"`。
>
> **为什么去掉绝对值（评审 M4）**：`|pwd|` 让"利润低 + 工资高"与"利润高 + 工资低"同判 `warning`，而前者语义正好相反，且会被 §4.10 的 `veto` 误用。v0.5 拆成 `warning` / `inverse` 两态，**只有 `warning` 进 veto**。

产物：`theory_cycle.json#observables.profit_wage_divergence`

```json
{
  "schema": "pwd.v1",
  "as_of": "2026-09",
  "detrend_method": "yoy_diff",
  "min_obs": 44,
  "n_window": 40,
  "first_valid_as_of": "1975-03",
  "profit_share": 0.118,
  "d_profit_z": 1.70,
  "wage_growth": 0.031,
  "d_wage_z": -0.18,
  "z_sd": { "d_profit": 1.02, "d_wage": 0.87 },
  "pwd": 1.88,
  "state": "warning",
  "consecutive_quarters": 3,
  "interpretation": "利润份额在加速、工资增速在减速，需求端存在购买力缺口；若持续，AI 相关资产估值面临基本面修正压力。本指标为自建代理，非既有经济学指标。",
  "display_only": true,
  "degraded": null
}
```

规则：

- **数据前置（N6 必须先做）**：三条序列本仓**当前均未采集**（18 域 `SERIES` 里只有 `GDPC1` 实际 GDP 与 `CPIAUCSL`，无 `CP` / 名义 `GDP` / `AHETPI`）。需在 18 域 `fred_collector.SERIES` 与 `scheduler.default_tasks` 新增 `CP`（企业利润，税后）、`GDP`（名义 GDP）、`AHETPI`（平均时薪，总私人），并按 R15 同一路径用 `backfill_fred_series_to_dal.py --apply` 幂等回填 19 DAL（云端为唯一写入口，写前 `.backup`）；
- **fail-open（v0.5 新增，评审 E4）**：三条缺任一 → `degraded="pwd_data_missing"`、`pwd=null`、`state=null`，**不抛异常、不阻塞日更**：p1b 仍 `exit 0`，其余层产物**逐字节不变**。**不估算、不用 `GDPC1` 或 `CPIAUCSL` 顶替**（实际 GDP 与物价都不是该指标的口径）。这是三线 SPEC R6 的同一口径——一个 `display_only` 指标的缺失不得让整条链路停更；
- **月频→季频口径固定（评审 E6）**：`AHETPI_q = mean(AHETPI 该季三个月)`，再取同比；**不得**用季末月或季内三月同比的均值（三种口径结果不同，换口径须开 `pwd.v2`）；
- **最小样本（v0.6 新增，二轮 P1-4）**：`d_profit[t]` 需 `t ≥ 4`（4 季差分），`z10` 需 40 个 `d` → 第 44 个季度（index 43）即满足（`d[4..43]` 共 40 个）→ **`min_obs = 44` 季度（≈11 年）**（v0.7 修正 off-by-one）。不足时 `degraded="pwd_insufficient_history"`——与 `pwd_data_missing` **语义不同**（一个是"没有序列"，一个是"序列不够长"），不得混用。产物须同时输出 `n_window`（实际参与 z 的点数）与 `first_valid_as_of`，供 N-AC16 对齐复现起点；
- **`z10` 用在二阶量上的注意（二轮 P2-2）**：`d_wage` 是"增速的同比变化"，噪声显著高于水平量，40 点窗口的 sd 本身不稳。故产物必须输出 `z_sd`（两个 z 的实际分母 sd），供人工判断"这次 z 是不是被小 sd 放大的"；窗口暂定 10 年不变（改 20 年须开 `pwd.v2`）；
- **只展示，不进配置**（N-AC17）；它是 PJ-004（AI 资产回撤）的**前置预警**，不是触发条件；
- 窗口 `10 年` 固定不可配（可审计）；参数变化必须新开 `pwd.v2`。

### 4.8 窗口推演：**本仓实现**的三层定位（对周金涛推理结构的一种还原）

> **来源声明（必读，防"假借权威"）**
> 有原文依据的只有两件：①「大周期制约着次一级周期的表现，比如高度、表现形态」（tot-001/U1）；②2016 年判"衰退转萧条"、2019 年为机会、2019Q1 出现大底（事后复盘）。
> **「中周期底部 ±6 个月」这个具体判据是本仓推断，不是他的原话**——调研（RESEARCH / DISTILL-v2 / 14 张卡）中从未出现 `±6` 这一数字，也没有任何材料表明他按"三级逐级收窄"的显式流程推导。
> 因此本节每条规则必须标 `method_source ∈ {"原文","本仓推断"}`；本节所有窗口规则一律为 **`本仓推断`**，并带 `inferred_by_us: true`、`threshold_source: "convention"`。对外表述只能是"我们借用他的**分层思路**"，不能写成"复原了他的方法"。

```
L-长（康波）            定「性质」：萧条 → 只做反弹，不做趋势      [本仓推断]
   ↓ 收窄
L-中（朱格拉/库兹涅茨）  定「窗口」：中周期底部 ±6 个月 → 机会窗口  [本仓推断，±6 无出处]
   ↓ 收窄
L-短（基钦）            定「触发」：库存周期低点 → 具体时点        [本仓推断]
```

**事后相容性（不是因果证据）**：2016 判萧条 → 2019 判机会 → 2019Q1 大底，事后看与该三结构**相容**；但样本 n=1，且不能证明他当时即按此逐级推导——这三段话分属不同年份的不同表述，串成一条链是本仓的操作。

**窗口对象**（`windows.json`，append-only）：

```json
{
  "schema": "windows.v1",
  "entries": [
    { "id": "W-COMM-2030",
      "anchor_long": { "cycle": "kondratieff", "phase": "recovery" },
      "anchor_mid":  { "cycle": "juglar", "phase": "contraction",
                       "note": "商品产能周期以朱格拉设备投资为代理；2011 起的产能熊市于 2030 见底" },
      "asset": "COMM",
      "window": { "from": "2030-01", "to": "2030-12" },
      "claim": "商品进入产能周期上行（约 10 年）",
      "judge": { "series": "CRB 指数 / 铜价", "data_status": "needs_collection",
                 "rule": "价格与资本开支同向上行 ≥4 季度",
                 "baseline": "SAA 静态权重", "metric": "窗口内相对 SAA 的超额" },
      "linked_prediction": "PJ-005",
      "method_source": "本仓推断",
      "inferred_by_us": true,
      "threshold_source": "convention",
      "initial_status": "pending" }
  ]
}
```

**产物侧派生（唯一 score 定义，v0.6）**：`theory_cycle.json#nesting_view.windows[]` = 源条目原样 + 下述 `score`（只此一处定义，§3.2 不重复）：

```json
{ "id": "W-COMM-2030", "...": "源条目原样",
  "score": { "status": "pending", "hit_rate_eligible": false, "metric_value": null,
             "scored_at": null, "source": "predictions_ledger" } }
```

硬规则：

1. **每个窗口必须有 `anchor_long` + `anchor_mid`**（短层可空，短层只用于 trigger）——没有长层锚的窗口是"裸预测"，不许入库；
2. **窗口到期日必须与所挂台账的 `horizon_end` 对齐**（v0.5 修正，评审 E7）：v0.4 写 `to=2031-12` 而 `PJ-005.horizon_end=2030-12`，会出现"台账 2031 年初就判完、窗口要到 2032 才判"的时序矛盾。v0.5 统一为 `horizon_end`（`to` 可空 = 未定，但一旦 `linked_prediction` 有 `horizon_end` 则必须相等，N-AC26）；判据仍固定用相对基准（`baseline: SAA`），**不设绝对收益门槛**；
3. 一个窗口只能挂**一个资产大类**（8 类之一），不许挂"股票"这种模糊对象；
4. **单一评分源（v0.5 修正，评审 E3）**：`predictions_ledger.json` 是**唯一**评分写入方；`windows.json` 在日更链内**只读打开**，其状态字段叫 **`initial_status`**（预注册初始态，写入后不可改），活的状态与分数只是产物字段（`theory_cycle.json#nesting_view.windows[].score`），每次由脚本从台账**派生重算**，不回写源文件。窗口评分 = 台账到期结论 + 窗口内相对 SAA 超额（**超额只作展示，不参与触发**）。**触发条件（如 `PB-COMM-01`）一律读 `score.status`，禁止读 `initial_status`**（v0.6 修正，二轮 P1-3：否则又是一个永不触发的死代码）；
5. 窗口的 `judge.data_status` 必须与所挂台账条目**同类**（不得把 `manual_evidence` 的台账包装成"可自动评分窗口"）；`needs_collection` 的窗口在序列入仓前 `status` 恒 `pending`，且**不产生 `hit_rate`**；
6. **每条窗口必须标来源**：`method_source` + `inferred_by_us` 为必填；`method_source="原文"` 时必须同时给 `citation`（`tot-0xx` 卡号或研报表号）。`±6 个月` 这类数字化判据若为 `本仓推断`，**禁止**在文档、前端、对客表述中出现"周金涛认为…"的句式。

### 4.9 配置映射：质量决定胆量，不决定方向

窗口/台账的命中率**只影响"敢偏离多少"，不影响"往哪偏"**：

```
hit_rate = hit / (hit + miss)           # 只统计：data_status=in_warehouse 且已到期
                                        # 且 source_cycle != "kondratieff" 且未标 exclude_from_hit_rate
n        = hit + miss                    # manual_evidence 与康波相关条目一律不计入

tier_A: hit_rate ≥ 0.60 且 n ≥ 5                 → cap_multiplier = 1.00
tier_B: 0.45 ≤ hit_rate < 0.60                   → cap_multiplier = 0.75
        或 hit_rate ≥ 0.60 但 3 ≤ n < 5          → 同上（样本不够不给满格）
tier_C: hit_rate < 0.45 或 n < 3                 → cap_multiplier = 0.50
        （当前 n = 0 → hit_rate = null → 恒为 tier_C）

cap 恒 = 5pp，投影**不动**                 # 配置表 AC-A4 保持成立
suggested_band_cap = 5pp × cap_multiplier  # 仅前端"建议偏离幅度"展示，不参与任何计算
Δ 的符号与大小仍由偏离矩阵与 λ 决定         # 不改方向（direction 恒 null）
```

**为什么乘数不落在 `cap` 上（v0.4 修正，评审 E2）**

v0.3.1 写的是 `effective_cap = 5pp × cap_multiplier`，有两个硬问题：

1. **与配置表 AC-A4 互斥**：该 AC 断言 `max abs(target − saa) ≤ cap(=5) + 0.05`，即运行期 `cap` 恒为 5；若乘数写进 `cap`，tier_C 时实跑 2.5，两条 SPEC 的验收不可能同时通过，且配置表全部算例（Σ、`taa_neutral`、BOND −0.11）都要重算；
2. **事实上是恒定减半器**：按 §4.6 的诚实标注，当前只有 `PJ-003` 可自动评分（`n = 0`），而 tier_A 需 `n ≥ 5`、最长一条预测 2030 到期——`cap_multiplier` 在 2030 年前**不可能**离开 0.50。若把它写进 `cap`，等于永久把预算硬顶砍半，与"保守"的设计意图不符（那是瘫痪，不是保守）。

所以 v0.4 把它降级为**展示层派生量**：`cap` 永远是 5pp，`suggested_band_cap` 只告诉用户"按当前预测质量，建议偏离别超过多少"。**预测质量不进入任何预算约束**——这与"预测不进权重"（N-AC15）是同一条原则的延伸。

**为什么这样设计**：若用命中率调方向，一旦预测系统性错误，配置会**偏错**；用命中率调"建议幅度"，最坏结果是"建议更保守、更接近 SAA"——**错也错得安全**。

产物：`allocation_plan.json#constraints.display` 增 `cap_multiplier` / `window_tier` / `hit_rate` / `suggested_band_cap`（只读展示，来源为台账）；`constraints.cap` 不得被本 SPEC 修改（N-AC19）。

**封口清单（v0.5 新增，评审 E9）**：`cap_multiplier` **只**派生 `suggested_band_cap` 这一个展示字段。以下四者**一律不变**，实现不得"顺手一起缩放"：

| 参数 | 含义 | 本 SPEC 是否可改 |
|---|---|---|
| `constraints.cap` | 单期偏离硬顶 5pp | **否**（恒 5） |
| `constraints.cell_cap` | 单资产单次变动上限 4pp | **否** |
| `constraints.invariant` | `Σabs(Δ)` 上限 8pp | **否** |
| `constraints.rel_cap` | 相对偏离上限 50% | **否** |
| `params_version` | 参数版本号 | **否**（乘数不是参数，是台账派生量） |

> 若把 `invariant` 一起缩放（看似"更保守"），会破坏预算中性投影的另一条硬约束，使配置表 AC-A11（`Σ|Δ| ≤ invariant`）在实跑中与文档不一致——这正是"改一个数顺手改一片"的典型事故。

### 4.10 操作剧本（playbook，不含指令）

窗口兑现后"该做什么"，落为**剧本**而非指令：

```json
{
  "id": "PB-COMM-01",
  "trigger": "W-COMM-2030 状态转为 hit，且 COMM 产能周期由人工签署确认",
  "action": "提案将 COMM 由 4% 上调至 6%",
  "limits": { "per_step_pp": 2, "per_quarter_times": 1, "requires_saa_version_bump": true,
              "absolute_weight_cap": 0.08, "relative_pp_cap": 4.0 },
  "veto": ["pwd.state == warning",
           "constraint.tier == \"strong\" and kondratieff.phase == \"depression\""],
  "forbidden": ["买卖时点", "具体标的", "杠杆", "仓位指令"]
}
```

规则：

- 剧本**只描述"若 A 则提案 B，上限 C，否决 D"**，不含价格、不含买卖点、不含杠杆、不含标的；
- **两个上限必须分开写（v0.5 修正，评审 E8）**：`absolute_weight_cap = 0.08` 是 COMM 的**绝对权重上限**；`relative_pp_cap = 4.0` 是**相对 SAA 的偏离上限（pp）**。v0.4 的「硬顶 8%」两个都能解释，而配置表里还有 `cell_cap=4` 与 `invariant=8` 两个"4/8"，极易串。执行时取**更严者**：`Δ ≤ min(per_step_pp, relative_pp_cap, cell_cap)` 且 `target ≤ absolute_weight_cap`；
- 每次执行必须**人工签署**并升 `saa_version`（因为改的是 SAA，不是 TAA）；
- `veto` 条件任一成立 → 自动否决且不允许绕过（写死在代码）；
- **`veto` 只能引用"取值可变"的字段**：禁止引用契约里的恒定常量。反例（v0.3.1 实际写错的那条）：`kondratieff.disputed == true` —— 该字段在 `theory_contract.v1.json#/cycles/kondratieff/phase_table/disputed` 中**恒为 `true`**（它是"第五次康波两版分期永久并存"的结构性标记，按设计永不变），一旦写进 `veto`，`PB-COMM-01` 从上线第一天起就静默永不触发，且不报错（N-AC24）。若确需表达"分期未收敛"，只能引用可收敛字段（如 `ratio_check.ratio_verdict`，其四态会随数据变化）；
- **不接 11 域**：剧本的产物是"提案"，人看、人执行、人负责。

---

## 五 · 与已有两份 SPEC 的接口

| 对象 | 接口 | 约束 |
|---|---|---|
| **三线** | 只读 `cycles.<layer>.three_line` 的 `phase_deg` / `phase` / `credibility` | 不重算、不改 `applied`；`nesting_view` 缺失不影响三线（N-AC5） |
| **配置表** | 可选读 `nesting_view.resonance.pairs`，取与康波相关的 3 条 `label` 拼成表 B 的**展示字段** `band.resonance_note`（如「康波-朱格拉 同段；康波-基钦 异段」） | **不得**进入 `ΣλΔ`（N-AC7）；康波 λ 保持 0；v0.5 起无汇总 `score` 可读 |
| **契约** | 不改 `allowed` / `forbidden`；`ratio` 双口径写在本产物而非契约 | N-AC9 |
| **前端** | `curves` Tab 内新增"四周期嵌套"子区 | **不新增 Tab**（N-AC6） |

---

## 六 · 前端（`curves` 内新增子区）

| 模块 | 内容 | 数据 |
|---|---|---|
| M1 相位条 | 4 条水平轨道，标当前位置 + **半段标记**（前半 / 后半，`phase_half`），**不画涨跌箭头** | `layers[]` |
| M2 共位矩阵 | 4×4 网格（对角线置灰），悬停显示 `pos_gap` 与 `same_half` | `resonance.pairs` |
| M3 约束提示条 | 按 `tier` 取色（strong=琥珀 / medium=蓝 / weak=灰），显示 `note` | `constraint` |
| M4 双口径徽标 | 按 `ratio_verdict` 四态显示：「偏向 6 口径」/「偏向 9 口径」/「两版分不出」/「两版皆违例（告警）」；**覆盖规则**：`verdict_stable=false` 时一律显示「**结论不稳（依赖康波分期口径）**」，优先级高于四态文案（v0.7 明确，三轮 P2-3） | `ratio_check.ratio_verdict` / `sensitivity` |

固定文案（不得改写）：

- 子区标题下：「四层相位并列展示，**不构成调制关系**；约束仅作预期管理提示。」
- M1 下方：「半段标记表示"走到自身周期的前半/后半"，**不表示涨跌方向**。」
- M2 下方：「共位为几何量：各层 0 点由各自台账定义，不共享日历锚，**不表示统计相关性**。」
- M3 下方：「档位无系数、不参与计算；依据为周金涛『制约高度与形态』的定性表述。」

---

## 七 · 门禁与验收（N-AC）

| AC（**编号冻结**：已发布编号不复用，新增一律加后缀 b/c/d） | 判据 | 方式 |
|---|---|---|
| N-AC1 | `nesting_view` 存在且过 `nesting_view.v1` schema | jsonschema |
| N-AC2 | `layers[]` 的 `phase` / `phase_deg` / `direction` 与三线产物**逐字段一致**（`direction` 同为 `null`，不得出现 `"up"`/`"down"`）；`phase_half` 与 `phase_deg` 自洽（`pos<0.5 → "first"`） | 单测比对 |
| N-AC3 | `resonance.pairs` 恰 6 条、`(a,b)` 无重复、`same_half` 与两层 `phase_half` 自洽；产物中**不存在** `align` / `score` / 总标签键（v0.5 删除汇总分）；`metric_kind=="geometric"` 且 `threshold_source=="convention"` | 单测 |
| N-AC4 | `constraint` 中**不存在** `factor` / `multiplier` / `cap_pct` / `amplitude_scale` 等数值键 | grep 断言 |
| N-AC5 | 关闭 `nesting_view`（`enabled=false`）时 `theory_cycle.json` 除本键外逐字节相同 | 单测（对照） |
| N-AC6 | `CycleTab` 仍为 6 值；嵌套子区只在 `curves` 内 | 类型断言 |
| N-AC7 | `allocation_plan.json` 的 `taa_raw` 计算路径不引用 `nesting_view`（`grep nesting` 于 `asset_alloc.py` 为 0 命中，或仅注释） | grep |
| N-AC8 | `transition_log.json` 只增不改（entries 的 `id` 集合单调增长）；且产物中不存在"下次质变年份"字段 | 单测 + grep |
| N-AC9 | `git diff theory_contract.v1.json` 为空 | CI |
| N-AC10 | 文案词表检查：不含「必然」「一定」「将会涨」「目标价」 | grep 词表 |
| N-AC11 | 判据为**均长比 + 四态 + 敏感性**：合成 `r=0.13` → `inconclusive`；`r=0.20`（分母稳定）→ `supports_6`；`r=0.08` → `supports_9`；`r=0.30` → `both_violation`（告警）；实测 `r=0.1596` → `ratio_verdict_raw="supports_6"` 但 `verdict_stable=false` → 最终 `inconclusive`；产物**不含** `ratio_ambiguous` 键 | 单测（五组固定输入 + 反向断言） |
| N-AC11b | `selfcheck` 三层的 `dev` 与 `counts × mean_period / span` 自洽（误差 ≤1e-3）；`dev>0.35` 置 `suspicious=true`，`0.30<dev≤0.35` 置 `near_threshold=true`（只标注不告警）；实测库兹涅茨 `margin=0.070`、`near_threshold=false` | 单测 |
| N-AC12 | `/api/cycle/theory` 返回 `data.nesting_view` 与 `data.observables`（v0.6 起白名单含两项，与 N6 对齐），字段与产物一致 | 集成测试 |
| N-AC13 | 台账每条必须有 `horizon_end` + `judge.series` + `judge.rule` + `judge.data_status`，缺一即 schema 失败；`data_status ∈ {in_warehouse, needs_collection, manual_evidence}`；`manual_evidence` 必须带 `evidence_url` 与 `approved_by` | jsonschema + 枚举 |
| N-AC14 | `status` 只允许 `pending→hit/miss`，且必须由评分脚本写入并带 `approved_by`；人工直改视为失败 | 单测（篡改检测） |
| N-AC14b | **判据可达性**：`judge.rule` 引用的字段必须在产物中存在且**取值可变**（不得恒 `null` / 恒常量）；黑名单含 `direction`（p1b 恒 `null`）。实现须对每条 `judge.rule` 做字段解析 + 域枚举 | 单测（契约/产物域枚举） |
| N-AC14c | `hit_rate` 计算排除 `source_cycle=="kondratieff"` 与 `exclude_from_hit_rate==true` 的条目；把 `PJ-002` 改为 `in_warehouse` 后 `hit_rate` **不变** | 单测（对照） |
| N-AC15 | `asset_alloc.py` 对 `predictions_ledger` 的引用数为 0 | grep |
| N-AC16 | 三序列入仓后，`pwd` 可由 `CP` / `GDP` / `AHETPI` 逐季复现（同输入同输出，误差 ≤1e-9）；任一缺失时产物必须 `degraded="pwd_data_missing"` 且**不含** `pwd` 数值（不得用 `GDPC1`/`CPIAUCSL` 顶替）；且 `display_only=true` | 单测（重算对照 + 缺数据态） |
| N-AC17 | `pwd` 在 `asset_alloc.py` 中出现次数为 0；`ΣλΔ` 计算路径 grep `profit_wage` 为 0 命中 | grep |
| N-AC18 | `windows.json` 每条必须同时有 `anchor_long` 与 `anchor_mid`，缺一则 schema 失败；`judge.series` / `judge.rule` / `judge.data_status` / `window.from` 不得为空（v0.5 去掉原引用的 `horizon_end`——该字段属台账，不在窗口文件里）；`judge.data_status` 必须与 `linked_prediction` 同类 | jsonschema |
| N-AC19 | `constraints.cap` 恒为 5（与关闭本 SPEC 时逐字节相同）；`cap_multiplier` / `suggested_band_cap` 只出现在 `constraints.display`；`cell_cap` / `invariant` / `rel_cap` / `params_version` 与关闭本 SPEC 时逐字节相同；`taa_raw` / `taa_neutral` / `deltas` / `target` 亦同；`direction` 恒 `null` | 单测（对照） |
| N-AC20 | playbook 条目中不存在买卖时点、具体标的、杠杆、仓位比例指令（`forbidden` 清单词表 grep 命中 0） | grep 词表 |
| N-AC21 | **单一评分源**：`windows.json` 在日更链内以只读方式打开（单测注入写钩子即失败）；源文件状态字段名为 `initial_status`，产物侧为 `score.status`；所有触发条件（`PB-*`）只读 `score.status`，grep `initial_status` 于剧本代码为 0 命中 | 单测（只读 + 派生 + grep） |
| N-AC22 | `hit_rate` / `cap_multiplier` 只消费 `data_status=in_warehouse` 的到期条目；把任一 `manual_evidence` 条目改判后 `hit_rate` **不变**（证明未混算） | 单测（对照） |
| N-AC23 | `data_status=needs_collection` 的条目 `status` 恒为 `pending`；即使人工写入 `hit`，评分脚本必须拒绝并记 `rejected_reason` | 单测（篡改检测） |
| N-AC24 | playbook 的 `veto` 不得引用恒定常量：黑名单含 `kondratieff.phase_table.disputed`（契约内恒 `true`）；实现须枚举契约域，断言被引用字段存在至少两个可能取值 | 单测（契约域枚举） |
| N-AC25 | `windows.json` 每条必须有 `method_source` + `inferred_by_us`；`method_source="原文"` 时必须有 `citation` 且能解析到 `tot-0xx` 卡号或研报表号 | jsonschema + 引用校验 |
| N-AC26 | 窗口 `window.to` 必须等于所挂台账条目的 `horizon_end`（有 `linked_prediction` 时；不等即 schema 失败） | jsonschema + 交叉校验 |
| N-AC27 | `pwd` 两侧同阶：`detrend_method=="yoy_diff"` 必填，且产物**不含** `profit_share_z` / `wage_growth_z`（仅保留水平值供展示）；`state ∈ {warning, inverse, normal}`，`inverse` 不得出现在任何 `veto` 中 | 单测 + grep |
| N-AC28 | `pwd` 缺数据态下 p1b `exit 0`，且 `theory_cycle.json` **除 `observables` 键外**其余键集与值完全相同；`observables` 允许整体缺失（v0.7 明确，三轮 P2-4） | 单测（fail-open） |

---

## 八 · 分期

| 阶段 | 内容 | 改动 | 前置 |
|---|---|---|---|
| **N0** | 本 SPEC + RESEARCH | 62 | —（本轮） |
| **N1** | `p1b` 输出 `nesting_view`（相位读取 + 共振 + 主导 + 约束档 + 双口径） | 40（p1b，归三线 P9） | 三线 P1 完成 |
| **N2** | `/api/cycle/theory` 白名单加 `nesting_view` + `curves` 内嵌套子区 | 3.1 | N1 |
| **N3** | `transition_log.json` + 人工签署流程 + 双口径校验接入 | 40 | N1 |
| **N4** | 影子观察：记录 6 条对的 `label`（同段/异段）与随后 3 个月各资产**收益波动幅度**，**只记录不判定**（不记录涨跌方向） | 40 runtime | N2 |
| **N5** | `predictions_ledger.json` + `score_predictions.py` 到期评分；"幽灵 GDP"代理指标（利润–工资背离度 `pwd`）立项调研 | 40 | N1 |
| **N6** | 18 域新增采集 `CP` / `GDP` / `AHETPI`（幂等回填 19 DAL）→ `observables.profit_wage_divergence`（`pwd` 背离度 + 告警状态）写入 `theory_cycle.json`；`/api/cycle/theory` 白名单加 `observables` | 18 + 40 + 3.1 | N5 |
| **N7** | 补采 `CRB` / 铜价 / `NVDA`·`QQQ` 日线（`needs_collection` → `in_warehouse`）→ `windows.json` 三层定位（`anchor_long` + `anchor_mid` + 短周期触发）+ 窗口评分写入 `score`；`cap_multiplier` 按 `hit_rate` 分档接入配置表的**展示层** `constraints.display.suggested_band_cap`（`cap` 恒 5pp 不动） | 18 + 40 | N6 + 配置表 R1 |
| **N8** | 操作剧本 playbook（`PB-*`）：触发条件 = 窗口 hit + 人工签署，只给提案档位与否决项，无买卖指令 | 3.1 | N7 |

> N4 明确"只记录不判定"：共振与波动的关系样本太少（每层一年才走几度），任何显著性检验都会失败。记录的目的是积累案例，不是产出结论。

---

## 九 · 风险

| # | 风险 | 处置 |
|---|---|---|
| R1 | 被读成"康波在调控小周期" | `display_only: true` + 无系数断言（N-AC4）+ 文案"不构成调制关系" |
| R2 | 共振矩阵被当成交易信号 | 不输出方向、不给阈值、不进配置；N4 只记录 |
| R3 | 双口径被当成"契约出错了" | 明确写：6 是熊彼特口径、9 是周金涛口径，两者各有出处，契约不改 |
| R4 | 质变台账被用来预测 | N-AC8 断言产物无"下次质变年份"字段；文案固定"事后确认" |
| R5 | 约束档被追问"到底限制多少" | 回答：原话无系数，给系数即发明；档位只决定文案与颜色 |
| R6 | 康波 `disputed=true` 使约束不可信 | `constraint.evidence_level=C` 且 `historical_n` 显式披露（通常 n≤3） |

---

## 十 · 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.1 | 2026-12-20 | 首稿：四层视图模型（L0 叙事 / L1 相位 / L2 关联 / L3 约束）；`nesting_view` 并入 `theory_cycle.json` 顶层；共振矩阵按"相对位置"而非角度换算；主导层按观察视角而非单一答案；约束只给定性档位与固定文案（无系数）；双口径（6/9）并行校验；质变台账 append-only 且禁止预测；N-AC1–N-AC12；N0–N4 分期 |
| **v0.2** | **2026-12-20** | **新增 §4.6 预注册预测台账**：把"不做时点预测"改为"禁止无判据的预测"——`predictions_ledger.json`（append-only，人工预注册，判据必须用仓内已有序列，到期自动评分，预测不进权重）；2028–2030 推演拆解为 PJ-003/004/005 三条可评分假设；驳回"AI→铜成倍"（IEA/美银：2030 年 AI 数据中心仅占全球铜需求约 2%）与"15% 渗透率"（无出处，罗杰斯为 16%）；"幽灵 GDP"登记为 N5 观察指标；新增 N-AC13–A15、N5 分期 |
| **v0.3** | **2026-12-20** | **新增 §4.7 幽灵 GDP 背离度**（`profit_share=CP/GDP`、`wage_growth=yoy(AHETPI)`、`pwd=z10(profit_share)−z10(wage_growth)`，连续 2 季 `abs(pwd)≥1.5` 判 warning，`display_only`）；**§4.8 窗口推演三层定位**（长周期定性质 → 中周期定窗口 ±6 月 → 短周期定触发，`windows.json` 含 `anchor_long`/`anchor_mid`/`linked_prediction`）；**§4.9 配置映射「质量决定胆量」**（`hit_rate` 分 tier_A/B/C → `cap_multiplier` 1.00/0.75/0.50，`effective_cap=5pp×multiplier`，只改 cap 不改方向）；**§4.10 操作剧本**（`PB-COMM-01`，触发=W-COMM-2029 hit + 人工签署，4%→6%，硬顶 8%，`veto`/`forbidden` 双清单禁买卖时点与标的）；新增 N-AC16–N-AC21、N6–N8 分期 |
| **v0.3.1** | **2026-12-20** | **判据可评分性诚实化**（自查修正）：v0.3 初稿把 `CP` / `GDP` / `AHETPI` / `CRB` / 铜价当作"仓内已有序列"，实际 18 域 `SERIES` 中只有 `GDPC1` 与 `CPIAUCSL`，`AHETPI` / `CP` / 名义 `GDP` / 铜价均**未采集**。修正三处：①§4.7 增「数据前置」硬规则（三条序列须先由 18 域采集并幂等回填 19 DAL，缺任一 `degraded="pwd_data_missing"`，**禁止**用 `GDPC1`/`CPIAUCSL` 顶替）；②§4.6 判据新增 `judge.data_status` 三态（`in_warehouse` 自动评分 / `needs_collection` 采集前恒 `pending` / `manual_evidence` 人工留证且**不计入 `hit_rate`**），并诚实披露当前**仅 PJ-003 可自动评分**，故 `hit_rate=null → tier_C → cap_multiplier=0.50`；③§4.9 补齐 tier 边界缺口（`hit_rate≥0.60` 但 `3≤n<5` 落 tier_B）；新增 N-AC22–N-AC23；N7 增补采前置 |
| **v0.4** | **2026-12-20** | **首轮评审 P0 × 5 全修**（[REVIEW](./docs/REVIEW-SPEC-62-四周期嵌套融合-v0.3.1.md)）：**①C1** `layers[].direction` → `phase_half ∈ {first,second}`，`direction` 恢复恒 `null`（对齐 p1b `direction_policy` 红线）；`align` → `same_half`，label 改「强共位/同段/异段」，§4.2 增几何量声明。**②C2** §4.8 标题改「本仓实现」，增来源声明（`±6 个月` 系本仓推断、调研无此数字），windows.json 增 `method_source`/`inferred_by_us`/`threshold_source`，新增硬规则 6 与 N-AC25。**③E1** `PB-COMM-01` 的 `veto` 去掉恒 `true` 的 `kondratieff.disputed`，改为 `constraint.tier=="strong" and kondratieff.phase=="depression"`；新增「veto 不得引用恒定常量」规则与 N-AC24。**④E2** `cap_multiplier` 不再写 `constraints.cap`（cap 恒 5pp，保配置表 AC-A4 成立），降级为展示层 `suggested_band_cap`，并披露"n=0 时乘数长期锁 0.50"这一事实；N-AC19 改写为"`cap` 与四个偏离字段逐字节不变"。**⑤M1** §4.5 双口径算例按实测重算（`juglar=8` → 两版均 pass → `ratio_ambiguous=false`），增"可分辨区间"表与 M2 已知局限说明；N-AC11 改为双固定输入（4→true / 8→false）。**⑥附带**（C3，原列 P2）：因 §4.1 新声明"不表示涨跌"，旧 `tier_note`「反弹而非反转 / 有限上行 / 正常上行」会与正文自相矛盾，故一并改为"文献口径…（本仓未验证）"，schema `constraint.note` 同步。⚠ 仍未修：P1 × 8（M2/M3/M4/M5/E3/E4/E5/E7）、P2 × 8 |
| **v0.5** | **2026-12-20** | **首轮评审 P1 × 8 全修 + P2 × 9 收敛**。P1：**M2** §4.5 判据由"轮数比"改**均长比**（`r = mean.juglar/mean.kondratieff`，与样本跨度无关），实测 `r=0.1596` → 按 6 pass / 按 9 violation → `ratio_ambiguous=true`；新增层内自洽 `selfcheck`（`counts×均长 vs 跨度`，三层 `dev` 0.280/0.151/0.008）替代原恒告警；**M3** `pwd` 两侧统一为同比变化（`d_profit` / `d_wage`），消掉利润率结构性上移导致的自证；**M4** 去绝对值，拆 `warning`（`pwd≥1.5`，进 veto）/ `inverse`（`pwd≤−1.5`，不进 veto）；**M5** `resonance` 增 `metric_kind=geometric` / `threshold_source=convention`；**E3** 单一评分源（台账唯一写入，`windows.json` 只读，`score` 为产物派生字段）；**E4** §4.7 增 fail-open（缺数据 p1b 仍 `exit 0`、其余键逐字节不变）；**E5** §3.2 增 `windows[]` 与 `score` 结构，N-AC18 改校验实际存在的 `window.from`；**E7** `W-COMM-2029` 窗口 `to` 由 `2031-12` 对齐为 `2030-12`（= `PJ-005.horizon_end`），新增 N-AC26。P2：**M6** 删 `resonance.score` 与总标签（6 对共享节点、不可独立平均），只留 6 条对；**M7** 主导层依据改"1 年内只有基钦能完成可辨识阶段转换"；**E6** 固定 `AHETPI` 月→季为"季内三月均值后取同比"；**E8** 剧本上限拆 `absolute_weight_cap=0.08` / `relative_pp_cap=4.0` 并注明与 `cell_cap`/`invariant` 取更严者；**E9** 增"封口清单"表（`cap`/`cell_cap`/`invariant`/`rel_cap`/`params_version` 一律不改）；**C5** 全线改称「利润–工资背离度（自建代理）」；**C6** AI 铜需求两数标清全球/中国分母，§1.1「解决」改「并行校验」。新增 N-AC11b / N-AC26 / N-AC27 / N-AC28 |
| **v0.6** | **2026-12-20** | **二轮评审 P0 × 2 / P1 × 5 / P2 × 5 全修**（[REVIEW2](./docs/REVIEW2-SPEC-62-四周期嵌套融合-v0.5.md)）。**P0-1** `PJ-003.judge.rule` 由 `direction=down`（p1b 恒 `null`，死代码）改为 `kitchin.phase ∈ {passive_destock, active_destock} 且 juglar.phase == contraction`；新增 §4.6 硬规则 5「判据字段必须可达」与 N-AC14b（黑名单含 `direction`）。**P0-2** 删 `ratio_ambiguous`，改四态 `ratio_verdict ∈ {inconclusive, supports_6, supports_9, both_violation}`，N-AC11 重写并反向断言产物不含旧键。**P1-3** `mean_period_years` 拆 `data_derived` / `prior`，新增 `sensitivity`（分母扫 `[45,60]`，`flip_at=53.9`，`verdict_stable=false`）→ 点估计 `supports_6` **降级为 `inconclusive`**（结论不稳不许给结论），另存 `ratio_verdict_raw`。**P1-4** §3.2 的 `windows` 改为指向 §4.8 单一 schema 定义。**P1-5** `status` → `initial_status`（源文件不可改）+ `score.status`（产物派生），触发只读后者，N-AC21 增 grep 断言。**P1-6** `pwd` 增 `min_obs=45` / `degraded="pwd_insufficient_history"` / `n_window` / `first_valid_as_of`。**P1-7** `W-COMM-2029.anchor_mid` 由契约外 `commodity_capex` 改为契约内 `juglar`（注明产能周期以设备投资为代理）。**P2** §4.1 补 `asymmetry_prior` 前瞻约束（分界应读 `r/(1+r)`）；`pwd` 增 `z_sd` 提示二阶量噪声；`selfcheck` 阈值 0.30→**0.35** 并加 `margin` / `near_threshold`；N-AC12 白名单加 `observables`；**补首轮 C4**（§4.6 硬规则 6 + N-AC14c：`source_cycle=="kondratieff"` 或 `exclude_from_hit_rate` 的条目不进 `hit_rate`，`PJ-002` 已标永久排除） |
| **v0.7** | **2026-12-20** | **三轮复核 P1 × 3 / P2 × 6 全修**（[REVIEW3](./docs/REVIEW3-SPEC-62-四周期嵌套融合-v0.6.md)）。**P1-1** `W-COMM-2029.window.from` 由 `2029-01` 改为 **`2030-01`**：原值让"长层锚（`anchor_long.phase=recovery`）"在窗口起点尚未成立（契约 `phase_table` 萧条 2019–2030），且 2029 年实际 `phase=depression` 会被 `PB-COMM-01` 自己的 veto 否决——窗口 hit 与剧本否决同时成立的悖论。**P1-2** §3.2 的 `windows` 由字符串恢复为**数组** `[]`（v0.6 把"引用"写成了"值"，会让 N-AC1 schema 因类型不符失败），元素 schema 只留 §4.8 一处。**P1-3** 删 `score.baseline`（与 `judge.baseline` 双字段且措辞不同，同二轮 `status` 双源之误），展示时从 `judge.baseline` 派生。**P2-1** `min_obs` 45→**44**（`d_profit[t]` 需 `t≥4`，`d[4..43]` 恰 40 个）。**P2-2** §4.5 补注 `supports_9` 近乎不可达（契约带通推出 `r∈[0.117,0.244]`，按 9 pass 需 `r≤0.156`，仅双边界可达）→ 9 口径只能被证伪。**P2-3** §六 M4 明确 `verdict_stable=false` 覆盖四态文案。**P2-4** N-AC28 改为"除 `observables` 外键集与值相同，`observables` 允许缺失"。**P2-5** §七 AC 表头加"编号冻结，新增用后缀"约定。**P2-6** §4.5 `selfcheck` 补 `dev≤0.30 → normal` 三档完整。**顺带**：窗口 id 由 `W-COMM-2029` 改 `W-COMM-2030`（起点后移一年，避免"名字 2029、窗口 2030"的错位），`PB-COMM-01.trigger` 同步 |
