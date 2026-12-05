# SPEC — 29 PM 多场加权市场共识（v0.1）

> **状态**：v0.1 设计稿，待评审；只读、shadow、不 live、不接 M1。
> **日期**：2026-12-05
> **范围**：29-事件驱动策略系统；19/18 只读
> **关联**：
> - `SPEC-29-PM接入事件风控-v0.1.md`（消费方：PM 冲突否决）
> - `SPEC-29-PM准确性与预期差-N4-v0.1.md`（单市场 `p_pm`、`p_cons`）
> - `scripts/pm_n2_cross_venue.py`（现有跨场分歧）

---

## 0. 一句话结论

分析师共识数据太稀疏，因此把**多个预测市场对同一命题的价格加权**，作为"市场潜在共识" `p_mkt`：

```
p_mkt = Σ w_i · p_i     （i = 同命题的各个市场/场次）
```

规模（成交量/持仓量）越大权重越高，但用 `sqrt(size)` 压缩、单场权重封顶，避免"一家独大"；同时输出**有效市场数 `N_eff`** 与**加权分歧 `disp`**，用于判断这个共识有多可信。**单市场不叫共识**；`N_eff < 2` 时只作参考，不进入冲突否决。

---

## 1. 背景与现有证据

### 1.1 为什么不用分析师共识做主体

| 事实 | 数字 | 含义 |
|---|---|---|
| N4 云端有效 `p_cons` | 36 / 105 | 覆盖率约 1/3 |
| 其中 NFP | 34 | 结构高度倾斜 |
| 未构造原因 | `missing_forecast` 32、`missing_sigma` 15、`consensus_unavailable` 8 | 分析师共识本身供给不足 |
| Fed | 0 有效 | 只有 bps 档，FedWatch 无对应粒度 |

分析师共识继续保留为**可选第二意见**，但不再作为"市场共识"的主定义。

### 1.2 现有跨场证据（N2）

| 项 | 数值 | 结论 |
|---|---|---|
| 场次数 | 2（Polymarket × Kalshi） | 覆盖不足 |
| 日样本 | 41 | 样本不足 |
| `pm_cross_venue_disp` 与未来波动 IC | **+0.7632** | 方向符合"分歧=不确定性"，但 `insufficient_coverage`，不可下结论 |

这支持"多场分歧可作为风险信号"的假设，但**不支持**现在直接用来交易。

### 1.3 权重字段现状

| 场次 | 可用规模字段 | 现状 |
|---|---|---|
| Kalshi | `volume_fp`、`volume_24h_fp`、`open_interest_fp`、`notional_value_dollars` | 缓存已有 |
| Polymarket | gamma `volume`、`liquidity`、`openInterest` | **只有当前累计，无历史逐时点**（closed 市场仅回 `volume`）；已加 `pm_n6_poly_size_snapshot.py` 按 `as_of` 留快照，历史事件仍降级等权 |
| 云端 `pm_proposition_link` | 无规模字段 | 需 join 市场快照或补列 |

**PIT 硬约束**：权重必须用**事件时点**的规模快照；不能用"今天看到的总成交量"回填历史（前视）。无历史快照时降级为等权，并标 `degraded=size_missing`。

### 1.4 共识类型与时间口径（本 SPEC 只讨论"预期共识"）

市场共识有两种，本 SPEC **只做前者**：

| 类型 | 定义 | 处理 |
|---|---|---|
| **预期共识（ex-ante）** | 时间表已定、结果**尚未公布**，价格只含事前信息 | **唯一主对象** |
| 事后共识（ex-post） | 公布后价格已反映 actual / 路径 | 禁止进入 `p_mkt` |
| 结算价 | 已 resolved / closed，或 `p∈{0,1}` | 禁止进入 `p_mkt` |

快照窗口（**预注册，禁止按结果挑**）：

| 窗口 | 定义 | 用途 |
|---|---|---|
| **E1 主口径** | `snapshot = T − 24h`，取每个市场 `t ≤ snapshot` 的最后一条报价 | 主判据 |
| E1' 敏感性 | `snapshot = T − 1h`，同上 | 稳健性，不改主结论 |
| E0 远期 | `snapshot > T − 7d` | 不入主口径（信息过旧） |
| E3 事后 | 任何 `t ≥ T` | 禁止 |
| E4 结算 | `closed/resolved` 或 `p∈{0,1}` | 禁止 |

硬规则：

- `T` = 官方公布时间；**未排期事件（unscheduled）不在本 SPEC 范围**；
- 每个市场取 `t ≤ snapshot` 的最后一条报价，且该报价距 snapshot ≤ 24h，否则标 `stale` 并剔除；
- `close_time ≤ snapshot` 的市场剔除（已停止交易）；
- 同一命题的所有场次必须用**同一个 snapshot**，禁止一场用 T−24h、另一场用 T−1h 拼凑。

---

## 2. 定义

### 2.1 命题对齐

同一 `(entity, action, threshold, value_hi, period)` 视为同一命题；跨场问题文本只作辅助校验，不因文案不同而合并。

### 2.2 加权共识

```
size_i   = 事件时点可得规模（优先级：24h volume > open interest > 总 volume > liquidity）
w_i      = sqrt(size_i) / Σ_j sqrt(size_j)
w_i      = min(w_i, CAP)          # 单场封顶，默认 0.7（2 场时允许 70/30；0.5 会强制等权）
w_i      = 归一化后再次归一化
p_mkt    = Σ_i w_i · p_i
N_eff    = 1 / Σ_i w_i²           # 有效市场数
disp     = sqrt(Σ_i w_i · (p_i − p_mkt)²)   # 加权分歧
```

- `p_i` 必须是事件前、未过期、`p∉{0,1}` 的隐含 YES 概率；
- `size` 缺失 → `w_i = 1/n`（等权），并标 `degraded=size_missing`；
- 只有一个市场 → `p_mkt = p_1`、`N_eff = 1`、`disp = None`，**不构成共识**，只作参考。

### 2.3 权重方案（预注册，禁止事后挑）

| 方案 | 权重 | 说明 |
|---|---|---|
| W0 等权 | `1/n` | 基线；无规模数据时默认 |
| W1 线性 | `size / Σsize` | 规模直接加权 |
| W2 平方根 | `sqrt(size) / Σsqrt(size)` | **默认**；抑制单场垄断 |
| W3 封顶 | W2 + 单场 ≤0.7 | 默认同时启用；`cap·n < 1` 时报错 |

比较口径：同一批命题、同一 PIT 样本、样本外（expanding）Brier/KL；只有 W2/W3 显著优于 W0 才保留加权，否则退回等权。禁止全样本调权重。

### 2.4 可信度

```
confidence = high      if N_eff >= 2 and disp <= 0.05
           = medium    if N_eff >= 2 and 0.05 < disp <= 0.15
           = low       if N_eff >= 2 and disp > 0.15
           = reference if N_eff < 2
```

`low` 表示"市场自己都没共识"，应触发**收紧**而不是定向。

---

## 3. 消费口径（与 PM 接入 Spec 的衔接）

| 场景 | 行为 |
|---|---|
| `N_eff ≥ 2`，`dir_sys` 明确且与 `dir_mkt` 相反，`|p_mkt − p_sys| ≥ 0.10` | PM overlay `block`（只禁开） |
| 同上，`0.05 ≤ gap < 0.10` | `tighten` |
| `dir_sys` 不明确（neutral/缺共识） | **不做方向冲突**；`disp > 0.15` 时 `tighten`（市场自身分歧=风险） |
| `N_eff < 2` | 只写 `components.pm_overlay` 参考，`none` |
| `size_missing` 且 N_eff≥2 | 允许用等权共识，但标 degraded；不因此放宽门禁 |

`dir_sys` 取现有 `MacroView.direction`（由分析师共识 + FedWatch 得出），**不由 PM 生成**。

---

## 4. 门禁

| 编号 | 条件 | 未过标记 |
|---|---|---|
| **G-PMI-1** | `N_eff≥2` 的有效命题 `n≥100` | `insufficient_multi_venue` |
| **G-PMI-2** | 加权 `p_mkt` 的样本外 Brier ≤ 最佳单场，且 ≤ 等权基线 | `weighting_no_gain` |
| **G-PMI-3** | `disp` 对未来波动/`|surprise|` 有稳定正 IC（≥3/4 窗同号，BH 显著） | `dispersion_not_predictive` |
| **G-PMI-4** | PIT 规模快照可追溯；缺规模明确标 degraded；无前视 | `pit_violation` |

全过才允许把 `p_mkt` 作为 overlay 主共识；任一未过 → `pm_consensus_index_shadow_only`。

---

## 5. 实现计划

| 步骤 | 文件 | 内容 |
|---|---|---|
| P0 | `event_driven/pm_consensus_index.py`（新增） | `weighted_consensus(prices, sizes, ...)` 纯函数：W0–W3、`N_eff`、`disp`、degraded |
| P1 | `scripts/pm_n2_cross_venue.py` 或新 `pm_n6_consensus_index.py` | 同命题多场聚合 + 权重方案对照 + 门禁 |
| P2 | `scripts/pm_n6_poly_size_snapshot.py`（新增）+ `DETAIL_FIELDS` 扩字段 | 按 `as_of` 落规模快照序列；P1 仅接受 `as_of_ts ≤ snapshot`，历史事件仍等权 |
| P3 | `tests/test_pm_consensus_index.py` | 等权/加权/封顶/单场/缺规模/`p=0/1`/PIT 拒绝 |
| P4 | 接入 `pm_overlay` | `p_mkt` 替代单场 `p_pm`；`disp` 触发 tighten；`N_eff<2` 只参考 |
| P5 | 云端只读实跑 | 只读；产物落 `ml_data/experiments/`；未过门禁写负向决策 |

### 5.1 P1 本地只读结果（2026-12-05）

脚本 `scripts/pm_n6_consensus_index.py`，产物 `ml_data/experiments/pm_n6_consensus_index_local.json`。

| 项 | 数值 |
|---|---|
| 同命题双场（Poly × Kalshi） | 2（CPI core MoM >0.6%，2026-09 / 2026-10） |
| 有效多场共识 `N_eff ≥ 2` | 2 |
| 有结算结果 | 2（两例均 NO） |
| 规模 | Polymarket 缓存无规模 → 等权 + `size_missing`；Kalshi 用事件时点 OI（PIT） |
| W0/W3 样本外 Brier | 样本不足（warmup=5，n=2），不可判定 |

门禁：G-PMI-1/2/3 未过（`insufficient_multi_venue` / `insufficient_sample`），G-PMI-4 过（无前视）。
裁决 `pm_consensus_index_shadow_only`。这是**负向决策**：本地样本不足以支持把 `p_mkt` 升为主共识；
PM 仍只读、shadow，不生成方向、不定仓、不接 M1。

### 5.2 P2 结果（2026-12-05）

- `pm_n6_poly_size_snapshot.py` 采集 2 个匹配市场的 gamma 当前累计 `volume`：2671.4 / 2635.35，`as_of=2026-12-05`。
- gamma **不提供历史逐时点规模**，且本地 N0 缓存 0 个未到期 Polymarket 市场，无法在本地前瞻累积。
- P1 按 PIT 拒绝晚于事件快照的规模（`size_snapshot_after_event`），2 例仍 `size_missing` + 等权；门禁结论不变。
- 结论：历史 `p_mkt` 加权不可验证；W1–W3 只能等未来事件在事件前留快照后再验。

### 5.3 P2b 落地：未到期市场刷新 + 经济日历过滤（2026-12-05）

新增 `scripts/pm_n6_market_refresh.py`（9 例单测）与编排 `scripts/pm_n6_daily_collect.sh`：

- 只扫 gamma 宏观标签（`100328` economy、`102000` macro-indicators）的 `closed=false` 市场，分页上限 30×100/标签；实测 21 页、1976 个市场、0 页失败。
- 用 `pm_proposition.extract_market_proposition` 抽命题得 55 个；再用 19 DAL `mm_events` 的**未来**日程过滤，命中 42 个（全部 `period` 对齐，无窗口兜底）。
- 对齐口径：日历 `release_at` 是公布日，命题 `period` 是数据月；一律取标题里的数据月份（如 "CPI for November 2026" → 2026-11），FOMC 取会议月。`u3` 无对应日历类型，宁缺勿造（跳过 3 个）。
- 命中分布：11 月 CPI（12-10 公布）27 个、12 月 FOMC（12-09）5 个、12 月 NFP（2027-01-08）5 个、2027-01 FOMC（01-27）5 个；10 个 `period_mismatch` 未入。
- 过滤结果可直接作为 `pm_n6_consensus_index.py --poly-cache`；`--offline` 复用 raw 缓存可复现同样 42 个。
- 规模快照：对 42 个 uid 采集 gamma 当前累计，42/42 成功、0 错误，`as_of=2026-12-05`；这些快照只服务 `as_of` 之后的 `T−24h` 快照（PIT），**不为历史事件补权重**。
- 定时入口：`scripts/pm_n6_daily_collect.sh [ahead_days] [max_markets]`（或 `PM_N6_OFFLINE=1`）；不接 run.py、不 live。
- 结论：前瞻链路已打通并可每日累积；需在事件前（如 12-09 FOMC、12-10 CPI）连续留快照后，才能用 W0–W3 做样本外对照，门禁结论暂不变。

### 5.4 18→19 DAL 对齐（2026-12-05）

18 域预测市场全链路已把 catalog/snapshot/quote/candle 写入 19 DAL；29 侧新增 `event_driven/pm_dal_source.py`，市场、规模与价格优先读 DAL：

- `pm_n6_market_refresh.py --source auto`（默认）：18 DAL 未到期市场 ∪ gamma 宏观标签，按 `market_uid` 去重（DAL 优先），保证 18 watchlist 未覆盖的 CPI/NFP 阶梯仍由 gamma 补齐；`--source dal` 只读 DAL，`--source gamma` 保留旧路径。
- `pm_n6_poly_size_snapshot.py --source auto`：逐 uid 先取 DAL `pm_market_snapshots` 的 `available_at ≤ as_of` 快照（PIT），缺失再回退 gamma；快照标 `source_kind=dal|gamma`。
- `pm_n6_consensus_index.py --source dal`：价格读 `pm_outcome_quotes/pm_candles` 的 1h 序列（`as_of=close_time`），规模读 T−24h/T−1h 的 DAL 快照；`--source local` 保留原缓存路径。
- 本地 19 快照无 `pm_*` 表（`pm_tables_missing`），CLI 自动回退 gamma 并写入 meta；云端 DAL 实测已有 14 个市场（13 Polymarket + 1 Kalshi）、11,054 快照、22,098 报价、34,460 根 K 线。
- 测试：`tests/test_pm_dal_source.py` 6 例（表探测、active 转换、PIT 快照、规模优先级、1h 价格），fake repo 不依赖真实 DAL；PM 相关全量单测通过。
- 边界：本轮只做**数据接入对齐**，不改 `p_mkt` 门禁；云端真实 DAL 的端到端只读实跑需代码经 GitHub 部署后在云端执行。

---


## 6. 反模式（禁止）

- 把单市场叫"市场共识"；
- 用当前总成交量给历史事件加权（前视）；
- 让大市场无条件吞掉小市场（必须封顶）；
- 用全样本选权重方案；
- `disp` 高时反而加仓；
- PM 共识直接生成 `MacroView.direction` 或 `targets`；
- 缺规模时静默按 0 处理（应等权 + degraded）。

---

## 7. 变更记录

| 日期 | 版本 | 变更 |
|---|---|---|
| 2026-12-05 | v0.1 | 首版：多场加权市场共识 `p_mkt`（W0–W3）、`N_eff`、`disp`、PIT 规模快照、门禁 G-PMI |
| 2026-12-05 | v0.1-rev | 明确只做**预期共识（ex-ante）**：事件已排期、结果未公布；定义 E1=T−24h 主快照、E1'=T−1h 敏感性，禁止事后/结算价 |
| 2026-12-05 | P0 落地 | `event_driven/pm_consensus_index.py` + `tests/test_pm_consensus_index.py`（10 例）；W0–W3、`N_eff`、`disp`、封顶默认 0.7 |
| 2026-12-05 | P1 落地 | `scripts/pm_n6_consensus_index.py` + `tests/test_pm_n6_consensus_index.py`（12 例）；同命题双场仅 2 例，G-PMI-1/2/3 未过，写 `shadow_only` 负向决策 |
| 2026-12-05 | P2 落地 | 新增 `scripts/pm_n6_poly_size_snapshot.py` + P1 PIT 规模快照接入（P1/P2 共 16 例）；gamma 仅当前累计、无历史逐时点，2 例仍等权 `shadow_only` |
| 2026-12-05 | P2b 落地 | 新增 `scripts/pm_n6_market_refresh.py`（未到期市场 + 日历过滤，9 例）与 `scripts/pm_n6_daily_collect.sh`；实测 1976→55→42，42/42 规模快照；`--offline` 可复现 |
| 2026-12-05 | PM-DAL 对齐 | 新增 `event_driven/pm_dal_source.py`（6 例）；refresh/size/consensus 支持 `--source auto|dal|gamma/local`，优先读 18→19 DAL 的 pm_* 目录/快照/1h 报价，本地无 pm_* 时自动回退 gamma |
| 2026-12-05 | P2 采集链路补齐（A1/A2/A4） | 18 `scheduler.default_tasks()` 注册 `polymarket_snapshot`/`kalshi_snapshot`（15min 在线采集）；`pm_n6_market_refresh.py` 新增 `write_watchlist` 把 CPI/NFP/FOMC 阶梯命题市场写入 `18/runtime/prediction_watchlist.json`（随日刷自动刷新，collector 自动合并）；确认 DAL 去重键含 `source_ts` 不吞序列。本地测试全绿；A5（云端部署累积样本后重跑 G-PMI-2）待执行，未过门禁保持 shadow |
| 2026-12-05 | 前端观测看板（B/C） | 基本面 dashboard 新增「事件推理」tab（消费 `event_veto_state` chain_trace + 审计历史）与「经济日历」事件行内嵌预测市场关联（`CalendarPanel`：event_id 对齐 42 个阶梯命题市场，命题/闭市/概率/规模可展开，DAL 无数据时 `shadow_local`+degraded）。后端 FAIL-OPEN，不改 29 执行逻辑。浏览器验收 5/5 PASS |
