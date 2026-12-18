# G0→G4 晋级状态机 — 落地报告

- 日期：2026-12-13
- 对象：双层护栏 SPEC §5「晋级阶梯」+ §8 P1「沙箱晋级流水线 runner」；评审决策 D4/D5
- 工作区：dreambuddy-v2（本地，未 commit）

## 1. 变更

| 文件 | 变更 |
|---|---|
| `45-评测系统/core/promotion_state.py` | 新增：`LEVELS`/`new_state`/`advance`/`rollback` 纯函数状态机（不可变状态，返回新状态） |
| `45-评测系统/api/cli.py` | 新增 `evalctl promotion advance\|rollback`，退出码 0/2/3/4 |
| `45-评测系统/tests/unit/test_promotion_state.py` | 新增 29 项单测（含 CLI 8 项） |

## 2. 规则（机器可判定）

| 规则 | 实现 | 违反时 |
|---|---|---|
| 不可跳级 | `target` 必须是当前等级的下一级 | 跳级/后退/未知等级 → `PromotionError` → rc=4 |
| G2 起人确认 | 目标 ≥ G2 时 `confirmed_by` 非空 | 缺失 → `blocked` + `human_confirmation_required` → rc=2 |
| 证据 fail-closed | 每级必需门禁证据全为 `pass` 才晋级 | 缺失/非法 → `insufficient-evidence` → rc=3；`reject` → rc=2 |
| 回退留痕 | `rollback(state, reason)` 目标只能更低，`reason` 必填 | 空原因/向上回退 → rc=4 |
| 顺序判定 | 先核证据、再核人确认 | 证据缺失优先提示“补数据”（rc=3 不被人确认掩蔽） |

必需证据（与 45 既有门禁一一对应）：

| 目标 | 必需证据（值域 pass/reject/insufficient-evidence） |
|---|---|
| G1 沙箱 | `proposal`（G0 提案单）+ `sandbox_fidelity`（R2 逼真度） |
| G2 影子 | `value_gate`（GR-F3） |
| G3 小资金 | `consistency`（GR-F4） |
| G4 放量 | `consistency`（GR-F4） |

状态结构：`{version, proposal_id, level, history[]}`；`history` 记录 `init / advance / blocked / rollback`，含时间戳、证据快照、确认人。阻断尝试也入 history（审计“被拒过一次”）。

## 3. 端到端演示（SPEC §9「跳级被拒」验收点）

```text
G0→G2 跳级            → {"error":"不可跳级：当前 G0 → 目标 G2（下一级为 G1）"}   rc=4
G0→G1 证据齐备         → verdict=advanced                                      rc=0
G1→G2 无 --confirmed-by→ blocked / human_confirmation_required                 rc=2
G1→G2 带确认人         → verdict=advanced（history.confirmed_by=alice）         rc=0
G2→G3 缺 consistency   → blocked / evidence_missing:consistency                rc=3
rollback G2→G1         → verdict=rolled_back（reason 入库）                     rc=0
```

## 4. 验证

- 聚焦：`tests/unit/test_promotion_state.py` → **29 passed**
- 全量：`tests/unit tests/contract tests/test_export_verdicts.py` → **843 passed / 2 skipped**
- 静态：`ruff check` 通过、`black --check` 3 files unchanged
- 证据：`test.log`（同日目录）

## 5. DreamOS 执行图接入（2026-12-13 追加）

| 文件 | 变更 |
|---|---|
| `1-ARCHITECTURE/dreamos/capabilities/trading/nodes/g3_promotion_gate.py` | 新增函数式节点 + `G3PromotionGateNode`；子进程调用 `evalctl promotion`（不跨域 import），消费 rc/JSON |
| `1-ARCHITECTURE/dreamos/config/nodes.yaml` | 注册 `G3_promotion_gate`（chain G） |
| `1-ARCHITECTURE/dreamos/core/compute/graph_executor.py` | `GATE_NODES` 加入该节点；`FAILED + outputs.hard_gate_blocked=true` 在反射前直接 `stop_reason=error` 终止 |
| `1-ARCHITECTURE/dreamos/tests/test_promotion_gate_node.py` | 10 项：成功写回 / 缺人确认 parked / 证据不足 parked / reject failed / 跳级 rc=4 / 缺 target 不调起子进程 / rollback / 真实 CLI 端到端 / 执行图停机 / YAML 注册 |

语义映射：rc=0→SUCCESS；rc=2 且 `human_confirmation_required`→`PARKED/waiting_for_human`；rc=3→`PARKED/async_tool`；rc=2 reject 或 rc=4→`FAILED + hard_gate_blocked`。拒绝类失败使用 `DATA_001`（不在 NodeRunner 可重试集合），避免重复调用；IO/子进程异常仍为 `EXEC_002`。

## 6. 边界与未完成

- 状态机本身不调用各门禁，只消费**已裁决证据**（`pass/reject/insufficient-evidence`）；证据文件由编排层汇总 G0 提案单→R2 自检→GR-F3→GR-F4 的裁决产出。节点已可被图调用，但**规划器尚未按提案类型自动把它编入具体执行图**。
- 状态持久化仅 JSON 文件，未接 DB；跨 run 并发写需外部锁（当前由 CLI 调用方串行保证）。
- `G3/G4` 的真实数据依赖 A-2 阻塞（真实成交/影子快照），本地不可解。
- 未 commit / 未 push。
