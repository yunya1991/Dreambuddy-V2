# BDSM 完整估值体系 — 调研评估（Valuation System v2）

> **版本**: v0.1 ｜ **日期**: 2026-12-13 ｜ **状态**: 调研评估（未落地）
> **问题域**: BDSM 当前只有一个「同赛道相对估值原型」，不是一套完整估值体系
> **目标**: 以 40 域美林时钟为宏观锚、以传统金融估值方法论为骨架、以主流资产类别龙头为中枢、以代币池相关性补维为兜底，构建可扩展到 40 域全资产注册表的估值体系
> **上游**: [40 资产注册表](../../../40-周期神经网络系统/asset_classes.py) · [23 跨资产八维语义映射](../../../23-四层闭环自进化交易架构/docs/RESEARCH-20261205-跨资产八维语义映射与降级评估.md) · [同赛道估值 SPEC](./2026-10-07-sector-valuation-comparison-spec.md) · [BDSM 价值缩放 SPEC](./2026-09-02-bdsm-value-scaling-spec.md)
> **边界**: 本文只做评估与设计，不写代码；落地前需用户确认 §6 决策清单

---

## 0. 结论先行

### 0.1 审计结论（一句话）

**BDSM 已有「赛道横向估值」的骨架，但估值本体是技术面代理，数据链断裂导致实际输出全中性；宏观、龙头、跨类、相关性补维四个维度均未接入，因此目前不构成完整估值体系。**

### 0.2 六个关键事实（均有代码/数据证据）

| # | 事实 | 证据 |
|---|---|---|
| F1 | `valuation_percentile` 不是基本面估值，而是 `max(phase 估值分位, MA200 偏离×2+50)`，实质是技术面代理 | [bdsm_snapshot_writer.py#L1165-L1170](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/11-易经推理系统/scripts/memory_l4/force_vector/bdsm_snapshot_writer.py#L1165-L1170) |
| F2 | 横向估值数据链实际断裂：本地最新快照 10 币全部 `valuation_percentile=50 / e8=0 / waterlines=[]`，多维估值无维度数据 | `11-易经推理系统/.workbuddy/bdsm/bdsm_snapshot_20261213.json` |
| F3 | 估值输入覆盖极窄：DAL 中 `chart_*` 市值覆盖 27 币，但 `fees_*` 仅 5 个协议、`historical_tvl_*` 仅 14 条链，无协议 TVL、无 `stock_financials_*` | 19-DAL `dreambuddy_core.db` 审计（见 §2.2） |
| F4 | 研究范围仅加密 6 赛道、BDSM 权威池 10 币，未接入 40 域 11 大类 / 100+ 标的 | [coin_fundamental_crypto.py#L80-L87](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/11-易经推理系统/scripts/memory_l4/force_vector/coin_fundamental_crypto.py#L80-L87) · [coin_fundamental_ranker.py#L60-L62](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/11-易经推理系统/scripts/memory_l4/force_vector/coin_fundamental_ranker.py#L60-L62) |
| F5 | 美林时钟有三套不同口径并存，且只输出到策略偏好/仓位约束，没有「象限 → 资产类别估值乘数」 | 40 `p2_asset_rotation.py:24-59` · 29 `cycle_regime.py:35-83` · 43 `cycle_state_adapter.py:42-46` |
| F6 | 同赛道 SPEC 的回测门槛（TDD-SVC-003/004/005）未验证，横向信号从未做过样本外有效性检验 | [同赛道 SPEC §8/§10](./2026-10-07-sector-valuation-comparison-spec.md) |

### 0.3 建议的解法（四层估值金字塔）

```
L0 宏观估值环境（40 域美林时钟）
   象限 + 置信度 → 各类资产「估值乘数 / 贴现率区间」（只调中枢，不给方向）
        │
L1 类别估值中枢（40 域 11 大类 + 龙头）
   每类龙头 = 该类估值锚；成员相对龙头/类内中位数 = 横向贵贱
        │
L2 标的基本面估值（传统金融那套）
   加密 MC/Fees/NVT/MC-TVL/PEG；美股 PE/PB/EV-EBITDA/营收增速；
   商品期限结构/成本曲线/库存；贵金属实际利率/金银比/矿业成本
        │
L3 缺失数据裁决（同类相关性 + 收缩）
   同类代币池相关性 top-k 稳健插补 → imputed + confidence + provenance
   跨类禁止直接搬运，只用公共因子（美元/实际利率/VIX/beta）
```

### 0.4 最重要的三个判断

1. **先修数据链，再谈模型**：当前横向估值全中性不是算法问题，而是读路径与数据覆盖问题；不修数据链，新增任何估值模型都只会继续输出 50/0。
2. **美林时钟必须先统一口径**：三套口径并存会让「宏观估值乘数」失去可解释性；建议以 29 域 `cycle_regime`（as-of 可重放、软分数、2 日确认）为唯一 SSoT。
3. **相关性补维只能「同类内 + 收缩 + 降权」**：跨类代填违反 2026-12-05 已确认硬约束；相关性补维必须带 provenance，且不得单独触发交易。

---

## 1. 现状审计

### 1.1 已有能力（可复用，不重造）

| 层 | 能力 | 位置 | 成熟度 |
|---|---|---|---|
| 宏观 | 美林四象限（增长/通胀） | 40 `p2_asset_rotation.py` | 可用但口径与 29 不一致 |
| 宏观 | as-of 可重放 regime、四象限概率、转移矩阵 | 29 `event_driven/cycle_regime.py` | 设计最严谨，未接 40 |
| 宏观 | 约束包络（gross/per-class/per-symbol/杠杆） | 40 `p4b_macro_constraint.py` + `config/macro_constraint_params.json` | 已落地，象限仅作元数据 |
| 类别 | 11 大类 / G1 六锚 / 类内层级 / 龙头判定四原则 | 40 `asset_classes.py`、`ASSET-CLASS-MAP.md` | 完整，是唯一标的 SSoT |
| 类别 | 加密板块 MC/Fees 横向百分位（E8） | `coin_fundamental_crypto.py:185-225` | 已落地，数据不足时中性 |
| 类别 | 赛道水位 / 多维估值 / 低估扫描 / 跟涨催化 / 编排器 | `sector_waterline.py`、`multi_dim_valuation.py`、`sector_undervalued_scanner.py`、`follow_up_catalyst.py`、`sector_valuation_orchestrator.py` | 骨架完整，数据覆盖不足 |
| 标的 | 加密 e5/e6/e7 + 7 信号 + 三阶段识别 | `coin_fundamental_*.py` | 已落地 |
| 标的 | 美股四信号（盈利稳定性/PE 均值回归/营收增速/盈利质量） | `coin_fundamental_stock.py` | 代码有，数据缺 |
| 标的 | 贵金属四信号（利率/流动性/通胀/避险） | `coin_fundamental_metal.py` | 代码有，数据部分可用 |
| 输出 | 快照 + `value_exit` + `direction_constraint` | `bdsm_snapshot_writer.py` | 已落地，估值输入为技术代理 |

### 1.2 结构性缺口

| 缺口 | 现状 | 后果 |
|---|---|---|
| G1 估值本体缺失 | 用 MA200 偏离代理 P/F | 牛市初期/普涨阶段估值失真，与「基本面估值」目标不符 |
| G2 横向数据断裂 | fees 5/27、协议 TVL 0、waterline 空 | E8/多维估值/水位全部中性，等于不存在 |
| G3 无宏观→类别估值映射 | 象限只影响仓位/板块偏好 | 无法回答「当前周期该类资产应给多少估值溢价」 |
| G4 无龙头锚定 | 赛道内只用中位数/百分位 | 龙头估值中枢漂移时，全类成员被系统性误判 |
| G5 无跨类能力 | 仅加密 6 赛道 | 美股/商品/贵金属/利率完全无估值 |
| G6 无相关性裁决 | 无代币池相关矩阵与插补 | 数据缺失即中性，无法推演更多资产 |
| G7 无有效性验证 | SPEC 回测未做 | 无法证明横向估值有增量，不能接入决策 |

### 1.3 口径冲突（必须先裁决）

| 来源 | 增长/通胀定义 | 象限判定 | 问题 |
|---|---|---|---|
| 40 `p2_asset_rotation.py:24-59` | INDPRO/CPI 同比 | 阈值 1.5% / 2.5% | 阈值拍定，无置信度、无滞回 |
| 29 `cycle_regime.py:35-83` | 3M 动量折年 + 扩张窗 p40/p60 | 软分数 → 四象限概率 + 2 日确认 | 最严谨，但未接 40 |
| 43 `cycle_state_adapter.py:42-46` | FEDFUNDS 状态 | hiking→STAGFLATION / cutting→RECOVERY / plateau→OVERHEAT | 与增长-通胀二维口径不同源，经济学上也过于粗糙 |

**建议**：29 为唯一 SSoT；40 p2 降级为「真实资金印证」（资产动量 vs 象限预期）；43 的 FEDFUNDS 映射废弃或仅作 fallback，并在输出中标注 `regime_source`。

---

## 2. 数据可得性审计（本地 DAL，只读）

### 2.1 宏观（美林时钟）— 充足

| 序列 | 点数 | 结论 |
|---|---:|---|
| INDPRO | 2,040 | 可算增长 |
| CPIAUCSL | 1,700 | 可算通胀 |
| FEDFUNDS | 1,571 | 可用于真实周期对照 |
| ICSA | 3,185 | 可作增长辅助 |
| DGS10 / T10Y2Y / DTWEXBGS / BAMLH0A0HYM2 | 16,852 / 12,612 / 5,879 / 790 | 利率/美元/信用齐备 |
| M2NS | 1,474 | 流动性可用 |

→ **29 域 `cycle_regime` 所需输入在本地 DAL 已具备**，可直接构建 as-of 历史与转移矩阵。

### 2.2 类别/标的估值输入 — 缺口明显

| 数据 | 覆盖 | 用途 | 缺口 |
|---|---|---|---|
| CoinGecko `chart_*` 市值 | 27 币 | 纵向估值分位、MC/Fees | 足够覆盖 SECTOR_MAP |
| DeFiLlama `fees_*` | 仅 AAVE/ARB/HYPE/PUMP/UNI | MC/Fees、PEG | DEX/Lending/L2 竞对多数无费用 |
| DeFiLlama TVL | 仅 14 条链 | MC/TVL | DeFi 协议 TVL 全缺 |
| yfinance `stock_info_*` | 仅 6 只（AAPL/GOOGL/META/MSFT/TSLA/NVDA） | PE/利润率 | 28 只美股成员缺 22 只 |
| yfinance `stock_financials_*` | 0 | 营收/盈利质量 | 四信号中两个不可用 |
| CFTC COT | 铜/金/银/天然气/WTI 各 21 点 | 商品持仓 | 样本过短，不能估分位 |
| LME 库存 | 铜/镍/锌各 12 点 | 工业金属库存 | 样本过短 |
| 黄金供需 | 季度 3 期 | 贵金属基本面 | 频率低，仅作背景 |
| ETF 流（Farside） | 13 个标的 | 资金面确认 | 可用 |
| 价格序列（yfinance/OKX） | CL/GC/GSPC/IXIC/VIX/TNX/DXY/BTC 等 | 动量、相关性 | 可支撑相关性矩阵 |

### 2.3 运行事实

- 本地 `18-数据获取中心/data_center.db` 为 **0 字节**；真实数据在 `19-DAL/dreambuddy_core.db`（17.3GB，172.6 万条 `mm_metrics`）。
- BDSM 快照默认读 18-DB；`_store_port` 支持 `FV_STORE_BACKEND=postgres` 切到云端 PG，但本地未切到 DAL。
- 40 产出物（`cycle_state.json` / `asset_rotation.json`）本地缺失；`ASSET-CLASS-MAP.md §九` 记录云端 40 曾因「18 写 PG / 40 读 SQLite」错配中断。
- 结论：**当前估值全中性是数据链路问题，不是算法问题**；需先核对云端 `FV_STORE_BACKEND` 与 40 产出新鲜度。

---

## 3. 目标架构（Valuation System v2）

### 3.1 分层与职责

| 层 | 输入 | 计算 | 输出 | 消费方 |
|---|---|---|---|---|
| L0 宏观环境 | FRED INDPRO/CPI/ICSA + 美林象限 | 象限概率、置信度、周期阶段 | `macro_valuation_environment` | L1 乘数、BDSM `cap_multiplier` |
| L1 类别中枢 | 40 注册表 + 龙头 + 成员价格 | 龙头估值中枢、成员相对龙头/类内中位数 | `class_valuation_center` | L2 相对分、候选排序 |
| L2 标的基本面 | 财报/费用/TVL/库存/实际利率 | 各方法原始倍数 → 纵向分位、横向分位 | `valuation_methods[]` | L3 合成、`value_exit` |
| L3 缺失裁决 | 同类价格相关矩阵 + L2 已覆盖标的 | 相关性 top-k 稳健插补 + 收缩 | `imputed_value + confidence + provenance` | L2 补齐、扩池推演 |
| 合成 | L0-L3 | 加权 → 低估分/合理区间 | `valuation_snapshot.v1` | BDSM 快照、榜单、风控 |

### 3.2 统一输出契约（草案）

```json
{
  "symbol": "UNI",
  "asset_class": "crypto",
  "sector": "DEX",
  "leader": "UNI",
  "as_of": "2026-12-13",
  "macro": {
    "quadrant": "recovery",
    "confidence": 0.62,
    "class_multiplier": 1.05,
    "regime_source": "29.cycle_regime"
  },
  "valuation_methods": [
    {
      "method": "mc_fees",
      "raw": 12.4,
      "vertical_percentile": 35.0,
      "relative_to_leader": -0.18,
      "relative_to_class_median": -0.22,
      "confidence": 0.8,
      "provenance": "defillama.fees_uniswap+coingecko.chart_uniswap"
    },
    {
      "method": "mc_tvl",
      "raw": null,
      "imputed": 0.92,
      "confidence": 0.35,
      "provenance": "peer_corr:AAVE,MKR | rho=0.78 | shrinkage=0.5"
    }
  ],
  "composite": {
    "undervalued_score": 0.31,
    "fair_value_band": ["...", "..."],
    "confidence": 0.58
  },
  "data_quality": "partial",
  "degraded": ["mc_tvl_imputed_relaxed"]
}
```

硬规则：

1. 每个方法必须带 `provenance`；缺数据写 `null` + `degraded`，禁止静默填 50。
2. `imputed` 值不得单独触发买卖，只能影响排序、仓位上限、置信度。
3. 跨类禁止搬运资产特有原值/派生值（沿用 2026-12-05 硬约束）。
4. 所有估值输出只进 BDSM 的 `value_exit` / `cap_multiplier` / 候选池，不直接下单。

### 3.3 L0：美林时钟 → 类别估值乘数

**设计**：`quadrant × asset_class → multiplier ∈ [0.85, 1.15]`，先验表 + 回测校准。

| 象限 | 加密 | 美股 | 贵金属 | 能源/工业金属 | 利率/信用 |
|---|---|---|---|---|---|
| recovery（增长↑通胀↓） | 1.10 | 1.10 | 0.95 | 1.05 | 0.95 |
| reflation（增长↓通胀↓） | 0.95 | 0.95 | 1.05 | 0.95 | 1.10 |
| overheat（增长↑通胀↑） | 1.05 | 1.00 | 1.05 | 1.10 | 0.90 |
| stagflation（增长↓通胀↑） | 0.85 | 0.90 | 1.15 | 1.05 | 0.90 |

使用方式：

- `fair_value_band` 乘以 `class_multiplier`（只调中枢，不改方向）。
- `class_multiplier` 置信度 = 象限概率 × 象限历史失真惩罚（滞胀降级，沿用 40 SPEC §七）。
- 不对 `direction_constraint` 直接投票。

### 3.4 L1：龙头锚定的类别相对估值

**问题**：现有水位用「类内纵向百分位中位数」，在整类普涨时全部显贵，无法区分「自身贵」与「全类贵」。E8 已用横向百分位缓解，但仍无「龙头中枢漂移」概念。

**设计**：

```
leader_center = 龙头自身估值倍数的纵向分位（如 BTC NVT 分位、NVDA PE 分位）
member_relative = member_multiple / leader_multiple - 1
member_score = percentile(member_relative in class)
class_center = median(leader_center, 成员纵向分位)
```

- 龙头自身进入高估区 → `leader_center` 上移 → 成员即使纵向 100 分位，也可能只是「跟随龙头」而非自身泡沫。
- 每类只允许一个龙头（40 注册表 `leader` 字段），不选杠杆 ETF / meme（沿用 40 四原则）。
- ETF/指数类用「成分聚合」而非单一公司（与 23 域 C3 语义一致）。

### 3.5 L2：各资产类别的基本面估值 realization

| 资产类 | 主方法 | 备选/交叉 | 数据现状 | 缺失处理 |
|---|---|---|---|---|
| crypto（DeFi） | MC/Fees、PEG | MC/TVL、纵向分位 | fees 5/27，TVL 0 协议 | 同类相关性插补（L3） |
| crypto（L1） | NVT | 纵向 MC 分位、质押收益率 | NVT 部分可用 | 同类相关性插补 |
| crypto（Meme） | MC/Volume + 动量 | 社交热度 | 市值/成交可用 | 不参与 MC/Fees 对比 |
| us_stock | PE/PB/EV-EBITDA、营收增速、FCF yield | 同业中位数、ERP | 6/28 有 stock_info，无财报 | 同业中位数 + 相关性（L3） |
| us_etf/index | 成分聚合盈利收益率、指数 PE 分位 | ERP、广度 | 缺成分聚合 | 用宽基/同类 ETF 中位数 |
| precious_metal | 实际利率、金银比、矿业成本 | COT/ETF 持仓 | 实际利率可用，COT 短 | 用替代金属/ETF 流补 |
| energy/industrial | 期限结构、成本曲线、库存分位 | COT、开工率 | COT/LME 样本短 | 用替代品种（BZ↔CL、镍↔铜） |
| rates_credit | 实际利率、期限利差、信用利差 | TLT 价格分位 | 宏观序列齐备 | 直接可用 |
| fx | 购买力平价、利差 | 美元指数分位 | 仅宏观序列 | 不做个股级估值 |

### 3.6 L3：相关性裁决（同类补维 + 扩池推演）

**允许**：

1. 同一 `asset_class` 内，用价格收益相关矩阵（≥90 日、滚动 3 窗口）找 top-k 相关标的。
2. 相关性稳定性检验：`ρ` 符号与量级跨窗口一致、样本外残差可接受。
3. 用同类已覆盖标的的同一指标做稳健回归/中位数插补，输出 `imputed + confidence + provenance`。
4. 向类内中位数收缩（Bayesian shrinkage）：`imputed = λ * peer_estimate + (1-λ) * class_median`，`λ = ρ² × 样本因子`。
5. 补维值只降低置信度、提高开仓门槛，不得单独触发买入。

**禁止**：

- 跨类直接搬运资产特有值（加密链上 → 美股、股票 PE → 商品）。
- 用相关性补维替代真实 own 观测；有 own 数据时必须用 own。
- 无稳定性检验的相关性一次性插补。

**扩池推演**：对 SECTOR_MAP 中无 fees 的成员（CRV/1INCH/CAKE/SUSHI/COMP/MKR/LDO/OP/MATIC/STX/GMX/DYDX 等），先输出「imputed 估值区间 + 低置信度」进入候选池排序；真实数据补齐后自动切换为 own。

---

## 4. 与 BDSM 决策链的集成

| 现有字段/逻辑 | 现状 | v2 调整 |
|---|---|---|
| `valuation_percentile` | MA200 代理与 phase 估值取 max | 拆为 `fundamental_valuation_percentile` 与 `technical_extension_percentile` 两字段；`value_exit` 用前者，技术面单独进 `trend_stop` |
| `value_exit` | 纵向 P/F >80/90 + E8 降级 | 三门控：纵向 + 横向（龙头/类内）+ 宏观（象限乘数）；E8 保留为横向子项 |
| `e8_cross_sector_valuation` | 单币 MC/Fees 百分位 | 保留，增加 `leader_relative` 与 `class_center` |
| `sector_waterline` | 纵向中位数 | 增加 `leader_center`，区分「全类贵」与「自身贵」 |
| `cap_multiplier` | 由 rank/score/data_quality 决定 | 增加 `valuation_confidence` 折扣；补维数据不给满仓 |
| 候选池 | BDSM 10 币 | 扩展为「10 币权威池 + 类内低估候选（低置信度小仓）」两层，不直接扩大实盘池 |
| 开关 | 各子模块独立开关 | 新增 `ENABLE_VALUATION_V2`，总关断时字节等价现状 |

---

## 5. 分阶段实施与验收（不含时间估算）

### Phase 0：数据链与口径修复（最高优先，不新增模型）

| 任务 | 内容 | 验收 |
|---|---|---|
| P0-1 | BDSM 读路径统一：本地接 DAL 只读适配，云端核对 `FV_STORE_BACKEND=postgres` | 连续 5 个交易日快照 `waterlines` 非空，`e8 != 0` 覆盖 ≥60% 成员 |
| P0-2 | 数据健康门禁：全中性/低覆盖触发告警，禁止静默 | 人为断数据时产生 `degraded` 与告警，不输出可交易信号 |
| P0-3 | 美林口径统一：29 `cycle_regime` 为 SSoT，40 p2 改为印证，43 映射降级 | 同一 `as_of` 三处 `quadrant` 一致率 100%，输出带 `regime_source` |
| P0-4 | 补齐估值输入：DeFiLlama fees/TVL 扩至 SECTOR_MAP 全部成员；yfinance `stock_financials`；COT/LME 拉长 | 覆盖清单逐项 `ok/no_source`，no_source 必须显式 |
| P0-5 | 40 产出物新鲜度门禁（`generated_at` TTL） | 过期产出物不参与估值，标注 `stale` |

### Phase 1：加密类别估值修复与验证

| 任务 | 内容 | 验收 |
|---|---|---|
| P1-1 | 修复 waterline/multi_dim/E8 的数据依赖，跑通 6 赛道 | 每赛道 ≥3 成员有有效估值；waterline 非中性 |
| P1-2 | 引入 `leader_center` 与 `leader_relative` | UNI/AAVE/HYPE 等龙头估值中枢可解释 |
| P1-3 | 回测：waterline≥80 后 30d 收益、低估组合 vs 随机、E8 降级有效性 | 至少一项指标显著优于基线，否则不接入决策 |
| P1-4 | `valuation_percentile` 语义拆分 + `value_exit` 三门控（开关控制） | 关断时字节等价；开启后回测 Calmar 不劣化 |

### Phase 2：美股 / 商品 / 贵金属 realization

| 任务 | 内容 | 验收 |
|---|---|---|
| P2-1 | 美股：财报补齐 + 子行业同业中位数 + 龙头 NVDA 锚 | NVDA/AMD/AVGO 等 6-8 只有完整估值 |
| P2-2 | 贵金属：实际利率/金银比/矿业成本 + XAU 锚 | XAU/XAG/XPT/XPD 可比 |
| P2-3 | 商品：CL/BZ 期限结构、库存；不得用股票估值替代 | CL/BZ/NG 输出带 `C3 realization` |
| P2-4 | 跨类龙头对比面板（BTC/XAU/CL/US500/TLT） | 六锚各自估值分位可读，禁止跨类倍数直接比较 |

### Phase 3：相关性裁决与扩池

| 任务 | 内容 | 验收 |
|---|---|---|
| P3-1 | 同类价格相关矩阵（滚动、稳定性检验） | 矩阵可复现，输出 top-k 与稳定性标签 |
| P3-2 | 收缩插补 + provenance | 无 own 数据的成员输出 imputed 区间与 confidence |
| P3-3 | 消融实验：有/无相关性补维对候选组合的增量 | 无增量则不启用（能力增强硬约束） |

### Phase 4：决策融合与对照实验

| 任务 | 内容 | 验收 |
|---|---|---|
| P4-1 | 估值 v2 vs 现行 MA200 代理的影子对照 | 分年度、分市值层、分 regime 对比 Calmar/胜率/回撤 |
| P4-2 | 与 BCRM2.0 / 23 域八维的接口对齐 | 同一 `asset_class` 语义一致，无跨类代填 |

---

## 6. 待确认决策清单（落地前必须拍板）

| # | 决策 | 建议默认 | 备选 |
|---|---|---|---|
| D1 | 美林时钟 SSoT | 29 `cycle_regime`（as-of 可重放） | 40 p2 阈值法 |
| D2 | 宏观→类别估值乘数 | 先验表 + 回测校准，范围 [0.85, 1.15] | 不做乘数，只做方向过滤 |
| D3 | 龙头锚定 | 每类一个龙头（40 `leader`），ETF 用成分聚合 | 类内市值 top3 等权 |
| D4 | `valuation_percentile` 语义 | 拆分为基本面/技术面两字段 | 保持单字段 + 权重混合 |
| D5 | 相关性补维边界 | 仅同类内、收缩、不得单独触发交易 | 禁止任何补维 |
| D6 | 扩池顺序 | 加密 G1 → 美股 → 商品/贵金属（对齐 2026-12-05） | 先美股 |
| D7 | 实盘池是否扩大 | 不扩大；候选池低置信度小仓独立配额 | 直接扩大 BDSM 池 |
| D8 | 无效则否决 | 回测无增量 → 不接入决策，保留影子 | 先接入再观察 |

---

## 7. 风险与硬边界

| 风险 | 等级 | 缓解 |
|---|---|---|
| 相关性补维制造伪信号（共同因子/不稳定相关） | 高 | 稳定性检验 + 收缩 + 只降不升 + 消融否决 |
| 美林时钟滞胀象限失真 | 高 | 象限置信度分级；只作乘数不作方向（40 SPEC §七） |
| 跨类代填污染语义 | 高 | 强制 `provenance` / `degraded`；同类才允许补维 |
| 估值倍数口径不一致（MC/Fees vs Revenue） | 中 | Damodaran 四步质量门控（同赛道 SPEC §1.3） |
| 龙头选择偏差（杠杆 ETF / meme） | 中 | 沿用 40 龙头四原则，不选放大器 |
| 数据源不可用导致全中性 | 高 | P0 健康门禁 + 告警，不再静默 |
| 与 54 金融价尺（SNLT）混淆 | 中 | 54 是长期 North Star（统计尺度发现），本体系是中期可落地相对估值，二者分层不合并 |

**硬边界**：

1. 估值只输出「贵/便宜/区间/置信度」，不输出买卖点。
2. 资产特有原值/派生值禁止跨类代填（2026-12-05 硬约束）。
3. 所有补维必须留 `provenance`，无来源的值不得进入决策。
4. 未登记资产不得进入估值池（以 40 `asset_classes.py` 为唯一 SSoT）。
5. 回测无增量 → 不落地，保留影子。

---

## 8. 附录：关键代码锚点

| 主题 | 位置 |
|---|---|
| BDSM 权威池 10 币 | `11-易经推理系统/scripts/memory_l4/force_vector/coin_fundamental_ranker.py:60-62` |
| SECTOR_MAP 6 赛道 | `coin_fundamental_crypto.py:80-87` |
| E8 横向估值 | `coin_fundamental_crypto.py:185-225` |
| 多维估值合成 | `multi_dim_valuation.py:332-366` |
| 赛道水位 | `sector_waterline.py` |
| 编排器 | `sector_valuation_orchestrator.py:160-251` |
| 快照估值代理 | `bdsm_snapshot_writer.py:1165-1170` |
| `value_exit` | `bdsm_snapshot_writer.py:815-850` |
| 估值分位真实查询（未被快照主链路使用） | `coin_fundamental_valuation_query.py:201-231` |
| 40 资产注册表 | `40-周期神经网络系统/asset_classes.py:44-251` |
| 40 美林（阈值法） | `40-周期神经网络系统/scripts/p2_asset_rotation.py:24-59` |
| 29 美林（as-of 软分数） | `29-事件驱动策略系统/event_driven/cycle_regime.py:35-83` |
| 43 美林（FEDFUNDS 硬映射） | `43-战略承接推演层/strategic_extension/cycle_state_adapter.py:42-46` |
| 宏观约束包络 | `40-周期神经网络系统/scripts/p4b_macro_constraint.py:222-310` |
| 23 跨资产语义/降级链 | `23-四层闭环自进化交易架构/docs/RESEARCH-20261205-跨资产八维语义映射与降级评估.md` |
| 54 金融价尺（North Star） | `54-L1架构能力聚合层/SPEC-54-金融价尺系统.md` |

---

## 9. 调研来源（外部方法论）

1. Aswath Damodaran, *Relative Valuation* / *Investment Valuation*（倍数一致性四步检验）
2. CFA Institute, *Equity Asset Valuation*（Comps、EV/EBITDA、PEG）
3. Merrill Lynch Investment Clock（增长/通胀四象限资产轮动）
4. Bridgewater, *All Weather / Big Debt Cycles*（宏观环境 → 资产类别风险溢价）
5. Fidelity Digital Assets, *Signals Report*（加密估值指标 NVT/MVRV/NUPL 边界）
6. 现有同赛道 SPEC 参考文献（Schwab、Synthos 四维评分）
