# POSTMORTEM — HOOD-USDT-SWAP 订单亏损复盘（2026-12-24）

> 结论来源：云端实盘审计（`22-执行引擎中心/audit/gateway.jsonl`、`exit_authority.jsonl`、`position_ledger.db`、`23-四层闭环自进化交易架构/runtime/chain_events-20261224.jsonl`）+ OKX 实盘账户/行情查询。
> 结论优先级：**根因是「趋势确认口径草率 + 入场点位追高」，风控层另有三处静默失效放大了亏损。**

---

## 一、事实

### 1.1 订单结果（唯一一笔 HOOD，无前序持仓）

| 项 | 值 |
|---|---|
| 开仓 | 2026-12-24 14:20:12Z（北京 22:20:12） |
| 方向/名义 | long / 900 U（11.3 张 × 79.4438） |
| 杠杆 | **7x**（保证金约 128 U） |
| 计划 SL / TP | 75.449（-5.03%）/ 91.333（+14.97%） |
| 实际平仓 | 14:39:18Z 平 1.6 张 @76.09（13 域）；14:40:17Z 平 9.7 张 @76.09（23 域幽灵仓兜底） |
| 已实现亏损 | **-38.03 U**（-4.22% 名义，-29.6% 保证金，-0.83% 账户权益 4579.76 U） |
| 今日横向对比 | 单币最大亏损（次高 COIN -14.75 U），占今日全部亏损约 39% |

### 1.2 价格路径（5m，UTC）

| 时间 | 事件 |
|---|---|
| 14:15–14:30 | 79.24–79.50 窄幅横盘，**79.5 为当日最高** |
| 14:20:12 | 系统在 79.4438 开多（= 当日最高价区） |
| 14:30–14:35 | 美股的现货开盘（北京 22:30），价格 79.27 → 76.04，**10 分钟内 -3.7% 缺口** |
| 14:39:18 | 13 域在 76.09 触发「止损屏障」（-4.0%），平 1.6 张 |
| 14:40:17 | 23 域发现交易所已无持仓，按 76.09 幽灵仓平掉剩余 9.7 张 |
| 14:45 | 最低 75.52（未触及 23 域 SL 75.449，差 7bp） |
| 15:05–15:10 | 反弹至 77.5，全天收 76.47（日线上影，突破失败） |

### 1.3 日线背景（1Dutc）

| 日期 | 高 / 收 |
|---|---|
| 12-22 | 78.53 / 77.22（前 20 日高） |
| 12-23 | 77.32 / 76.08（回落） |
| 12-24 | **79.50** / 76.47（盘中假突破 78.53，收盘退回下方） |

MA20 = 70.77，MA60 = 74.62 —— 价格在 MA60 上方仅 2–4%，**未出现日线级别「站上并回踩确认」的结构**。

---

## 二、根因（按影响排序）

### R1【判定层·主因】趋势确认口径草率：突破即 trend，无日线结构确认

- `exploration_policy.ri_tier()`（`dreambuddy_evolution/core/exploration_policy.py:36`）只要 `ri ≥ 0.70` 就打 `tier="trend"`，并给满额 `u_open=1.0`。HOOD `ri=0.716`，仅高出阈值 1.6pp 即拿满仓。
- 趋势入场器本身也是「收盘价 > 近 N 根最高价」即判 LONG（`engines/trend_following/trend_following_engine.py:63`），**没有** 日线关键支撑、回踩不破、连续 3 日不跌破 等确认环节。
- 事实印证：12-24 盘中 79.5 仅比前高 78.53 高 1.2%，且当日收盘跌回 78.53 以下 → 典型假突破；系统恰在假突破的最高点追多。
- 入场时 `regime=TREND_UP`、`d_star=long`、`N3` 高阶因子 **enabled=false 直接 skip**（BCRM 判 short 置信 0.9778、BDSM `f_long=0.7/f_short=1.3`、`war_state=FREEZE` 全部未参与否决）。

### R2【执行层】排队补位导致无价格门禁的追高入场

- 11:14–14:06 之间 HOOD 被 `entry_loop.gate.subpool_full`（evolution 子池已满 3/3）连续拦截 **7 次**；
- 14:20 一名额释放后，下一次 K 线收盘立即以 79.4438 开仓 —— **队列只保证「有名额就进场」，不校验当前价相对区间的位置**，等价于「排队追高」。

### R3【风控层 P0】23 域开仓从未在交易所挂止损（必然失败，FAIL-OPEN 静默）

- `trade_execution_gateway._place_attached_sltp()` 调 `place_stop_loss_take_profit(inst_id, pos_side, stop_loss_px, take_profit_px, reason)`（`trade_execution_gateway.py:2221-2227`），**不传 `sz`**；
- 而实盘客户端签名要求 `sz`：`if not inst_id or sz is None: return {"ok": False, "error": "missing inst_id=... or sz=None"}`（`executors/okx_client.py:751-752`）；
- 结果：主单成功、补 SL/TP 必然返回 ok=False，异常被 `logger.warning` 吞掉（FAIL-OPEN），主单仍记 executed。
- 实盘核对：OKX 挂单区当前有 5 个 OCO（SUI/XAU/XAG/MSTR/BNB，均来自 50nn 链），**HOOD 无任何 algo 单**；`orders-algo-history` 亦为空。
- 23 域离场引擎的注释写着「ATR 自适应 SL 在开仓时已设置，此处不重复」（`engines/exit_engine/exit_engine.py:527`）——**该前提不成立**，23 域实际把所有保护都押在 13 域软件屏障上。

### R4【风控层 P1】40 宏观弹性乘子被静默丢弃

- 云端 drop-in 设 `EVOLUTION_MACRO_MULT_SOURCE=entry`，信号层按约定不乘（日志 `base=1.0000 macro_mult=0.5500 applied=False`）；
- 但 `entry_loop` 全链路 **不消费 `macro_mult`**（全仓 grep：只有 `kline_event_handler` 与 `subsystem_bridge` 引用）。两边都以为对方在执行 → 0.55 的收紧彻底丢失，最终按 900 U 满额开出。

### R5【风控层 P1】杠杆口径不一致：定容按 3x，实际执行 7x

- 23 域定容日志：「探索币保证金钳位 1000.0U → 900.0U（保证金上限 300U × 3x）」，即模型假设 3x（保证金 300U）；
- 22 域 `leverage_tier.resolve_leverage()` 为 tiered 模式，`conf=0.716 ≥ p75(0.70)` → **high=7x**（`leverage_tier.py:133-134`），且 `EVOLUTION_CAP_LEVERAGE=off` 不做上限收敛；
- 实际保证金 128 U，SL -5.03% 对应 **-35% 保证金**，远超定容模型自认为的风险敞口。

### R6【架构层】双离场权威 + 成交回填不全（**2026-12-25 证据修正**）

原判断「13 域只平 1.6/11.3 张、份额口径错」**不成立**，按云端审计更正：

| 证据 | 结论 |
|---|---|
| `gateway.jsonl` 14:39:17 → `action=close, sz=11.3, executed=true, reason_code=PASS` | 13 域提交的是**全量**平仓单，不是部分 |
| `exit_authority.jsonl` 14:39:18 → `action=close, priority=p2, reason=止损屏障触发: 价格 76.09 <= 止损价 76.27, executed=true, sz=11.3` | 触发的是 13 域 **baseline 4% 屏障**（76.27），比 23 域自设 SL 75.449（-5.03%）**更紧** |
| `fills` 14:39:18 → `qty=1.6, exchange_fill_id=4854602, source=13-exit-authority, realized_pnl=-5.44` | 交易所真实成交只回填了 1.6 张 |
| `fills` 14:40:17 → `qty=9.7, exchange_fill_id=空, source=23-evolution, realized_pnl=-32.59` | 余量 9.7 张是 23 域**合成**的幽灵仓平仓记录，无交易所成交号 |

因此真实缺陷是两条，而不是「平仓份额不足」：

1. **止损口径不是双保险，是随机先到先得**：13 用全局 baseline 4%，23 自设 5.03%，谁先到谁平；本次恰好 13 更紧，**等于运气止血**（-4.22% vs 若只有 23 的 -5.03% 会亏得更多）。没有单一 owner 决定「用哪个止损口径」。
2. **账本成交回填只按 decision_id 匹配到 1.6 张**，余量靠 23 幽灵仓合成，审计链失真（`exchange_fill_id` 为空），事后无法用账本核对真实成交价与手续费。
3. 附带：`strategy_id` 在 14:20:12 为 `23-evolution`，14:21 起漂移为 `reconcile` —— 归属解析不稳定，任何「按 owner 区分口径」的方案都必须先修 lot 来源。

### R7【判定层 P2】高阶因子长期关闭

- `EVOLUTION_N3_HIGH_ORDER` 默认 off，N3 每次 `skip(enabled=false)`；BCRM/BDSM/战争态等反向证据在入场前不参与，等于趋势判定只剩单一技术维度。

---

## 三、反思

1. **「突破」不是「趋势确认」。** 突破只是候选信号；确认至少需要：① 日线收盘站上关键支撑（前高/箱体上沿/MA20，且价 ≥ MA60）；② 突破后连续 3 个日线收盘不跌回支撑下方（回踩不破）；③ 破位收盘立即降级/离场。未满 3 日只能算 `trend_pending`，仓位按 probe 级（≤0.4 u_open）或不开。
2. **24/7 报价的股票代币存在「现货开盘缺口」。** HOOD 是 token 化的美股，OKX 全天报价，但真实定价发生在美股开盘；在开盘前 10 分钟按日内突破追多，等于用无流动性的盘前价格赌开盘缺口。股票类标的必须在美股开盘前后 ±30 分钟设开仓禁区。
3. **FAIL-OPEN 必须可观测。** 本次三处失效（补 SL 失败、macro_mult 丢失、账本成交只回填 1.6/11.3）全部是「静默降级」：没有告警、没有链事件、没有审计字段，事后只能靠翻日志还原。FAIL-OPEN 可以保留，但每次降级必须落 `chain_event` + 告警。
4. **离场权威必须唯一。** 13 域（baseline 4%）与 23 域（ATR 5.03%）各自持有不同止损口径，谁先触发谁平 —— 本次恰好 13 更紧才没亏更多，属**运气而非设计**。必须指定唯一 owner，另一侧只保留灾难兜底。
5. **风险预算要按最小可信口径评估。** 定容按 3x 估算、执行按 7x 落地，SL 距离按 ATR 2.6 倍算到 5%，三者相乘后单笔最大风险是账户的 1%，与「tier=trend 满仓」的直觉完全不符。

---

## 四、修复清单（待确认后落地）

### P0（先止血，防止同类重演）

| # | 修复 | 落点 |
|---|---|---|
| P0-1 | 补 SL/TP 必须带 `sz`（用实际成交张数），失败升级为链事件 + 告警，不得静默 FAIL-OPEN | `trade_execution_gateway._place_attached_sltp()` + `executors/okx_client.py:751` |
| P0-2 | 趋势确认改三条件：日线收盘站上关键支撑 + 连续 3 个日线收盘不跌破 + 回踩不破；未满足降级 `trend_pending`（u_open ≤0.4 或不开） | `core/exploration_policy.ri_tier()` / `engines/trend_following/` |
| P0-3 | 股票代币（`cls=us_stock`）在美股开盘前后 ±30 分钟禁开仓 | `entry_loop` 新增 gate |

### P1（口径一致性）

| # | 修复 | 落点 |
|---|---|---|
| P1-1 | 打通 `macro_mult`：`source=entry` 时由 `entry_loop._size()` 显式乘 `macro_mult`（或回退 `signal` 口径），并审计实际乘数 | `execution/entry_loop.py:589` |
| P1-2 | 统一杠杆：23 域定容使用 22 域 `resolve_leverage()` 的返回值，而非本地 `cfg["leverage"]=3`；`CAP_LEVERAGE` 至少对 trend 档位开启 | `entry_loop._size()` / `deploy/systemd` |
| P1-3 | 离场权威收敛（用户 2026-12-25 定：**23 主导、13 兜底**）：13 对 23 持仓的 baseline 4% 屏障降级为灾难兜底，主止损用 23 的 ATR SL；同时修正账本成交回填——按 `inst_id + 时间窗` 回填全部成交，幽灵仓必须打 `reconcile_gap` 标记并告警。**前置**：先修 lot `source_detail` 漂移（23-evolution→reconcile） | `exit_authority.py` + `position_ledger` + lot 写入 |
| P1-4 | 追高门禁：入场价相对近 20 根区间位置 >90% 时**降级 probe**（回测显示直接拒绝会砍掉右尾，见附录六 6.4） | `entry_loop` gate |

### P2（判定质量）

| # | 修复 | 落点 |
|---|---|---|
| P2-1 | 打开 N3 高阶因子（至少 shadow 模式），让 BCRM/BDSM 反向证据进入否决链 | `EVOLUTION_N3_HIGH_ORDER` |
| P2-2 | 假突破识别：突破后回落至区间内 → 记 `failed_breakout` 样本并降低该标的下轮 ri 权重 | `23` gene/path 库 |

---

## 五、证据锚点

| 类型 | 位置 |
|---|---|
| 入场链事件 | `23-四层闭环自进化交易架构/runtime/chain_events-20261224.jsonl` → `evt-20261224T142002263989-HOOD`（N0→N14） |
| 网关审计 | `22-执行引擎中心/audit/gateway.jsonl`（set_leverage 7、open sl 75.449、13-exit close 1.6） |
| 离场审计 | `22-执行引擎中心/audit/exit_authority.jsonl`（14:34–14:39 逐分钟 hold → 76.27 屏障触发） |
| 账本 | `22-执行引擎中心/runtime/position_ledger.db` → `fills`（0.7 open / reconcile 11.3 / 1.6+9.7 close，合计 -37.63） |
| 进程日志 | `/home/luke/logs/yijing/entry23.log:58177-58181`（macro-converge applied=False、钳位 3x、建仓 900U）、`exit23.log:22631`（幽灵仓） |
| 交易所 | OKX `orders-algo-pending`：5 个 OCO 无 HOOD；`orders-algo-history`：空 |

---

## 六、附录：趋势确认口径对照回测（2026-12-25）

> 目的：验证「突破即判趋势」是否该改为「日线站上关键支撑 + 连续 3 日收盘不破 + 回踩不破」。
> 数据：OKX 公共 API `1Dutc` K 线，23 个标的（15 个 us_stock 类代币 + 8 个加密主流），900–1200 根/标的。
> 出场规则六组完全一致：收盘 < 近 10 日最低 → 离场；或 2×ATR 止损（4%–15% 钳位）。只做多。

### 6.1 六种口径

| 代号 | 口径 |
|---|---|
| A | 突破次日收盘入场，满仓（对照基线） |
| B | 三条件确认（突破日站上前 20 根高点且 ≥ MA60；后 3 日收盘均 ≥ 支撑；确认日回踩不破）→ 确认日收盘入场，满仓 |
| C | 突破次日入场 0.4 仓，3 日站稳升满仓，未站稳当日离场 |
| D | A + 入场价处近 20 日区间位置 >85% 时拒绝 |
| E | **突破当日最高价追入**（模拟盘内追单，HOOD 即此类） |
| F | A 的入场，未确认只给 0.4 仓，3 日站稳升满仓（不提前砍） |

### 6.2 逐笔结果

| 口径 | 交易数 | 胜率 | 均值 | 中位 | 平均持有 | 止损占比 |
|---|---|---|---|---|---|---|
| A | 194 | 35.1% | +5.53% | -4.00% | 22.1d | 39.7% |
| B | 119 | 28.6% | +3.53% | -4.21% | 20.6d | 39.5% |
| C | 284 | 40.1% | +0.97% | -0.59% | 10.2d | 15.8% |
| D | 120 | 33.3% | +5.16% | -3.83% | 21.2d | 40.8% |
| E | 210 | **30.5%** | +4.14% | **-5.18%** | 19.5d | **51.4%** |
| F | 194 | 36.6% | +2.15% | -2.07% | 22.1d | —（仓位加权口径） |

### 6.3 等权组合（各标的独立子账户，全仓单笔）

| 口径 | 总收益 | CAGR | MaxDD | 收益/回撤 |
|---|---|---|---|---|
| A | +29.9% | +8.3% | 21.0% | **0.40** |
| B | +11.2% | +3.3% | 17.3% | 0.19 |
| C | +8.4% | +2.5% | 20.4% | 0.12 |
| D | +16.7% | +4.8% | 23.9% | 0.20 |
| E | +18.4% | +5.3% | 21.6% | 0.24 |
| F | +14.5% | +4.2% | 24.3% | 0.17 |

### 6.4 结论

1. **中位收益恒为 -4%（止损主导），收益 100% 来自右尾**——趋势跟踪的典型形态。任何「延后/砍掉入场」的改动都会直接削弱右尾，因此**三条件不宜做成唯一入场门槛**：B 相对 A 收益 -62%（29.9%→11.2%），回撤只降 18%（21.0%→17.3%），风险调整后 0.40→0.19，**不达标**。
2. **最确定的劣化因子是「追高入场」**（E vs A）：胜率 35.1%→30.5%，止损占比 39.7%→51.4%，中位收益 -4.00%→-5.18%。HOOD 12-24 14:20 正是买在当日最高 79.50 附近 → 10 分钟后 -3.7%。**该因子与杠杆相乘才是本次 -29.6% 保证金亏损的直接来源。**
3. **追高门禁改「拒绝」为「降级」**：D（直接拒绝）逐笔均值与 A 持平（+5.16% vs +5.53%），但交易数 -38%、组合回撤反而升至 23.9%（拒掉的是大赢家所在的突破）。应改为「区间位置 >90% → 降级 probe 仓」。
4. **纯尺寸方案 F 未达标**（收益 14.5%、DD 24.3%、收益/回撤 0.17），原因是突破后 1–3 日是收益主要累积期，半仓参与把右尾也砍半。
5. 回测局限：us_stock 类代币仅约 300 根（约 14 个月，均为新上币），未计手续费/资金费/滑点，且未建模 tier 杠杆差异——因此**本回测只能证明「入场位置」与「是否延后」的相对优劣，不能直接证明杠杆口径的影响**（杠杆影响须由事故账本本身证明：7x × -5% = -35% 保证金）。

### 6.5 据此调整落地方案

| 项 | 原方案 | 回测后调整 |
|---|---|---|
| P0-2 | 未满足三条件就不开仓 | 改为**分级口径**：三条件未满足 → `tier=trend_pending`、`u_open ≤ 0.4`；满足后才可升 `trend`（满仓）。保留入场以保护右尾，砍掉 60% 敞口 |
| P0-3 | us_stock 开盘 ±30 分钟禁开仓 | 不变（回测无法覆盖分钟级缺口，但 HOOD 10 分钟 -3.7% 缺口是硬事实） |
| P1-4 | 区间位置 >85% 拒绝 | 改为**区间位置 >90% 降级 probe**，不直接拒绝 |

复现脚本：`/tmp/trend_confirm_backtest.py`（独立脚本，未入仓）；结果 JSON：`/tmp/trend_backtest_result.json`。

---

## 七、落地记录（2026-12-25，跳过三图门禁：用户批准，纯后端判定/闸门改动）

### 7.1 已落地

| 项 | 改动点 | 默认开关 | 验证 | 回滚 |
|---|---|---|---|---|
| P0-2 趋势确认三条件 | 新增 `core/trend_confirmation.py`（`evaluate_trend_confirmation` / `downgrade_tier_if_unconfirmed`）；`kline_event_handler` 在 `ri_tier()` 之后与宏观 tier remap 之后各调用一次；未确认 → `tier=trend_pending`、`u_open≤0.4` | `EVOLUTION_TREND_CONFIRM=1` | `dreambuddy_evolution/tests/test_trend_confirmation.py`（19 例，含 HOOD 假突破、1H→日线聚合、200 根 1H 不足 60 日线） | `EVOLUTION_TREND_CONFIRM=0` |
| P0-2 日线数据源 | `data_pipeline.assemble` 单独拉 `1D` K 线 → `daily_high/daily_close`；`entry_runner.assemble` 写入 `bar`，供周期聚合兜底 | — | 同上 `test_1h_series_is_aggregated_to_daily` / `test_downgrade_prefers_daily_series_over_intraday` | 删两处 fetch 即回到旧行为 |
| P0-3 美股开盘禁区 | `entry_loop.in_us_open_blackout()`（America/New_York，自动夏令时）+ `_check_gates` 0.2 闸门，仅对 `cls=us_stock` 生效 | `EVOLUTION_US_STOCK_OPEN_BLACKOUT=on`，窗口 `EVOLUTION_US_OPEN_BLACKOUT_MIN=30` | `tests/test_hood_fix_gates.py`（含 HOOD 事故时刻 14:20Z=09:20ET、冬/夏令时、crypto 不受影响） | 开关置 `off` |
| P1-1 macro_mult 兜底 | `resolve_macro_mult(..., entry_layer_wired=False)`：`source=entry` 且执行层未接线时**在信号层折叠**并标 `applied_at=signal_fallback(entry_unwired)` | — | 更新 `test_kline_event_handler.py` 两条 macro_mult 用例 | `entry_layer_wired=True` 恢复旧语义 |
| P1-2 杠杆口径统一 | `entry_loop` 新增 `leverage_fn` 注入，`_size` 用执行层返回的杠杆（保证金钳位随之一致）；`entry_runner` 注入 `_resolved_leverage → leverage_tier.resolve_leverage` | — | `test_sizing_uses_resolved_leverage` / `test_leverage_fn_failure_falls_back_to_config` | 不注入 `leverage_fn` 即回 `cfg["leverage"]=3` |

### 7.2 本轮未落地（等证据/另开一轮）

- **P1-3 离场权威**：按 R6 修正后的根因，先要修 lot `source_detail` 漂移（`23-evolution`→`reconcile`）与账本成交回填，再谈 13 屏障降级；直接改阈值会在归属不准时误伤。
- **P0-1 补 SL 传 `sz`**：未在本次范围（用户未选），仅提示：`_place_attached_sltp` 不传 `sz`，`okx_client.place_stop_loss_take_profit` 必返 `ok=False`，23 域开仓**至今没有交易所止损**。
- **P1-4 追高门禁**、**P2-1 / P2-2**：未动。
