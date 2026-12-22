# DESIGN — 29 美股子板块细分与事件推演 · 数据消费图（v0.1）

> 对应 SPEC：[SPEC-29美股子板块细分与事件推演-v0.1.md](./SPEC-29美股子板块细分与事件推演-v0.1.md)
> 日期：2026-12-22　单位约定：方向 `-2..+2`（符号即方向，绝对值即强度档）；敏感度 `0–1`；强度/置信度 `0–1`；时间 UTC ISO8601

## 1. 数据消费主链路

```mermaid
flowchart LR
    subgraph DS["数据源"]
        S1["18 wallstreetcn<br/>快讯 lives + 深度 articles"]
        S2["18 jin10 快讯"]
        S3["18 macro_calendar<br/>CPI/NFP/FOMC"]
        S4["40 asset_classes.py<br/>members（SSoT）"]
        S5["22 live_symbols.json<br/>可交易池（SSoT）"]
    end

    subgraph ST["存储与产物"]
        T1["events.jsonl / bodies.jsonl"]
        T2["39 semantic_events.jsonl<br/>event_type/scope/symbols/sentiment"]
        T3["39 hot_news.json<br/>头条榜"]
        T4["29 runtime/event_veto_state.json<br/>schema 1.5"]
        T5["29 runtime/event_gate_audit.jsonl"]
        T6["29 runtime/sector_thresholds.json<br/>赛道阈值（不改）"]
    end

    subgraph PR["Producer（29）"]
        P1["canonical_event_type()<br/>raw → 20 类 canonical"]
        P2["infer_sub_type()<br/>→ sub_type 或 None"]
        P3["★ sub_sector_directions()<br/>event×sub → 子板块方向"]
        P4["★ resolve_sub_sector_targets()<br/>方向 → 拦哪侧"]
        P5["build_asset_impacts()<br/>12 桶 + sub_sector_impacts"]
        P6["_apply_arbiter()<br/>写 VetoState + 审计"]
    end

    subgraph CS["Consumer"]
        C1["22 veto_reader.check_sector_veto<br/>→ EVENT_SUB_SECTOR_VETO_29"]
        C2["3.1 fundamental_snapshot<br/>event-reasoning API"]
        C3["3.1 EventReasoningPanel<br/>AssetImpactBoard 两级"]
    end

    S1 --> T1
    S2 --> T1
    S3 --> T1
    T1 --> T2
    T1 --> T3
    S4 --> P3
    S5 --> P3
    T3 --> P1
    T2 --> P1
    P1 --> P2
    P2 --> P3
    P3 --> P4
    P4 --> P5
    P5 --> P6
    P6 --> T4
    P6 --> T5
    T4 --> C1
    T4 --> C2
    T6 -.赛道层旁路.-> C1
    C2 --> C3

    style P3 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style P4 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style T4 fill:#3d2f1a,stroke:#e0a458,color:#fff
```

## 2. 产物键与字段契约

| 产物键 | 类型 | 单位/值域 | Producer | Consumer | 本次变更 |
|---|---|---|---|---|---|
| `event_veto_state.schema_version` | str | `"1.5"` | 29 runner | 22 / API | 新增 |
| `sub_sector_targets[].sub_sector_id` | str | 见 SPEC §2 | 29 | 22 | 新增 |
| `sub_sector_targets[].parent_bucket` | str | 12 桶之一 | 29 | 22 | 新增 |
| `sub_sector_targets[].direction` | enum | `long/short/neutral` | 29 | 22 | 新增 |
| `sub_sector_targets[].strength` | float | `0–1` | 29 | 22 | 新增 |
| `sub_sector_targets[].inherit` | bool | — | 29 | 22 | 新增 |
| `sub_sector_targets[].symbols` | str[] | 22 live 池子集 | 29 | 22 | 新增 |
| `sub_sector_impacts[].direction` | enum | `long/short/neutral` | 29 | API→前端 | 新增 |
| `sub_sector_impacts[].value` | int | `-2..+2` | 29 | API→前端 | 新增 |
| `sub_sector_impacts[].sensitivity` | float | `0–1` = abs(value)/2 | 29 | API→前端 | 新增 |
| `sub_sector_impacts[].block_side` | enum | `long/short/none` | 29 | API→前端 | 新增 |
| `sub_sector_impacts[].blockable` | bool | 父桶可拦 且 有标的 | 29 | API→前端 | 新增 |
| `sub_sector_impacts[].members` | int | `≥0` | 29 | API→前端 | 新增 |
| `sub_sector_impacts[].reason` | str | 人读 | 29 | API→前端 | 新增 |
| `asset_impacts[]`（12 桶） | list | 与原契约完全一致 | 29 | API→前端 | **不变** |
| `audit.sub_sector` | obj | mode/targets/inherit/conflicts | 29 | 15 监控 | 新增 |

## 3. 降级分支（必须可观测）

```mermaid
flowchart TD
    G1{"EVENT_SUB_SECTOR_MODE"} -->|off| H1["不计算<br/>sub_sector_* = []"]
    G1 -->|shadow| H2["计算并写审计<br/>门禁不消费"]
    G1 -->|live| H3{"ALLOW_LIVE?"}
    H3 -->|否| H2
    H3 -->|是| H4["门禁消费"]
    G2{"成员不在 live 池"} --> H5["tradable=false<br/>blockable=false<br/>reason=no_tradable_member"]
    G3{"sub_type 缺失"} --> H6["继承父桶 tighten_only<br/>全 0 不拦"]
    G4{"同标的两向冲突"} --> H7["该标的放行<br/>conflicts += 1<br/>P1 告警"]
    G5{"矩阵文件缺失/异常"} --> H8["FAIL-OPEN<br/>返回空 + degraded=true"]
    H1 --> I1["前端显示：子板块层未启用"]
    H2 --> I2["前端显示：影子模式（只观察）"]
```

## 4. 一致性核对点（验收用）

| # | 核对项 | 方法 |
|---|---|---|
| V1 | 子板块成员并集 = 父桶成员并集 | 单测遍历 `SUB_SECTOR_DEFS` vs `live_symbols.json` |
| V2 | 矩阵登记格子均有 `reason` | 单测断言 |
| V3 | `mode=off` 时 `asset_impacts` 与基线逐字节一致 | 快照对比 |
| V4 | `inherit=true` 的子板块方向 = 父桶方向 | 单测 |
| V5 | 冲突标的不得产生 veto | 单测构造两向 target |
| V6 | 前端缺 `sub_sector_impacts` 字段时不报错 | 前端单测/快照 |
