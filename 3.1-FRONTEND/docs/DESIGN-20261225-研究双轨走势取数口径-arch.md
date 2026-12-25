# DESIGN-研究双轨走势取数口径 · 架构链路图

对应 SPEC：[SPEC-20261225-研究双轨走势取数口径-v0.1.md](./SPEC-20261225-研究双轨走势取数口径-v0.1.md)

```mermaid
flowchart TD
    U["用户提问：分析比特币价格走势"] --> R["POST /api/agent/chat<br/>route.ts:924"]
    R --> Q{"isResearchQuestion?<br/>spec-builder:54"}
    Q -- 否 --> L1["L1 直答 / L2 推理（本次不改）"]
    Q -- 是 --> DT["runResearchDualTrack<br/>dual-track.ts:101"]
    DT --> SPEC["buildResearchSpec<br/>generic 模板"]
    SPEC --> NEW["【本次新增】D 槽 trend_structure<br/>inputs=[technical] required=false"]
    SPEC --> OLDP["既有 D 槽 data_snapshot<br/>inputs=[price]"]
    SPEC --> OLDS["既有 D 槽 derived_metrics<br/>inputs=[scenarios] optional"]
    DT --> FETCH["fetchResearchDataset<br/>dataset-fetcher.ts:61"]
    NEW --> FETCH
    OLDP --> FETCH
    OLDS --> FETCH
    FETCH --> P0A["【P0 修复】declared vs required 拆分<br/>missing 只统计 required"]
    FETCH --> P0B["【P0 修复】gold 仅在贵金属/金银比场景取"]
    FETCH --> P1A["【P1 新增】runCapability<br/>market.technical_indicator"]
    FETCH --> P1B["既有 runCapability market.price"]
    P1A --> REG["capability-registry.ts:543<br/>【改】l1_query 透传 data"]
    P1B --> REG
    REG --> L1Q["POST /api/data/query<br/>【本次不改】"]
    L1Q --> EXEC["data_query_executor.py<br/>exec_technical_indicator:1251<br/>exec_price_query:3298"]
    EXEC --> L0["L0Foundation<br/>market.candles / market.ticker"]
    L0 --> DAL[("19 DAL mm_metrics<br/>BTC/USDT 日线OHLCV 3416")]
    L0 --> OKX[("OKX HTTP ticker<br/>实时报价")]
    FETCH --> BR["buildBaseReport<br/>【改】新增趋势与技术面块"]
    BR --> AGT["A 轨 generate（4B 模型）<br/>【不改】三行极简输出"]
    AGT --> GATE["数字一致性门<br/>【不改】"]
    GATE --> OUT["SSE text 流 → AgentChatPanel"]

    subgraph 本次不改边界
      L1Q
      EXEC
      L0
      DAL
      OKX
      GATE
    end
```

## 越界与边界声明

| 项 | 结论 |
|---|---|
| L0 / L1 / 19 DAL 数据层 | **本次不改**（用户已定口径：实时 OKX、历史 19） |
| `/api/data/query` 路由与 Python 执行器 | **本次不改**，只在前端多消费其 `data` |
| L1 直答「查询BTC价格」路径 | **本次不改** |
| 研究双轨契约（ResearchSpec/ResearchDataset） | **改**：新增 1 个数据槽 + 1 个数据集键 |
| 前端新增 Tab/子页/API 路由 | 无 |
