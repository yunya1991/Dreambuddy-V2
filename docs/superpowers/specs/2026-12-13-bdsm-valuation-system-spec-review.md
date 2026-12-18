# BDSM 估值体系 v2 — Spec 评审报告（按重点）

> **评审对象**: [BDSM 估值体系 v2 Spec v0.2](./2026-12-13-bdsm-valuation-system-spec.md)
> **评审日期**: 2026-12-13 ｜ **评审方式**: 代码事实 + 数据事实 + 设计一致性
> **结论**: 方向正确，**当前版本不宜直接进入编码落地**；6 个阻断项必须先修，建议升 v0.3 后再评审一次
> **可先行项**: Phase 0 的「数据链修复 + 健康门禁 + 美林双跑」不依赖未决设计，可先做

---

## 0. 总体判断

| 维度 | 评分 | 说明 |
|---|---|---|
| 方向正确性 | 8/10 | 四层金字塔、龙头锚定、回归残差、质量门控均符合传统金融实践 |
| 设计一致性 | 5/10 | 龙头粒度、宏观乘数口径、回归样本、相关性补维存在内部矛盾 |
| 数据可行性 | 4/10 | fees/财报/COT/LME 覆盖不足，Phase 0/2 验收标准当前不可达 |
| 工程可落地性 | 6/10 | 契约清楚，但字段拆分缺消费方清单，迁移路径未闭环 |
| 风险控制 | 7/10 | FAIL-OPEN、provenance、影子模式设计合理；伪信号风险仍高 |

**评审结论**：**有条件通过，需修订后复审**。不建议跳过修订直接进入 Phase 1 及以后。

---

## 1. 阻断项（P0，必须修）

### B1 龙头粒度错误：asset_class 级龙头不能做全类锚

**证据**：

- `us_stock` 龙头 NVDA，成员 28 只，含 JPM、V、BRKB、XOM、COST 类业务（[asset_classes.py#L155-L190](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/40-周期神经网络系统/asset_classes.py#L155-L190)）。
- `us_etf` 龙头 SPY，成员含 SMH、XLE、XLV、XBI、URNM、TLT（[asset_classes.py#L124-L146](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/40-周期神经网络系统/asset_classes.py#L124-L146)）。
- Spec §2.2 却要求「成员相对龙头」；把 JPM 的 PE 与 NVDA 的 PE 比、把 XLE 的股息率与 SPY 比，属于跨商业模式比较，违反 Damodaran「同风险、同增长、同现金流」原则。

**影响**：§2.2、§4、D3 全部失准；美股/ETF 相对估值会系统性误判。

**修复建议**：

1. 新增 `peer_group`（子行业/业务簇）层级：如 `semis`、`software`、`banks`、`energy_equity`、`sector_etf`。
2. `asset_class leader` 只用于**类级别中枢**（如 US500 用于美股整体环境）；个股/行业 ETF 用 `peer_group leader + peer_group median`。
3. 每个 `peer_group` 至少 5 个成员，否则退回「类内中位数」并标 `insufficient_peers`。

---

### B2 宏观乘数口径不统一，且与 `value_exit` 自相矛盾

**证据**：

1. Spec §2.3 用 Gordon 形式 `M_fair = (1+g)/(r-g)`，隐含「现金流倍数」；但 §4 方法表包含 NVT、实际利率、金银比、商品曲线、P/B，这些不是同一现金流口径，不能统一乘 `M_fair / M_hist_median`。
2. Spec §2.3 明确「乘数只乘 `fair_value_band`，不改方向」，但 §6.2 又写「`macro_multiplier < 0.95` 且 `class_center > 80` → `reduce30`」，宏观直接参与了出场。

**影响**：§2.3、§4、§6.2；宏观层会变成「看起来严谨、实际不可解释」的黑箱。

**修复建议**：

1. 改为**方法级宏观敏感度** `β_macro`：对 `log(multiple)` 回归实际利率/ERP/regime，只对现金流类方法（P/F、PE、EV/EBITDA、NVT）生效；黄金/商品用各自硬变量（实际利率、曲线、库存），不套统一乘数。
2. 宏观对出场只**调阈值**（如把 85 调到 90/80），不直接触发 `reduce30`；触发权仍归纵向/横向/基本面。
3. `β_macro` 不显著（p 值/置信区间不达标）时置 0，不做乘数。

---

### B3 回归残差分位样本不足，与权重表冲突

**证据**：

- `SECTOR_MAP` 成员数：DEX 5、Lending 4、L1 8、L2 4、Meme 5、Perp_DEX 4（[coin_fundamental_crypto.py#L80-L87](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/11-易经推理系统/scripts/memory_l4/force_vector/coin_fundamental_crypto.py#L80-L87)）。
- Spec §4.1 要求「类内样本 ≥8」才启用 `residual_p_f`，但 §4 给 `crypto_defi` 的 `residual_p_f` 权重 0.25；DEX/Lending/L2/Meme/Perp 全部达不到 8，权重无法兑现。

**影响**：§4、§4.1、§2.4；落地时要么静默跳过（权重失真），要么样本不足硬跑（过拟合）。

**修复建议**：

1. 明确 `peer_group` 层级的回归样本：同一子赛道不足 8 时，允许**跨子赛道 pooled 回归**（如所有 DeFi 协议），但比较仍在本子赛道内。
2. 权重改为**条件权重**：方法不可用时权重置 0，剩余归一化；在 Spec 中写出 fallback 权重表。
3. 明确最小样本：回归 ≥8、横向分位 ≥5、纵向分位 ≥180 点。

---

### B4 相关性补维用价格相关替代基本面相似，且未剔除共同因子

**证据**：

- Spec §3.6 以「价格收益相关 top-k」选 peer；加密资产同涨同跌（BTC beta）会把业务完全不同的币选进来（如 Meme 与 DEX）。
- 价格相关 ≠ 费用/估值可比；用价格相关推演 MC/Fees 属于「用共同因子代替基本面」。

**影响**：§3.6、§7、D5；补维值可能制造伪信号，且难以审计。

**修复建议**：

1. peer 选择改三层：**业务/赛道同组 → 基本面相似（增长、利润率/费用率、市值层）→ 价格相关仅作稳定性/tie-breaker**。
2. 补维用 peer 的**同一倍数中位数**，按增长差调整；不用价格 beta 直接缩放。
3. 相关性用**剔除 BTC/ETH 市场因子后的残差相关**，报告 partial correlation；稳定性要求 ≥180 日、跨 3 窗口符号与量级一致。
4. 合成分至少 1 个真实方法，补维贡献 ≤30%；否则不输出合成分。

---

### B5 数据可得性未闭环，Phase 0/2 验收不可达

**证据**（19-DAL 只读审计）：

| 数据 | 现状 | Spec 要求 |
|---|---|---|
| DeFiLlama fees | 仅 5 协议（AAVE/ARB/HYPE/PUMP/UNI） | SECTOR_MAP 全成员 |
| 协议 TVL | 0（仅 14 条链） | DeFi MC/TVL |
| 美股财报 | 0（只有 6 只 stock_info） | 28 只个股四信号 |
| COT | 商品各 21 点 | 分位/持仓 |
| LME 库存 | 各 12 点 | 库存分位 |
| 黄金供需 | 季度 3 期 | 贵金属基本面 |

Spec §10 只写「补齐/拉长」，没有数据源、接口、历史长度、更新频率、失败降级与责任人。

**影响**：§7、§10、G2/G4 验收；按当前数据，Phase 0 的「waterline 非空」和 Phase 2 的「6-8 只美股完整」都无法达成。

**修复建议**：

1. 增加「数据源闭环表」：每个字段写清源/接口/历史长度/频率/owner/降级。
2. 先做**覆盖可行性矩阵**：哪些标的能关闭 G1、哪些只能 `degraded`；把「关闭 G1」标准从「22 标的」改为「方法可用率 ≥X%」。
3. COT ≥52 周、库存 ≥52 周才允许做分位；不足时用 z-score 并标 `insufficient_history`。
4. 美股财报明确源（yfinance financials / SEC XBRL / FMP / Polygon）并单独立项，不混入估值模块。

---

### B6 D1 的 SSoT 与迁移路径不完整

**证据**：

- 29 有 `scripts/build_cycle_regime.py` 与 nightly runner（[run_event_cycle_nightly.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/29-事件驱动策略系统/scripts/run_event_cycle_nightly.py)），但 40 日更仍跑 `p2_asset_rotation`，两套产出并存。
- 43 `cycle_state_adapter.py` 仍消费 FEDFUNDS 硬映射（[L42-L46](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/43-战略承接推演层/strategic_extension/cycle_state_adapter.py#L42-L46)）。

Spec 直接宣布 29 为 SSoT，但没有回答「谁触发、产出写哪里、40 如何降级、43 兼容多久」。

**影响**：D1、§2.3、Phase 0；容易出现「文档 SSoT、生产仍是 40 p2」的双轨。

**修复建议**：

1. 明确 29 的产出路径与调度（是否并入 40 daily pipeline）。
2. 双跑对照 ≥1 个季度（29 vs 40 象限一致率、资产动量印证），再切 SSoT。
3. 43 的 FEDFUNDS 映射设兼容期与开关，不直接删除。
4. 增加「象限来源」字段 `regime_source`，下游必须读取。

---

### B7 字段拆分缺消费方清单与兼容期

**证据**：`valuation_percentile` 被至少以下消费者读取：

- 23 `dreambuddy_evolution/adapters/subsystem_bridge.py`
- 42 `adapters/bdsm_state_adapter.py`
- 34 `adapters/bdsm_fundamental_collector.py`
- 3.1-FRONTEND `src/lib/bdsm-api.ts`、`scripts/data_query_executor.py`
- 18 `data_center/scheduler.py`
- 39 `scripts/gen_spacetime_events.py`

Spec §6.1 只写新增字段，没有迁移与弃用计划。

**影响**：D4、§5、§6.1；直接改语义会导致 23/42/前端口径漂移。

**修复建议**：

1. 列出全部消费者与读写语义（谁写、谁读、是否用于决策）。
2. 新字段用 `valuation_v2.*` 命名空间，旧 `valuation_percentile` 保留一个版本周期。
3. 23/42/34/前端完成适配并加契约测试后，再弃用旧字段。
4. 影子期同时写新旧字段，便于对照。

---

## 2. 重要项（P1，建议修）

| # | 问题 | 证据/影响 | 建议 |
|---|---|---|---|
| P1-1 | 置信度乘法双重计权 | `quadrant_prob × regime_quality × data_quality`，而 `data_quality` 又进合成分权重 → 过度收缩 | 拆成「输入置信度」与「证据置信度」，用 min 或 log-opinion pool |
| P1-2 | `class_center` 含龙头导致双重影响 | 龙头既进中位数又做基准 | `class_center` 排除龙头，或龙头权重 ≤1/n |
| P1-3 | 分位窗口与结构断点 | 180 点对加密供应/升级不可比 | 滚动 2-3 年 + 结构断点检测 + winsorize |
| P1-4 | 方法特定最小样本 | COT 21 周、黄金供需 3 期无法做 180 点分位 | 每方法设 `min_history`，不足用 z-score 并标 `insufficient_history` |
| P1-5 | 候选池与风控交互缺失 | 小仓仍占 per_class/per_symbol 上限 | 明确候选池与 BDSM 标准仓共享 `macro_constraint` 风险预算 |
| P1-6 | 回测预注册缺失 | H1-H9 无阈值/样本区间/显著性/决策人 | 落地前锁定 pre-registration，禁止事后挑指标 |
| P1-7 | 实际利率与 PMI 口径 | T10YIE/DFII10 有数据（5,973/5,972 点），PMI 缺失 | 固定 breakeven 或 CPI 同比口径；PMI 缺失在 `degraded` 标注 |
| P1-8 | ETF 成分聚合不可实现 | 无持仓/权重数据 | 降级为「同类 ETF 中位数」，或补持仓数据源 |

---

## 3. 次要项（P2）

1. **命名不一致**：40 用 `crypto`，Spec §4 用 `crypto_defi/crypto_l1/crypto_meme`；建议统一为 `asset_class + peer_group` 两字段，不混用。
2. **调和均值公式歧义**：§2.1「调和均值映射回分位」定义不清；建议直接以调和均值为中枢，计算 log 偏离，不强映射分位。
3. **契约版本冲突**：`valuation_snapshot.v1` 与现有快照 schema 未隔离；建议 `valuation_v2` 命名空间。
4. **影子模式语义**：`ENABLE_VALUATION_V2=false` 时 Phase 1 验收又依赖开启；需明确「影子只写不决策」。

---

## 4. 决策点复核（D1-D8）

| 决策 | 结论 | 条件 |
|---|---|---|
| D1 美林 SSoT | **有条件同意** | 双跑 ≥1 季度；29 产出路径/调度明确；43 兼容期 |
| D2 宏观乘数形态 | **有条件同意** | 改方法级 `β_macro`；宏观不直接触发 exit |
| D3 龙头锚定 | **需修订** | 引入 `peer_group` 层级，asset_class 龙头只做类中枢 |
| D4 估值分位拆分 | **同意** | 补消费者清单 + `valuation_v2` 命名空间 + 兼容期 |
| D5 相关性补维 | **需修订** | peer 三层选择 + 残差相关 + 至少 1 个真实方法 |
| D6 扩池顺序 | **有条件同意** | 先做覆盖可行性矩阵；G1 关闭标准改为「方法可用率」 |
| D7 实盘池不扩大 | **同意** | 候选池与 `macro_constraint` 风险预算打通 |
| D8 无增量不落地 | **同意** | 补预注册指标与决策人 |

---

## 5. 建议的最小修订（Spec v0.3）

1. 新增 `peer_group` 契约与层级图（修 B1）。
2. §2.3 改为方法级宏观敏感度；§6.2 宏观只调阈值（修 B2）。
3. §4 权重改条件权重；回归残差限定 `peer_group`/pooled 样本（修 B3）。
4. §3.6/§7 改 peer 三层选择 + 残差相关（修 B4）。
5. §7 增加数据源闭环表与每方法最小样本（修 B5）。
6. Phase 0 增加 29/40 双跑与 43 兼容期（修 B6）。
7. §6.1 增加消费者清单与 `valuation_v2` 命名空间（修 B7）。
8. P1 项逐条写入 §8/§9/§10。

---

## 6. 评审结论

- **不建议**直接进入 Phase 1 及以后的编码。
- **可以先行** Phase 0 中不依赖未决设计的部分：数据链修复、健康门禁、29/40 双跑、43 兼容开关。
- 建议 Spec 升 **v0.3** 后复审，复审重点只看 B1-B4（其余可在实现阶段跟踪）。
- 复审通过后，按 Phase 0 → Phase 1 → 回测 → 决策接入的顺序推进；任何阶段回测无增量即不落地。

---

## 7. v0.3 复审（2026-12-13）

> **复审对象**: [BDSM 估值体系 v2 Spec v0.3](./2026-12-13-bdsm-valuation-system-spec.md)
> **复审范围**: B1-B7 是否关闭 + 新引入风险
> **结论**: **有条件通过**。B1-B4 设计阻断项已关闭；B5-B7 转为「数据/实施门禁」，不再是设计阻断。仅批准 Phase 0 动工，Phase 1 需满足数据与注册表前置。

### 7.1 原阻断项状态

| 项 | 状态 | v0.3 证据 | 残留 |
|---|---|---|---|
| B1 龙头粒度 | **已关闭** | §2.0 引入 `peer_group` 层级与注册表；§2.3 asset_class 龙头只做类中枢；D3/D10 明确 | 注册表尚未代码化，需契约测试 |
| B2 宏观口径 | **已关闭（设计）** | §2.4 改为方法级 `β_macro`；§6.2 宏观只调阈值；V2/V9 | β 估计样本与先验需细化（N3） |
| B3 回归样本 | **已关闭（设计）** | §4.2 条件权重 + fallback；§4.1 pooled 回归；§4.3 最小样本 | 依赖 fees/TVL 回填（B5） |
| B4 相关性补维 | **已关闭（设计）** | V5/§2.6/Phase 4：peer 三层 + 残差相关 + 真实方法 ≥1、补维 ≤30% | 残差相关实现需因子模型（N4） |
| B5 数据闭环 | **部分关闭** | §7.1 数据源闭环表；§7.2 覆盖可行性矩阵；G1 改为方法可用率 | 采集未立项，Phase 0 需数据门控 |
| B6 SSoT 迁移 | **部分关闭** | §2.5 双跑 + `regime_source` + 43 fallback；Phase 0 03a/03b | 29 产出路径/调度未最终确认 |
| B7 消费者迁移 | **已关闭（设计）** | §6.1.1 消费者清单；`valuation_v2` 命名空间；V14 | 契约测试语义需修正（N11） |

### 7.2 新发现问题（P1，不阻断 Phase 0）

| # | 问题 | 说明 | 建议 |
|---|---|---|---|
| N1 | peer_group 注册表未代码化 | Spec 写了「必须落代码/配置」，但无 schema 与校验 | Phase 0-09 增加 schema、最小成员数校验、与 40 注册表一致性测试 |
| N2 | 多个 peer_group 不足 5 成员 | Lending/L2/Perp/Meme 4，us.crypto_equity 4，energy 3，industrial 2 | 明确这些组只做纵向/pooled 回归，不承诺横向；G1 关闭按方法可用率 |
| N3 | β_macro 低功效 | 3 年月度约 36 点，含 3 个回归量 + regime，易共线 | 最小 60 个月或季度数据；强先验收缩；不显著一律置 0 |
| N4 | 加密 quality 数据缺失 | 价值捕获率需要 fee switch/分配数据，DAL 无 | 明确数据源；缺失时 `quality_missing` 并降权，不伪造 |
| N5 | ETF 指数层 PE 未定源 | `etf.broad` 依赖指数盈利收益率，当前无数据 | D9 接受：无源则 ETF 估值整体 unavailable，只做流/动量 |
| N6 | 贵金属无横向对比 | 4 个成员 <5，实际靠金银比/实际利率 | 明确这是「单资产锚定」而非「同类对比」，不夸大 G4 |
| N7 | 阈值位移参数 γ 未校准 | γ=1.0、±5 点是工程护栏 | 纳入 H4/H8 对照，回测后校准 |
| N8 | 迁移契约测试语义 | 旧字段=技术代理，新字段=基本面合成，不能做等值断言 | 测试应为「旧字段仍等于 MA200 代理、新字段独立计算、双写不互相覆盖」 |
| N9 | 包化导入路径未定 | 新模块在 11 域，现有 force_vector 仍大量 `sys.path` | Phase 0 增加「包解析方案」任务，禁止新增 `sys.path.insert` |
| N10 | 数据采集责任人缺位 | §7.1 只写「18 采集（P0 立项）」 | 每个字段补负责人/验收人；否则 Phase 0 会停在立项 |

### 7.3 复审结论

- **设计层面**：B1-B4 已关闭，v0.3 可以进入实施评审。
- **实施层面**：B5-B7 仍是门禁，Phase 0 可以动工，但 Phase 1 必须满足：
  1. `peer_groups` 注册表代码化并通过一致性测试；
  2. 加密 fees/TVL 回填到可计算 P/F 与 MC/TVL；
  3. 消费者双写与契约测试通过；
  4. β_macro 样本与先验方案锁定。
- **批准范围**：仅 Phase 0。Phase 1 需在 Phase 0 验收后再次确认。
- **评分**：设计一致性 8.5/10；数据可行性 5/10；工程可落地性 7.5/10。

### 7.4 下一步

1. 按 N1-N10 补 v0.3.1 细节（不改变 B1-B4 设计）。
2. Phase 0 先做 VS2-P0-01/02/03a/07/08/09（不依赖外部数据回填）。
3. fees/TVL/财报回填单独立项，验收后再开 Phase 1。

---

## 8. v0.3.1 实施复核（2026-12-13）

> **对象**: Spec v0.3.1 + Phase 0 代码
> **结论**: **P0-01/02/03a/07/08/09 实现可用**；Phase 0 剩余项仍受数据回填与 SSoT 分歧约束。未发现新的设计阻断，新增 5 个实施观察。

### 8.1 实现验证

| 任务 | 验证结果 |
|---|---|
| P0-09 peer_groups | 40 校验器通过；11 侧 5 项测试通过；31 组、24 组不足 5 成员 |
| P0-01 DAL 读路径 | DAL 快照 9/10 币非中性；6 条 waterline 非空；`test_store_port_dal.py` 6 项通过 |
| P0-02 健康门禁 | 实测 `status=ok, coverage=0.9`；全中性快照触发 `neutral_all` |
| P0-03a 双跑 | 29=`reflation` vs 40=`stagflation`，`agree=false`；报告已落 `40/runtime/` |
| P0-07 覆盖矩阵 | 1 closed（us.software_platform）/ 2 partial / 24 insufficient_members / 4 no_source |
| P0-08 v2 影子 | `valuation_v2`、fundamental/technical 分位、消费方清单与契约测试通过 |

### 8.2 实施中新发现（P1）

| # | 观察 | 影响 | 建议 |
|---|---|---|---|
| I1 | **币级 `valuation_percentile` 原本从未接线**：`compute_all` 不输出该键，phase classifier 永远收到 50 | 旧快照的币级“估值”实际恒中性；waterline 是唯一真实估值 | 已在 `ENABLE_VALUATION_V2` 下接入 `query_valuation_percentile`；开关关闭保持旧行为 |
| I2 | E8 仍全 0 | 不是适配 bug：fees 仅 5 协议、L1 NVT 缺失、协议 TVL 为 0 | 归入 P0-04 数据门控；不调整算法 |
| I3 | DAL chart 仅约 112 个日点 | Spec 要求纵向 180 点；当前会算出一个分位但样本不足 | Phase 1 加 `insufficient_history` 门槛，并补历史 |
| I4 | 29/40 首次双跑分歧显著 | 29 `reflation` vs 40 `stagflation`；`pmi_missing` 4365 行 | 不切换 SSoT；继续双跑并补 PMI |
| I5 | COT 21 周、LME 12 周 | 商品/贵金属库存与持仓分位不可用 | P0-04d/e 回填 ≥52 周 |
| I6 | 24/31 peer_group 成员不足 5 | 横向对比大面积不可用 | 先登记 40 注册表成员，再谈 G1 关闭 |
| I7 | 本地 19-DAL 的 `-shm/-wal` 被环境清理移入废纸篓 | 可能丢失未 checkpoint 的 WAL 数据 | 需在 Finder 废纸篓手动恢复（先看 sboxbackup）；只读连接不应删除 WAL，后续排查环境清理策略 |

### 8.3 复核结论

- **设计层**：无新增阻断；B1-B4 仍关闭。
- **实施层**：Phase 0 的六个任务已可用并复跑；Phase 1 前置仍为：
  1. P0-04 fees/TVL/财报/COT/LME 回填；
  2. P0-03b 双跑一致率达标后切换 SSoT；
  3. I3 的 180 点历史门槛。
- **批准范围**：Phase 0 继续（P0-05/06 与数据回填），Phase 1 暂不启动。
