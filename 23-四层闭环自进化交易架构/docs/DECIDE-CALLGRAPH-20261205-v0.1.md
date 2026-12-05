# WP1.5 唯一决策入口与 pre/post 时序（v0.1）

> 日期：2026-12-05 · 范围：只读梳理，不改生产代码。
> 关联：[WEIGHT-LEDGER v0.1](./WEIGHT-LEDGER-v0.1.md)（U7 已 PASS）。

## 1. 现状调用图（代码实证）

```text
_get_latest_exogenous_factors()            evolution_pipeline.py:236
    └─ 以 datetime.now() 取 36 因子快照（非逐标的八维历史张量）
_discover_paths(r_out, market_data, symbol) evolution_pipeline.py:761
    ├─ sgs.top_combinations_by_ess()        :787
    │    └─ expected_return=ess*0.3 / confidence=min(1,ess) / resistance=1-ess  :796-798
    └─ DeepReasoningEngine.reason()         :981-988（模型候选路径）
_select_optimal_path(paths, symbol)         :1104
    └─ hjb_adjust × ((1-w)+w×v_adjust)，w=0.70/0.30；enable_hjb_solver :1633
decision_signal.build(...)                 execution/decision_signal.py:63-108
    └─ d_star + primary_contradiction + path
entry_loop                                  execution/entry_loop.py:228,706
    └─ 消费 d_star → FinalDecisionSignal.action（49 域 v1.2 契约不变）
```

## 2. 与计权台账的现状偏差（仅登记，不在本轮修改）

| 偏差 | 位置 | 影响 |
|---|---|---|
| ESS 被直接换算成 expected_return/confidence/resistance | evolution_pipeline.py:796-798 | 与“ESS 只做一致性门”不一致，存在 ESS↔R 双重计权风险 |
| 因子快照使用 wall-clock `datetime.now()` | :236 | 回放无法复现同一 as_of |
| 主矛盾主要来自已生成路径 | decision_signal.py:83-108 | 路径前矛盾（pre_path_pc）缺位 |

## 3. 目标唯一入口

```text
decide(RunContext{as_of, snapshot_id, symbol, model_ver, config_ver, seed})
  1. 冻结 t−1 State（同一 snapshot_id）
  2. pre_path_pc        ← 仅由 t−1 八维状态识别主矛盾，产出情景先验
  3. 候选路径分布      ← 情景 + MoE/SDE
  4. R + HJB           ← 只选路径（R 各项只计权一次）
  5. d_star            ← 只定方向
  6. ESS               ← 只做一致性门（通过/降级/WAIT）
  7. post_path_check   ← 只读校验，不回写本 tick 状态
  8. FinalDecisionSignal
```

## 4. pre/post 时序表

| 步骤 | 输入时间 | 是否可写状态 | 说明 |
|---|---|---|---|
| State 冻结 | t−1 | 否 | 同一 snapshot_id |
| pre_path_pc | t−1 | 否 | 禁止消费本 tick 路径 |
| 路径/R/HJB | t−1 | 否 | R 仅消费冻结主矛盾 |
| d_star / ESS | t−1 | 否 | 方向与一致性门分离 |
| post_path_check | t | **禁止同 tick 回写** | 结果进入下一 tick 的 t−1 |

## 5. Decision → FinalDecisionSignal 映射

- `direction ∈ {long, short, wait}` 与 `action` 分离；`light_*`、开平仓与 E0–E6 语义不变。
- 路径不得覆盖 Level0 的 WAIT；ESS 只能降级或保持一致，不得反向放大。

## 6. 验收

- 本调用图、偏差表、时序表即 WP1.5 收尾证据。
- 真正落地 `decide(RunContext)` 属 Phase 2 实施，需另行授权。
