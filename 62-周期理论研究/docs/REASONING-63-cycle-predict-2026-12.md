# 推理输出 — 周期引擎 2026-12 实跑（cycle_predict.v1）

> 生成时间：2026-12-21　引擎：`40-周期神经网络系统/scripts/cycle_predict.py` + `cycle_predict_core.py`
> 输入：`cycle_realtime.json`（as_of 2026-12）、`allocation_plan.json`（2026-Q4）、DAL 只读快照
> 产物：`40-周期神经网络系统/cycle_predict.json`　状态：**degraded**（`km_beyond_support`）
> 本文是**推理链的实跑结果**，不是研报；所有数字都可由文末命令复现。

---

## 〇 · 四句话结论

1. **相位**：基钦处于 `active_restock`（主动补库），起点 2024-05，已 **31 个月**；引擎状态 `provisional`。
2. **转折**：KM 条件生存**给不出剩余月数**——当前段 31 个月已超过 in_sample（2000-01..2014-12）**10 个已确认段的最长值 21 个月**。这不是「预测失败」，而是一个可证伪的事实：**本轮补库已经比历史上任何一轮都长**。
3. **下一相位**：转移矩阵（4×4，α=0.5，50 次跳相）给出 `active_restock → passive_restock`，但 **`.off_sequence_rate = 0.60`**——60% 的历史跳相不走「主动补库→被动补库」的固定顺序，所以这条转移只是众数，不是规则。
4. **资产**：同相位（`active_restock`）历史 10 个 episode 的 6 个月后续表现——WTI **+9.1%**（案例占比 83%）、纳斯达克 **+4.9%**（75%）；若相位翻到 `passive_restock`，SAA 的条件差异是 **CASH +2pp / BOND +2pp / GOLD +1pp vs CRYPTO −3pp / US_SEC −3pp / US_EQ −2pp**。

---

## 一 · 推理链（7 步，每步都可复核）

### 步骤 1：相位与段落来源

不重算拐点，直接读 `cycle_realtime.json#layers.kitchin.phase_path[]`（本次新增的加性字段，51 段）：

| 项 | 值 |
|---|---|
| 全部段落 | 51 |
| 已确认且已结束 | 28 |
| 落在 in_sample 内 | **10** |
| 当前段 | `active_restock` 2024-05 → 未结束，30 个月（按 grid 末端计） |

> 这一步是本次实跑**逼出来**的地基修正：`quadrant_path()` 早就在代码里返回 `switches`，但调用方用 `path, since_idx, _` 把它丢了，产物里没有任何段落历史 → KM 无源。已改为落盘 `phase_path[]`（`cycle_realtime.py`）。

### 步骤 2：KM 估计与查询点

```
durations（in_sample 已确认段，单位月）=[7, 19, 11, 14, 8, 6, 6, 21, 8, 18]
查询点 e = elapsed_months = 31
support_max = max(durations) = 21
```

`e = 31 > 21` → **超出支撑**。引擎按铁律返回 `residual_months = null` 并置 `beyond_support`，**不做线性外推**。

> 为什么这条铁律重要：如果这里强行外推（比如按 21 月的形状拉到 31 月），得到的「还剩 8 个月」纯粹是函数形状的产物，没有任何样本支撑。宁可说「不知道」。

### 步骤 3：可用的替代口径（来自既有产物，非本引擎自算）

`cycle_realtime.json#layers.kitchin.turn_window.composed`：

| 分位 | 残余月数 | 换算月份 |
|---|---|---|
| w25 | 51 | 2028-08 |
| w50 | 55 | 2028-12 |
| w75 | 72 | 2030-05 |

> 这是圆周残余 + 历史周期长度的合成窗口，**不是** KM 的结果，二者口径必须在界面上分开标注。注意它比 KM 的支撑区间（≤21 月）宽得多——两个方法在这里是**冲突**的，冲突本身就该披露，而不是挑一个好看的说。

### 步骤 4：转移矩阵（回答「四象限是否固定循环」）

```
states = [active_restock, passive_restock, passive_destock, active_destock]
n_transitions = 50
off_sequence_rate = 0.60      ← 60% 的跳相不走「+1 个相位」的固定顺序
argmax(active_restock, ·) → passive_restock
```

**结论**：`SPEC-63 §3.5` 原写「from_phase → to_phase」隐含单一下一相位，实测**必须**改成 4×4 全矩阵 + 报 `off_sequence_rate`。已在 SPEC v0.3 与 PLAN-63 §四 U1 固定。

### 步骤 5：同相位历史后续表现（等权池）

池 = in_sample 内 10 个 `active_restock` 段起点；收益 = 该月月末收盘 → +H 月月末的 log 收益。

| 资产 | 代理序列 | 覆盖 | H=6 中位 | 案例占比（n） | H=6 区间 p25–p75 | tier |
|---|---|---|---|---|---|---|
| US_EQ | NASDAQCOM | 55.8 年 | **+4.9%** | 75%（n=10） | 见产物 | experimental |
| COMM | DCOILWTICO | 40.9 年 | **+9.1%** | 83%（n=10） | 见产物 | experimental |
| GOLD | XAU(OKX) | ~3 年 | — | — | — | insufficient |
| CRYPTO / BOND / CN_EQ / US_SEC | 无代理 | 0 | — | — | — | insufficient |

**必须同时读的三条限定**（否则会误用）：

1. `n=10` → 措辞只能是「案例占比」，**不是概率**；
2. `similarity = phase_pool_only`：五维相似度与核加权（PLAN-64 V1/V2）尚未实现，本版是**同相位等权池**，不是「按本次强度加权」；
3. `tier=experimental`：holdout 未跑，`coverage/brier_skill` 全为 null。

### 步骤 6：配置倾斜（本版**不出档位**）

`w_eff` 依赖 `p_turn_in_12m`，而它依赖 KM → KM 超支撑 → `w_eff = null` → 按铁律**全部 `maintain`、`grade=0`**。

所以本版只给**条件视图**（若相位真的翻到 `passive_restock`，SAA 行差是多少）：

| 资产 | 条件差异（pp，`delta_tgt − delta_cur`） |
|---|---|
| CASH | **+2** |
| BOND | **+2** |
| GOLD | **+1** |
| CN_EQ | −1 |
| US_EQ | **−2** |
| COMM | −2 |
| CRYPTO | **−3** |
| US_SEC | **−3** |

`excluded_rows = [kondratieff.prosperity, recession, depression, recovery]`（4 条 C 级证据行，`counts_weight=false`）。
`applied = false`；`allocation_plan.json` 与 `asset_alloc.py` 零改动。

> 这正是「不发明系数」的体现：没有转移概率时，我们**不给**「乘以 0.3 得到 0.9pp」这种数，只把条件差异摊开给人看。

### 步骤 7：与外部推演的口径对照

| 项 | 本引擎实测 | 外部「2027H1 主升浪」推演 | 处置 |
|---|---|---|---|
| 基钦相位 | `active_restock` since 2024-05，已 31 月 | 2027H1 才进主动补库 | **以引擎为准**（用户 2026-12-21 裁决） |
| 下一转折 | composed 窗口 2028-08 ~ 2030-05；KM 超支撑 | 2027H2 被动补库 | 二者都保留，标注口径 |
| 定性含义 | 外部推演的「2027 主升浪」≈ 引擎 2024-05 起这一段，整体后移约 2 年 | — | 前端必须标「相位口径：引擎实测」 |

---

## 二 · 本版明确**不**出的东西

| 不出 | 原因 |
|---|---|
| 点日期 / 置信带 | KM 超支撑；日期唯一出口在 `cycle_forecast`（本版未接） |
| 分季度转折概率表 | 同上（`quarter_offset = []`） |
| 倾斜档位 ±1/±2 | `w_eff=null` |
| 朱格拉 / 库兹涅茨 / 康波预测 | 无 episode 序列；康波恒 C 级、`forbidden: modulator` |
| 绝对仓位 / 买卖动作 / 目标价 | 永久禁止 |

---

## 三 · 这一跑暴露的 3 个真问题（已回写方案）

| # | 问题 | 已落处置 |
|---|---|---|
| 1 | `quadrant_path` 的 `switches` 从未落盘，KM 无源 | 新增 `phase_path[]`（V2，已实现）；SPEC-63 §3.1 + P-AC20 |
| 2 | 四象限**不按固定顺序跳相**（`off_sequence_rate=0.60`） | SPEC-63 §3.5 改 4×4 全矩阵；PLAN-63 U1 裁决 |
| 3 | 所有 `active_restock` 段最长只有 21 月，当前段已 31 月 | 保留 `beyond_support`，**不外推**；改用 composed 窗口并披露冲突 |

---

## 四 · 复现命令

```bash
cd 40-周期神经网络系统
python3 scripts/cycle_realtime.py --write          # 生成 phase_path[]
python3 scripts/cycle_predict.py --dry-run         # 只打印摘要
python3 scripts/cycle_predict.py --write           # 写 cycle_predict.json
python3 -m pytest tests/test_cycle_predict_core.py -q
```

**免责**：本文所有比例为历史案例占比与相对 SAA 的条件差异，非交易指令；`tier=experimental` 表示未通过 holdout 门槛；`insufficient` 不出数字；不构成投资建议。
