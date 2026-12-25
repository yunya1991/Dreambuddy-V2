# DESIGN-65 · 跨资产监督目标 · 架构链路图

> 输入：[SPEC-65-跨资产监督目标-v0.1.md](./SPEC-65-跨资产监督目标-v0.1.md)。图与 SPEC 冲突时以 SPEC 为准（记 P0）。
> 图中只画链路与边界，不含文件:行与函数实现（属 Plan）。

```mermaid
flowchart TD
    subgraph ENTRY["入口（人触发，无新定时任务）"]
        E1["CLI: calibrate.py cross --refresh"]
        E2["CLI: calibrate.py sample / label / verify"]
        E3["CLI: annotate.py serve / export / audit"]
        E4["HTTP: 标注台 /api/*"]
    end

    subgraph D18["18 域 · 数据获取（本次不改，只被调用为数据源）"]
        D18A["yfinance 日线采集<br/>auto_adjust=True"]
        D18B["19-DAL 表 cross_asset_daily<br/>P1 新增落地（P0 不落库）"]
    end

    subgraph D65["65 域 · 标注系统工程（本次改动域）"]
        A1["core/cross_asset.py<br/>篮子/符号/窗口/复合"]
        A2["scripts/calibrate.py<br/>cross 子命令（已实现）"]
        A3["core/target.py（P1 新增）<br/>τ 标定 + direction 派生"]
        A4["core/gate.py<br/>G-target-coverage / lift / leak"]
        A5["core/store.py<br/>任务与记录（表结构不改）"]
        A6["core/export.py<br/>gold / sft / card / manifest"]
        A7["api/server.py<br/>BLIND_CONTEXT_ALLOW 白名单"]
        A8["web/index.html<br/>第 4 个 Tab「复盘」（只读）"]
    end

    subgraph D64["64 域 · 契约（只读消费 + 指针升级）"]
        C1["registry/label_schema_active.json<br/>v1.1.0 → v1.2.0"]
        C2["contracts/label_schema.v1.json<br/>schema-of-schema · 本次不改"]
    end

    subgraph OUT["写盘产物"]
        O1["runtime/calibration/cross.json"]
        O2["runtime/calibration/cross-detail.jsonl"]
        O3["runtime/calibration/cross-asset-daily.csv"]
        O4["runtime/export/gold.jsonl<br/>+ target_* / neutral_tau / schema_version"]
        O5["runtime/export/sft.jsonl<br/>assistant.targets"]
        O6["runtime/export/dataset_card.md / manifest.json<br/>+ target_coverage / tau / baseline_lift"]
        O7["runtime/annotation.db<br/>7 表结构不变"]
    end

    subgraph D29["29/23 域 · 训练与决策（本次不改）"]
        T1["29 域 trainer 消费 sft.jsonl"]
        T2["23 域 只读引用评测结论"]
    end

    E1 --> A2
    E2 --> A2
    E3 --> A4
    E3 --> A6
    E4 --> A7
    E4 --> A8

    A2 --> A1
    A2 --> D18A
    A1 --> O1
    A1 --> O2
    D18A --> O3
    D18A -.->|P1| D18B

    A3 --> A1
    A3 --> A5
    A5 --> O7
    A3 --> A4
    A4 --> A6
    A6 --> O4
    A6 --> O5
    A6 --> O6
    A4 -->|门禁失败 exit 3| O6

    A7 --> A5
    A8 --> A7
    A8 -.->|只读展示 target| O1

    C1 -->|口径校验| A4
    C2 -.->|约束实例文件| C1

    O4 --> T1
    O5 --> T1
    O6 --> T2
```

## 本次不改（虚线/灰区）

| 组件 | 为什么不改 |
|---|---|
| `contracts/label_schema.v1.json`（schema-of-schema） | `additionalProperties:false`，本次只在实例文件新增标签；扩 `quality_gate` 需 64 owner 评审，列入 SPEC 后续 |
| `core/store.py` 表结构 | target 是事件级派生值，不新增表；避免动 7 表与 audit trigger |
| 18 域采集器实现 | 仅作为数据源被调用，P0 用本地缓存，P1 落 DAL 表 |
| 29/23 训练与交易链路 | 只消费产物，反向写入一律禁止 |

## 域边界与越界点（谁不该读谁）

1. **65 不得直连生产行情服务**：日线只能来自 18 域采集 / 19 DAL 快照，禁止在 gate/export 里现拉网络数据（否则门禁不可复算）。
2. **64 不得依赖 65 实现**：契约只描述口径与取值域，靶值计算属 65；64 若需 target 数值，走产物键而非 import。
3. **29/23 只读**：可读 `gold/sft/manifest`，禁止回写 65 库表或校准产物。
4. **前端不得重算 target**：任一数值必须来自 `/api` 或产物文件，前端仅格式化。

## 链路不变式（评审逐条核）

- 任一 target 值可由「原始日线 + SPEC §3 参数」重放得到（无隐式状态）；
- 门禁在写出 gold 之前执行，失败时 manifest 仍写、gold 不写（exit 3）；
- blind 任务响应里不存在 target 键（服务端剥离，见数据图降级分支）。
