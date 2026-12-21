# 复核（REVIEW2）：SPEC-62-周期实时引擎 v0.2（含三图）

> 复核对象：`62-周期理论研究/SPEC-62-周期实时引擎-v0.1.md`（文件名 v0.1，内容 **v0.2**，2026-12-21）
> 上一轮：`docs/REVIEW-SPEC-62-周期实时引擎-v0.1.md`（P0×7 / P1×12 / P2×9）
> 配套三图（已同步 v0.2）：`docs/DESIGN-62-cycle-realtime-arch.md`、`docs/DESIGN-62-cycle-realtime-data.md`、`docs/DESIGN-62-cycle-realtime-frontend.html`
> 复核立场：独立复核者（Devil's Advocate）；**不改 SPEC / 不改代码 / 不改三图**
> 复核输入（既存事实核对）：`40/scripts/cycle_forecast.py`、`40/cycle_forecast.json`、`40/theory_cycle.json`、`40/config/theory_cycle_params.json`、`62/schemas/cycle_forecast.v1.schema.json`、`62/theory_contract.v1.json`、`3.1/src/lib/cycle-data.ts`、`3.1/src/lib/cycle-window.ts`、`3.1/src/components/features/cycle/CycleWorkspace.tsx`、`19/data/dreambuddy_core.db#mm_metrics`（只读）

---

## 结论

**禁止进入 Plan。**

v0.2 是**实质修复**而非改措辞：Q1–Q6 被真正落到章节与字段上（窗口归 forecast、相位双管线、state 四值、回测分期、参考月规范化、产物改名），三图也已同步到同一套枚举与公式；上一轮的 7 条 P0 有 5 条在我独立重算后成立关闭。

仍卡住 Plan 的是**三处"作者自己写的算术/门禁把结论反证了"**，全部落在"结果会错 / 不可复现"两类：

1. 库兹涅茨 `overlap_ratio` 的 0.40 / 0.13 与我按其自己公布的公式复算的 0.63 / 0.37 不符——按其公式 j=7 **合规**（≥0.60），于是"无合规倍频程"这个支撑 Q3 `display_only` 的前提不成立，S-AC6 会与实现互斥（P0-3 PARTIAL + 新增 N3）。
2. `phase_edge_trim_obs` 的端点判据（比较相隔 `ceil(0.5×2^(j+1))` 两个点的 φ）在 j=5 层里是**别名函数**：对 T∈(32,64) 月/季，`Δφ=32/T` 恒落在 (180°,360°)，`stable` 只在 T≈32–36 可达，于是`phase_angle_state` 几乎恒 `unstable`（新增 N1）。
3. `confirmed` 对三层自算层**全部封死**（基钦被自身实测 span=50 判 high、标定任务未排期；朱格拉 `label_source=self` 明禁；库兹涅茨 unavailable），而唯一可能落到 `confirmed` 的是**康波**（文献、evidence C、不自算、矩阵未覆盖）——状态机顶态挂在了最不该确认的层上，且 S-AC7「guard 外至少 1 个 confirmed」在产品层不可满足（新增 N2）。

| 计数 | 值 | 说明 |
|---|---|---|
| 原 P0 | **5 / 7 关闭** | P0-1、2、4、6、7 CLOSED；P0-3、P0-5 PARTIAL；0 OPEN |
| 新 P0 | **3** | N1 端点判据别名化、N2 `confirmed` 不可达/康波独占、N3 库兹涅茨 overlap 算术反证 Q3 |
| 遗留 P1 | **4** | 抽查 12 条中 8 CLOSED；P1-1 / P1-6 / P1-11 / P1-12 PARTIAL |
| 新增 P1 / P2 | 8 / 6 | 见「表三」 |

---

## 我复算过的算式（供核对，不引用作者结论）

| # | 命题 | 我的复算 | 与 SPEC 是否一致 |
|---|---|---|---|
| A1 | 基钦 `j` | `ppy=12`，带 36–60；`2^5=32≤36` 且 `60<64` → 整段落入 → `j=5`，`overlap=1.00`；`n=418≥2^7=128`；`j_used=min(5, ⌊log₂418⌋−2=6)=5`；分析带 `[32,64)` | ✅ 与 §3.2 表一致 |
| A2 | 朱格拉 `j` | `ppy=4`，带 28–44（季）；j=4：`44<32` 不成立；j=5：`2^5=32≤28` 不成立 → 无整落 j；回退取最大 overlap：j=4 得 `(32−28)/16=0.25`，j=5 得 `(44−32)/16=0.75` → `j=5`，`0.75≥0.60`；`n=320≥128`；`j_used=min(5,8−2=6)=5`；分析带 `32–64 季` | ✅ 与 §3.2 表一致（"须披露分析带更宽"成立） |
| A3 | 库兹涅茨 `j` | `ppy=12`，带 180–300 月（长 120）；无整落 j；j=7 八度区间 `[128,256)`：交集 `[180,256)` = 76 → **76/120 = 0.633**；j=8 `[256,512)`：交集 44 → **44/120 = 0.367**（若按"除以八度宽"则 0.594 / 0.172）。`n=816≥2^9=512`，`j_used=min(7,⌊log₂816⌋−2=7)=7` | ❌ 表 §3.2 写 `0.40 / 0.13`，两处都对不上；按 SPEC 自己的分母（`/|band|`）j=7 **合规** |
| B1 | `guard_obs` | j=5 → `⌈0.25×2^6⌉=16`；基钦 16 obs / `round(16×12/12)=16` 月；朱格拉 16 obs / `round(16×12/4)=48` 月 | ✅ 与 §3.8 一致 |
| B2 | `phase_since=2024-09` 是否在 guard 外 | `data_cutoff=2026-10`（`cycle_forecast.json` 实测）→ 相隔 26 个月、25 个观测；到 `as_of=2026-12` 为 27 月。两端算法均 `>16` | ✅ 在 guard 外，`confirmed` 在**门禁意义上**可达（但见 N2） |
| C1 | `compose_window.v1` 量纲 | `dist_raw / residual / composed / elapsed` 全部为"自 anchor 总月数"，`elapsed + residual.*` 完成"剩余→总月数"换算 | ✅ 量纲统一（P0-2 的根因已消除） |
| C2 | 单调性 | `w25≥elapsed`、`w50≥w25`、`w75≥w50` 由 `max(...,前一档)` 强制 | ✅ 非严格单调成立；但 arch 图漏写 `max(...,w25)`（见三图节） |
| C3 | SPEC §3.4 示例复算 | `T2_lo=27+16=43`、`T2_hi=27+26=53`、`w25=max(25,43,27)=43`、`w50=max(median(28,48)=38,43)=43`、`w75=max(34,53,43)=53`；`2024-09+43=2028-04`、`+53=2029-02` | ✅ 与 SPEC 完全一致 |
| C4 | 三图示例复算 | 数据图/前端：`dist_raw 44/50/58`、`residual 12/18/24`、`elapsed 27` → `39/44/47.5/58`，`2024-09+44=2028-05`、`+58=2029-07`；朱格拉 `30/34/40`、`11/16/22`、`26` → `37/38/48`，`2024-10+37=2027-11`、`+48=2028-10` | ✅ 与两图一致（示例可用） |

---

## 表一 · 原 P0 逐条判定

| 编号 | 判定 | 证据（章节 / 原文关键句） | 若 PARTIAL 缺什么 |
|---|---|---|---|
| P0-1 窗口 SOT 冲突 | **CLOSED** | ①§一 Q1 表：「实时层只产「窗口原料」；`cycle_forecast` 升 v1.1（只增字段 + 改锚点），窗口仍由 forecast 独家出口，前端仍只读 forecast（不破 E-AC15）」；②§一职责切分图 `cycle_realtime.json ──window_material──▶ cycle_forecast.json#windows ──▶ 前端`；③§3.4「本层产物**不含** `from/to` 日历字段」+ S-AC4「`turn_window` 内**无** `from/to/date` 键」；④§十一「明确不改：`cycle-window.ts`」；⑤实测 `cycle_forecast.json#windows[3]=W-KITCHIN-DUR 2028-03→2031-01` 仍在 forecast 侧，双 SOT 消除 | — （时序风险另计 N4） |
| P0-2 窗口量纲 / 无日历字段 | **CLOSED** | ①§3.4「**无量纲混淆，全部为「自 `phase_since` 起的总月数」**」+ 四字段全为月；②示例复算见 C3、四图示例见 C4 全部自洽；③`from=anchor+w25`、`to=anchor+w75` 由 forecast 计算（§3.4 末行「由 forecast 计算，本层不出现日历」）；④S-AC4 / S-AC16 落为单测 | — （`w25==w50` 退化与 `guard_ok` 判据另计 P2-1/P2-2） |
| P0-3 `J/2^J`/窗口长度算术 | **PARTIAL** | 基钦/朱格拉部分已自洽（A1/A2）；`n_obs` 列已按"唯一月/季"单列（§2.1 `419（419）`/`420（653）`/`320（553）`，与实测一致）；§3.8 已删「8×上沿」改 expanding + `window_obs`。但 §3.2 库兹涅茨 `overlap 0.40 / 0.13` 与 SPEC 自己的公式 `overlap_ratio=|band∩octave_j|/|band|` 复算值 0.633 / 0.367 **不符**（A3），且该表被 §3.2 明写「必须与实现一致，S-AC6 断言」 | ①重算库兹涅茨行并给出分母定义；②按重算结果处置：j=7 合规 → 要么改判据维度（能量/标定，而不是倍频程），要么把阈值提到 `>0.63`；③§3.2 表中所有数字改为"由 params 推导 + 单测"，禁止文档手写（本次 0.40 之误即根因） |
| P0-4 `guard` 不可用 | **CLOSED** | ①§3.8 `guard_obs=⌈0.25×2^(j+1)⌉`，复算 16 / 16（B1）；②「`phase_since` 允许落在 guard 内（它是历史事实）」+ guard 外可达性复算（B2：25–27 obs > 16）→ 不再"恒 provisional"；③三字段 `guard_obs/guard_unit/guard_months` 上产物（§3.8、§4 `quality`）；④S-AC7 双向断言（`≤ n−1−guard_obs` **且** guard 外至少 1 个 confirmed，防空转） | — （`guard` 对 MODWT 边界污染的隔离不成立另计 N5；`confirmed` 实际可达性见 N2） |
| P0-5 幽灵月 / 缺月 | **PARTIAL** | 规则已落地（§2.4 四行流程 + `quality.ingest_duplicates/gaps` + S-AC18 + 数据侧工单）。**只读实测**：`BUSINV/ISRATIO/HOUST` 末行 `2026-12-20` 与前一参考月同值 → 规则可剔；但 `RSAFS` 2026-12-04…12-14 共 **233 行**值 `748220.0`，而 `748220` 是 **2026-10** 的值（2026-11 为 `748738.0`），只有 `2026-12-20` 那 1 行等于前一参考月 → 规则把 233 行当"修订"归入 2026-12；`INDPRO` 2026-11 同月出现 `102.2902 / 103.9506 / 103.3954 / 102.2421` 四个值（月内修订），无 tie-break；`GPDI` 为季频（320 唯一季/跨度 960 月），若按"参考月序列空洞"判 gap 则 `640/960=66.7% > 5%` → `too_many_gaps` → 朱格拉恒 unavailable | ①**gap 判据改在原生频率**（ppy 网格：GPDI 320 季 0 缺失）；②**同月多行 tie-break**（`timestamp ≤ vintage 截断` 的最后一条 last-wins）写进 params；③幽灵判定不能只比"前一参考月"（RSAFS 幽灵值来自前 2 个月），改为"值等于任一已发布参考月且月内无变化"或**先做 vintage 截断**再判；④S-AC18 增一条"未来月不得进入本 vintage"（现规则下 S-AC18 仍会通过，但 2026-12 拿到过期值） |
| P0-6 回测可自欺 | **CLOSED** | ①§5.1 分期表：`in_sample 2000-01–2014-12` 定参「**不授权** `confirmed`」/`holdout 2015-01–2026-06`「过门槛才授权」/全样本「仅描述性」；②§5.2 `confirm_lag_months` 改**上界**并删「提前量」措辞；③`label_source="self"` → 该层「**禁止**升 `confirmed`」；④`monotonic_p` 指定 `SP500` + block bootstrap(block=6) + FDR；⑤`backtest.status` 单源由 holdout 决定（删 `capability.backtest.status`）；S-AC10 | — （两点残留不改变本项关闭：朱格拉 `≤16 季`＝按分析带上沿 64/4，比评审给的 11 季宽 45%；`monotonic_p` 标的在 in_sample 无数据，见 N8） |
| P0-7 红线 AC 不可机检 | **CLOSED** | ①§八.1 改正则 `point_date\|target_price\|expected_return\|"next_turn"\|position_pct\|target_weight_delta`，字段已改名 `turn_window`（S-AC2「`next_turn_window` 已不存在」）；②补了 S-AC3（`direction==null` 且 `counts_weight==false` 全层）与 S-AC15（`23/11/6-TRADING/50` 引用=0、`42/43` 直读=0）；③`state` 扩四值 + §4.1 状态矩阵（单向、可按序单测）+ `mode ∈ {live,degraded,backtest}` + `backtest.status` 单源 + `crosscheck.match` 枚举 | — （矩阵三处空洞与码名不一致见 N7；康波未被矩阵覆盖见 N2） |

---

## 表二 · 原 P1 抽查（必含 P1-1/2/3/7/9/11，另补 3 条）

| 编号 | 判定 | 证据 | 说明 |
|---|---|---|---|
| P1-1 Hilbert 端点 | **PARTIAL** | §3.5 已写 `T(t)` 钳位 + `period_valid` + `phase_edge_trim_obs=⌈0.5×2^(j+1)⌉`（基钦 32 / 朱格拉 32）+ 产物输出。**但判据本身算术错**：`|φ(as_of) − φ(as_of−32)|` 对 j=5 层是 `Δφ=32/T`，T∈(32,64) 时恒落 (180°,360°)，圆距离只在 T∈(32,36.6) 时 ≤45° → `stable` 只在"周期恰等于带下沿"时才可能出现 | 见 N1。门槛"从无 gate"变成"恒 unstable"，属修过头且方向反了 |
| P1-2 db4/sym8 判据 | **CLOSED** | §3.6 两条判据均预注册：①末端 2 观测 ±1σ 扰动，漂移 >30° → `unstable`；②`Δφ_t=φ_db4−φ_sym8` **先减 `median(Δφ)` 去群延迟偏置**，再取 `max|去偏后|` >45° → `wavelet_conflict`；S-AC8「构造常量偏置用例 → 不触发」 | 这正是原评审要求的修法；30°/45° 的标定出处仍缺（并入 P2-3） |
| P1-3 多级求和 4:1 | **CLOSED** | §3.1③「**单层**细节分量 D_j（不求和多层，带宽比恒 2:1）」；§3.2 标题「单一 level，可解析、可单测」+ 表内每层单 j；`analyzed_band_obs` 强制上产物披露偏差（K7） | 带宽比断言未进 S-AC（并入 P2-3），但方法已改对 |
| P1-7 契约缺字段 | **CLOSED** | §4 已含 `input_fingerprint`（三元组）、`mode`、`nesting`、`crosscheck.match`、`capability.*`；§4.1 含 `phase_confidence ∈ {high,medium,low,none}`（注明与 forecast 同名同义）、`data_lag_months`、`vintage`；`period_ci_months` 已改 `dist_raw`；`nesting` 不再引用不存在的 `ratio_verdict`（§3.9 末句） | 新问题：`phase_confidence` 只有枚举没有生成规则（见 N6） |
| P1-9 前端清单不全 | **CLOSED** | §七 把 `src/lib/cycle-data.ts`（`CYCLE_ARTIFACT_FILES` +1）与 `CycleWorkspace.tsx`（`CycleSub` 增 `'realtime'`、`SUBS.curves` +1、深链分支）列为**必改**；S-AC14 增「`?sub=realtime` 深链可达、`TABS.length===6`」。代码核对：`cycle-data.ts:21-37` 白名单确无 `cycle_realtime.json`；`CycleWorkspace.tsx:18` `CycleSub = 'curves'\|'nesting'\|'engine'\|'real'\|'compare'`、`:64-74` 深链只认 `nesting/engine/compare` | 与既存代码完全对应，属实修好 |
| P1-11 agreement 不可复现 | **PARTIAL** | §3.9 已改为相位进度圆周距离：`θ=φ/360`、`d=1−min(\|Δθ\|,1−\|Δθ\|)×2 ∈[0,1]`、`score=Σw·d/Σw`、`formula_version=agreement.v1`、S-AC17 复算 1e-9；`theory_cycle#nesting` 只读透传 `consistent/violations`。**但**：康波（recovery/prosperity/recession/depression）的 θ 映射未给、`agreement.pairs[]` 无结构定义、权重数值不在 SPEC（仅"预注册在 params"） | 缺：康波 θ 定义 + `pairs` 元素 schema，否则 S-AC17 的输入仍需外部约定 |
| P1-6 通带即结论 | **PARTIAL** | §十二 声称「P1-6 → §3.3.1 三跑 + 禁 `mean_cycle_years` 字段」。实际：§3.3.1 三跑只对 `phase_since` 做敏感性，**不覆盖 `period_est` 对通带的敏感性**（原评审要求的"双通带并列 `period_est_band`"未采用）；全文 grep 无 `mean_cycle_years` 禁令的 AC（S-AC1–18 无此断言）；产物无该字段（好），但"禁"没有机器门禁 | 缺：至少一条 AC「产物与源码不得出现 `mean_cycle_years`」，或明确"已降级为 K7 披露"并删除对照表里的过度声明 |
| P1-10 门槛区分度 | **CLOSED** | §5.2 `flip_ratio = 切换次数 ÷ (已过月数/平均相位长度) ≤1.5`；`coverage_w`（`w25–w75`）与 `coverage_p`（`dist_raw p25–p75`）双口径并列；字段改名 `w25/w75` + `dist_raw` 分离（§3.4） | 但 `compose_window.v1` 的 `max()` 使 `w25 ≈ elapsed+residual.lo` 恒成立，`dist_raw` 常被压制 → 两口径趋同（并入 P1-2 新问题清单 N-degrade） |
| P1-12 决策漂移 | **PARTIAL** | SPEC 头部 Q6 已追认：「`cycle_state.json` → `cycle_realtime.json`……supersedes 认知库 `VM-1797827993523-3841e21e` 第①条」，理由（`p1_real_cycle.py`/`p1_ma200_anchor.py` 已占用）成立 | **认知库侧未落实**：`recall` 仍原样返回 `VM-1797827993523-3841e21e`「新建独立实时层产物 **cycle_state.json**」，无 supersedes 标注 → 下次 `recall` 会再次按旧名实施。§十二 写的"认知库 `record`（supersedes）"未发生 |

---

## 表三 · 新增问题

### 新增 P0（3 条）

| 编号 | 标题 | 证据 | 影响 | 修法 |
|---|---|---|---|---|
| N1 | `phase_edge_trim_obs` 端点判据被写成"别名函数"，`stable` 近乎不可达且与周期长度同义反复 | §3.5「比较 `φ(as_of)` 与 `φ(as_of − phase_edge_trim_obs)`，`\|Δφ\| > 45°` → `phase_angle_state="unstable"` 且 `state ≤ provisional`」，`phase_edge_trim_obs=⌈0.5×2^(j+1)⌉=32`（j=5）。对周期 T 的信号，`Δφ=360°×32/T`；j=5 的分析带 `T∈(32,64)` → `Δφ∈(180°,360°)`；取圆距离后仅在 `T∈(32,36.6)` 才 ≤45°。§〇 自报 `T≈64.4 月` → `Δφ≈179°` → 恒 unstable | 两层（Kitchin/Juglar）的 `phase_angle_state` 永远 `unstable`，`state ≤ provisional` 被这条规则无条件触发；而 `phase_angle_deg`/`period_est` 正是上屏读数（前端 M0-1/M0-2）→ 上屏读数与 `state` 都被一个与周期长度同义的判据绑架；且"构造稳定正弦 → 应 stable"的单测会失败 | 判据改成"**与线性外推的偏差**"而非"与 32 期前相位的差"：`Δφ_resid = φ(t) − (φ(t−k) + 2π·k/T̂)`（去趋势后的圆残差），或直接用 `\|Δφ/Δφ_expected − 1\|`（相位速率相对偏差 >15% → unstable）；`phase_edge_trim_obs` 只用于**裁剪不可信端点**，不再同时充当 φ 比较的跨度；并补单测：合成 `sin(2πt/60)` → `stable` 且 `period_valid=true` |
| N2 | `confirmed` 对三层自算层全部封死，唯一可能落到 `confirmed` 的是**康波**（文献、C 级），且 S-AC7 在产品层不可满足 | 逐层代入 §4.1 矩阵：**基钦** — §〇 自报三跑 `2021-04/2024-04/2025-06` → `span=50>12` → §3.3.1「`classifier_sensitivity="high"`……且 `state ≤ provisional`」恒成立；再加 §3.7「未完成标定前使用占位阈值 0.707」+ 矩阵把 `threshold_calibrated=false` 列为 reason（§十一 V1–V7 **无 IAAFT 标定任务**）→ 双重锁定。**朱格拉** — §5.2「`label_source="self"`……该层**禁止**升 `confirmed`（`state` 最高 `provisional`）」。**库兹涅茨** — `unavailable`。**康波** — §3.3 表「`phase` = 文献 `phase_table`」，`state` 矩阵无一条命中（`phase` 非空、`backtest` 与它无关、`state_reasons` 无康波专属码）→ 落矩阵最后一行「无上述且 `phase` 非空 → `confirmed`」 | ①状态机的顶态在本轮**恒空**，`confirmed` 徽标、S-AC10「只有 holdout 过门槛才允许 confirmed」同步失去判别力；②一旦实现"照矩阵办事"，**康波会被标成 `confirmed`**——与 `theory_contract` 的 `evidence_level=C` / `background_label` 语义正面冲突；③S-AC7「guard 外至少 1 个 confirmed」在产品层无对象：基钦相位来自四象限（不是 BB 拐点），朱格拉被禁 confirmed → 该 AC 只能退化为"对 BB 函数的单测" | ①矩阵补两行：`evidence_level=C` 或 `phase_method=literature_phase_table` → `state ≤ provisional`（建议直接 `unavailable`），并在码表加 `literature_only`；②明确本轮 `confirmed` 是否允许出现（见开放问题 Q-B）：若允许，为基钦开一条"holdout 过门槛 + `span` 门槛改为按周期比例（如 ≤0.2×周期）"的可达路径，并把 IAAFT 标定列入 V1/V2 交付；若不允许，显式写"本轮 `confirmed` 恒空"并让 S-AC7 只断言 BB 函数的拐点列表；③S-AC7 断言对象改写成"`confirmed` 拐点**列表**"，与层 `state` 解耦 |
| N3 | 库兹涅茨 `overlap_ratio` 数值反证 Q3：按其自己的公式 j=7 **合规**，"无合规倍频程"不成立 | §3.2 写 `overlap_ratio = \|band ∩ octave_j\| / \|band\|`、阈值 `≥0.60`，表中给 `j=7: 0.40`、`j=8: 0.13`。复算（A3）：带 180–300（长 120），八度 `[128,256)` → 交集 76 → **0.633**；`[256,512)` → 交集 44 → **0.367**。若作者本意是"除以八度宽"，则 0.594 / 0.172——**两种分母都得不到 0.40 / 0.13** | §3.3、S-AC6、前端 M0-3、数据图 X3 全部以"j=7/j=8 都 <0.60"为前提；实现按公式会给出 j=7 + 一条 `period_est`（且 `n=816≥512` 不缺样本），与 S-AC6「库兹涅茨 `state=unavailable`」互斥 → 实现只能硬编码 `display_only`，等于绕过"params 预注册、可解析" | 二选一并写死：**(a)** 保留 Q3 `display_only`，但把依据换成**能量判据**（§〇 实测 `amp_z=0.41` + §3.7 的 IAAFT 5% 分位标定）而非倍频程；**(b)** 保留倍频程判据，则把阈值提高到 `>0.63`（并说明为何 0.60 不够）。无论哪种，§3.2 表的数字必须由 params 反算并把 S-AC6 改成"由规则计算得 `unavailable`"而不是"断言 `unavailable`" |

### 新增 P1（8 条）

| 编号 | 标题 | 证据 | 建议 |
|---|---|---|---|
| N4 | 窗口与相位的时间一致性缺失：forecast 季度、realtime 每日 | §六「每日兜底 `dreambuddy-cycle-realtime.timer`」+「季度｜`allocation` 由既有季度链路负责」+「累计 cycle 相关 timer = 2（forecast 季度 + realtime 每日）」；而窗口唯一出口在 forecast。相位切换（`phase_since` 变）当日 realtime 更新，forecast 窗口最长滞后约 3 个月，屏幕出现"新相位 + 旧锚窗口"，`window_ref` 指向另一锚点的窗口 | 产物增 `turn_window.anchor` 与 forecast `windows[].anchor` 的比对字段（如 `crosscheck.window_anchor = agree/mismatch`），或把 forecast 改为"realtime 产物指纹变更后触发"；并在 legacy 回退（`source_kind=legacy_projection`）时把"已知锚点缺陷"写进 `note` 而不是静默回退 |
| N5 | `guard_obs=16` 无法隔离 MODWT 边界污染，K5 的缓解措施算术不成立 | §3.8 `guard_obs=⌈0.25×2^(j+1)⌉=16`；§十 K5「MODWT 边界污染 → `guard_obs` 隔离」。db4 滤波长度 8，MODWT 第 j 层单侧受边界影响的系数约 `(2^j−1)(L−1)`：j=5 → `31×7=217` 个观测，远大于 16 | 边界隔离改用"裁剪 `(2^j−1)(L−1)` 个系数"或 `mode=periodization` + 端点反射，并把 `boundary_affected` 的范围写进产物；`guard_obs` 只承担"新拐点确认延迟"，两者不要混称 |
| N6 | 分层量被塞进顶层 `quality`，契约无处存放 | §3.8 要求"产物输出 `guard_obs/guard_unit/guard_months`"，朱格拉为 16 obs / **48 月**；但 §4 示例把它们放在**顶层** `quality`（示例 `guard_obs:16, guard_months:16` 是基钦单层值），§4.1 `layers.*` 字段表**没有**这三个字段。同型问题：`classifier_sensitivity`（S-AC9 断言分层性质，字段只在顶层 `quality`）、`threshold_calibrated`（S-AC13 分层断言，字段只在顶层）、`boundary_affected` | 把 `guard_obs/guard_unit/guard_months/boundary_affected/classifier_sensitivity/threshold_calibrated` 全部下沉到 `layers.*`（顶层仅保留汇总或删除），否则朱格拉的 48 月无处可写、S-AC9/13 断言不到 |
| N7 | `state` 矩阵与 `state_reasons` 码表不闭合：3 处"无法产出"、1 处双字段、3 处名称不一致 | ①无法产出：`phase_unstable` 无任何规则产出（§3.5 只写 `phase_angle_state="unstable"`）、`edge_guard` 无产出规则（§3.8 只说"guard 内不得产生 confirmed 拐点"未说要打码）、`stale_vintage` 与"补充判定"并存但矩阵未列；②双字段：`insufficient_n / too_many_gaps / dal_unavailable` 同时被矩阵第 2 行（读 `degraded`）与"`state_reasons` 正式码表"覆盖；`window_inconsistent` 在 §3.4 进 `state_reasons`、在数据图 X5 写成 `degraded:window_inconsistent`；③名称不一致：矩阵散文写 `threshold_calibrated=false` / `敏感性 high` / `unstable`，码表是 `threshold_uncalibrated` / `classifier_sensitivity_high` / `phase_unstable`（前端 M0-1 直接展示了前一套） | 码表与矩阵共用同一常量集；每个码必须写明"由谁产出、写入 `degraded` 还是 `state_reasons`"；补 `phase=null` 且无原因的兜底行（当前五行皆不命中） |
| N8 | `monotonic_p` 的标的 `SP500` 在 `in_sample` 段**无数据** | §5.2 `monotonic_p`「（`SP500`，block bootstrap block=6，FDR 校正）」；§2.2 自报 `SP500` 3351（**2016-11→**）；只读实测：SP500 仅 122 个唯一月、2016-11→2026-12，`in_sample 2000-01–2014-12` 覆盖 **0 月**；`NASDAQCOM` 1971-02→（in_sample 180 月、holdout 138 月） | 标的改为 `NASDAQCOM`（或双标的并列）；否则 §5.1 的 `in_sample` 指标表里 `monotonic_p` 恒空，产物会以 `—` 占位而门槛表仍写着 `≤0.10` |
| N9 | `cycle_forecast` v1.1 不是"纯加性"：`basis/citation/note` 会变成假陈述 | §一「其余字段 / E-AC1–17 **不动**」；但同一表又写"`duration_window.from/to` 取值来源｜**行为变更**"。既存代码 `cycle_forecast.py:454-463` 对 `duration_window` 写死 `basis="theory_cycle.projection.window"`、`citation="theory_cycle.json#/cycles/<c>/projection/window"`、`note="历史均长/2 ± 均长/4 的典型持续期…"`；冻结的 forecast SPEC §3.4 表亦定义 `duration_window` 来源 = p1b `projection.window` | 我核对的两点结论：**schema 不会破**（`62/schemas/cycle_forecast.v1.schema.json` 顶层 `additionalProperties:false`，但 `windows.items` 无 `required`/无 `additionalProperties` 限制 → 窗口内新增字段无需改 schema）；**`cycle-window.ts` 不会破**（只读 `window:[from,to]` 与 `meanCycleYears`）。破的是"语义"：`basis/citation/note/inferred_by_us/window_quality` 必须随来源分支改写，并在 v1.1 变更表逐项列出（这已超出"仅加性"） |
| N10 | 库兹涅茨同屏矛盾：既有链路仍出 `kuznets=contraction`，M0 出 `null/display_only` | 只读实测 `40/theory_cycle.json#cycles.kuznets`：`phase="contraction"`、`mode="phase_prior"`、`confidence="medium"`、`as_of_period="2026-11"`；`40/cycle_forecast.json#phases` 同值透传。而本 SPEC §3.3 让 M0 显示 `phase=null` | `crosscheck` 只做了 `kitchin` 一条（§4 示例 `match.kitchin`），库兹涅茨/朱格拉的"实时层 vs 理论层"差异无枚举、无披露 → 同一页面两套陈述。至少把 `crosscheck.match` 扩到四层并允许 `unavailable` |
| N11 | 基钦与 `theory_contract` 的 `compute_policy` 未对齐（解禁三条件未落为门槛） | `62/theory_contract.v1.json#cycles.kitchin.compute_policy`：`allowed=[background_label, shadow_record_only]`，`forbidden` 含 **`phase_prior`**，`unlock_condition`「控制美林象限后增量显著（多重检验校正后）+ 走前样本外不劣化 + 与美林 `max\|corr\|<0.7`，三条同时满足才允许升 modulator」。本 SPEC 只在 §一 明写"康波除外"，对基钦 `compute_policy` 无引用、无约束；`monotonic_p` 的 FDR 也≠"控制美林象限后的增量显著性" | 在 §一/§八 增一条"基钦仍属 `shadow_record_only`：`counts_weight=false`、不写 `macro_constraint`、不进 allocation；升 modulator 需 `unlock_condition` 三条同时满足，其中第 1 条的检验（控制美林后的增量 + 多重检验）本轮未实现"——否则 M0 上屏的基钦相位/窗口缺一条合同依据 |

### 新增 P2（6 条）

| 编号 | 标题 | 证据 |
|---|---|---|
| P2-1 | `guard_ok` 判据三处不一致且几乎不可触发 | SPEC §3.4 触发条件是「`w25 > w50` 或 `w25 > w75`」（公式已强制 `w50≥w25`、`w75≥w50` → **不可达**）；数据图 X5 同写该条件，但 §6 示例又用**严格**不等式 `guard_ok = w25 < w50 < w75`——而 SPEC §3.4 自己的示例 `43/43/53`（`w25==w50`）在严格判据下会变成 `guard_ok=false` |
| P2-2 | `w50=median(a,b)` 实为"中点"，且常被 `w25` 吸收 | `median(两个值)=两者均值`；§3.4 示例 `median(28,48)=38` 再被 `max(…,43)` 抬到 43 → `w25==w50` 时"25%/50% 区间"退化，`coverage_w` 与 `coverage_p` 的相关性被 `max()` 结构抬到接近 1（与 P1-10 的"双口径"初衷相抵） |
| P2-3 | 三处阈值/带宽断言缺出处与 AC | `30°/45°/0.707/span>12/guard 25%` 均称"预注册在 params"，但无标定脚本哈希、无"带宽比 ≤2"断言（P1-3 修法的门禁未落地）、无"禁用 `mean_cycle_years`"断言（P1-6） |
| P2-4 | 数据图新增的 `stale` 阈值（>40 天）在 SPEC 无定义 | `DESIGN-data §4`「产物超期（> 40 天）→ API 判 `stale`」；SPEC §七 只写"`not_ready/stale` 三态"，未给阈值 → 实现自定 |
| P2-5 | `mode` 无"层 → mode"的映射函数 | §4.1 只给枚举 `live/degraded/backtest`；数据图 §4 说"DAL 不可读 → `mode=degraded`"，但"部分层 unavailable"时 `mode` 取什么未定义（前端 M0-9 又用 `mode=degraded` 推 `not_ready`） |
| P2-6 | §2.4 "缺月"叙述与实测不符 | 实测：`BUSINV/ISRATIO` 419 唯一月、跨度 420，唯一"缺"的 `2026-11` 在**去幽灵后**已不构成内部缺口（序列止于 2026-10）；`HOUST` 816 月 0 缺口；`GPDI` 的 640 "缺"是季频自然间隔。§2.4「且存在缺月」的表述会误导实现去补 2026-11 |

---

## 三图 ↔ SPEC v0.2 不一致

| 图 | 不一致处 | SPEC 侧依据 | 级别 |
|---|---|---|---|
| arch | 共享模块 `CMP` 写 `w50=median(dist_raw.p50, elapsed+residual.point)`，**漏掉**外层的 `max(…, w25)` | §3.4 `w50 = max(median(...), w25)`；缺 `max` 时 `w50` 可小于 `w25`（如 `p50=20, point=22, w25=43` → `w50=21`），直接违反"强制单调" | P1 |
| arch | 顶端连线写 `OUT --"window_material（唯一原料通道）"--> FC` | §4.1「**键的唯一性**：窗口原料**只**存在于 `layers.*.turn_window`；顶层不设 `window_material`」 | P2 |
| arch | `STATE` 子图写「按序判定 **unavailable → provisional → confirmed**」，无 `stale` | §4.1「补充判定：……→ 该层 `stale`（优先级高于 `provisional`，低于 `unavailable`）」+ 码表含 `stale_vintage` | P2 |
| arch | `E8` 列 `quality` 于契约组装，但未体现 `quality.*` 属顶层单值（基钦）而 §3.8 是分层量 | N6 | P1 |
| data | §6 用**严格** `guard_ok = w25 < w50 < w75`；§4 `X5` 用 `w25 > w50 或 w25 > w75` | §3.4 的非严格单调 + `guard_ok` 触发条件（且该条件数学上不可达） | P2（同 P2-1） |
| data | `X5` 写 `degraded:window_inconsistent`；`C5` 写 `guard_ok` 回退 | §3.4 写「该层 `state_reasons` 增 `window_inconsistent`」——同一码两个字段 | P1（同 N7） |
| data | §3/§1 写 `BUSINV/ISRATIO n_obs 419` | §3.2 表与 §4 示例用 **418**（剔除 1 条幽灵后）；两处口径不同 | P2 |
| data | §4 新增「产物超期（> 40 天）」阈值 | SPEC 无该阈值定义 | P2（同 P2-4） |
| data | §2 字段表缺 `agreement.*`、`roadmap.segments[].from_month/to_month`、`backtest.status` 等块级字段 | §4 契约含这些块；表自称"字段与单位契约" | P2 |
| frontend | M0-1 把 `state_reasons` 渲染成 `classifier_sensitivity=high ／ threshold_calibrated=false` | §4.1 码表只允许 `classifier_sensitivity_high` / `threshold_uncalibrated` | P1（同 N7） |
| frontend | M0-1 展示 `phase_angle_deg=36°` + `provisional`，但未暴露"端点判据恒 unstable"的机制 | §3.5 判据（N1）→ 实现后 `phase_angle_state` 恒 `unstable`，图上"稳定环"与规则相悖 | P0（同 N1） |
| frontend | M0-9 note 同时说「`state=unavailable`：**该卡置灰、其余层正常**」与「`not_ready`……对应 `layers.*.state=unavailable`，**整块不返回**」 | §七 只定义 API 三态 `ok/not_ready/stale`，未定义"整块"与"单卡"的边界 | P2（同 P2-5） |
| frontend | 既有「引擎输出」示例 `W-JUGLAR-DUR 2027-11→2028-10`、`W-KITCHIN-DUR 2028-05→2029-07` | 复算正确（C4），但与 SPEC §3.4 的示例（`43/43/53`）不是同一组输入——两处都标"示例"，可接受，但建议统一为一组，避免评审/实现各取一套 | P2 |
| 三图共同 | 均未画 `derive_of`/`anchor 一致性`（N4）、未画 IAAFT 标定分支（N2）、未画 `confirmed` 可达路径 | §3.7/§3.8/§5 与 N2/N4 | P1 |

---

## 进入 Plan 前仍需用户拍板的开放问题（5 条）

**Q-A · 库兹涅茨 `display_only` 的依据选哪条（对应 N3）**
- A1. 保留 `display_only`，依据换成**能量判据**（`amp_z=0.41` 低于 IAAFT 5% 分位）——需要先做标定；
- A2. 保留倍频程判据，把阈值从 0.60 提到 `>0.63`（需说明为何 0.60 不足）；
- A3. 承认 j=7 合规，本轮就给库兹涅茨出 `period_est`（但仍不出窗口）。
→ 现状"依据 0.40/0.13"两条都不成立，必须选一条落地。

**Q-B · 本轮是否允许出现 `confirmed`（对应 N2）**
- B1. 不允许：显式写"本轮 `confirmed` 恒空"，康波也标 `unavailable`，S-AC7 只对 BB 拐点列表断言；
- B2. 允许：为基钦开一条可达路径（holdout 过门槛 + `span` 门槛改成按周期比例 + IAAFT 标定列入 V1/V2），并把该路径写进 S-AC；
- B3. 允许但只给"外部标签层"（基钦 NBER）——需同时说明与 §3.3.1 敏感性规则的优先级。
→ 现状是"谁都不能 confirmed，只有康波能"，属未定义态。

**Q-C · 基钦是否已满足 2026-12-16 的解禁三条件（对应 N11）**
`theory_contract.v1.json#cycles.kitchin.unlock_condition` 要求"控制美林后增量显著（多重检验）+ 样本外不劣化 + 与美林 `max|corr|<0.7`"三条同时满足。本轮只落实了第 2 条（holdout）。
- C1. 未满足 → M0 必须显示 `shadow_record_only` 徽标、窗口仍属"记录不计权"；
- C2. 已满足 → 需补第 1、3 条的检验落点与结果。
→ 这决定 M0 上屏口径，不只是文案。

**Q-D · forecast 季度 vs realtime 每日的时序怎么收（对应 N4）**
- D1. forecast 改为"realtime 产物指纹变更即触发"（新增联动，timer 仍 2 个）；
- D2. 保持季度，但在 M0/引擎输出显示 `window_anchor_mismatch` 徽标；
- D3. 窗口 `to/from` 由前端按 `composed.*` 现场加锚（**不可选**：破 S-AC14 与 E-AC15）。

**Q-E · 参考月规范化的 tie-break 与幽灵识别是否本轮授权改规则（对应 P0-5）**
- E1. 授权：同月多行 last-wins（`timestamp ≤ vintage 截断`）+ 幽灵判定改为"值等于任一已发布参考月且月内无变化"，写进 `cycle_realtime_params.json`；
- E2. 不授权：本轮先把 18 域数据侧工单做完（修 5 条序列的 233+ 行幽灵/修订），引擎只做 `vintage` 截断 + `gap` 披露。
→ 现状规则在 `RSAFS/INDPRO/GPDI` 上会放行过期值，且 S-AC18 仍会通过（AC 与结果脱钩）。

---

## Plan 必须遵守的硬约束（5 条，可直接引用）

1. **窗口日期只在 forecast 出口，且 v1.1 必须显式改写元数据。** `cycle_realtime.json` 任何层级不得出现 `from/to/date`（S-AC4）；`compose_window.v1` 只有一份实现（`40/scripts/cycle_window_compose.py`），forecast 与本引擎回测 `import` 同一模块（S-AC16）；forecast 侧同时改写 `basis/citation/note/window_quality` 并新增 v1.1 变更条目——**不允许**保留 `basis="theory_cycle.projection.window"` 却用实时锚算 `from/to`（N9）。
2. **`confirmed` 必须有可达路径且只能由数据侧证据授予。** 矩阵补 `evidence_level=C` / `literature_phase_table` → `≤ provisional` 一行，堵住"康波成唯一 confirmed"（N2）；若本轮允许 `confirmed`，基钦的 `classifier_sensitivity_high` 与 `threshold_uncalibrated` 必须给出可解除条件（标定任务进 V1/V2），并补"稳定正弦 → `stable`、holdout 达标 → `confirmed`"两条正向单测（防 N1/N2 这类恒不通过的假门禁）。
3. **数据规范化在原生频率做，且必须可复现。** `gap` 只在 `ppy` 网格判（禁止按月网格判季频，P0-5）；同月多行 `last-wins`（`timestamp ≤ vintage 截断`）写入 params；幽灵判定禁止只比对"前一参考月"；S-AC18 增"未来月不得进入本 vintage"与"同月多行结果唯一"两条断言（现规则下 S-AC18 会通过而数据是错的）。
4. **所有门禁数值由 params 推导，文档不得手写。** `overlap_ratio`/`guard_obs`/`phase_edge_trim_obs`/`weak_band`/`span`/`confirm_lag` 六项必须"params → 单测 → 产物"单向可复核，并附标定脚本与哈希（`threshold_calibrated`）；本节 N3 的 `0.40/0.13` 即为"文档手写数值"的后果——Plan 阶段必须以"§3.2 表由代码打印"的测试代替人工填表。
5. **分层量不得放顶层、码表不得双写。** `guard_obs/guard_unit/guard_months/boundary_affected/classifier_sensitivity/threshold_calibrated` 下沉到 `layers.*`（顶层只留汇总或删除，N6）；`state_reasons` 与 `degraded` 的写入边界逐码写明；矩阵必须覆盖 100%（`phase=null` 无原因、康波、`stale` 三个空洞补齐），且 `state` 由 `(phase, degraded, state_reasons, backtest.status, vintage)` 的函数单向确定（可单测、无互斥、无不可产出码，N7）。
