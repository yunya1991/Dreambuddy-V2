# RESEARCH — 单一波动 vs 市场联动与门禁节奏（v0.1）
> 日期：2026-11-30　用途：为 `SPEC-29二层门禁与新闻驱动-v0.1.md` §5/§6 的 `vol_state`、`linkage` 与平仓节奏提供可计算依据
> 边界：只研究"是否平、平多快、平多少、是否抑制追高"，不改变 D1–D12；未标注阈值均为建议初值，须回放标定。
> 证据分级：A（同行评审/多市场）> B（官方方法）> C（行业实践）> D（假设/初值）。
## 1. 结论摘要
1. **单一波动 ≠ 市场风险**：等权下 `σ_I² ≈ ρ̄·σ̄_i² + (1−ρ̄)·σ̄_i²/N`；个股/个币高波动但低相关时，指数可以很稳。
2. **危机相关性上升有很大一部分是异方差偏误**：Forbes–Rigobon 调整后，很多"contagion"只是 interdependence；raw correlation 不能直接触发恐慌平仓。
3. **联动要三层证据**：条件相关（FR/DCC/realized）+ beta 传导 + breadth/dispersion；单看一个相关系数会误判。
4. **指数级事件按 beta 传导**：先定桶方向，再用 `β×ρ` 映射到标的；β 不显著或 ρ<0.2 的标的只收紧、不平仓。
5. **波动状态用"绝对水平 + 分位 + 期限结构 + VRP"四件套**；单看 IV 绝对水平会把不同市场、不同年代混为一谈。
6. **波动/联动只改变动作强度与节奏，不改变方向**：方向仍由事件矩阵给出；vol/linkage 只调 (a) 是否平、(b) 一次性/分批、(c) 单轮名义上限、(d) 追高抑制。
7. **仓库现状**：VIX/VIX3M/VVIX 已有采集与 regime 口径；54-L1 已有滚动相关与离散度能力；但 **A 股指数 K 线、A 股 IV、真实 breadth、单票/商品/FX 的 IV、加密 DVOL 明细** 仍缺。
8. **2026-11-27 案例**：政策稳市压指数波动、抬风格离散；中证1000 IV 40→42 表示分歧扩大而非风险解除；应"精准平弱票、保留强票"，而非广播平所有桶（数字为用户提供，**待核实**）。
## 2. 概念与证据

| 概念 | 定义 | 回答什么 | 常见误用 |
|---|---|---|---|
| realized vol (RV) | 已实现收益标准差 | 事后风险、成本 | 把单日 RV 当 regime |
| implied vol (IV) | 期权价格隐含的前瞻波动 | 前瞻分歧、对冲需求 | 把 IV 高当方向 |
| idiosyncratic vol | 剔除共同因子后的残差波动 | 个股/个币自身风险 | 当成系统性风险 |
| correlation | 同期同向程度 | 分散化、联动 | 未做异方差调整 |
| beta | 对市场因子的敏感度 | 传导弹性、映射 | 用全样本 β 代替条件 β |
| contagion | 危机中传导**超常**上升 | 尾部、政策应对 | 把 interdependence 当 contagion |
| spillover | 跨市场/跨资产溢出（可滞后） | 领先滞后、外溢 | 与同期相关混淆 |

```
σ_I² = Σ_i w_i²σ_i² + Σ_{i≠j} w_i w_j ρ_ij σ_i σ_j
等权近似：σ_I² ≈ ρ̄·σ̄_i² + (1−ρ̄)·σ̄_i²/N
ρ̄→0、N 大 → 指数波动远小于成分均值（指数稳、个股崩可并存）
ρ̄→1      → 指数波动趋近成分均值（系统性风险才真正上升）
```
因此门禁必须区分 **"高波动 + 低联动"（结构性/风格性）** 与 **"高波动 + 高联动"（系统性）**，前者不应广播平仓。
证据分级：A 级包括 Forbes–Rigobon 异方差调整、DCC-GARCH、VRP、Parkinson、Epps 效应；B 级包括 CBOE VIX/VIX3M/VVIX 编制、中金所中证1000 MO、上交所科创50ETF 期权；C 级包括隐含相关/离散度交易、staged exit、A 股政策底复盘；D 级为本文件的 `on_eff 0.65`、单轮 15% 下限、China IV 38、β 截断 `[0.3,2.0]`。
## 3. 条件相关与 beta 传导
### 3.1 四类条件相关方法

| 方法 | 公式/做法 | 优点 | 缺点 | 最低数据 |
|---|---|---|---|---|
| Forbes–Rigobon | `ρ* = ρ/√(1+δ(1−ρ²))`，`δ=σ²_event/σ²_base−1` | 纠正异方差偏误、简单 | 只处理两变量；δ 敏感；遗漏变量 | 日频 60d 基准 + 10–20d 事件，n≥60 |
| DCC-GARCH | `Q_t=(1−a−b)Q̄+aε_{t−1}ε'_{t−1}+bQ_{t−1}`，`R_t=diag(Q_t)^{−1/2}Q_t diag(Q_t)^{−1/2}`，`a+b<1` | 时变、可多资产 | 参数多、短样本不稳 | ≥500 日；或 5-min ≥3 个月 |
| Realized corr | `ρ_RC=Σr_i,t r_j,t/√(Σr_i,t²Σr_j,t²)` | 高频、即时 | Epps 效应（异步→低估）；需对齐 | 5-min 对齐 ≥20 日；或 1h |
| Rolling corr | 60/90d Pearson | 透明、可解释、已有 D-A11 | 窗口任意、滞后、单点主导 | 60d，n≥60 |
> 首版用 rolling correlation（已有能力）+ FR 调整做事件窗诊断；DCC 作 P2 离线对照，不进热路径；realized corr 仅用于加密 1h/5-min 且必须对齐时间戳。
### 3.2 可落地的联动指标

```
ρ̄_t  = median_{i<j} ρ_ij,60d          # 桶内代表资产两两相关中位数
Δρ_t = ρ*_event − ρ̄_base              # ρ* 为 FR 调整后，base 为事件前 60d
L_t  = 0.6·z(ρ̄_t) + 0.4·z(Δρ_t)       # z 用过去 1y 滚动，避免全样本
```
- `L_t` 高：`z(ρ̄)>1`；`Δρ` 飙升：`Δρ>0.20 且 δ>0.5`。
- **只有 FR 调整后仍显著上升才升级为 contagion 动作**；raw ρ 上升但 `Δρ_FR<0.10` 按"伪联动"处理。
- 最低数据：桶内 ≥5 个代表资产、日频 ≥60d；不足 5 个用桶代理 + 指数两条序列，降级 `low_confidence`。
- 状态组合：低 ρ̄+低 CSD=平静；低 ρ̄+高 CSD=结构性行情（指数稳、个股分化）；高 ρ̄+低 CSD=beta 主导；高 ρ̄+高 CSD=危机（最危险，"平弱留强"优于"全平"）。
### 3.3 beta 传导：当前 vs 目标
当前 `scope=macro` 广播到所有 `sign≠0` 的桶、桶内同权；目标为"桶方向 + β/ρ 映射"，方向不变，只调强度/优先级，需 60/120d rolling β、ρ、R²。

```
r_i,t = α_i + β_i·r_b,t + ε_i,t          # 60/120d 日频，Newey-West
k_i   = clip(β_i/β_ref, −2, 2) × clip(ρ_i,b, 0, 0.95)
S_i   = clip(S_b × k_i, −2, +2)          # S_b 为桶级事件强度
```
- `β_ref` = 桶内 `|β|` 中位数，保证桶内平均 `k≈1`，不整体放大。
- 截断：`|β|∈[0.3,2.0]`、`ρ∈[0,0.95]`、`|k|∈[0,2]`、`|S_i|≤2`；跨桶总量仍受单轮名义上限约束。
- 降级：`|k_i|<0.25` 或 `R²<0.10` 或 `n<60` → 不落到标的，只保留桶级收紧，标 `low_confidence`；反向 β 视为自然对冲，不因该桶事件平仓（个股自身事件除外）。

| 桶组 | 代理与 β | 备注 |
|---|---|---|
| 美股/利率/FX/贵金属/能源/工业金属 | SPX/NDX/SMH、TLT、DXY、XAU、CL、XCU，β_ref=1.0 | 久期越长 β 越大；避险资产可能负 β，保留符号 |
| 加密/亚太/A 股（建议新增） | BTC（L1/L2 β=1.0，L3/L4 β=1.2）、N225/HSI、沪深300/科创50 | L4 弹性 1.5–3 倍，平仓优先 L4→L1；`cn_equity` 待建 |
## 4. 波动状态与 breadth
### 4.1 vol_state 指标

| 指标 | 公式 | 用途 | 仓库状态（2026-11-30） |
|---|---|---|---|
| IV | 期权隐含波动 | 前瞻分歧、对冲需求 | 美股 VIX 三件套 ✅；A 股 ❌；单票/商品/FX ❌；Deribit 采集器 ✅ 但明细表空 |
| RV | `√(252/n·Σr²)` | 事后波动、成本 | 19 日线 24/28 资产 ✅；BTC 1h ✅ |
| VRP | `IV²−RV²`（方差点） | 风险补偿/压力 | 美股可由 VIX vs SPX RV 近似 ✅；A 股 ❌ |
| 期限结构 | `slope=VIX3M/VIX−1`（正=contango） | 近端恐慌 | ✅ `48/metrics/regime.py` |
| vol-of-vol | VVIX 或 `σ(ΔIV)/mean(IV)` | 二阶不确定性 | 美股 VVIX ✅；A 股 ❌ |
| ATR% | `ATR14/close` | 缺 IV 替代 | ✅ 54 D-B04 / 19 |
| Parkinson | `√(1/(4ln2)·mean(ln(H/L)²))·√252` | 缺 IV 替代，利用 OHLC | ✅ 24 资产可用 |
### 4.2 阈值：绝对 + 分位，不二选一

| 维度 | low | normal | elevated | crisis |
|---|---|---|---|---|
| VIX 绝对（现有） | <15 | 15–20 | 20–30 | >30 |
| 1y 分位（建议） | <0.50 | 0.50–0.80 | 0.80–0.95 | >0.95 |
| 中国 IV 绝对（建议初值） | <20 | 20–28 | 28–38 | >38 |
| VRP（建议） | >0 | ≈0 | <0 连续 3d | <0 连续 5d 或 <-5 方差点 |

```
crisis   = VIX≥30 或 pct≥0.95 或 (slope<−0.05 且 VVIX≥120)
elevated = VIX≥20 或 pct≥0.80 或 VRP<0 连续3d
normal   = 15≤VIX<20 且 pct<0.80；low = VIX<15 且 pct<0.50
```
> 绝对水平负责"危机地板"，分位负责"相对这个市场/这个年代是否异常"，两者取更严者。**IV 只用于动作，不用于方向。**
### 4.3 仓库数据缺口与补法

| 缺口 | 影响 | 补法 |
|---|---|---|
| A 股指数日线（000688/000300/399006） | 无法算 A 股 β/RV/CSD | 18 增 akshare/Tushare 采集 → 19 `mm_metrics` |
| A 股 IV（中证1000 MO / 科创50ETF / 300ETF） | 无中国 IV/VRP | 18 采 CFFEX/SSE 期权链，算 ATM IV；或第三方 |
| 真实 breadth（涨跌家数/站上均线） | 无法区分"指数稳、个股崩" | 18 采全市场快照；**9-基本面 breadth 当前为 mock/random，不可用** |
| 单票/商品/FX IV | 无法算单标的 VRP | 期权链采集；短期用 RV 分位 + ATR 替代 |
| 加密 DVOL/期权明细 | 无 crypto IV/VRP | 18 Deribit 采集器已有，但 54 §7.9-C 记 5 张衍生品明细表全空 → 回填 |
| 成分股/成分币 PIT 清单 | 无法算 CSD/ADR/ρ̄ | 建 PIT 成分表；否则用桶代表资产近似并降级 |
### 4.4 breadth / dispersion

```
ADR = adv/(adv+dec)；MA20% = #(close>MA20)/N
CSD = std_i(r_i,t)（winsorize 1%/99%）；SectorDisp = std_s(r_s,t)
隐含相关 ≈ (σ_I² − σ̄_i²/N) / (σ̄_i²(1−1/N))   # 等权、同方差近似
```

| 状态 | 指数 | ADR | MA20% | CSD | 解读 | 门禁含义 |
|---|---|---|---|---|---|---|
| 指数稳、个股崩 | 平/涨 | <0.4 | <0.4 | 高 | 权重护盘、窄幅 | 只平弱票，不广播 |
| 全面 risk-on | 涨 | >0.6 | >0.6 | 低/中 | 广度确认 | 按基准规则 |
| 全面 risk-off | 跌 | <0.2 | <0.2 | 高 | 系统性抛售 | 加速平仓 |
| 平静 | 平 | 0.4–0.6 | ≈0.5 | 低 | 无信号 | 不动作 |
> 最低数据：横截面 ≥30 个标的（对齐 54 D-G04 `n≥30`）；行业 ≥8 个。不足时用桶代表资产 + 指数隐含相关近似，标 `low_confidence`。
## 5. 门禁动作矩阵
### 5.1 四个可调杠杆

| 杠杆 | 现状 | vol/linkage 作用 | 硬约束 |
|---|---|---|---|
| (a) 是否平 | 反向持仓且 `strength≥0.75` | 仅 crisis+Δρ_FR 飙升 → `0.65`；S1 → 只平弱票；弱 β → 不平 | 不得高于 0.75；不得延迟已知风险 |
| (b) 节奏 | 一次性 reduce-only（D2） | 默认仍一次性；仅预测冲击 >30bp 且 `Q>5%ADV` 时分 2–3 批/60s | 不延迟超过 60s；失败撤单 |
| (c) 单轮名义 | ≤总敞口 30%、≤10 标的（P1） | `cap=30%×m_vol×m_link`，下限 15% | 不得超 30%/10 |
| (d) 追高 | 29 只拦开仓 | elevated/crisis 或事件后已走 2σ → 加入 tighten，冷却 2h | 不新开、不反手、不对冲 |
### 5.2 参数建议初值

| 参数 | low | normal | elevated | crisis |
|---|---|---|---|---|
| `m_vol` | 1.00 | 1.00 | 0.85 | 0.65 |
| `m_link`（低/中/高/飙升） | 1.00 | 1.00 | 0.85 | 0.70 |
| `on_eff` | 0.75 | 0.75 | 0.75 | 0.65* |
| `cap_round` | 30% | 30% | 25.5% | 15%（下限） |
| 单轮标的数 | 5 | 5 | 5 | 5（硬上限 10） |
\* 仅 `crisis 且 Δρ_FR>0.20` 时降到 0.65；否则保持 0.75。
### 5.3 三情景动作矩阵

| 情景 | 识别（示例） | (a) 是否平 | (b) 节奏 | (c) 单轮名义 | (d) 追高抑制 |
|---|---|---|---|---|---|
| **S1 高 IV + 高离散**（指数稳、个股崩） | VIX 20–30/elevated，pct>0.8；ADR<0.4、MA20%<0.4、CSD 上三分位；ρ̄ 低/中，Δρ_FR<0.1 | 只平"反向 + strength≥0.75 + (β≥0.8 或个股自身事件)"；弱 β/负 β 保留；不广播全桶 | 一次性；冲击>30bp 才分批 | 25.5%（0.85×1.0），≤5 | 高 β 弱势股加入 tighten，冷却 2h |
| **S2 低 IV + 低相关**（全面 risk-on） | VIX<15 或 pct<0.5；ADR>0.6、CSD 低；ρ̄ 低 | 仅按基准：反向且 strength≥0.75 | 一次性 | 30%，≤5 | 不额外收紧 |
| **S3 危机相关性飙升** | VIX≥30/pct≥0.95；slope<0；ADR<0.2、CSD 高；Δρ_FR>0.2 且 δ>0.5 | 全部反向持仓平；`on_eff=0.65`；优先 L4→L1、高 β | 一次性；冲击大时分 2–3 批/60s | 15%，≤5/轮，60s 一轮 | 全部新开仓 veto，冷却≥2h |
| 伪联动（补充） | raw ρ 高，但 Δρ_FR<0.1 | 按 S1/S2 基准，不升级 | 一次性 | 按 vol_state | 不额外收紧 |
> 关键：S3 的"相关性飙升"必须经 FR 调整确认；仅 raw correlation 上升时，很可能只是波动放大，不应触发全平。
## 6. 回放与验证

| 用途 | 窗口 | 说明 |
|---|---|---|
| 事件研究 CAR | `[-1,+1]` 交易日 | 估计窗 `[-120,-20]` |
| 动作评估 | T0 决策 → +60s | 成交价 vs 决策 mid |
| 结果评估 | +1h / +4h / +24h | 加密 24/7；股票下一交易日 |
| Regime 分层 | vol 4 × linkage 3 | 每格 ≥20 笔，否则合并 |

```
cost_bps = half_spread_bps + 1e4·k·√(Q/ADV)·σ_daily,  k=0.1（初值）
```
加密另加 taker fee 5–10bp；美股 1–3bp；A 股卖出印花税 5bp（2023-08-28 后 0.05%）；压力测试用 2× 成本。

| 指标 | 定义 | 目标（初值） |
|---|---|---|
| 滑点 | 成交价/决策 mid − 1 | normal <10bp；crisis <30bp |
| 事后收益 | close→+1h/4h/24h | 平仓后继续跌 = 正确 |
| MAE 避免 | (close−min_post)/close（多单） | 越大越好 |
| MFE 放弃 | (max_post−close)/close | 越小越好 |
| 错杀率 | 平仓后反弹 >1×ATR 的占比 | <30% |
| 漏平率 | 反向持仓未平占比 | 0（硬门禁） |
- 防未来：`available_at` → 下一可交易时点；特征 ≤ date；标签从 date+1 起；重叠事件窗用 purge/embargo；分位用滚动/扩张窗口，禁止全样本分位。
- 降级：每格 <30 笔只做描述性统计 + bootstrap CI，不调阈值；跨桶合并；保持 shadow（S1/S2）运行。30 天回放只能验证"流程与错杀率"，阈值标定需 ≥6 个月且分 regime 留出。
## 7. 29 映射

| 落点 | 变更 | 备注 |
|---|---|---|
| `event_driven/event_evidence_pack.py`（规划） | 新增 `vol_state` / `linkage` | 只读，不进方向 |
| `event_driven/event_gate_runner.py` | 读 `action_policy`；写 `on_eff/cap_round/max_symbols/staged` | 不改 0.75/0.55 滞回 |
| `event_driven/event_asset_matrix.py` 或新增 `linkage.py` | β 映射 `k_i`、弱联动降级 | 60/120d rolling |
| `runtime/event_gate_closes.jsonl` | 增 `vol_state_id/linkage_id/beta_i/rho_i/cap_round/tranche` | 回放底座 |
| `40-周期神经网络系统/asset_classes.py` | 视决策新增 `cn_equity` | 依赖 §8 待确认 |

```json
"vol_state": {"vix": 24.1, "vix_pct_1y": 0.86, "vix_bucket": "elevated", "slope": -0.02,
              "vvix": 118.0, "rv_20d": 0.22, "vrp": -0.8, "atr_pct": 0.031, "quality": "A"}
"linkage":   {"rho_avg_60d": 0.42, "rho_fr_event": 0.51, "delta_rho": 0.09, "beta_ref": 1.0,
              "dispersion_csd": 0.026, "adr": 0.33, "pct_above_ma20": 0.38, "regime": "high_dispersion"}
"action_policy": {"on_eff": 0.75, "cap_round": 0.255, "max_symbols": 5, "staged": false,
                  "tighten": ["us_stock:high_beta"]}
```

| 复用能力 | 位置 | 用途 |
|---|---|---|
| VIX/VIX3M/VVIX 采集 | `18-数据获取中心/data_center/collectors/chain/vix_collector.py` | vol_state |
| VIX 分档/slope/F&G | `48-涌现架构/metrics/regime.py` | vol regime |
| 滚动相关 / 离散度 | 54 D-A11（`min_n=60`）/ D-G04（`n≥30`） | ρ̄、Δρ、CSD |
| 日线/OHLC / 新闻 | 19 `mm_metrics`（24/28 资产 ≥250 期）/ `39/hot_news.json` | RV、β、ATR；事件源 |
> 29 已消费以上能力：`event_evidence_pack`（P0-7）与 `vol_linkage`（P1-11）已接线 D-G09/D-A11/D-G04 驱动节奏。历史纵深 1,094 日，DCC 可用但短样本结论只作参考。
## 8. 待确认
1. **阈值下调**：是否允许 `crisis + Δρ_FR>0.2` 时把平仓强度门槛从 0.75 降到 0.65？还是只调 `cap_round`/优先级，保持 0.75？
2. **A 股桶**：是否新建 `cn_equity` 并接入 A 股指数、中证1000 MO / 科创50ETF 期权 IV、真实涨跌家数？数据源与维护责任方是谁？
3. **名义上限口径**：单轮上限按"总敞口 30%"还是"ADV 5%"，冲突时以哪个为准？
4. **分批平仓**：是否只在预测冲击 >30bp 时启用（默认一次性）？D2"确定性优先"是否允许例外？
5. **案例数字**：中证1000 IV 40.12/42.26、科创50 +15%/成交 2 万亿为会话提供，**待核实**；是否纳入首批回放样本？
## 9. 来源
- [Testing for Contagion Using Correlations（Forbes & Rigobon, FRASER 全文）](https://fraser.stlouisfed.org/title/working-papers-federal-reserve-bank-san-francisco-7038/testing-contagion-using-correlations-639709/fulltext)
- [Empirical Modeling of Contagion: A Review of Methodologies（IMF WP 2004/078）](https://www.elibrary.imf.org/view/journals/001/2004/078/article-A001-en.xml)
- [Dynamic Conditional Correlation（Engle, 2002, JBES）](https://faculty.washington.edu/ezivot//econ589/EngleDCCJBES.pdf)
- [Cboe Volatility Index Mathematics Methodology](https://cdn.cboe.com/resources/indices/Volatility_Index_Methodology_Cboe_Volatility_Index.pdf)
- [Cboe S&P 500 Implied Correlation Index](https://cdn.cboe.com/resources/indices/documents/impliedcorrelationindicator.pdf)
- [Cboe: The Impact of Dispersion on Market Expectations and Volatility](https://www.cboe.com/insights/posts/the-impact-of-dispersion-on-market-expectations-and-volatility)
- [Parkinson (1980) The Extreme Value Method for Estimating the Variance of the Rate of Return](http://www-2.rotman.utoronto.ca/~kan/3032/pdf/FinancialAssetReturns/Parkinson_JB_1980.pdf)
- [Bollerslev, Tauchen & Zhou: Expected Stock Returns and Variance Risk Premia](https://fds.duke.edu/db/aas/Economics/boller/publications/237998/printer)
- [中金所：中证1000股指期货和股指期权首批上市合约（2022-07-22）](http://www.cffex.com.cn/cn/jystz/20220721/28940.html)
- [上交所：科创50ETF期权上市交易（2023-06-05）](https://www.sse.com.cn/aboutus/mediacenter/hotandd/c/c_20230606_5722165.shtml)
- [Epps effect / realized correlation 异步交易偏差](https://arxiv.org/pdf/1009.6157)
- [Robust Estimation of Realized Correlation（Epps effect 与日内 beta）](https://arxiv.org/pdf/2310.19992.pdf)
