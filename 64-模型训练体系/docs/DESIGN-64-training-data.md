# DESIGN — 64 域训练体系 · 数据消费图（v0.1）

> 配套 SPEC：`SPEC-64-训练体系-v0.1.md`　类型：Mermaid `flowchart LR`
> 用途：评审输入。每个产物键必须同时标 producer / consumer / owner；前端零重算。

## 1. 数据消费链路

```mermaid
flowchart LR
  subgraph SRC["数据源（本次不改）"]
    S1["18/19 行情与新闻"]
    S2["21 特征中心"]
    S3["29 ml_data 事件样本"]
    S4["11 成交与平仓日志"]
    S5["34 意图语料"]
  end

  subgraph COL["采集与快照（64 · S1）"]
    C1["snapshot.py<br/>血缘哈希 · as_of 校验"]
  end

  subgraph STORE["存储层（64）"]
    T1[("runtime/snapshots/")]
    T2[("runtime/runs/")]
    T3[("registry/")]
  end

  subgraph KEY["产物键（64 定义）"]
    K1["dataset_snapshot.json"]
    K2["run_record.jsonl"]
    K3["manifest/model_id.json"]
    K4["model_registry.json<br/>权威索引"]
    K5["experiment_ledger.jsonl"]
    K6["negative_index.json<br/>结构化匹配索引"]
  end

  subgraph JUDGE["判定（本次不改）"]
    J1["45 评测系统<br/>HTTP 提交 / 拉报告"]
    J2["admission.py<br/>基线对比"]
  end

  subgraph VIEW["消费点（64 · P0 只读 CLI）"]
    V1["CLI: registry / ledger 查询"]
    V2["训练治理视图（P0 两 Tab）"]
    V3["域推理侧<br/>读 manifest 懒加载"]
  end

  S1 --> C1
  S2 --> C1
  S3 --> C1
  S4 --> C1
  S5 --> C1
  C1 --> T1
  T1 --> K1
  K1 --> T2
  T2 --> K2
  T2 --> K3
  K3 --> J1
  K2 --> J2
  J1 --> K4
  J2 --> K4
  K2 --> K5
  K5 --> K6
  K4 --> V1
  K5 --> V1
  K6 --> V2
  K4 --> V2
  K3 --> V3
  K3 --> T3
  K4 --> T3

  J1 -.45 不可用.-> X1["64 记 blocked<br/>候选停在 candidate"]
  K1 -.快照缺失/为空.-> X2["拒绝训练<br/>保持基线 M0"]
  K3 -.manifest 加载失败.-> X3["adapter fallback<br/>rule_baseline"]
  K6 -.负向索引不可用.-> X4["允许继续<br/>记 warning"]
```

## 2. 产物键契约（producer / consumer / owner）

| 产物键 | producer | consumer | owner | 写入时机 | 可回滚 |
|---|---|---|---|---|---|
| `dataset_snapshot.json` | 64 · `snapshot.py` | 64 切分器、复算工具 | 64 | S1 结束 | 快照不可变，重新生成即新文件 |
| `run_record.jsonl` | 64 · 流水线 | 台账视图、复盘 | 64 | 每次 run（含 failed） | 追加写，不回滚 |
| `manifest/<model_id>.json` | 64 · S5 | 域推理、45、台账视图 | 64 | 候选产出 | **不可变**，回滚只切指针 |
| `model_registry.json` | 64 · S5 | CLI、前端、各域查询 live | 64 | 候选/状态变更 | 指针切换即回滚 |
| `experiment_ledger.jsonl` | 64 · 流水线 | 前端台账、训练前查重 | 64 | run 结束 | 追加写 |
| `negative_index.json` | 64 · 台账重建 | 训练前阻断、前端 | 64 | 结论为 negative | 可重建 |

**负向索引匹配键**（结构化，不引入向量库）：`domain` + `change_type` + 主指标方向 + 样本区间 + `label.horizon`。五个键全等即判定"已试过"；条件变更须在台账标 `condition_changed=true` 才允许重试。
| `gate_report`（45） | 45 | 64 S5 | 45 | S5 前 | 由 45 管理 |

## 3. 字段契约（名称 + 单位，前端零重算）

| 字段 | 单位 / 取值 | 来源 | 前端是否重算 |
|---|---|---|---|
| `sample_count` | 条（整数） | `dataset_snapshot.json` | 否 |
| `time_range` | ISO8601，时区 `+08:00`，**左闭右闭** `[start, end]` | 快照 | 否 |
| `label.horizon` | `4h` / `24h`（字符串带单位） | `training_spec` | 否 |
| `embargo_bars` | 根（K 线数，整数） | spec | 否 |
| `brier` | 0–1，无量纲，保留 4 位 | `metrics.valid` | 否 |
| `mae` | 收益率百分点（`pct`） | `metrics.valid` | 否 |
| `direction_hit` | 0–1 比例 | `metrics.valid` | 否 |
| `delta_primary` | 百分比（`%`，已乘 100） | admission | 否（只做展示格式化） |
| `cost_delta` | USDT（已折算） | `cost_model` | 否 |
| `shadow_days` | 天（整数） | spec | 否 |
| `promotion_state` | 枚举 4 值 | manifest | 否 |
| `live_allowed` | bool | manifest | 否 |

**双源说明**：`model_registry.json` 与各域自有产物（29 `model_manifest.json`、40 `p6_model_status.json`）在 P0 阶段**并存**。64 为权威索引，域内产物只作为登记来源；P3 迁移完成后域内产物降级为"仅域自用"，不再作为对外口径。

## 4. 降级与 fail-open 分支

| 分支 | 触发 | 行为 | 是否阻塞主链路 |
|---|---|---|---|
| A | 45 不可用 | 64 记 `blocked`（45 侧语义为 INCONCLUSIVE），候选停在 `candidate` | 不阻塞训练，阻塞晋升（fail-closed） |
| B | 快照缺失 / 样本为空 | 拒绝训练，保持基线 M0 | 阻塞该次训练 |
| C | manifest 加载失败 | adapter 返回 `None` → `rule_baseline` | 不阻塞 |
| D | 负向索引不可用 | 允许继续，`run_record` 记 warning | 不阻塞 |
| E | 快照哈希不一致（复算） | 标记 `stale`，不晋升 | 阻塞晋升 |

## 5. 前端消费点

| 消费点 | 读什么 | 重算 | 说明 |
|---|---|---|---|
| CLI 只读查询 | `registry/` 下全部键 | 无 | P0 唯一入口，无 HTTP API |
| 训练治理视图 | `model_registry.json`、`experiment_ledger.jsonl` | 无 | P0 两 Tab，见前端设计图 |
| 域推理侧 | `manifest/<model_id>.json` | 无 | 懒加载 + fallback |

> **P0 不新增 HTTP API 路由**。若后续需要服务化，单独走「新 API 路由」三图门禁。

## 6. 与 SPEC 条款对应

| 图元素 | SPEC 条款 |
|---|---|
| S1 快照 | §6 S1、§5.1 `dataset.*` |
| 产物键 | §7、§5.2、§5.3 |
| 45 / admission | §9 |
| 降级分支 | §6 失败处理列、§12 风险 |
| 前端消费 | §12 待决 3（Tab 范围） |
