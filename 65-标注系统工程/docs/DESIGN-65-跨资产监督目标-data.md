# DESIGN-65 · 跨资产监督目标 · 数据消费图

> 输入：[SPEC-65-跨资产监督目标-v0.1.md](./SPEC-65-跨资产监督目标-v0.1.md)。
> 每段标 producer / consumer / owner；字段写「名称:单位」；前端零重算；降级分支必须存在。

```mermaid
flowchart LR
    subgraph SRC["数据源"]
        S1["yfinance 日线<br/>SPY/QQQ/IWM/HYG/TLT/GLD/UUP/USO/BTC/ETH<br/>owner: 18 域"]
        S2["29 事件池 event_samples<br/>owner: 29 域"]
    end

    subgraph COL["采集 / 存储"]
        C1["cross-asset-daily.csv<br/>date:date, symbol:str, close:usd<br/>producer: 18 域采集 → 65 缓存<br/>owner: 65 只读缓存"]
        C2["19-DAL cross_asset_daily（P1）<br/>同上字段 + as_of_policy<br/>owner: 19 域"]
        C3["annotation.db 任务/记录表<br/>7 表不变<br/>owner: 65"]
    end

    subgraph CALC["口径计算（65，纯函数）"]
        K1["窗口选择<br/>ts→美东→T0/T1"]
        K2["逐资产收益<br/>ret_T0 / ret_T1: ratio"]
        K3["复合<br/>risk_on:ratio, macro:ratio<br/>SIGN_MAP: UUP=-1, USO=0"]
        K4["τ 标定<br/>neutral_tau: ratio<br/>neutral 占比 ∈[20%,40%]"]
        K5["direction 派生<br/>positive/negative/neutral"]
    end

    subgraph PROD["产物键"]
        P1["gold.jsonl<br/>label:str, target_risk_on_24h:ratio,<br/>target_macro_24h:ratio, neutral_tau:ratio,<br/>label_source:market_outcome, schema_version:str"]
        P2["sft.jsonl<br/>assistant.targets.risk_on_24h:ratio,<br/>assistant.targets.macro_24h:ratio"]
        P3["manifest.json<br/>target_coverage:ratio, tau:ratio,<br/>baseline_lift:ratio, missing_histogram:map"]
        P4["dataset_card.md<br/>口径/符号映射/窗口规则/免责"]
        P5["cross.json / cross-detail.jsonl<br/>逐事件 10 资产双窗口收益:ratio"]
    end

    subgraph API["API（65）"]
        R1["GET /api/tasks（blind）<br/>白名单内字段，target 不在白名单"]
        R2["GET /api/review/targets（P2 新增，只读）<br/>target_*, 各资产收益"]
        R3["POST /api/labels / arbitrate<br/>人工标签（不含 target）"]
    end

    subgraph FE["前端（65 标注台）"]
        F1["Tab1 标注：只给文本+context，看不到 target"]
        F2["Tab2 一致性：α/κ（消费 audit 结果）"]
        F3["Tab3 仲裁：冲突题"]
        F4["Tab4 复盘（新增，只读）：target 与一致性对照"]
    end

    subgraph CONS["消费方（不改）"]
        U1["29 域 trainer：训练/评测"]
        U2["23 域：只读评测结论"]
    end

    S1 --> C1
    S1 -.->|P1 落库| C2
    S2 --> C3
    C1 --> K1
    K1 --> K2
    K2 --> K3
    K3 --> K4
    K4 --> K5
    K3 --> P5
    C3 --> P1
    K3 --> P1
    K4 --> P1
    K5 --> P1
    P1 --> P2
    P1 --> P3
    P1 --> P4
    P1 --> U1
    P2 --> U1
    P3 --> U2

    C3 --> R1
    K3 --> R2
    R1 --> F1
    R2 --> F4
    R3 --> F1
    P3 --> F2

    %% 降级 / fail-open / not_run 分支
    C1 -.->|缓存缺失| X1["not_run：cross 命令报错并给复现命令<br/>不发 0、不插值"]
    K3 -.->|risk_on 有效成员<4 或 macro<3| X2["target_* = null<br/>样本不进训练集<br/>计入 missing_histogram"]
    K4 -.->|三类占比约束不可达| X3["回退 τ=0.001，manifest 记 fallback_tau"]
    P3 -.->|G-target-coverage<0.98 或 lift<+0.05| X4["门禁失败 exit 3：写 manifest、不写 gold"]
    R1 -.->|target 键进入响应| X5["断言失败：blind 泄漏直接阻断启动（fail-closed）"]
    C2 -.->|云端无 yfinance 出口| X6["P1 由云端定时任务拉取；失败则该日 target 缺失并计数"]
```

## 字段契约表（名称 / 单位 / 允许缺失 / 来源）

| 字段 | 单位 | 允许 null | 来源 | 消费点 |
|---|---|---|---|---|
| `close` | usd | 否 | 18 域 yfinance | 收益计算 |
| `ret_T0` / `ret_T1` | ratio（0.01=+1%） | 否（无数据则整条 not_run） | 65 `cross_asset.py` | 复合 / 复盘 |
| `risk_on_*` / `macro_*` | ratio | 成员不足时 null | 65 复合 | target / 门禁 |
| `target_risk_on_24h` | ratio | 是（成员<4） | market_outcome | gold / sft / 前端复盘 |
| `target_macro_24h` | ratio | 是（成员<3） | market_outcome | gold / sft / 前端复盘 |
| `neutral_tau` | ratio | 否（有默认 0.001） | 65 τ 标定 | direction 派生 / 评测同 τ |
| `direction` | 枚举 | 是（target 为 null 时） | market_outcome 派生 | 训练标签 / 复盘 |
| `target_coverage` | ratio | 否 | 65 gate | manifest / 发布判定 |

## 一致性检查（评审用）

1. 每个产物键都有**唯一 producer**（P1–P5 均来自 65），且至少有 consumer；
2. 前端 F1–F4 无任何重算路径：F4 全部字段来自 `R2`，F2 来自 `P3`；
3. blind 路径（R1→F1）与 target 路径（R2→F4）**物理分开**，不靠前端隐藏；
4. 六条降级分支均落盘可观测（日志或 manifest 字段），无静默失败。
