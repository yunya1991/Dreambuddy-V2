# SPEC — 29 历史案例库与历史周期推演（v0.2）

> 状态：v0.2 修订（待复审）　日期：2026-12-07　归属：29-事件驱动策略系统
> 说明：文件名保留 `-v0.1` 以维持既有引用，正文版本以标题 **v0.2** 为准。
> 修订依据：`REVIEW-SPEC-29历史案例库与历史周期推演-v0.1.md`（4 条 P0 / 5 条 P1）
> 关联：`RESEARCH-历史案例库与周期推演-v0.1.md`、`SPEC-29宏观日历预期门禁-v0.1.md`、`SPEC-29-PM准确性与预期差-N4-v0.1.md`
> 定位：为“经济日历与预测市场 → 事件推演”增加**历史案例库**与**「历史周期推演」子 tab**。核心是**可校准的对照**，不是提高单次命中率。

---

## 1. 目标与非目标

### 1.1 目标

1. 把每次事件推演（方向/强度/置信度/门禁动作）与真实结果（actual/surprise/未来 1/5/20/60 日收益）落成**结构化案例**。
2. 基于当前宏观状态检索**历史相似案例**，输出未来收益的**经验分位带**；与“现状输出”并排对照。
3. 引入**周期先验**（美林四象限 + 状态转移概率），作为历史推演的第二条基线。
4. 建立**预测记录 → 结果回写 → Brier/CRPS/ECE** 的校准闭环，支持逐季调参。
5. 为 Agent 提供**确定性、带 as-of、带引用**的背景上下文；Agent 只做解释，不产生方向票。

### 1.2 非目标

- 不在 P0/P1 影响 22 域实盘开平仓；不写 `event_veto_state.json`，不修改门禁参数。
- 不用 LLM 生成任何数值、分位或概率。
- 不重复实现统计能力：事件研究/条件收益/相关性/分位统一走 54-L1 与既有 `event_study`。
- 不追求“单一预测值”；输出必须是分布/区间 + 样本量 + 置信标签。
- 不在本 SPEC 内比较 VAR/因子模型等替代框架；选择 analog 的理由与边界见 RESEARCH §3（小样本、状态漂移、抗过拟合）。

---

## 2. 术语与口径

| 术语 | 口径 |
|---|---|
| 案例 case | `(event_type, release_at, bucket)` 唯一；同一事件对不同资产桶各一条 |
| 事件窗口 | 事件时点 `T0`；结果窗 `[T0, T0+60d]`，按交易日 |
| 现状输出 current | 29 当前矩阵/PM/门禁的结果（只读引用） |
| 历史推演 analog | 历史相似案例的未来收益经验分布 |
| 周期先验 cycle | 当前象限 → 下一象限概率 + 各象限资产历史表现 |
| 校准 calibration | 预测与结果的可验证对比（walk-forward） |
| as-of | 任一特征只能使用 `available_at <= as_of` 的数据 |
| available_at | 数据**实际可得时间**（发布/采集），不是数据对应的历史日期 |
| vintage | 同一指标在某一时点的修订版本；无 vintage 的数据必须标 `revised=true` |
| embargo | walk-forward 训练/检索集与评估事件窗重叠时的隔离带 |
| primary baseline | 唯一主基线（本 SPEC 指定为 **analog**），其余仅作参考 |

**硬口径**：
- 事件研究估计窗 `[-120, -20]` 交易日，事件窗 `[0, +1/+5/+20/+60]`。
- 方向命中只有三态：`up / down / neutral`（`|CAR_20d| < 0.5%` 记 neutral）。
- 所有概率/分位必须同时返回 `n`（有效样本）与 `degraded` 原因。
- 所有验收指标必须带 **95% 置信区间**；无 CI 的百分比不得作为通过标准。
- 无 vintage 的宏观序列必须在 `meta` 标 `revised=true`，回测禁用“事后修订值”。

---

## 3. 总体架构

```
18 采集/回填 ──> 19 DAL (mm_events/mm_metrics/pm_*)
                     │
                     ▼
        29 event_case_store (案例/特征/结果)
                     │
        ┌────────────┼─────────────┐
        ▼            ▼             ▼
  cycle_regime   analog_forecast  forecast_calibration
        │            │             │
        └────────────┴──────┬──────┘
                            ▼
                 cycle_snapshot.json（只读产物）
                            ▼
        3.1-FRONTEND /api/fundamental/event-cycle/*
                            ▼
              「历史周期推演」子 tab（?tab=cycle）
```

**原则**：29 负责编排与组装；统计实现复用 54-L1 `run_capability`（D-E04/D-G23/D-E01/D-E02/D-A11/D-J05/D-J24）与 `half_life_calibration/event_study.py`。前端只读产物，不在浏览器重算。

---

## 4. 数据模型

### 4.0 数据来源与覆盖（P-1 硬门）

> 2026-12-07 本地 DAL 只读抽查结论。**未通过本节的覆盖门，不得进入案例库/推演开发。**

| 数据 | 实测可用性 | 缺口/处置 |
|---|---|---|
| 事件日历 `mm_events` | CPI 144、NFP 157、FOMC 102，覆盖 2015-01 起（含未来日程） | 日历可用 |
| 事件结果 `actual/expected/surprise` | CPI 144 条中 actual 非空 **1**、expected **0**；NFP **2/1**；FOMC **0/0** | **P-1 阻断**：需 2015 起回填。P0 口径：actual-only + FOMC PM；CPI/NFP 无 consensus 标 `consensus_missing` |
| FRED 长序列 | `DGS10`(1962)、`NASDAQCOM`(1971)、`T10Y2Y`(1976)、`DCOILWTICO`(1986)、`DFII10`(2003)、`SP500`(2016-11)、`DTWEXBGS`(2006)、`VIX`(1985)、`INDPRO`(1919)、`CPIAUCSL`(1947)、`PAYEMS`(1939)、`UNRATE`(1948)、`ICSA`(1967) | 缺 `DGS2/NFCI/PCEPI/SAHMREALTIME`；`DGS2≈DGS10-T10Y2Y`，其余补采或降级 |
| 加密日线 | Binance `close_1d` 2017-08 起（约 9.3 年） | 略短于 10 年，标 `short_history` |
| 美股日线 | `nasdaq.close_usd` 仅 2023-11 起（约 3 年） | **不可用于 10 年**；改用 FRED `NASDAQCOM/SP500` |
| 预测市场 | `pm_markets` 51，`pm_outcome_quotes` 仅近期 | 历史 PM 特征大概率 `null`，需降级或外部回填 |
| 黄金/铜/外汇 | DAL 无长历史 | 黄金用 LBMA、铜用 LME/世界银行、外汇用 FRED 宽美元指数；缺则 `null` |

**每资产桶的数据起点（P-1 必须写入覆盖报告）**

| bucket | P0 主源 | 起点 | 备注 |
|---|---|---|---|
| crypto_l1l2 / crypto_l3l4 | Binance 日线 | 2017-08 | 标 `short_history` |
| us_index | FRED `NASDAQCOM` / `SP500` | 1971 / 2016-11 | 优先 NASDAQCOM |
| us_etf / us_stock | P0 用 `us_index` 代理 | 1971 | ETF 长历史暂缓到 P1 |
| precious_metal | 优先复测 FRED LBMA / Yahoo | 待定 | 拿不到则 `null` |
| industrial_metal | LME/世界银行 | 待回填 | 未回填则 `null` |
| energy | FRED `DCOILWTICO` | 1986 | 可用 |
| fx | FRED `DTWEXBGS` | 2006 | 仅宽美元指数 |
| rates_credit | FRED `DGS10/DFII10` | 1962/2003 | 信用利差缺，标 `null` |

**as-of 契约**
- 新案例/特征表必须有 `available_at`（发布时间/采集时间）与 `meta.revised`。
- 有 ALFRED vintage 的 FRED 序列优先取 vintage；没有的序列在回测中只用“当时已发布”的近似（按发布滞后 1 期），并标 `revised=true`。
- 任何回填脚本禁止把“今天的最新修订值”写成历史 `as_of` 可得值。

**P-1 覆盖门（硬）**
1. CPI/NFP/FOMC 2015 起 `actual` 与 `expected` 完整率 ≥90%（按事件条数）。
2. 至少 4 个资产桶有 ≥8 年日线；不足的桶在 UI 显式 `null`，不参与推演。
3. 覆盖报告落盘 `runtime/event_coverage_report.json`，含每类事件/资产的起点、条数、缺失原因。

### 4.1 P0（本地/云端 JSONL，快速跑通）

| 文件 | 内容 |
|---|---|
| `29-事件驱动策略系统/runtime/event_cases.jsonl` | 案例主表（一行一 case） |
| `29-事件驱动策略系统/runtime/cycle_regime.jsonl` | 每日 regime 快照 |
| `29-事件驱动策略系统/runtime/cycle_forecasts.json` | 当前事件 × 资产桶的推演产物 |
| `29-事件驱动策略系统/runtime/forecast_scores.json` | 校准指标与可靠性曲线 |
| `29-事件驱动策略系统/runtime/event_coverage_report.json` | P-1 覆盖报告（事件/资产起点、条数、缺失原因） |

### 4.2 案例 schema（`event_cases.jsonl`）

```json
{
  "case_id": "sha1(event_type|release_at|bucket|source)",
  "event_type": "fomc|cpi|nfp|ppi|pmi|gdp|retail_sales|...",
  "event_subtype": "hike|cut|hold|upside|downside|inline",
  "release_at": "2026-12-09T19:00:00Z",
  "available_at": "2026-12-10T00:30:00Z",
  "phase": "pre|post",
  "bucket": "crypto_l1l2|us_index|us_etf|us_stock|precious_metal|...",
  "consensus": 3.1,
  "actual": 3.4,
  "surprise": 0.3,
  "surprise_z": 1.2,
  "pm_implied_bps": 24.66,
  "pm_prob_change_7d": 0.18,
  "regime": {
    "growth": "up|down",
    "inflation": "up|down",
    "quadrant": "reflation|recovery|overheat|stagflation",
    "prob": {"reflation": 0.52, "recovery": 0.18, "overheat": 0.22, "stagflation": 0.08}
  },
  "features": {
    "price": 4210.5,
    "ma200_dev_pct": 0.083,
    "ma200_dev_pct_rank": 0.71,
    "ret_20d": 0.021,
    "ret_60d": 0.064,
    "vol_20d_pct_rank": 0.38,
    "drawdown_252": -0.043,
    "corr_cluster": "risk_off",
    "yield_curve_10y2y": 0.42,
    "real_yield_10y": 1.35,
    "nfci": -0.12,
    "vix": 16.8,
    "valuation_pct": null
  },
  "prediction": {
    "direction": "short",
    "strength": 0.8,
    "confidence": 0.6,
    "gate_mode": "long",
    "source": "matrix+pm"
  },
  "outcome": {
    "car_1d": -0.004,
    "car_5d": -0.011,
    "car_20d": -0.026,
    "car_60d": -0.018,
    "mfe_20d": 0.009,
    "mae_20d": -0.031,
    "label": "down"
  },
  "meta": {
    "as_of": "2026-12-07T12:00:00Z",
    "schema_version": "1.0",
    "data_version": "dal-2026-12-07",
    "revised": false,
    "coverage": {"price_days": 3200, "macro_vintage": true}
  }
}
```

### 4.3 P1（迁入 19 DAL，幂等 upsert）

| 表 | 主键 | 说明 |
|---|---|---|
| `evt_cases` | `case_id` | 案例主表 |
| `evt_case_outcomes` | `case_id, horizon` | 结果分横存放，便于重算 |
| `evt_regime_daily` | `trade_date` | 每日 regime 与特征 |
| `evt_forecast_runs` | `run_id` | 每次推演的快照与版本 |
| `evt_forecast_scores` | `run_id, event_type, bucket` | Brier/CRPS/ECE |

写入口统一：`INSERT OR REPLACE`；回填脚本必须可重复执行。

**迁移纪律（P0 JSONL → P1 DAL）**
- 每条记录带 `schema_version`；JSONL 与 DAL 同版本号。
- 迁移测试：按 `case_id` 对比 JSONL 与 DAL 的行数、关键字段 checksum；不一致即失败。
- 过渡期允许双写，**DAL 为唯一读源**；JSONL 保留只读直到 DAL 连续 7 天校验通过。
- 回滚：DAL 异常时切回 JSONL 读取，不修改源数据；回滚开关写入 `meta.storage_mode`。
- P1 表结构变更必须新增迁移脚本与向后兼容测试，禁止直接改列。

---

## 5. 指标与算法

### 5.1 周期 regime（`cycle_regime.py`）

- 增长轴：`INDPRO` 3M 折年 + 初请 4W 变化 + PMI 新订单（有则用，无则降级）。
- 通胀轴：`CPI/PCE` 3M 折年（核心优先）。
- 阈值：**扩张窗分位**（只用 `available_at <= t` 的数据，至少 3 年；禁止全样本分位），p40/p60；带 2 日确认与滞回。
- 数据修订：`INDPRO/CPI` 无 vintage，按发布滞后 1 期使用并标 `revised=true`；`DGS2` 用 `DGS10-T10Y2Y` 推导；`NFCI/PMI` 缺失时降级，不得用其他序列冒充。
- 输出：四象限 + 概率（软分类）+ `unknown`（数据不足）。
- 转移矩阵：历史四象限计数 + Dirichlet/Laplace 平滑；**必须报每格 n**，样本 <5 的格合并或标 `low_n`；资产表现用**中位数 + 分位带**，不用均值。
- 敏感性：至少输出 2 组阈值（p30/p70 与 p40/p60）对照，避免单一划分。 

### 5.2 历史类比（`analog_forecast.py`）

> **主基线声明**：analog 是本模块唯一主基线；current 与 cycle 仅作对照，禁止三选一后事后挑选。评估窗口在 P2 开始前预注册（写入 `meta.eval_plan`）。

1. 向量：`[surprise_z, pm_implied_bps, ma200_dev_pct, vol_20d_pct_rank, corr_cluster, phase]`；PM 缺失时剔除该维并重新归一化权重，标 `pm_missing`。
2. 距离：标准化后加权 L1；象限不一致直接排除；时间衰减半衰期 5 年。**权重为初始值（surprise 0.25 / PM 0.20 / MA200 0.20 / vol 0.10 / corr 0.15 / phase 0.10），标 `待标定`**。
3. 检索 `k=12`（最少 8）；按事件类型设 `min_n`：FOMC/CPI/NFP 各 ≥20，其余 ≥8；不足则退化无条件基线并标 `low_n`。
4. 输出：1/5/20/60 日收益的 `p10/p25/p50/p75/p90`、命中率、有效样本 `n_eff`。
5. 收缩：`k<12` 时向无条件分布收缩 20%，并标注。
6. 敏感性：至少 3 组权重（基准/去 PM/等权）与“无时间衰减”版本对照，结果差异写入报告；不得只报最好的一组。

### 5.3 周期先验（`analog_forecast.py` 内）

- 由当前象限与转移矩阵得到下一象限分布；按历史“象限 × 资产桶”的**中位数 + 分位带**给出先验（不用均值）。
- 与 analog 输出并列，不融合成单值；前端分别展示。

### 5.4 校准（`forecast_calibration.py`）

- 方向：Brier、log-loss、命中率（三态），全部给 **bootstrap 95% CI**。
- 区间：CRPS、pinball loss、80% 区间覆盖率，覆盖率给 **Wilson 95% CI**。
- 可靠性：10 桶 ECE；按事件类型/资产桶分组；每组报 `n`，`n<20` 标 `low_n` 且不参与“通过”判定。
- 漂移：特征 PSI > 0.2 告警。
- 强制 walk-forward：每次只用 `T0` 之前的数据拟合/检索；**加 embargo**：训练/检索样本的事件窗与评估事件窗重叠时剔除（默认 60 交易日）。
- 只评估预注册窗口与预注册主基线（analog）；不得在多个窗口/基线中挑最好结果。
- PM/FOMC 等低频事件单独报告，不与 CPI/NFP 混池掩盖样本不足。

### 5.5 准入

- 先 shadow 记录 ≥50 个事件（且目标分组 ≥20），满足以下**全部**才允许在 UI 标“历史校准参考”：
  1. 方向命中率 Wilson 95% CI 下界 > 0.50；
  2. Brier 相对“矩阵基线”改善的 bootstrap 95% CI 下界 > 0；
  3. 80% 区间覆盖率点估计 ∈ [0.70, 0.90]，且 CI 宽度 < 0.20。
- 仍不进入实盘门禁；P2 算法预估（分位回归/GBDT）必须先通过同一门槛，且不得覆盖确定性层。

---

## 6. API 契约（只读、FAIL-OPEN）

前缀 `/api/fundamental/event-cycle`：

| 端点 | 返回 |
|---|---|
| `GET /state?as_of=` | regime 四象限/概率、特征快照、覆盖度 |
| `GET /cases?event_type=&bucket=&limit=` | 历史案例列表（含 outcome、相似度） |
| `GET /forecast?event_type=&bucket=` | `current` / `analog` / `cycle` 三组结果 + 分位 + n |
| `GET /calibration?event_type=&bucket=&window=` | Brier/CRPS/ECE/覆盖率/漂移 |

统一响应：

```json
{
  "ok": true,
  "availability": "ok|partial|none",
  "degraded": ["low_n", "stale_data"],
  "as_of": "2026-12-07T12:00:00Z",
  "data": {}
}
```

要求：所有端点 `as_of` 必填/默认 now；无未来函数；不可用时返回 `availability=none` 而非 500。

---

## 7. 前端「历史周期推演」子 tab

### 7.1 路由与组件

- 在 `3.1-FRONTEND/src/app/dashboard/calendar-events/page.tsx` 的 `TABS` 增加 `{ id: 'cycle', label: '历史周期推演' }`，挂载 `HistoricalCyclePanel`。
- 新组件目录：`3.1-FRONTEND/src/components/features/calendar-events/cycle/`
  - `HistoricalCyclePanel.tsx`（容器，分块加载）
  - `RegimeQuadrantCard.tsx`（美林四象限 + 当前位置 + 下一相位概率）
  - `AnalogCaseTable.tsx`（历史案例表：日期/事件/意外/象限/未来收益/相似度）
  - `ForecastFanChart.tsx`（现状 vs 历史类比 vs 周期先验；p10-p90 区间带）
  - `FedIndicatorGrid.tsx`（收益率曲线/通胀/就业 Sahm/NFCI/政策路径）
  - `CalibrationBadge.tsx`（Brier/覆盖率/n；不足则“样本不足，仅供参考”）

### 7.2 信息层次（从上到下）

1. 顶栏：`as_of`、象限徽标、相位概率、数据覆盖、**“影子/未参与实盘”**徽标。
2. 第一行：美林四象限资产表现热力图 + 当前位置。
3. 第二行：左“现状输出”（只读复用当前门禁/矩阵结论），右“历史类比分布”。
4. 第三行：预测扇形图（三组基线并列，禁止融合成一条线）。
5. 第四行：历史案例表（点击展开该案例前后 60 日小图）。
6. 第五行：美联储式指标网格。
7. 底部：方法与口径说明、低样本/漂移提示。

### 7.3 交互与降级

- 空状态必须解释“缺哪类数据、如何补”。
- 所有数字带 `n`；`n<8` 灰显并标“低样本”。
- **首屏只展开“象限 + 现状 vs 历史 + 扇形图”三块**；案例表与美联储指标默认折叠。
- 页面只读，不提供任何“应用到门禁”的按钮。

---

## 8. Agent 背景上下文

给 Agent 的载荷（≤2KB，确定性层产出）：

```json
{
  "as_of": "...",
  "event": {"type": "fomc", "phase": "pre", "consensus": null, "pm_implied_bps": 24.66},
  "regime": {"quadrant": "overheat", "prob": {"overheat": 0.52, "...": 0.0}},
  "features": {"ma200_dev_pct_rank": 0.71, "vol_20d_pct_rank": 0.38},
  "analog": {"n_eff": 11, "hit_rate": 0.64, "q50_20d": -0.021, "q10_20d": -0.048, "q90_20d": 0.012},
  "forecast": {"current": {"direction": "short"}, "analog": {...}, "cycle": {...}},
  "calibration": {"brier": 0.21, "coverage_80": 0.78, "n": 57, "caveat": "shadow"},
  "data": {"coverage": "partial", "revised": true, "short_history": ["crypto"]}
}
```

约束：Agent 只能引用上述数值与 `cases` 中的证据，不得自造分位/概率；输出必须带 `caveat`。

---

## 9. 分阶段落地

| 阶段 | 内容 | 验收 |
|---|---|---|
| P-1 覆盖攻坚 | 2015 起回填 CPI/NFP/FOMC/PPI 的 actual/expected/surprise；核验各资产桶起点 | 通过 §4.0 覆盖门；报告落盘 |
| P0 数据底座 | 2015-01-01 起 FRED 长序列 + 资产长历史；事件范围 **CPI/NFP/FOMC** | CPI/NFP/FOMC 的 actual 完整率 ≥90%；FOMC 有 PM 隐含；≥4 桶 ≥8 年；缺口显式 `null` |
| P1 案例与特征 | `event_case_store`、as-of 特征快照、案例查询 | 回填幂等；抽样 20 条人工核对无未来函数 |
| P2 推演引擎 | regime + analog + 周期先验 + 离线 walk-forward（含 embargo） | 命中 Wilson CI 下界>0.50；Brier 改善 CI 下界>0；覆盖率点估计∈[0.70,0.90] |
| P3 前端子 tab | `?tab=cycle` 五个面板 + 降级 | 空状态/低样本/影子徽标齐全；缓存命中 <2s |
| P4 校准闭环 | 夜间结果回写 + 校准看板 + 漂移告警 | 每日自动更新；Brier/ECE 可追 |
| P5 Agent 上下文 | 紧凑载荷 + 引用 + 审计 | Agent 输出无数值越权；可回放 |

---

## 10. 验收标准（全阶段必须）

1. **覆盖门**：通过 §4.0 的三条硬门；`event_coverage_report.json` 与实际抽查一致。
2. **无未来函数**：任取 30 个案例，重放 as-of 特征与数据 `available_at` 一致；无 `available_at` 的序列必须命中 `revised=true` 白名单。
3. **可重复**：回填脚本重复执行结果一致（幂等）；重复运行不产生重复行。
4. **可解释**：每个推演结果都能下钻到具体历史案例清单与相似度；低样本显式降级。
5. **可校准**：输出 Brier/命中率/覆盖率的同时，必须给 95% CI 与每组 n；不满足 `n` 门槛的组不参与通过判定。
6. **零影响**：P-1~P5 不改变 `event_veto_state.json` 与 22 域行为；用运行前后文件哈希对比证明。
7. **前端**：`tsc` 通过；子 tab 在 3001/3002 均正常；移动端不溢出；空状态/低样本/影子徽标齐全。
8. **评估纪律**：预注册评估窗口、主基线（analog）与分组；不得事后更换或挑选窗口。

---

## 11. 风险与对策

| 风险 | 对策 |
|---|---|
| 历史样本少（FOMC 每年 8 次） | 合并同类事件（CPI/NFP/PPI）做分层；低样本降级；先验收缩 |
| 宏观数据修订/未来函数 | 只用 vintage/`available_at`；保留 `data_version`；重放校验 |
| regime 识别漂移 | 扩张窗分位 + `unknown`；PSI 告警；不硬贴象限 |
| 相关性突变 | 展示“当前 vs 历史分位”，标注结构不稳定 |
| 过拟合 | walk-forward、shadow ≥50、Brier 门槛；禁止全样本调参 |
| PM 薄市场/口径不一 | 只作特征之一；缺失降级；不与 SEP 混用 |
| 事件结果历史为空 | P-1 回填 + 完整率 ≥90% 门；不达标不得进入 P1 |
| 资产长历史缺失 | 每桶显式数据起点；不足 8 年不参与推演，UI 标 `null` |
| 宏观修订/无 vintage | 发布滞后 1 期 + `revised=true`；P1 接 ALFRED vintage |
| 多基线事后挑选 | 预注册 analog 主基线；current/cycle 仅参考 |
| 数据源不可用 | FAIL-OPEN 返回 `availability=partial/none`，不阻塞主看板 |

---

## 12. 文件落点（新建/复用）

**新建（29）**
- `event_driven/event_case_store.py`：schema、幂等 upsert、查询。
- `event_driven/event_feature_snapshot.py`：as-of 特征组装（调用 54-L1 / 9 域）。
- `event_driven/cycle_regime.py`：四象限、转移矩阵、持续期。
- `event_driven/analog_forecast.py`：相似检索、分位、收缩、周期先验。
- `event_driven/forecast_calibration.py`：Brier/CRPS/ECE/覆盖/PSI。
- `scripts/backfill_event_results.py`：2015 起 CPI/NFP/FOMC/PPI 的 actual/expected/surprise 回填（幂等）。
- `scripts/build_coverage_report.py`：生成 `event_coverage_report.json`，执行 §4.0 覆盖门。
- `config/event_cycle_sources.yaml`：FRED series、每资产桶主源/起点/缺口声明。
- `scripts/backfill_event_cases.py`、`scripts/update_event_outcomes.py`、`scripts/build_cycle_snapshot.py`。
- `tests/test_event_case_store.py`、`test_cycle_regime.py`、`test_analog_forecast.py`、`test_forecast_calibration.py`、`test_coverage_gate.py`。

**新建（前端）**
- `components/features/calendar-events/cycle/*.tsx`（见 §7.1）。
- `app/api/fundamental/event-cycle/{state,cases,forecast,calibration}/route.ts`（或由 snapshot 统一出）。

**复用**
- `event_driven/event_case_library.py`（扩展字段，保留兼容）。
- `half_life_calibration/event_study.py`（CAR/胜率）。
- 54-L1 `capability_manifest.yaml`：`D-E04`、`D-G23`、`D-E01`、`D-E02`、`D-A11`、`D-J05`、`D-J24`。
- `9-基本面分析/engines/dimension_history.py` 与 `/fundamental/history/<module>`。
- `18/backfill/backfill_macro_surprise.py`（扩展为长历史）。
- `6-TRADING/.../cycle-predictor.ts` 的美林转移矩阵（移植为 Python，不跨端调用）。

---

## 13. 已确认与待确认

### 13.1 已确认（2026-12-07 用户）

1. **历史深度**：**目标 10 年（2015-01-01 起）**，以 P-1 覆盖报告为准；不足 8 年的桶不参与推演，跑通闭环后再评估是否前推至 1990/1970。
2. **外部数据源**：允许引入 FRED / Shiller CAPE / LBMA 黄金等长历史，**回填写入 18 域**，统一 `available_at` 与幂等 upsert。
3. **P0 路径**：**本地先跑通**（回填 + 抽样验无未来函数 + 离线 walk-forward），再按 GitHub → 云端流程上云。
4. 子 tab 名称：**「历史周期推演」**。
5. **consensus 口径（2026-12-07）**：P0 采用 **actual-only + FOMC 用 PM 隐含概率重建**；CPI/NFP 无 consensus 的案例标 `consensus_missing`，不计入方向命中统计；不采用“前值冒充预期”。
6. **P0 事件范围（2026-12-07）**：仅 **CPI / NFP / FOMC** 三类；PPI/PMI 延后到 P1，不阻塞 M0。
7. **资产范围（2026-12-07）**：**黄金优先**（复测 FRED LBMA/Yahoo，拿不到则 `null`）；`us_etf/us_stock` P0 用 `us_index` 代理，ETF 长历史暂缓。

### 13.2 待评审确认

1. “现状输出”优先**只读复用**现有 `EventReasoningPanel` 接口（推荐，避免两套口径）；若接口字段不足，再新开 `/event-cycle/current`。
2. BTC 日线实测 **2017-08 起（约 9.3 年）**，非 2015；覆盖报告须标 `short_history`。
3. Shiller CAPE 为月度、滞后发布，只作 `valuation_pct` 特征，不参与日频门禁。

### 13.3 修订记录

- **v0.2（2026-12-07）**：采纳 `REVIEW-SPEC-29历史案例库与历史周期推演-v0.1.md` 的 4 条 P0 与 5 条 P1：
  新增 §4.0 数据覆盖门与 as-of/vintage 契约；验收改为 95% CI 口径；指定 analog 为唯一主基线、权重标“待标定”并加敏感性；walk-forward 加 embargo；转移矩阵报每格 n 并用中位数/分位带；新增 P-1 阶段与覆盖脚本/测试。
- v0.1（2026-12-07）：初稿。
