# PLAN — 29 域 P2 采集补齐 + 前端推理看板（v0.1）

> **状态**：执行中（C/A1/A2/A4/B 已落地并验收，A5 待云端部署累积样本后重跑 G-PMI-2）；**日期**：2026-12-05
> **关联**：`SPEC-29-PM多场加权共识-v0.1.md`（P2/W1–W3/G-PMI）、`SPEC-29宏观日历预期门禁-v0.1.md`、`TECHNICAL_DESIGN.md`
> **事实源**：本计划 §0 全部基于代码逆向与实跑产物，非模型印象。
> **决策点（§3）**：4 项均已采用默认值并经用户确认（A 先部署累积再重跑 / B 日历行内嵌 PM 摘要 / C 基本面 dashboard 新增「事件推理」tab / 实盘先保持 shadow，看板仅观测）。

---

## 0. 调研结论（现状与根因）

### 0.1 A 部分 — P2 / W1–W3 / G-PMI-2 为何未生效

**已落地的代码（不用重写）**：
- `event_driven/pm_consensus_index.py`：W0 等权 / W1 线性 / W2 平方根 / W3 封顶，`N_eff`、`disp`、degraded 纯函数。
- `scripts/pm_n6_consensus_index.py`：同命题多场聚合 + 权重方案对照 + G-PMI 门禁评测。
- `scripts/pm_n6_poly_size_snapshot.py`：按 `as_of` 拉 gamma 当前累计 volume/liquidity/openInterest 落快照序列（PIT，禁止回填历史）。
- `event_driven/pm_dal_source.py`：读 19 DAL `pm_market_snapshots` 的 PIT 快照（`available_at ≤ as_of`）。
- 18 域 `data_center/collectors/prediction/polymarket_collector.py`：`normalize_market` 已把 `volume_24h/volume_total/open_interest/liquidity` 写入 `MarketSnapshotRecord` → 19 DAL `pm_market_snapshots`。

**根因（三层叠加）**：

1. **无持续在线采集**：18 域 `data_center/scheduler.py` 的 `default_tasks()`（L394–L1143+）注册了 macro/chain/news/finance 等数十个任务，**但没有任何 `category="prediction"` 的任务**。dispatcher 虽注册了 `PolymarketCollector`/`KalshiCollector`（`dispatcher.py` L215–216），却无调度驱动。当前 19 DAL 的 11,054 条 PM 快照全部来自 `scripts/backfill_prediction_market_history.py` 手动回填，**不是持续累积的时序序列**。

2. **watchlist 不含 CPI/NFP/PPI 阶梯命题市场**：`18/config/sources.yaml` L69–85 的 `prediction.polymarket.watchlist.market_ids` 只有 13 个固定市场（Fed 利率档位 6 个 + BTC 价格 4 个 + 其他 3 个）。`discover_prediction_markets.py` 能按 topics（含 inflation/labor/rates_policy）动态发现，但结果写运行时文件 `runtime/prediction_watchlist.json`，**没有定时刷新 + 没有被 scheduler 消费**（因为 scheduler 没跑 prediction 任务）。

3. **无事件时点强制留痕**：没有"在事件 T−24h / T−1h 强制落一条快照"的机制；完全依赖（不存在的）常规调度频率碰运气。

**后果**：19 DAL 里 CPI/NFP/FOMC 阶梯命题市场**没有事件时点前的 PIT 规模快照** → `pm_dal_source.load_snapshot_fields` 取不到 → `pm_consensus_index` 降级等权 + `size_missing` → W1–W3 与 W0 无差异 → **G-PMI-2（加权 p_mkt 样本外 Brier ≤ 等权基线）不可验证**（SPEC §5.2 结论）。

> 注：29 域 P2b（SPEC §5.3）已用 `pm_n6_daily_collect.sh` 独立跑 gamma 快照落 `29/ml_data/experiments/`，但那是 29 域旁路文件，**没进 19 DAL 主链路**，也没让 18 域持续采集。本计划要把它收编进 18→19 主链路。

### 0.2 B 部分 — 前端经济日历 + PM 现状

- `3.1-FRONTEND/scripts/fundamental_snapshot.py._build_calendar`（L812–900）生成 calendar module：`upcoming_events` 每条仅 `event_id/event_time/type/source/title`，**无 actual/forecast、无 PM 关联**。
- 数据来源：`_fetch("data.dal_query","calendar")` → `dsh_frontend_bridge.call_tool("research","data.dal_query",{command:"calendar"})` → 读 19 DAL `mm_events`。
- PM 数据走**独立链路**：`/api/fundamental/prediction-market/{hotlist,search,detail,history}` → `queryPredictionMarket`（`src/lib/prediction-market`），与 calendar 无关联。
- 前端 `page.tsx` 已有 `calendar` tab（用 `ModuleDetail` 渲染）和 `prediction-market` tab（`PredictionMarketPanel`）。

### 0.3 C 部分 — 29 域推理链路现状

- 推理链已存在且完整：`MacroEventSource.evaluate()`（`macro_event_source.py` L70）→ `evaluate_macro(ctx)`（`rate_expectation_chain.py` L137）→ `MacroView.chain_trace`（逐条步骤字符串，如 `event=cpi phase=pre_event` → `consensus=0.3` → `hike_expectation_rising → risk_asset_short` → `real_rate_confirmed → strength=0.85 confidence=1.00`）。
- `MacroView.to_component()`（L79）输出 `{available, event_type, phase, regime, direction, strength, confidence, open_block, tighten_only, reason, chain_trace}`。
- 已落盘：`event_gate_runner.py` L253 `components.macro = macro_component` 写入 `runtime/event_veto_state.json`（最新状态）与 `runtime/event_gate_audit.jsonl`（历史审计）。活跃事件时含完整推理链。
- **缺口**：前端无任何看板消费这些产物 → 用户无法查看推理是否合理、无法及时修复。

---

## 1. 目标与可判定验收

| 子任务 | 目标 | 验收（可判定） |
|---|---|---|
| **A** | 补齐 18→19 PM 在线采集主链路，让 CPI/NFP/PPI/FOMC 阶梯市场有持续 PIT 规模快照，使 W1–W3 可验证 | ① scheduler 注册 prediction 任务；② watchlist 含阶梯命题市场；③ 19 DAL 出现这些市场的持续快照（非仅 backfill）；④ 重跑 `pm_n6_consensus_index.py` 产出 G-PMI-2 结论 |
| **B** | 前端经济日历每个事件关联展示预测市场信息 | calendar module 的 upcoming event 含 `prediction_market` 字段；前端 calendar tab 渲染 PM 信息；缺失时 FAIL-OPEN |
| **C** | 前端 29 域事件驱动推理链路看板 | 可查看当前活跃事件的 chain_trace/direction/confidence/open_block + 最近审计历史；本地跑通 + 前端真实验收 |

---

## 2. 实施步骤（按依赖与见效排序）

建议顺序：**C（数据已就绪，最快见效，支撑实盘可观测）→ A（前置采集链路）→ B（依赖 A 的 DAL 数据，可先用 29 域快照兜底）**。

### 阶段 C — 29 域推理链路看板（独立，立即见效）

**C1. 确认数据 freshness 与获取路径**
- 确认 `runtime/event_veto_state.json` 是否由实盘 `run.py gate` 定时更新（本地样本是 2026-12-01 旧 inactive 状态，需看云端/实盘）。若 run.py 未在跑，先确认启动方式（launchd/systemd timer）。
- 前端数据桥接：`fundamental_snapshot.py` 是 python 脚本，运行于 `3.1-FRONTEND/scripts/`，同仓可直接相对路径读 `../../29-事件驱动策略系统/runtime/event_veto_state.json` + 取 `event_gate_audit.jsonl` 最近 N 条。生产环境前端与 29 域同机（`/home/luke/dreambuddy`），相对路径成立。**优先用此最简方案**；若后续要解耦，再走 dsh_frontend_bridge 新增 command。

**C2. 后端聚合**：在 `fundamental_snapshot.py` 新增 `_build_event_reasoning`（或新增独立脚本 `event_reasoning_snapshot.py`），输出：
  - `current`：最新 event_veto_state 的 `components.macro`（direction/confidence/open_block/reason/chain_trace/phase/event_type）+ state/targets/open_block 概览；
  - `history`：event_gate_audit.jsonl 最近 20–50 条的 macro component 摘要（ts/event_type/phase/direction/confidence/reason/chain_trace 行数）。
  - 挂到 `modules["event_reasoning"]`，或新增 API 路由 `/api/fundamental/event-reasoning`。

**C3. 前端看板**：基本面 dashboard 新增 `事件推理` tab（或独立页面），渲染：
  - 当前事件卡片：事件类型 / 窗口阶段 / 方向 / 置信度 / open_block 模式 / 理由；
  - 推理链路时间线：chain_trace 逐条（步骤 + 关键字段高亮）；
  - 最近审计历史列表（可展开看某条的完整 chain_trace）。
  - 数据缺失/陈旧时明确标注（不假装正常）。

**C4. 验收**：本地启动前端，触发一个宏观事件窗口（或用 scenario_lab 构造），确认看板展示合理链路；无事件时展示 inactive 状态。

### 阶段 A — P2 采集链路补齐

**A1. scheduler 注册 prediction 在线采集任务**
- 在 `data_center/scheduler.py::default_tasks()` 新增：
  - `prediction/polymarket` 快照采集：interval 建议 **900s（15min）**——满足事件时点留痕密度（T−24h 内至少 ~96 条），又不至于打爆 gamma 限流；quote（价格）可同频率或更高。
  - `prediction/kalshi` 同上。
- 走 dispatcher 已注册的 collector；采集结果经 20 清洗 → 19 backfill 进 `pm_market_snapshots`（prediction 类别已豁免 Silver 清洗，`dispatcher.py` L359）。
- 测试：`test_scheduler.py` 新增 prediction 任务注册断言；不依赖真实网络（mock collector）。

**A2. watchlist 扩展覆盖 CPI/NFP/PPI/FOMC 阶梯命题市场**
- 复用 29 域 `scripts/pm_n6_market_refresh.py` 的"gamma 宏观标签扫描 + 19 DAL `mm_events` 未来日程过滤"逻辑（SPEC §5.3 实测 1976→55→42 命中），把它收编为 18 域的 watchlist 刷新机制。
- 方案：让 `discover_prediction_markets.py` 增加"日历过滤"模式（或新建 `refresh_pm_watchlist.py`），每日定时刷新 `runtime/prediction_watchlist.json`，纳入 CPI/NFP/PPI/FOMC 阶梯命题市场；collector 的 `_watchlist` 合并该文件（已有机制）。
- 同时把核心阶梯市场的 market_id 固化进 `sources.yaml` 作为兜底（防止 discover 失败时完全无采集）。
- 宁缺勿造：无法对齐日历 period 的市场跳过（SPEC §5.3 口径）。

**A3. 事件时点留痕保障**
- 15min 持续采集本身应能在 T−24h/T−1h 附近留下快照（只要市场在 watchlist 且采集器在跑）。
- 额外保险：在 29 域 `pm_n6_daily_collect.sh` 或 18 域加一个"事件临近触发"——读 19 `mm_events` 未来 48h 事件，对关联市场强制拉一次快照落盘（标 `source_kind=event_anchor`）。**评估必要性**：若 15min 持续采集已足够，此项可省略，避免过度设计。

**A4. 验证 DAL 快照序列**
- 确认 `pm_market_snapshots` 去重键（`dedupe_key` 用 `source_ts=updated_at`）不会吞掉序列：只要 gamma `updatedAt` 变化就新增行；若长时间不变则去重（合理，市场无变化）。
- 确认 volume/liquidity/openInterest 字段在快照行中非空（`polymarket_collector.py` L133–149 已写）。
- 本地用 fake repo 单测覆盖（`test_pm_dal_source.py` 已有 6 例，扩展事件时点取数断言）。

**A5. 部署与累积 + 重跑 G-PMI-2**
- 本地代码完成 + 测试通过 → commit → push GitHub → 云端 `git pull` → 重启 18 域调度器 → 确认 prediction 任务开始持续落快照。
- 等未来事件累积（12-09 FOMC、12-10 CPI、后续 NFP 等）：每个事件在 T−24h 前有快照后，即可纳入 W0–W3 对照样本。
- 样本达 G-PMI-1 门槛（`N_eff≥2` 的有效命题 n≥100，或单 entity 足够）后，重跑 `pm_n6_consensus_index.py`，判定 G-PMI-2（加权 p_mkt 样本外 Brier ≤ 最佳单场且 ≤ 等权基线）。
- **未过门禁则保持 shadow**，写负向决策（SPEC §4 硬约束），不接 M1/live。

**A6. 文档同步**：更新 `ENGINEERING_INDEX.md`、`SPEC-29-PM多场加权共识` §5 落地记录、`CHANGELOG.md`。

### 阶段 B — 前端经济日历 + PM 信息

**B1. 后端关联**：在 `fundamental_snapshot.py` 给 calendar module 拉 PM 数据：
- 读 19 DAL `pm_market_snapshots`/`pm_market_catalog`/`pm_proposition_link`（经 `data.dal_query` 新增 command，或直接用 29 域 `pm_dal_source` + `pm_consensus_index` 聚合）。
- 按 `event_type + period` 把日历事件与 PM 命题对齐（复用 29 域命题对齐口径：CPI/NFP 取标题数据月份，FOMC 取会议月）。
- 每个 upcoming event 附加 `prediction_market`：`{p_mkt, N_eff, disp, n_markets, size_source, snapshot_as_of, degraded}`。无关联时 `null`（不阻塞日历）。

**B2. 前端渲染**：calendar tab（`ModuleDetail` 或新增 `CalendarPanel`）在每个事件行展示 PM 摘要（概率/有效市场数/分歧/规模），可展开看明细。数据缺失标 degraded。

**B3. 兜底**：A 的 DAL 数据未就绪前，B 可先用 29 域 `ml_data/experiments/pm_poly_size_snapshot_*.json` + 共识索引产物做展示（标 `source=shadow_local`），A 就绪后切 DAL。

---

## 3. 待用户确认的决策点

1. **A 的验证节奏**：G-PMI-2 重跑依赖未来事件累积快照（12-09 FOMC、12-10 CPI 起），**无法立即出结论**。是否接受"先补齐采集链路并部署，持续累积，样本足够后重跑"？还是希望先有一个离线可跑的验证（用现有 29 域 gamma 快照对历史事件做近似，接受 PIT 局限）？

2. **B 的展示形式**：日历事件行内嵌 PM 摘要 vs 日历 tab 增加独立"预测市场关联"区域？

3. **C 的看板位置**：基本面 dashboard 新增 `事件推理` tab vs 独立顶层页面？

4. **实盘推进节奏**：29 域当前 shadow。C 看板上线后，是"看板确认推理合理即推进 live"，还是"先保持 shadow，看板仅观测，等 A/B 门禁通过再推进"？

---

## 4. 风险与硬约束

- **长期分工**：采集/写库在云端（43.160.201.117，属主 luke，`sudo -u luke`）；本地只写代码与测试；代码走 `本地 → GitHub → 云端 pull`，禁止 rsync 直传。
- **PIT 硬约束**：事件时点规模快照必须 `as_of ≤ 事件时间`，禁止用当前累计回填历史事件权重（SPEC §1.3 / §2.2）。
- **不造数**：PM 数据缺失标 `degraded=size_missing` / `unsupported`，不零填充、不用 previous 冒充。
- **shadow-first**：A 未过 G-PMI 全门禁前，29 域保持 shadow，看板不改执行逻辑。
- **前端 FAIL-OPEN**：B/C 数据缺失/陈旧时明确标注，不阻塞其他模块。

---

## 5. 不做的事（负向边界）

1. 不把 PM 特征重新塞进 M1 24h/4h 收益矩阵（已 4 轮证伪，见 N4 SPEC）。
2. 不在本计划内做严格 CAR 估计器（用现有 forward return 代理）。
3. 不因为看板上线就把 29 域切 live（须门禁通过）。
4. 不新建独立 PM 采集服务——收编进 18 域现有 scheduler 主链路。

---

## 6. 落地进度（执行记录，2026-12-05）

| 阶段 | 状态 | 落地内容与验收证据 |
|---|---|---|
| **C** | ✅ 完成（浏览器验收 5/5 PASS） | `fundamental_snapshot.py` 新增 `_build_event_reasoning`（读 29 runtime `event_veto_state.json` + `event_gate_audit.jsonl` 尾 30 条，挂 `modules["event-reasoning"]`）；API 路由 `/api/fundamental/event-reasoning`；新增 `EventReasoningPanel.tsx` + dashboard「事件推理」tab；`scripts/gen_event_reasoning_sample.py` 生成活跃样本（CPI 事前→short，5 步 chain_trace），真实文件无活跃事件时回退 sample 预览并标 `sample_dev`。验收：卡片显示 short/strength 0.85/conf 1.00/open_block none，5 步链路含 `hike_expectation_rising → risk_asset_short`，审计历史 6 条可展开。 |
| **A1** | ✅ 完成（测试 6/6 PASS） | `18/data_center/scheduler.py::default_tasks()` 在 disabled 过滤前注册 `polymarket_snapshot` / `kalshi_snapshot`（`category="prediction"`，interval 900s=15min）。`test_scheduler.py` 断言 cats 含 prediction + 两任务存在。`DC_DISABLED_SOURCES=polymarket,kalshi` 可关闭。 |
| **A2** | ✅ 完成（测试 12/12 PASS） | `29/scripts/pm_n6_market_refresh.py` 新增 `write_watchlist` + `--watchlist-out`（默认 `18/runtime/prediction_watchlist.json`）：把过滤后的阶梯命题市场 `venue:market_id` 合并进 watchlist（去重保序、保留其他 venue），随 29 已有日刷 `pm_n6_daily_collect.sh` 自动刷新，18 collector 的 `_watchlist()` 自动合并该运行时文件。修复了 `meta` 未定义即赋值的 NameError（移到 meta 定义之后）。 |
| **A3** | ⏭️ 评估省略 | 15min 持续采集已满足事件时点留痕密度（T−24h 内 ~96 条）；DAL 去重键含 `source_ts`（gamma updatedAt），序列不会被吞（见 A4）。不再加事件临近强制触发，避免过度设计。 |
| **A4** | ✅ 完成 | `schema_init.py` 确认 `pm_market_snapshots` PK=`(dedupe_key, payload_hash)` 且 dedupe_key 含 `source_ts` → 快照序列不被去重吞掉；`polymarket_collector.normalize_market` 已写 volume/liquidity/OI 字段。本地 DAL 无 pm_* 表（仅云端生产库），字段从代码确认。 |
| **B** | ✅ 完成（浏览器验收 5/5 PASS） | 后端：`fundamental_snapshot.py` 新增 `_load_pm_market_index`（读 `29/ml_data/experiments/pm_markets_active_filtered_local.json` 建 `event_id→[market]`）+ `_load_latest_pm_views`（复用 29 `pm_dal_source` 经 19 DAL `MarketViewQuery` 取最新概率 mid + 规模，`pm_tables_available` 守卫 FAIL-OPEN）；`_build_calendar` 给每个 upcoming event 挂 `prediction_market` 块 + 模块级 `prediction_market_summary`。前端：新增 `CalendarPanel.tsx`（核心指标 + PM 摘要横幅 + 事件行「N 个预测市场」芯片 + 可展开市场明细表），dashboard「经济日历」tab 改用该面板。验收（本地 shadow）：42 市场覆盖 4 个即将到来事件（FOMC 5 / CPI 27 / NFP 5），event_id 对齐正确，命题解析正确（fed_rate cut 50bps / cpi below 0.1 core_mom / nfp between 25k–50k），标 `shadow_local` + degraded（本地无 pm_* 表，云端 A5 部署后自动填充在线概率/规模）。 |
| **A5** | ⏳ 待云端（依赖部署 + 时间） | 本地代码 + 测试就绪 → 需 commit/push → 云端 `git pull` → 重启 18 调度器 → 确认 prediction 任务持续落快照 → 等 12-09 FOMC / 12-10 CPI / 后续 NFP 累积 T−24h 前快照 → 样本达 G-PMI-1 门槛后重跑 `pm_n6_consensus_index.py` 判定 G-PMI-2。**未过门禁保持 shadow**，写负向决策，不接 M1/live。 |
| **A6** | 🔄 进行中 | 本文档 + CHANGELOG + ENGINEERING_INDEX 同步。 |

### 改动文件清单（待 commit）

- `3.1-FRONTEND/scripts/fundamental_snapshot.py`（+`_build_event_reasoning` / `_build_calendar` PM 关联 / 三个辅助函数）
- `3.1-FRONTEND/src/app/api/fundamental/[...path]/route.ts`（event-reasoning 分支）
- `3.1-FRONTEND/src/components/features/fundamental/EventReasoningPanel.tsx`（新）
- `3.1-FRONTEND/src/components/features/fundamental/CalendarPanel.tsx`（新）
- `3.1-FRONTEND/src/app/dashboard/fundamental/page.tsx`（新增两个 tab 渲染分支）
- `18-数据获取中心/data_center/scheduler.py`（prediction 任务注册）
- `18-数据获取中心/tests/test_scheduler.py`（断言更新）
- `29-事件驱动策略系统/scripts/pm_n6_market_refresh.py`（write_watchlist）
- `29-事件驱动策略系统/scripts/gen_event_reasoning_sample.py`（新）
- `29-事件驱动策略系统/runtime/event_veto_state.sample.json`（生成的开发样本，是否提交待定）
- `29-事件驱动策略系统/tests/test_pm_n6_market_refresh.py`（新增 watchlist 测试）
- `29-事件驱动策略系统/docs/PLAN-29-P2采集补齐与前端推理看板-v0.1.md`（本文档）
