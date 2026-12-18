# GR-F4 实盘一致性门禁 — 落地报告

- 日期：2026-12-13
- 对象：双层护栏 SPEC §2.2 GR-F4「实盘一致性门禁」
- 工作区：dreambuddy-v2（本地，未 commit）

## 1. 变更

| 文件 | 变更 |
|---|---|
| `45-评测系统/core/consistency_gate.py` | 新增 `judge(record)`：回测 vs 实盘/影子逐笔行为三态比对 |
| `45-评测系统/api/cli.py` | 新增 `evalctl live-consistency --record <json> [--out]`，退出码 0/2/3/4 |
| `45-评测系统/tests/unit/test_consistency_gate.py` | 新增 11 项单测 |

## 2. 判据（默认阈值，可 `thresholds` 覆盖）

| 项 | 默认 | 含义 |
|---|---|---|
| 对齐样本数 | ≥30 | 同一 `signal_id` 在回测与实盘均存在 |
| 信号一致率 | ≥0.90 | 对齐信号方向一致占比 |
| 成交笔数偏离 | ≤0.20 | `|n_live-n_bt|/n_bt` |
| 平均收益偏离 | ≤0.01 | 对齐交易平均 `pnl_pct` 绝对差 |
| 滑点 | ≤50 bps | 实盘 `slippage_bps` |

`reject` → `action=downgrade-or-rollback`（触发降级/回滚）；证据不足 → `insufficient-evidence`；仅 `pass` 允许继续放量。

## 3. 验证

- 聚焦：`tests/unit/test_consistency_gate.py` → **11 passed**
- 全量：`tests/unit tests/contract tests/test_export_verdicts.py` → **800 passed / 2 skipped**
- CLI 冒烟：干净记录 rc=0；slippage=90bps → rc=2 且 `action=downgrade-or-rollback`
- 静态：`ruff` / `black` 通过

## 4. 边界

- 比对**逻辑**已落地、可用合成/真实数据驱动；真实运行需影子/实盘冷数据（当前本地缺失，同 A-2）。
- 「有效性 metrics（拦截率/返工率/白名单递减）」监控扩展未做，为独立后续项。
- 未 commit / 未 push。

## 5. 复现

```bash
cd 45-评测系统 && python3 -m pytest tests/unit/test_consistency_gate.py -v
cd 45-评测系统 && python3 -m api.cli live-consistency --record <record.json> --out <report.json>; echo rc=$?
```
