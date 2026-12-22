# PLAN — 29 M1 影子预测前端只读展示（v0.1）

> 上游：[SPEC-29-M1影子预测前端只读展示-v0.1.md](./SPEC-29-M1影子预测前端只读展示-v0.1.md)
> 设计图：[arch](./DESIGN-29-M1-display-arch.md) · [data](./DESIGN-29-M1-display-data.md) · [frontend](./DESIGN-29-M1-display-frontend.html)
> 评审：[REVIEW-SPEC-29-M1影子预测前端只读展示-v0.1.md](./REVIEW-SPEC-29-M1影子预测前端只读展示-v0.1.md)
> 日期：2026-12-23

## 任务分解

| # | 任务 | 文件 | 验收 |
|---|---|---|---|
| T1 | 后端白名单透传 `current.m1` | `3.1-FRONTEND/scripts/fundamental_snapshot.py` | `current.m1` 12 字段 + `probabilities` 与源值逐字段一致；无源键 → `None` |
| T2 | 补后端单测（有 m1 / 无 m1 / 空 probabilities / 字段缺省） | `3.1-FRONTEND/scripts/tests/test_event_reasoning.py` | 4 个用例全绿 |
| T3 | 前端接口类型 + `M1PredictionCard` | `3.1-FRONTEND/src/components/features/calendar-events/EventReasoningPanel.tsx` | `tsc --noEmit` 通过 |
| T4 | 面板插入位置（MacroCard 之后） | 同上 | 渲染顺序符合 `M1-layout` |
| T5 | 本地快照自测（构造 state 文件） | 临时目录 + unittest | 输出 JSON 含 m1 |
| T6 | 提交推送 + 云端 pull + 快照/前端生效 | git / 云端 | `/api/fundamental/event-reasoning?force=1` 返回 `current.m1` |

## 实现要点（对应评审 P0）

1. `coverage` 顶层可空 → 前端 `typeof m1.coverage === 'number'` 才格式化。
2. `probabilities[b].missing` 取 `.length`，缺键按 0。
3. `probabilities` 为空 → 「本次事件无受影响桶」。
4. `current.m1` 为 `null` 或 `available=false` → 空态 + `reason`。
5. 不写回 state、不新增路由、不新增 Tab、不动 22 执行链路。

## 顺序

T1 → T2（红→绿）→ T3 → T4 → T5 → T6

## 回滚

前端删 `M1PredictionCard`、后端删 `m1` 键，两处独立。
