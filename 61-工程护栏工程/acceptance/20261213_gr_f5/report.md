# GR-F5 反思准入门禁 — 落地报告

- 日期：2026-12-13
- 对象：双层护栏 SPEC §2.2 GR-F5「反思准入门禁」
- 工作区：dreambuddy-v2（本地，未 commit）

## 1. 变更

| 文件 | 变更 |
|---|---|
| `45-评测系统/core/reflection_gate.py` | 新增 `judge(record)`：认知四禁入 + 4 维价值评估三态裁决 |
| `45-评测系统/api/cli.py` | 新增 `evalctl case-admission-gate --record <json> [--out]`，退出码 0/2/3/4 |
| `45-评测系统/tests/unit/test_reflection_gate.py` | 新增 13 项单测 |

## 2. 判据（默认值，可按域覆盖）

**认知四禁入（命中任一 → reject）**：①基座模型可现推 ②仓库/文档 SSoT 已承载 ③检索/工具调用过程轨迹 ④可现场逆向解析。

**4 维价值评估（默认阈值）**：
| 维度 | 默认阈值 | 含义 |
|---|---|---|
| correctness 正确性 | ≥0.60 | 错误金融经验首要拦截 |
| reusability 可复用性 | ≥0.60 | 跨场景复用价值 |
| incremental 增量 | ≥0.60 | 相对已有知识的不可再推导增量 |
| cost 成本 | ≥0.50 | 存储/检索成本可接受（越高越省）|

维度证据缺失 → `insufficient-evidence`；低于阈值 → `reject`；仅 `pass` 允许入库。三态优先级 reject > insufficient > pass。

## 3. 验证

- 聚焦：`tests/unit/test_reflection_gate.py` → **13 passed**
- 全量：`tests/unit tests/contract tests/test_export_verdicts.py` → **789 passed / 2 skipped**
- CLI 冒烟：pass rc=0；含 `ssot_covered=true` + correctness=0.2 → rc=2 且原因精确列出
- 静态：`ruff` / `black` 通过

## 4. 边界与待接

- 本门禁是「认知入库裁决入口」；evolution-case-ingest skill 需在入库前调用 `evalctl case-admission-gate`，非 pass 不得写案例/认知库（下一步接线）。
- 阈值按用户指示取建议默认值，可按域用 `min_scores` 覆盖。
- 未 commit / 未 push。

## 5. 复现

```bash
cd 45-评测系统 && python3 -m pytest tests/unit/test_reflection_gate.py -v
cd 45-评测系统 && python3 -m api.cli case-admission-gate --record <record.json> --out <eval.json>; echo rc=$?
```
