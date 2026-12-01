# 13 域离场自动训练闭环验收报告

## 基本信息

- 验收对象：SPEC Task 11-16——真实账本回合、贝叶斯优化、4 折 walk-forward、不可变快照、shadow 自动晋升、22 只读 provider、EWMA 衰减回滚。
- 验收时间：2026-12-02（Asia/Shanghai）。
- 验收范围：本地工作区、合成账本/K 线、临时快照目录；无 commit/push、无云端部署、无生产 DB 写入、无真实订单。
- 关联 SPEC：`.trae/specs/13域离场统一收口与实盘接入/spec.md` AC-6~AC-9、AC-11。

## 五维证据矩阵

| 维度 | 状态 | 证据 |
|---|---|---|
| 症状复测 | 通过 | `repro_after.log`：修复前候选在 120/110 连续 P2 REDUCE，最终 `censored=true/net_return=None`；修复后同样合成输入进入 shadow，候选 OOS n=56，不再全部 censored |
| 日志证据 | 通过 | 运行输出含 70 样本、4 折、candidate/active/OCO 非空指标与七项 gate=true；审计事件依次包含 `shadow_started/promoted/rolled_back`，恢复 id 与旧快照精确匹配 |
| 回归测试 | 通过（范围见备注） | `test.log`：13 域全量 exit=0；22 `test_exit_authority.py` 20/20 exit=0；管线 7 项与边界定向 39 项 exit=0。22 全量另有 4 个既有无关失败，已单列，未伪装为全绿 |
| 影响面 | 通过 | `fix.diff` 包含 13 核心/管线/测试、22 provider 接线与文档；`git diff --check` 和新模块 `py_compile` 均 exit=0。未修改 11 导出、ledger janitor、smart-order-splitting、Gateway tee 等失败模块 |
| 边界验证 | 通过 | 样本/上下文/折数 fail-closed，24h/10 独立 id/kill，P0/坏快照/未知上下文，多/空 REDUCE/latch/费用/OCO，checkpoint hash 隔离均有测试 |

## TDD 与最小修复

- RED：新增 `test_pct_take_profit_search_param_selects_pct_method`，修复前以 `KeyError: tp_method` 失败。
- 根因证据：`take_profit_pct=0.30` 被写入规则配置，但未同步 `tp_method="pct"`，所以仍按默认 RR 计算；最后 bar 的 P2 REDUCE 优先于 P3 trailing CLOSE，latch 去重后剩余仓位未闭合。
- GREEN：`params_to_overrides` 在存在 `take_profit_pct` 时显式选择 `tp_method="pct"`；聚焦测试和 synthetic E2E 同时通过。未放宽任何门禁，未修改价格样本来规避失败。

## 合成闭环结果

- 精确上下文样本 70；严格 4 折 OOS；候选/现役/OCO 各有 56 个闭合评估。
- 候选平均净收益 9.79%，现役 0.799%，OCO 2.797%；候选 Calmar 1.3706，现役 0.11186。
- 七项门禁全部 true；shadow 达标后自动晋升，衰减复核回滚到 `previous_good`。
- 该数值仅证明合成链路和状态机正确，不是任何真实策略收益或生产有效性声明。

## 既有失败与边界声明

- 22 全量失败仍为：11 导出别名漂移、ledger janitor stale 口径、缺失 smart-order-splitting SPEC、Gateway tee 限价调用。四项与既有 Task 10 记录一致，不属于本次改动范围。
- 生产闭环尚未部署；真实云端账本样本量、4 折门禁、24h/10 独立回合 shadow 与实盘衰减必须在部署后重新取证，不能由本地合成结果替代。

## 验收结论

**本地代码、合成端到端与五维证据验收通过；生产上线与真实样本门禁未验收。**
