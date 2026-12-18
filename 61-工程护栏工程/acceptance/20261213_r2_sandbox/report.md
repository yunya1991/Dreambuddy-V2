# R2 沙箱逼真度自检门禁 — 落地报告

- 日期：2026-12-13
- 对象：评审 R2「沙箱逼真度缺少自检脚本」→ G1→G4 晋级流水线前置
- 工作区：dreambuddy-v2（本地，未 commit）

## 1. 变更

| 文件 | 变更 |
|---|---|
| `45-评测系统/core/sandbox_fidelity.py` | 新增 `judge(manifest)`：数据一致性 / 成本模型 / PIT 三组断言 |
| `45-评测系统/api/cli.py` | 新增 `evalctl sandbox-fidelity --manifest <json> [--out]`，退出码 0/2/3/4 |
| `45-评测系统/tests/unit/test_sandbox_fidelity.py` | 新增 14 项单测 |

## 2. 判据（三态：pass / reject / insufficient-evidence）

| 组 | 断言 | 违反 |
|---|---|---|
| 数据一致性 | 沙箱 `dataset_hash` == 生产快照 `dataset_hash` | 不一致 → reject；hash 缺失 → insufficient |
| 成本模型 | `fee_rate>0`、`slippage_bps≥0`、`funding_included` 已声明 | 缺项 → insufficient；费≤0/滑点<0 → reject |
| PIT 合规 | `verified=true`、`no_future_rows=true`、`embargo_bars ≥ label_horizon_bars` | 未核验 → insufficient；有未来行/embargo 不足 → reject |

非 `pass` 的沙箱结果**不得作为晋级证据**（fail-closed）。

## 3. 验证

- 聚焦：`tests/unit/test_sandbox_fidelity.py` → **14 passed**
- 全量：`tests/unit tests/contract tests/test_export_verdicts.py` → **814 passed / 2 skipped**
- CLI 冒烟：忠实沙箱 rc=0；`dataset_hash` 不一致 → rc=2 `r2_data_mismatch`
- 静态：`ruff` / `black` 通过

## 4. 边界

- 这是 G1（沙箱验证）的**启动前置**；G1→G4 状态机（含不可跳级校验）仍待实现，可在本门禁通过后推进。
- 未 commit / 未 push。

## 5. 复现

```bash
cd 45-评测系统 && python3 -m pytest tests/unit/test_sandbox_fidelity.py -v
cd 45-评测系统 && python3 -m api.cli sandbox-fidelity --manifest <manifest.json> --out <report.json>; echo rc=$?
```
