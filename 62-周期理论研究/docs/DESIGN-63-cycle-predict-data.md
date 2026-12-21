# DESIGN-63 · 周期预测与配置 · 数据消费图

> 对应 SPEC：[SPEC-63-周期预测与配置-v0.1](../SPEC-63-周期预测与配置-v0.1.md)
> 日期：2026-12-21　口径：数据源 → 采集 → 存储 → 产物键 → API → 前端；含 producer/consumer、字段与单位、降级分支

---

## 1. 全链路

```mermaid
flowchart LR
    subgraph SRC["数据源（外部 + 既有产物）"]
        SR1[("FRED<br/>BUSINV/ISRATIO/RSAFS<br/>GPDI/INDPRO/HOUST<br/>NASDAQCOM/DCOILWTICO")]
        SR2[("yfinance<br/>GC=F / BTC-USD")]
        SR3["既有产物<br/>cycle_realtime.json<br/>cycle_forecast.json<br/>allocation_plan.json"]
    end

    subgraph ING["采集（既有，不改）"]
        I1["18-金融数据采集<br/>事件驱动 + 日兜底"]
        I2["19-数据访问层<br/>mm_metrics（只读消费）"]
    end

    subgraph STO["存储"]
        ST1[("dreambuddy_core.db<br/>source='fred' / sub_category=ticker<br/>metric_name='value'<br/>timestamp=秒")]
    end

    subgraph ENG["40 预测引擎（新增）"]
        G1["参考行规范化<br/>YYYY-MM-01 00:00:00<br/>（import cycle_realtime_core，不重写）"]
        G2["相位段 episode<br/>bry_boschan / quadrant_path"]
        G3["KM 条件生存 S(t|e)"]
        G4["Beta 方向后验 + BH 校正"]
        G5["转移矩阵 P(from→to)"]
        G6["倾斜计算 tilt = w × delta"]
    end

    subgraph PROD["产物（3 份）"]
        O1["cycle_realtime.json<br/>phase / phase_since / turn_window<br/>（既有，单位：月）"]
        O2["cycle_forecast.json v1.2<br/>windows[] + point_est/ci50/ci90<br/>p_turn_in_12m/prediction_tier<br/>（单位：YYYY-MM）"]
        O3["cycle_predict.json<br/>predictions / asset_view<br/>switch_nodes / allocation_tilt<br/>（月 + pp + log 收益小数）"]
    end

    subgraph API["API 路由"]
        AP1["/api/cycle/realtime（既有）"]
        AP2["/api/cycle/forecast（既有）"]
        AP3["/api/cycle/predict（新增）<br/>只读产物，不做计算"]
    end

    subgraph VIEW["3.1-FRONTEND · curves 页"]
        F1["① 四周期位置带<br/>M0-A1"]
        F2["② 预测时间轴<br/>点日期 + ci50/ci90 + 季度概率热力<br/>M0-A2"]
        F3["③ 配置倾斜条<br/>相对 SAA 的 pp 偏离<br/>M0-A3"]
        F4["＜details＞ 审计区<br/>M0-1…M0-9 + M2 窗口总表 + 免责"]
    end

    SR1 --> I1 --> ST1
    SR2 --> I1
    ST1 --> G1
    SR3 --> G2
    SR3 --> G6
    G1 --> G2 --> G3
    G2 --> G4
    G2 --> G5
    G3 --> G6
    G5 --> G6
    G3 --> O3
    G4 --> O3
    G5 --> O3
    G6 --> O3
    O1 --> G2
    O3 ==>|residual_months + tier<br/>单向依赖| O2
    O1 --> AP1 --> F1
    O2 --> AP2 --> F2
    O3 --> AP3 --> F2
    O3 --> AP3 --> F3
    AP1 --> F4
    AP2 --> F4
    AP3 --> F4
```

> **依赖方向铁律**：`cycle_predict` **不读** `cycle_forecast`；日历日期只在 `cycle_forecast.windows[]` 组装。否则三者成环、幂等失效。

---

## 2. 字段与单位契约（前端不得换算）

| 产物键 | 类型 | 单位 | producer | consumer |
|---|---|---|---|---|
| `predictions.<l>.turn.residual_months.p50` | number | 月 | cycle_predict | cycle_forecast（组装日期） |
| `predictions.<l>.turn.tier` | enum | — | cycle_predict | forecast → 前端徽标 |
| `predictions.<l>.turn.n_episodes` | int | 段 | cycle_predict | 折叠区 |
| `predictions.<l>.probability.p_turn_in_12m` | number | 概率 0–1 | cycle_predict | forecast → 前端② |
| `predictions.<l>.probability.quarter_offset[].p_turn` | number | 概率 0–1 | cycle_predict | forecast（日历化） |
| **`windows[].point_est`** | **string** | **`YYYY-MM`** | **cycle_forecast（唯一日期出口）** | 前端② |
| **`windows[].ci50 / ci90`** | **[string,string]** | **`YYYY-MM`** | **cycle_forecast** | 前端②（淡色带） |
| **`windows[].quarter_table[].quarter`** | **string** | **`YYYY-Qn`** | **cycle_forecast** | 前端② 热力格 |
| **`windows[].prediction_status`** | **enum** | **`scheduled`/`pending_confirmation`/`consistency_violation`** | **cycle_forecast** | 前端②（待确认态） |
| `asset_view.<a>.direction.h*.p_up` | number | 概率 0–1 | cycle_predict | 折叠区 / tooltip |
| `asset_view.<a>.magnitude.h*.p50` | number | **log 收益小数**（0.05 = +5%） | cycle_predict | 折叠区 |
| `switch_nodes[].p_transition` | number | 概率 0–1 | cycle_predict | 前端② tooltip |
| `allocation_tilt.tilt[].pp_range` | [number,number] | **百分点**（相对 SAA） | cycle_predict | 前端③ |
| `allocation_tilt.tilt[].grade` | int | −2…+2 | cycle_predict | 前端③ |
| `allocation_tilt.excluded_rows` | string[] | — | cycle_predict | 折叠区（审计） |
| `allocation_tilt.w_eff` | number | 概率 0–1 | cycle_predict | 前端③ tooltip |
| `allocation_tilt.base_ref` | string | 引用路径 | cycle_predict | 前端③（标注基准） |
| `windows[].from/to` | string | `YYYY-MM` | cycle_forecast（**唯一 SOT**） | 前端② |
| `layers.<l>.elapsed_months` | int | 月 | cycle_realtime | 前端① |

---

## 3. 降级分支

```mermaid
flowchart TD
    A{"cycle_predict.json 存在且未过期?"} -->|否| B["② 预测段显示「预测不可用」<br/>① 位置带 + ③ 倾斜条仍渲染<br/>（倾斜条回退读 allocation_plan.json）"]
    A -->|是| C{"该层 tier?"}
    C -->|validated| D["点日期 + ci50/ci90 + 季度热力全渲染<br/>徽标：已验证"]
    C -->|experimental| E["同上渲染，但徽标：未验证（虚线框）"]
    C -->|insufficient| F["不出点日期与概率<br/>只显示「样本不足」+ 已持续月数"]
    A -->|是| G{"资产类有代理序列?"}
    G -->|否| H["方向概率灰显「无代理序列」<br/>幅度也置空"]
    G -->|是| I["渲染 p_up + ci80 + n"]
```

---

## 4. 幂等与一致性

| 项 | 规则 |
|---|---|
| 产物写入 | 原子写（临时文件 + rename），沿用 `cycle_realtime.atomic_write_json` |
| `input_fingerprint` | sha256(三份上游产物 generated_at + data_cutoff + params_version) |
| 重复运行 | 同 fingerprint → no-op，不改 `generated_at` |
| holdout | 同 `params_version` 二次评估 → no-op（P-AC10） |
| 前端缓存 | API 不缓存产物内容，只透传；`Cache-Control: no-store` |
| 旧契约兼容 | `cycle_forecast.json` 缺 `prediction_*` 字段时前端隐藏点日期，不报错 |
