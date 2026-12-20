# DESIGN-15-alloc-drift-alert-data — 数据消费图（M1 告警）

> 配套 SPEC：`SPEC-ALLOC-DRIFT-ALERT-v0.1.md`
> 每段标 producer / consumer / owner；字段带单位；前端零重算；含全部降级分支。

```mermaid
flowchart LR
  %% ========== 数据源 ==========
  subgraph SRC["数据源（40 域，本次不改）"]
    A["asset_alloc.py<br/>producer"]
    P1[("allocation_plan.json<br/>owner=40<br/>allocation_plan.v1")]
    P2[("weights_history.json<br/>owner=40<br/>weights_history.v1")]
  end

  %% ========== 采集/判定（15 域，本期新增） ==========
  subgraph PROC["15 域判定（本期新增，纯只读）"]
    SCAN["alloc_drift_alert.py<br/>consumer + 判定"]
    LED[("alloc_drift_ledger.v1<br/>owner=15<br/>去重键=sha1(quarter|run_hash|kind|class)")]
    PAY["alloc_drift_alert.v1<br/>dry-run payload（不外发）"]
  end

  %% ========== 消费端 ==========
  subgraph CONS["消费端"]
    FA["feishu_alert.send_alert<br/>owner=15"]
    G1["trading 群<br/>warning"]
    G2["management 群<br/>info"]
  end

  %% ========== 既有前端（本次不改，只读） ==========
  subgraph FE["3.1-FRONTEND（本次不改）"]
    API["/api/cycle/allocation<br/>白名单裁剪"]
    TB["表 B 当期快照（8 类）<br/>零重算"]
  end

  %% ========== M2 已实现 / M3 后置（虚线） ==========
  subgraph LATER["M2 已实现（18/19）· M3 后置"]
    COL["18 域长期采集<br/>yfinance period=max / FRED"]
    MM[("19 mm_metrics<br/>source=yahoo_long / fred")]
    BT["walk-forward 回测（M3）<br/>季度滚动"]
  end

  %% ========== 正常链路 ==========
  A --> P1
  A --> P2
  P1 -->|"target（%，8 类齐全）<br/>band.hit / band.status<br/>turnover.est_annual_pct（%）/ limit_pct（%）<br/>constraints.clamped / clamped_rel<br/>as_of_quarter / run_hash / degraded"| SCAN
  P2 -->|"entries.seq / as_of_quarter<br/>target（%）/ run_hash<br/>history_conflict"| SCAN
  SCAN -->|"查重键命中则跳过"| LED
  SCAN -->|"payload"| PAY
  SCAN -->|"warning / info"| FA
  FA --> G1
  FA --> G2
  P1 -.->|只读| API -.-> TB

  %% ========== 降级 / fail-open ==========
  P1 -. "缺失 / 解析失败 → not_ready，不发" .-> SCAN
  P2 -. "entries<2 → D1 not_run(history_lt_2)" .-> SCAN
  P2 -. "history_conflict=true → D1 not_run + 1 条 info" .-> SCAN
  P1 -. "degraded=true → 仅 1 条 info" .-> FA
  SCAN -. "run_hash 与台账相同 → 幂等退出" .-> LED
  FA -. "发送失败重试 1 次，仍失败→退出码 2，台账不写" .-> LED

  %% ========== 后置链 ==========
  COL --> MM --> BT
  P1 -.->|M3 校准目标| BT

  classDef nochange fill:#1e293b,stroke:#475569,stroke-dasharray:4 3,color:#94a3b8
  classDef proc fill:#0b3a2e,stroke:#34d399,color:#d1fae5
  classDef store fill:#1e1b4b,stroke:#818cf8,color:#e0e7ff
  classDef later fill:#2a1f0b,stroke:#f59e0b,stroke-dasharray:4 3,color:#fde68a
  class A,P1,P2,API,TB nochange
  class SCAN,FA,COL proc
  class LED,PAY,MM store
  class BT later
```

## 字段契约（consumer 侧只读，不重算）

| 字段 | 来源 | 类型 / 单位 | 用途 | 缺失时 |
|---|---|---|---|---|
| `target[8类]` | allocation_plan | number / %（Σ=100） | D1 本期值 | 该类显「—」，不补 0 |
| `saa[8类]` | allocation_plan | number / % | 卡片「参考基准」列 | 「—」 |
| `band.hit[]` / `band.status` | allocation_plan | string[] / enum | D3 | 空数组 = 未触发 |
| `band.trigger_pp` | allocation_plan | number / pp（5.0） | 卡片阈值注 | 「—」 |
| `turnover.est_annual_pct` / `limit_pct` | allocation_plan | number / %（20.0） | D2 | D2 `not_run` |
| `constraints.clamped[] / clamped_rel[]` | allocation_plan | string[] | D3 | 空数组 |
| `as_of_quarter` / `run_hash` | allocation_plan | string | 标题 / 去重 | 缺 → `not_ready` |
| `degraded` / `degraded_reasons[]` | allocation_plan | bool / string[] | 降级分支 | 视为 false |
| `entries[].seq / as_of_quarter / target / run_hash` | weights_history | number / string / map | D1 基线与当期 | entries<2 → not_run |
| `history_conflict` | weights_history | bool | D1 可信度 | true → not_run |

## 双源与一致性

| 项 | 结论 |
|---|---|
| 份额数据双源？ | 否。唯一源为 40 `allocation_plan.json` + `weights_history.json` |
| 历史 vs 快照 | `snapshots/alloc/{quarter}.json` 只留档，**不参与**判定（避免双写口径漂移） |
| 前端是否重算 | 否。表 B 只渲染 `/api/cycle/allocation` 白名单字段；告警脚本同样只读不重算 |
| 告警是否回写 | 否。仅写 15 域 `runtime/alloc_drift_ledger.json` |

## 降级分支（fail-open 顺序）

1. 产物缺失/损坏 → `not_ready`，不发，退出码 0。
2. `degraded=true` → 只发 1 条 info（原因透传），不做 D1/D2/D3。
3. `entries<2` → D1 `not_run(history_lt_2)`；D2/D3 继续。
4. `history_conflict=true` → D1 `not_run(history_conflict)` + 1 条 info；D2/D3 继续。
5. `run_hash` 未变（与台账最近一次相同）→ 全部幂等跳过。
6. 飞书失败 → 退出码 2，台账不写，可次日重发。

## 后置链（M2 已实现，M3 虚线）

- **M2（已实现）**：`18/data_center/cli/backfill_yahoo_series_to_dal.py` → `19 mm_metrics`（`source=yahoo_long`、`metric=close`、日频 UTC 午夜、`period=max`、幂等）；云端 `18/scripts/yahoo_dal_refresh.sh` + cron 23:25。实测覆盖：SPY 1993 / QQQ 1999 / GLD 2004 / FXI 2004 / IEF·TLT 2002 / CPER 2011 / MCHI 2011，合计 46,686 行。
- **M3（待立 SPEC）**：月末聚合 → walk-forward 回测 → 参数候选；仅离线产出，不写 40 产物、不改表 B。门禁见 SPEC §8.2。
