# 事件驱动策略系统 — 变更日志

> **版本**：v2.1.50 | **更新日期**：2026-12-23

## [2.1.50] - 2026-12-23

### M1 影子预测前端只读展示 + 准入增补分块稳定性

- **前端（只读）**：`fundamental_snapshot._build_event_reasoning` 白名单透传 `components.m1` 为 `current.m1`；`EventReasoningPanel.tsx` 增「M1 影子预测 · 24h」卡片，固定标注影子/未准入/仅供参考，不提供任何交易入口。准入与交易链路未改动。
- **准入口径（2026-12-23 增补）**：`veto_shadow.block_stability` 把评估窗口按时间等分成 6 块，`_veto_gate` 新增检查 `model_block_consecutive_blocks_ge_2`——要求**尾部连续 2 块**各自满足 `n≥30`、`hit≥0.55`、`false≤0.45`（初版为 3 块，同用户要求下调为 2 块）；缺字段或不达标一律关闸（fail-closed）。动因：raw 标签口径下 valid hit 0.5756 四门全过、test 仅 0.3970（DIAGNOSIS §15）。
- **实验结论（负向，均不入准入）**：条件组合提覆盖使精确率单调下降（cov 6.5%/29.5%/76.8% → hit 0.5371/0.4902/0.4713）；训练标签保持 `excess`，不改 `raw`。
- `live_allowed` 恒 false，`shadow_allowed` 仍为 false。

## [2.1.49] - 2026-12-05

### G-12/G-15/ADV 收尾（影子平仓标定链路 + 面板 + 单轮 ADV 上限）

用户确认口径：①close_on 标定优先扩 FF 历史（云端数据任务）；②ADV 单轮上限用 20 日均量、5% ADV；③G-15 先展示 shadow 并明确标“影子”；④允许用“影子平仓 + 事后价格回填的反事实收益”作标定输入（`source=shadow` 仅供参考，`source=live` 才可替换先验/准入）；⑤G-14 A 股数据不采集，标 DROPPED。

- **G-12（标定输入）**：22 `event_veto_close` 的 shadow/close 留痕补 `event_time`/`elapsed_h`；新增 `scripts/backfill_close_pnl.py`（读 `event_gate_closes.jsonl` + `event_gate_close_shadow.jsonl`，按 54 K 线 PIT 回填 `px_1h/4h/24h` 与 `would_be_pnl`，缺价跳过、不插值）；`calibrate_half_life.py` 增 `--source` 与输出 `source/admission_eligible`（shadow 参考、live 准入）。
- **G-15（前端面板）**：`fundamental_snapshot._build_event_reasoning` 增 `shadow_closes`；`EventReasoningPanel.tsx` 增“影子平仓”区块，明确标注影子。
- **ADV（执行限流）**：22 执行器注入 ADV provider（54 20 日均量×价格），单轮名义 `min(30% 总敞口, 5% ADV)` + hard_cap，FAIL-OPEN；补单测。
- **close_on**：仅准备云端扩 FF 历史任务入口/文档，不在本地写生产库。
- G-14 标 `DROPPED`。

## [2.1.48] - 2026-12-05

### PM 冲突否决接入事件门禁（P0/P1/P2 落地，shadow 就绪）

`docs/SPEC-29-PM接入事件风控-v0.1.md` 评审通过后 TDD 落地：PM 多场加权共识 `p_mkt` 与系统方向冲突时否决，只收紧/禁开、不放开、不接 M1；失败成本是机会成本而非本金。

- 新增 `event_driven/pm_overlay.py`（`pm_conflict` + `overlay_hint`：方向映射预注册、阈值 0.05/0.10、FAIL-OPEN）与 `event_driven/pm_overlay_runtime.py`（运行时 provider 工厂 + enforce 硬门禁 + 默认 DAL fetcher，本地无 pm_* 表自动 fail-open）。
- `event_gate_runner.py` 新增可选 `pm_overlay_provider`（与 m1/jev 同构）：始终写 `components.pm_overlay` 审计，仅 enforce 才改 `open_block`（none→both，不解除已有封锁）或 `execution_hint.tighten_only`。
- `run.py` 接 `PM_OVERLAY_MODE`（默认 off）+ `PM_OVERLAY_ALLOW_ENFORCE`（默认 0；G-PMV 门禁未过，enforce 挡回 shadow）。
- 本地验收：off 模式 state 决策字段字节不变；shadow 模式留痕不改决策；29 域全量回归零回归。真实 shadow 样本待云端部署（本地无 pm_* DAL 表）。评审见 `docs/REVIEW-SPEC-29-PM接入事件风控-v0.1.md`。

## [2.1.47] - 2026-12-05

### P2 采集补齐 + 前端推理看板（C/A1/A2/A4/B 落地，A5 待云端）

根因：W1–W3 / G-PMI-2 未生效是三层叠加——18 域 scheduler 未注册 prediction 在线采集任务、watchlist 不含 CPI/NFP/FOMC 阶梯命题市场、无事件时点留痕；同时前端无看板消费 29 域推理链与日历↔PM 关联。详见 `docs/PLAN-29-P2采集补齐与前端推理看板-v0.1.md` §0/§6。

- **阶段 C（29 域推理链路看板）**：`fundamental_snapshot.py` 新增 `_build_event_reasoning`（读 `runtime/event_veto_state.json` + `event_gate_audit.jsonl` 尾 30 条 → `modules["event-reasoning"]`，含完整 chain_trace）；新增 API `/api/fundamental/event-reasoning`、`EventReasoningPanel.tsx`、dashboard「事件推理」tab；`scripts/gen_event_reasoning_sample.py` 生成活跃样本（CPI 事前→short，5 步链路），真实文件无活跃事件时回退预览并标 `sample_dev`。浏览器验收 5/5 PASS。
- **阶段 A1（scheduler 注册在线采集）**：`18/data_center/scheduler.py::default_tasks()` 注册 `polymarket_snapshot` / `kalshi_snapshot`（`category=prediction`，15min），`DC_DISABLED_SOURCES` 可关。测试 6/6 PASS。
- **阶段 A2（watchlist 扩展）**：`scripts/pm_n6_market_refresh.py` 新增 `write_watchlist` + `--watchlist-out`（默认写 `18/runtime/prediction_watchlist.json`），随已有日刷 `pm_n6_daily_collect.sh` 自动刷新 CPI/NFP/FOMC 阶梯命题市场，18 collector 自动合并。修复 meta 未定义即赋值的 NameError。测试 12/12 PASS。
- **阶段 A3（事件时点留痕）**：评估省略——15min 采集密度已足够，且 DAL 去重键含 `source_ts` 不吞序列（A4），避免过度设计。
- **阶段 A4（DAL 快照序列验证）**：确认 `pm_market_snapshots` PK 含 `source_ts`、collector 已写 volume/liquidity/OI；本地 DAL 无 pm_* 表（仅云端），字段从代码确认。
- **阶段 B（前端经济日历 + PM 信息）**：后端新增 `_load_pm_market_index` / `_load_latest_pm_views`，`_build_calendar` 给每个 upcoming event 挂 `prediction_market`（市场列表 + 命题 + 最新概率/规模，DAL 不可用时 `shadow_local`+degraded）+ 模块级 `prediction_market_summary`；新增 `CalendarPanel.tsx`，「经济日历」tab 改用该面板（事件行「N 个预测市场」芯片 + 可展开市场明细表）。本地验收：42 市场覆盖 4 个即将到来事件（FOMC 5 / CPI 27 / NFP 5），event_id 与命题对齐正确，浏览器验收 5/5 PASS。
- **A5 待云端**：commit/push → 云端 pull → 重启 18 调度器 → 累积 12-09 FOMC / 12-10 CPI / 后续 NFP 的 T−24h 前快照 → 达 G-PMI-1 门槛后重跑 `pm_n6_consensus_index.py` 判 G-PMI-2；未过门禁保持 shadow，不接 M1/live。
- 29 域全程保持 shadow；看板不改执行逻辑；前端 FAIL-OPEN。

## [2.1.46] - 2026-12-05

### M-B1 历史回放标定（首轮，未通过）
- 新增 `scripts/calibrate_macro_gate.py`：历史 FF surprise → `surprise_z`（σ=前 12 次，≥3 样本）→ `evaluate_macro(repricing)` → +1h/+4h/+24h/+72h 前向收益 → on/close 网格；入场只用信号时刻及之前报价、出场必须真实存在，缺价跳过不插值。
- 测试 9 项；29 全量回归通过。
- 云端生产库只读实测：26 事件（nfp 9/cpi 8/ppi 9）、可定向 19，`status=blocked_insufficient_data`（19 < min_events 20）。72h 组 strength≥0.75 正确率 70.0%（n=10）、≥0.85 为 83.3%（n=6），仅作参考；**不替换线上阈值**。
- 结论：M-B1 未通过（样本不足、1h/4h 缺报价）；需扩展 FF 历史或积累 live 审计后复跑。
- 产物：`runtime/macro_gate_calibration.json`、`runtime/MACRO-GATE-CALIBRATION.md`。
- **jev 裁决 AI 审核员（Phase C shadow）**：新增 `event_driven/jev_adjudicator.py`（DeepSeek 可插拔、严格 JSON + `evidence_refs` 校验、超时/异常回退 `unavailable`）；`EventGateRunner` 新增 `jev_provider`，仅写 `components.jev`；`run.py` 由 `EVENT_GATE_JEV_SHADOW=1` 启用（默认关，不影响 targets/open_block/state）。测试 9 项。
- **jev A/B 首轮（§6.3，云端 19 事件）**：新增 `scripts/ab_compare_jev.py`（含 `--blind` 盲测）。审核员模式 19/19 pass，B≡A 无增量；盲测 16 pass/3 abstain，1h 正确率 50.0% vs 42.1%（p=0.958），但 72h 反向、样本 19<20 → **准入未通过**，保持 shadow。产物 `runtime/jev_ab_comparison*.json/md`。

## [2.1.45] - 2026-12-05

### 宏观事件链路打通：扩源 + 五类日历闭合（M-B0 续）
- **数据扩源（M-B0）**：FRED 纯配置 +11 系列云端回填 23389 行（零售 `RSAFS/RSXFS`、GDP `GDPC1/PCEC/GPDI/GCE/NETEXP/GDPNOW`、ECB `ECBDFR/ECBMLFR`、BOJ `IRSTCI01JPM156N`）；新建 `treasury_auction_collector`（TA_WS）回填 7995 场拍卖 → 12861 指标行。8 场景 gap→full（scenario_lab 55 full / 13 gap）。
- **调度增量缺陷修复**：treasury 增量被 Silver 门禁整批拦截，根因三叠加（stable_id 同日碰撞 / freshness 事件日戳 / TS 模式 resample 捏造），修复为 `stable_id` 附 key + `EVENT_DATE_SUB_CATEGORIES` freshness 豁免 + `skip_cleaners` 异构 macro 跳清洗；110 行保值、极值零 clip。
- **真实链路打通（M-B0 续）**：`macro_calendar_source._TYPE_ALIASES` 补 boj/ecb/auction；`rate_expectation_chain` 新增 `FIELD_DRIVEN_POST_EVENTS` 事后字段驱动前置通道（真实日历无 consensus/actual 也可达，事前不消费利率变化，未命中 FAIL-OPEN）；`_post_event` 原 boj/ecb 分支上移去重。
- **日历供给闭合**：19 `derive_auction_events` 从 mm_metrics 派生 4287 条拍卖日历（同日合并、幂等），sync 窗口 DELETE 豁免 `treasury/official_calendar`；18 `official_release_calendar` 抓 Census/BEA/BOJ/ECB 69 行（`official-calendar.timer` 周频，首触发幂等）。mm_events 548 → 4904。
- **云端验证**：auction 真实注入 → short 0.8 / liquidity_channel；upcoming 45d 含 ecb 12-17/boj 12-18/gdp 12-23/retail 01-15；LIVE evaluate nfp 主导 + auction 降级留痕。三域全量零回归（29: 1402 / 19: 207 / 18: 755）。
- **文档**：TECHNICAL_DESIGN 升 v2.4（新增 §4.7 宏观链路、§11 三行、§12 Phase C）；SPEC-29 §7.1 记录 M-B0 与日历闭合批（M-B0 续）。

## [2.1.44] - 2026-12-02

### 事件源收口：29 接管为唯一事件权威，11EA 退役
- 新增 `event_driven/event_signal_publisher.py`：每轮 `run.py gate` 落盘 VetoState 后，投影为逐标的 `event_signal.v1`（`build_signals_from_veto_state` / `publish_event_signal_state`），原子写 `runtime/event_signal_state.json` 供 42 优先消费；缺失矩阵先验置 0、tier 缺失按层保守兜底、发布失败 FAIL-OPEN 不阻断门禁。
- 事件源切换采用「共享开关 + 达标自动切」：29 presence ≥ 80% 才允许切换，默认仍 legacy；29 缺席时接受 0.0975 份额闲置，不回流其他源；42 停发 11EA 与 50 换表为原子切换。
- 11-event-arbitrage 退役，29 为唯一事件权威；跨域规格见 `1-ARCHITECTURE/v2/SPEC-20261202-事件源收口-11事件套利退役与29接管-v0.2.md`（正文 v0.3，已落地并部署，commit `8e401f3913`）。
- 新增 `tests/test_event_signal_publisher.py`；`run.py` gate 路径接入发布调用（L182）。

## [2.1.43] - 2026-12-02

### 提交与云端同步
- 本地提交 `2f83e2040a`（29/42/50 共 40 文件，+5,911/-92）。
- 云端 `/home/luke/dreambuddy` 已同步至 `534fce12c`，包含本提交。
- `dreambuddy-nn-live-chain.service` 当前 inactive；29 shadow、50 审计轨，本次无实盘服务需重启。
- 下一步：新 `POLICY_VERSION` 重跑 G0/G1；G2 需过滤后独立事件 ≥500。
- G0/G1 已复跑通过：`checked=1913`、`entry<=t0=0`、`label_mismatch=0`；过滤后唯一事件 595（≥500），rejected pool 1,160，可进入 G2。

## [2.1.42] - 2026-12-02

### tier4 确认阈值单独校准
- 网格搜索 96 组 + 2026 五季度 walk-forward：单纯收紧阈值不稳定，`min_confirmations=2` 旧窗口 +3.9pp、2026 窗口 -6.4pp，不采用。
- 采用宏观专属确认对：`required_indicators=("rate_sensitive_move","volume_spike")`，阈值 `vol≥1.10 / momentum≥0.002 / dispersion≥0.006`；修复 `vol_expansion` 默认值误判。
- 2026：tier4 入选 798/3,543（22.5%），命中 50.75%/+0.129% vs 被拒 49.18%/-0.015%；旧窗口 55.11%/+0.066% vs 54.31%/+0.077%。
- 2026 四季度中 3 个季度入选组不劣于被拒组；2025Q4 仅 29 条，反向。
- `POLICY_VERSION` 变更，需重跑 G2/G3；29 仍 shadow。

## [2.1.41] - 2026-12-02

### 归属修正 + 来源字段补齐 + tier4 细分
- 修正归属：`suggested_position_multiplier` 由 29 生成（≥0.6→1.0、0.4-0.6→0.25、<0.4→0），42/50 只决定是否采纳。
- `dedup_events` 从标题派生 actor（白宫/美联储/证监会/财政部/央行/OPEC 等），默认 `source_count=1`，显式多源短语置 2，credibility 仅由 actor 计算。
- 2026 窗口：actor 覆盖 0%→61.9%；tier5 入选 27→386（1.95%→27.8%）；tier5 入选均值 +0.129% vs 被拒 +0.039%；整体入选命中 49.61% vs 被拒 51.38%，tier4 仍需校准。
- tier4 内部细分权重：央行 0.95、CPI/NFP 0.93、一般宏观 0.88、金融稳定 0.90、财政/大宗/主权 0.85、市场结构 0.80、选举 0.75；新增 `EventScope.profile`。
- 极性复评：单位敞口收益 0.000369→0.000415（+12.5%）；aligned 0.001124、opposed 0.000611、neutral≈0。
- 新增测试：actor/source_count 派生、tier4 权重、position multiplier；29 全量测试与 lint 通过。

## [2.1.40] - 2026-12-02

### 技术确认改为软权重（quality_weight）
- `technical_confirm.confirm_event` 新增 `quality_weight`（0..1）及 `impact_score/direction_score/timing_score/entry_return/entry_lag_h`；二值 `confirmed` 保留审计，不再作为 live 硬 veto。
- `event_signal.payload.technical_weight` 透传；50 `gate_event_signal` 校验 0..1 并暴露 `technical_weight`。
- 实验新增加权指标与 `by_weight` 分桶：`weight≥0.6` 组旧窗口命中 66.1%/均值 +0.578%，2026 窗口 58.8%/+0.367%；`0.2-0.6` 组两窗口均为负。
- 建议：`weight<0.6` 不参与或大幅降权，`≥0.6` 才正常仓位；待 50 权重门禁评审后启用。
- 新增/更新测试：29 +6，50 +1；ruff/black 通过。

## [2.1.39] - 2026-12-02

### 2026 窗口分层稳健性复评（结果反转）
- 事件分类：入选率 69.23%；入选命中 49.48% / +0.0158%，被拒 51.26% / +0.0844% → 被拒组更好；主因 `missing_source_credibility` 误杀 1,361 条 tier5。
- 技术确认：全部命中 49.92% / 净 -0.3219；确认组 45.23% / -0.3398（-4.69pp），仅 1/4 窗提升，G1/G2 不通过。
- 与旧窗口（分类 54.35% vs 44.99%；技术确认 +2.67pp、4/4 窗）结论相反 → 两层均不具跨窗口稳健性。
- 动作：补齐 `actor/credibility/source_count`、重校准 tier4/tier5 与技术确认阈值前，29 保持 shadow、50 保持审计轨。

## [2.1.38] - 2026-12-02

### 情绪回填完成 + 2026 窗口官方复评
- 全量情绪回填完成：55,999 条归档标题，产出 `ml_data/newsflash_refresh_365d.sentiment.jsonl`。
- 重建 2026 窗口样本：`event_samples_365d_ev_micro_xasset_2026.jsonl` 5,161 行 / 1,304 事件，`event_polarity` 覆盖 100%。
- 修复评估口径：bias=0（无有效信号）时回退 baseline 方向，不再按中性计为 miss。
- 复评结果：方向命中 50.03%→50.03%（Δ=0，29 不反向）；单位敞口收益 0.000369→0.000435（+17.9%）。
- 分组：aligned 单位收益 0.001155（3.1x）、opposed 0.000616、neutral 0.000017；`|bias|≥0.5` 命中 50.64%、单位 0.000896。
- 结论：极性层提供**仓位权重价值**、不提供方向翻转价值；继续 shadow + 审计轨，待 42/50 权重门禁评审。
- 旧 xasset 窗口（2024-11→2025-11）单位收益为负，效果随市场阶段变化，需滚动复评。

## [2.1.37] - 2026-12-02

### 落地后 interim 评估（极性层 vs 基准）
- 样本：xasset 7,066 行 / 1,244 唯一事件，离线 FinBERT 回填情绪后计算 `event_polarity`。
- 覆盖率 100%；一致性 aligned 17.7% / opposed 22.5% / neutral 59.7%。
- 方向命中 53.89% → 53.74%（-0.16pp）；单位敞口收益 0.000444 → 0.000394（-11.3%）。
- opposed 组基准 PnL 仍为正（0.000536），收缩后 0.000073，说明该样本文本极性未识别坏交易。
- 误翻转率 0、矛盾解决率 100%（构造约束）。
- 结论：当前极性层未跑赢基准，保持 29 shadow + 50 审计轨；待 2026 新窗口样本重建后复评，并校准情绪模型/阈值。
- `timing_ok` 因旧样本无 `entry_ts` 暂未评估，新样本重建后补评。

## [2.1.36] - 2026-12-02

### 三缺口补齐：timing_ok / by_bucket / 50 门禁
- `technical_confirm.timing_ok` 实现：入场滞后 ≤2h 且事件方向前 3h 未走 ≥3%，否则拒绝时效；`confirmed` 旧语义不变。新增 `MAX_ENTRY_LAG_H/EXHAUSTION_LOOKBACK_H/EXHAUSTION_MOVE`。
- `event_consistency.aggregate_polarity_by_bucket`：按 confidence 加权汇总桶级极性，写入 `build_samples` coverage `polarity_by_bucket`。
- 50 `adapters/bus_reader.gate_event_signal`：校验 `event_signal.v1` schema/过期/bias 范围/tier/consistency/方向一致/不自动反向；29-event 在 50 固定 `decision_role=audit`、`affects_decision=False`；`load_evidences` 支持注入 `now`。
- 测试：29 +6（timing 4 + 聚合 2）、50 +7；全量 29/42/50 相关测试通过，ruff/black 通过。
- 文档同步：SPEC §2.7、TECHNICAL_DESIGN §7.7.1、API_SPEC、ENGINEERING_INDEX、PLAN P4。

## [2.1.35] - 2026-12-02

### 文档落地检查与同步
- SPEC v0.4 §2.7 状态由“规划”改为“代码 P0-P3 已落地；数据侧回填中”；补 `timing_ok` 恒 True、`by_bucket` 未实现说明。
- SPEC 39→29 契约按实际字段校正为 `record_id/timestamp/event_type/tickers_hit/policy_sentiment/verify_status/price_move_4h/weight`。
- API_SPEC 升 v2.2：canonical 13→20；新增 `event_prefilter` / `event_consistency` / `event_signal` / `newsflash_weights` 接口。
- TECHNICAL_DESIGN：`technical_confirm` 三层字段标注实现状态；赛道层状态由“未落地”改为“P0 本地落地/shadow”；§7.7.1 实现状态补数据侧与未实现项。
- README 13→20 canonical；ENGINEERING_INDEX 升 v2.2，补 5 个模块、2 个脚本、4 个测试文件。
- PLAN 状态改为“P0-P3 代码已落地；P1 数据侧回填中”。

## [2.1.34] - 2026-12-02

### P3 落地：29 event_signal + 42 适配 + 增强评估
- 新增 `event_driven/event_signal.py`：`event_signal.v1` 标准化方向信号，含 `direction_bias` 及分量、两个 consistency、`valid_until`、`half_life_h`、`policy_version`；冲突只收缩、不反向；事件类型为空/`unclassified` 不发布。
- 事件族半衰期：地缘/贸易/选举 72h、宏观 24h、财报/资本/产品 120h、监管 336h、默认 24h；`write_event_signal_state` 原子写 `runtime/event_signal_state.json`。
- `42/adapters/event_driven_adapter.py`：优先消费 `event_signal_state.json`（注入 `mode/shadow`、校验方向与过期），缺失/陈旧/空回退 `event_veto_state.json`；新增 `--signal-state`，旧链路不变。
- 新增 `scripts/experiments/exp_29_direction_bias_gain.py`：baseline=`sign(matrix_score)` vs adjusted=`sign(direction_bias)`，输出命中率、增量收益、误翻转率、矛盾解决率，按 tier/consistency/event_type 分组。
- 测试：29 `test_event_signal.py` 8 条；42 `test_event_signal_adapter.py` 6 条；全量 29 测试与 42 相关测试通过，ruff/black 通过。
- 当前 365d xasset 样本尚未重建，`event_polarity` 覆盖为 0，评估显示方向增强暂无增量（命中 0.5389→0.5374、误翻转 0）；需 P1 样本重建后复评。
- 29 仍 shadow，无生产开关变更。

## [2.1.33] - 2026-12-02

### P2 落地：事件类型扩至 20 类 + macro_data 拆分
- `event_asset_matrix.CANONICAL_EVENT_TYPES` 新增 `commodity_supply`、`sovereign_credit`、`election_politics`、`market_structure`、`fund_flow`（15→20）。
- 新增旧标签/点分标签归一化：`opec`/`eia`、`sovereign`/`credit_rating`、`election`、`index_rebalance`、`etf_flow`、`commodity.supply`、`macro.sovereign`、`market.structure`、`flow.etf` 等。
- `macro_data` 保留 `cpi_*`/`nfp_*`，新增 `growth_*` 与 `activity_*` 子类及 12 桶方向行。
- 5 个新类型补矩阵行：`commodity_supply`/`sovereign_credit`/`election_politics`/`market_structure`/`fund_flow`，每行覆盖 12 桶。
- `event_scope_tier` 新增映射：商品供给全局/局部、主权信用一般/系统性、全国/地方选举、市场结构/全市场中断、资金流 tier2。
- 测试：矩阵 canonical 完整性、新类型映射/子类推断/方向、作用域分层；全量 `pytest tests` 通过，ruff/black 通过。
- 29 仍 shadow，无生产开关变更。

## [2.1.32] - 2026-12-02

### P1 落地：极性写入样本/prefilter + 39 数据契约
- `abc_sample_builder`：新增 `_polarity_fields`，从 `sentiment` / `od_policy_sentiment_0_1` / `score` 构造 `event_polarity`，并写入 `type_polarity_consistency`、`polarity_market_consistency`、`market_direction`（`entry_ts` 起算，中性带 0.005）。
- `shadow_replay.adapt_archive_row`：透传 `record_id`，优先读取 `sentiment` mapping，否则由 `od_policy_sentiment_0_1` 构造标准情绪字典。
- 新增 `event_driven/newsflash_weights.py`：`load_newsflash_weights` / `attach_newsflash_weights`，按 `record_id` 附加 `newsflash_weight`/`verify_status`/`newsflash_policy_sentiment`，缺失 FAIL-OPEN。
- `scripts/build_event_samples.py`：新增 `--with-newsflash-weights`、`--newsflash-weights`。
- `event_prefilter`：`PrefilterDecision` 增加极性字段；新增 `attach_polarity(...)`；`prefilter_row` 自动读取样本行 `event_polarity` 与已算好的 `type_polarity_consistency`。
- 测试：新增 `test_newsflash_weights.py`（3 条）、`test_event_prefilter.py` 极性附加（5 条）、`test_abc_sample_builder.py` 极性字段（2 条）；6 个相关测试文件共 115 条全绿；ruff/black 通过。
- 29 仍 shadow，无生产开关变更。

## [2.1.31] - 2026-12-02

### P0 落地：事件极性/一致性核心模块
- 新增 `event_driven/event_consistency.py`：`EventPolarity`（0..1）、`normalize_score`、`type_polarity_consistency`、`polarity_market_consistency`、`consistency_action`（29 执行 / 42-50 增强分开）、`compute_direction_bias`（冲突只收缩、不反向）。
- `technical_confirm.confirm_event` 新增 `market_direction`/`impact_confirmed`/`direction_confirmed`/`timing_ok`；`confirmed` 保持旧语义。
- 新增 `tests/test_event_consistency.py` 8 条 + `test_technical_confirm.py` 3 条；20 条相关测试全绿。
- 新增 `docs/PLAN-29事件极性一致性与42-50增强落地-v0.1.md`；P1-P3 待执行。
- 29 仍 shadow，无生产开关变更。

## [2.1.30] - 2026-12-02

### 评审 P0/P1/P2 修复 + 42/50 下游契约
- P0-1：`TECHNICAL_DESIGN §7.7.1` 增加“实现状态”，明确 5 个新类型/极性/一致性/42-50 契约为 v0.5 规划，未落地不得按已实现使用。
- P0-2：`consistency_action` 按消费方拆开：29 执行（`allow_new_veto`/`skip_new_veto`/`no_new_position`）与 42/50 增强（`direction_bias`）；tier4/5 冲突不得简单放行。
- P0-3：定义 39→29 接口契约（JSONL/DB、UTC、`entry_ts`、按桶情绪），明确不得直接 import 39 脚本；39 的发布前 bar/本地时区/全局情绪不得带入 29。
- P1：一致性拆 `type_polarity_consistency` 与 `polarity_market_consistency`；`event_polarity.score` 统一 0..1；要求 `confirm_event` 输出 `market_direction`/`impact_confirmed`/`direction_confirmed`/`timing_ok`；补 `persistence`/`impact_beta` 定义；新增 `fund_flow` 为第 5 个新 canonical；补新类型消歧表。
- 42/50：29 通过 42 信号总线输出标准化 `event_signal`（`direction_bias` + 分量 + `valid_until`），50 仅作外部证据，冲突不自动反向；评估在 42/50 回测做。
- P2：清理 29 活跃文档/代码中的“11 桶”残留；`event_evidence_pack` 补 `cn_equity` 代表标的与基准。

## [2.1.29] - 2026-12-02

### 传统金融校验：事件类型、范围、权重 + 事件内在极性与一致性
- `TECHNICAL_DESIGN §7.7.1` 新增传统金融分类校验：保留 15 类，新增 `commodity_supply`/`sovereign_credit`/`election_politics`/`market_structure`；其余用 `event_family`/`event_subtype`；`macro_data` 拆通胀/就业/增长/活动。
- 影响范围改以 29 的 12 个敞口桶为分析单位；当前样本覆盖 8/12，未覆盖 `apac_index`/`cn_equity`/`rates_credit`/`us_etf`；40 仅作为 `bucket_of` 的上游分类依赖。
- 权重明确为序数先验：`impact ≈ scope_prior × surprise × credibility × persistence`，用异常收益/成交量按类型×桶校准。
- 新增事件内在极性 `event_polarity` 与 `consistency_state` 五态；一致性作为样本权重/门禁 moderator，不做 hard filter、不作为预测特征。
- `SPEC v0.4 §2.7` 同步事件极性与一致性校验规划。
- 清理 29 内“40 域”措辞：改为“上游标的分类/29 的 12 个敞口桶”（`event_asset_matrix`、`close_intent`、`veto_reader`、`API_SPEC`）。

## [2.1.28] - 2026-12-02

### 技术文档补门禁语义：事件价值过滤 vs 影响/方向/时效确认
- `TECHNICAL_DESIGN §7.7` 新增四层门禁定义、真值表、主要风险与 2×2 消融方案。
- 明确：技术确认 ≠ 方向确认；量能=影响、MA=方向验证、时间=时效；方向由事件矩阵给出，技术确认只验证不发现。
- `SPEC v0.4 §2.4` 补语义边界：`event_prefilter`=事件价值过滤；`technical_confirm`=影响+方向+时效确认，G2 前拆项。
- 预处理策略表注明“所需确认数”指影响/方向确认项数，不是事件价值过滤。

## [2.1.27] - 2026-12-02

### tier5 市场情绪汇总入 SPEC + 来源样本重建 + G0/G1 审计
- SPEC v0.4：新增 §2.6 tier5 市场情绪汇总（独立因子，非事件方向、非入训筛选器）；被来源门拒绝的 tier5 以 credibility 权重进入情绪分。
- 样本构建：`--structured --derive-sources` 重建带来源字段样本；新增 `entry_ts` 与 `forward_return_confirm_*`（从 entry 起算，G1/G2 专用），旧 `forward_return_*` 保留兼容。
- G0/G1：`structured_v2` 样本 G1 通过（1,854/1,854：entry>t0、entry_ts 一致、confirm 标签一致）；G0 生成 200 条标注表，unknown=0%、sentiment=2.5%，人工 precision/kappa 待回填。
- 来源门：`source_count >= 2` 可在缺失 credibility 时按 0.4 下限通过，避免多源佐证失效。
- 首次 G1 在旧样本上发现 1,855/1,856 标签起点为 t0 前一根 bar → 已改为 entry 起算标签并重建。

## [2.1.26] - 2026-12-02

### 按评审 P0/P1 修复：两阶段过滤、来源门、veto 语义、可复现对照
- P0-1/P0-4：明确 `event_prefilter` 只做事前过滤；事件后确认继续用 `technical_confirm.confirm_event`，`decision_ts = entry_ts`，SPEC 时间轴已重写。
- P0-2：tier5 来源门落地（actor 权威度/多源/high cred），缺失 → `missing_source_credibility`，不足 → `low_credibility`/`insufficient_source`。
- P0-3：决策新增 `veto_action` 与 `preserve_existing_veto=True`；拒绝只跳过新增 veto，不清除已有 veto。
- P1-1：预处理脚本新增 rejected pool 输出（含 prefilter 审计）。
- P1-2：新增 event 级、固定 seed 的随机过滤对照组输出，供 G2 使用。
- P1-4：新增 `POLICY_VERSION`（policies+indicators+来源门 hash）并写入每条决策。
- P1-6：历史样本透传 `actor/credibility/source_count`；缺失 fail-closed。
- 同步 SPEC v0.3、评审修复回执；测试覆盖来源门/veto 语义/来源字段透传。

## [2.1.25] - 2026-12-02

### SPEC v0.2 评审：4 个 P0 阻断项，修订后复审
- 新增 `docs/REVIEW-SPEC-29事件预处理与验证分层-v0.2.md`。
- P0：确认时点矛盾（事前过滤 vs 事件后确认）、tier5 来源门未实现、veto 语义可能移除保护、decision_ts 与执行链时序未对齐。
- 结论：当前版本不通过；P0 修订 + 时间轴/时序图 + 对应测试后提交 v0.3 复审。
- SPEC v0.2 已补两条硬约束：线上过滤前必须完成过滤后重训；policy_version 变更必须重跑 G2/G3。

## [2.1.24] - 2026-12-02

### 新增 SPEC：事件预处理与分层验证（训练/线上同过滤）
- 新增 `docs/SPEC-29事件预处理与验证分层-v0.2.md`：统一 `event_prefilter` + `policy_version`，训练与线上共用。
- 硬约束：线上过滤前必须完成过滤后重训；`policy_version` 变更必须重跑 G2/G3，禁止只改阈值不重评。
- 明确线上也过滤无价值/低置信事件，作为分布漂移的主对策；保留 unfiltered shadow 与 rejected pool 反事实。
- 硬门禁：G1 时间契约一票否决（确认窗 ≤ 决策时点 ≤ 入场 ≤ 标签窗）；G2 必须与随机过滤对照；G3 线上 shadow ≥30 天。
- tier5 增加来源可信度门，避免高权重谣言直接入选；tier/weight 仍不作为 M1 特征。
- TECHNICAL_DESIGN §7.7 已加 SPEC 指针。

## [2.1.23] - 2026-12-02

### 事件分类改为预处理筛选器（不是特征）：权重越高验证越少、越敏感
- 新增 `event_driven/event_prefilter.py`：tier→所需确认数 `{5:0, 4:1, 3:1, 2:2, 1:3, 0:不入选}`，阈值随 tier 降低而收紧（量比 0.80→1.50、动量 0→0.015）。
- 配套指标按事件族：地缘/系统性（避险位移/跨资产离散度）、宏观（利率敏感位移）、赛道（宽度/领涨）、资金流（持仓/资金费率）、个股（缺口/趋势）、情绪（无）。
- FAIL-CLOSED：无技术数据时 tier≥4 直接入选、tier≤3 不入选；情绪档始终不入选。
- 新增 `scripts/preprocess_event_samples.py`：输出筛选后 JSONL 与分层/拒绝原因报告。本地 5,011 行 → 入选 4,784（95.47%）；tier5/4 100%，tier2 9.09%，tier0 0%。
- 明确不作为 M1 特征：此前 tier/weight 特征消融均未过“平均改善 >0”，保留为负向结果；29 仍 shadow。
- 新增 `tests/test_event_prefilter.py`；TECHNICAL_DESIGN §7.7 已按新口径重写。

## [2.1.22] - 2026-12-02

### 事件作用域分层与权重：消融未过门禁，veto 规则候选
- 新增 `event_driven/event_scope_tier.py`：六层（0 情绪 / 1 个股 / 2 资金流 / 3 赛道 / 4 宏观全局 / 5 地缘系统性），权重 0/0.25/0.45/0.65/0.85/1.00。
- 消歧：韩国救市按“是否跨资产系统性”判 3 或 5；分析师谈话优先于资金流关键词；央行讲话不因“表示”降级；紧急货币政策升 5。
- 新增 4 个 append-only 特征（未入生产 `FEATURE_NAMES`）：`event_scope_tier` / `event_scope_weight` / `event_scope_sentiment_only` / `event_scope_effective_strength`。
- 4H 消融（5,011 行）：tier_only 3/4 窗但平均 Δimprovement −0.0236；features 2/4（−0.0172）；sample_weight 2/4（−0.0258）→ 均因平均改善 ≤0 不进 M1。
- veto（4H test 419 行）：scope 权重 rule block n=190 / 命中 54.21% / net 0.3979 / close 净 0.2324；旧 importance 口径 n=144 / 54.86% / 0.2544 / 0 → scope 提升覆盖与净收益，命中略降。
- 新增 `scripts/experiments/exp_29_event_scope_weight.py`、`tests/test_event_scope_tier.py`；`train_m1` 增加可选 `sample_weight_key`（默认 None，不改变现有行为）；`exp_29_veto_gain.py` 增加 `--rule-strength` 口径。
- 样本作用域仍受 `MACRO_EVENT_TYPES` 限制（仅 4 个宏观类型），后四层样本 <1%，需扩大样本作用域后再验证。

## [2.1.21] - 2026-12-02

### 宏观 actual/forecast/surprise 回填完成，4H 门禁未过
- 18 新增 `backfill_macro_surprise.py`：ForexFactory 周历回填 80 次发布/399 行到 `mm_metrics`，`available_at=发布日 15:00 UTC`，写前备份，幂等。
- 29 `dal_features` 新增 `dal_cpi/nfp/ppi_surprise` 3 列；云端覆盖率 **96.42%**（CPI 95.5%/NFP 96.4%/PPI 86.4%）。
- 4H 消融：改善 **2/4** 窗、均值 +0.0029 → 未过 ≥3/4 门禁，不进 M1；test 命中 45.7% < baseline 54.6%。
- 4H veto：macro block 0.0486 + close 0.2928 ≈ 0.34，仍低于规则 0.7407；不替代规则。
- 新闻入库时延（n=11,735）：中位 698.5s、p90 1,624.8s、p99 5,689s；1H 入场天然滞后，15m 不可行。
- 新增 `exp_29_macro_veto.py`、`news_latency_report.py`；文档 §7.1/§7.6 已回写。

## [2.1.20] - 2026-12-02

### VetoState 增加 tech_confirm 审计标签（shadow，不改执行）
- 每个 target 新增 `tech_confirm: {available, confirmed, reason, vol_ratio, above_ma, entry_ts}`。
- 仅写状态/审计；不参与方向、强度、门槛、拦截或平仓。
- 无事件时间/无小时线/无映射桶 → `available=false`、`confirmed=null`（FAIL-OPEN）。
- 新增 `tests/test_tech_confirm_tag.py`；gate runner 原有测试全通过。

## [2.1.19] - 2026-12-02

### 低置信度技术确认辅助：精度 80.6%，但不能做过滤器
- test 872 行 / 564 记录；低置信度 `|p_up-0.5|≤0.05` 共 126 条。
- 全部拦：命中 60.32%、净收益 0.3231；确认组 36 条：命中 **80.56%**、净收益 0.1911；未确认 90 条净 0.1320。
- 门禁 `net_ge_low` FAIL：确认只提精度，覆盖收缩导致总净收益低于全部拦，且未确认组仍有正收益。
- 结论：技术确认保留为**置信度标签/平仓优先级/人工复核**辅助，不用作“跳过未确认拦截”的开关；进入执行层需重新预注册平仓经济口径。

## [2.1.18] - 2026-12-02

### 突破确认指标 1H 网格寻优：0/102 通过 test
- 网格：Donchian / Bollinger / Keltner / EMA 趋势 / Range Expansion / RVOL，1H/2H/4H 持有，共 102 配置。
- 34 个配置满足 train 样本与覆盖门槛；**0 个通过 test**。
- 最优 train 配置为 EMA 趋势 + 量能、4H 持有；test 命中率 +5.0~7.6pct（最高 57.8% vs 50.2%），但总净收益 0.21~0.38 < 规则 0.638。
- test 净收益最高为 `vol_only(RVOL≥1.0, 4H)`：命中 52.88%、净收益 0.604、覆盖 60.3%，仍低于规则。
- 15m 数据不存在（0 个文件），本轮无法验证；结论仍指向“确认组单次期望/覆盖率”而非参数。

## [2.1.17] - 2026-12-02

### 技术确认过滤器云端结果：G1/G3 通过，G2 失败
- 3,104 行（XAU/BTC/NVDA）：全部事件 hit 50.68% / net 0.3669；确认组 hit **53.35%** / net 0.2520 / 覆盖 **22.58%**。
- 4 窗命中率提升 **4/4**，净收益优于规则 **3/4**，但总净收益低于规则 → **G2 FAIL**。
- 确认组 `avg_saved 0.007159 < avg_missed 0.007417`，单次期望为负，正收益只来自微弱命中优势。
- **总体不通过**：不进入 M1，29 保持 shadow；不得事后放宽 G2 或改用单次收益口径。

## [2.1.16] - 2026-12-02

### 新增技术确认过滤器（预注册，研究口径）
- `event_driven/technical_confirm.py`：事件后首根 1H bar 入场，`MA20 + 量能 1.5×` 确认；仅覆盖 XAU/BTC/NVDA，无数据 FAIL-OPEN。
- `scripts/experiments/exp_29_technical_confirm.py`：4 窗 + 门禁 G1 命中率 ≥3/4 窗、G2 总净收益 ≥ 规则、G3 覆盖 ≥20%。
- `tests/test_technical_confirm.py`：9 条单测（入场时点、MA/量能、PIT、FAIL-OPEN、门禁）。
- 文档新增 §7.3 预注册口径与门禁；云端结果待回填。

## [2.1.15] - 2026-12-02

### 固化两条可复用成果（§7.2）
- **C-29-01**：基准率漂移真实存在但非主瓶颈。4H 测试期上涨率 36.0%–54.1%；滚动重校准、滚动基准率特征、BTC regime 全部 0/4 窗转正（base −7.4%，重校准 −14.6%，基准率 −10.4%，基准率+重校准 −18.4%）。校准/重校准不再作为独立改进项。
- **C-29-02**：4H 缺的是分辨率而非校准技巧。事件内横截面相对标签把基准率稳定在 48.5%–56.5%，edge 从 −7.4% 拉回 −3.15%（0/4 为正），仅到“零 skill”。后续只接受能带来新分辨率的特征（P1 跨资产/价格、P2 PM/情绪）。
- 同步更新 §7.1 纪律：校准/目标改造不作为独立改进项；消融门禁通过 ≠ 可上线，仍以 veto 经济验收为准。

## [2.1.14] - 2026-12-02

### P0-1 positioning 4H 复核：过消融门禁，但 veto 级仍输规则
- positioning 覆盖率 100%（crypto 适用桶）、4 窗改善 3/4（mean Δimprovement +0.0094）→ 过预注册门禁。
- 4H veto 级经济对照：positioning model block 净收益 **0.354**、命中 58.9%（n=90）；规则 net **0.741**、命中 49.6%（n=411）；当前模型 block net **−0.539**。
- 结论：positioning 把模型 veto 净值从负转正，但仍显著低于规则；拦截样本仅 90，模型过于保守。**不进入 M1**；margin 调整需单独预注册验证。

## [2.1.13] - 2026-12-02

### 1H / 漂移 / 相对标签实验结论（均不采用）
- **1H 旧口径**（t0 前最后一根 bar 入场）：3,357 行 / 1,263 事件；test Brier 0.3046、基准 0.2276、edge −33.9%、命中 37.7%、平衡准确率 47.6%。
- **1H 新口径**（事件后首根 bar 入场、持有 1 根 bar、间隔 ≤90min）：3,316 行 / 1,263 事件；test Brier 0.3154、基准 0.2233、edge −41.2%、命中 62.5%，但平衡准确率仅 52.3%，高命中率为类别偏置假象。
- **同一子集 4H 最优**：Brier 0.2770、edge −20.5%、平衡准确率 61.9%，仍不过基准率门禁。结论：不采用 1H。
- **漂移跟踪 A（4H，4 窗）**：base −7.4%；最近 25% 重校准 −14.6%；滚动基准率特征 −10.4%；基准率+重校准 −18.4%；BTC regime 与纯基准率逐窗相同。0/4 转正。
- **稳健目标 B（事件内横截面相对标签，4H）**：基准率 48.5%–56.5%；四窗 edge −0.17%/−1.09%/−1.86%/−9.48%，均值 −3.15%，0/4 转正。漂移基本消除，但无分辨率。
- **总判断**：漂移真实存在但非主因；校准/目标改造无法创造信息，瓶颈是特征分辨率。29 保持 shadow，两条路线均不进 M1。

## [2.1.12] - 2026-12-02

### 预注册门禁修订：positioning 改按“适用桶内覆盖率”
- **缘起**：云端旧口径实测（7,270 行 / `crypto_l1l2` 1,065 行 = 14.65%）显示，positioning 特征只在加密桶生效，而“全样本覆盖率 ≥30%”对这类特征结构性不可达；funding 在加密桶内已 100% 覆盖。旧全 DAL 合并变体覆盖率 18.61%、4 窗改善 1/4，门禁 FAIL。
- **修订（用户确认）**：`positioning` 覆盖率分母改为 `crypto_l1l2` 适用桶行；`fedwatch` 仍为全样本；两者**分变体独立训练与判定**，不合并。判定仍为「覆盖率 ≥30% 且 ≥3/4 窗 Brier 改善」。
- **脚本**：`exp_29_dal_feature_gain.py` 输出 `coverage.groups{positioning,fedwatch,all}`、`per_feature`（分母随族切换）与三变体 `ablation`；`all` 保留旧口径仅作参考。
- **本地实测（修订口径）**：5,011 行 / 加密 1,262 行；positioning 适用桶内覆盖率 4.04%、fedwatch 全样本 0.20%，均 FAIL（本地仅有近 24 天数据）；29 仍 shadow。
- **测试**：新增 `tests/test_exp_29_dal_gate.py` 6 条（分母口径、分组判定、变体列隔离、时间戳归一）；29 全量 pytest 通过。

## [2.1.11] - 2026-12-02

### P0-1/P0-2：19-DAL 点位特征接入（positioning + fedwatch，仍未入 M1）
- **新增 `event_driven/dal_features.py`**：8 列 append-only 特征（`dal_funding_z` / `dal_long_short_pct` / `dal_oi_change_7d` / `dal_liq_imbalance` / `dal_fed_cut|hold|hike` / `dal_available_n`）。统一经 `get_market_macro_repo(backend="sqlite_unified").query_metric_by_time()` 读取，按 `ts<=t0` 二分截断（严格 PIT）；DAL 不可用、序列为空或查询异常一律语义中性值且不计入 `available_n`（FAIL-OPEN，不造数）。候选指标名按固定顺序兜底（主源空才换源），派生量均为 z/分位/变化率，单位无关。
- **样本富化**：`abc_sample_builder.build_samples(..., dal_provider=...)` 在每行写入 `dal_features`，coverage 新增 `dal_enabled/dal_rows_ok/dal_rows_failed`；`scripts/build_event_samples.py --with-dal` 开启。
- **消融脚本**：新增 `scripts/experiments/exp_29_dal_feature_gain.py`（4 扩张窗 55/70/85/100% + embargo 5d，baseline vs +DAL），预注册门禁「覆盖率 ≥30% 且 ≥3/4 窗改善」；结果写 `ml_data/experiments/dal_feature_gain.json`。
- **本地实测（诚实口径）**：本地快照仅最近约 24 天有 positioning/fedwatch，5,011 行中 58 行可得 DAL 特征，覆盖率 **1.16% → 门禁 FAIL，未进 M1**；需在云端全量库重跑后再判定。`P0-3` 宏观 surprise 仍因 19 无 `actual/forecast` 阻塞。
- **测试**：新增 `tests/test_dal_features.py` 12 条（as_of 截断、z/分位/OI/爆仓口径、缺失中性、FAIL-OPEN、候选兜底、非加密桶 fedwatch、样本落行与 coverage）；29 域全量 pytest 通过。

## [2.1.10] - 2026-12-02

### 数据接入评估：29 训练特征统一以 19-DAL 为主
- **评估结论**：基本面数据并非都已在 19-DAL 落地。云端实测可用：加密 OHLCV（BTC 24,797 / ETH 16,885 / 15+ 币种）、positioning（funding 4,284 / long_short 7,558 / derivatives_spot 15,707）、ETF 流（14,643）、跨市场长序列（DGS10/NASDAQCOM/DCOILWTICO/VIXCLS/DTWEXBGS）、PM（14 市场 / 2,962 outcomes / 34,460 蜡烛 / 9 active links）。
- **明确缺口**：`cpi/nfp/ppi` 的 `actual/forecast/surprise` 在 19 为 **0 行（云端亦为 0）**，`mm_events` 仅日程；`mm_funding_rate/mm_open_interest/mm_long_short_ratio` 专用表为空（真实值在 `mm_metrics`）；未见 `SPY/TLT/JP225` 价格序列；本地快照无 `kline_data`/`pm_*`。
- **规划回写**：TECHNICAL_DESIGN 新增 §7.1“数据接入规划（19-DAL 为主）”，明确 18→19→29 边界、数据矩阵、缺口与 P0/P1/P2 接入顺序（positioning + fedwatch → surprise 回填 → 跨资产切 DAL → PM 覆盖达标后消融）。复用 9-基本面分析 `dal_snapshot_provider.py` 的 `mm_metrics` 字段映射，29 不重复造采集。
- **纪律**：特征名 append-only；缺失写中性值并计 `available_n`；所有查询 as_of/PIT 截断；先消融后入模；不因单月结果换模型族。

## [2.1.9] - 2026-12-02

### M1 预注册挑战者 + 事件特征 + veto 经济准入门禁
- **固定挑战者**：新增 `event_driven/m1_challenger.py`（`logreg_l1`：StandardScaler + L1 LogisticRegression C=0.2、class_weight=balanced、等渗校准、valid 选阈值），只训练/评估、不落盘。`retrain_m1_monthly.py` 报告新增 `challenger` 段：只在 **valid Brier** 与 LightGBM baseline 比较，test 指标仅记录一次，不参与选型/晋升。
- **模型族对照**：新增 `scripts/experiments/exp_29_model_zoo.py`（dummy/m0/logreg_l2/logreg_l1/lightgbm/extratrees/xgboost，4 折 expanding walk-forward + 5 天 embargo + 训练期基准率）。结论：所有模型均未跑赢常数基准率；24h XGBoost 略优、4h ExtraTrees 略优，不足以换族 → **LightGBM 保留为预注册基线**。
- **事件特征**：`FEATURE_NAMES` 新增 `event_importance`（importance/100）、`event_is_important`、`event_surprise`；原始快讯暂无 actual/expected，`surprise` 以中性 0 占位。positioning/regime/跨资产/事件窗口已由既有 `mv_*`/`ev_x_*`/`mv_event_decay` 覆盖。
- **veto 经济准入**：`retrain_m1_monthly._veto_gate` 把 `veto_shadow.compare` 的拦截胜率/误拦率/净收益写成硬门禁：模型拦截 `n≥30`、命中 ≥55% 且高于规则、误拦 ≤45%、`net_after_cost>0`；平仓档 `n≥10` 才参与。manifest `gate` 增 `brier_gate`/`veto_gate`，`shadow_allowed = brier_gate and veto_gate.passed`，`live_allowed` 恒 false，并重算 `manifest_hash`。
- **本地非 dry-run 验证**（2026-12-02）：selected=micro；valid baseline 0.244605 / micro 0.240604；test baseline 0.252929 / micro 0.253781；挑战者 valid 0.247703 输给 LightGBM；veto 模型拦截 n=113 / 命中 53.10% / 误拦 46.90% / 净收益 0.1283（规则 54.97%）→ `veto_gate.passed=false`、`shadow_allowed=false`。
- 测试：新增 `tests/test_m1_challenger.py` 3 条（样本门槛/valid+test 指标/事件特征映射）与 `tests/test_retrain_veto_gate.py` 3 条（低于规则拒绝/经济达标放行/覆盖不足与平仓失败）；29 域全量测试通过。

## [2.1.8] - 2026-12-01

### M1 训练闭环：样本刷新 + 变体固化 + veto 级对照 + 周度增量重训
- **样本刷新**：增量拉取快讯（2025-11-18→2026-12-01，55,999 条）重建 365d 样本，窗口 2025-12-02→2026-12-01，**5,011 样本 / 1,263 个有标签事件**；样本行新增 `importance`（只增不改），供 veto 级规则强度对照。缺失价格桶 `us_etf/apac_index/rates_credit`。
- **变体重训（预注册）**：`scripts/retrain_m1_monthly.py` 训练 baseline（去微观）/micro 两变体；**选择只看 valid Brier**（达标者优先、并列 baseline），test 只用于一次性门禁，`live_allowed` 恒 false。24h valid：micro 0.23442（命中 58.37%）优于 baseline 0.24383（47.60%）；test：baseline Brier 0.25629 vs 基准率 0.24630（edge −4.06%），micro 0.25365（edge −2.99%）——valid 的局部优势未迁移到 test。4h test：baseline 0.25424 vs 0.24551（edge −3.55%），micro 0.25955；**均未过门禁 → `shadow_allowed=False`，保持训练态**。
- **veto 级对照**：新增 `event_driven/veto_shadow.py`（纯函数：规则/模型 would_block/would_close + 拦截胜率/误拦率/误平成本）与 `scripts/experiments/exp_29_veto_gain.py`。24h baseline 模型拦截 n=6/命中 66.7%（规则 n=322/55.0%），micro n=400/48.0% 且净收益为负；4h baseline 模型 0 次触发、micro 46.5%。规则 `close_on=0.85` 在单事件样本 0 次触发（归档 importance 上限 0.8）→ 平仓档需聚合口径或下调，暂不据此改阈值。
- **影子记录**：`light_model.predict` 新增 `shadow_veto`（每桶规则/模型 block/close 意图），只写审计，不改 VetoState 方向/强度。
- **飞书影子预警**：新增 `event_driven/gate_alert.py`；影子模式 `inactive→active` 及 active 内首次升入平仓档时发飞书，标题含「影子预警·未执行」，详情含触发原因、阈值、类别/赛道目标、**关键新闻（真实标题/重要度/方向，最多 3 条）**、M1 概率与 `would_block/would_close`、审计 ID；`EVENT_GATE_SHADOW_NOTIFY=0` 可关。
- **真实新闻随状态落盘**：`NewsTrack.event_meta` 携带 `title/event_type/sub_type/importance/published_at/source_count`，经 `VetoState.components.news.events` 增量写入（旧 `event_id/signs` 不变）；2026-11-18 真实回放卡片已验证展示 9 条新闻中的前 3 条标题。
- **周度检查 + 增量重训**：新增 `deploy/systemd/dreambuddy-m1-retrain.{service,timer}`（每周一检查；新增有标签事件 ≥100 或距上次训练 ≥35 天才重建样本并训练 24h/4h；不满足只做轻量快讯增量拉取后跳过；样本 >45 天拒绝重训；不自动晋升）。状态落 `runtime/m1_retrain_state.json`（按 horizon 记录 trained_at/last_event_ts/n_events）。
- 测试：`tests/test_veto_shadow.py` 4 条、`tests/test_gate_alert.py` 3 条、`tests/test_retrain_m1_monthly.py`（valid 选择/增量触发/样本统计）、`test_light_model.py` 新增影子 veto 断言、`test_m1_model.py` 校验 `metrics_valid`、`test_event_gate_runner.py` 新增平仓档升级只发一次与真实新闻元数据落盘；`test_abc_sample_builder.py`/`test_abc_replay.py` 回归通过。

## [2.1.7] - 2026-12-01

### 恢复 42 接线 + 平仓分档阈值
- **42 `29-event` 适配器恢复**：数据源从已停产的 `11/data/event_driven_state.json` 改为 29 `runtime/event_veto_state.json`（VetoState 1.1/1.2）；按 `symbol_targets → sector_targets.symbols → targets.symbols` 展开，direction/strength/expires_at 直接映射，同 symbol 冲突保留高强度者并记 `direction_conflict`；shadow 状态在 payload 标 `shadow=true`，缺失/损坏/stale(>4h)/无 target → fail-open `unavailable`。
- **平仓分档**：VetoState `thresholds` 新增 `close`（默认 0.85，先验待回放标定）；`close_intent` 仅在 `strength ≥ max(close, on)` 时平逆向仓，旧状态（1.1，无 `close`）回退 `on` 档保持兼容；`EVENT_GATE_CLOSE_ON` 可覆盖。
- 单测：新增 `tests/test_close_threshold_and_adapter.py`（10 条，含分档边界、旧状态兼容、42 展开/冲突/过期/fail-open）。
- 文档口径修正：README / TECHNICAL_DESIGN §1.1/§3.2/§5.4 明确"29 仍是独立事件驱动系统，信号→42；中高强度阻止开仓、更高强度平逆向仓；自身不新开仓"。

## [2.1.6] - 2026-12-01

### D12 门禁评估：叙事特征不接 M1 / 方向融合（覆盖不足）
- 新增 `scripts/experiments/exp_29_sector_narrative_gain.py`：复用 `exp_29_signal_gain` 的 4 扩张窗 + embargo + 特征注入，叙事特征只由样本自身 `title` 推导（PIT 安全）；预注册门禁为 M1 样本外 Brier 相对改善 ≥5% 且 ≥3/4 窗不劣于基线、fusion 与 matrix/stat 最大 |r|<0.30 且增量 Brier>0、覆盖率 <5% 或覆盖样本 <100 时 `insufficient_coverage`。
- 365d 样本实跑（`ml_data/event_samples_365d.jsonl`，7,066 条）：叙事覆盖 **0/7,066 = 0.0%** → `m1=insufficient_coverage`、`fusion=insufficient_coverage`，`enter_m1=false`、`enter_direction_fusion=false`。根因：M1 样本全集以宏观/加密/ETF 事件为主，标题不含半导体产品锚点。
- 结论：叙事证据只作 veto 用途，**不接 M1、不进 direction_fusion 方向票**；后续须先积累半导体赛道样本或另立样本口径，不得放宽覆盖率门禁。证据：`ml_data/experiments/exp_29_sector_narrative_gain.json`；工具单测 9 条。

## [2.1.5] - 2026-12-01

### 赛道叙事事件扩展 + 10 天回放验证（SPEC-29 赛道层 D11）
- `event_driven/sector_map.py` 新增叙事通道：`NarrativeRule` / `NARRATIVE_RULES`（ai_capex、mem_tight、mem_weak、node_ramp、export_control、equip_orders、analog_destock），无主体新闻在命中赛道产品词锚点后按规则定向；方向由叙事规则决定，不随新闻语气。
- 门槛：credibility ≥0.5；单源叙事需 ≥3 维证据（叙事 + 产品 + 板块/供应链/领涨），多源 ≥2 维；同赛道叙事方向冲突 → `mixed`；聚合时**主体信号优先**，叙事只补空位，避免反向叙事把主体 target 判成赛道 conflict 丢弃。
- 契约：`sector_targets.evidence` 新增 `kind`（subject/narrative）与 `narrative_ids`，`symbol_targets.evidence` 同步标注；schema 1.2 字段只增不改。
- 验证：新增 `tests/test_sector_narrative.py` 10 条（含 A14–A18）；29 域全量 880 条通过。10 天语料回放（2026-11-21~12-01，13,505 条去重）：主体 21 条 target / 13 条过 0.65；叙事新增 2 条候选（equipment long，0.60/0.40），0 条过阈值、0 条移除既有主体 target；当前 hot_news 50 条 source_count 全为 1，叙事候选为 0。
- 边界：仍为 shadow，不开拦截；**不接 M1、不接 direction_fusion、不改方向评分**。接入须另立门禁（30 天 shadow + 样本外 Brier 改善 ≥5% + 用户显式批准），见 SPEC D12。

## [2.1.4] - 2026-12-01

### N2 跨场同命题实跑：覆盖不足，不通过（SPEC-29 v0.2 §17.9）
- 新增 `scripts/pm_n2_cross_venue.py`：Poly/Kalshi 命题键严格全等，1h 价格对齐后按日产出 `pm_cross_venue_disp`，以后续 24h Poly 连续 1h 差分标准差为实现波动并计算 Spearman IC；默认门禁保持覆盖 ≥50 场且 IC ≥0.05。
- 实测 Poly 419 条命题、Kalshi 442 市场/195 条命题，仅匹配 **2 场**（2026-09/10 核心 CPI MoM above 0.6%）；产出 **41 个日样本，IC=+0.7632**，但 `verdict=insufficient_coverage`，**N2 不通过**。IC 仅来自 2 场，不能替代覆盖门禁。
- 覆盖缺口为结构性口径错位：U3 为 exact vs above、YoY 为核心 vs 总项、Fed 为变动 bps vs 利率上限水平；Kalshi 宏观系列 2026-09 才上线且无对应 NFP。未强行配对、未放宽门禁、未启动 N3。
- 修复 Kalshi CPI Core/U3 抽取、`series_ticker` 回退、Poly 45d 历史超单请求上限（改 14d 分窗）及跨断档差分；N2 工具 9 条测试与 N0/N1 相关回归通过。证据：`ml_data/experiments/pm_n2_disp_local.json`。
- PM 仍 shadow，不接 M1、方向融合或 live。

## [2.1.3] - 2026-12-01

### N1 判据修订并通过（SPEC-29 v0.2 §17.9）
- 用户确认 N1 判据由「3 个到期分层中 ≥2 层 IC 同号且 ≥0.05」修订为「**可用分层 ≥1、n≥30 且 |IC|≥0.05**」；理由同 N0 口径修正：月度宏观市场到期天然集中在 short 分层，多层同号结构性不可达。
- `scripts/pm_n1_evaluate.py`：`--min-bucket-n` 默认 10→30，判据抽为 `n1_verdict()`（无可用分层→`insufficient_sample`；任一可用分层 |IC|≥阈值→`pass`；否则 `fail`），多层符号一致性仅作披露。
- 云端 v10 结果按新判据 **N1 通过**：short 层 n=89、IC=+0.1714。边界：仅证明事件前 PM 概率对同命题结算的区分度，非方向 alpha；允许进入 N2 跨场同命题设计，PM 仍 shadow，不接 M1/方向融合/live。
- 测试：29 N1 工具 11 条（新增判据 4 条），19 仓储/schema 24 条通过。

## [2.1.2] - 2026-12-01

### N1 基础设施：pm_proposition_link 落库 + 到期分层评测（SPEC-29 v0.2 §17.9）
- 19 DAL 新增 `pm_proposition_link` 表（41 表）与 `upsert_proposition_links` / `load_proposition_links`：`link_id` 由「市场 + 双侧命题 + 新闻发布时间」确定性生成，`INSERT OR REPLACE` 幂等；表结构含 N0 配对字段与 N1 评测字段（`hours_to_expiry/outcome_label/news_rule_label/p_pre/pm_mom_24h/expiry_return/evaluation_bucket`）。
- 29 新增 `scripts/pm_n1_evaluate.py`：取 gamma 结算结果与 clob 事件前价格历史，生成「到期是否越阈 / 到期收益」标签，按 `hours_to_expiry` 固定 7d/30d 分 3 层计算 Spearman IC；用新闻实际值交叉校验结算结果，不一致配对剔除并保留审计。
- `scripts/pm_proposition_report.py` 增加 `--write-links`（幂等落库）并保留市场 `close_time`，供 N1 计算到期时长。
- 云端实跑（`de52b4d32`）：N0 v10 重跑 **105 对**（Fed 9 / CPI 10 / NFP 86，≥100 门禁不变）；N1 覆盖 105 市场全部可结算、98/105 有 `p_pre`、98/105 标签一致。分桶 short 101 / mid 4 / long 0，short 层 `p_pre` vs 结算 YES **IC=+0.1714（n=89）**；判定 **insufficient_buckets**（仅 1/3 层可评估），按现行 N1 判据**不算通过**，PM 保持 shadow。
- 根因：月度宏观市场到期天然集中在短分层；长分层需年度/季度阶梯市场与新的可证伪口径。判据调整或数据扩展待用户决策，未自行放宽。
- 写库前置：复用当日 12:34 全量备份 `dreambuddy_core_pm_20261201T123340.db`（新备份因磁盘 99% 中止，未写入生产表）；写入 105 行（batch `n0-cloud-v10` + `n1-cloud-v10`）。
- 测试：19 仓储/schema 24 条、29 N1 工具 7 条及全量回归通过。

## [2.1.1] - 2026-12-01

### N0 命题级配对验收（SPEC-29 v0.2 §17.9）
- 新增 `event_driven/pm_proposition.py` 与 `scripts/pm_proposition_report.py`：新闻/市场文本归一为实体、动作、数值、期间、类型并确定性配对；覆盖 Fed、CPI（核心/总项、月率/年率）、非农阈值与区间阶梯。
- 修复：ECB/BoE/BoJ 等非美联储市场误配 Fed、`Fed Derivative`/票委分歧元市场混入、概率/预计/押注/购入类新闻当成实际决议、非农负值丢符号、CPI 无单位时月率/年率误判、月份按日历顺序而非文本顺序解析（含 `may` 情态动词）、1 月发布的上年 12 月实际值跨年归错；同命题判定与 YES/NO 解耦。
- 市场侧改按 gamma `economy`(100328) + `macro-indicators`(102000) 标签按月抓取已结算市场，支持去重与缓存增量；本地与云端 `release/cloud 50328d868` 均为 **42 条测试通过**。
- 云端全量 197,020 行新闻：373 新闻命题、253 市场命题（来自 1,564 个市场）、**111 对**；全量人工审计 **111/111=100%**，市场配对率 **43.87%**。
- **N0 通过（新门禁）**：2026-12-01 门禁由「每桶 ≥200 对」下调为「总配对 ≥100 对」；实测总配对 111、审计 111/111，故通过。分桶 Fed/CPI/NFP=1/10/100，Fed 因每次议息仅一个实际结果而天然受限，CPI 受新闻命题数限制；N1 必须分桶报告，PM 在 N1 通过前仍 shadow，不接 M1、方向融合或 live。证据：`ml_data/experiments/pm_proposition_pairs_n0_v8.json`。

## [2.1.0] - 2026-12-01

### 部署
- 云端 `release/cloud` 已快进到 `128a0a136`（shadow）：定时器每分钟运行，VetoState 已输出 schema 1.2；
  首轮实测 `semiconductor.foundry long 0.6517`（TSM，事件 2 条），`mode=shadow` 不拦单。
- 阈值文件 `runtime/sector_thresholds.json` 尚未写入，`components.sector.degraded=true`（按设计回退先验 0.65/0.50）。

### 新增：赛道层事件禁开（SPEC-29 赛道层 v0.1，P0 落地）
- 新增 `event_driven/sector_map.py`：半导体链 5 赛道（ai_memory / foundry / equipment / analog_mcu / eda_ip）、
  事件→赛道识别（主体实体/产品/板块/供应链/领涨，≥2 维度）、赛道→core 标的映射、独立强度公式与阈值加载。
- `news_event_source` 产出 `sector_targets` / `symbol_targets`（类别层逻辑不变）。
- `event_gate_runner` 写 schema **1.2**，新增 `components.sector`（冲突/降级/阈值）；赛道层可独立把状态置 active。
- `veto_reader` 新增 `check_sector_veto`：symbol > sector > class 三层判定、过期过滤、冲突放行。
- 50 `run_live` / 22 `event_veto` 透传 `layer`、`reason_code`（`EVENT_SYMBOL_VETO_29` / `EVENT_SECTOR_VETO_29`）。
- 开关：`EVENT_SECTOR_VETO=0` 可单独关闭赛道层；`EVENT_SECTOR_THRESHOLDS` 指向标定文件。
- 新增测试 `tests/test_sector_map.py`（10）、`tests/test_sector_veto.py`（12）；29 域全量回归通过。
- 11-30 MU 原文端到端复验：`semiconductor.ai_memory` long 0.6745 → MU 空单 `EVENT_SECTOR_VETO_29` 拦截，多单放行。
- 生产仍为 S0 shadow，代码未部署云端；30 天报表脚本与 S1' 准入评审待办。

## [2.0.3] - 2026-12-01

### 云端生产写库（SPEC-29 v0.2 §17.7）
- 写前 `sqlite3 .backup` → `19/data/backups/dreambuddy_core_pm_20261201T123340.db`（18.9GB）。
- collect：`pm_markets 6→14`、`pm_outcomes 68→210`，新增 5 个 Fed 利率 + 3 个 BTC 价格市场。
- 90d 回填：`pm_candles 3,380→31,100`，覆盖 `2026-09-02T05:00Z → 2026-12-01T04:43Z`。
- 种子映射：`pm_market_links 0→9 active`（rates_credit 5 / crypto_l1l2 3 / cn_equity 1），
  19 查询服务 `search(topic)` 命中数与之一致。
- 采集定时器 `prediction-market-collect.timer` 写库期间暂停、完成后恢复。

### 修复
- `18/scripts/backfill_prediction_market_history.py`：**Polymarket `prices-history` 单请求最多跨 15 天**
  （90d 一次请求 400），新增 `_windows()` 按 14 天分窗回填，`--days>14` 自动逐段拉取；
  新增 `tests/test_prediction_backfill_windows.py`（3 条）。
- `29/scripts/experiments/exp_29_pm_gain.py`：新增 `--pm-research-asof`（as_of=now 拉全量后按
  `source_ts<=t0` 截断，输出 `pit_relaxed=true`，禁止用于 live）；补 `19-数据访问层` 到 `sys.path`
  并显式打印 DAL 导入失败（原先静默 FAIL-OPEN 导致覆盖率恒 0）；指标打印兼容 `None`。
- `29/scripts/build_event_samples.py`：支持明文 `newsflash_history.jsonl`（全量语料 197,020 行、
  2022-12-31→2026-11-27），解除「只读轮转归档 gz 止于 2025-11-15」导致的样本与 PM 零重叠；
  新增 `tests/test_build_event_samples_source.py`（2 条）。
- `29/scripts/experiments/exp_29_signal_gain.py`：此前仅本地未跟踪，纳入 git 以恢复云端可复现性。

### 结论（消融）
- 365d 样本 7296 行 / 1267 事件，base 复现（improvement 0.3669 / brier_cal 0.2535）。
- 首次 Δ=0 根因：PM 只覆盖最近 90d，时间切分把这段全放进 valid/test，train 段 PM 列恒 0。
- 修复后（Polymarket 仅有 90d 1h 精度，更早用 12h：`--fidelity-minutes 720`）：
  `pm_candles` 新增 720m 3,268 行覆盖 2026-04-06→2026-12-01，PM 覆盖升至 **3582/7296=49.1%**。
- 正式结果：`pm_all` Δimp **−0.0124** / Δcal **−0.0050**，better=1/4（W2 +0.0023，W3 −0.0333，W4 −0.0188）。
- 第二轮（覆盖+口径修复）：`pm_implied_move` 覆盖 16.1%→**43.3%**；κ 折算后隐含 0.00726 vs 实现 0.01155、
  `rank_ic=0.099`（原「实现>隐含 67.7%」确认是概率单位 vs 收益单位的量纲错误）；PM 与 base 最大 |r|≤0.39，不冗余。
- 结论：`pm_all` Δimp −0.0036 / Δcal −0.0013，better=**2/4**，仍未达门槛 → 见 SPEC §17.8 架构反思：
  标签错配（24h 收益 vs 阈值事件）、连续序列被压成事件特征、跨桶标度不统一；P0 改为独立时序信号 + 门禁。

## [2.0.2] - 2026-12-01

### 数据就绪审计（SPEC-29 v0.2 §17）
- 云端实测：`pm_markets=6 / pm_outcomes=68 / pm_candles=3380`（仅 2026-11-17→2026-12-01，10 outcome）、
  `pm_outcome_quotes=68`（1.3h）、`pm_market_links=0`、`pm_market_resolutions=0`、`canonical_category` 全空。
- 事件样本 7066 行（2024-11-17→2025-11-13，7 个资产桶）与 PM 数据**零时间重叠**；
  `18/backfill/newsflash_history.archive.jsonl.gz` 止于 2025-11-13，样本无法重建到 PM 区间。
- 本地实跑 `exp_29_pm_gain.py`：`pm_rows_with_features=0`，6 组 skipped，base 精确复现
  （improvement 0.347294 / Brier 0.257349 / hit 0.564649，diff=0）→ 仅复现，不构成消融结论。
- 新发现 PIT 冲突：18 SPEC §7.7 回填 `available_at=采集时刻` + 19 `load_outcome_history`
  强制 `available_at<=as_of` ⇒ 历史 as_of 下 PM 数据永不可见；离线消融需 `research_mode`（评测专用）。

### 新增（代码）
- `event_driven/pm_market_linker.py`：PM → 29 资产桶确定性种子映射（`rules:v1` 关键词规则，
  `confidence>=0.8→active`、`0.6~0.8→candidate`、最多 2 个目标，桶取值强制属于 `EXPOSURE_BUCKETS`）。
- `scripts/seed_pm_links.py`：读 19 `load_market_view` → 生成 `pm_market_links` → 经 Repository 写入，
  `valid_from` 取 UTC 当日零点保证重跑幂等，`available_at` 取运行时刻（不回填过去）。
- `18/config/sources.yaml`：watchlist 追加 Fed 利率（3215005–3215009）与 BTC 价格（1339767/6507392/7288834）
  共 9 个可映射高流动性市场；政治/NFL 市场保留热榜用途。
- 测试：`tests/test_pm_market_linker.py`（10）+ `tests/test_seed_pm_links_cli.py`（2），全部通过。
- 关键词改为整词匹配，修复 `defi` 命中 `defined` 导致 Fed 市场误挂 `crypto_l3l4` 的假阳性；
  本地临时库验证：Fed 市场 → `rates_credit@0.9 active`。

### 变更（文档）
- `SPEC-29预测市场时序预期差-v0.2.md` 状态更新为「设计冻结 / P0 数据就绪进行中」，新增 §17（实测、阻塞、PIT 冲突、推进顺序、落地记录）。

## [2.0.1] - 2026-12-01

### 新增（M1 跨资产特征）
- **跨资产证据特征（7 维）**：`evidence_features` 的 `EVIDENCE_CAPABILITIES[GROUP_CROSS_ASSET]`
  由空改为 `D-A11/D-A12/D-G04/D-E17`，`EVIDENCE_FEATURE_NAMES` 追加
  `ev_x_corr / ev_x_best_corr / ev_x_breadth / ev_x_ret60 / ev_x_matrix_corr /
  ev_x_dir_score / ev_x_core_mom20`（仅追加，旧模型按 manifest 声明列兼容）。
- **54 方法层聚合**：新增 `event_driven/cross_asset_aggregates.py`。54 能力层横截面
  n≥30 门禁在本地 12 桶不可达，故按 X07/D-E17/D-E05/D-E15/D-E16 口径做桶级聚合，
  严格 t0 截断、缺数 FAIL-OPEN 为 0，不伪造数据。
- **离线消融**：新增 `scripts/eval_cross_asset_features.py`（基线 vs +跨资产、覆盖率、
  Brier/命中率/edge/shadow_allowed，可 `--dump` 导出扩展样本、`--train-out` 真实训练）。
  7066 样本结果：校准 Brier 0.3044→0.2753，improvement 0.3126→0.3783（相对 +20.9%），
  命中率 45.8%→52.1%，edge 仍为负（−0.103）、`shadow_allowed=False` → 仅影子审计，
  不改门禁方向。
- **测试**：新增 `tests/test_cross_asset_features.py`（6 例）与
  `tests/test_cross_asset_aggregates.py`（7 例）；`test_evidence_features` 特征列契约同步。

## [2.0.0-draft] - 2026-11-30

### 变更
- 定位从"独立开仓子系统"改为 **42/50 的二层风控门禁 + 逆向持仓平仓执行者**；`EventDrivenTrader` 开仓链路废弃（仅保留只读评估）。
- 门禁只作用于 50-NN 开仓；平仓仅 50-NN 受管持仓；11 域模拟盘、23 域不受影响。

### 新增（代码）
- **G-11 分事件半衰期 + 时间止损**：`direction_strength` 新增 `HALF_LIFE_BY_EVENT`（monetary 72h / geopolitical 24h / fiscal 72h / earnings 120h …，未知 24h）与 `TIME_STOP_H_BY_EVENT`（默认 120h）；`half_life_for`/`time_stop_for` 可被实例 overrides 覆盖；`evaluate(event_types=...)` 按类别取事件类型，超时间止损直接退出（独立于 strength），反向 ≥off 触发 streak 结束；`FusedClass` 增 `half_life_h/time_stopped`。未知/缺省完全回退旧行为。新增 `tests/test_half_life_by_event.py` 7 例。
- **G-12 半衰期标定脚本**：`scripts/calibrate_half_life.py`——读 `event_gate_closes.jsonl`（veto_strength/elapsed_h/would_be_pnl），网格搜索 half-life 最小 Brier，输出 `runtime/half_life_calibration.json`；缺关键字段跳过、样本 <min_n 报 `insufficient_samples`（不造数）。新增 `tests/test_calibrate_half_life_script.py` 4 例。
- **G-13 成本模型**：新增 `event_driven/cost_model.py`——`cost_bps = half_spread + k·σ·√(Q/ADV)·(1+crowd)`，`k=0.10`；缺 ADV/σ/Q/half_spread → 回退桶下限 bps 并标 degraded（FAIL-OPEN）；`close_cost_bps(bucket)` 以加密 10/15bps、其他 5bps 为下限。新增 `tests/test_cost_model.py` 8 例。
- **G-10 发布滞后（available_at）**：`abc_sample_builder` 新增 `available_at` / `filter_available` / `last_available_point`——CPI、INDPRO 观测值按自然月 +1 月才可知（月末钳制），FEDFUNDS 当日可知，未知序列 0 天且支持 `overrides` 指定；严格保留 `available_at ≤ t0`，无未来数据。新增 `tests/test_available_at.py` 8 例。
- **G-09 A–F 分层回放**：`abc_replay.variant_scores` 在现有 A/B/C 外新增 D=B+credibility、E=D+capacity、F=E+positioning/regime（因子 `0.6+0.4·x`，拥挤 >0.8 ×0.6，regime risk_off 0.85/crisis 0.65/overheat 0.95/stagflation 0.90）；缺失因子=1.0 只调强度不改方向；`evaluate_samples` 输出 d/e/f 的 Brier/命中/误平成本与 `f_by_regime` 分层，**C 准入判定与旧口径完全一致**。新增 `tests/test_abc_replay_layers.py` 6 例。
- **G-08 市场模型 CAR**：`stat_baseline.compute_market_model_car`——估计窗 `[event_index-gap-est_window, event_index-gap)` 内 OLS 估 α/β，事件窗 `AR=R−α−β·R_m` 求和（默认 gap=20、est_window=100）；β 缺失/估计样本 <30 → 回退均值调整并标 `market_missing`/`insufficient_estimation`；事件窗越过已知数据 → `incomplete_event_window`；只消费已给序列，天然无未来数据。新增 `tests/test_market_model_car.py` 7 例。
- **G-07 vol_state 证据**：`event_evidence_pack.ClassEvidence` 增 `vol_state` 摘要（rv/iv/vrp/term_structure/missing/degraded/available/as_of）——RV 走 54 D-A06（价格序列，window ≤120），IV 与期限结构由可选 `vol_loader` 提供（当前无 IV 数据源 → 缺字段标 degraded 但不阻塞）；`vrp=iv−rv`、`term_structure=iv_front/iv_back−1`；as_of 钳制 ≤ 事件时点；runner/iv_loader 异常 FAIL-OPEN；`vol_state` 参与 pack_hash。不新增证据组、不改 sufficient 判定。新增 `tests/test_vol_state_evidence.py` 8 例。
- **G-06 拥挤度 positioning**：新增 `event_driven/event_positioning.py`——按 RESEARCH §3.4 固定权重（COT 0.40 / funding 0.20 / ETF 份额 0.20 / 多空比 0.20）合成 `crowd∈[0,1]`，缺失分量按 0.5 中性并在 `missing` 标注；`zone` 分 crowded/neutral/unwound，只输出 `size_mult`（≤1.0，只收紧）与 `staged`（crowd>0.8 分批），**不含 direction**。默认 loader 只读 19 DAL `mm_metrics`（funding/long_short/etf_flow，严格按 as_of 截断，COT 无数据留中性），非加密桶/DB 缺失/异常一律 FAIL-OPEN。`EventGateRunner.positioning_provider` 可选注入，把 per-bucket positioning 写入 `state["positioning"]` 并以最小 size 收紧 `execution_hint.size_mult`、标记 `staged`，未注入时行为不变。新增 `tests/test_event_positioning.py` 15 例（含 gate 接线 3 例）。
- **G-05 名义上限与执行留痕**：`vol_linkage` 新增 `cap_round`（30%/25.5%/15%）、`on_eff`（仅 crisis+Δρ≥0.20 降 0.65）、`max_symbols`、`staged`、`vol_state_id/linkage_id`（内容哈希）、`beta/rho`；`build_linkage` 增 `delta_rho`。`event_gate_runner.execution_hint` 透传全部字段；`veto_reader` 视图暴露 `execution_hint`；`close_intent` 支持 `tranche`、未显式限流时消费 `cap_round`、payload 带留痕字段；22 `_write_close` 写入 `cap_round/tranche/vol_state_id/linkage_id/beta/rho`。29 新增 4+2 例、22 新增 1 例。
- **G-04 政策冷却钟**：`news_event_source.NewsTrack` 增 `policy_event_types`（窗口内 policy_support/policy_tightening 标记）；`event_gate_runner` 新增日级 `policy_clock`——10 个交易日冷却期内信号衰减仍保持 active（保留上一轮 targets），60 个交易日后重新武装，60 天内重复政策事件不重置起点，方向切换即重开；`EVENT_POLICY_CLOCK=0` 可关闭。新增 `tests/test_policy_clock.py` 7 例。
- **G-03 cn_equity 第 12 桶**：40 `asset_classes.py` 新增 `cn_equity`（CSI300/STAR50/CHINEXT 及 000300.SS/000688.SS/399006.SZ），`session=cash_market` 不伪造 OKX instId；29 `EXPOSURE_BUCKETS` 扩至 12 桶，policy_support/policy_tightening/trade_policy/monetary_policy/geopolitical_conflict/sanctions/financial_stability 行补 `cn_equity` 方向，`bucket_of` 支持 A 股符号；旧 11 桶取值不变。29 矩阵测试 3 例、40 资产表测试 1 例。
- **G-02 39 标签补全**：`39/scripts/news_taxonomy.py` 新增 `ACTOR_RULES`（美联储/证监会/白宫/国务院等 → 标准 actor）与 `classify_event["actor"]`；新增 `geo.sanctions.new`（制裁/出口管制/实体清单/禁运/资产冻结，替代原 `regulatory.enforcement.sanction`）与 `macro.financial_stability.distress`（挤兑/流动性危机/系统性风险/银行倒闭）两个叶子。29 `event_asset_matrix` 增 `macro.financial_stability→financial_stability` 点分映射；`news_event_source` 兼容读取 `item["tags"]["actor"]`（无顶层 actor 时）。39 taxonomy 测试 16 例、29 映射/接线测试各 1 例。
- **G-01 事件四维接线**：`news_event_source` 对每条新闻调用 `event_tag.build_event_tag`，按事件权重把 `actor/surprise/credibility/capacity/quality` 聚合进 `NewsTarget`（缺 actor/低可信度 → `tighten_only=True`，缺 capacity 只降 quality）；`event_gate_runner` 决策前按四维乘数缩放强度（只调强度不改方向），`targets[]` 增 `event_tag` 与 `tighten_only` 字段；`close_intent` 跳过 `tighten_only` 的 target（证据不足只收紧、不放行平仓）。新增 `tests/test_event_tag_wiring.py` 7 例。
- `event_driven/event_asset_matrix.py`：13 canonical × 11 桶 sign 矩阵、sub_type 推断、scope 路由。
- `event_driven/news_event_source.py`：新闻聚合方向/脉冲强度 + `news_sentiment_score`。
- `event_driven/news_writeback.py`：情绪回写 23/29 `kline_data`（单次计权、FAIL-OPEN）。
- `event_driven/event_gate_runner.py`：VetoState 1.1、0.75/0.55 滞回、原子写、审计、激活通知钩子。
- `event_driven/veto_reader.py`：VetoState 只读消费（fresh/hold、mode=live、方向冲突判定，FAIL-OPEN）。
- `event_driven/close_intent.py`：50-NN 逆向持仓 → reduce-only 平仓意图（类别定向、排序、限量、幂等键）。
- `event_driven/stat_baseline.py` / `event_llm_reasoner.py` / `direction_fusion.py`：统计基线公式、受约束 LLM 三重校验（schema/引用/数值，超时/限额/缓存降级）、矩阵×基线×LLM 三方融合（含冲突与影响限幅）。
- `event_driven/abc_replay.py` + `scripts/replay_abc.py`：A/B/C 对照回放框架（Brier/命中率/误平成本 + Brier 改善 ≥5% 准入判定）；样本缺失直接报错，不造合成数据。
- `event_driven/abc_sample_builder.py` + `scripts/build_event_samples.py`：P1-7 样本回填（18 归档宏观事件过滤/去重 → 矩阵桶 → 历史同类 CAR + 20d zscore → 24h 前瞻标签；严格 as_of、无新 bar 丢样本、`llm=None`）。
- **P1-7 实跑结论**（窗口 2025-08-18→2025-11-15，2203 样本）：A Brier 0.4056 → B 0.3005（−25.9%），C≡B（`brier_gain_c_vs_b=0`）→ `llm_live_allowed=False`，LLM 维持解释/审计；结果存 `runtime/replay_abc_90d.json`、样本 `ml_data/event_samples_90d.jsonl`。
- `event_driven/regime_context.py`：复用 48 四态 + 40 美林象限，确认 2 日/最短 3 日平滑，输出强度乘数（risk_off 0.85 / overheat 0.95 / stagflation 0.90；crisis 0.65 按 D15 默认关闭）；`EVENT_GATE_REGIME=1` 时接入 gate runner。
- `event_driven/regime_matrix.py`：P1-8 相位覆盖矩阵——risk_off×easing 权益转跌（−1）、crisis×战争黄金转跌（−1）、crisis×easing 加密去杠杆（−2）；整桶替换 sign、后写覆盖先写，regime 缺失/降级/未知标签完全回退静态矩阵。`event_asset_matrix.class_directions/resolve_targets` 与 `news_event_source.NewsEventSource` 增加可选 `regime_context`/`regime_provider`，默认行为不变；`EVENT_GATE_REGIME=1` 时与 gate runner 共用同一 provider。
- `event_driven/timing_vol_gate.py`：P1-9 技术指标 → timing/vol advisory——ATR 分位分级（high ×0.7 / extreme ×0.5）、追高抑制（momentum_z≥2 或 |dist_to_ma|≥3% → delay）；只写 `components["timing_vol"]`，不改 direction/targets；54 证据优先、本地 K 线纯函数兜底、缺失 FAIL-OPEN；`EVENT_GATE_TIMING=1` 时注入默认 provider。
- `event_driven/weight_calibration.py` + `scripts/calibrate_weights.py`：P1-9 权重先验与月度滚动校准——`direction_fusion` 0.4/0.4/0.2 与 `stat_baseline` 0.5/0.3/0.2 降为可覆盖先验；滚动拟合 + λ=0.15 收缩 + 边界裁剪 + 样本外 Brier ≥5% 接受门槛，产物 `runtime/weight_prior.json`。实跑 2203 样本：Brier 0.340008→0.306709（gain 9.79%）→ accepted，融合权重转为 matrix 0.23 / stat 0.57 / llm 0.20。
- `event_driven/close_intent.py` + 22 `EventVetoCloseExecutor`：REVIEW P1-6 单轮敞口比例限流——`enumerate_close_intents` 新增 `max_notional_ratio=0.30`（单轮名义 ≤ 总敞口 30%）与 `hard_cap=10`，至少平一笔避免死锁；22 默认启用，P1-11 `execution_hint` 仍可进一步收紧计数。新增 5 条 29 测试 + 1 条 22 测试。
- `event_driven/m1_model.py` + `scripts/train_m1.py`：SPEC P2-1/P2-2 轻量模型管线——事件级 70/15/15 + embargo 5 天切分、7 特征（矩阵/统计/z/事件与类别编码）、LightGBM + 等渗校准、M0/M1 Brier 对照、manifest_hash；样本门槛 <500 事件拒绝训练。新增 5 条测试。
- `event_driven/abc_sample_builder.py` + `event_driven/m1_model.py`：P2-2 特征扩展与双周期评估——新增 vol20/mom20/ma_dist/dd60/xs_dispersion（共 12 维）；24h 命中 49.55%（基准率 edge −18.2%）、4h 命中 51.9%（edge −1.0%），均未过 55% 门槛 → `shadow_allowed=False`，继续 M0；4h 产物在 `models_4h/`。
- `event_driven/abc_sample_builder.py` + `scripts/build_event_samples.py`：P2-1 双前瞻——新增 `--horizons 4,24` 与 `forward_return_4h/24h` 字段（`forward_return` 仍为 24h 主前瞻）；365 天回填得 7066 样本 / 1244 个有标签事件。`scripts/train_m1.py` 实跑：Brier M0 0.44285 → M1 校准 0.279834，但常数基准率 Brier 0.249724（edge −12.1%）、命中率 50.45% → `shadow_allowed=False`（无方向 edge，不进入 shadow）；产物 `models/event_model_v1.txt` + `model_manifest.json`。新增 1 条双前瞻测试。
- `event_driven/evidence_features.py` + `--with-evidence`：P2-2 接入 54 证据能力（D-A05/A04/A07/J05/E04/E02/G09）生成 8 列特征（z/分位/回撤/周期能量/事件研究 CAR/条件分位/波动缩放/可用数）；证据序列按日取最后收盘并截最近 420 根，严格 `as_of`、缺失 FAIL-OPEN；修复 `event_evidence_pack` 的 D-G09 入参缺失（此前 `vol_linkage` 恒 `missing_inputs`）。365d 回填 7066 样本 / 1244 事件，证据覆盖 98%+（usable_n 均值 6.98）；20 维 M1 实跑：24h Brier 0.278891 vs 基准 0.249724（edge −11.7%）、命中 52.17%；4h 0.262862 vs 0.249643（edge −5.3%）、命中 51.89% → 两周期仍未过 55% 门槛，`shadow_allowed=False`、`live_allowed=False`，继续 M0。新增 18 条测试。
- `scripts/calibrate_news_threshold.py`：阈值网格回放与误触发/抖动统计。
- 22 `event_veto.py` / `event_veto_close.py`：网关门禁消费 + 平仓执行器（撤 SL/TP、提交前复核、5min 幂等、失败重试、`event_gate_closes.jsonl` 留痕与飞书告警）。
- 47 `execution_rights.json` 注册 `event29_gate`（open=false, close_only=true）；15 `monitoring.yaml` 增加 veto 三项心跳（state P1 / audit P2 / closes P2）。

### 新增（文档）
- `docs/RESEARCH-传统金融事件驱动与周期波动-v0.1.md`：事件驱动四要素、政策底/市场底实证（中位 58 交易日）、周期相位、波动与联动、架构评估（7/10）及 P0/P1/P2 改造清单。
- `docs/CALIBRATION-news-threshold-v0.1.md`、`docs/SAMPLE_SURVEY-90d.md`。

### 测试
- 新增 271 条（P0 92 + P1 179，P1 含 P1-7 样本回填 13、P1-8 regime 矩阵 15、P1-9 timing/vol 与权重校准 27、P1-10 补 1、P1-11 vol/linkage 14、REVIEW P1-4 2、REVIEW P1-6 5、REVIEW P2-2 6、P2-1/P2-2 M1 管线 6）全部通过；22 侧平仓执行器新增 3 条亦通过；全量套件仅 `test_pulse_elasticity_trend_follow` 为存量无关失败。

### 关联 SPEC
- `SPEC-29二层门禁与新闻驱动-v0.1.md`（唯一事实源）

## [1.0.0] - 2026-10-04

### 新增
- 🎉 **独立子交易系统迁移**：从 `23-四层闭环自进化交易架构/dreambuddy_evolution/engines/` 迁出至 `29-事件驱动策略系统/`，成为独立子交易系统（与 BCRM2.0、BDSM 平级）
- 📁 建立标准目录结构：`event_driven/` 核心包 + `tests/` + `docs/` 五文档标准
- 📝 补建五文档：README / ENGINEERING_INDEX / TECHNICAL_DESIGN / API_SPEC / CHANGELOG
- 🔗 `event_driven/__init__.py` 统一导出所有公开 API

### 变更
- 生产消费者 `kline_event_handler.py` / `backtest_macro_event.py` import 路径更新为 `event_driven.*`
- 23 号原位置保留 4 个 re-export shim 兼容层（向后兼容）
- 23 号 `conftest.py` 添加 29 号目录到 sys.path

### 测试
- 114 测试全部通过（迁移后验证）
- 23 号全量回归零失败

### 迁移文件清单
| 原位置 | 新位置 |
|--------|--------|
| 23/.../engines/event_driven_strategy.py | 29/event_driven/event_driven_strategy.py |
| 23/.../engines/conviction_scorer.py | 29/event_driven/conviction_scorer.py |
| 23/.../engines/event_dominance_controller.py | 29/event_driven/event_dominance_controller.py |
| 23/.../engines/event_case_library.py | 29/event_driven/event_case_library.py |
| 23/tests/test_event_*.py (3个) | 29/tests/ |
| 23/dreambuddy_evolution/tests/test_event_signal_contract.py | 29/tests/ |
| 23/dreambuddy_evolution/tests/test_phase3_event_driven_upgrade.py | 29/tests/ |

### 关联 SPEC
- SPEC-事件驱动策略独立化-共享事件层与弹性约束.md v1.2（定位：独立子交易系统）
