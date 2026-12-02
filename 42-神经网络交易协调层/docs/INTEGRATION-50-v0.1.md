# 42 × 50 集成说明（v0.1 草案）

> 状态：🟡 草案，待评审；不修改 42 SPEC v1.2 冻结正文（2026-11-10 回填云端实测，见 §9）
> 日期：2026-11-07（状态更新 2026-11-10）
> 关联：SPEC-49 v0.14；50-NN主矛盾评估器 SPEC v0.1；ADR-0002

## 1. 目的

明确 42 总线在 NN 闭环链中的角色：**input-only 信号汇聚 + 约束/参数透传**，下游由 50-NN主矛盾评估器消费；42 不做策略判断、不下单。

## 2. 当前落地状态（2026-11-10 实测，main `1867585a`）

- P1-01～P1-07 已完成：SignalBus 持久化/去重/TTL、registry horizon、`DREAMBUDDY_ROOT`、11 子池状态文件、canonical source、ParamGovernor、可观测性、`run_bus`。
- registry 9 源（`registry.yaml` 实测；`11-bcrm` 已于 2026-12-01 退役，下表保留标注）：
  - `43-strategic-extension`（days）
  - `40-cycle`（days）
  - `40-divergence`（days）
  - `23-contradiction`（hours，23 输出镜像）
  - `29-event`（hours，由 23 写入）
  - `11-bcrm`（days，资产类；**已退役 2026-12-01**，战略信号由 `43-strategic` 承载）
  - `11-bcrm-tactical`（hours，D3 每币技术源，已实现）
  - `11-bdsm`（days，每币）
  - `11-washout`（hours，11 子池状态文件）
  - `11-event-arbitrage`（hours，11 子池状态文件）
- 云端 crontab 已设 `ENABLE_11_STATE_ADAPTER=1`，`run_bus` 每 15 分钟运行；实测 `runtime/bus_state.json` 含 43 条信号、7 个源（`29-event` / `11-washout` / `11-event-arbitrage` 无信号）。

## 3. 下游 50 的消费规则

| source | 50 中的角色 | 说明 |
|---|---|---|
| `11-bcrm` | 宏观先验（**已退役 2026-12-01**） | 资产类粒度，不投每币方向票；总线已无此源，50 侧映射保留为休眠向后兼容 |
| `11-bdsm` | 外部证据 | 每币一票；与内部 bridge 同源去重 |
| `11-washout` | reversal 轨 | 不投方向；影响趋势路径 continuation/风险 |
| `11-event-arbitrage` | event_shock 轨（**legacy**；event29 模式停发） | 事件窗口；退役门禁见 `SPEC-20261202-事件源收口` |
| `29-event` | 自环/审计（**legacy**）；event29 模式升为外部事件票 | 默认自环；开关切到 event29 后 1:1 接管 11EA 目标权重 |
| `40-macro-constraint` | 约束（唯一宏观权威） | 只进包络；不产方向 path；`role=constraint`、`family=40-family` |
| `40-cycle` | 约束派生/观测源 | **不再作为方向票来源**；仅作为 40 约束派生输入与观测 |
| `43-strategic` | 宏观因子（shadow） | `role=macro_factor`、`horizon=days`；shadow 解除前不参与裁决权重 |
| `23-contradiction` | 自环/审计 | 23 输出镜像，禁止入裁决 |

### 3.1 P0 开关与口径（2026-12-02）

| 开关 | 默认 | 作用 |
|---|---|---|
| `MACRO_CONSTRAINT_ENABLED` | false | 40 是否生成/发布约束；关闭时 42 不发布 `40-macro-constraint` |
| `MACRO_CONSTRAINT_ENFORCE` | false | 13 是否真正应用 40 caps（false=只记录） |
| `MACRO_CONSTRAINT_PATH` | `40-周期神经网络系统/macro_constraint.json` | 约束文件路径 |
| `MACRO_CONSTRAINT_FAILSAFE` | true | 约束失效时保持上次确认并收紧 |

P0 口径：40 只记录不生效；13 不再读取 `shadow=true` 的 43 包络（止血）；`40-cycle` 退出方向票角色。

### 3.2 事件源自动切换（2026-12-02）

- 唯一开关：`29-事件驱动策略系统/runtime/event_source_switch.json`（`legacy` / `event29`，原子写）。
- 42 侧：`run_bus.apply_source_mode()` 读同一开关；`event29` 下仅把 `11-event-arbitrage` 从白名单剔除，**不改** `registry.yaml`，`ENABLE_11_STATE_ADAPTER=1` 保持不变（washout 仍需要）。
- 自动判定：`50/tools/event_source_auto_switch.py` 在 20 个交易日滚动窗口内 P0/P1 全达标后写 `event29`；cron 已装（`5,20,35,50 * * * *`），端点默认仍 `legacy`。
- 回滚：`event_source_auto_switch.py --rollback` 或移除 cron；42 下一轮即恢复 11EA 发布。
- 详见 `1-ARCHITECTURE/v2/SPEC-20261202-事件源收口-11事件套利退役与29接管-v0.2.md` §7.5/§10。

## 4. 42 的边界（不变）

- 只做输入汇聚、归一化、约束/参数透传；不做策略判断、不下单。
- fail-open；信号侧失败不影响执行侧 fail-closed。
- 不写回子系统状态；23 输出只读镜像（DEC-18）。
- 所有 source 必须带 `horizon`、`signal_id`、`expires_at`；42 只按 `expires_at` 剪枝。

## 5. 与 50 的接口

- 50 只读 `runtime/bus_state.json`；不调用 42 内部函数、不写总线。
- 50 的 source 角色分类/去重规则见 50 SPEC §4；42 不承担去重语义（仅按 `signal_id` 合并）。
- 需要新增字段时，优先放在 `payload`（不破坏 SignalSchema v1）；顶层字段变更需 ADR。

## 6. 11 子池状态写入条件（M5）

- `polling_trader._write_subpool_state()` 只在 `_write_shadow_signal()` 内调用（`polling_trader.py:6785/6810`），即**仅被执行权限拦截的开仓意图**才落盘。
- 若 11 对 washout/event-arbitrage 有 live 执行权，信号会被执行而不是写状态文件 → 42 无源、50 无输入。
- R0 要求：11 子池配置为 signal-only / authority 可拦截；否则相关标的的 50 输入标记 unavailable（fail-open），不得把“8 源”当既成事实。

## 7. D3 技术源（M2）

- 原 8 源中没有每币技术源（`11-bcrm` 是资产类）。
- `11-bcrm-tactical` 已实现并注册（hours，11 `_last_bcrm2_result` 每币快照 + 42 只读适配器）；云端实测已产出 26 条信号。
- **2026-12-02 更新（P0-2）**：11 交易循环退役，`11-bcrm-tactical` 已从 42 总线源退役（registry/run_bus/适配器移除，commit `4baf601369`），本节仅作历史记录。

## 8. 待办（R0）

1. ~~打开 `ENABLE_11_STATE_ADAPTER=1`~~（云端 crontab 已开启）；~~待验证 washout/event-arbitrage 信号 TTL 与去重，并确认 11 子池 authority 配置~~（2026-12-02：随 11 退役不再适用）。
2. ~~`run_bus` 调度上线~~（云端每 15 分钟）；~~待补资源基线与空 bus 告警验证~~（2026-12-02：资源基线已重跑 `50/runtime/resource_baseline/resource_baseline_20261202.json`；空 bus 告警 `MainNNBusEmpty` 已上线 15 Prometheus rules，commit `9560dbf5be`）。
3. 验证 10 源共存与源计数指标；补齐 `29-event` / `11-washout` / `11-event-arbitrage` 无信号原因（2026-12-02：11 两源随退役关闭，剩余源缺口以 15 `BusSourceMissing`/`main_nn_bus_sources_ok` 监控为准）。
4. ~~为 50 提供只读快照（bus_state + 源健康度），不新增写接口~~（已完成，commit `3d7987524b`：子池信号落盘 + `prune_stale_signals` + `load_source_health` 只读快照）。

## 9. 云端实测状态（2026-11-10）

| 链路 | 状态 | 证据 |
|---|---|---|
| 42 `run_bus` 调度 | PASS | crontab `*/15`；`runtime/bus_state.json` 最新 2026-11-09T16:15Z |
| 42 信号内容 | PASS（7/10 源） | 43 条信号：40-cycle/40-divergence/43/23/11-bcrm/11-bdsm/11-bcrm-tactical |
| 40 → 42 新鲜度 | **FAIL** | `40-cycle` payload `state_generated_at=2026-10-26T04:48:54Z`；40 产出物 mtime 2026-11-05；适配器无 staleness 闸门，仅 `expires_at=now+24h` |
| 42 → 43 | PASS（降级） | 43 每 30 分钟发布；F&G 不可用（cron 无 PG 密码 + SQLite 无 `records` 表），fail-open |
| 50 消费 | **NOT DEPLOYED** | 云端 `50/runtime/` 仅空目录；生产代码无 import 50；无 systemd/cron |

结论：42/43 自身在跑，但上游 40 断流且 50 未接入，端到端 NN 闭环**未畅通**。

## 10. 云端复测（2026-12-02，main `18e9e226b5`）

| 链路 | 状态 | 证据 |
|---|---|---|
| 42 `run_bus` 调度 | PASS | `bus_state.json` generated_at=2026-12-01T18:45Z，signal_count=42 |
| 50 影子/live 链 | PASS | cron：run_shadow 每 15min、shadow_contradiction 每 15min（`50_CONTRADICTION_SHADOW=1`）、nn-live-chain timer 每 5min |
| 50 → 48 决策样本回流 | PASS（存量） | `48/events/training_events/train_50_decisions.jsonl` 46069 条；最新样本 ts=2026-11-28（同批证据 decision_id 幂等去重，非断链） |
| 48 反馈网关产物 | PASS | 2026-12-02 起 gateway 每小时 cron（:20）刷新 `nn_feedback/40_feedback.json`；实测 7.1s / 回填 56k 决策、46k→56k 事件幂等 |
| 50 → 48 训练样本（C2 持续消费） | PASS | `training_ingest` 每日 05:00 消费 `training_events/`，产出 `training_samples/nn50_samples.jsonl`（33k 样本，二次运行 append 0） |
| 产物新鲜度告警 | PASS | 15 `nn_feedback` TTL 收紧至 2h、新增 `nn50_samples`（26h），实测 age 3.8s / 93s 均未触发 |
| washout 覆盖率监控 | PASS | 15 指标 `main_nn_shadow_washout_coverage=0.5185`、`washout_insufficient_ohlcv=19`；告警 `MainNNShadowWashoutCoverageLow`(<0.5) 已加载未触发 |
| D3 on-demand shim | **OBSOLETE** | 42 `task_dispatcher.py` 有实现但生产无 dispatch_tasks.jsonl；11 退役后 on-demand 前提失效，需按新架构重定义或关闭 |
| 事件源自动切换 cron | PASS（待达标） | `deploy/ops/install_event_source_autoswitch_cron.sh` 已装；首跑 `compare_rc=0 switch_rc=0`，`action=no_op`，`mode=legacy`，开关文件未生成 |

结论：42→50→22 主链与 50→48 样本回流已通；C2 持续消费于 2026-12-02 接线完成（gateway 每小时 + ingest 每日消费 nn50）。

**40_daily 挂起事件复盘（2026-12-02）**：12-01 那轮日更并非失败，而是卡在 `refresh_48_feedback.py` 9h49m（78.6% CPU）——该步复用 `backfill_from_decisions`，旧实现逐条重读目标事件文件（O(n²)），随 decisions.jsonl 增至 122MB/56k 行后单次耗时从 8h 涨到 >16h 直至跑不完。修复：`bf08e27687` 改 O(n) 流式回填后，该步 7.7s、`consume_48_feedback` 2.0s；补齐两步后 `nn_feedback_consumption.json` 已刷新（dual_read consistent=true, n_events=56172），已补推 `push_job.sh 40_daily success`，40 侧 stale 告警清除。

## 11. 43/BDSM 逐币接线审计（2026-12-02，main `c3fe63f024`）

| 源 | registry | 云端总线实测（06:15 批次） | 备注 |
|---|---|---|---|
| 43 逐币 | `43-strategic` | `strategic_extension` **23 条** | 读 `strategic_extension_signals.jsonl` 优先；此前云端无 JSONL，仅有 1 条旧单文件 |
| BCRM2.0 | `11-bcrm-tactical` | **5 条** | 战术级 D3，逐币覆盖非全池 |
| BDSM | `11-bdsm` | `bdsm` **10 条** | 旧别名，50 归一到 `11-bdsm` |

- 43 逐币发布已接入 40 日更（`43/scripts/publish_per_token.py`，fail-open）；云端实测 23/24、`max default_ratio=0.08`。
- 总线仍输出旧别名 `strategic_extension` / `bdsm`；`CANONICAL_SOURCES` 与 50 别名表已覆盖，功能等价，严格 canonical 需启用 `SOURCE_ALIAS_MODE=1`。
- 43 用 `BTC/USDT`、11 用 `BTC-USDT-SWAP`/`BTC`；50 碰撞分组已归并，实测 BTC 三源 `collision conflict=true`。
- 50 决策日志已补记 `symbol/weight/source_share/family`，可直接审计权重是否生效。