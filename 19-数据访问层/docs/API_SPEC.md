# 19-数据访问层 — 接口规格文档

> **版本**: v1.1 | **更新日期**: 2026-12-01
> **定位**: 子系统对外接口规格（7 大 Repository Protocol 契约 + 1 个预测市场查询服务），对齐 [DOC_STANDARD.md](../../0-系统文档管理/1-规范体系/DOC_STANDARD.md) §3.3

---

## 1. 接口概览

### 1.1 接口类型

| 类型 | 数量 | 说明 |
|------|------|------|
| Python Protocol | 7 | 7 大 Repository 契约（ABC 抽象基类） |
| 查询服务 | 1 | `PredictionMarketQueryService`（热榜/搜索/详情/历史，唯一业务读取入口） |
| Python 实现 | 2 | `sqlite_unified`（P1 主实现）+ `json_legacy`（P0 兼容，不含预测市场域） |
| DI 容器 / 工厂 | 1 | `dreambuddy_dal.di` 自动注入；`get_prediction_market_repo()` / `get_prediction_market_query_service()` 双工厂 |

### 1.2 接口列表

| Protocol | 域 | 核心方法数 | 说明 |
|----------|-----|-----------|------|
| `ConfigRepository` | 配置 | 4 | 全局配置版本管理（单版本激活 + 时间线） |
| `TradeRepository` | 交易 | 5 | 交易账本（add/close/query + 日统计） |
| `PositionRepository` | 持仓 | 4 | 净持仓快照（upsert/get/list/refresh） |
| `RiskRepository` | 风控 | 4 | 风控状态（乐观锁）+ 案例记录 |
| `MarketMacroRepository` | 宏观市场 | 14 | 6 张宏观表（恐惧贪婪/资金费率/持仓量/爆仓/多空比/Taker量）+ 通用指标 |
| `KnowledgeGraphRepository` | 知识图谱 | 5 | 实体/别名/三元组 + FTS5 全文搜索 + 子图查询 |
| `PredictionMarketRepository` | 预测市场 | 12 | `pm_*` 10 张表（目录版本/快照/报价/成交/蜡烛/映射/结算/采集运行）写入 + As-Of 原语读取；仅 `sqlite_unified` 实现 |

---

## 2. 认证方式

| 方式 | 说明 |
|------|------|
| 无需认证 | SDK 集成，通过 DI 容器获取实现 |
| SQLite | 本地文件，无网络认证 |

---

## 3. 接口详情

### 3.1 ConfigRepository（配置域）

**模块**：`dreambuddy_dal.protocols.config_repo`

| 方法 | 签名 | 说明 |
|------|------|------|
| `get_active_version` | `get_active_version(config_name: str = "global") -> Optional[Dict]` | 取当前激活版本配置值字典；无激活返回 None |
| `activate_version` | `activate_version(config_name, version, *, activated_by="system", activated_at=None) -> bool` | 切某版本为激活（自动取消旧激活）；version 不存在返回 False |
| `get_specific_version` | `get_specific_version(config_name, version) -> Optional[Dict]` | 查指定历史版本（复盘/回滚比对） |
| `create_version` | `create_version(config_name, config_data, *, created_by="system", description=None) -> int` | 创建新配置版本（不自动激活）；返回新版本号 |

**设计原则**：所有配置变更必须先 create_version 再 activate；activate 由 DB 触发器保证全局同一时刻只有 1 条 is_active=1。

### 3.2 TradeRepository（交易域）

**模块**：`dreambuddy_dal.protocols.trade_repo`

| 方法 | 签名 | 说明 |
|------|------|------|
| `add_trade` | `add_trade(trade: TradeRecord) -> Optional[str]` | 新增交易；返回 trade_id（成功）/ None（DualWrite 失败不阻塞） |
| `close_position` | `close_position(trade_id, exit_reason, exit_price, close_ts, realized_pnl, *, slippage_bps=0, execution_id=None) -> Optional[CloseInfo]` | 标记 CLOSED + 写入 CloseInfo |
| `add_or_update_daily_stats` | `add_or_update_daily_stats(stats: DailyStats) -> bool` | 日统计幂等 upsert（主键 stat_date+symbol+sub_sys+strategy） |
| `get_trade` | `get_trade(trade_id: str) -> Optional[TradeRecord]` | 按 trade_id 查 |
| `query_trades` | `query_trades(symbol=None, *, start_ts=None, end_ts=None, strategy=None, status=None, limit=1000) -> List[TradeRecord]` | 交易查询（参数默认=不限制） |
| `get_daily_stats` | `get_daily_stats(symbol, stat_date, *, sub_system=None, strategy_name=None) -> Optional[DailyStats]` | 按日主键查每日统计快照 |

### 3.3 PositionRepository（持仓域）

**模块**：`dreambuddy_dal.protocols.position_repo`

| 方法 | 签名 | 说明 |
|------|------|------|
| `upsert_position` | `upsert_position(position: PositionState) -> bool` | 主键 position_id(symbol:dir:sub_sys) 幂等写入 |
| `get_position` | `get_position(symbol, sub_system=None, direction=None) -> Optional[PositionState]` | 精确查持仓；多子系统歧义抛 ValueError |
| `list_positions` | `list_positions(sub_system=None, *, symbol=None) -> List[PositionState]` | 持仓列表（按子系统/币种过滤） |
| `refresh_mark_price` | `refresh_mark_price(position_id, mark_price, unrealized_pnl, refresh_ts, *, liquidation_price=None) -> bool` | 轻量刷新 mark_price/unrealized_pnl |

### 3.4 RiskRepository（风控域）

**模块**：`dreambuddy_dal.protocols.risk_repo`

| 方法 | 签名 | 说明 |
|------|------|------|
| `get_state` | `get_state(id: int = 1) -> Optional[RiskState]` | 取系统风控状态（永远 id=1）；None=未初始化 |
| `update_state` | `update_state(new_state: RiskState, *, expected_version=None) -> bool` | 乐观锁更新；version 不匹配返回 False（并发冲突重试） |
| `add_case` | `add_case(case: RiskCaseRecord) -> bool` | 记录风控拦截/放行案例 |
| `query_cases` | `query_cases(*, start_ts=None, end_ts=None, min_severity=None, risk_level=None, symbol=None, limit=500) -> List[RiskCaseRecord]` | 风控案例查询 |

**核心约束**：get_state/update_state 强制单行 id=1，DB 层 CHECK(id=1) + 乐观锁 version。

### 3.5 MarketMacroRepository（宏观市场域）

**模块**：`dreambuddy_dal.protocols.market_macro_repo`

每张表 2 方法（upsert + query_by_time），共 6 张表 + 通用指标：

| 表 | upsert 方法 | query 方法 |
|----|------------|-----------|
| 恐惧贪婪 | `upsert_fear_greed(value, classification, ts)` | `query_fear_greed_by_time(start, end)` |
| 资金费率 | `upsert_funding_rate(symbol, rate, ts)` | `query_funding_by_time(symbol, start, end)` |
| 持仓量 | `upsert_open_interest(symbol, oi, oi_value, ts)` | `query_open_interest_by_time(symbol, start, end)` |
| 爆仓数据 | `upsert_liquidation(symbol, qty, side, price, total_qty, ts)` | `query_liquidation_by_time(symbol, start, end)` |
| 多空比 | `upsert_long_short_ratio(symbol, long, short, ratio, ts)` | `query_long_short_ratio_by_time(symbol, start, end)` |
| Taker 主动买卖量 | `upsert_taker_volume(symbol, buy, sell, diff, ratio, ts)` | `query_taker_volume_by_time(symbol, start, end)` |
| 通用指标 | `upsert_metric(source, sub_category, metric_name, value, ts)` | `query_metric_by_time(sub_category, metric_name, start, end)` + `query_latest_metric(sub_category, metric_name)` |

**读写分工**：写=18-数据获取中心；读=易经推理/V15/经典指标。

### 3.6 KnowledgeGraphRepository（知识图谱域）

**模块**：`dreambuddy_dal.protocols.kg_repo`

| 方法 | 签名 | 说明 |
|------|------|------|
| `upsert_entity` | `upsert_entity(entity_id, entity_type, canonical_name, *, description=None, attributes_json=None) -> bool` | 实体 upsert（主键 entity_id） |
| `add_alias` | `add_alias(entity_id, alias, *, confidence=1.0) -> bool` | 给实体加别名（FTS5 索引时合并） |
| `add_triple` | `add_triple(subject_id, predicate, object_id, *, confidence=1.0, source=None, valid_from=None) -> bool` | 增加三元组 subject -[predicate]-> object |
| `fts_search_entities` | `fts_search_entities(query, *, limit=20) -> List[Tuple[str,str,str,float]]` | FTS5 全文搜索实体（名称/别名/描述），返回 (id,type,name,bm25_rank) |
| `query_subgraph_by_entity` | `query_subgraph_by_entity(entity_id, *, hops=2, direction="both", min_confidence=0.5) -> Tuple[List, List]` | 取实体 N 跳邻居子图（易经推理知识线扩展） |

**底层表**：`kg_entities` / `kg_entity_aliases` / `kg_triples` / `kg_entities_fts`（FTS5 虚拟表）。

### 3.7 PredictionMarketRepository（预测市场域）

**模块**：`dreambuddy_dal.protocols.prediction_market_repo` · **仅 `sqlite_unified` 实现**（`json_legacy` 不含本域）

**写入方法**（写入方 = 18-数据获取中心，所有写入必须带 `batch_id`，全程幂等）：

| 方法 | 说明 |
|------|------|
| `write_catalog(records, *, batch_id)` | 目录版本：市场身份 + 规则/结算/结果集合修订，保留旧版本不覆盖 |
| `append_market_snapshots(records, *, batch_id)` | 市场级快照：量/OI/流动性/可交易状态 |
| `append_outcome_quotes(records, *, batch_id)` | outcome 级 bid/ask/last 报价（热榜概率来源） |
| `append_trades(records, *, batch_id)` | 来源成交（P0 条件支持，无来源 ID 用内容键） |
| `append_candles(records, *, batch_id)` | 公开历史价格序列（OHLCV），用于 24h 变化 |
| `write_market_links(records, *, batch_id)` | 市场→topic/symbol/entity/standard_event 映射（带 valid_from/审核状态） |
| `write_resolutions(records, *, batch_id)` | 市场结算结果 |
| `upsert_ingestion_run(record)` | 采集运行审计（batch_id/读写拒计数/错误码） |

**读取原语**（19 内部 As-Of 原语；下游业务应走 §3.8 QueryService，不直接调用）：

| 方法 | 说明 |
|------|------|
| `load_market_view(query)` | 按 as_of 取市场目录 + 最新版本 + outcomes + 快照 + 报价视图 |
| `load_resolutions(query)` | 结算结果 |
| `load_outcome_quotes(query)` | As-Of 报价 |
| `load_outcome_history(query)` | As-Of 历史序列 |

**核心约束**：所有时间戳 UTC RFC3339；`available_at` 与 `source_ts` 分离实现严格 PIT（回填数据不回溯可见）；幂等键 `(dedupe_key, payload_hash)` 保留首次 `available_at`；禁止把缺失概率填 0/0.5 或跨结果平均。

### 3.8 PredictionMarketQueryService（唯一业务读取入口）

**模块**：`dreambuddy_dal.services.prediction_market_query` · 由 34/前端/Agent/54 共用，算法与质量口径单点保证

| 方法 | 说明 |
|------|------|
| `hotlist(query) -> HotlistResult` | 统一热榜：`pm_heat_v1`（量0.40 / 24h变化0.30 / 报价质量0.20 / 新鲜度0.10），质量过滤 → venue+volume_unit 分位 → 排序分组 |
| `search(query) -> MarketSearchResult` | 关键词/类别/主题/资产/实体匹配，返回匹配原因与主 outcome 摘要 |
| `detail(market_uid, *, as_of=None) -> MarketView \| None` | 目录版本、全部 outcomes、最新报价、规则、映射、质量 |
| `history(query) -> OutcomeHistoryResult` | 时间序列 + 每点 available/source 时间 + 完整性缺口 |

**契约要点**：前端与 Agent 同查询必同结果；不满足准入的市场进 `excluded_summary`（不进 items 但可诊断）；`source_status` 区分单平台失败与全量；算法变更必须升版本（如 `pm_heat_v2`），不得同版本静默改权重/候选集/过滤条件。

### 3.9 DI 容器

**模块**：`dreambuddy_dal.di`

通过 DI 容器获取实现，无需手动构造：
```python
from dreambuddy_dal.di import get_container

container = get_container()
trade_repo = container.resolve(TradeRepository)   # 返回 SqliteTradeRepository
config_repo = container.resolve(ConfigRepository)
```

---

## 4. 错误码

| 异常/返回 | 说明 |
|-----------|------|
| `None`（add_trade/close） | DualWrite 新败不阻塞场景 |
| `False`（update_state） | 乐观锁并发冲突，调用方需重试 |
| `ValueError`（get_position） | symbol:dir 有多个子系统持仓，需明确 sub_system |
| `None`（get_trade/get_position/get_state） | 记录不存在 |

---

## 5. 版本管理

### 5.1 版本策略

- Protocol 接口稳定，新增方法不破坏旧实现
- SQLite 实现通过 Alembic 迁移（`migrations/versions/`）
- DualWrite 机制：P0 json_legacy → P1 sqlite_unified 渐进迁移

### 5.2 变更记录

| 版本 | 日期 | 变更内容 |
|------|------|----------|
| v1.1 | 2026-12-01 | 新增 `PredictionMarketRepository`（12 方法，`pm_*` 10 表）+ `PredictionMarketQueryService`（热榜/搜索/详情/历史）；Protocol 总数 6→7；`json_legacy` 不含本域，仅 `sqlite_unified` 实现 |
| v1.0 | 2026-09-30 | 初始接口规格（6 Protocol + sqlite_unified 实现 + DI） |

---

**文档版本**: v1.1
**最后更新**: 2026-12-01
