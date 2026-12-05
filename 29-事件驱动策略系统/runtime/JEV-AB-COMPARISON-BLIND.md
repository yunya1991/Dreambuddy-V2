# jev A/B 对照（SPEC-29 §6.3）

- 生成时间：2026-12-05T02:31:30.267024+00:00
- 数据源：`/home/luke/dreambuddy/19-数据访问层/data/dreambuddy_core.db`
- LLM：deepseek｜blind=True｜调用 19 次｜P95 1504.94 ms
- 事件：26（可定向 19）
- 状态：**blocked_insufficient_data**

| 期限 | n | A 正确率 | A 同向收益 | B 覆盖 | B 正确率 | B 同向收益 | 拦掉正确方向 | 改向(对) | 弃权率 | p(提升) | 判定 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1.0h | 19 | 0.4211 | 0.000243 | 0.8421 | 0.5 | 0.001319 | 0 | 0/0 | 0.1579 | 0.9585 | insufficient_data |
| ↳ 平仓≥0.85 | 6 | 0.008202 | | | | 0.008202 | 0 | | 0.0 | |
| 4.0h | 0 | None | None | 0.0 | None | None | 0 | 0/0 | 0.0 | None | insufficient_data |
| ↳ 平仓≥0.85 | 0 | None | | | | None | 0 | | None | |
| 24.0h | 19 | 0.4737 | -0.003251 | 0.8421 | 0.5 | -0.001687 | 1 | 0/0 | 0.1579 | 0.854 | insufficient_data |
| ↳ 平仓≥0.85 | 6 | 0.004431 | | | | 0.004431 | 0 | | 0.0 | |
| 72.0h | 19 | 0.6316 | 0.005185 | 0.8421 | 0.625 | 0.003867 | 2 | 0/0 | 0.1579 | 0.234 | insufficient_data |
| ↳ 平仓≥0.85 | 6 | 0.012677 | | | | 0.012677 | 0 | | 0.0 | |

## 准入判定

- passed：**False**
- 回归期限：[]
- 原因：h=1.0: sample_sufficient；h=4.0: sample_sufficient,direction_not_worse,close_not_worse,false_block_not_up,significant_improvement；h=24.0: sample_sufficient,significant_improvement；h=72.0: sample_sufficient,false_block_not_up,significant_improvement

> 口径：pass/unavailable 保持基础方向，block/abstain 拦截该次方向；平仓收益为「逆向持仓避免损失」的代理（aligned return）。
> 样本不足不替换线上配置；jev 默认保持 shadow。
