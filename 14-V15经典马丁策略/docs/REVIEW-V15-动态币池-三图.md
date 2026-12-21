# REVIEW：V15 动态币池 · SPEC + 三图

> 评审对象：[SPEC-V15-动态币池-季度刷新.md](./SPEC-V15-动态币池-季度刷新.md) v0.1 +
> [arch](./DESIGN-V15-动态币池-arch.md) / [data](./DESIGN-V15-动态币池-data.md) / [frontend](./DESIGN-V15-动态币池-frontend.html)
> 日期：2026-12-21 · 评审方式：静态审查 + 三项现场验证
> **结论：不可进 Plan。3 个 P0 必须先回改 SPEC。**

## 0 · 现场验证（不是推断）

| 验证项 | 命令/方法 | 结果 |
|---|---|---|
| `ast.literal_eval` 能否读 `ASSET_CLASSES` | 解析 `asset_classes.py` 的 `AnnAssign` 节点 | ❌ `ValueError: malformed node or string on line 221: <ast.Call>` |
| 40 域 `crypto.members` 数量 | 同上（解析失败前已知） | 23（含本次补入的 ZEC） |
| 持仓状态文件真实名 | `ls data/ \| grep state` | `v15_state.json`（**不是** SPEC 写的 `state.json`） |
| 可读 JSON 替代源 | 检查 `40/config/peer_groups.json` | 存在，含 `source_of_truth` / `peer_groups` / `pending_registration` |

---

## 1 · P0（阻断，必须改 SPEC）

### P0-1 `ast.literal_eval` 方案不可行

SPEC §6 写「`ast.literal_eval` 读 `asset_classes.py` 的常量块，不 import（B-001）」。实测**读不出来**：

```
asset_classes.py:221  "member_sessions": dict.fromkeys((...))
```

整个 `ASSET_CLASSES` 字面量里嵌了 `dict.fromkeys(...)` 调用，`literal_eval` 遇到 `Call` 节点直接抛错。所以"只读文本 + 安全求值"这条路是死的。

**可选修法**（按推荐度）：

1. **让 40 域导出 JSON 产物** `40/config/asset_universe.json`（`{schema, updated_at, classes:{crypto:{members:[...]}}}`），14 域读 JSON。属跨域工单，但这是唯一干净路径，与 11 域现有契约做法一致。
2. 读 `40/config/peer_groups.json` 的 crypto 分组——需先确认它与 `crypto.members` 等价（含 `pending_registration` 口径），否则会把未正式归组的币算进来。
3. 14 域自带一份清单 + 启动时与 40 域校验和比对——等于造第二个 SSoT，**否决**。

### P0-2 池顺序会污染 `mode=off` 等价性

`pool` 是数组，顺序 → `COINS` 顺序 → `_iterate_coins()` → `for coin in COINS` 的开仓遍历顺序。资金不够同时开满时，**谁排在前面谁先占仓**。

后果：`V15_SELECT_MODE=off` 承诺"不改变行为"，但季度换池后开仓优先级被静默重排，而这个重排**不受 mode 开关控制**（它在 loader 层，不在 `_iterate_coins` 层）。

**修法**：`pool` 只存**稳定序**（字母序或 40 域 members 原序），筛选名次单独放 `selected[].rank`。这样"哪些币"随季度变，"遍历序"保持确定性，off 模式的等价性才站得住。

### P0-3 `carried_over` 的数据源写错且可能跨环境串味

SPEC §3/§4 写 `state["positions"]`，实际文件是 `data/v15_state.json`（`state.json` 不存在）。更要紧的是：若在本地 `--dry-run` 算出 `carried_over`，而真实持仓在云端，就会用**本地持仓**去并**云端池**，导致云端真实持仓币被剔除——正好触发 R5 要防的漏管。

**修法**：刷新脚本必须校验 `v15_state.json` 的账户/环境标识与目标环境一致（如 `capital_mode` + 账户 id），不一致直接拒绝；`--dry-run` 在本地只能输出"占位 carried_over 并标注 `carried_over_unverified`"。

---

## 2 · P1（Plan 阶段必须一并解决）

| # | 问题 | 建议 |
|---|---|---|
| P1-1 | R4 截断在 R5 之前，最终 `len(pool)` 可能 > `V15_POOL_MAX_SIZE`；持仓数本身超上限时谁让路未定义 | 明确：上限只约束 `selected`；`pool` 允许 = selected + carried_over，且 `len(pool) ≤ MAX_CONCURRENT_POSITIONS + MAX_POOL_SIZE` |
| P1-2 | `tech_conf` 单日快照噪声大，且季度跑 23 币信号有 OKX 限流风险 | 改为"近 20 日 `tech_conf` 中位数 ≥ 60"，并写明限流预算（复用轮询的 sleep 节奏） |
| P1-3 | 过期口径（季度末+30 天）与"季度初刷新"叠加产生 1 个月灰区 | 定死：目标刷新窗口 = 季度首月；过期 = `季度末 + 30 天` |
| P1-4 | 只有归档，没有回滚 | 增 `--rollback <as_of_quarter>`，从 `pool_history` 恢复并记审计 |
| P1-5 | `--approved-by` 是自由文本，等于无授权 | 绑定 `git user.email` 或写入 `git rev-parse HEAD`，二者不符拒绝 |
| P1-6 | 池级 `degraded`（季度）与轮次级 `_select_context.degraded` 不打通 | 池文件写入 `degraded`；loader 读池时把它挂到运行期 context 的 `degraded` 尾部，前缀 `pool:` |
| P1-7 | 池生效与 `V15_SELECT_MODE` 的关系只靠暗示 | SPEC 明写：**池生效与 mode 无关**，mode 只控制排序与系数 |

---

## 3 · P2（可延后）

- `filters.valuation.min_v` 等字段名与配置键 `V15_POOL_MIN_V` 的映射未标注
- `pool_history/` 落在 `data/`（gitignored），云端无异地备份
- 验收 P1 与 P8 混组，缺"池存在 + mode=off"的独立用例编号
- 未定义 40 域 `pending_registration` 里的币是否进宽池
- `universe.declared` 只记录不校验，无法发现 40 域 members 漂移

---

## 4 · 逐图评审

### 4.1 架构链路图

| 级别 | 问题 |
|---|---|
| P0 | 图中 R4→R5→写盘连续，但没画"写入后是否再按上限截断"，与 P0-1（P1-1）同源 |
| P1 | `data/pool_history/<quarter>.json` 与 `v15_coin_pool.json` 画成并列产物，但 SPEC §7 说 history 是**旧文件备份**（archive），不是快照，两者语义不一致，需在图中标 `archive` |
| P1 | S2 组"运行时"里 `manage_all_positions` 标了 `[本次不改]` ✅，但没标它与 `COINS` 的耦合风险来源，读者看不出为什么 R5 必须存在 |
| P2 | 三态表格放在图后正文里，未进图；建议在图里保留一个"池×mode"矩阵小节点 |

### 4.2 数据消费图

| 级别 | 问题 |
|---|---|
| P0 | **多画一条边**：`alloc_params.v2.json → R2 估值`。R2 只用 `valuation_reader`（11 域快照），`rel_delta` 是 `k_class` 的输入，与选币无关 |
| P0 | `S5 state.json → R5` 文件名错（应为 `v15_state.json`）且未标"必须云端"（P0-3） |
| P1 | `S4 v15_signal → tech_conf` 画成直接可读，实际要跑一次信号计算（P1-2） |
| P1 | 降级表缺 `carried_over_unverified`（P0-3 引入的新码） |
| P2 | 单位表里 `k_class∈[0.7,1.3]` 与 `V15_CLASS_BOUND_MIN/MAX` 的可配置性没标"可配" |

### 4.3 前端设计图

| 级别 | 问题 |
|---|---|
| P1 | M-POOL-1d 同时出现「剔除 HYPE」和「持仓保护 HYPE」，视觉自相矛盾，应合并为一行「HYPE：原拟剔除，因持仓保留」 |
| P1 | M-POOL-1b 漏斗 `23→7→7→7→9`，输出比输入大，无注解会让人以为算错，需标「R5 为增量并入」 |
| P2 | M-POOL-1a 表格只列 3 行，未标"仅展示前 3，完整 9 个"，易误解为池只有 3 个币 |
| P2 | 免责块已含单位说明 ✅，但未含"池超期仍在使用"这条风险提示 |

---

## 5 · 图 ↔ SPEC 不一致（单列）

| # | 图 | 图上的说法 | SPEC 的说法 | 判定 |
|---|---|---|---|---|
| 1 | data | `alloc_params.v2.json` 参与 R2 | R2 只用 valuation_reader | 图错 |
| 2 | data | `state.json` | `data/v15_state.json` | 图错 + SPEC 错 |
| 3 | data | `v15_signal` 直接供 `tech_conf` | 需跑信号（未写机制） | 两边都缺 |
| 4 | arch | history 与 pool 并列 | history = 旧文件备份 | 图错 |
| 5 | arch + data | R4/R5 之后无上限约束 | SPEC 有 `V15_POOL_MAX_SIZE` 但未定作用对象 | 两边都不完整 |
| 6 | frontend | 剔除/保护 HYPE 并列 | R5 规定持仓不剔除 | 图错 |
| 7 | frontend | 漏斗 9 > 7 | 未说明 R5 增量 | 图缺注释 |
| 8 | 三图一致 | 均按"季度"表述 | SPEC 未定刷新窗口（季度首月？末月？） | 三图 + SPEC 都缺 |

---

## 6 · 进 Plan 的前置（必改清单）

1. 替换 §6 的跨域读取方案（P0-1）——需先决定走 40 域导出 JSON 还是读 `peer_groups.json`
2. `pool` 改为稳定序 + `selected[].rank`（P0-2）
3. 修正 `v15_state.json` 路径 + 增加环境一致性校验（P0-3）
4. 明确上限作用对象、刷新窗口、回滚命令（P1-1/3/4）
5. 把 `tech_conf` 改为近 N 日中位数（P1-2）
6. 授权绑定 git 身份（P1-5）
7. 三图按 §4/§5 修正后重新出图

## 7 · 保留意见

- 我倾向 P0-1 走「40 域导出 `asset_universe.json`」，因为 `peer_groups.json` 是**派生**产物（含 `pending_registration`），口径不确定；用派生文件当输入，等于把漂移风险藏在链路里。
- 若 40 域短期无法交付导出，退路是"14 域读 `peer_groups.json` 但只取已正式归组的组，忽略 `pending_registration`"，并在池文件记 `universe.source=derived`。

---

# 复审（针对 v0.2 + 修订三图）

> 日期：2026-12-21 · 方式：逐条核验原 P0 + 新增缺陷扫描 + 两项现场验证
> **结论：有条件通过。原 3 个 P0 全部消解；新发现 2 项必须修（N1/N2）后才能进 Plan。**

## 8.1 原 P0 消解核验

| 原 P0 | 核验证据 | 判定 |
|---|---|---|
| P0-1 跨域读取不可行 | 40 域已交付 `scripts/export_asset_universe.py` + `config/asset_universe.json`；5 条契约测试全绿；连跑两次除 `generated_at` 外逐字节一致；14 域侧改为只读 JSON | ✅ 消解（残留见 N1） |
| P0-2 池顺序污染 off | SPEC §3 定义 `pool` 为 `crypto.members` **声明序**，名次只进 `selected[].rank`；换池只增删币、不重排既有币的相对先后 | ✅ 消解（残留见 N4/N5） |
| P0-3 持仓源错 / 跨环境串味 | 路径改 `data/v15_state.json`；新增 `environment` 字段与 `env_mismatch` 拒绝；本地 dry-run 标 `carried_over_unverified` | ⚠️ **部分消解**：`v15_state.json` 里**没有任何账户/环境字段**（实测顶层键只有 `positions/total_trades/total_equity/last_poll/...`），校验无依据，见 N3 |

## 8.2 新增缺陷

### N1【必须修】P13 的漂移校验是自证，等于没有校验

v0.2 写「`universe.declared` ≠ `member_counts.crypto` → `universe_drift` 拒绝写入」。但这两个值**都来自同一个 JSON 文件**（`declared` 由导出器写入、`member_counts` 由导出器计算），必然相等。真正的漂移是"JSON 落后于 `asset_classes.py`"，这个比较不出来。

**修法（二选一）**：

- 刷新脚本在读取时，对比 `asset_universe.generated_at` 与 `asset_classes.py` 的 mtime，前者早于后者即 `universe_stale` 并拒绝（不需重新求值，只比时间）
- 或在 40 域侧加 CI/pre-commit 跑 `export_asset_universe.py --check`，把"产物过期"挡在提交前

我倾向**两者都做**：40 域管源头，14 域兜底。

### N2【必须修】R3 的近 20 日中位数没有数据源

实测：`data/shadow/` 目录**不存在**，全仓也没有任何 `tech_conf` 历史落盘。也就是说季度刷新时"近 20 日 tech_conf 中位数"**无从计算**——影子期还没开始，日志没产生。

**修法（三选一）**：

1. 由刷新脚本现算 23 币 × 20 日信号（需 23 次 K 线拉取，OKX 限流风险，单次刷新可能 10 分钟+）
2. 先依赖影子日志：要求"影子期已跑满 ≥20 个交易日"才允许刷新，否则 R3 不施加并记 `tech_unavailable`
3. 阶段化：首季度用方案 2（R3 不施加），影子期跑满后切方案 1

我倾向 **3**，与 SPEC 既有的"降级不施加"口径一致，且不会因为 R3 不可算就把整个刷新卡死。

### N3【必须确认】`environment` 字段没有数据依据

`v15_state.json` 实测顶层键：`positions / total_trades / total_wins / daily_pnl / last_poll / consecutive_losses / last_capital_rebuild / cooldown_until / cooldown_reason / cooldown_triggered_at / last_sync / total_equity`——**没有** `capital_mode`、没有账户标识。

所以 SPEC §3 的 `environment: {capital_mode, account_tag}` 目前无处可取。三个出路：

- 由 `capital_manager.V15_CAPITAL_MODE`（配置）+ 写入时的 `hostname` 组合，记进池文件而非读 state
- 在 `v15_trader` 落 state 时补写 `account_tag`（改核心写盘，需回归）
- 降级为"仅记录 `--dry-run`/`--apply` 时的执行主机名 + 配置 `capital_mode`"，不做强校验

我倾向第一条：刷新脚本自己算环境指纹（`capital_mode` + `socket.gethostname()`），与池文件里已有值比对；不改 trader。

### N4【P1】`members` 顺序变更会再次污染 off 等价性

"稳定序"的前提是"40 域 members 声明序稳定"。若 40 域按市值重排 members（合理操作），14 域 pool 顺序随之改变 → 又回到 P0-2。SPEC 需补一句：**members 顺序变更视为口径变更**，40 域需在变更说明里标注，14 域据此评估是否影响开仓优先级。

### N5【P1】`selected[].rank` 存在双真相风险

`rank` 仅审计，但没写明"禁止消费"。建议照 A22 的写法加一条硬约束：`rank` 不得进入 `coin_ranker` / `_iterate_coins` 的任何排序路径，加测试断言（类似 T4.3 的签名检查）。

### N6【P2】数据图仍有一处与实现不符

`S4["14 v15_signal → 近 20 日 tech_conf 中位数"]` 画成可直接读取，与 N2 同源。等 N2 定方案后再决定是改成"现算"还是"读影子日志"。

## 8.3 三图一致性复核

原 8 条「图 ↔ SPEC 不一致」已修 7 条：

| # | 原问题 | 状态 |
|---|---|---|
| 1 | 数据图多画 `alloc_params → R2` | ✅ 已删边并加注 |
| 2 | `state.json` 文件名 | ✅ 改 `v15_state.json` |
| 3 | `v15_signal` 直接供 `tech_conf` | ⚠️ 仍缺机制说明（N2/N6） |
| 4 | history 与 pool 并列 | ✅ 标 `archive` |
| 5 | R4/R5 后无上限约束 | ✅ `selected ≤20`、`pool = 并集` |
| 6 | 前端图剔除/保护矛盾 | ✅ 合并为一行 |
| 7 | 漏斗输出 > 输入 | ✅ 加增量注释 |
| 8 | 刷新窗口未定 | ✅ 定为季度首月 |

## 8.4 进 Plan 的前置（3 条，全部可当天解决）

1. **N1**：加 `universe_stale`（比 `generated_at` 与 `asset_classes.py` mtime）+ 40 域 CI 跑 `--check`
2. **N2**：R3 定阶段化方案（首季度不施加，影子满 20 交易日后切现算）
3. **N3**：`environment` 改为脚本侧指纹（`capital_mode` + `hostname`），不依赖 state 字段

N4/N5 可在 Plan 里一并处理，N6 随 N2 定案。


---

## 9 · v0.5 复审（美股代币观察池）

> 输入：SPEC v0.5 §0（A25–A28）、§3 `watchlist`/`quota`、§4 美股支线；三图已同步（arch S1/S3、data S6/U5/U6、frontend M-POOL-1e）

### 9.1 逐图意见

| 图 | 级别 | 意见 | 处置 |
|---|---|---|---|
| 架构链路图 | P0 | `watchlist` 若无明确"禁止进入下单"标注，易被后续开发者当交易池消费 | 已在 S1/S3 与 §4 红线处双标注，并在 `token_pool_loader` 侧加接线测试 |
| 架构链路图 | P1 | 美股技术分来自 v15-api，而 v15-api 又读 watchlist → 存在首轮"鸡生蛋" | 用 `?symbols=` 显式传候选集打破环（不依赖池内容），已验证 |
| 数据消费图 | P1 | `us_stock` 若误入 R2 会被 `tier=None` 全剔 | 明确 R2-stock 不施加 + `val_uncovered`，并加 A26 断言 |
| 数据消费图 | P2 | `quota` 与 `pool_max_size` 两个上限易冲突 | 写入侧钳制 `crypto+stock ≤ pool_max_size`（crypto 优先），已实现 |
| 前端设计图 | P2 | 徽标缺省时不应渲染空格子 | 仅当 `asset_class` 存在才渲染，已加用例 |

### 9.2 图 ↔ SPEC 一致性

| # | 一致性 | 说明 |
|---|---|---|
| 1 | ✅ | 三图均以 `pool=加密 / watchlist=美股` 双产物表达，与 §3 契约一致 |
| 2 | ✅ | 漏斗图新增 R2-stock/R4-stock 两节点，与 §4 支线顺序一致（R1→R2(stock 不施加)→R4-stock） |
| 3 | ✅ | 前端图 M-POOL-1e 的"5 只 / tech_conf 降序 / 不进下单"与 A27/A28 一致 |

### 9.3 结论

**有条件通过**：条件 = ①A27 交集为空由测试守住；②`tech_api` 不可用必须 fail-open（已实现 `tech_api_unavailable`）；
③美股进入下单需另开 SPEC（已写进 §10 第 5 条）。
