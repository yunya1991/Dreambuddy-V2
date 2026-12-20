# 阶段 0 配置化验收结果（T0.10）

日期：2026-12-20　范围：23 域 + 50/13/22 双链路「放量前的参数可配置化」　结论：**通过**

## 1. 完成判据对照

| DoD | 结果 | 证据 |
|---|---|---|
| 所有默认值等于现值（750/200/3/100/0.10/1.30 等一个未动） | 通过 | `defaults_before_22.txt`、`defaults_before_23.txt`、86 个新增测试 |
| 杠杆下发开关默认 off，档位表 fixed=3 | 通过 | `leverage_tier_map.json`、`test_gateway_evolution_leverage.py` |
| 同一组固定输入跑两遍输出一致 | 通过 | `dual_run.txt` = `DUAL_RUN=IDENTICAL` |
| 全量回归无新增失败 | 通过 | 见 §2（失败均为既有基线） |
| 61 域护栏通过 | 通过 | `guardrail_sys_path.log`、`guardrail_cross_domain.log` |
| 阶段 0 不重启服务、不提交 | 通过 | 未操作云端；改动仍为工作区未提交状态 |

## 2. 回归结果

| 套件 | 总数 | 失败 | 跳过 | 失败明细（均为既有基线，本次未触碰对应逻辑） |
|---|---|---|---|---|
| 22 执行引擎中心 | 561 | 3 | 1 | `test_ledger_p2::test_p2_domain_quota_reject_then_consume`；`test_live_order_bridge_moved::test_registry_drives_class_notional_caps`（期望 300，配置已 500）；`test_task2_client_capabilities::test_paper_cancel_order_state_flow` |
| 23 自进化 | 307 | 1 | 0 | `test_evolution_exit_loop::test_close_size_unknown_does_not_dispatch`（离场模块） |
| 新增测试 | 86（22 域 57 + 23 域 29） | 0 | 0 | 5 个 22 域文件 + 3 个 23 域文件 |

原始输出：`pytest_22.log`、`pytest_23.log`、`junit_22.xml`、`junit_23.xml`。

> 过程中发现并修复一处**本次引入**的回归：`_effective_leverage` 直接访问 `sig.decision_id`，在仅构造 `SimpleNamespace` 的既有测试里抛 `AttributeError`；已改为 `getattr` 防御，重跑后该测试恢复通过。

## 3. 双跑一致性

`dual_run.txt`：两次独立进程、清空相关 env 后运行 `build_entry_decision`（固定 now/decision_id）+ `EvolutionEntryLoop._cfg` + ripple 校准，输出 `cmp` 一致。

```
DUAL_RUN=IDENTICAL
```

样例输出见 `dual_run_output.txt`。

## 4. 静态检查

- `ruff check`（16 个改动/新增文件）：All checks passed（`ruff.log`）。
- `pre-commit run g61-sys-path`：Passed。
- `pre-commit run g61-cross-domain`：Passed。

## 5. 回滚手册

| 层级 | 操作 | 影响 |
|---|---|---|
| env 层 | 删除对应 env 或恢复 systemd drop-in | 立即回默认（需重启进程） |
| 杠杆下发 | `EVOLUTION_SET_LEVERAGE` 不设 / off | 23 不再调用 `set_leverage`，与改造前一致 |
| 档位表 | `leverage_tier_map.json` 保持 `mode=fixed` | 即使开关误开也只设 3x |
| 代码层 | 回滚 `diff.patch` 中 7 个修改文件；删除 10 个新增文件 | 完全回到 HEAD |

## 6. 遗留与下一步

- 阶段 0 只做「可配置」，**未改变任何实盘参数**；翻倍与杠杆档位属于阶段 1/2。
- 遗留 4 个既有测试失败（见 §2），建议在 T0 之后单独排期，不在本阶段修。
- 阶段 2 改 `MIN_NOTIONAL` 必须同步保证 `MAX_NOTIONAL ≥ MIN`（见 SPEC v0.3 §12），否则 50 链全量 `SIZING_BELOW_MIN`。
- `per_class` 为两链共享配额（22 `PreTradeGate` 也消费），灰度时不能只看 23 成交。

## 7. 产物清单

```
final_ac/
├── RESULT.md               本文件
├── ENV-KEYS.md             新增 env 全表与优先级
├── pytest_22.log           22 全量输出
├── pytest_23.log           23 全量输出
├── junit_22.xml            22 junit（561/3F/1S）
├── junit_23.xml            23 junit（307/1F）
├── ruff.log                静态检查
├── guardrail_sys_path.log  B-003 护栏
├── guardrail_cross_domain.log  B-001 护栏
├── dual_run.txt            双跑 cmp 结论
├── dual_run_output.txt     双跑样例
├── defaults_before_22.txt  HEAD vs 当前 22 默认值
├── defaults_before_23.txt  HEAD vs 当前 23 默认值
├── diff_stat.txt           改动统计
└── diff.patch              代码改动全文
```
