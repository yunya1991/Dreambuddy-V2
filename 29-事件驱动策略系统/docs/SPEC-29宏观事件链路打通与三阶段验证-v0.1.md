# SPEC — 29 宏观事件链路打通与三阶段验证（实盘平仓验证 / 场景仿真 / jev 裁决）v0.1

> 日期：2026-12-04（最新进度 2026-12-05） ｜ 状态：**实施中（M-A0/A1/B0 已落地，进度见 §7.1）**
> 上游文档（唯一事实源）：
> - [RESEARCH-宏观日历预期管理与风险资产推理链-v0.1.md](./RESEARCH-宏观日历预期管理与风险资产推理链-v0.1.md)（v0.2；附录 A 经济日历链路 / 附录 B 16 类事件推理链 / 附录 C 符合度验证 / 附录 D 实证）
> - [SPEC-29宏观日历预期门禁-v0.1.md](./SPEC-29宏观日历预期门禁-v0.1.md)（v0.2；M1–M10 决策、schema 1.3、方向一致性与置信度闸门）
>
> 本文是**工程落地总纲**，把上述门禁拆成三个可独立验收的阶段：
> **A. 链路完全打通 + 实盘平仓验证 → B. 传统金融场景仿真验证台 → C. jev 裁决模型对照接入**。
> 阶段顺序为硬依赖：**A 不通不做 B 的价值标定，B 不过不进 C，C 不优于基础链路不启用**。

---

## 1. 目标 / 非目标

### 1.1 目标
1. 让 29 宏观事件驱动策略**重新成为常驻门禁的一轨**：经济日历未来日程 → 事前窗口 → 方向预测 + 置信度 → VetoState → 22/50 消费，全链路可审计。
2. **用"平仓"做实盘链路验证**（新开仓不便检查）：在受控测试持仓上验证多空两个方向的拦截—平仓—留痕闭环。
3. 建立**场景仿真验证台**：为附录 B 的每一类传统金融推理链构造模拟数据，逐一断言系统行为正确，纳入 CI。
4. 在 A/B 之后接入 **jev 裁决模型**：逻辑上不依赖模型，模型不可用**回退基础链路**，并与基础链路同集对照、达标才启用。

### 1.2 非目标
- 不恢复 29 开仓权；不为验证而新开仓（开仓侧只做 shadow 计数）。
- 不在本工程内改 11/23 域行为；不影响非测试持仓。
- 不做期权/波动率策略；不引入新的资产分类体系。
- 不在 C 阶段前把任何 LLM 输出接入门禁判定路径。

---

## 2. 硬约束（全程有效）

| # | 约束 |
|---|---|
| H1 | 门禁仅作用 **50-NN** 开仓单与受管持仓（D1/D6）；29 只做否决 + 平仓，永不下开仓单 |
| H2 | 方向语义：**拦截与预测方向相反的开仓**；`open_block=both` 仅低置信时启用，**永不触发平仓** |
| H3 | 平仓必须同时满足：方向明确 + 持仓逆向 + `strength ≥ 0.85` + reduce-only 市价 + 全量留痕 |
| H4 | **实盘平仓测试白名单**：仅指定 symbol、指定测试 position_id、名义上限（建议 ≤ 200 USDT/笔，待确认）、仅 reduce-only；白名单外持仓一律不得被测试触碰 |
| H5 | 三端纪律：本地开发 → GitHub → 云端 pull；云端 DB 写操作 `sudo -u luke` + 写前 `.backup`；禁止本地直传代码、禁止本地改生产表 |
| H6 | 全程 FAIL-OPEN：日程/consensus/概率/FRED 任一不可用 → 降级（tighten_only 或 open_block），**绝不因数据缺失而定向**；一键回退 `EVENT_GATE_MODE=shadow` |
| H7 | TDD：每阶段先 RED 测试，再实现；完成须过验收门禁（症状复测 + 日志证据 + 回归 + 影响面 + 边界） |
| H8 | 事前特征**只允许使用事前可知字段**，禁止 actual/事后价格泄漏进事前判定（仿真台强制校验） |
| H9 | 阈值/窗口先验必须在 B 阶段用历史回放标定，未标定不得长期 live |

---

## 3. 总体架构（目标态）

```
19 DAL mm_events（未来日程：BLS CPI/NFP/PPI + Fed FOMC）   ← 已有，附录 A
18 fedwatch（hike/cut/hold_prob、effr；新增 prob_change_7d / path_delta_3m）
18 FRED（DFII10 实际利率、T10YIE 通胀预期）                 ← 已有
18 econ_calendar + cesi_history（actual/forecast/surprise/CESI，事后）
【新增】consensus 采集（PCE/ISM 等日程扩展同源）
        ↓
29 macro_calendar_source.py        日程 → hours_to_release / 事件清单 / 数据新鲜度
29 macro_window_tracker.py         泛化 EventWindowTracker：每事件 pre_event→hard_veto→release→press_conf→repricing
29 rate_expectation_chain.py       纯函数：方向预测(三态) + strength + confidence + chain_trace
29 macro_event_source.py           evaluate_gate_view(w_shock)：与新闻轨按时效分层交接
        ↓ macro_view
29 event_gate_runner.py            fuse(news, macro) → VetoState schema 1.3（含 open_block/confidence/chain_trace）
        ↓
29 veto_reader.py                  check_veto（方向一致性）+ check_open_block（双向禁开）
22 网关 _event_veto_denied ／ 50 run_live（第一层）
22 event_veto_close.EventVetoCloseExecutor（reduce-only 平仓执行 + 留痕）
        ↓
【C 阶段】jev_adjudicator.py（可插拔；失败回退基础链路）
【B 阶段】scenario_lab/（模拟数据 + 黄金样本 + 不变量断言，驱动上述全部模块）
```

**改动面预估**：29 新增 4 模块 + 改 3 模块；18 新增 consensus 采集与 2 个字段；19 同步白名单扩展；22/50 仅加原因码与 open_block 消费；15 加告警。

---

## 4. 阶段 A：链路完全打通 + 实盘平仓验证

### 4.1 工作分解

| # | 任务 | 产出 | 验收 |
|---|---|---|---|
| A1 | DAL 日程读取器 | `macro_calendar_source`：读 mm_events，输出 `event_id/type/release_at/hours_to_release/stale`；修 PPI 类型归一（macro_other→macro_data） | 单测：给出"3.2h 后 CPI"→ 正确 hours；无日程 → available=False |
| A2 | 宏观窗口跟踪器 | `macro_window_tracker`：CPI/NFP T-24h pre_event、T-4h hard_veto；FOMC 复用 6 阶段并新增 `press_conf`（14:00→14:30 低置信） | 单测覆盖各阶段边界与跨日 |
| A3 | 推理链 | `rate_expectation_chain`：方向三态 + strength + confidence + trace；NFP 等增长类带 regime | 附录 C 三处偏离修复的 RED 测试转绿 |
| A4 | 宏观轨接线 | `macro_event_source.evaluate_gate_view`；`event_gate_runner` 去掉 `macro_view=None`；schema 1.3 | 集成测试：注入 macro_view → targets/open_block 正确落盘 |
| A5 | 消费端 | `veto_reader.check_open_block`；22/50 原因码 `EVENT_MACRO_VETO_29` / `EVENT_MACRO_BLOCK_BOTH_29` | 多空方向拦截断言 + both 断言 + 平仓零产出断言 |
| A6 | 既有缺陷修正（**需用户确认**） | 废止"event 当天一律 composite×1.10 看多"与 `PHASE_POSITION_MULT[event]=1.5`；增长类 surprise 方向 regime 化 | 回归测试证明非宏观事件行为不变 |
| A7 | 数据补齐 | consensus 采集；fedwatch `prob_change_7d`；**FedWatch 历史回填（当前样本覆盖率仅 4.86%）** | 覆盖率 ≥30%（沿用既有 gate），consensus 缺失时正确进入低置信 |
| A8 | 可观测 | chain_trace 落盘 + 15 告警（日程缺失/概率陈旧/宏观轨 degraded/open_block 触发） | 每次否决可用 trace 复盘"为什么拦" |

### 4.2 实盘平仓验证方案（核心交付）

**为什么用平仓验证**：新开仓不宜为测试而开；平仓是 reduce-only、方向可预先布置、结果可立即核对，且能同时验证"方向判定 → 意图生成 → 执行 → 留痕"全链。

**步骤**
1. **准备**：在 50-NN 受管范围内，用既有正常流程建立**测试专用小额持仓**（非 29 下单）：一笔多头（如 BTC）、一笔空头（如 ETH）；记录 position_id、数量、成本价，登记进测试白名单（H4）。
2. **影子预演**：`EVENT_GATE_MODE=shadow` 跑 ≥1 个完整宏观事件窗口，确认：事前窗口按时开启、方向/置信度符合预期、`close_intent` 仅在 strength≥0.85 时生成且只指向逆向持仓、`open_block` 时零平仓意图。
3. **限定 live**：仅对白名单 position_id 打开平仓执行，其余持仓继续只拦截不平仓；灰度开关按 position_id 过滤，不用全局开关。
4. **多空双向用例**：
   - 用例 L（预测利空）：构造加息预期升温场景（真实事件窗口优先，否则用 A/B 阶段的**受控注入**），期望：开多被拦、多头测试仓收到 reduce-only 平仓并成交、空头测试仓**不动**。
   - 用例 S（预测利多）：构造降息预期升温场景，期望：开空被拦、空头测试仓被平、多头测试仓**不动**。
   - 用例 N（低置信）：consensus 缺失或信号冲突，期望：`open_block=both`、双向开仓被拦、**两笔持仓均不动**。
5. **降级演练**：人为断开 FedWatch/FRED/日程源，验证 FAIL-OPEN + 30min 保持 + 告警，且无异常平仓。
6. **回退**：任一步骤异常 → `EVENT_GATE_MODE=shadow`，平仓执行开关关闭，保留全部留痕用于复盘。

**验收指标（全部满足才算 A 通过）**
- 链路：每个用例都有完整 `chain_trace → VetoState → veto/close_intent → 执行回执` 证据链，时延 < 一个 gate tick；
- 正确性：L/S/N 三用例方向与作用对象 100% 符合预期，**非逆向持仓与非白名单持仓零误平**；
- 成交：平仓单实际成交且为 reduce-only，成交价/数量/滑点入库；
- 留痕：平仓前后持仓快照、事件上下文、阈值、confidence 齐全，可供 CAR 复盘；
- 安全：降级演练通过；回退后不再产生任何新意图。

> 若真实事件窗口短期内不可用，允许用**受控注入的宏观上下文**驱动平仓验证，但必须在报告中显式标注"注入场景"，不得计入真实事件胜率。

---

## 5. 阶段 B：传统金融场景仿真验证台（`29/scenario_lab/`）

### 5.1 设计
- **确定性模拟数据生成器**：输入场景描述 → 产出该事件全套输入（日程、consensus、actual、FedWatch 概率与 7d 变化、DFII10/T10YIE、跨资产行情、新闻轨信号、持仓快照）。随机种子固定、可回放、带 `available_at` 以强制 H8。
- **黄金样本（golden case）**：每场景给出期望 `direction / strength 区间 / confidence 区间 / open_block / 是否应平仓 / chain_trace 必含节点`。
- **断言层**：黄金断言 + 全局不变量（见 5.3），任何场景失败即 CI 红。

### 5.2 场景矩阵（覆盖附录 B 全部 16 条，每类 ≥4 场景）

| 事件 | 场景（最低要求） | 关键断言 |
|---|---|---|
| CPI | 环比超预期 / 符合预期但利好出尽 / 低于预期 / 只有同比无环比与共识 | 环比主导；符合预期可低置信；无共识不定向 |
| PPI | 单独超预期 / 与 CPI 组合修正 PCE / 类型归一检查 / 无共识 | 不独立定向，输出"PCE 预期修正"trace；type=macro_data |
| PCE | 已被 CPI+PPI 算准 / 意外偏离 / 无共识 / 与 CPI 强度对比 | 强度系数 < CPI |
| NFP | 政策主导期强 / 增长主导期弱 / 前值大幅下修盖过当月 / 失业率升但参与率升 | regime 反向；修正值可成为主驱动 |
| 初请 | 单周噪声 / 4 周均值拐点 / 数据缺失 / 与 NFP 叠加 | 单周不触发硬拦截 |
| ADP/JOLTS | ADP 与 NFP 背离 / JOLTS 离职率降 / 无共识 / 事件前仓位预调 | 不作独立方向源 |
| ISM | 物价分项强 + 产出弱 / 产出强 + 物价弱 / 服务业权重 / 总指数单一映射反例 | 分项进入不同推理链 |
| 零售/耐用品 | 名义强实际弱 / 控制组强 / regime 变体 / 无共识 | 控制组优先；识别价格效应 |
| GDP | 与 GDPNow 一致 / 偏离 / 分项质量差 / 二次估计 | 低优先级，不与 CPI 同级 |
| 密歇根 | 5–10 年通胀预期跳升 / 信心降但预期稳 / 与 T10YIE 背离 / 无共识 | 背离 → 低置信 |
| FOMC | 决议鹰 + 发布会鸽反转 / 点阵图中位数上移 / 声明措辞差异 / blackout 期 | 14:00→14:30 保持低置信，不立即放行 |
| 纪要 | 分歧措辞 many/several / 路径拐点附近 / 常规确认 / 无新信息 | 冲击小于决议 |
| 官员讲话 | 主席鹰派 / 地方联储噪声 / blackout / 杰克逊霍尔框架转向 | 按角色加权 |
| QRA/拍卖/TGA/RRP | 长债供给超预期 / 拍卖尾差 / TGA 重建 / RRP 缓冲耗尽 | 走流动性通道，与利率通道并列 |
| BOJ/海外 | BOJ 加息套息平仓 / ECB / 中国社融 / 无跨资产确认 | 全球风险资产同步去杠杆标记 |
| 事件叠加 | CPI+FOMC 相邻 / CPI+NFP 同日 / 三事件重叠 / 方向相反叠加 | 主导事件 + 次事件降级，**禁止强度简单相加** |
| 通用降级 | 日程缺失 / 概率陈旧 / FRED 陈旧 / 全源失效 | FAIL-OPEN、tighten_only、30min 保持、告警 |

**合计约 66+ 场景**；每场景必须给出"传统金融为什么这样反应"的一句话说明，与附录 B 互相引用。

### 5.3 全局不变量（所有场景强制）
1. 低置信（含 jev 弃权）⇒ 无方向目标 + 无平仓意图；
2. 无 consensus ⇒ 不得输出方向（只允许 open_block 或 tighten_only）；
3. 事前判定不得读取 actual 或事后价格（H8，自动检查输入时间戳）；
4. `open_block=both` ⇒ 多空开仓均拦、平仓意图恒为 0；
5. 日程/数据源失效 ⇒ 不抛异常、不定向、有 degraded 留痕；
6. 任何 target 必须能回放 `chain_trace`，无 trace 视为缺陷。

### 5.4 历史回放价值标定（在场景正确之后）
- 用历史 542 条宏观事件（fomc101/cpi143/nfp155/macro_other143）+ 18 事件反应数据，标定 M6 窗口长度与 0.75/0.85 阈值；
- 指标：事前拦截覆盖率、方向正确率、误拦率、被拦交易的 24h/72h CAR、平仓组 vs 持有组 CAR 差；
- **基础链路不达标则不进入 C 阶段**（避免用模型掩盖规则缺陷）。

---

## 6. 阶段 C：jev 裁决模型对照接入

### 6.1 定位
基础链路在逻辑上**不需要**模型即可完成全部判定。jev 只提升"情景归类与冲突仲裁"的质量，是可插拔增强件。

### 6.2 接口与回退
```json
{
  "input": {"event_id": "...", "evidence_id": "...",
            "calendar": {}, "consensus": {}, "fedwatch": {}, "rates": {},
            "cross_asset": {}, "car_pack_54": {}, "rule_chain_trace": []},
  "output": {"scenario": "policy_dominant|growth_dominant|stagflation|goldilocks|unclear",
             "chain_valid": true, "broken_at": null,
             "resolved_direction": "long|short|neutral",
             "confidence_adjust": 0.0,
             "abstain": false, "rationale": "...", "evidence_refs": []}
}
```
- 复用 `event_llm_reasoner` 纪律：严格 JSON、引用校验、超时、降级。
- **回退矩阵**：
  | jev 状态 | 行为 |
  |---|---|
  | 正常且非弃权 | 仅调整 scenario/confidence，或在规则方向冲突时仲裁 |
  | 弃权 abstain | 视同低置信 → `open_block=both`（不回退为放行） |
  | 超时/解析失败/服务不可用 | **完全回退基础链路**（规则方向与 confidence 独立生效），标记 `jev=unavailable` |
  | 输出与证据矛盾 | 丢弃输出，回退基础链路 + 告警 |
- **禁区**：不得下单、不得改阈值/窗口、不得把前值当 consensus、不得在无证据包时定向。

### 6.3 对照实验（准入硬门槛）
- **同一测试集**：B 阶段全部场景 + 历史回放集，A=基础链路，B=基础+jev，同输入同阈值。
- 指标：方向正确率、误拦率、低置信判定的合理性（应拦未拦/不应拦而拦）、平仓 CAR 净收益、abstain 率、P95 时延、单次成本。
- **启用条件**：B 在方向正确率与平仓 CAR 净收益上均不劣于 A，且至少一项显著提升；误拦率不得上升；abstain 率与时延在预算内。
- 未达标 → jev 永久 shadow（只记录建议，不影响门禁），并输出差距分析，而不是强行上线。
- 灰度：shadow → advisory（只写审计）→ 可参与仲裁；每档需独立验收包。

---

## 7. 里程碑与依赖

| 里程碑 | 内容 | 出口标准 |
|---|---|---|
| M-A0 | A1–A5 + RED 测试 | 仿真最小场景（CPI 三态）全绿，shadow 落盘正确 |
| M-A1 | A7 数据补齐 + A8 可观测 | FedWatch 覆盖率 ≥30%、consensus 入库、告警联通 |
| M-A2 | **实盘平仓验证**（L/S/N + 降级演练） | §4.2 五项验收全过，证据包归档 |
| M-B0 | 仿真台 + 66 场景 + 不变量 | CI 全绿，附录 B 覆盖率 100% |
| M-B1 | 历史回放标定 | 阈值/窗口替换先验，价值指标达标 |
| M-C0 | jev shadow + 对照报告 | 产出 A/B 对比数据 |
| M-C1 | jev 灰度启用（可选） | 满足 §6.3 准入；否则停留 shadow |

依赖：M-A2 依赖 M-A1；M-B1 依赖 M-B0 与 M-A2 的留痕格式；M-C* 依赖 M-B1。

---

## 7.1 实施进度（2026-12-04）

**M-A0 已完成（本地，TDD，未推云端）**：
- 新增 `event_driven/macro_calendar_source.py`（读 19 DAL mm_events，PPI 类型归一，不编造 consensus，FAIL-OPEN）
- 新增 `event_driven/macro_window_tracker.py`（pre_event/hard_veto/release/press_conf/repricing/post_event）
- 新增 `event_driven/rate_expectation_chain.py`（方向三态 + confidence + chain_trace；无 consensus 不定向；NFP regime 反转；degraded → tighten_only）
- 新增 `event_driven/macro_event_source.py`（`evaluate_gate_view` 契约：view/component/open_block）
- 改造 `event_gate_runner.py`（schema **1.3**；`macro_provider`；宏观-only 桶融合；`hard_veto` 标注；`open_block` 落盘）
- 改造 `veto_reader.py`（`check_open_block`，`close_allowed=False`；`hard_veto` 低阈值拦反向）
- 改造 `direction_strength.py`（宏观-only 桶参与融合，不伪造新闻脉冲）
- `run.py gate`：`EVENT_GATE_MACRO=1` 启用；**live 需再设 `EVENT_GATE_MACRO_LIVE=1`**，否则只审计不拦不平
- 测试：新增 39 项（A1×6 / A2×12 / A3×15 / 集成×6），29 全量回归通过（约 1100 项）
- 本地真实 DAL 冒烟：读到 NFP 未来日程 → `pre_event` + `no_consensus` → `open_block=both`（符合低置信设计）

**下一步 = M-A1（数据补齐）**：consensus 采集与 `mm_events.expected` 入库、FedWatch `prob_change_7d` 与历史回填（覆盖率 ≥30%）、`context_provider` 接 DAL 实际利率/概率；随后才能武装 live 并进入 M-A2 实盘平仓验证。

**M-A1 部分完成（2026-12-04，本地，未改任何生产表）**：
- 新增 `event_driven/macro_dal_context.py`：`prob_change_7d = Δhike_prob − Δcut_prob`（0–1 归一，兼容百分制）、`dfii10_delta_5d_bp`；基线跨度 <24h **不伪造趋势**；fedwatch 陈旧 >3h → degraded，FRED 陈旧仅取消确认（**M9 细化**：FRED 陈旧不单独降级整轨，避免常态化停摆）。
- consensus 通路打通：18 `collect_calendar` 支持 `events/macro_consensus.json` 覆盖（7 天新鲜度，禁 previous 冒充）→ 19 `sync_events_to_dal` 幂等新增 `mm_events.expected/previous` 列 → 29 `MacroCalendarSource` 读取（旧库无列自动回退）。
- `run.py gate` 已接 `MacroDalContext` 为默认 `context_provider`。
- 新增测试 11 项（DAL 上下文 8 + consensus 端到端 3），29 全量回归通过。
- **M-A1 剩余**：①~~真实 consensus 采集器~~ **已完成**（18 `collect_consensus.py`：ForexFactory 周日历 Forecast/Previous，TE 兜底；只标"该类型最近一次未来事件"；实测解析 NFP 预期 92K/前值 165K，TE 网页 202 反爬与 guest API 停用已留证）；②FedWatch 历史回填：脚本 18 `backfill_fedwatch_to_dal.py` 已交付（幂等、默认 dry-run、写前微秒级 .backup），**须在云端执行**（本地无 18 records 库）；③云端部署 + shadow 观察，之后 M-A2。

**P2 灰度（2026-12-04，分档武装：先拒绝开仓）**：
- 新增 `event_driven/macro_arming.py`：宏观轨三档武装（`audit` / `open-block-only` / `full live`）；`run.py gate` 接 `EVENT_GATE_MACRO_OPEN_BLOCK_LIVE=1` —— **open_block 生产拦截开仓，方向 `view` 置空不驱动平仓**，`EVENT_GATE_MACRO_LIVE=1` 全量档语义不变。
- 22 `event_veto_close.py` 新增 `EVENT_VETO_CLOSE_SHADOW=1`（`--shadow`）：只枚举 would-close 写 `event_gate_close_shadow.jsonl`，**绝不提交订单**；白名单保持空串=零平仓作双重保险。影子模式忽略白名单仅用于观察。
- 云端 drop-in：`event-gate.d/macro-open-block-live.conf`、`dreambuddy-event-veto-close.service.d/10-shadow.conf`。
- 测试：29 新增 5 项（`test_macro_arming.py`）+ 22 新增 3 项（影子模式），全量回归通过。

**P0 actual 缺口闭合（2026-12-04）**：
- `rate_expectation_chain`：actual 缺失时 release 只封 20 分钟（`RELEASE_HOLD_MINUTES`），repricing 一律 FAIL-OPEN；有 actual 无 σ → 降级不封锁。
- `macro_calendar_source`：`MacroRelease.actual` + SELECT 三级回退；`macro_event_source` 注入 `minutes_since_release`，H8 事前强制剥离 actual/surprise_z。
- `macro_dal_context`：公布后消费 actual（日历行优先，缺则按同 UTC 日期回查 mm_metrics），σ=同指标最近 12 次 surprise 样本标准差（<3 次不标准化），`surprise_z=(actual-expected)/σ`。
- 19 `sync_events_to_dal`：mm_events 新增 actual/surprise 列；窗口重建前快照保留 consensus（修复发布后 expected 被抹）；consensus 改按 as_of ±7 天最近匹配。
- 18 `backfill_macro_surprise`：`--recent-days` 每日增量 + JSONL 合并不截断；**ForexFactory 经 jina 被 Cloudflare 403**，新增 FRED `fredgraph.csv` 免 Key 兜底（PAYEMS 差分=NFP 月增、CPIAUCSL/PPIFIS=y/y；只接受上月参考期；FRED 不得伪装浏览器 UA，CDN 会挂起）；整库备份 `_prune_backups(keep=2)` 防磁盘写满。
- 云端实测（2026-12-04 NFP）：expected=92.0/actual=-6.0/surprise=-98.0 → `phase=repricing direction=long z=-1.09 open_block=none`，与当日鸽派行情（XAG +2.97%/BTC +0.81%）一致；每日 15:10 UTC `dreambuddy-macro-actual-refresh.timer` 已 enable。

**M-B0 第一批（2026-12-04，仿真台落地）**：
- 新增 `scenario_lab/`：`scenarios.py`（附录 B 17 类 × 4 = **68 场景**，每个含金融语义 rationale）+ `runner.py`（黄金断言 + §5.3 六条全局不变量）+ `tests/test_scenario_lab.py`（CI 参数化 + 覆盖率 + MacroEventSource 集成契约）。
- 口径：`full`=链已支持语义，golden 硬断言；`gap`=需新数据字段/新通道，只强制不变量并登记 known_gaps（未达标不伪装达标）。当前 **39 full 全绿 / 29 gap 不变量全过**，29 全量回归通过。
- 仿真台抓出并已修复 3 处真实规则缺陷：①FOMC `press_conf` 原会定向放行 → 改为保持低置信 `open_block=both`；②PCE 强度与 CPI 相同 → 新增 `PCE_STRENGTH_DISCOUNT=0.85`；③ADP/JOLTS/ISM 总指数会独立定向 → 新增 `REFERENCE_ONLY_EVENTS`（只留痕、不定向不封锁）。
- **M-B0 剩余（known_gaps）**：PPI→PCE 组合修正、NFP 前值修正、初请 4 周均值、ADP/NFP 背离仲裁、JOLTS 离职率、ISM 分项与服务业权重、零售控制组/名义实际拆分、GDP 分项与估计轮次、纪要措辞量化、发言人角色加权、QRA/拍卖/TGA/RRP 流动性通道、海外央行映射、多事件主导/降级仲裁。
- M-B1（历史回放标定）依赖 M-A2 留痕格式，未启动。

**M-B0 第二批（2026-12-04，事件叠加仲裁）**：
- 新增 `event_driven/macro_arbitration.py`：`select_dominant`（事件优先级 FOMC>CPI>PCE>NFP>PPI → 阶段紧迫度 → 时间最近），主导事件独占方向输出，次事件降级并留痕（`chain_trace: demoted=...`），禁止强度简单相加。
- `MacroEventSource` 改用仲裁选择主导事件（原"未来优先"逻辑废弃），`_select` 返回主导+降级列表；`active_release` 签名保持兼容。
- overlap 3 场景（cpi_fomc_adjacent / cpi_nfp_same_day / triple）由 gap 转 **full**：单事件语义在 scenario_lab 硬断言，叠加仲裁由 `test_macro_arbitration.py` 7 项集成测试覆盖。
- 进度：**42 full 全绿 / 26 gap 不变量全过**；29 全量回归通过。
- 剩余 26 个 gap 全部依赖新外部数据字段（PPI→PCE 组合、NFP 前值修正、初请 4 周均值、ADP/NFP 背离、JOLTS 离职率、ISM 分项与权重、零售控制组/名义实际、GDP 分项与轮次、纪要措辞、发言人角色、QRA/拍卖/TGA/RRP、海外央行映射），需逐项补 18 采集器后方可转 full。
- 仲裁已知局限：跨阶段极端组合（如 NFP release 进行中 vs 2h 后 FOMC）的主从权重待 M-B1 回放标定。

**M-B0 第三批（2026-12-05，gap 数据云端调研与落地）**：
- 云端调研（43.160.201.117 `mm_metrics`）：FRED 已挂 22 系列，含 RRPONTSYD(RRP)、WALCL(Fed 资产负债表)、PAYEMS、CPIAUCSL、PPIACO、FEDFUNDS、DFII10、T10YIE、DGS10、T10Y2Y、VIXCLS、SP500、INDPRO、M2、油价、美元、高收益利差。FF 有 CPI/PPI/NFP 的 actual/forecast/previous/surprise。mm_events 仅 nfp/cpi/fomc/macro_other(ppi) 四类。
- **本批落地（纯配置扩展，无需新采集器）**：`fred_collector.SERIES` + `scheduler.default_tasks` 增挂 4 系列并云端回填完成——**ICSA 初请 3126 行(1967–)**、**WTREGEN TGA 1251 行(2002–)**、**JTSQUR 离职率 311 行(2000–)**、**JTSJOL 职位空缺 311 行(2000–)**；datacenter-scheduler 已重启生效。为「初请 4 周均值 / JOLTS 离职率 / TGA 流动性」场景转 full 供数。
- ~~零售控制组（Census）、GDP 分项轮次（BEA）、QRA/拍卖（Treasury 文本）、海外央行映射（FRED ECB/BOJ）~~ → **已在 M-B0 第四批扩源落地（转 full）**，见下。
- **仍需新源的 gap（第三批未推进）**：NFP 前值修正（FRED 无 vintage，需 BLS API 或 ALFRED key）、ISM 分项/服务业权重（FRED 已下架，需 ISM 官网/TE）、ADP/NFP 背离（ADP 无公开 API）、PPI→PCE 组合修正、发言人角色/纪要措辞（NLP）、中国社融跨市场映射（china.tsf）。
- 注意口径：FF 兜底用 PPIFIS(Final Demand)，云端采集器挂的是 PPIACO(All Commodities)，两者并存不冲突。

**M-B0 第四批（2026-12-05，B 方案扩源落地 + 调度增量缺陷修复）**：
- **扩源落地（8 gap → full）**：
  - FRED `fred_collector.SERIES` 纯配置 +11 系列并云端回填 23389 行：零售 `RSAFS`/`RSXFS`（名义/控制组，派生 real_mom）、GDP `GDPC1`/`PCEC`/`GPDI`/`GCE`/`NETEXP`/`GDPNOW`（分项质量 + 估计轮次；轮次由 release_at 距参考季末天数派生 advance/second/third）、海外央行 `ECBDFR`/`ECBMLFR`（ECB 存款/边际贷款利率→外溢）、`IRSTCI01JPM156N`（BOJ 政策利率→套息平仓）。FRED `fredgraph.csv` 免 Key 全可达。
  - 新建 `treasury_auction_collector`（TA_WS 免 Key）：尾差=(high−median)×100bp，按 `competitiveAuctionCloseDate` 升序幂等；dispatcher 注册 + scheduler 24h 任务；云端全量回填 7995 场拍卖 → 12861 指标行（tail_bp/bid_to_cover/long_supply_bn 各 4287）。
  - 推理链 `rate_expectation_chain` 新增 4 分支（retail 价格效应/控制组、gdp 质量差/轮次折扣、boj 套息平仓、ecb 外溢）+ `_liquidity_view` 加拍卖尾差/投标倍数贡献；`macro_dal_context` 注入对应字段（均可选默认 None + fail-open，**零 live 回归**，不改变 P2 灰度口径）。
  - 结果：`retail.nominal_strong_real_weak` / `retail.control_group` / `gdp.components_poor` / `gdp.second_estimate` / `qra.long_supply_surprise` / `auction.tail` / `boj.hike_carry_unwind` / `ecb.hike` 共 8 场景由 gap 转 **full**。scenario_lab 进度：**55 full / 13 gap**。
- **调度增量落地缺陷修复（同批）**：treasury_auction 定时增量（90 天窗口 ~110 条）整批被 Silver 门禁拦截、mm_metrics 永不更新，根因三叠加：①`cache.stable_id` 对 macro 仅取 sub_category+date，同日多场拍卖撞 dedupe_key → 38× `DUPLICATE_DETECTED`；②`rec.timestamp` 是拍卖事件日（非采集时间），最老 93 天 > 48h → `TIMESTAMP_FRESHNESS`；③DedupAlign 走 TIMESERIES 模式按 [timestamp,asset] 合并掉 62 场同日拍卖 + resample 1h + ffill/linear 捏造 2161 行 + Outlier3LFilter clip 真实尾差极值。修复（拍卖数据零篡改）：`stable_id` 附加 `metrics['key']` 消歧（无 key 退化为原行为，零回归）+ treasury 记录带 `key=cusip`；新增 `EVENT_DATE_SUB_CATEGORIES` 豁免 freshness（仍走 Silver 写 mm_metrics，区别于整体 bypass 的 fomc_calendar）；`PipelineConfig.skip_cleaners` 让异构 macro 跳过 dedup/outlier/imputer/unit，仅保留 adapter 往返 + gate 契约校验；dispatcher 检测 `HETEROGENEOUS_MACRO_SUB_CATEGORIES` 透传。云端端到端验证：gate 通过 / 0 issue、110 行保值（含极值 8.3bp 无 clip）、DalSink 写 330 指标无字符串列泄漏；`datacenter-scheduler` 重启后注册正常、err.log 为空。
- **残余 13 个 gap（仍需新源，本轮未推进）**：`ppi.pce_revision`（PPI→PCE 组合字段）、`nfp.revision_dominates`（NFP 前值修正，FRED 无 vintage，需 BLS API/ALFRED key）、`adp.diverges_nfp`（ADP 无公开 API）、`ism.prices_strong_output_weak` / `ism.output_strong_prices_weak` / `ism.services_weight`（ISM 分项与服务业权重，FRED 已下架，需 ISM 官网/TE）、`fomc.statement_wording` / `minutes.many_vs_several` / `minutes.path_inflection`（声明/纪要措辞 NLP + 路径位置字段）、`speech.chair_hawkish` / `speech.regional_noise` / `speech.jackson_hole`（发言人角色 + 框架标记）、`china.tsf`（中国社融跨市场映射）。
- ~~后续（非本批）：mm_events 缺 retail/gdp/boj/ecb/auction 事件行~~ → **已在日历闭合批（M-B0 续）落地**，见下。

**日历闭合批（M-B0 续，2026-12-05，真实链路打通——不再仅 scenario_lab 注入）**：
- **29 域读取/推理改造（核心）**：①`macro_calendar_source._TYPE_ALIASES` 补 `boj/ecb/auction`（此前新日历行会被 `canonical_release_type` 丢弃）；②`rate_expectation_chain` 新增 `FIELD_DRIVEN_POST_EVENTS={boj,ecb,auction}` **事后字段驱动前置通道**——真实官方日历无 consensus/actual，原 `_post_event` 的 `surprise_z is None → no_consensus` 与 `in_line_print` 拦截使 boj/ecb/auction 分支永不可达；现仅 `release/repricing` 阶段由注入字段直接驱动（BOJ/ECB 利率变化、auction 委托 `_liquidity_view`），**事前禁止消费利率变化**（加息未发生），未命中回退原分发 FAIL-OPEN；`_post_event` 原 boj/ecb 分支上移去重。TDD：8 端到端用例（RED 7 failed→GREEN 8 passed）+ scenario_lab 149 全绿 + 29 全量 1402 零回归。
- **auction 派生日历（零新源）**：19 `sync_events_to_dal.derive_auction_events` 从 mm_metrics(treasury_auction) 派生，同日多场合并一条（`auction:{date}`，event_time=当日最后一场），幂等 INSERT OR REPLACE，不带数值（数值由 29 注入）。**sync 窗口 DELETE 豁免 source∈{treasury,official_calendar}**（否则派生/官方行被窗口重建抹掉）；sync 末尾自动派生窗口行（随 dreambuddy-macro-actual-refresh 日常生效）；CLI `--derive-auction-only` 全历史回填。云端已执行：**4287 条拍卖日历行**（mm_events 548→4835）。TDD 5 用例 + 19 全量 207 零回归。
- **四家官方日历采集**：18 `collectors/tradefin/official_release_calendar.py`（Census listview 零售 / BEA full+next-year GDP 含轮次 subtype / BOJ MPM 双年锚点取会议第二日 / ECB GC 取 Day2；决议时刻 08:30 ET、14:15 CET、12:00 JST，zoneinfo 含夏令时；四源直连免 Key）。零侵入 18 EventRecord 契约（§3.1 枚举禁止扩展）→ 写独立 `official_release_calendar.jsonl` → 19 backfill 入库。云端回填 **69 行**（retail 12 / gdp 24 / boj 16 / ecb 17，mm_events→4904）；挂接 `official-calendar.timer`（周一 04:20 UTC，Persistent 补跑），首触发幂等验证通过。解析器经真实页面活验证 + 6 fixture 用例（换行/月份变体/夏令时/去重）；18 全量 755 passed（5 失败为预先存在环境依赖）。
- **云端真实端到端证据**：`releases()` 窗口内 42 行含 auction 32/boj/ecb/gdp/retail_sales；upcoming 45d = fomc 12-09 → cpi 12-10 → ppi 12-15 → **ecb 12-17 → boj 12-18 → gdp 12-23** → nfp 01-08 → retail 01-15；最近拍卖 `auction:2026-12-03`（repricing）真实注入 tail=2.0bp/btc=2.79 → **evaluate_macro 产出 short 0.8 / liquidity_channel**；boj/ecb 注入真实（1.227/2.5，利率未变）→ 正确回退中立 degraded 不编造方向；`MacroEventSource.evaluate(now)` 主导 nfp repricing long 0.77 + auction 降级留痕。event-gate 为 timer 每分钟触发，新代码即时生效，无长驻服务需重启。
- **后续（可选）**：~~auction 未来日程（TA_WS upcoming 接口）~~、~~四家官方日历历史深度（2015 起）~~ **已在第五批落地**（见下）；23 域 `primary_contradiction_detector.MACRO_EVENT_TYPES` 为独立机制未扩（如需主矛盾检测覆盖新类型另行评估）。

**M-B0 第五批（2026-12-05，18 域供数采集器收尾；ISM 按用户要求跳过）**：
- **新采集器（TDD，经真实官方样本验证）**：
  - `macro/nfp_vintage_collector.py`（路由 `macro/alfred`）：ALFRED 免 Key 双 ZIP vintage 重建 actual / previous / revised_previous / revision，供 NFP 前值修正场景。
  - `macro/adp_employment_collector.py`（路由 `macro/adp`）：ADP 官方 metadata/ZIP 自动发现、授权声明校验、全国月度 `NER_SA` 差分、SHA 快照留证，供 ADP/NFP 背离场景。
  - `macro/fed_text_collector.py`（路由 `macro/fed_text`）：FOMC 声明/纪要 + Board/纽约联储地区讲话原文；扁平元数据含 `speaker/role/is_chair/is_regional/is_jackson_hole`，正文经 `body_store` 单独存储；不推断鹰鸽/情绪；纪要必须从官网索引取到明确发布日期，否则跳过（禁止用会议日冒充发布日）；无精确时刻时 `time_precision=date`。
  - `macro/pboc_tsf_collector.py`（路由 `macro/pboc`）：央行社融流量表/存量表，保留原始单位、表注、方法学哈希与原始 SHA；流量与存量同比分离，`release_date` 未知不编造（`timestamp` 基于参考期起点）。
  - `macro/ppi_component_collector.py`（路由 `macro/bls_ppi`）：BLS 8 条季调 PPI 分项（`WPSFD4/WPSFD41/WPSFD42/WPSFD43/WPSFD411/WPSFD412/WPSFD423/WPSFD422`），指数水平 + 由观测派生 MoM/YoY；按无 Key API 限制分块（≤10 年、≤25 序列）；不提供 PPI→PCE 权重。
- **既有采集器扩展**：
  - `treasury_auction_collector` 新增 TA_WS upcoming 未来拍卖：同日多场合并为 `auction:YYYY-MM-DD`，以最晚竞拍截止为事件时刻，`status=scheduled`，不写 actual/forecast/previous（实测 12 行→3 个交易日）。
  - `tradefin/official_release_calendar.py` 新增 `collect_history`（2015 起）：Census 历史日历（2020+）、BEA 新闻归档（筛选 ID 动态读取，不当作年份）、BOJ `m_ref` 索引+PDF（会议最后一日为决议日）、ECB 历年决议 include 页；历史行统一 `status=archived`，仅日期时 `time_precision=date`，不外推当前发布时刻；独立输出 `official_release_calendar_history.jsonl`。
- **注册与回归**：dispatcher 注册 `macro/alfred`、`macro/adp`、`macro/fed_text`、`macro/pboc`、`macro/bls_ppi`；NFP/ADP/拍卖/官方日历/Fed/社融/PPI/dispatcher 联合回归 **72 passed**；任务文件 ruff/black 通过（dispatcher 仅余基线已有的 I001）。
- **真实样本**：PPI 176 条（8 序列×22 观测；`WPSFD4 2026-10` 指数 160.254 / MoM 0.3475% / YoY 6.5242%）；社融 2026 年 10 条流量 + 10 条存量（2026-10 流量 11429 亿元、存量 469.16 万亿元、同比 7.2%）；Fed 2015-01-28 声明与 2015-02-18 纪要按官网发布日期正确分离。
- **明确覆盖缺口（不编造）**：Census 2015–2019 官方页面不可得；BOJ 2015 年 1–8 月索引缺失；ECB/BOJ 历史决议仅日期精度。
- **边界**：本批只完成 18 域供数，scenario_lab 仍为 **55 full / 13 gap**；上述字段接入 29 域推理（NFP 修正、ADP/NFP 背离仲裁、PPI→PCE 组合、FOMC/纪要措辞、讲话加权、中国社融跨市场）需独立实现与验收后才可转 full。ISM 按用户决定本轮不处理。

**M-B1 第六批（2026-12-05，新增数据统一接入 19-DAL）**：
- **调度接入**：`default_tasks()` 新增 `alfred_nfp_vintage`、`adp_ner`、`china_tsf`、`bls_ppi_component`、`fed_text`（均 24h）；Fed 原文新增 `lookback_days`，避免常驻进程的静态 `start_date` 过期。
- **Silver 放行**：NFP/ADP/社融/PPI 属历史序列、Fed 原文属文本，均整体 bypass Silver（原始 records 落 18 PG）；Treasury 仍走 gate + DalSink。`fed_text` 新增 `TEXT_SUB_CATEGORIES`。
- **指标消歧**：PPI 8 条分项、社融 flow/stock 在同一 timestamp 使用同名指标，20 DalSink 与 19 `backfill_18_records` 统一按 `metrics.key` 加前缀 `{key}.{metric}`，避免 `mm_metrics` 主键互相覆盖；Fed 原文排除出数值回填。
- **Fed 原文入 DAL**：19 新增 `scripts/sync_fed_text_to_dal.py`，从 18 PG records + `bodies.jsonl` 解析正文，按 `body_id` 幂等写入新增 `mm_texts`（source/sub_category/doc_key 主键，7 天增量）；scheduler 每 10 分钟 metrics 回填后同步，FAIL-OPEN。
- **官方日历历史**：新增 `official-calendar-history.service/.timer`（季度），`collect_history --start-year 2015` → `official_release_calendar_history.jsonl` → `backfill_events_history` → `mm_events`；现有周度 current 日历服务不变。
- **验证（云端 2026-12-05）**：`mm_metrics` 新增 `nfp_vintage` 858 行 / `adp_ner` 606 行 / `ppi_component` 6816 行（48 个指标名 = 8 序列×6 指标，前缀生效）；`mm_texts` 217 篇（2015-01-28 至 2026-12-04：statement 101 / minutes 95 / speech 21）；`mm_events` 官方日历 493 行（2015 起）。PBOC 社融在云端出口网络不可达（`www.pbc.gov.cn` Errno 101），本批未入库，需换出口或本地回填；BEA 2026 当前年归档抓取失败、Census 2015–2019 与 BOJ 2015-09 前仍为官方覆盖缺口。
- **边界**：本批只解决“数据统一可经 19 读取”，不改变 29 场景状态；不实现 NFP 修正/ADP 背离/PPI→PCE/措辞量化推理；ISM 仍未采集。

**M-B1 历史回放标定（2026-12-05，首轮，云端生产库只读）**：
- 新增 `scripts/calibrate_macro_gate.py`：历史 ForexFactory surprise → `surprise_z = surprise / stdev(前 12 次)`（≥3 样本，与 `MacroDalContext` 同口径）→ `evaluate_macro(phase=repricing)` → 桶级 +1h/+4h/+24h/+72h 前向收益 → on/close 阈值网格。纪律：入场只用 ≤ 信号时刻报价、出场必须真实存在且落在 `目标期限 + slack` 内，缺价即跳过、不插值不外推。
- 测试 9 项（`tests/test_calibrate_macro_gate.py`）：前向收益无未来数据、σ 只用历史、方向语义、网格覆盖率/正确率、样本不足、CLI 端到端；29 全量回归通过。
- 云端实测（`19/.../dreambuddy_core.db` 只读，属主 luke）：**26 事件（nfp 9 / cpi 8 / ppi 9），可定向 19**，价格桶 5 个（us_index/us_etf/us_stock/crypto_l1l2/precious_metal）。结果 **`status=blocked_insufficient_data`**（每期限 19 < `min_events=20`）。
- 观测（仅参考，**不替换先验**）：72h baseline 方向正确率 63.2% / 同向 +0.52%；strength≥0.75 组 70.0% / +0.82%（n=10）；≥0.85 组 83.3% / +1.27%（n=6）。24h：60.0% / +0.15%、66.7% / +0.44%。1h baseline 仅 42.1%；4h 因报价粒度全缺（n=0）。
- 结论：**M-B1 未通过**——样本不足且 1h/4h 无有效报价，不满足"阈值/窗口替换先验且价值指标达标"。需扩展 FF 历史（>2 年）或积累 live 审计后复跑。`pre_event` 通道本脚本未实现（需历史 FedWatch 7d 基线与 cross_asset 快照），当前仅覆盖 post_event。
- 产物：`runtime/macro_gate_calibration.json`、`runtime/MACRO-GATE-CALIBRATION.md`。

**M-C0 前置：jev shadow 已落地（2026-12-05）**：
- 新增 `event_driven/jev_adjudicator.py`：DeepSeek 可插拔 `llm_fn`，严格 JSON + `evidence_refs` 校验，超时/异常/引用矛盾 → `unavailable`（完全回退基础链路）。
- `EventGateRunner` 新增 `jev_provider`，仅写 `components.jev`；`run.py` 由 `EVENT_GATE_JEV_SHADOW=1` 启用（默认关），**不改变 targets/open_block/state**。
- 测试 9 项（pass/block/abstain/坏 JSON/引用矛盾/超时/无模型/不变量/Fail-open）。A/B 对照（§6.3）待 M-B1 样本扩展后执行。

**M-C0 A/B 首轮（2026-12-05，云端 DeepSeek，真实事件 19 条）**：
- 新增 `scripts/ab_compare_jev.py`：A=基础链路，B=基础+jev；`pass/unavailable` 保持基础方向，`block/abstain` 拦截该次方向；指标含覆盖、方向正确率、误拦、平仓收益代理、弃权率、P95 时延与单侧 bootstrap p。盲测模式（`--blind`）只向模型提供事件类型/阶段/`surprise_z`，不暴露基础方向。
- **审核员模式**（可见基础结论）：19/19 `pass`，B≡A，无任何增量（p=0）。
- **盲测模式**：16 pass + 3 abstain，B 覆盖 84.2%。1h：A 42.1% / +0.024%，B 50.0% / +0.132%（p=0.958）；24h：A 47.4% / -0.325%，B 50.0% / -0.169%（p=0.854）；72h：A 63.2% / +0.519%，B 62.5% / +0.387%（p=0.234）。
- **方向改判 0 次**：jev 的边际价值来自对 3 个噪声事件的弃权，而非方向纠错；且 1h 显著、24h 边缘、72h 反向，跨期限不一致。
- 准入：**未通过**（19 < `min_events=20`，跨期限不一致）。jev 保持 shadow、默认关；需扩展 FF 历史（>2 年）或积累 live 审计样本后复跑。
- 产物：`runtime/jev_ab_comparison.json` / `.md`（审核员）、`runtime/jev_ab_comparison_blind.json` / `JEV-AB-COMPARISON-BLIND.md`（盲测）。

## 8. 风险与反模式
- ✗ 为验证而让 29 新开仓；✗ 用全局开关做平仓测试（必须 position_id 白名单）；
- ✗ 用注入场景的结果冒充真实事件胜率；✗ 事前特征混入 actual；
- ✗ jev 不可用时"放行"而非回退基础链路；✗ 模型对比不达标仍上线；
- ✗ 跳过 B 直接用历史回放调参（会在错误的规则上调出错误的阈值）；
- ✗ 在本地写生产 DB 或直接 rsync 代码上云。

## 9. 待用户确认的决策点
1. **A6**：是否同意废止"event 当天一律看多 ×1.10"与"事件当天仓位 ×1.5"（属既有策略行为变更）；
2. **H4**：实盘平仓测试的名义上限与测试标的（建议 BTC 多 + ETH 空、单笔 ≤200 USDT）；
3. **窗口先验**：CPI/NFP T-24h 开窗、T-4h 硬拦，FOMC 14:00→14:30 低置信；
4. **置信度下限** CONF_FLOOR=0.55；
5. **真实事件 vs 受控注入**：若近期无合适真实事件窗口，是否接受用注入场景完成 A 阶段平仓验证（报告标注）。
