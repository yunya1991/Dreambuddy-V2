# DESIGN — 周期实时状态引擎 · 架构链路图（v0.3）

> 对应 SPEC：[SPEC-62-周期实时引擎-v0.1](../SPEC-62-周期实时引擎-v0.1.md)（文件名仍 v0.1，内容为 **v0.3**）
> v0.3.1 对齐：参考行规范化（month-start）/ 留一重估 / 库兹涅茨 overlap 0.633 / NBER 外部标签 / monotonic 用 NASDAQCOM
> 口径：只表达入口 → 模块 → 调用方向 → 域边界 → 写盘产物；不含实现细节（归 Plan）。

```mermaid
flowchart TB
  subgraph ENTRY["入口（timer / CLI；均不侵入 18 域）"]
    IN1["CLI：cycle_realtime.py --mode live --dry-run / --write"]
    IN2["dreambuddy-cycle-realtime.timer<br/>每日 07:35 · Persistent=true<br/>（本轮新增 1 个；累计 cycle 相关 timer = 2）"]
    FP{"P-FP 指纹判定（先于计算 · S-AC12）<br/>--if-new-data：逐序列三元组<br/>max_month + n_obs + sha256_tail24"}
  end

  IN1 --> FP
  IN2 --> FP
  FP -->|"任一元组有变化 → 进入计算"| E0
  FP -->|"三元组全等 → exit 0"| EXIT["不写盘 · 沿用上次产物"]

  subgraph SRC["数据源（只读 · 本次不改）"]
    S1["19-DAL dreambuddy_core.db :: mm_metrics<br/>BUSINV/ISRATIO/RSAFS/GPDI/INDPRO/HOUST + 辅助序列"]
    S2["62 theory_contract.v1.json<br/>康波 phase_table（只读 · evidence_level=C）"]
    S3["40 config/cycle_realtime_params.json（V1 新增）<br/>带通 / level 规则 / guard / weak_band_threshold / watchlist 模板 / 回测门槛与 NBER 标签（全预注册）"]
    S4["40 theory_cycle.json#nesting<br/>只读透传 consistent/violations/ratio/source"]
  end

  subgraph CAL["V1 出闸前置 · IAAFT 弱带标定（§3.7）"]
    CA1["in_sample 2000-01..2014-12 上标定<br/>同序列 1000 次 IAAFT → A_z 的 5% 分位 = weak_band_threshold"]
    CA2["每层一个阈值 + 脚本哈希 → 冻结进 params<br/>生产产物 threshold_calibrated 必须为 true（S-AC13）<br/>false 只允许出现在测试 fixture"]
  end

  subgraph ENGINE["40 cycle_realtime.py（V2 新增）· 计算 → 组装 → 写盘"]
    E0["E0 参考行规范化（§2.4 · month-start）<br/>参考行 = timestamp 恰为 YYYY-MM-01 00:00:00（PK 唯一）<br/>其余全部 ingest 快照剔除（RSAFS/GPDI 234、INDPRO 921、其余 1）<br/>gap 在该序列原生频率网格判定（月频按月、季频按季）<br/>gap=true 不插值；gap_rate&gt;5% → degraded:too_many_gaps"]
    E1["E1 ppy 推断：中位观测间隔<br/>（月 12 / 季 4 / 周 52 / 日 252，禁止硬编码）"]
    E2["E2 level 选择：单 level（禁止多级求和，带宽比恒 2:1）<br/>2^j ≤ band_low_obs &lt; band_high_obs &lt; 2^(j+1)<br/>无合规 j → overlap_ratio 最大且 ≥0.60，否则 weak_band=true<br/>n_obs ≥ 2^(j+2)；j_used = min(j, floor(log2 n_obs) − 2)<br/>产物 analyzed_band_obs = 2^j_used 至 2^(j_used+1)（半开区间）"]
    E3["E3 单层 MODWT 细节分量 D_j<br/>db4 主 / sym8 对照；CF、Butterworth 仅离线对照（防前视）"]
    E4["E4 Hilbert + 端点留一重估（§3.5）<br/>phase_angle_deg / amplitude_z / period_est_months<br/>period_valid ← 钳位于 analyzed_band_obs<br/>用 n−1 观测重跑，公共末点 t*=n−1 比 φ 与 T<br/>abs(Δφ)≤30° 且 ΔT 相对差≤20% → phase_angle_state=stable<br/>产物 phase_edge_trim_obs=1 · retest_dphi_deg"]
    E5["E5 振幅与弱带（§3.7）<br/>weak_band ← amplitude_z &lt; weak_band_threshold（来自 CAL，已标定）"]
    E6["E6 guard（§3.8）<br/>guard_obs = ceil(0.25 × 2^(j+1))；guard_months = round(guard_obs×12/ppy)；guard_unit=obs<br/>guard 内不得产生 confirmed；phase_since 允许落在 guard 内<br/>window_obs = 全部可用观测（expanding）"]
    E7["E7 窗口原料（§3.4 · 无量纲：自 anchor 起的总月数）<br/>anchor=phase_since · elapsed_months<br/>dist_raw.p25/p50/p75 · residual.point/lo/hi<br/>composed.w25/w50/w75 · formula_version=compose_window.v1 · guard_ok<br/>正常 guard_ok=true；输入自相矛盾 → false 且 w25=w75=w50=elapsed<br/>产物内无 from/to/date"]
    E8["E8 契约组装 → cycle_realtime.v1<br/>layers / agreement / nesting / roadmap / watchlist / crosscheck / backtest / quality / data_gaps"]
    AC["S-AC4 一致性断言（写盘前）<br/>turn_window.anchor == phase_since<br/>turn_window 内无 from/to/date；顶层无 window_material"]
  end

  subgraph PHASE["相位双管线（§3.3 · phase_method 与 window_method 必须分列）"]
    K1["基钦 phase ← 四象限动量（§3.3.1）<br/>phase_method=inventory_quadrant · window_method=modwt_hilbert<br/>inv=BUSINV 动量 / sal=RSAFS 动量 / ISRATIO 同比交叉校验<br/>滞回 phase_confirm_n=2 月<br/>三跑 A/B/C + span；span&gt;12 → classifier_sensitivity_high → state ≤ provisional"]
    J1["朱格拉 phase ← MODWT + Bry-Boschan<br/>phase_method=modwt_bb · window_method=modwt_hilbert<br/>label_source=nber（NBER 峰谷）→ confirmed 可达"]
    Z1["库兹涅茨 · 本轮 display_only（Q3）<br/>j=7 分析带 128–256 月、overlap=0.633 ≥0.60（带宽合规）<br/>但 amp_z=0.41 低于 IAAFT 5% 分位 → 能量不达标<br/>state=unavailable · state_reasons 含 display_only_insufficient_band<br/>phase_method=display_only · window_method=none<br/>不出相位 / 不出 turn_window / 无强度条"]
    W1["康波 ← 文献 phase_table 只读<br/>phase_method=literature_phase_table · window_method=none<br/>evidence_level=C · counts_weight=false · direction=null<br/>state 最高 provisional"]
  end

  subgraph STATE["state 判定（§4.1 矩阵 · 命中即停）"]
    ST["顺序：unavailable → stale → provisional → confirmed<br/>stale 判据：vintage 落后 as_of_month 超过 data_lag_months+2<br/>（高于 provisional、低于 unavailable）<br/>state_reasons 只允许 14 个码值 / degraded / mode"]
  end

  subgraph REACH["confirmed 可达路径（§5.2 · 防全封死）"]
    CR1["朱格拉：label_source=nber + holdout 四项过门槛 + 无 state_reasons → confirmed"]
    CR2["基钦：span=50&gt;12 → classifier_sensitivity_high → 恒 provisional"]
    CR3["库兹涅茨：display_only → unavailable"]
    CR4["康波：evidence_level=C → 最高 provisional"]
  end

  CMP[["40/scripts/cycle_window_compose.py（新增共享模块）<br/>compose_window.v1 唯一定义处<br/>T2_lo=elapsed+residual.lo · T2_hi=elapsed+residual.hi<br/>w25=max(dist_raw.p25, T2_lo, elapsed)<br/>w50=max(median(dist_raw.p50, elapsed+residual.point), w25)<br/>w75=max(dist_raw.p75, T2_hi, w50)<br/>强制单调 elapsed ≤ w25 ≤ w50 ≤ w75"]]

  subgraph BT["回测支路（V3 新增 · 离线）"]
    B1["--mode backtest<br/>in_sample 2000-01..2014-12（定参，不授权 confirmed）<br/>holdout 2015-01..2026-06（一次性评估）"]
    B2["六项指标（§5.2）<br/>turn_recall / confirm_lag_months（上界）<br/>coverage_w / coverage_p / flip_ratio<br/>monotonic_p 标的 = NASDAQCOM（SP500 2016-11 起禁用）"]
    B3["外部标签 = NBER 商业周期峰谷（覆盖基钦 + 朱格拉）<br/>label_source ∈ nber / self；self 禁升 confirmed<br/>backtest.status ∈ passed / failed / untested（只由 holdout 决定）"]
    B4["docs/BACKTEST-62-cycle-realtime-v0.1.json/.md"]
  end

  OUT["40 cycle_realtime.json<br/>schema=cycle_realtime.v1 · 原子写 tmp+os.replace<br/>（无窗口日历字段）"]

  subgraph ASM["既有组装器（本次仅加性 · 点线）"]
    FC["40 cycle_forecast.py v1.1<br/>读 layers.*.turn_window（唯一原料键）→ import 同一 compose_window 实现<br/>写 windows.from/to · w25/w50/w75 · dist_raw · source_kind · anchor<br/>realtime_vintage → basis=cycle_realtime.json 的 layers.l.turn_window<br/>citation=compose_window.v1 · note=固定模板<br/>legacy_projection → 保持原 theory_contract 引用（不覆盖审计链）"]
    FCJ["40 cycle_forecast.json#windows<br/>唯一窗口 SOT（E-AC15 不变）"]
  end

  V1{"3.1 API 读时校验<br/>schema / 新鲜度 / 禁止键正则"}
  NG1["API 态 not_ready（无产物 / schema 不符）→ 整块不渲染"]
  NG2["API 态 stale（层 state=stale 或产物不可读）→ 顶部黄条"]

  subgraph DOWN["下游（只读 · 白名单）"]
    D1["3.1 /api/cycle/realtime<br/>字段白名单（pickRealtime · 零算术）"]
    D2["3.1 curves 子页 M0「实时周期状态」(V6)<br/>只渲染 window_ref 徽标，不渲染任何日期"]
    D3["3.1 既有「引擎输出」模块（不改）<br/>按 cycle_forecast.windows 渲染 from/to"]
    D4["62 研究 / 复盘（人工）"]
    D5["playbook.refs 仅存指针路径（allocation_plan.json#taa_raw）"]
  end

  subgraph NOGO["禁止区（越界即缺陷）"]
    N1["23 交易架构 / 11 易经 / 6-TRADING / 50<br/>import · 读文件 · 经 API 间接消费 = 0"]
    N2["42 / 43 直读 = 0"]
    N3["写 macro_constraint.caps"]
    N4["asset_alloc.py 反向读 cycle_realtime"]
    N5["写 theory_cycle.json / 改 cycle_forecast.v1 既有字段"]
    N6["康波自算相位（任何滤波 / FFT 调用）"]
    N7["产物含日历字段（from/to/date/next_turn）或 point_date / target_price / position_pct"]
    N8["顶层设 window_material 键（原料只在 layers.*.turn_window）"]
  end

  subgraph EXIST["既有链路（本次不改 · 虚线）"]
    U1["p1b_theory_cycle.py → theory_cycle.json（日更）"]
    U3["asset_alloc.py（λ/clamp/band · 季度）"]
    U4["p1_real_cycle / p1_ma200_anchor → cycle_state.json + /api/cycle/state<br/>（名称已占用，本层不复用）"]
    U5["TABS 六项导航"]
    U6["3.1 src/lib/cycle-window.ts（窗口仍读 forecast）"]
  end

  S1 --> E0
  S3 --> E1
  S3 --> E2
  E0 --> E1 --> E2 --> E3 --> E4 --> E5 --> E6
  CA1 --> CA2 --> E5
  S3 --> CA2
  E0 -. "ingest_duplicates / gaps → quality" .-> E8
  E6 --> E7
  S1 -->|"BUSINV / RSAFS / ISRATIO 动量"| K1
  E6 -->|"拐点确认 / 否决"| J1
  S2 --> W1
  E2 -. "库兹涅茨 j=7：overlap 0.633 合规，但能量不达标" .-> Z1
  K1 -->|"phase_since 作锚"| E7
  J1 --> E7
  E7 -->|"import compose_window.v1（不分叉）"| CMP
  K1 --> ST
  J1 --> ST
  Z1 --> ST
  W1 --> ST
  E5 --> ST
  E6 --> ST
  E7 -->|"guard_ok"| ST
  S3 --> ST
  B3 -->|"backtest.status（holdout 单源）" .-> ST
  CR1 --> ST
  CR2 --> ST
  CR3 --> ST
  CR4 --> ST
  ST --> E8
  E7 --> E8
  E7 --> AC
  AC -->|"断言失败 → 不写盘"| EXIT
  AC -->|"断言通过"| OUT
  S4 -. "只读透传 nesting" .-> E8
  S1 -. "crosscheck.p1b（只读并列）" .-> E8
  E6 -. "quality.guard_obs / guard_months 为顶层单值（基钦 j=5：16 obs / 16 月）<br/>分层差异只在 layers.*.analyzed_band_obs（朱格拉 16 obs = 48 月）" .-> E8
  E8 --> OUT

  OUT -->|"layers.*.turn_window（唯一窗口原料键；顶层不设 window_material）"| FC
  FC -->|"import compose_window.v1（同一实现）"| CMP
  FC --> FCJ

  B1 --> B2 --> B3
  B3 --> B4
  B1 -. "复用 E0–E7 同一代码路径" .-> E3
  B1 -->|"import（回测读窗）"| CMP

  OUT --> V1
  V1 -->|"通过"| D1
  V1 -->|"缺失/schema 不符"| NG1
  V1 -->|"层 state=stale"| NG2
  D1 --> D2
  FCJ -->|"唯一窗口来源"| D3
  D2 -. "window_ref 徽标指向" .-> D3
  OUT -. "允许（人工）" .-> D4
  E8 -. "只存指针" .-> D5

  OUT -. "禁止" .-> N1
  OUT -. "禁止" .-> N2
  E8 -. "禁止" .-> N3
  OUT -. "禁止（无到配比的连线）" .-> N4
  E8 -. "禁止" .-> N5
  E4 -. "禁止" .-> N6
  OUT -. "禁止" .-> N7
  E8 -. "禁止" .-> N8

  OUT -. "并列展示，不替换" .-> U1
  E8 -. "零改动" .-> U3
  OUT -. "不复用" .-> U4
  D2 -. "子页，不新增 Tab" .-> U5
  D3 -. "零改动" .-> U6
```

## 执行顺序（P2-2）

```
timer / CLI → 指纹判定 → 计算（E0–E7） → 组装（E8） → 写盘（OUT） → forecast 组装日历（FC/FCJ） → 前端
```

- 指纹判定**在计算之前**：全等则 `exit 0`，不进入 E0，不写盘（S-AC12）。
- 窗口日历只在 `FC` 之后出现：`OUT` 内**不存在** `from/to/date` 键（S-AC4）；`turn_window.anchor == phase_since`。
- 窗口原料键**唯一**：只存在 `layers.*.turn_window`，顶层不设 `window_material`（N8）。

## `state` 判定矩阵（SPEC §4.1 精简版，命中即停）

| 条件 | `state` |
|---|---|
| `phase=null` 且原因为 `display_only_insufficient_band` | `unavailable` |
| `degraded` 含 `insufficient_n / too_many_gaps / dal_unavailable` | `unavailable` |
| `vintage` 落后 `as_of_month` 超过 `data_lag_months + 2` | `stale`（高于 `provisional`、低于 `unavailable`） |
| `backtest.status=failed` | `provisional` |
| `state_reasons` 非空 | `provisional` |
| 以上皆无且 `phase` 非空 | `confirmed` |

**`state_reasons` 只用 SPEC 码表 14 值**：`edge_guard`、`wavelet_conflict`、`phase_unstable`、`weak_band`、`classifier_sensitivity_high`、`threshold_uncalibrated`、`label_source_self`、`backtest_failed`、`window_inconsistent`、`insufficient_n`、`too_many_gaps`、`dal_unavailable`、`display_only_insufficient_band`、`stale_vintage`。

## 枚举（全图引用 SPEC §4.1，不另立）

| 字段 | 枚举 |
|---|---|
| `mode` | `live / degraded / backtest` |
| `layers.*.state` | `confirmed / provisional / stale / unavailable` |
| `crosscheck.match.<layer>` | `agree` / `disagree_by_<N>m` / `unavailable` |
| `backtest.status` | `passed / failed / untested` |
| API 三态（前端用） | `ok / not_ready / stale`（与层级 `state` 同名不同义） |

## 边界说明

| 边界 | 内容 |
|---|---|
| 62 拥有 | SPEC / 方法契约 / `cycle_realtime.v1` schema / 回测门槛与 NBER 标签清单；**不写产物** |
| 40 拥有 | 引擎脚本、参数文件、IAAFT 标定产物（冻结进 params）、`cycle_realtime.json`、共享模块 `cycle_window_compose.py`；**不写 theory_cycle、不改 allocation** |
| 40 组装器 | `cycle_forecast.py` V1.1：窗口日期唯一出口；`realtime_vintage` 时写 `basis/citation/note` 固定语义，`legacy_projection` 时保留原 `theory_contract` 引用 |
| deploy 拥有 | 新增 `dreambuddy-cycle-realtime.{service,timer}`（累计 cycle timer = 2） |
| 3.1 拥有 | 只读渲染；零重算；不新增 Tab；M0 不出日期，日期归「引擎输出」模块 |
| 19 拥有 | 只读 DAL；本引擎不建表、不回写（幽灵月治理另开工单） |
| 禁止区 | 交易域（23/11/6-TRADING/50）、42/43 直读、`macro_constraint.caps`、`asset_alloc.py` 反向读、写 `theory_cycle.json`、康波自算、产物含日历/仓位数字、顶层 `window_material` |

## 越界点（图上已标）

1. `asset_alloc.py` 读 `cycle_realtime` → 越界（N4）：实时层本轮**没有**到配比的连线。
2. playbook 出现仓位数字 / 产物出现 `point_date / target_price / position_pct` → 越界（N7，§八.1 正则）。
3. 引擎写 `theory_cycle.json` 或改 `cycle_forecast.v1` 既有字段 → 越界（N5）。
4. 交易域（23/11/6-TRADING/50）经 API 间接消费、42/43 直读 → 越界（N1/N2，S-AC15）。
5. 回测支路另写一套相位或窗口逻辑 → 越界：**必须复用 E0–E7 同一代码路径**，窗口公式必须 `import` 同一 `compose_window`（B1/FC → CMP；S-AC16）。
6. `cycle_realtime.json` 内出现日历字段、或前端在 M0 内自行做日期加减 → 越界（N7 + S-AC14）。
7. 对 `kondratieff` 调用任何滤波 → 越界（N6）。
8. 在顶层复制一份 `window_material` → 越界（N8）：`FC` 只读 `layers.*.turn_window`。
9. 生产产物 `threshold_calibrated=false` → 越界（S-AC13）：标定是 V1 出闸前置，`false` 只允许出现在 fixture。

## 本次不改（虚线段）

`p1b_theory_cycle.py` / `theory_cycle.json`、`asset_alloc.py`、`allocation_plan.json`、`macro_constraint`、`p1_real_cycle.py` / `p1_ma200_anchor.py` / `cycle_state.json` / `/api/cycle/state`、`src/lib/cycle-window.ts`、`TABS` 六项、18 域采集代码 —— 全部零改动；`cycle_forecast.py` 仅加性（点线框 ASM）。
