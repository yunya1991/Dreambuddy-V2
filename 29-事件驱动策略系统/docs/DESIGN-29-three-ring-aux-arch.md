# DESIGN — 29 三环训练与四维辅证 · 架构链路图（v0.1）

> 对应 SPEC：[SPEC-29-三环训练与四维辅证契约-v0.1.md](./SPEC-29-三环训练与四维辅证契约-v0.1.md)
> 日期：2026-12-23　用途：评审输入；标「本次改」「本次新增」「本次不改」「越界点」

## 1. 架构链路图

```mermaid
flowchart TD
    subgraph SRC["数据源层（本次不改 · 只读）"]
        A1["19-DAL mm_metrics<br/>funding / OI / 多空 / fedwatch"]
        A2["19-DAL 日线 close_1d<br/>11 域 klines CSV（研究口径）"]
        A3["40 macro_constraint.json<br/>⚠ 本机不存在 · 缺口"]
        A4["48 runtime/regime<br/>⚠ 目录为空 · 缺口"]
    end

    subgraph FEAT["特征构建（本次不改 · 全部已存在）"]
        B1["micro_features.py<br/>技术维原料 mv_*"]
        B2["cross_asset_aggregates.py<br/>广度维原料 ev_x_breadth"]
        B3["dal_features.py<br/>微观维原料 dal_*"]
        B4["macro_dal_context.py<br/>宏观维兜底 fedwatch/DFII10"]
    end

    subgraph SAMPLES["样本层（本次不改）"]
        C1["ml_data/experiments/*.jsonl<br/>event_samples_*（含 forward_abs_return_24h）"]
    end

    subgraph AUX["★ 本次新增：四维辅证统一入口"]
        D1["aux_context.py<br/>aux_context(bucket, as_of)"]
        D2["AuxProvider 协议<br/>tech / breadth / macro / micro"]
        D3["support∈[0,1] + available + degraded<br/>缺失→mask=1，禁止 0 填充"]
    end

    subgraph RING["三环训练（R1 已落地；R2/R3 本次新增契约，代码待 Plan）"]
        E4["★ scripts/run_three_ring.py<br/>三环编排执行（新增）"]
        E1["R1 幅度环（已落地）<br/>m1_model.label_mode=mag"]
        E2["R2 语义方向环（待建）<br/>四元组→sem_dir/sem_conf"]
        E3["R3 四维辅证环（本次新增）<br/>p_mag_oof + 四维 → hit 采信"]
    end

    subgraph ART["产物层（本次新增 ring_output.v1）"]
        F1["models/model_manifest.json<br/>（R1 既有键）"]
        F2["models/semantic/model_manifest.json<br/>（R2 新增）"]
        F3["models/aux/model_manifest.json<br/>（R3 新增）"]
        F4["runtime/runs/r1|r2|r3_*.json<br/>ring_output.v1（新增产物键）"]
        F5["runtime/candidates/*.json<br/>+ review_queue.jsonl"]
    end

    subgraph ORCH["64 域口径与编排（跨域 · 只经 CLI+JSON）"]
        G1["64/scripts/orchestrate.py --state<br/>该不该重训（0/2/1）"]
        G2["64/scripts/close_loop.py --bundle<br/>查重/判定/台账/登记"]
        G3["64/pipeline/gate45.py<br/>→ 45 api.cli gate（退出码为准）"]
        G4["64/registry/*<br/>experiment_ledger / negative_index"]
    end

    subgraph PROD["生产推理（本次不改 · 只消费）"]
        H1["event_gate_runner / light_model<br/>components['m1']"]
        H2["runtime/event_veto_state.json<br/>runtime/event_signal_state.json"]
        H3["22 执行引擎 / 50-NN / 42 适配器<br/>🔴 越界红线：禁止任何写回"]
    end

    subgraph FE["前端（本次新增只读看板）"]
        I1["三环看板 + 四维辅证卡<br/>只读 runtime/runs/*.json"]
    end

    A1 --> B3
    A1 --> B4
    A2 --> B1
    A2 --> B2
    A3 -.缺口：degraded.-> B4
    A4 -.缺口：degraded.-> B4
    B1 --> C1
    B2 --> C1
    B3 --> C1
    B4 --> C1
    C1 --> E1
    C1 --> E2
    B1 --> D2
    B2 --> D2
    B3 --> D2
    B4 --> D2
    D2 --> D1 --> D3
    E1 -->|"OOF 概率 p_mag_oof（反泄漏）"| E3
    E2 -->|"sem_dir_oof / sem_conf_oof（必需；R2 未建→弃权）"| E3
    D3 -->|"tech/breadth/macro/micro support"| E3
    E3 -->|"verdict / confidence_mult（只门控不反转）"| J1["★ decider：综合决策<br/>direction=sem_dir if confirm else 0"]
    E1 --> F1
    E2 --> F2
    E3 --> F3
    E1 --> F4
    E2 --> F4
    E3 --> F4
    F4 --> G2
    G2 --> G3
    G3 --> F5
    G2 --> G4
    G1 -->|"跑/不跑（只判定不执行）"| E4
    E4 --> E1
    E4 --> E2
    E4 --> E3
    F1 -.仅人工复核通过后才可.-> H1
    F5 -.候选不动生产.-> H1
    H1 --> H2
    H2 --> H3
    F4 --> I1
    F3 --> I1
    J1 --> J2["runtime/aux_state.json<br/>decision.v1（新增·生产侧）"]
    J2 --> I1
    J2 -.gate=false 默认不读.-> H1

    style J1 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style J2 fill:#1e3a5f,stroke:#4a9eff,color:#fff

    style D1 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style D2 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style D3 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style E3 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style E4 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style E2 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style F2 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style F3 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style F4 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style A3 fill:#5f1e1e,stroke:#ff6b6b,color:#fff
    style A4 fill:#5f1e1e,stroke:#ff6b6b,color:#fff
    style H3 fill:#5f1e1e,stroke:#ff6b6b,color:#fff
    style E1 fill:#5f4a1e,stroke:#ffb84a,color:#fff
```

## 2. 本次改 / 本次新增 / 本次不改 / 越界点

| 分类 | 对象 | 说明 |
|---|---|---|
| **本次新增（契约）** | `docs/SPEC-29-三环训练与四维辅证契约-v0.1.md` | 三环定义、`ring_output.v1`、`aux_context` 签名、四维降级表、准入门槛 |
| **本次新增（契约·2026-12-23 修正）** | SPEC §2.1 / §3.7 | **R2↔R3 互为依赖**：训练层 R2→R3 单向（OOF），评估层 R3 校验 R2（`p0/p1`），决策层 R3 门控 R2（`confirm/veto/abstain`，永不反转）；新增 `decision.v1` 综合决策产物 |
| **本次新增（P0 代码，待 Plan）** | `event_driven/aux_context.py` | 四维统一入口 + `AuxProvider` 协议 + 固定 support 公式 |
| **本次新增（P0 代码，待 Plan）** | `scripts/run_three_ring.py` | 按 R1→R3（R2 可并行）执行，落 `ring_output.v1` |
| **本次新增（P0 代码，待 Plan）** | `config/training_specs/29-r{1,2,3}.json` | 三份 `training_spec.v1` 口径声明（只读供 64 登记） |
| **本次新增（P1，待判）** | `scripts/build_semantic_labels.py` | R2 扩样本/双标仲裁产物（Q4 裁决后才做） |
| 本次不改 | `micro_features.py` / `cross_asset_aggregates.py` / `dal_features.py` / `macro_dal_context.py` | 四维直接复用，**不改公式**；support 映射写在 `aux_context.py` 内，不侵入特征模块 |
| 本次不改 | `m1_model.py` 的 `label_mode=mag` 与 gate 护栏 | R1 已落地，R3 只消费其 OOF 概率 |
| 本次不改 | `event_level_split`（70/15/15 + embargo 5d） | 与 64 `event_purged` 同协议，由 `verify_29_parity.py` 对拍 |
| 本次不改 | `criteria.lock`（lock-v3） | 只读；§6.2/§6.3 门槛须人工写入 |
| 本次不改 | `EVENT_ASSET_MATRIX` / 阈值 / `event_gate_runner` / `veto_reader` | 三环产物默认 `shadow_allowed=false`，不进门禁决策 |
| 本次不改 | 64 域任何文件 | 只经 CLI + JSON 调用（`orchestrate/close_loop/gate45`） |
| 越界红线 | 22 执行引擎 / 50-NN 注册表 / 42 适配器 | **禁止**任何写回、开仓、改配置；R3 不产方向 |

## 3. 调用方向与写盘产物

- 调用方向：`只读源 → 特征 → 样本 → 三环训练 → ring_output/候选 → 45 门禁 → 人工`，**单向**。不存在「门禁结果回写样本」「候选回写 models」的边。
- 环间方向：`R1 → R3`（必需，OOF）、`R2 → R3`（可选）；**R3 不得反向影响 R1/R2**（否则等于用辅证改标签）。
- 新增写盘产物：
  - `runtime/runs/r1_*.json` / `r2_*.json` / `r3_*.json`（`ring_output.v1`）；
  - `models/semantic/model_manifest.json`、`models/aux/model_manifest.json`；
  - `runtime/candidates/r3_*.json`、`runtime/review_queue.jsonl`（追加）。
- 读盘项：`ml_data/experiments/*.jsonl`（只读）、`models/model_manifest.json`（R1 OOF 依据）、40 `macro_constraint.json`（缺失→降级）、19 DAL（只读）、`criteria.lock`（只读）。
- 64 侧只写它自己的 `64/registry` 与 `64/docs/reports`；29 不写任何 64 文件。

## 4. 域边界

| 域 | 关系 |
|---|---|
| 29 事件驱动 | 生产者（三环训练与四维辅证唯一归属域） |
| 11 易经 | 只读复用公式口径（技术指标），**不 import** 其 `scripts/`；仅 klines CSV 研究口径 |
| 54 L1 聚合层 | 广度语义来源（X07/D-G04），29 自算桶级投影；n≥30 时才可能用 54 真值 |
| 40 周期神经网络 | 只读 `macro_constraint.json`（本机缺失）；缺口归 40 补历史序列 |
| 48 涌现架构 | 只读 regime 产物（本机为空）；缺失即降级 |
| 18/19 数据层 | 只读 DAL 表；历史序列缺口归 18/19 补 |
| 64 训练体系 | 口径/台账/门禁/编排的 SSoT，只经 CLI+JSON；64 不训练、不写 29 |
| 45 评测系统 | 判定权威（退出码 0/2/3/4） |
| 22 / 42 / 50 | **越界红线**，三环不触达 |

## 5. 三图自检交叉表

| 检查 | 判据 | 结果 |
|---|---|---|
| 链路图 ↔ SPEC | SPEC §2 三环、§3.2 `aux_context`、§3.5 门禁链、§5 64 复用表在图里都有节点；图中无 SPEC 未授权的边（无「R3→R1/R2」、无「门禁→models」、无「29→22/50 写回」） | 待评审核对 |
| 数据图 ↔ SPEC | SPEC §1.3 四维覆盖、§3.1 `ring_output.v1` 字段、§4 责任划分的每个产物键都有 producer/consumer；宏观/微观缺口均画成虚线降级边 | 待评审核对 |
| 前端图 ↔ SPEC | 三环各一区 + 四维四卡 + 缺口提示；空态/降级态/免责块/单位（概率、% 、bp）齐备；示例值标「示例」 | 待评审核对 |
