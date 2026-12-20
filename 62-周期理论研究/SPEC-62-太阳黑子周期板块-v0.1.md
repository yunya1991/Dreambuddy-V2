# SPEC: 太阳黑子周期板块（观测数据展示 + 预测证伪案例）

> 版本：**v0.5**（v0.4 + 评审 P0×4 / P1×7 / P2×5 闭环：`results[].period_option` 口径维度、`n_eff + independent_cycles` 双样本门槛、示例 n 自洽、`length_ratios` 直出、AC6 豁免边界、FDR 族固定 16、`not_run` 与 `overall` 规则、预注册哈希规范化）
> 上游：[AUDIT](./docs/AUDIT-62-三线-黑子-配置-对齐评估-v0.1.md) 裁决 D2/D3（独立文件 + 6 Tab 清单，v0.2 已落地）
> 日期：2026-12-19
> 状态：**Q2/Q3 已落地**（2026-12-20）：`40/scripts/solar_cycle.py` + `p1c_solar.py` + `tests/test_solar_cycle.py`（10 项）+ `schemas/solar_cycle.v1.schema.json` + `18/scripts/collect_solar_direct.py` + `/api/cycle/solar` + 前端「太阳黑子」双子页。M1/M2 数据源仍 `pending`，按 §Q3b 判 `insufficient_n`（**不得**用 Schwabe 顶替）；本地无快照时产物 `degraded=data_not_collected`。
> 前置：[RESEARCH-62-太阳黑子周期板块-可行性-v0.1.md](./docs/RESEARCH-62-太阳黑子周期板块-可行性-v0.1.md)、[RESEARCH-62-天文周期与经济周期对齐-v0.1.md](./docs/RESEARCH-62-天文周期与经济周期对齐-v0.1.md)
> 关联：[SPEC-62-理论实际校正三线-v0.4.md](./SPEC-62-理论实际校正三线-v0.4.md)（§3.10 天文相位背景带、§3.10.4 否决清单）

---

## 〇 · 已确认的关键决策

| 决策 | 用户确认 | 影响 |
|---|---|---|
| 板块位置 | **`/dashboard/cycle` 内新 Tab「太阳黑子」** | 复用周期页导航与 API 路由，不新增一级入口 |
| M4「预测 vs 实况」 | **保留并高亮**（含 2019 面板预测 115 vs 实测 160.9） | 板块核心内容，需固定文案口径（见 §6.4） |

---

## 一 · 目标与非目标

### 1.1 目标

1. 把太阳黑子的**科学观测事实**原样呈现：1749– 月均序列、太阳周编号与峰谷、当前相位、F10.7 与地磁备用指标；
2. 把**"周期预测如何被证伪"**做成可视化案例：2019 年 NOAA/NASA/ISES 面板预测峰值 115（区间 105–125）vs 实测 160.9；
3. 为周期理论研究提供**可复用的诊断夹具**：以 SSN 为已知真周期序列，校准识别管线（Rayleigh / 小波相干 + AR(1) 代理 / 滚动 origin）；
4. 许可与来源全链路可审计。
5. **对比研究（v0.3 新增，v0.4 扩为四组映射）**：以「预注册 + BH-FDR」的证伪式检验，逐一检验四组配对 —— 康波 × 太阳活动长周期、库兹涅茨 × 海尔（Hale）磁周期、朱格拉 × 施瓦贝（Schwabe）黑子周期、库存 × 厄尔尼诺（ENSO）；只允许得出 `candidate / no_robust_evidence / insufficient_n` 三态，**不得**得出因果或预测结论。

### 1.2 非目标（硬禁止）

- ❌ 任何**资产价格 / 经济数值**序列叠加（**禁止**画"黑子 vs S&P/BTC/GDP 数值"）；经济链只允许以**相位色带**出现在对比子页（§3.A）；
- ❌ 把 `comparison` 的任何结果写成因果、权重、档位或配置输入（`candidate` 也不允许）；
- ❌ 任何方向票（`direction` 恒 `null`）；
- ❌ 进入 `applied / credibility / period_check` 或 `macro_constraint.caps`；
- ❌ 把四组映射写成"已证实 / 同源 / 存在驱动"，或据此推导资产配置（**只允许** §3.A 的预注册证伪流程与三态判定）；
- ❌ 前端统计重算（周编号、峰谷、相位、偏差全部由 40 侧算好）；
- ❌ 直接分发 SILSO 原始序列（CC BY-NC 限制，见 §2.3）；
- ❌ 展示"下一轮经济拐点"或任何跨域推断。

---

## 二 · 数据口径

### 2.1 数据源（P0 只用 NOAA 公共领域端点）

| 用途 | 端点 | 字段 | 覆盖 |
|---|---|---|---|
| 观测主序列 | `services.swpc.noaa.gov/json/solar-cycle/observed-solar-cycle-indices.json` | `time-tag / ssn / smoothed_ssn / f10.7 / smoothed_f10.7` | 1749– |
| 预测对照 | `services.swpc.noaa.gov/json/solar-cycle/predicted-solar-cycle.json` | 预测 SSN / F10.7 + 不确定度 | 至 2032 |
| 官方周次口径 | ASWFC 月度表（仅作**人工比对基准**，不入管线） | 周号 / 起止 / 峰谷 / 长度 | 1755– |
| Hale 极性（M2，v0.4） | NOAA NCEI 太阳活动档案（极性符号；WSO 站点仅作备份来源，需单独确认许可） | `cycle / polarity_sign / flip_month` | 1976– |
| ENSO ONI（M4，v0.4） | `cpc.ncep.noaa.gov/data/indices/oni.ascii.txt`（NOAA CPC，公共领域） | `season / total / anom`（ONI＝anom） | 1950– |

- 粒度：**月**；更新：**月更**（不与 40 域日更耦合）；
- 最近 6 个月值属 preliminary，必须透出 `preliminary=true`。

### 2.2 字段与单位

| 字段 | 单位 | 说明 |
|---|---|---|
| `ssn` | 无量纲计数 | 国际黑子数（ISN），非百分比、非指数 |
| `smoothed_ssn` | 无量纲计数 | 13 月平滑；**页面主曲线用它** |
| `f10.7` | sfu（10⁻²² W·m⁻²·Hz⁻¹） | 1947– 起 |
| `cycle.length_years` | 年 | 由极小期到极小期 |
| `deviation_pct` | % | (实测峰 − 预测峰) / 预测峰 |
| `polarity_sign`（M2） | ±1（无量纲） | Hale 周期极性符号；22y = 2 × Schwabe |
| `oni_celsius`（M4） | ℃ | ONI 3 月滑动异常；±0.5℃ 为 ENSO 事件阈值 |

### 2.3 许可（硬约束）

- SILSO 原始序列许可为 **CC BY-NC 4.0**（禁止商业使用），要求显式署名与 DOI；
- 本 SPEC **只允许**消费 NOAA SWPC 公共领域镜像；
- 产物必须落四字段，缺一即 schema 失败：`data_source / license / attribution / retrieved_at`；
- `attribution` 固定为：`Source: WDC-SILSO, Royal Observatory of Belgium, Brussels, DOI: 10.24414/qnza-ac80 (via NOAA SWPC)`；
- 前端页脚必须**原文显示** `attribution`，不可截断、不可折叠隐藏；
- v0.4 追加：NOAA NCEI 极性与 NOAA CPC ONI 均为公共领域，但仍须落四字段 + sha256 快照；WSO 若作为备份源，须单独登记许可，未确认前**不得**接入（`M2` 该期标 `not_run`）。

### 2.4 Vintage 与陈旧

- 落 `series_version`（如 `silsov2_swpc`）与 `retrieved_at`；
- 端点失败：保留上次好数据，`stale_days = today − data_cutoff`，> 45 天页面显示「数据陈旧」黄标；
- 历史值可能因方法改进整体修订（v2.0 重标定），页面说明区必须写一句；
- v0.4：ONI 基准期变更（1981–2010 → 1991–2020）必须记 `series_version`，跨版本禁止拼接；若跨版本导致 `verdict` 变化，旧版本结论标 `disputed` 保留。

---

## 三 · 产物契约（独立 `solar_cycle.json`）

> **挂载点（v0.2 改，AUDIT D2）**：**独立文件** `40-周期神经网络系统/solar_cycle.json`，文件顶层键为 `solar`（即下例），`schema: solar_cycle.v1`。
> **为什么独立**：三种产物三种节拍（三线日更 / 黑子月更 / 配置季度）。独立文件让月度任务失败**不可能**污染日更产物；同时与 `allocation_plan.json` 同一模式，架构一致。
> **不得**放进 `theory_cycle.json.cycles.*`，也**不再**挂 `theory_cycle.json` 顶层（v0.1 方案作废）。
> **API**：新增 `/api/cycle/solar`（白名单透传 + 缺失 fail-open），**不改** `/api/cycle/theory`。

```json
{
  "solar": {
    "schema": "solar_cycle.v1",
    "data_source": "noaa_swpc",
    "source_url": "https://services.swpc.noaa.gov/json/solar-cycle/observed-solar-cycle-indices.json",
    "license": "public_domain_us_gov",
    "attribution": "Source: WDC-SILSO, Royal Observatory of Belgium, Brussels, DOI: 10.24414/qnza-ac80 (via NOAA SWPC)",
    "series_version": "silsov2_swpc",
    "retrieved_at": "2026-12-19T01:00:00Z",
    "data_cutoff": "2026-10",
    "stale_days": 0,
    "preliminary_months": 6,

    "current_cycle": {
      "number": 25, "start": "2019-12", "status": "declining",
      "peak_month": "2024-10", "peak_ssn_smoothed": 160.9,
      "months_since_peak": 25, "cycle_elapsed_ratio": 0.56,
      "latest_smoothed_ssn": 88.4
    },

    "series": {
      "monthly":   [{"t": "1749-01", "v": 96.7}],
      "smoothed":  [{"t": "1749-07", "v": 90.1}],
      "f107":      [{"t": "1947-01", "v": 128.4}],
      "downsample": {"target_points": 600, "method": "decimate_keep_extrema"}
    },

    "cycles": [
      { "number": 1, "start": "1755-03", "peak": "1761-06", "peak_ssn": 86.5,
        "end": "1766-05", "length_years": 11.3, "rise_years": 6.3,
        "decline_years": 4.7, "disputed": false }
    ],

    "grand_minima": [
      { "name": "Maunder", "from": 1645, "to": 1715 },
      { "name": "Dalton",  "from": 1790, "to": 1830 }
    ],

    "forecast_check": {
      "panel": "NOAA/NASA/ISES Solar Cycle 25 Prediction Panel (2019)",
      "predicted_peak": 115.0,
      "predicted_range": [105.0, 125.0],
      "predicted_peak_window": ["2024-11", "2026-03"],
      "observed_peak": 160.9,
      "observed_peak_month": "2024-10",
      "deviation_pct": 39.9,
      "above_range_pct": 28.7,
      "outside_range": true,
      "verdict": "点估计与区间均被实测超出"
    },

    "comparison": {
      "method": {
        "alignment": "calendar",
        "normalization": "none",
        "metrics": ["pearson", "spearman"],
        "primary_metric": "spearman",
        "lag_months": [-12, 0, 12, 24],
        "fdr": "benjamini_hochberg",
        "fdr_family_size": 16,
        "alpha": 0.05,
        "r_threshold": 0.3,
        "min_eff_n": 120,
        "min_independent_cycles": 8,
        "n_eff_method": "ar1_adjusted",
        "preregistered": true,
        "prereg_id": "SOLAR-ECON-2026-12",
        "prereg_sha256": "0000000000000000000000000000000000000000000000000000000000000000",
        "prereg_canonicalization": "sha256(json.dumps(hypotheses, sort_keys=True, ensure_ascii=False, separators=(',',':')))"
      },
      "mappings": [
        { "id": "M1", "economic_layer": "kondratieff", "economic_years": 52.5,
          "astro_cycle": "solar_long_period",
          "period_option_groups": [[55.0, 60.0], [80.0, 90.0]],
          "period_options": [
            { "option": "p55_60", "period_years": [55.0, 60.0], "length_ratio": [0.88, 0.96] },
            { "option": "p80_90", "period_years": [80.0, 90.0], "length_ratio": [0.58, 0.66] }
          ],
          "disputed": true,
          "data_source": "solar_activity_centennial_reconstruction",
          "data_source_status": "pending",
          "sample_cycles": 2, "sample_cycles_basis": "economic",
          "counts_weight": false },
        { "id": "M2", "economic_layer": "kuznets", "economic_years": 16.08,
          "astro_cycle": "hale_polarity", "period_years": 22.0,
          "length_ratio": [0.73, 0.73],
          "encoding": "polarity_sign", "data_source": "wso_noaa_polarity",
          "data_source_status": "pending",
          "disputed": false, "sample_cycles": 3, "sample_cycles_basis": "hale",
          "counts_weight": false },
        { "id": "M3", "economic_layer": "juglar", "economic_years": 8.38,
          "astro_cycle": "schwabe", "period_years": 11.06,
          "length_ratio": [0.76, 0.76],
          "encoding": "ssn_smoothed", "data_source": "noaa_swpc_ssn",
          "data_source_status": "ready",
          "disputed": false, "sample_cycles": 25, "sample_cycles_basis": "schwabe",
          "counts_weight": false },
        { "id": "M4", "economic_layer": "kitchin", "economic_years": 5.62,
          "astro_cycle": "enso_oni", "period_range": [3.0, 7.0],
          "length_ratio": [0.80, 1.87],
          "encoding": "oni_celsius", "data_source": "noaa_cpc_oni",
          "data_source_status": "pending",
          "disputed": false, "sample_cycles": 9, "sample_cycles_basis": "enso_event",
          "counts_weight": false }
      ],
      "results": [
        { "mapping_id": "M1", "period_option": "p55_60", "layer": "kondratieff", "lag_months": 0,
          "n": 1260, "n_eff": 2.4, "independent_cycles": 2,
          "r_pearson": null, "r_spearman": null, "p_raw": null, "p_fdr": null,
          "verdict": "insufficient_n" },
        { "mapping_id": "M1", "period_option": "p80_90", "layer": "kondratieff", "lag_months": 0,
          "n": 1260, "n_eff": 2.4, "independent_cycles": 2,
          "r_pearson": null, "r_spearman": null, "p_raw": null, "p_fdr": null,
          "verdict": "insufficient_n" },
        { "mapping_id": "M2", "period_option": null, "layer": "kuznets", "lag_months": 0,
          "n": 612, "n_eff": 3.1, "independent_cycles": 3,
          "r_pearson": null, "r_spearman": null, "p_raw": null, "p_fdr": null,
          "verdict": "insufficient_n" },
        { "mapping_id": "M3", "period_option": null, "layer": "juglar", "lag_months": 0,
          "n": 3318, "n_eff": 46.0, "independent_cycles": 25,
          "r_pearson": 0.14, "r_spearman": 0.13, "p_raw": 0.008, "p_fdr": 0.064,
          "verdict": "no_robust_evidence" },
        { "mapping_id": "M4", "period_option": null, "layer": "kitchin", "lag_months": 0,
          "n": 408, "n_eff": 34.0, "independent_cycles": 9,
          "r_pearson": 0.21, "r_spearman": 0.21, "p_raw": 0.041, "p_fdr": 0.090,
          "verdict": "no_robust_evidence" }
      ],
      "overall": {
        "candidates": 0,
        "verdict": "no_robust_evidence",
        "excluded_mappings": ["M1", "M2"],
        "fdr_family_kept": 16,
        "note": "示例：M1/M2 独立周期 2 / 3，低于 8 轮门槛，不参与回归；占位 not_run 保留 FDR 族大小 16。以下数值仅演示结构，不代表真实计算结果。"
      },
      "verdict_levels": ["candidate", "no_robust_evidence", "insufficient_n", "not_run"],
      "verdict_rules": {
        "candidate": "|r| >= 0.30 且 p_fdr < 0.05 且 n_eff >= 120 且 independent_cycles >= 8",
        "insufficient_n": "independent_cycles < 8 或 n_eff < 120",
        "not_run": "数据源缺失 / 预注册缺失 / 未跑批",
        "no_robust_evidence": "已跑且满足样本门槛，但未达 candidate"
      },
      "limitations": [
        "ENSO / 火山 / 气溶胶未控制",
        "各经济层可用起点不一，重叠期不同",
        "4 组 × 4 滞后 = 16 个假设族，已 BH-FDR 校正（族大小固定 16）",
        "周期长度不可比（SSN ≈ 11y vs 康波 52.5y）",
        "月度 n 存在自相关，判据使用 AR(1) 校正后的 n_eff"
      ],
      "counts_weight": false
    },

    "diagnostic_fixture": {
      "known_period_years": 11.06,
      "purpose": "校准识别管线：真周期序列上管线必须能检出",
      "last_run": null
    },

    "disclaimer": "太阳活动为独立天文现象，与任何经济/资产周期无已证因果关系；本板块不参与任何计权、门禁或方向判断。",
    "direction": null,
    "counts_weight": false,
    "degraded": null
  }
}
```

**约束**

- `direction` 必须为 `null`；`counts_weight` 必须为 `false`（schema 强校验）；
- schema 层**禁止**出现 `economic / asset / asset_return / correlation_with_market / trading_signal` 等键（出现即失败）；**唯一豁免**：`comparison.mappings[].economic_layer`（枚举）与 `comparison.results[]` 的统计量字段，其余位置出现经济/资产键一律失败；
- `deviation_pct` 与 `above_range_pct` 必须可由 `observed_peak / predicted_peak / predicted_range` 重算一致（误差 < 0.1）；
- `series.*` 降采样后 ≤ `target_points`，且**必须保留全局极值与每周峰谷点**；
- `cycles[].disputed=true` 的行（如第 4 周是否应拆分）必须原样展示并标注，不得静默删除；
- `comparison` 只允许**标量统计量与枚举**（`r / p / n / n_eff / lag_months / period_option / verdict`）；**禁止**嵌入任何经济或天体时间序列数组（出现即 schema 失败，见 AC13）；
- `results[].verdict` 必须可由 `r_threshold / p_fdr / alpha / min_eff_n / min_independent_cycles` 重算一致（见 AC14）；
- 缺 `prereg_id` 或 `prereg_sha256` → schema 失败：**未预注册的研究不得产出**（见 AC15）；
- `mappings` 必须恰为 M1–M4 且 `economic_layer ↔ astro_cycle` 配对固定（见 AC19）；M1 必须 `disputed=true`、`period_option_groups` 为两区间、`period_options[]` 逐口径给 `length_ratio`（见 AC20）；
- 周期长度字段族：单值用 `period_years`，区间用 `period_range`，**二者互斥且必须有一个非空**（M1 走 `period_options[]`，属唯一例外）；
- `length_ratio` 由产物直出（`mappings[].length_ratio` 或 `period_options[].length_ratio`），**禁止**前端用 `economic_years / period_years` 现算（见 AC22）。

---

### 3.A 对比研究方法链（v0.3 引入，v0.4 四组映射，v0.5 补结果层口径与有效样本门槛）

> 目的：把"经济周期 ↔ 天体 / 气候周期"从**立场**变成**可证伪的预注册检验**。只做证伪，不做"发现"宣传。

**四组映射（研究对象，全部为待检验假设）**

| 映射 | 经济层 | 经济长度 | 天体 / 气候周期 | 周期长度 | 数据源（18 域采集） | 样本上限 |
|---|---|---|---|---|---|---|
| M1 | 康波 | 52.5y | 太阳活动长周期 | 两口径并存：`p55_60`（55–60y，长度比 0.88–0.96）/ `p80_90`（80–90y，Gleissberg，长度比 0.58–0.66） | 太阳活动百年重建序列（`data_source_status: pending`） | **2 轮 → 直接 `insufficient_n`，不跑回归** |
| M2 | 库兹涅茨 | 16.08y | 海尔（Hale）磁周期 | 22y（= 2 × Schwabe），长度比 0.73 | 黑子磁极性符号（WSO / NOAA NCEI） | **3 轮 → `insufficient_n`，不跑回归** |
| M3 | 朱格拉 | 8.38y | 施瓦贝（Schwabe）黑子周期 | 11.06y（SC1–SC25），长度比 0.76 | SSN 周编号与峰值（P0 已具备） | 25 轮 → 四组中唯一可通过独立周期门槛 |
| M4 | 库存（基钦） | 5.62y | 厄尔尼诺（ENSO） | 3–7y（ONI），长度比 0.80–1.87 | ONI 3 月滑动（NOAA CPC） | 9 轮（1992– ）→ 可通过门槛 |

> **样本门槛（v0.5 核心修正）**：月度 `n` 在长周期上会严重高估自由度（120 月 ≈ 0.19 个康波周期）。因此 `candidate` 必须同时满足 **`n_eff ≥ 120`**（AR(1) 校正后的有效样本，`n_eff_method: ar1_adjusted`）与 **`independent_cycles ≥ 8`**（按经济层轮数计）。M1（2 轮）、M2（3 轮）因此直接判 `insufficient_n`，**不跑回归**，避免"跑了就有结果"的暗示。

> **M1 双口径（v0.5 修正）**：`period_option_groups` 表达两个区间；`period_options[]` 逐口径给 `period_years` 与 `length_ratio`；`results[]` 每条必须带 `period_option`，即 M1 的每个滞后阶产出 **2 条** 结果（`p55_60` / `p80_90`）。组 `verdict` 取两口径**较差者**（任一为 `insufficient_n` → 组为 `insufficient_n`）。

**对齐规则**

| 项 | 规则 |
|---|---|
| 横轴 | 日历轴（月份）；**禁止**把 11 / 22 / 52.5 年归一化到同一角度 |
| 纵轴 | 天体序列用原值（SSN 0–200 无量纲 / ONI ℃ / 极性 ±1）；经济层**只画相位色带**，不画数值曲线 |
| 编码 | 经济层＝相位序数（0–3）；Hale＝极性符号（+1 / −1）；ENSO＝ONI 连续值（℃）；Schwabe＝SSN 平滑值 |
| 重叠期 | 各映射独立取交集（M3 最长 1755– ≈ 3318 月；M2 ≈ 612 月；M4 最短 1992– ≈ 408 月） |
| 频率 | 统一月度；年度序列（如 Hale 极性）按**段内保持**上采样，不做插值平滑 |

**假设族（预注册，计算前固定）**

4 组 × 4 个滞后阶（`−12 / 0 / +12 / +24` 月）= **16 个假设**。`fdr_family_size` **固定为 16**：即使某组因样本不足不跑回归，也在族内以 `not_run` / `insufficient_n` 占位，**不得**缩小族大小（否则 `p_fdr` 随批次漂移、不可复算）。

**判定**

```
candidate          ⟺ |r| ≥ 0.30 且 p_fdr < 0.05 且 n_eff ≥ 120 且 independent_cycles ≥ 8
insufficient_n     ⟸ independent_cycles < 8 或 n_eff < 120
not_run            ⟸ 数据源缺失 / 预注册缺失 / 未跑批
no_robust_evidence 其他（已跑且过样本门槛，但未达 candidate）
```

- 双算 Pearson + Spearman，**以 Spearman 为主**（相位序数与极性符号为序数 / 二值变量）；
- `overall` 聚合：`candidates ≥ 1` → `candidate`；`candidates = 0` 且存在已跑结果 → `no_robust_evidence`；全部 `not_run` → `not_run`；
- `candidate` 措辞上限："候选假设，待外部数据复现"，**不得**写成"存在相关 / 可预测"。

**硬禁止**

- ❌ 把任何 `r / candidate` 转成权重、档位、配置或门禁输入；
- ❌ 事后按"看起来相关"挑选映射组、口径或滞后阶；
- ❌ 用结果反推"下一次经济拐点"；
- ❌ 在控件层重算 `r / p / length_ratio`（前端只渲染 `comparison`）；
- ❌ 因"周期长度接近"就写"同源"（长度比只是第一道闸门，不是证据）；
- ❌ 用 Schwabe（11y）序列冒充 M1 的长周期（数据源未定即 `not_run`）。

---
## 四 · 引擎（40 域）

| 文件 | 改动 |
|---|---|
| `scripts/solar_cycle.py`（新增） | `load_series / detect_cycles / current_phase / forecast_check / downsample / build_solar_block` 纯函数 |
| `config/solar_params.json`（新增） | 平滑窗（13 月）、降采样目标点数、陈旧阈值（45 天）、周次口径版本、`grand_minima` 表 |
| `scripts/p1c_solar.py`（新增，替代改 p1b） | 独立读改写 `solar_cycle.json`：原子写 + 校验和 + 失败隔离（`solar.degraded`，`exit 0`）；**不改 `p1b_theory_cycle.py`**，与三线 P1 改造零冲突（AUDIT P0-4） |

**计算要点**

- 周次识别：以极小期（13 月平滑的局部极小，窗口 ±7 月）为分界；与 ASWFC 官方表比对，偏差 > 2 个月的周标 `disputed`；
- 当前相位：`months_since_peak`、`cycle_elapsed_ratio = (now − start) / 平均周期(11.06)`；
- **不预测下一轮**，只做"已发生 vs 曾预测"的对照。

---

## 五 · 采集与存储（18 / 19）

| 环节 | 口径 |
|---|---|
| 采集器 | `18-数据获取中心/scripts/collect_solar_direct.py`（与 `collect_yahoo_direct.py` 同模式） |
| 频率 | 月更（每月 5 日后，避开端点月初更新窗口） |
| raw 快照 | 落 `data/raw/solar/<yyyymmdd>.json` + sha256，保留 24 个月 |
| 写入 | 云端 `43.160.201.117` **唯一写入口**（属主 `luke`，写前 `.backup`）；本地只写代码与测试 |
| 幂等 | `INSERT OR REPLACE`（主键 `(series, period, vintage)`） |
| 存储 | 19 DAL 新增月度时序表；`series ∈ {ssn, smoothed_ssn, f107}`；v0.4 扩为 `{ssn, smoothed_ssn, f107, polarity, oni}`（极性为±1、ONI 为℃）；只读接口供 40 调用 |
| 代码同步 | 本地 → GitHub → 云端 `git pull --ff-only`；**禁止** rsync/scp 直传代码 |

---

## 六 · 前端（3.1-FRONTEND）

### 6.1 位置与层级（v0.3 双子页；v0.4 子页 B 扩为四组映射）

`/dashboard/cycle` 内 Tab「太阳黑子」保持统一清单第 4 位：`overview / curves / allocation / solar / evidence / research`（AUDIT D3）。**主 Tab 数不变（6）**，Tab 内两个子页：

| 子页 | 名称 | 内容 |
|---|---|---|
| A | 真实数据 · 周期与预测 | 数据源状态 + M1–M4（+ M5 双轴 P1） |
| B | 天体周期对比 | C1 叠加总览 + C2 四组映射卡 + C3 相关性总表 + C4 证伪设计 |

`?tab=solar&sub=compare` 可深链；子页切换沿用既有 `subtabs` 组件（与「四周期嵌套理论」同款）。

### 6.2 模块

**子页 A（真实数据）**

| 模块 | 内容 | 必做 |
|---|---|---|
| A0 数据源状态 | 月均 SSN / F10.7 / aa / 官方面板预测 四张源卡：名称 + 频率 + `P0 已采 / P1 待接` + 许可 + `retrieved_at` | ✅ |
| M1 当前相位卡 | 周号 / 起算 / 峰值月 / 距峰月数 / 周期进度 / 最新平滑 SSN | ✅ |
| M2 长序列图 | 1749– 平滑 SSN 折线；周编号标注；极小期灰带；纵轴线性 | ✅ |
| M3 周次峰谷表 | 周号 / 起 / 峰 / 峰 SSN / 止 / 总长 / 升段 / 降段 / `disputed` | ✅ |
| M4 预测 vs 实况 | 预测带 105–125 + 点估计 115 + 实测曲线；峰值高亮偏差 | ✅ |
| M5 F10.7 / aa | 双轴对照（1947–） | P1 |

**子页 B（天体周期对比）**

| 模块 | 内容 | 必做 |
|---|---|---|
| C1 叠加总览 | 上：SSN 折线（SC 编号）；下：康波 / 库兹涅茨 / 朱格拉 / 基钦 四条相位色带；共享日历轴 | ✅ |
| C2 四组映射卡 | 每组一卡：经济长度 ↔ 天体（气候）长度、长度比、数据源、样本轮次、判定徽标；**M1 分两行显示 `p55_60` / `p80_90`，长度比直接取 `period_options[].length_ratio`**；数据源 `pending` 时显示「数据源待接入」 | ✅ |
| C3 相关性总表 | 映射 × 经济层 × 天体周期 × 长度 × n × **n_eff** × **独立周期** × r（Spearman）× p_fdr × verdict；`insufficient_n` 行的数值列显示「—」 | ✅ |
| C4 证伪设计卡 | 四道闸门（独立周期 ≥ 8 / `n_eff` ≥ 120 / 长度比 / 混杂）+ 判定上限说明 | ✅ |

`comparison.overall.verdict = not_run`（未跑或产物缺）时：C1 仍显示，C3 显示「未运行」，**不得**崩溃或伪造数值。

### 6.3 视觉与文案

| 元素 | 规范 |
|---|---|
| 主曲线 | `#f59e0b` 实线 1.4px（平滑 SSN） |
| 原始月值 | `#94a3b8` 细线 0.8px 半透明 |
| 预测带 | `slate-500/15` 填充 + 虚线边界 |
| 实测超界 | 玫瑰徽标「实测超出预测区间」 |
| 极小期 | `slate-400/10` 竖带 + 名称标签 |
| 数据陈旧 | 琥珀徽标「数据陈旧 <n> 天」 |
| preliminary | 末端 6 个月加浅色底纹 + 图例说明 |
| 对比色带（v0.4） | 康波 绿/金/橙/靛（沿用相位色）；库兹涅茨 `sky/28%`；朱格拉 `violet/30%`；基钦 `rose/26%`；**均为相位段，不表示涨跌** |
| verdict 徽标（v0.4） | `candidate` 琥珀「候选假设 · 待复现」；`no_robust_evidence` 灰「无稳健证据」；`insufficient_n` 灰「样本不足」；`not_run` 虚线「未运行」 |
| M1 双口径（v0.4） | C2 的 M1 卡同时显示「55–60y」与「Gleissberg 80–90y」两行长度与长度比区间，并标 `disputed` |

### 6.4 M4 固定文案（不可改写）

```
2019 年 NOAA/NASA/ISES 专家组预测 SC25 峰值 115（区间 105–125）。
实测峰值 2024-10 达 160.9，高于点估计 39.9%、超出区间上限 28.7%。
—— 周期预测可以给出明确区间，也可以被实测打穿；这是周期研究必须面对的基线。
```

### 6.5 免责块（首屏折叠区内，不可关闭）

```
本板块只展示太阳活动的科学观测与官方预测对照。
太阳活动与任何经济/资产周期无已证因果关系（太阳强迫 0.05–0.06 W/m² vs 人为 2.3–2.7 W/m²），
本板块不参与计权、不进任何门禁、不产生方向判断。
对比子页的四组预注册检验不改变上述结论：检验结果只用于证伪，不构成任何关联主张。
```

---

## 七 · 云端

- 采集与计算均在云端执行；前端 `pnpm build` 后 restart `dreambuddy-frontend@3001.service`；
- 页面显示 `data_cutoff` + `retrieved_at`；跨端不一致以云端为准；
- 验收用 `agent-browser`，同时核对 nginx 反代与 `:3001` 直连一致。

---

## 八 · 验收标准

| 编号 | 验收 | 方式 |
|---|---|---|
| AC1 | 许可四字段齐全（`data_source/license/attribution/retrieved_at`），缺一即 schema 失败；`attribution` 与 §2.3 文本逐字一致 | 单测 + schema 断言 |
| AC2 | 产物与代码中**不出现** SILSO 直连端点作为对外数据路径（仅允许出现在注释/文档） | 静态扫描 |
| AC3 | 降采样后点数 ≤ 600，且全局极值与每周峰谷点全部保留（比对索引集合） | 单测 |
| AC4 | 周次表抽样 5 轮与 ASWFC 官方表比对，起止偏差 ≤ 2 个月；超差周 `disputed=true` | 单测（固定样本） |
| AC5 | `deviation_pct / above_range_pct` 可由字段重算一致（误差 < 0.1） | 单测 |
| AC6 | 产物 schema 出现 `economic/asset/asset_return/correlation_with_market/trading_signal` 任一禁用键 → 失败。**豁免范围**：`comparison.mappings[]` 整棵子树，以及 `comparison.results[]` 白名单键 `{mapping_id, period_option, layer, lag_months, n, n_eff, independent_cycles, r_pearson, r_spearman, p_raw, p_fdr, verdict}`；**白名单外**一律按禁用处理 | schema 断言（路径白名单）+ 静态扫描 |
| AC7 | `direction=null`、`counts_weight=false`；**文件隔离对照**：`solar_cycle.json` 缺失 / 存在 / 损坏三种情况下，`theory_cycle.json` 逐字节相同（除 `generated_at`） | 单测（对照） |
| AC8 | 端点失败 → 保留上次数据、`stale_days` 正确、> 45 天页面显示「数据陈旧」 | 单测（注入失败） |
| AC9 | 序列首点 ≤ 1750-01；`preliminary_months=6` 时末端 6 月带 preliminary 标记 | 单测 |
| AC10 | 云端 `/dashboard/cycle` 太阳黑子 Tab：子页 A/B 可切换，A 内 M1–M4 可见，B 内 C1–C4 可见；`:3001` 与 nginx 一致 | `agent-browser` 实测 |
| AC11 | 免责块与 `attribution` 均在首屏可读、不可关闭/折叠隐藏 | 组件测试 |
| AC12 | 单位标注正确：SSN 无量纲、F10.7 为 sfu、ONI 为 ℃；双轴图未标单位即失败 | 组件测试 |
| AC13 | `comparison` 只含标量统计量与枚举；出现任何经济 / 天体时间序列数组（如 `series.economic`、`monthly_values`）即失败 | schema 断言 |
| AC14 | `results[].verdict` 可由 `r_threshold / p_fdr / alpha / min_eff_n / min_independent_cycles` 重算一致；`candidate` 必须四条同时满足（`|r| ≥ 0.30`、`p_fdr < 0.05`、`n_eff ≥ 120`、`independent_cycles ≥ 8`） | 单测 |
| AC15 | 缺 `prereg_id` / `prereg_sha256` → schema 失败；`results` 的 `(mapping_id, period_option, lag_months)` 集合与预注册完全一致（M1 每个滞后阶恰 2 条，其余恰 1 条）；`fdr_family_size = 16` 恒定 | 单测 |
| AC16 | 太阳黑子 Tab 含两个子页；`comparison.overall.verdict = not_run` 时 C3 显示「未运行」且页面不崩 | 组件测试 |
| AC17 | C1 横轴按年份线性映射，**禁止**周期长度归一化（断言刻度由年份生成） | 组件测试 |
| AC18 | `overall.verdict != candidate` 时，页面不出现「存在相关 / 驱动 / 预示 / 可预测」等因果措辞 | 文案扫描 |
| AC19 | `mappings` 恰为 M1–M4，且配对固定（康波×长周期 / 库兹涅茨×Hale / 朱格拉×Schwabe / 库存×ENSO）；缺组或换配即失败 | schema 断言 |
| AC20 | M1 `disputed=true`、`period_option_groups` 为 `[[55,60],[80,90]]`；每个滞后阶两条 `results`（`p55_60` / `p80_90`）；组 `verdict` 取两口径较差者；两口径均 `insufficient_n` 时**不得**出现 `r / p` 非空值 | 单测 |
| AC21 | M2 `encoding=polarity_sign`、M4 `encoding=oni_celsius`；产物出现资产价格键（`price/close/pct_change`）即失败 | schema 断言 |
| AC22 | C2 四张映射卡齐全；M1 卡的两口径长度与长度比**直接取** `period_options[].length_ratio`（前端零除法，断言组件内无 `/` 运算） | 组件测试 + 代码审查 |

---

## 九 · 分期

| 阶段 | 内容 | 依赖 |
|---|---|---|
| Q0 | 本 SPEC 评审 | — |
| Q1 | 采集器 + raw 快照 + 19 DAL 月度表 + 云端月更 cron | Q0 |
| Q2 | `solar_cycle.py` + `p1c_solar.py`：周次/峰谷/当前相位/预测对照 → 独立 `solar_cycle.json` | Q1（**不再等 p1b**） |
| Q3 | 前端子页 A：A0 数据源状态 + M1–M4 + 免责块 + 页脚署名 | Q2 |
| Q3b | 前端子页 B：C1–C4 + `comparison` 接入；同期接入 Hale 极性（M2）与 ONI（M4）采集。**阻塞项**：M1 长周期数据源未定 → `M1.verdict = not_run`，C2 显示「数据源待接入」，**不得**用 Schwabe 序列顶替 | Q3 + Q2 |
| Q4 | M5（F10.7/aa）+ 诊断夹具接入（SSN 作为识别管线的 ground truth 回归）；M1 长周期重建序列（依赖许可） | Q3b |
| Q5 | （仅当许可解决）蝴蝶图 / 半球不对称 | Q4 |

---

## 十 · 风险与回滚

| 风险 | 处置 |
|---|---|
| CC BY-NC 合规 | 只走 NOAA 公共领域镜像；四字段强制；页面原文署名 |
| 被读成"黑子驱动经济" | 免责块不可关闭 + 禁止资产/经济数值序列 + 四组映射只走预注册证伪（三态判定 + AC18 文案扫描）+ `candidate` 也不得计权 |
| Hale / ONI 数据许可与口径（v0.4） | 极性符号取 WSO / NOAA 公共领域；ONI 取 NOAA CPC 官方指数（公共领域）；两源都必须落四字段 + sha256 快照；口径变更走 `disputed` 标注，不静默重算 |
| 端点改结构 | raw 快照 + sha256；解析失败保留上次好数据 |
| 周次口径分歧 | `disputed` 行原样展示，不静默删除 |
| 提前开工风险 | `solar_cycle.json` 独立文件 + 独立 cron，`degraded` 隔离，失败**不可能**影响三线 |
| 回滚 | 删除 `solar_cycle.json` 即恢复现状（`theory_cycle.json` 从未被触碰）；前端 fail-open 不渲染 Tab |

---

## 十一 · 待核

- 19 DAL 时序表命名与只读接口签名；
- ~~`theory_cycle.json` 顶层新增 `solar` 键是否触发既有 schema 校验（需先验证）~~ → **已核（2026-12-20）**：40 域无 `theory_cycle.json` 产物 schema（全仓 `additionalProperties` 仅出现在 62 契约 schema），加键安全；但 D2 已改独立文件，本条作废；
- 40 域是否已有可复用的极值/分界识别工具（避免重写）；
- 云端 18 域 cron 槽位（避开 `20 23 * * *`、`2 0 * * *`）；
- ASWFC 官方周次表的获取方式（人工基线还是可抓取）；
- M1 太阳活动 **55–60y 长周期重建序列**的来源与许可（现有 P0 端点只到 Schwabe 尺度）；
- M2 Hale 极性的主源选择（NOAA NCEI 档案 vs WSO 站点许可）；
- M4 ONI 与基钦的重叠期（1992– ）是否足够支撑 n ≥ 120。

---

## 十二 · 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.1 | 2026-12-19 | 初稿：口径/许可（CC BY-NC 规避）/`solar_cycle.v1` 产物契约/18-19-40-前端链路/6 模块（M1–M4 必做）/M4 固定文案/免责块/AC1–AC12/Q0–Q5 分期 |
| **v0.2** | **2026-12-20** | **AUDIT D2/D3 落地**：产物由 `theory_cycle.json#solar` 改为**独立 `solar_cycle.json`**（文件顶层键 `solar`），引擎由"改 p1b"改为**新增 `p1c_solar.py`**（与三线 P1 零冲突）；新增 `/api/cycle/solar`，不改 `/api/cycle/theory`；Tab 位置改为统一清单第 4 位并纠正 v0.1"与三线 Tab 并列"的错误前提；AC7 改为**文件隔离对照**（solar 缺失/存在/损坏时 `theory_cycle.json` 逐字节相同）；Q2 解除对 p1b 的依赖；关闭"schema 校验"待核项 |
| **v0.3** | **2026-12-20** | **双子页 + 对比方法链**：Tab 内拆「真实数据 · 周期与预测」/「与经济四周期对比」（主 Tab 仍 6）；新增 `comparison` 产物块（预注册 16 假设族 / BH-FDR / verdict 四态）与 §3.A；§1.2 改为"禁止资产价格叠加，经济相位带仅限预注册证伪对比"；AC13–AC18；Q3 拆 Q3/Q3b |
| **v0.4** | **2026-12-20** | **对比对象改为四组映射**：M1 康波×太阳活动长周期（55–60y，Gleissberg 80–90y 另存，`disputed`）、M2 库兹涅茨×Hale（22y，极性符号）、M3 朱格拉×Schwabe（11y，SSN）、M4 库存×ENSO（3–7y，ONI）；`comparison.mappings[]` + `period_options/period_range/encoding`；§3.A 重写为四组映射表 + 各组编码与重叠期；§六 子页 B 改 C1–C4；AC19–AC22；分期 Q3b 增 Hale/ONI 采集；风险表增数据许可行 |
| **v0.5** | **2026-12-20** | **评审 16 条闭环**（[REVIEW-SOLAR-v0.4](./docs/REVIEW-SOLAR-v0.4.md)）：P0 —— ① `results[].period_option` 口径维度（M1 每滞后 2 条）② `n_eff`（AR(1)）+ `independent_cycles ≥ 8` 双门槛，M1/M2 直接 `insufficient_n` 不跑回归 ③ 示例 n 自洽（M2 612 / M3 3318 / M4 408）④ `length_ratios`/`period_options[].length_ratio` 直出（前端零除法）；P1 —— AC6 改**路径白名单**豁免（含 `economic_years`）· FDR 族固定 16 · `not_run` 与 `overall` 聚合规则 · 预注册哈希规范化（sort_keys/UTF-8/无空格）· Q3b M1 阻塞 · 免责块补"检验不改变结论"；P2 —— `period_option_groups` 命名 · 周期字段族互斥规则 · M3 表述 · `sample_cycles_basis` · 示例数值加"仅演示结构"提示 |
