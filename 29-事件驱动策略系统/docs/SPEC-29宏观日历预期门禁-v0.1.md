# SPEC — 29 宏观日历预期门禁（Macro Expectation Gate，v0.2）

> 日期：2026-12-04 ｜ 状态：**代码已落地 shadow/open-block 档（commit 802d4730ac），待评审确认后进 live**（`run.py` 由 `EVENT_GATE_MACRO=1` 启用，`EVENT_GATE_MACRO_OPEN_BLOCK_LIVE=1` 才真实拦开仓）
> 依据：[RESEARCH-宏观日历预期管理与风险资产推理链-v0.1.md](./RESEARCH-宏观日历预期管理与风险资产推理链-v0.1.md)（v0.2，含附录 A 经济日历链路、附录 B 逐事件推理链、附录 C 符合度验证、附录 D 实证）
> 关系：**修订** SPEC-29二层门禁与新闻驱动-v0.1.md 的 D3（"不依赖宏观日历"）为"新闻轨与宏观日历轨并列"；其余 D1/D2/D4/D6/D7/D8 全部沿用。
>
> **v0.2 变更（用户纠正）**：
> 1. ~~"事前一概禁开多"~~ → **按预测方向拦截"与预测不一致"的开仓**：预测利空拦开多，预测利多拦开空。
> 2. 新增**低置信双向不开**：`confidence < 阈值` 或关键输入缺失/互相冲突 → `no_open_both`（只禁开、无方向、不平仓），"宁肯不开"。
> 3. 经济日历数据源改为**复用前端「经济日历」既有链路**（18 `collect_calendar` → `calendar_schedule.jsonl` → 19 `mm_events` → 前端），不再新建独立日程表。
> 4. 新增 jev 裁决大模型辅助接入点（§5.4），仅做受约束仲裁，不直接产生订单。

---

## 0. 背景问题（要解决的单一问题）

今日美国公布 CPI。现行 29 常驻门禁只有新闻轨，**数据公布前没有任何拦截**；而正确行为是：

> 对经济日历中的重大事件形成**方向预测与置信度**（CPI 超预期 → 加息预期 → 风险资产利空），在公布前拦截**与预测方向不一致**的 50-NN 新开仓，高强度时平掉逆向持仓（获利离场）；**置信度不足时双向都不开**。不以"前期涨幅过高"为前提。

---

## 1. 决策表（需用户逐条确认）

| # | 决策项 | 建议结论 | 状态 |
|---|---|---|---|
| M1 | 宏观日历轨地位 | 新增 `macro_calendar` 轨，与 `news_shock` 并列第二轨，**修订 D3**；经 `fuse()` 与新闻轨融合 | 待确认 |
| M2 | 事前方向一致性拦截 | 对 T0 事件形成**方向预测**（含"利多/利空/不可判"三态）：预测利空 → 拦**开多**；预测利多 → 拦**开空**；只拦与预测不一致的一侧，同向开仓不拦。不需要涨幅条件 | 待确认 |
| M3 | 逆向持仓处理 | 仅当持仓方向与预测方向**相反**且 `strength ≥ close_on(0.85)` → reduce-only 市价平仓（获利离场）；强度不足只禁开不平仓 | 待确认 |
| M4 | **低置信双向不开** | 新增 `no_open_both`：`confidence < CONF_FLOOR(建议 0.55)`、或 consensus 缺失、或概率趋势与实际利率/跨资产信号互相冲突、或 jev 裁决弃权 → **双向禁开、无方向目标、绝不平仓**；`confidence` 与否决原因必须落盘 | 待确认 |
| M5 | 作用范围 | 仅 50-NN 开仓单与受管持仓（沿用 D1/D6）；桶：`crypto_l1l2/crypto_l3l4/us_index/us_etf/us_stock/precious_metal`，`rates_credit/fx` 只产方向不拦（先 shadow 观察）。2026-12-07 用户确认：`precious_metal` 由观察桶升级为可拦截桶（加息利空 → 拦多） | 已确认 |
| M6 | 事前窗口长度（先验，待 CAR 标定） | CPI/PCE/NFP：T-24h 起 `pre_event`，T-4h 升 `hard_veto`（按预测方向拦截）；PPI：T-12h/T-2h；FOMC：沿用 6 阶段，`expectation_digest` 起启用方向拦截；事件后 T+1h 转 `repricing`，解除"纯事前"拦截，改由 surprise 驱动 | 待确认 |
| M7 | 强度与置信度 | `strength = f(事件重要度, 预期差, FedWatch 概率水平与 7d 变化, 实际利率变化)`，0–1，复用 0.75/0.55/0.85 三档；另设**独立** `confidence = f(数据完整度, consensus 可得性, 多信号一致性, jev 是否弃权)`，**confidence 只决定是否行动，不改变方向** | 待确认 |
| M8 | regime 开关 | `policy_dominant`（默认）与 `growth_dominant`；NFP/零售/PMI 等增长类在 `growth_dominant` 下方向取反；CPI/PPI/PCE 不取反 | 待确认 |
| M9 | 失效口径 | 日程缺失/概率陈旧 >3h / FRED 陈旧 >48h → 该轨 `degraded`，**降级为 tighten_only，不拦不平** + 告警；沿用 FAIL-OPEN + 30min 保持 | 待确认 |
| M10 | 上线节奏 | 先 shadow ≥ 历史 542 条宏观事件回放 + 2 次真实 CPI/NFP 影子运行，达标后仅对 50-NN 开 live | 待确认 |

---

## 2. 目标 / 非目标

**目标**
- 让宏观事件交易模型重新进入常驻门禁链路（补 G2/G3/G5）。
- 为 T0 宏观数据建立**事前**窗口（补 G1），并在窗口内产出"风险资产 short 目标"以拦截多头。
- 把推理链显式化、可审计：`release → surprise → policy_path → real_rate → per_bucket direction/strength → action`。
- 穷举 T0/T1 事件类型与日程（补 G4/G9），统一走同一推理链。

**非目标**
- 不恢复 29 开仓权；不改 11/23 域；不做期权/波动率策略。
- 不在本期做"双向禁开"、不做"涨幅过高"因子。
- 不重写新闻轨与矩阵（仅复用其桶与融合函数）。

---

## 3. 架构与数据流

```
18 数据获取中心（扩展）
  ├─ macro_release_schedule（新增：未来公布时刻 + forecast + previous + importance）
  ├─ fedwatch（已有：hike/cut/hold_prob、effr、meeting_date；补 prob_change_7d、path_delta）
  ├─ econ_calendar（已有：actual/forecast/surprise/cesi，事后）
  └─ FRED（已有：DFII10 实际利率、T10YIE 通胀预期）
        ↓
29 event_driven/macro_calendar_source.py（新增）
  → 未来日程 → 每事件窗口阶段（泛化 EventWindowTracker，不再只服务 FOMC）
        ↓
29 event_driven/rate_expectation_chain.py（新增，纯函数）
  → 输入：event_type、phase、expected_surprise/actual_surprise(CESI)、
          hike_prob/cut_prob/prob_change_7d、DFII10/T10YIE 变化、regime
  → 输出：macro_view: {bucket: TrackSignal(direction, strength, available)} + chain_trace
        ↓
29 event_driven/macro_event_source.py（新增，薄封装，兑现 P1 注释）
  → evaluate_gate_view(w_shock)：acute 期新闻轨优先，residual 期宏观轨主导 news 维
        ↓
event_gate_runner.update(macro_view=...)（改：去掉 macro_view=None）
  → fuse() 融合 → VetoState schema 1.3
        ↓
veto_reader（改：读 components.macro 与 targets；check_veto 逻辑不变）
  → 22 网关 `_event_veto_denied` + 50 run_live（第一层）
  → close_intent：只平多头（target.direction=short 时平 long，天然满足）
```

**方向语义（v0.2）**：`target.direction="short"` → [check_veto](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/29-事件驱动策略系统/event_driven/veto_reader.py#L278-L291) 只拦开多、只平多仓；`direction="long"` → 只拦开空、只平空仓。**预测利空/利多由此分别表达，无需新方向枚举**。
**低置信语义（新增，确需扩展）**：`no_open_both` 不是方向，而是**与方向正交的开仓封锁标志**，放在 target 之外的 `open_block` 字段，避免污染方向信号与 M1 标签；它只产生"禁开"判定，永不进入 `close_intent`。

---

## 4. 数据契约

### 4.1 复用既有经济日历链路（不新建日程表）

```
18 data_center.cli.collect_calendar（--ahead-days 90）
   ├─ tradefin.macro_calendar_collector：BLS 官方日历 → CPI / NFP / PPI（未来+历史，08:30 ET→UTC）
   └─ tradefin.fed_calendar_collector：Fed 官方 FOMC 日历（2021-2027，14:00 ET→UTC）
        → 18 data_center/events/calendar_schedule.jsonl（与 events.jsonl 分离，避免污染回测 available_at）
        → 19 scripts/sync_events_to_dal.py（白名单 source ∈ {fed_calendar, macro_calendar}）→ mm_events
        → 19 DAL `data.dal_query --command calendar` / 9 dal_snapshot_provider.collect_calendar
        → 前端 基本面·经济日历 tab（3.1-FRONTEND/src/app/dashboard/fundamental/page.tsx）
```

29 直接读 **19 DAL 的 mm_events（含未来日程）**作为唯一日程来源，禁止另起爬虫。

**必须修补的四个数据缺陷**：
| # | 缺陷 | 修补 |
|---|---|---|
| D-a | 日历条目 **actual/consensus 留空**（`surprise=null`，现行纪律"拿不到预期只进 E 层不进因子"） | 新增 consensus 采集（Trading Economics 未来行 / investing.com / ForexFactory），写入 `mm_events.expected`；**无 consensus → 直接触发 M4 低置信**，不得用前值冒充预期 |
| D-b | 日程仅 CPI/NFP/PPI/FOMC 四类 | 按附录 B 穷举扩展：BEA（PCE/GDP）、DOL（初请）、ISM、Conference Board、密歇根、财政部 QRA、Fed 纪要/讲话 |
| D-c | PPI 被标为 `type=macro_other, subtype=ppi`，类型不规范 | 归一为 `type=macro_data, subtype=ppi`，与 CPI/NFP 同级 |
| D-d | 金十日历接口已下线（`CALENDAR_ENABLED=False`） | 不复活金十日历；金十仅保留快讯作为事后 surprise 文本源 |

### 4.2 FedWatch 增补字段

| 字段 | 含义 | 用途 |
|---|---|---|
| `prob_change_7d` | 加息概率 7 日变化（或降息概率取负） | "预期正在升温"动态信号（补 G7） |
| `path_delta_3m` | 未来 3 次会议隐含利率路径变化（bp） | 区分一次性噪音与路径上移（补 G8），缺数据则降级不用 |

### 4.3 VetoState schema 1.3（向后兼容增量）

```json
{
  "components": {
    "macro": {
      "available": true,
      "event_type": "cpi",
      "event_id": "us.cpi.2026-12-04",
      "phase": "pre_event",
      "hours_to_release": 3.2,
      "regime": "policy_dominant",
      "policy_path": {"hike_prob": 0.42, "cut_prob": 0.05, "prob_change_7d": 0.18},
      "real_rate": {"dfii10": 1.9, "delta_5d_bp": 12.0, "t10yie": 2.4},
      "expected_surprise": 0.1,
      "actual_surprise_z": null,
      "hard_veto": true,
      "confidence": 0.72,
      "confidence_factors": {"consensus_available": true, "inputs_complete": 0.83, "signal_agreement": 0.75, "jev_abstain": false},
      "chain_trace": ["cpi_pre_event", "hike_expectation_rising", "real_rate_up", "risk_asset_short"]
    }
  },
  "open_block": {
    "mode": "none",
    "reason": "",
    "until": null
  },
  "targets": [
    {"asset_class": "crypto_l1l2", "direction": "short", "strength": 0.78,
     "symbols": ["BTC","ETH","SOL"], "event_ids": ["us.cpi.2026-12-04"],
     "pulse": {"phase": "acute", "half_life_h": 24, "elapsed_h": 0}}
  ]
}
```
- `hard_veto=true` 时，事前窗口内**不要求** `strength ≥ 0.75` 也拦"与预测方向相反"的开仓；事后阶段恢复阈值判定。
- `open_block.mode ∈ {none, both}`：`both` 时 22/50 对该事件覆盖桶**双向禁开**，`targets` 可为空，且**必须** `reason` 非空（如 `low_confidence: no_consensus` / `jev_abstain` / `signal_conflict`）；`open_block` 永不触发平仓。
- 旧消费方读不到 `components.macro` / `open_block` 时行为不变。

---

## 5. 推理规则（rate_expectation_chain）

### 5.1 事前（actual 未出）——先定方向，再定置信度

**第一步：方向预测（三态）**

| 条件 | 预测方向 | 强度增量 |
|---|---|---|
| `prob_change_7d ≥ +0.10`（加息升温）或 `cut_prob` 7d 降 ≥0.10 | 利空风险资产（short） | 基准 0.60 + 0.15 |
| 上述 + `DFII10 Δ5d ≥ +10bp` | short | 再 +0.10（达 0.85 → 平多头） |
| `prob_change_7d ≤ -0.10`（降息升温）或 `cut_prob` 7d 升 ≥0.10 | 利多风险资产（long） | 基准 0.60 + 0.15（拦**开空**） |
| 增长类事件且 `regime=growth_dominant` | 按增长含义定向 | 见 M8 |
| 概率变化在 ±0.10 内、实际利率无同向确认 | **不可判** | 0 |

**第二步：置信度闸门（覆盖第一步）**

| 情形 | confidence | 结果 |
|---|---|---|
| consensus 缺失 / 日程只有日期无时刻 | 低 | `open_block=both`，不出方向 |
| 概率趋势与实际利率、跨资产（美元/美债/黄金）方向互相矛盾 | 低 | `open_block=both`，`reason=signal_conflict` |
| jev 裁决弃权或推理链无法闭合 | 低 | `open_block=both`，`reason=jev_abstain` |
| 输入完整、方向单一、跨资产同向 | 高（≥0.55） | 按预测方向单侧拦截 |
| 数据陈旧（概率 >3h / FRED >48h） | degraded | 降级 `tighten_only`，不拦不平 + 告警（M9） |

### 5.2 事后（actual 已出）

`actual_surprise_z = CESI`；通胀类 z>0 → short（拦开多），z<0 → long（拦开空）；增长类按 regime 定向。强度由 `|z|` 分位映射（|z|≥1.5 → ≥0.75），脉冲衰减沿用 `macro_data`（半衰期 24h / 时间止损 72h），与 `compute_impulse` 的 τ（cpi 2d）在文档中明确口径、不混用。**29 不主动开仓，"预测利多"的含义仅是拦截逆向空单与解除事前封锁。**
`|z| < 0.5`（基本符合预期）→ 视为低置信，解除方向目标，仅保留短时 `open_block=both` 至 `repricing` 结束，避免"符合预期"被误读为可操作信号。

### 5.4 jev 裁决大模型辅助（P1 接入，受约束）

**定位**：规则链的**仲裁者与补缺者**，不是方向发生器。复用既有 `event_llm_reasoner` 的"严格 JSON + 引用校验 + 弃权 + 超时降级"纪律。

| 职责 | 输入（证据包） | 输出（受 schema 校验） |
|---|---|---|
| 情景归类 | 事件类型、consensus/前值、FedWatch 概率与 7d 变化、DFII10/T10YIE、54 层同类事件 CAR 与分位 | `scenario ∈ {policy_dominant, growth_dominant, stagflation, goldilocks, unclear}` |
| 推理链校验 | 规则链 `chain_trace` | `chain_valid: bool` + 断点位置；断链 → 强制低置信 |
| 冲突仲裁 | 规则方向 vs 新闻轨方向 vs 跨资产方向 | `resolved_direction` 或 **`abstain`** |
| consensus 补缺（仅当官方预期缺失） | 同源多机构预测、预测市场（Polymarket/Kalshi）隐含值 | `expected_value` + `source_confidence`；不可考 → `abstain` |

**硬约束**：① jev 不得直接下单、不得修改阈值/窗口、不得绕过 `confidence` 闸门；② 弃权 = `open_block=both`；③ 所有调用留 `evidence_id + prompt_hash + output`，供回放；④ 上线前与纯规则链做同集对照（block 净收益、误拦率、弃权率），**不优于规则链则不启用**（沿用模型准入硬要求）。

### 5.3 输出审计要求
每次产出必须写 `chain_trace`：哪一条规则、用了哪些输入值、为什么得出该方向与强度。**禁止无 trace 的方向输出**。

---

## 6. 改动清单

| 模块 | 改动 | 类型 |
|---|---|---|
| 18 `collect_calendar` / `macro_calendar_collector` | 修 PPI 类型归一；扩展 BEA(PCE/GDP)/DOL(初请)/ISM/密歇根/QRA/纪要日程；**新增 consensus 采集** | 扩展 |
| 19 `sync_events_to_dal.py` | 白名单随新源扩展；`expected` 字段入库 | 扩展 |
| 18 `fed_event_collector.py` | 增加 `prob_change_7d`、`path_delta_3m`（可降级）；**当前 fedwatch 特征覆盖率仅 4.86%，须先补采/回填** | 扩展 |
| 18 `scheduler.py` | 新增日程刷新任务 | 扩展 |
| 29 `macro_calendar_source.py` | 新增：日程 → 每事件窗口阶段 | 新增 |
| 29 `rate_expectation_chain.py` | 新增：推理链纯函数 + trace | 新增 |
| 29 `macro_event_source.py` | 新增：`evaluate_gate_view()`，兑现 P1 | 新增 |
| 29 `event_gate_runner.py` | 接 `macro_view`；schema 1.3；落盘 `hard_veto` / `confidence` / `open_block` | 修改 |
| 29 `event_driven_strategy.py` | 拆出可复用评分（real_rate/priced_in/forward_guidance）；修 G6 regime；**不恢复开仓** | 修改 |
| 23 `event_window_tracker.py` | 泛化为通用宏观事件窗口（保持 FOMC 行为不变） | 修改 |
| 29 `veto_reader.py` | 新增 `check_open_block()`（both 双向禁开、不平仓）；`check_veto` 支持 `hard_veto` 低阈值；其余不变 | 修改 |
| 22 / 50 | 无需新逻辑，复用现有 veto 消费；补 `macro` 原因码 `EVENT_MACRO_VETO_29` | 小改 |
| 15 监控 | 新增日程缺失、概率陈旧、宏观轨 degraded 告警 | 扩展 |

---

## 7. TDD 与验收

### 7.1 RED 测试（先写后实现）
1. `test_macro_calendar_source.py`：给定"3.2h 后公布 CPI"→ `phase=pre_event`、`hard_veto_long=true`；无日程 → `available=False` 不拦。
2. `test_rate_expectation_chain.py`：
   - CPI 事前 + `prob_change_7d=+0.18` → 风险资产 short，强度 ≥0.75，`chain_trace` 非空；
   - `prob_change_7d=-0.15` → **long 目标（拦开空）**，不得再出现 short；
   - 概率变化 ±0.10 内且无实际利率确认 → 不可判 + `open_block=both`；
   - NFP 在 `growth_dominant` 下方向与 `policy_dominant` 相反；
   - 事后 CESI=+2.0 → short；CESI=-2.0 → long；|CESI|<0.5 → 仅 `open_block`。
3. `test_gate_macro_integration.py`：`macro_view` 注入后 VetoState 含方向目标；`evaluate_symbol_veto("BTC","long")` 被拦、`("BTC","short")` 放行；`hard_veto` 下 strength<0.75 仍拦反向。
4. `test_open_block_low_confidence.py`：consensus 缺失 / 信号冲突 / jev 弃权 → `open_block=both`，多空开仓**均被拦**，且 `enumerate_close_intents` **零产出**。
4. `test_close_intent_macro.py`：宏观 short 目标强度 ≥0.85 → 只产生多头 reduce-only 意图，空头持仓不动。
5. `test_macro_degraded.py`：概率陈旧/日程缺失 → `tighten_only`，不拦不平 + 告警留痕。

### 7.2 回放验收（shadow，硬门禁）
- 样本：历史宏观事件 542 条（fomc 101 / cpi 143 / nfp 155 / macro_other 143），事件前后 K 线与 CAR 由 18 `event_market_reaction_collector` 提供。
- 指标：
  1. **事前多头拦截覆盖率**：T0 事件 hard 窗口内 50-NN 新开多头 = 0（live 后）/ shadow 中应被拦信号识别率 ≥ 95%；
  2. **方向正确性**：降息预期升温窗口内不得产生 short 目标（0 误报）；`open_block=both` 时段**平仓意图数恒为 0**；低置信样本不得出现任何方向目标；
  3. **价值验证**：被拦多头若建仓，事件后 24h/72h 平均 CAR 为负（证明拦截有正期望）；平仓组 vs 持有组 CAR 差显著；
  4. **标定**：据此回填 M6 窗口长度与 0.75/0.85 阈值，替换先验。
- 任一指标不达标 → 保持 shadow，不进 live。

---

## 8. 里程碑

- **P0（打通今天这类场景）**：G1 日程 + G2 接线 + G3 独立事件窗口 + G5 事前禁开多 + 测试 1–5。
- **P1（推理链完整）**：G7 概率趋势、G8 路径、regime 开关、PCE/初请/ISM 等事件穷举。
- **P2（标定与扩展）**：CAR 回放标定阈值、T1 流动性事件（QRA/拍卖）、海外央行事件、与实际利率联动的强度自适应。

## 9. 风险与反模式

- ✗ 把"CPI 高"直接等同"做空信号"（必须过预期差与概率变化）。
- ✗ 事前同时禁开空（除非命中 M4 低置信；否则会把"预测利多"场景误锁）。
- ✗ 用仓位乘数替代禁开（G5 的老路）。
- ✗ 日程缺失时静默放行且无告警。
- ✗ 未标定先验长期上线；禁止用"感觉有效"验收。
