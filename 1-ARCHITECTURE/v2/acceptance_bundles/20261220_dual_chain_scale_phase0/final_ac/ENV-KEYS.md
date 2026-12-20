# 阶段 0 新增 env 清单（T0.1~T0.10）

> 原则：**所有默认值等于改造前现值**。不设 env 时行为与改造前逐字节一致；env 在进程启动（模块导入）时读取，改值需重启进程生效。

## 22 执行引擎中心

| env | 默认 | 作用 | 生效点 |
|---|---|---|---|
| `EXEC_MAX_LEVERAGE` | 3 | 杠杆硬上限（1~7 夹紧，非法回 3） | risk_bridge / x1_live_executor / live_order_bridge |
| `EXEC_MAX_NOTIONAL_USDT` | 100 | 未给名义时的回退上限 | `risk_bridge._place_order` 预检 |
| `EXEC_MIN_NOTIONAL_USDT` | 100 | OKX 最低名义地板 | 同上（**必须 ≤ MAX，否则全量拒单**） |
| `EVOLUTION_SET_LEVERAGE` | 未设（off） | 23 开仓前是否向交易所下发杠杆 | `trade_execution_gateway._place_order` |
| `EXECUTION_MARGIN_LEVERAGE` | 5 | 无回读值/无 payload 时的保证金折算杠杆 | `_required_margin_usdt` |

## 23 四层闭环自进化交易架构

| env | 默认 | 作用 |
|---|---|---|
| `EVOLUTION_BUDGET_PER_COIN` | 2000 | 单币预算 |
| `EVOLUTION_MIN_NOTIONAL` | 200 | 名义地板 |
| `EVOLUTION_MIN_NOTIONAL_PROBE` | 200 | probe 档名义地板 |
| `EVOLUTION_MAX_NOTIONAL` | 750 | 名义上限（回退） |
| `EVOLUTION_EXPLORE_MARGIN_CAP` | 300 | 探索档保证金上限 |
| `EVOLUTION_MAX_NOTIONAL_CRYPTO_USDT` | 未设 | crypto 按类名义上限 |
| `EVOLUTION_MAX_NOTIONAL_US_STOCK` | 未设 | us_stock 按类名义上限 |
| `EVOLUTION_MAX_NOTIONAL_PRECIOUS_METAL` | 未设 | precious_metal 按类名义上限 |
| `EVOLUTION_SL_FLOOR_PCT` | 0.04 | SL 地板 |
| `EVOLUTION_TP_FLOOR_PCT` | 0.12 | TP 地板 |
| `EVOLUTION_SL_ATR_MULT_PROBE` | 4.0 | probe SL ATR 倍数 |
| `EVOLUTION_SL_ATR_MULT_STANDARD` | 4.5 | standard SL ATR 倍数 |
| `EVOLUTION_SL_ATR_MULT_TREND` | 5.0 | trend SL ATR 倍数 |
| `EVOLUTION_TP_PCT_PROBE` | 0.12 | probe TP 比例 |
| `EVOLUTION_TP_PCT_STANDARD` | 0.135 | standard TP 比例 |
| `EVOLUTION_TP_PCT_TREND` | 0.15 | trend TP 比例 |
| `EVOLUTION_RIPPLE_CAL_BASE` | 1.20 | 放量门槛校准基数 |
| `EVOLUTION_RIPPLE_CAL_SIGMA_K` | 25 | 波动率斜率 |
| `EVOLUTION_RIPPLE_CAL_CLAMP_MIN` | 1.30 | 校准下限（`MIN>MAX` 时回退 1.30/2.50） |
| `EVOLUTION_RIPPLE_CAL_CLAMP_MAX` | 2.50 | 校准上限 |

## 开关与优先级

- 杠杆下发唯一开关：`EVOLUTION_SET_LEVERAGE`，**默认 off**，且档位表 `22-执行引擎中心/config/leverage_tier_map.json` 当前为 `mode=fixed`（恒 3x）。
- 23 配置优先级：用户传入 `config` > env > 代码默认。
- 22 金额优先级：env > 代码默认（无 config 层）。
