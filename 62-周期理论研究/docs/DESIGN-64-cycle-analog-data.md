# DESIGN-64 · 多维评分与案例类比推演 · 数据消费图

> 对应 SPEC：[SPEC-64-多维评分与案例类比推演-v0.1](../SPEC-64-多维评分与案例类比推演-v0.1.md)
> 日期：2026-12-21　口径：数据源 → 采集 → 存储 → 产物键 → API → 前端；含 producer/consumer、字段与单位、降级分支

---

## 1. 全链路

```mermaid
flowchart LR
    subgraph SRC["数据源"]
        S1[("FRED 44 series<br/>FEDFUNDS/DGS10/T10Y2Y/DFII10<br/>WALCL/RRPONTSYD/DTWEXBGS<br/>BUSINV/ISRATIO/GPDI/INDPRO/PPIACO")]
        S2[("OKX 15 标的<br/>BTC/ETH/SOL/BNB/ARB/LINK...")]
        S3[("yfinance【新增】<br/>10 行业ETF + 14 龙头 + COPX")]
        S4[("情绪与资金<br/>fear_greed / news_count_24h<br/>funding_rate / etf_flow")]
    end

    subgraph ING["采集（18 域）"]
        I1["fred / okx 采集（既有）"]
        I2["yfinance 采集<br/>【仅加标的，不改框架】"]
    end

    subgraph STO["存储（19 DAL）"]
        ST[("mm_metrics<br/>source + sub_category + metric_name<br/>timestamp=秒")]
    end

    subgraph L1["L1 打分"]
        G1["参考行规范化（import core）"]
        G2["滚动 z（60期）→ tanh"]
        G3["去重 |ρ|>0.80"]
        G4["维度分 S_d + coverage_ratio"]
    end

    subgraph L2["L2 相位"]
        H1["cycle_realtime.json<br/>phase / elapsed"]
        H2["phase_key + conflict 判定"]
    end

    subgraph L3["L3 类比"]
        J1["案例库（in_sample）"]
        J2["相似度 + 硬过滤 + 同年去重"]
        J3["top-k → 强度分档"]
        J4["cross_section 模式<br/>（板块/龙头无长历史时）"]
    end

    subgraph PROD["产物"]
        P1[("cycle_analog.json")]
        P2[("allocation_timeline.json")]
        P3[("cycle_predict.json#allocation_tilt")]
    end

    subgraph API["API"]
        A1["/api/cycle/analog【新增】"]
        A2["/api/cycle/predict（SPEC-63）"]
    end

    subgraph FE["curves 页 M0-A3"]
        F1["倾斜条（档位 + pp 区间）"]
        F2["类比卡（历史案例 + 强度）"]
        F3["季度时间线（配额演进）"]
        F4["＜details＞ 五维分项 + 去重审计"]
    end

    S1 --> I1 --> ST
    S2 --> I1
    S3 --> I2 --> ST
    S4 --> I1
    ST --> G1 --> G2 --> G3 --> G4
    H1 --> H2
    G4 --> J2
    H2 --> J2
    J1 --> J2 --> J3
    G4 --> J4
    J3 --> P1
    J4 --> P1
    H2 --> P1
    P1 --> P3
    P1 --> A1
    P2 --> A1
    P3 --> A2
    A1 --> F1
    A1 --> F2
    A1 --> F3
    A1 --> F4
    A2 --> F1
```

---

## 2. 字段与单位契约

| 产物键 | 类型 | 单位 | producer | consumer |
|---|---|---|---|---|
| `state.dimensions.<d>.score` | number | −1…1 | cycle_analog | 折叠区 |
| `state.dimensions.<d>.coverage_ratio` | number | 0…1 | cycle_analog | 折叠区 |
| `state.composite` | number | −1…1 | cycle_analog | 倾斜条（排序依据） |
| `state.phase_key` | string | — | cycle_analog | 前端标注 |
| `analogs[].sim` | number | 0…1 | cycle_analog | 类比卡 |
| `analogs[].t` | string | `YYYY-MM` | cycle_analog | 类比卡 |
| `analogs[].fwd.h6.<asset>` | number | **log 收益小数** | cycle_analog | 类比卡 |
| `asset_signals[].h6.strength` | enum | `强/中/弱/负/无方向` | cycle_analog | 倾斜条徽标 |
| `asset_signals[].h6.direction` | enum | `long/short/none` | cycle_analog | 倾斜条 |
| `asset_signals[].h6.sigma_ratio` | number | σ 倍数 | cycle_analog | 折叠区 |
| `asset_signals[].h6.win_rate` | number | 0…1 | cycle_analog | 折叠区 |
| `asset_signals[].h6.n` | int | 案例数 | cycle_analog | 折叠区 |
| `asset_signals[].h6.q_value` | number | 0…1（BH） | cycle_analog | 折叠区 |
| `asset_signals[].h6.tier` | enum | tier | cycle_analog | 徽标 |
| `layer_effect[].layer_strength` | number | −1…1（该层指标实测分） | cycle_analog | 前端「层强度」卡 |
| `layer_effect[].tercile` | enum | `low/mid/high` | cycle_analog | 前端 |
| `layer_effect[].subset_A.n_eff` | number | 有效样本 | cycle_analog | 折叠区 |
| `layer_effect[].subset_B.n_eff` | number | 有效样本 | cycle_analog | 折叠区 |
| `layer_effect[].constraint_ratio` | number \| null | 倍数（A/B pred 比） | cycle_analog | 前端「制约」披露 |
| `layer_effect[].authored_coefficient` | bool | 恒 `false` | cycle_analog | 单测 |
| `asset_signals[].h*.pred` | number | log 收益小数（核加权） | cycle_analog | 倾斜条主数值 |
| `asset_signals[].h*.pool_equal` | number | log 收益小数（等权中位） | cycle_analog | 折叠区对照 |
| `asset_signals[].h*.strength_adjust` | number | 差值 | cycle_analog | 「本次 vs 历史」 |
| `asset_signals[].h*.n_eff` | number | 有效样本 | cycle_analog | 折叠区（<5 即无方向） |
| `h_used` | number | 核带宽 | cycle_analog | 折叠区（参数审计） |
| `h_calibrated` | bool | — | cycle_analog | 折叠区（false 须给原因） |
| `n_eff_median_by_h` | object | 各候选 h 的 n_eff 中位 | cycle_analog | 折叠区（标定证据） |
| `asset_signals[].h*.pred_band80` | [number,number] | log 收益小数（**加权经验分位**） | cycle_analog | 类比卡「案例分散度」条 |
| `ratio_view` | object | 双轨口径 | cycle_analog | 折叠区 |
| `asset_signals[].grade_analog` | int | −1…+2 | cycle_analog | 合成 |
| `asset_signals[].mode` | enum | `analog` / `cross_section` | cycle_analog | 徽标（截面/类比） |
| `asset_signals[].rank_in_pool` | int | 名次 | cycle_analog（cross_section） | 折叠区 |
| `asset_signals[].single_source` | bool | — | cycle_analog（非 8 类资产恒 true） | 标注「单源」 |
| `asset_signals[].pp_range` | [number,number] | **百分点** | cycle_analog | 倾斜条 |
| `leaders[].sector` | string | — | cycle_analog | 折叠区（龙头归属板块） |
| `allocation_timeline.rows[].grades` | map | int | cycle_analog | 季度时间线 |
| `allocation_timeline.rows[].quarter` | string | `YYYY-Qn` | cycle_analog | 季度时间线 |
| `allocation_tilt.tilt[].grade` | int | −2…+2 | cycle_predict（合成） | 倾斜条 |
| `allocation_plan.target.<asset>` | number | **%（8 类合计 100）** | asset_alloc（季度产物） | A3a 配比「基准」列 |
| `allocation_plan.as_of_quarter` | string | `YYYY-Qn` | asset_alloc | A3a 配比口径标注 |
| `tilt.baseWeights.<asset>` | number \| null | % | **API 层裁剪（只读直读）** | A3a 配比 |
| `tilt.afterWeights.<asset>` | number \| null | % | **API 层：base + tilt_pp** | A3a 配比「倾斜后」 |
| `tilt.baseTotal` / `afterTotal` | number \| null | % | API 层求和 | A3a 合计校验 |
| `tilt.unallocatedPp` | number \| null | **pp**（after − 100） | API 层 | A3a「未分配」提示 |

---

## 3. 降级分支

```mermaid
flowchart TD
    A{"该资产有 ≥5 个同相位案例?"} -->|否| B{"是板块/龙头且历史<5年?"}
    B -->|是| C["mode=cross_section<br/>同池截面排序前 2-3 名<br/>tier=experimental，只给相对强弱不给方向"]
    B -->|否| D["tier=insufficient<br/>显示「样本不足」不出方向与档位"]
    A -->|是| E["正常类比：强度分档 + 方向 + 档位"]
    E --> F{"相位档位与类比方向冲突?"}
    F -->|是| G["grade_final=0<br/>reason=signal_conflict"]
    F -->|否| H["grade_final=min(|phase|,|analog|)"]
```

---

## 4. 幂等与历史可回看

| 项 | 规则 |
|---|---|
| `cycle_analog.json` | 原子写；`input_fingerprint` 相同则 no-op |
| `allocation_timeline.json` | **append-only**；同季度同 `run_hash` no-op；`params_version` 变更追加 `rev`，旧行保留 |
| 回测产物 | 同 `params_version` 二次 holdout no-op |
| 前端 | `Cache-Control: no-store`，只透传 |
| 缺失产物 | 倾斜条退回读 `allocation_plan.json` 并标注「类比未参与」 |

---

## 5. `allocation_timeline.rev` 字段 + 案例库硬边界（P1/P2 补录，2026-12-21）

### 5.1 `rev` 字段契约（原缺）

```json
{
  "quarter": "2026-Q4",
  "rev": 3,
  "run_hash": "sha256:…",
  "params_version": "cycle_analog_params.v1.2",
  "supersedes_rev": 2,
  "written_at": "2026-12-21T10:00:00Z"
}
```

| 规则 | 说明 |
|---|---|
| `rev` 单调递增 | 同 `quarter` 每次**有效**写入 +1；同 `run_hash` 重跑 no-op（不 +1） |
| `supersedes_rev` | 指向被本行取代的上一版；首版为 `null` |
| 读取语义 | 默认取 `max(rev)`；回看历史必须显式指定 `rev`，**禁止**混用不同 `rev` 的行做统计 |
| `params_version` 绑定 | `rev` 与 `params_version` 必须同时变，防止「口径换了但版本号没升」 |

### 5.2 案例库硬边界（原缺披露）

> **案例库只含 `in_sample`（2000-01—2014-12）的已结束相位段**。holdout（2015-01 起）虽在库内可读，但**禁止**进入检索候选池——否则「类比」会用到未来数据，`pred` 直接失效。

`cycle_analog.json#quality` 必须报 `library_window`、`n_cases`、`holdout_leak_check="pass|fail"`；`fail` 时整个 `asset_signals` 置 `tier=insufficient`。 |

---

## 6. 相似度分解字段（v0.5，P1 补录）

`cycle_predict.json#analog_assets.<asset>` 新增：

| 字段 | 类型 | 含义 |
|---|---|---|
| `sim_breakdown` | object | 四项分项：`dims` / `phase_ring` / `dir_strength` / `cycle_gap`，各自均值与标准差 |
| `sim_variance_ok` | bool | 四项标准差是否全部 `> 0.01`（S-1 判据） |
| `period_months` | number | 本次实际使用的 `period_est_months`（实测，非设定） |
| `n_eff` | number | 有效样本数；`<5` 一律无方向 |
| `variant_selected` | enum | `equal` / `kernel` |

**降级**：`period_est_months` 缺失时 `phase_ring` 与 `cycle_gap` 置 `null`，`sim_variance_ok=false`，`variant_selected` 强制 `equal`——**不得**用默认周期（如 42 个月）顶替。

---

## 7. A3a 配比透传（v0.3，2026-12-22 契约变更）

原 `/api/cycle/analog` 只透 `allocation_tilt.base_ref` 字符串，A3a 结构上取不到任何配比 → 本次补 `allocation_plan.json#target` 只读透传。

```mermaid
flowchart LR
    P1[("allocation_plan.json<br/>target / as_of_quarter")] --> R1["/api/cycle/analog<br/>readCycleArtifact"]
    P2[("cycle_predict.json<br/>allocation_tilt.tilt[].tilt_pp")] --> R1
    R1 --> L1["cycle-analog.pickAllocationWeights<br/>baseWeights = target<br/>afterWeights = target + tilt_pp<br/>baseTotal / afterTotal / unallocatedPp"]
    L1 --> F1["A3a：基准% → 倾斜后% + pp<br/>Top3 直显 / 其余折叠<br/>合计校验 + 未分配提示"]
```

| 规则 | 口径 |
|---|---|
| 相加位置 | **只在 API 层做一次**（`base + tilt_pp`）；前端只格式化（`toFixed(2)` + 百分号），不重算、不归一 |
| 预算中性 | `tilt_pp` 已由引擎做 **CASH 吸收式投影**（`budget_neutral_method=cash_absorb`），`Σtilt_pp = 0`；`unallocatedPp` 正常为 0，只有上游异常时才非 0，前端照实显示「未分配」且**禁止**摊平补齐 |
| 硬顶 | 单类 `|tilt_pp| ≤ 3pp`（`clamp_tilt_cash` 超顶回填 CASH）；`Σ|tilt_pp| ≤ 10pp` |
| 排序 | 档位 ↓ → `tilt_pp` ↓ → `baseWeights` ↓，只直显前 3 |
| 折叠 | 其余资产进 `<details>`；表头**必须**点名 `grade<0` 的偏减资产及其配比变化 |
| 缺失 | `allocation_plan.json` 缺失 → `baseWeights={}`、合计 `null`，A3a 显示「基准配比缺失 → 不补造」 |
| 边界 | 配比只作参考配额，`applied` 恒 `false`，不接执行链；禁止买卖动作词与目标价 |
