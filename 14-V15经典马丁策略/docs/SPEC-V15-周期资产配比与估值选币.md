# SPEC：V15 周期资产配比 + 估值排名选币

> 版本：v0.2（v0.1 草案 + 2026-12-21 补 P4 数据源回落：影子日志缺失时走 14 域 v15-api 实时决策）
> 日期：2026-12-21
> 状态：v0.1 的 I1–I13 已落地；v0.2 只改 P4 数据源与币集合口径（见 §6.1 / A24），不改任何决策路径。
> 三图：[arch](./DESIGN-V15-周期估值选币-arch.md) / [data](./DESIGN-V15-周期估值选币-data.md) / [frontend](./DESIGN-V15-周期估值选币-frontend.html)
> （v0.2 已同步更新 arch / data 两图的 P4 数据源节点与边）
> 上游只读依赖：
> - [SPEC-62-周期资产配置表-v0.1.2](../62-周期理论研究/SPEC-62-周期资产配置表-v0.1.md) → 产物 `40-周期神经网络系统/allocation_plan.json`
> - [资产估值一级模块设计 v1.0](../docs/superpowers/specs/2026-12-14-asset-valuation-dashboard-design.md) → 产物 `11-易经推理系统/.workbuddy/bdsm/bdsm_snapshot_YYYYMMDD.json`
> - [PLAN-V15-账户隔离与波动率止盈](./PLAN-V15-账户隔离与波动率止盈.md) §2 非目标（不做止损）与本方案互为承接
> - 用户决策（2026-12-21，原话要点）：「先通过周期模块的推荐，选择资产类别份额和配置；然后从资产估值以及 BDSM 中按排名选择最佳币种；如果缺失基本面信息则通过原有 V15 中技术指标选择最佳币种」「经过周期提供资产类别和币种后，其实已经不存在逆势的问题了」

---

## 一 · 目标与非目标

### 1.1 目标

1. **类别层**：读周期配比产物，决定 V15 可用资金在「资产大类」间的份额，并把该份额折成**类内预算系数**。
2. **币种层**：在同一大类内，用**估值排名**决定开仓优先顺序与单币预算系数；估值缺失时回落到 V15 原有技术指标评分。
3. **可证伪**：把「周期定类别 + 估值定币种 ⇒ 马丁不再面临逆势」写成可测量、可推翻的命题（§2），而不是设计口径的说辞。
4. **零侵入降级**：任一上游缺失、过期或 schema 不符时，V15 行为与接入前**逐字节等价**（沿用 [v15_trader.py:341](../core/v15_trader.py#L341) 既有 FAIL-OPEN 惯例）。
5. **前端落点**：在现有 `/dashboard/ranking`（今日热门资产）页内新增 1 个 Tab「周期估值策略」（`?tab=cycle-valuation`），**只展示四块核心数据各前五**：四周期结果、资产类别推荐、估值模块排名、技术指标排名（详见 §6.1）。

### 1.2 非目标（硬禁止）

- ❌ **不接止损**：不加 OCO、不做波动率 SL、不改 BTC 风向标 regime 止损、不改分层超时与 FIX-B 硬闸。本方案的作用是**让逆势更少发生**，不是"用止损兜住逆势"。认知库 `VM-1797768970802-a693a5e8`。
- ❌ **不改加仓金字塔**：`ADDON_PCT=8%`、5%/10%/20%/35%、`MAX_ADDONS_PER_POSITION=4` 一律不动；估值与周期信号**不进入加仓路径**。
- ❌ **不改入场技术门槛**：16 项指标、`Tier1-16`、`conf >= 60`、形态冷却、全局冷却均不变。
- ❌ **不硬剔除币池**：`COINS` 的准入仍由 `SymbolMapper.is_martin_safe`（市值等级 + 上线天数）决定；周期/估值只影响**顺序与预算系数**。
- ❌ **不写任何上游文件**：不写 `allocation_plan.json`、不写 `weights_history.json`、不写 BDSM 快照、不改 `theory_contract.v1.json`、不改 `ENABLE_VALUATION_V2`。
- ❌ **不产方向、不出价格目标**：只消费上游已产出的份额与排序，不自行推断相位或方向。
- ❌ **不新增一级导航入口**：3.1 `navigation.ts` 不新增项；「周期估值策略」只作为 `/dashboard/ranking` 页内的第 2 个 Tab 存在（用户决策 2026-12-21）。
- ❌ **不改现有 Tab 内容**：「今日热门资产」原有 Top10 列表、品类筛选、`/api/trading-ranking/today` 数据源一律不动，只把它包成 Tab 1。

---

## 二 · 核心命题与可证伪判据

### 2.1 命题（H1）

> 若标的池先由周期确定资产大类份额、再由估值排名在类内择币，则马丁在持有期内遭遇的单边逆势会显著减少，从而不需要用止损兜底。

这条命题必须能被判死，否则"不存在逆势"只是叙事。判据如下（同一数据、同一参数、同一时间窗，对照 §10 的 S0/S1）。

### 2.2 逆势的代理指标（必须先定义，再测量）

"逆势"不可直接观测，用三个代理量：

| 代号 | 定义 | 基线取值来源 |
|---|---|---|
| P1 | 单币加仓达 **3 档及以上**的持仓笔数占比 | S0 组回测 + `trade_history.json` |
| P2 | 持有期内最大浮亏 **≤ −10%** 的笔数占比 | 逐笔盯市（4H 收盘） |
| P3 | 单币持仓时长 **> 200h** 且离场盈亏为负的笔数占比 | 同 S0 |

### 2.3 判定规则（**分两层：本期只承诺运行性判据**）

**L-A · 运行性判据（4 周影子期，本期必须过）**

```
① 影子日志完整率 ≥ 99%（每个 poll 周期一行，不丢）
② degraded 率 ≤ 30%（val_all_disabled 期间按"上游无值"计数，不算接线失败）
③ 排序可复现：同快照重跑 10 次 ranked 逐元素相等
④ tier 与 tier_groups 字段 100% 非空
⑤ 一组对照快照下，分级分组后的顺序 ≠ 原书写序（证明"接上且生效"）
```

**L-B · 性能判据（≥12 个月 / 每组 ≥60 笔，本期不承诺）**

```
H1 成立 ⟺  P1(S1) ≤ 0.7 × P1(S0)
       且  P2(S1) ≤ 0.7 × P2(S0)
       且  P3(S1) ≤ 0.7 × P3(S0)
       且  S1 年化 ≥ 0.95 × S0 且 最大回撤 ≤ 1.10 × S0
```

**为什么必须分层**：V15 真实成交 270 笔、跨度约 3 个月、中位持仓 3.1h。要求"≥12 个月 / ≥60 笔"意味着 **H1 在本期内不可判定**。若不分层，只有两种后果：要么假装判定了，要么整个 SPEC 无法验收。因此本期只对 L-A 负责，L-B 明确标注为"需一年样本"。

任一条 L-B 不满足 → **H1 证伪**，本 SPEC 的定位必须回退为「提升选币质量」，**不得再宣称"不存在逆势问题"**，且「是否需要止损」重新进入待决清单。

> 这条判据是本文的诚实下限：它承认周期与估值只能降低逆势的**发生概率**，不能消除"选中的好标的在持有期内继续下跌"这一可能性。真正的兜底仍是仓位预算上限（`MAX_POSITION_PCT=0.60`）+ 15 域告警。

---

## 三 · 现状核实（2026-12-21 实测，非文档转述）

### 3.1 V15 选币链路（无任何周期/估值接入）

| 环节 | 位置 | 现状 |
|---|---|---|
| 币池加载 | [token_pool_loader.py:79-98](../lib/token_pool_loader.py#L79-L98) | `V15_COINS` env > `config/token_registry.json` > 硬编码默认 |
| 当前池 | [.env.common:55](../config/.env.common#L55) | `BTC,ETH,SOL,UNI,LINK,ZEC,HYPE`（7 币） |
| 风控过滤 | [v15_trader.py:351-364](../core/v15_trader.py#L351-L364) | `is_supported(okx)` → `is_martin_safe(min_tier=mid, min_history_days=365)`；7 币全通过 |
| 池刷新 | [v15_trader.py:366-401](../core/v15_trader.py#L366-L401) | 8h TTL，持仓币豁免剔除 |
| 开仓遍历 | [v15_trader.py:4325](../core/v15_trader.py#L4325) `for coin in COINS` | **按书写顺序，无横截面排序** |
| 单币预算 | [capital_manager.py:350+](../lib/capital_manager.py#L350) `calculate_per_coin_allocation` | `可用预算/剩余名额 × Elder-ray(0.3–1.5) × conf(0.5–1.5)` |

结论：`COINS` 的**顺序即优先级**（先遍历先占名额），但顺序来自人工书写，不是任何信号推导的结果。这是本方案唯一的改造面。

### 3.2 上游可用性（决定本方案当期是否真的有作用）

**周期层（40 域）** — 产物已存在且新鲜：

```json
// 40-周期神经网络系统/allocation_plan.json  (generated_at 2026-12-20T18:43, as_of_quarter 2026-Q4)
"method": "saa_plus_bounded_taa", "prior_level": "P1",
"acknowledged_by": null, "direction": null,
"saa":    {"CASH":17,"CRYPTO":12,"GOLD":12,"US_EQ":20,"US_SEC":21,"CN_EQ":9,"BOND":5,"COMM":4},
"target": {"CASH":18.296,"CRYPTO":10.976,"GOLD":13.716,"US_EQ":18.506,...},
"rel_delta": {"CRYPTO":-0.085,"GOLD":0.143,...},
"band": {"trigger_pp":5,"destination_pp":3,"hit":[],"status":"inside_band"},
"phases": [kondratieff λ=0, merrill 0.47, juglar 0.29, kitchin 0.24]
```

**关键事实**：`CONTRACT_CRYPTO`（BTC/ETH）之外的大类（GOLD/US_EQ/US_SEC/CN_EQ/BOND/COMM）**V15 当前全部不交易**。且 `band.status="inside_band"`（无类触发 5pp 带宽）。

⇒ **当期周期层对 V15 的实际作用为 0**，只能落快照与影子对账。这不是缺陷，是"带宽未触发 = 不调仓"的口径正确执行（对齐 [SPEC-62 §6](../62-周期理论研究/SPEC-62-周期资产配置表-v0.1.md)）。将这一点写进 SPEC 是为了避免"接了但永远不起作用却被当成已生效"。

**估值层（11 域）** — 产物存在但**当前全量不可用**：

| 项 | 实测 |
|---|---|
| 快照 `bdsm_snapshot_20261220.json` | 10 个币（UNI/HYPE/ZEC/ETH/CRCL/SOL/AAVE/PUMP/BTC/ARB） |
| 逐币 `coins.*.valuation_v2.status` | **全部 `disabled`**，`degraded=["v2_not_enabled"]`，`fundamental_valuation_percentile=50.0`（占位） |
| 合成分字段 | **本仓不存在**：真实 schema（`valuation_v2.snapshot.v1`）无 `composite` / `undervalued_score` / `weighted_percentile`（2026-12-21 核实，已按实测修正 §4.2） |
| `valuation_health` | `status=degraded`，`coverage_ratio=0.0`，`neutral_all=true` |
| `sector_valuation_summary` | `waterlines=[]`、`top_opportunities=[]`、`overheat_sectors=[]` |
| `coin_fundamental_ranker` 影子 jsonl | `11-易经推理系统/scripts/runtime/` 下**不存在** |

⇒ **估值排名当前无值**。SPEC 必须把"估值缺失"当默认态设计，而不是异常态。

### 3.3 治理边界（会拦截的既有约束）

| 约束 | 出处 | 对本方案的含义 |
|---|---|---|
| 62 契约 `consumer_rules.allowed_consumers = ["40-周期神经网络系统"]` | [theory_contract.v1.json](../62-周期理论研究/theory_contract.v1.json) | V15 **不得直读 `theory_contract.v1.json`**，只读 40 已产出的 `allocation_plan.json` |
| 62 SPEC §1.2「❌ 接 11 域 / 生成交易指令」 | SPEC-62 非目标 | 约束 62 自身；40 的产物被 14 域只读消费，不构成 62 越界，但**需在评审时明确记录该解读** |
| 云端 `43.160.201.117` 唯一生产写入口 | CLAUDE.md 硬约束 | 本方案代码只改 14 域读取逻辑；回测/影子在本地；上线由云端 systemd 承载 |
| 代码同步三段式 本地→GitHub→云端 | CLAUDE.md 硬约束 | 禁 rsync/scp 直传代码 |
| 工程护栏 B-001/B-003 | CLAUDE.md | 新增读取模块用包化导入，禁 `sys.path.insert`、禁跨域 import 11/40 域内部模块 → **走产物 JSON 契约，不 import 上游代码** |

最后一条决定了架构形态：**V15 只读 JSON 文件，不 import 11 域或 40 域的任何 Python 模块**。这是本 SPEC 最重要的一条实现约束。

---

## 四 · 数据源契约

三层，全部**只读文件 + FAIL-OPEN**，不做 HTTP、不做 DB 直连。

### 4.1 周期层：`allocation_plan.json`

- 路径：`40-周期神经网络系统/allocation_plan.json`（可用 `V15_ALLOC_PLAN_PATH` 覆盖）
- 使用字段（白名单，其余一律忽略）：

| 字段 | 类型 | 用途 |
|---|---|---|
| `schema` | `"allocation_plan.v1"` | 不符则降级 |
| `as_of_quarter` | `"2026-Q4"` | 新鲜度校验 |
| `generated_at` | ISO8601 | 新鲜度校验（> 100 天 → 过期降级；季度产物，容忍一个季度+缓冲） |
| `saa` / `target` | `dict[class] → pp` | 计算类内相对强度 |
| `rel_delta` | `dict[class] → float` | 相对变动（−0.085 = −8.5%） |
| `band.status` / `band.hit` | `str` / `list` | **门槛：`inside_band` 时不施加任何系数** |
| `prior_level` / `acknowledged_by` | `"P1"` / `null` | 仅记录与影子日志，**不参与计算** |
| `direction` | `null` | **禁止读取**（代码中不得出现对该键的访问） |

### 4.2 估值层：BDSM 快照

- 目录：`11-易经推理系统/.workbuddy/bdsm/`，文件名 `bdsm_snapshot_YYYYMMDD.json`（`V15_VALUATION_SNAPSHOT_DIR` 覆盖）
- 选文件：按 `snapshot_date` 取最新；同日比 `generated_at`；**最新文件损坏即降级，不回退旧日期**（对齐估值 SPEC §8.4）
- 新鲜度：`snapshot_date` 距今 > 3 天 → 过期降级
- 逐币取值：读 **`coins.{SYM}.valuation_v2`**（**不在快照顶层**，2026-12-21 实测确认）

| 字段 | 用途 |
|---|---|
| `valuation_v2.schema` | 必须是 `valuation_v2.snapshot.v1` |
| `valuation_v2.status` | `disabled` 整级失效；`shadow` / `active` 可用 |
| `valuation_v2.fundamental_valuation_percentile` ∈ [0,100] | **主排序键来源**（0=便宜，100=贵） |
| `valuation_v2.technical_extension_percentile` | 影子日志（技术面乖离，不参与排序） |
| `valuation_v2.evidence_confidence` ∈ [0,1] | 影子日志 |
| `valuation_v2.peer_group` / `leader` | 影子日志（同组可比性） |
| `valuation_v2.degraded` | 含 `v2_not_enabled` 即不可用 |

> **实测修正（2026-12-21）**：原假设的 `composite.composite_allowed` / `composite.undervalued_score` **在本仓结构中不存在**。
> 真实产物只有 `fundamental_valuation_percentile`，故 L1 的换算改为与 L0.5 同构：
> `V_coin = clamp((50 − percentile)/50, −1, +1)`，**值大 = 相对便宜**。
> 契约见 `11-易经推理系统/config/valuation_ranking_view_contract.v1.json`（`tiers.L1`）。

**L1 可用的四个条件（缺一即跳到 L0.5）**

1. `schema == "valuation_v2.snapshot.v1"`
2. `status ∈ {"shadow", "active"}`
3. `degraded` 不含 `v2_not_enabled`
4. `fundamental_valuation_percentile` 是数字

### 4.3 币种层的四级回落（**分级分组，禁止跨级混排**）

```
L1    coins.SYM.valuation_v2.fundamental_valuation_percentile（status∈{shadow,active}）
                                                     → V_coin = clamp((50 − pct)/50, −1, +1)
L0.5  快照顶层 market_cap_percentile（方案 A，见 §13.4）→ V_coin = clamp((50 − percentile)/50, −1, +1)
L2    sector_opportunity（top_opportunities 非空）     → V_coin = 0.5 × (opportunity_score − 0.3)/0.7
L3    基本面 ranker 影子 jsonl（存在且 < 24h）          → V_coin = fundamental_score × rank_factor
        rank_factor: S=1.0 / A=0.8 / B=0.5 / C=0.2
```

> **各级状态（依契约 `tiers.*.status`，2026-12-21）**：L1 `ready`（需 v2 启用）；L0.5 `blocked`（键未实现）；L2 `not_defined`（缺赛道→币映射与分数口径）；L3 `not_wired`（无调度）。

#### 4.3.0 L0.5 窗口口径（**方案 A，2026-12-21 用户确认**）

统一按 **365 天**计算分位；历史不足 365 但 ≥90 天按实际天数算并标 `short_window`；不足 90 天判 `None`。
`samples` 不设固定门槛（改为 `samples >= window_days`，仅防稀疏），避免日级序列被 180 点门槛误杀。

**数据源实测（云端只读副本 `19-数据访问层/data/dreambuddy_core.db`，2026-12-21）**

| 序列 | 粒度 | 覆盖 | 跨度 |
|---|---|---|---|
| `chart_*` | 小时 | 31 币（V15 七币全覆盖） | 2026-08-16 起 ≈125 天；HYPE 仅 48 天 |
| `mcap_hist_*` | 日 | 仅 BTC / ETH / UNI / AAVE | BTC 16 年、ETH 11 年、UNI 6 年 |

据此，方案 A 下各币预期：BTC/ETH/UNI 可满 365 天；SOL/LINK/ZEC 约 125 天并标 `short_window`；**HYPE 48 天 → `None`**。

> 上游义务：11 域写入 `items[].window_days` 必须是**实际参与计算的天数**，禁止填名义 365 而实际用短序列——否则本 SPEC 的 `short_window` 标记会失效。

**每个币只命中一个级，记为该币的 `tier`**（`L1` / `L0.5` / `L2` / `L3` / `None`）。四级全缺失 → `tier=None`、`V_coin=None`。

#### 4.3.1 为什么禁止跨级混排（评审 P0-1 的修订）

四个级测的不是同一件事，归一化到 [−1,+1] **只是形似同尺度**：

| 级 | 语义 | 参照系 | 可比性 |
|---|---|---|---|
| L1 | 多方法合成 + 质量门控的"综合贵便宜" | 同类资产横截面 + 自身历史 | ✅ 与同组可比 |
| L0.5 | 单一市值历史分位 | **仅自身历史** | ⚠️ 只与同组可比 |
| L2 | 低估分 × 催化的"赛道潜力" | 板块内机会 | ⚠️ 只与同组可比 |
| L3 | 基本面质量等级 | 同业质量 | ⚠️ 只与同组可比 |

反例：BTC 的 L0.5 得分 0.81 读作"比自身历史便宜"，某币 L3 得分 0.60 读作"质量不错"。把 0.81 > 0.60 解读为"BTC 更该买"是**语义错误**。

**因此排序规则改为分组**：

```
先按 tier 分组（L1 → L0.5 → L2 → L3 → None），
组内按 V 降序，
组间不比较分数，只按级序排列。
```

- **级序固定**：`L1 < L0.5 < L2 < L3 < None`（数字越小越靠前）
- **同组内**：`V` 大者优先（此时 V 同源同尺度，可比）
- **跨组**：不比较 `V` 数值，只按级序；即"有主榜分的币"永远排在"只有市值分位的币"之前
- **`None` 组**：保持原书写序（等同 §5.4 技术兜底）

#### 4.3.2 分组只影响排序，不影响预算公式

`k_coin = clamp(1 + ρ × V_coin, 0.8, 1.2)` **仍只依赖该币自身的 V**，不做跨币标准化。理由：预算是"这个币自己该买多少"，不需要与其他币可比；只有"先买谁"才需要可比性。

> 副作用（须披露）：分组后可能出现"整组 L1 排完才轮到 L0.5 组"，即使某 L0.5 币的 V 远高于某个 L1 币。这是刻意的——宁可先买"口径最可信的便宜币"，也不拿不可比的分数冒险。


**L0.5 的快照字段契约（方案 A，由 11 域写入，V15 只读）**

```json
// bdsm_snapshot_YYYYMMDD.json 顶层新增键
"market_cap_percentile": {
  "schema": "market_cap_percentile.v1",
  "generated_at": "2026-12-20T16:42:56+00:00",
  "source": "19-DAL mm_metrics.market_cap",
  "items": [
    {"symbol": "BTC", "percentile": 9.475, "samples": 365, "window_days": 365, "as_of": "2026-12-20"},
    {"symbol": "LINK", "percentile": null, "samples": 0, "window_days": 0, "as_of": null}
  ]
}
```

**可用性硬规则（防止把"无数据"当"估值居中"）**

```
V_coin 有值 ⟺ percentile != null
          且 samples >= 180
          且 window_days >= 90
          且 percentile != 50.0（除非 samples/window 证明覆盖充分且有历史波动）
否则 V_coin = None，reason ∈ {no_series, neutral_ambiguous, insufficient_window}
```

> `percentile=50.0` 在旧接口里既是"真中位"也是"无数据"（`query_valuation_percentile` FAIL-OPEN 返回 50.0）。方案 A 通过**上游显式给 `null` + 覆盖度字段**消除歧义；V15 侧仍保留兜底判定，双保险。
> 语义折损必须披露：L0.5 只回答"贵/便宜"，不含质量、置信度与区间。它排在 L1 之后，**不得覆盖 v2 主榜**。

> L2/L3 都要求上游先跑起来。当期三档全空，等价于"全部走技术兜底"。

---

## 五 · 选币算法

### 5.1 两层结构

```
┌─ 类别层（季度） ─────────────────────────────┐
│ k_class = 1 + rel_delta["CRYPTO"]   ，仅当 band.hit 含 "CRYPTO" │
│ 否则 k_class = 1.0（带宽内不动）                              │
│ 夹紧 [0.7, 1.3]                                              │
└──────────────────────────────────────────────┘
                     ↓
┌─ 币种层（每轮 poll） ────────────────────────┐
│ ranked = 分级分组：级序 L1→L0.5→L2→L3→None，组内 V 降序，None 组原序 │
│ k_coin = clamp(1 + ρ × V_coin, 0.8, 1.2)，ρ 先验 0.2          │
└──────────────────────────────────────────────┘
                     ↓
        per_coin_budget ×= (k_class × k_coin)
```

### 5.2 参数（`config/.env.v15`）

| 键 | 默认 | 说明 |
|---|---|---|
| `V15_SELECT_MODE` | `off` | **单一枚举，唯一的总开关**：`off` / `shadow` / `on` |
| `V15_CYCLE_ALLOC_ENABLED` | `false` | 子开关：类别层系数是否参与。**仅在 `mode != off` 时有意义** |
| `V15_VALUATION_RANK_ENABLED` | `false` | 子开关：币种层排序是否参与。**仅在 `mode != off` 时有意义** |
| `V15_VALUATION_BUDGET_RHO` | `0.2` | 币种层预算系数斜率 ρ |
| `V15_CLASS_BOUND_MIN` | `0.7` | 类别系数下界 |
| `V15_CLASS_BOUND_MAX` | `1.3` | 类别系数上界 |
| `V15_ALLOC_PLAN_PATH` | 默认路径 | 覆盖用 |
| `V15_VALUATION_SNAPSHOT_DIR` | 默认路径 | 覆盖用 |
| `V15_ALLOC_MAX_AGE_DAYS` | `100` | 周期产物过期阈值 |
| `V15_VALUATION_MAX_AGE_DAYS` | `3` | 估值快照过期阈值 |

**`mode` 是唯一总开关，子开关只在 `mode != off` 时被读取**（评审 P1-7）：

| `mode` | 行为 | 读取上游 | 写影子日志 | 变更下单 |
|---|---|---|---|---|
| `off` | 完全不读上游，**字节等价基线** | ❌ | ❌ | ❌ |
| `shadow` | 读上游、算系数与排序，**只写日志** | ✅ | ✅ | ❌ |
| `on` | 读上游、按 `*_ENABLED` 施加系数与排序 | ✅ | ✅ | ✅ |

- `mode=off` 时两个 `*_ENABLED` 的取值被**忽略**（不是"与关系"，避免"开了子开关但总开关关着"的四态混淆）
- 启动时校验：`mode=off` 且任一 `*_ENABLED=true` → 打 WARN 并打印"子开关被忽略"

### 5.3 排序规则：分级分组（易错点）

```python
TIER_ORDER = {"L1": 0, "L0.5": 1, "L2": 2, "L3": 3, None: 4}

def sort_key(c):
    tier = TIERS.get(c)                    # 每币只命中一级，见 §4.3
    v = V.get(c)
    return (
        TIER_ORDER[tier],                  # ① 级序：组间只比级，不比分数
        -v if v is not None else 0.0,      # ② 组内：V 降序（同源同尺度，可比）
        COINS.index(c),                    # ③ 同分/缺失：回落原书写序，保证 stable
    )

ranked = sorted(COINS, key=sort_key)
```

三条不可省的保证：

1. **组间不比较分数**——`TIER_ORDER` 是第一排序键，所以 L0.5 组的 0.95 不会越过 L1 组的 0.10。
2. **组内才比较 `V`**——同组同口径，`V` 可直接比大小。
3. **`None` 组按原索引**——`v is None` 时第二键恒为 `0.0`，全部落到第三键，等价于原书写序（fail-open 语义与 §5.4 一致）。

**反模式（禁止）**：

```python
# ❌ 单一 V 排序：把不同口径的分数混排，结论无统计意义（评审 P0-1）
ranked = sorted(COINS, key=lambda c: (V.get(c) is None, -(V.get(c) or 0.0), COINS.index(c)))
```

同一份上游快照重复调用 10 次，`ranked` 必须逐元素相等（AC-A2）。

### 5.4 技术兜底（用户口径：缺失基本面时用原有技术指标）

- 兜底**不是**"把技术分拿来重排"，而是**回到原书写序**（`COINS` 原样）——这是唯一能保证 `mode=off` 与"上游全空"字节等价的路径。
- 若后续确实需要"技术分重排"，单列开关 `V15_TECH_SORT_ENABLED`，默认 `false`，且**不计入本 SPEC 的验收**（它是 V15 自身的改造，不是周期/估值接入）。

> 这一条是我对用户口径的收窄解释，理由：把 `conf` 拿来做横截面排序会**改变现有开仓顺序**，属于策略行为变更，必须独立评审，不能混在"数据接入"里偷偷发生。若用户需要"缺失时就按技术分排"，请确认，我再改口径。

### 5.5 生效范围

| 路径 | 是否受本方案影响 |
|---|---|
| 开仓遍历顺序 | ✅ 仅当 `VALUATION_RANK_ENABLED=true` 且估值可用 |
| 开仓 `per_coin_budget` | ✅ 乘 `k_class × k_coin` |
| **已持仓敞口** | ❌ **不收缩**（见下方硬声明） |
| 加仓（`execute_addon` / 加仓网格） | ❌ 不受影响 |
| 止盈 / 止损 / 超时离场 | ❌ 不受影响 |
| 币池准入（剔除） | ❌ 不受影响 |
| `MAX_CONCURRENT_POSITIONS` | ❌ 不受影响 |

#### 5.5.1 硬声明：周期系数**只影响增量，不收缩存量**（评审 P0-2）

`k_class` / `k_coin` 只乘在**开仓那一刻**的 `per_coin_budget` 上。已持仓的币：

- **不减仓**：不会因类别目标下调而平掉部分仓位；
- **不降加仓档位**：ADDON1–4 的 5%/10%/20%/35% 与 8% 档距完全不变；
- **不因估值转贵而提前离场**：离场仍走原有 TP / 超时 / regime 路径。

因此可能出现：Tab2 显示「CRYPTO 目标 10.976%」，而账户实际敞口仍是 5 仓满载。**这不是 bug，是本方案的已知边界**。

要让周期层能收缩存量，需要改动加仓与离场路径（与"不接止损"口径交叉），**必须另开 SPEC**，不在本次范围。

Tab2 的 P2 区块必须常驻一行固定文案：**「参考配额，仅影响新开仓，不收缩已持仓」**。

### 5.6 整体高估收缩（评审 P1-5）

`k_coin` 下界 0.8 意味着：即使所有币 `V < 0`（全市场比自身历史贵），最贵的币仍会拿 80% 预算开仓。缺一条"整体高估时收缩"的语义。

**补一条（默认开启，可关）**：

```
mean_V = mean(V over 有值的 COINS)          # 仅统计 tier != None 的币
if mean_V < -0.3:                            # 整体偏贵
    k_global = 0.7                           # 全体再打 7 折
    degraded.append("overall_expensive")
else:
    k_global = 1.0

final_multiplier = clamp(k_class, 0.7, 1.3) × k_coin × k_global
```

- 有值的币 < 3 个时**不触发**（样本不足，`mean_V` 不可靠），记 `insufficient_for_mean`
- 触发时影子日志必须记 `mean_V` 与 `k_global`，便于事后归因
- 关闭开关：`V15_OVERALL_EXPENSIVE_GUARD=false`
- 与 `MAX_POSITION_PCT=0.60` / `MIN_MARGIN_USD=30` 的夹紧顺序：先乘 `k_global`，再走原有夹紧

> 这不是"择时清仓"，只是"整体贵时少买"。它不改变持仓，也不产生卖出信号。

---

## 六 · 接入点（精确到行）

| # | 文件 | 位置 | 改动 |
|---|---|---|---|
| I1 | 新增 `lib/allocation_reader.py` | — | 读 `allocation_plan.json`，返回 `k_class` + 快照摘要；异常一律返回 `1.0` + `degraded` |
| I2 | 新增 `lib/valuation_reader.py` | — | 读 BDSM 快照最新文件，**只认两个键**：`valuation_v2.composite.undervalued_score`（L1）与**顶层** `market_cap_percentile.items[]`（L0.5，键路径不得写成 `sector_valuation_summary.market_cap_percentile`）；校验 `market_cap_percentile.schema == "market_cap_percentile.v1"`，不符则该级整体跳过并记 `schema_mismatch`；返回 `{coin: (tier, V)}` + `as_of` + `degraded` |
| I3 | 新增 `lib/coin_ranker.py` | — | 纯函数：`rank_coins(COINS, V, TIERS) -> list[str]`（§5.3 三级排序键）、`budget_multiplier(V_coin, k_class) -> float`；**无 IO，可单测** |
| I4 | [v15_trader.py:4325](../core/v15_trader.py#L4325) | `for coin in COINS:` | 改为 `for coin in _iterate_coins()`，内部按 `V15_SELECT_MODE` 决定顺序 |
| I5 | [capital_manager.py](../lib/capital_manager.py#L350) | `calculate_per_coin_allocation` 末尾 | 新增可选入参 `budget_multiplier=1.0`，在返回 `per_coin_budget` 处相乘；**默认 1.0，老调用方不变** |
| I6 | [v15_trader.py](../core/v15_trader.py) 开仓分支 | 调用 `calculate_per_coin_allocation` 处 | 传入 `budget_multiplier=k_class × k_coin` |
| I7 | `.env.v15` | — | 新增 §5.2 的 10 个键，`V15_SELECT_MODE` 默认 `off` |
| I8 | 新增 `3.1-FRONTEND/src/app/api/trading-ranking/cycle-valuation/route.ts` | — | BFF：`execFile(python, scripts/v15_cycle_valuation.py)`，FAIL-OPEN 返回 503 + `degraded:true`，与现有 `today/route.ts` 同构 |
| I9 | 新增 `3.1-FRONTEND/scripts/v15_cycle_valuation.py` | — | 只读两个 JSON（`allocation_plan.json` + BDSM 快照），输出 §6.1 的 P2/P3 契约；**零统计重算**，只做字段透传与降级标记 |
| I10 | `3.1-FRONTEND/src/app/dashboard/ranking/page.tsx` + 新组件 `CycleValuationPanel.tsx` | — | 页内引入双 Tab；**`router.replace` 必须保留既有 query（`symbol` / `entry` 等），只增删 `tab`**（评审 P1-1：`PrefillOrderBanner` 依赖 `entry`，丢失即打断一键入场） |
| I11 | **外部依赖工单**（11 域 `bdsm_snapshot_writer.py`，**不属本 SPEC 分期**） | — | 快照顶层新增 `market_cap_percentile` 键（§4.3 契约）；本 SPEC 只声明依赖 + 提供缺失降级，**实施与验收由 11 域 owner 负责**（评审 P0-3） |
| I12 | **复用** `3.1-FRONTEND/src/app/api/cycle/theory/route.ts`（不改） | — | Tab2 的 P1「四周期结果」直接调用该 API，不重读 62 域产物、不自建聚合 |
| I13 | `data/shadow/select_*.jsonl` 新增 `tech_conf` / `tech_tier`（**不新增产物**） | — | 供 P4「技术指标排名」展示；字段只读不回流决策（§6.1 约束 2） |
| **I14** | **扩展既有** `14-V15经典马丁策略/lib/v15_api_server.py` 的 `GET /api/v15-ct/decisions`（**不新增路由/产物**） | — | v0.2：币集合改读动态币池（`coin_pool_loader`），响应补 `tier` / `trend_signal` / `fib_zone` / `boll_signal`，进程内 TTL 缓存 300s、并发 4；供 P4 在影子日志缺失时回落（A24） |

硬约束：I1/I2/I3 只读文件，**不 import 11 域或 40 域任何 Python 模块**（B-001）；不新增 `sys.path.insert`（B-003）。I9 同理——它只读 JSON，不复用 11/40 域代码。

**前端 Tab 结构（用户决策 2026-12-21）**

```
/dashboard/ranking                       ← 一级导航不变（id=ranking，label=今日热门资产）
├── ?tab=ranking        （默认）Tab1「今日热门资产」= 现有 Top10 + 品类筛选 + RankingMonitor（原样搬入）
└── ?tab=cycle-valuation       Tab2「周期估值策略」= 新增，数据源 /api/trading-ranking/cycle-valuation
```

- Tab 总数：**0 → 2**（原页无 Tab，本次引入 Tab 容器，非"仅加一项"）
- 一级导航项：**不变**（仍 1 个入口）
- URL 同步用 `router.replace(..., { scroll: false })`，非法 `tab` 回落 `ranking`

#### 6.1 Tab2 展示契约（**只展示四块核心数据，各取前五**）

用户决策（2026-12-21）：Tab2 不展示内部系数/对账细节，只展示**四个 Top5 区块**。

| 区块 | 编号 | 内容 | 数据来源 | 条数 | 当期可用性（实测） |
|---|---|---|---|---|---|
| **四周期结果** | `P1` | 4 层周期 `cycle` / `phase` / `phase_from` / `phase_to` / `method` / `evidence_level` | **`GET /api/cycle/forecast`** 的 `phases[]` | 4（全量） | ✅ **已可用（2026-12-21 核实）**：`cycle_forecast.json` `status=ok`、`degraded=[]`，`phases` 四层齐备（`counts_weight=false`、`direction=null`） |
| **资产类别推荐** | `P2` | `asset_map[]`（cycle×phase→asset/label/claim）+ `allocation` 摘要 | **`GET /api/cycle/forecast`** 的 `asset_map` + `allocation`；缺该 API 时回落 `allocation_plan.json` | **Top5**（按 `rel_delta` 降序） | ✅ 已可用：`asset_map` 有值（`evidence_level=C`、`apply_scope=display_only`）；`allocation` 含 `saa_version`/`prior_level` |
| **估值模块排名** | `P3` | 币 / `tier` / `V` / `percentile` | 快照 `valuation_v2` + `market_cap_percentile`（方案 A） | **Top5**（分级分组后取前 5） | ❌ L1 全 disabled；`market_cap_percentile` 键未落地（P0a） |
| **技术指标排名** | `P4` | 币 / `tech_conf` / `tech_tier` / 命中的主指标 / `source` | **① 首选** `data/shadow/select_*.jsonl`（`tech_conf`/`tech_tier`）；**② 回落** 14 域 `GET /api/v15-ct/decisions`（HTTP 只读，池内币实时技术分，TTL 300s，映射 `confidence→tech_conf`、`tier→tech_tier`、`trend_signal｜action→tech_main`）；币集合取 `data/v15_coin_pool.json` 的 `pool` | **Top5**（按 `tech_conf` 降序） | ✅ **v0.2 可用**：云端正态 `V15_SELECT_MODE=off` 无影子日志 → 走 ②；两源都不可用则 `reason=tech_api_unavailable` 并显示原因码 |

**四条硬约束**

1. **P1/P2 走 `/api/cycle/forecast`，不重读 62 域产物**。契约 `cycle_forecast.consumer v1.0.0` 已明确 `3.1-FRONTEND` 为允许 consumer（`mode=http`, `fail_open=true`），V15 前端直接消费即可。
2. **P4 只展示，不参与决策**。`tech_conf` 仅用于排行展示，**不得**回流到 §5.4 的排序（排序口径仍是 §5.3 分级分组 + 原序兜底）。要让它参与排序必须另开决策。
3. **P3 取前五前先做分级分组**（§4.3），且 `None` 组不进入 Top5（无值不排行）。
4. **`direction` 一律不展示**。四周期 `phases[].direction` 恒为 `null`（契约 `forbidden`），前端硬编码 `null`，不显示箭头。

#### 6.2 消费者登记（**打通的前置**，2026-12-21 核实）

契约 `62-周期理论研究/config/cycle_forecast_consumer_contract.v1.json`（v1.0.0）的 `access[]` 白名单：

| consumer | mode | allowed | 说明 |
|---|---|---|---|
| 3.1-FRONTEND | http `/api/cycle/forecast` | ✅ | 前端可直接调用 |
| 62 / 40 | file_read / file_write | ✅ | 定义与唯一生产者 |
| 15-监控告警 | any | ❌ | 不接入，继续直读 `allocation_plan.json` |
| 23 / 11 / 6 / 42 / 43 / 50 | any | ❌ | 禁止 import / 读文件 / 经 API 间接消费 |
| **other（含 14 域）** | http/adapter | ❌ | **需先向 62 登记消费者与用途，再由 62/40 提供只读适配** |

**对本 SPEC 的影响（两种形态，必须选一）**

- **形态 A（推荐，零登记）**：**V15 后端不读 `cycle_forecast.json`**，类别层继续读 `allocation_plan.json`（与 15 域同口径，未在禁止名单）；四周期与 asset_map 只由**前端**经 `/api/cycle/forecast` 展示。前端消费 ≠ V15 后端消费，故不触发登记。
- **形态 B**：V15 后端要用 `cycle_forecast.json` 的 `allocation`（更完整）→ **必须向 62 登记 14 域 consumer**，由 62/40 提供只读适配后再接入。

> 本 SPEC 按**形态 A** 落地（`allocation_plan.json` 已够算出 `k_class`）。若后续要升级为形态 B，需 62 域出具适配并在其契约里登记 14 域。

**契约禁止项（已内化为本方案的 forbidden）**

`direction != null`、`price_target`、`expected_return`、`point_turn_prediction`、`asset_map → allocation 因果推导`、`counts_weight=true` 窗口——六项在 V15 侧一律不得出现。

**降级展示规则（不隐藏区块）**

| 区块状态 | 展示形态 |
|---|---|
| 上游产物缺失 | 区块保留，显示"未生成"+ 缺失原因码；**不折叠、不空白** |
| 有产物但无值 | 显示"无数据"，并说明是"上游未启用"还是"覆盖不足" |
| 部分可用 | 只渲染有值的行，并在区块底部标 `n/total` |

---

## 七 · 降级矩阵（FAIL-OPEN）

| 条件 | `k_class` | `V_coin` | 顺序 | 记录 |
|---|---|---|---|---|
| `V15_SELECT_MODE=off` | 1.0 | 未读取 | 原序 | — |
| `allocation_plan.json` 不存在 | 1.0 | — | — | `alloc_missing` |
| `schema != allocation_plan.v1` | 1.0 | — | — | `alloc_schema_unsupported` |
| `generated_at` 超 100 天 | 1.0 | — | — | `alloc_stale` |
| `band.status != "inside_band"` 但 `hit` 不含 CRYPTO | 1.0 | — | — | `alloc_no_trigger` |
| 快照目录不存在 | — | 全部 `None` | 原序 | `val_no_snapshot` |
| 最新快照 JSON 损坏 | — | 全部 `None` | 原序 | `val_snapshot_invalid`（**不回退旧日期**） |
| 全部币 `status=disabled` | — | 全部 `None` | 原序 | `val_all_disabled` |
| 部分币可用 | — | 可用者有值 | 有值者前、缺失者后（原序） | `val_partial` |
| 快照超 3 天 | — | 全部 `None` | 原序 | `val_stale` |

**验收口径**：`mode=off` 与"上游全空"两种情形下，`COINS` 序列与 `per_coin_budget` 必须与接入前**逐字节相等**（AC-A1）。

---

## 八 · 影子日志与可审计

每轮 poll 写一行 NDJSON 到 `data/shadow/select_<YYYYMMDD>.jsonl`：

```json
{"ts":"2026-12-21T02:00:00+08:00","quarter":"2026-Q4","band":"inside_band",
 "k_class":1.0,"alloc_as_of":"2026-12-20T18:43:00+08:00",
 "val_as_of":"2026-12-20",
 "tier_groups":{"L1":["BTC"],"L0.5":["ETH","SOL"],"L2":[],"L3":[],"none":["UNI","LINK","ZEC","HYPE"]},
 "coins":[{"c":"BTC","tier":"L1","V":0.42,"k":1.084,"orig_idx":0,"ranked_idx":0},
          {"c":"ETH","tier":"L0.5","V":0.618,"k":1.124,"orig_idx":1,"ranked_idx":1},
          {"c":"UNI","tier":null,"V":null,"k":1.0,"orig_idx":3,"ranked_idx":3,"reason":"no_series"}],
 "degraded":["val_all_disabled"],"mode":"shadow"}
```

`tier` 与 `tier_groups` 都是**必填**：没有它就无法事后判断"这次排序是按什么口径排的"，也无法做 P0-1 的回归验证（AC-A2）。

用途：①证明接入真实发生（不是"配了开关但没跑"）；②提供 §2 的 P1/P2/P3 归因数据；③云端与本地口径一次性比对。

---

## 九 · 验收标准（机器可判定）

| AC | 判据 |
|---|---|
| A1 | `V15_SELECT_MODE=off` 与上游全空时，`COINS` 序列、`per_coin_budget`、订单参数与基线逐字节相等 |
| A2 | 分级分组排序：①同快照重复调用 10 次 `ranked` 逐元素相等；②任一 `tier=L1` 的币，无论 V 多低，都排在所有 `tier=L0.5` 币之前（组间不比分数）；③同组内 V 严格降序；④`tier=None` 组保持原书写序 |
| A3 | `k_coin ∈ [0.8, 1.2]`、`k_class ∈ [0.7, 1.3]`、乘积后的 `per_coin_budget ≤ TOTAL_BUDGET × MAX_POSITION_PCT` |
| A4 | 加仓路径 `git diff` 为空（`execute_addon` / `_check_addon_grid_status` / 加仓档位） |
| A5 | 止损路径 `git diff` 为空（OCO、regime 止损、超时离场、FIX-B 硬闸） |
| A6 | 代码中不存在对 `allocation["direction"]` 的读取（grep 断言） |
| A7 | 运行期不写任何上游文件：以只读模式打开，单测断言 `open(..., "w")` 未命中上游路径 |
| A8 | 降级矩阵 9 条各有一个单测，`degraded` 码与表一致 |
| A9 | 影子日志字段齐全率 100%，`degraded` 可解释每次降级 |
| A10 | 当期实盘 `/api` 与订单 `tag` 无新增、无改动 |
| A11 | 回测 S0/S1 同数据同参数可复现（同一 `run_hash`） |
| A12 | `/dashboard/ranking` 页内 Tab 数为 2，一级导航项数不变；`?tab=cycle-valuation` 可深链；非法 `tab` 回落 `ranking`；**Tab1 等价性按"文案集合 + 数据源 URL + 请求频率 + 交互行为"四项判定**（允许外层容器包裹，不要求 DOM 逐字节相同） |

---

## 十 · 影子期与对照实验

| 组 | 定义 |
|---|---|
| **S0** | 现网 V15（`COINS` 书写序，预算无系数）——基线 |
| S1 | 周期类别系数 + 估值排序 + 预算系数（`mode=on`） |
| S2 | 仅估值排序（`CYCLIC_ALLOC=false`） |
| S3 | 仅类别系数（`VALUATION_RANK=false`） |

- 冻结量：`V15_COINS`、`MAX_CONCURRENT_POSITIONS`、加仓/TP 参数、数据窗口完全一致
- **回测前置门禁（评审 P1-3，必须先过）**：先证明能重建 ≥180 天 PIT（point-in-time）`market_cap_percentile` 序列。
  - 做法：用 `mm_metrics` 的**历史逐日** `market_cap` 计算任意时点分位，禁止用当前快照回填历史（前视偏差）
  - **通过判据**：随机抽 5 个历史交易日的 PIT 分位与当日真实快照分位差 ≤ 5pp
  - **不通过** → P2 整体降级为「当期前向影子观察」，**删除** S1/S2/S3 的对比声明，不得用不可执行的实验当准入依据
- 影子期：`mode=shadow` 至少 4 周，只对账不改行为；`degraded` 出现率 > 30% 视为未接通，不得转 `on`

---

## 十一 · 分期

| 阶段 | 内容 | 前置 | 门禁 |
|---|---|---|---|
| **P0a** | **外部工单**：11 域快照新增 `market_cap_percentile` 键（方案 A 的唯一跨域前置，**不属本 SPEC 分期**） | 11 域 owner 同意 | A18 + 快照 schema 校验 |
| **P0b** | `lib/allocation_reader.py` + `valuation_reader.py` + `coin_ranker.py` + 单测（含 9 条降级、L0.5 歧义判定、§5.6 高估收缩） | — | A1/A2/A3/A6/A7/A8 |
| **P0c** | `select_*.jsonl` 新增 `tech_conf` / `tech_tier` 字段（**v0.2：未接入前由 I14 的 v15-api 实时决策兜底**） | P0b | A22 / A24 |
| **P1** | 前端 Tab2「周期估值策略」上线（**先只读展示 4 块 Top5**，含降级态；不改 V15 下单行为） | P0b（P0a/P0c 可缺，缺则对应区块走空态） | A12/A17/A19/A20/A21/A23 |
| **P1b** | `V15_SELECT_MODE=shadow` 上线，影子日志跑 4 周 | P0b | A9 + §2.3 L-A |
| **P2** | 本地回测 S0–S3（**须先过 PIT 序列前置门禁**） | P0b + PIT 门禁 | A11 + §2.3 L-B |
| **P3** | `mode=on` 接入开仓顺序与预算系数（先排序，后系数，两步） | P1b、P2 | A3/A4/A5 |
| **P4** | 补齐各大类资产标的（GOLD→XAUT、US_EQ→代币化 ETF 等）后，类别层才有真实份额可分配 | 用户另行决策 | 新开 SPEC |

> P1（前端）与 P1b（影子）可并行：前者只读、不改下单；后者改 V15 但只写日志。两者都不改变实盘行为，因此谁先上线都不引入回归风险。

> **P4 是让本方案真正成立的钥匙**：当期 V15 只交易 CRYPTO 一类，`k_class` 恒等价于 1.0（单类别归一化后份额无相对性），周期层结构上无法发力。所以 P3 上线后能观测到的效果**只来自估值排序**，这一点必须在评审时讲明。

---

## 十二 · 风险

| # | 风险 | 处置 |
|---|---|---|
| R1 | 把"排序"误当"提高胜率" | §2.3 准入线含收益/回撤双约束，P2 不过则不启用 |
| R2 | 历史估值快照缺失 → 回测无法验证估值排序 | **先过 §10 的 PIT 前置门禁**（抽 5 个历史日，分位差 ≤5pp）；不可得则 P2 降级为"当期前向影子"，不得用未来数据、不得声称已做对照实验 |
| R3 | 当期估值全 `disabled`，验收时"看起来没接上" | 以 §8 影子日志的 `val_tier=none` + `degraded=val_all_disabled` 作为"已接但上游无值"的证据，区分"未接线"与"上游无数" |
| R4 | 周期产物 `acknowledged_by=null`（未签署参考值） | 不参与计算，只记日志；`prior_level=P1` 不进权重 |
| R5 | 跨域治理争议（62 契约 allow-list） | 只读 40 产物、不读 62 契约、不写任何上游；评审时单列"契约兼容性结论"待签 |
| R6 | 排序改变开仓顺序 → 名额被"便宜币"先占，可能长期不买 BTC | 保留 `k_coin` 下限 0.8（不封杀）；A9 影子期对比 S0/S2 的名额分布 |
| R7 | 估值分位滞后（市值序列低频） | 新鲜度 3 天硬阈值；过期即 `None`，不用旧值 |
| R8 | 加仓深度变化被误判为本方案效果 | A4 断言加仓路径 diff 为空；回测按 §2.2 P1 归因 |

---

## 十三 · 上游可用性修复方案（三级回落全部落空的对策）

> 起因：三图评审指出「L1/L2/L3 实测全空，兜底原序在生效」。本章把每一级的**断点位置**钉到代码与数据，并给出分阶段修复路径。
> 核心原则：**V15 不能替上游修数据**。V15 侧只做"选哪一级、怎么降级"，上游能不能亮由各域 owner 决策。

### 13.1 断点定位（2026-12-21 实测，非推断）

| 级 | 现象 | 断点 | 性质 |
|---|---|---|---|
| L1 | 10 币 `valuation_v2.status=disabled`，`composite={}` | `bdsm_snapshot_writer.py:183` `_valuation_v2_enabled()` 读 `ENABLE_VALUATION_V2`，环境变量未设为真 → 走 `degraded=["v2_not_enabled"]`（`:218`） | **单点开关**，一行环境变量 |
| L2 | `sector_valuation_summary.waterlines=[]`、`top_opportunities=[]` | 开关默认是开的（`ENABLE_SECTOR_VALUATION`/`ENABLE_SECTOR_WATERLINE`/`ENABLE_UNDERVALUED_SCAN` 默认 `"1"`），编排器 **import 成功、`run()` 成功返回 `SectorValuationResult`**，但 `waterlines=0`、`top_opportunities=[]` → **输入数据为空，不是开关、不是异常** | **数据底问题**，与 L1 同源 |
| L3 | `runtime/coin_fundamental_shadow.jsonl` 不存在 | 全仓搜索：除单测与架构图引用外，**无 cron / launchd / 中台 trigger 调用** `coin_fundamental_ranker` | **从未被调度** |
| L2 的输入 | `valuation_inputs={}`（空 dict） | `bdsm_snapshot_writer.py:1569-1591`：`valuation_inputs` 从 `valuation_v2.normalized_revenue.freshness.{fees,holder_revenue}` 抽取 → v2 关 → `normalized_revenue` 空 → `valuation_inputs` 空 | **L2 是 L1 的下游** |

**结论**：三级不是三个独立故障，而是 **一个开关（L1）+ 一个从未接线（L3）+ 一份数据底（L2 跟随 L1）**。

### 13.2 一条被漏掉的可用路径（实测今天就能出值）

`coin_fundamental_valuation_query.query_valuation_percentile()` 走 19-DAL `mm_metrics.market_cap` 序列算分位，**当前实跑结果**：

| 币 | 分位 pct ∈ [0,100] | 判读 |
|---|---|---|
| BTC | 9.48 | 历史低位 |
| ETH | 19.12 | 偏低 |
| SOL | 12.70 | 偏低 |
| UNI | 22.25 | 偏低 |
| ZEC | 2.77 | 极低位 |
| HYPE | 60.45 | 偏高 |
| **LINK** | **50.00** | **中性值 = 疑似无数据，不可当"估值居中"用** |

这条路径**不在 BDSM 快照里**（快照 v2 关着），但底层序列是活的。据此新增一级：

**L0.5 市值分位（新增，应急兜底）**

```
pct = query_valuation_percentile(coin)          # [0,100]，来自 mm_metrics.market_cap
V   = clamp((50 - pct) / 50, -1, +1)            # 大 = 相对便宜
可用性判定：必须同时满足 序列行数 >= 180 且 覆盖窗口 >= 90 天 且 pct != 50.0
若 pct == 50.0 且无法证明覆盖充分 → V = None（视为无数据，不得当"居中"）
```

- **优点**：不依赖任何开关、不依赖 v2 协议、不依赖 ranker 调度；6/7 币今天有值。
- **缺点（必须写进免责）**：它只回答"贵/便宜"，**不回答"好不好"**；单一维度、无质量门控、无置信区间。定位是**应急兜底**，不是长期口径。
- **语义陷阱**：`50.0` 既可能是真中位也可能是无数据。估值 SPEC 明令"禁止把旧 `valuation_percentile=50` 映射成 v2 估值"，本条同样遵守：无法证明覆盖充分时一律 `None`，绝不填 0。

### 13.3 四条路径的来源矩阵（修复取舍）

| 级 | 来源 | 今天可用 | 修法 | 需谁决策 | 代价 / 风险 | 语义强度 |
|---|---|---|---|---|---|---|
| **L0.5** | 19-DAL `mm_metrics.market_cap` | **✅ 6/7 币** | V15 侧只读（见 15.4）；或请 11 域写进快照 | 19 域只读契约确认 | 低。只读、无开关、无协议 | 弱：仅"贵便宜" |
| L1 | BDSM `valuation_v2.composite` | ❌ | 设 `ENABLE_VALUATION_V2=1` + 确认 `fees`/`holder_revenue` 已落库 | **11 域 owner**（V15 禁改） | 中。协议 H1/H2/H3/H7/H9 未批准，产出的仍是 shadow 值 | 强：多方法 + 质量门控 + 区间 |
| L2 | 板块 `opportunity_score` | ❌ | 跟随 L1：`valuation_inputs` 有值后 `waterlines` 自然非空；若仍空，需诊断 `sector_valuation_orchestrator` 的赛道过滤条件 | 11 域 | 低（副产品） | 中：含龙头动量 |
| L3 | `coin_fundamental_ranker` S/A/B/C | ❌ | 挂调度（本地 launchd / 云端 systemd），日频；产物落 `scripts/runtime/coin_fundamental_shadow.jsonl` | 11 域 | 中。需先验证 4 个信号模块的数据可得性，否则全 B 等于中性 | 中：含基本面质量 |

### 13.4 L0.5 在 V15 侧的实现方式（**已定：方案 A**，用户决策 2026-12-21）

| 方案 | 做法 | 合规性 | 代价 |
|---|---|---|---|
| **A（已选定）** | 11 域把市值分位写入 BDSM 快照顶层新键 `market_cap_percentile`，V15 只读该键 | ✅ 零跨域 import；符合"V15 只读 JSON 产物"架构（§3.3） | 需 11 域一次改动（P0a）+ 产物键变更（11 域需走自己的三图门禁） |
| B（否决） | V15 直读 19-DAL 自己算分位 | ⚠️ 需 19 域正式只读契约；V15 要自维护分位算法 | 不采用 |

**11 域交付物（P0a 的验收对象）**

1. `bdsm_snapshot_writer.py` 增加 `market_cap_percentile` 构建步骤，字段严格按 §4.3 契约：`symbol` / `percentile` / `samples` / `window_days` / `as_of`。
2. **无数据必须写 `percentile: null`**，不得沿用 `query_valuation_percentile` 的 50.0 FAIL-OPEN 返回值。
3. `samples < 180` 或 `window_days < 90` 的币，`percentile` 也写 `null`（V15 侧不重复判断，但保留兜底）。
4. 幂等：同一交易日重复生成快照，`market_cap_percentile` 内容一致。
5. 快照 schema 版本号递增，并在 11 域自己的变更记录里登记。

**V15 交付物**：`valuation_reader.py` 只读该键；缺失该键时整级跳过（等同 L0.5 不可用），**不得回落到直读 DAL**。

**P0-3 的边界限死（评审结论，必须遵守）**

1. **不得修改 `query_valuation_percentile` 的返回值语义**。它的 50.0 FAIL-OPEN 是既有契约，`coin_fundamental_phase_classifier` 等消费方依赖它。
2. 11 域只允许在**快照构建侧**新增旁路判定：拿到原始序列的 `samples` / `window_days`，据此决定写 `null` 还是数值；**不改函数本身**。
3. 快照侧若判不出覆盖度，写 `null`（宁可缺，不可假）。
4. 本 SPEC **不排 11 域工期、不认领 11 域验收**；`P0a` 是外部工单，未完成时 L0.5 整级不可用，属预期降级。

**禁止**：V15 `from force_vector.coin_fundamental_valuation_query import ...`——跨域 import 其他域 `scripts/` 内部模块违反工程护栏 B-001。

### 13.5 分阶段修复步骤（每步都有可判定出口）

| 步 | 动作 | 出口判据 | 归属 |
|---|---|---|---|
| S0 | **云端复核**：在 `43.160.201.117` 上重跑本页全部诊断（本地快照来自 `com.dreambuddy.dbsync` 只读副本，本地缺数据不代表云端缺） | 得到云端版 §15.1 表 | 云端 |
| S1 | 查 `fees` / `holder_revenue` 两通道的落库量与窗口 | 每币 ≥180 天 → L1 可点亮；否则 v2 打开了也只会 `insufficient` | 11 域只读 |
| S2 | **L0.5 落地**（方案 A 或 B 二选一） | 7 币中 ≥5 币有非中性 `V`，且 LINK 类中性项被正确判为 `None` | V15 + 11/19 域 |
| S3 | 若 S1 通过：云端设 `ENABLE_VALUATION_V2=1`，跑一次快照 | `valuation_health.coverage_ratio > 0` 且 `composite_allowed` 计数 > 0 | 11 域 owner |
| S4 | L2 自动跟随 S3 复查 | `waterlines` 非空 或 有明确"为何无赛道"的诊断码 | 11 域 |
| S5 | L3 挂调度（**最后做**） | `coin_fundamental_shadow.jsonl` 日更，且非全 B | 11 域 |

**优先级理由**：S2（L0.5）用最低代价让"排序"从空转变成有值，是唯一能在本期交付前完成的一步；S3/S4 动的是 11 域生产开关与未批准协议，需 owner 决策；S5 与 L0.5/L1 语义重叠，边际收益最低。

### 13.6 不建议的做法（反模式）

| 反模式 | 为什么不行 |
|---|---|
| 为了让 V15 有数据，在 V15 里改 `ENABLE_VALUATION_V2` | 越权：开关属 11 域；且打开后若无数据底，只是把 `disabled` 换成 `insufficient`，问题没解决 |
| 把 `pct=50.0` 当"估值居中"参与排序 | 会把"无数据"伪装成"中性便宜贵"，比缺失更危险（估值 SPEC 明令禁止） |
| V15 内 `import` 11 域模块算分位 | 违反 B-001；且把 11 域内部实现变成 V15 的隐式依赖 |
| 用 `sector_valuation_summary` 的空数组当"市场无低估机会" | 空数组语义是"未产出"，不是"没有"——必须区分 `not_emitted` 与"真无机会" |
| 为凑够排序样本，把未注册/小市值币塞进币池 | 与 `is_martin_safe` 冲突，绕过马丁风控 |

### 13.7 本章验收（追加到 §9）

| AC | 判据 |
|---|---|
| A13 | `V=none` 的币在影子日志里 `reason` 字段非空（区分 `no_series` / `neutral_ambiguous` / `stale`），不允许静默置 0 |
| A14 | 若采用 L0.5，`pct=50.0` 且覆盖不足的币必须出现在 `V=None` 集合，且不得进入排序前段 |
| A15 | 分级分组：级序恒为 `L1 < L0.5 < L2 < L3 < None`；影子日志 `tier` 与 `tier_groups` 必填；任一跨级比较（用不同 tier 的 V 直接比较大小）在代码中不可达 |
| A16 | 云端 S0 复核结论与本地不一致时，以云端为准，本地快照标注 `local_replica=true` |
| A17 | `/api/trading-ranking/cycle-valuation` 两个上游都缺失时返回 503 + `degraded:true`，前端显示降级态而非空白或 0 |
| A18 | L0.5 消费实现为**方案 A**：V15 只读快照顶层 `market_cap_percentile`，`git diff` 中不出现对 19-DAL 或 11 域模块的 import |
| A19 | Tab2 所有数值来自 API，前端零统计重算；`percentile=null` 的币显示"无数据"而非"0 或 50" |
| A20 | Tab2 恰有 4 个区块（P1–P4），顺序固定：四周期 → 类别推荐 → 估值排名 → 技术排名；P2/P3/P4 各 ≤5 行，P1 恰 4 层 |
| A21 | P1 调用的是既有 `/api/cycle/theory`，**新增 BFF 的 `git diff` 中不出现对 `theory_cycle.json` 的直接读取** |
| A22 | P4 的 `tech_conf` 只出现在展示与影子日志中，不进入 §5.3 排序键与 §5.1 预算公式（单测断言排序结果与不含该字段时逐元素相等） |
| A23 | 任一区块上游缺失时，区块**仍渲染**并显示"未生成"+ 原因码；不折叠、不空白、不补造数值 |
| **A24** | P4 数据源回落链：影子日志有 `tech_conf` → 只读影子；影子缺失/为空 → 读 14 域 `GET /api/v15-ct/decisions`（**HTTP 只读，不 import 14 域模块**），只保留 `pool` 内币种，两源都不可用 → `status=unavailable` 且 `reason` 非空、退出码仍为 0；`tech_conf` 不进入 §5.3/§5.1（A22 不变） |

---

## 十四 · 待确认事项

1. **技术兜底口径**：用户原话是"缺失基本面信息则通过原有 V15 技术指标选择最佳币种"。我按"回落原书写序（不改行为）"落笔，把"技术分横截面重排"单列为独立开关且默认关。若你要求"缺失时就用 `conf` 重排"，请确认，我改口径并新增对应 AC。
2. **`k_class` 门槛**：当期 `band.status=inside_band`，按 SPEC-62 §6「相位变化≠必须动手」，我设定"带宽未触发则系数恒 1.0"。是否接受（否则周期层在当期就会持续施加 −8.5% 的 crypto 收缩）。
3. **P4 时间**：是否把"补齐各大类资产标的"提前到 P3 之前——不补齐，周期层就没有可分配对象（见 §11 说明）。
4. **62 契约解读**：V15 只读 `allocation_plan.json` 是否需要在 62 域正式登记一个 consumer 条目（本文按"不需要、但评审需留结论"处理）。
5. ~~**L0.5 落地方式**~~ → **已定：方案 A**（2026-12-21 用户决策），详见 §13.4。11 域需交付 `market_cap_percentile` 键。
6. ~~**是否接受 L0.5 的语义折损**~~ → **已接受**。但须在 Tab2 与免责块显式标注：L0.5 只回答"贵/便宜"，排在 v2 主榜之后，不覆盖主榜。
7. **前端 Tab 归属确认**：`/dashboard/ranking` 原为单视图（无 Tab），本次引入 Tab 容器后 Tab 总数 0→2。若你希望"不动原页结构、另开独立路由"，需改回新增一级入口方案（已按你的指示否决）。

---

## 十五 · 三图门禁（v0.2 已更新）

本 SPEC 命中强制清单 **5 项**：①新产物键 `data/shadow/select_*.jsonl`；②新产物键 `market_cap_percentile`（11 域快照，跨域）；③**新 API 路由** `/api/trading-ranking/cycle-valuation`；④**新 Tab**（`/dashboard/ranking` 内 `?tab=cycle-valuation`）；⑤跨域调用（只读 40/11 产物）。

- [x] [DESIGN-V15-周期估值选币-arch.md](./DESIGN-V15-周期估值选币-arch.md)（含 BFF 与前端节点）
- [x] [DESIGN-V15-周期估值选币-data.md](./DESIGN-V15-周期估值选币-data.md)（含 `market_cap_percentile` 键与 API 段）
- [x] [DESIGN-V15-周期估值选币-frontend.html](./DESIGN-V15-周期估值选币-frontend.html)（**v0.2 重画**：`/dashboard/ranking` 双 Tab）

顺序：**本 SPEC → 三图 → 评审 → PLAN**。

- 评审：[REVIEW-V15-周期估值选币-三图.md](./REVIEW-V15-周期估值选币-三图.md)（3 P0 + 7 P1 + 5 P2，11 项必改已全部落地，图↔SPEC 不一致已清零）
- 执行计划：[PLAN-V15-周期资产配比与估值选币.md](./PLAN-V15-周期资产配比与估值选币.md)（T0–T10，含 AC 映射与依赖图）
