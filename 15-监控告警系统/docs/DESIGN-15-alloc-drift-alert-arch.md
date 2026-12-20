# DESIGN-15-alloc-drift-alert-arch — 架构链路图（M1 告警）

> 配套 SPEC：`SPEC-ALLOC-DRIFT-ALERT-v0.1.md`
> 本图只表达「入口 → 模块 → 调用方向 → 域边界 → 写盘产物」；不含文件行号与函数实现（属 Plan）。

```mermaid
flowchart TB
  %% ========== 入口 ==========
  subgraph ENTRY["入口（15 域）"]
    T1["systemd timer<br/>每日 08:20"]
    T2["手动 CLI<br/>--dry-run / --json-out"]
  end

  %% ========== 15 域告警侧（本期新增） ==========
  subgraph D15["15-监控告警系统（本期新增，只读）"]
    SVC["dreambuddy-alloc-drift-alert.service"]
    SCAN["alloc_drift_alert.py<br/>三口径判定 D1/D2/D3"]
    LEDGER[("runtime/<br/>alloc_drift_ledger.v1")]
    FA["feishu_alert.send_alert()<br/>（既有能力，不改）"]
  end

  %% ========== 40 域（本次不改） ==========
  subgraph D40["40-周期神经网络系统（本次不改）"]
    ALLOC["asset_alloc.py<br/>季度产物生成"]
    P1[("allocation_plan.json<br/>allocation_plan.v1")]
    P2[("weights_history.json<br/>weights_history.v1（append-only）")]
    SNAP[("snapshots/alloc/{quarter}.json")]
  end

  %% ========== 飞书 ==========
  subgraph EXT["外部（飞书）"]
    GRP1["trading 群（warning）"]
    GRP2["management 群（info）"]
  end

  %% ========== 前端 / 交易链（本次不改，仅标注边界） ==========
  subgraph D62["3.1-FRONTEND / 62 周期工作台（本次不改）"]
    API["/api/cycle/allocation<br/>白名单只读透传"]
    TABLEB["资产配额 · 表 B 当期快照（8 类）"]
  end

  subgraph D23["22/23 执行与门禁（不接）"]
    GATE["23 三步门禁 / 下单链路"]
  end

  %% ---- 链路 ----
  T1 --> SVC --> SCAN
  T2 --> SCAN
  ALLOC --> P1
  ALLOC --> P2
  ALLOC --> SNAP
  P1 -->|只读| SCAN
  P2 -->|只读| SCAN
  SCAN -->|查重键 / 追加| LEDGER
  SCAN -->|warning / info| FA
  FA --> GRP1
  FA --> GRP2

  P1 -.->|只读| API -.-> TABLEB

  %% ---- 边界与禁止 ----
  SCAN -. "禁止：写 40 产物 / import 40 代码" .-> D40
  D40 -. "禁止：import 15 域代码或回调" .-> D15
  SCAN -. "禁止：产出方向 / 接入门禁" .-> GATE

  classDef nochange fill:#1e293b,stroke:#475569,stroke-dasharray:4 3,color:#94a3b8
  classDef new fill:#0b3a2e,stroke:#34d399,color:#d1fae5
  classDef store fill:#1e1b4b,stroke:#818cf8,color:#e0e7ff
  class ALLOC,P1,P2,SNAP,API,TABLEB,GATE nochange
  class SVC,SCAN new
  class LEDGER store
```

## 调用方向（自上而下，单向）

1. **入口**：timer 或手动 CLI → systemd service → 告警脚本。
2. **读**：脚本只读 40 域两份产物（`allocation_plan.json`、`weights_history.json`），不读快照目录（快照仅留档）。
3. **判**：脚本内完成 D1/D2/D3 判定与降级判定，**不做任何重算**（Δtarget 为历史字段相减）。
4. **写**：仅写 15 域 runtime 台账；不写 40、不写 19、不写任何业务产物。
5. **发**：调用 15 域既有 `feishu_alert.send_alert()`，warning → trading、info → management。

## 本次不改（图上虚线块）

| 块 | 原因 |
|---|---|
| `asset_alloc.py` 与三份产物 | 字段已足够，零改动即可支撑三口径 |
| `/api/cycle/allocation` 与表 B | 不新增 Tab/字段，前端零重算口径不变 |
| 22/23 执行与门禁 | 告警不产方向、不进交易链 |

## 越界点（谁不该读谁）

- 15 域**不得**写 40 任何产物，**不得** import 40 域 `scripts/` 或 `*_internal`（护栏 B-001/B-003）。
- 40 域**不得** import 15 域或回调 15 域（保持 15 域为纯消费侧）。
- 23 域**不得**消费本告警作为门禁输入。

## 进程/失败边界

| 边界 | 失败形态 | 处置 |
|---|---|---|
| timer → service | 服务失败 | journal 留痕，退出码 1/2，不重试风暴（timer 次日再跑） |
| 读 40 产物 | 缺失/解析失败 | 退出码 0 + `not_ready`，不发 |
| 台账写入 | 磁盘异常 | 退出码 1，不发送（避免重复） |
| 飞书发送 | 网络/凭证 | 重试 1 次，仍失败退出码 2，台账不写 |
