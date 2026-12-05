# 验收报告 · R6 证据链路接通 + D1 FAIL-OPEN 守卫（2026-12-05 跟进）

## 基本信息
- 验收对象：消除上一轮两项红旗——(1) R6 生产无质变日志/Q1 报告/SPRT 真实样本的链路缺口；(2) D1 相邻回归 `test_fail_open_no_paths_returns_wait` 间歇性失败。
- 验收时间：2026-12-05
- 关联 SSoT：`docs/ARCH-20261204-23域设计架构与信号决策梳理.md` §16.5
- 约束：不改生产 DB，不伪造生产事件，不 commit/push/部署；Q1 继续固定 `persistence_threshold=5`。

## 修复概要

### D1 — 数据充分性 FAIL-OPEN 守卫
- 根因（5why）：
  - 现象：空 `close` 时 `run_symbol` 偶发返回全仓 `long`（~7%），违反 FAIL-OPEN。
  - Why1：空数据下 `compute_d_star` 仍可能出方向，ESS/基因库又给方向 → `_apply_dstar_alignment` 返回全仓。
  - Why2：`run_symbol` 没有"数据充分性"守卫，全仓决策只看方向对齐，不看 K 线样本量。
  - 根因：L1 阻力向量在 close < 30 根时 smooth/flow 退化为 fallback 0.5（见 `resistance_vector._calc_smooth` 30-bar 窗口），d_star 方向是噪声，却仍可触发全仓。
- 修复：`evolution_pipeline.py` 新增 `_MIN_BARS_FOR_FULL_POSITION = 30`；在动作计算后，若 `len(close) < 30` 且 action ∈ {long, short}，降级为 `light_*`。不影响 ≥30 根数据的正常决策。

### R6a — Q1 报告生产调度
- 根因：`scripts/cv_q1_readiness.py` 是独立脚本，**无任何生产 timer/service 调用**，故 `data/cv_q1_readiness.json` 永不生成（不是数据缺失，是没接调度）。
- 修复：新增 `deploy/dreambuddy-cv-q1.service`（oneshot，运行 cv_q1_readiness，仅给建议不改阈值）+ `deploy/dreambuddy-cv-q1.timer`（每日 03:30，Persistent=true）。脚本空日志也会写出报告（证明调度跑通即有产物）。

### R6b — 质变日志写入健壮性
- 根因：`ContradictionShiftAccumulator.detect_shift` 写日志前不建父目录，且写失败仅 `logger.debug`（静默吞错）——若父目录缺失或写失败，"有质变但无文件"且无可见告警。
- 修复：写前 `self._log_path.parent.mkdir(parents=True, exist_ok=True)`；写失败改 `logger.warning`（可见），但不影响检测结果返回（FAIL-OPEN）。

### R6c — SPRT 真实降级一致率样本采集
- 根因：`_degraded_with_sprt` 每次 `sprt.update(is_consistent=...)` 只更新内存/状态聚合量，**不落地原始样本**，无法用真实分布校准 p0/p1，只能靠 MC。
- 修复：`CrossValidationGate._record_sprt_sample` 把每次降级模式 SPRT 更新写入 `state_root/sprt_agreement_samples.jsonl`（字段：timestamp/symbol/baseline_dim/primary_dim/is_consistent/sprt_decision/degraded_mode/sprt_n/sprt_k）；`persist=False` 不写（R2 回放隔离）；写失败 WARNING 可见且 FAIL-OPEN。

## 五维证据矩阵

| 维度 | 状态 | 证据 |
|------|------|------|
| 症状复测 | ✅ | `repro_after.log`：D1 空/短 close 全仓被降级；R6b 嵌套目录自动建；R6c 样本落盘且 persist=False 不增；R6a 报告生成（含空日志）。末尾 `observed=ALL_REPRO_PASS`。 |
| 日志证据 | ✅ | R6b 写失败触发 `logger.warning("quality_change_log write failed ...")`；R6c 样本文件由真实 `_degraded_with_sprt` 路径产生，非构造。 |
| 回归测试 | ✅ | `test.log`：126 passed, exit=0（含 10 个新增/回归用例）；原 flaky `test_fail_open_no_paths_returns_wait` 修复后连续 12 次通过。 |
| 影响面 | ✅ | `fix.diff` 仅限 5 个 23 域文件 + 2 个 deploy unit：`evolution_pipeline.py`、`cross_validation_gate.py`、`contradiction_shift_accumulator.py`、`test_d1_dstar_alignment.py`、`test_r6_evidence_chain.py`、`deploy/dreambuddy-cv-q1.{service,timer}`。无意外扩散。 |
| 边界验证 | ✅ | 空 close、短 close(5)、充分(60) 三档；persist=True/False 样本写入隔离；日志父目录缺失；写失败非致命且 WARNING 可见；空日志仍产 Q1 报告。ruff 全过；`git diff --check` 通过。 |

## 红旗与边界（未消除，如实保留）

1. **R6 生产真实产物仍需部署 + 事件累积**：本次接通的是代码链路（调度/健壮写/样本采集）。云端当前运行旧代码，且质变是否触发取决于真实行情结构。部署并启用 timer（`systemctl daemon-reload && enable --now dreambuddy-cv-q1.timer`）后，`data/cv_q1_readiness.json` 会开始出现；质变日志与 SPRT 样本随生产运行累积。**在真实事件出现前，R6 生产验收不算完成。**
2. **Q1 仍固定 `persistence_threshold=5`**：cv_q1_readiness 只输出 `recommended_threshold` 建议，不自动生效（报告 `note` 明示）。
3. 未 commit/push，未重启或部署，未改生产 DB。

## 验收结论
- D1 红旗：**已消除**（根因修复 + 确定性回归测试 + flaky 复测通过）。
- R6：代码链路**已接通**（调度/写健壮/样本采集），但**生产真实证据验收仍待部署 + 真实事件**。
- 整体：本轮本地修复通过五维证据门禁；R6 生产闭环不成立，不得宣称发布通过。
