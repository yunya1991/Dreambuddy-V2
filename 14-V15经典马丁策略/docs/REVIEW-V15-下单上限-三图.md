# 评审：V15 下单上限 · 三图（arch / data / frontend）

> 评审对象：[arch](./DESIGN-V15-下单上限-arch.md) · [data](./DESIGN-V15-下单上限-data.md) · [frontend](./DESIGN-V15-下单上限-frontend.html)
> 对应计划：[PLAN-V15-下单链路修复-T8T9.md](./PLAN-V15-下单链路修复-T8T9.md) T9
> 结论：**有条件通过** —— P0 全部在实现中落实；P1 同步处理；P2 记入待办

---

## 1. 架构链路图

| 级别 | 问题 | 处置 |
|---|---|---|
| P0 | 钳制点若只放 `capital_manager` 返回前，`v15_trader` 仍会用 `vol_mult × timing_mult` 二次放大名义（两者 >1 时越界） | 实现补第二道硬闸：`execute_open_position` 内 `order_notional = min(order_notional, V15_MAX_POSITION_USD)`，并记 `capped_by_max_position` |
| P0 | 总名义闸用 `v15_used_deducted × LEVERAGE` 估算已用名义，未含浮盈/浮亏、未含外部策略仓位 | 契约写明「近似口径」；仅用于 V15 自身规模封顶，不用于对账。图中已标 `v15_used×LEVERAGE` |
| P1 | `_check_addon_grid_status` 的价格偏离重挂不重新校验上限（重挂 sz 不变，名义随价格漂移） | 接受：偏离阈值 ±1% 量级，名义漂移 <2%；在 `CONFIGURATION_GUIDE` 记为已知限制 |
| P1 | 加仓档逐档钳制后可能低于最小张数 → 挂单被跳过 | 与 T8 的「单档失败不阻断」一致，符合预期；日志会打 `sz<最小单位` |
| P2 | `V15_POOL_SIZE_USDT` 命名歧义只是文档级修复 | 保持语义不变，仅在配置指南与代码注释标 `floor`，避免改动回测基线 |

## 2. 数据消费图

| 级别 | 问题 | 处置 |
|---|---|---|
| P0 | 保证金/名义单位易混：`base_usd` 是保证金，上限是名义，若在 `base_usd` 上直接比 `V15_MAX_POSITION_USD` 会把规模放大 5 倍 | data 图 §3 已写「单位易错点」：`cap_margin = cap / LEVERAGE`，落盘仍为保证金口径；单测 T9-1 断言 `base_usd×LEVERAGE ≤ cap` |
| P0 | 未设上限时的「等价性」容易被新字段破坏（dict 多了键） | 契约规定新增键在未设上限时取 `[] / None / 等于原值`；T9-2 断言既有数值字段与「上限设 1e9」时逐字段相同，且现有全量测试通过 |
| P1 | `positions[coin].degraded` 是新可选字段，旧读取方需容忍 | 读取方均用 `.get()`；不写 schema 版本号（避免伪造契约升级） |
| P1 | `base_usd_before_cap` 未钳制时应等于 `base_usd`，否则审计无意义 | 实现取钳制前快照；未钳制时两值相等（测试覆盖） |
| P2 | 日志码 `below_min_notional` 只进日志不进 state | 可接受：state 里 `positions` 只在开仓成功后写，跳过时无仓可写 |

## 3. 前端设计图

| 级别 | 问题 | 处置 |
|---|---|---|
| P0 | 14 域仓库内无前端源码（资金面板在 3.1-FRONTEND / DreamOS），图只能是目标态 | 本期交付 **API 字段**（`/api/v15-ct/capital-allocation` 扩展 `position_caps`）+ 设计图；前端落地单列待办，不作为「开实盘」前置 |
| P1 | 空态（未配置上限）与未知态（API 缺字段）必须区分，否则「未设上限」会被误读成「无风险」 | 图已拆 M3 空态 / M4 降级态；API 缺 `position_caps` 时前端显示「上限状态未知」 |
| P1 | M2 降级码字典需与后端 `degraded` 取值严格一致 | 三码固定：`capped_by_max_position` / `capped_by_total_notional` / `below_min_notional`，后端为唯一 producer |
| P2 | 示例值未标「示例」会被当真实持仓 | M1/M2 每块均标「示例」 |

---

## 4 · 图 ↔ 计划 不一致清单（单列）

1. **钳制点数量**：计划只写「`calculate_per_coin_allocation` 返回前」，图/评审要求「capital_manager + trader 双闸」→ 计划按双闸实现（trader 侧为防二次放大的硬闸）。
2. **`below_min_notional` 归属**：计划写在「钳制点」同一句里，但最小下单量只有 trader 知道（`lot_sz/ct_val/price`）→ 实际落点改为 `execute_open_position` 张数校验处。
3. **前端可见性**：计划写「前端/API 可见」，本期只交付 API 字段 + 设计图，前端渲染另立待办（已在上表 P0 说明）。
4. **总额上限的「已用」口径**：计划未定义，图中定为 `v15_used_deducted × LEVERAGE`（近似），实现按此。
