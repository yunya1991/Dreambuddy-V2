# PLAN-29-M1-目标重构 v0.1

| 项 | 值 |
|---|---|
| 状态 | 已执行 P0-1 → P0-2 → P0-3 → P1（2026-12-23）；D3 只登记缺口不排期 |
| 上游 | [SPEC-29-M1-预测目标与特征重构-v0.1.md](./SPEC-29-M1-预测目标与特征重构-v0.1.md) |
| 三图 | [arch](./DESIGN-29-M1-target-reframe-arch.md) · [data](./DESIGN-29-M1-target-reframe-data.md) · [frontend](./DESIGN-29-M1-target-reframe-frontend.html) |
| 判据 | `59-通用组件管理/components/qwen-train-loop/runtime/criteria.lock.json`（lock-v3，**只读**） |
| 沙箱 | `qwen-train-loop/skill/scripts/lt_sandbox.py`（worktree：`.trae/worktrees/qwen-train-loop/ws`） |
| 样本 | `29-事件驱动策略系统/ml_data/experiments/event_samples_1400d_ev_micro.jsonl`（只读，22087 行） |

## 执行状态（2026-12-23，沙箱已复位，主工作区零改动）

| 阶段 | 状态 | 结论 | 证据 |
|---|---|---|---|
| P0-1 | 完成 | 标签退化修好，模型零 skill → 不进生产 | `runtime/candidates/p01_label_basis_20261223.json` |
| P0-2 | 完成 | **reject**（净胜率 0/4 窗达标） | `runtime/runs/p02_meta.json` |
| P0-3 | 完成 | **pass → 已采纳并落地主工作区**（用户 2026-12-23 裁决；用途限波动/仓位分层，非方向标签强制 shadow=false） | `runtime/candidates/p03_mag_labels_20261223.json` + `.patch` |
| P1 | 完成 | **reject**（mean_IC 2/4、ICIR 0/4） | `runtime/runs/p1_xs_rank.json` |
| 数据分辨率 | 完成 | 全桶 1H 到位；标签唯一值比例 0.299→**0.721**；幅度 **4/4 窗**过线、方向仍弱正未过门槛 | 本文「执行记录 · 补数据分辨率」 |
| P2 | 登记 | 缺口单不变，不排期 | SPEC §5 |

---

## 阶段 P0-1 · excess 基准改「同日跨资产类别 LOO」（本轮执行）

**假设**：事件是市场级冲击，超额收益基准应为同日**其他资产类别**，而非同类别其他事件（后者在日线锚定下组内恒等 ⇒ 恒 0）。

**改动落点**（仅沙箱 worktree，主工作区零改动）：

| 文件 | 改动 |
|---|---|
| `29-事件驱动策略系统/event_driven/abc_sample_builder.py` | `attach_excess_labels` 增 `base_mode` 参数；新增 `cross_asset` 基准：先按 `(日, 类别)` 求均值，再取同日**其他类别均值**的均值（要求其他类别 ≥2，即当日 ≥3 类别）；回退顺序 `cross_asset → same_hour → same_day → all_period`；`excess_base_kind_24h` 写 `cross_asset` |
| 同上 | 实验期把 `base_mode` 默认值置为 `cross_asset`（**结构性变体**，需人工复核后才可定为生产默认） |

**不改**：`forward_return` 收益算法、`event_level_split`、`train_m1` 主链路、判据锁、评估器 `qwen_eval_4window`（它经 `PYTHONPATH` 指向沙箱域，自动用打过补丁的 `attach_excess_labels` 重算标签）。

**执行步骤**：

1. `Sandbox.ensure()` 对齐主仓 HEAD 并复位；
2. **基线**（未打补丁）：`--label-mode excess --calibrator platt --horizon 24h --fractions 0.55,0.70,0.85,1.0 --embargo-days 5` → `runtime/runs/p01_baseline.json`；
3. 打补丁（`cross_asset`）→ 同命令 → `runtime/runs/p01_candidate.json`；
4. 退化度验证：补丁态下重算 1400d 样本标签，统计 `excess==0` 占比（目标 ≤10%）与正例率（目标 35–65%）；
5. `lt_verdict.compare(baseline, candidate, criteria=lock-v3, guard={"structural": True})` → `pass_human_review_required` / `reject`；
6. 结果写 `runtime/candidates/p01_label_basis_<date>.json`，`review_queue.jsonl` 追加一行；
7. 复位沙箱，主工作区 `git status` 保持干净。

**验收**：lock-v3 全项（胜窗 ≥3/4、平均 Δbrier_cal ≥0.003106、improvement ≥0.05、命中率窗 ≥3、单窗退化 ≥−0.01）；结构性通过后**只进候选 + 人工复核**，不晋升。

**回滚**：不过判据 → 补丁丢弃、结论记入记忆、回退到 raw 标签路线。

---

## 阶段 P0-2 · 两段式元标记（成本感知）

| 项 | 内容 |
|---|---|
| 落点 | `m1_model._derive_labels`（新增，`label_mode="meta"`）；`train_m1` 增分支；manifest 增 `label_derivation` |
| 元标签 | `1{ sign(matrix_score) · forward_return_24h − close_cost > 0 }`，sign 由 `matrix_score ≥ 0.5` 定 |
| 特征 | 现有全特征 + 主信号强度 `|matrix_score−0.5|×2` + 方向哑变量 |
| 评测 | 新脚本 `scripts/qwen_eval_meta.py`：净期望、净胜率、覆盖率、五分位单调性（4 窗） |
| 门槛（用户已认可） | 净胜率 ≥52%、覆盖率 ≥20%、≥3/4 窗同向、净期望 > 48.83% 全出手基线、五分位净期望 Spearman ≥0.8 |
| 写判据 | 新指标门槛由人工编辑 `criteria.lock.json` + commit，Agent 不自评 |

**执行结果**：reject。test 净胜率 50.8/47.6/45.8/46.8%（门槛 52%，0/4 窗）；胜过全出手仅 1/4 窗；五分位净收益 Spearman −0.5/−0.1/0.9/0.7。valid 能选出正净期望子集但 test 不复现 ⇒ 元标记零可泛化 skill。实现：`_derive_labels` + `train_m1(label_mode="meta", return_predictions=True)` + `scripts/qwen_eval_meta.py`；τ 用「按概率降序前缀和 + 覆盖率下限」精确选（绝对网格 [0.50,0.90] 与校准后概率尺度不匹配，实测选不出任何规则）。

---

## 阶段 P0-3 · 幅度标签

| 项 | 内容 |
|---|---|
| 落点 | `build_samples` 增 `forward_abs_return_{tag}`；`m1_model` 增 `label_mode="mag"`（阈值 = 训练集 p70，写 manifest `label_abs_threshold_24h`） |
| 评测 | 沿用 `qwen_eval_4window`；另加按预测概率五分位的实际 \|ret\| 中位数单调性 |
| 门槛 | BSS ≥15% 且 ≥3/4 窗；不达 → 判定日线幅度亦不可学，只保留元标记路线 |

**执行结果**：pass。BSS 19.52/32.94/13.82/18.24%（3/4 窗 ≥15%）；概率五分位 |ret| 中位数 4/4 窗严格单调（Spearman 0.9–1.0，最高分位 ≈ 最低分位 3–8 倍）。口径偏差：阈值不落样本列，由 `train_m1` 在训练切分内现算 p70（`label_derivation.threshold_source=train_split_p70`），等价且免重跑 22087 行样本。已写入 `runtime/candidates/p03_mag_labels_20261223.json` + `.patch`，**未晋升**。

---

## 阶段 P1 · 横截面 rank

| 项 | 内容 |
|---|---|
| 落点 | 新脚本 `scripts/build_xs_panel.py`（日×类别面板 5606 行/880 天 + `xs_date_split`）；新脚本 `scripts/qwen_eval_xs_rank.py`（日度 Spearman IC / ICIR） |
| 标签 | `xs_rank_24h` = 当日跨类别 24h 收益百分位（当日类别数 ≥3） |
| 特征 | 类别自身状态 + 当日跨类别相对状态 rank（价格派生，标注非正交）+ 事件聚合 |
| 门槛提案 | mean IC ≥0.03、ICIR ≥0.3、正 IC 窗 ≥3/4（须人工写入判据锁） |

**执行结果**：reject。test mean_IC +0.0418/+0.0588/−0.0028/−0.0450（2/4 窗 ≥0.03）；ICIR 0.076/0.121/−0.006/−0.101（0/4 窗 ≥0.3）；正 IC 日占比 59.4/54.5/51.9/45.7%。早期两窗有弱 IC，后两窗转负 ⇒ 不可持续。

---

## 阶段 P2 · D3 缺口登记（不排期）
- 缺口单：`us_macro_calendar`（0 行）、非 BTC 资金流/持仓、`long_short`/`OI`/`fedwatch` 历史不足；
- 触发条件：任一源历史覆盖 ≥2 年且非单资产 → 另立 SPEC 做正交特征消融；
- 价格派生「跨资产背离」只作 P1 的相对状态特征，不计入正交特征结论。

---

## 通用门禁

1. 主工作区零改动；全部补丁在 worktree 内；
2. 判据锁只读；结构性变体过判据只进 `runtime/candidates` + 强制人工复核；
3. 训练前检查「同日同类别收益唯一值比例」<50% → 拒训（`degenerate_label_resolution`）；
4. 每阶段结束向用户反馈真实数字；**只有回测真实提升才建议上线**；
5. 已证伪方向禁止重试（purge/唯一性权重/时间衰减/种子平均/vol20×mom20/md=500 扩样本）。

---

## 后续（P0-3 采纳后）：补数据分辨率（用户 2026-12-23 指令）

**目标**：把 24h 标签从「日线 bar 锚定」升级为真正的小时级分辨率，并补齐宏观日历，恢复方向/净赚的可验证前提。

**已核实的现状（2026-12-23，只读）**：

| 项 | 事实 |
|---|---|
| 本地 1H 价格 | `11-易经推理系统/scripts/data/klines/` 共 77 个 `_1H.csv`，**无一 ≥15000 行**；最早起点 2025-10-31（BTC/ETH/SOL/UNI），多数起点 2026-03-05 或更晚，部分已停更（2026-07/08/10） |
| 1400d 窗口 | 起点约 2023-02 → 需要 ≈33600 根小时线/标的；现有一致性缺口 |
| 采集脚本 | 有 `18-数据获取中心/scripts/fetch_btc_1h.py`（Binance，仅 BTC）；`collect_yahoo_direct.py` **只取 5d/1d**，不是历史 1H 回填器 |
| 源上限 | Binance klines 可覆盖 1400d（crypto，1000 根/请求 ≈34 请求/标的）；Yahoo chart 1h 仅 730d → **非 crypto 类别 1400d 小时线不可得**，需在「730d 全桶 1H」与「仅 crypto 1400d 1H」之间取舍 |
| 宏观日历 | `18-数据获取中心/backfill/backfill_macro_surprise.py` 已存在（ForexFactory 周历经 r.jina.ai 代理，FRED CSV 兜底；写 19 `mm_metrics`，`sub_category=us_macro_calendar`，幂等 + 写前备份），**只是从未在云端跑过**（本地无 `macro_surprise_history.jsonl`） |
| 写入口 | 生产写入只允许云端 `43.160.201.117`（`sudo -u luke`，写前 `sqlite3 .backup`）；代码同步走 GitHub 三段式 |

**待执行（需先定窗口取舍再动手）**：
1. 先跑 `backfill_macro_surprise.py`（云端，覆盖 ≥1400d）→ 补齐 `us_macro_calendar`，`dal_cpi/nfp/ppi_surprise` 才有数据；
2. 1H 回填器：crypto 走 Binance（可 1400d），非 crypto 走 Yahoo `range=730d&interval=1h`（上限），落 `klines/*_1H.csv` 或 19 `mm_metrics`，幂等 upsert；
3. 回填后重跑「同日同类别收益唯一值比例」门禁，再用同一 SPEC 的 4 窗口径重验方向/净赚（P0-2 结论可在新分辨率下复评）。

---

## 执行记录 · 补数据分辨率（2026-12-23）

### 1. 全桶 1H 价格序列（已完成，落 klines 共享缓存）

新增回填器 [backfill_bucket_1h.py](../../18-数据获取中心/backfill/backfill_bucket_1h.py)：crypto 走 Binance `api/v3/klines`（1000 根/请求分页，可覆盖 1500d）；非 crypto 走 Yahoo `chart 1h`，**经 `r.jina.ai` 只读代理**（本机直连 Yahoo 一律 429，云端亦如此）。按小时时间戳幂等合并，重跑不改历史；目标文件已存在且重叠 ≥20 根、收盘价中位数相对差 >1% 时判「另一种价格口径」，默认拒写并报 `conflict_needs_review`。

实测覆盖（写盘后，与 `BUCKET_LEADER` 一一对应）：

| 桶 | 标的 | 源 | 根数 | 起点 → 终点 | 跨度 |
|---|---|---|---|---|---|
| crypto_l1l2 | BTC | Binance BTCUSDT | 36000 | 2022-11-14 → 2026-12-23 | 1500d |
| crypto_l3l4 | DOGE | Binance DOGEUSDT | 36000 | 2022-11-14 → 2026-12-23 | 1500d |
| precious_metal | XAU | Yahoo GC=F（期货代理） | 14481 | 2024-08-02 → 2026-12-23 | 873d（含旧文件 87d） |
| industrial_metal | XCU | Yahoo HG=F | 13659 | 2024-08-02 → 2026-12-23 | 873d |
| energy | CL | Yahoo CL=F | 13511 | 2024-08-02 → 2026-12-23 | 873d |
| us_index | US500 | Yahoo ^GSPC | 5063 | 2024-01-26 → 2026-12-22 | 1061d |
| us_etf | SPY | Yahoo SPY（含盘前后） | 11335 | 2024-01-29 → 2026-12-23 | 1059d |
| us_stock | NVDA | Yahoo NVDA（含盘前后） | 12504 | 2024-01-29 → 2026-12-23 | 1059d |
| fx | DXY | Yahoo DX-Y.NYB | 14223 | 2024-08-02 → 2026-12-23 | 873d |

口径提示：XAU/XCU/CL 为期货代理（Yahoo 无免费现货小时线；`GC=F` 与既有 `XAU_1H.csv` 重叠 1289 根、中位相对差 0.249%，属同一口径族）；美股三桶仅交易时段有 bar，事件落在闭市段时仍由「最后一根 ≤ t」承接。

### 2. 加载器改造（`scripts/shadow_replay.load_price_series`）

原逻辑「klines 与 19-DB 取结束更晚者」会让日线赢过陈旧小时线（SPEC §3.2 已记）。改为三条规则，全部有回归测试（`tests/test_shadow_replay_price_resolution.py`，2 例全绿）：

- **分辨率优先**：在「结束时间不落后最新源超过 3 天」的候选里选 1H；
- **陈旧回退**：1H 落后超 3 天则退回最新日线源，不用陈旧小时线冒充最新；
- **头段/尾段拼接**：其余源只补 base 起点之前（头）与终点之后（尾），重叠区以 base 为准 → 1H 覆盖起点之前的 2023 年样本不会被判「无价」丢弃。

### 3. 标签退化门禁：0.299 → 0.721（同一批 22087 行、只换价格分辨率）

| 口径 | 同日同类别组内 24h 收益唯一值比例 | 组数 | 非空标签 |
|---|---|---|---|
| 旧（日线锚定，文件内 `forward_return_24h`） | **0.299**（低于 0.50 拒训线） | 3994 | 22087 |
| 新（1H 拼接后重算 `forward_return`） | **0.721** | 3898 | 21688（98.2%） |

结论：P0-1 当初观察到的「标签退化」主因是**分辨率**而非标签定义——日线锚定下同日同类别收益天然只有 1~2 个取值。1H 到位后该门禁自然通过，且只丢 399 行（1.8%，均为末端无后继 bar 的行）。

### 4. 宏观日历（`us_macro_calendar`）：旧结论过期 + 扩窗当前阻塞

- **旧结论「0 行」已过期**：本地 19 快照实测 **453 行 / `source=forexfactory` / 2025-12-16 → 2026-12-22（≈365d）**，覆盖 `us_cpi_yy/core_cpi_yy/ppi_mm/core_ppi_mm` 的 actual/forecast/surprise/surprise_pct（指标名与 `dal_features.SERIES_CANDIDATES` 逐字对齐）。
- **消费侧实测**（`DalFeatureBuilder.features`，桶 `us_index`）：2026-11/2026-06 的 `dal_cpi/nfp/ppi_surprise` 有值（`dal_available_n` 3–6）；2025-06 与 2024-06 全为 0 → **45 天有效期只覆盖最近一年**，1400d 前段无宏观预期差。
- **扩到 1400d 的阻塞（当日不可解）**：①ForexFactory 现已 Cloudflare 403（`r.jina.ai` 代理同样只拿到 challenge 页，实测 `week=dec14.2026`）；②云端 `43.160.201.117` SSH 今日 `Permission denied (publickey)`（`dreambuddy-luke` 别名同样被拒），而生产写入只允许云端 → **即便拿到数据也写不进 `mm_metrics`**；③可用替代源：Nasdaq 经济日历 `api.nasdaq.com/api/calendar/economicevents?date=YYYY-MM-DD` 经 jina 可取历史 `consensus/actual`（实测 2024-01-11、2025-06-11、2026-12-10 均返回，需按 `country=US` 过滤 + 逐日 1400 次请求）；Trading Economics 日历页为 JS 渲染，jina 只回样板文字，不可用。
- **对指标的影响范围**：当前 1400d 样本构建**未开 `--with-dal`**（`dal_enabled=false`），故宏观缺口本轮不改变任何已跑结论；等云写入恢复后再单独做 `--with-dal` 消融。

### 5. 重建样本（1H 版）与复评

样本产物 `ml_data/experiments/event_samples_1400d_ev_micro_1h.jsonl`（同参：`--days 1400 --with-evidence --with-micro`，无 `--structured`/`--with-dal`）：

| 项 | 旧（日线锚定） | 新（1H 拼接） |
|---|---|---|
| 样本行 | 22087 | **27356（+5269 / +23.9%）** |
| `dropped_no_forward` | 8176 | **2907（−5269）** |
| industrial_metal | 562 | **2487** |
| us_etf / us_stock / us_index / fx / energy | 2345 / 2327 / 2564 / 2517 / 1853 | 3018 / 3035 / 3158 / 3167 / 2384 |
| crypto_l1l2 / crypto_l3l4 / precious_metal | 3499 / 3198 / 3222 | 3499 / 3499 / 3109 |

（`dropped_no_series` 仍 10061，属无价格桶 `apac_index`/`rates_credit` 与「事件早于任何价格源」两类，与分辨率无关。）

4 窗口扩张评估（`qwen_eval_4window`，embargo 5d，platt，test 一次性门禁）：

| 标签 | 窗口 1 | 窗口 2 | 窗口 3 | 窗口 4 | 判据 | 结论 |
|---|---|---|---|---|---|---|
| **幅度 mag**（`|24h ret|>p70`） | **+20.59%** | **+26.21%** | **+21.67%** | **+19.57%** | BSS ≥15% 且 ≥3/4 窗 | **4/4 窗通过**（旧日线为 19.52/32.94/13.82/18.24，仅 3/4） |
| 方向 excess | −1.19% | +2.61% | +6.48% | +8.61% | BSS ≥15% 且 ≥3/4 窗正、命中 ≥52% | **未过**（3/4 窗为正、命中 55.8–59.1% 全达标，但 BSS 上限 8.61% < 15%） |

对照（同一 4 窗口、同一判据，仅换价格分辨率）：

| 口径 | test BSS 四窗 | 均值 |
|---|---|---|
| daily + same_day 基准（p01_baseline） | −6.83 / −19.36 / −0.27 / −0.61 | −6.8% |
| daily + cross_asset 基准（p01_candidate） | −1.00 / +0.08 / +0.03 / 0.00 | ≈0 |
| **1H 分辨率（本次）** | **−1.19 / +2.61 / +6.48 / +8.61** | **+4.1%** |

要点：①幅度标签在 1H 下从「3/4 窗过线」升级为「4/4 窗过线」，且样本多 24% 后依然稳定 → P0-3 采纳结论被新分辨率加固；②方向从「零/负 skill」转为「弱正且随数据量单调上升（w3/w4 最高）」，但仍低于 15% 门槛，**不构成方向模型上线依据**；③方向的有效性瓶颈已从「分辨率」转为「信号本身弱」，后续只能在正交特征（资金流/持仓/跨资产背离）或更长样本上找增量。

产物：`59-通用组件管理/components/qwen-train-loop/runtime/runs/p0h_1h_rebuild_{mag,excess}.json`（含 labels-only 对照 `p0h_1h_{mag,excess}.json`）。



