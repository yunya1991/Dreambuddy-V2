# PLAN：多维评分与案例类比推演（Multi-Factor Scoring & Analog Reasoning）

> 依据：[SPEC-64 v0.1](../SPEC-64-多维评分与案例类比推演-v0.1.md) + [REVIEW-64](./REVIEW-64-多维评分与案例类比推演-v0.1.md)（P0×3 已修，CONDITIONAL PASS）
> 日期：2026-12-21　**定义**：62　**实现**：40　**展示**：3.1　**数据**：18/19
> 顺序固定：**V0 → V1 → V2 → V3 → V4 → V5 → V6 → V7**；V0 未通（数据不足）不得开始 V2 案例库。

---

## 〇 · 全局铁律

| # | 铁律 | 校验 |
|---|---|---|
| R1 | 相位以 `cycle_realtime.json` 为准，**禁止**采用外部推演时间轴 | `alignment.phase_authority="cycle_realtime"` |
| R2 | 只出**相对 SAA 的 pp 偏离与档位**，禁止绝对仓位/买卖动作/目标价 | 禁词正则（A-AC10） |
| R3 | 案例库只含 `in_sample 2000-01..2014-12`，holdout 不入选 | A-AC3 |
| R4 | `σ` 用当期滚动，禁止全样本 | 单测 |
| R5 | 板块/龙头历史 <5 年 → `cross_section`，不出方向 | A-AC13 |
| R6 | `asset_alloc.py` / `allocation_plan.json` 零改动 | 哈希比对（A-AC11） |
| R7 | 依赖单向：`realtime → analog → predict → forecast → 前端` | import 图检查 |
| R8 | 代码同步三段式：本地 → GitHub → 云端 `pull --ff-only` | V7 |
| R9 | **禁止发明系数**：代码内不得出现「康波阶段 → 折扣系数」硬编码；嵌套效应只能由 A/B 子集实测得出 | A-AC15/16 |
| R10 | `constraint_ratio` 不参与 `pp_range`，除非 holdout 证明有预测力并升 `calibrated=true` | A-AC20 |
| R11 | **禁止刻舟求剑**：相似度多维强度权重 ≥0.65，相位只做方向二值粗筛；强度必须由核加权 `pred` 得出，禁止用 `median` 当结论；必报 `n_eff` | A-AC21/22/23 |
| R12 | 分层依据是「层强度三分位」，**禁止**读 `kondratieff.phase` 之类阶段标签做分组 | A-AC24 |

---

## 一 · 阶段总览

| 阶段 | 目标 | 产物 | 出口判据 |
|---|---|---|---|
| **V0** | 数据扩展（唯一新外部源） | yfinance 标的配置 + 回填 | 10 行业 ETF + 龙头自动选 + COPX 入库，`degraded` 不阻塞 |
| **V1** | L1 评分核心 + **核带宽 h 标定** | `cycle_analog_core.py` + params + 单测 | 五维分 ∈[−1,1]、去重生效、coverage 降级；**h 经 blocked 5-fold 标定、`n_eff` 中位 ∈[4,6]、`h_calibrated` 写入产物** |
| **V2** | L2 + L3 案例类比 | `cycle_analog.py` + `cycle_analog.json` | A-AC1–8 全绿 |
| **V3** | 截面模式 | `cross_section` 分支 + 分池 | A-AC13；板块/龙头有档位无方向 |
| **V4** | 季度时间线 + 合成 | `allocation_timeline.json` + tilt 合成 | A-AC8/9；append-only 幂等 |
| **V5** | 回测 | `BACKTEST-64-*.{json,md}` | 指标全出，tier 回写 |
| **V6** | 前端 | `/api/cycle/analog` + A3a/A3b/A3c | `tsc` + 组件测试 |
| **V7** | 红线与提交 | 正则测试、三段式提交、文档登记 | A-AC10/11/14 |

---

## 二 · V0 数据扩展

### 2.1 标的配置（写 `cycle_analog_params.json#pools`）

```json
{
  "pools": {
    "commodity": ["DCOILWTICO", "DCOILBRENTEU", "DHHNGSP"],
    "crypto": ["BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "ADA", "AVAX", "LINK", "DOT", "UNI", "AAVE", "ARB", "APT", "OKB"],
    "us_sector": ["XLK", "XLE", "XLB", "XLI", "XLV", "XLF", "XLU", "XLP", "XLY", "XLC", "COPX"],
    "us_leader_rule": { "method": "top_market_cap_per_sector", "n_per_sector": 2, "rebalance": "quarterly" }
  }
}
```

### 2.2 交付

| 文件 | 变更 |
|---|---|
| `18-数据获取中心/data_center/cli/backfill_yahoo_series_to_dal.py` | `DEFAULT_SYMBOLS` = 8 类代理 + 11 板块 ETF + 20 龙头（已加；实测 XLK/XLE **1998-12→今 7041 行**，COPX 16.7 年） |
| `19` DAL | `mm_metrics(source='yahoo_long', metric_name='close')`，`INSERT OR REPLACE` 幂等（**不用** `yfinance/close_usd`） |
| 回填执行 | **仅云端**：`sudo -n -u luke -H python3 -m data_center.cli.backfill_yahoo_series_to_dal --apply`（写前自动 `.backup`）；本地只 `--dry-run` |
| 失败处理 | 单标的失败 → `degraded`，不阻塞其他标的；连续 3 日失败 → 告警 |

**出口判据**：11 个 ETF 全部有 ≥700 行日线（实测可达 7000+ 行）；龙头名单可复现（同 `as_of_quarter` 同名单）。

---

## 三 · V1 评分核心（`cycle_analog_core.py`）

| 函数 | 职责 |
|---|---|
| `rolling_z(x, window=60)` | 稳健 z（median/MAD） |
| `squash(z)` | `tanh(z/2)` |
| `dedup(series_map, rho_thr=0.8)` | 相关性聚类去重，保留长序列 |
| `dim_score(indicators, weights)` | 维度分（加权中位数）+ `coverage_ratio` |
| `composite(dims, phase)` | 按相位权重表合成 |
| `weights_for(phase)` | 从 params 读权重表 |

**单测**：z 无前视（截断重算一致）、去重只留一条、coverage<0.5 → null、composite 与分维加权一致（差 ≤0.01）。

**h 标定（V1 出口前置，A-AC25）**

```
候选 h ∈ {0.10,0.15,0.20,0.25,0.35,0.50}
blocked 5-fold（每折 ≥24 月）→ 硬约束 n_eff 中位 ∈[4,6] → 可行域内取 CV MAE 最小
兜底：全部 n_eff<3 → h=0.35 且 h_calibrated=false
产物：h_used / h_calibrated / h_candidates_evaluated / n_eff_median_by_h
```

**出口判据**：`h_calibrated=true`（或明确披露 false 的原因）+ `n_eff_median_by_h` 四个值全部落盘；
`pred_band80` 带 `interpretation` 字段（A-AC26）。

---

## 四 · V2 案例库与类比（`cycle_analog.py`）

| 步骤 | 说明 |
|---|---|
| 建库 | 遍历 `in_sample` 每月，算五维 + 相位 + `elapsed_norm` + 后续 3/6/12 月收益 |
| 检索 | 硬过滤 kitchin 同相位 → 相似度 → 同年去重 → top-8 |
| 强度 | 按 §5.3，`σ` 用当期滚动 |
| 方向 | 仅 `n≥5` 且 `|m|>0.5σ` |
| 输出 | `cycle_analog.json`（schema 冻结在 V1） |
| **v0.2 新增** | 分层检索 A/B 子集 + `nesting_effect`（`constraint_ratio` / `duration_shift_months` / `window_width_ratio`）+ `ratio_view` 双轨 + 技术簇映射表；**禁止任何康波→系数的硬编码** |

**出口判据**：A-AC1–8 全绿；商品池能出 `experimental`（长序列），加密/板块出 `insufficient` 或 `cross_section`。

---

## 五 · V3 截面模式

| 项 | 内容 |
|---|---|
| 触发 | 该标的可用历史 < 60 月 |
| 排序 | 池内 `composite` 排序，前 2 名 +1、后 2 名 −1 |
| 输出 | `mode="cross_section"`、`rank_in_pool`、`pool_size`、`tier="experimental"` |
| 禁止 | 不出 `direction`、不出 `n/win_rate`、不标「强」 |

**出口判据**：A-AC13；板块/龙头在 A3a 显示「截面」徽标且无方向列。

---

## 六 · V4 时间线 + 合成

| 项 | 内容 |
|---|---|
| `allocation_timeline.json` | 每季一行：`phase_key / composite / grades / pp_ranges / tier / constituents / weights_used / run_hash` |
| 幂等 | 同季度同 `run_hash` no-op；`params_version` 变更追加 `rev`，旧行保留 |
| 合成 | `grade_final = min(|phase|,|analog|)`（同向）/ 0（冲突）/ `grade_analog`（非 8 类，`single_source=true`） |
| 冲突率 | `quality.signal_conflict_rate` |

**出口判据**：A-AC8/9；连续两个季度可复现，历史行未被改写。

---

## 七 · V5 回测

```
in_sample 估参（冻结 params + run_hash）
holdout 2015-01..2026-06 逐月滚动（只用 ≤t 案例）
指标：analog_hit_rate / strength_monotonic / signal_ic / brier_skill / tilt_ir / signal_conflict_rate
写回 validation + tier_by_pool
```

**门槛**：`n_analogs<5` → `insufficient`；`validated` 需 IC≥0.10 且强度单调性 p<0.10 且 BH 按池内 q<0.10。

---

## 八 · V6 前端

| 模块 | 内容 |
|---|---|
| `/api/cycle/analog` | 只读透传，`no-store` |
| A3a 倾斜条 | 池标签（商品/板块/龙头/加密）+ 强度徽标 + pp 区间 + 档位 |
| A3b 类比卡 | top-3 案例（相似度条 + 当时相位 + 后续表现 + **反例必列**） |
| A3c 季度时间线 | 只读 `rows[]`，默认最新 rev |
| A3d 四态 | 双确认 / 冲突归零 / 截面 / 样本不足 |
| 折叠 | 五维分项、去重审计、回测指标、免责 |

**出口判据**：A-AC13/14；`tsc` 通过；`insufficient` 不渲染方向与档位。

---

## 九 · V7 红线与提交

- 正则测试：`position_pct|target_weight_pct|full_position|all_in|target_price|entry_price|stop_loss`
- 哈希比对：`asset_alloc.py`、`allocation_plan.json`
- 三段式提交：本地 commit → GitHub → 云端 `git pull --ff-only`
- 文档登记：`0-系统文档管理/INDEX`、62 域 THEORY-REGISTRY

---

## 十 · 风险

| # | 风险 | 影响 | 缓解 |
|---|---|---|---|
| R1 | yfinance 非官方、限频、断供 | 板块/龙头整块不可用 | `degraded` + 单标的重试 + 3 日失败告警 |
| R2 | 案例库仅 2000–2014，制度差异大 | 类比可信度低 | 披露案例年代跨度；holdout 不入选；IC 门槛 |
| R3 | 板块/龙头 3 年样本 | 方向不可得 | V3 截面模式 + 时间线积累 |
| R4 | 五维权重为主观 | 结论可被质疑 | 权重表入 params 可审计 + 敏感性三跑 |
| R5 | 与 SPEC-63 合成产生「双源都不强但相乘后放大」 | 假信号 | 取小不取大；冲突归零 |
| R6 | 龙头名单季度漂移 | 回测不可复现 | 每季快照 `constituents` |

---

## 十一 · 与 SPEC-62/63 的顺序

```
SPEC-62 V3 回测（相位本身可信度）  ┐
SPEC-63 V1–V4（预测与日历出口）    ├─ 可并行，但 SPEC-64 V2 依赖 62 的 phase 产物（已具备）
SPEC-64 V0–V1（数据与评分核心）    ┘
SPEC-64 V2–V7 在 63 V4 之后接入合成
```
