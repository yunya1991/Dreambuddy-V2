# 阶段 1 步3：40 配额放宽与方向比调整（回归记录）

日期：2026-12-20

## 1. 改动

### 40 `config/macro_constraint_params.json` → v1.3.0

| 状态 | 参数 | 旧 | 新 |
|---|---|---|---|
| risk_on | gross_exposure_pct | 0.65 | **0.90** |
| risk_on | per_class.crypto_usdt | 0.45 | **0.70** |
| risk_on | per_class.us_stock | 0.25 | **0.40** |
| risk_on | per_class.precious_metal | 0.15 | **0.20** |
| neutral | per_class.crypto_usdt | 0.35 | **0.55** |
| neutral | per_class.us_stock | 0.20 | **0.32** |
| neutral | per_class.precious_metal | 0.12 | **0.16** |

未动：defensive / risk_off 全部、`leverage_cap`（保持 3.0，50 链放大随阶段 2 同步，避免单侧放开）。

### 23 方向集中度

- `max_direction_ratio` 默认 0.70 → **0.85**，新增 `EVOLUTION_MAX_DIRECTION_RATIO` 可回退（设 0.70 即恢复旧行为）。
- 22 `position_ledger` 的 domain_registry 种子同步 0.85（只影响新建库，存量库需手工更新或忽略——运行时以 entry_loop 配置为准）。

## 2. 配额折算（按 T0.1 实测权益 ≈3425U 估算）

| 类 | 旧配额 | 新配额 | 当前占用 |
|---|---|---|---|
| crypto_usdt（neutral） | ≈1199 | **≈1884** | 少量 |
| us_stock（neutral） | ≈685 | **≈1096** | ≈1012（此前超配 48%） |
| precious_metal（neutral） | ≈411 | **≈548** | — |

结论（**更正 2026-12-20 用户指正**）：配额的 `pct` 语义是「名义占权益」，但真实可承载能力应看**保证金**。当前账户可用保证金 1400+U，按杠杆折算名义容量 4200U（3x）/ 7000U（5x）/ 9800U（7x），单笔 1500/1000/500 与总容量相比远未触顶。此前「us_stock 余量约 84U」是名义口径的误读，**不构成放量瓶颈**；真正需要观察的是保证金占用与可用余额。

## 3. 方向比注意点

当前 7 仓 6 多 1 空 = 85.7% > 85%，**仍会被拦**；要放行需仓位结构变化（平 1 多或开 1 空）。这是按你确认的 0.85 执行的结果，不是缺陷。

## 4. 回归

| 套件 | 结果 | 失败明细 |
|---|---|---|
| 23 全量 | 仅 1 个既有失败 | `test_evolution_exit_loop::test_close_size_unknown_does_not_dispatch` |
| 22 全量 | 仅 3 个既有失败 | `test_ledger_p2`、`test_live_order_bridge_moved`（300 vs 500）、`test_task2_client_capabilities` |
| 40 全量 | 仅 1 个既有失败 | `test_p3_leader_resonance`（注册表 SPX 缺资产类别，stash 验证与本次改动无关） |

测试同步修改：`test_direction_concentration_blocks_long` 改为「4 仓 3 多放行、6 仓 6 多拦截（subpool_max=8 隔离）」；新增 `test_direction_ratio_default_and_env`。

## 5. 生效条件

- 本地/云端均需**进程重启**才读到新配置（40 参数文件 by mtime 热加载，23 默认值编译期固定，方向比 env 导入期读取）。
- 金额翻倍（步1 env）与本次配额必须**同批**上云，否则 23 的 1500 上限仍被旧配额钳住。
- 杠杆（步2）最后开：`EVOLUTION_SET_LEVERAGE=1` + `22_LEVERAGE_TIER_MAP=...tiered.json`，观察 `target_lever=7` 占比 ≤30%。
