# DESIGN — 29 美股子板块细分与事件推演 · 架构链路图（v0.1）

> 对应 SPEC：[SPEC-29美股子板块细分与事件推演-v0.1.md](./SPEC-29美股子板块细分与事件推演-v0.1.md)
> 日期：2026-12-22　用途：评审输入，标注「本次改」「本次不改」「越界点」

## 1. 架构链路图

```mermaid
flowchart TD
    subgraph SRC["数据源层（本次不改）"]
        A1["18 数据获取中心<br/>金十快讯 / 华尔街见闻快讯+深度"]
        A2["宏观日历<br/>CPI/NFP/FOMC"]
    end

    subgraph C39["39 金融语义蒸馏（本次不改）"]
        B1["semantic_events.jsonl<br/>event_type / scope / symbols"]
        B2["hot_news.json<br/>头条要闻榜"]
    end

    subgraph D29["29 事件驱动策略系统"]
        C1["event_asset_matrix.py<br/>canonical_event_type / infer_sub_type<br/>12 桶方向矩阵"]
        C2["★ sub_sector_matrix.py（新增）<br/>SUB_SECTOR_DEFS / SUB_SECTOR_MATRIX<br/>继承规则 / 冲突判定"]
        C3["event_arbiter_adapter.py<br/>build_asset_impacts（改：加子板块）<br/>build_proposals（改：加子板块提案）"]
        C4["event_gate_runner.py<br/>_apply_arbiter（改：写 sub_sector_*）"]
        C5["VetoState 1.5<br/>runtime/event_veto_state.json"]
        C6["veto_reader.py<br/>check_sector_veto（不改）<br/>★check_sub_sector_veto（新增）"]
        C7["event_gate_audit.jsonl<br/>（改：加 sub_sector 审计段）"]
        C8["sector_map.py<br/>5 个半导体赛道（本次不改）"]
    end

    subgraph D15["15 监控告警（本次不改实现，只消费）"]
        M1["读取 audit.sub_sector<br/>conflicts / expired 告警"]
    end

    subgraph D22["22 执行引擎（本次不改）"]
        E1["下单网关<br/>消费 VetoState"]
        E2["check_sector_veto 调用点"]
    end

    subgraph API["3.1 前端 API 层"]
        F1["fundamental_snapshot.py<br/>event-reasoning（改：透传 sub_sector_impacts）"]
    end

    subgraph FE["3.1 前端"]
        G1["EventReasoningPanel.tsx<br/>AssetImpactBoard（改：两级展开）"]
        G2["12 桶兼容视图（保留）"]
    end

    A1 --> B1
    A2 --> B1
    A1 --> B2
    B1 --> C1
    B2 --> C1
    C1 --> C2
    C2 --> C3
    C3 --> C4
    C4 --> C5
    C5 --> C6
    C5 --> F1
    C6 --> E2
    E2 --> E1
    F1 --> G1
    F1 --> G2
    C4 --> C7
    C7 -.审计消费.-> M1
    C8 -.现有赛道层，独立旁路，与子板块矩阵互不调用.-> C6
    C2 -.方向来源.-> C3
    C8 -.主体证据，不参与方向.-> C3

    style C2 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style C3 fill:#3d2f1a,stroke:#e0a458,color:#fff
    style C4 fill:#3d2f1a,stroke:#e0a458,color:#fff
    style C6 fill:#3d2f1a,stroke:#e0a458,color:#fff
    style F1 fill:#3d2f1a,stroke:#e0a458,color:#fff
    style G1 fill:#3d2f1a,stroke:#e0a458,color:#fff
```

图例：★ = 新增；橙色 = 本次改动；未着色 = 本次不改。

> v0.2 修订（评审 D1/D5）：`check_sub_sector_veto` 独立新增，`check_sector_veto` 内部不改，只在返回 None 后追加一次调用；`sub_sector_matrix`（方向）与 `sector_map`（主体证据）互不调用。

## 2. 调用方向与边界

| 层 | 调用方向 | 本次动作 | 边界约束 |
|---|---|---|---|
| 39 → 29 | 事件流单向 | 不改 | 29 不反写 39 |
| 29 内部 | matrix → adapter → runner → VetoState | 新增子板块段 | 子板块层只读事件，不读持仓 |
| 29 → 22 | VetoState 单向 | 只增字段 | 22 不感知子板块实现，只消费 targets |
| 29 → API | runtime 文件 | 只增 `sub_sector_impacts` | 不改 `asset_impacts` |
| API → 前端 | JSON | 只增字段 | 前端缺字段时降级为「未启用」 |

## 3. 本次不改清单（评审须确认未越界）

1. `event_asset_matrix.py` 的 12 桶定义与 `EXPOSURE_BUCKETS` 顺序；
2. `rate_expectation_chain.RISK_BUCKETS`（是否升级 energy/industrial_metal 另行决策）；
3. `sector_map.py` 的 5 个半导体赛道；
4. 22 下单网关与 50-NN 注册表；
5. M1 训练标签与特征；
6. 39 采集器与 `wallstreetcn_collector`。

## 4. 越界点（需评审明确否决或批准）

| # | 越界描述 | 风险 | 建议 |
|---|---|---|---|
| X1 | 本 SPEC §8 提到「事件类型误判修正（芯片→product_tech）」 | 触及 `canonical_event_type` 关键词优先级，属另一变更面 | **拆为独立子项**，本 SPEC 只依赖其结论，不夹带实现 |
| X2 | 子板块 ETF 通过 `inherit_from` 继承个股子板块 | 引入二级映射，回放口径变复杂 | 批准，但 `inherit_from` 必须显式登记、单测覆盖 |
| X3 | `haven_gold` 与 `metal_gold` 双归属 | 同一标的两个方向来源 | 批准，冲突按 §4.4 放行 |
| X4 | 前端保留 12 桶兼容视图 | UI 复杂度上升 | 批准，默认折叠 |

## 5. 失败与降级路径

```mermaid
flowchart LR
    P1["sub_sector_matrix 导入失败"] --> P2["返回空 sub_sector_*<br/>旧行为不变"]
    P3["成员不在 live 注册表"] --> P4["标 no_tradable_member<br/>不产 target"]
    P5["冲突（同标的两向）"] --> P6["该标的放行 + 告警<br/>顶层 state 不变"]
    P7["EVENT_SUB_SECTOR_MODE=off"] --> P8["不计算，字节级回归"]
    P9["shadow 模式"] --> P10["只写审计与前端<br/>门禁不消费"]
```
