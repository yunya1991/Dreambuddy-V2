# 执行引擎中心 — 变更记录

## v1.10.5（2026-12-12）— 方案A：单笔 200–500U、保证金下限 40U、杠杆 3x

- 注册表 `config/live_symbols.json`：`min_margin_usdt` 100→**40**（使 5x 时最小单仍为 200U，而非被抬到 500U）、`notional_floor_default` 100→**200**、`max_notional_default` 300→**500**、类别上下限同步 500/200。
- 效果：`22 最小单 = max(200, 40×3=120) = 200U`；单笔名义带宽 200–500U，配合 40 方案A 的 gross 50%（≈1371U）可并发 6–7 笔。
- 测试：新增 `tests/test_risk_limits_plan_a.py`；`test_x1_live_executor.py` 同步新上限/下限与 200U 兜底期望。

## v1.10.4（2026-12-12）— 40 caps 口径 A：权益基数与 ctVal

### 修复
- **权益基数**：`x1_live_executor` 改用 `live_order_bridge action=status` 新增的 `total_equity`（OKX `total_eq`）作为 `precheck(equity_override=...)`，不再依赖 13 `risk_capital_snapshot`（按系统归因聚合，实测 730~3321 抖动，把 `权益×pct` 整体缩小数倍导致 40 弹性 room 恒为 0）。
- **ctVal 登记缺失**：`config/instrument_ct_val.json` 用 OKX `/api/v5/public/instruments` 全量校验并补齐（BTC=0.01、ETH=0.1、BCH/ETC/FIL/INJ 0.1、ENA/JUP/ONDO/SEI 10、TRX 1000、BONK 100000、FLOKI 100000、SHIB 1000000 等）。此前 ETH 按 1.0 计算，`1.53 张 × 1468.3 = 2246U`（真实 224.6U），使 23 域 crypto `used` 虚高 10 倍触发 `block_over_quota`。
- `position_ledger._ct_val`：未登记标的按 1.0 计算时输出 WARN（每标的每进程一次），避免漏登记静默放大名义。

### 测试
- 新增 `tests/test_instrument_ct_val.py`（4 项）：配置契约、大小写、ETH 名义非 10 倍虚高、未登记告警一次。
- `test_macro_elastic_22.py` / `test_x1_live_executor.py` / `test_ledger_notional_ct_val.py` / `test_risk_bridge_direction_bias.py` 全绿。

### 关联
- `22-执行引擎中心/docs/TECHNICAL_DESIGN.md` §9；`40-周期神经网络系统/docs/TECHNICAL_DESIGN-macro-constraint.md` §6.1

## v1.10.3（2026-12-01）— 平仓告警去重与测试隔离

### 修复
- **测试误发飞书**：`tests/test_event_veto_close.py` 的 `_executor` 在 `alerts=None` 时把 `alert_fn` 传成 `None`，触发执行器默认飞书通道，跑测试会真实发送 `EG-TEST-22` 平仓卡片。现统一注入记录器，测试不再触达飞书。
- **同一持仓重复平仓/刷告警**：`event_veto_close.py` 新增成功平仓注册表 `runtime/event_gate_close_registry.json`；同一 `decision_id` 且仓位数量、开仓价未变化时永久跳过（不再仅依赖 5min 内存窗口），仓位变大或开仓价变化视为新仓允许再平。
- 新增测试：`test_does_not_reclose_same_position_after_window`、`test_recloses_when_position_size_or_entry_changes`；原 `test_recloses_after_window` 按新语义替换。

## v1.10.2（2026-11-30）— 29 事件门禁接入（veto 消费 + reduce-only 平仓）

### 新增
- `event_veto.py`：统一只读消费 29 VetoState（fresh/hold、mode=live、方向冲突），`EVENT_VETO_ENFORCE=0` 应急关闭，`deny_reason` 带 `event_ids`。
- `event_veto_close.py`：事件门禁平仓执行器——撤 SL/TP → 提交前复核持仓（`closed_by_sl` 跳过）→ 网关提交 → 5min 幂等 → 失败重试 1 次（3s）→ `event_gate_closes.jsonl` 全量留痕 + 飞书告警；`29_EVENT_GATE_KILL` / `runtime/EVENT_GATE_KILL` 应急开关；CLI `--live/--loop`。

### 修改
- `trade_execution_gateway.py`：`_submit_impl` 在执行权校验前插入 `_event_veto_denied`（仅 `source=50-nn` 且 `action=open`，命中 `EVENT_VETO_29`）；`_place_order` 在客户端支持时透传 `reduce_only`。
- `x1_live_executor.py`：`_check` 增加真实 live 链路的 `EVENT_VETO_29` 兜底。

### 测试
- 新增 `tests/test_event_veto_gate.py`（10 项）、`tests/test_event_veto_close.py`（9 项）；关联套件通过。

### 关联
- `29-事件驱动策略系统/docs/SPEC-29二层门禁与新闻驱动-v0.1.md` §4.1 / §6

## v1.10.1（2026-11-23）— 账本 P0：并发底座 + effective 读口径

### 修改
- `position_ledger._connect`：开启 `journal_mode=WAL`、`synchronous=NORMAL`、`busy_timeout=5000`。
- `position_ledger`：增量迁移 P0 schema（`seq/verified_at/stale_since/miss_count/status`）、`ledger_settings`、`ledger_heartbeat`、`v_effective_positions`；历史已平行迁移为 `closed`。
- 新增 `mark_verified` / `heartbeat` / `heartbeat_age_seconds` / `list_effective_positions`；心跳缺失或过期时回退 raw `positions(qty>0)`。
- `TradeExecutionGateway`：新增 `list_effective_positions`；`reconcile_ledger` 成功后刷新 verified 与心跳。
- 23 `LedgerGuards` 优先读 effective 口径；`entry_runner` 市场维度改用 effective 持仓。

### 测试
- 新增 `tests/test_position_ledger_p0.py`（7 项）；`test_ledger_guards.py` 新增 effective 优先级用例；22/23 相关套件通过。

### 说明
- P0-3 云端只读核对：账本 9 条 open 与 OKX 9 条逐 `inst/side/qty` 一致，无 ghost 行，未删除任何数据；P1（domain_positions/lots/drop-copy/janitor）未开始。

## v1.10.0（2026-11-23）— 多域账本归因五层模型（设计批准）

### 新增
- `TECHNICAL_DESIGN.md` §8：五层账本模型（L0 交易所快照 / L1 positions / L2 domain_positions+lots / L3 fills 事件流 / L4 状态与 breaks / L5 只读视图）。
- `docs/SPEC-LEDGER-DOMAIN-ATTRIBUTION.md` v0.2：完整 DDL、gateway/巡检改造点、P0-P2 任务拆解、测试清单与评审记录。

### 决策
- 归属以 `domain_positions` 为准，`positions.source` 降级为展示字段。
- stale 落库：连续缺失 ≥600s 且确认 ≥3 次转 stale，≥3600s 转 closed；查询失败不计 miss；feed 停摆回退 raw 口径。
- 单一事件流 + 三个受控写入口（gateway / drop-copy / janitor），`exchange_fill_id` 幂等。
- 50 域走 drop-copy 并网（A−），保留其执行路径；P1 过渡期显式排除在 22 容量口径外。
- janitor 进程归属 15 中台，账本写 API 复用 22；账务修正不写 cooldown。

### 说明
- 本次仅设计与文档变更，无运行时代码改动；§7 现有实现继续有效，代码按 P0 → P1 → P2 收敛。
- 评审发现 10 项（含 3 项 P0）：见 SPEC §12。

## v1.9.4（2026-11-20）— 移除 MULTI 占位标的

### 修复
- `executors/domain_clients.shadow_decision`：`inst_id` 为空时直接 `ValueError`，不再回退为 `symbol="MULTI"`
  （v1.2 symbol 正则只接受 `*-USDT-SWAP` 或 `MACRO`，占位符会产生契约违规与伪订单）。
- `executors/domain_clients._submit_via_gateway`：无标的时 fail-closed 返回 `{"ok": false, "error": "inst_id_required"}`，
  不再向网关提交单笔决策；`decision_id` 同步移除 MULTI 兜底。
- `executors/domain_clients._shadow_check`：无标的（如 `cancel_algo` 全撤）跳过单笔影子校验。
- 测试：`tests/test_domain_clients_contract.py` 新增 3 项（fail-closed / 影子跳过 / 空标的拒绝）。

## v1.9.3（2026-11-20）— 执行层决策补齐 v1.2 契约

### 修复
- `executors/domain_clients.shadow_decision`：补齐 v1.2 顶层 `ts/horizon/risk_exposure_hint/mode` 与 `payload` 12 字段
  （缺省 `unknown/0/{}`，`position_tier=none` 标识执行适配层来源），消除 22 网关
  `GatewayContractViolation`(P1)：此前止损/止盈单每轮巡检都因 `'ts' is a required property` 记录违规。
- `executors/domain_clients._submit_via_gateway`：`payload` 改为合并写入，限价 `px` 从根节点移入 `payload.px`
  （`FinalDecisionSignal.from_dict` 已支持回退读取，执行行为不变）。
- 测试：`tests/test_domain_clients_contract.py` 新增 v1.2 Schema 全量校验，覆盖 stop_loss/take_profit/open。

### 验收
- 本地 22 相关测试 44 项通过；云端发布后观察 `dreambuddy_contract_violations_1h` 归零。

## v1.9.2（2026-11-18）— 23 域决策 px 空值契约修复

### 修复
- `executors/domain_clients._submit_via_gateway`：`px` 仅在非空时写入决策根节点。v1.2 契约根节点无 `px` 字段，
  止损/止盈单此前每轮都带 `px: null`，导致 `contract_violations.jsonl` 持续写入
  `Additional properties are not allowed ('px' was unexpected)` 并触发 `GatewayContractViolation`(P1) 告警。
- 新增 `tests/test_domain_clients_contract.py` 2 项：止损/止盈决策不含 `px`；开仓决策保留限价 `px`。

### 验收
- 云端重启后（2026-11-18 14:56 CST）连续 6 分钟无新增违规（此前约每 70s 一条）。
- 补充（17:10 CST）：止损/止盈决策由 `dreambuddy-exit23` 产生，**仅重启 entry23 不够**；重启 exit23 后 09:02Z 起无新增，`contract_violations_1h` 归零需等 1h 窗口滑出。

## v1.9.1（2026-11-14）— 50 声明名义上限接入（M4-4 小额灰度）

### 新增
- `x1_live_executor`：读取决策 `notional_usdt`（或 `payload.notional_usdt`），与 13 定容取 `min(…, 声明值)`，**只降不升**；声明值仍受类别 cap 与标的 `minSz` 约束（`size_zero` fail-closed）

### 说明
- 不改变 v1.9 的类别 floor/cap 语义（floor 在 `risk_bridge.precheck` 完成）；50 侧默认声明 100U，与 `notional_floor_default` 对齐
- 对账字段：`audit/x1_live_fills.jsonl` 的 `request.notional_usdt` 可反查实际下单名义，供 `50/tools/live_attribution.py` 归因

## v1.9（2026-11-15）— 方案 C：仓位额度分域 + 指数类名义抬升 + 吞吐恢复

### 新增
- `live_order_bridge._count_positions(positions, scope)`：`position_scope=registry` 时只统计注册表内标的，50 域额度不被其他域（AAOI/NBIS 等非注册表持仓）挤占
- `live_order_bridge._max_notional_for()` / `x1._notional_cap()`：按类别名义上限（`us_index`/`apac_index`/`us_etf` 300U，其余 100U）
- `risk_bridge.precheck(notional_cap, notional_floor)`：指数/高价 ETF 的 13 定容贴 minSz 时抬到类别下限 150U，返回 `notional_policy=class_floor`
- 测试：类别上限、`position_scope` 计数、x1 指数类 floor 与 payload scope、risk_bridge floor 契约

### 修改
- `config/live_symbols.json`：`max_positions_default` 6→12；新增 `max_notional_default` / `notional_floor_default=100` / `max_notional_by_class` / `notional_floor_by_class`（非指数类名义下限 100U，抵消 50 侧 20U 小额声明；指数类 150–300U）
- `x1_live_executor`：`--limit` 默认 3→20；payload 携带 `position_scope=registry`
- systemd `dreambuddy-nn-live-chain.service` ExecStart `--limit 20`

## v1.8（2026-11-15）— live 注册表对齐 40 G1/G2 全集（72 标的 / 9 类）

### 新增
- `tests`（50 侧）`test_registry_covers_all_40_tradable_assets`：注册表必须覆盖 40 `asset_classes.ASSET_CLASSES` 的全部可交易标的且 `asset_class` 一致，防未来新增类别漏接入

### 修改
- `config/live_symbols.json` v3：32 → 72 标的，类别与 40 对齐（crypto 21 / precious_metal 4 / industrial_metal 1 / energy 4 / us_index 3 / us_etf 8 / apac_index 2 / us_stock 28 / rates_credit 1）；新增 `classes` 索引（leader / g1_anchor / count）与 `source_of_truth`；fx/DXY 为 `macro_series_only` 无 USDT 永续，不入表
- `47/registry/execution_rights.json` v0.7：顶层 `symbols` 与 `fifty_nn_domain.symbols` 同步 72 标的 `live:50-bypass`，Mandate 不变
- `50/core/resonance_propagator.py`：`_LEADER` 补 `industrial_metal→XCU`、`rates_credit→TLT`；注册表 `asset_class` 改用 40 类名（crypto 等）
- 已核验 72 标的在 OKX `state=live` 且 73 USDT 名义下按各自 ctVal/lotSz 均能开出 ≥ minSz

## v1.7（2026-11-14）— Phase 2：执行权落 22

### 新增
- `trade_execution_gateway.FailClosedOkxClient`：执行权威不可用时的只读代理，写操作一律返回 `EXECUTION_AUTHORITY_UNAVAILABLE`，读操作透传
- `tests/test_execution_authority.py`：7 个写入口 fail-closed、23 域经网关执行、evo23 标记共 11 项验收

### 修改
- `executors/domain_clients.DomainTaggedOkxClient`：新增 `gateway` 参数；有网关时全部写操作提交 `TradeExecutionGateway`（source=23-evolution，自动补 `decision_id`/`expires_at`），不再直连 raw；`shadow_gateway` 仅保留 13 只读审计
- `trade_execution_gateway._place_order`：23 域 `stop_loss`/`take_profit` 条件单同样注入 `tag=evo23`
- 11 `polling_trader.py`：Gateway 加载失败由 FAIL-OPEN 改为 FAIL-CLOSED（写拒绝/读透传），23 域客户端接入网关，网关缺失时同样拒绝
- 16 `core/exit_executor.py`：离场下单接入 22 Gateway（`RiskGatedOkxClient`），凭据改读 22 加密库
- 11 `restore_sl_tp.py`：SL/TP 补单经 22 Gateway 下发
- `47/registry/execution_rights.json` v0.6：删除 `live:11-bypass` / `11_LIVE_KILL_SWITCH` 口径，统一为 22 执行引擎单出口

## v1.6（2026-11-14）— 多资产 live：注册表单一事实源 + 动态 allowlist

### 新增
- `config/live_symbols.json`：live 可交易标的单一事实源（32 标的：crypto_usdt 20 / precious_metal 2 / us_stock 10），含 `max_positions_default`
- `tests/test_live_order_bridge_moved.py::test_registry_drives_allowed_symbols_and_max_positions`：白名单与并发上限来自注册表，`22_MAX_POSITIONS` 可覆盖

### 修改
- `x1_live_executor.py` / `executors/live_order_bridge.py`：`ALLOWED_SYMBOLS` 改读注册表（缺失 fail-closed 仅 BTC）；并发上限默认 6（注册表 → 环境变量覆盖）
- `50/tools/run_live.py`：allowlist 改为总线 `confidence≥0.8` 的 long/short 动态选取 + 资产类别共振传导；默认 Mandate 改 `mandate-20261114-50-live-multi`
- `47/registry/execution_rights.json` v0.4：`fifty_nn_domain` 32 标的 `live:50-bypass`，Mandate 不匹配回落 paper

## v1.5（2026-11-14）— Plan A：OKX 凭据收口到 22 域

### 新增
- `executors/credentials.py`：交易所凭据唯一存放地（AES-256-GCM，`runtime/venue`，密钥 0600），CLI 支持 `status` / `import-env`
- `executors/okx_client.py`：OKX 客户端唯一实现（自 11 `okx_simulated.py` 迁入），凭据优先级 = 环境变量 > 22 加密库 > 默认值，禁止回落 `.env`
- `executors/live_order_bridge.py`：真实下单唯一出口（原 11 同名脚本迁入），kill-switch `22_LIVE_KILL_SWITCH`、审计 `runtime/live_order_audit.jsonl`
- `tests/test_executor_credentials.py` / `test_okx_client_moved.py` / `test_live_order_bridge_moved.py`：共 18 项契约测试

### 修改
- `x1_live_executor.py`：`_BRIDGE` 指向 22 `executors/live_order_bridge.py`
- 11 `scripts/memory_l4/okx_simulated.py`：降为转发 shim（11→22 单向依赖）
- 11 `data_server_fixed.py`：账户查询改读 22 加密凭据库
- `11/.env`：移除全部 `OKX_*` 明文凭据（迁移前备份于 /tmp，权限 0600）

## v1.4（2026-11-14）— 13/16/22 整合：域路由执行器迁入 + 13 门禁 fail-closed

### 新增
- `executors/domain_clients.py`：自 11 迁入的域路由执行器唯一实现
  - `DomainTaggedOkxClient`：raw client + evo23 标签 + 13 只读影子校验
  - `DomainRoutedOkxClient`：23 自进化域 → evo client，其余 → 22 RiskGatedOkxClient
  - `tag_reason()` / `shadow_decision()` / `EVOLUTION_DOMAIN_TAG` / `EVOLUTION_OKX_TAG` / `NN_OKX_TAG`
  - 仅依赖传入 client/gateway，不 import 11
- `tests/test_domain_clients_moved.py` 9 项：独立 import / 无 11 引用 / 行为等价 / 11 与 22 同一对象断言

### 修改
- `trade_execution_gateway.py`：裸 `PreTradeGate()` → `core.factory.create_gate()`
  - 13 门禁真正生效（7 条规则全量加载，规则数=0 fail-closed）
  - `ExecutionResult` 新增 `rules_evaluated` / `rule_name` 审计字段
  - `_create_gate()` 用 sys.path 隔离 + sys.modules 保存/恢复避免顶层包冲突

### 兼容
- 11 `polling_trader.py` 改为同对象别名导入（`_DomainTaggedOkxClient` 等旧符号保留）
- `live_order_bridge.py` 因 11 独占真实密钥，长期留在 11（22 通过子进程调用）

### 验证
- 22 全量 160 项测试通过
- 云端 `tag_reason('x')` → `[23域]x`，`create_gate()` 加载 7 条规则

## v1.3（2026-11-14）— NN live 链路接入 13 风控、去重、持仓守卫与冷静期

### 新增
- `risk_bridge.py`：13 `PreTradeGate` 判定 + `risk_capital` 真实权益 + PACA 定容，
  名义金额 10~100 USDT、杠杆 3，任一环节异常 fail-closed（`RISK_MODULE_LOAD_FAILED` / `RISK_BLOCKED` / `SIZING_BELOW_MIN`）。
- `x1_live_executor.py`：真实下单前持仓守卫（同标的已有仓位 → `symbol_already_open`，查询失败 fail-closed）。
- `x1_live_executor.py`：开仓冷静期 8h（`COOLDOWN_HOURS`，`22_LIVE_COOLDOWN_HOURS` 可覆盖），
  状态持久化 `runtime/x1_live_processed.json` 的 `last_entry`，仅真实成功开仓写入。
- 云端 `dreambuddy-nn-live-chain.service/.timer`：每 5 分钟执行 50 live 决策 → 22 执行。

### 变更
- 50 `run_live.py` 的 `decision_id` 改为证据批次 sha1（`50-nn|<16hex>`），
  修复时间戳 id 导致 22 `processed` 幂等失效的问题。

### 修复
- 加载 13 时顶层 `core` 包与 12/14/16/50 冲突（pytest 下 `No module named 'core.context'`）：
  加载期间临时置顶 13 路径并隔离 `core.*`，退出恢复 `sys.path` 与模块缓存。

### 验证
- 22 全量 167 用例通过；云端真实首单 BTC-USDT-SWAP short 73 USDT / 3x / OCO 成功，
  复跑幂等跳过；冷静期末期新决策被拦（`remaining_sec` 约 7.7h）。

## v1.2（2026-11-13）— 23 自进化域下单链路隔离

### 背景
`13→16→22→11` 执行链路仅适用于神经网络系统（50-NN / 11-BCRM / BDSM 等）。
23-四层闭环自进化系统的实盘单**禁止**经 13 拦截 / 16 定容 / 22 执行，
需由 11-polling_trader 的 raw 通道直接下单，并携带可区分标签，
以与神经网络系统订单进行对照。

### 新增
- `TradeExecutionGateway(shadow_only=True)`：只读影子校验模式。
  仅运行 13 `PreTradeGate.check()` 并将判定写入 `audit/gateway.jsonl`
  （`source=23-evolution` / `executed=false` / `shadow_only=true` / `reason_code=SHADOW_*`），
  **不阻断**订单，也不调用任何交易所接口。
- 11 `_DomainTaggedOkxClient` / `_DomainRoutedOkxClient`：
  23 域订单走 raw client + OKX `tag=evo23` + reason 前缀 `[23域]`；
  神经网络订单仍走 13/16/22 链路，tag 保持 `yijingsim` 不变。
- `PositionTracker.open_position` / `TradeRecord` 新增 `domain_tag` 字段（`"23域"` 或 `""`）。

### 边界
- `shadow_only` 网关只承担审计职责，13 判定结果不影响 23 域订单是否成交；
  23 域订单的真实风控由其自身决策逻辑 + OKX 交易所风控承担。
- 神经网络链路（13/16/22）行为零变更。

## v1.1（2026-11-13）— DEC-BCL-07 执行层落位

### 新增
- `x1_paper_executor.py`：X1 纸面成交记录器。输入 40 X0 意图流（含 `decision_id`），经 13 PreTradeGate → 22 Gateway → 18 统一价格源纸面撮合，落盘 `audit/x1_paper_fills.jsonl`（`decision_id/order_id/fill_id/fill_px/exit_px/pnl/status/venue`）
- `x1_paper_config.json`：纸面场配置（notional 100 / 1x / 7 日持仓 / 滑点 5bps / 手续费 5bps / 并发 3）
- `FinalDecisionSignal.decision_id`：顶层优先、`payload.decision_id` 兜底；审计行同步落 `decision_id`

### 边界
- `venue` 恒为 `paper`，不调用任何交易所下单接口；取价只走 18 统一价格源
- 风控拒绝 / 取价失败如实记 `rejected` / `no_price`，不伪造 fill

## v1.0（2026-10-11）

### 新增
- 补建 docs/ 五件套文档（ENGINEERING_INDEX / TECHNICAL_DESIGN / API_SPEC / CHANGELOG）
- 核心引擎：engine / config / protocol / contract / router / kill_switch / failopen / auditor
- 适配器：OKX 实盘 / Paper 模拟盘 / Lark 通知
- 执行算法：DirectMarket / SmartPassive / SmartTWAP
- 滑点估计器
- V15 + 易经子系统集成
- Task 1-12 TDD 测试套件
- 影子对比与滑点对比脚本

### 架构
- 分层架构：core → adapters → algorithms → estimators → integrations
- FAIL-OPEN 降级优先
- 全链路审计不可绕过
