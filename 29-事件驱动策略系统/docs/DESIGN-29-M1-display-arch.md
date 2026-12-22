# DESIGN — 29 M1 影子预测前端只读展示 · 架构链路图（v0.1）

> 对应 SPEC：[SPEC-29-M1影子预测前端只读展示-v0.1.md](./SPEC-29-M1影子预测前端只读展示-v0.1.md)
> 日期：2026-12-23　用途：评审输入，标「本次改」「本次不改」「越界点」

## 1. 架构链路图

```mermaid
flowchart TD
    subgraph SRC["数据源层（本次不改）"]
        A1["18 数据获取中心<br/>klines / 宏观日历"]
        A2["39 金融语义蒸馏<br/>semantic_events.jsonl"]
    end

    subgraph D29["29 事件驱动策略系统"]
        B1["scripts/refresh_m1_features.py<br/>timer 每 15min<br/>runtime/m1_features.json（不改）"]
        B2["event_driven/light_model.py<br/>M1ShadowModel.predict<br/>（不改）"]
        B3["event_driven/event_gate_runner.py<br/>components['m1'] = provider(track,moment)<br/>（不改）"]
        B4["runtime/event_veto_state.json<br/>VetoState · components.m1<br/>（不改）"]
        B5["models/model_manifest.json<br/>shadow_allowed / live_allowed<br/>（不改，恒 false）"]
        B6["event_driven/veto_reader.py<br/>check_veto → 22 执行引擎<br/>（不改 · 越界红线）"]
    end

    subgraph API["3.1 前端快照层"]
        C1["★★ _build_event_reasoning<br/>（本次改：白名单透传 current.m1）"]
        C2["fundamental_snapshot.py --only event-reasoning<br/>（不改调度）"]
    end

    subgraph ROUTE["3.1 前端 API 路由（本次不改）"]
        D1["/api/fundamental/event-reasoning<br/>route.ts 原样返回 modules['event-reasoning']"]
    end

    subgraph FE["3.1 前端（本次改）"]
        E1["★ EventReasoningPanel.tsx<br/>（本次改：+ M1PredictionCard 只读区块）"]
        E2["MacroCard（不改）"]
        E3["AssetImpactBoard / 子板块（不改）"]
    end

    A1 --> B1
    A2 --> B1
    B1 --> B2
    B5 --> B2
    B2 --> B3
    B3 --> B4
    B4 --> C1
    C2 --> C1
    C1 --> D1
    D1 --> E1
    E1 --> E2
    E1 --> E3
    B4 -.影子平仓留痕 event_gate_close_shadow.jsonl<br/>本次不改.-> C1
    B6 -.- B4
    E1 -.只读，不写回.<-> B6

    style C1 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style E1 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style B6 fill:#5f1e1e,stroke:#ff6b6b,color:#fff
```

## 2. 本次改 / 本次不改 / 越界点

| 分类 | 对象 | 说明 |
|---|---|---|
| **本次改** | `fundamental_snapshot._build_event_reasoning` | 新增 `current.m1` 白名单 12 字段 + `probabilities` 原样拷贝 |
| **本次改** | `EventReasoningPanel.tsx` | 新增 `M1PredictionCard` 组件并插在 `MacroCard` 与 `AssetImpactBoard` 之间 |
| 本次不改 | `light_model.py` / `event_gate_runner.py` / `models/*` | 只消费既有 `components.m1`，不重算、不改准入 |
| 本次不改 | `route.ts` | 既有路由已原样透传整个 module 对象 |
| 本次不改 | `veto_reader.py` / 22 执行引擎 | **越界红线**：任何展示都不得写回 VetoState 或影响 veto 判定 |
| 本次不改 | 4h 通道 | `models_4h/` 不读、不展示 |

## 3. 调用方向与写盘产物

- 调用方向：单向 `gate 写 state → 快照读 state → 路由透传 → 前端渲染`，**无反向写**。
- 新增写盘产物：**无**（`m1` 只是快照 JSON 响应体内新键，不落新文件）。
- 读盘项：`runtime/event_veto_state.json`（既有）、`models/model_manifest.json`（经 gate 已写进 state，快照不再读）。

## 4. 域边界

| 域 | 关系 |
|---|---|
| 29 事件驱动 | 生产者（本 SPEC 不改其代码） |
| 3.1 前端 | 消费者（本 SPEC 改快照 + 面板） |
| 22 执行引擎 | 无关，禁止触碰 |
| 15 监控告警 | 无关；若后续要给 M1 概率发预警，另立 SPEC |
