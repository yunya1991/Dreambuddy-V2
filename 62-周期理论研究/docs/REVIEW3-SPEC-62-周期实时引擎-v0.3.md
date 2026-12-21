# REVIEW3（轻量复核）：SPEC-62-周期实时引擎 v0.3 → v0.3.1

> 复核对象：[SPEC-62-周期实时引擎-v0.1.md](../SPEC-62-周期实时引擎-v0.1.md)（文件名 v0.1，内容 **v0.3.1**）
> 前序：[REVIEW v0.1](./REVIEW-SPEC-62-周期实时引擎-v0.1.md)（P0×7/P1×12/P2×9）、[REVIEW2 v0.2](./REVIEW2-SPEC-62-周期实时引擎-v0.2.md)（5/7 关闭 + 新 P0×3 + 残留 P0×2）
> 范围（**限定**）：只判 REVIEW2 的 **3 条新 P0（N1/N2/N3）** 与 **2 条 P0 残留（P0-3/P0-5）**，外加三图 agent 报告的 **6 处小缺口（G1–G6）**。不重开已关闭的 P0-1/2/4/6/7，不逐条重审 P1/P2。
> 配套三图（已同步 v0.3.1）：[arch](./DESIGN-62-cycle-realtime-arch.md)、[data](./DESIGN-62-cycle-realtime-data.md)、[frontend](./DESIGN-62-cycle-realtime-frontend.html)
> 复核输入：`19-数据访问层/data/dreambuddy_core.db#mm_metrics`（**只读**，2026-12-21 逐行实测）、`40/scripts/cycle_forecast.py`、`40/cycle_forecast.json`
> 说明：6 处小缺口与 N2/P0-5 的补丁由实现方在复核前落到 v0.3.1（落点见 SPEC §十二）；本节按**补丁后文本 + 库内实测**判定，未改任何代码。

---

## 结论

**PASS（可进入 Plan）。**

| 项 | 判定 | 一句话 |
|---|---|---|
| N1 端点判据别名化 | **CLOSED** | 改留一重估（比较 `n` 与 `n−1` 在公共末点的 φ/T），删除「相隔半周期比相位」；补 S-AC20 双向单测 |
| N2 `confirmed` 封死 / 康波独占 | **CLOSED** | 矩阵补 `evidence_c` 行 + `phase=null` 兜底 + `stale` 独立行；朱格拉经 NBER + holdout 可达 `confirmed`，康波封顶 `provisional`；S-AC7 与层 `state` 解耦 |
| N3 库兹涅茨 overlap 反证 Q3 | **CLOSED** | 表改 0.633（合规），`display_only` 依据换成**能量**（`amp_z=0.41`）并写成 params 标志；S-AC6 改为「由规则计算」 |
| P0-3 算术/窗口长度 | **CLOSED** | §3.2 单 level + overlap 分母定义 + `n≥2^(j+2)` + j 钳位；§3.8 expanding、删 8× 门槛；计数按实测校正 |
| P0-5 幽灵月/缺月 | **v0.3 原规则不成立 → 已重写 → CLOSED** | 实测反证 first-print：会造出假 2026-12 参考月并丢掉真实 2026-11；改为**参考行判定**（`timestamp` 恰为当月 1 日 00:00），六序列内部缺口 0 |
| G1–G6 小缺口 | **6/6 补齐** | 见「表二」 |

> 唯一需要强调的是：**P0-5 不是「补措辞」能关的**。v0.3 的 first-print 在库内真实数据上会错两个月，本轮按实测重写规则后才关闭；Plan 与实现必须以此为准，不得回退到 first-print。

---

## 表一 · 5 条 P0 逐条判定

| 编号 | 判定 | 证据（v0.3.1 落点） | 我的独立复算 / 实测 |
|---|---|---|---|
| **N1** | **CLOSED** | §3.5：删「比较 `φ(as_of)` 与 `φ(as_of−phase_edge_trim_obs)`」；改为①用 `n−1` 观测重跑同一管线，在公共末点 `t*=n−1` 比 `φ_A/φ_B`，`\|Δφ\|≤30°` 且 `ΔT≤20%` → `stable`；②自洽检查 `\|Δφ_实际(t*→as_of) − 360/T\|>45°` → `unstable`；`phase_edge_trim_obs=1`、`retest_dphi_deg` 上产物；S-AC20 增「合成 `sin(2πt/60)` → stable、随机游走 → unstable」 | 旧判据对 T∈(32,64) 恒 `Δφ=32/T∈(180°,360°)`，确属与周期同义的别名函数，已消除；新判据的输入是「多加一个末点对公共末点相位的影响」，与 T 无解析同义关系。30°/20%/45° 三个数仍无标定出处 → 归入 P2 阈值台账（不阻塞） |
| **N2** | **CLOSED** | §4.1 矩阵重写为 **6 行按序命中**：`phase=null`（display_only 或无原因兜底）→ `unavailable`；`degraded` 三类 → `unavailable`；`stale_tolerance_months=2` → `stale`；`backtest.status=failed` → `provisional`；`state_reasons` 非空（**含 `evidence_c`**）→ `provisional`；其余且 `phase` 非空 → `confirmed`。§3.3 康波行新增 `state_reasons=["evidence_c"]`；§5.2 明写各层可达上限 | 四层代入：基钦（`span=50>12` → `classifier_sensitivity_high`）→ provisional；朱格拉（NBER + holdout 四项过门槛 + 无码）→ **confirmed 可达**；库兹涅茨（`display_only=true`）→ unavailable；康波（`evidence_c`）→ provisional。矩阵无空洞、无「只有康波能 confirmed」；S-AC7 改为断言 **BB 拐点列表**，不再要求层 `state=confirmed` |
| **N3** | **CLOSED** | §3.2 库兹涅茨行改 `j=7、128–256 月、overlap=0.633（76/120，合规）`；`display_only` 依据改「`amp_z=0.41` 低于 IAAFT 5% 分位（能量不足）」，且写成 `params.layers.kuznets.display_only=true`；S-AC6 改为「level 由 params 规则**计算**，库兹涅茨因 params 标志 → `unavailable`」 | 复算：带 180–300（长 120），`[128,256)` 交集 76 → 76/120=**0.6333**；`[256,512)` 交集 44 → 0.3667。表内数字与公式一致；`n=815≥2^9=512`，`j_used=min(7,⌊log₂815⌋−2=7)=7`。Q3 决策与「带宽合规」不再互斥 |
| **P0-3** | **CLOSED** | §3.2 单 level（禁多级求和）+ `overlap_ratio` 分母写明 `/|band|` + `n≥2^(j+2)` + `j_used=min(j,⌊log₂n⌋−2)`；§3.8 窗口长度改 expanding、删「8×上沿」；§2.1 增「参考行数（总行数）」两列；§3.2 表 `n_obs` 改为 418/319/815 | 复算：基钦 `j=5`、overlap 1.00、418≥128；朱格拉 `j=5`、0.75、319≥128、`j_used=min(5,8−2)=5`；库兹涅茨 `j=7`、815≥512、`j_used=7`。三行全部自洽；文档数字仍手写，但 S-AC6 已改成「规则计算」断言之，V2 必须由代码打印 |
| **P0-5** | **CLOSED（规则已重写）** | §2.4 重写：**参考行 = `timestamp` 恰为 `YYYY-MM-01 00:00:00`**（PK 保证每月唯一，无需 tie-break）；其余行判 ingest 快照剔除并计入 `quality.ingest_duplicates[{series,dropped_rows,last_snapshot}]`；gap 在原生 ppy 网格判；`normalize_suspect` 守门；S-AC18 改为断言「RSAFS 保留 2026-11=748738、不存在 2026-12 参考月、六序列内部缺口 0」 | 逐行实测（见「表三」）：day≤3 行中只有「1 日 00:00」是参考行；`RSAFS 2026-12-04 18:00 = 748220` 是 **2026-10** 的值，`2026-12-20 15:00 = 748738` 是 **2026-11** 的值 → first-print（键=timestamp 月 + 最早行）会保留假 12 月、丢掉真 11 月，**错两个月**。参考行判定下：BUSINV 418（1992-01..2026-10 连续）、RSAFS 419（..2026-11）、GPDI 319（..2026-07 季连续）、INDPRO 1296（..2026-12）、HOUST 815（..2026-11），**内部缺口全部为 0** |

---

## 表二 · 6 处小缺口（G1–G6）

| 编号 | 原缺口 | 落点与判定 |
|---|---|---|
| G1 | `derive_of` 未定义 | §3.4 新增裁决：**不引入 `derive_of`**；来源由本层 `formula_version="compose_window.v1"` + forecast 侧 `source_kind/anchor` 表达。✅ |
| G2 | `stale` 的 `+2` 无来源 | §4.1 定义 `stale_tolerance_months=2`（= 两个月频发布周期），冻结进 params，矩阵第 3 行引用。✅ |
| G3 | `weak_band_threshold` 不在 params 结构 | §3.7 新增 params 键位块：`layers.<l>.weak_band_threshold / calibration{script_sha256,calibrated_at,n_surrogate,in_sample} / threshold_calibrated`；顶层 `quality.weak_band_threshold` 删除。✅ |
| G4 | `guard_unit` 枚举 | §4.1 明确 `guard_unit ∈ {"obs"}`（唯一值），月数只由 `guard_months` 表达；枚举汇总表补三行（`guard_unit/classifier_sensitivity/phase_angle_state`）。✅ |
| G5 | `guard_months` 取整口径 | §3.8 写死 `round_half_up`（`.5` 进位）+ `guard.rounding="half_up"` 进 params；基钦 16、朱格拉 48。✅ |
| G6 | `phase_method=display_only × window_method=none` 未成对 | §4.1 新增**配对闭集表**（4 组）+ S-AC19 断言「配对属于闭集」。✅ |

> 顺带关闭 REVIEW2 的 N6（分层量下沉）：`guard_* / boundary_affected / classifier_sensitivity / threshold_calibrated / weak_band_threshold` 全部归属 `layers.*`；顶层 `quality` 只留跨层汇总（`ingest_duplicates / gaps / all_calibrated / degraded_layers`）。

---

## 表三 · 本轮新增实测（可复算，供 Plan/实现核对）

查询口径：`source='fred'`，`mm_metrics.sub_category = <series>`，`metric_name='value'`。

| 序列 | 总行数 | 参考行（当月 1 日 00:00） | 参考覆盖 | 剔除的 ingest 快照 | 内部缺口 |
|---|---|---|---|---|---|
| `BUSINV` | 419 | **418** | 1992-01 → 2026-10 | 1（2026-12-20 04:00，值=2026-10） | 0 |
| `ISRATIO` | 419 | **418** | 1992-01 → 2026-10 | 1（2026-12-20 01:00） | 0 |
| `RSAFS` | 653 | **419** | 1992-01 → 2026-11 | **234**（2026-12-04 18:00 起 233 行 =2026-10 值）+ 2026-12-20 =2026-11 值 | 0 |
| `GPDI` | 553 | **319** | 1947-01 → 2026-07（季连续） | **234**（末条 2026-12-18 carry-forward） | 0（按季网格） |
| `INDPRO` | 2217 | **1296** | 1919-01 → 2026-12 | **921**（含 2026-12-01 01:00–23:00 等日内整点） | 0 |
| `HOUST` | 816 | **815** | 1959-01 → 2026-11 | 1（2026-12-20 05:00） | 0 |

三条关键反证（first-print 不成立）：

1. `RSAFS` 参考行 `2026-11-01 00:00 = 748738` 已存在；`2026-12-04 18:00 = 748220`（=2026-10 值）在时间上更早，first-print 会把它当 2026-12 的「首印」，同时把 `2026-12-20 = 748738` 当重复丢掉 → **既造假月又丢真月**。
2. `BUSINV` 参考行 418 条构成 1992-01..2026-10 的**连续**月序列（418 个月），并不存在「缺 2026-11」的内部空洞——2026-11 尚未发布（2 月滞后），v0.3 的「存在缺月」表述作废。
3. `GPDI` 参考季 319 条 = 1947Q1..2026Q3 连续；末条 `2026-12-18` 是 carry-forward 快照，剔后不存在「2026-Q4 幽灵季」。

`n` 门槛复核（j 不变）：朱格拉 319 ≥ 2^7=128；库兹涅茨 815 ≥ 2^9=512；`j_used` 分别为 5 / 7，与 §3.2 表一致。

---

## 表四 · Plan 必须携带的 P1（不阻塞进入 Plan，但不得再漏）

| 编号 | 内容 | Plan 落点要求 |
|---|---|---|
| N4 | forecast 季度 vs realtime 每日 → 「新相位 + 旧锚窗口」 | 产物增 `crosscheck.window_anchor ∈ {agree,mismatch,unavailable}`；legacy 回退时 `note` 明写已知锚点缺陷 |
| N5 | `guard_obs=16` 不能隔离 MODWT 边界污染（db4 长 8，j=5 单侧约 `(2^5−1)×7=217`） | `boundary_affected` 上产物 + 端点裁剪或 `mode=periodization`；K5 文案不得再写「guard 隔离边界污染」 |
| N7 剩余 | `degraded` 与 `state_reasons` 每码的写入者/字段仍未逐码写明 | 码表加两列「产出者 / 写入字段」，V2 单测覆盖 15 码 |
| N10 | 既有链路 `theory_cycle#kuznets.phase="contraction"` 与 M0 `null/display_only` 同屏矛盾 | `crosscheck.match` 扩四层（允许 `unavailable`），前端并列披露 |
| N11 | 基钦 `compute_policy=shadow_record_only`，`unlock_condition` 三条只落实 1 条 | M0 增 `shadow_record_only` 徽标；`counts_weight=false` 与「不进 λ/仓位」写进 capability |
| P1-6 | `period_est` 对通带的敏感性未覆盖；`mean_cycle_years` 无机器禁令 | 补「产物与源码禁 `mean_cycle_years`」AC，或显式降级为 K7 披露 |
| P1-11 | 康波 θ 映射、`agreement.pairs[]` 结构未定义 | §3.9 补康波四阶段 θ 序位与 `pairs` 元素 schema，否则 S-AC17 无输入 |
| P1-12 | 认知库 `VM-1797827993523-3841e21e` 仍写 `cycle_state.json` | 收尾时 `record` supersedes（Q6），不靠 SPEC 头部追认 |
| P2-1/2/4/5 | `guard_ok` 退化、`w25==w50` 使双口径趋同、API `stale` 阈值、`mode` 层→全局映射 | V3 回测报告里给出 `coverage_w` 与 `coverage_p` 实测差；§四补 `mode` 映射函数 |

> P2-6（§2.4「存在缺月」表述）已随 P0-5 重写作废：实测六序列内部缺口 0。

---

## 进入 Plan 的硬约束（5 条，可直接引用）

1. **参考行判定是唯一口径，禁止回退 first-print。** 实现只允许「`timestamp == YYYY-MM-01 00:00:00` 保留，其余剔」；S-AC18 的六序列计数（418/418/419/319/1296/815）必须由代码打印并与实测一致；`normalize_suspect` 守门必须在（防上游改时间戳约定）。
2. **窗口只有一份实现、一处出口。** `compose_window.v1` 只在 `40/scripts/cycle_window_compose.py`；forecast 与本引擎回测 `import` 同一模块（S-AC16）；`turn_window` 内无 `from/to/date`（S-AC4）；forecast v1.1 必须同步改写 `basis/citation/note`（N9），不允许旧 `basis` 配新锚。
3. **`state` 是 6 行矩阵的单向函数，分层量只在 `layers.*`。** 每码写明产出者与写入字段（N7）；顶层 `quality` 不得再出现 `guard_*`/`weak_band_threshold`/`threshold_calibrated`（S-AC19）；`evidence_c` 必须由康波层规则产出，不得靠人工填。
4. **标定先行。** IAAFT 标定是 V1 出闸前置；生产产物 `threshold_calibrated=false` 视为失败（S-AC13）；`weak_band_threshold` 只来自 `layers.<l>` 且哈希与 params 一致。
5. **只读与红线不变。** 不写 DAL、不补造缺失序列（`data_gaps` 8 条）、不改 `asset_alloc.py`/`theory_cycle.json`/`cycle-window.ts`；`23/11/6-TRADING/50` 引用 0、`42/43` 直读 0（S-AC15）；禁用键正则 0 命中（S-AC2）。

---

## 复核方法与边界

- 只读：`sqlite3 -readonly` 查 `mm_metrics`；未启动任何写操作、未改动 18 域。
- 本轮对 SPEC/三图的修改均由实现方在复核前完成（v0.3.1），复核只判定其文本与实测是否一致；未修改任何代码、未执行 `record/verify`。
- 不重开 P0-1/2/4/6/7；REVIEW2 里已 CLOSED 的 P1 不再复判。
- 仍未验证的假设（留给 V1–V3 实测）：`amp_z` 的 IAAFT 5% 分位在基钦/朱格拉上是否真能达到「非弱带」；holdout 四项门槛是否真能过；`phase_angle_state` 在真实序列上的 stable 占比。

---

## 附 · 复核后 V1/V2 实测修正（2026-12-21）

V2 首次出产物时发现两处判据不可用，已在本轮修正并重标定（SPEC §3.6/§3.7 同步）：

| # | 问题 | 实测证据 | 修法 |
|---|---|---|---|
| F1 | `amp_z = A/std(D_j)` 不是能量判据 | 白噪声也能得 `amp_z≈1.3`、`T≈43` 落在带内 → 弱带门几乎恒假/恒真取决于末端包络 | 弱带改用 `band_share = var(D_j)/Σvar(D_k)`，null = 同长度同方差**高斯白噪声**（1000 次）取 95% 分位 |
| F2 | 双小波判据取全序列 `max` | db4/sym8 减中位偏置后 dev=388°/394°，任何真实序列都会恒 `wavelet_conflict` | 改在参考点 `t*=n−1−guard_obs` 用近 96 点圆均值去偏后取圆周距离（实测 kitchin 11.1°、juglar 4.4°） |

重标定结果（`--force`，见 [CALIBRATION](./CALIBRATION-62-cycle-realtime-v0.1.md)）：

| 层 | in_sample | n | `amp_z`(展示) | `band_share` | 阈值(白噪 q95) | 结论 |
|---|---|---|---|---|---|---|
| 基钦 BUSINV | 2000-01:2014-12 | 180 | 1.1447 | **0.5354** | 0.0587 | 非弱带 |
| 朱格拉 GPDI | 1947-01:2014-12 | 272 | 0.3772 | **0.3403** | 0.0523 | 非弱带 |

对 N2 的影响：**规则与数据两侧都允许 `confirmed`**——朱格拉不再因弱带封顶，holdout 过门槛即可 `confirmed`。本轮 `state` 为：基钦 `provisional`（span=50 + edge_guard）、朱格拉 `provisional`（edge_guard，holdout 未跑）、库兹涅茨 `unavailable`、康波 `provisional`（evidence_c）。
