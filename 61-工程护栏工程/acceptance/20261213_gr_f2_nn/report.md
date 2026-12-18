# GR-F2 遗留收口推进报告（NN 链路 purged CV + 成本假设强制）

- 日期：2026-12-13
- 工作区：dreambuddy-v2（本地，未 commit）
- 优先级定位：P0（双层护栏 SPEC §2.2 GR-F2 遗留项）
- 硬约束遵守：recall 已执行；测试全绿才更新台账；不 commit / 不 push；云端与实盘数据零写入

## 1. 本轮变更

| 文件 | 变更 |
|---|---|
| `45-评测系统/evaluators/executor.py` | 新增 `_pass_item`、`NN_CHAIN_MARKERS`、`_nn_backtest_integrity()`：NN 链路（chain ∈ {nn, main_nn, nn_chain, 40-42-50-22}）回测输入另强制 F-H8-purged-cv（purged=true 且 embargo_bars ≥ label_horizon_bars）与 F-H8-cost-model（fee_bps/slippage_bps 齐备且非负）；不满足 → INCONCLUSIVE fail-closed，阻断凭证签发；非 NN 链路不触发（回归保护） |
| `45-评测系统/tests/unit/test_f2_stats_gate.py` | `_run` 支持 chain 注入；新增 5 个 TDD 测试（缺 purged CV / embargo 不足 / 缺成本模型 → INCONCLUSIVE；齐备 → PASS+可签发；非 NN 不误杀） |
| `61-工程护栏工程/GUARDRAIL_REGISTRY.md` | GR-F2 台账补全 F-H8 口径与证据；「待解除阻塞」GR-L2-001 现状更正 |

## 2. TDD 轨迹

1. RED：5 项新测试 4 failed（F-H8 项不存在 / verdict PASS 不符合预期）
2. GREEN：`_nn_backtest_integrity` 实现后 `test_f2_stats_gate.py` 9/9 passed
3. 回归：45 全域 `tests/unit tests/contract` → **734 passed / 2 skipped / 0 failed**（2 skip 为 EVAL_PG_DSN 未设置的既有 PG 集成跳过）

## 3. 台账与 metrics

- GR-F2 状态保持 **active**，证据更新为 9 项测试矩阵 + NN 加严口径；原「遗留：NN 链路 purged CV 强制、无成本假设校验尚未接线」已消除
- GR-L2-001 现状更正：2026-12-13 实测 14-V15 为 **10 failed**（台账原记 3 红过期）；分类与处置见台账「待解除阻塞」第 1 条，本轮挂起（需人工逐项判定测试陈旧 vs 生产缺陷）
- `make metrics` 已刷新：machine active=12 / draft=5，`make check` PASS

## 4. 挂起项（需人工决策，未硬闯）

1. **GR-L2-001 修绿**：10 红中 9 项是测试与生产漂移（V15_COINS 已无 MU、做空入口/分配函数重构、budget pool 动态值等），判定「改测试」还是「改生产」属架构裁决，超出自动推进边界
2. **GR-L2-001 接 CI**：未修绿前不得把核心白名单 test 改 blocking（保持既有约束）
3. **真实基线数据登记**（GR-F3 遗留）：本地成交为占位数据，仍待云端真实快照授权

## 5. 复现命令

```bash
cd 45-评测系统 && python3 -m pytest tests/unit/test_f2_stats_gate.py -q
cd 45-评测系统 && python3 -m pytest tests/unit tests/contract -q
cd 61-工程护栏工程 && make metrics && make check
```
