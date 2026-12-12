# 执行引擎中心 — 技术设计

> **版本**：v1.1 | **更新日期**：2026-11-18

## 1. 架构设计

TEE 采用分层架构：

```
策略信号 → [协议层 protocol] → [路由层 router] → [算法层 algorithms] → [适配器层 adapters] → 交易所
                ↓                    ↓                   ↓                    ↓
            [契约 contract]      [熔断 kill_switch]  [滑点估计 estimators]  [审计 auditor]
                                     ↓
                               [FAIL-OPEN failopen]
```

### 1.1 核心层 core/

| 模块 | 职责 |
|------|------|
| engine.py | 执行引擎主类，协调各子系统完成订单执行 |
| config.py | 配置加载与校验，支持环境变量覆盖 |
| protocol.py | 订单协议定义（OrderRequest/OrderResponse/Fill） |
| contract.py | 执行契约（前置条件/后置条件/不变量） |
| router.py | 订单路由，根据策略/标的/账户选择交易所 |
| kill_switch.py | 熔断开关，异常时自动停止下单 |
| failopen.py | FAIL-OPEN 降级策略，主路径失败时降级执行 |
| auditor.py | 全链路审计，记录每笔订单的完整生命周期 |

### 1.1.1 根目录公共执行模块

| 模块 | 职责 |
|------|------|
| trade_execution_gateway.py | `TradeExecutionGateway`：统一下单入口（v1.2 契约、幂等、风控桥、审计、落账） |
| position_ledger.py | `PositionLedger`：持仓数量与已实现盈亏唯一真相源（positions/fills/cooldowns） |
| sltp_reconcile.py | 存量持仓 SL/TP 补挂巡检（各域共用，11 交易循环下线后仍兜底） |

### 1.2 适配器层 adapters/

| 适配器 | 用途 |
|--------|------|
| okx_adapter.py | OKX 实盘交易所适配 |
| paper_adapter.py | 模拟盘适配（纸面交易） |
| lark_bridge.py | 飞书通知桥接（下单/成交/异常告警） |

### 1.3 算法层 algorithms/

| 算法 | 策略 |
|------|------|
| direct_market | 直连市价单，追求即时成交 |
| smart_passive | 智能被动单，挂单吃单结合降低滑点 |
| smart_twap | 智能 TWAP，时间加权平均价格执行 |

### 1.4 集成层 integrations/

| 集成 | 说明 |
|------|------|
| v15_integration | V15 马丁策略信号接入与执行 |
| yijing_integration | 易经推理系统信号接入 |

## 2. 关键设计决策

### 2.1 FAIL-OPEN 优先
任何子系统异常时，TEE 降级为基础直连执行，保证交易不中断。熔断开关仅在资金安全受威胁时触发。

### 2.2 审计不可绕过
所有订单必须经过 auditor 记录，审计日志写入 `audit/` 目录（JSONL 格式），用于事后复盘与影子对比。

### 2.3 滑点估计前置
执行算法决策前先通过 slippage estimator 预估滑点，选择最优执行策略。

## 3. 数据流转

1. 策略层产生信号（V15/易经/事件驱动）
2. protocol 层封装为标准 OrderRequest
3. contract 层校验前置条件
4. router 选择交易所与账户
5. kill_switch 检查熔断状态
6. algorithms 选择执行算法（参考滑点估计）
7. adapters 下发到交易所
8. auditor 记录完整生命周期
9. failopen 在任意环节失败时降级

## 4. 异常处理

| 异常类型 | 处理策略 |
|----------|---------|
| 交易所 API 超时 | 重试 → 降级备用交易所 → FAIL-OPEN |
| 滑点超阈值 | 切换被动算法 → 熔断 |
| 审计写入失败 | 内存缓冲 → 后台落盘 |
| 配置缺失 | 使用默认值 → 告警 |

## 5. NN 链 live 执行器（x1_live_executor.py，2026-11-13）

- 输入：50 `runtime/live/outbox.jsonl`（仅 `source=50-nn`、`mode=live`、`shadow=false`、方向非 neutral 的决策）。
- 复核（fail-closed，任一不过即跳过并落 `skips`）：kill-switch → 执行权 `live:50-bypass` → `mandate_id` 非空 → 标的 allowlist（`config/live_symbols.json` 注册表 72 标的 / 9 类，与 40 `asset_classes.py` 的 G1/G2 可交易全集对齐；fx/DXY 无 USDT 永续故排除；文件缺失 fail-closed 仅 `BTC-USDT-SWAP`）→ 单笔名义 ≤ 类别上限（默认 100 USDT；`us_index`/`apac_index`/`us_etf` 300 USDT）、杠杆 ≤3 → 幂等 `runtime/x1_live_processed.json`。
- 定容与仓位额度：13 定容（约权益 10%）经 `risk_bridge.precheck(notional_cap, notional_floor)` 按类别钳制——非指数类低于 100U 抬回（`notional_floor_default=100`），指数/高价 ETF 抬到 150U、上限 300U（`notional_policy=class_floor`）；并发上限 `max_positions_default=12`，50 域请求携带 `position_scope=registry`，bridge 只统计注册表内标的，不被其他域持仓挤占。
- 50 侧声明名义上限（M4-4，2026-11-14）：决策可携带 `notional_usdt`（`run_live` 默认 100，`50_LIVE_NOTIONAL_USDT`）；执行器取 `min(risk_bridge 定容, 声明值)`，**只降不升**，仍受类别 cap 约束。声明值低于标的 `minSz` 时 `_usdt_to_sz` 向下取整为 0，bridge 以 `size_zero` fail-closed 拒单——因此 50 侧把默认对齐到 100U，而非更小的 20U。
- 执行：以子进程调用 22 `executors/live_order_bridge.py`（凭据来自 22 域加密库 `executors/credentials.py`），bridge 负责下单与 SL/TP（OCO）并写 `22/runtime/live_order_audit.jsonl`。
- 账本：`audit/x1_live_fills.jsonl`，扁平字段 `ts/decision_id/source/mode/symbol/direction/confidence/position_pct/venue/order_placed/order_id/fill_px/request/result`。
- dry-run 语义：`--dry-run` 只打印不落 processed，便于重放真实执行。

## 6. live 链路强化（P0-1/2/3 + P0-4，2026-11-14）

### 6.1 13 事前风控接入（risk_bridge.py）

执行器在 `_check()` 复核之后、调用 11 bridge 之前统一走 `risk_bridge.precheck(decision)`：

1. `CapitalControlComponent().evaluate()` 取 `snapshot.total_equity`（真实权益；不可用才回落 `22_RISK_EQUITY_DEFAULT`，默认 10000）
2. 13 `PreTradeGate.check(Signal, RiskContext(total_equity))` 判定；neutral 直接 `NO_DIRECTION`
3. `CapitalAllocatorComponent.get_allocation_advice(base_symbol, "50-nn", equity)` 定容 → `position_usdt`
4. 名义金额 = `min(position_usdt, 100)`；`< 10` 拒单（`SIZING_BELOW_MIN`）

返回契约：`{passed, reason_code, reason, equity, equity_source, notional_usdt, leverage, position_pct, allocator_mode, source}`。
13 模块加载失败 → `RISK_MODULE_LOAD_FAILED`，`reason` 携带真实异常。

**包名隔离**：13/12/14/16/50 都存在顶层 `core` 包。加载 13 时临时把 13 与其 `risk_capital` 路径置顶、摘除并恢复 `core.*`、退出时恢复 `sys.path`，避免 `import core` 命中错误模块。

### 6.2 决策幂等（P0-4）

50 `run_live.py` 的 `decision_id` 由决策时刻改为**证据批次 sha1**（`50-nn|<16hex>`）：同一批 42 证据重复调度得到同一 id，证据集变化才产生新 id。22 的 `processed` 幂等因此生效。

### 6.3 持仓守卫与冷静期

| 守卫 | 触发点 | 行为 |
|---|---|---|
| 持仓守卫 | 真实下单前查 11 `status` | 同标的 `pos != 0` → `symbol_already_open`；查询失败 → `position_query_failed`（fail-closed） |
| 冷静期 | `_check` 之后 | 距上次真实成功开仓不足 `COOLDOWN_HOURS`（默认 8h）→ `cooldown`，写 `last_entry[symbol]` 仅在真实下单成功后 |

两类跳过都会写 `processed`，避免冷静期结束后补执行过期信号。

### 6.4 云端运行

- systemd：`dreambuddy-nn-live-chain.service/.timer`，`OnCalendar=*:02/5:00`，`User=luke`，`WorkingDirectory=/home/luke/dreambuddy`
- 顺序：50 `tools/run_live.py` → 22 `x1_live_executor.py --limit 20`
- 运维：`sudo systemctl start dreambuddy-nn-live-chain.service` 手动跑一轮；`journalctl -u` 查看日志；真实下单记录落 `audit/x1_live_fills.jsonl`
- 回退：在 unit 的 ExecStart 加 `--dry-run` 即回到只读演练

## 7. 统一持仓账本与执行兜底（2026-11-18）

23 域独立运行、11 交易循环（`polling_trader`）下线后，22 承接全部「公共执行」能力：
下单、幂等、落账、SL/TP 补挂、对账与幽灵仓清理。本节描述**当前实现**。

> **2026-11-23 起**：多域归因与 stale 状态以 **§8 五层模型**为准；§7 中“`source` 即归属”“reconcile 负责关闭陈旧行”“ghost 清理写冷却”均为过渡实现，将在 P0-P2 中按 §8 收敛。

### 7.1 PositionLedger（position_ledger.py）

SQLite 单库 `22-执行引擎中心/runtime/position_ledger.db`，可用 `POSITION_LEDGER_PATH` 覆盖。

| 表 | 语义 |
|---|---|
| `positions` | 当前持仓聚合（`inst_id,pos_side` 主键）：`qty/avg_entry/entry_known/realized_pnl/source` |
| `fills` | 追加式成交流水：`action ∈ open/close/reduce/reconcile/reconcile_update` |
| `cooldowns` | 全平冷却（替代 11 `last_close_info`），供开仓侧 `is_in_cooldown()` 查询 |

- 只落账，不做风控与决策；异常由 Gateway 吞掉（FAIL-OPEN），不影响下单。
- `source` 是持仓归属：`23-evolution`/`evolution`/`bcrm`/`strategy`/`event_arbitrage` 归 23 巡检；
  `22-reconciled` 为对账回填；50-NN 链写自己的 source。无 source 的历史手工流水不参与自动校正。
- `apply_partial_close()` 在剩余量为 0 时写冷却；`entry_known=0`（P2 之前的仓）不臆造已实现盈亏。

### 7.2 账本对账 reconcile_ledger()

`TradeExecutionGateway.reconcile_ledger(source="22-reconciled")` 每轮拉取交易所持仓并调用
`PositionLedger.reconcile()`，返回 `{ok,inserted,updated,closed,skipped,...}`：

1. **补缺**：交易所存在、账本缺失 → 插入，`source=<source>`，写 `fills.action=reconcile`。
2. **校正数量**：仅对「受管源」——本对账源、`23-*`、`evolution`、`bcrm`、`strategy`、
   `event_arbitrage`——以交易所数量为准；无 source 的历史手工流水保持不动（幂等测试基线）。
3. **同步均价**：仅本对账源（`22-reconciled`）随交易所 `avg_px` 漂移更新，写
   `fills.action=reconcile_update`；23 自己开的仓保留真实开仓成本。
4. **关闭陈旧行**：交易所已无持仓、账本仍开 → 仅关闭 `source` 以本对账源开头的行，
   `exit_reason=ghost_stale`，避免每轮重复报幽灵仓。**§8 目标态**：reconcile 不再决定关闭，
   23/50 归属行由 janitor 按“时间 + 确认次数”迁移为 stale/closed。

调用方：23 `exit_runner` 每轮（默认 60s）先对账再巡检，因此数量/均价漂移最多滞后一个周期。

### 7.3 幽灵仓清零 close_ghost_position()

`TradeExecutionGateway.close_ghost_position(inst_id, pos_side, exit_px, source="23-evolution", exit_reason="ghost_exchange_flat")`：
交易所已无持仓但账本仍开着时，按传入价（缺省用账本均价）全平并写入 cooldown。`exit_reason` 由调用方归因：

- `exchange_sltp`：23 `exit_loop._resolve_ghost_exit()` 取到交易所真实成交价（SL/TP 或外部平仓的正常回填），
  属预期路径，只做账本对齐；
- `ghost_exchange_flat`：无成交或成交价失真（偏离入场价 >30%），无法解释的账本残留，需人工核对。

23 `exit_runner` 的 `on_ghost(pos, px, exit_reason)` 回调直接透传，保证一次告警后账本归零。
监控侧据此拆分 `ledger_exchange_sltp_24h`（仅观察）与 `ledger_ghost_exchange_flat_24h`（P2 告警）。

### 7.4 SL/TP 补挂 reconcile_sltp()

`sltp_reconcile.reconcile_sltp(okx_client, sl_pct=0.05, tp_pct=0.08,
breakeven_upl_pct=3.0, log_fn=None, audit_path=None)`：

- 逐 inst 查 `get_algo_orders`，只补**缺失的一侧**（已在的一侧传 0），避免重复/覆盖。
- 止损方向必须安全：long 止损 < 当前价，short 止损 > 当前价，否则 OKX 会
  `Order would immediately trigger`。
- 浮盈超过 `breakeven_upl_pct` 时止损上移至保本。
- 审计落 `22-执行引擎中心/audit/sltp_reconcile.jsonl`：每次补挂写明细，**每轮另写一条
  `kind=summary`（patched/skipped/failed/deduped/query_failed/reason）**，无持仓或全部跳过时也留痕，供 15 监控判断巡检新鲜度；
- **失败口径拆分（2026-11-26）**：`failed` 只统计「确认缺保护却没补上」（下单失败/去重撤单失败）；
  `algo` 查询失败（多为 OKX `50011 Too Many Requests`，实测每轮末位 inst 如 AMZN 必现）计入
  `query_failed` 并写 `kind=algo_query_fail` 明细（inst_id/error）。查询失败只代表「保护状态未知」，
  不等于缺保护，因此不再喂 P1，改由 P3 `SltpAlgoQueryFailed` 观察。
- FAIL-OPEN，任何异常只记录不抛。
- 调用方：23 `exit_runner` 每轮入口。11 交易循环下线后这是存量持仓条件单的统一兜底。

### 7.5 职责边界

| 能力 | 归属 |
|---|---|
| 契约校验 / 幂等 / 路由 / 风控桥 / 审计 | 22 Gateway |
| 持仓数量与已实现盈亏真相源、冷却 | 22 PositionLedger |
| 域归属（`domain_positions`/lots）、effective 读口径 | 22 PositionLedger（§8） |
| 对账状态迁移（stale/closed）、breaks 工单 | 15 janitor（写 22 账本 API；§8） |
| SL/TP 补挂、对账、幽灵仓清零（过渡实现） | 22（`sltp_reconcile` + `reconcile_ledger`/`close_ghost_position`）；目标态见 §8 |
| 开仓闸门、定容、平仓决策、sz 解析 | 23 `execution/entry_loop.py`、`execution/exit_loop.py` |
| 最终风控与成交 | 13 `PreTradeGate` + OKX |

22 不感知策略语义；23 不直接调用交易所下单接口，也不写 11 的路径或数据文件。

---

## 8. 多域账本归因（五层模型，2026-11-23 批准）

> 本节是架构口径；完整 DDL、迁移、任务拆解与测试清单见
> [SPEC-LEDGER-DOMAIN-ATTRIBUTION.md](./SPEC-LEDGER-DOMAIN-ATTRIBUTION.md) v0.2（§12 评审记录）。
> 二者冲突时，以本节 + SPEC §10.3 决策为准。
> **实现状态**：截至 2026-11-23 仅完成设计与文档；代码按 P0 → P1 → P2 推进，未完成前 §7 仍是运行事实。

### 8.1 分层

```
L5 消费方   开仓闸门(按域限额)   只读巡检/监控   前端/复盘
              ↑ 只读视图 v_effective_positions / v_domain_positions
L4 状态与异常  verified_at / miss_count / stale_since / status   recon_breaks
L3 事件流     fills(append-only, id 即单调 seq, exchange_fill_id 幂等键)
L2 域子账     domain_positions + position_lots
L1 账户总账   positions(omnibus)
L0 交易所快照  OKX positions + 成交（drop copy 等价物）
```

| 层 | 唯一职责 | 不做什么 |
|---|---|---|
| L1 `positions` | 账户总持仓与已实现盈亏 | 不承载域归属细节 |
| L2 `domain_positions`/`position_lots` | 域份额、批次、域内 FIFO | 不直接对外提供容量口径 |
| L3 `fills` | 全部成交与状态事件的追加流水 | 不允许就地改历史 |
| L4 `recon_breaks` | 对账差异工单与状态迁移证据 | 不做交易决策 |
| L5 视图 | 统一读口径 | 不允许写 |

### 8.2 三条铁律

1. **单一事件流 + 三个受控写入口**：gateway（下单成交）、drop-copy 适配器（他域/交易所侧成交）、janitor（对账状态迁移）。传统金融中 order entry 与 position keeping 分离、在账本层合流，约束点是“账本唯一”，不是“网关唯一”。
2. **归属用子账**：`domain_positions` 记录域份额，`positions.source` 降级为展示字段；一个 `(inst, pos_side)` 同时只允许一个活跃归属域（P1，库层唯一索引），多域共持留 P2。
3. **stale 是一等状态**：只由 janitor 依据交易所快照写入；容量闸门只统计 `v_effective_positions`，禁止读侧自行推测。

### 8.3 状态机与阈值

```
open --(连续缺失≥600s 且确认≥3次)--> stale --(连续缺失≥3600s 或人工确认)--> closed
open --(成交全平)--> closed
stale --(交易所重新出现)--> open
```

- **查询失败 ≠ 缺失**：交易所接口失败只记 `feed_state=degraded`，不累加 `miss_count`。
- **feed 陈旧保护**：janitor 心跳超过 2 个周期，闸门回退原始 `positions(qty>0)` 口径并告警；禁止使用可能为空的 effective 视图放开限额。
- **账务修正不触发冷却**：janitor 关闭 stale 行不写 `cooldowns`；只有真实成交平仓才写冷却。
- 参数存 `ledger_settings`，可按巡检周期调整，不使用固定轮数。

### 8.4 读写口径

| 动作 | 归属 | 约束 |
|---|---|---|
| 开/平仓成交落账 | 22 gateway | 单事务写 fills + L1 + L2；`exchange_fill_id` 冲突即幂等跳过 |
| 他域/交易所侧成交导入 | drop-copy 适配器 | 同一 `exchange_fill_id` 只入账一次；50 域按此并网（决策 A−） |
| 对账补录/状态迁移 | 15 janitor（API 复用 22） | 仅生产云端单实例；每轮写心跳 |
| 容量/子池/限额读取 | 各域闸门 | 只读 `v_effective_positions`；feed 异常按 §8.3 回退 |
| 监控/复盘 | 15 / 3.1 / 19 | 只读视图，不读原始表做容量判定 |

- `reconcile_ledger()` 不再决定关闭；关闭统一由 janitor 按 §8.3 执行并写 breaks 证据。
- 50 域：保留 `x1_live_executor` + `live_order_bridge` 执行路径，按 drop-copy 导入 22 账本；过渡期显式声明不在 22 容量口径内。

### 8.5 落地与验收

| 阶段 | 目标 | 验收 |
|---|---|---|
| P0 | WAL、effective 口径、feed 保护、清理 25 条 ghost、50 口径声明 | 23 子池恢复可开仓；账本合计=交易所持仓 |
| P1 | DDL/回填、domain_positions/lots、drop-copy、breaks + janitor shadow | L1=ΣL2；每个域可独立算 qty/均价/已实现盈亏 |
| P2 | janitor enforce、reservations、50 并网、EOD 对账、指标告警 | 断链自动 stale 且不占容量；并发不超限；每日控制总数一致 |

> **P0 进度（2026-11-23）**：WAL + `busy_timeout`、`v_effective_positions` + 心跳回退、LedgerGuards 切读已完成并通过测试；云端核对账本 9 条 = OKX 9 条，无 ghost 行需清理；janitor（P1）尚未执行。

**禁止**：多域共持却不建子账；任一链路代别域平仓；用监控侧计算的 stale 替代账本状态。

---

## 9. 40 caps 口径与金额兜底（2026-12-12）

口径 A（用户确认，详见 `40-周期神经网络系统/docs/TECHNICAL_DESIGN-macro-constraint.md` §6.1）：`caps.*_pct` = 占账户权益的**名义**比例，消费方禁止乘杠杆。本期在 22 侧落地：

| 项 | 规则 |
|---|---|
| 权益基数 | `x1_live_executor` 调 `live_order_bridge action=status` 取 `total_equity`（OKX `total_eq`），作为 `precheck(equity_override=...)` 传入；**不再**依赖 13 `risk_capital_snapshot`（该值按系统归因聚合，实测 730~3321 抖动） |
| 弹性房间 | `constraint_envelope.apply_exposure_caps`：`cap = 权益 × pct`（不含杠杆），`room = max(0, cap − 已用名义)`，逐项取 min |
| 已用名义 | `positions.notional_usd`（交易所口径）；账本侧统一 `张数 × 均价 × ctVal` |
| 金额兜底 | `EXEC_MIN_ORDER_MODE=22_min`（默认）：`room > 0` 且低于 `max(类别下限, min_margin_usdt × 杠杆)` → 抬到门槛；`room ≤ 0` → `SIZING_BELOW_MIN` fail-closed |
| ctVal | `config/instrument_ct_val.json` 只登记 `ctVal ≠ 1` 的标的；2026-12-12 用 OKX `/api/v5/public/instruments` 全量校验并补齐（BTC=0.01、ETH=0.1 等） |

**已定位的两个口径缺陷（本期修复）**：

1. `instrument_ct_val.json` 缺 ETH/BTC 等登记 → `1.53 张 ETH × 1468.3 × 1.0 = 2246U`（真实 223U），23 域 crypto `used` 虚高 10 倍 → `block_over_quota`；现登记缺失时 `_ct_val` 输出 WARN（每标的每进程一次）。
2. 同一份 caps 在 23 域曾按 `权益 × 杠杆 × pct × allocation` 计算（1095U），与本域 `权益 × pct`（146U）相差 5 倍；现 23 已改口径 A（`leverage=1`、单类归一），两侧数值一致。

