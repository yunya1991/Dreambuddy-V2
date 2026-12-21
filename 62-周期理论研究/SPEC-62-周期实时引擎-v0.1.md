# SPEC：周期实时状态引擎（Cycle Realtime Engine）v0.2

> 状态：**draft v0.3.1**（v0.2 修完 [REVIEW v0.1](./docs/REVIEW-SPEC-62-周期实时引擎-v0.1.md) 的 P0×7/P1×12/P2×9；v0.3 再修 [REVIEW2 v0.2](./docs/REVIEW2-SPEC-62-周期实时引擎-v0.2.md) 的 3 条新 P0 + 2 条 P0 残留；v0.3.1 已通过 [REVIEW3](./docs/REVIEW3-SPEC-62-周期实时引擎-v0.3.md) 轻量复核，**P0 清零**，进入 Plan）
> 日期：2026-12-21　**定义**：62-周期理论研究　**实现**：40-周期神经网络系统　**展示**：3.1-FRONTEND　**调度**：deploy/systemd
> 用户原话（2026-12-21）：「我们的周期引擎，应该可以利用我们 18 域数据中心数据，实时计算优化，并通过回测验证，通过什么波（用来过滤噪音的），动态输出」
> **用户决策（2026-12-21，本轮追加，均已口头确认）**
> | # | 决策 | 内容 |
> |---|---|---|
> | Q1 | **窗口 SOT 归 forecast** | 实时层只产「窗口原料」；`cycle_forecast` 升 v1.1（只增字段 + 改锚点），窗口仍由 forecast 独家出口，前端仍只读 forecast（不破 E-AC15） |
> | Q2 | **基钦 phase 走四象限** | 四象限动量定 `phase`；MODWT+Hilbert 只产 `period_est` 与窗口原料；三跑口径并列披露 |
> | Q3 | **库兹涅茨本轮 display_only** | 不出相位、不出窗口、不入 agreement；只展示「样本/能量不足」 |
> | Q4 | **回测分期** | `in_sample 2000-01..2014-12` 定参；`holdout 2015-01..2026-06` 只评估一次；**只有 holdout 过门槛才允许 `confirmed`** |
> | Q5 | **幽灵月引擎内自建规范化** | 按 params 预注册规则剔 `ingest_duplicate`、补 `gap`；不动 18 域；另开数据侧工单治根 |
> | Q6 | **产物命名变更**（supersedes 认知库 `VM-1797827993523-3841e21e` 第①条） | `cycle_state.json` → **`cycle_realtime.json`**，原因：`p1_real_cycle.py`/`p1_ma200_anchor.py` 已在写 `cycle_state.json`，且 `/api/cycle/state` 已消费 |
> | Q7 | **前端位置（2026-12-21 用户决策，supersedes 本 SPEC v0.3 的「curves 子页 / ?sub=realtime」两处口径）** | 并入 **curves 页顶部做主视图**（M0-A 首屏 + M0-1…M0-9 明细）；`TABS` 仍 6 项、不新增子页；既有 M2 窗口总表**降为折叠明细**；深链改页面内锚点 `#realtime` |
> | Q8 | **周期驱动资产配比（2026-12-21 用户决策）** | 用户要求「四周期位置 + 窗口 + 当下周期配置与比例」，**越出本 SPEC 边界**；本轮仍不实现、`asset_alloc.py` 零改动，**另开 SPEC-63 承接**，定稿 + 三图 + 评审 + 用户签署后才接入 M0-A3 比例条；未签署前该段只显示置灰占位 |
> 上游：[SPEC-62-周期预测引擎-v0.1](./SPEC-62-周期预测引擎-v0.1.md)（v0.2 冻结）、[theory_contract.v1.json](./theory_contract.v1.json)、[DISTILL-涛动周期论-v1](./docs/DISTILL-涛动周期论-v1.md)
> 一句话：**不新增理论结论，只把「相位」从文献标签改成数据实时估计、可回测、可被新数据推翻的状态机；窗口仍由 forecast 出口，本层只供原料。**

---

## 〇 · 为什么必须开这一版（三个已核实的实测缺陷）

| # | 缺陷 | 实测证据 | 本版修法 |
|---|---|---|---|
| D1 | **投影锚点错** | `p1b` `_projection_from_mean` 以 `as_of`（2026-10）为锚而非 `phase_since`（2024-09）；`cycle_forecast.json#windows[3]` = `W-KITCHIN-DUR 2028-03→2031-01`，整体后移约 25 个月 | 窗口公式**锚恒为 `phase_since`**；实时层出 `window_material`，forecast v1.1 组装 `from/to`（§3.4） |
| D2 | **滤波器有前视** | `bandpass()` 用 statsmodels `cffilter`（双侧，吃未来全样本） | 主线 **MODWT 滚动重估**，每 vintage 只用 ≤t 数据；CF 仅离线基准 |
| D3 | **单序列单口径，不可证伪** | 每层 1 条主序列，无置信度、无翻转率、无回测 | 多序列 + 三跑敏感性 + `state` 四值 + holdout 门槛 |

**冒烟实测（示例值，非交付结论）**

| 验证项 | 结果 | 含义 |
|---|---|---|
| 基钦 D5（BUSINV log，db4）瞬时周期 | 64.4 月 ≈ 5.37 年 | 与 p1b 事后均长 5.62 年同量级 → 方法自洽 |
| 基钦四相位三跑 | yoy12+平滑3 → 2021-04（66 月）｜动量3 → 2024-04（30 月）｜动量1 → 2025-06（16 月）；p1b → 2024-09（25 月） | 同点差 50 月 → 必须三跑并列，禁单值结论 |
| 库兹涅茨 HOUST D7 | `amp_z=0.41`、瞬时周期 9.4 年（落在声明带 15–25y **之外**） | 该带无显著能量 → Q3 本轮 `display_only` |
| 朱格拉 GPDI 若误用 D6（未按季折算） | 103.7 季 = 25.9 年 | FRED 频率坑复现：level 必须按观测数折算 |

---

## 一 · 能力边界

| 能力 | 本引擎 | 说明 |
|---|---|---|
| 三层相位实时估计（基钦/朱格拉；库兹涅茨 display_only） | ✅ | 康波除外 |
| 康波相位自算 | ❌ **永久禁止** | 样本约 2 轮；只读契约 `phase_table`（`evidence_level=C`） |
| 相位角 / 振幅 / 瞬时周期 | ✅ | 只描述位置与强度，**不进 λ、不进仓位** |
| 转折**窗口** | ⚠️ **只产原料** | 日期由 `cycle_forecast` 按统一公式组装并出口（Q1）；本层产物**不含** `from/to` 日历字段 |
| 由近及远路线图 | ✅ | ≥4 段，段内以 `window_ref` 指向 forecast 窗口 id |
| 可机器校验的确认/失效观测项 | ✅ | 模板化，阈值来自 params |
| 回测（拐点/覆盖/稳定性/收益） | ✅ | holdout 一次性；未过 → 不得 `confirmed` |
| 驱动资产配比 | ❌ 本轮禁止 | 须另开 SPEC + 用户签署；`asset_alloc.py` 零改动 |
| 方向票 / 价格目标 / 预期收益 / 仓位数字 | ❌ **永久禁止** | `direction` 恒 `null` |

**与 v0.2 组装器的职责切分（Q1）**

```
cycle_realtime.json  ──window_material──▶  cycle_forecast.json#windows  ──▶  前端
（相位/状态机/原料/路线图）                 （唯一窗口 SOT，E-AC15 不变）      （只渲染）
```

**对已冻结 `cycle_forecast.v1` 的增量修正（v1.0 → v1.1，仅加性）**

| 改动 | 类型 | 说明 |
|---|---|---|
| `windows[].source_kind` | 新增可选 | `realtime_vintage` / `legacy_projection` |
| `windows[].anchor` | 新增可选 | `phase_since` 或 `as_of`（legacy 时） |
| `duration_window.from/to` 取值来源 | 行为变更 | 存在 `cycle_realtime.json` 且该层物料可用 → 用统一公式重算；否则回退 p1b 旧投影并标 `source_kind=legacy_projection` |
| `windows[].w25/w50/w75` + `dist_raw` | 新增可选 | 见 §3.4，供 coverage 双口径 |
| `windows[].basis / citation / note` | 语义约定（非加性字段，需明确） | `source_kind=realtime_vintage` 时：`basis="cycle_realtime.json#layers.<l>.turn_window"`、`citation="compose_window.v1"`、`note` 用固定模板「历史典型区间 + 残余相位，非拐点预测」；`legacy_projection` 时**保持原 `theory_contract` 引用不变**（不覆盖审计链） |
| 其余字段 / E-AC1–17 | **不动** | 旧 AC 全部继续有效 |

> 口径：只增不改；`cycle-window.ts` 与前端零改动；不允许两处 window 并存。

---

## 二 · 输入：18 域数据中心（实测，2026-12-21）

数据源：`19-数据访问层/data/dreambuddy_core.db` → `mm_metrics`，**只读**。

### 2.1 分层主序列

| 层 | 角色 | 序列 | 参考行数 `n_obs`（总行数） | 覆盖（参考行） | 观测间隔 | 发布滞后 | 声明通带 |
|---|---|---|---|---|---|---|---|
| 基钦 | 库存 | `BUSINV` | **418**（419） | 1992-01→2026-10 | 31 天 | 2 月 | 3–5y（36–60 月） |
| 基钦 | 库存销售比 | `ISRATIO` | 418（419） | 1992-01→2026-10 | 31 天 | 2 月 | 同上（交叉校验） |
| 基钦 | 销售 | `RSAFS` | **419**（653） | 1992-01→2026-11 | 30 天 | 1 月 | 同上 |
| 朱格拉 | 设备投资 | `GPDI` | **319**（553） | 1947-01→2026-07 | **90 天（季）** | 3 月 | 7–11y（28–44 季） |
| 朱格拉 | 工业生产 | `INDPRO` | **1296**（2217） | 1919-01→2026-12 | 30 天 | 1 月 | 同上（辅证） |
| 库兹涅茨 | 住房开工 | `HOUST` | **815**（816） | 1959-01→2026-11 | 31 天 | 1 月 | 15–25y —— **本轮 display_only** |

\* 参考行定义见 §2.4（`timestamp` 恰为当月 1 日 00:00）；`GPDI` 末条 2026-12-18 行是 ingest 快照（carry-forward），剔除后参考季止于 2026-07。

### 2.2 辅助序列（不进带通）

`PPIACO` 1369｜`CPIAUCSL` 960｜`PAYEMS` 1054（**截至 2026-10**）｜`UNRATE` 1180｜`M2SL` 856（**截至 2026-09**）｜`JTSJOL` 547 / `JTSQUR` 548（2000-12→）｜`ICSA` 3363（周）｜`WALCL` 2278（周）｜`RRPONTSYD` 3369（日）｜`DTWEXBGS` 6062｜`T10Y2Y` 12631｜`DFII10` 5991｜`VIXCLS` 10150｜`DCOILWTICO` 10374｜`SP500` 3351（**2016-11→**）｜`NASDAQCOM` 14895｜`BAMLH0A0HYM2` 811（**仅 38 个唯一月，2023-11→，禁止入带通**）。

### 2.3 实测缺失（0 条，禁止补造）

`XAU`、`XCU`、`UMCSENT`、`NEWORDER`、`TCU`、`PERMIT`、`DGORDER`、`AWHAETP` → 写入 `data_gaps[]`；不得用 `SP500`/`VIXCLS` 顶替。

### 2.4 参考行规范化（Q5，硬规则；REVIEW3 按库内实测重写）

**实测结构（2026-12-21，只读 `mm_metrics`，六条序列全量逐行核对）**

```
参考行       timestamp 恰为 YYYY-MM-01 00:00:00       ← 真实观测，唯一保留
ingest 快照  其余全部（日内整点重复写 / 月末 carry-forward）← 不是新观测
实测快照数   BUSINV 1、ISRATIO 1、HOUST 1、RSAFS 234、GPDI 234、INDPRO 921
```

```
输入行 (timestamp, value)
 → 参考行判定：timestamp == YYYY-MM-01 00:00:00 → 保留（PK 保证每月唯一，无需 tie-break）
 → 其余行 → ingest 快照，剔除并计入 quality.ingest_duplicates[{series, dropped_rows, last_snapshot}]
 → gap 判定在**该序列原生频率网格**上做（月频按月、季频按季），禁止把季频放到月网格判 gap
 → 参考序列出现空洞 → 标 gap=true，不插值
 → 若出现 ref_month > vintage 的行 → 丢弃 + degraded:future_reference_month
```

> **为什么不是 first-print**（v0.3 旧规则的实测反证）：RSAFS 在 2026-12-04 18:00 起有 233 行值 `748220`，该值是 **2026-10** 的观测；2026-12-20 那 1 行 `748738` 才是 **2026-11** 的观测。按「参考月键 = timestamp 月 + 只留最早一行」会保留假 2026-12 参考月、并丢掉真实 2026-11 —— 错两个月。按参考行判定则 2026-11 保留、2026-12 不存在（该月尚未发布）。
> 实测剔除后**六条序列首末月连续、内部缺口 0**（`gap_rate=0%`），v0.3 的「存在缺月」表述作废；BUSINV 止于 2026-10 是发布滞后（2 月）而非缺月。

- 实测剔除（写入 `quality.ingest_duplicates[]`）：`BUSINV/ISRATIO/HOUST` 各 1 条、`RSAFS` 234 条、`GPDI` 234 条、`INDPRO` 921 条。
- **规则即参数**（REVIEW3 G6）：`normalize = { reference_row: "month_start_midnight", gap_grid: "native_ppy", stale_tolerance_months: 2, suspect_snapshot_ratio: 0.5 }` 冻结在 `cycle_realtime_params.json`；`quality.ingest_duplicates/gaps` 只是执行结果。
- **守门**（防上游改时间戳约定）：快照占比 > `suspect_snapshot_ratio` 或最新参考月落后最新快照月 > `max_publish_lag_months` → `degraded:normalize_suspect`（不静默通过）。
- **缺月不插值**：MODWT 在「月网格 + 前向携带」上运行，但 `gap=true` 的月**不得作为 confirmed 拐点位置**，且 `gap_rate > 5%` → 该层 `degraded:too_many_gaps`。
- 治理路径：数据侧另开工单（云端幂等 `INSERT OR REPLACE` + 写前 `.backup`）；本引擎不写 DAL。

### 2.5 频率铁律

`ppy` 由**典型观测间隔**推断（取最小间隔所在频段：25–35 天→月 12 / 80–100→季 4 / 5–9→周 52 / 0–3→日 252）；用最小间隔而非中位，因为缺口会把中位拉大（季频缺 1 期 → 中位 135 天），参考行已保证每期唯一。禁止硬编码；level↔周期换算必须用 `ppy`（实测：季频误当月频会得出 25.9 年）。

---

## 三 · 方法：用什么「波」滤噪

### 3.1 主线（唯一入库路径；基钦 phase 除外，见 §3.3）

```
原始序列（params 指定 log/level）
 → ① 参考月规范化（§2.4）→ 月/季网格 + 前向携带 + gap 标记
 → ② 单层 MODWT（db4 主 / sym8 对照），level j 由通带与 ppy 折算（§3.2）
 → ③ 单层细节分量 D_j（不求和多层，带宽比恒 2:1）
 → ④ Hilbert 解析信号 → φ(t) / A(t) / T(t)
 → ⑤ Bry-Boschan（端点对称保护 / 半周期硬校验 / 最短相位）确认拐点
 → ⑥ 状态机：phase = 最后确认拐点之后的单调段；未确认段 = provisional
```

**为什么是 MODWT + Hilbert**

| 候选 | 判定 | 理由 |
|---|---|---|
| 全样本 CF 带通（现状） | ❌ 仅离线基准 | 双侧吃未来 → 前视（D2） |
| FFT / 周期图 | ❌ | 平稳假设 + 频谱泄漏，无局部相位 |
| DWT（抽取） | ❌ | 下采样 → 平移敏感，翻转率虚高 |
| **MODWT** | ✅ 主线 | 平移不变、可逐尺度重构、无相位失真 |
| Hilbert 瞬时相位 | ✅ | 唯一同时给「位置 + 强度 + 剩余时间」的方法 |
| Butterworth（因果 `sosfilt`） | ✅ 对照 A | 严格因果，作稳健性对照 |
| Bry-Boschan | ✅ 确认层 | 只确认/否决，不产新日期 |

### 3.2 level 选择（单一 level，可解析、可单测）

```
band_obs   = [band_low_years × ppy, band_high_years × ppy]
候选 j     : 2^j ≤ band_low_obs < band_high_obs < 2^(j+1)（整段落入同一倍频程）
若无一 j 满足 → 取 overlap_ratio 最大的 j：
      octave_j      = [2^j, 2^(j+1))
      overlap_ratio = |band ∩ octave_j| / |band|
      要求 overlap_ratio ≥ 0.60，否则该层 weak_band=true 且 phase 最高 provisional
n 要求     : n_obs ≥ 2^(j+2)（至少 4 个倍频程下沿）
钳位       : j_used = min(j, floor(log2(n_obs)) - 2)；若 n_obs < 2^(j_used+2) → insufficient_n
analyzed_band_obs = [2^j_used, 2^(j_used+1))   ← 必须上传产物（声明带 ≠ 分析带时披露）
```

**实测代入（必须与实现一致，S-AC6 断言）**

| 层 | ppy | 声明带（观测数） | j | 分析带 | overlap | n_obs | 结论 |
|---|---|---|---|---|---|---|---|
| 基钦 | 12 | 36–60 月 | 5 | 32–64 月 | 1.00（整段落入） | 418 | ✅ |
| 朱格拉 | 4 | 28–44 季 | 5 | 32–64 季（8–16y） | 0.75 | 319 | ✅ 但须披露「分析带比声明带更宽」 |
| 库兹涅茨 | 12 | 180–300 月 | 7 | 128–256 月 | **0.633**（76/120，合规） | 815 | ⚠️ 带宽合规，但 `band_share` 远低于白噪声阈值（带内无显著能量）→ 用户决策 Q3 本轮 `display_only`（理由**能量**，不是 overlap） |

> **不做多级求和**：D4+D5 合成带宽 4:1，违反解析信号窄带前提，会让 `period_est` 变成「该层里最强的那条」。

### 3.3 相位定义（基钦与另外两层不同管线，Q2）

| 层 | `phase` 来源 | `period_est` / 窗口原料来源 | 说明 |
|---|---|---|---|
| 基钦 | **四象限动量**（§3.3.1） | MODWT+Hilbert（§3.2） | `phase_method="inventory_quadrant"`、`window_method="modwt_hilbert"` **必须分列** |
| 朱格拉 | MODWT+BB（§3.1） | 同左 | `phase_method="modwt_bb"` |
| 库兹涅茨 | **null**（`display_only`） | 不产 | `state="unavailable"` + `state_reasons=["display_only_insufficient_band"]` |
| 康波 | 文献 `phase_table` | 不产 | `phase_method="literature_phase_table"`、`window_method="none"`、`state_reasons=["evidence_c"]`、`evidence_level=C`、`counts_weight=false` → 矩阵第 5 行恒 `provisional` |

**3.3.1 基钦四象限（预注册，三跑并列）**

- 轴 1 = 库存动量（`BUSINV`），轴 2 = 销售动量（`RSAFS`），`ISRATIO` 同比作交叉校验；
- 象限：`inv≥0,sal≥0 → active_restock`；`inv≥0,sal<0 → passive_restock`；`inv<0,sal≥0 → passive_destock`；`inv<0,sal<0 → active_destock`；
- 滞回：连续 `phase_confirm_n=2` 月同向才切换；
- **三跑**：`A=yoy12+平滑3`、`B=动量3 年化`、`C=动量1`；三者 `phase_since` 并列输出 `sensitivity{A,B,C}`；
- `span = max(A,B,C) − min(A,B,C)`；`span > 12` → `classifier_sensitivity="high"`，`phase` 取三跑**众数**，平票取 B，且 `state ≤ provisional`。

### 3.4 窗口：本层只产原料，forecast 组装（Q1，修 P0-1/P0-2）

本层输出（**无量纲混淆，全部为「自 `phase_since` 起的总月数」**）：

```json
"turn_window": {
  "anchor": "2024-09",
  "elapsed_months": 27,
  "dist_raw":   { "p25": 25, "p50": 28, "p75": 34 },
  "residual":   { "point": 21, "lo": 16, "hi": 26 },
  "composed":   { "w25": 43, "w50": 43, "w75": 53 },
  "formula_version": "compose_window.v1",
  "guard_ok": true,
  "note": "全部为自 anchor 起的总月数；日历换算由 cycle_forecast 完成"
}
```

统一公式（**唯一定义处**，实现在 `40-周期神经网络系统/scripts/cycle_window_compose.py`，被 `cycle_forecast.py` 与本引擎回测**同时 import**，不分叉）：

```
T2_lo = elapsed + residual.lo
T2_hi = elapsed + residual.hi
w25   = max(dist_raw.p25, T2_lo, elapsed)          # 拐点不可能发生在已过去的时间里
w50   = max(median(dist_raw.p50, elapsed + residual.point), w25)
w75   = max(dist_raw.p75, T2_hi, w50)
from  = anchor + w25     （forecast 计算并写入 windows[].from）
to    = anchor + w75     （forecast 计算并写入 windows[].to）
```

- 强制单调：`elapsed ≤ w25 ≤ w50 ≤ w75`（单测断言）；`guard_ok = (w25≤w50≤w75) ∧ (dist_raw.p25≤p50≤p75) ∧ (residual.lo≤point≤hi) ∧ (T2_lo≤T2_hi)`。任一为假 → `guard_ok=false`、`w25=w75=w50=elapsed`、该层 `state_reasons` 增 `window_inconsistent`（不允许「宽区间」掩盖矛盾）；
- `turn_window` 字段命名替代旧 `next_turn_window`（见 §4.1），且**只放原料**，不放日历；
- **不引入 `derive_of`**（REVIEW3 G1）：来源信息由本层 `formula_version="compose_window.v1"` 与 forecast 侧 `source_kind/anchor` 表达，禁止再增第六个同义键；
- 前端渲染 `from/to` 全部来自 `cycle_forecast.windows`，本层不参与日期算术。

> 示例复算（示例值，`computed_by` 已标）：`dist_raw=25/28/34`、`elapsed=27`、`residual=16/21/26` → `T2_lo=43`、`T2_hi=53`、`median(28,48)=38` → `w25=max(25,43,27)=43`、`w50=max(38,43)=43`、`w75=max(34,53,43)=53` → `from=anchor+43=2028-04`、`to=anchor+53=2029-02`（由 forecast 计算，本层不出现日历）。

### 3.5 相位角与瞬时周期的端点纪律（P1-1）

- `T(t)` 钳位到 `analyzed_band_obs`；越界或 `dφ/dt ≤ 0` → `period_valid=false`；
- **末端稳健性 = 留一重估（leave-last-out retest）**，不用「相隔半周期的两点比相位」（那等价于恒偏 180°，恒判 unstable）：
  1. 用 `n−1` 个观测重跑同一管线，取两次都能算出的公共末点 `t* = n−1`，比较 `φ_A(t*)` 与 `φ_B(t*)`；
  2. `|Δφ| ≤ 30°` 且两端 `T` 相对差 `≤ 20%` → `phase_angle_state="stable"`；否则 `"unstable"` 且 `state ≤ provisional`；
- 另加一条自洽检查：`|Δφ_实际(t*→as_of) − 360/T| > 45°` → `unstable`；
- 产物输出 `phase_edge_trim_obs = 1`（留一）与 `retest_dphi_deg`。

### 3.6 滤波器稳健性（P1-2）

两条判据，**都预注册在 params**，取代旧「相位差 >30°」：

1. **末端扰动**：把最后 2 个观测按 ±1 个观测标准差扰动，重算 φ，漂移 `> 30°` → `unstable`；
2. **小波去偏**：`Δφ_t = φ_db4(t) − φ_sym8(t)`；在参考点 `t* = n−1−guard_obs` 上，用最近 `min(96, t*+1)` 点的**圆均值**去偏，再取该点圆周距离，`> 45°` → `wavelet_conflict=true`。**不取全序列 `max`**：低振幅点相位无定义，db4/sym8 在过零点附近必然跳 180°，全序列 max 会恒超阈值（V2 实测 388°/394°，属假门禁）。

### 3.7 振幅与弱带（P1-4）

`amplitude_z = A(t)/std(D_j)` **仅作包络展示，不作弱带判据**（V2 实测：白噪声也能得到 `amp_z≈1.3`，无区分度）。

弱带判据用 **`band_share`（带内能量占比）**：

```
band_share = var(D_j) / Σ_{k=1..j} var(D_k)      # A_j 吸收趋势，对 log 水平序列稳定
null       = 同长度、同标准差的高斯白噪声（1000 次）→ 取 `band_share` 的 95% 分位为阈值
weak_band  = band_share < 阈值
```

> 为什么不是 IAAFT：IAAFT 保留功率谱，任何谱统计量在代理上不变，无法回答「带内有没有能量」；换成白噪声零假设后区分度干净（实测 BUSINV 0.535 / GPDI 0.340 / 白噪声 0.024–0.035 / 周期 60 的纯正弦 0.92）。

**标定是 V1 的出闸前置，不是可选优化**：标定只在 `in_sample(2000-01..2014-12)` 上做，结果（每层一个数值）+ 脚本哈希冻结进 `cycle_realtime_params.json`；标定完成前不得发布 V2 产物（`threshold_calibrated=false` 只允许出现在测试 fixture，S-AC13 断言生产产物必须为 `true`）。这样避免「所有层恒 provisional」的伪谨慎。

**params 键位（REVIEW3 G3，V1 schema 必须逐字落地）**：

```
layers.<layer>.weak_band_threshold   : float|null  # modwt_hilbert 层一个数（band_share 的白噪声 95% 分位）；display_only/literature 为 null
layers.<layer>.calibration          : { status, script_sha256, calibrated_at, n_surrogate: 1000,
                                        in_sample: "2000-01:2014-12", in_sample_override?: "1947-01:2014-12" }
layers.<layer>.threshold_calibrated : bool|null   # modwt_hilbert 层必须 true；display_only/literature 为 null
```

> 季频层 `in_sample_override="1947-01:2014-12"`（§5.1：n≥128 等价 32 年）；`display_only/literature` 层 `calibration.status="not_applicable"`，不是「未标定」也不是「已标定」。
> 顶层 `quality.weak_band_threshold` 不再存在（分层量下沉，见 §4.1 N6 修正）；前端只见 `layers.*.weak_band` 与 `layers.*.threshold_calibrated`。

### 3.8 guard（修 P0-3/P0-4）

```
guard_obs    = ceil(0.25 × 2^(j+1))                    # 基钦 16 月、朱格拉 16 季
guard_months = round_half_up(guard_obs × 12 / ppy)     # 基钦 16；朱格拉 16×3 = 48（不是 16，避免误读）
guard_unit   = "obs"                                   # 枚举仅 obs；月数由 guard_months 单列，禁止用 guard_unit 表达月
```
- **取整口径**（REVIEW3 G5）：`round_half_up` 即四舍五入到整月（`.5` 进位）；实例两层均为整数、取整不生效，但规则必须写死并冻结进 params（`guard.rounding="half_up"`），禁止实现自选 `round`/`ceil`。
- `guard_obs` 内**不得产生 confirmed 拐点**（只能 provisional），且必须打 `state_reasons` 记 `edge_guard`（REVIEW2 N7：码必须由规则产出）；
- `phase_since` 允许落在 guard 内（它是历史事实，不是本 vintage 的新判断）；
- 三字段 `guard_obs / guard_unit / guard_months` **归属 `layers.<layer>`**（朱格拉 48 月与基钦 16 月各自独立，顶层不设单值，REVIEW2 N6）；
- 窗口长度 = **全部可用观测**（expanding），输出 `window_obs`；不设 `8×上沿` 的月数门槛（该门槛实测三层均不可满足）。

### 3.9 一致度 agreement（P1-11，可复现）

用**相位进度圆周距离**做无量纲一致度，不再用「方向符号」：

```
θ_l = 相位角 / 360                      # 基钦用四相位在周期中的序号位置（0,.25,.5,.75）
d   = 1 − min(|θ_i − θ_j|, 1 − |θ_i − θ_j|) × 2     # ∈[0,1]，同相为 1
score = Σ w_ij · d_ij / Σ w_ij          # w_ij 预注册在 params
verdict: score ≥ 0.75 aligned；0.5–0.75 partial；< 0.5 conflict
```
禁：用 agreement 反推相位、生成 multiplier、写 `macro_constraint.caps`。`theory_cycle.json#nesting.consistent/violations` **只读透传**（不引用不存在的 `ratio_verdict`）。

---

## 四 · 产物契约 `cycle_realtime.v1`

落盘 `40-周期神经网络系统/cycle_realtime.json`（原子写）；schema `62-周期理论研究/schemas/cycle_realtime.v1.schema.json`。

```json
{
  "schema": "cycle_realtime.v1",
  "engine_version": "cycle_realtime.v1.0",
  "params_version": "cycle_realtime_params.v1",
  "generated_at": "2026-12-21T07:35:12+08:00",
  "as_of_month": "2026-12",
  "data_cutoff": "2026-10",
  "mode": "live",
  "input_fingerprint": { "BUSINV": { "max_month": "2026-10", "n_obs": 418, "sha256_tail24": "…" } },
  "capability": {
    "phase_estimation": "modwt_hilbert+inventory_quadrant",
    "point_turn": "unavailable",
    "direction": "forbidden",
    "kondratieff_selfcomputed": "forbidden",
    "allocation_driven": "forbidden",
    "window_dates": "owned_by_cycle_forecast",
    "backtest_available": true
  },
  "layers": { "...": "见 4.1" },
  "agreement": { "score": 0.62, "verdict": "partial", "formula_version": "agreement.v1", "pairs": [] },
  "nesting": { "consistent": false, "violations": [], "ratio": "1:3:6:18", "source": "theory_cycle.json#nesting" },
  "roadmap": { "anchor_month": "2026-12", "segments": [] },
  "watchlist": [],
  "crosscheck": { "p1b": { "kitchin_phase": "active_restock", "phase_since": "2024-09", "generated_at": "…" }, "match": { "kitchin": "disagree_by_5m" } },
  "backtest": { "in_sample": {}, "holdout": {}, "status": "passed", "known_bias": "no_true_vintage", "report_ref": "docs/BACKTEST-62-cycle-realtime-v0.1.json" },
  "quality": { "ingest_duplicates": [{"series": "RSAFS", "dropped_rows": 234, "last_snapshot": "2026-12-20T15:00"}], "gaps": [], "all_calibrated": true, "degraded_layers": [] },
  "data_gaps": ["XAU", "XCU", "UMCSENT", "NEWORDER", "TCU", "PERMIT", "DGORDER", "AWHAETP"],
  "disclaimer": "周期定位与规则化参考，不含方向判断、价格目标或交易指令；窗口由 cycle_forecast 统一出口，为历史典型区间与残余相位估计，不是拐点预测；康波证据等级 C；回测使用伪 vintage，指标为上限估计。"
}
```

### 4.1 `layers.<layer>`（每层同构，允许 null）

| 字段 | 类型 | 约束 |
|---|---|---|
| `phase` | string\|null | 基钦四相位 / `expansion` / `contraction` / null |
| `phase_method` | string | `inventory_quadrant` / `modwt_bb` / `literature_phase_table` / `display_only` |
| `window_method` | string | `modwt_hilbert` / `none`（库兹涅茨、康波填 `none`） |
| `phase_since` | `YYYY-MM`\|null | 最后确认切换月；窗口唯一锚点 |
| `elapsed_months` | int\|null | `as_of − phase_since` |
| `phase_confidence` | enum | `high / medium / low / none`（与 forecast 同名同义） |
| `phase_angle_deg` | 0–360\|null | Hilbert 相位 |
| `phase_angle_state` | enum | `stable / unstable / unavailable` |
| `phase_edge_trim_obs` | int\|null | 端点裁剪观测数 |
| `amplitude_z` | float\|null | `A/std(D_j)` |
| `weak_band` | bool | 见 §3.7 |
| `period_est_months` | float\|null | 钳位后瞬时周期（月） |
| `period_valid` | bool | 越界或 `dφ/dt≤0` → false |
| `analyzed_band_obs` | [int,int]\|null | 实际分析带（披露声明带偏差） |
| `turn_window` | object\|null | **只含原料**，见 §3.4（无日历字段） |
| `state` | enum | `confirmed / provisional / stale / unavailable` |
| `state_reasons` | string[] | 机器可读，如 `["edge_guard","wavelet_conflict"]` |
| `vintage` | `YYYY-MM` | 本次所用数据末期 |
| `data_lag_months` | int | 透传上游发布滞后 |
| `series_used` | string[] | 主/辅 |
| `sensitivity` | object\|null | 基钦 `{A,B,C}` 的 `phase_since` + `span` |
| `evidence_level` | `B`\|`C` | 康波恒 C |
| `counts_weight` | bool | **恒 false** |
| `direction` | null | **恒 null** |
| `guard_obs` | int | `ceil(0.25×2^(j+1))`，**分层**（基钦 16 / 朱格拉 16） |
| `guard_unit` | `"obs"` | 枚举仅 `obs`（月数见 `guard_months`，禁止混用，REVIEW3 G4） |
| `guard_months` | int | `round_half_up(guard_obs×12/ppy)`（基钦 16 / 朱格拉 48，REVIEW3 G5） |
| `boundary_affected` | bool | 末点是否受 MODWT 边界污染（K5 披露） |
| `classifier_sensitivity` | enum | `high / normal`（仅基钦可 `high`，由 `span>12` 产出） |
| `threshold_calibrated` | bool | 与 `params.layers.<l>.calibration.script_sha256` 一致才 `true` |
| `weak_band_threshold` | float | 来自 `params.layers.<l>.weak_band_threshold`（band_share 白噪声 95% 分位） |
| `band_share` | float\|null | `var(D_j)/Σvar(D_k)`，弱带判据本体；`amplitude_z` 仅展示 |
| `degraded` | string[] | 原因码 |

**`phase_method` × `window_method` 配对（REVIEW3 G6，闭集，禁自由组合）**

| 层 | `phase_method` | `window_method` |
|---|---|---|
| 基钦 | `inventory_quadrant` | `modwt_hilbert` |
| 朱格拉 | `modwt_bb` | `modwt_hilbert` |
| 库兹涅茨 | `display_only` | `none` |
| 康波 | `literature_phase_table` | `none` |

> 实现只允许上述 4 组；测试断言"配对属于闭集"，禁止 `display_only × modwt_hilbert` 这类半截组合。

**`state` 判定矩阵（按序命中即停；输入 `(phase, degraded, state_reasons, backtest.status, vintage)`，可单测）**

| 序 | 条件 | state | 必写码 |
|---|---|---|---|
| 1 | `phase=null` 且 `state_reasons` 含 `display_only_insufficient_band`；或 `phase=null` 且无任何原因（兜底，防空洞） | `unavailable` | 原因为 null 时补 `display_only_insufficient_band` |
| 2 | `degraded` 含 `insufficient_n / too_many_gaps / dal_unavailable` | `unavailable` | 该 degraded 码同步进 `state_reasons` |
| 3 | `vintage` 落后 `as_of_month` 超过 `data_lag_months + stale_tolerance_months`（params=2，月） | `stale` | `stale_vintage` |
| 4 | `backtest.status=failed` | `provisional` | `backtest_failed` |
| 5 | `state_reasons` 非空（码表任一值，含 `evidence_c` / `label_source_self` / `edge_guard` / `classifier_sensitivity_high` / `threshold_uncalibrated` / `phase_unstable` / `wavelet_conflict` / `weak_band` / `window_inconsistent`） | `provisional` | 已有 |
| 6 | 上述皆不命中且 `phase` 非空 | `confirmed` | — |

> 优先级：`unavailable`(1–2) > `stale`(3) > `provisional`(4–5) > `confirmed`(6)，与数据图一致；`stale_tolerance_months=2`（REVIEW3 G2）定义为「两个月频发布周期」，冻结在 params，禁止实现自定 `+2` 之外的容差。

**`state_reasons` 正式码表（仅允许下列值）**：`edge_guard`、`wavelet_conflict`、`phase_unstable`、`weak_band`、`classifier_sensitivity_high`、`threshold_uncalibrated`、`label_source_self`、`backtest_failed`、`window_inconsistent`、`insufficient_n`、`too_many_gaps`、`dal_unavailable`、`display_only_insufficient_band`、`stale_vintage`、`evidence_c`（康波 C 级封顶 `provisional` 的专用码）。

**枚举汇总（唯一来源，其它文档只许引用）**

| 字段 | 枚举 |
|---|---|
| `mode` | `live / degraded / backtest` |
| `layers.*.state` | `confirmed / provisional / stale / unavailable` |
| `crosscheck.match.<layer>` | `agree` / `disagree_by_<N>m`（`N` = `abs(月差)` 的整数，前端只渲染） / `unavailable` |
| `backtest.status` | `passed / failed / untested`（`untested` = 未跑或 holdout 样本不足） |
| `backtest.<in_sample\|holdout>` 子结构 | `{ window, n_vintages, turn_recall, confirm_lag_months, coverage_w, coverage_p, flip_ratio, monotonic_p, label_source }` |
| API 三态（前端用） | `ok / not_ready / stale`（与层级 `state` 同名不同义，前端按 API 态决定整块显隐） |
| `layers.*.guard_unit` | `obs`（唯一值） |
| `layers.*.classifier_sensitivity` | `high / normal` |
| `layers.*.phase_angle_state` | `stable / unstable / unavailable` |

> **键的唯一性**：窗口原料**只**存在于 `layers.*.turn_window`；顶层不设 `window_material`。文中「窗口原料」一律指该键。

### 4.2 `roadmap.segments`（P2-4：S1 不再要求窗口落在段内）

| 段 | 视界 | 必含 |
|---|---|---|
| S0 | 0–3 月 | 四层相位延续 + 观测项状态 |
| S1 | 3–12 月 | 基钦窗口 **`window_ref`**（指向 forecast 窗口 id，如 `W-KITCHIN-DUR`）；若窗口起点晚于 12 月，段内标 `starts_in_sector:"S2"`，不再塞窗口本体 |
| S2 | 12–30 月 | 基钦第二段 + 朱格拉窗口 `window_ref` |
| S3 | 30–60 月 | 库兹涅茨：`display_only` 时只给说明，无窗口 |
| S4 | 60 月+ | 康波文献阶段（`evidence_level=C`） |

```json
{ "id": "S1", "from_month": "2027-03", "to_month": "2027-12", "horizon_months": 10,
  "expected_phase": { "kitchin": "passive_restock", "juglar": "contraction" },
  "window_ref": "W-KITCHIN-DUR", "starts_in_sector": "S2",
  "transition_confidence": "medium",
  "confirm_observations": ["W1"], "invalidate_observations": ["W2"],
  "playbook": { "mode": "display_only", "refs": ["allocation_plan.json#taa_raw"], "text": "被动补库阶段：文献主张盈利见顶与库存堆积（证据 C，非交易指令）" },
  "disputed": true }
```

**playbook 红线**：只 `display_only` + `refs` 指针 + 文献表述；禁止百分比仓位、买卖动作、目标价。

### 4.3 `watchlist`（P2-9：模板在 params）

```json
{ "id": "W1", "layer": "kitchin", "role": "confirm",
  "series": "ISRATIO", "stat": "yoy", "op": "<", "value": 0, "consecutive": 2,
  "status": "not_triggered", "template_version": "watchlist.v1" }
```
条目全部来自 `params.watchlist[]` 模板（不写死在代码），`value/op/consecutive` 改版须升 `template_version`。

---

## 五 · 回测协议（Q4 分期，修 P0-6）

### 5.1 分期与授权

| 段 | 区间 | 用途 | 对 `state` 的影响 |
|---|---|---|---|
| `in_sample`（月频层） | 2000-01 – 2014-12（180 月 ≥ 2^7） | 定参（level/阈值/guard 标定） | **不授权** `confirmed` |
| `in_sample`（季频层 Juglar） | **1947-01 – 2014-12（272 季）** | 同上；`n≥2^(j+2)=128` 对季频等价 32 年，2000–2014 仅 60 季不满足自身规则 | **不授权** `confirmed` |
| `holdout` | 2015-01 – 2026-06 | **一次性评估**，禁止回头调参 | 过门槛才授权 `confirmed` |
| 全样本 | 各层首条 – 2026-06 | 仅作描述性参考 | 不授权 |

> 季频 `in_sample` 前推到 1947 不改变 Q4 的 holdout 边界（2015-01 起），也不引入任何 holdout 信息；这是「n 门槛 > 15 年样本」的算术必要，不是分期口径改变。库兹涅茨 `display_only` 不参与标定与回测门槛。

产物 `backtest.in_sample` / `backtest.holdout` 分别输出；`backtest.status` **只由 holdout 决定**（唯一门禁源，删除 `capability.backtest.status` 双源）。

### 5.2 指标与门槛（params 预注册）

| 指标 | 定义 | 基钦 | 朱格拉 |
|---|---|---|---|
| `turn_recall` | 事后拐点被确认命中的比例 | ≥ 0.50 | ≥ 0.50 |
| `confirm_lag_months` | 确认月 − 事后拐点月，**上界**（越小越好） | ≤ 15（= `ceil(64/4)`） | ≤ 16 季 |
| `coverage_w` | `w25–w75`（加宽区间）命中真实拐点比例 | ≥ 0.60 | ≥ 0.55 |
| `coverage_p` | `dist_raw p25–p75`（原始区间）命中比例 | ≥ 0.45 | ≥ 0.40 |
| `flip_ratio` | 相位切换次数 ÷ 期望切换次数（`已过月数 / 平均相位长度`） | ≤ 1.5 | ≤ 1.5 |
| `monotonic_p` | 相位分组前瞻 3/6/12 月收益单调性（**`NASDAQCOM`**，1971-02 起，覆盖 in_sample；`SP500` 仅 2016-11 起 122 个唯一月，**不得作标的**；block bootstrap block=6，FDR 校正） | ≤ 0.10 | — |

- 门槛单列于 `params.backtest.thresholds`，改动 = 升版本 + 重跑 + 用户签署；
- **外部标签（必须，否则恒 provisional）**：基钦与朱格拉都用 **NBER 商业周期峰谷**（`params.backtest.labels.nber[]`，有限清单、公开事实、可审计）作为外部标签，`label_source ∈ {nber, self}`；`self` 仅用于库兹涅茨等无外部标签的层，且该层**禁止**升 `confirmed`；
- **`confirmed` 的可达路径（复核用，防止全封死）**：朱格拉 `label_source=nber` + holdout 四项过门槛 + 无 `state_reasons` 阻碍 → `confirmed`；基钦因自身 `span=50>12`（`classifier_sensitivity_high`）**必然停留在 `provisional`**，这是口径不确定性的诚实表达，不是 bug；库兹涅茨 `display_only` → `unavailable`；康波 `C` 级 → 最高 `provisional`。
- **V1 标定实测（2026-12-21，见 [CALIBRATION](./docs/CALIBRATION-62-cycle-realtime-v0.1.md)）**：基钦 `band_share=0.535 ≥ 0.0587`、朱格拉 `0.340 ≥ 0.0523` → **两层均非弱带**。因此本轮 `state` 由其他证据决定：基钦 `span=50` → `provisional`；朱格拉 holdout 未跑（`backtest.status=untested`）→ `provisional`，**holdout 过门槛后可达 `confirmed`**；库兹涅茨 `display_only` → `unavailable`；康波 `evidence_c` → `provisional`。

### 5.3 自参照披露

oracle = 全样本离线 BB（与实时同源）→ `turn_recall` 高估。缓解：holdout 分期 + 保守门槛（0.5）+ 双口径 coverage + 三跑/双小波一致率 + `known_bias="no_true_vintage"` 上屏。

### 5.4 命令

```bash
cd 40-周期神经网络系统
python3 scripts/cycle_realtime.py --mode live --dry-run
python3 scripts/cycle_realtime.py --mode live --write
python3 scripts/cycle_realtime.py --mode backtest --in-sample 2000-01:2014-12 --holdout 2015-01:2026-06 --write-report
```

---

## 六 · 调度

| 机制 | 实现 | 说明 |
|---|---|---|
| 事件驱动 | `--if-new-data`：比对 `input_fingerprint`（每序列 `max_month + n_obs + sha256(末 24 期值)` 三元组）；无变化 → `exit 0` 不写盘 | 不新增 18 域 hook；同时覆盖「原地修订」与「幽灵行空触发」 |
| 每日兜底 | `dreambuddy-cycle-realtime.timer` 每日 07:35（`Persistent=true`） | 本轮新增 1 个；**累计 cycle 相关 timer = 2**（forecast 季度 + realtime 每日） |
| 季度 | `allocation` 由既有季度链路负责，本引擎不触发、不改写 | 与 forecast timer 并存 |

执行顺序（P2-2）：`timer/CLI → 指纹判定 → 计算 → 组装 → 写盘`。

---

## 七 · 前端（3.1）

| 必改/新建 | 文件 | 说明 |
|---|---|---|
| 必改 | `src/lib/cycle-data.ts` | `CYCLE_ARTIFACT_FILES` 增 `cycle_realtime.json`（否则 `readCycleArtifact` 恒 403 `not in whitelist`） |
| 新建 | `src/app/api/cycle/realtime/route.ts` | 只读、白名单、`not_ready/stale` 三态 |
| 新建 | `src/lib/cycle-realtime.ts` | `pickRealtime()` 字段白名单；解析 `crosscheck.match` 枚举；**零算术** |
| 新建 | `src/components/features/cycle/useRealtime.ts` | react-query，`retry:false` |
| 新建 | `src/components/features/cycle/CycleRealtime.tsx` | M0 模块（四层相位 / 状态徽标 / 路线图 / 观测项 / 敏感性 / crosscheck） |
| 新建 | `src/components/features/cycle/CycleRealtime.test.tsx` | 空态 / 降级态 / 徽标 / 深链 |
| 必改 | `src/components/features/cycle/CycleWorkspace.tsx` | curves 页内渲染 `<CycleRealtime />` 于 M1–M5 之前；**不新增 `CycleSub`**；页面内锚点 `#realtime`；M2 窗口总表包进 `<details>` 折叠 |
| 不改 | `src/lib/cycle-window.ts`、`CycleAllocation.tsx` | 窗口仍读 `cycle_forecast.windows`（Q1） |

**M0 与窗口的关系**：M0 不渲染日期，只渲染 `window_ref` 徽标（如「基钦窗口见下方引擎输出 · W-KITCHIN-DUR」）；日期由既有「引擎输出」模块按 forecast 渲染。避免同屏两套日期。

**展示要素**：四层相位环 + `phase_angle_deg`；`state` 四值徽标；`amplitude_z` 强度条（弱带黄，判定看 `band_share`）；`period_est_months` + `period_valid`；基钦三跑三点 + `span`；`crosscheck.match` 并列；`backtest.status` + `known_bias`；`data_gaps`；免责块。

**口径**（Q7）：`TABS` 仍 6 项；**不新增 Tab、不新增 `CycleSub`**；M0 作为 curves 页顶部主视图（M0-A 首屏三段式 + M0-1…M0-9 明细），M1–M5 下移为明细，M2 总表降为折叠审计区。
**M0-A 三段式**：A1 四周期位置带（相位/持续/强度/状态/距窗口）→ A2 窗口时间轴（吃 `cycle_forecast.windows`，不新增日期字段）→ A3 配置比例条（**待 SPEC-63 签署**，未签署前只显示占位与既有 allocation 页入口，禁止渲染任何比例数字）。

---

## 八 · 红线（机器可校验）

1. 禁止键正则（grep 于产物与源码）：`point_date|target_price|expected_return|"next_turn"|position_pct|target_weight_delta` —— 0 命中；
2. `direction` 全层恒 `null`；`counts_weight` 全层恒 `false`；
3. playbook 正文正则 `%|仓位|买入|卖出|加仓|减仓|止盈|止损` —— 0 命中；
4. 不写 `theory_cycle.json`、不写 DAL、不改 `asset_alloc.py`、不写 `macro_constraint.caps`；
5. 消费边界：`23 / 11 / 6-TRADING / 50` 引用 = 0；`42 / 43` 直读 = 0；
6. 康波禁止任何自算相位（代码内不得出现对 `kondratieff` 的滤波调用）；
7. 参数禁止 in-sample 寻优进入产物路径；改参数必须升 `params_version` + 重跑 holdout + 用户签署。

---

## 九 · 验收标准（S-AC）

| ID | 断言 |
|---|---|
| S-AC1 | 产物过 `cycle_realtime.v1` schema；四层块键齐全 |
| S-AC2 | 禁止键正则（§八.1）= 0；`next_turn_window` 已不存在 |
| S-AC3 | `direction==null` 且 `counts_weight==false`（全层） |
| S-AC4 | `turn_window.anchor == phase_since`；`turn_window` 内**无** `from/to/date` 键 |
| S-AC5 | 幂等：同输入两次生成除 `generated_at` 全等 |
| S-AC6 | level 由 params 规则**计算**（禁止断言写死值）：基钦 j=5（32–64 月）、朱格拉 j=5（32–64 季）、库兹涅茨 j=7 且 `overlap_ratio=0.633`（由公式反算）；库兹涅茨因 `params.layers.kuznets.display_only=true`（理由 `energy: band_share<weak_band_threshold`）→ `state=unavailable` |
| S-AC7 | `guard_obs = ceil(0.25×2^(j+1))`、`guard_months = round_half_up(...)`（分层）；构造末端单边下行 → 最后 confirmed 拐点 ≤ `n−1−guard_obs`，**且 guard 外至少 1 个 confirmed 拐点**——断言对象是 **BB 函数的拐点列表**（单测），**不绑定** `layers.*.state`（层 `state` 由矩阵决定，REVIEW3 N2 解耦） |
| S-AC8 | `wavelet_conflict` 用去偏判据（减去 `median(Δφ)`）；构造常量偏置用例 → 不触发 |
| S-AC9 | 基钦三跑写入 `sensitivity`；`span>12` → `classifier_sensitivity="high"` 且 `state≤provisional` |
| S-AC10 | 只有 holdout 过门槛才允许 `confirmed`；`backtest.status` 单源；`label_source="self"` 的层恒 `provisional` |
| S-AC11 | roadmap 中存在且**仅存在一条** segment 的 `window_ref == "W-KITCHIN-DUR"`；S1 不再要求窗口落在 3–12 月内 |
| S-AC12 | 指纹三元组：①仅 `generated_at` 不同 → 不写盘；②改 1 个历史值（`MAX` 不变）→ 必须重写 |
| S-AC13 | `band_share < weak_band_threshold` → `weak_band=true` 且 `state≤provisional`；`amplitude_z` 不参与该判定；**`window_method=modwt_hilbert` 的层，生产产物 `threshold_calibrated` 必须为 `true`**（阈值来自 in_sample 标定且哈希与 params 一致）；`false` 只允许出现在 fixture；`display_only/literature` 层不适用该字段（`null` + `calibration.status="not_applicable"`） |
| S-AC14 | 前端：`tsc --noEmit` 通过；curves 页内 `#realtime` 锚点可达且 `<CycleRealtime />` 位于 M1 之前；`TABS.length===6` 且 `CycleSub` 未新增；M2 总表在 `<details>` 内默认收起；组件内无 `new Date(` 对窗口做算术；未签署 SPEC-63 时页面**不出现任何配置比例数字** |
| S-AC15 | `23/11/6-TRADING/50` 引用 = 0；`42/43` 直读 = 0 |
| S-AC16 | `compose_window.v1` 单测：给定 `dist_raw/elapsed/residual` 复算 `w25/w50/w75` 到 1e-9；`cycle_forecast` 与本引擎回测**同一实现**（import 同一模块） |
| S-AC17 | `agreement.score` 由 `formula_version=agreement.v1` 复算到 1e-9 |
| S-AC18 | 参考行规范化：剔除 `BUSINV/ISRATIO/HOUST` 各 1、`RSAFS/GPDI` 各 234、`INDPRO` 921 条 ingest 快照；剔除后六条序列**首末月连续、内部缺口 0**；`RSAFS` 保留 `2026-11=748738` 且**不存在 2026-12 参考月**；`BUSINV` 最新参考月 `2026-10`；`gap_rate>5%` → `degraded:too_many_gaps`；快照占比 >0.5 → `degraded:normalize_suspect` |
| S-AC19 | 闭集：`phase_method × window_method` 仅允许 4 组配对；`guard_unit=="obs"`；`guard_months` 分层（基钦 16 / 朱格拉 48）；顶层 `quality` 不含 `guard_*`/`weak_band_threshold`/`threshold_calibrated` |
| S-AC20 | 端点判据双向（防 N1 类假门禁）：合成 `sin(2πt/60)+N(0,0.01)` → `phase_angle_state="stable"` 且 `period_valid=true`；纯随机游走 → `"unstable"` |

---

## 十 · 风险与已知局限

| # | 风险/局限 | 缓解 |
|---|---|---|
| K1 | 无真 vintage → 回测高估 | holdout 分期 + 保守门槛 + 外部标签 + `known_bias` 上屏 |
| K2 | 基钦三跑跨 50 月 | 三点并列 + 众数 + `state≤provisional` + 悲观/乐观边界 |
| K3 | 库兹涅茨带能量弱 / 无合规倍频程 | Q3：本轮 `display_only`，不出相位不出窗口 |
| K4 | Hilbert 末端失真 | `phase_edge_trim_obs` + 稳定性判据 + `phase_angle_state` |
| K5 | MODWT 边界污染 | `guard_obs` 隔离 + `boundary_affected` 上产物 |
| K6 | 与 p1b 双产物 | `crosscheck` 并列 + `match` 枚举；不静默替换、不删 p1b |
| K7 | 朱格拉声明带 7–11y 与分析带 8–16y 不一致 | `analyzed_band_obs` 强制披露 + 该层 `phase_confidence` 上限 `medium` |
| K8 | 幽灵月已污染历史 | §2.4 规范化 + 剔除清单上产物 + 数据侧工单治根 |
| K9 | 长期 `provisional` | 可接受（宁可不给结论）；门槛改动须版本化 |

---

## 十一 · 交付物与阶段

| 阶段 | 产出 |
|---|---|
| V0 | 62：本 SPEC + 三图 + REVIEW + REVIEW2 |
| V1 | 62：`schemas/cycle_realtime.v1.schema.json`；40：`config/cycle_realtime_params.json`（带通/level 规则/guard/阈值/watchlist 模板/backtest 门槛，全部预注册） |
| V2 | 40：`scripts/cycle_window_compose.py`（共享公式）+ `scripts/cycle_realtime.py`（live）+ 测试（S-AC1–9/12/13/18）+ 产物 |
| V3 | 40：`--mode backtest`（in-sample/holdout）+ `docs/BACKTEST-62-cycle-realtime-v0.1.json/.md`（S-AC10/16） |
| V4 | 40：`cycle_forecast.py` v1.1 增量（`source_kind/anchor/w25-w75/dist_raw`，E-AC 全绿）+ schema 加性字段 |
| V5 | deploy：`dreambuddy-cycle-realtime.{service,timer}`；`--if-new-data`（S-AC12） |
| V6 | 3.1：白名单 + API + 拾取层 + `CycleRealtime.tsx`（curves 顶部主视图 + M0-A 三段式 + M2 折叠，S-AC14） |
| V7 | 边界测试 S-AC15；三段式提交（本地→GitHub→云端 pull） |

**明确不改**：`p1b_theory_cycle.py`、`theory_cycle.json`、`asset_alloc.py`、`allocation_plan.json`、`macro_constraint`、`cycle-window.ts`、`TABS` 六项、18 域采集代码。
**边界外（另开 SPEC-63）**：周期驱动的资产配置/比例计算；在 SPEC-63 签署前，本层与前端**都不得**产出或渲染比例数字。

**改但仅加性**：`cycle_forecast.py` + `cycle_forecast.v1` schema（§一表格）。

---

## 十二 · v0.2 修复对照表

| 评审项 | 修法落点 |
|---|---|
| P0-1 窗口 SOT 冲突 | §一「对 forecast 的增量修正」+ §3.4 + Q1 |
| P0-2 窗口量纲/无日历字段 | §3.4 统一为「自 anchor 总月数」+ `compose_window.v1` 共享实现 + S-AC4/16 |
| P0-3 J/2^J/窗口长度算术 | §3.2（单 level + overlap≥0.6 + `n≥2^(j+2)` + j 钳位）+ §3.8（expanding、删 8×）+ 表 §2.1 增 `n_obs` |
| P0-4 guard 不可用 | §3.8 `guard_obs=ceil(0.25×2^(j+1))` + 三字段上产物 + S-AC7（含防空转） |
| P0-5 幽灵月/缺月 | §2.4 参考月规范化 + `quality.ingest_duplicates/gaps` + S-AC18 + Q5 |
| P0-6 回测可自欺 | §5.1 in_sample/holdout + §5.2 `confirm_lag` 改上界 + 外部标签 + FDR + S-AC10 |
| P0-7 红线 AC | §八 正则化 + S-AC2/3 + `state` 四值 + §4.1 状态矩阵 + 单源 `backtest.status` + `mode` 枚举 |
| P1-1 端点相位 | §3.5 |
| P1-2 小波判据 | §3.6（去偏 + 扰动） |
| P1-3 多级求和带宽 | §3.2（单 level，禁止求和） |
| P1-4 弱带阈值 | §3.7（band_share + 白噪声零假设标定，`amplitude_z` 降为展示） |
| P1-5 基钦双管线 | §3.3（`phase_method` / `window_method` 分列）+ Q2 |
| P1-6 通带即结论 | §3.3.1 三跑 + 禁 `mean_cycle_years` 字段 |
| P1-7 契约缺字段 | §4（`input_fingerprint/mode/phase_confidence/data_lag_months/nesting/crosscheck.match`）+ §4.1 |
| P1-8 指纹不可靠 | §六 三元组 + S-AC12 两条 |
| P1-9 前端清单 | §七（白名单/深链/`CycleSub`）+ S-AC14 |
| P1-10 门槛区分度 | §5.2 `flip_ratio` + 双口径 `coverage_p/coverage_w` |
| P1-11 agreement 不可复现 | §3.9（圆周距离 + 公式版本）+ S-AC17 |
| P1-12 决策漂移 | 头部 Q6 + 认知库 `record`（supersedes） |
| P2-1 三套枚举 | §4.1 唯一枚举源 + 三图改为引用 |
| P2-2 箭头反向 | §六「执行顺序」+ 三图修正 |
| P2-3 示例不可复现 | §3.4 示例标 `computed_by`；三图示例重算 |
| P2-4 S1 与窗口冲突 | §4.2 `window_ref` + `starts_in_sector` + S-AC11 |
| P2-5 引用不存在字段 | §3.9 改引 `consistent/violations` |
| P2-6 单位错 | 三图数据表改「原序列单位，仅背景，不换算」 |
| P2-7 禁止区缺 42/43 | §八.5 + S-AC15 + 三图 |
| P2-8 双「唯一 timer」 | §六「累计 2 个」 |
| P2-9 watchlist/版本号 | §4.3 模板 + `schema` 主版本判兼容 |
| **R2-N1** 端点判据恒 unstable | §3.5 改「留一重估」+ 自洽检查，删「相隔半周期比相位」 |
| **R2-N2** `confirmed` 全封死 | §3.7 标定前置（in_sample 冻结进 params）；§5.2 NBER 外部标签覆盖基钦+朱格拉，明确各层可达上限（朱格拉可 confirmed，基钦因 span=50 恒 provisional，库兹涅茨 unavailable） |
| **R2-N3** 库兹涅茨 overlap 算错 | §3.2 表改 0.633（合规），`display_only` 理由改为**能量不达标**而非 overlap |
| **R2-P0-5** 同月多值/233 行幽灵未被规则覆盖 | §2.4 改 first-print（同参考月只留最早一行）+ gap 在**原生频率网格**判定（季频不再误判 66.7%） |
| **R2-N8** `monotonic_p` 标的无历史 | §5.2 改 `NASDAQCOM`（`SP500` 2016-11 起禁用） |
| **R2-N9** v1.1 非纯加性（`basis/citation/note` 语义） | §一 增语义约定行：`realtime_vintage` 与 `legacy_projection` 各自的 `basis/citation/note` 规则 |
| **R3 残留（N2）** `confirmed` 矩阵空洞 / 康波漏码 / S-AC7 耦合 | §4.1 矩阵重写为 6 行按序命中（补 `evidence_c` 行、`phase=null` 兜底、`stale` 独立行）+ §3.3 康波 `state_reasons=["evidence_c"]` + S-AC7 改为断言 BB 拐点列表（与层 `state` 解耦） |
| **R3 残留（P0-5）** first-print 会造出假参考月 | §2.4 重写为**参考行判定**（`timestamp` 恰为当月 1 日 00:00；其余为 ingest 快照剔除），§2.1/§3.2 数字按实测改为 418/418/419/319/1296/815，S-AC18 改为断言「RSAFS 保留 2026-11、无 2026-12 参考月、六序列内部缺口 0」+ `normalize_suspect` 守门 |
| **R3 小缺口 G1–G6** | G1 §3.4 禁 `derive_of`（用 `formula_version`+`source_kind`）；G2 §4.1 `stale_tolerance_months=2` 定义；G3 §3.7 params 键位（`layers.<l>.weak_band_threshold/calibration/threshold_calibrated`）；G4 §4.1 `guard_unit` 枚举仅 `obs`；G5 §3.8 `round_half_up` 写死；G6 §4.1 配对表 + S-AC19 |

---

## 十三 · 变更记录

| 版本 | 日期 | 内容 |
|---|---|---|
| v0.1 | 2026-12-21 | 首版：三缺陷实证、数据实测、MODWT+Hilbert 选型、契约、回测门槛 |
| v0.2 | 2026-12-21 | 按 REVIEW v0.1 全修 P0×7/P1×12/P2×9；并入 Q1–Q6 用户决策；窗口改为「实时层供原料 + forecast 独家出口」；level/guard/窗口长度算术重写；回测改 holdout 分期；红线正则化；新增 S-AC16–18 |
| v0.3 | 2026-12-21 | 按 REVIEW2 修 3 条新 P0（端点判据改留一重估、`confirmed` 可达路径 + 标定前置、库兹涅茨 overlap 更正）与 2 条残留（first-print 参考月规范化 + 原生网格判 gap、`monotonic_p` 改 `NASDAQCOM`），并补 v1.1 `basis/citation/note` 语义 |
| v0.3.2 | 2026-12-21 | Q7/Q8：前端并入 curves 顶部主视图（`#realtime` 锚点、不新增子页、M2 降折叠）、S-AC14 改写；周期驱动配比明确移交 SPEC-63（未签署前禁止渲染比例） |
| v0.3.1 | 2026-12-21 | 按 REVIEW3 轻量复核：**§2.4 由 first-print 改为参考行判定**（实测反证：first-print 会造出假 2026-12 参考月并丢真实 2026-11）+ §2.1/§3.2 计数按实测校正（418/419/319/1296/815）+ `state` 矩阵重写（6 行按序 + `evidence_c` + null 兜底 + `stale` 独立）+ S-AC7 与层 `state` 解耦 + S-AC18 重写 + 分层量下沉 `layers.*`（N6）+ `normalize`/`stale_tolerance_months`/`round_half_up`/`guard_unit` 参数化 + `phase_method × window_method` 配对闭集 + S-AC19/20 |
