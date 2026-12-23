# DESIGN — 29 三环训练与四维辅证 · 数据消费图（v0.1）

> 对应 SPEC：[SPEC-29-三环训练与四维辅证契约-v0.1.md](./SPEC-29-三环训练与四维辅证契约-v0.1.md)
> 日期：2026-12-23　用途：评审输入；标 producer / consumer / owner、字段与单位、降级分支

## 1. 数据消费图

```mermaid
flowchart LR
    subgraph S["数据源（owner：18/19/40/48，非本 SPEC）"]
        S1["19-DAL mm_metrics<br/>funding_rate_pct 28,778 行<br/>open_interest 2,200 行（2 个月）"]
        S2["19-DAL 日线 close_1d<br/>+ 11 域 klines CSV（研究口径）"]
        S3["40 macro_constraint.json<br/>⚠ 本机不存在（仅 params）"]
        S4["48 runtime/regime<br/>⚠ 目录为空"]
        S5["39 newsflash + 标注集 320 条<br/>ml_data/annotations/*.jsonl"]
    end

    subgraph P["生产者（owner：29 事件驱动）"]
        P1["micro_features.py<br/>（既有，不改）"]
        P2["cross_asset_aggregates.py<br/>（既有，不改）"]
        P3["dal_features.py<br/>（既有，不改）"]
        P4["macro_dal_context.py<br/>（既有，不改）"]
        P5["★ aux_context.py<br/>四维 → support 映射（新增）"]
        P6["★ scripts/run_three_ring.py<br/>R1→R3 编排（新增）"]
        P7["m1_model label_mode=mag<br/>（R1 已落地）"]
        P8["★ R2 语义方向训练<br/>（待建 · Q4 裁决后才启动）"]
    end

    subgraph K["产物键（写盘）"]
        K1["mv_* / ev_x_* / dal_*<br/>样本内既有特征列"]
        K2["support_tech ∈ [0,1]<br/>support_breadth ∈ [0,1]（新增）"]
        K3["support_macro / support_micro<br/>available=false → mask=1（新增）"]
        K4["p_mag_oof ∈ [0,1]<br/>折外概率（反泄漏关键）"]
        K5["sem_dir ∈ {-1,0,+1} · sem_conf ∈ [0,1]<br/>（R2，待建）"]
        K6["hit_mag ∈ {0,1} = 1{|fwd_ret_24h| &gt; p70(train)}<br/>hit_dir ∈ {0,1} = 1{sign(sem_dir)·ret &gt; 0}（仅 sem_dir≠0）"]
        K7["models/model_manifest.json（R1 既有）"]
        K8["models/semantic/model_manifest.json（R2 新增）"]
        K9["models/aux/model_manifest.json（R3 新增）"]
        K10["runtime/runs/r{1,2,3}_*.json<br/>ring_output.v1（新增产物键）"]
        K11["runtime/candidates/r3_*.json<br/>+ review_queue.jsonl"]
        K12["64/registry/experiment_ledger.json<br/>64/registry/negative_index.json（64 写）"]
        K13["runtime/aux_state.json<br/>aux_state.v1（新增·生产侧：aux_verdict / confidence_mult / p_final）"]
    end

    subgraph C["消费者（读）"]
        C1["R3 训练（aux 模型）"]
        C2["★ 三环看板前端<br/>只读 runtime/runs/*.json"]
        C3["64 close_loop / gate45 / monitor<br/>（CLI+JSON）"]
        C4["生产推理 event_gate_runner / light_model<br/>（本次不改，默认不读 R3 产物）"]
        C5["人工复核 review_queue"]
    end

    S1 --> P3
    S1 --> P4
    S2 --> P1
    S2 --> P2
    S3 -.缺失→degraded no_macro_product.-> P4
    S4 -.缺失→degraded no_regime.-> P4
    S5 --> P7
    P1 --> K1
    P2 --> K1
    P3 --> K1
    P4 --> K1
    P1 --> P5
    P2 --> P5
    P3 --> P5
    P4 --> P5
    P5 --> K2 & K3
    P7 --> K4
    P7 --> K7
    S5 --> P8
    P8 --> K5
    P8 --> K8
    K1 --> P6
    K2 --> P6
    K3 --> P6
    K4 --> P6
    K5 --> P6
    P6 --> K6
    P6 --> K9
    P6 --> K10
    K2 & K3 & K4 & K5 & K6 --> C1
    C1 --> K9
    K10 --> C2
    K10 --> C3
    P5 -->|"生产推理（aux_context + R3 模型）"| K13
    K9 --> K13
    K13 --> C2
    K13 -.默认不读（gate=false）.-> C4
    C3 --> K11
    K11 --> C5
    C3 --> K12
    K7 -.仅人工批准后.-> C4
    P7 -.方向由矩阵 + R2 给，辅证不产方向.-> C4

    style P5 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style P6 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style K2 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style K3 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style K4 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style K5 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style K10 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style P8 fill:#1e3a5f,stroke:#4a9eff,color:#fff
    style S3 fill:#5f1e1e,stroke:#ff6b6b,color:#fff
    style S4 fill:#5f1e1e,stroke:#ff6b6b,color:#fff
```

## 2. 字段与单位（评审逐个核对）

| 产物键 | 类型 / 值域 | 单位 | producer | consumer | 缺失/降级 |
|---|---|---|---|---|---|
| `mv_rsi14` / `mv_atr_compress` / `mv_volume_ratio` / `mv_ma200_dist` / `mv_trend_regime` | float / 见 `micro_features` 中性值 | 无量纲（比值、÷100） | `micro_features` | `aux_context`(tech) | 不足 → 中性值且**不计** `mv_available_n` |
| `ev_x_breadth` | float [0,1] | 比例 | `cross_asset_aggregates` | `aux_context`(breadth) | 桶<3 或 bar<21 → 0 + degraded |
| `dal_funding_z` / `dal_oi_change_7d` | float | zscore / 变化率 | `dal_features` | `aux_context`(micro) | DAL 不可用 → 中性 0 且不计 `dal_available_n` |
| `support_tech` / `support_breadth` | float [0,1] | 支持度 | `aux_context` | R3 训练 | `available=false` → mask=1 |
| `support_macro` / `support_micro` | float [0,1] | 支持度 | `aux_context` | R3 训练 | 现状必为 mask=1（§1.3 实测） |
| `p_mag_oof` | float [0,1] | 概率 | R1 逐折 | R3 训练 | 缺折 → 行丢弃并计数，禁止 0 填充 |
| `sem_dir` / `sem_conf` | int {-1,0,1} / float [0,1] | 方向 / 置信 | R2 | R3（可选） | R2 未过门禁 → 整列 mask=1 |
| `hit` | int {0,1} | 二值 | `run_three_ring` | R3 训练 | 标签空 → 抛错，不产 ring_output |
| `threshold` | float | 比例（% ÷100） | R1 train p70 | R3 复算标签 | 禁止在 valid/test 重估 |
| `ring_output.v1.metrics` | dict | BSS（无量纲）/ Spearman / AUC | `run_three_ring` | 64 台账 / 前端 | 45 不可达 → verdict=ERROR 只入候选 |
| `gate.shadow_allowed` | bool | — | 训练脚本 | 生产推理 | 恒 false（三环均为非方向标签） |

## 3. 降级分支（9 条，必须逐条画出并核对）

| # | 触发 | 分支 |
|---|---|---|
| 1 | 19 DAL 不可用 | 微观/宏观兜底维度 `available=false`，`degraded=["dal_unavailable"]`，样本其余维度照常 |
| 2 | 40 `macro_constraint.json` 缺失 | 宏观维退 `macro_dal_context`；本机实测即此分支 |
| 3 | 40/48 都缺失 | 宏观维 `available=false`，`mask=1`，不计入 `available_n` |
| 4 | 桶无对应序列（fx 无量能） | 该子项不参与 support 加权，其余子项按比例归一 |
| 5 | `as_of` 之后有数据 | `bisect_right` 截断，`detail.n_truncated` 计数 |
| 6 | 样本/标签为空 | 抛错退出，**不产** `ring_output.v1` |
| 7 | R1 无 OOF（折数不足） | R3 拒绝训练，退出码非 0，写明原因 |
| 8 | 45 门禁不可达 | `verdict=ERROR`，只写 `runtime/candidates`，不并 registry |
| 9 | 64 CLI 缺失/异常 | 三环照跑，`ring_output.degraded += "ledger_offline"`，台账手工补登记 |

## 4. 三图自检交叉表

| 检查 | 判据 | 结果 |
|---|---|---|
| 数据图 ↔ SPEC | SPEC §1.3/§3.1/§4 的每个键（`mv_*`、`ev_x_breadth`、`dal_*`、`support_*`、`p_mag_oof`、`sem_dir`、`hit`、`ring_output.v1`、两份新 manifest）都有 producer 与 consumer；单位表与 SPEC 一致 | 待评审核对 |
| 上下文掩蔽正确 | 宏观/微观当前 mask 率必为 1.0，图上标红虚线，前端必须显示「不可用」而非 0.5 | 待评审核对 |
| 反泄漏 | `p_mag_oof` 是 R3 唯一概率入口，图上无「in-sample 概率 → R3」的边 | 待评审核对 |
| 无前端重算 | 前端只读 `runtime/runs/*.json`，不在浏览器重算 support/BSS | 待评审核对 |
