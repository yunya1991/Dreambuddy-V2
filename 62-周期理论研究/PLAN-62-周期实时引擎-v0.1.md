# PLAN：周期实时状态引擎（Cycle Realtime Engine）v0.1

> 依据：[SPEC v0.3.1](../SPEC-62-周期实时引擎-v0.1.md) + [REVIEW3 PASS](./docs/REVIEW3-SPEC-62-周期实时引擎-v0.3.md)（P0 清零）
> 日期：2026-12-21　**定义**：62　**实现**：40　**展示**：3.1　**调度**：deploy/systemd
> 交付物：`40-周期神经网络系统/cycle_realtime.json`（schema `cycle_realtime.v1`）
> 顺序固定：**V1 → V2 → V3 → V4 → V5 → V6 → V7**；V1 未出闸（标定未冻结）不得开始 V2 产物发布。

---

## 〇 · 全局铁律（从 SPEC/REVIEW3 直引，违反即返工）

| # | 铁律 | 校验 |
|---|---|---|
| R1 | 窗口日期只在 `cycle_forecast.windows` 出口；`turn_window` 无 `from/to/date` | S-AC4 |
| R2 | `compose_window.v1` 只有一份实现（`cycle_window_compose.py`），forecast 与回测 `import` 同一模块 | S-AC16 |
| R3 | 参考行判定唯一（`timestamp == YYYY-MM-01 00:00:00`），禁止 first-print 分支 | S-AC18 |
| R4 | `state` 是 6 行矩阵单向函数；分层量只在 `layers.*`；顶层 `quality` 无 `guard_*`/`weak_band_threshold`/`threshold_calibrated` | S-AC19 |
| R5 | 生产 `threshold_calibrated` 必须 `true`；`false` 只允许 fixture | S-AC13 |
| R6 | 只读 18 域；`direction` 恒 null、`counts_weight` 恒 false；禁词正则 0 命中 | S-AC2/3、S-AC15 |
| R7 | 代码同步三段式：本地 → GitHub → 云端 `git pull --ff-only`；禁止 rsync/scp 直传代码 | V7 |

---

## 一 · 阶段总览

| 阶段 | 目标 | 产物 | 出口判据 |
|---|---|---|---|
| **V1** | 契约与参数先冻结 + IAAFT 标定 | schema、params、标定脚本与结果 | ✅ 已完成（见 §2.4 实测） |
| **V2** | 共享公式 + live 引擎 | `cycle_window_compose.py`、`cycle_realtime.py`、`cycle_realtime.json`、单测 | S-AC1–9/12/13/16/18/19/20 全绿 |
| **V3** | 回测（分期） | `--mode backtest`、`BACKTEST-*.json/.md` | S-AC10；holdout 一次性评估出结论 |
| **V4** | forecast v1.1 增量 | `cycle_forecast.py` 改 + schema 加性 + 窗口改锚 | E-AC1–17 全绿 + 新增 V1.1 断言 |
| **V5** | 调度 | service/timer + `--if-new-data` | S-AC12；手动 start 一次成功、二次空跑 exit 0 |
| **V6** | 前端 | 白名单 + API + 拾取层 + curves 顶部主视图（M0-A 三段式，M2 折叠） | S-AC14；`tsc` + 组件测试；未签署 SPEC-63 不渲染比例 |
| **V7** | 边界与交付 | 红线 grep 测试、三段式提交、文档登记 | S-AC15；云端 pull 后产物一致 |

---

## 二 · V1：契约、参数与标定（出闸前置）

### 2.1 交付物

| 文件 | 类型 | 内容 |
|---|---|---|
| `62-周期理论研究/schemas/cycle_realtime.v1.schema.json` | 新增 | 顶层 required：`schema/engine_version/params_version/generated_at/as_of_month/data_cutoff/mode/input_fingerprint/capability/layers/agreement/nesting/roadmap/watchlist/crosscheck/backtest/quality/data_gaps/disclaimer`；`layers.{kitchin,juglar,kuznets,kondratieff}` 每层 §4.1 全字段；`additionalProperties:false` 顶层 |
| `40-周期神经网络系统/config/cycle_realtime_params.json` | 新增 | 见 2.2 结构；`params_version="cycle_realtime_params.v1"` |
| `40-周期神经网络系统/scripts/calibrate_weak_band.py` | 新增 | 仅 `in_sample`（季频用 `1947-01:2014-12`）；IAAFT 1000 次；写回 `layers.<l>.weak_band_threshold / calibration / threshold_calibrated`；`--write` 幂等（已有同 `script_sha256` 则 no-op） |
| `40-周期神经网络系统/scripts/cycle_realtime_core.py` | 新增 | 共享信号核心（参考行判定 / ppy / level / MODWT / Hilbert / IAAFT），供标定与引擎 import，禁止分叉 |
| `40-周期神经网络系统/tests/test_cycle_realtime_params.py` | 新增 | params 完整性、枚举闭集、schema 样例校验 |

### 2.2 params 结构（键位即契约）

```json
{
  "params_version": "cycle_realtime_params.v1",
  "layers": {
    "kitchin":   { "series": ["BUSINV"], "cross": "ISRATIO", "quadrant_axes": ["BUSINV", "RSAFS"],
                   "log": true, "band_years": [3, 5], "phase_method": "inventory_quadrant",
                   "window_method": "modwt_hilbert", "phase_confirm_n": 2,
                   "sensitivity": { "A": "yoy12_smooth3", "B": "momentum3_annualized", "C": "momentum1" },
                   "span_high_months": 12 },
    "juglar":    { "series": ["GPDI"], "aux": ["INDPRO"], "log": true, "band_years": [7, 11],
                   "phase_method": "modwt_bb", "window_method": "modwt_hilbert" },
    "kuznets":   { "series": ["HOUST"], "band_years": [15, 25], "phase_method": "display_only",
                   "window_method": "none", "display_only": true, "display_only_reason": "energy" },
    "kondratieff": { "source": "theory_contract.v1#phase_table", "phase_method": "literature_phase_table",
                     "window_method": "none", "evidence_level": "C" }
  },
  "normalize": { "reference_row": "month_start_midnight", "gap_grid": "native_ppy",
                 "stale_tolerance_months": 2, "suspect_snapshot_ratio": 0.5, "max_publish_lag_months": 3 },
  "level_rule": { "overlap_min": 0.60, "n_factor": 4, "single_level_only": true },
  "guard": { "fraction": 0.25, "rounding": "half_up" },
  "wavelet": { "main": "db4", "control": "sym8", "boundary": "periodization" },
  "thresholds": { "retest_dphi_deg": 30, "retest_period_rel": 0.2, "selfconsistency_deg": 45,
                  "perturb_sigma": 1.0, "perturb_dphi_deg": 30, "wavelet_bias_deg": 45 },
  "calibration": { "script": "scripts/calibrate_weak_band.py", "n_surrogate": 1000,
                   "in_sample": "2000-01:2014-12", "quantile": 0.05 },
  "agreement": { "formula": "agreement.v1", "weights": { "kitchin-juglar": 0.5, "kitchin-kuznets": 0.2,
                 "juglar-kuznets": 0.3 }, "kondratieff_theta": { "recovery": 0.0, "prosperity": 0.25,
                 "recession": 0.5, "depression": 0.75 } },
  "backtest": { "in_sample": "2000-01:2014-12", "holdout": "2015-01:2026-06",
                "thresholds": { "turn_recall": 0.5, "confirm_lag_months": { "kitchin": 15, "juglar_quarters": 16 },
                                "coverage_w": { "kitchin": 0.60, "juglar": 0.55 },
                                "coverage_p": { "kitchin": 0.45, "juglar": 0.40 },
                                "flip_ratio": 1.5, "monotonic_p": 0.10 },
                "labels": { "nber": ["1990-07","1991-03","2001-03","2001-11","2007-12","2009-06","2020-02","2020-04"] },
                "monotonic_series": "NASDAQCOM", "bootstrap": { "block": 6 }, "fdr_q": 0.10 },
  "watchlist": [ { "id": "W1", "layer": "kitchin", "role": "confirm", "series": "ISRATIO",
                   "stat": "yoy", "op": "<", "value": 0, "consecutive": 2, "template_version": "watchlist.v1" } ]
}
```

> `agreement.kondratieff_theta` 与 `pairs` 元素 schema 在本阶段一并冻结（收口 REVIEW3 表四 P1-11）：
> `pairs[] = { "a": "<layer>", "b": "<layer>", "theta_a": <float>, "theta_b": <float>, "d": <float>, "w": <float> }`。

### 2.3 标定步骤

1. 只读 DAL，按 R3 规范化后取 `in_sample 2000-01..2014-12`；
2. 对每层主序列：MODWT(db4, j_used) → D_j → 1000 次 IAAFT 代理 → 每次算 `A_z` → 取 5% 分位；
3. 写回 params：`layers.<l>.weak_band_threshold`、`calibration.{script_sha256,calibrated_at,n_surrogate,in_sample}`、`threshold_calibrated=true`；
4. 打印标定表（层 / 阈值 / 实际 `amp_z` / 是否弱带）并落 `docs/CALIBRATION-62-cycle-realtime-v0.1.md`。

### 2.4 V1 实际出口（已完成，2026-12-21）

- `test_cycle_realtime_params.py` + `test_cycle_realtime_core.py` + `test_cycle_window_compose.py` 共 34 项全绿；
- 标定实测（1000 次 IAAFT，[报告](./docs/CALIBRATION-62-cycle-realtime-v0.1.md)）：

| 层 | in_sample | n | j | `amp_z`(展示) | `band_share` | 阈值(白噪 q95) | 结论 |
|---|---|---|---|---|---|---|---|
| 基钦 BUSINV | 2000-01:2014-12 | 180 | 5 | 1.1447 | 0.5354 | 0.0587 | 非弱带 |
| 朱格拉 GPDI | 1947-01:2014-12 | 272 | 5 | 0.3772 | 0.3403 | 0.0523 | 非弱带 |

- 弱带判据已从 `amp_z` 改为 `band_share`（V2 实测：白噪声 `amp_z≈1.3`，无区分度），SPEC §3.7 同步。
- 结论：规则与数据两侧都允许 `confirmed`；本轮基钦 `provisional`（span=50）、朱格拉 `provisional`（holdout 未跑）、库兹涅茨 `unavailable`、康波 `provisional`（evidence_c）。

---

## 三 · V2：共享公式 + live 引擎

### 3.1 文件

| 文件 | 类型 | 要点 |
|---|---|---|
| `40/scripts/cycle_window_compose.py` | 新增 | `compose_window.v1` 唯一实现：`w25=max(p25, elapsed+lo, elapsed)`、`w50=max(median(p50, elapsed+point), w25)`、`w75=max(p75, elapsed+hi, w50)`；`guard_ok` 四条件；`w25=w50=w75=elapsed` 回退；纯函数、无 IO |
| `40/scripts/cycle_realtime.py` | 新增 | CLI：`--mode live\|backtest`、`--write`、`--dry-run`、`--if-new-data`、`--as-of`；内部阶段 E0–E9（见 3.2） |
| `40/tests/test_cycle_window_compose.py` | 新增 | S-AC16：三组输入（正常 / `w25==w50` / 自相矛盾）复算 1e-9；`forecast` 与本引擎 import 同一对象（`is` 断言） |
| `40/tests/test_cycle_realtime_normalize.py` | 新增 | S-AC18：六序列参考行计数 418/418/419/319/1296/815；RSAFS 无 2026-12、保留 748738；快照占比守门 |
| `40/tests/test_cycle_realtime_phase.py` | 新增 | S-AC6/7/8/20：level 计算、guard 拐点列表、去偏判据、合成正弦 stable |
| `40/tests/test_cycle_realtime_state.py` | 新增 | S-AC3/9/19：6 行矩阵 15 码、分层量位置、配对闭集 |
| `40/tests/test_cycle_realtime_contract.py` | 新增 | S-AC1/2/4/5/12/13/15：schema、禁词、无日历、幂等、指纹、标定、红线 |

### 3.2 引擎流水（E0–E9，单向）

```
E0 参考行规范化（§2.4）→ E1 ppy + level 选择（params.level_rule）→ E2 MODWT D_j（db4 主 / sym8 对照）
→ E3 Hilbert φ/A/T + 留一重估 + 扰动 → E4 BB 确认（guard 内只 provisional，打 edge_guard）
→ E5 基钦四象限（三跑 + 滞回 2 月 + 众数/平票 B）→ E6 compose_window（每层）
→ E7 state 矩阵（6 行按序）+ state_reasons 码 → E8 agreement / nesting 透传 / roadmap / watchlist
→ E9 指纹判定 + 原子写 cycle_realtime.json
```

- `input_fingerprint`：每序列 `{max_month, n_obs, sha256_tail24}`；`--if-new-data` 比对后空跑 `exit 0`；
- `mode`：全层可用 `live`；任一层 `degraded` 但产物仍可写 → `degraded`；回测 → `backtest`（层→全局规则写进代码单测，收口 P2-5）；
- 异常 fail-open：DAL 不可读 → 写最小降级产物（全层 `unavailable` + `mode=degraded` + `data_gaps`）并 `exit 0`。

### 3.3 V2 出口

- `python3 scripts/cycle_realtime.py --mode live --dry-run` 打印四层摘要且不写盘；
- `--write` 后产物过 schema，S-AC1–9/12/13/16/18/19/20 全绿；
- 基钦 `state=provisional`（`span=50`）、朱格拉 `provisional`（holdout 未跑）、库兹涅茨 `unavailable`、康波 `provisional`（`evidence_c`）——**这是预期结果，不是缺陷**。

---

## 四 · V3：回测（分期，一次性 holdout）

| 项 | 做法 |
|---|---|
| 伪 vintage | 每个参考月截面重跑 E1–E7；只用 ≤t 数据 |
| `in_sample 2000-01:2014-12` | 定参（level/阈值/guard 只在 V1 用过；本段只做门槛校验与报告） |
| `holdout 2015-01:2026-06` | **只评估一次**，写结论后不再调参；任何调参 → 升 `params_version` + 重跑 + 用户签署 |
| 指标 | `turn_recall / confirm_lag_months(上界) / coverage_w / coverage_p / flip_ratio / monotonic_p(NASDAQCOM, block=6, FDR)` |
| 外部标签 | 基钦+朱格拉用 `params.backtest.labels.nber[]`；`label_source ∈ {nber,self}`；`self` 层禁 `confirmed` |
| 产物 | `40-周期神经网络系统/docs/BACKTEST-62-cycle-realtime-v0.1.{json,md}`；`backtest.status ∈ {passed,failed,untested}` 单源 |

出口：S-AC10 全绿；报告单列 `known_bias="no_true_vintage"` 与「oracle 同源」的自参照披露（§5.3）。

---

## 五 · V4：forecast v1.1（仅加性 + 元数据同改）

| 改动 | 文件 | 断言 |
|---|---|---|
| 读 `cycle_realtime.json#layers.<l>.turn_window`，组装 `from/to` | `40/scripts/cycle_forecast.py` | 锚恒为 `phase_since`；`source_kind=realtime_vintage` |
| 新增 `windows[].source_kind/anchor/w25/w50/w75/dist_raw` | 同上 + `62/schemas/cycle_forecast.v1.schema.json`（可选字段） | schema 加性、旧字段不动 |
| `basis/citation/note` 随来源分支改写 | 同上 | `realtime_vintage` 用 `compose_window.v1` 引用；`legacy_projection` 保留原 `theory_contract` 引用（N9） |
| 回退 | 同上 | 无 realtime 产物或该层物料不可用 → 旧投影 + `source_kind=legacy_projection` |

出口：`test_cycle_forecast.py` 增 v1.1 用例；E-AC1–17 全绿；前端 `cycle-window.ts` 零改动（E-AC15）。

---

## 六 · V5：调度

| 文件 | 内容 |
|---|---|
| `deploy/systemd/dreambuddy-cycle-realtime.service` | `Type=oneshot`、`User=luke`、`WorkingDirectory=/home/luke/dreambuddy/40-周期神经网络系统`、`ExecStart=... cycle_realtime.py --mode live --if-new-data --write`、日志 `logs/datacenter/cycle-realtime.log` |
| `deploy/systemd/dreambuddy-cycle-realtime.timer` | `OnCalendar=*-*-* 07:35:00`、`Persistent=true` |

出口：S-AC12（同输入不写盘、改 1 个历史值必重写）；`systemctl start` 一次成功、连续两次第二次 exit 0；累计 cycle timer = 2（forecast 季度 + realtime 每日）。

---

## 七 · V6：前端（3.1）

| 文件 | 类型 | 要点 |
|---|---|---|
| `src/lib/cycle-data.ts` | 必改 | `CYCLE_ARTIFACT_FILES` 增 `cycle_realtime.json` |
| `src/app/api/cycle/realtime/route.ts` | 新增 | 只读白名单；`ok/not_ready/stale` 三态；无绝对路径 |
| `src/lib/cycle-realtime.ts` | 新增 | `pickRealtime()` 字段白名单；解析 `crosscheck.match`；**零算术** |
| `src/components/features/cycle/useRealtime.ts` | 新增 | react-query，`retry:false` |
| `src/components/features/cycle/CycleRealtime.tsx` | 新增 | M0：四层相位环 / state 徽标 / 强度条 / 敏感性三点 / crosscheck / backtest 徽标 / 免责块 |
| `src/components/features/cycle/CycleRealtime.test.tsx` | 新增 | 空态、降级、徽标、深链 |
| `src/components/features/cycle/CycleWorkspace.tsx` | 必改 | curves 页顶部渲染 `<CycleRealtime />`（M1 之前）；不新增 `CycleSub`；锚点 `#realtime`；M2 包 `<details>` |

口径：`TABS` 仍 6 项；M0 不渲染日期，只渲染 `window_ref` 徽标（日期由「引擎输出」按 forecast 渲染）；组件内禁止 `new Date(` 对窗口做算术。

出口：S-AC14；`tsc --noEmit`、组件测试全绿。

---

## 八 · V7：边界与交付

1. **红线 grep 测试**（S-AC15）：`23/11/6-TRADING/50` 引用 0；`42/43` 直读 0；禁词正则 0；`direction==null`、`counts_weight==false`；
2. **文档登记**：SPEC/PLAN/REVIEW3/三图/标定表/回测报告进 62 `INDEX`；
3. **三段式提交**：`git add` 精确文件 → `commit` → `push origin <branch>` → 云端 `sudo -n -u luke -H git -C /home/luke/dreambuddy pull --ff-only origin <branch>`；
4. **认知收尾**：`record` 写 Q6 supersedes（`cycle_state.json → cycle_realtime.json`）+ REVIEW3 结论；`verify` 仅在 V2/V3 测试真跑通后执行（禁止伪造 `tests_pass`）；
5. **验收包**：`dream-acceptance-verify` 五维（症状复测 / 日志证据 / 回归 / 影响面 / 边界）。

---

## 九 · 文件变更总表

| 文件 | 动作 | 阶段 |
|---|---|---|
| `62-周期理论研究/schemas/cycle_realtime.v1.schema.json` | 新增 | V1 |
| `62-周期理论研究/schemas/cycle_forecast.v1.schema.json` | 加性修改 | V4 |
| `40-周期神经网络系统/config/cycle_realtime_params.json` | 新增 | V1 |
| `40-周期神经网络系统/scripts/calibrate_weak_band.py` | 新增 | V1 |
| `40-周期神经网络系统/scripts/cycle_realtime_core.py` | 新增 | V1 |
| `40-周期神经网络系统/scripts/cycle_window_compose.py` | 新增 | V2 |
| `40-周期神经网络系统/scripts/cycle_realtime.py` | 新增 | V2 |
| `40-周期神经网络系统/cycle_realtime.json` | 新增（产物） | V2 |
| `40-周期神经网络系统/scripts/cycle_forecast.py` | 修改（v1.1） | V4 |
| `40-周期神经网络系统/docs/BACKTEST-62-cycle-realtime-v0.1.{json,md}` | 新增 | V3 |
| `62-周期理论研究/docs/CALIBRATION-62-cycle-realtime-v0.1.md` | 新增 | V1 |
| `40-周期神经网络系统/tests/test_cycle_{window_compose,realtime_*}.py` | 新增 ×6 | V1/V2 |
| `40-周期神经网络系统/tests/test_cycle_forecast.py` | 加性用例 | V4 |
| `deploy/systemd/dreambuddy-cycle-realtime.{service,timer}` | 新增 | V5 |
| `3.1-FRONTEND/src/lib/{cycle-data.ts,cycle-realtime.ts}` | 改 / 新增 | V6 |
| `3.1-FRONTEND/src/app/api/cycle/realtime/route.ts` | 新增 | V6 |
| `3.1-FRONTEND/src/components/features/cycle/{useRealtime.ts,CycleRealtime.tsx,CycleRealtime.test.tsx,CycleWorkspace.tsx}` | 新增 ×3 / 改 ×1 | V6 |
| `62-周期理论研究/SPEC-63-周期驱动配比-v0.1.md`（+三图） | 新增（**待用户签署后才实现**） | 边界外 |
| `p1b_theory_cycle.py`、`theory_cycle.json`、`asset_alloc.py`、`allocation_plan.json`、`macro_constraint`、`cycle-window.ts`、`TABS`、18 域采集 | **零改动** | — |

---

## 十 · S-AC → 测试映射

| AC | 测试文件 | 方式 |
|---|---|---|
| S-AC1 | `test_cycle_realtime_contract.py` | jsonschema 校验产物 |
| S-AC2/3 | 同上 | grep 禁词 + 全层字段断言 |
| S-AC4 | 同上 | `turn_window` 无 `from/to/date`；`anchor==phase_since` |
| S-AC5 | 同上 | 两次生成 diff 仅 `generated_at` |
| S-AC6 | `test_cycle_realtime_phase.py` | 由 params 计算 j/overlap/n；库兹涅茨 `unavailable` |
| S-AC7 | 同上 | 合成序列 → BB 拐点列表 ≤ `n−1−guard_obs` 且 guard 外 ≥1 |
| S-AC8 | 同上 | 常量偏置 → 不触发 `wavelet_conflict` |
| S-AC9 | `test_cycle_realtime_state.py` | 三跑写入 + `span>12` → `high` 且 `≤provisional` |
| S-AC10 | `40/tests/test_cycle_realtime_backtest.py` | 门槛与单源（V3） |
| S-AC11 | `test_cycle_realtime_contract.py` | roadmap 仅一条 `W-KITCHIN-DUR` |
| S-AC12 | 同上 | 指纹三元组两用例 |
| S-AC13 | 同上 | 生产 `threshold_calibrated=true`；fixture false |
| S-AC14 | `CycleRealtime.test.tsx` + `tsc` | 深链 / TABS / 无日期算术 |
| S-AC15 | `40/tests/test_cycle_realtime_redline.py` | 仓库 grep 计数 0 |
| S-AC16 | `test_cycle_window_compose.py` | 1e-9 复算 + 同模块 `is` 断言 |
| S-AC17 | `test_cycle_realtime_agreement.py` | `agreement.v1` 复算 1e-9 |
| S-AC18 | `test_cycle_realtime_normalize.py` | 六序列计数 + RSAFS 2026-11 + 守门 |
| S-AC19 | `test_cycle_realtime_state.py` | 配对闭集 / `guard_unit` / 分层位置 |
| S-AC20 | `test_cycle_realtime_phase.py` | 合成正弦 stable、随机游走 unstable |

---

## 十一 · 部署与回滚

| 项 | 做法 |
|---|---|
| 部署 | 云端 `systemctl daemon-reload` → `start` service 一次 → `enable --now` timer；前端按既有 build 流程 |
| 健康检查 | 产物 `generated_at` 当日、`threshold_calibrated=true`、四层 `state` 均非空；API 返回 200 且 `mode` 合法 |
| 回滚 | 关 timer → `git revert` 对应 commit → 云端 `pull --ff-only` → `daemon-reload`；产物回退到上一版 `cycle_realtime.json`（保留 `.bak`），前端白名单可先移除文件名即整块隐藏 |
| 数据 | 只读 DAL；不写 DAL、不建表；数据侧幽灵行治理另开工单（云端 `INSERT OR REPLACE` + 写前 `.backup`） |

---

## 十二 · 风险表

| # | 风险 | 触发信号 | 缓解 |
|---|---|---|---|
| K1 | 无真 vintage → 回测高估 | holdout 指标明显优于常识 | `known_bias` 上屏 + 保守门槛 + 外部标签 |
| K2 | 基钦三跑跨 50 月 | `span>12` | 三点并列 + 众数 + `≤provisional` |
| K3 | 库兹涅茨能量不足 | `amp_z<阈值` | `display_only`，不出相位/窗口 |
| K4 | Hilbert 末端失真 | 留一重估超限 | `phase_unstable` + `≤provisional` |
| K5 | MODWT 边界污染（`(2^j−1)(L−1)` 远大于 guard） | `boundary_affected=true` | 端点裁剪/`periodization` + 披露；**不得声称 guard 隔离了边界** |
| K6 | 与 p1b 双产物不一致 | `crosscheck.match=disagree_by_Nm` | 并列披露，不静默替换 |
| K7 | 朱格拉分析带 8–16y 宽于声明 7–11y | `analyzed_band_obs` | 强制披露 + `phase_confidence≤medium` |
| K8 | 上游改时间戳约定 | `normalize_suspect` | 守门告警 + 数据侧工单 |
| K9 | 长期 `provisional` | 无 `confirmed` | 可接受；解除条件写进 params，改动须版本化 + 用户签署 |
| K10 | 标定被"调阈值凑结论" | 阈值变动无哈希 | 哈希与 `params_version` 双锁；V3 报告单列实际 `amp_z` |

---

## 十三 · 新增/收口的 P1（REVIEW3 表四）落地位置

| 项 | 落点 |
|---|---|
| N4 `window_anchor` 一致性 | V2 产物 `crosscheck.window_anchor`；V4 比对 forecast `anchor` |
| N5 边界污染披露 | V2 产物 `boundary_affected`；K5 文案改正 |
| N7 码表双写 | V2 `state_reasons` 每码常量 + 单测 15 码 |
| N10 四层 crosscheck | V2 扩四层（允许 `unavailable`）；V6 并列展示 |
| N11 基钦 `shadow_record_only` | V2 `capability` + V6 徽标 |
| P1-6 `mean_cycle_years` 禁令 | V7 grep 测试新增一条 |
| P1-11 康波 θ / `pairs` | V1 params 冻结（2.2 已给结构） |
| P1-12 认知 supersedes | V7 收尾 `record` |
| P2-1/2/4/5 | V3 报告给双口径实测差；V2 补 `mode` 映射函数；API `stale` 用 `data_lag_months+2` |

---

## 十四 · 变更记录

| 版本 | 日期 | 内容 |
|---|---|---|
| v0.1 | 2026-12-21 | 首版：V1–V7 七阶段、文件变更总表、S-AC 映射、部署回滚、风险表、REVIEW3 P1 收口 |
