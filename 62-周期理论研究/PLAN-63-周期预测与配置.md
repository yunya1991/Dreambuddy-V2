# PLAN：周期预测与配置（Cycle Predict & Allocation）

> 依据：[SPEC-63 v0.3](../SPEC-63-周期预测与配置-v0.1.md) + [REVIEW-63](./REVIEW-63-周期预测与配置-v0.1.md)（P0×6 / P1×5 / P2×3 全修，CONDITIONAL PASS）+ [RESEARCH-64c](./RESEARCH-64c-analog-ensemble成熟做法-v0.1.md)
> 日期：2026-12-21　**定义**：62　**实现**：40　**展示**：3.1　**调度**：deploy/systemd
> 顺序固定：**V1 → V2 → V3 → V4 → V5 → V6**；V2 未落 `phase_path` 不得开 V3（否则 episode 无源）。
> 与 [PLAN-64](./PLAN-64-多维评分与案例类比推演.md) 的并行关系见 §十一。

---

## 〇 · 全局铁律

| # | 铁律 | 校验 |
|---|---|---|
| R1 | 日期**唯一出口** `cycle_forecast.windows[]`；`cycle_predict.json` 内零日历串 | P-AC15 / F1 |
| R2 | 只出相对 SAA 的 `pp` 偏离与档位，禁止绝对仓位/买卖动作/目标价 | P-AC9 / 禁词正则 |
| R3 | `allocation_plan.json` / `asset_alloc.py` **零改动** | 哈希比对 P-AC8 |
| R4 | `tilt = Σ_g w_eff_g × (delta_tgt,g − delta_cur,g)`，组间**不加权** | P-AC18/21 |
| R5 | tilt 只用 `counts_weight=true` 的 10 行；`excluded_rows` 恰为 4 条 `kondratieff.*` | P-AC17 |
| R6 | `applied` 恒 `false` | P-AC8 |
| R7 | episode 只来自 `cycle_realtime.json#layers.kitchin.phase_path[]`，**禁止**在 predict 内重算拐点 | P-AC20 |
| R8 | `n < 15` 禁用「概率 / 置信度 / 胜率」三词 | P-AC22 |
| R9 | 代码同步三段式：本地 → GitHub → 云端 `pull --ff-only`；**禁止** rsync 直传代码 | §十 |
| R10 | 生产数据写入只在云端 `sudo -u luke`，写前 `sqlite3 .backup` | §十 |

---

## 一 · 阶段总览

| 阶段 | 目标 | 产物 | 出口判据 |
|---|---|---|---|
| **V1** | 统计核心（纯函数，无 IO） | `cycle_predict_core.py` + 单测 | KM/Beta/BH/转移矩阵 4 组单测全绿 |
| **V2** | 段落历史落盘（**加性**，先决条件） | `cycle_realtime.json#layers.kitchin.phase_path[]` | `phase_path` ≥ 2 段、末段 `closed=false`；现有 `test_cycle_realtime*` 全绿 |
| **V3** | 预测主引擎 | `cycle_predict.py` + `cycle_predict.json` + schema | P-AC1–8/17/18/20/21 全绿 |
| **V4** | 日期出口（forecast v1.2 加性） | `cycle_forecast.json#windows[]` 六字段 | P-AC11/15/16 |
| **V5** | 回测与 tier 回写 | `BACKTEST-63-*.{json,md}` | P-AC5/6/10 |
| **V6** | 前端首屏三段 + 红线 + 提交 | curves 页 `#realtime` | P-AC12/13/14/22 + `tsc` |

---

## 二 · V1 — 统计核心

### 2.1 文件清单

| 任务 | 文件 | 说明 |
|---|---|---|
| V1-T1 | `40-周期神经网络系统/scripts/cycle_predict_core.py`（新建） | 纯函数，无 IO、无 DB、无网络；`numpy` 允许，`scipy` 仅在 Beta 分位时用（若未安装则用解析近似并 `warnings+=beta_approx`） |
| V1-T2 | `40-周期神经网络系统/tests/test_cycle_predict_core.py`（新建） | 固定小样本，不读 DAL |
| V1-T3 | `40-周期神经网络系统/config/cycle_predict_params.json`（新建） | 见 2.3 |
| V1-T4 | `62-周期理论研究/schemas/cycle_predict.v1.schema.json`（新建） | 见 V3 |

### 2.2 函数契约

```python
def km_fit(durations: list[int], censored: list[bool]) -> dict
    """Kaplan–Meier。返回 {'times': [...], 'surv': [...], 'n_at_risk': [...]}。
    硬约束：输入只含 in_sample 内「已结束」段 + 右删失段；当前未结束段不得传入。"""

def km_conditional(km: dict, e: int) -> dict
    """S(t|e)=S(t)/S(e)，t≥e。返回 {'p25','p50','p75','p05','p95'}（单位：月，相对 e 的残差）。"""

def p_turn_by_quarter(km: dict, e: int, n_quarters: int = 12) -> list[dict]
    """p_turn(q) = S(e_q−1|e) − S(e_q|e)；cum 单调不减（断言）。"""

def beta_posterior(k: int, n: int, ci: float = 0.8) -> dict
    """Beta(1+k, 1+n−k) 后验均值 + 分位。n<15 时返回 wording_guard='share'。"""

def benjamini_hochberg(pvals: list[float], q: float = 0.10) -> list[float]

def transition_matrix(paths: list[list[str]], states: list[str], alpha: float = 0.5) -> dict
    """拉普拉斯平滑 α=0.5。返回 {'matrix': 4x4, 'row_sums': [...], 'off_sequence_rate': float}。
    off_sequence_rate = 非「固定循环」跳相占总跳相的比例（§四 U1 的实测答案）。"""
```

### 2.3 `cycle_predict_params.json`（首版）

```json
{
  "params_version": "cycle_predict_params.v1",
  "samples": { "in_sample": ["2000-01", "2014-12"], "holdout": ["2015-01", "2026-06"] },
  "episode": {
    "kitchin": { "min_phase_months": 6, "confirm_n": 2 },
    "juglar":  { "min_phase_months": 18, "min_sep_months": 15, "max_cycles_K": 5 }
  },
  "bbq": { "min_phase_length": 6, "min_cycle_length": 15, "max_cycles_K": 5,
           "note": "月度口径；禁止沿用季度 min_phase=2/min_cycle=5" },
  "direction": { "h_grid": [3, 6, 12], "tier_rules": { "validated": { "n_min": 6, "years_min": 25 },
                                                      "experimental": { "n_min": 3, "years_min": 10 } } },
  "tilt": { "w_eff_floor": 0.20, "grade_pp": 1.0, "max_single_pp": 3.0,
            "max_turnover_pp": 10.0, "cash_floor_pp": 8.0, "budget_neutral": "absolute_pp" },
  "asset_proxy_map": {
    "US_EQ": "NASDAQCOM", "COMM": "DCOILWTICO", "GOLD": "GC=F",
    "CRYPTO": "BTC-USD", "BOND": null, "CN_EQ": null, "US_SEC": null, "CASH": null
  },
  "asset_proxy_map_signed_by": "62",
  "disagreement_threshold_ratio": 0.5
}
```

### 2.4 出口判据

- `pytest tests/test_cycle_predict_core.py -q` 全绿（≥12 例）；
- `km_conditional` 在 `e > max(times)` 时返回 `None` 并置 `warnings+=beyond_support`（不得外推）；
- `p_turn_by_quarter` 的 cum 单调性单测；
- `transition_matrix` 行和为 1（容差 1e-9）；`off_sequence_rate ∈ [0,1]`。

---

## 三 · V2 — 段落历史落盘（**先决条件**）

### 3.1 为什么必须先做

实测（2026-12-21）：`quadrant_path()` 在 `scripts/cycle_realtime.py:302` 已返回 `switches: list[(idx, phase)]`，但 `kitchin_phase()`（同文件 333–348 行）用 `path, since_idx, _` **丢弃了 switches**；产物 `cycle_realtime.json#layers.kitchin` 只有 `phase / phase_since / sensitivity / span`。**没有任何历史段落 → KM 无法估**。

### 3.2 变更（严格加性）

| 文件 | 变更 |
|---|---|
| `scripts/cycle_realtime.py` | `kitchin_phase()` 保留 `switches` 并按 B 跑（`momentum3_annualized`）转 `phase_path`；`evaluate_wave_layer()` 在 `name=="kitchin"` 时写入 `layer["phase_path"]` |
| `cycle_realtime.json` | 新增 `layers.kitchin.phase_path[]`，每行 `{phase, from_month, to_month, months, confirmed, closed}` |
| `tests/test_cycle_realtime.py`（既有） | 追加断言，不改既有断言 |

### 3.3 转段规则

```
对 B 跑的 labels + switches：
  段起点 = 首个非 None label 的月份 / 每次 switch 的月份
  段终点 = 下一段起点 − 1 月；最后一段 to_month=null、closed=false
  months = 终点 − 起点 + 1
  confirmed = 段长 ≥ min_phase_months（6）
  短于 6 月的段不删除，但标注 confirmed=false（消费方按参数过滤）
```

### 3.4 出口判据

- `phase_path` ≥ 2 段，末段 `closed=false` 且 `from_month == phase_since`；
- 既有 `tests/test_cycle_realtime.py`、`tests/test_cycle_realtime_params.py` 全绿；
- `cycle_realtime.json` 的 schema 校验（若存在）通过；禁词正则 0 命中。

---

## 四 · 未决问题裁决（SPEC 十 U1–U5，**进 V3 前必须固定**）

| # | 问题 | 裁决 | 依据 |
|---|---|---|---|
| **U1** | 基钦是否恒为固定循环、有无跳相 | **允许跳相**。`QUADRANT[(sign(inv), sign(sal))]` 是纯符号映射，`inv` 与 `sal` 同月翻转即可 `active_restock → active_destock`。**转移矩阵必须建 4×4 全矩阵**，`next_phase = argmax P(from, ·)`；同时报 `off_sequence_rate`（非顺序跳相占比）。SPEC §3.5 的「单一下一相位」按此修正 | `cycle_realtime.py:49-55, 302-330` |
| **U2** | 资产类 ↔ 代理序列映射谁签署 | **62 域签署**，落 `cycle_predict_params.json#asset_proxy_map` + `signed_by`；变更须升 `params_version` 并重跑 holdout | 本 PLAN §2.3 |
| **U3** | tilt 上位消费者 | **不接 14-V15 / 23-四层闭环**。只作 62 内部建议产物 + 前端展示，`applied=false` 恒真；接入须另开 SPEC | SPEC §6.1 |
| **U4** | 前端显示绝对比例还是相对倾斜 | **相对 SAA 的 pp 偏离 + 档位**（用户 2026-12-21 裁决「保持相对倾斜」） | SPEC §一 |
| **U5** | forecast 组装日期时 anchor 取谁 | **`phase_since`**（与 SPEC §4.2 一致）。`as_of` 只用于判定 `pending_confirmation`，**不得**作 anchor，否则每次重跑 `point_est` 都会漂移 | SPEC §4.2 |

---

## 五 · V3 — 预测主引擎

### 5.1 文件清单

| 任务 | 文件 | 说明 |
|---|---|---|
| V3-T1 | `40-周期神经网络系统/scripts/cycle_predict.py`（新建） | 单文件入口；只 import 同域 `cycle_predict_core`；**禁止** `sys.path.insert`、禁止跨域 import |
| V3-T2 | `40-周期神经网络系统/tests/test_cycle_predict.py`（新建） | 固定 fixture（假 realtime/allocation），不读真实产物 |
| V3-T3 | `62-周期理论研究/schemas/cycle_predict.v1.schema.json`（新建） | `F1–F8` 全部落为 schema 约束 |
| V3-T4 | `40-周期神经网络系统/cycle_predict.json`（生成并提交当期快照） | 原子写（tmp + `os.replace`） |

### 5.2 流水线（7 步，顺序不可换）

1. **读入**（只读）：`cycle_realtime.json#layers.*`（含 `phase_path`）、`allocation_plan.json#matrix.rows/target/constraints`、`theory_cycle.json#cycles.*.projection`。
2. **episode 提取**：kitchin 读 `phase_path`（按 `min_phase_months=6` 过滤 `confirmed`）；juglar 读 `theory_cycle` 的 `turning_point` 序列 + BBQ（`min_sep=15`）。**禁止**第三种拐点检测（P-AC20 grep 断言）。
3. **KM**：只把 in_sample（`2000-01..2014-12`）内已结束段喂 `km_fit`；当前段只作查询点 `e=elapsed_months`。
4. **季度表**：`p_turn_by_quarter(km, e, 12)` → `quarter_offset`；`p_turn_in_12m` 同源派生（P-AC19 差值 ≤0.02）。
5. **资产视图**：按 `asset_proxy_map` 取序列；无代理 → `direction=null, tier=insufficient`；有代理按 §3.4 出 `p_up/ci80/n`，`n < 15` 打 `wording_guard="share"`。
6. **切换节点**：4×4 转移矩阵（α=0.5）→ `p_transition=argmax`；`post_switch` 用该 `to_phase` 历史 H 月统计；`historically_favored/hurt` 只列名。
7. **配置倾斜**：三组展开（merrill/juglar/kitchin），`w_eff_g` 分别取象限转移概率 / KM 概率 / KM 概率；`driver[]` 逐组列出；`excluded_rows` 固定 4 条 `kondratieff.*`；`applied=false`。

### 5.3 CLI

```bash
python3 40-周期神经网络系统/scripts/cycle_predict.py --dry-run          # 默认，只打印摘要
python3 40-周期神经网络系统/scripts/cycle_predict.py --write            # 原子写 cycle_predict.json
python3 40-周期神经网络系统/scripts/cycle_predict.py --as-of 2026-12 --now 2026-12
```

### 5.4 出口判据

- P-AC1–8、P-AC17、P-AC18、P-AC20、P-AC21 全绿；
- `pytest 40-周期神经网络系统/tests/test_cycle_predict.py -q` 全绿；
- `cycle_predict.json` 内**零** `YYYY-MM`/`YYYY-Qn` 日历串（除 `phase_since` / `as_of_month`）；
- 禁词正则 0 命中。

---

## 六 · V4 — 日期出口（forecast v1.2 加性）

| 任务 | 文件 | 变更 |
|---|---|---|
| V4-T1 | `scripts/cycle_forecast.py` | `build_windows()` 增加「若 `cycle_predict.json` 存在且该层非 `insufficient`」分支，组装六字段 |
| V4-T2 | `tests/test_cycle_forecast.py`（既有） | 追加 3 例：正常组装 / 越界夹值 / 缺 predict 文件退回 v1.1 |
| V4-T3 | `cycle_forecast.json` | 生成新快照；`windows[].schema_version` 升 `1.2` |

**组装规则（照 SPEC §4.2 实现，不得自由发挥）**

```
point_est = phase_since + residual_months.p50
ci50/ci90 = phase_since + [p25,p75] / [p05,p95]
全部夹在 [from, to] 内；越界 → 夹值 + prediction_status="consistency_violation" + tier 降一级
point_est < as_of → prediction_status="pending_confirmation"（前端不显示日期）
```

**出口判据**：P-AC11/15/16；旧字段（`from/to/duration_window`）逐字节不变（diff 断言）。

---

## 七 · V5 — 回测与 tier 回写

```
1. in_sample 估参（KM/Beta/转移矩阵），冻结 params + run_hash
2. holdout 2015-01..2026-06 逐月滚动：每月只用 ≤t 数据重估（禁止全样本一次拟合）
3. 评分 → BACKTEST-63-cycle-predict-{in_sample,holdout}.{json,md}
4. tier 写回 cycle_predict.json#validation.tier_by_layer
```

| 指标 | validated | experimental |
|---|---|---|
| `coverage_50` | 0.40–0.60 | 0.30–0.70 |
| `coverage_90` | 0.80–0.97 | 0.70–0.99 |
| `brier_skill` | ≥0.05 | ≥0 |
| `direction_skill` | ≥0.05 且 `q<0.10` | ≥0 |
| `tilt_ir` | ≥0.30 | ≥0 |

**出口判据**：P-AC5/6/10；同 `params_version` 重跑 no-op。

### V5 执行结果（2026-12-21，已跑）

产物 `40/docs/BACKTEST-63-cycle-predict-holdout.{json,md}`，提交 `dcaea14838`。

| 指标 | holdout 实测 | validated | experimental | 判定 |
|---|---|---|---|---|
| `coverage_50` | **0.455**（112 观测 / 6 episode） | 0.40–0.60 | 0.30–0.70 | 达 validated 带 |
| `coverage_90` | **0.714** | 0.80–0.97 | 0.70–0.99 | 仅 experimental |
| `mae_months` | **12.27 月** | — | — | — |
| `brier_skill` | **−0.586** | ≥0.05 | ≥0 | **不达** |

→ `tier_by_layer.kitchin = insufficient`（`tier_reason = brier_skill_negative`），数字仍展示并强制标注（依据用户决策 P3）。

**读法**：区间能说「大概什么时候转」（50% 带校准良好），但 12 月转折**占比**劣于无条件基率——`probability.quarter_offset` 表不可当作「未来 12 月会不会转」的预测用。
**口径偏离**：`disagreement_high` 只把 validated 压到 experimental（下限），不删数字；`insufficient` 仅保留给「样本不足 / 超 KM 支撑」。见 SPEC-63 v0.4 修正 §4。

---

## 八 · V6 — 前端首屏三段

| 模块 | 内容 | 数据源 |
|---|---|---|
| A1 四周期位置带 | 四层相位 + 已持续月数 + tier 徽标 | `cycle_realtime.json#layers` |
| A2 预测时间轴 | 点日期（夹在窗口内）+ ci50/ci90 带 + 季度热力表 | `cycle_forecast.json#windows` |
| A3 配置倾斜条 | 池标签 + `action/grade/pp_range` + `driver[]` 三组贡献 + `applied=false` 声明 | `cycle_predict.json#allocation_tilt` |
| 折叠区「审计」 | M0-1…M0-9、回测指标、去重审计、免责 | 全透传 |

**出口判据**：P-AC12（首屏无明细）、P-AC13（零重算：源码 grep 无日期加减/比例乘法）、P-AC14（每个数字带 tier 徽标）、P-AC22（措辞）、`tsc --noEmit` 通过。

---

## 九 · 文件变更总表

| 类型 | 路径 | 动作 |
|---|---|---|
| 新建 | `40/scripts/cycle_predict_core.py` | V1 |
| 新建 | `40/scripts/cycle_predict.py` | V3 |
| 新建 | `40/config/cycle_predict_params.json` | V1 |
| 新建 | `62/schemas/cycle_predict.v1.schema.json` | V3 |
| 新建 | `40/tests/test_cycle_predict_core.py`、`test_cycle_predict.py` | V1/V3 |
| 修改 | `40/scripts/cycle_realtime.py`（`phase_path`，加性） | V2 |
| 修改 | `40/scripts/cycle_forecast.py`（v1.2 六字段，加性） | V4 |
| 修改 | `40/tests/test_cycle_realtime.py`、`test_cycle_forecast.py`（追加断言） | V2/V4 |
| 生成 | `40/cycle_predict.json`、`40/cycle_forecast.json`（新快照） | V3/V4 |
| 新建 | `40/docs/BACKTEST-63-*` | V5 |
| 新建 | `deploy/systemd/dreambuddy-cycle-predict.{service,timer}` | V6 |
| 不动 | `40/scripts/asset_alloc.py`、`40/allocation_plan.json` | 哈希证明 |

---

## 十 · 部署与回滚

```
本地：git add 精确文件 → commit → push origin <branch>
云端：sudo -n -u luke -H git -C /home/luke/dreambuddy pull --ff-only origin <branch>
      sudo -n -u luke -H systemctl restart dreambuddy-cycle-predict.timer
```

- **禁**：rsync/scp 直传代码；（数据镜像除外）
- **回滚**：`git revert <sha>` → 云端 `pull --ff-only` → 重启 timer；`cycle_predict.json` 保留上一版快照（原子写前先 `cp` 到 `snapshots/predict/`）
- **写盘前置**：任何涉及 DB 写入的动作（本 PLAN 无）必须先 `sqlite3 .backup`

---

## 十一 · 与 SPEC-62 / PLAN-64 的顺序

```
V1 统计核心        ──┐
V2 phase_path 落盘 ──┼─▶ V3 主引擎 ─▶ V4 日期出口 ─▶ V5 回测 ─▶ V6 前端
                     │
PLAN-64 V0 数据扩展 ─┤（并行：只动 18/19，不碰 40/62）
PLAN-64 V1 评分核心 ─┘

PLAN-64 V2 案例类比 ──▶ 需要 V3 的 grade_phase 才能做 grade_final 合成（PLAN-64 §6.3）
```

**硬依赖**：`PLAN-64 V4 合成` 必须在 `V3` 之后；`V6 前端 A3` 建议等 `PLAN-64 V6` 一起上，否则倾斜条只有 `grade_phase` 单源。

---

## 十二 · 风险

| # | 风险 | 影响 | 缓解 |
|---|---|---|---|
| R1 | 基钦 episode 只有 5–7 段（in_sample 20 年） | KM 置信带宽、tier 永远 `experimental` | 接受；`n_episodes<4` → `insufficient` 不出数字 |
| R2 | `phase_path` 依赖 B 跑口径，三跑可能分歧 | `phase_since` 与 `phase_path` 末段起点不一致 | 断言 `phase_path[-1].from_month == phase_since`；不一致则 `warnings+=path_anchor_mismatch` |
| R3 | 允许跳相导致转移矩阵稀疏 | `p_transition` 不稳 | α=0.5 平滑 + 报 `off_sequence_rate` 与 `n_at_risk` |
| R4 | 三组 tilt 叠加超约束 | `|tilt|>3pp` 或换手>10pp | 逐类钳制后再总量缩放；`clamped[]` 披露 |
| R5 | forecast 夹值导致 `point_est` 恒等于窗口边界 | 伪精确 | 夹值时 `prediction_status="consistency_violation"` + tier 降级，前端显示「窗口边界」 |
| R6 | 前端把 `ci80` 读成置信区间 | 误导 | P-AC22 正则 + 文案固定为「案例占比（n=…）」 |

---

## 十三 · 验收映射

| 阶段 | 覆盖的 P-AC |
|---|---|
| V1 | （核心单测） |
| V2 | P-AC2、P-AC20 |
| V3 | P-AC1–8、P-AC17、P-AC18、P-AC21 |
| V4 | P-AC11、P-AC15、P-AC16 |
| V5 | P-AC5、P-AC6、P-AC10 |
| V6 | P-AC9、P-AC12、P-AC13、P-AC14、P-AC19、P-AC22 |
