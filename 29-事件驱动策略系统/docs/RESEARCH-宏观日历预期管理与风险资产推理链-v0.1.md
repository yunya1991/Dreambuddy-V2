# RESEARCH — 宏观日历预期管理与「数据 → 加息预期 → 风险资产」推理链（v0.2）

> 日期：2026-12-04（v0.2 同日修订）
> 触发问题：今日美国公布 CPI。29 域应在**数据公布前**完成预期管理。
> 配套 SPEC：[SPEC-29宏观日历预期门禁-v0.1.md](./SPEC-29宏观日历预期门禁-v0.1.md)（v0.2）
>
> **v0.2 修订要点（用户纠正 + 新事实）**
> 1. **方向语义纠正**：经济日历事件本身兼具利多/利空两种可能，门禁不是"一律禁开多"，而是**按预测方向拦截与预测不一致的开仓**；**置信度低则双向都不开**（宁肯不开）。见 §2.4。
> 2. **经济日历链路已找到**：前端「经济日历」有完整的未来日程数据链（18 `collect_calendar` → `calendar_schedule.jsonl` → 19 `mm_events` → 前端），v0.1 的 G1"无未来日程"应精确化为"**有日程但未进入 29 推理链，且无 consensus**"。见附录 A。
> 3. 新增**附录 B：逐事件传统金融推理链穷举**、**附录 C：现有事件驱动链符合度验证**、**附录 D：仓内实证回放结论**、**附录 E：jev 裁决大模型辅助边界**。

---

## 1. 结论摘要

1. **推理链路成立且是传统金融标准打法**：`宏观数据 surprise → 政策利率路径预期 → 实际利率 / 金融条件 → 风险资产估值与仓位`。CPI 不直接"砸盘"，是通过**加息预期**这一中介变量起作用；因此门禁的输入应是**利率预期的变化**，而不是 CPI 数值本身。
2. **能力已存在但断链**：29 拥有完整的宏观事件交易模型（6 维评分、事件窗口、脉冲衰减、前瞻指引），18 域拥有 FedWatch 概率 / FRED 实际利率 / CESI / FOMC 日历。**但常驻门禁只跑了新闻轨**，宏观轨 `macro_view=None`，`EventDrivenStrategy` 只剩手动 `signal` 子命令，`EventDrivenTrader` 已废弃。
3. **真正的时间缺口（v0.2 精确化）**：前端「经济日历」已有 BLS/Fed 官方的**未来公布时刻**（CPI/NFP/PPI/FOMC，精确到 08:30/14:00 ET），但**只用于前端展示，从未进入 29 推理链**；且日历条目 **consensus 留空**。所以缺的不是日程，而是"日程 → 事前窗口 → 预期差 → 门禁"这条消费链，以及预期值数据。见附录 A。
4. **拦截语义 = 方向一致性 + 置信度闸门**：`target.direction=short` 只拦开多、`long` 只拦开空，天然表达"拦截与预测不一致的开仓"；**低置信时必须新增与方向正交的 `open_block=both`**（只禁开、不平仓、不产生方向目标），不能把"看不清"塞进 direction 污染 M1 标签。
5. **事件覆盖远未穷举**：canonical 20 类中宏观数据仅 CPI/NFP/PPI/GDP/活动类；PCE、初请、JOLTS、ISM、零售、密歇根通胀预期、QRA/国债拍卖、FOMC 纪要、杰克逊霍尔等**均无类型、无日程、无推理规则**。

---

## 2. 核心推理链（CPI → 加息预期 → 风险资产）

### 2.1 传导链条

```
CPI actual vs forecast（surprise，CESI 标准化）
        ↓
政策利率路径预期（CME FedWatch hike_prob / cut_prob / prob_trend，联邦基金期货隐含路径）
        ↓
名义利率（EFFR / 美债收益率）与 实际利率（DFII10 = 10Y TIPS；T10YIE = 盈亏平衡通胀预期）
        ↓
两条并行通道：
  ① 估值通道：实际利率↑ → 折现率↑ → 长久期/高波动资产估值压缩
  ② 流动性通道：紧缩预期↑ → 美元走强、金融条件收紧、杠杆资金成本↑ → 风险预算收缩
        ↓
风险资产方向（按利率敏感度与波动弹性排序）：
  加密 L4_meme > L3_growth > L2_major > L1_anchor（弹性递增，先杀高 Beta）
  美股成长/科技（us_stock）> 指数（us_index）≈ ETF（us_etf）
  长久期美债 TLT（rates_credit）直接受损；美元（fx）走强；黄金受实际利率压制但滞胀情景可分化
```

### 2.2 对应到交易动作（v0.2：方向一致性 + 置信度闸门）

| 情景 | 利率预期 | 预测方向 | 门禁动作 |
|---|---|---|---|
| CPI 预期将超预期（加息升温） | 加息概率↑、降息概率↓ | 利空风险资产 | **拦开多**；强度 ≥0.85 平已有多头（获利离场）；不拦开空 |
| CPI 预期将低于预期（降息升温） | 降息概率↑ | 利多风险资产 | **拦开空**；高强度平已有多空中的**空头**；不拦开多 |
| 无明确预期差（概率变化在噪声带内） | 不变 | 不可判 | **低置信 → 双向禁开**，不平仓 |
| consensus 缺失 / 信号互相冲突 / jev 弃权 | 不可判 | 不可判 | **双向禁开 + 落盘原因**，绝不平仓 |
| 数据陈旧 / 日程未知 | 不可用 | 不可用 | FAIL-OPEN + `tighten_only`（只收紧，不拦不平）+ 告警 |
| 数据已公布 | 按 CESI 重定价 | 由 surprise 决定 | 转入事后方向一致性拦截，事前封锁解除 |

**两条纪律**：
1. **方向与置信度是两个独立维度**：方向决定"拦哪一侧"，置信度决定"是否行动"。置信度不足时**宁肯双向不开**，也绝不把不确定编码成某个方向（会污染 M1 标签并误平持仓）。
2. **禁开与平仓严格分档**：`open_block=both` 永远只影响开仓，**任何低置信状态都不得触发平仓**——平仓需要明确方向 + 更高强度（0.85）。

### 2.3 必须保留的二阶纠偏（避免推理链被机械化滥用）

- **方向由"预期差"决定，不由"数据好坏"决定**。CPI 同比 3% 不等于利空；高于**预期**才是利空。系统已有 `expected_surprise = forecast - previous` 与 CESI，应作为第一输入。
- **增长类数据存在 regime 反转**：货币政策主导期，NFP/零售强劲 = 紧缩利空；衰退/增长恐慌期，NFP 疲软 = 利空（盈利下修），强劲反而利多。当前 [_score_surprise](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/29-事件驱动策略系统/event_driven/event_driven_strategy.py#L582-L613) 把 `nfp` 超预期一律映射为利空，属硬编码盲区，必须加 regime 开关（政策主导 / 增长主导）。
- **反证须入档**：NY Fed Staff Report 1052《The Bitcoin-Macro Disconnect》发现比特币对多数宏观公告的即时反应并不显著，**CPI 是例外之一**。这支持"只对少数高影响事件启用硬门禁"，反对把门禁推广到所有日历条目。
- **宏观公告日风险溢价集中**（Savor & Wilson, 2013 及后续）：公告日前后收益与波动占比显著高于普通交易日，是"事件前 de-risking、事件后再进场"的收益来源解释。
- **实务侧一致结论**：重大发布（NFP/CPI/FOMC/GDP）可在数秒内推动标普 1–3%、10Y 收益率 10–20bp、美元 0.5–1%；业界标准做法是**事前降低仓位与杠杆、收紧止损、避免新增同向敞口**，事件后用期权或动量策略参与波动，而不是事前押方向。

---

## 3. 经济日历事件穷举与推理规则矩阵

分级：**T0 = 利率预期主导**（硬门禁候选），**T1 = 增长/流动性主导**（软门禁 + 强度调制），**T2 = 情绪/结构性**（仅进评分与新闻轨）。

| 事件 | 级别 | 传导中介 | 超预期时风险资产方向 | 现有覆盖 |
|---|---|---|---|---|
| CPI / 核心 CPI | T0 | 加息预期 → 实际利率 | 利空 | 有类型、有 CESI；**无未来日程、无事前窗口** |
| PPI | T0 | CPI 先行指标 → 利率预期 | 利空（弱于 CPI） | 同上 |
| PCE / 核心 PCE | T0 | Fed 首选通胀指标 → 利率预期 | 利空（权重高于 CPI） | **无类型、无采集** |
| FOMC 利率决议 + SEP 点阵图 + 发布会 | T0 | 政策路径直接重定价 | 鹰派利空 | **最完整**：6 阶段窗口 + 前瞻指引 + 三阶段权衡 |
| FOMC 会议纪要 | T0 | 路径预期的二次确认 | 鹰派利空 | **无独立类型**（归入 fed_speech 周边） |
| Fed 官员讲话 / 杰克逊霍尔 | T0 | 预期引导 | 鹰派利空 | 有 `fed_speech`，direction 驱动，无宏观评分 |
| NFP 非农 + 失业率 + 时薪 | T0 | 利率预期 **与** 增长双通道 | 政策主导期利空；增长恐慌期可反转 | 有类型；**regime 未区分** |
| 初请 / 续请失业金 | T1 | 就业高频 → 利率预期 | 小幅利空（申请下降） | **无** |
| ADP / JOLTS | T1 | NFP 先行 → 预期预调 | 同 NFP，弱 | **无** |
| ISM 制造/服务 PMI、标普 PMI | T1 | 增长 + 价格分项 → 利率预期 | 价格分项强 = 利空；产出分项强看 regime | canonical 有 `activity`，**无采集与日程** |
| 零售销售 / 耐用品订单 | T1 | 消费与增长 → 利率预期 | 同 NFP 双通道 | **无** |
| GDP（advance/second/third） | T1 | 增长确认，滞后 | regime 决定 | 有 `growth_strong/weak`，**无日程** |
| 密歇根消费者信心 / 通胀预期 | T1 | 通胀预期脱锚风险 → 利率预期 | 通胀预期升 = 利空 | **无**（T10YIE 可作市场隐含替代） |
| 财政部 QRA / 国债拍卖 / TGA / RRP | T1 | 供给与流动性 → 期限溢价、准备金 | 供给超预期 = 利空 | FRED 有 RRPONTSYD/WALCL；**无事件化** |
| 债务上限 / 政府停摆 | T1 | 流动性 + 风险偏好 | 利空（尾部） | 无 |
| 就业/通胀年度基准修正 | T2 | 历史重述 → 路径微调 | 视方向 | 无 |
| ECB / BOJ / PBOC 议息、中国 LPR/MLF/社融/PMI | T1 | 全球流动性与美元 | BOJ 鹰派 → 套息平仓 → 风险资产利空 | 矩阵有 apac/cn 桶，**无事件源** |
| 加密专属（ETF 流、升级、监管、SEC 期限、国会听证） | T2 | 结构性资金流 | 按事件 | 有 CoinMarketCal / SEC RSS / 国会听证采集 |

**结论**：与其逐条堆关键词，不如把 T0 全部归一为**同一条利率预期链路的多个输入源**，共享"事前窗口 + 预期差 + 概率变化 + 实际利率"四件套；T1 只调制强度与 regime；T2 走现有新闻轨。

---

## 4. 已有系统能力盘点（事实，含位置）

| 能力 | 现状 | 位置 |
|---|---|---|
| 宏观事件交易模型 | 完整：6 维评分（surprise .25 / priced_in .20 / real_rate .20 / resilience .15 / cross_asset .10 / news .10），`composite` 阈值 0.65/0.35 | [event_driven_strategy.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/29-事件驱动策略系统/event_driven/event_driven_strategy.py#L304-L454) |
| 预期阶段加息概率偏移 | `composite *= 1 - hike_prob × 0.35`（预期阶段空头偏向） | 同上 L382-L385 |
| 前瞻指引修正 | 鹰派 ×0.85 / 鸽派 +0.10，可直接用 FedWatch 真实概率触发 | 同上 L992-L1070 |
| FOMC 6 阶段窗口 | build/rise/jump/digest/event/repricing，含 repricing 三子阶段、`expected_surprise` | [event_window_tracker.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/23-四层闭环自进化交易架构/dreambuddy_evolution/core/event_window_tracker.py#L58-L180) |
| 通用事件窗口 | tech_upgrade / congressional_hearing 等轨道 A | `general_event_window_tracker.py` |
| 脉冲衰减 | `compute_impulse`（e-folding τ：fomc 3d / cpi 2d / nfp 1.5d / ppi 1d）；另有半衰期口径 `pulse_strength`（24h，macro_data） | 两口径并存，SPEC 需统一说明 |
| FedWatch 概率 | `hike_prob / cut_prob / hold_prob / meeting_date / target_rate / effr`，每小时刷新 | [fed_event_collector.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/18-数据获取中心/data_center/collectors/macro/fed_event_collector.py) L75-L130 |
| FOMC 日历 | **含未来日期**，24h 刷新 | 同上 L455-L501 |
| 经济日历 actual/forecast/previous | CPI/NFP/PPI，`surprise = actual - forecast`；**跳过未来日期** | [us_economic_calendar_collector.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/18-数据获取中心/data_center/collectors/macro/us_economic_calendar_collector.py) L30-L34、L111-L113 |
| CESI | `(actual - forecast) / σ_history`，滚动 surprise 历史 | `cesi_history.py` L57-L112 |
| 实际利率 / 通胀预期 | FRED：DFII10（10Y TIPS）、T10YIE、FEDFUNDS、PAYEMS、CPIAUCSL、PPIACO、INDPRO、RRPONTSYD、WALCL、M2 | [fred_collector.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/18-数据获取中心/data_center/collectors/macro/fred_collector.py) L28-L40 |
| 事件后市场反应 | `event_market_reaction_collector.py`，可用于 CAR 与门禁校准闭环 | 18 域 |
| 事件 × 资产矩阵 | 20 canonical × 12 桶，`macro_data.cpi_up/cpi_down` 已含加密/美股/美债/美元方向 | [event_asset_matrix.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/29-事件驱动策略系统/event_driven/event_asset_matrix.py#L474-L496) |
| 门禁与消费 | VetoState 1.2 + 0.75/0.55 滞回 + 0.85 平仓档；22 网关 / 50 run_live 两层拦截；只作用 50-NN | `event_gate_runner.py` / `veto_reader.py` / `close_intent.py` |
| **常驻运行入口** | 仅 `run.py gate`（新闻轨）。`signal` 为手动单次；`trader` 已废弃 | [run.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/29-事件驱动策略系统/run.py) L273-L298 |
| **宏观轨接线** | `macro_view=None  # P1`；`macro_event_source.py` **不存在** | [event_gate_runner.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/29-事件驱动策略系统/event_driven/event_gate_runner.py#L200-L205) |

---

## 5. 缺口清单（按阻塞程度排序）

| # | 缺口 | 后果 | 证据 |
|---|---|---|---|
| G1 | **日程数据与 29 断链**：18 `collect_calendar` 已产 CPI/NFP/PPI/FOMC 未来时刻并同步 19 mm_events，但只供前端展示；29 无任何"距下次公布还有 N 小时"的计算；且日历 **consensus 留空** | CPI 公布**前**无法开窗、无法算预期差，今天即如此 | 附录 A；`next_release` 在 29 零命中 |
| G2 | 宏观轨未接入门禁（`macro_view=None`，模块缺失） | 宏观模型再完善也不产生拦截 | gate runner L200-L205 |
| G3 | `cycle_phase` 只由 FOMC 时间推导 | CPI 独立事件时 `cycle_phase=neutral` → 直接返回 neutral，**hike_prob 空头偏移不生效** | strategy L336-L350、L382 |
| G4 | 宏观事件仅 fomc/cpi/nfp/ppi 四类 | PCE、纪要、初请、ISM、QRA 等穷举缺口 | strategy L296 |
| G5 | 预期管理只体现为**仓位乘数**，且只服务已废弃 Trader | `pre_event=0.8` 仍允许开多；没有任何"禁开多"语义 | strategy L133-L143、L1274-L1330 |
| G6 | surprise 方向硬编码，无 regime | 增长恐慌期 NFP 方向会判反 | strategy L604-L607 |
| G7 | 概率趋势 `prob_change_7d` 参数存在但未传值 | "加息预期正在升温"这一最关键的动态信号未被使用 | tracker L83-L88；data_pipeline L642-L649 |
| G8 | 只有单次会议 hike/cut 概率，无**路径**（未来数次会议隐含利率差） | 无法区分"一次噪音"与"路径上移" | fed_event_collector 字段 |
| G9 | 事前预期只用 CPI 的 forecast/previous；其余事件无预期值 | 多数事件无法计算预期差 | data_pipeline L639-L640 |
| G10 | 事件反应数据未回流校准阈值 | 0.75/0.55/0.85 与事前窗口长度均为先验，未经 CAR 标定 | 已有 collector 未接闭环 |

---

## 6. 设计原则（SPEC 必须遵守）

1. **预期管理优先于事件反应**：T0 事件的价值主要在公布前的敞口控制，而不是公布后的追单。
2. **以利率预期为中介变量**：所有 T0 事件归一到 `Δ政策路径预期 → Δ实际利率 → 资产方向`，禁止"数据高就空"的裸规则。
3. **方向一致性与置信度解耦**：默认只拦"与预测方向相反"的开仓；`open_block=both` 仅在低置信时启用，且永不触发平仓。
4. **不新增方向枚举**：复用 `direction=short` 表达"风险资产承压"，天然只拦开多、只平多仓，符合 D7 资产类别定向。
5. **门禁只作用 50-NN，29 永不开仓**（沿用既有硬约束）；FAIL-OPEN；先 shadow 回放后 live。
6. **可证伪**：每个 T0 事件的事前窗口长度、强度阈值、平仓档位都要能用历史事件 + CAR 回放标定，禁止长期保留未标定先验。

---

## 附录 A：前端「经济日历」真实数据链路（可直接接入）

```
前端 3.1-FRONTEND/src/app/dashboard/fundamental/page.tsx（子 tab id='calendar'，label='经济日历'）
  ← 9-基本面分析/dal_snapshot_provider.py::collect_calendar（读 DAL 指标 cpi/nfp 的 actual/forecast/surprise）
  ← 19-数据访问层 `data.dal_query --command calendar`（表 mm_events）
  ← 19 scripts/sync_events_to_dal.py（白名单 source ∈ {fed_calendar, macro_calendar}；
     输入 events.jsonl[历史] + calendar_schedule.jsonl[未来日程]）
  ← 18 data_center/cli/collect_calendar.py --ahead-days 90
       ├─ tradefin/macro_calendar_collector.py：BLS 官方年度日历，CPI/Employment Situation/PPI，08:30 ET→UTC
       └─ tradefin/fed_calendar_collector.py：Fed 官方 FOMC 日历（2021–2027），会议末日 14:00 ET→UTC
  ← 18 scheduler.py：语义事件循环中"补跑经济日历并同步 19-DAL mm_events"
```

**接入结论**：29 只需读 **19 DAL mm_events** 即可获得"下一次 CPI/NFP/PPI/FOMC 的精确公布时刻"，**不需要新建采集器**。

**四个必须正视的事实**：
1. `macro_calendar_collector` 明确"只负责事件何时发生/可得，actual/consensus 留空（surprise=null）；拿不到可记录的市场预期时只进 E 层描述，不进因子计算"。→ **预期值（consensus）是当前最缺的一环**，而它恰是方向预测的第一输入。
2. PPI 在该采集器中被标为 `type=macro_other, subtype=ppi`，与 CPI(`type=cpi`)、NFP(`type=nfp`) 不同级，下游按 type 过滤会漏掉 PPI。
3. 金十日历接口已下线（`CALENDAR_ENABLED=False`，502/NoSuchKey），不要指望用它补 consensus。
4. 日程与事件流**刻意分离**（避免污染回测 `available_at`），这是正确设计；29 消费日程时也必须保证"只用事前可知字段"，禁止把事后 actual 泄漏进事前特征。

---

## 附录 B：逐事件传统金融推理链穷举

> 每条按「指标本质 → 预期如何形成 → 传导链 → 资产方向与非对称性 → 常见误判」给出可直接规则化的链路。
> 通用纪律：**市场定价的是"实际值 − 预期值"，以及它对"政策路径"的边际改变量**；数据本身的好坏只有在改变政策路径或盈利预期时才变成方向。

### B1. CPI / 核心 CPI（BLS，月度，08:30 ET，月中）
- **本质**：美联储双重使命的通胀腿；核心（剔食品能源）与服务通胀（尤其住房/超级核心）比 headline 更具政策含义。
- **预期形成**：卖方 consensus（同比/环比）、克利夫兰联储 Inflation Nowcasting、市场隐含的通胀掉期；**环比（m/m）比同比更能驱动即时反应**，同比受基数效应主导。
- **传导链**：环比超预期 → 降息路径后移/加息概率上升 → 2Y 美债收益率与美元先动 → 实际利率上行 → 高久期资产（成长股、加密、长债）承压；黄金受实际利率压制。
- **非对称性**：在"降息预期已被充分定价"的环境里，**符合预期也可能利空**（利好出尽）；小幅低于预期常引发空头回补式急涨，幅度常大于对称利空时的跌幅。
- **常见误判**：①只看同比；②忽略基数效应与能源单项；③把"CPI 高"等同"必跌"，忽略已被提前定价（priced_in）。

### B2. PPI（BLS，月度，通常先于或与 CPI 相邻）
- **本质**：生产端价格，对 CPI 的**部分分项（如医疗服务、航空票价、投资组合管理费）直接进入 PCE 计算**。
- **传导链**：PPI 本身冲击弱于 CPI，其真正价值是**修正 PCE 预测** → 间接改变政策路径预期。
- **误判**：把 PPI 当独立利空/利多；正确做法是"PPI → 更新 PCE 预期 → 再定价"。

### B3. PCE / 核心 PCE（BEA，月度，08:30 ET，月底）
- **本质**：**FOMC 官方通胀目标口径**，权重与 CPI 不同（住房权重低、医疗权重高）。
- **传导链**：与 CPI 同链但政策权重更高；若 CPI 已公布且 PPI 分项已知，PCE 常被提前算准 → **surprise 幅度天然更小、事件波动通常低于 CPI**。
- **门禁含义**：强度系数应低于 CPI，而非等同。

### B4. NFP 非农就业报告（BLS，月度首个周五，08:30 ET）
- **构成**：新增非农、失业率、平均时薪、劳动参与率、**前两月修正值**、U-6、临时帮助服务。
- **双通道（必须 regime 化）**：
  - **政策主导期**（通胀高于目标、Fed 关注紧缩）：就业强 + 时薪升 → 紧缩预期 → 风险资产利空；就业弱 → 利多。
  - **增长主导期**（通胀已回落、市场担心衰退）：就业弱 → 盈利下修与衰退概率上升 → **风险资产利空**（"坏消息就是坏消息"）；就业温和 → Goldilocks 利多。
- **细节**：失业率上升若来自**参与率上升**则偏正面；**大幅下修前值**本身可成为主驱动，甚至盖过当月新增。
- **误判**：固定符号映射（我们当前即如此，见附录 C）。

### B5. 初请 / 续请失业金（DOL，每周四 08:30 ET）
- **本质**：最高频的就业温度；续请反映再就业难度，趋势意义大于单周。
- **传导链**：单周噪声大，市场看**4 周均值与趋势拐点**；连续上行 → 衰退交易 → 先利率下行（债券涨），风险资产方向取决于 regime。
- **门禁含义**：不宜单周触发硬拦截，只作 regime 与强度的调制输入。

### B6. ADP / JOLTS（月度，NFP 前）
- **ADP**：与官方 NFP 相关性不稳定，主要作用是**事前仓位调整**（预期预调），不宜据此定向。
- **JOLTS**：职位空缺/失业人数比、**离职率（quits）**是 Fed 关注的工资压力前瞻；空缺下降 → 劳动力需求降温 → 鸽派。

### B7. ISM 制造业 / 服务业 PMI（月度，月初）
- **构成**：新订单、产出、就业、**物价支付（prices paid）**、供应商交付、库存。
- **正确拆法**：**物价分项 → 通胀链（利空风险资产）**；**新订单/产出/就业分项 → 增长链（方向看 regime）**；服务业权重高于制造业（美国经济结构）。
- **误判**：把 PMI 总指数当单一方向；应分项进入两条不同推理链。

### B8. 零售销售 / 耐用品订单（月度）
- **本质**：消费韧性；零售"控制组"（剔汽车汽油建材餐饮）才进 GDP。
- **传导链**：消费强 → 增长与通胀双支撑 → 政策主导期利空风险资产（紧缩），增长主导期利多。
- **误判**：忽略价格效应（名义零售 = 量 × 价，高通胀期名义强不等于实际强）。

### B9. GDP（BEA，季度三次估计）与 Atlanta Fed GDPNow
- **本质**：滞后确认；二/三次估计信息量低。
- **传导链**：GDPNow 已把大部分信息提前定价，**公布日常出现"数据好但市场不动"**；真正驱动来自与 Nowcast 的偏离及分项（消费、库存、净出口的质量）。
- **门禁含义**：低优先级，不应与 CPI 同级。

### B10. 密歇根消费者信心 / 通胀预期（月度，初值+终值）
- **本质**：信心本身次要，**5–10 年通胀预期**才是关键（Fed 反复点名的"预期脱锚"风险）。
- **传导链**：长期通胀预期上行 → 即使当期 CPI 温和，也会推高政策路径 → 利空；2022 年 6 月即因该项超预期促使 Fed 转 75bp。
- **补充**：市场隐含替代为 T10YIE（我们已有 FRED 序列），两者背离时是低置信信号。

### B11. FOMC 决议 + SEP 点阵图 + 鲍威尔发布会（每年 8 次，14:00/14:30 ET）
- **三层信息**：①利率决定（通常已被期货定价）；②**SEP/点阵图中位数与声明措辞差异**（真正的 surprise 载体）；③**发布会对"反应函数"的口述修正**（常逆转决议后的第一波方向）。
- **传统打法**：决议瞬间方向经常是假的，**14:30 发布会后才定方向**；门禁应在决议→发布会之间保持低置信，不在 14:00 立即放行。

### B12. FOMC 会议纪要（决议后 3 周）
- **本质**：披露分歧程度（"many/several/a few"）与讨论中的工具（缩表节奏、准备金）。
- **传导链**：对已定价路径做二次确认，冲击小于决议；但**在路径拐点附近纪要可成为催化剂**。

### B13. Fed 官员讲话 / 杰克逊霍尔
- **本质**：预期管理工具；主席 > 理事 > 地方联储主席；有投票权者权重更高。
- **传统打法**： blackout 期（决议前一周半）无讲话，讲话密集期本身就是预期重定价窗口；杰克逊霍尔常用于**框架级转向**。

### B14. 财政与流动性事件：QRA、国债拍卖、TGA、RRP
- **QRA（季度再融资）**：决定久期供给结构；**长债发行占比超预期 → 期限溢价上行 → 长端收益率升 → 风险资产估值承压**（2023 年 8 月、11 月两次 QRA 是直接行情驱动）。
- **拍卖尾差（tail）/投标倍数**：需求弱 → 收益率上行。
- **TGA/RRP**：TGA 重建 = 抽流动性，RRP 下降 = 缓冲垫消耗；属**流动性通道**，与利率通道并列，不能只看利率。

### B15. 海外与跨资产传染
- **BOJ**：加息/调整 YCC → 日元套息交易（carry trade）平仓 → **全球风险资产同步去杠杆**（2024-08-05 为典型案例），对加密冲击尤其大。
- **ECB/PBOC**：通过美元与全球流动性二阶传导；中国社融/PMI 主要影响商品与亚太风险资产。

### B16. 事件间优先级与叠加
- 同一周多事件时，**政策权重排序**：FOMC(含 SEP) > CPI ≈ 核心 PCE > NFP > ISM(物价分项) > 其他。
- **重叠窗口不得简单叠加强度**：CPI 与 FOMC 相邻时，市场会"等 FOMC 确认"，CPI 后的漂移常被压缩；应采用"主导事件 + 次事件降级"而非强度相加。

---

## 附录 C：现有事件驱动链 vs 传统金融推理链——符合度验证

| 环节 | 传统金融正确做法 | 我们的实现 | 判定 |
|---|---|---|---|
| 方向来源 | 实际值 − **consensus** | `surprise = actual - forecast`，CESI 标准化 | **符合**（但事前无 consensus，见附录 A） |
| 通胀类方向 | 超预期 → 紧缩 → 风险资产利空 | `_score_surprise` 对 fomc/cpi/ppi 正 surprise 取负 | **符合** |
| 增长类方向 | 依 regime 双向切换 | NFP 超预期**一律**利空 | **偏离**（缺 regime） |
| 政策路径中介 | 用期货隐含**整条路径** | 只有单次会议 hike/cut 概率，无路径、未传 7d 变化 | **部分** |
| 实际利率 | DFII10 / 实际利率变化驱动估值 | `_score_real_rate` 已实现且优先用 fedwatch.effr | **符合**（需补 ΔDFII10 动态） |
| priced_in | 事前定价程度决定"卖事实"幅度 | 预期阶段 `composite × (1 − hike_prob×0.35)` | **符合**（但仅 FOMC 窗口内生效） |
| 事件当天处理 | 不确定性最高，**等发布会/等方向确认**，不预设看多 | `cycle_phase=="event"` 一律 `composite × 1.10` 温和看多 | **偏离**（把"利空出尽"当普遍规律） |
| 事件期仓位 | 事前降杠杆、降敞口 | `PHASE_POSITION_MULT[event]=1.5`（事件当天仓位最大） | **偏离**（仅服务已废弃 Trader，但必须明确废止，避免复活） |
| 事件后漂移 | 依 surprise 符号与显著性漂移/反转 | 脉冲衰减 + repricing 三子阶段 | **符合** |
| 跨资产确认 | 美元、2Y/10Y、黄金同向验证 | `_score_cross_asset` 已实现 | **符合** |
| 情绪维 | 情绪作辅助，不单独定向 | news 10% 权重， acute 期交接 `w_shock` | **符合** |
| 事件覆盖 | T0 全清单 + 分项级推理 | 仅 fomc/cpi/nfp/ppi，PPI 类型还错挂 macro_other | **不足** |
| 不确定时行为 | 不交易（abstain） | `signal=neutral` 即不动作，但**门禁层无"低置信双向禁开"** | **不足**（本次新增） |

**总评**：评分内核（surprise/priced_in/real_rate/cross_asset/脉冲衰减）与传统金融一致，**主要偏差集中在三处**：增长类无 regime、事件当天一律看多与加仓、事前缺 consensus 与低置信禁开。修这三点比增加评分维度更有价值。

---

## 附录 D：仓内实证（用于校准预期，不是理论）

来源：`ml_data/experiments/exp_29_macro_veto_cloud.json`、`dal_feature_gain_cloud_macro.json`（2026-12-01/02 云端回放）。

1. **裸规则方向拦截"净收益为正但质量很低"**：rule block 411 次，hit_rate **49.6%**、false_block_rate **50.4%**，net +0.7407。→ 方向判断接近抛硬币，正收益来自"避开大跌的不对称性"，**必须叠加预期管理与置信度闸门**，否则等于常态化乱拦。
2. **M1 模型拦截当前为负贡献**：model block net **−0.5393**，`live_allowed=false`、`shadow_allowed=false`。→ 不能用"模型说拦"替代推理链。
3. **FedWatch 特征覆盖率仅 4.86%**（353/7270 行，门禁要求 ≥30% 未通过），而 CPI/NFP/PPI surprise 覆盖率 86–96%。→ **利率预期这条最关键的中介变量在样本中基本缺席**，这是补数据（采集/回填）的硬理由，也解释了为何宏观推理链未发挥价值。
4. 结论：与其先加特征，不如先补 **consensus + FedWatch 概率历史 + 未来日程** 三类数据，再谈阈值与模型。

---

## 附录 E：jev 裁决大模型的可用与禁用边界

- **可用**：情景归类（政策主导/增长主导/滞胀/Goldilocks）、推理链完整性校验、规则与新闻/跨资产冲突仲裁、官方 consensus 缺失时的多源预期归集、生成"为什么拦"的人读解释。
- **禁用**：直接给方向而无证据包、直接下单或改阈值、用前值冒充 consensus、在弃权时仍输出方向。
- **弃权即风控**：`abstain → open_block=both`，与"低置信宁肯不开"完全一致。
- **准入门槛**：与纯规则链同一测试集对照，不优于规则链不启用（沿用模型准入硬要求）。

---

## 7. 参考来源

- Savor & Wilson (2013)，宏观公告日资产溢价；MacKinlay (1997)，事件研究法；Andersen et al. (2003)，宏观公告与资产价格即时反应。
- NY Fed Staff Report 1052, *The Bitcoin-Macro Disconnect*（反证：BTC 对多数宏观公告反应弱，CPI 为例外）。
- *Bitcoin's Reaction to U.S. FOMC and CPI Announcements*（CPI 日低通胀 = 加息压力减弱 → BTC 反应）。
- Morningstar / Dow Jones (2026-10-15)：CPI 高于预期 → 加息押注升温 → BTC 下跌（现实案例，与链路一致）。
- Cboe，Trading Options Around Economic Events（事件期波动率与仓位管理实务）。
- 仓内：RESEARCH-传统金融事件驱动与周期波动-v0.1.md §2、§6；RESEARCH-金融理论深化汇总-v0.1.md；RESEARCH-波动联动与门禁节奏-v0.1.md。
