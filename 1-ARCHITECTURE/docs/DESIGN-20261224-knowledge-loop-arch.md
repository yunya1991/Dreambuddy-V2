# DESIGN — 信息汇聚→检索→推理→标注 架构链路图（v0.1）

> 配套 SPEC：[SPEC-20261224-信息汇聚检索推理标注统一闭环-v0.1](./SPEC-20261224-信息汇聚检索推理标注统一闭环-v0.1.md)
> 日期：2026-12-24　｜　性质：评审输入（非实现）
> 图例：实线 = 已有链路（本次沿用）　虚线 = 本 SPEC 新增的封装　粗框 = 本 SPEC 交付物

---

## 1. 全域链路（入口 → 模块 → 调用方向 → 写盘产物）

```mermaid
flowchart TD
    subgraph SRC["外部源"]
        S1["行情/宏观 FRED yfinance LME EIA"]
        S2["链上/衍生品 coinglass binance deribit coinmetrics"]
        S3["快讯/新闻 jin10 cls odaily cryptopanic gdelt"]
        S4["预测市场 Polymarket Kalshi"]
    end

    subgraph D18["18 数据获取中心 · 82 采集器 · 唯一写入口"]
        C1["collectors/* 按类目 8 组"]
        C2["DataRecord 统一契约 + SqliteSink"]
    end

    subgraph D19["19 数据访问层 · DAL 2.0GB"]
        T1[("mm_metrics 354.9万行")]
        T2[("mm_events / mm_texts")]
        T3[("mm_metric_release_calendar / mm_metric_vintages")]
        T4[("pm_* 11 张表 quotes 27.4万")]
    end

    subgraph D23["23 四层闭环 · 材质化"]
        M1[("factor_panel_v1.db 190.6万行 / 53085 键")]
        M2["可用性判定 n_calendar_days>=250"]
    end

    subgraph D40["40 周期神经网络 · 资产分层 SSoT 本次不改"]
        A1["asset_classes.py 11 类 100 成员"]
        A2["G1_ANCHORS 6 锚"]
    end

    subgraph D31["3.1 前端已有统计链路 · 本次只用不改"]
        VP["visual_pool.py 代币池 G2"]
        PA["pool_analysis.v2 类内层次聚类 + 跨类 G1 矩阵"]
        VH["/dashboard/visual 四主 Tab<br/>数据研究 技术图表 八维状态 代币池"]
        VAPI["/api/visual/{overview,cards,eight-dim,pool,research}"]
    end

    subgraph D29["29 事件驱动 · 检索与推理"]
        F0["**AssetFrame builder** 横切面 pivot"]
        R1["R1 幅度 已落地"]
        R2["R2 语义方向 未落地"]
        R3["R3 四维辅证 契约已出"]
        RT["**RetrievalPacket** 封装"]
        AN["analog_forecast k=12 6维加权"]
        CR["cycle_regime 美林四象限"]
        PM["pm_dal_source 只读"]
        CASE[("event_case_library 案例库")]
        DP["**DecisionPacket** 合成"]
    end

    subgraph D64["64 模型训练体系 · 口径 本次不改"]
        LS["label_schema.v1.json"]
    end

    subgraph D65["65 标注系统工程 · 执行层 本次不改"]
        AT["标注台 127.0.0.1:8098"]
        AG["双盲双标 + 仲裁 + α"]
        EX["export 四项门禁"]
    end

    subgraph OUT["产物"]
        O1[("gold_*.jsonl + label_manifest")]
        O2[("asset_frame / retrieval_packet / decision_packet 运行时 JSON")]
    end

    S1 --> C1
    S2 --> C1
    S3 --> C1
    S4 --> C1
    C1 --> C2
    C2 --> T1
    C2 --> T2
    C2 --> T3
    C2 --> T4

    T1 --> M1
    T2 --> M1
    M2 --> M1
    A1 --> A2
    A1 --> VP
    VP --> PA
    PA -.->|layer / same_cluster| F0
    PA -.->|corr_cluster 权重 0.15| RT
    M1 -.->|八维投影| VAPI
    F0 -.->|横切面只读投影| VAPI
    VAPI --> VH

    M1 -.->|只读 pivot| F0
    A1 -.->|layer 判定| F0
    T3 -.->|available_at 截断| F0
    T4 -.->|pm_link| F0
    F0 -.-> O2

    CASE --> AN
    T4 --> PM
    PM --> AN
    CR --> AN
    AN -.-> RT
    CR -.-> RT
    PM -.-> RT
    F0 -.-> RT
    RT -.-> O2

    RT --> DP
    R1 --> DP
    R2 -.->|仅 p_mag>=tau_hi 时调用| DP
    R3 -.->|只调采信 不产方向| DP
    MX["event_asset_matrix 矩阵共识"] -.->|matrix_consensus| DP
    DP -.-> O2

    DP -.-> AT
    RT -.-> AT
    F0 -.-> AT
    LS -.-> AT
    AT --> AG
    AG --> EX
    EX --> O1
    O1 -->|训练标签回喂| R1
    O1 -->|训练标签回喂| R2
    O1 -->|训练标签回喂| R3
```

### 关键读图要点

1. **写入口只有一个（18→19）**；23 只做材质化快照；29/65 全部只读。
2. **新增全部在虚线里**：`AssetFrame` / `RetrievalPacket` / `DecisionPacket` 三个封装，**没有新增服务、没有新增库、没有新增调度**。
3. **闭环在最后一跳**：`gold_*.jsonl` 回喂 R1/R2/R3 —— 这是"标注是突破瓶颈唯一手段"的落地位置。
4. **两条已存在的链路被复用而不是重建**：`visual_pool.py → pool_analysis.v2`（类内层次聚类 + 跨类 G1 矩阵）给 `AssetFrame` 提供 `layer/same_cluster`、给 `RetrievalPacket` 提供 `corr_cluster`；`/dashboard/visual` 四主 Tab 作为唯一前端入口，本 SPEC **不新开页面**。
5. **实现归属单一**（SPEC §3.6）：三个产物由 **29 域**唯一实现并落 `runtime/*.json`；**3.1 前端只做 `/api/visual/{frame,retrieval,decision}` 只读代理**（`readFile` 透传），前端与后端各自都不重算统计口径。
6. **矩阵是方向的第二来源**：`event_asset_matrix` 只经 `matrix_consensus` 进 `DecisionPacket`，与 R2 冲突时**只收缩不反向**；R2 只有 `p_mag ≥ τ_hi`（约 27%）才被调用，未命中即 `abstain`。

---

## 2. 域边界与越界检查

```mermaid
flowchart LR
    subgraph OK["允许的调用方向 只读"]
        direction LR
        A29["29"] -->|读表| A19["19 DAL"]
        A29 -->|读 DB 快照| A23["23 面板"]
        A29 -->|读配置| A40["40 asset_classes"]
        A65["65"] -->|读契约| A64["64 label_schema"]
        A65 -->|读任务 payload| A29
    end
    subgraph BAN["禁止"]
        direction LR
        B1["跨域 import 别的域 scripts/ B-001"]
        B2["新增 sys.path.insert B-003"]
        B3["29/65 写 19 或 23"]
        B4["用当前快照回填历史 PIT"]
    end
```

**本次不改**：18 采集器、19 表结构、23 materializer 与可用性门槛、40 asset_classes、**3.1 前端 `/dashboard/visual` 四 Tab 与 `visual_pool.py` 的聚类算法**、64 契约、65 标注台交互与门禁阈值。

---

## 3. PIT 时间轴（防泄漏的唯一依据）

```mermaid
flowchart LR
    E["事件时刻 T0 as_of"] --> Q1["只取 timestamp <= T0 的行"]
    Q1 --> Q2["只取 available_at <= T0 的行"]
    Q2 --> Q3["面板含 2027 未来行 必须截断并计数"]
    Q3 --> Q4["frame_id = symbol@T0"]
    Q4 --> Q5["四段 as_of 必须相等 否则拒绝"]
    Q5 --> Q6["截断数 >0 写 lineage.truncated_future_rows 并告警"]
```

---

## 4. 降级矩阵（每一段都必须有出口，不允许"看起来正常"）

| 段 | 触发 | 行为 | 字段 |
|---|---|---|---|
| L0 | 某维无源 | 整维剔除，`mask=0` | `mask[dim]=0, reason=no_source` |
| L0 | 有源当日缺 | 单值空，该维仍算存在 | `value=null, mask=1, reason=missing_at_as_of` |
| L0 | 面板含未来行 | 截断 + 计数 | `lineage.truncated_future_rows` |
| L1 | 同事件×桶样本 < 20 | 退回无条件分布 | `degraded=["pool_too_small"]` |
| L1 | 缺失维 | 剔除并重归一 | `degraded=["missing_dim:pm_implied_bps"]` |
| L1/L2 | 40/48 regime 缺失 | 不伪造 | `cycle.degraded=["regime_missing"]` |
| L2 | R2 未落地 | 弃权 | `verdict=abstain, direction=0, degraded=["r2_not_landed"]` |
| L2 | R1 未命中门控 | 不调 LLM | `sem_src=missing` |
| L3 | 正文缺失 | 允许标注但记缺口 | `text.body="unknown"` |
| L3 | α 未过 0.75 | 不导出 | 65 域既有门禁，退出码 3 |
