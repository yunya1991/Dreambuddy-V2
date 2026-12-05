# SPEC — 29 预测市场准确性与预期差（N4 v0.1）

> **状态**：v0.1 设计稿，待评审；**不写生产库、不接 M1、不 live**，PM 维持 shadow。
> **日期**：2026-12-05
> **范围**：29-事件驱动策略系统、19-数据访问层（只读）、18-数据获取中心（只读）
> **关联**：
> - `SPEC-29预测市场时序预期差-v0.2.md`（N0–N3 前序结论）
> - `TECHNICAL_DESIGN.md` §7.6（宏观预期差回填与 4H 验收）
> - `SPEC-29宏观日历预期门禁-v0.1.md`（宏观事件与共识口径）
> - `event_driven/pm_proposition.py`、`scripts/pm_n1_evaluate.py`、`event_driven/macro_dal_context.py`

---

## 0. 一句话结论

用户提出的「统计预测市场准确性 + 用预测市场与我们的推理做预期差交易」方向正确，但 29 已完成的 N0/N1/N2 与 4 轮 PM 特征消融表明：

- **PM 在“到期命题”上有区分度**：N1 short 层 n=89、IC **+0.1714**（本地 n=31、IC **0.4199**）；
- **PM 在“24h 资产收益”上没有增益**：`pm_all` Δimp **−0.0036**、better 2/4，`pm_level/trend/consensus` 稳定为负。

因此本 SPEC 不再重复“把 PM 塞进 M1”，而是把提案拆成三个可证伪问题，并按顺序落地：

| 编号 | 问题 | 本 SPEC 的处理 |
|---|---|---|
| H-A | PM 自身准不准（校准度） | P0 新增 N1.5 校准报告：Brier / Brier Skill / ECE / 可靠性曲线 / 校准斜率 |
| H-B | PM 能否直接辅助推理 | 已有 24h 收益消融**已证伪**；只允许按命题 + 到期 horizon 使用，不重测 |
| H-C | 我们的预期与 PM 的预期差能否交易 | P1 新增 N4：用 19 的 consensus / FedWatch 构造 `p_cons`，与 PM `p_pm` 做差 `Δ`，检验其对实际 surprise 与事件窗反应的解释力 |

---

## 1. 背景与已有证据

### 1.1 已有实现（代码事实）

| 能力 | 位置 | 现状 |
|---|---|---|
| 命题级配对（新闻实际值 ↔ 市场问题） | `event_driven/pm_proposition.py`、`scripts/pm_proposition_report.py` | N0 已跑，105–111 对，人工审计 100% 同命题 |
| 到期分层评测（`p_pre` vs 结算 YES） | `scripts/pm_n1_evaluate.py` | N1 已跑，short 层 n=89、IC +0.1714 |
| 跨场同命题分歧 | `scripts/pm_n2_cross_venue.py` | N2 已跑，仅 2 场/41 日样本，覆盖不足 |
| PM 时序特征 | `event_driven/prediction_market_features.py` | F1–F5 纯函数，shadow |
| PM 特征消融 | `scripts/experiments/exp_29_pm_gain.py` | 4 轮实跑，未过 4 窗门槛 |
| 宏观 consensus / surprise | `event_driven/macro_dal_context.py` | 已接 19 `us_macro_calendar` / `mm_metrics`，`surprise_z=(actual−forecast)/σ` |
| 事前宏观预期 | `event_driven/rate_expectation_chain.py` | `_pre_event` 使用 `consensus` + `prob_change_7d`（FedWatch cut/hold/hike） |

### 1.2 已有实测（结论摘要）

| 实验 | 关键数字 | 结论 |
|---|---|---|
| N0 配对 | 105–111 对；Fed 9 / CPI 10 / NFP 86 | 总配对 ≥100 通过；NFP 占 82% |
| N1 到期 IC | short n=89、IC **+0.1714**；本地 n=31、IC 0.4199 | 有区分度；不等于校准/alpha |
| N2 跨场 | 2 场、41 个日样本、IC +0.7632（探索） | `insufficient_coverage`，不通过 |
| PM 特征消融 | `pm_all` Δimp −0.0036、better 2/4；`pm_divergence` +0.0008 | 24h 收益特征失败 |
| 冗余度 | PM 与 40 维 max\|r\| ≤0.39 | 不冗余，问题不在重复 |
| 隐含 vs 实现 | κ 校正后实现>隐含 60.1%，rank_ic 0.099 | 弱正，口径仍不稳 |

### 1.3 本地补算的校准度（新证据，探索性）

数据：`ml_data/experiments/pm_proposition_n1_local.json`（2026-12-02 本地快照，40 对，39 对可取 `p_pre`）。

| 组 | n | 基准 YES 率 | 平均 p | 准确率 | 全猜 NO 基准 | Brier | Brier Skill | ECE | mean(label−p) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 全部可用 | 39 | 25.6% | 28.2% | **74.4%** | **74.4%** | 0.1423 | 0.253 | 0.070 | −0.025 (t=−0.41) |
| 标签一致 | 34 | 26.5% | 27.7% | 79.4% | 73.5% | 0.1228 | 0.369 | 0.045 | −0.013 (t=−0.21) |
| NFP（一致） | 30 | 16.7% | 20.0% | **76.7%** | **83.3%** | 0.1347 | **0.030** | 0.065 | −0.034 (t=−0.50) |
| Fed（一致） | 4 | — | — | — | — | — | — | — | n 太小，不可判 |

**解释（必须写进后续任何结论）**：

1. 总体 74.4% 准确率**恰好等于“全猜 NO”的基准率（29/39）**，不能证明 PM 准。
2. NFP（占样本 82%）Brier Skill 仅 **0.03**，准确率 76.7% **低于** 83.3% 的基准；在这批样本里 PM 对 NFP 几乎无增量信息。
3. `mean(label−p)` 不显著（t=−0.41），没有明显高估/低估，也没有可直接交易的偏误。
4. Fed n=4–7，任何 Brier/IC 都不可下结论。

### 1.4 现状缺口

1. **只有区分度（IC），没有校准度（Brier/ECE/可靠性曲线）**，无法回答“PM 和真实结果差不多吗”。
2. **“我们的预期”没有显式概率**：`rate_expectation_chain` 是事后用 `actual` 算 `surprise` 的反应式链；事前只有 `consensus` + FedWatch，不是可比较的事件概率。
3. **N1 的 `p_pre` 时点需要加固**：以 `event_ts` 截断，但部分市场 `close_time` 早于新闻时间；需校验最后一条价格不是结算价、且不过旧。
4. **样本结构失衡**：NFP 占 82%，Fed/CPI 太少；必须按 entity 分桶，不能合并吹总体。
5. **缺少“共识隐含概率”与 PM 的对照**：现有 N1 只测 PM 自身，没有和 19 的 forecast/σ 或 FedWatch 比。

---

## 2. 目标、假设与可证伪条件

| 假设 | 操作定义 | 证伪条件 | 本 SPEC 是否重测 |
|---|---|---|---|
| **H-A 校准度** | PM `p_pm` 对同命题结算结果 `y` 的 Brier、ECE、校准斜率 | 在 n≥100 的 entity 上 Brier Skill ≤0 或 ECE ≥0.05 或斜率 ∉[0.8,1.2] | 是（N1.5） |
| **H-B 直接辅助** | PM 特征提升 24h 收益预测 | 4 窗中 ≥3 窗 Δimp>0 且 Δcal≤0 | **否，已证伪**；只允许按到期 horizon 使用 |
| **H-C 预期差** | `Δ = p_pm − p_cons` 预测实际 `surprise_z` 与事件窗收益 | \|IC\|<0.05、跨窗/跨 entity 符号翻转、扣成本后净值≤0 | 是（N4） |

**前置口径**：

- H-C 的“我们的预期”在 v0.1 **不新建模型**，定义为：
  - CPI/NFP：分析师 consensus 隐含概率 `p_cons`（19 `us_*_forecast` + 历史 surprise σ）；
  - Fed：CME FedWatch `cut/hold/hike` 概率；
  - 若某命题无法构造 `p_cons`，该行标 `unsupported`，不参与统计，**禁止造数**。
- H-C 的“事件窗反应”在 v0.1 使用现有 `event_samples_365d_*` 的 `forward_return_4h` / `forward_return_24h` 作为代理；严格 CAR 另开任务，不在本 SPEC 伪造。

---

## 3. 设计原则与硬约束

1. **只读**：29/19 只读；本 SPEC 不写生产库、不改 `pm_*`、不改 M1。
2. **PIT 无未来**：`p_pre` 只取事件前；`forecast` 必须发布前可得；`actual`/结算只作标签；事件窗收益必须严格在事件之后。
3. **不造数**：缺 `forecast` / 缺 `p_pre` / 缺结算 → `unsupported` 或 `degraded`，禁止零填充、禁止用 `previous` 冒充 `forecast`。
4. **shadow-first**：N1.5/N4 只产出评测 JSON；不进入 M1、方向融合、live。
5. **分桶**：按 `entity × horizon` 报告；主判据必须在单 entity n≥100 或 pooled n≥100 且 entity 固定效应下成立。
6. **多重检验**：多 entity / 多 horizon / 多信号 → BH 校正；禁止挑窗口。
7. **准确率不是准确性**：任何报告必须同时给 Brier Skill 与 majority baseline，禁止只报 accuracy。
8. **负向决策**：未过门禁 → 记入负向决策，不自动放宽门禁。

---

## 4. 数据契约

### 4.1 输入

| 数据 | 来源 | 关键字段 | 用途 |
|---|---|---|---|
| N0/N1 配对与到期行 | `ml_data/experiments/pm_proposition_n1*.json`；云端 `pm_proposition_link` | `market_uid/entity/action/value/period/hours_to_expiry/outcome_label/p_pre/news_rule_label/label_consistent` | 配对、标签、`p_pm` |
| PM 结算 | `pm_market_resolutions` / gamma `outcomePrices` | winning outcome、`p_pre` | 标签 |
| 宏观共识与实际 | 19 `mm_metrics`（`source='forexfactory'`）/ `us_macro_calendar` | `us_{cpi_yy,nfp,ppi_mm,core_*}_{actual,forecast,surprise,surprise_pct,previous}` | `p_cons`、`surprise_z` |
| FedWatch | 19 `mm_metrics`（`sub_category='fedwatch'`） | `cut_prob/hold_prob/hike_prob/effr` | Fed 的 `p_cons` |
| 事件样本 | `ml_data/event_samples_365d_ev_micro_xasset.jsonl` | `event_id/ts/asset_class/event_type/title/forward_return_4h/forward_return_24h` | 事件窗反应 |
| 事件→桶映射 | 29 `event_asset_matrix` / `asset_class` | bucket | 资产反应分桶 |

### 4.2 PIT 与可用性

| 风险 | 控制 |
|---|---|
| `p_pre` 取到结算价 | 截止时间取 `min(event_ts, close_time − 60s)`；若最后一条价格 `p∈{0,1}` 或 `source_ts > close_time` → 标 `stale_or_resolution` 并剔除 |
| `p_pre` 过旧 | 最后一条价格距事件 > `MAX_STALE_HOURS`（默认 24h）→ 标 `stale`，主判据剔除，敏感性分析保留 |
| 共识未来函数 | `forecast` 只取 `available_at ≤ release_at`；19 回填按发布日 15:00 UTC 保守处理 |
| 实际值泄漏 | `actual` 只用于标签、`surprise_z` 计算；不得进入 `p_cons` 特征 |
| 结算泄漏 | 结算结果只作标签；不得进入 `p_pm` |
| 事件窗收益 | `forward_return_*` 必须从 `ts` 之后开始；与事件时间对齐 |

### 4.3 样本与分层

- **主样本**：N1 中 `p_pre`、`outcome_label`、`label_consistent=True` 且非 stale 的行。
- **分层**：`entity ∈ {cpi, nfp, fed_rate, u3}`；`horizon ∈ {short ≤7d, mid 7–30d, long >30d}`。
- **样本门槛**：
  - 主判据：单 entity n≥100，或 pooled n≥100 且 entity 固定效应；
  - 探索：单 entity n≥30 只报数，不下结论；
  - n<30：仅列覆盖，不计算 IC/Brier 结论。

---

## 5. 指标定义

### 5.1 校准度（P0 核心）

记 `p_i` 为 PM 或共识的隐含概率，`y_i ∈ {0,1}` 为结算结果，`n` 为样本数。

```
Brier        = (1/n) Σ (p_i − y_i)^2
p_base       = (1/n) Σ y_i
Brier_base   = (1/n) Σ (p_base − y_i)^2
Brier Skill  = 1 − Brier / Brier_base
LogLoss      = −(1/n) Σ [y_i ln p_i + (1−y_i) ln(1−p_i)]
ECE          = Σ_b (n_b/n) |acc_b − conf_b|      # 5 或 10 等宽桶
校准斜率     = logistic 回归 y ~ sigmoid(a + b·logit(p)) 的 b
校准截距     = 上述 a
可靠性曲线   = 每个桶的 (mean p, observed YES rate, n)
```

**必须同时报告**：

- `majority_accuracy = max(Σy, n−Σy)/n`；
- `accuracy@0.5`；
- 每个桶的 `n`，n<10 的桶不解释。

### 5.2 预期差（H-C 核心）

**共识隐含概率**（CPI/NFP）：

```
above:   p_cons = 1 − Φ((K − F) / σ)
below:   p_cons = Φ((K − F) / σ)
between: p_cons = Φ((hi − F) / σ) − Φ((lo − F) / σ)
exact:   不构造（离散点概率不可由正态近似，标 unsupported）
```

- `F` = 19 `forecast`；`K/hi/lo` = 市场命题阈值；`σ` = 同指标最近 12 次 `surprise` 的样本标准差（复用 `macro_dal_context._surprise_sigma` 口径）；
- 无 `forecast` 或无 `σ` → `unsupported`，不造数。

**Fed 共识**：

- 粗粒度 `cut/hold/hike` 市场：`p_cons` 取 `fedwatch.cut_prob / hold_prob / hike_prob`；
- 具体 bps 档位市场：FedWatch 无对应档位 → `unsupported`，不强行映射。

**方向统一（hawkish 概率）**：

| 市场动作 | `p_hawk` |
|---|---|
| above（CPI/NFP/U3 高于阈值） | `p` |
| below | `1 − p` |
| hike | `p` |
| cut | `1 − p` |
| hold | `0.5`（中性，仅作基线） |
| between / exact | 不进入方向检验，只做幅度 |

```
Δ_hawk = p_hawk_pm − p_hawk_cons
```

- `Δ_hawk > 0`：市场比分析师共识更鹰派 → 预期风险资产承压；
- `Δ_hawk < 0`：市场比共识更鸽派 → 预期风险资产受益；
- `|Δ_hawk|`：预期差幅度，用于 H1（幅度）检验。

### 5.3 事件窗反应

- `r_signed = forward_return_{4h,24h}`（按 `asset_class` 的资产收益）；
- `r_abs = |r_signed|`；
- 方向检验：`Δ_hawk` 与 `r_signed` 预期负相关（更鹰派 → 收益更低）；
- 幅度检验：`|Δ_hawk|` 与 `r_abs` 预期正相关（预期差越大 → 波动越大）；
- 若事件样本匹配率 <50%，**只报匹配率，不跑 CAR 结论**。

### 5.4 统计与交易指标

- Spearman IC（`p_pm`/`p_cons`/`Δ` vs `y`/`surprise_z`/`r_signed`/`r_abs`）；
- bootstrap 95% CI（至少 1000 次）；
- BH 校正后的 p 值；
- 交易模拟：命中率、平均净收益、累计净值、最大回撤、单事件最大盈亏占比、成本敏感性（手续费+滑点各 1/2/5bp）。

---

## 6. 实验设计

### 6.1 N1.5 — 校准报告（P0）

**输入**：N1 行（本地 JSON 或云端只读 `pm_proposition_link`）。

**输出**：在原 N1 报告新增 `calibration` 块：

```json
{
  "spec": "N1.5 calibration v0.1",
  "as_of": "...",
  "by_entity": {
    "nfp": {
      "n": 30,
      "base_rate": 0.167,
      "mean_p": 0.200,
      "brier": 0.1347,
      "brier_skill": 0.030,
      "logloss": 0.402,
      "ece": 0.065,
      "calibration_slope": null,
      "calibration_intercept": null,
      "accuracy": 0.767,
      "majority_accuracy": 0.833,
      "reliability": [{"bin": [0.0, 0.2], "n": 17, "mean_p": 0.07, "yes_rate": 0.06}],
      "flags": ["small_n"]
    }
  },
  "pooled": {...},
  "degraded": ["fed_n_lt_30"]
}
```

**门禁 G-CAL**：

| 编号 | 条件 |
|---|---|
| G-CAL-1 | 主 entity n≥100；Brier Skill > 0；ECE < 0.05 |
| G-CAL-2 | 校准斜率 ∈ [0.8, 1.2]（n≥100 才判） |
| G-CAL-3 | 报告 reliability 每桶 n；n<10 桶不解释 |

未过 → PM 保持 shadow，记 `calibration_not_passed`。

### 6.2 N4 — 共识 vs PM 预期差（P1）

**步骤**：

1. 读取 N1 行 + 19 宏观 consensus/fedwatch；按 `entity/period/action/value` 对齐；
2. 计算 `p_cons`、`p_hawk_cons`、`p_hawk_pm`、`Δ_hawk`；无法构造 → `unsupported`；
3. **精度对照**：比较 `Brier(p_pm)` vs `Brier(p_cons)` vs `Brier(p_base)`；按 entity 报告；
4. **预期差检验**：
   - `Δ_hawk` vs `surprise_z`（Spearman IC，预期正相关：更鹰派的 PM 应对应更高 surprise）；
   - `Δ_hawk` vs `y`（是否预测实际结果）；
   - `Δ_hawk` vs `r_signed`（预期负相关）；
   - `|Δ_hawk|` vs `r_abs`（预期正相关）；
5. **事件样本匹配**：按 `title + published_ms` 匹配 `event_samples_*`，匹配率 <50% 则只报匹配率，不跑收益结论；
6. **稳健性**：leave-one-entity-out、leave-one-period-out、BH 校正。

**门禁 G-N4**：

| 编号 | 条件 |
|---|---|
| G-N4-1 | 有效配对 n≥100；或单 entity n≥100 |
| G-N4-2 | 4 个扩张窗中 ≥3 窗 `Δ` 与目标同号；\|IC\|≥0.05 |
| G-N4-3 | BH 校正后显著；leave-one-entity/period 符号不翻转 |
| G-N4-4 | 若做收益结论：事件样本匹配率 ≥50%，且方向/幅度至少一个成立 |

未过 → `expectation_gap_not_passed`，PM 继续 shadow。

### 6.3 N4-T — 交易模拟（P2，只有 G-N4 通过才做）

**规则（先定死，避免事后拟合）**：

- 若 `Brier(p_pm) < Brier(p_cons)` 且 `|Δ_hawk| > 阈值`：站 PM 一侧；
- 若 `Brier(p_cons) < Brier(p_pm)` 且 `|Δ_hawk| > 阈值`：站 consensus 一侧；
- 否则不交易；
- 事件窗 4h/24h，成本 1/2/5bp 三档；
- 只作用于事件相关桶，不扩展到全资产。

**门禁 G-N4T**：

| 编号 | 条件 |
|---|---|
| G-N4T-1 | 扣 5bp 成本后平均净收益 >0；命中率 >52% |
| G-N4T-2 | 单事件最大盈亏占比 <30%；最大回撤可接受 |
| G-N4T-3 | 成本敏感性：5bp 下结论不翻转 |

未过 → 只保留评测价值，不进入 N3。

---

## 7. 实现计划（按顺序）

### P0 — N1.5 校准报告（先做，零生产风险）

| 步骤 | 文件 | 内容 |
|---|---|---|
| P0-1 | `event_driven/pm_calibration.py`（新增） | 纯函数：`brier`、`brier_skill`、`logloss`、`ece`、`reliability_curve`、`calibration_slope`；无 I/O |
| P0-2 | `scripts/pm_n1_evaluate.py` | 新增 `--calibration` / `--calibration-out`；复用 `rows`，输出 `calibration` 块；保留原输出兼容 |
| P0-3 | `tests/test_pm_calibration.py`（新增） | 固定 fixture → 固定 Brier/ECE/slope；边界：n=0、全 0/全 1、p=0/1 |
| P0-4 | 本地实跑 | 用 `pm_proposition_n1_local.json` 复现 §1.3 表；不联网、不写库 |

**验收**：单测通过；本地 JSON 产出 calibration 表；原 N1 `verdict` 不变。

### P1 — N4 预期差评测（核心）

| 步骤 | 文件 | 内容 |
|---|---|---|
| P1-1 | `event_driven/pm_expectation_gap.py`（新增） | 纯函数：`consensus_prob`（above/below/between）、`hawk_prob`、`delta_hawk`、`sign`；正态 CDF 用 `math.erf` |
| P1-2 | `scripts/pm_n4_expectation_gap.py`（新增） | 读 N1 行 + 19 只读 macro/fedwatch；构造 `p_cons`；输出 Brier 对照、IC、匹配率、degraded |
| P1-3 | `tests/test_pm_expectation_gap.py`（新增） | 公式单测：above/below/between、Fed cut/hike/hold、`unsupported`、PIT 过滤 |
| P1-4 | 本地 dry-run | 用本地 N1 JSON + mock consensus 验证流程；不把 mock 结果当结论 |
| P1-5 | 云端只读实跑 | 43.160.201.117 `19/data/dreambuddy_core.db` 只读；只取 `mm_metrics` 子集，不拉全库 |

**验收**：输出含 `n/coverage/degraded/unsupported`；Brier 对照按 entity；`Δ` 与 `surprise_z`/收益的 IC 按窗报告；未过门禁写负向决策。

### P2 — N4-T 交易模拟（只有 P1 过门禁才做）

| 步骤 | 文件 | 内容 |
|---|---|---|
| P2-1 | `scripts/pm_n4_trade_sim.py`（新增） | 按 §6.3 规则；成本三档；输出净值/回撤/命中/单事件占比 |
| P2-2 | `tests/test_pm_n4_trade_sim.py`（新增） | 成本、方向、无交易分支单测 |
| P2-3 | 云端只读实跑 | 与 P1 同一批样本；不写库 |

**验收**：G-N4T 逐条结论；5bp 下不翻转；失败记负向决策。

---

## 8. 验收标准（可判定）

1. **只读**：本 SPEC 的实现不得写 `pm_*`、不得改 M1、不得 live；产物只落 `ml_data/experiments/`。
2. **PIT**：单测覆盖“未来 `p_pre` / 未来结算 / 未来 `forecast` / 未来收益”四类拒绝。
3. **不造数**：`unsupported` / `degraded` 必须有明确原因；不得用 0 或 previous 填充。
4. **校准**：每个 entity 报 `n/base_rate/mean_p/brier/brier_skill/logloss/ece/accuracy/majority_accuracy/reliability`。
5. **预期差**：报 `p_pm` vs `p_cons` 的 Brier 对照、`Δ` 的 IC 与 CI、BH 校正、匹配率。
6. **兼容**：原 N1 `verdict`、N0 配对、PM 特征测试不回归。
7. **结论**：未过门禁必须写 `negative_decision`，不得用覆盖率替代增益。

---

## 9. 风险与反模式

| 风险 | 说明 | 对策 |
|---|---|---|
| 准确率陷阱 | 74.4% = 全猜 NO 基准率 | 强制报 Brier Skill + majority baseline |
| 样本结构 | NFP 82%，Fed/CPI 太少 | 按 entity 分桶；n<30 不下结论 |
| PIT 泄漏 | `p_pre` 取到结算价 / 过旧 | `min(event_ts, close_time−60s)`；staleness 过滤；0/1 剔除 |
| 共识缺失 | ForexFactory 仅 80 次/399 行；FedWatch 仅约 33 天 | `unsupported`；先报覆盖；不硬跑 |
| FedWatch 粒度 | 只有 cut/hold/hike，无 bps 档 | 具体档位标 `unsupported`，不强行映射 |
| 跨资产映射 | `Δ` 是事件概率，不是资产收益 | 只用事件相关桶；匹配率 <50% 不跑收益结论 |
| 多重检验 | 多 entity/horizon/信号 | BH 校正；预注册门禁；禁止挑窗口 |
| 过拟合 | n 小、阈值可调 | 阈值先定；leave-one-out；bootstrap CI |
| 用结论替代机制 | 指标好就入模 | G-N4-4 要求方向/幅度至少一个成立；保持 shadow |

**反模式（禁止）**：

- 只报 accuracy、不报 Brier Skill；
- 把 Fed/CPI/NFP 合并成一个总体吹；
- 用 `actual` 进入 `p_cons` 特征；
- 用结算结果反推 `p_pm`；
- 看到结果后调阈值/换窗口；
- 未过门禁就接 M1/方向融合/live；
- 用 24h 平均收益考核到期命题市场。

---

## 10. 不做的事（负向边界）

1. **不**把 PM 特征重新塞进 M1 24h/4h 收益矩阵（已 4 轮证伪）。
2. **不**新建跨场 N2 采集；N2 仍关闭。
3. **不**在本 SPEC 内做严格 CAR 估计器；用现有 forward return 代理，严格 CAR 另开。
4. **不**写生产库、不改 `pm_market_links`/`pm_proposition_link` 的生产数据。
5. **不**做 live 交易；N4-T 只做离线模拟。
6. **不**把“PM 准确率”当作 alpha；N1 通过只证明信息含量，不等于可交易。

---

## 11. 附录 A：本地探索数据（复现用）

来源：`ml_data/experiments/pm_proposition_n1_local.json`，2026-12-02 本地快照。

| 组 | n | base | mean_p | acc | majority | Brier | BSS | ECE | gap | t |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 全部可用 | 39 | 0.256 | 0.282 | 0.744 | 0.744 | 0.1423 | 0.253 | 0.070 | −0.0252 | −0.41 |
| 标签一致 | 34 | 0.265 | 0.277 | 0.794 | 0.735 | 0.1228 | 0.369 | 0.045 | −0.0128 | −0.21 |
| NFP 一致 | 30 | 0.167 | 0.200 | 0.767 | 0.833 | 0.1347 | 0.030 | 0.065 | −0.0337 | −0.50 |
| Fed 一致 | 4 | — | — | — | — | — | — | — | — | — |

**注意**：本地 19 快照无 `pm_*`、无 `forexfactory`；N1.5/N4 的完整实跑必须在云端只读库或同步的只读快照上执行。上表只用于复现口径，不构成最终结论。

---

## 12. 附录 B：字段与公式

### 12.1 19 宏观字段

- `us_cpi_yy_{actual,forecast,surprise,surprise_pct,previous}`
- `us_core_cpi_{...}`、`us_nfp_{...}`、`us_ppi_mm_{...}`、`us_core_ppi_{...}`
- FedWatch：`sub_category='fedwatch'`，`metric_name ∈ {cut_prob, hold_prob, hike_prob, effr}`，值域 0–1

### 12.2 N1 行字段

`market_uid, entity, news_title, news_published_ms, hours_to_expiry, evaluation_bucket, outcome_label, news_rule_label, label_consistent, resolution_outcome, p_pre, pm_mom_24h, expiry_return`

### 12.3 事件样本字段

`event_id, ts, asset_class, event_type, title, forward_return_4h, forward_return_24h`

### 12.4 公式

```
Φ(x) = 0.5 * (1 + erf(x / sqrt(2)))
p_cons(above)   = 1 − Φ((K − F)/σ)
p_cons(below)   = Φ((K − F)/σ)
p_cons(between) = Φ((hi − F)/σ) − Φ((lo − F)/σ)
surprise_z      = (actual − F)/σ
Δ_hawk          = p_hawk_pm − p_hawk_cons
```

---

## 13. 附录 C：参考

- 预测市场校准：Brier / reliability / favorite-longshot（见 v0.2 §16）
- 宏观意外：`Surprise = (actual − consensus)/σ`，Citi ESI / Fed Surprise Index
- SUE / PEAD：标准化意外与漂移
- 隐含 vs 实现：期权 implied move 的系统性高估
- 事件研究：估计窗/事件窗/漂移窗（本 SPEC 暂用 forward return 代理）

---

## 14. 变更记录

| 日期 | 版本 | 变更 |
|---|---|---|
| 2026-12-05 | v0.1 | 首版：N1.5 校准 + N4 共识/PM 预期差 + N4-T 交易模拟；明确不做 M1 注入 |
| 2026-12-05 | v0.1-落地 | 完成 P0/P1 实跑；G-CAL、G-N4 均未通过，P2 不启动（见 §15） |

---

## 15. 实跑记录（v0.1 落地验收）

> 只读执行；未写生产库、未改 M1、未接 live。产物仅落 `ml_data/experiments/`。

### 15.1 新增/改动文件

| 类型 | 文件 |
|---|---|
| 新增 | `event_driven/pm_calibration.py`（Brier/Brier Skill/LogLoss/ECE/可靠性曲线/校准斜率） |
| 新增 | `event_driven/pm_expectation_gap.py`（共识隐含概率/FedWatch/鹰派概率/Δ_hawk/surprise_z） |
| 新增 | `scripts/pm_n4_expectation_gap.py`（N4 评测，fixture 与 19 只读两种来源） |
| 改动 | `scripts/pm_n1_evaluate.py`（`--calibration` / `--calibration-out` / `--from-report`） |
| 新增 | `tests/test_pm_calibration.py`、`tests/test_pm_expectation_gap.py` |
| 产物 | `ml_data/experiments/pm_n1_calibration_local.json`、`pm_n1_calibration_cloud.json`、`pm_n4_expectation_gap_cloud.json` |

PM 相关测试 91 项通过（含原有 N1/N0/特征测试，无回归）。

### 15.2 P0 — N1.5 校准（G-CAL 未通过）

本地 `pm_proposition_n1_local.json` 完整复现 §1.3/附录 A（分桶 5）：

| 组 | n | base | mean_p | Brier | BSS | ECE | acc | majority |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 全部可用 | 39 | 0.256 | 0.282 | 0.1423 | 0.253 | 0.070 | 0.744 | 0.744 |
| 标签一致 | 34 | 0.265 | 0.277 | 0.1228 | 0.369 | 0.045 | 0.794 | 0.735 |
| NFP（一致） | 30 | 0.167 | 0.200 | 0.1347 | 0.030 | 0.065 | 0.767 | 0.833 |
| Fed（一致） | 4 | 1.000 | 0.856 | 0.0335 | — | 0.145 | 1.000 | 1.000 |

云端 `pm_proposition_link` 只读（2026-12-05 快照）：

| 组 | n | base | Brier | BSS | ECE | acc | majority |
|---|---:|---:|---:|---:|---:|---:|---:|
| 全部可用 | 98 | 0.204 | 0.1645 | **−0.013** | 0.105 | 0.755 | 0.796 |
| 标签一致 | 92 | 0.207 | 0.1592 | 0.028 | 0.094 | 0.772 | 0.793 |
| NFP（一致） | 78 | 0.179 | 0.1665 | **−0.131** | 0.093 | 0.769 | 0.821 |
| CPI（一致） | 10 | 0.100 | 0.1212 | −0.347 | 0.166 | 0.800 | 0.900 |
| Fed（一致） | 4 | 1.000 | 0.1109 | — | 0.230 | 0.750 | 1.000 |

**G-CAL 结论**：`calibration_not_passed`，原因 `no_entity_n_ge_100`。云端 NFP n=78 的 BSS 为负、准确率低于全猜基准，PM 在这批样本上**没有可证明的校准优势**；保持 shadow。

### 15.3 P1 — N4 预期差（G-N4 未通过）

云端只读实跑（N1 105 行 + 19 `mm_metrics` 子集 + 本地事件样本）：

| 覆盖 | 数值 |
|---|---:|
| 配对行 | 105 |
| 有效 `p_cons` | 36（NFP 34 / CPI 2 / Fed 0） |
| Brier 对照 n | 36 |
| `surprise_z` 可用 | 11 |
| 事件样本匹配率 | 0 / 36 |

未构造原因：`missing_forecast` 32、`missing_sigma` 15、`consensus_unavailable` 8、`no_p_pm` 7、`bps_tier_not_mapped` 7（Fed 全是 25/50bps 档，FedWatch 无对应档，按约不强行映射）。

Brier 对照（同 36 行）：

| 信号 | Brier | Brier Skill |
|---|---:|---:|
| `p_pm` | 0.1809 | −0.302 |
| `p_cons` | 0.2109 | −0.519 |
| `p_base` | 0.1389 | — |

预期差检验：

| 检验 | n | IC | p | bootstrap 95% CI |
|---|---:|---:|---:|---|
| `Δ_hawk` ~ `surprise_z` | 11 | **+0.457** | 0.124 | [−0.19, 0.89] |
| `Δ_hawk` ~ `y` | 11 | +0.387 | 0.208 | [−0.20, 0.87] |

- 4 个扩张窗 IC 全为正（+0.205 / +0.203 / +0.335 / +0.457），符号一致但样本极小；
- leave-one-entity-out：去 CPI 后 +0.360，去 NFP 后不可判定（n<5）；
- BH 校正后 `surprise_z`/`y` 均为 0.208，不显著；
- 事件窗收益因时间覆盖不重叠（本地样本 2024-11~2025-11，云端 PM 事件多为 2026 年）匹配率为 0，**未做收益结论**。

**G-N4 结论**：`expectation_gap_not_passed`，原因 `insufficient_valid_pairs`、`bh_not_significant`、`event_match_below_0.5`。方向 IC 为正但样本量与显著性均不足，不能作为交易依据。

### 15.4 P2 — N4-T 交易模拟（不启动）

按 §6.3 前置条件，G-N4 未通过，P2 不实现、不模拟。记负向决策：**预期差当前只保留评测价值，不进入 N3/live**。

### 15.5 后续若要继续

1. 扩大云端 `forexfactory` 覆盖（目前仅 2025-12 起 11–13 次/指标）与 FedWatch 历史（仅约 33 天）；
2. 让 `event_samples` 覆盖 2026 年，才能检验 `Δ_hawk` 与事件窗收益；
3. 数据量达 n≥100 后重跑 P1，未过门禁前不得接 M1/live。
