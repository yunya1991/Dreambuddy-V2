# BDSM 估值体系 v2 — Spec

> **版本**: v0.3.4 ｜ **日期**: 2026-12-14 ｜ **状态**: Draft（P1 计算/影子/统计执行器已落地；P1-06 尚无有效样本与预注册批准，真实 pooled、生产覆盖与假设有效性未验收）
> **归属**: 11-易经推理系统 / BDSM 子系统
> **上游调研**: [BDSM 完整估值体系—调研评估](./2026-12-13-bdsm-valuation-system-research.md) · [传统金融基本面估值调研总结](./2026-12-13-traditional-finance-valuation-research.md)
> **评审记录**: [Spec 评审报告（v0.2）](./2026-12-13-bdsm-valuation-system-spec-review.md)
> **关联**: [同赛道估值 SPEC](./2026-10-07-sector-valuation-comparison-spec.md) · [BDSM 价值缩放 SPEC](./2026-09-02-bdsm-value-scaling-spec.md) · [23 跨资产语义映射](../../../23-四层闭环自进化交易架构/docs/RESEARCH-20261205-跨资产八维语义映射与降级评估.md) · [40 资产注册表](../../../40-周期神经网络系统/asset_classes.py)
> **边界**: 估值只回答「贵/便宜/区间/置信度」，不直接输出买卖点；不替代 BDSM 三层置信度开仓框架

---

## 0. 决策摘要（ADR）

| ID | 决策 | 理由 | 代价 |
|---|---|---|---|
| **V1** | 美林时钟以 29 `cycle_regime` 为唯一 SSoT，40 `p2_asset_rotation` 降级为「真实资金印证」，43 FEDFUNDS 硬映射仅作 fallback | 29 具备 as-of 可重放、软分数、2 日确认与转移矩阵 | 需双跑 ≥1 季度与迁移期 |
| **V2** | 宏观层改为**方法级敏感度** `β_macro`，不再输出统一类别乘数 | 统一乘数无法套 NVT/黄金/商品曲线；方法级回归可校准、可证伪 | 需要滚动回归与显著性门槛 |
| **V3** | 引入 `peer_group`（估值可比组）；`asset_class` 龙头只做类级别中枢，成员相对用 `peer_group` 龙头 | 把 JPM 与 NVDA、XLE 与 SPY 直接对比不成立 | 需新增 peer_group 注册表 |
| **V4** | 拆分 `fundamental_valuation_percentile` 与 `technical_extension_percentile` | 现行 `valuation_percentile` 是 MA200 技术代理 | 需消费者迁移与兼容期 |
| **V5** | 相关性补维限定 `peer_group` 内，peer 选择三层（业务→基本面→残差相关），收缩 + provenance + 不得单独触发交易 | 价格相关 ≠ 基本面可比；共同因子会造伪信号 | 覆盖提升有限，低置信度 |
| **V6** | 数据健康门禁：全中性/低覆盖必须告警并标 `degraded` | 当前全中性无人发现 | 告警治理成本 |
| **V7** | 扩展顺序：加密 → 美股 → 商品/贵金属 → 利率/信用；不直接扩大实盘池 | 对齐 2026-12-05 决策 | 跨类上线较晚 |
| **V8** | 估值 v2 默认影子模式（`ENABLE_VALUATION_V2=false`），关断时字节等价现状 | 保护 BDSM 主链路 | 需双跑对照 |
| **V9** | 宏观对出场只**调阈值**，不直接触发 `value_exit` | 保持「估值不投票方向」；避免宏观黑箱直接砍仓 | 宏观影响变间接 |
| **V10** | 类内横向对比优先「横截面回归残差分位」，仅当 pooled 样本 ≥8 才启用 | 裸百分位无法区分高增长溢价与高估 | 多数子赛道需 pooled 回归 |
| **V11** | 质量门控（ROIC-WACC、毛利率稳定性、协议价值捕获率） | 防价值陷阱 | 多一个数据依赖 |
| **V12** | 合成分输出区间与置信带 | 估值本质是区间 | 下游需适配区间 |
| **V13** | 权重为**条件权重**：方法不可用即置 0 并归一化 | 避免样本不足时权重失真 | 方法组合随数据变化 |
| **V14** | `valuation_v2` 独立命名空间，旧字段保留一个版本周期 | 消费者多，不能直接改语义 | 需双写与契约测试 |
| **V15** | 数据关闭 G1 的标准改为「方法可用率」，不是「标的数量」 | 当前数据无法支撑全量关闭 | 验收更保守 |
| **V16** | 回测指标与阈值在 Phase 1 前预注册 | 防止事后挑指标 | 需要提前锁定假设 |

---

## 1. 问题与目标

### 1.1 问题

1. `valuation_percentile` 实质为 `max(phase 估值分位, MA200 偏离×2+50)`，不是基本面估值。
2. 横向估值数据链断裂：本地快照 `waterlines=[]`、`e8=0`、多维估值无维度数据。
3. 研究范围仅加密 6 赛道、10 币；40 域 11 大类 100+ 标的未接入。
4. 美林象限只影响仓位/板块偏好，没有可解释的估值传导。
5. 无 peer_group、无跨类、无缺失数据裁决、无有效性回测。

### 1.2 目标

| # | 目标 | 可验证结果 |
|---|---|---|
| G1 | 每个标的输出统一估值快照 | `valuation_v2.snapshot.v1` 字段完整率 100% |
| G2 | 加密横向估值恢复非中性 | `waterlines` 非空，方法可用率 ≥60% |
| G3 | 宏观以可校准方式影响估值阈值 | `β_macro` 输出显著性与来源，回测有增量 |
| G4 | 美股/商品/贵金属/利率各有 peer_group realization | 每组至少龙头 + 2 成员可估值 |
| G5 | 缺失数据可在 peer_group 内裁决 | 补维覆盖提升，消融无退化 |
| G6 | 估值 v2 相对现行代理有可量化增量 | Calmar/胜率/回撤至少一项显著 |

### 1.3 非目标

- 不输出买卖指令；不替代三层置信度框架。
- 不做跨资产类代填。
- 不做点估计「公允价值」承诺。
- 不引入 LLM 参与估值计算。
- 不把未登记标的纳入估值池（40 注册表 + peer_group 注册表为 SSoT）。
- 不追求日频实时估值。

---

## 2. 术语、层级与计算口径

### 2.0 标的层级（新增）

```
asset_class（40 注册表，11 类）
   └── peer_group（估值可比组，新增 SSoT）
          └── symbol
```

- `asset_class`：宏观与风险预算层级，来自 [40 asset_classes.py](../../../40-周期神经网络系统/asset_classes.py)。
- `peer_group`：估值可比层级，按「业务模式 + 收入驱动 + 风险/增长相似 + 流动性」划分，**每组 ≥5 成员**（不足 5 标记 `insufficient_peers`，只降级不硬比）。
- `peer_group` 注册表必须落在代码/配置（建议 `40-周期神经网络系统/config/peer_groups.yaml` 或 `peer_groups.py`），不得只写在文档里；与 40 `asset_classes` 同源维护，防漂移。

#### 2.0.1 加密 peer_group

| peer_group | 成员 | 龙头 | 成员数 | 备注 |
|---|---|---|---:|---|
| `crypto.l1_major` | ETH/SOL/BNB/ADA/AVAX/NEAR | ETH | 6 | BTC 单列锚 |
| `crypto.l1_btc` | BTC | BTC | 1 | 类锚，不做横向分位 |
| `crypto.l1_privacy` | ZEC | ZEC | 1 | 仅纵向 |
| `crypto.dex` | UNI/CRV/1INCH/CAKE/SUSHI | UNI | 5 | 达标 |
| `crypto.lending` | AAVE/COMP/MKR/LDO | AAVE | 4 | 不足，pooled DeFi 回归 |
| `crypto.l2` | OP/ARB/MATIC/STX | ARB | 4 | 不足，pooled |
| `crypto.perp_dex` | HYPE/GMX/GNS/DYDX | HYPE | 4 | 不足，pooled |
| `crypto.meme_coin` | DOGE/SHIB/PEPE/WIF | DOGE | 4 | 只用 MC/Volume |
| `crypto.meme_platform` | PUMP | PUMP | 1 | 单列 |

#### 2.0.2 美股 peer_group

| peer_group | 成员 | 龙头 | 成员数 |
|---|---|---|---:|
| `us.semis` | NVDA/AMD/AVGO/TSM/ASML/MU/ARM | NVDA | 7 |
| `us.software_platform` | AAPL/MSFT/GOOGL/AMZN/META/NFLX | MSFT | 6 |
| `us.financials` | GS/JPM/V/BRKB/IBKR | JPM | 5 |
| `us.crypto_equity` | COIN/MSTR/HOOD/CRCL | COIN | 4 |
| `us.energy_equity` | XOM/CVX/OXY | XOM | 3 |
| `us.industrial` | GE/DELL | GE | 2 |

成员不足 5 的组：横向分位不可用，退回「资产类中位数 + `insufficient_peers`」，不强行比较。

#### 2.0.3 ETF / 商品 / 贵金属 / 利率

| peer_group | 成员/锚 | 处理 |
|---|---|---|
| `etf.broad` | SPY/QQQ/IWM | 用指数层 PE/盈利收益率；无成分聚合则只做流/动量，不做估值 |
| `etf.sector` | SMH/SOXX/XLE/XLV/XBI/URNM/XLF/DRAM/SHLD | 无持仓数据 → 估值 `unavailable`，只做同类中位数 |
| `etf.bond` | TLT | 用实际利率/久期，不用 PE |
| `commodity.energy` | CL/BZ/NG | 曲线 + 库存 + 成本曲线 |
| `commodity.industrial` | XCU | 库存 + 成本曲线 |
| `metal.precious` | XAU/XAG/XPT/XPD | 实际利率 + 金银比 + 矿业成本；成员 4，不做横向分位 |
| `rates.credit` | TLT/信用利差 | 实际利率 + 期限利差 + 信用利差 |

**ETF 硬约束**：当前无持仓/成分权重数据，禁止伪造「成分聚合」；`etf.sector` 在数据补齐前只输出资金流与动量，不输出 PE 类估值。

### 2.1 术语

| 术语 | 定义 |
|---|---|
| `peer_group` | 估值可比组；横向对比与补维的最小单位 |
| `vertical_percentile` | 当前方法值在自身历史中的分位 [0,100]；≥180 周点 |
| `horizontal_percentile` | 当前方法值在 peer_group 内的分位；成员 ≥5 |
| `leader_center` | peer_group 龙头自身纵向分位 |
| `class_center` | 类内非龙头成员纵向分位的加权中位数（与调和均值平均） |
| `relative_to_leader` | `log(member_multiple / leader_multiple)` 的 peer_group 内分位 |
| `relative_to_class` | 相对类内中枢的对数偏离 |
| `macro_support` | 宏观环境对估值扩张的支持度 ∈[-1,1] |
| `β_macro` | 方法级宏观敏感度；不显著时置 0 |
| `imputed` | peer_group 内补维值，必带 confidence 与 provenance |
| `undervalued_score` | 合成低估分 ∈[-1,+1] |
| `input_confidence` | 宏观输入置信度（象限、β 显著性、新鲜度） |
| `evidence_confidence` | 方法证据置信度（方法、数据质量、新鲜度） |

### 2.2 分位与中心

```
P_v(m) = rank(current_m in own_history) / N * 100
P_h(m) = rank(current_m in peer_group) / M * 100

# 类内中心：排除龙头，避免双重影响
members_ex_leader = peer_group members - leader
class_median_pct = weighted_median(P_v(m_i), w=evidence_confidence_i)
center_h = harmonic_mean(m_i for i in members_ex_leader)
center_h_pct = percentile(center_h in pooled_history)
class_center = (class_median_pct + center_h_pct) / 2
```

- 倍数右偏：中位数 + 调和均值平均；均值仅作对照。
- 若排除龙头后成员 <4，则允许包含龙头，但龙头权重固定为 `1/n`，并标 `leader_included`。
- 样本不足 → 方法 `available=false`；不参与合成。

### 2.3 龙头相对（peer_group 级）

```
relative_to_leader = log(member_multiple / peer_leader_multiple)
leader_relative_pct = rank(relative_to_leader in peer_group) / M * 100
```

- `asset_class` 龙头（如 BTC、US500、XAU、CL）只用于类级别中枢与宏观印证。
- 成员相对估值一律用 `peer_group` 龙头；不足 5 成员时不做横向分位。

### 2.4 宏观：方法级敏感度（替代统一乘数）

```
# 仅对现金流类方法估计
log m_t = α + β_macro · x_t + ε_t
x_t = [real_rate_t, erp_proxy_t, regime_score_t]

β_macro 估计：滚动 3 年、Newey-West 标准误、向 0 收缩（Bayesian prior）
显著性门槛：|t| ≥ 1.5 且 95% CI 不含 0，否则 β_macro = 0

m_fair = m_base · exp(β_macro · (x_now - x_hist_median))
```

适用范围：

| 方法 | 是否用 β_macro | 替代 |
|---|---|---|
| `token_holder_p_f`、`nvt`、`pe`、`ev_ebitda`、`fcf_yield`、`earnings_yield`、`justified_p_b` | 是 | — |
| `real_rate_anchor`（黄金） | 否 | 直接用实际利率/美元/央行流 |
| `carry_inventory`（商品） | 否 | 直接用曲线/库存/成本 |
| `rates_credit` | 否 | 直接用实际利率/期限/信用利差 |

宏观对出场只调阈值：

```
macro_support = tanh(0.5 · (z_real_rate + z_erp + 0.5 · regime_score))
threshold_eff = clamp(threshold_base + γ · macro_support · 10, base-5, base+5)
γ = 1.0；无 β 显著或象限未知时 macro_support = 0
```

- 禁止 `macro_multiplier < 0.95 → reduce30` 这类直接触发。
- `input_confidence = min(regime_confidence, β_significance, data_freshness)`，不用乘法链。

### 2.5 美林 SSoT 迁移

| 项 | 规则 |
|---|---|
| SSoT | 29 `event_driven/cycle_regime.py`，由 `scripts/build_cycle_regime.py` 与 nightly runner 产出 |
| 40 `p2_asset_rotation` | 保留运行，作为「真实资金印证」；输出带 `regime_source=40.p2` |
| 双跑期 | 29 与 40 同时产出 ≥1 个季度，记录象限一致率、资产动量印证 |
| 切换 | 一致率达标后，40 daily pipeline 改为读取 29 产出；不一致时以 29 为准并告警 |
| 43 fallback | `ENABLE_43_REGIME_FALLBACK=true` 时保留 FEDFUNDS 映射，默认 false；输出标 `regime_source=43.fallback` |
| 缺失 | 29 不可用 → 用 40 p2；两者都不可用 → `regime_unknown`，`macro_support=0` |

**2026-12-13 首次双跑结果**（`40/runtime/merrill_dual_run_20261213.json`）：

- 29：`reflation`（growth=down, inflation=down, growth_score=0.163, inflation_score=0.0, `pmi_missing` 4365 行）。
- 40：`stagflation`（INDPRO YoY 1.19% < 1.5，CPI YoY 3.33% > 2.5）。
- `agree=false`。差异根因：29 用 3M 动量 + 扩张窗 p40/p60 软分数，40 用 YoY 阈值 1.5/2.5。
- 结论：**分歧显著，暂不切换 SSoT**；继续双跑，并把一致率作为切换门槛。

**v0.3.2 建议量化门槛（待用户确认；达到后只允许进入切换评审，不自动切换）**：

| 条件 | 建议值 | 当前 |
|---|---:|---:|
| 两侧均可用的共同交易日 | ≥60 | 1 |
| 总体象限一致率 | ≥70% | 0% |
| 最近 20 日一致率 | ≥60%，且满 20 个共同样本 | 0/1 |

汇总命令：`python3 40-周期神经网络系统/scripts/merrill_dual_run.py --summary-only`。
报告：`40/runtime/merrill_agreement_summary.json`。`ssot_switched` 恒为 false，
切换仍需单独修改 40 daily pipeline、`regime_source` 全链路与 43 fallback 开关。

### 2.6 合成

```
evidence_conf_i = min(method_conf_i, data_quality_i, freshness_i)
normalized_pct_i = residual_pct_i        # pooled 样本 ≥8
                 = raw_percentile_i      # 否则
weighted_pct = Σ(w_i·evidence_conf_i·normalized_pct_i) / Σ(w_i·evidence_conf_i)
quality_gate = 1.0 if quality_score >= 0.3 else 0.7
undervalued_score = clamp((1 - weighted_pct/50)·quality_gate, -1, 1)
```

- 至少 1 个**真实方法**且真实方法权重 ≥50%，否则不输出合成分。
- 补维方法合计贡献 ≤30%。
- `residual_pct`：pooled peer_group 内 `log(multiple)` 对增长、利润率、风险回归后的残差分位。
- 合成分同时输出 `interval`（bootstrap 或置信带）。

---

## 3. 架构与模块

```
数据层（19-DAL / 40 产出物 / 18-PG）
   │
L0 宏观环境：macro_sensitivity（方法级 β_macro + macro_support）
   │  regime, β, macro_support, input_confidence
   ▼
L1 估值层级：peer_group registry → leader_center + class_center
   │  peer_group, leader, relative_to_leader, class_center
   ▼
L2 方法注册表：method_registry → 各资产类 realization
   │  crypto / us_stock / us_etf / commodity / metal / rates / fx
   ▼
L3 缺失裁决：correlation_adjudicator（peer_group 内三层选择）
   │  imputed, confidence, provenance
   ▼
合成编排：valuation_orchestrator → valuation_v2.snapshot.v1
   │
BDSM 快照（value_exit 阈值 / cap_multiplier / 候选池）
```

### 3.1 模块清单（全部包化导入，禁止 `sys.path.insert`）

| 模块 | 职责 |
|---|---|
| `valuation/types.py` | 契约 dataclass / 枚举 / degraded 码 |
| `valuation/peer_groups.py` | peer_group 注册与校验（与 40 同源） |
| `valuation/macro_sensitivity.py` | β_macro 回归、显著性与 macro_support |
| `valuation/leader_center.py` | peer_group 龙头/类内中心 |
| `valuation/method_registry.py` | 方法注册、条件权重、fallback |
| `valuation/crypto_methods.py` | token_holder_p_f、NVT、MC/TVL、质量 |
| `valuation/equity_methods.py` | PE/EV-EBITDA/残差/营收/FCF/质量 |
| `valuation/commodity_methods.py` | 曲线、库存、成本 |
| `valuation/metal_methods.py` | 实际利率、金银比、矿业成本 |
| `valuation/rates_methods.py` | 实际利率、期限、信用利差 |
| `valuation/correlation_adjudicator.py` | 三层 peer + 残差相关 + 收缩 |
| `valuation/orchestrator.py` | 合成与快照 |
| `valuation/health.py` | 覆盖/新鲜度/中性告警 |

### 3.2 开关

| 开关 | 默认 | 说明 |
|---|---|---|
| `ENABLE_VALUATION_V2` | false | 总开关；关断字节等价 |
| `ENABLE_VALUATION_CORRELATION` | false | 补维 |
| `ENABLE_VALUATION_MACRO_SENSITIVITY` | false | β_macro |
| `ENABLE_VALUATION_PEER_GROUP` | false | peer_group 横向 |
| `ENABLE_43_REGIME_FALLBACK` | false | 43 FEDFUNDS 兼容 |
| `ENABLE_VALUATION_HEALTH_GATE` | true | 健康门禁（只告警） |

---

## 4. 方法注册表与条件权重

### 4.1 按 peer_group 配置

| peer_group | 方法（权重） | 条件 |
|---|---|---|
| `crypto.dex` / `crypto.lending` | token_holder_p_f 0.35 / residual_p_f 0.20 / mc_tvl 0.20 / quality 0.15 / vertical_mc 0.10 | residual 需 pooled DeFi n≥8；TVL 需协议数据 |
| `crypto.l1_major` / `l1_btc` | nvt 0.40 / residual_nvt 0.20 / staking_yield 0.15 / quality 0.15 / vertical_mc 0.10 | residual 需 L1 n≥8 |
| `crypto.meme_coin` | mc_volume 0.50 / momentum 0.30 / vertical_mc 0.20 | 不做 P/F 与质量 |
| `us.semis` / `us.software_platform` / `us.financials` | pe 0.20 / ev_ebitda 0.20 / residual 0.20 / revenue_growth 0.15 / fcf_yield 0.10 / quality 0.15 | residual 需组内 n≥8；financials 用 justified_p_b 替代 EV/EBITDA |
| `us.crypto_equity` / `us.energy_equity` / `us.industrial` | pe 0.25 / ev_ebitda 0.25 / revenue_growth 0.20 / fcf_yield 0.15 / quality 0.15 | 组内 <5 → 横向降级 |
| `etf.broad` | index_earnings_yield 0.50 / erp 0.30 / flow 0.20 | 需指数层 PE；否则 unavailable |
| `etf.sector` / `etf.bond` | flow 0.50 / momentum 0.50（仅描述） | 无持仓数据，不输出估值合成分 |
| `metal.precious` | real_rate_anchor 0.45 / gold_silver_ratio 0.20 / mining_cost 0.20 / cot_z 0.15 | COT ≥52 周；成员 4 → 不做横向分位 |
| `commodity.energy` / `industrial` | carry_inventory 0.40 / cost_curve 0.30 / cot_z 0.30 | 库存/COT ≥52 周 |
| `rates.credit` | real_rate 0.40 / term_spread 0.30 / credit_spread 0.30 | FRED 可用 |
| `fx` | ppp_reer 0.60 / carry 0.40 | 仅宏观 |

### 4.2 条件权重与 fallback

```
for method in configured_methods:
    if not available(method): weight = 0
weights = normalize(weights)
```

| 场景 | fallback |
|---|---|
| `residual` 不可用 | 权重并入主方法（P/F 或 PE/EV）与 vertical |
| `mc_tvl` 不可用 | 并入 token_holder_p_f |
| `quality` 不可用 | 并入主倍数，标 `quality_missing` |
| peer_group 成员 <5 | 横向、residual 均不可用；只用纵向 + 类中位数 |
| 真实方法 <1 或真实权重 <50% | 不输出合成分 |

### 4.3 方法最小样本

| 方法 | 最小样本 | 不足处理 |
|---|---|---|
| 纵向分位 | 180 周点 | `insufficient_history` |
| 横向分位 | 5 成员 | `insufficient_peers` |
| 横截面回归 | 8（组内或 pooled） | 退回裸百分位 |
| COT | 52 周 | 用 z-score 或 unavailable |
| 库存 | 52 周 | 同上 |
| 黄金供需 | 8 季度 | 仅背景，不做分位 |
| 美股财报 | 8 季度 | 同业中位数 + `partial` |

### 4.4 方法定义

| 方法 | 定义 | 用途 |
|---|---|---|
| `token_holder_p_f` | 市值 /（90d fees × 价值捕获率 × 4） | DeFi 主方法，分子分母同索取权人 |
| `normalized_fees` | 90d 中位数 × 4 年化 | 降周期噪声 |
| `nvt` | 市值 / 90d 中位链上交易额 | L1 主方法 |
| `residual_multiple` | pooled `log(multiple)` 回归残差分位 | 区分合理溢价与高估 |
| `quality` | ROIC-WACC、毛利率稳定性、价值捕获率标准化 | 防价值陷阱 |
| `implied_growth` | 反推 DCF/P/F 隐含增长 | 诊断，不进合成分 |
| `justified_p_b` | `(ROE−g)/(k−g)` | 银行/金融 |
| `carry_inventory` | 曲线斜率 + 库存分位 + roll yield | 商品 |
| `real_rate_anchor` | 实际利率 + 美元 + 央行/ETF 流 | 贵金属 |
| `index_earnings_yield` | 指数盈利收益率 / ERP | ETF 宽基 |

方法准入（Damodaran 四步）：分子分母同索取权人；报告分布不只均值；倍数能被增长/利润率/风险解释；可比标的业务与基本面相似。

---

## 5. 统一输出契约 `valuation_v2.snapshot.v1`

```json
{
  "schema": "valuation_v2.snapshot.v1",
  "symbol": "UNI",
  "asset_class": "crypto",
  "peer_group": "crypto.dex",
  "leader": "UNI",
  "as_of": "2026-12-13",
  "macro": {
    "regime": "recovery",
    "regime_source": "29.cycle_regime",
    "regime_confidence": 0.62,
    "macro_support": 0.18,
    "input_confidence": 0.55,
    "beta": {"token_holder_p_f": -0.12, "significant": true},
    "degraded": []
  },
  "peer_center": {
    "leader_center": 72.0,
    "class_center": 58.0,
    "members_used": 4,
    "leader_included": false
  },
  "methods": [
    {
      "method": "token_holder_p_f",
      "raw": 12.4,
      "vertical_percentile": 35.0,
      "horizontal_percentile": 28.0,
      "residual_pct": 22.0,
      "relative_to_leader": -0.18,
      "relative_to_class": -0.22,
      "confidence": 0.80,
      "provenance": "defillama.fees_uniswap+coingecko.chart_uniswap",
      "available": true
    },
    {
      "method": "mc_tvl",
      "raw": null,
      "imputed": 0.92,
      "confidence": 0.35,
      "provenance": "peer:AAVE,MKR | partial_rho=0.61 | shrinkage=0.4",
      "available": false,
      "degraded": ["imputed_relaxed"]
    }
  ],
  "composite": {
    "weighted_percentile": 33.0,
    "real_weight_ratio": 0.78,
    "quality_score": 0.72,
    "undervalued_score": 0.34,
    "evidence_confidence": 0.58,
    "interval": [0.18, 0.46],
    "implied_growth": 0.21
  },
  "data_quality": "partial",
  "degraded": ["mc_tvl_imputed_relaxed"],
  "health": {"coverage_ratio": 0.67, "neutral_all": false}
}
```

### 5.1 degraded 码

| 码 | 含义 |
|---|---|
| `no_source` | 无数据源 |
| `insufficient_history` | 历史不足 |
| `insufficient_peers` | peer_group 成员不足 |
| `imputed_relaxed` | 补维且已收缩 |
| `stale_input` | 输入过期 |
| `regime_unknown` | 宏观不可用 |
| `neutral_all` | 全方法中性 |
| `etf_constituents_missing` | ETF 成分数据缺失 |
| `quality_missing` | 质量数据缺失 |

---

## 6. 与 BDSM 的集成

### 6.1 快照字段

每个 coin entry 新增：

- `valuation_v2`: 完整快照
- `fundamental_valuation_percentile`: 合成分分位
- `technical_extension_percentile`: 原 MA200 代理，不参与 `value_exit`
- `valuation_confidence`
- `valuation_degraded: []`

### 6.1.1 消费者清单与迁移（新增）

| 消费者 | 读取字段 | 用途 | 迁移 |
|---|---|---|---|
| 23 `dreambuddy_evolution/adapters/subsystem_bridge.py` | `valuation_percentile` | 进化特征 | 双写；改读 `valuation_v2.composite` |
| 42 `adapters/bdsm_state_adapter.py` | 快照字段 | 决策适配 | 加新字段；旧字段保留 |
| 34 `adapters/bdsm_fundamental_collector.py` | 采集/组装 | 前端数据 | 同步新字段 |
| 3.1 `src/lib/bdsm-api.ts`、`scripts/data_query_executor.py` | API 字段 | 前端展示 | 增列；旧列保留 |
| 18 `data_center/scheduler.py` | 触发/落库 | 调度 | 无语义变化 |
| 39 `scripts/gen_spacetime_events.py` | 估值分位 | 事件特征 | 双写 |

迁移规则：

1. 新字段用 `valuation_v2.*`，旧 `valuation_percentile` 保留一个版本周期。
2. 影子期双写新旧字段；契约测试覆盖两者一致性（旧 = 技术代理，新 = 基本面合成）。
3. 所有消费者适配且契约测试通过后，再弃用旧字段。

### 6.2 `value_exit` 三门控（宏观只调阈值）

```
纵向：fundamental_pct > threshold_v → reduce30；> threshold_v+10 → full_exit（需横向不便宜）
横向：leader_relative_pct > 85 且 class_center > 80 → reduce30
宏观：threshold_v = clamp(85 + γ·macro_support·10, 80, 90)
基本面恶化：bds_score < 0 → full_exit
```

优先级：`full_exit > reduce30 > none`；E8 保留为横向子项。

质量门控：

```
if quality_score < 0.3: 禁止把「低估」升级为标准仓，仅观察/小仓
```

`implied_growth` 只诊断：隐含增长显著高于同业/自身历史 → 标 `expectations_gap`，不直接触发。

### 6.3 `cap_multiplier`

```
cap_multiplier *= confidence_factor
confidence_factor = clamp(0.7 + 0.3·evidence_confidence, 0.7, 1.0)
```

- `insufficient` 或补维为主 → 0.7。
- 不改变 `rank` 与三层置信度框架。

### 6.4 候选池与风险预算

- BDSM 10 币权威池不变。
- 候选池：`undervalued_score > 0.3` 且 `catalyst > 0.3`，仅小仓。
- 候选池与标准仓**共享** `macro_constraint` 的 gross/per_class/per_symbol 上限；不额外加杠杆。
- 单标的上限取 `min(候选池配额, macro_constraint per_symbol)`。
- 未登记资产不得进入候选池。

---

## 7. 数据需求、来源与覆盖可行性

### 7.1 数据源闭环表

| 数据 | 来源/接口 | 历史长度 | 频率 | Owner | 失败降级 |
|---|---|---|---|---|---|
| 市值/价格 | CoinGecko `chart_*`、OKX、yfinance | 现有 | 日 | 18 采集 | 同类补维 |
| 协议费用 | DeFiLlama `/protocol/{slug}` | 需回填 2y | 日 | 18 采集（P0 立项） | 补维/降级 |
| 协议 TVL | DeFiLlama `/protocol/{slug}` | 需回填 2y | 日 | 18 采集（P0 立项） | 补维 |
| 美股快照 | yfinance `stock_info_*` | 现有 6 只 | 日 | 18 采集（P0 扩 28） | partial |
| 美股财报 | yfinance financials / SEC XBRL | 需回填 8 季度 | 季 | 18 采集（P0 立项） | 同业中位数 |
| COT | CFTC 历史 | 需回填 ≥52 周 | 周 | 18 采集（P0 立项） | z-score/unavailable |
| LME 库存 | LME/Westmetall | 需回填 ≥52 周 | 日/周 | 18 采集（P0 立项） | unavailable |
| 黄金供需 | WGC | 需 ≥8 季度 | 季 | 18 采集（P0 立项） | 仅背景 |
| 实际利率 | FRED T10YIE/DFII10 | 现有 5,973/5,972 点 | 日 | 19-DAL | 用 CPI 同比 fallback |
| 宏观序列 | FRED INDPRO/CPI/ICSA 等 | 现有 | 月/周 | 19-DAL | `regime_unknown` |
| PMI | 无 | — | 月 | — | 标 `no_source`，增长用 INDPRO/ICSA |
| ETF 持仓/成分 | 发行人/指数商 | 无 | — | 待立项 | `etf_constituents_missing` |

**读取纪律**：本地优先 19-DAL 只读；云端 `FV_STORE_BACKEND=postgres` 或 DAL；禁止写生产表。

### 7.2 覆盖可行性矩阵（G1 关闭标准）

**G1 关闭定义**：该 peer_group 中 ≥60% 成员拥有 ≥2 个真实方法且 ≥1 个纵向分位，且成员数 ≥5；不足则不算关闭。

**2026-12-13 实测**（`40/runtime/coverage_matrix_20261213.json`，31 个 peer_group）：

| 状态 | 数量 | 组 |
|---|---:|---|
| `closed` | 0 | 无 |
| `partial` | 2 | `us.semis`、`us.software_platform`（均因 180 周 PE 纵向历史不足，closure=0） |
| `insufficient_members` | 24 | 多数加密组（defi/l2/perp/meme 等）与 ETF 子组、商品/贵金属/利率/FX |
| `no_source` | 5 | `crypto.l1_alt`、`us.financials`、`apac.index`、`cn.equity` 等 |

关键事实：

- 加密 DeFi/L2/Perp/Meme 组因 40 注册表成员不足 5，只能做纵向/pooled 回归，**不能关闭 G1**。
- `crypto.l1_major` 有 6 成员，但 NVT 不足 90 点且没有 180 周 NVT 历史；最新矩阵不再列为 partial。
- 美股只有 6 只有 `stock_info`，`stock_financials` 为空；当前 PE/增长/质量字段可点亮部分方法，但无 180 周 PE 历史，因此两个美股组都不能关闭。
- v0.3.2 已把 `vertical` 从“30 个价格点”修正为“估值倍数自身 ≥180 个 ISO 周”；COT/LME 按 ≥52 个 ISO 周，EV/EBITDA 还要求企业价值与至少 8 季 EBITDA。旧版“1 closed”结论作废。
- ETF 无成分/指数 PE 数据，全部 `insufficient_members` 或 `no_source`。
- 利率/贵金属有 FRED 硬变量，但成员数不足 5，不满足 peer_group 门槛。

**结论**：G1 关闭必须以「数据回填 + 成员登记」为前提，不能按标的数量宣称覆盖。

---

## 8. FAIL-OPEN、置信度与可观测性

| 场景 | 行为 |
|---|---|
| 单方法无数据 | `available=false`，权重 0 |
| peer_group <5 | 横向/残差不可用，标 `insufficient_peers` |
| 宏观缺失/过期 | `regime_unknown`，`macro_support=0`，阈值回到 base |
| β_macro 不显著 | β=0，只保留硬变量 |
| 真实方法 <1 或真实权重 <50% | 不输出合成分 |
| 全方法中性 | `neutral_all=true`，告警，不输出可交易信号 |
| 补维不稳定 | 不补维，保留 `no_source` |
| ETF 无成分 | `etf_constituents_missing`，只输出流/动量 |
| 开关关闭 | 字段中性默认，字节等价 |

健康门禁：

- `coverage_ratio < 0.5` → `partial`，`evidence_confidence ×0.7`。
- `coverage_ratio < 0.3` → `insufficient`，禁止进入候选池。
- 连续 2 日 `neutral_all` → 告警升级。
- 输入 `age > TTL` → `stale_input`，不参与合成。

置信度模型：

```
input_confidence   = min(regime_confidence, β_significance, freshness)
evidence_confidence = min(method_confidence, data_quality, freshness)
```

禁止把 `regime × data_quality × method` 连乘。

---

## 9. 验证与回测（预注册）

### 9.1 预注册表（Phase 1 前锁定）

| 假设 | 指标 | 阈值 | 样本/检验 | 决策人 |
|---|---|---|---|---|
| H1 基本面分位优于 MA200 代理 | 过早 exit 比例、Calmar | 过早 exit 改善 ≥10pp；Calmar 不劣化 | 2024-01 至 2026-09，walk-forward，paired bootstrap | 用户 |
| H2 水位 ≥80 后 30d 为负 | 30d 平均收益 | <0，t 检验 p<0.1，n≥30 | 历史赛道 | 用户 |
| H3 龙头相对低估 + 催化有超额 | 30d 超额、胜率 | 超额 >0；胜率 ≥55%，n≥50 | 分组回测 | 用户 |
| H4 方法级宏观敏感度有增量 | 类级别收益/回撤 | 收益/回撤 +10% | 固定 β=0 vs 动态 β | 用户 |
| H5 补维不退化 | 覆盖率、组合 Sharpe | 覆盖 +20pp；Sharpe 下降 ≤5% | 消融 | 用户 |
| H6 质量门控减少价值陷阱 | 最大回撤、胜率 | 回撤 -10% 或胜率 +5pp | 低估组合 | 用户 |
| H7 残差分位优于裸百分位 | 超额、回撤 | 超额 +5pp 或回撤 -10% | 同批标的 | 用户 |
| H8 利率锚优于手填乘数 | 收益/回撤 | +10% | 对照 | 用户 |
| H9 区间有效 | 区间覆盖率 | 80% 区间覆盖 75-85% | 滚动检验 | 用户 |

纪律：walk-forward、无未来函数、分 regime/市值层/牛熊；预注册后不得事后换指标；不显著则不接入决策。

---

## 10. 分阶段任务（TDD）

### Phase 0：数据链、层级与口径（不新增估值模型）

| ID | 任务 | 验收 |
|---|---|---|
| VS2-P0-01 | BDSM 读路径统一（DAL/PG） | 5 日快照 waterlines 非空 |
| VS2-P0-02 | 健康门禁 + `neutral_all` 告警 | 断数据触发告警 |
| VS2-P0-03a | 29/40 美林双跑，记录一致率 | 日报输出一致率与差异 |
| VS2-P0-03b | 切换 SSoT + 43 fallback 开关 | `regime_source` 全链路可读 |
| VS2-P0-04 | fees/TVL/财报/COT/LME 回填立项 | 数据源闭环表 `ok/no_source` |
| VS2-P0-05 | 40 产出物新鲜度门禁 | 过期输入不使用 |
| VS2-P0-06 | 90d 中位数/年化 + `token_holder_revenue` 口径 | 口径单测 |
| VS2-P0-07 | 覆盖可行性矩阵 + G1 关闭标准 | 每 peer_group 状态表 |
| VS2-P0-08 | 消费者清单 + `valuation_v2` 命名空间 + 契约测试 | 23/42/34/3.1/39 双写通过 |
| VS2-P0-09 | `peer_groups` 注册表（代码/配置） | 与 40 资产注册表校验通过 |

### Phase 1：加密方法 + 验证

| ID | 任务 | 验收 |
|---|---|---|
| VS2-P1-01 | `types.py` + `method_registry` + 条件权重 | **代码完成**：8 项单测覆盖 fallback、真实权重 ≥50%、补维 ≤30%；不等于真实数据可合成 |
| VS2-P1-02 | crypto methods（P/F、NVT、MC/TVL、质量） | **计算代码完成**：P/F/NVT/MC/TVL/质量与缺失门禁有单测；“6 组可估”未达，生产覆盖待回填 |
| VS2-P1-03 | peer_group 龙头/类内中心 | **代码完成**：排除/纳入 leader、固定 `1/n`、加权中位数、调和均值有单测；多数组不足 5 成员，不做横向准入 |
| VS2-P1-04 | pooled 回归残差（DeFi/L1） | **估计器代码完成**：完整样本 ≥8、自由度/满秩门禁、不足回退裸分位；**H7 未验证**，尚未接真实 pooled 面板 |
| VS2-P1-05 | `quality` 与 `implied_growth` | **估计器完成，校准未完成**：质量/诊断、macro 空态、60 月/20 季 β、NW lag=3、`N(0,0.1)` 斜率先验、CI/t 收缩规则有单测；尚未用真实 PIT 宏观面板产出可用 β，也未证明 H4/H8 增量 |
| VS2-P1-06 | H1/H2/H3/H7 回测 | **执行器/数据门禁完成，假设未检验**：H1/H2/H3/H7、Holm 校正、非重叠收益、只读快照对齐和 CLI 已实现；协议未批准且真实 v2 准入事件为 0，不得宣称显著或无效 |
| VS2-P1-07 | 字段拆分 + 三门控（影子） | **代码完成**：`snapshot.v1` methods/composite/peer_center/macro；默认关闭保持 P0 结构，开启也不回写旧估值/评分/仓位/下单；180 周历史满足时可生成 block bootstrap 区间，否则 `null` |

### Phase 2：美股

| ID | 任务 | 验收 |
|---|---|---|
| VS2-P2-01 | 财报回填 8 季度 | semis/software/financials 可用 |
| VS2-P2-02 | peer_group 龙头 + 残差 + 质量 | 组内相对可解释 |
| VS2-P2-03 | ETF 降级处理 | `etf_constituents_missing`，不伪造估值 |

### Phase 3：商品 / 贵金属 / 利率

| ID | 任务 | 验收 |
|---|---|---|
| VS2-P3-01 | COT/LME 回填 ≥52 周 | 分位/z-score 可用 |
| VS2-P3-02 | 实际利率/金银比/矿业成本 | XAU/XAG 可估 |
| VS2-P3-03 | CL/BZ 曲线 + 库存 + 成本 | CL/BZ/NG 可估 |
| VS2-P3-04 | TLT/利率/信用 | FRED 可估 |

### Phase 4：相关性裁决与扩池

| ID | 任务 | 验收 |
|---|---|---|
| VS2-P4-01 | peer 三层选择（业务→基本面→残差相关） | 可复现，partial ρ 输出 |
| VS2-P4-02 | 收缩插补 + provenance | 真实方法 ≥1、补维 ≤30% |
| VS2-P4-03 | H5 消融 | 无退化才启用 |

### Phase 5：决策融合

| ID | 任务 | 验收 |
|---|---|---|
| VS2-P5-01 | 预注册锁定 | 指标/阈值/样本签字 |
| VS2-P5-02 | 影子对照 v2 vs 代理 | 指标对比报告 |
| VS2-P5-03 | 与 BCRM2.0/23 域接口对齐 | 语义一致 |
| VS2-P5-04 | 分批放开开关 | 回滚预案 |

---

## 11. 风险与硬边界

| 风险 | 缓解 |
|---|---|
| peer_group 漂移 | 注册表代码化，与 40 同源校验 |
| β_macro 多重共线/低功效 | 最小样本、Newey-West、向 0 收缩、不显著置 0 |
| 相关性补维伪信号 | 三层 peer + 残差相关 + 收缩 + 只降不升 + 消融否决 |
| 美林象限失真 | 只调阈值、置信度折扣、硬变量优先 |
| 跨类代填 | provenance/degraded + 代码层校验 |
| 数据回填延迟 | G1 关闭改为「方法可用率」，数据门控 |
| ETF 无成分 | 明确 `etf_constituents_missing`，不伪造 |
| 小样本过拟合 | 每方法最小样本 + walk-forward + 预注册 |

**硬边界**：

1. 估值不直接下单。
2. 跨资产类禁止搬运特有值；补维仅 peer_group 内。
3. 无 provenance 的值不得进入决策。
4. 未登记 `asset_class`/`peer_group` 的标的不得进入估值池。
5. 回测无增量不落地，保留影子。
6. 真实方法 <1 或权重 <50% 不输出合成分。

---

## 12. 待确认决策

| # | 决策 | 建议 |
|---|---|---|
| D1 | 美林 SSoT | 29 `cycle_regime`，双跑 ≥1 季度后切换 |
| D2 | 宏观传导 | 方法级 `β_macro`，宏观只调阈值 |
| D3 | 龙头锚定 | `peer_group` 龙头；asset_class 龙头只做类中枢 |
| D4 | 估值分位拆分 | 拆分基本面/技术面，`valuation_v2` 命名空间 |
| D5 | 相关性补维 | peer_group 内三层选择 + 残差相关 + 收缩 |
| D6 | 扩池标准 | 按「方法可用率」关闭 G1，不按标的数量 |
| D7 | 实盘池 | 不扩大；候选池共享 `macro_constraint` 风险预算 |
| D8 | 无增量处理 | 不落地，保留影子 |
| D9 | ETF 估值 | 无成分数据前只做流/动量，不做估值 |
| D10 | peer_group 注册表 | 落在 40 代码/配置，与资产注册表同源 |

---

## 13. 修订映射（v0.2 → v0.3，对应评审 B1-B7）

| 评审项 | v0.3 修订 | 落点 |
|---|---|---|
| B1 龙头粒度 | 新增 `peer_group` 层级与注册表；asset_class 龙头只做类中枢 | §2.0、§2.3、§3.1、D3、D10 |
| B2 宏观口径 | 统一乘数改为方法级 `β_macro`；宏观只调阈值 | §2.4、§2.6、§6.2、D2 |
| B3 回归样本 | 条件权重 + pooled 回归 + fallback 表 | §4.1、§4.2、§4.3、D6 |
| B4 相关性补维 | peer 三层选择 + 残差相关 + 真实方法 ≥1/补维 ≤30% | §2.6、§3、Phase 4、D5 |
| B5 数据闭环 | 数据源闭环表 + 覆盖可行性矩阵 + 最小样本 | §7、§4.3、G1/V15 |
| B6 SSoT 迁移 | 双跑、`regime_source`、43 fallback 开关 | §2.5、Phase 0、D1 |
| B7 消费者迁移 | 消费者清单 + `valuation_v2` 命名空间 + 双写 | §6.1.1、§5、V14 |
| P1-1 置信度 | `input/evidence` 拆分 + min | §8、§2.6 |
| P1-2 中心含龙头 | 排除龙头或权重 1/n | §2.2 |
| P1-3 分位断点 | 滚动窗口 + winsorize（实现细化） | §2.2、§4.3 |
| P1-4 方法样本 | 每方法最小样本表 | §4.3 |
| P1-5 候选池风控 | 共享 macro_constraint 上限 | §6.4 |
| P1-6 回测预注册 | 预注册表 | §9.1 |
| P1-7 实际利率/PMI | T10YIE/DFII10 主备；PMI 标 no_source | §7.1 |
| P1-8 ETF 成分 | 明确不可用，降级为流/动量 | §2.0.3、§7.1、D9 |

完整调研结论、采纳/拒绝清单与参考文献见 [传统金融基本面估值调研总结](./2026-12-13-traditional-finance-valuation-research.md)。

---

## 14. v0.3.1 实施细化（N1-N10）

| # | 细化决定 | 落点/文件 |
|---|---|---|
| N1 | `peer_groups` 注册表落 `40-周期神经网络系统/config/peer_groups.json`（schema 1.0）；读取模块 `force_vector/valuation/peer_groups.py`；校验器 `40/scripts/validate_peer_groups.py`；规则：leader ∈ members、symbol 全局唯一、pending 不得混入、min_members=5 | 已落地 |
| N2 | 成员不足 5 的组标 `insufficient_members`；不做横向分位；DeFi/L2/Perp 用 pooled 回归；G1 不关闭。当前 31 组中 24 组属于此类 | §7.2、`coverage_matrix.py` |
| N3 | `β_macro` 最小 60 个月观测（或 20 个季度）；最多 3 个回归量；Newey-West lag=3；先验 N(0, 0.1)；`|t|<2` 收缩 50%，`|t|<1.5` 置 0；样本不足一律 β=0 | §2.4 |
| N4 | 加密 `quality` 的价值捕获率来源：优先真实 `dailyHoldersRevenue` 序列；否则才用总费用 × 已核实的 `value_capture_ratio`。缺失标 `quality_missing`，禁止默认 1.0、禁止用价格推断 | §4.1、§4.2、§14.2 |
| N5 | ETF 指数层 PE 来源：指数商 factsheet 或持仓加权 PE；当前无源 → `etf_constituents_missing`，只输出流/动量，不做估值 | §2.0.3、D9 |
| N6 | 贵金属只有 4 个成员 <5，明确是「单资产锚定（实际利率/金银比）」而非同类横向对比；不宣称 G4 关闭 | §2.0.3、§7.2 |
| N7 | `γ` 默认 1.0，`macro_support` 位移硬上限 ±5 分；`regime_confidence<0.4` 时 γ=0.5；由 H4/H8 校准 | §2.4、§6.2 |
| N8 | 迁移契约测试语义：旧字段=MA200 代理（开关关闭时不变）；`fundamental_valuation_percentile`=phase 输入；`technical_extension_percentile`=MA200 代理；不做新旧等值断言；双写不互相覆盖 | `test_valuation_health_v2.py` |
| N9 | 新模块统一 `force_vector.valuation.*` 包化导入；测试用 `PYTHONPATH=11-易经推理系统/scripts/memory_l4`；不新增 `sys.path.insert`；40 侧脚本用同目录导入/importlib | 全部新文件 |
| N10 | 数据回填责任人：fees/TVL/财报/COT/LME/黄金供需 → 18-采集负责人；FRED/实际利率 → 19-DAL 负责人；peer_groups → 40-注册表负责人；消费方迁移 → 11-BDSM 负责人。每字段必须有 owner + fallback + 测试 | §7.1、P0-04 |

### 14.1 P0-04 数据回填子任务

| 子任务 | 目标 | 验收 | 负责人 |
|---|---|---|---|
| P0-04a | DeFiLlama fees 覆盖 SECTOR_MAP 全成员 | 5/27 → 目标 ≥80%，缺口列 `no_source` | 18-采集 |
| P0-04b | DeFiLlama 协议 TVL | 14 链 → 协议 TVL 可用 | 18-采集 |
| P0-04c | 美股 `stock_financials` | 28 只 × 8 季度 | 18-采集 |
| P0-04d | COT 历史 | 商品 ≥52 周 | 18-采集 |
| P0-04e | LME 库存 | 铜/镍/锌 ≥52 周 | 18-采集 |
| P0-04f | 黄金供需 | ≥8 季度 | 18-采集 |
| P0-04g | ETF 持仓/指数 PE | 有源则接入，无源则 D9 降级 | 18-采集 |

### 14.2 v0.3.2 口径补充（P0-05/P0-06）

**90d 正常化收入**：

- 窗口：截至 `as_of`（含）最近 90 个自然日，未来点排除，同日重复保留最后一条；
- 最小样本：≥60 个有效日点；不插值、不把 `fees_7d/30d` 滚动汇总伪装成日度值；
- 年化：`median(daily_fees) × 365`，不是均值，也不是 `fees_30d × 12`；
- 持有人收入：优先 `dailyHoldersRevenue` 真实序列；否则 `annualized_fees × value_capture_ratio`；
- 分配率缺失：`quality_missing`，`annualized_token_holder_revenue=null`，禁止默认 1.0；
- `token_holder_p_f = market_cap / annualized_token_holder_revenue`，分母 ≤0 或缺失时为 `null`；
- 最新费用/持有人收入观测超过 TTL：`stale_input`，`usable_for_p_f=false`，P/F 置空；
- 当前仅为 `normalized_revenue` 影子字段，不替换旧七信号，不改变评分/仓位。

**TTL**：chart/fees/TVL/日频利率 48h（部分 FRED 72h）；COT 10 天；LME 7 天；
美股财报与黄金供需 120 天；美股 `stock_info` 7 天；FRED 月频 45 天。
TTL 按 `data_at`（业务日期/报告期末），不是 `observed_at`；未知业务日期不可用于当前合成。
历史点仍可用于窗口分位，只有“最新一期是否新鲜”决定当前方法能否参与合成。

**回填写入**：`mm_metrics(source, sub_category, metric_name, metric_value, timestamp)`，
时间戳统一 UTC 日期；主表 `INSERT OR REPLACE`，vintage 仅值变化追加。
生产必须在云端经 GitHub 同步后以 `sudo -u luke` 执行，写前 `.backup`；
本地只写 `/tmp` 或测试临时库。`--execute` 必须显式 `--dst`，不带则只生成计划。

---

## 15. Phase 0 实施状态（2026-12-13）

### 15.1 已完成

| 任务 | 实现 | 验证 |
|---|---|---|
| P0-01 DAL 读路径 | `_store_port.py` 新增 `FV_STORE_BACKEND=dal`；`mm_metrics` → `metrics/timeseries` 合成；chart 按日重采样；`compute_signal`/`sector_waterline`/`compute_all` 解析 DAL 路径 | `test_store_port_dal.py` 5 项通过；DAL 快照 9/10 币非中性，6 条 waterline 非空 |
| P0-02 健康门禁 | `valuation/health.py`；`write_snapshot`/`neutral_snapshot` 写 `valuation_health`；`neutral_all` 告警 | `test_valuation_health_v2.py` 通过；实测 `status=ok, coverage=0.9` |
| P0-03a 双跑 | `40/scripts/merrill_dual_run.py`；29 临时输出 + 40 DAL 口径；报告 `40/runtime/merrill_dual_run_20261213.json` | 29=`reflation` vs 40=`stagflation`，`agree=false` |
| P0-07 覆盖矩阵 | `valuation/coverage_matrix.py`；G1 关闭含成员数、真实字段与历史周数门槛 | `40/runtime/coverage_matrix_20261213.json`；v0.3.2 重算为 0 closed / 2 partial / 24 insufficient / 5 no_source |
| P0-08 v2 影子与消费方 | 快照新增 `valuation_v2`、`fundamental/technical_valuation_percentile`、`valuation_confidence`；`valuation/consumers.json` | `test_valuation_health_v2.py`、`test_valuation_consumers_contract.py` 通过 |
| P0-09 peer_groups | `40/config/peer_groups.json` + `valuation/peer_groups.py` + 40 校验器 | `validate_peer_groups.py` 通过；`test_peer_groups_registry.py` 通过 |
| P0-04 回填能力 | 新增 19 包 `valuation_backfill.py`、18 CLI `backfill_valuation_inputs.py`；DeFiLlama 费用/持有人收入/协议 TVL、季度财报、COT/LME 历史、黄金指定季度；默认 dry-run、显式 dst、幂等 + vintage | UNI 真实临时库：2,962 费用日点、2,390 持有人收入日点、2,963 TVL 日点，共 8,322 行；重跑 vintage 新增 0；未写生产库 |
| P0-05 新鲜度 | `valuation/freshness.py`；频率 TTL、业务日期优先、artifact/input 两层；`health.py` 输出 `stale_inputs/unknown_inputs`；90d 过期禁止 P/F | `test_valuation_freshness.py`、健康测试通过；月频按月末、实际利率使用 DFII10 |
| P0-06 90d 口径 | `normalized_revenue.py`；90 自然日/≥60 点/中位数×365/真实持有人收入/quality_missing；ranker 单独提取影子字典，不进入旧数值评分 | 真实临时库 UNI：90/90 点，年化总费用 779,122,482.93、年化持有人收入 88,022,670；`usable_for_p_f=true` |
| 数据质量修复 | yfinance 改用 `quarterly_financials` 最近 8 季；缺失字段省略而非补 0；`stock_info` 同样不再补零；覆盖矩阵修正 COT/LME 键、ETF flow、协议 TVL、实际利率 | yfinance/COT/LME/覆盖矩阵测试通过 |
| P0-03b 门槛汇总 | `merrill_dual_run.py --summary-only`；60 日/70%/最近 20 日 60% 建议门槛；只允许进入评审，不自动切换 | 当前 1 个共同样本、一致率 0、`switch_review_eligible=false`、`ssot_switched=false` |

### 15.2 测试与产物

本轮相关测试 **87 项通过**（11 域 44、19 域 7、18 域 33、40 域 3）。
扩展运行 `test_bdsm_phase0_snapshot/test_bdsm_value_scaling/test_bdsm_contradiction_aware_constraint`
共 133 项，131 通过、2 项既有失败：`test_cvs_below_0_3_fallback_cap`、
`test_missing_plan_fallback_cap`，均位于未改动的 `polling_trader._apply_bdsm_scaling`，
与本轮估值字段无调用关系；未擅自修改交易仓位逻辑。
另有注册表校验通过。该数字是本次命令收集数，不代表全仓测试。

主要测试文件：

- `11-易经推理系统/tests/test_peer_groups_registry.py`
- `test_store_port_dal.py`
- `test_valuation_health_v2.py`
- `test_valuation_consumers_contract.py`
- `test_coverage_matrix.py`
- `test_valuation_freshness.py`
- `test_token_holder_revenue.py`
- `19-数据访问层/tests/test_valuation_backfill.py`
- `18-数据获取中心/tests/chain/test_defillama_protocols_route.py`
- `18-数据获取中心/tests/finance/test_yfinance_stock_info_route.py`
- `18-数据获取中心/tests/finance/test_cross_asset_collectors.py`
- `40-周期神经网络系统/tests/test_merrill_dual_run.py`

产物：

- `40-周期神经网络系统/runtime/merrill_dual_run_20261213.json`
- `40-周期神经网络系统/runtime/merrill_agreement_summary.json`
- `40-周期神经网络系统/runtime/coverage_matrix_20261213.json`
- 本地 DAL 快照（临时目录 `/tmp/bdsm_p0/`，不提交）
- UNI 回填冒烟库 `/tmp/valuation_backfill_smoke.db` 与报告 `/tmp/valuation_backfill_smoke*.json`（不提交）

### 15.3 未完成 / 需执行或确认

| 任务 | 状态 | 说明 |
|---|---|---|
| P0-03b 切换 SSoT | 阻断，未切换 | 仅 1 个共同样本且象限不同；建议阈值待用户确认，需累计 ≥60 日 |
| P0-04a-g 生产回填 | 代码就绪，未在生产执行 | 本地未写任何生产表；需 commit → GitHub → 云端 pull → 备份 → `sudo -u luke` 执行，再按实际成功/空/失败报告验收 |
| P0-04a 协议覆盖 | 临时库实测，生产待执行 | 16 个映射中 15 个有费用日序列、14 个有持有人收入；ARB 仅总费用无 holder revenue；1INCH 仅 146 点；PUMP 无协议 TVL；OP 无可靠映射。不能据此宣称 SECTOR_MAP ≥80% |
| P0-04c 28×8 财报 | 待实测 | 采集器已支持；免费源可能缺报告期，需以云端成功条目和实际季度数验收 |
| P0-04d/e/f 历史长度 | 待实测 | COT/LME 可解析页面全部历史；WGC 按季枚举；是否达到 52 周/8 季以入库计数为准 |
| P0-04g ETF/指数 PE | 仍无源 | 保持 `etf_constituents_missing` 与 D9 降级，不伪造 |
| E8 非零 | 未达 | 生产 fees/NVT 覆盖仍不足；需回填后重跑覆盖矩阵与快照 |
| Phase 1 | 代码部分完成，验证未完成 | P1-01/02/03/04/07 与 P1-05 的质量/诊断/macro 空态已落地；P1-06 回测、真实 pooled 面板、滚动 β 与生产覆盖未完成。影子字段不得视为已接入估值决策；详见 §16 |

### 15.4 云端回填命令（代码同步并备份后执行）

```bash
cd /home/luke/dreambuddy-v2
# 先按项目规范备份 19-DAL 主库（略，必须在写入前完成）
sudo -n -u luke -H env \
  PYTHONPATH=18-数据获取中心:19-数据访问层 \
  python3 -m data_center.scripts.backfill_valuation_inputs \
  --tasks fees,tvl,financials,cot,lme,gold \
  --execute \
  --dst /home/luke/dreambuddy-v2/19-数据访问层/data/dreambuddy_core.db \
  --report /tmp/valuation_backfill_production_20261213.json
```

如需先小规模试跑，增加 `--protocols UNI,AAVE --stocks NVDA`。
报告中 `empty/error` 不等于成功；必须逐项复查并以 SQL 核对每标的实际期数。

**结论**：P0-01/02/03a/07/08/09 已完成；P0-04/05/06 的**代码与临时库端到端验证**已完成，但生产数据覆盖、E8 非零和 P0-03b 仍未验收。Phase 1 代码已按用户“按照技术文档开始落地”的指令启动，实施边界与未验收项见 §16。

---

## 16. Phase 1 本地实施记录（v0.3.3，2026-12-13）

### 16.1 已落地代码

| 模块 | 内容 |
|---|---|
| `valuation/types.py` | 统一 `MethodResult`、0-100 经验分位、序列化；缺失为 `null`，stale 阻断 |
| `valuation/method_registry.py` | 方法权重、residual/MC/quality 条件回并、真实权重 ≥50%、补维 ≤30%、封顶前真实占比 |
| `valuation/crypto_methods.py` | 周频去重、P/F、MC/TVL、NVT（90 日中位数且不年化）、质量分量重归一化、Gordon implied growth |
| `valuation/leader_center.py` | leader 排除/小群体纳入且固定 `1/n`、加权中位分位、调和均值中心、`log(m/leader)` 相对值；<5 有效成员不输出横向相对分位 |
| `valuation/pooled_residual.py` | 完整样本 ≥8、残差自由度 ≥2、满秩 OLS；不足/共线/目标缺特征均回退 `raw_percentile`，不伪造系数 |
| `valuation/orchestrator.py` | `evidence_conf=min(method,data_quality,freshness)`、条件权重合成、质量门控、真实权重阻断、区间转换、macro 安全空态、`snapshot.v1` |
| `valuation/shadow_adapter.py` | 经既有 `_store_port` 只读图表/费用/TVL；trailing 90d 构造无前视 P/F 周序列；目标日截断；chart/fees/TVL 新鲜度；无 NVT/质量输入时保持不可用 |
| `bdsm_snapshot_writer.py` | `ENABLE_VALUATION_V2=1` 时生成完整影子结构；默认关闭保持 P0 返回键集合；v2 不回写旧 `valuation_percentile`、phase、方向、cap、exit 或仓位 |

**重要语义**：`quality` 只用于质量门控与展示，不作为“便宜程度百分位”加入估值加权；其注册权重在没有质量分位时按 fallback 回并。`vertical_mc` 是市值自身历史分位，不冒充 P/F 或其他倍数分位。`implied_growth` 仅诊断。

### 16.2 验证证据

- 最终单独运行六个 P1 测试文件：**38 项通过**（注册表 8、crypto 8、leader 5、pooled 4、orchestrator 7、shadow adapter 6）。
- 2026-12-13 中途一次 P1 + 收入相关命令 **56 项通过**；cutoff/coverage 修正后 P1 + health 命令 **42 项通过**，最终又复跑上述 38 项确认。
- 更早一轮 11 域估值/BDSM 主回归 **123 项通过**，19 域 7 + 40 域 3 共 **10 项通过**，18 域相关 **33 项通过**。这些是不同范围的命令计数，不能相加宣称为全仓测试。
- `compileall` 通过；B-003 ratchet 通过，无新增 `sys.path.insert`；新 valuation 包无跨域 `scripts/` 导入。
- `/tmp/valuation_backfill_smoke.db` 只读冒烟：UNI 有 2,962 个费用点，但无 chart 市值；输出 P/F `raw=null`、NVT/TVL 不可用、无合成分，未用旧七信号补造。

### 16.3 明确未完成 / 不得宣称

1. **P1-06 假设未检验**：统计执行器与数据审计已完成，但协议尚未获用户明确批准；真实快照审计为 19 个文件、190 币日、`v2_allowed_coin_days=0`、H2 高水位事件 0。不能宣称显著，也不能把样本不足解释为策略无效。
2. **真实 pooled 面板未接**：当前只有估计器与合成接口；Spec 尚未定义加密资产增长/利润率/风险的同口径字段公式，本地费用序列仅覆盖少量协议，不能用价格涨幅随意替代。
3. **β 估计器已完成，真实估计/校准未完成**：已有 60 月/20 季、Newey-West lag=3、最多 3 变量、`N(0,0.1)` 斜率先验与显著性规则；尚未构建 PIT 宏观面板，当前生产影子仍 `beta={}`、`macro_support=0`。另存在 §8.2“滚动 3 年”与 N3“至少 60 个月”的口径冲突，未确认前不得把 36 月样本标为合格。
4. **区间算法已完成，覆盖率 H9 未验证**：circular block bootstrap 默认 block=12 周、1000 次，多方法固定权重合并并披露独立重采样假设；历史 <180 周时仍为 `null`，尚无足够事前区间/结果检验 80% 覆盖率。
5. **生产覆盖未验收**：本地未写生产库；只读审计显示 28 个 chart 标的大多仅覆盖 2026-08-16 至 2026-12-06，远不足 180 周；holder revenue、TVL、NVT、质量和美股财报历史仍需云端回填后逐项核查。
6. **未 commit / push / 部署**：工作区存在大量无关改动，本轮仅精确修改上述文件和本 Spec；不代表这些代码已上云或已进入定时任务。

### 16.4 下一步门禁

- 先完成代码评审与用户授权的提交/同步，再按 §15.4 在云端备份后幂等回填。
- 云端重跑覆盖矩阵、新鲜度与真实快照；只有实际产生 ≥180 周倍数历史、≥5 个有效横向成员或 ≥8 个完整 pooled 样本时，才开放对应方法。
- 回测前锁定 H1/H2/H3/H7 的样本区间、基准、指标、多重比较与通过阈值；未通过前禁止把 `undervalued_score` 接入仓位、方向或退出。
- 宏观 β 与区间必须分别完成真实 PIT 估计、校准/覆盖率验证后才能从安全空态升级；当前 `ENABLE_VALUATION_MACRO_SENSITIVITY` 不自动拟合，也不产生非零 macro support。

### 16.5 2026-12-14 续推：统计能力与真实数据审计

新增模块：

| 模块 | 内容 |
|---|---|
| `macro_sensitivity.py` | 60 月/20 季完整样本、最多 3 变量、literal `N(0,0.1)` 斜率先验、NW lag=3、CI/t 置零/减半/显著规则 |
| `uncertainty.py` | 180 周门禁、circular block bootstrap、固定权重复制合并、H9 覆盖率审计 |
| `backtest.py` | H1/H2/H3/H7 协议元数据、H2 单边 t/Cohen's d、H3 催化/胜率、H7 paired 差值/回撤、Holm 家族校正、样本不足 `passed=null` |
| `backtest_data.py` | 只读 DAL chart 价格、信号日后下一交易日入场、30 天远期收益、每标的 30 天非重叠事件、快照 v2 准入审计 |
| `backtest_cli.py` | 默认仅审计；`--dataset` 仍需显式 `--approve-protocol` 才评估；不写库、不发单 |

验证：本轮新增 29 项测试通过，随后含 shadow 的 37 项通过；最终完整 11 域估值/BDSM 相关命令 **151 项通过**，19+40 域 **10 项通过**，B-003 与 compileall 通过。

真实只读审计（报告 `/tmp/valuation_p1_audit_20261214.json`，非仓库产物）：19 份快照、190 币日，全部只有旧七信号估值；`v2_allowed_coin_days=0`、H2 事件 0。H1 缺配对 exit/Calmar/交易，H3 缺催化事件与基准超额，H7 缺 raw/residual 配对快照。因此本轮没有产生任何 H1/H2/H3/H7 有效 p 值或显著性结论。

**启动真实回测前需要用户确认/提供**：①是否批准 §9.1 的 2024-01-01—2026-09-30 样本、基准、成本与阈值；②加密 pooled 的 growth/profitability/risk 同口径定义；③β 最小样本采用 60 月还是允许 36 月；④云端长历史与交易/催化数据的只读副本。未获确认前不扩大指标集合、不修改阈值、不接入决策。
