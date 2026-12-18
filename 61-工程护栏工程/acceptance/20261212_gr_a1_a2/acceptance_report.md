# A-1 / A-2 验收报告（GR-F3 接凭证链 + 首个真实基线）

## 基本信息

- 验收对象：A-1「GR-F3 接入 45 凭证链，部署卡点不可绕」；A-2「登记首个真实基线」
- 验收时间：2026-12-12（Asia/Shanghai）
- 验收人：AI
- 关联 commit：未提交（用户未要求 commit/push）
- 数据口径：A-1 使用明确标记的 synthetic 裁决样本验证链路；A-2 使用本地真实成交源，**因占位被拒，未登记任何 floor**

## 五维证据矩阵

| 维度 | 状态 | 证据 | 备注 |
|---|---|---|---|
| 症状复测 | 通过 | `repro_after.log`：`EVAL_ID` 为空 → preflight `rc=4` 中止部署；不优候选 eval_id → `rc=2` 拦截；PASS eval_id → `rc=0` 放行 | 直接跑 `deploy/preflight-eval-gate.sh`，非模拟 |
| 日志证据 | 通过 | `repro_after.log`：`value-gate --publish` 产出 `EV-20261212-4b1e8fdd`(reject) / `EV-20261212-04080eff`(pass)，preflight 打印「✗ 拦截：无有效凭证 / ✓ 放行」 | 报告落 `FileRepo`，另一进程 preflight 可读到 |
| 回归测试 | 通过 | `test.log`：45 全套 723 passed / 2 skipped / exit=0；ruff `All checks passed`；black `exit=0`；`gate.shadow= False` | 2 skip 为未配置 `EVAL_PG_DSN` 的 PG 集成测试 |
| 影响面 | 通过 | `fix.diff`：7 个改动文件 + 9 个新增文件，仅限 45 门禁/存储/脚本/测试、P0 配置、SPEC 与台账 | `api/cli.py` diff 含会话前既有 clock 注入改动，未额外扩张 |
| 边界验证 | 通过 | 重复 publish 幂等（同 eval_id 不重复计数）；已存在 floor 拒绝覆盖；占位成交拒绝登记（rc=2、不写文件）；零方差样本拒绝；实盘模式下无凭证 fail-closed | 均有用例或真实命令输出 |

## A-2 阻塞（真实基线）

本地可得的成交源全部不具备真实性，登记脚本按防伪门禁拒绝：

| 数据源 | 现象 | 结论 |
|---|---|---|
| `23/.workbuddy/trade_index/all_trades_index.jsonl` | 182 笔 `record_source=11-yijing`：`pnl_pct` 全 0、`entry_price/exit_price` 全 0、`pnl` 为 ±500000/50000 等整齐占位值 | 不可作基线 |
| `22-执行引擎中心/runtime/position_ledger.db` | `fills` 1117 行 `px=0.0`、`fee=0.0`、`realized_pnl=None`；`positions.avg_entry=49999.9999` | 不可作基线 |
| `19-数据访问层/data/dreambuddy_core.db`（云端快照副本） | `tr_trades` 0 行 | 无可用成交 |

`register_baseline.py` 实测输出：`占位数据：全部成交 entry_price=0（模拟/测试账本特征），禁止登记为真实基线`，`rc=2`，未生成 `config/baseline_floors/22-ledger-live.yaml`。

## 行为变更与回滚

- `45-评测系统/config/categories.yaml`：`gate.shadow` 由 `true` → **`false`**（实盘阻断）。部署必须携带有效 `eval_id`，否则 `rc=4` 中止；回滚为改回 `true`（恢复观测模式，不阻断）。
- `45-评测系统/api/cli.py`：无 PG 时 repo 由 InMemory 改为 `FileRepo`（`EVAL_STORE_PATH` 可覆盖，默认 `45-评测系统/data/eval_store.json`），否则跨进程取不到报告。
- `test_gateway.py`：原「默认 shadow=true」断言改为「默认 false」，与新语义一致。

## 验收结论

- [x] A-1 通过：GR-F3 已从「CLI 层」升级为「部署链路实盘卡点」，可复现地拦截无凭证/不优变更。
- [ ] A-2 未完成：登记机制、防伪门禁、真实口径统计均就绪并有测试；**首个真实基线因本地无真实成交数据而无法登记**，不得宣称已有生产基线。
- 需用户决策：提供云端真实成交快照（D5 只读副本）或指定含逐笔/净值序列的真实回测产物，再执行 §A-2。

## 签字

- AI 验收：2026-12-12
- 用户确认：待确认
