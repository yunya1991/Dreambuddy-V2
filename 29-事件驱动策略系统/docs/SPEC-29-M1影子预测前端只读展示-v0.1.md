# SPEC — 29 域 M1 影子预测前端只读展示（v0.1）

> 日期：2026-12-23　状态：待评审　作者：工程侧
> 上游依据：[DIAGNOSIS-29-M1训练效果与特征诊断-v0.1.md](./DIAGNOSIS-29-M1训练效果与特征诊断-v0.1.md) §6/§7
> 用户指令：**「既然预测准，24h 的预测能力可以先在前端先展示；拦得准这个能力我们后面再继续优化」**

## 1. 背景与结论前提

24h 通道（`label_mode=excess` + `calibrator=platt`）已达成概率校准门槛：

| 指标 | 值 | 判据 |
|---|---|---|
| `test_brier_cal` | 0.190267 | `brier_base`=0.195296 |
| `edge_vs_base` | **+0.025747** | > 0 ✅ |
| `hit_rate`(test) | 0.6778 | ≥0.52 ✅ |
| 拦截 `hit` / `false` | 0.4822 / 0.5178 | ≥0.55 / ≤0.45 ❌ |

即：**概率预测（排序/校准）已可用，拦截动作（veto）未达标**。
因此本 SPEC 只做「把已可用的概率展示出来给人和后续决策参考」，
**不触碰准入与交易**。

## 2. 目标（In Scope）

| # | 目标 | 落点 |
|---|---|---|
| G1 | 快照 `event-reasoning.current` 透传 M1 只读摘要 | `3.1-FRONTEND/scripts/fundamental_snapshot.py` |
| G2 | 事件推理面板新增「M1 影子预测（24h）」只读区块 | `3.1-FRONTEND/src/components/features/calendar-events/EventReasoningPanel.tsx` |
| G3 | 展示强制标注「影子模型 · 未准入 · 仅供参考」，并给出覆盖率与缺失特征数 | 同上 |
| G4 | 缺字段/未生成时按空态降级，不报错、不影响既有面板 | 同上 |

## 3. 非目标（Out of Scope，明确不做）

1. **不改准入**：`shadow_allowed` / `live_allowed` 保持 `false`，不改 gate 判定、不改阈值（0.55 / 0.45）。
2. **不改交易链路**：22 执行引擎 / veto 消费逻辑零改动；本区块纯展示。
3. **不新增 API 路由**：复用既有 `/api/fundamental/event-reasoning`。
4. **不新增 Tab / 子页**：嵌在既有「29 域事件驱动推理链路」面板内。
5. **不改 4h 通道展示**：4h `hit_rate=0.5056` 未过方向门槛，本次不展示（契约预留 `label_horizon`，将来放开只改前端文案）。
6. 不写入 `m1` 到 VetoState、不改 `light_model.py` / `event_gate_runner.py`。

## 4. 数据契约（新增产物键）

`modules["event-reasoning"].current.m1`，由 `fundamental_snapshot._build_event_reasoning` 从
`components.m1`（29 gate 每分钟 oneshot 写入）**逐字段白名单**拷贝，不做二次计算。

| 字段 | 类型 | 来源 | 前端用途 |
|---|---|---|---|
| `available` | bool | `components.m1.available` | 区块可用性 |
| `reason` | str\|null | `.reason` | 不可用原因 |
| `label_horizon` | str\|null | `.label_horizon` | 标题「24h」 |
| `model_dir` | str\|null | `.model_dir` | 折叠区调试信息 |
| `manifest_hash` | str\|null | `.manifest_hash` | 折叠区模型指纹（截断 8 位） |
| `shadow_allowed` | bool | `.shadow_allowed` | 徽标（当前恒 false） |
| `live_allowed` | bool | `.live_allowed` | 徽标（当前恒 false） |
| `calibrated` | bool | `.calibrated` | 「已校准」标记 |
| `as_of` | str\|null | `.as_of` | 推理时刻 |
| `coverage` | float\|null | `.coverage` | 全局特征覆盖率（**允许缺省**：gate 在无受影响桶时早退不写该键，前端按 `—`） |
| `missing_price_buckets` | str[] | `.missing_price_buckets` | 取价缺失桶提示 |
| `probabilities` | object | `.probabilities` | 每桶明细 |

`probabilities[bucket]`：

| 字段 | 类型 | 说明 |
|---|---|---|
| `p_up` | float 0-1 | 校准后上涨概率 |
| `coverage` | float 0-1 | 该桶特征覆盖率 |
| `missing` | str[] | 该桶缺失特征名 |

**约定**：`m1` 缺失 → `current.m1 = null`（不是 `{}`），前端按空态渲染。

## 5. 展示设计要点

- 位置：`MacroCard`（当前推理）之后、`AssetImpactBoard` 之前 —— 先看「事件方向」，再看「模型概率」。
- 标题：`M1 影子预测 · {label_horizon||'24h'} · 仅展示不参与准入`。
- 徽标固定三件套：`影子` / `未准入` / `仅供参考`；`shadow_allowed=false && live_allowed=false` 时高亮 `未准入`。
- 每桶一行：桶名（复用 `BUCKET_LABELS`）、`p_up` 百分比、横向概率条、覆盖率百分比、缺失特征数。
- 排序：按 `p_up` 降序（概率高在前），`neutral` 桶照常展示。
- 概率条语义色：`p_up ≥ 0.55` 绿、`≤ 0.45` 红、其余灰（与拦截阈值同口径，仅视觉分档，不产生动作）。
- 空态：`current.m1` 为 null 或 `available=false` → 一行灰字「M1 影子模型未产出（未训练/未开启）」+ `reason`。
- 降级：`probabilities` 为空对象 → 显示「本次事件无受影响桶」；单桶缺 `coverage`/`missing` → 显示 `—`（缺 `missing` 时缺失数按 0 计，不显示 `NaN`）。
- 顶层 `coverage` 缺省时降级为 `—`，不得让 `undefined` 参与百分比格式计算。
- 免责块：底部固定一行小字 ——「M1 为影子模型：预测已通过校准检验，但拦截命中率未达准入线，本节不产生开平仓决策」。

## 6. 验收标准

| # | 判据 | 验证方式 |
|---|---|---|
| A1 | 造 `components.m1` 后，快照 `current.m1` 逐字段等于源值 | `pytest 3.1-FRONTEND/scripts/tests/test_event_reasoning.py` |
| A2 | 无 `components.m1` 时 `current.m1 is None`，其余字段不变 | 同上 |
| A3 | `probabilities={}` / 缺 `coverage` 时不抛异常 | 同上 |
| A4 | 前端 `tsc --noEmit` 通过、既有面板测试通过 | `npx tsc --noEmit` + `vitest calendar-events` |
| A5 | 云端真实快照返回 `current.m1.available=true`、`probabilities` 非空 | `curl /api/fundamental/event-reasoning?force=1` |

## 7. 风险与回滚

| 风险 | 处置 |
|---|---|
| 快照体积增大 | 只白名单 12 字段 + 每桶 3 字段，实测 <2KB |
| 误读为「已准入」 | 三件套徽标 + 免责块，文案写死 |
| gate 未开 M1 导致空区块 | 空态文案说明原因，不阻塞面板 |
| 回滚 | 前端删区块 + 快照删 `m1` 键，两处独立可回退 |

## 8. 影响面

- 后端：`fundamental_snapshot.py` 单函数（`_build_event_reasoning`）+1 段白名单。
- 前端：`EventReasoningPanel.tsx` +1 组件 +1 接口字段。
- 无 API 契约破坏（新增可选键）、无 DB、无 systemd、无交易路径。
