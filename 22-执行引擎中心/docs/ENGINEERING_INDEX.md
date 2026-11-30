# 执行引擎中心 — 工程索引

> **版本**：v1.8 | **更新日期**：2026-11-23
> **模块定位**：Dreambuddy 交易执行引擎（TEE）— 订单路由、执行算法、滑点估计、熔断与审计
>
> **v1.8 变更（多域账本归因五层模型）**：`TECHNICAL_DESIGN.md` 新增 §8，批准 L0 交易所快照 / L1 positions / L2 domain_positions+lots / L3 fills 事件流 / L4 状态与 breaks / L5 只读视图；新增详细设计 [SPEC-LEDGER-DOMAIN-ATTRIBUTION.md](./SPEC-LEDGER-DOMAIN-ATTRIBUTION.md) v0.2。归属以 `domain_positions` 为准（`source` 降级展示）、stale 落库（时间+确认次数）、janitor 归 15 中台、50 域走 drop-copy 并网。**代码按 P0→P2 推进中**，未完成前 §7 仍为运行事实。P0-1/P0-2/P0-4/P0-5 已于 2026-11-23 落地并通过测试；P0-3 云端 25 条 ghost 清理与 P1 尚未执行。
> **v1.7 变更（Phase 2 执行权落 22）**：新增 `FailClosedOkxClient`（执行权威缺失时写操作全拒）；`DomainTaggedOkxClient` 新增 `gateway` 参数，23 域写操作改经 `TradeExecutionGateway` 执行（保留 13 只读影子审计）；11 `polling_trader` 网关加载失败由 FAIL-OPEN 改为 FAIL-CLOSED；16 `exit_executor` 与 11 `restore_sl_tp` 的写操作接入 22 网关。
> **v1.5 变更（Plan A 凭据收口）**：OKX 客户端唯一实现迁入 `executors/okx_client.py`（11 侧 `okx_simulated.py` 降为转发 shim）；新增 `executors/credentials.py`（AES-256-GCM 加密凭据库，`runtime/venue`）；`executors/live_order_bridge.py` 承接真实下单出口（原 11 `live_order_bridge.py` 已删除），审计与 kill-switch 落 `22/runtime/`。
> **v1.4 变更**：`executors/domain_clients.py`（自 11 迁入的 `DomainTaggedOkxClient` / `DomainRoutedOkxClient` 唯一实现）；`trade_execution_gateway.py` 改用 `13-通用风控模块/core/factory.create_gate()` 替代裸 `PreTradeGate()`，13 门禁真正生效（fail-closed + 7 条规则全量加载 + `rules_evaluated` / `rule_name` 审计字段）。

## 1. 模块概览

TEE（Trading Execution Engine）是 Dreambuddy 的交易执行核心，负责将策略信号转化为实际订单执行，支持多种执行算法（直连市价、智能被动、智能 TWAP），内置滑点估计、熔断开关、FAIL-OPEN 降级与全链路审计。

## 2. 目录结构

```
22-执行引擎中心/
├── docs/
│   ├── ENGINEERING_INDEX.md     # 本文件
│   ├── README.md                # 文档索引
│   ├── TECHNICAL_DESIGN.md      # 技术设计
│   ├── API_SPEC.md              # 接口规格
│   ├── SPEC-LEDGER-DOMAIN-ATTRIBUTION.md  # 多域账本归因 SPEC（§8 依据）
│   └── CHANGELOG.md             # 变更记录
├── tee_core/
│   ├── core/                    # 核心引擎
│   │   ├── engine.py            # 执行引擎主类
│   │   ├── config.py            # 配置管理
│   │   ├── protocol.py          # 订单协议
│   │   ├── contract.py          # 契约定义
│   │   ├── router.py            # 订单路由
│   │   ├── kill_switch.py       # 熔断开关
│   │   ├── failopen.py          # FAIL-OPEN 降级
│   │   ├── auditor.py           # 审计器
│   │   └── exceptions.py        # 异常定义
│   ├── adapters/                # 交易所适配器
│   │   ├── okx_adapter.py       # OKX 实盘适配
│   │   ├── paper_adapter.py     # 模拟盘适配
│   │   └── lark_bridge.py       # 飞书通知桥接
│   ├── algorithms/              # 执行算法
│   │   ├── base.py              # 算法基类
│   │   ├── direct_market.py     # 直连市价
│   │   ├── smart_passive.py     # 智能被动
│   │   └── smart_twap.py        # 智能 TWAP
│   ├── estimators/              # 估计器
│   │   └── slippage.py          # 滑点估计
│   └── integrations/            # 子系统集成
│       ├── v15_integration.py   # V15 马丁集成
│       └── yijing_integration.py # 易经系统集成
├── scripts/                     # 工具脚本
│   ├── docs_consistency.py      # 文档一致性检查
│   ├── shadow_compare.py        # 影子对比
│   └── slip_compare_report.py   # 滑点对比报告
├── trade_execution_gateway.py   # 统一执行入口（13 风控 → 22 下单，fail-closed）
├── event_veto.py                # 29 事件门禁只读消费（EVENT_VETO_ENFORCE 应急开关）
├── event_veto_close.py          # 29 事件门禁平仓执行器（reduce-only + 留痕告警）
├── x1_paper_executor.py         # X1 纸面成交记录器（意图 → 13→16→22 → 18 价格源撮合）
├── x1_paper_config.json         # 纸面成交配置（venue=paper，持仓周期/滑点/手续费）
├── x1_live_executor.py          # NN 链 live 执行器（消费 50 runtime/live/outbox.jsonl → 复核 → 13 风控定容 → 持仓守卫 → 触发 22 executors/live_order_bridge.py）
├── executors/                   # 执行器与交易所凭据（Plan A，2026-11-14）
│   ├── okx_client.py            # OKX 客户端唯一实现（自 11 okx_simulated.py 迁入）
│   ├── credentials.py           # 交易所凭据库（AES-256-GCM，22/runtime/venue）
│   ├── live_order_bridge.py     # 真实下单唯一出口（kill-switch/allowlist/额度守卫 + 审计）
│   └── domain_clients.py        # 多域标签 OKX 客户端
├── risk_bridge.py               # 13 事前风控桥（PreTradeGate 判定 + risk_capital 真实权益 + PACA 定容，fail-closed）
├── runtime/
│   ├── x1_live_processed.json   # live 决策幂等去重（processed）+ 冷静期起点（last_entry）
│   ├── venue/                   # 加密凭据库（credentials.enc + key，0600，gitignored）
│   ├── okx_sim/                 # OKX 客户端审计（sim_trades_audit.jsonl）
│   └── live_order_audit.jsonl   # 真实下单审计
├── audit/
│   ├── x1_paper_fills.jsonl     # 纸面成交账本
│   └── x1_live_fills.jsonl      # live 成交账本（venue/order_placed/order_id/fill_px 扁平字段）
└── tests/                       # TDD 测试（Task 1-12 + live 执行器）
```

## 3. 核心能力

| 能力 | 实现 | 说明 |
|------|------|------|
| 订单路由 | core/router.py | 多交易所/多账户路由 |
| 执行算法 | algorithms/ | 直连市价/智能被动/智能TWAP |
| 滑点估计 | estimators/slippage.py | 实时滑点建模 |
| 熔断开关 | core/kill_switch.py | 异常自动熔断 |
| FAIL-OPEN | core/failopen.py | 降级容错 |
| 审计 | core/auditor.py | 全链路审计日志 |
| V15 集成 | integrations/v15_integration.py | V15 马丁策略执行 |
| 易经集成 | integrations/yijing_integration.py | 易经推理系统对接 |
| live 执行（NN 灰度） | x1_live_executor.py | 50 live 决策 → 执行权/额度/kill-switch/幂等复核 → 22 `executors/live_order_bridge.py` 下单，审计落 `audit/x1_live_fills.jsonl` |
| 事前风控 + 定容 | risk_bridge.py | 13 `PreTradeGate` 判定 + `risk_capital` 真实权益 + PACA `position_pct` 定容，名义金额按类别 10~100 USDT（`us_index`/`apac_index`/`us_etf` 至 300 USDT）、下限见下、杠杆 3；任一环节异常 fail-closed |
| 名义下限/上限 | config/live_symbols.json | `notional_floor_default=100`（非指数类低于此值抬回）、`notional_floor_by_class` 指数类 150、`max_notional_by_class` 指数类 300 |
| 持仓守卫 | x1_live_executor.py | 真实下单前查 OKX 实盘持仓（经 22 下单桥），同标的已有仓位则跳过；查询失败 fail-closed |
| 开仓冷静期 | x1_live_executor.py | 同标的距上次真实成功开仓不足 8h（`22_LIVE_COOLDOWN_HOURS` 可覆盖）不再建仓 |
| 云端调度 | `dreambuddy-nn-live-chain.timer` | 每 5 分钟执行 50 `run_live.py` → 22 `x1_live_executor.py --limit 20`（`position_scope=registry`，并发上限 12） |

## 4. 测试覆盖

Task 1-12 TDD 测试套件覆盖：脚手架配置、客户端能力、协议适配器、滑点估计、订单路由、执行算法、熔断开关、FAIL-OPEN、审计器、引擎、脚本规范、V15 生产替换。

## 5. 关联子系统

- 14-V15经典马丁策略 — 策略信号来源
- 11-易经推理系统 — 推理信号来源
- 13-通用风控模块 — 风控前置检查
