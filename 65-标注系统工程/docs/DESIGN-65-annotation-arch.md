# DESIGN — 65 标注系统 · 架构链路图

> 对应 SPEC：[SPEC-65-标注系统-v0.1.md](./SPEC-65-标注系统-v0.1.md)
> 图形形式：Mermaid `flowchart`（入口 → 模块 → 调用方向 → 域边界 → 写盘产物）
> 说明：本图只表达调用关系与边界，不含文件行号与函数实现（那属于 Plan）。

```mermaid
flowchart TB
  subgraph ENTRY["入口层（人类节奏，无自动触发）"]
    B["浏览器<br/>标注员 A / B / 仲裁人"]
    CLI["CLI annotate.py<br/>task-gen / audit / export"]
  end

  subgraph D65["65 标注系统工程 · 本域边界"]
    direction TB
    API["api 层<br/>FastAPI · 127.0.0.1:8098"]
    WEB["web 单页<br/>M1 队列 / M2 标注 / M3 仲裁 / M4 看板 / M5 导出"]
    CORE_TASK["core.taskgen<br/>分层抽样 · 配额 · 时间切分"]
    CORE_SAMP["core.sampler<br/>MinHash 去重 · 泄漏检查"]
    CORE_STORE["core.store<br/>SQLite DAO · WAL"]
    CORE_AGREE["core.agree<br/>Krippendorff α · 逐标签一致率"]
    CORE_GATE["core.gate<br/>四条门禁"]
    CORE_EXP["core.export<br/>gold 集 · label_manifest"]
  end

  subgraph READONLY["只读输入（本次不改其内部实现）"]
    C64["64 模型训练体系<br/>contracts/label_schema.v1.json"]
    S29["29 事件驱动<br/>event_samples_*.jsonl"]
    S39["39 金融语义蒸馏<br/>semantic_events.jsonl"]
    D19["19 数据访问层<br/>只读快照"]
  end

  subgraph OUT["65 写盘产物（仅本域）"]
    DB[("65/runtime/annotation.db<br/>tasks / records / agreements /<br/>arbitrations / sessions / audit_log")]
    GOLD["65/out/gold_*.jsonl"]
    MAN["65/out/label_manifest.json"]
  end

  subgraph D64REG["64 台账（P1 才接入）"]
    REG["64/registry<br/>label manifest 登记"]
  end

  subgraph UNTOUCHED["本次不改（虚线）"]
    S23["23 自进化样本"]
    FE["3.1-FRONTEND 主前端"]
    TRAIN["各域训练代码"]
  end

  B --> WEB
  WEB -->|HTTP JSON| API
  CLI --> CORE_TASK
  CLI --> CORE_GATE
  CLI --> CORE_EXP

  API --> CORE_STORE
  API --> CORE_AGREE
  API --> CORE_EXP

  CORE_TASK --> CORE_SAMP
  CORE_TASK --> CORE_STORE
  CORE_AGREE --> CORE_STORE
  CORE_EXP --> CORE_GATE
  CORE_EXP --> CORE_STORE

  C64 -.->|"只读 schema 校验，缺失即拒绝启动"| API
  S29 -.->|只读| CORE_TASK
  S39 -.->|只读| CORE_TASK
  D19 -.->|只读上下文| CORE_TASK

  CORE_STORE --> DB
  CORE_EXP --> GOLD
  CORE_EXP --> MAN

  MAN -.->|P1 登记| REG

  CORE_TASK -.->|"越界禁止：写"| S29
  CORE_EXP -.->|"越界禁止：触发训练"| TRAIN
  CORE_EXP -.->|"越界禁止：写生产库"| D19
```

## 调用方向与边界解读

| 关系 | 方向 | 说明 |
|---|---|---|
| 浏览器 → API | 单向 | 全部经 HTTP JSON；服务只监听 `127.0.0.1:8098`，不出公网 |
| CLI → core | 单向 | `task-gen` / `audit` / `export` 三个子命令，幂等 |
| core → 只读输入 | 单向 | 29/39/19 只读；64 的 schema 缺失时服务 `exit 2`，不降级自建 |
| core → 写盘 | 单向 | 只写 `65/runtime` 与 `65/out` |
| 65 → 64/registry | 单向、P1 才接 | P0 不写 64 任何文件 |
| 65 → 各域训练 | **不存在** | 65 只产 `label_manifest`，训练由 64 编排 |

## 越界点（图中虚线警示，均为禁止）

1. 65 **不得写** 29/23/39 的数据文件；
2. 65 **不得写** 19 生产库；
3. 65 **不得触发** 训练进程或调用各域训练脚本；
4. 65 **不得**在 P0 写 64 `registry`（仅 P1 登记）。

## 本次不改清单

- 64 域内部实现（仅消费其新增契约 `label_schema.v1.json`）
- 29 / 23 / 39 / 19 全部实现与数据
- `3.1-FRONTEND` 主前端（标注台独立部署在 8098）
- 各应用域训练代码

## 与 SPEC 的对应关系

| SPEC 条款 | 图中节点 |
|---|---|
| §5.1 只读 64 schema | `C64 → API` 虚线 |
| §5.2–5.4 三份契约 | `DB` 表结构 + `MAN` |
| §6 S1–S5 五段流水线 | `CORE_TASK → CORE_SAMP → CORE_STORE → CORE_AGREE → CORE_GATE → CORE_EXP` |
| §8 CLI 与 API 白名单 | `CLI` 三个子命令 + `API` 九条路由 |
| §9 门禁 | `CORE_GATE` 单点，导出前唯一闸口 |
| §14 C2/C8 | 越界虚线 + `127.0.0.1` 监听 |
