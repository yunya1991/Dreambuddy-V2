# DESIGN — 周期实时状态引擎 · 数据消费图（v0.3）

> 对应 SPEC：[SPEC-62-周期实时引擎-v0.1](../SPEC-62-周期实时引擎-v0.1.md)（文件名仍 v0.1，内容为 **v0.3**）
> v0.3.1 对齐：参考行规范化（month-start）/ 留一重估 / 库兹涅茨 overlap 0.633 / NBER 外部标签 / monotonic 用 NASDAQCOM
> 口径：数据源 → 采集 → 存储 → 产物键 → API → 前端；标 producer/consumer、字段与单位、降级分支。

## 1 · 主链路（生产者 → 消费者）

```mermaid
flowchart LR
  subgraph SRC["① 数据源 · producer: 18 域 FRED 采集（原序列单位，仅作背景，不换算）"]
    A1["mm_metrics · BUSINV / ISRATIO<br/>参考行 418（原始 419 行，剔 1 条 ingest 快照）"]
    A2["mm_metrics · RSAFS 419（653 行）· GPDI 季 319（553 行）<br/>INDPRO 1296（2217 行）· HOUST 815（816 行）"]
    A3["mm_metrics 辅助（不进带通）<br/>PPIACO / CPIAUCSL / PAYEMS / UNRATE / M2SL<br/>JTSJOL / JTSQUR / ICSA"]
    A4["mm_metrics 背景（不进带通）<br/>WALCL / RRPONTSYD / DTWEXBGS / T10Y2Y / DFII10<br/>VIXCLS / DCOILWTICO / NASDAQCOM（monotonic 标的）<br/>SP500 2016-11 起 → 禁作标的"]
    A5["实测缺失 0 条<br/>XAU / XCU / UMCSENT / NEWORDER / TCU / PERMIT / DGORDER / AWHAETP"]
  end

  subgraph NORM["② 参考行规范化 · consumer: 引擎 E0（§2.4 · month-start）"]
    N1["参考行判定：timestamp 恰为 YYYY-MM-01 00:00:00<br/>（PK 保证每月唯一，无需 tie-break）"]
    N2{"timestamp == 当月 1 日 00:00:00 ?"}
    N3["保留为参考行"]
    N2X["其余全部 ingest 快照 → 剔除<br/>→ quality.ingest_duplicates 清单<br/>（RSAFS/GPDI 各 234、INDPRO 921、其余各 1）"]
    N4["在该序列原生频率网格判空洞<br/>月频按月 / 季频按季<br/>gap=true，不插值 → quality.gaps 清单"]
    N5{"gap_rate &gt; 5% ?"}
    N6["degraded:too_many_gaps<br/>该层 state=unavailable"]
  end

  subgraph GATE["③ 频率与 level · consumer: E1 / E2（params 预注册）"]
    G1["ppy = 中位观测间隔<br/>月 12 / 季 4 / 周 52 / 日 252"]
    G2["单 level（禁止多级求和，带宽比恒 2:1）<br/>2^j ≤ band_low_obs &lt; band_high_obs &lt; 2^(j+1)<br/>无合规 j → overlap 最大且 ≥0.60，否则 weak_band=true"]
    G3{"n_obs ≥ 2^(j+2) ?"}
    G4["analyzed_band_obs = 2^j 至 2^(j+1)（半开区间 · 观测数）<br/>guard_obs = ceil(0.25 × 2^(j+1))（观测数）<br/>guard_months = round(guard_obs × 12 / ppy)（月）"]
  end

  subgraph CAL["③b IAAFT 弱带标定（V1 出闸前置 · §3.7）"]
    K1["in_sample 2000-01..2014-12 上标定<br/>1000 次 IAAFT → A_z 的 5% 分位"]
    K2["每层 weak_band_threshold + 脚本哈希<br/>冻结进 cycle_realtime_params.json"]
    K3["生产产物 threshold_calibrated 必须为 true<br/>false 只允许出现在测试 fixture（S-AC13）"]
  end

  subgraph CALC["④ 计算 · consumer: E3–E7"]
    C1["MODWT 单层 D_j（db4 主 / sym8 对照）<br/>单位：原序列单位"]
    C2["Hilbert + 端点留一重估（§3.5）<br/>phase_angle_deg（度）/ amplitude_z（倍 σ）/ period_est_months（月）<br/>phase_edge_trim_obs=1 · retest_dphi_deg<br/>abs(Δφ)≤30° 且 ΔT 相对差≤20% → phase_angle_state=stable"]
    C3["基钦四象限（phase_method=inventory_quadrant）<br/>window_method=modwt_hilbert<br/>phase / phase_since / 滞回 2 月<br/>sensitivity.A/B/C 的 phase_since + span（月）"]
    C4["Bry-Boschan 确认（phase_method=modwt_bb）<br/>朱格拉 phase / phase_since（YYYY-MM）"]
    C5["turn_window 原料（月 · 自 anchor 起的总月数）<br/>anchor / elapsed_months<br/>dist_raw.p25/p50/p75 · residual.point/lo/hi<br/>composed.w25/w50/w75 · guard_ok<br/>formula_version=compose_window.v1"]
    ST["state 判定（§4.1 矩阵 · 命中即停）<br/>unavailable → stale → provisional → confirmed<br/>state_reasons（14 码值）· degraded · mode"]
    AC["S-AC4 一致性断言<br/>turn_window.anchor == phase_since<br/>turn_window 内无 from/to/date；顶层无 window_material"]
  end

  subgraph DEG["降级与不可用（同层写入，不抛异常）"]
    X1["degraded:insufficient_n<br/>state=unavailable"]
    X2["weak_band=true<br/>state ≤ provisional"]
    X3["display_only_insufficient_band<br/>state=unavailable<br/>不出 phase / 不出 turn_window / 无强度条"]
    X4["wavelet_conflict=true<br/>state ≤ provisional"]
    X5["guard_ok=false<br/>w25=w75=w50=elapsed<br/>state_reasons 增 window_inconsistent"]
    X6["degraded:dal_unavailable<br/>mode=degraded · exit 0"]
    X7["stale_vintage<br/>vintage 落后 as_of 超 data_lag_months+2<br/>该层 state=stale"]
  end

  CMP[["40/scripts/cycle_window_compose.py（共享模块）<br/>compose_window.v1 唯一定义处·禁止分叉<br/>w25=max(p25, elapsed+residual.lo, elapsed)<br/>w50=max(median(p50, elapsed+residual.point), w25)<br/>w75=max(p75, elapsed+residual.hi, w50)"]]

  subgraph ASM["⑤ 窗口组装 · consumer: cycle_forecast.py v1.1（仅加性）"]
    FC["from = anchor + composed.w25<br/>to = anchor + composed.w75<br/>source_kind=realtime_vintage 时：<br/>basis=cycle_realtime.json#layers.l.turn_window · citation=compose_window.v1 · note 固定模板"]
    FCJ["cycle_forecast.json#windows<br/>from/to（YYYY-MM）· 唯一窗口 SOT（E-AC15 不变）"]
    FCL["无实时物料 → source_kind=legacy_projection<br/>保持原 theory_contract 引用（不覆盖审计链）"]
  end

  subgraph ART["⑥ 产物 · producer: 40 引擎"]
    P1["cycle_realtime.json（schema=cycle_realtime.v1）<br/>mode / layers / agreement / nesting / roadmap<br/>watchlist / crosscheck / backtest / quality / data_gaps / disclaimer<br/>顶层不设 window_material"]
    P2["BACKTEST-62-cycle-realtime-v0.1.json/.md<br/>in_sample / holdout / status（单源）"]
    P3["cycle_realtime_params.json（人工维护 + 标定冻结）"]
  end

  subgraph BT["回测（consumer: 同一代码路径 · 离线）"]
    BT1["--mode backtest<br/>in_sample 2000-01..2014-12（定参·不授权 confirmed）<br/>holdout 2015-01..2026-06（一次性评估）"]
    BT2["turn_recall / confirm_lag_months（上界·越小越好）<br/>coverage_w / coverage_p / flip_ratio<br/>monotonic_p（标的 NASDAQCOM）"]
    BT3["外部标签 = NBER 商业周期峰谷<br/>label_source ∈ nber / self；self 禁升 confirmed"]
    BT4["backtest.status ∈ passed / failed / untested（只由 holdout 决定）"]
  end

  R0{"3.1 API 读时校验<br/>schema / 新鲜度 / 禁止键"}
  RN["API 态 not_ready（无产物 / schema 不符）<br/>整块不渲染"]
  RS["API 态 stale（层 state=stale / 产物不可读）<br/>顶部黄条"]
  R1["/api/cycle/realtime（只读 · 白名单 · 零算术）"]

  subgraph FE["⑦ 前端（consumer: API）"]
    F1["M0 CycleRealtime.tsx<br/>相位环 / amplitude_z 强度条 / state 徽标"]
    F2["窗口：只显示 window_ref 徽标<br/>不渲染任何日期"]
    F3["roadmap S0–S4 + watchlist 状态灯"]
    F4["基钦三跑三点 + span ／ crosscheck.match 并列"]
    F5["backtest 指标 + known_bias ／ data_gaps ／ 免责块"]
    FW["既有「引擎输出」模块（不改）<br/>按 cycle_forecast.windows 渲染 from/to"]
  end

  A1 --> N1
  A2 --> N1
  A1 -. "DAL 不可读 / 表缺" .-> X6
  A3 -. "仅观测项/交叉校验，不进带通" .-> C3
  A4 -. "背景对照，不进带通" .-> P1
  A5 -. "登记 data_gaps（不进计算）" .-> P1

  N1 --> N2
  N2 -->|"是（最早一行）"| N3
  N2 -->|"否"| N2X
  N3 --> N4
  N2X --> N4
  N2X -. "剔除清单入产物" .-> P1
  N4 --> N5
  N4 -. "缺口清单入产物" .-> P1
  N5 -->|"是"| N6
  N5 -->|"否"| G1
  N6 --> P1

  P3 -. "带通 / 门槛 / weak_band_threshold" .-> G1
  P3 -. "level 规则 / guard 规则" .-> G2
  G1 --> G2 --> G3
  G3 -->|"否"| X1
  G3 -->|"是"| G4
  G4 --> C1
  G4 --> C2
  C1 --> C2
  C1 --> C4
  N3 -->|"BUSINV / RSAFS / ISRATIO 动量"| C3
  K1 --> K2 --> K3
  K3 -->|"weak_band_threshold"| C2
  K3 -. "冻结进 params" .-> P3
  C2 -->|"amplitude_z &lt; weak_band_threshold"| X2
  G2 -. "库兹涅茨 j=7 overlap=0.633 合规，但 amp_z=0.41 能量不达标" .-> X3
  C2 -. "去偏后 max abs(Δφ) &gt; 45°" .-> X4
  C2 --> C5
  C3 -->|"phase_since 作锚"| C5
  C4 -->|"phase_since 作锚"| C5
  C5 -. "w25 &gt; w50 或 w50 &gt; w75（输入自相矛盾）" .-> X5
  C5 -->|"import（不分叉）"| CMP
  C5 --> AC
  AC -->|"断言通过才组装"| P1
  X5 -. "回退 w25=w75=w50=elapsed" .-> CMP
  CMP -->|"composed.w25 / composed.w75"| FC
  FC --> FCJ
  P1 -. "该层物料不可用" .-> FCL
  FCL --> FCJ

  C3 --> ST
  C4 --> ST
  C5 --> ST
  X1 --> ST
  X2 --> ST
  X3 --> ST
  X4 --> ST
  X6 --> ST
  X7 --> ST
  BT4 -->|"failed → provisional"| ST
  ST --> P1
  C2 --> P1
  C3 --> P1
  C4 --> P1
  C5 --> P1
  X1 --> P1
  X2 --> P1
  X3 --> P1
  X4 --> P1
  X5 --> P1
  X7 --> P1

  BT1 --> BT2 --> BT3 --> BT4
  BT4 --> P2
  BT1 -. "复用 E0–E7 同一代码路径" .-> C1
  BT1 -. "import（回测读窗）" .-> CMP

  P1 --> R0
  R0 -->|"缺失 / schema 不符"| RN
  R0 -->|"层 state=stale"| RS
  R0 -->|"通过"| R1
  R1 --> F1
  R1 --> F2
  R1 --> F3
  R1 --> F4
  R1 --> F5
  FCJ -->|"既有链路（不改）"| FW
  F2 -. "window_ref 徽标指向" .-> FW
```

## 2 · 字段与单位契约（前端禁止换算）

### 2.1 块级字段（§4 顶层）

| 产物键 | 单位 | 语义 | 前端处理 |
|---|---|---|---|
| `mode` | 枚举 | `live / degraded / backtest` | 徽标；`backtest` 不入生产展示 |
| `input_fingerprint.<series>` | `{max_month, n_obs, sha256_tail24}` | 指纹三元组 | 不展示（服务端判定） |
| `capability.*` | 枚举 / bool | 能力边界自述 | 折叠披露 |
| `agreement.score` / `.verdict` / `.formula_version` | 0–1 / 枚举 / 常量 | `agreement.v1` 一致度 | 只显示；不反推相位 |
| `nesting.consistent` / `.violations` / `.ratio` / `.source` | bool / 数组 / 字符串 | `theory_cycle.json#nesting` 只读透传 | 只显示 |
| `roadmap.anchor_month` | `YYYY-MM` | 路线图锚 | 折叠 |
| `roadmap.segments[].from_month` / `.to_month` | `YYYY-MM` | 段边界（**与窗口无关**） | M0 不渲染，交「引擎输出」 |
| `roadmap.segments[].horizon_months` | 月 | 段视界 | 直接显示 |
| `roadmap.segments[].window_ref` | 窗口 id 字符串 | 指向 `cycle_forecast.windows` | 徽标/深链，本层不生成本层日期 |
| `roadmap.segments[].starts_in_sector` | `S0–S4` | 窗口起点越段标记 | 徽标 |
| `watchlist[].{id,layer,role,series,stat,op,consecutive,status,template_version}` | — | 观测项模板实例 | 状态灯 + 原样阈值 |
| `crosscheck.p1b.{kitchin_phase,phase_since,generated_at}` | — | p1b 并列值 | 并列展示 |
| `crosscheck.match.<layer>` | 枚举 | `agree` / `disagree_by_<N>m` / `unavailable` | 直接渲染枚举名 |
| `backtest.status` | 枚举 | `passed / failed / untested`（只由 holdout 决定） | 徽标 |
| `backtest.known_bias` / `.report_ref` | 常量 / 路径 | `no_true_vintage` / 报告路径 | 声明 + 链接 |
| `backtest.in_sample` / `backtest.holdout` 的 `{window, n_vintages, turn_recall, confirm_lag_months, coverage_w, coverage_p, flip_ratio, monotonic_p, label_source}` | 区间 / 计数 / 比率 / 月 / p 值 / 枚举 | 分期回测块 | 汇总展示 |
| `quality.{guard_obs,guard_unit,guard_months}` | 观测数 / 单位 / 月 | guard 宽度（**顶层单值 = 基钦口径 16 obs / 16 月**） | 折叠披露 |
| `quality.{boundary_affected,wavelet_conflict,classifier_sensitivity}` | bool / 枚举 | 稳健性标记 | 徽标 |
| `quality.ingest_duplicates` / `quality.gaps` | 记录清单 | 参考行剔除与缺口 | 披露（不进计算） |
| `quality.threshold_calibrated` | bool | 生产**必须** `true`（标定已冻结进 params） | `false` 视为未出闸（仅 fixture） |
| `quality.degraded` | string[] | 原因码 | tooltip |
| `data_gaps` | string[] | 实测缺失序列 | 免责块 |
| `disclaimer` | 文本 | 免责声明 | 原样渲染 |

### 2.2 分层字段（§4.1）

| 产物键 | 单位 | 语义 | 前端处理 |
|---|---|---|---|
| `layers.*.phase` | 枚举 | 基钦四相位 / `expansion` / `contraction` / null | 直接渲染，禁止映射成涨跌 |
| `layers.*.phase_method` | 枚举 | `inventory_quadrant` / `modwt_bb` / `literature_phase_table` / `display_only` | 口径徽标 |
| `layers.*.window_method` | 枚举 | `modwt_hilbert` / `none`（库兹涅茨、康波为 `none`） | 口径徽标 |
| `layers.*.phase_since` | `YYYY-MM` | 最后确认切换月（窗口**唯一锚点**） | 直接显示，不做日期算术 |
| `layers.*.elapsed_months` | 月 | `as_of − phase_since` | 直接显示 |
| `layers.*.phase_confidence` | 枚举 | `high / medium / low / none` | 徽标 |
| `layers.*.phase_angle_deg` | 度 0–360 | Hilbert 相位 | 只画刻度 |
| `layers.*.phase_angle_state` | 枚举 | `stable / unstable / unavailable` | 徽标 |
| `layers.*.phase_edge_trim_obs` | 观测数 | 留一重估 = 1 | 折叠说明 |
| `layers.*.retest_dphi_deg` | 度 | 留一重估的 `abs(Δφ)`（≤30° 为 stable） | 折叠证据 |
| `layers.*.amplitude_z` | 倍标准差 | `A/std(D_j)` | 强度条；`weak_band=true` 转黄 |
| `layers.*.weak_band` | bool | 低于 `weak_band_threshold` | 黄标 + `state ≤ provisional` |
| `layers.*.period_est_months` | 月 | 钳位后瞬时周期 | 显示并附 `period_valid` |
| `layers.*.analyzed_band_obs` | 观测数区间 | 实际分析带（披露声明带偏差） | 折叠披露 |
| `layers.*.turn_window.anchor` | `YYYY-MM` | 恒 = `phase_since` | 只作标签 |
| `layers.*.turn_window.elapsed_months` | 月 | 自 anchor 已过月数 | 直接显示 |
| `layers.*.turn_window.dist_raw.p25/p50/p75` | 月（**自 anchor 总月数**） | 历史典型相位长度分位 | 画原料区间，不做日期加减 |
| `layers.*.turn_window.residual.point/lo/hi` | 月（**自 anchor 总月数**） | 残余相位估计 | 画原料区间 |
| `layers.*.turn_window.composed.w25/w50/w75` | 月（**自 anchor 总月数**） | `compose_window.v1` 输出 | 只读展示，不改算 |
| `layers.*.turn_window.formula_version` | 常量 | `compose_window.v1` | 显示版本 |
| `layers.*.turn_window.guard_ok` | bool | 标准化为**非严格单调** `elapsed ≤ w25 ≤ w50 ≤ w75` → `true`；输入自相矛盾 → `false` 且 `w25=w75=w50=elapsed` | 失败徽标（`false` 时同时出现 `state_reasons=window_inconsistent`） |
| `layers.*.state` | 枚举 4 值 | `confirmed / provisional / stale / unavailable` | 徽标（唯一枚举源） |
| `layers.*.state_reasons` | string[] | SPEC 14 码值之一 | tooltip |
| `layers.*.vintage` / `layers.*.data_lag_months` | `YYYY-MM` / 月 | 数据末期 / 发布滞后（`stale` 判据：落后超 `data_lag_months+2`） | 折叠 |
| `layers.*.series_used` | string[] | 主/辅序列 | 折叠 |
| `layers.*.sensitivity` | object | 基钦 `A/B/C` 的 `phase_since` + `span`（月） | 三点并列 + 跨度 |
| `layers.*.evidence_level` / `counts_weight` / `direction` | 枚举 / bool / null | 康波恒 `C` / 恒 `false` / 恒 `null` | 只读标签 |

## 3 · 原序列单位（仅作背景，**不换算**）

| 序列 | 层 | 观测间隔 | `n_obs`（规范化后 / 原始行数） | 声明通带 | 单位口径 |
|---|---|---|---|---|---|
| `BUSINV` | 基钦 库存 | 月（31 天） | **418** / 419 | 36–60 月 | 原序列单位，仅作背景，不换算 |
| `ISRATIO` | 基钦 交叉校验 | 月（31 天） | 418 / 419 | 同上 | 原序列单位，仅作背景，不换算 |
| `RSAFS` | 基钦 销售 | 月（30 天） | 419 / 653（剔 234 条 ingest 快照） | 同上 | 原序列单位，仅作背景，不换算 |
| `GPDI` | 朱格拉 设备投资 | **季（90 天）** | 319 / 553（剔 234 条快照；按季网格 gap=0%） | 28–44 季 | 原序列单位，仅作背景，不换算 |
| `INDPRO` | 朱格拉 辅证 | 月（30 天） | 1296 / 2217（剔 921 条快照） | 同上 | 原序列单位，仅作背景，不换算 |
| `HOUST` | 库兹涅茨（display_only） | 月（31 天） | 815 / 816 | 180–300 月 | 原序列单位，仅作背景，不换算 |

> `n_obs` 一律为剔除 `ingest_duplicate` 后的口径；括号/斜杠后为原始行数。单位一律**不换算、不做量级推断**；只允许用 `ppy` 做「观测数 ↔ 周期长度」折算（§2.5）。前端不显示原序列量纲。

## 4 · 降级分支表

| 触发 | 产物表现 | 前端表现 |
|---|---|---|
| DAL 不可读 / 表缺 | 全层 `degraded:dal_unavailable`，`mode=degraded`，exit 0 | API 态 `not_ready`（整块） |
| 非参考行（timestamp 非当月 1 日 00:00） | ingest 快照剔除 → `quality.ingest_duplicates[{series,dropped_rows,last_snapshot}]` | 披露「已剔除 N 条 ingest 快照」 |
| 快照占比 > 0.5 或参考月大幅落后快照月 | `degraded:normalize_suspect`（防上游改时间戳约定） | 黄色「规范化可疑」 |
| 原生频率网格出现空洞 | `gap=true`（**不插值**）→ `quality.gaps`；该月不得作为 confirmed 拐点位置 | 披露缺口数 |
| `gap_rate > 5%` | `degraded:too_many_gaps` + `state=unavailable` | 该层卡置灰「缺口过多」 |
| `n_obs < 2^(j+2)` | `degraded:insufficient_n` + `state=unavailable` | 该层卡「样本不足」 |
| 无合规倍频程（overlap < 0.60） | `weak_band=true`，`state ≤ provisional` | 黄色「弱带」徽标 |
| 库兹涅茨本轮 | `overlap=0.633` 合规但 `amp_z=0.41` 能量不达标 → `state=unavailable` + `state_reasons=[display_only_insufficient_band]` | 卡显示「带宽合规但能量不达标 → 本期 display_only」，无强度条 |
| `amplitude_z < weak_band_threshold` | `weak_band=true` + `state ≤ provisional` | 强度条转黄「弱信号」 |
| 标定未完成 | `threshold_calibrated=false` → 不得出闸（生产必须 `true`，S-AC13） | 仅 fixture 可见，生产不渲染 |
| 留一重估超限 | `abs(Δφ)>30°` 或 `ΔT 相对差>20%` → `phase_angle_state=unstable` + `state_reasons=phase_unstable` | 徽标「端点不稳」 |
| db4/sym8 去偏后冲突 | `wavelet_conflict=true` + `state_reasons=wavelet_conflict` | 徽标「双小波冲突」 |
| 基钦三跑 `span > 12` | `state_reasons=classifier_sensitivity_high` + `sensitivity.A/B/C` | 三点并列 + 悲观/乐观边界，`state ≤ provisional` |
| 窗口输入自相矛盾 | `guard_ok=false`，`w25=w75=w50=elapsed`，`state_reasons` 增 `window_inconsistent` | 窗口卡显示「原料不一致，已回退持平时长」 |
| holdout 未过门槛 | `backtest.status=failed` → 全层 `state ≤ provisional` + `state_reasons=backtest_failed` | 红色「未通过回测」徽标 |
| 层无外部标签 | `label_source=self` → `state_reasons=label_source_self`，禁升 `confirmed` | 徽标「无外部标签」 |
| `vintage` 落后 `as_of` 超 `data_lag_months+2` | `state=stale` + `state_reasons=stale_vintage` | API 态 `stale` → 顶部黄条 |
| forecast 侧无实时物料 | `windows[].source_kind=legacy_projection`（保留原 `theory_contract` 引用） | 「引擎输出」模块按 forecast 渲染，M0 不显示日期 |
| `input_fingerprint` 三元组全等 | 不写文件（`--if-new-data`） | 沿用上次产物 |

## 5 · 生产者 / 消费者矩阵

| 产物 | producer | consumer | 禁止消费者 |
|---|---|---|---|
| `cycle_realtime.json` | 40 `cycle_realtime.py` | 3.1 API/前端、40 `cycle_forecast.py`、62 人工研究 | 23 / 11 / 6-TRADING / 50、42 / 43、`asset_alloc.py` |
| `cycle_forecast.json#windows` | 40 `cycle_forecast.py` v1.1（唯一窗口 SOT） | 3.1 `cycle-window.ts` / 「引擎输出」模块 | 本引擎（**不得**反向写入 `from/to`） |
| `cycle_window_compose.py` | 40（共享模块，V2 新增） | `cycle_forecast.py` + 本引擎回测（`import` 同一实现） | 任何人另写一份窗口公式 |
| `cycle_realtime_params.json` | 人工 + 用户签署 + **IAAFT 标定冻结** | 引擎全部 | 前端（不得暴露阈值以规避调参） |
| `BACKTEST-…json/.md` | 引擎 `--mode backtest` | 引擎（注入 `status`）、评审 | 前端（只暴露 `status` 与汇总） |
| `mm_metrics` | 18 域 FRED 采集 | 本引擎（只读） | 本引擎**不得写入** |
| `theory_cycle.json` | p1b（日更） | 本引擎 `crosscheck` / `nesting`（只读透传） | 本引擎**不得写入** |
| `allocation_plan.json` | `asset_alloc.py`（季度） | playbook 仅存**指针路径** | 本引擎**不得改写** |

## 6 · 示例复算（示例值 · 与 SPEC §3.4 同一组输入 · 标 `computed_by`）

基钦（示例）：`anchor=2024-09`、`elapsed_months=27`、`dist_raw={p25:25,p50:28,p75:34}`、`residual={point:21,lo:16,hi:26}`。

| 量 | 值 | `computed_by` |
|---|---|---|
| `T2_lo` | 43 月 | `27 + 16` |
| `T2_hi` | 53 月 | `27 + 26` |
| `composed.w25` | 43 月 | `max(25, 43, 27)` |
| `composed.w50` | 43 月 | `max(median(28, 27+21=48)=38, w25=43)` |
| `composed.w75` | 53 月 | `max(34, 53, w50=43)` |
| `guard_ok` | true | `elapsed 27 ≤ w25 43 ≤ w50 43 ≤ w75 53`（非严格单调） |
| `windows[].from` | 2028-04 | `anchor + w25`（由 forecast 计算） |
| `windows[].to` | 2029-02 | `anchor + w75`（由 forecast 计算） |

朱格拉（示例）：`anchor=2024-10`、`elapsed=26`、`dist_raw={30,34,40}`、`residual={16,11,22}` → `w25=max(30,37,26)=37`、`w50=max(median(34,42)=38, 37)=38`、`w75=max(40,48,38)=48` → `from=2027-11`、`to=2028-10`。

## 7 · 数据流时序（一次 live 运行，P2-2 顺序）

```mermaid
sequenceDiagram
  participant T as timer / CLI
  participant E as cycle_realtime.py
  participant D as mm_metrics（只读）
  participant P as params.json（含标定冻结）
  participant C as cycle_window_compose
  participant F as cycle_realtime.json
  participant FC as cycle_forecast.py
  participant A as /api/cycle/realtime
  participant UI as CycleRealtime（M0）

  T->>E: 07:35 触发
  E->>D: 读三元组 {max_month, n_obs, sha256_tail24}
  E->>E: 指纹判定：全等 → exit 0（不写盘）
  E->>P: 读带通 / level 规则 / guard / weak_band_threshold
  E->>D: 参考行规范化（month-start 保留 / 剔 ingest 快照 / 原生网格标 gap）+ vintage 截断
  E->>E: MODWT 单层 → Hilbert + 留一重估 → 四象限 / BB → guard → turn_window 原料
  E->>C: import compose_window.v1（算 w25/w50/w75）
  E->>E: state 判定（unavailable→stale→provisional→confirmed）→ roadmap / watchlist / agreement / nesting
  E->>F: 原子写 tmp + os.replace
  FC->>F: 读 layers.*.turn_window（唯一原料键）
  FC->>C: import 同一实现 → from = anchor + w25 / to = anchor + w75
  FC->>FC: 写 cycle_forecast.json#windows（唯一窗口 SOT）
  UI->>A: GET
  A->>F: 读 + schema / 新鲜度 / 禁止键校验
  A-->>UI: 白名单 JSON（或 API 态 not_ready / stale）
```
