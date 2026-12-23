# DIFF-29-R1 基线快照 vs HEAD（只读调查，v0.1）

- 调查时间：2026-12-23
- 调查性质：**只读**。未改任何 `.py`、未改样本、未新增 `sys.path.insert`；为取证在 `/tmp` 跑过一次现有只读 harness（输出 `/tmp/r1_probe_1400d_head.json`，仓库内无写盘）。
- 目的：判定「R1 公布 4 窗指标」与「当前 HEAD 实测」的差异来自**样本快照**还是**代码口径**。
- 关联：`docs/SPEC-29-三环训练与四维辅证契约-v0.1.md` §6.1

## 0. 关键证据文件（均实读）

| 用途 | 路径 |
|---|---|
| 公布值产物（候选卡） | `59-通用组件管理/components/qwen-train-loop/runtime/candidates/p03_mag_labels_20261223.json` |
| 公布值产物（原始 run） | `59-通用组件管理/components/qwen-train-loop/runtime/runs/p03_mag.json` |
| p03 补丁原文 | `59-通用组件管理/components/qwen-train-loop/runtime/candidates/p03_mag_labels_20261223.patch` |
| 当前 HEAD 基线 | `29-事件驱动策略系统/config/r1_baseline.json` |
| HEAD 复现 harness | `29-事件驱动策略系统/runtime/runs/r1_baseline_harness_20261223T125907Z.py` |
| 标签派生实现 | `29-事件驱动策略系统/event_driven/m1_model.py:771-796`（`label_mode=="mag"`）|
| p03 用的 4 窗评估器 | `29-事件驱动策略系统/scripts/qwen_eval_meta.py`（`evaluate()`，`--label-mode mag`）|

> 口径订正（本轮新增事实）：p03 的 4 窗**不是** `qwen_eval_4window.py` 跑出来的。候选卡 `artifacts.code` 写明是 `m1_model.py::_derive_labels/_percentile + scripts/qwen_eval_meta.py`；`qwen_eval_4window.py` 的 fractions/cutoff 逻辑与之等价（均为 `0.55/0.70/0.85/1.00` + `round(total*fraction)`），故不影响归因。

## 1. 对照表（公布 vs HEAD）

| 项 | 公布（p03_mag 候选） | 当前 HEAD 实测（`config/r1_baseline.json`） |
|---|---|---|
| 样本路径 | `ml_data/experiments/event_samples_1400d_ev_micro.jsonl` | `ml_data/event_samples_365d_ev_micro_structured_v2.jsonl` |
| 行数 | 22087 | 5007 |
| 事件数 | 3506 | 1262 |
| 时间跨度 | 2023-01-29T00:53 → 2026-11-26T14:30 | 2025-12-02T03:16 → 2026-11-30T13:35 |
| 4 窗 cutoff | 2025-05-12 / 2025-10-11 / 2026-04-15 / 2026-11-26 | 2026-05-20 / 2026-07-15 / 2026-09-13 / 2026-11-30 |
| n_test | 1901 / 2380 / 2794 / 3551 | 403 / 688 / 561 / 411 |
| test 正例率 | 34.67 / 23.49 / 28.81 / 26.33 % | 23.08 / 30.52 / 15.69 / 23.84 % |
| BSS | 19.5238 / 32.9446 / 13.8181 / 18.2399 % | 6.5467 / 9.9302 / −10.2531 / 11.4357 % |
| q_spearman | 1.0 / 1.0 / 0.9 / 1.0 | 0.6 / 0.2 / 0.9 / 0.8 |
| 校准器 | platt | isotonic（同 run 的 platt 交叉：13.118 / 2.2635 / −4.2493 / 9.7797 %） |
| 标签列 | `forward_return_24h` 取绝对值；`forward_abs_return_24h` **0 行** | 同左（该列同样 **0 行**） |
| 窗定义 | 前缀 55/70/85/100%，`cutoff_idx=round(total_events*fraction)`，embargo 5d | 完全相同 |
| 特征维度 | `FEATURE_NAMES` 41 列（含 `signal_dir`/`signal_strength`） | 41 列，逐名相同 |
| 代码 HEAD | `bc57688926c99089a89fc4b2badb2b44f973e53c`（沙箱 worktree） | `8cb1a69220eb05cf173978fd6828059529ece805` |

**决定性复算（本轮实跑，只读）**：用当前 HEAD 的 harness + **1400d 样本** + `calibrator=platt` 得 BSS
`19.5237 / 32.9449 / 13.8180 / 18.2401 %`、`q_spearman 1.0/1.0/0.9/1.0`、`n_test 1901/2380/2794/3551`、正例率 `34.67/23.49/28.81/26.33%`
——与 p03 公布值逐窗吻合到小数点后 4 位。同 run 换 `isotonic` 则降为 `16.6399 / 32.1540 / 4.8969 / 17.0594 %`。

## 2. 归因表

| # | 归因项 | 判定 | 证据 | 强弱 |
|---|---|---|---|---|
| ① | 样本快照不同（行数/时间跨度/事件集） | **成立，主因** | 22087 行 vs 5007 行、3506 事件 vs 1262、时间跨度 2023-01→2026-11 vs 2025-12→2026-12，cutoff 整年错位。同一 HEAD 代码、同一 platt：1400d→365d_v2 逐窗 BSS `19.52/32.94/13.82/18.24 → 13.118/2.2635/−4.2493/9.7797`（−6.4/−30.7/−18.1/−8.5 pp）；且 1400d + platt 精确复现公布值。365d_v2 的 1262 个事件中 876 个也在 1400d 内，差异主要是**训练历史长度 + test 段所处的市场区间**，不是事件全新 | **强** |
| ② | 标签列不同（`forward_abs_return_24h` 缺失） | **不成立（证伪）** | 三份样本逐行统计该列命中：1400d `0/22087`、365d_plain `0/5011`、365d_v2 `0/5007`，**没有任何样本有这一列**。p03 的 mag 派生本身就是 `|forward_return_24h| > p70(train)`（patch 第 94-119 行；HEAD `m1_model.py:771-796` 同）。SPEC §6.1 原「p03 补丁依赖该列」判断错误 | **强（反向证据）** |
| ③ | 4 窗切分定义不同 | **不成立** | 两侧 fractions `0.55/0.70/0.85/1.00`、`cutoff_idx=round(total_events*fraction)`、`embargo_days=5`、事件级 cutoff 全同。复算两侧 `n_test`（1901/2380/2794/3551 与 403/688/561/411）与阈值（`0.01586494/0.01585624/0.01586494/0.01513794` 与 `0.01551048/0.01485356/0.01497147/0.01511573`）逐窗对得上。唯一细节差异：harness 用「event 最小 ts」过滤行、`qwen_eval_meta` 用行 `ts`，实测 cutoff 与样本集合一致，未影响数字 | **弱** |
| ④ | 校准器不同（platt vs isotonic） | **成立，次要** | 同 1400d：platt `19.52/32.94/13.82/18.24` vs isotonic `16.64/32.15/4.90/17.06`（W3 +8.9pp）；同 365d_v2：platt `13.12/2.26/−4.25/9.78` vs isotonic `6.55/9.93/−10.25/11.44`（W1 +6.6pp、W2 −7.7pp）。方向逐窗不定，量级明显小于样本快照 | **中** |
| ⑤ | 特征/超参不同 | **不成立（无证据）** | 两侧 `FEATURE_NAMES` 均 41 列且含 p03 新增的 `signal_dir`/`signal_strength`（HEAD 已应用补丁）；p03 `fingerprint.feature_count=41` 一致。`evidence_features` 15 键 / `micro_features` 9 键在两份样本覆盖率均 100%。超参：p03 产物只记 fingerprint、**未记录超参快照**，无法比对——此项标注「未找到」，不做成立判定 | **弱** |

## 3. 一句话结论

差异不是「代码口径变了」也不是「缺 `forward_abs_return_24h` 列」，而是**样本快照**（1400d → 365d structured_v2，体积 1/4、时间窗前移一年）为主因，**校准器**（platt → isotonic）为次要因素；用当前 HEAD 代码在 1400d + platt 上可精确复现公布值，故 R1 的 4 窗数字**与样本版本强绑定，禁止跨样本引用**。

## 4. 下一步建议（≤3）

1. 在 `config/r1_baseline.json` 与任何引用 R1 数字的 SPEC/门禁处补记**样本指纹**（行数 + 事件数 + 首末 ts，或 sha256）与 `calibrator`；跨样本数字一律不作比较依据。
2. 若要复活 1400d 的 BSS 结论，必须先补记 1400d 样本的**构建命令与生成时间**（当前仅见文件 `ml_data/experiments/event_samples_1400d_ev_micro.jsonl`，未找到其构建参数留档），否则 R1 只保留 365d_v2 基线。
3. 统一 R1 复现脚本名口径（`qwen_eval_meta.py --label-mode mag` vs `qwen_eval_4window.py`）写入复现命令，避免下次再按错误脚本站位检索。
