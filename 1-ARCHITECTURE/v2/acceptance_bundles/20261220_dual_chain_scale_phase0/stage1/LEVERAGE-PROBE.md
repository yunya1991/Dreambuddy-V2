# 阶段 1 步2：杠杆档位灰度模拟

日期：2026-12-20　脚本：[stage1_leverage_probe.py](../../../../../22-执行引擎中心/diagnostics/stage1_leverage_probe.py)

## 1. 配置

| 文件 | 用途 | mode | 档位 |
|---|---|---|---|
| `config/leverage_tier_map.json` | 线上默认 | `fixed` | 恒 3x |
| `config/leverage_tier_map.tiered.json` | 灰度启用（新） | `tiered` | probe 3 / low 3 / mid 5 / high 7，p40=0.55 p75=0.70，高波动降一档 |

灰度启用方式（云端 env，二者缺一不可）：

```
22_LEVERAGE_TIER_MAP=/绝对路径/leverage_tier_map.tiered.json
EVOLUTION_SET_LEVERAGE=1
```

## 2. 模拟结果

| tier | conf | normal | high_vol |
|---|---|---|---|
| probe | 任意 | 3 | 3 |
| standard / trend | < 0.55 | 3 | 3 |
| standard / trend | 0.55 ~ 0.69 | 5 | 3 |
| standard / trend | ≥ 0.70 | 7 | 5 |

边界全部回 3x：未知 tier、空 tier、配置缺失、NaN confidence。

## 3. 风险提示

1. **standard 档 0.70 即跳 7x**：p75 阈值下约 25% 的 standard 单直接吃 7x；若 23 的 confidence 分布偏高，实际 7x 占比会显著超过 25%。灰度第一周需统计 `gateway.jsonl` 中 `target_lever=7` 的占比，超过 30% 应把 p75 上调到 0.75~0.80。
2. **高波动降档只到 5x**：当前档位集 {3,5,7}，7→5→3，不存在 4/6。若后续要「3~7 连续档」，需先在 `leverage_tier.py` 扩展 ladder，属阶段 2 事项。
3. **与 50 链共用账户**：23 设 7x 后，同 `instId+posSide` 的 50 仓位会被 T0.5 的冲突裁决跳过（不覆盖），但账户整体保证金占用上升，需与步3 的类配额同批观察。

## 4. 下一步（步3）

40 类配额放宽 + 方向比 0.85 + gross 0.90，与步1 金额翻倍同批部署；否则 23 的 1500 上限会被类配额（crypto 剩余约 621U）先钳住。
