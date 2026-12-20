# REVIEW · 双链路下单金额 / 杠杆 / 波动率参数统一放大 v0.1

> 评审对象：[SPEC-20261220-双链路放量参数统一放大-v0.1.md](./SPEC-20261220-双链路放量参数统一放大-v0.1.md) + 三图
> 评审方式：逐条回读代码锚点 + 逐图核对；只审「方案能否落地」，不重做方案。
> 结论：**有条件通过** —— P0 共 5 项，清零后可进 PLAN；P1 8 项建议在本轮一并修正。

---

## 0 · 评审结论摘要

| 判定 | 说明 |
|------|------|
| SPEC 主体 | 现状取证扎实，两条链的「伪生效点」判断正确，方向可采信 |
| 阻断项 | 5 个 P0：1 个图事实错误、1 个会被 22 硬拒、2 个杠杆跨域/预检风险、1 个云端事实未取证 |
| 最脆弱假设 | 「金额只由 PACA default_pct 决定」与「杠杆只影响名义预算」这两个前提，在存量币与 set_leverage 失败时都会破 |
| 评审建议 | P0 修完 + P1-1/P1-2/P1-4 修完再进 PLAN；P2 随手修 |

---

## 1 · P0（阻断，必须修）

### P0-1 架构图把 23 的下单路径画错了（图 ↔ 代码不一致）

- 图中：`A5["22 Gateway.submit"] ==> B7["live_order_bridge"]`，把 23 与 50 的下单桥混为一条。
- 代码：23 的路径是 `Gateway._place_order` → `tee_core.execute_market_compat` → `okx_client.place_order`（`22-.../trade_execution_gateway.py#L2354-L2408`）；`live_order_bridge` 只服务 `x1_live_executor`（50 链，`x1_live_executor.py#L755`）。
- 影响：实施者照图改 `live_order_bridge` 会给 23 加杠杆，实际不生效——正好复脚本方案想解决的「伪生效」。
- 修正：拆两条出口线；23 的 `set_leverage` 应落在网关侧（或 `entry_loop` 提交前），不是 `live_order_bridge`。

### P0-2 50 的 SL/TP 上限 10% / 20% 会被 22 直接拒单

- SPECIAL §4.2 拟把 `SL_CAP 8%→10%`、`TP_CAP 16%→20%`。
- 代码硬边界：`live_order_bridge._place_live_order` 要求 `0 < sl_pct < 10` 且 `0 < tp_pct < 20`（`22-.../executors/live_order_bridge.py#L204-L205`），严格小于，等于即拒。
- 50 模块注释已自证这一点：「本模块上限 SL 8 / TP 16，留安全余量，避免高波动时被 22 直接拒单」（`50-.../core/volatility.py#L8-L9`）。
- 影响：高波动标的一旦 ATR 触顶，`invalid_sltp` 拒单，表现为「放量后反而开不出仓」。
- 修正（二选一，推荐 a）：a) 上限设 9.5/19，并同步 22 边界到 `<=10/<20` 前先做兼容；b) 先改 22 硬边界为可配置（默认仍 10/20），再放 50。

### P0-3 23 新增 set_leverage 会与 50 链互相覆盖（共用账户）

- 事实：23 与 50 共用同一 OKX 账户；逐仓 `set_leverage` 的作用域是 `instId + posSide`。
- 风险：两链都持有同一标的时，后调用方会覆盖前者的杠杆；23 放 7x 会把 50 的 3x 仓改成 7x（或反之），且没有任何审计字段记录这次覆盖。
- SPEC 只写了「FAIL-OPEN + 回写 actual_leverage」，**未定义冲突裁决**。
- 修正：新增裁决条款——① 开仓前 `get_positions` 检查同 instId+posSide 是否已有他域持仓，有则沿用其现有杠杆、不调 `set_leverage`；② 每次调用写 `domain`+`before/after lever` 到 gateway.jsonl；③ 冲突计数进验收指标。

### P0-4 set_leverage 失败后，保证金预检会低估所需保证金

- 现状：`_required_margin_usdt` 用 `payload.leverage`（缺省 5）估算 `notional/leverage`（`trade_execution_gateway.py#L1082-L1101`）。
- 风险：23 声明 7x、交易所实际只给 3x（代币化股票常见），预检按 7x 放行 → 实际占用是估算的 2.33 倍 → 可用保证金被击穿，触发交易所拒单或挤占 50 链保证金。
- 修正：`set_leverage` 返回后以 `lever_res["lever"]`（回读值）作为预检与审计口径；回读失败则按 `min(声明值, 3)` 保守预检。

### P0-5 「40 现在是 shadow」缺少云端取证

- SPEC §1.1/§1.3 以 `MACRO_CONSTRAINT_ENFORCE` 默认 false 推导「40 caps 不参与实盘」。
- 证据只来自仓库默认值与 2026-12-02 的 PLAN 记录；云端可用 systemd drop-in 覆盖 env，仓库内看不到。
- 影响：若云端已 `=true`，则「40 跳过、750 是实际卡点」的结论与现值测算全部失效，翻倍可能被 40 先钳住。
- 修正：进 PLAN 前补一条取证：云端 `systemctl show dreambuddy-entry23.service -p Environment` + 上一周期 `gateway.jsonl` 中 `quota=` / `cap_mode=` 字段，附截图证据。

---

## 2 · P1（重要，建议本轮修）

| # | 问题 | 证据 | 修正建议 |
|---|------|------|----------|
| P1-1 | SPEC 自相矛盾：§2.1 称「`budget_per_coin=4000` 成为主要约束」 | `_size` 顺序：`base=min(权益×lev, budget)` → `×u_open` → `max_notional` 钳位（`entry_loop.py#L500-L554`）。`u_open>0.375` 即触 1500 上限 | 改为「1500 上限仍是主约束，budget 只在 u_open<0.375 时生效」 |
| P1-2 | `explore_margin_cap 300→600` 是新的伪生效点 | 顺序上 `max_notional` 先钳到 1500，再算 `600×lev`；lev≥3 时 1800>1500，探索钳位永不触发（`#L548-L566`） | 要么把探索钳位提到 `max_notional` 之前，要么按 `min(explore_cap×lev, max_notional×0.8)` 单独定义 |
| P1-3 | 地板 200→400 会把 `floor_rejected` 门槛整体翻倍 | `notional < min_notional` 即拒（`#L581-L607`）；预算 4000 时，原先 `u_open≥0.05` 可开，改后需 `≥0.10` | 灰度指标单列 `floor_rejected` 占比，设上限（如 ≤ 基线 1.5 倍） |
| P1-4 | 「50 单笔=权益×10%」只在冷启动成立 | `get_allocation_advice` 命中缓存走 Kelly 路径，区间 3%~25%（`component.py#L211-L267`）；`50-nn` 不在子池权重里，但币若在 `all_trades.jsonl` 里仍走 Kelly | SPEC 需补一句：翻倍对「已训练币」不确定；验收要按币统计实际 `final_position_pct` 分布 |
| P1-5 | 40 `per_symbol_pct=0.36` 与 `per_class crypto=0.45` 打架 | 3 笔同类 = 108% > 45%（`macro_constraint_params.json`） | 明确「启用 40 后 per_class 是新卡点」，per_symbol 不宜单独翻倍；建议 per_symbol 0.30 |
| P1-6 | 杠杆映射用绝对 confidence 阈值 | 23 的 confidence 来自 FTC/ripple，50 来自 W4；分布不同 | 改为分链分位数阈值（各链 P40/P75），或先取一周分布再定 |
| P1-7 | SL 硬顶 `0.45/lev` 与「放大 SL」自相矛盾 | 7x → 6.4%；而 23 目标 6×ATR（BTC 日均 ATR≈2% → 12%）会被砍半 | 二选一：7x 档不放大 SL（承认高杠杆=紧止损），或硬顶放宽到 `0.6/lev` 并同步压力测试 |
| P1-8 | gross 80% 不翻倍 + 单笔 20% → 4 笔满仓 | 23 `subpool_max=5`、13 `max_concurrent_positions=5` 均不变 | 明确这是预期（用拒单换风险），还是把并发降到 4 |

---

## 3 · P2（随手修）

| # | 问题 | 处理 |
|---|------|------|
| P2-1 | `min_notional` 注释写「200U = 40U 保证金 × 5x」，与 `leverage=3` 不一致（`entry_loop.py#L29-L33`） | 改参数时同步改注释，否则后续按注释反推会算错 |
| P2-2 | `risk_bridge` 的 `MAX_NOTIONAL_USDT` 与 `MIN_NOTIONAL_USDT` 同时改为 200 → cap=floor | 明确语义：`notional=min(notional, cap)` 后 `floor>cap` 时 `min(floor,cap)` 会得到 cap；建议 fallback cap 保持 100 或提升到 250，避免 cap=floor |
| P2-3 | 数据图出现 `margin_usdt` 字段，SPEC 字段表未登记 | SPEC 补一行（单位 USDT，产生点 22 x1） |
| P2-4 | 前端图未列 40 `per_class`/`gross` 的具体「不翻倍」数值 | 前端图加一行「40 总敞口：crypto 45%→45%（不变）」 |
| P2-5 | 13 波动率规则本期不生效，但验收表无对应项 | 验收表加「13 volatility_modifier 审计值前后对比（预期不变）」 |

---

## 4 · 逐图评审

### 4.1 架构链路图

| 级别 | 问题 |
|------|------|
| P0 | 23 出口画到 `live_order_bridge`（应为 gateway→tee_core→okx_client），见 P0-1 |
| P1 | 未画「50 与 23 共用账户 + 同 instId 杠杆覆盖」这条冲突边（只有一句注释） |
| P2 | `[不改] 11 BDSM/BCRM` 边画成 `-.->` 交易所，易误读为 11 也走 22；建议标「独立进程、共用账户」 |

### 4.2 数据消费图

| 级别 | 问题 |
|------|------|
| P1 | 未体现 `final_position_pct` 的 Kelly 分支（缓存命中 vs 冷启动），导致「10%」看起来是唯一路径 |
| P2 | `margin_usdt` 未在 SPEC 字段表登记（P2-3） |
| P2 | 降级分支 D4「权益不可用 → 10000」会直接放大/缩小金额，建议标为 ⚠ 而非普通降级 |

### 4.3 前端对照图

| 级别 | 问题 |
|------|------|
| P1 | 表格把「SL ATR 倍数 / 上限」写成 2.5× / 10% / 20%，但 10/20 会被 22 拒（P0-2 未反映） |
| P2 | 40 per_class/gross「不翻倍」缺具体数值（P2-4） |
| P2 | 「示例规则」徽标只在杠杆卡片，金额表的数值同样是示例但未标 |

### 4.4 图 ↔ SPEC 不一致清单（单列）

1. **架构图 A5→B7** vs SPEC §3「set_leverage 落在网关」→ 图错，SPEC 对。
2. **前端图 SL 上限 10/20** vs 22 硬边界 `sl<10, tp<20` → 两者都与代码冲突，需同时改。
3. **数据图 `margin_usdt`** vs SPEC §2 表无此字段 → 图多、SPEC 少，补 SPEC。
4. **数据图 D4 权益降级** vs SPEC §6 未提 → SPEC 缺降级条款，补。

---

## 5 · 修正清单（按执行顺序）

1. 改架构图 23 出口链路，`set_leverage` 落点改为 gateway/entry_loop（P0-1）。
2. SL/TP 上限改 9.5/19，或先把 22 硬边界改为可配置（P0-2）。
3. SPEC 增补「跨域杠杆冲突裁决」三条（P0-3）。
4. 预检改用 `set_leverage` 回读值，失败按 `min(声明,3)`（P0-4）。
5. 补云端 `MACRO_CONSTRAINT_ENFORCE` 与 quota 审计取证（P0-5）。
6. 修 P1-1/2/4（约束顺序、explore 伪生效、Kelly 分支口径）。
7. 定 P1-5 的 per_symbol 取值与 P1-6 的分链阈值。
8. 定 P1-7 的 SL 硬顶策略，同步前端图。
9. P2 批量修正，SPEC 版本升 v0.2。

---

## 6 · 评审意见（结论）

方案的问题不在方向，在**「改了不生效」与「生效了越界」两类边界**：前者已识别 3 处（23 杠杆、explore cap、50 金额来源），后者新发现 2 处（22 的 SL/TP 硬边界、跨域杠杆覆盖）。这两类是本次放量最大的实际风险，其余为口径与文档一致性。

**建议：P0 五项清零 + P1-1/2/4 修正后，SPEC 升 v0.2 再进 PLAN；不需要重做方案。**
