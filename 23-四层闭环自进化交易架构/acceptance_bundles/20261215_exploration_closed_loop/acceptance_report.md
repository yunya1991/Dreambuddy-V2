# 23 域探索模式闭环修复 — 验收报告

- 日期：2026-12-15
- SPEC：`.trae/specs/23域探索模式闭环修复/spec.md`
- 任务：`.trae/specs/23域探索模式闭环修复/tasks.md`
- 关联 commit：无；本轮未 commit、未 push、未部署。
- 验收结论：**TR10.4 已按自身范围单独签署（AC-8=2、AC-9=2）；整体 SPEC 发布验收仍未关闭。** 112 笔真实历史平仓已完成双次重放，云端备份及最新代码的隔离迁移/恢复已通过；不得据此宣称云端灰度、新 ID 生产覆盖、生产原库恢复或真实 FTC 阈值批准通过。

> **2026-12-16 最终发布增补（优先于下文旧表述）**：TR10.4 已按 **AC-8=2、AC-9=2** 单独签署，状态 `FINAL_CLOSED_FOR_THIS_ITEM_ONLY`，见 `final_ac/TR10.4_signoff.json`。当前补丁 SHA256 为 `e7a9ade657470fa67a32dab1c9338e64c2f87b8ab5c7a05e2f592e8234e7c020`，恰好覆盖 47 个声明文件；已在全新 `git archive HEAD + git apply` 树验证可应用，并与工作区 47 文件逐字节一致。最终树 `clean_release_v2_138.log`、`clean_release_v2_73.log`、`clean_release_v2_compat.log` 分别为 **138 / 73 / 28 passed，exit 0**，B-001/B-003 均 exit 0；44 个任务 Python 文件编译通过。旧 SHA `a9ebaac6…322b2` 对应的干净树漏了最后两处 AC-9 decision-store 编辑，已作废；源码未因此再次改变。
>
> 112 笔真实历史 close/reduce fill 已双次重放，全部 `unattributed`、0 学习/0 下单；云端备份已完成，并在云端 `/tmp` 完成在线恢复、重复读取及第二次备份恢复，最新代码另在本地副本完成迁移/恢复。**生产原库未恢复、未迁移，服务未重启。** 11 域首轮 256 文件汇总为 2451 passed / 94 failed / 2 errors / 2 skipped（另有 1 个 skip-only 文件）；对 23 个首轮非零项做同环境 HEAD A/B，失败签名差异为 0、最终树独有失败为 0，但 22 项仍在两端非零，故 **11 域不是全绿，TR10.1 未关闭**。最新 G4 为 BTC ATR20=3868.0、分位 **91.62% > 90，exit 4**，仍禁止部署。FTC 真实样本 N=0，候选策略保持 `enabled=false / NOT_APPROVED_FOR_REAL_TRANSITION`。未 commit/push，未云端灰度；整体 SPEC 与其他 AC 仍未签字。详见 `final_ac/final_release_manifest.json`、`final_ac/regression_11_isolated.json`、`cloud_drills/backup_restore_cloud_tmp.json`、`final_ac/g4_final_latest.json` 和 `final_ac/ftc_threshold_decision.json`。

## 1. 五维证据矩阵

| 维度 | 状态 | 证据 | 边界 |
|---|---|---|---|
| 症状/功能复测 | ⚠️ 本地通过，生产未复测 | `repro_after.log`：`observed=AC2_AC5_AC5a_AC9_LOCAL_TEMP_DB_PASS`、`repro_exit=0`；成功/失败链 JSON | 仅临时 SQLite 与构造订单事件；云端部署后原症状复测未做 |
| 日志/可查询证据 | ✅ 本地通过 | `audit_success_chain.json`、`audit_failure_chain.json`、`audit_daily_summary.json`；含 allocation、finalize、learning、ε、pending、sampling | 不是云端运行日志；生产 trace/指标尚未采集 |
| 回归 | ✅ 定向通过；⚠️ 全量未关闭 | `core_tests.log`：**247 passed**，exit=0；`test.log`：18=7、22=21、11 guard=2、11 construction=1，均 exit=0；kill-switch=3；`additional_contract_tests.log`：decision signal + tight coupling=34 passed | 247 是 12 个相关测试文件集合，不是 23/22/11 全量；handler 全文件仍有 4 个既有失败，未在本轮重跑 |
| 影响面 | ⚠️ 任务范围通过，全调用方未核完 | `changed_files.txt` 47 个任务文件；`fix.diff`；Ruff、B-001/B-003、`git diff --check` 通过 | 工作区有大量其他任务改动；未纳入 GR-F5、纯格式化 materializer、无关测试导入及行情数据 |
| 边界/负面场景 | ✅ 已列场景通过；⚠️ 真实锁竞争/磁盘满未注入 | `boundary_tests.log`：8 passed；`failure_injection_tests.log`：5 passed、pytest_exit=0；覆盖未收盘 K 线、秒/毫秒、旧库迁移、重复 allocation、非法 case 数、副本零写入、模拟 locked 后恢复 | 未做真实磁盘满/SQLite 锁竞争注入，未做云端备份恢复 |

## 2. 本地实际复测结果

临时库中的 `up-accept-success`：

- 同一首次快照连续读取 10 次，`ftc_id/epsilon_ftc/signal_ri` 不变；
- 绑定 `exec-accept-1`，两次 allocation 分别为部分平仓与最终平仓；
- 部分平仓后 `try_finalize()` 返回 `None`，最终平仓才产生唯一 finalize 事件；
- 净已实现 PnL=8.0（已扣 allocation fee），ESS 从一次注入失败恢复为 learned，ε 为 done；
- FTC 独立方向评价 due=1/evaluated=1，`n_live_direction=1`；
- 采样为 `target_bucket_first_closed`，target=1700003900、bucket open=1700003600、bucket close=1700007200、actual_elapsed_min=115。该值是目标桶收盘相对决策时刻的真实间隔，不是 60 分钟精确价格。

失败/未归因链：

- `up-accept-unlearned` 因 `missing_ess_id` 为 skipped，`counts_as_case=false`；
- `fill-unattributed-99` 以 `attribution_unavailable` 进入 pending；
- 日汇总：decisions=2、finalized=2、learned_cases=1、realized_pnl=7.0、attribution_unavailable=1、unresolved_attribution_pending=1；
- SQLite `integrity_check=ok`。

首次证据脚本因调用不存在的 `record_unresolved_close_fill` 在业务断言前失败，已在 `repro_after.log` 保留说明并改用实际接口 `record_close_attribution_issue` 全新临时库复跑；最终 observed 标记来自第二次完整执行。

## 3. AC / TR 状态

状态含义：**本地通过**不等于生产验收；**部分**表示仍有明确未覆盖子项；**未关闭**是发布门禁。

| 项目 | 状态 | 证据与缺口 |
|---|---|---|
| AC-1 决策 ID 与首次快照 | 本地通过 / 生产待验 | 首次快照不可变、重试恢复、upstream/execution 分离有测试和实际链；生产 N10→订单字段覆盖率未测 |
| AC-2 部分平仓与幂等 | 本地通过 | 逐 lot allocation、重复 allocation、部分只累计、最终一次 finalize、重启/乱序测试包含在 247 项 |
| AC-3 快照缺失/存储故障恢复 | 部分 | 指定快照、pending 补偿、cursor 不跳过、损坏状态显式 unavailable，以及模拟 `database is locked`/ε 暂时失败时主链继续和稍后补偿均有测试；真实 SQLite 锁竞争/磁盘满注入与云端备份恢复未完成 |
| AC-4 净 PnL、VWAP 与全链路回归 | 部分 | 22 净 PnL、VWAP 方向、18 K 线顺序和兼容测试通过；22/23/11 全量及所有调用方未完成 |
| AC-5 ESS/ε 学习闭环 | 本地通过 / 生产待验 | 失败补偿、重复学习防护、ε 幂等、缺 ess_id 不计案例；生产 pending 恢复未演练 |
| AC-5a admission ε 与案例数 | 本地通过 | RI 边界 0.50/0.60/0.70、ε 0.30/0.20/0.10/0.05、unknown/负数/非数字=0、低于 0.50 只 shadow |
| AC-6 FTC 证据与生命周期 | 部分 | 在线方向/执行分离、horizon 证据、旧库迁移、max 门槛和副本 shadow 已通过；真实阈值/评分公式/观察期未批准，未接生产定时迁移 |
| AC-7 默认 shadow、RI/仓位不变 | 本地通过 / 灰度未做 | 默认关闭、kill-switch、track sizing 默认 false、订单配额测试通过；云端订单金额基线与灰度未做 |
| AC-8 22 真实账本与未归因补偿 | 本地临时账本通过 / 云端未关闭 | FIFO/allocation 和恢复测试通过；云端无新列/表，546 lots 等历史数据不可归因，未回填 |
| AC-9 审计与指标 | 本地通过 / 云端未关闭 | CLI 成功/失败链和 summary 已实际查询；云端结构化 trace、指标和故障告警未验收 |
| TR10.1 定向测试与静态检查 | 通过 | 247 核心 + 兼容/kill-switch/边界；Ruff、B-001/B-003、diff check |
| TR10.2 旧快照/历史重放 | **未完全关闭** | 仅完成覆盖率审计；202 个是当前币种快照，不是 202 笔历史交易，未做完整历史平仓事件重放，禁止猜测回填 |
| TR10.3 云端 shadow 灰度 | **未关闭** | 用户选择暂不部署；无云端 migration、新 ID 覆盖率、订单基线差异或 kill-switch 演练 |
| TR10.4 独立终验 | **代码聚焦复核完成；最终 AC 未签字** | 前两轮 P0/P1 已关闭；第三轮发现的 NaN P2 已修复并经原复核者确认，最终 P0/P1/P2=0，见 `focused_review.txt`。这不替代全量回归、生产证据和最终 AC 独立验收 |

## 4. 云端只读事实

详见 `cloud_readonly_audit.json`、`cloud_runtime.txt`。本次会话观察：

- HEAD `6ac93e2a2`；entry23/exit23 active；
- 22 账本 quick_check=ok，546 lots、11 open、271 个非空 execution decision ID；
- 无 `upstream_decision_id` 列、无 `fill_lot_allocations` 表；
- 202 个顶层币种快照，22 个 decision_id 非空，20 个 ess_id 非空，20 个两者非空；
- 全部通过 SQLite `mode=ro`/文件读取完成。未迁移、未回填、未写入生产、未重启、未部署。

生产计数会随成交和快照更新变化；早些时候的 544/10/270 与 23/21 是不同时间点，不矛盾，也不是固定基线。

## 5. 备份/恢复与回滚边界

- 已完成：临时 SQLite online backup、恢复重开、重复 migration、terminal ε 与 unresolved 队列保留、`integrity_check=ok`；`PRAGMA user_version=0` 后旧代码只读视图仍能看到新表。
- 后续已完成（优先于本条旧状态）：云端 `.backup`、备份 SHA/属主路径核验、云端 `/tmp` 在线恢复与重复读取、第二次在线备份恢复均通过；最新代码在本地备份副本完成迁移/恢复。未完成的是生产原库恢复、生产迁移、真实服务回滚及备份保留策略验证。
- 代码回滚不等于删除新表：新增列/表保持向前兼容；本轮没有在生产执行任何 migration。

## 6. FTC 候选阈值状态

`candidate-online-shadow-v1` 仅用于 `review_on_copy()` 副本评审，`enabled=false`，未获真实迁移批准。完整数值见 ARCH v0.19 §18.4。

`shadow=True` 只产生 `shadow_would_promote/shadow_would_demote` 与 `would_promoted/would_demoted`，不改内存或数据库轨道、不写 `ftc_track_transitions`。旧统计把非 discard 目标都计入 promoted（包括 exploit→mixed），必须结合 `to_track` 解读。

实际 CLI 冒烟见 `lifecycle_review_cli.json` 与 `lifecycle_review_cli_evidence.json`：临时源库执行前后 SHA-256 均为 `f538a1ac4d956b756bf2ac237371061d754225a3a497d99a2cfbb7b6af3ba599`，空库返回 0 条建议；未向源库安装 policy。

## 7. 已知无关/既有失败

以下来自前序执行记录，本轮未将其作为新回归结论：

- `test_kline_event_handler.py` 全文件此前 65 passed / 4 failed，失败与 HEAD 基线同名（phase2 auto execute、macro None/shadow/live）；本轮仅运行相关定向节点。
- `test_data_pipeline.py::test_sentiment_field` 在大套件顺序污染时失败；禁用 29 域新闻回写可恢复，不修改 29 域。
- `test_evolution_exit_loop.py::test_close_size_unknown_does_not_dispatch`、22 registry notional cap、22 paper cancel 受外部行情影响等既有问题。
- 23 全量收集存在 `calc_drawdowns`、`calc_sharpe` 两个既有 import error；全量测试曾在约 61% 后停滞。本轮没有无超时重复全量等待。
- 文档链接 629 个、断链 1 个，仍是未修改的 `docs/CHANGELOG.md:15 → ../../scripts/backfill_deribit_dvol.py`，未顺手修复。

## 8. 发布前仍需的授权/动作

1. **G4 当前禁止部署**：2026-12-16 01:29:40（本地记录时间）最新复查 BTC ATR20=3868.0、分位 91.62% > 90%，exit 4（`final_ac/g4_final_latest.json`）；早先 96.80% 的记录保留在 `g4_final.log`。等待合法低波动窗口；不得使用 `--allow-stale`、换标的或非 P0 hotfix 绕过。另需用户明确批准 commit/push 后，才能走 GitHub → 云端三段式同步。
2. 云端已有生产备份 `exploration_loop_20261215_231554`；最新代码只在本地 `/tmp` 的备份副本完成 migration/restore。生产部署时仍须重新确认备份，由正确属主执行幂等 migration 并记录 before/after；尚未对生产原库执行迁移或恢复。
3. 云端 shadow/observe 灰度未执行：部署后核对新入口 upstream→execution→allocation→settlement ID 覆盖率、实际订单金额与主链 RI 基线、kill-switch、pending/补偿队列。旧事件 0 归因不能替代新事件覆盖率。
4. **112 笔真实 23 域 close/reduce 历史 fill 已双次重放**：82 close + 30 reduce，全部 `unattributed`、0 allocation、0 学习、0 FTC/ESS 写入、112 个唯一 pending；第二次重放无重复副作用，见 `cloud_drills/history_replay_112.json`。未对 202 份当前快照做“交易重放”，也未猜测回填。
5. 云端侧 `/tmp` 在线备份/读取与本地最新代码副本 migration/restore 均已通过；真实 SQLite 锁竞争、磁盘满注入、云端生产原库恢复和回滚仍未做。
6. **FTC 真实样本不足**：云端未发现新链路 `exploration_decisions`、`ftc_definitions` 或在线统计 DB，真实方向/执行 N=0。`candidate-online-shadow-v1` 继续 `enabled=false`、`candidate_not_approved_for_real_transition`；不能基于空库批准真实阈值、评分公式或观察期。用户若要在无样本下批准，必须单独书面承担风险。
7. **TR10.4 已单独签署**：最终独立复核 AC-8=2、AC-9=2，未见新 P0/P1；签署仅限该任务，不代表 TR10.1/TR10.2/TR10.3、AC-6 或整体 SPEC 通过。其他 AC 的关闭或临时豁免仍需逐项证据/用户确认。

## 9. 影响面与提交边界

`changed_files.txt` 是本报告收集的 47 个任务文件；`fix.diff` 由这些已跟踪文件的工作区差异和新文件对 `/dev/null` 的差异组成。`.trae/specs/...` 被 `.gitignore` 忽略，未进入补丁；验收包本身也未加入 `fix.diff`。

未纳入：GR-F5 `reverse_case_store.py`/其测试与 `gr_f5_adapter.py`、`materializer.py` 的纯类型格式化、`test_case_library_persistence.py` 的无关 pytest 导入、18 域其他采集器/数据归档、运行期 DB、其他 SPEC/报告。它们仍保留在原工作区，不能在后续提交时被 `git add -A` 意外带入。
