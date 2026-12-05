# SPEC — 29 PM 共识校准与交叉验证（v0.1）

> **状态**：v0.1 设计 + 落地稿；**只读、shadow、不注入 M1、不 live**。
> **日期**：2026-12-05
> **范围**：29-事件驱动策略系统、19-数据访问层（只读）
> **关联**：
> - `SPEC-29-PM准确性与预期差-N4-v0.1.md`（N1.5 校准、N4 共识/PM 预期差，见其 §15）
> - `event_driven/pm_calibration.py`、`event_driven/pm_expectation_gap.py`
> - `scripts/pm_n4_expectation_gap.py`（产出带 `p_pm/p_cons/outcome_label` 的行）

---

## 0. 一句话结论

PM 价格是市场对「命题为真」的**隐含共识概率** `p_pm`；分析师共识经正态近似可翻译成同口径 `p_cons`；结算结果 `y` 是唯一标签。本 SPEC 把 `p_sys × p_pm × p_cons × y` 放进**同一坐标系**，回答三个可证伪问题：

1. **PM 是否比分析师共识更准**（Brier / Brier Skill / ECE 对照）；
2. **PM 与共识分歧时谁更准**（按 `|p_pm − p_cons|` 分桶的命中率与 Brier）；
3. **我方 `p_sys` 是否优于两者**（若 `p_sys` 可取；否则明确降级，禁止用 `p_cons` 冒充）。

N4 v0.1 已实测：云端有效配对仅 36（NFP 34 / CPI 2），`Brier(p_pm)=0.1809`、`Brier(p_cons)=0.2109` 均**劣于**基准 `0.1389`，两路都未过门禁。本 SPEC 不重复"N4 已证伪"的部分，只新增**四对象校准与交叉验证**口径，并补齐 `p_sys` 缺口。

---

## 1. 四对象定义

| 对象 | 含义 | 来源 | 现状 |
|---|---|---|---|
| `p_pm` | 事件前 PM 隐含概率（命题 YES） | N1/N4 行 `p_pre`；云端 `pm_proposition_link.p_pre` | 已有 |
| `p_cons` | 分析师共识隐含概率（命题 YES） | `pm_expectation_gap.consensus_prob` / `fedwatch_prob` | 已有（覆盖不足） |
| `p_sys` | **我方**对同一命题的 YES 概率 | 策略只输出方向/score，**目前无命题概率** | **缺口（本 SPEC 定义取数）** |
| `y` | 结算 / 新闻规则标签 | N1 `outcome_label` / `news_rule_label` | 已有 |
| `p_base` | 样本基准率 `mean(y)` | 由 `y` 现算 | 已有 |
| `p_mix` | `(p_pm + p_cons)/2` | 诊断量，**不是模型** | 新增 |

方向口径统一沿用 N4 §5.2：`above/hike → p`，`below/cut → 1−p`，`hold → 0.5`，`between/exact → 不进入方向检验`。

---

## 2. `p_sys` 缺口与三级取数（本 SPEC 的核心约束）

29 现有 `MacroView` / `direction_fusion` / `conviction_scorer` 输出的是**资产方向与强度**，不是"命题 YES 的概率"。**禁止**把方向分数线性映射成概率后当作真实 `p_sys`。取数按优先级：

| 级别 | 条件 | 允许用途 | 报告标注 |
|---|---|---|---|
| **L1 显式概率** | 存在真实 artifact，逐事件给出 `p_sys` | 进入三路校准与全部门禁 | `p_sys_source=artifact`, `is_real=true` |
| **L2 校准映射** | 有逐事件 score，且用**样本外（expanding）**拟合 score→p | 进入三路校准；全样本拟合禁用 | `p_sys_source=platt_oos` |
| **L3 方向降级** | 只有方向（long/short/neutral）或胜负信号 | **仅**方向一致率；不报 Brier、不进 G-PMC-2/3 | `p_sys_source=direction`, `degraded=true` |
| 无 | 以上都不可得 | 只做两路（`p_pm` vs `p_cons`）交叉验证 | `p_sys_source=none`, `p_sys_unavailable` |

硬约束：

- `--p-sys-fixture` 一律视为 **mock**（`is_real=false`），**禁止**通过任何门禁，只用于本地打通流程；
- **禁止**用 `p_cons`、`p_pm`、`y` 反推或填充 `p_sys`；
- 缺少真实 `p_sys` 时，门禁结论必须是 `p_sys_unavailable`，不得把两路结果包装成"我方模型有效"。

---

## 3. 指标定义

### 3.1 三路校准（复用 `pm_calibration.summarize_calibration`）

对每个信号 `s ∈ {p_sys, p_pm, p_cons, p_mix, p_base}` 在**同一批有效样本**上报告：

```
n, base_rate, mean_p, brier, brier_skill, logloss, ece,
calibration_slope, calibration_intercept,
accuracy@0.5, majority_accuracy, reliability(bins)
```

比较必须**同批样本**（相同 `n`），禁止不同样本各报各的。

### 3.2 两两 Brier 对照

```
ΔBrier(A,B) = Brier(A) − Brier(B)
```

- `ΔBrier(p_pm, p_cons) < 0`：PM 更准；
- `ΔBrier(p_sys, p_pm) < 0`：我方更准；
- 同时报 `Brier(p_base)`，任何信号若劣于基准即**无增量信息**。

### 3.3 分歧分桶（交叉验证核心）

按 `gap = |p_pm − p_cons|` 分桶：`[0,0.05)`、`[0.05,0.15)`、`[0.15,0.30)`、`[0.30,1]`。每桶报告：

```
n, mean_gap,
hit_pm   = 命中率(argmax(p_pm,1−p_pm) == y),
hit_cons = 命中率(argmax(p_cons,1−p_cons) == y),
brier_pm, brier_cons,
edge     = hit_pm − hit_cons      # >0 表示分歧时 PM 更准
```

- 仅当桶内 `n≥30` 才解释；`n<30` 只列数。
- `edge` 需 bootstrap 95% CI；CI 跨 0 视为不显著。

### 3.4 稳定性

- expanding windows（0.25/0.5/0.75/1.0）逐窗 `ΔBrier` 与 `sign`；
- leave-one-entity-out / leave-one-period-out，符号不得翻转；
- 多信号/多桶 → BH 校正。

### 3.5 方向一致率（L3 降级）

仅当只有方向时：`agreement = mean(sign(p_sys_dir) == sign(p_pm_hawk))`，`n` 与 CI；**不**报 Brier、**不**进门禁。

---

## 4. 门禁

| 编号 | 条件 | 未过标记 |
|---|---|---|
| **G-PMC-1** | 同批有效 `n≥100`（单 entity 或 pooled 且 entity 固定效应） | `insufficient_valid_pairs` |
| **G-PMC-2** | `p_sys` 为真实值（L1/L2），且**样本外** `Brier(p_sys) < min(Brier(p_pm), Brier(p_cons))`，且 `Brier Skill(p_sys) > 0` | `p_sys_unavailable` / `p_sys_not_better` |
| **G-PMC-3** | 分歧桶存在 `n≥30`，且该桶 `edge` 的 bootstrap CI 下限 `>0`，BH 后显著 | `disagreement_not_significant` |
| **G-PMC-4** | 只读 / shadow / 无 M1 注入 / 无 live（静态断言） | `boundary_violated` |

- 全过 → 允许进入后续 N4-T 交易模拟评审（仍不 live）。
- 任一未过 → `negative_decision = "pm_consensus_calibration_not_passed"`，PM 维持 shadow，**不自动放宽门禁**。

---

## 5. 数据契约与 PIT

沿用 N4 v0.1 §4.2：

- `p_pm` 只取事件前，`p∈{0,1}` 或过旧（>24h）剔除；
- `forecast` 必须 `available_at ≤ release`；
- `actual` 只作 `surprise_z` 与标签，不进 `p_cons`；
- 结算只作 `y`，不进 `p_pm`；
- 收益必须严格在事件之后。

输入：

| 数据 | 来源 | 用途 |
|---|---|---|
| N4 报告 `rows`（`p_pm/p_cons/outcome_label/surprise_z`） | `ml_data/experiments/pm_n4_expectation_gap_cloud.json` 或新跑 | 主体样本 |
| `p_sys` artifact / fixture | `--p-sys-artifact` / `--p-sys-fixture` | 第三路（可选） |

---

## 6. 实现计划

| 步骤 | 文件 | 内容 |
|---|---|---|
| P0 | `event_driven/pm_consensus_calibration.py`（新增） | 纯函数：`three_way_calibration`、`pairwise_brier`、`disagreement_buckets`、`direction_agreement`、`bootstrap_ci` |
| P1 | `scripts/pm_n5_consensus_calibration.py`（新增） | 读 N4 rows + 可选 `p_sys`；产出三路表、两两 Brier、分歧桶、稳定性、门禁、负向决策 |
| P2 | `tests/test_pm_consensus_calibration.py`（新增） | 固定 fixture → 固定 Brier/桶/edge；mock 不得过门禁；方向降级 |
| P3 | 本地 dry-run | N4 本地/云端报告 + mock `p_sys`，验证流程，**mock 结果不作结论** |
| P4 | 云端只读实跑 | 复用 `pm_n4_expectation_gap_cloud.json`，不连库、不写库 |

**验收**：单测通过；输出含 `p_sys_source`、三路 `n` 一致、分歧桶 `n`、门禁逐条结论；未过写 `negative_decision`；原有 PM 测试不回归。

---

## 7. 反模式（禁止）

- 把方向 score 直接当概率；
- 用 `p_cons`/`y` 反推 `p_sys`；
- mock `p_sys` 通过门禁；
- 三路用不同样本量各报各的；
- 只报准确率不报 Brier Skill / majority baseline；
- 分歧桶 `n<30` 下结论；
- 看到结果后调阈值、换分桶边界；
- 未过门禁接 M1/方向融合/live。

---

## 8. 不做的事（负向边界）

1. 不把 PM 或 `p_cons` 塞进 M1 特征矩阵（N4 已 4 轮证伪）。
2. 不新建 `p_sys` 预测模型；本 SPEC 只定义取数接口与降级口径。
3. 不写生产库、不改 `pm_*`、不做 live。
4. 不在本 SPEC 内做严格 CAR；沿用 forward return 代理。
5. 不把"交叉验证通过"当作 alpha；门禁通过只代表可进入下一阶段评审。

---

## 9. 变更记录

| 日期 | 版本 | 变更 |
|---|---|---|
| 2026-12-05 | v0.1 | 首版：四对象（`p_sys/p_pm/p_cons/y`）同坐标系校准 + 分歧交叉验证；`p_sys` 三级取数与降级；G-PMC 门禁；只读/shadow |
| 2026-12-05 | v0.1-落地 | 完成 P0–P4；云端只读实跑 G-PMC 未通过，`p_sys_unavailable`；记负向决策（见 §10） |

---

## 10. 实跑记录（v0.1 落地验收）

> 只读执行；未写生产库、未改 M1、未接 live。产物只落 `ml_data/experiments/`。

### 10.1 新增/改动文件

| 类型 | 文件 |
|---|---|
| 新增 | `event_driven/pm_consensus_calibration.py`（三路校准、两两 Brier、分歧分桶、方向一致率、BH） |
| 新增 | `scripts/pm_n5_consensus_calibration.py`（N5 评测，fixture/artifact 两种 `p_sys` 来源） |
| 新增 | `tests/test_pm_consensus_calibration.py`（9 例） |
| 产物 | `ml_data/experiments/pm_n5_consensus_calibration_cloud.json` |

PM 相关测试（`pytest -k "pm or consensus"`）144 项全部通过，无回归。

### 10.2 本地 dry-run（mock `p_sys`，**不作结论**）

用云端 N4 报告 rows + mock `p_sys=0.65` 打通流程：`p_sys_source=fixture_mock`、`is_real=false`，门禁按约定报 `p_sys_not_real`，**不通过**。确认 mock 无法进入任何门禁。

### 10.3 云端只读实跑（真实两路交叉验证）

输入：`ml_data/experiments/pm_n4_expectation_gap_cloud.json`（N4 v0.1 只读产物），`p_sys_source=none`。

覆盖：N4 行 105，核心样本 `n=36`（NFP 34 / CPI 2），基准 YES 率 16.7%（6/36）。

三路 + 基准校准（同批 `n=36`）：

| 信号 | Brier | Brier Skill | ECE | accuracy@0.5 | majority | slope |
|---|---:|---:|---:|---:|---:|---:|
| `p_pm` | 0.1809 | −0.3023 | 0.1739 | 0.778 | 0.833 | 0.103 |
| `p_cons` | 0.2109 | −0.5185 | 0.2111 | 0.722 | 0.833 | 不可识别 |
| `p_mix`（诊断） | **0.1553** | **−0.1180** | 0.1583 | **0.861** | 0.833 | 0.107 |
| `p_base` | 0.1389 | 0 | 0 | 0.833 | 0.833 | — |
| `p_sys` | — | — | — | — | — | 不可得 |

两两 Brier（同批；`Δ = Brier(A) − Brier(B)`，负值表示 A 更准）：

| A \| B | Δ | 结论 |
|---|---:|---|
| `p_pm \| p_cons` | **−0.0300** | PM 略优于分析师共识 |
| `p_pm \| p_mix` | +0.0256 | `p_mix` 比单用 PM 更准 |
| `p_cons \| p_mix` | +0.0556 | `p_mix` 比单用共识更准 |
| `p_pm \| p_base` | +0.0420 | PM 劣于基准 |
| `p_cons \| p_base` | +0.0720 | 共识劣于基准 |
| `p_mix \| p_base` | +0.0164 | 平均仍劣于基准 |

> `p_mix` 是诊断量（非模型）：它把 PM 与共识平均后 Brier 最低（0.1553）、accuracy 最高（0.861 > majority 0.833），相对两路单独都更准；但**仍劣于 `p_base`（0.1389）**。在只有 36 个样本且基准 YES 率仅 16.7% 的情况下，这不是可交易信号。

分歧分桶（`|p_pm − p_cons|`，bootstrap 1000）：

| 桶 | n | 平均 gap | hit_pm | hit_cons | edge | 95% CI | p |
|---|---:|---:|---:|---:|---:|---|---:|
| [0, 0.05) | 8 | 0.011 | 0.750 | 0.750 | 0.000 | [0, 0] | 1.00 |
| [0.05, 0.15) | 3 | 0.102 | 1.000 | 1.000 | 0.000 | 样本不足 | — |
| [0.15, 0.30) | 6 | 0.191 | 0.667 | 0.667 | 0.000 | [0, 0] | 1.00 |
| [0.30, 1] | 19 | 0.517 | **0.789** | **0.684** | **+0.105** | [−0.211, 0.421] | 0.307 |

- 唯一有量的分歧桶 `n=19 < 30`，`edge CI` 跨 0，BH 校正后 `p=0.307`，**不显著**。
- 方向性观察：分歧大时 PM 命中率略高于共识，但样本不足以支持结论。

稳定性：

- 4 个扩张窗 `ΔBrier(p_pm, p_cons)` 分别为 −0.0340 / −0.0071 / −0.0581 / −0.0300，符号一致（PM 略优），但样本极小；
- leave-one-entity-out：去 CPI 为 −0.0318，去 NFP 为 −1.7e−11（CPI 仅 2 行），无符号翻转；
- BH：仅 `bucket_3` 有 p 值，校正后 0.307。

### 10.4 门禁结论

```
G-PMC-1  fail  insufficient_valid_pairs（n=36 < 100）
G-PMC-2  fail  p_sys_unavailable（无真实 p_sys）
G-PMC-3  fail  disagreement_not_significant（最大桶 n=19 < 30，CI 跨 0）
G-PMC-4  pass  read_only / shadow / no m1_injection / no live
verdict: pm_consensus_calibration_not_passed
```

**负向决策**：`pm_consensus_calibration_not_passed`。PM 维持 shadow；`p_pm` 略优于 `p_cons` 但两者都劣于基准率，不能作为交易依据；不接 M1、不 live、不自动放宽门禁。

### 10.5 后续若要继续

1. **补 `p_sys`**：需要先让策略在事件维度输出命题概率（L1 artifact）或用**样本外** score→p 映射（L2）；在补齐前 G-PMC-2 恒不通过。
2. 扩大有效配对到 `n≥100`（当前 36）：需 `forexfactory` 覆盖更多期、FedWatch 历史更长、事件样本覆盖 2026。
3. 分歧桶需 `n≥30` 才有统计意义；当前最大桶 19。
4. 任何后续扩样后重跑 N5，未过门禁前不得接 M1/live。
