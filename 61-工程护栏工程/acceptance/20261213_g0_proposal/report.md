# G0 提案单门禁 — 落地报告

- 日期：2026-12-13
- 对象：双层护栏 SPEC §3「提案单最小 schema」/ §5 G0「提案单 schema 完整才进入沙箱」
- 工作区：dreambuddy-v2（本地，未 commit）

## 1. 变更

| 文件 | 变更 |
|---|---|
| `45-评测系统/core/proposal_gate.py` | 新增 `judge(proposal)`：提案单最小 schema 二值校验 |
| `45-评测系统/api/cli.py` | 新增 `evalctl proposal-gate --proposal <json> [--out <json>]`，退出码 0=pass / 2=reject / 4=error |
| `45-评测系统/tests/unit/test_proposal_gate.py` | 新增 11 项单测（合法/缺项/定性预期/各字段类型/CLI 退出码） |

## 2. 校验规则（SPEC §3 六字段）

1. `provenance`：对象，`theory`（理论出处）+ `practice`（实践锚点）均非空
2. `hypothesis`：对象，`change` + `metric`（非空）+ `expected_delta`（数值，可证伪）
3. `baseline`：对象，`run_id` 非空
4. `expected_gain`：数值或 `{value,unit}`，**拒绝定性描述**
5. `eval_plan`：对象，`dataset` + `method` + `oos`（样本外口径）均非空
6. `blast_radius`：非空字符串列表（触及的域/表/服务）

裁决：完整且可度量 → `pass`（可进沙箱）；缺项或定性预期 → `reject`。

## 3. 验证

- 聚焦：`tests/unit/test_proposal_gate.py` → **11 passed**
- 全量：`tests/unit tests/contract tests/test_export_verdicts.py` → **776 passed / 2 skipped**
- CLI 冒烟：合法提案 rc=0；缺 practice/metric/数值预期 → rc=2 且 `errors` 精确列出
- 静态：`ruff` / `black` 通过

## 4. 边界

- 这是 G0→G4 流水线的**首个节点**；G1（沙箱）/G2（影子）/G3（小资金）/G4（放量）状态机与不可跳级校验仍未开始，前置为评审 R2 沙箱逼真度口径。
- 未 commit / 未 push。

## 5. 复现

```bash
cd 45-评测系统 && python3 -m pytest tests/unit/test_proposal_gate.py -v
cd 45-评测系统 && python3 -m api.cli proposal-gate --proposal <proposal.json> --out <report.json>; echo rc=$?
```
