# DESIGN — 29 M1 影子预测前端只读展示 · 数据消费图（v0.1）

> 对应 SPEC：[SPEC-29-M1影子预测前端只读展示-v0.1.md](./SPEC-29-M1影子预测前端只读展示-v0.1.md)
> 日期：2026-12-23　用途：字段级 producer/consumer、单位、降级分支

## 1. 数据消费图

```mermaid
flowchart LR
    subgraph P1["数据源"]
        S1["18 klines/价格序列<br/>桶级收盘序列"]
        S2["39 semantic_events<br/>event_type / scope"]
        S3["models/model_manifest.json<br/>gate.shadow_allowed / live_allowed"]
    end

    subgraph P2["采集/推理（本次不改）"]
        G1["refresh_m1_features.py<br/>18 维预热特征<br/>m1_features.json"]
        G2["light_model.predict<br/>39 维 · excess 标签 · Platt 校准"]
        G3["event_gate_runner<br/>components.m1 组装"]
    end

    subgraph P3["存储"]
        V1["runtime/event_veto_state.json<br/>components.m1"]
        V2["runtime/event_gate_audit.jsonl<br/>（历史审计，本条不改）"]
    end

    subgraph P4["产物键（新增）"]
        K1["modules['event-reasoning'].current.m1<br/>★ 新增可选键"]
        K1a["m1.available: bool"]
        K1b["m1.label_horizon: str '24h'"]
        K1c["m1.shadow_allowed / live_allowed: bool"]
        K1d["m1.calibrated: bool"]
        K1e["m1.as_of: ISO8601"]
        K1f["m1.coverage: float 0-1"]
        K1g["m1.missing_price_buckets: str[]"]
        K1h["m1.probabilities[bucket]{p_up,coverage,missing[]}"]
    end

    subgraph P5["API"]
        A1["GET /api/fundamental/event-reasoning<br/>TTL 15s 缓存 · 无新路由"]
    end

    subgraph P6["前端"]
        F1["M1PredictionCard<br/>桶行：p_up% + 概率条 + 覆盖率 + 缺失数"]
        F2["三件套徽标<br/>影子 / 未准入 / 仅供参考"]
        F3["空态：未产出 / 无受影响桶"]
    end

    S1 --> G1
    S2 --> G1
    S3 --> G2
    G1 --> G2
    G2 --> G3
    G3 --> V1
    V1 --> K1
    K1 --- K1a
    K1 --- K1b
    K1 --- K1c
    K1 --- K1d
    K1 --- K1e
    K1 --- K1f
    K1 --- K1g
    K1 --- K1h
    K1 --> A1
    A1 --> F1
    F1 --> F2
    F1 --> F3
    V2 -.审计历史（本条不展示 m1）.-> A1

    style K1 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style F1 fill:#1e3a5f,stroke:#4a9eff,color:#fff
```

## 2. 字段与单位表（producer → consumer）

| 字段 | Producer | 单位/取值 | Consumer | 缺失时前端行为 |
|---|---|---|---|---|
| `available` | gate `components.m1` | bool | 区块开关 | false → 空态 + `reason` |
| `reason` | gate | str（`ok`/`model_unavailable`） | 空态文案 | `—` |
| `label_horizon` | gate（`EVENT_GATE_M1_HORIZON`） | `24h`/`4h` | 标题 | 回落 `24h` |
| `model_dir` | gate | 路径 | 折叠调试 | `—` |
| `manifest_hash` | gate | hex 串 | 折叠调试（截 8 位） | `—` |
| `shadow_allowed` | manifest.gate | bool（当前 false） | 徽标 | 按 false 渲染 |
| `live_allowed` | manifest.gate | bool（当前 false） | 徽标 | 按 false 渲染 |
| `calibrated` | gate | bool | 「已校准」标记 | 不显示 |
| `as_of` | gate（UTC） | ISO8601 | 推理时刻 | `—` |
| `coverage` | gate | 0-1（全桶均值） | 全局覆盖率 | `—` |
| `missing_price_buckets` | gate | str[] | 「N 个桶缺价格序列」 | 隐藏 |
| `probabilities` | gate | object（桶→明细） | 桶行列表 | `{}` → 「无受影响桶」 |
| `probabilities[b].p_up` | gate | 0-1 | 百分比 + 概率条 | 跳过该桶 |
| `probabilities[b].coverage` | gate | 0-1 | 覆盖率列 | `—` |
| `probabilities[b].missing` | gate | str[] | 缺失数 | `—` |

**单位约定**：概率与覆盖率一律 0-1 浮点，前端显示时 ×100 并保留 1 位小数；不传百分比。

## 3. 降级分支（全部 FAIL-OPEN）

```mermaid
flowchart TD
    D0{"state 文件存在?"} -->|否| X1["current=null → 整个面板既有空态（不变）"]
    D0 -->|是| D1{"components.m1 存在?"}
    D1 -->|否| X2["current.m1=null → 「M1 影子模型未产出」"]
    D1 -->|是| D2{"available=true?"}
    D2 -->|否| X3["区块灰字 + reason（如 model_unavailable）"]
    D2 -->|是| D3{"probabilities 为空?"}
    D3 -->|是| X4["「本次事件无受影响桶」"]
    D3 -->|否| D4["渲染桶行（按 p_up 降序）"]

    style X2 fill:#3f3f1e,stroke:#d4d44a,color:#fff
    style X3 fill:#3f3f1e,stroke:#d4d44a,color:#fff
    style X4 fill:#3f3f1e,stroke:#d4d44a,color:#fff
    style D4 fill:#1e3a5f,stroke:#4a9eff,color:#fff
```

## 4. 与既有数据的边界

| 既有键 | 本次是否变动 |
|---|---|
| `current.macro` / `chain_trace` | 不变 |
| `current.arbiter` / `asset_impacts` | 不变 |
| `current.sub_sector_*` | 不变 |
| `history[]` / `shadow_closes[]` | 不变（`shadow_closes` 与 M1 无关，是 22 影子平仓） |

## 5. 数据量估算

单次响应新增：12 个顶层标量 + `12 桶 × 3 字段`，典型 < 2 KB。
不新增网络请求，不新增 DB 查询，不新增文件读写。
