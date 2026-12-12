# TECHNICAL DESIGN — 40 全局宏观约束层（P4b / macro_constraint.v1）

> 日期：2026-12-02　适用版本：40 SPEC v0.10
> 实现：`scripts/p4b_macro_constraint.py`；参数：`config/macro_constraint_params.json`；产物：`macro_constraint.json`
> 上游契约：[SPEC-20261202-宏观约束层与逐币宏观因子-v0.4](../../1-ARCHITECTURE/v2/SPEC-20261202-宏观约束层与逐币宏观因子-v0.4.md)（正文 v0.10，§3.2 / §5）

---

## 1. 定位与边界

- **只输出约束包络**（上限 / 区间 / 状态），**只收紧不放松**，不产生方向票、不产生交易信号。
- 规则映射（P1–P4 规则层），**不依赖 P6 模型**；P6 未通过 shadow 不影响本层运行。
- **40 是宏观约束的唯一权威**。43 的 strategic_extension 仅在 40 不可用时作 fallback（且 43 shadow 时 13 域必须忽略）。
- 参数全部来自 `config/macro_constraint_params.json`，**代码不硬编码数值**。

---

## 2. 输入

| 输入 | 文件 | 必需 | 用途 |
|---|---|---|---|
| 周期状态 | `cycle_state.json` | 是 | 真实周期状态 / 置信度 / 技术锚点（BTC MA200） |
| 板块传导 | `sector_transmission.json` | 是 | 牛熊/传导 regime |
| 洗盘结论 | `washout_verdicts.json` | 是 | 弱势比例（`weakness_ratio`）辅助状态判定 |
| 资产轮动 | `asset_rotation.json` | 否 | 美林时钟象限（`merrill_clock.quadrant`） |

输入新鲜度：`generated_at` 超过 `ttl_hours`（默认 30h）视为 `*_stale`。必需输入缺失/过期 → 整体 `stale=true`。

---

## 3. 状态机与参数

参数表 `config/macro_constraint_params.json`（`frozen_at=2026-12-02`，`version=1.0.0`）关键项：

| 参数 | 值 | 说明 |
|---|---|---|
| `state_severity_order` | `risk_on → neutral → defensive → risk_off` | 从严到松排序 |
| `risk_on_regimes` | bull_trend / healthy_bull_expansion / bull_consolidation | 映射 risk_on |
| `bear_regimes` | bear_trend / bear_or_transition / late_cycle_warning | 映射防守档 |
| `hysteresis_periods` | 2 | 状态切换需连续确认期数 |
| `weakness_ratio_threshold` | 0.5 | 弱势比例阈值 |
| `ttl_hours` | 30 | 输入/输出有效期 |
| `max_daily_change_pct` | 0.10 | 新鲜约束单日相对变化限幅 ±10% |
| `stale_tighten_ratio_per_day` | 0.10 | stale 时每 24h 收紧 10% |
| `confidence_score` | high 0.85 / medium 0.60 / low 0.35 | 周期置信度映射 |
| `coverage_factor` | full 1.0 / partial 0.7 | 输入覆盖度折扣 |
| `stale_confidence_factor` | 0.5 | stale 时置信度折扣 |

四档 `states` 各自给出：`gross_exposure_pct`、`per_class_pct`、`per_class_allocation`、`per_symbol_pct`、`leverage_cap`、`concentration_cap`、`direction_bias_range`（如 risk_on：crypto_usdt `[-0.2, 0.4]`）。

---

## 4. 输出（macro_constraint.v1）

`macro_constraint.json` 顶层字段：

| 字段 | 说明 |
|---|---|
| `schema` | 固定 `macro_constraint.v1` |
| `source_version` | 固定 `40-p1p4` |
| `generated_at` / `expires_at` | 生成时间 / 过期时间（+TTL） |
| `params_version` | 参数表版本 |
| `regime` | `real_cycle_state / merrill_phase / confidence / sector_regime / btc_ma200_above` |
| `caps` | `gross_exposure_pct / per_class_pct / per_symbol_pct / leverage_cap / concentration_cap` |
| `per_class_allocation` | 状态档资产类配置建议 |
| `direction_bias_range` | `{asset_class: [lo, hi]}`，逐币方向幅度区间 |
| `confidence` | 综合置信度 = 周期置信 × coverage × (stale ? 0.5 : 1) |
| `stale` / `degraded` | 是否降级及原因列表 |
| `inputs` | `cycle_state_generated_at / washout_generated_at / coverage / weakness_ratio` |
| `constraint_state` / `hysteresis` | 生效状态档 / 滞回信息 |

---

## 5. fail-safe 规则

1. **stale + 有上次约束**：按 `(1 − 0.10)^days` 缩放上次 caps（`days` = 距上次生成的整天数，至少 1），并追加 `stale_decay_{days}d`。
2. **stale + 从未有约束**：使用 `risk_off` 最防守档，追加 `stale_no_previous_caps_use_risk_off`；**禁止回退为“无约束”**。
3. **新鲜约束**：与前次相比单日相对变化限幅 ±10%（`max_daily_change_pct`），无前次时不限幅。
4. **原子写**：tmp + `os.replace`，避免半截 JSON。
5. 任何输入读取异常按缺失处理（FAIL-OPEN），但结果只会更保守。

---

## 6. 消费方

| 消费方 | 方式 |
|---|---|
| 13 通用风控 | `risk_capital/capital_allocator/constraint_envelope.py` 读本文件，作为唯一宏观约束权威；`MACRO_CONSTRAINT_ENFORCE` 控制是否实际钳位 |
| 22 执行引擎 | 统一下单前门控消费约束包络（只收紧 position_pct / leverage） |
| 23 自进化 | 路 2 宏观约束层（周期上下文 + caps） |
| 50 主矛盾评估器 | `adapters/constraint_loader.py` 读取宏观约束参与维度约束 |
| 42 总线 | 43 逐币因子与 bus_state 版本戳（13 侧 N6 校验） |

### 6.1 caps 语义与消费口径（SSoT，2026-12-12 用户确认，口径 A）

`caps.*_pct` 一律表示**占账户权益的名义比例**，任何消费方**禁止**再乘杠杆（口径 A）：

- 天花板与房间：`cap_notional = 权益 × pct`；`room = max(0, cap_notional − 已用名义)`；多项取 min（只收紧）。
- 已用名义：`Σ 张数 × 开仓价 × ctVal`。`ctVal` 由 `22-执行引擎中心/config/instrument_ct_val.json` 提供，只登记 `ctVal ≠ 1` 的标的；缺登记按 1.0 处理**并必须告警**（漏登记会让名义按 10~100 倍虚高，直接打死配额）。
- 权益基数：**统一取交易所 `total_eq`**（22 经 `live_order_bridge` `action=status.total_equity` 透传，23 用 `_equity()` 读 OKX 余额）。**禁止**以 13 `risk_capital_snapshot` 作为 caps 基数：该值按系统归因聚合，实测在 730~3321 间抖动，与账户真实权益不一致，会把 `equity × pct` 整体缩小数倍。
- 23 域配额：`quota[cls] = 权益 × per_class_pct`，**禁止**再 × leverage、**禁止**再 × `per_class_allocation` 权重（避免双重折扣）。`per_class_allocation` 仅作 40 域建议配置展示，不参与实盘定容。
- 22 域金额兜底（`EXEC_MIN_ORDER_MODE`，默认 `22_min`）：`room > 0` 且 `notional < max(类别下限, min_margin × 杠杆)` → 抬到该门槛下单；`room ≤ 0`（天花板已被实仓占满）→ fail-closed（`SIZING_BELOW_MIN`），**禁止**新增敞口。
- 一致性要求：同一份 caps 在 13/22/23 必须得到同一 `cap_notional`；出现分歧按本口径修正消费方，不改 40 输出。

#### 6.1.1 方案A 生效参数（2026-12-12 用户确认，params v1.2.0）

目标：2000U 可用资金下，单笔 200–500U 可稳定并发 6–7 笔（此前 defensive 35% gross + 2x 仅容 ~4.8 笔且保证金利用率 15%）。

| 字段 | 旧（defensive） | 新（defensive） | 新（neutral） |
|---|---|---|---|
| gross_exposure_pct | 0.35 | **0.50** | 0.50 |
| per_class crypto / us_stock / precious | 0.20 / 0.12 / 0.10 | **0.25 / 0.18 / 0.12** | 0.35 / 0.20 / 0.12 |
| per_symbol_pct | 0.15 | **0.18** | **0.18** |
| concentration_cap | 0.30 | **0.35** | 0.35 |
| leverage_cap | 2.0 | **3.0** | **3.0** |

配套（22 注册表 `config/live_symbols.json`）：`min_margin_usdt` 100→**40**、`notional_floor_default` 100→**200**、`max_notional_default` 300→**500**（类别上限/下限同步 500/200）。23 `_DEFAULT_CONFIG.leverage` 5→**3**，与 40/22 对齐；50 声明上限改为读注册表 `max_notional_default`（不再硬编码 300）。

---

## 7. 运行与测试

```bash
python3 scripts/p4b_macro_constraint.py --dry-run          # 只打印不写盘
python3 scripts/p4b_macro_constraint.py                    # 写 40/macro_constraint.json
python3 scripts/p4b_macro_constraint.py --now 2026-12-02T00:00:00+00:00   # 测试固定时间
```

- 日更：`scripts/run_daily_pipeline.sh` 已接入 p4b（每步硬超时，卡死 1h 内转 JobFailed）。
- 测试：`tests/test_macro_constraint.py`（状态映射、滞回、TTL、stale 衰减、单日限幅、fail-safe、原子写）。
