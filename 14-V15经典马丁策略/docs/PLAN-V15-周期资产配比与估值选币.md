# PLAN：V15 周期资产配比 + 估值选币（Tab2 四块 Top5）

> 状态：待执行
> 日期：2026-12-21
> 上游依据（缺一不可）：
> - SPEC：[SPEC-V15-周期资产配比与估值选币.md](./SPEC-V15-周期资产配比与估值选币.md)（v0.3）
> - **BDSM 契约**：[bdsm_snapshot_consumer_contract.v1.json](../../11-易经推理系统/config/bdsm_snapshot_consumer_contract.v1.json)（v1.0.0-draft）
> - **估值契约**：[valuation_ranking_view_contract.v1.json](../../11-易经推理系统/config/valuation_ranking_view_contract.v1.json)（v1.0.0-draft）
> - **周期契约**：[cycle_forecast_consumer_contract.v1.json](../../62-周期理论研究/config/cycle_forecast_consumer_contract.v1.json)（v1.0.0）
> - 三图：[arch](./DESIGN-V15-周期估值选币-arch.md) / [data](./DESIGN-V15-周期估值选币-data.md) / [frontend](./DESIGN-V15-周期估值选币-frontend.html)（v0.3）
> - 评审：[REVIEW-V15-周期估值选币-三图.md](./REVIEW-V15-周期估值选币-三图.md)（11 项必改已全部落地）
>
> **硬约束（不可违背）**
> 1. **不接止损**：不加 OCO、不做波动率 SL；周期系数只影响新开仓，不收缩已持仓（SPEC §5.5.1）
> 2. **云端唯一下单**：`43.160.201.117` 是唯一生产写入口，本地只跑回测与影子
> 3. **三段式同步**：本地 → GitHub → 云端，禁 rsync/scp 直传代码
> 4. **不越界**：V15 不 import 11/40 域 Python 模块（B-001），不新增 `sys.path.insert`（B-003），不写上游产物
> 5. **mode=off 字节等价**：默认关闭时行为与接入前完全一致

---

## 一 · 文件改动清单

### 新增（14 域）

| 文件 | 职责 | 预估行数 |
|---|---|---|
| `lib/allocation_reader.py` | 读 `allocation_plan.json` → `k_class` + 摘要 + `degraded` | ~120 |
| `lib/valuation_reader.py` | 读 BDSM 快照 → `{coin: (tier, V)}` + `as_of` + `degraded` | ~180 |
| `lib/coin_ranker.py` | 纯函数：分级分组排序、`k_coin`、`k_global` | ~90 |
| `tests/test_allocation_reader.py` | 单测 | ~150 |
| `tests/test_valuation_reader.py` | 单测（含 L0.5 歧义） | ~220 |
| `tests/test_coin_ranker.py` | 单测（分组排序四断言） | ~160 |

### 新增（3.1 前端）

| 文件 | 职责 |
|---|---|
| `src/app/api/trading-ranking/cycle-valuation/route.ts` | BFF，FAIL-OPEN 503 |
| `scripts/v15_cycle_valuation.py` | 只读两 JSON，输出 §6.1 契约 |
| `src/app/dashboard/ranking/CycleValuationPanel.tsx` | Tab2 四块 Top5 |
| `src/app/api/trading-ranking/cycle-valuation/__tests__/route.test.ts` | 白名单/降级测试 |

### 修改

| 文件 | 改动 | 风险 |
|---|---|---|
| `core/v15_trader.py` | I4 遍历顺序 + I6 传 `budget_multiplier` | 中（主循环） |
| `lib/capital_manager.py` | I5 新增可选入参 `budget_multiplier=1.0` | 低（默认值不变） |
| `core/v15_trader.py` 影子日志 | I13 加 `tech_conf` / `tech_tier` | 低 |
| `config/.env.v15` | I7 新增 10 个键，`V15_SELECT_MODE=off` | 低 |
| `src/app/dashboard/ranking/page.tsx` | I10 双 Tab + 保留既有 query | 中（一键入场） |
| `core/v15_backtest.py` | 新增 `select_mode` 参数（S0–S3 对照） | 低 |

### 外部工单（不属于本 PLAN 工期）

| 域 | 内容 | 未完成的影响 |
|---|---|---|
| 11 域 | 快照顶层新增 `market_cap_percentile`（SPEC §13.4） | L0.5 整级不可用，P3 区块空态；**不阻塞 T1–T6** |

---

## 二 · 任务分解

### T0 · 依赖状态核对（只读，0.5 天）

| 步骤 | 动作 | 出口 |
|---|---|---|
| T0.1 | 云端复核 SPEC §13.1 断点表（本地快照是 `dbsync` 只读副本） | 云端版断点表，与本地一致或说明差异 |
| T0.2 | 记录 11 域 `market_cap_percentile` 工单状态 | 已交付 / 未开始 |
| T0.3 | 核 `/api/cycle/theory` 是否有 `nesting_view` | 有 / 无（无则 P1 区块走空态） |
| T0.4 | 确认 `V15_COINS` 现值与云端是否一致 | 一致 / 记录差异 |

**不做**：不修数据、不改配置。此任务只产出事实。

#### T0 执行记录（2026-12-21）

| 项 | 结论 | 证据 |
|---|---|---|
| **T0.1 云端复核** | 🔴 **阻塞** | `ssh -o BatchMode=yes -i ~/.ssh/dreambuddy_remote luke@43.160.201.117` → `Permission denied (publickey,keyboard-interactive)`，腾讯云强制微信扫码二次登录。**云端断点表与 `V15_COINS` 均未核实** |
| **T0.2 11 域工单** | ⬜ **未开始** | 11 域 `*.py` 全仓 `grep market_cap_percentile` 零命中；快照顶层键为 `[snapshot_date, generated_at, version, neutral_fallback_reason, coins, sector_valuation_summary, valuation_inputs, valuation_health]`，无该键 |
| **T0.3 四周期** | 🟢 **部分可用（推翻原判断）** | `theory_cycle.json` 无 `nesting_view`，但 `cycles` 四层齐备；`/api/cycle/theory` 已透出 **3 层**：`kuznets=contraction` / `juglar=contraction` / `kitchin=active_restock`（`direction` 全 `null`） |
| **T0.4 币池** | 🟡 **本地已确认，云端未核** | `config/.env.common:55` = `BTC,ETH,SOL,UNI,LINK,ZEC,HYPE`（7 币）；`.env.local` 无覆盖 |

**T0 带来的三处方案修正**

1. **P1 区块不必等 `nesting_view`**。原计划"等 62 域重跑 `p1b_theory_cycle.py`"不再必要——现有 `data.cycles` 已能给 3 层真实相位。T6.4 的实现改为：调 `/api/cycle/theory` → 读 `data.cycles.{kuznets,juglar,kitchin}`。
2. **康波（第 4 层）需 62 域加一行**。`route.ts:90-94` 的 `cycles` 对象只 pick 了 3 层，未含 `kondratieff`。raw 里有值（`phase=depression`, `2019–2030`, `disputed=true`, `gate=background_only`）。要让 P1 展示完整四层，需在 62 域 `route.ts` 补 `kondratieff: pickLayer(cycles.kondratieff)` —— **属跨域改动，需 62 域 owner 同意**；未改前 P1 显示 3 层 + 一行"康波：背景标签，未透出"。
3. **P1 展示字段变更**。`cycles` 里没有 `phase_deg` / `phase_half`（那是 `nesting_view.layers` 才有的）。可用字段为 `phase` / `last_confirmed_phase` / `last_confirmed_turning_point` / `gate` / `method`。SPEC §6.1 已同步。

**T0 遗留（需用户决定）**

- **T0.1 云端核对**：需要你用微信扫码授权一次（或提供可用的公钥/跳板）。在此之前，所有"云端是否一致"的结论都只是本地副本的推断。
- **康波是否值得为它改 62 域**：改一行 pick 的收益是"P1 从 3 层变 4 层"，代价是跨域改动 + 62 域三图门禁。我倾向**先不改**，P1 展示 3 层并在康波位置标注来源为背景标签。


---

### T1 · reader 与 ranker（P0b，TDD，2 天）

**TDD 顺序：先 RED 后 GREEN，每个模块独立提交。**

#### T1.1 `lib/coin_ranker.py`（先做，纯函数最易测）

RED 测试清单：

| # | 断言 | 对应 AC |
|---|---|---|
| 1 | 重复调用 10 次 `rank_coins` 结果逐元素相等 | A2① |
| 2 | `tier=L1` 的币 V=0.10，`tier=L0.5` 的币 V=0.94 → L1 币排前 | A2② |
| 3 | 同组内 V 严格降序 | A2③ |
| 4 | `tier=None` 组保持输入顺序 | A2④ |
| 5 | `k_coin = clamp(1+0.2V, 0.8, 1.2)` 边界：V=±1 → 1.2/0.8 | A3 |
| 6 | `k_global`：`mean_V=-0.31` → 0.7；`=-0.29` → 1.0；有值币仅 2 个 → 1.0 且记 `insufficient_for_mean` | §5.6 |

GREEN：按 SPEC §5.3 三级排序键 + §5.6 公式实现。

**关键约束**：函数签名不接受 `tech_conf`，从类型上杜绝技术分回流（A22）。

#### T1.2 `lib/allocation_reader.py`

RED 测试清单：

| # | 场景 | 期望 |
|---|---|---|
| 1 | 文件不存在 | `k_class=1.0`，`degraded=["alloc_missing"]` |
| 2 | JSON 损坏 | `k_class=1.0`，`alloc_bad_json` |
| 3 | `schema != allocation_plan.v1` | `k_class=1.0`，`alloc_schema_mismatch` |
| 4 | `generated_at` 距今 101 天 | `k_class=1.0`，`alloc_stale` |
| 5 | `band.status=inside_band`（含 `rel_delta=-0.0853`） | `k_class=1.0`，**不施加** |
| 6 | `band.hit=["CRYPTO"]` 且 `rel_delta=0.2167` | `k_class=1.2167` |
| 7 | `rel_delta=0.9` | 夹紧到 `1.3` |
| 8 | `direction` 字段存在 | 读取但**返回值不含**（禁止消费） |
| 9 | 只读打开校验 | mock `open` 断言 mode 无 `w`/`a`（A7） |

#### T1.3 `lib/valuation_reader.py`（最复杂）

RED 测试清单：

| # | 场景 | 期望 |
|---|---|---|
| 1 | 快照目录不存在 | `V` 全 None，`val_no_snapshot` |
| 2 | 取最新日期文件，忽略更早 | 只读最新 |
| 3 | `valuation_v2.status=disabled` | L1 全 None，`val_all_disabled` |
| 4 | `composite.composite_allowed=false` | L1 跳过 |
| 5 | `market_cap_percentile` 键不存在 | L0.5 跳过，`key_missing` |
| 6 | `schema != market_cap_percentile.v1` | L0.5 跳过，`schema_mismatch` |
| 7 | `percentile=null` | `V=None`，`reason=no_series` |
| 8 | `percentile=50.0` 且 `samples=30` | `V=None`，`neutral_ambiguous` |
| 9 | `percentile=50.0` 且 `samples=365, window_days=365` | `V=0.0`（真中位，允许） |
| 10 | `samples=179` | `V=None`，`insufficient_window` |
| 11 | `percentile=9.475` | `V=0.8105`（`(50-9.475)/50`） |
| 12 | 每币 `tier` 只命中一级 | L1 优先于 L0.5 |
| 13 | 快照超 3 天 | 全 None，`val_stale` |
| 14 | 禁止回落直读 DAL | `git diff` 无 `sqlite3`/`mm_metrics` 引用（A18） |

GREEN 后跑 `pytest tests/test_valuation_reader.py -v`，全绿才算 T1 完成。

**门禁**：A1/A2/A3/A6/A7/A8/A18 全部有对应断言。

---

### T2 · 接线（P0b，1 天）

| 步骤 | 改动 | 验证 |
|---|---|---|
| T2.1 | `capital_manager.calculate_per_coin_allocation` 加 `budget_multiplier=1.0` | 老单测全绿（默认值不变） |
| T2.2 | `v15_trader` 开仓分支传 `k_class × k_coin × k_global` | 单测断言乘法顺序 |
| T2.3 | `for coin in COINS` → `_iterate_coins()` | `mode=off` 时返回原列表（顺序断言） |
| T2.4 | `mode=off` 等价性回归 | 同输入下 `per_coin_budget` 与改造前差 = 0（A10） |
| T2.5 | **加仓路径不受影响** | 断言 `execute_addon` 相关 diff 为空（A4） |

**关键**：T2.4 用改造前的 `git show HEAD:core/v15_trader.py` 对照，不靠"看起来一样"。

---

### T3 · 影子期（P1b，4 周，与 T4–T6 并行）

| 项 | 内容 |
|---|---|
| 上线 | 云端 `V15_SELECT_MODE=shadow`，`V15_CYCLE_ALLOC_ENABLED=true`，`V15_VALUATION_RANK_ENABLED=true` |
| 观察 | 每日核对 `select_*.jsonl`：`tier`/`tier_groups` 非空、`ranked` 稳定 |
| 门禁（SPEC §2.3 L-A） | ①完整率 ≥99% ②`degraded` 率 ≤30% ③重跑 10 次一致 ④`tier` 100% 非空 ⑤至少一组快照下顺序 ≠ 原序 |
| 出口 | 五项全过才允许进 T9（`mode=on`） |

**注意**：当期上游估值全空，第 ⑤ 项需在 11 域工单交付后才可能满足；未交付时 T3 只过 ①–④，**不得**转 `on`。

---

### T4 · 技术指标字段（P0c，0.5 天）

| 步骤 | 改动 |
|---|---|
| T4.1 | 影子日志 `coins[]` 每项加 `tech_conf`（60–80）、`tech_tier`（Tier1-16） |
| T4.2 | 断言：加字段后 `ranked` 与不加时逐元素相等（A22） |
| T4.3 | 断言：`coin_ranker` 入参不含 `tech_conf`（类型层面） |

---

### T5 · 前端 BFF（P1，1 天）

| 步骤 | 文件 | 验证 |
|---|---|---|
| T5.1 | `3.1-FRONTEND/scripts/v15_cycle_valuation.py` | 跑通输出 §6.1 的 P2/P3；两上游缺失时输出 `degraded` 而非抛错 |
| T5.2 | `route.ts` | `execFile` 超时 10s；失败返回 503 + `degraded:true`（A17） |
| T5.3 | 白名单测试 | 响应只含 §6.1 字段；`direction` 不出现（P1 由前端另一个 API 提供，本 BFF 不含四周期） |
| T5.4 | 零重算校验 | 脚本内无排序/归一逻辑（P2 排序在后端 V15 侧，前端只透传） |

**边界**：本 BFF **不读** `theory_cycle.json`（A21）；四周期由 `/api/cycle/theory` 提供。

---

### T6 · 前端 Tab2（P1，1.5 天）

| 步骤 | 内容 | 验证 |
|---|---|---|
| T6.1 | `page.tsx` 引入 Tab 容器，Tab1 原内容搬入 | Tab 数 = 2，导航项不变（A12） |
| T6.2 | `router.replace` **保留 `symbol`/`entry`** | 带 `?symbol=BTC&entry=100` 切 Tab 后参数仍在（P1-1） |
| T6.3 | `CycleValuationPanel` 四块 P1–P4 | 顺序固定、P2/P3/P4 ≤5 行（A20） |
| T6.4 | P1 调 `/api/cycle/theory` | 网络面板可见该请求；无 `theory_cycle.json` 直读（A21） |
| T6.5 | 四块独立空态 | 上游缺失时区块仍渲染 + 原因码（A23） |
| T6.6 | P2 常驻文案 | DOM 含「参考配额，仅影响新开仓，不收缩已持仓」 |
| T6.7 | P4 标注"只展示" | 页面含该文案 |
| T6.8 | 前端零重算 | 无排序/归一函数（A19） |

**E2E**：`agent-browser` 打开 `/dashboard/ranking?tab=cycle-valuation`，截图三张（正常 / 部分空 / 全空）。

---

### T7 · PIT 前置门禁（P2 前置，1 天）

| 步骤 | 内容 | 出口 |
|---|---|---|
| T7.1 | 用 `mm_metrics` 历史逐日 `market_cap` 重算任意时点分位 | 脚本可复现 |
| T7.2 | 抽 5 个历史日，与当日真实快照分位比对 | 差 ≤5pp |
| T7.3 | 判定 | **通过** → 进 T8；**不通过** → P2 降级为前向影子，删除 S1/S2/S3 对比声明，T8 取消 |

**禁止**：用当前快照回填历史（前视偏差）。

---

### T8 · 回测对照（P2，1.5 天，依赖 T7 通过）

| 组 | 配置 |
|---|---|
| S0 | `mode=off`（基线） |
| S1 | `mode=on` + 类别 + 排序 |
| S2 | `mode=on` + 仅排序 |
| S3 | `mode=on` + 仅类别 |

- 冻结：`V15_COINS`、`MAX_CONCURRENT_POSITIONS`、加仓/TP、数据窗口
- 输出：`data/backtest_select_{S0..S3}.json` + 对比表
- 门禁：A11（同 `run_hash` 可复现）；指标按 SPEC §2.3 **L-B**（明确标注"样本不足仅参考，不作启用依据"）

---

### T9 · `mode=on`（P3，需 T3 全过 + T8 有结论）

| 前置 | 说明 |
|---|---|
| T3 五项全过 | 含第 ⑤ 项（顺序 ≠ 原序），需要上游估值有值 |
| T8 结论 | 若 T7 未通过，本条降级为"仅运行性验证"，不做收益承诺 |
| 灰度 | 先 `V15_VALUATION_RANK_ENABLED=true`（仅排序），观察 2 周再加类别 |

---

### T10 · 补齐大类资产（P4，不在本 PLAN）

需要新开 SPEC：GOLD→XAUT、US_EQ→代币化 ETF 等。本 PLAN 只交付"接口就绪、系数恒等 1.0"的状态。

---

## 三 · 依赖关系

```
T0 ──┬── T1 ── T2 ──┬── T3（4 周影子）──────┐
     │              ├── T4 ── T6.7/T6.8     │
     │              └── T5 ── T6 ───────────┤
     │                                      ├── T9
     └── 11 域工单（外部）─── 影响 T3⑤ / P3 区块
                                   │
                          T7 ── T8 ┘（T7 不过则 T8 取消）
```

- T1→T2 串行（T2 依赖 reader 接口）
- T3 可与 T4/T5/T6/T7 并行
- T4 必须在 T6.7/T6.8 之前（P4 区块要字段）
- T9 严格最后

---

## 四 · 验收门禁汇总

| AC | 判据 | 由哪个任务保证 |
|---|---|---|
| A1 | 三 reader 字段白名单，不读 `direction` | T1 |
| A2 | 分级分组四项排序断言 | T1.1 |
| A3 | `k_coin` 边界 0.8/1.2 | T1.1 |
| A4 | 加仓路径 diff 为空 | T2.5 |
| A5 | 持仓上限/最小保证金仍生效 | T2 |
| A6 | 9 条降级路径各有单测 | T1 |
| A7 | 上游只读（mode 无 w/a） | T1.2 #9 |
| A8 | 无 `sys.path.insert` | T1（CI 护栏） |
| A9 | `mode=off` 字节等价 | T2.4 |
| A10 | `mode=shadow` 只写日志 | T3 |
| A11 | 回测可复现（同 run_hash） | T8 |
| A12 | Tab 数 2、导航不变、Tab1 四项等价 | T6.1 |
| A17 | BFF 缺失返回 503 + degraded | T5.2 |
| A18 | 无 19-DAL/11 域 import | T1.3 #14 |
| A19 | 前端零重算 | T6.8 |
| A20 | 四块顺序 + 行数上限 | T6.3 |
| A21 | P1 复用既有 API，不直读产物 | T6.4 |
| A22 | `tech_conf` 不回流排序 | T4.2/T4.3 |
| A23 | 缺失区块仍渲染 | T6.5 |
| L-A | 影子期五项 | T3 |

---

## 五 · 风险与回滚

| 风险 | 缓解 | 回滚 |
|---|---|---|
| 接线改动主循环导致开仓异常 | `mode=off` 字节等价回归（T2.4）；先 shadow 4 周 | `git revert` 单个 commit；`V15_SELECT_MODE=off` 立即失效 |
| `router.replace` 丢 `entry` 打断一键入场 | T6.2 单测覆盖带参切换 | revert T6 单 commit |
| 11 域工单长期未交付 | L0.5 整级不可用属预期；P3 区块空态不阻塞其他 | 无需回滚 |
| 回测 PIT 不可重建 | T7 门禁硬拦，P2 降级为前向影子 | 取消 T8，不出收益结论 |
| 前端 Tab 改动影响原页 | Tab1 四项等价（A12）+ 截图比对 | revert T6 |
| 全局高估收缩误触发 | 有值币 <3 不触发；`V15_OVERALL_EXPENSIVE_GUARD` 可关 | 关开关即恢复 |

**提交策略**：每个 T 任务一个 commit，conventional message；T1 的三个模块分开提交。推送走 `本地 → GitHub → 云端 pull --ff-only`。

---

## 六 · 明确不做

- 不接止损 / 不做波动率 SL（SPEC §1.2）
- 不做存量减仓（§5.5.1）
- 不新增一级导航项
- 不改 Tab1 内容
- 不改 11/62 域代码（11 域工单是外部）
- 不改 `ENABLE_VALUATION_V2`
- 不改信号 16 指标、加仓金字塔、TP 逻辑
- 不让 `tech_conf` 参与决策
