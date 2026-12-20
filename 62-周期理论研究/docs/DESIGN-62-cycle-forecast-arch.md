# DESIGN — 周期预测引擎 · 架构链路图（v0.2）

> 对应 SPEC：[SPEC-62-周期预测引擎-v0.2](../SPEC-62-周期预测引擎-v0.1.md)
> 图内只表达调用方向、域边界与产物，不含文件行号与函数实现（实现细节归 Plan）。

```mermaid
flowchart TB
  subgraph ENTRY["入口（v0.2：新增季度 timer）"]
    IN1["CLI: cycle_forecast.py --as-of 2026-Q4 --dry-run/--write"]
    IN2["dreambuddy-cycle-forecast.timer<br/>每季度首月 1 日 08:40（新增·唯一新 timer）"]
  end

  subgraph SRC["上游产物（本次不改 · 只读）"]
    S1["62 theory_contract.v1.json<br/>phase_table / asset_mapping / forbidden"]
    S2["62 config/cycle_engine_rules.v1.json<br/>（E0 新增 · 理论规则 SSoT）"]
    S3["40 theory_cycle.json<br/>cycles + nesting + projection.window"]
    S4["40 runtime/merrill_dual_run_*.json<br/>美林象限（代理口径）"]
    S5["40 allocation_plan.json<br/>SAA / TAA / target / constraints / run_hash"]
    S6["40 config/windows.json<br/>预注册窗口（可缺 · N7 未落地）"]
  end

  G0["L0 规则门禁<br/>jwz_rules.v1<br/>computable / shadow / partial / display / unresolved / rejected"]

  subgraph ENGINE["40 cycle_forecast.py（E1 新增 · 组装器）"]
    L1["L1 相位读取<br/>不重算识别<br/>透传 as_of_period / data_lag"]
    L2["L2 嵌套透传<br/>不重排 / 不重算 ratio"]
    L3["L3 时钟装配<br/>基线象限 + phase_tag(tag_only)"]
    L4["L4 窗口归一化<br/>唯一新增计算 · 窗口 SOT"]
    L5["L5 资产映射<br/>display_only + 类归属本仓映射"]
    L6["L6 配比透传<br/>逐字段相等 + kondratieff_constraint"]
    L7["L7 契约组装<br/>cycle_forecast.v1"]
  end

  OUT["40 cycle_forecast.json<br/>schema=cycle_forecast.v1<br/>原子写"]

  V1{"API 读时校验<br/>schema / run_hash / 180 天"}
  ST["status=stale<br/>allocation_hash_mismatch<br/>usable_for_engine_context=false"]

  subgraph DOWN["下游（只读 · 白名单）"]
    D1["3.1 /api/cycle/forecast<br/>字段白名单"]
    D2["3.1 curves 第三子页「引擎输出」（E2）<br/>窗口唯一 SOT"]
    D3["62 研究 / 复盘报告（人工）"]
  end

  subgraph NOGO["禁止区（越界即缺陷）"]
    N1["23 交易架构 / 11 易经 / 6-TRADING<br/>禁止 import / 读文件 / 经 API 间接消费"]
    N2["42 / 43 / 50<br/>禁止直接读取"]
    N3["macro_constraint.caps<br/>禁止写入"]
    N4["asset_alloc.py 反向读取 cycle_forecast<br/>禁止（E-AC11）"]
    N5["15 告警接入引擎<br/>禁止（已直读 allocation_plan）"]
  end

  subgraph EXIST["既有链路（本次不改 · 虚线）"]
    U1["p1b_theory_cycle.py<br/>相位识别 / nesting_view / projection"]
    U2["asset_alloc.py<br/>λ / clamp / band / turnover"]
    U3["merrill 双跑采集"]
    U4["15 alloc_drift_alert.py<br/>直读 allocation_plan"]
    U5["6 Tab 导航结构"]
  end

  IN1 --> ENGINE
  IN2 --> ENGINE

  S2 --> G0
  G0 --> L1
  G0 --> L2
  G0 --> L3
  G0 --> L4
  G0 --> L5
  G0 --> L6
  G0 --> L7

  S3 --> L1
  S3 --> L2
  S4 --> L3
  S1 --> L4
  S1 --> L5
  S5 --> L6
  S6 --> L4

  L1 --> L3
  L2 --> L3
  L2 --> L7
  L3 --> L7
  L4 --> L7
  L5 --> L7
  L6 --> L7
  L7 --> OUT

  OUT --> V1
  V1 -->|"通过"| D1
  V1 -->|"run_hash 不一致 / 超期"| ST
  D1 --> D2
  OUT -. "允许（人工）" .-> D3

  OUT -. "禁止" .-> N1
  OUT -. "禁止" .-> N2
  ENGINE -. "禁止" .-> N3
  OUT -. "禁止" .-> N4
  OUT -. "禁止" .-> N5

  L1 -. "只读" .-> U1
  L6 -. "只读" .-> U2
  L3 -. "只读" .-> U3
  S5 -. "既有直读，不经引擎" .-> U4
  D2 -. "子页，不新增 Tab" .-> U5
```

## 边界说明（v0.2）

| 边界 | 内容 |
|---|---|
| 62 拥有 | 理论规则台账、契约、窗口来源定义；**不做相位计算、不写产物** |
| 40 拥有 | 引擎脚本、`cycle_forecast.json`、既有相位/配比计算；**不改 λ 与 clamp** |
| deploy 拥有 | 新增 `dreambuddy-cycle-forecast.{service,timer}` 两个文件，无其他 systemd 改动 |
| 3.1 拥有 | 只读渲染；零重算；窗口 SOT 改为引擎；不新增 Tab |
| 15 拥有 | **不接入引擎**；继续直读 `allocation_plan.json` |
| 禁止区 | 交易执行域、macro_constraint、引擎反向读配比、15 接入引擎 |

## 越界点（图上已标注）

1. 任何交易域读取 `cycle_forecast` → 越界（N1）。
2. 引擎把 `windows` 写进 `allocation` 或影响 target → 越界（L4 与 L6 无连线）。
3. 下游自行重算窗口或配比 → 越界（D1 白名单只透传；E2 旧算术降为布局）。
4. 15 把引擎产物作为告警依赖 → 越界（N5）。
