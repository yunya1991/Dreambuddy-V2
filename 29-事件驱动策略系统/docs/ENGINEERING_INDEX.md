# 事件驱动策略系统 — 工程索引

> **版本**：v2.3 | **更新日期**：2026-12-05
> **模块定位**：主神经网络（42/50）的二层风控门禁 + 逆向平仓执行者（不再独立开仓）
> **事实源**：`docs/TECHNICAL_DESIGN.md`（唯一统一技术文档）；SPEC/RESEARCH 仅作设计决策与实验记录
> **状态**：SPEC v0.1 已评审；P0 全部 + P1-1~P1-11 已落地（P1-7 90d 回放完成：LLM 未准入；P1-8 regime 覆盖；P1-9 技术指标仅 advisory + 权重先验校准；P1-11 vol/linkage 驱动分批与限额）

## 1. 模块概览

事件驱动策略子交易系统：v1.0 为独立开仓子系统；**v2.0 改为主神经网络（42/50）的二层风控门禁 + 逆向持仓平仓执行者**，专注离散单点宏观事件与 `news_shock` 的冲击响应。

## 1.1 v2.0 已落地模块（2026-11-30）

| 文件 | 职责 |
|------|------|
| `event_driven/event_asset_matrix.py` | 39→canonical 归一、sub_type 推断、20 canonical × 12 桶 sign 矩阵、scope 路由 |
| `event_driven/event_prefilter.py` | 事前过滤：tier 策略/来源门/veto 语义、`attach_polarity`、`prefilter_row` 读取样本极性 |
| `event_driven/event_consistency.py` | 事件极性 `event_polarity`、`type_polarity_consistency`/`polarity_market_consistency`、`direction_bias`、动作语义 |
| `event_driven/event_signal.py` | `event_signal.v1`（29→42→50）：方向/分量/有效期/半衰期，原子写 `runtime/event_signal_state.json` |
| `event_driven/event_signal_publisher.py` | 运行期发布者（2026-12-02）：每轮 `run.py gate` 落盘 VetoState 后投影为逐标的 `event_signal.v1`，原子写 `runtime/event_signal_state.json` 供 42 优先消费；FAIL-OPEN、不改方向 |
| `event_driven/newsflash_weights.py` | 39 `newsflash_weights.jsonl` 只读适配：按 `record_id` 附加权重/核验/政策情绪，FAIL-OPEN |
| `event_driven/news_event_source.py` | 新闻按类别聚合方向/脉冲强度，输出 `NewsTrack`（含 `sector_targets`/`symbol_targets`）与 `news_sentiment_score` |
| `event_driven/sector_map.py` | 赛道层：半导体链 5 赛道、事件→赛道识别、赛道→core 映射、独立强度/阈值（SPEC-29 赛道层） |
| `event_driven/news_writeback.py` | 情绪回写 `kline_data`（仅命中桶覆盖，FAIL-OPEN） |
| `event_driven/event_gate_runner.py` | VetoState schema 1.1、0.75/0.55 滞回、原子写、审计 JSONL、激活通知；target 含 `tech_confirm` 审计标签（shadow，不改执行） |
| `event_driven/veto_reader.py` | VetoState 只读消费（fresh/hold、mode=live、方向冲突，FAIL-OPEN） |
| `event_driven/close_intent.py` | 50-NN 逆向持仓 → reduce-only 平仓意图（排序/限量/幂等键） |
| `event_driven/stat_baseline.py` | 证据包 → 统计基线分数（CAR/t 值/前瞻分位/z 分位） |
| `event_driven/event_llm_reasoner.py` | 受约束 LLM：触发范围、三重校验、超时/限额/缓存降级 |
| `event_driven/direction_fusion.py` | 矩阵 × 统计基线 × LLM 三方融合（冲突降级、影响限幅） |
| `event_driven/abc_replay.py` | A/B/C 对照回放（Brier/命中率/误平成本 + LLM 准入判定） |
| `event_driven/abc_sample_builder.py` | P1-7 样本回填：宏观过滤/去重、历史同类 CAR + 20d zscore、严格 as_of、无新 bar 丢样本；可选 `evidence_provider`/`micro_provider`/`dal_provider` 挂接证据、微观与 19-DAL 特征 |
| `event_driven/dal_features.py` | P0 19-DAL 点位特征：funding z / 多空比分位 / OI 7d / 爆仓不平衡 / fedwatch 三概率 / cpi-nfp-ppi surprise + `dal_available_n`；严格 as_of，缺失 FAIL-OPEN，暂未入 M1 |
| `event_driven/technical_confirm.py` | 事件后技术确认：`impact_confirmed` / `direction_confirmed` / `timing_ok` / `market_direction` 全部落地（时效=滞后≤2h 且前 3h 未衰竭）；研究口径仅覆盖 XAU/BTC/NVDA，FAIL-OPEN |
| `event_driven/evidence_features.py` | P2-2 54 证据 → M1 特征：7 能力 8 列（z/分位/回撤/周期能量/事件研究 CAR/条件分位/波动缩放/可用数），as_of 严格截断，缺失 FAIL-OPEN |
| `event_driven/regime_context.py` | 48 四态 + 40 象限的确认/平滑与强度乘数（复用不重算） |
| `event_driven/regime_matrix.py` | P1-8 相位覆盖：risk_off/crisis 下的整桶方向翻转，缺失回退静态矩阵 |
| `event_driven/timing_vol_gate.py` | P1-9 技术指标 → timing/vol advisory（ATR 分位/追高抑制/执行倍数），不产方向票 |
| `event_driven/weight_calibration.py` | P1-9 权重先验：滚动拟合 + 收缩 + 样本外 Brier 接受门槛 |
| `event_driven/vol_linkage.py` | P1-11 vol_state/linkage → 分批/限额节奏（β/ρ 不显著只收紧） |
| `event_driven/audit_rotation.py` | REVIEW P2-2 审计按周归档、保留 180 天 |
| `event_driven/m1_model.py` | P2-1/P2-2 M1 管线：事件级切分 + LightGBM + 等渗校准 + 样本门槛 + 基准率校验（30 维含事件强度/54 证据/跨资产；2026-12-02 `shadow_allowed=false`，保持训练态） |
| `event_driven/m1_challenger.py` | P2-5 固定挑战者 logreg_l1：只在 valid 与 LightGBM baseline 比较，test 仅记录一次，不落盘 |
| `event_driven/veto_shadow.py` | P2-4 veto 级对照：规则/模型 would_block/would_close + 拦截胜率/误拦率/净收益 |
| `scripts/train_m1.py` | P2-2 M1 训练 CLI（<500 事件拒绝训练） |
| `scripts/retrain_m1_monthly.py` | P2-4 周度检查 + 增量重训：valid 选变体、挑战者对照、veto 经济准入、manifest 双门禁 |
| `scripts/experiments/exp_29_model_zoo.py` | P2-5 模型族对照：dummy/m0/logreg/lightgbm/extratrees/xgboost，expanding walk-forward |
| `scripts/experiments/exp_29_dal_feature_gain.py` | P0 消融：4 扩张窗 + embargo，positioning 按 `crypto_l1l2` 适用桶、fedwatch/macro 按全样本计覆盖率；各族独立判定 |
| `scripts/experiments/exp_29_macro_veto.py` | 宏观 surprise 4H veto 经济验收：规则 vs baseline M1 vs M1+macro；block/close 净收益对照 |
| `scripts/experiments/exp_29_technical_confirm.py` | 技术确认过滤预注册实验：MA20 + 量能 1.5×，仅确认时 veto；门禁 G1 命中率 ≥3/4 窗、G2 总净收益 ≥ 规则、G3 覆盖 ≥20% |
| `scripts/calibrate_weights.py` | P1-9 权重校准 CLI（月度可挂 cron） |
| `scripts/calibrate_news_threshold.py` | 新闻阈值网格回放与误触发/抖动统计 |
| `scripts/replay_abc.py` | P1-7 回放 CLI（样本缺失即报错，不造数据） |
| `scripts/build_event_samples.py` | P1-7 样本回填 CLI（18 归档 + 本地价格 → JSONL + coverage；支持 `--sentiment-backfill` / `--with-newsflash-weights`） |
| `scripts/backfill_archive_sentiment.py` | 离线情绪回填：9 域 FinBERT 批量打分归档标题，去重/分块/断点续跑，产出 `*.sentiment.jsonl` |
| `scripts/experiments/exp_29_direction_bias_gain.py` | P3 方向增强评估：baseline vs `direction_bias` 的命中率/增量收益/误翻转率/矛盾解决率 |

### 1.2 数据接入（19-DAL，规划见 TECHNICAL_DESIGN §7.1）

| 入口 | 用途 |
|------|------|
| `dreambuddy_dal.get_market_macro_repo()` | 宏观/仓位/跨市场/情绪：读 `mm_metrics`（`query_metric_by_time` / `query_latest_metric`）；29 侧统一入口 `event_driven/dal_features.py`（显式 `backend="sqlite_unified"`） |
| `dreambuddy_dal.get_prediction_market_repo()` / `get_prediction_market_query_service()` | 预测市场：`pm_markets/outcomes/candles/links` 只读查询 |
| `9-基本面分析/dal_snapshot_provider.py` | 字段映射参考（etf_flow/stablecoins/positioning/macro/intermarket/onchain/sentiment），29 复用不重造 |
| 现状债务 | 价格序列仍读 `kline_data`/CSV；`cpi/nfp/ppi` actual/forecast/surprise 已由 19 回填（80 次发布/399 行） |

### 1.3 宏观事件链路（2026-12-05，M-A0~M-B0 + 日历闭合批）

| 文件 | 职责 |
|------|------|
| `event_driven/macro_calendar_source.py` | 读 19 `mm_events`；`_TYPE_ALIASES` 归一（含 boj/ecb/auction/retail→retail_sales/gdp）；不编造 consensus，FAIL-OPEN |
| `event_driven/macro_window_tracker.py` | 窗口阶段：pre_event/hard_veto/release/press_conf/repricing/post_event |
| `event_driven/rate_expectation_chain.py` | 方向三态 + confidence + `chain_trace`；`FIELD_DRIVEN_POST_EVENTS={boj,ecb,auction}` 事后字段驱动前置通道；`jev_abstain` 弃权 |
| `event_driven/macro_event_source.py` | `evaluate_gate_view` 契约（view/component/open_block） |
| `event_driven/macro_dal_context.py` | `event_type`→`mm_metrics` 字段注入（全可选默认 None，FAIL-OPEN） |
| `event_driven/jev_adjudicator.py` | Phase C 裁决 AI 审核员（DeepSeek 可插拔；shadow-only，失败回退基础链路） |
| `29/scripts/calibrate_macro_gate.py` | M-B1 历史回放标定（surprise_z→方向→前向收益→阈值网格） |
| `18/.../collectors/tradefin/official_release_calendar.py` | Census/BEA/BOJ/ECB 官方日历（独立 JSONL → 19 backfill；`official-calendar.timer`） |
| `19/scripts/sync_events_to_dal.py` | JSONL→mm_events；窗口 DELETE 豁免 `treasury/official_calendar`；`derive_auction_events` |
| 测试 | `29/tests/test_macro_field_driven_events.py`、`test_macro_dal_context.py`、`test_scenario_lab.py`、`test_calibrate_macro_gate.py`、`test_jev_adjudicator.py`；`19/tests/test_sync_auction_derive.py`；`18/tests/test_official_release_calendar.py` |

## 2. 核心文件

| 文件 | 职责 | 行数 |
|------|------|------|
| `event_driven/event_driven_strategy.py` | EventDrivenStrategy + EventDrivenTrader + EventSignal + compute_impulse | ~1250 |
| `event_driven/conviction_scorer.py` | ConvictionScorer 6 因子置信度评分 | ~300 |
| `event_driven/event_dominance_controller.py` | EventDominanceController 主导控制 + 降档安全 | ~400 |
| `event_driven/event_case_library.py` | EventCaseLibrary FOMC 案例库 + 自学习 | ~350 |

## 3. 公开 API

### 3.1 策略核心

| 类/函数 | 说明 |
|---------|------|
| `EventDrivenStrategy` | 5 维评分策略引擎 |
| `EventDrivenTrader` | 独立子交易系统执行器 |
| `EventSignal` | 事件信号契约（frozen dataclass） |
| `compute_impulse(event_type, days_since, strength)` | 单点脉冲指数衰减函数 |
| `neutral_event_signal()` | 中性信号工厂 |

### 3.2 置信度

| 类 | 说明 |
|----|------|
| `ConvictionScorer` | 6 因子加权置信度评分 |
| `ConvictionResult` | 评分结果（含 filter_level / position_params） |

### 3.3 主导控制

| 类 | 说明 |
|----|------|
| `EventDominanceController` | 宏观事件主导控制器（双层门控 + 降档） |
| `DominanceDecision` | 主导控制决策 |

### 3.4 案例库

| 类 | 说明 |
|----|------|
| `EventCaseLibrary` | FOMC 事件案例库（检索 + 统计 + 学习） |
| `EventCase` | 单个事件案例 |

## 4. 关键常量

| 常量 | 说明 |
|------|------|
| `PHASE_THRESHOLDS` | 阶段动态信号阈值（pre/event/repricing） |
| `EVENT_IMPULSE_TAU` | 事件脉冲 e-folding 时间常数 τ（fomc=3.0, cpi=2.0, nfp=1.5, ppi=1.0 天；t=τ 保留 36.8%） |
| `PHASE_POSITION_MULT` | 阶段仓位乘数 |
| `ELASTICITY_TREND_FOLLOW/MEAN_REVERT/NONE` | 弹性系数常量 |

## 5. 测试

| 测试文件 | 覆盖 |
|----------|------|
| `tests/test_event_driven_strategy.py` | EventDrivenStrategy 5 维评分 |
| `tests/test_event_signal_contract.py` | EventSignal 契约 + EventDrivenTrader |
| `tests/test_phase3_event_driven_upgrade.py` | Phase 3 升级（脉冲/阈值/5维修订） |
| `tests/test_event_case_library.py` | EventCaseLibrary |
| `tests/test_event_dominance_controller.py` | EventDominanceController |
| `tests/test_event_asset_matrix.py` | v2.0 矩阵：canonical/sub_type/12 桶/MACRO 广播/个股不外溢；v2.1 新增 5 类与 macro 子类 |
| `tests/test_event_prefilter.py` | 事前过滤：tier 单调性/来源门/入选/veto 语义/极性附加 |
| `tests/test_event_consistency.py` | 极性归一/两个一致性/动作语义/`direction_bias` 不反向 |
| `tests/test_event_signal.py` | `event_signal.v1`：字段/跳过规则/收缩不翻转/半衰期/批量去重/原子写 |
| `tests/test_newsflash_weights.py` | 39 权重：加载/关联/缺失 FAIL-OPEN |
| `tests/test_news_event_source.py` | v2.0 新闻聚合：方向/强度/去噪/作用域/情绪回写 |
| `tests/test_sector_map.py` | 赛道层：11-30 原文、仅 peer、无主体、credibility、极性、过期、注册表裁剪、阈值 |
| `tests/test_sector_veto.py` | 赛道层门禁：三层判定、阈值边界、冲突放行、shadow、过期、schema 兼容、runner 落盘 |
| `tests/test_news_writeback.py` | v2.0 回写：命中桶覆盖、无 target 保留、缓存、FAIL-OPEN |
| `tests/test_event_gate_runner.py` | v2.0 VetoState：schema/滞回/原子写/损坏与过期容错/审计 |
| `tests/test_tech_confirm_tag.py` | `tech_confirm` 审计字段：仅写标签、不改方向/强度；无可信数据时 confirmed=null |
| `tests/test_regime_matrix.py` | P1-8 regime 覆盖：跨 regime 反向/危机黄金/缺失回退/规则顺序/新闻集成 |
| `tests/test_timing_vol_gate.py` | P1-9 timing/vol：分级/追高抑制/K线兜底/证据映射/runner 审计不改 targets |
| `tests/test_weight_calibration.py` | P1-9 权重：先验/收缩/Brier/接受门槛/持久化/融合与基线覆盖 |
| `tests/test_vol_linkage.py` | P1-11 节奏：波动分级/不显著只收紧/证据映射/runner execution_hint |
| `tests/test_audit_rotation.py` | REVIEW P2-2 审计归档：周切分/超期丢弃/坏行保留/幂等 |
| `tests/test_m1_model.py` | P2-1/P2-2 M1：样本门槛/特征/防泄漏切分/端到端/manifest |
| `tests/test_m1_challenger.py` | P2-5 挑战者：样本门槛/valid+test 指标/事件特征映射 |
| `tests/test_retrain_veto_gate.py` | P2-4 veto 准入门禁：低于规则拒绝/经济达标放行/覆盖不足与平仓失败 |

**测试结果**：P1-8/P1-9/P1-11/REVIEW P1-4/P1-6/P2-2/P2-1/P2-2 新增 76 条全部通过（22 侧平仓新增 3 项亦通过）；全量套件仅 `test_pulse_elasticity_trend_follow` 为存量无关失败（2026-11-30）。

## 6. 依赖关系

### 内部依赖
- 4 个核心文件均为纯标准库依赖，无相互 import

### 外部消费者
- `23-四层闭环自进化交易架构/dreambuddy_evolution/engines/kline_event_handler.py` — 路径发现层注入事件路径
- `23-四层闭环自进化交易架构/dreambuddy_evolution/scripts/backtest_macro_event.py` — 回测脚本
- `23-四层闭环自进化交易架构/dreambuddy_evolution/adapters/data_pipeline.py` — v2.0 可选调用 `news_writeback`（无 target 时保留 SentimentBridge 原值）

### 兼容层
- `23-四层闭环自进化交易架构/dreambuddy_evolution/engines/` 下保留 4 个 re-export shim，向后兼容

## 7. 迁移记录

2026-10-04：从 `23-四层闭环自进化交易架构/dreambuddy_evolution/engines/` 迁出至本目录，成为独立子交易系统。
2026-11-30：v2.0 二层门禁改造；落地 `event_asset_matrix` / `news_event_source` / `news_writeback` / `event_gate_runner`，v1.0 `EventDrivenTrader` 开仓链路废弃（仅保留只读评估）。

## 8. 三环训练与四维辅证（2026-12-23 起）

- 契约：[SPEC-29-三环训练与四维辅证契约-v0.1.md](./SPEC-29-三环训练与四维辅证契约-v0.1.md)；三图 `DESIGN-29-three-ring-aux-{arch,data}.md` / `-frontend.html`；PLAN `PLAN-20261223-三环训练与四维辅证-P0-v0.1.md`。
- **T1 对拍结论（2026-12-23）**：`64-模型训练体系/scripts/close_loop.py --bundle` 与 `ring_output.v1` **不兼容**。实测退出码 1、报 `bundle 缺字段: exp_id`；`64/pipeline/loop.py::close_loop` 必填 `exp_id / run_id / hypothesis / change_type / domain / model_id / tier`，且需 `win_rate`（数值）与 `pairs`（非空）；台账必填 `exp_id / run_id / hypothesis / change_type / verdict / conclusion`（`LEDGER_REQUIRED`）。
- 处置：29 侧写 `to_bundle(ring_output) -> dict` 纯函数做字段翻译（`exp_id`←`run_id`、`model_id`←`artifact_uri` 的模型名、`tier`←固定 `2`、`win_rate`←`metrics.paired_win_rate`、`pairs`←`metrics.by_window` 成对结果、`candidate/baseline`←`metrics`），**不新增第二套契约、不修改 64**。
