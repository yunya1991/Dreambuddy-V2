# GR-F3 baseline floor 台账完整性门禁 — 落地报告

- 日期：2026-12-14 08 时段
- 对象：双层护栏 SPEC §2.2 GR-F3「baseline floor 只升不降，晋级须 approved_by」
- 工作区：dreambuddy-v2（本地，未 commit / 未 push）

## 1. 问题（巡检发现的明确缺口）

baseline floor（`45-评测系统/config/baseline_floors/*.yaml`）是 GR-F3 / SES value-gate 的**信任锚**：
所有「候选是否优于基线」的裁决都以它为分母。但「只升不降」「晋级须 approved_by」只写在
floor 文件头注释与 SPEC 里，**没有机器校验**——手工把 `metrics.*.value` 调弱（例如把
cumulative_trade_return 从 -0.1216 改成 -0.30），后续所有 pass 都会失真，等于自废 ratchet。

这正是本体系自己的原则被违反：能测试的不写 prose。

## 2. 变更

| 文件 | 变更 |
|---|---|
| `45-评测系统/core/floor_registry_gate.py` | 新增：floor 台账完整性门禁（`validate_floor` / `audit_dir` / `main`） |
| `45-评测系统/tests/unit/test_floor_registry_gate.py` | 新增 15 项单测（TDD：RED=ModuleNotFoundError → GREEN 15 passed） |
| `.github/workflows/45-verify.yml` | 新增 blocking 步骤 `GR-F3 baseline floor integrity`（无 `continue-on-error`） |
| `61-工程护栏工程/GUARDRAIL_REGISTRY.md` | GR-F3 证据更新（含真实 floor 已登记、门禁载体） |

## 3. 判定规则

1. **基础字段复用 SSoT**：`BaselineFloorRegistry.load`（version / approved_by / metrics 非空 /
   `ci_lower <= value <= ci_upper` / direction ∈ gte,lte / `n >= min_n`），不另立口径；
   单测 `test_ci_ordering_violation_caught` 守卫该复用不被改成自实现。
2. **审计链**：`history` 非空；每条含非空 `approved_by` 与 `run_id`；顶层 `approved_by` 必须与
   history 最后一条一致（防人确认与审计链脱节）。
3. **只升不降**：history 里 `previous_values` 是晋级前旧值；当前 metrics 相对任何历史旧值
   都不得向弱方向变化（gte 只增 / lte 只减）。**手工改 value 而不写审计条目即在此暴露**。
4. **跨文件**：同一 `strategy_id` 不得出现两份 floor（双台账必然互相漂移）。

退出码：0=通过（含目录内无 floor）；1=台账违约（blocking）；4=参数/IO 错误。

## 4. 验证

- 聚焦：`tests/unit/test_floor_registry_gate.py` → **15 passed**
- 实跑：`python3 -m core.floor_registry_gate --dir config/baseline_floors` →
  `{"ok": true, "floor_count": 1, "issues": []}` rc=0（真实台账 oka-journal-live 通过）
- 全量：`tests/unit tests/contract` → **894 passed / 2 skipped / 0 failed**
  （本轮 +15 全为新增单测，零新增回归）
- 门禁自检：新增行覆盖率 **261/274 = 95.26%** ≥0.80 rc=0（`diff_coverage_gate.py --worktree`）
- 旁路 ratchet：`ci_gate.py --ratchet` 20/20 条基线，无新增 rc=0
- L0：B-003 `no_sys_path_insert --ratchet` rc=0（新文件零 sys.path.insert）
- 静态：`ruff` / `black` 通过
- 61 自检：`make check` PASS，metrics active=22 / draft=2

## 5. 边界与挂起

- 本门禁只校验**文件本身的完整性**，不验证 floor 数值是否来自真实成交（那是 `register_baseline.py`
  与 `detect_placeholder` 的职责）。
- 仍是 draft 的：GR-L2-001（受阻 14-V15 3 红，需人工裁决测试陈旧 vs 生产缺陷）、
  GR-L2-005（SBOM+attestation，需先定构建溯源方案）。
- 未 commit / 未 push；CI 运行证据待 push 后补。

## 6. 复现

```bash
cd 45-评测系统 && python3 -m pytest tests/unit/test_floor_registry_gate.py -v
cd 45-评测系统 && python3 -m core.floor_registry_gate --dir config/baseline_floors; echo rc=$?
```
