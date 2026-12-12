# 23-四层闭环自进化交易架构 — 变更日志

> **版本**: v1.58 | **更新日期**: 2026-12-12
> **定位**: 模块级变更日志，对齐 [DOC_STANDARD.md](../../0-系统文档管理/1-规范体系/DOC_STANDARD.md)

---

## [v1.58] - 2026-12-12 (八维 C2 情绪/叙事扩容：面板解耦 + DVOL 回填 + 榜单 6 因子)

### 变更

- **T0 面板/矩阵解耦**：新增 torch-free [panel_extra_factors.py](../dreambuddy_evolution/feature_layer/panel_extra_factors.py)；[registry.py](../dreambuddy_evolution/feature_layer/registry.py) 新增 `load_panel_metrics()`，`_build()` 分别展开 P0（36 条，逐字节冻结）与 extras；extras 强制 `candidate_eligible=False`。**交叉注意力 36 列宽度、ckpt、`build_factor_head_mask` 零改动**。
- **C2 注册 8 因子**（`dvol_btc` / `opt_put_call_oi_ratio` / 6 个榜单因子）：processing/day_agg/semantics/结构锚同 commit 落地；快照类按 C1 模式 `min_calendar_days=1` + `warming_up(<90d)`，`dvol_btc` 维持 250 天。
- **口径断点（本日起独立成序列）**：① `deribit.options` 新增 **OI 加权** `opt_put_call_oi_ratio`（旧 `put_call_ratio` 保留一轮观察，且修正了「'C' in 'BTC-...'」把全部合约误判为 call 的计数 bug）；② `web3_market` 新增 `web3_*` 6 指标基于**剔除代币化股票**后的 crypto 子集，**既有 L4_meme 5 指标逻辑一行不改**（40 域温度口径连续）。
- **数据源**：Deribit `get_volatility_index_data`（免费，2021-03-24 起）新增 `route=dvol` 采集（每已收盘 UTC 日 1 条 EOD）与 24h 调度；新增 [backfill_deribit_dvol.py](../../scripts/backfill_deribit_dvol.py)（分段 ≤1000 行、幂等、`--dry-run`）。
- **语义契约**：8 因子登记；`dvol_btc`/`opt_put_call_oi_ratio`/`vix` 进 `vol_fear` 竞赛组，榜单三因子进 `smart_crowd`——竞赛组内按敏感度分配价值，禁止同权重复计权。

### 验证

- 新增 `test_panel_registry_decoupling.py`（P0 指纹逐字节 + mask 36 + extras 隔离 + torch-free parity）、`test_c2_extra_factors.py`（1 天门槛 / warming_up / no_data）、`test_backfill_dvol.py`（幂等 / dry-run / EOD / 前缀不变）、18 域 `test_deribit_dvol_collector.py` 与 `test_binance_web3_aggregator_c2.py`。
- `python3 -m pytest dreambuddy_evolution/tests/feature_layer -q` 全绿；健康矩阵由 35 → **43** 条（新增 8 条 extras）。
- 未做：T7 云端回填（需授权）、T8 前端验收（依赖 T7 真实数据）。

---

## [v1.57] - 2026-12-12 (方案A：杠杆口径对齐 3x)

### 变更

- `entry_loop._DEFAULT_CONFIG.leverage` 5→**3**，与 40 `leverage_cap=3.0`、22 `MAX_LEVERAGE=3` 三处一致（此前三处分别为 5/2/3，实际生效被 40 压到 2）。口径 A 下 leverage 不参与配额计算，仅影响保证金占用与探索币种保证金上限。

---

## [v1.56] - 2026-12-12 (40 caps 口径 A 落地：配额去杠杆 / 分类 SSoT / bias 地板)

### 变更

- **口径 A（用户确认）**：40 `caps.pct` = 占账户权益的**名义**比例。[entry_loop.py](../dreambuddy_evolution/execution/entry_loop.py) `_apply_quota` 的 `build_quota_plan` 改为 `leverage=1.0` + 单类归一 `{cls: 1.0}`，即 `quota[cls] = 权益 × per_class_pct`，**不再 × leverage、不再 × per_class_allocation 权重**。云端样例：crypto 配额 1095U（2741×5×20%×0.4）→ **548U**（2741×20%），与 13/22 同口径。
- **资产分类 SSoT**：[asset_class_mapper.py](../dreambuddy_evolution/engines/asset_class_mapper.py) `get_coarse_class` 优先读 22 `config/live_symbols.json`，修复 NFLX/ARM 等美股被误判为 `crypto_usdt`（从而套用 crypto 的 `direction_bias_range` 与配额）。本域硬编码集合降级为注册表未收录标的的兜底。
- **bias 地板保护**：[asset_class_quota.py](../dreambuddy_evolution/adapters/asset_class_quota.py) 仅「天棚 room 不足」才 `blocked`；纯 `direction_bias` 缩放压到地板以下不再硬拦，改由 `_apply_quota` 按「地板优先」抬回最小可下单名义（前提 room 容得下）。修复 NFLX `elastic_room=197.9U < 200U` 这类 0.4% 差额拒单。
- **死锁可观测**：`per_class` 配额 < 单笔最小名义时输出 `[DEADLOCK]` WARN（同 cls+配额只报一次）。

### 验证

- 新增 `tests/test_quota_semantics_a.py`（6 条）：分类 SSoT、配额无杠杆/无权重、room 钳位、死锁告警、bias 地板抬回。
- `tests/test_asset_class_quota.py` / `test_macro_elastic_constraint.py` / `test_macro_constraint_adapter.py` / `test_evolution_entry_loop.py` 全绿（72 passed）；并修正 2 条与代码漂移的旧地板用例（400U → 实际 200U）。

---

## [v1.55] - 2026-12-11 (八维数据层夯实：C3 覆盖 0.29→0.995 / PIT 发布日历 / 健康端点与面板)

### 变更

- **Task 1 数据源矩阵冻结**：18 个 `insufficient_calendar_days` 因子在当前免费源 + 已注入 key 条件下**全部 `no_source`**，回填候选集为空（long_short_ratio 差 44 天但 OKX 180d/Binance 30d 均不够；CoinGlass/CoinGecko key 未注入；feargreedchart 无历史端点；新闻库仅 31 天）。矩阵见 [DATASOURCE-20261211-八维因子历史源矩阵-v0.1.md](./DATASOURCE-20261211-八维因子历史源矩阵-v0.1.md)。SPEC 4 条 Assumptions 全部证伪并降级留痕。
- **Task 4 PIT 发布日历**：19-DAL 新增 `mm_metric_release_calendar`（DDL 唯一 owner 为 `implementations/sqlite_unified/vintage.py`，幂等 `upsert_release_calendar`）；`backfill_macro_release_calendar.py` 走 FRED ALFRED vintage（`alfred_vintage` / `alfred_vintage_tz8`）与 `observed_ingest` 三分支；`panel_source` / `health_matrix` 按 `(sub_category, metric_name, timestamp)` 左连接 `release_ts`+`vintage`（**全有或全无**，缺一点即整因子退回 pit_unsafe）；`materializer` 的 PIT 判据由 `release > 0` 改为不变量 `release >= timestamp`（允许 1970 前负值）；`export_factor_panel` 整表镜像日历到面板库。
- **Task 5 C3 覆盖率**：新增 [backfill_c3_coverage.py](../dreambuddy_evolution/scripts/backfill_c3_coverage.py)，用 blockchain.info charts `sampled=false` 全量日序列**只补 UTC 缺失日**（同日任意时刻已有观测即整天跳过；不覆盖既有值、不插值），经 19-DAL `upsert_metric` 写入、`--dry-run` 先行、幂等。coverage：active_addresses 0.2929→**0.9953**、tx_count_24h 0.2943→**0.9995**、hashrate 0.2941→**0.9995**（根因是旧采样每 ~4 天 1 点，不是历史太短）。
- **Task 6 后端健康端点**：新增 `/api/visual/eight-dim/health` + [visual_eight_dim_health.py](../../3.1-FRONTEND/scripts/visual_eight_dim_health.py)，元数据-only（不构建完整投影），torch-free（`health_matrix` 强制 registry 走 AST、取数走 `source_policy`），带磁盘缓存；返回 35 因子 status/coverage/age/pit/degenerate/vvs/first/last + 血缘。
- **Task 7 前端健康面板**：新增 `EightDimHealthPanel`（6 汇总卡 + 8 维分组表格 + 六档严重度配色 + 缺口天数 + 下钻），`EightDimBoard` 增加「图表视图 / 健康矩阵」Tab 切换。

### 验证

- Python：`tests/feature_layer` **239 passed**（新增 `test_pit_release_calendar.py` 16、`test_c3_coverage_backfill.py` 7）；19-DAL `test_release_calendar.py` 3 passed；`ruff`/`black` clean。
- 前端：`EightDimBoard` + `EightDimHealthPanel` + health route **17 passed**；`tsc --noEmit` 0 error；`pnpm build` 成功。
- **云端生产（2026-12-11，SHA `8502774fd0`）**：写前备份 2 份 19G → C3 实写 13830 行（复跑 0 增量）→ PIT 日历实写 17345 行（复跑 `inserted=0/unchanged=17345`）→ 面板重导 `2167780` 行且 `release_calendar=17345` → 复审计 **pit_unsafe=0**、`available=16 / stale=1 / unavailable=18`、C3 三因子 coverage 达标。
- 端点：`/api/visual/eight-dim/health` 200 / 0.28s（3001+3002），`ok=true, n=35`；`/api/visual/overview` 热态 0.12s / 200。

### 未闭环

- `available` 仍为 17（16 available + 1 stale）：Task 2/3 候选集为空，18 个无源因子按矩阵诚实保持 `unavailable`，自愈日期见矩阵 §2（2027-01~2027-07）。
- `C7 stablecoin_total` 处于 stale（3.15 天未更新，采集器滞后，与本阶段改动无关）。
- `com.dreambuddy.dbsync` 本地快照未同步（本地磁盘剩余不足）；八维页截图验收需登录态人工补充。

---

## [v1.54] - 2026-12-10 (八维图表 WP-R3–R5：完整时序分页 / 主副图重构 / 确定性复核)

### 变更

- **门禁解除**：用户裁决「先启动 R3–R5」，解除 PLAN §10「L1–L3 可解释、可复现前不启动」约束；R 系严格串行，逐 WP 独立提交，不改生产评分/`decide()`/训练/promote、不改 `_build_matrix`。
- **WP-R3 完整时序契约**：`projection.py` 移除 `_series_payload(730)` 静默截断，新增 `before/start/end/limit` 分页与逐因子 `series_meta`（`total_points/returned_points/has_more/next_before`，回显 `as_of/snapshot_id`）；序列按 t 升序去重、NaN→null，新增主图技术化序列 `transformed`；保留 `feature_method_id/feature_role/leader_asset/value_validation_status` 血缘。`visual_overview.py` 与 overview 路由透传分页参数、缓存键含全部分页参数；`limit=None` 供内部审计读取完整序列。
- **WP-R4 主副图表达**：`DimensionChart` 重构为主图 + dev 副图 + pct 副图，三图共享毫秒时间轴、`syncId` 十字光标与 `Brush` 缩放；仅 `state_validated/forward_validated_historical` 使用技术化序列，其余默认 raw 并按 `value_validation_status` 灰显说明；`raw 叠加` 开关；不同单位跨因子叠加阻断并可切换单位；覆盖/滞后/退化/价值状态徽标；`series_meta.has_more` 驱动「加载更早序列」并在 `EightDimBoard` 内按 t 去重合并、固定 `as_of/snapshot_id`。无真实 OHLC，全部 Line。
- **WP-R5 确定性复核**：审计脚本改为 23:59:59 UTC EOD 决策日历、前瞻收益从下一价格点起算、`limit=None` 读取完整序列；`pit_unsafe` 因子（cpi/ppi/fed_funds/us10y/dxy/vix）只展示不进入前瞻实证；保留 2026-12-09 基线，新增 post-R4 结果与前后对照。

### 验证

- Python：`tests/feature_layer` 全量通过（含新增 `test_wp_r3_series_pagination.py` 10 项：页边界/乱序去重/NaN 缺口/完整历史可达/固定快照/隔离白名单）；`ruff`/`black` 通过。
- 前端：`EightDimBoard.test.tsx` 6/6；`tsc --noEmit`、`eslint`、`next build` 通过；`check:boundary` 登记已上线的 `api/visual/pool` 基线后转绿。
- 审计：BTC 520 决策日、available 17（可实证 11）；dev@1d 正向且 q≤0.10 为 0 个、反向 4 个，按原样公开；报告见 `reports/20261210_eight_dim_btc_audit_post_r4/`。

### 未闭环

- 八维页截图验收包需登录态，未自动完成，已在审计报告列为人工待办。
- 已部署云端（SHA `45fbdf044e`，`BUILD_ID=CByTmGhhiu9vSaQpD2m72`）；分页新页冷启动需完整重建投影（实测 37–108s），存在触及 overview 60s 超时的风险，后续按 PLAN §5.5 增加完整投影缓存 + 分页切片快路径。

---

## [v1.53] - 2026-12-10 (代币池 v0.2.1 落地修订：TLT 真实价格 / 矩阵契约 / pool_only / stale / P3)

### 变更

- **TLT 语义裁决**：`visual_pool.ANALYSIS_SERIES_OVERRIDE` 将 G1 利率锚固定为 Nasdaq `TLT::close_usd` 真实价格，覆盖表与分析层一致生效；仅在价格序列整体缺失时回退 `DGS10::value` 且 `proxy=true`。`backfill_cross_asset_leaders.py` 新增 TLT 目标。
- **矩阵契约修复**：`beta_matrix` / `down_corr_matrix` 改为与 `corr_matrix` 同构的 `{"120": {symbols, matrix}}`，修复前端按窗口读取落空。
- **分析口径对齐覆盖表**：交易池 enabled 成员（BMNR/OKB/PUMP/SNDX/ZEC/SKHYNIX/SPCX）即使不在 40 域名单，也进入对应类内分析。
- **逐序列 stale**：member 新增 `last_date`/`age_days`/`stale` 与 `summary.stale_total`（阈值 5 日历日），覆盖表新增“陈旧”徽标；不篡改 `status`。
- **P3 后端**：类内 `pc1_explained` 与 `stability_windows`（60/250 vs 120 的 ARI）；跨类 `rolling_corr`（60 日/步长 5）与 `granger`（lag≤2，statsmodels 缺失时显式 `unavailable`，不伪造 p 值）。
- **扩池增量调度**：`backfill_cross_asset_leaders.py --recent-days 10` 加入 `dreambuddy-leader-prices.service`，覆盖非交易池研究资产。

### 验证

- `scripts/tests/test_visual_pool.py` 7/7 通过（新增 TLT 优先/回退、pool_only 入分析、stale、P3 字段断言）。
- `TokenPoolBoard.test.tsx` 3/3 通过；`tsc --noEmit` 通过。

### 未闭环

- C3 三档截图验收包待补；R3–R5 仍受 PLAN §10“L1–L3 可解释、可复现”门禁约束，未启动。

---

## [v1.52] - 2026-12-07 (ripple 源检测 C 方案：dir_match 软化 strict/soft 双模式 — 修复 P1-B ESS 单向)

### 变更

- **根因（P1-B ESS 单向）**：部署前快照 230 条带 `vol_threshold` 的事件中 `ess_top_direction` 100% = `long`、`ripple_is_source` 全 False、`ri` 仅 19% 非 0.50 —— `dir_match` 作为硬前置 AND，在 ESS top 恒 long（基因库 top combo 方向偏置）时把所有 short/R_down 有利的候选全部阻断，导致源检测近乎全死。瓶颈在 P1-B 不在 P1-A（P1-A `calibrate_vol_threshold` 上限 2.5 触顶时 is_source 也全 False，暂缓）。
- **C 方案：dir_match 从硬前置 AND 软化为加权条件**（`RippleEngine.detect_ripple_source_tagged`）：
  - `strict`（**默认**，现状不变）：`dir_mismatch` → 阻断，`blocked_reason="dir_mismatch"`，`is_source=False`。
  - `soft`（新）：`dir_mismatch` → **不阻断**，继续 A/C 路判定；但 C 路 `vol_proxy` 门槛由 `base × EVOLUTION_RIPPLE_VOL_PROXY_MULT(1.2)` 收紧为 `base × EVOLUTION_RIPPLE_DIR_MISMATCH_VOL_MULT`（默认 1.25）；新增返回字段 `dir_mismatch_penalty=True`，供下游 ri 打折 / tier 降级（第二阶段接线）。
  - FAIL-OPEN：`soft` 模式下 `ess_dir` 为空也不阻断（比 `strict` 空→全失败更合理）。
  - 未知 `EVOLUTION_RIPPLE_DIR_MATCH_MODE` 值 → FAIL-CLOSED 回退 `strict`。
- **阈值 env**：新增 `EVOLUTION_RIPPLE_DIR_MATCH_MODE`（`strict`/`soft`，默认 `strict`）、`EVOLUTION_RIPPLE_DIR_MISMATCH_VOL_MULT`（默认 `1.25`）、`EVOLUTION_RIPPLE_DIR_MISMATCH_RI_MULT`（默认 `0.6`）。
- **第二阶段落地（同版本）**：`kline_event_handler.on_kline_close` 消费 `dir_mismatch_penalty`——penalty=True 时对 `ripple_ri` 打 `EVOLUTION_RIPPLE_DIR_MISMATCH_RI_MULT` 折（clamp [0,1]），在与 `reflection_ri` 取 max 之前生效，使方向不一致的源降权并可能让出信号源；`dir_mismatch_penalty` 同步写入 return 与 N9 data（主路径 + 降级路径）。FAIL-OPEN：tagged 缺字段或 False 时不打折。`strict` 默认下 penalty 恒 False，整段逻辑不生效（零回归）。
- **上线策略**：先以默认 `strict` 部署收集 `dir_match=False` 占比与 `blocked_reason=dir_mismatch` 频率，量化 soft 能解锁多少事件后再切换；`_dir_mismatch_vol_mult` 默认 1.25 / `_dir_mismatch_ri_mult` 默认 0.6 均为初值，需生产数据验证松紧。
- 文档：`API_SPEC.md` §2.2 补 strict/soft 双模式契约、返回字段 `dir_mismatch_penalty` 及 ri 打折规则。

### 验证

- TDD（第一阶段 ripple_engine）：RED 新增 `TestDirMatchSoftMode`（7 个测试），确认 7 个全部正确失败（硬阻断 + 缺字段）；GREEN 最小实现后 `test_ripple_engine.py` 19/19 全绿（12 基线 + 7 新增）。
- TDD（第二阶段 kline_event_handler）：RED 新增 `TestDirMismatchRiDiscount`（4 个测试：penalty=True 默认 0.6 折 / env override 0.5 折 / penalty=False 不打折 / 缺字段 FAIL-OPEN 不打折），确认 4 个全部正确失败（未打折 + return/N9 缺字段）；GREEN 后 4/4 全绿。
- 回归：`test_ripple_engine.py` 19/19、`TestRippleSourceAttribution` 4/4、`test_output_schema`（加字段不破坏，`issubset` 断言）、`test_tight_coupling.py` 24/24 全绿；静态确认无调用方对 ripple/kline 输出做精确 dict 相等断言（变更纯加法，`strict` 默认行为字节级不变）。

### 未闭环 / 后续

- 本地 TDD 完成，待 `git push origin main`；**未部署云端**（等用户指示），`soft` 模式默认关闭。
- 待 VPN 恢复后拉部署后 `dir_match`/`blocked_reason` 分布，评估 soft 解锁事件量，再决定是否切 `soft`。
- 切 `soft` 后观察 `dir_mismatch_penalty=True` 的事件占比与 ri 打折对 tier/signal_source 的实际影响，验证 0.6 系数是否合适（env 可调，无需改代码）。

---

## [v1.51] - 2026-12-07 (ripple 源检测 D 方案：A+C 双门禁 OR + 路径归因 + A1 斜率指标)

### 变更

- **根因**：`liq_index_change` = 相邻两次 24h 滚动清算总额之差，采样间隔 19min~4h 下天然 ≈0（实测 0.0012），叠加旧门槛 0.30 永远不可达（A1 指标回测 31 天最高仅 0.096，0% 样本 ≥0.10）→ `is_source` 恒 False → `ri` 硬编码 0.50（60.3% 众数）→ `tier` 恒 probe。数据本身新鲜（panewslab 采集正常），是**指标口径 + 阈值数量级错配**，非数据缺失。
- **D 方案双门禁 OR 替代旧单门**：新增 `RippleEngine.detect_ripple_source_tagged`，`is_source = (A ∨ C) ∧ dir_match ∧ scale_included`。A 路 `liq_accel ≥ 0.02` 且量过 base 门槛；C 路 `vol_ratio ≥ base 门槛 × 1.2`（liq 不可靠时的放量代理）。返回 `ripple_source_path`（`liq_accel`/`vol_proxy`/`both`/`none`）+ `liq_floor_hit`/`vol_proxy_hit`/`blocked_reason` 归因标签；旧 `detect_ripple_source` 保留为 bool 委托，向后兼容。
- **A1 斜率指标**：新增 `DataCenterAdapter.query_liq_accel(symbol, K=12)` = 最近 K 条 `24h 清算总额` 的 OLS 斜率 × 3600 / 均值（单位：分数/小时，0.02 = 每小时 +2%）。数据不足 K 条 / 均值非正 / x 无方差 / 解析失败 → `0.0`（FAIL-OPEN，A 路静默不阻塞）。per-coin 优先用 `futN_{SYM}_liq24`（或 timeseries 多空和），缺则回退全局 `fut_liq_total_24h_usd`。
- **接线**：`DataPipeline` 每轮注入 `kline_data["liq_accel"]`；`KlineEventHandler` 改调 `detect_ripple_source_tagged`，归因字段落到 N9 事件 data 与返回 dict；`TightCouplingOrchestrator` source 补 `liq_accel`。`liq_index_change` 降级为仅供 N9 诊断观测，不再参与源判定（`data_pipeline` 的 5d 代理分支同步标注为诊断用）。
- **阈值 env**：新增 `EVOLUTION_RIPPLE_LIQ_ACCEL`（默认 0.02）、`EVOLUTION_RIPPLE_VOL_PROXY_MULT`（默认 1.2）。
- 文档：`API_SPEC.md` §2.2 重写为双门禁说明，返回值契约新增 `ripple_source_path` / `liq_floor_hit`。

### 验证

- TDD：先 RED（8 双门禁 + 6 liq_accel + 1 N9 归因）确认正确失败，再 GREEN 最小实现；受影响旧测试 `test_detect_uses_passed_threshold` / `test_TR_RE_02b` 按新语义更新断言（补 `liq_accel` 走 A 路，保留原测试意图）。
- 回归：23 域 ripple / data_center / kline / tight_coupling 测试全绿；仅 1 个预存无关失败（`test_event_arbitrage_breakpoint_fixes::test_upgrade_function_exists`，polling_trader probe 方法，非本次范围，改动前即存在）。

### 未闭环 / 后续

- **待部署后归因观察**（D 方案目的）：拉 1–2 天 N9 数据，看 `ripple_source_path` 分布、`ri` 脱离 0.50 的比例、按 path 分组的下游信号质量 → 决定阈值微调（0.02 / 1.2）。
- P1-B（ESS 单向）延后，用户单独立项；P1-A（`calibrate_vol_threshold` 上限 2.5 评估）合并到本次观察期一并评估，暂不改动。
- 未 commit/push，未部署云端（等用户指示）。

---

## [v1.50] - 2026-12-05 (八维动态力学与 23 技术架构文档对齐)

### 变更

- **TECHNICAL_DESIGN 升 v1.17，新增 §15 八维动态力学目标态对齐（CONDITIONAL，仅规划）**：明确新方案落在 §12 L3 路径计算层与 §14 维度数据生命周期之上，不新建平行路径系统；§12.7 的「主矛盾识别 30%」与「HJB 未融入矛盾强度 70%」两处断裂对应 `pre_path_pc` 与阻力分量唯一计权；HC-AGI-15/16/17、三层准入、§13 基因治理均不变。
- **修正 `Level` 口径**：Level0 为路径代价/`d_star` 计算层，HJB/变分/argmin 是同一层内的三级求解降级链，资源不足另有 Level 0–3 推理降级阶梯；三者均不是 L1–L4 之外的逻辑层。同步修正 SSoT §1.2、ARCH §3.1/§17、TRADING_FRAMEWORK §1.1。
- **ARCH 升 v0.15 §17 增补技术设计指针**，TRADING_FRAMEWORK 升 v1.6；索引登记 TECHNICAL_DESIGN v1.17。

### 验证与边界

- `doc_lint` 通过；23 域 docs 480 链接 / 0 断链；`git diff --check` 通过。
- 仅为文档对齐：未改生产代码、未训练、未部署、未替换 ckpt；八维方案仍为 CONDITIONAL，仅允许 Phase 1 只读审计。

---

## [v1.49] - 2026-12-05 (R6 证据链路接通 + D1 数据充分性 FAIL-OPEN 守卫)

### 变更

- **D1 数据充分性 FAIL-OPEN 守卫**：根因裁决——空/短 `close`（<30 根）时 L1 阻力向量 `_calc_smooth` 退化为 fallback 0.5，`d_star` 方向为噪声，却仍可经 ESS 对齐触发全仓 `long`。原相邻回归 `test_fail_open_no_paths_returns_wait` 是 **flaky 非确定性失败，并非断言口径错误**。`evolution_pipeline.run_symbol` 新增 `_MIN_BARS_FOR_FULL_POSITION = 30`：`len(close) < 30` 且 action∈{long,short} → 降级为 `light_*`；≥30 根数据的正常决策不受影响。
- **R6a Q1 报告生产调度**：`scripts/cv_q1_readiness.py` 此前无任何生产 timer/service 调用，故 `data/cv_q1_readiness.json` 永不生成（不是数据缺失，是没接调度）。新增 `deploy/dreambuddy-cv-q1.service`（oneshot，仅给建议不改阈值）+ `deploy/dreambuddy-cv-q1.timer`（每日 03:30，Persistent=true）；脚本空日志也写出报告，证明调度跑通即有产物。
- **R6b 质变日志写入健壮性**：`ContradictionShiftAccumulator.detect_shift` 写前 `mkdir(parents=True, exist_ok=True)`；写失败从静默 `logger.debug` 改为可见 `logger.warning`，但不影响检测结果返回（FAIL-OPEN）。
- **R6c SPRT 真实降级一致率样本采集**：`CrossValidationGate._record_sprt_sample` 把每次降级模式 SPRT 更新写入 `state_root/sprt_agreement_samples.jsonl`（timestamp/symbol/baseline_dim/primary_dim/is_consistent/sprt_decision/degraded_mode/sprt_n/sprt_k）；`persist=False` 不写（R2 回放隔离）；写失败 WARNING 可见且 FAIL-OPEN。
- 新增回归测试 `test_d1_dstar_alignment.py::TestRunSymbolDataSufficiencyFailOpen`（3 项）与 `test_r6_evidence_chain.py`（7 项，覆盖 Q1 调度/日志健壮/SPRT 样本采集）。

### 验证与未闭环

- TDD：D1 与 R6a/b/c 共 10 个用例先确认 RED 再转 GREEN；聚焦回归 **126 passed, exit=0**；原 flaky 用例修复后连续 12 次通过；ruff `All checks passed`；`git diff --check` 通过。
- 五维验收包：`acceptance_bundles/20261205_r6_d1_followup/`（repro_after.log / test.log / fix.diff / acceptance_report.md），repro 末尾 `observed=ALL_REPRO_PASS`。
- **R6 生产真实产物仍需部署 + 事件累积**：本次接通的是代码链路。云端当前运行旧代码，部署并启用 timer 后 `data/cv_q1_readiness.json` 才开始出现；质变日志与 SPRT 样本随生产运行累积。真实事件出现前，R6 生产验收不算完成。
- **Q1 仍固定 `persistence_threshold=5`**：cv_q1_readiness 只输出 `recommended_threshold` 建议，不自动生效。
- 文档同步：ARCH 升 v0.14、ENGINEERING_INDEX 升 v1.12。
- 未改生产 DB，未 commit/push，未重启或部署。

---

## [v1.48] - 2026-12-05 (交叉验证 R1–R5 落地，R6 待真实事件)

### 变更

- **R1 多 symbol 隔离**：`CrossValidationGate.compare()` 新增 `symbol`，baseline/head/divergence/SPRT/冷却状态按标的分组；状态文件升级 schema v2。旧顶层混合状态仅用于无 symbol 的兼容调用，不泄漏给具体标的。
- **R2 回放零写入**：`run_symbol → _select_optimal_path → compare/detect_shift` 全链传递 `persist=False`；新增独立 `state_root`，与只读策略库 `gene_root` 分离。真实 replay 1 origin、0 error，回放目录未创建 cv 状态、质变日志或 ShadowRL 样本。
- **R3 Q1 schema**：readiness 以生产者 `timestamp/primary_dim_confirmed` 为主字段并兼容旧字段；30 条真实积累器日志测试得到 `days=29`、维度分布与非空建议。生产仍固定 `persistence_threshold=5`。
- **R4/R5 边界**：head 状态逐条丢弃非法 key 与 NaN/Inf，负数/超界 clamp 到 `[0.1,2.0]`，mean reversion 与下游数组再次限幅；结构断裂仅接受字面布尔 `True`，字符串、整数、list 和非布尔 `detected` 均判 False。
- **文档同步**：ARCH 升 v0.13、TRADING 升 v1.5、ENGINEERING_INDEX 升 v1.11。

### 验证与未闭环

- TDD：R1/R2 首轮 6 个 RED；R3、R4、R5 及独立状态路径分别确认 RED 后转 GREEN。最终聚焦 **40 passed, exit=0**；ruff `All checks passed`。
- 验收包：`acceptance_bundles/20261205_cv_state_replay_r1_r6/`（repro_after.log / test.log / fix.diff / acceptance_report.md）。
- **R6 未完成生产验收**：云端 HEAD=`a3846d6836c8`，entry23 active，`cv_gate_state.json` 于 04:16:03 更新；真实质变日志与 Q1 报告仍不存在。文件缺失不等于故障，也不等于验收通过。
- **既有回归红旗**：相邻 80 项为 79 passed/1 failed；`test_fail_open_no_paths_returns_wait` 仍禁止全仓 long，与当前 D1 ESS 对齐规则冲突。本次未改 D1 规则或该测试，需单独裁决。
- 未改生产 DB，未 commit/push，未重启或部署。

---

## [v1.47] - 2026-12-05 (技术文档对齐交叉验证剩余事项，纯文档)

### 文档

- **ARCH 升 v0.12**：修正“P0/P1 已全部完成”的过度表述；§16.4 将 Q5、质变日志、SPRT、Q2、Q1 拆为“核心代码落地 / 统计验证 / 生产验收”状态。
- 新增 **ARCH §16.5 当前有效剩余清单**：
  - R1：Q2/SPRT baseline/head 状态缺少 symbol 隔离，动态池多标的存在串扰；
  - R2：`persist=False` 未贯穿门禁/质变积累器写入，回放与生产状态待隔离；
  - R3：Q1 消费者读取 `ts/trigger_dim/primary_dim`，生产者写 `timestamp/primary_dim_confirmed`，真实 schema 下会出现 ready=True 但 recommended_threshold=None；
  - R4：Q2 损坏/NaN/Inf/越界状态未校验；R5：Q5 字符串等未知输入未严格 fail-closed；
  - R6：云端已有 `cv_gate_state.json` 更新证据，但尚无真实质变日志/Q1 报告与 SPRT 生产一致率分布。
- **TRADING 升 v1.4**：D1 默认恢复 `d_star` 与 ESS 第一策略方向对齐，路径覆盖默认关闭；full/light_* 仅为显式开关下的兼容行为。
- **ENGINEERING_INDEX 升 v1.10**：技术债务对齐 D1/D2/D4 已落地状态与 R1–R6 当前遗留；entry23 参数同步为 interval=600、scan-top=10、max-pool=10。
- 本轮**只改文档，不改代码**。复核证据：Q5 原症状消失；28 项相关测试 + 4 项无副作用集成测试 exit=0；Q2 多周期/重载/回归有效；SPRT 新参数 MC 改善但不替代真实样本校准。

---

## [v1.46] - 2026-12-05 (情绪指标补齐：news_digest FinBERT fallback + 生产情绪链路澄清)

### 核查发现（云端实证）
- **生产情绪真实链路**：`data_pipeline.assemble` → `SentimentBridge` 设初值 →
  **29 域 `news_writeback.apply` 覆盖**（39 域 `hot_news.json`，`finbert-tone-chinese`
  真模型，top50）。有 29 域 target 的 symbol：`news_sentiment_score` 已是 FinBERT 中文分
  （与前端新闻 tab 同源）；无 target 的 symbol：回退 SentimentBridge（原 9 域规则三档）。
- 39 域 `news_digest.json`：`finbert-tone-chinese`，score∈[-1,1] 连续（mean 0.042），
  `degraded=false, unscored=0`，`gen_news_digest.py` 定时生成。
- 流动性 spread：`OKXMarketAdapter._fetch_ticker` 实时算 `(ask-bid)/mid*10000`，无需补。
- 云端 SentimentEngine 实测 `eng_ready=False`（FinBERT 未加载 → 规则回退）。

### 变更
- `SentimentBridge` 新增 news_digest 数据源：**无 29 域 target 的 symbol** 的 fallback
  从规则三档升级为 news_digest FinBERT 连续分（score[-1,1]→[0,1]，24h 全市场聚合）。
- 默认禁用（不改既有默认行为），`NEWS_DIGEST_PATH` env 或显式 `news_digest_path` 开启，
  缺失/异常回退规则（FAIL-OPEN）。
- 新增 `test_sentiment_bridge_news_digest.py`(7) 全绿。
- 云端 entry23/exit23 已加 `NEWS_DIGEST_PATH` drop-in 并重启，`systemctl show` 验证生效；
  云端带 env 实测返回真实 FinBERT 聚合分 0.456（非规则 0.5）。

### 预存失败（非本次引入，已 stash 验证）
- `test_data_pipeline::test_sentiment_field`：29 域 news_writeback 读实时 hot_news 覆盖
  sentiment（实测 0.8334），测试假设无 target 保留 0.5；改动前即失败，与本次无关。

---

## [v1.45] - 2026-12-05 (D2/D8 真实生产配置重测，裁决 A)

### 变更（离线重测 + 文档，未改生产代码与云端 env）

- 按用户裁决 **A**，在真实生产配置（`ENABLE_RV_REFLEXIVITY_V2=1`、REFL_NORM=1）下
  重跑 D2/D8：复用 `d5_d6_d2_offline_validation.py`，仅切 `ENABLE_RV_REFLEXIVITY_V2`
  env（`get_switch` 读 env），legacy 基线复现首轮结果（old +0.064）。
- **D2**：v2=on 下 old Spearman 仍 +0.0638、new 仍负 → **维持保留 old**，结论稳健。
- **D8**：v2 生效但退化为近 legacy（同 seg refl 0.500→0.501），因离线数据缺
  流动性/情绪输入 → **判别力不足，不下新结论**；v2 优劣待含 v2 输入的样本评估。
- 新增 `docs/RESULT-20261205-D2D8-真实生产配置重测.md`；ARCH 升 **v0.10**
  （§6 偏差更新为已重测、§8 增真实生产重测小节）。

---

## [v1.44] - 2026-12-05 (遗留项核对落地：云端 env 已核 + D-3/D-4 决策)

### 变更（纯文档/核对，未改生产代码与云端 env）

- **B7 云端 env 已核**：`systemctl show` + drop-in 全文确认 entry23 实际生效
  `DSTAR_WAIT_MODE=auto / MARGIN=0.15 / SMOOTH_THRESHOLD=0.50 / WAIT_SCALE=2.0 /
  REFL_MIN_REL_IQR=0.02`；**`EVOLUTION_DSTAR_REFL_NORM=1`、`ENABLE_RV_REFLEXIVITY_V2=1`
  均已开启**；N3/PATH_RETURN_MODE/Dominance 未设（走默认）。
  ⚠️ 发现偏差：REFL_NORM=1 / REFLEXIVITY_V2=1 与 D2/D8 裁决及离线验证的
  "v2 off / REFL_NORM 未开"前提冲突，已在 ARCH §6 显著标注，**待用户裁决**
  （真实配置重测 D2/D8，或回拨云端这两项为 off）。本次未改动任何云端 env。
- **B1**：云端 `dr_direction_shadow.jsonl` 已累积 **79 条**（部署后即开始记录），
  确认 D7 shadow 证据链生效；≥2 周后再评估切 `enable_dr_direction_from_hjb`。
- **D-3 决策**：`ESSAdaptiveUpdater`（`core/ess_ema.py`）仅测试引用，生产用
  `clamp(old+delta)`。决策：**保持 clamp 现状**，EMA 接入属生产行为变更须先回测，不默认启用。
- **D-4 决策**：`TightCouplingOrchestrator` 生产零引用（纯测试夹具）。决策：
  **保持测试夹具定位，不接入生产、不强行统一**阈值/仓位差异。
- 文档 ARCH-20261204 升 **v0.9**，§6/§9.1/§9.2/遗留项表全部同步为已核/已决。

---

## [v1.43] - 2026-12-05 (文档过期表述同步 + D7 shadow 证据 + light_* 契约修复)

### 变更

- **文档同步**：`ARCH-20261204` 升 v0.8，修正 §15.5/§16 与已落地事实不符的过期表述
  （§16 开头"本轮不改生产代码"、C1/C3/C5 修复前状态、§16.4 标题、文件头状态等）；
  新增"遗留未完成项"表，显式记录 B1/B7/D-2/D-3/D-4。
- **B1 D7 shadow 证据链**：`evolution_pipeline` 新增 `_direction_from_forecast` 与
  `_log_dr_direction_shadow`；dr 分支在调用 `_resolve_dr_direction` 前落盘
  `gene_data/dr_direction_shadow.jsonl`，记录 forecast_dir / path_dir / 开关状态 /
  是否分歧。**开关默认 off 时也记录**，解决最小阻力方向被静默丢弃、无法累积切开关
  命中率证据的问题（FAIL-OPEN，不阻塞决策）。
- **D-2 light_* 契约 bug**：
  - `entry_loop._direction` 的 `_LONG_ALIASES` 补 `light_long`，新增 `_SHORT_ALIASES`
    显式判断 —— 修复 `light_long` 被错判为 `short` 的方向错误。
  - `entry_runner` 新增 `_action_is_opened`，巡检统计把 `light_long`/`light_short`
    计入 opened，不再误计入 waited。

### 测试

- 新增 `test_d7_shadow_logging.py`（4 项）、`test_light_action_contract.py`（2 项）。
- `test_d7_direction_authority.py` / `test_entry_runner.py` 等回归通过。

---

## [v1.42] - 2026-12-05 (剩余五项落地：exit 读取/D7/D3/端到端/Q1 就绪)

### 变更

- **exit 读取侧**：`exit_runner` 按开仓 snapshot 的 `combo_id` 读 `ess_exit`；
  `exit_engine._effective_ess` 优先 exit 轨、缺失回退 entry `ess`。
- **D7**：新增 `_resolve_dr_direction`；开关 `enable_dr_direction_from_hjb`
  默认 off，开启后 dr 方向由最小阻力路径决定，forecast 仅作回退。
- **D3**：dominance 解析结果追加 `gene_data/dominance_shadow.jsonl`；
  新增 `scripts/dominance_shadow_report.py` 评估 promote 就绪度。
- **Q1**：新增 `scripts/cv_q1_readiness.py`，≥30 次质变事件才给出建议阈值，
  生产仍固定 `persistence_threshold=5`。

### 测试

- `test_ess_closed_loop.py` 新增 exit 读取 + 下一轮 top direction 端到端用例。
- 新增 `test_d7_direction_authority.py`、`test_d3_dominance_ledger.py`；
  相关回归 124 项通过。

---

## [v1.41] - 2026-12-05 (D5/D6/D2 离线验证；D6 切 exp 置信度)

### 新增

- `scripts/d5_d6_d2_offline_validation.py`：12 折真实行情离线实验。
- `data/d5_d6_d2_offline_validation.json`：原始指标。
- `docs/RESULT-20261205-D5D6D2离线验证.md`：结论与复现命令。

### 变更

- **D6**：生产 deep_reasoning 路径置信度由 `1-res` 切为 `exp(-res)`，
  开关 `enable_confidence_exp_calibration=True`（置 0 回滚）。
  离线 Brier 0.3801→0.2515，LogLoss 1.2733→0.6963。
- **D5 / D2 不切**：离线证据不支持，维持 raw 矛盾裁决与
  `R_smooth×R_refl` wait 代价。

### 测试

- 新增 `tests/test_d6_confidence_calibration.py`；pipeline 55 项回归通过。

---

## [v1.40] - 2026-12-05 (P1：SPRT 校准 + Q2 状态持久化)

### 修复

- **SPRT 校准**：默认参数从 `p0=0.75 / p1=0.50` 调整为 `p0=0.65 / p1=0.50`
  （按实测一致率与 MC 结论），降低真实一致率 0.60 时误切中性的概率。
- **baseline 持久化**：`CrossValidationGate` 新增 `state_path`，baseline 写入
  `gene_data/cv_gate_state.json`，进程重启后可恢复。
- **Q2 死代码修复**：`_head_multipliers` 现在会在分歧轮真实写入、clamp 后
  持久化；一致轮的 mean reversion 作用于真实状态，不再是无状态空转。

### 测试

- 新增 `tests/test_p1_sprt_q2.py`（SPRT 默认值 / baseline 持久化 /
  head 状态持久化与 mean reversion）。
- `test_sprt_monitor.py`、`test_cross_validation_gate.py`、
  `test_head_multipliers_convergence.py`、`test_evolution_pipeline.py` 回归通过。

---

## [v1.39] - 2026-12-04 (P0：质变日志接通 + D1 ESS 对齐落地)

### 修复

- **质变日志接通**：pipeline 构造 `ContradictionShiftAccumulator` 时传入
  `gene_data/quality_change_log.jsonl`；落盘记录补 `degraded_mode`、
  `primary_dim_degraded`、`primary_dim_confirmed`。
- **D1 定案落地**：
  - 新增开关 `enable_dstar_path_override`，**默认关闭**。
  - 生产 `EngineRouter` 路径方向覆盖受开关控制，默认不再覆盖 Level0 `d*`。
  - 回放 `run_symbol` 恢复“`d*` vs ESS 第一策略”对齐；不一致 → WAIT；
    无最优路径不再强制 WAIT。
  - 路径覆盖仅在开关开启时保留旧行为（WAIT→轻仓、方向冲突→轻仓）。

### 测试

- 新增 `tests/test_d1_dstar_alignment.py`（默认对齐/开关覆盖/日志接线）。
- `test_evolution_pipeline.py`、`test_cross_validation_gate.py`、
  `test_contradiction_shift_accumulator_fixes.py` 回归通过。

---

## [v1.38] - 2026-12-04 (文档一致性 + 调研报告冲突裁决，无代码变更)

### 文档

- **新增裁决基线**：[ARCH-20261204 §16](./ARCH-20261204-23域设计架构与信号决策梳理.md#16-调研报告冲突裁决与落地状态2026-12-04)
  对 4 份 2026-10-07 调研报告做代码事实复核与裁决：
  - **Q5**：`detect_all()` 返回 dict、gate 按真值判断 → 真实全 `detected=False` 仍触发质变（score 2.0/1.4），**生产门控未生效**；修复列为 P0，阈值固定 1.0，0.4 仅临时。
  - **Q1**：Bayesian 校准未实现，保持关闭；前置为质变日志接线 + ≥30 事件。
  - **Q2**：`_head_multipliers` 从未写入，mean reversion 为死代码；报告乘性相平面前提不成立。
  - **persistence**：维持 CVG=5 / Accumulator=14；报告 7-10 的对象是原始 dominance 条件，不可直接移植。
  - **SPRT**：代码 `0.75/0.50` 偏离报告 `0.50/0.40`；MC 实测在真实一致率 0.60 时 60.3% 切中性；建议校准到 `0.65/0.50`。
  - **事件频率**：以补充项 8 的 1h 25-40 次/年为规划基准，n=40 需 12-19 个月。
  - **替代框架**：v0.7 与互信息统计不可区分（p=0.293），不得宣称夏普第一。
- **修正 SSoT**：ENGINEERING_INDEX（N5 入口、tier 0.50/0.60/0.70、测试/代码计数、N8 覆盖、回放口径、43 权威、技术债务）；TRADING_FRAMEWORK（N8 覆盖规则、F4 口径、tier、43 权威）。
- 4 份调研报告头部增加“落地状态（2026-12-04）”横幅；README 标注 ARCH 为最新架构基线。
- 本轮**不改生产代码**；只读实验脚本位于 `/tmp/verify_cv_conflicts.py`、`/tmp/verify_sprt.py`。

---

## [v1.37] - 2026-12-04 (ESS 生产闭环打通 + HJB 阻力归一化)

### 修复

- **HJB 量纲**：`total_cost` 原始值（H20 恒 1.5）经 `normalize_total_cost`
  映射到 `[0,1)`，避免 `confidence=1-resistance` 被结构性清零；
  `r_vector` 真正透传 HJB Lagrangian；`reason()` 的 `sde_backend` 读取
  SDESolver 实际后端而非固定 `unavailable`。
- **归因**：`pre_trade_snapshot` 写入 `ess_id`（`ess_top1_id`）、`cluster_id`、
  `decision_id`；`decision_id` 与 `FinalDecisionSignal` 复用同一值，可逐单对齐。
- **entry 写回**：`TradeSettlementBridge.on_trade_settled` 用 ReflectionEngine
  `ess_delta` 写回 entry 组合（`ess` 轨）；`ess_id` 为空时 fail-open 跳过，
  **不回退 top 组合**；`update_ess` 增加 `trade_id` 幂等。
- **L4 接入**：`BellmanTracker.get_ess_adjustment(symbol)` 合入同一次 entry
  delta（合并后 clamp ±0.1）。
- **exit 轨**：保留 `ess_exit`；`exit_runner` 注入 `ESSDirectionProvider` 并透传
  `decision_id`，与 entry 轨隔离。

### 测试

- 新增 `tests/test_ess_closed_loop.py`（归因 / entry 写回 / 空 id 不回退 /
  trade_id 幂等 / 双轨隔离 / L4 合并）。
- `test_monte_carlo_path_finder.py`、`test_deep_reasoning_engine.py` 回归通过。

---

## [v1.36] - 2026-12-04 (P1-c 60 origins 验证：结构解锁成功，但不建议默认启用)

### 新增

- 独立 SPEC：[SPEC-20261204-双重WAIT锁与路径评分可比化-v0.1.md](../SPEC-20261204-双重WAIT锁与路径评分可比化-v0.1.md)
  （证据、根因、V1–V5 验收标准、启用/回滚决策）。

### 验证结论（auto/0.15 + horizon，60 origins）

- dr 最优率 0% → **25%**；neutral 最优率 98.3% → **0%**；action WAIT 58 → **39**；
  修复导致动作变化 **21** 次。结构性解锁达成。
- 但 `low_conviction=75%`、`validated=35%`，dr 与 d_star 方向经常不一致；
  21 笔 light 仓位 0bp 累计 -5.89%、Sharpe -1.29，10bp -7.85%。
- 虽显著优于买入持有（-36.4%），但**无正期望**。

### 决策

- **保持默认 `legacy`，不启用 `horizon`**；开关与测试保留。
- 下一项 P1-d（d_star wait 标定）独立立项；同时需解释 dr 预测方向与 d_star/实际收益的不一致。

### 复核勘误（同日）

- 逐条重算 60 条记录：**59/60 的 Level0 argmin 是 WAIT**；21 笔交易中 **20 笔来自
  `d_star=WAIT` 被 `optimal_path.direction` 覆盖**（`evolution_pipeline.py` L2052-L2055），
  20 笔与 argmin 方向冲突。
- 因此 V4 的负收益不能归因于 dr alpha，P1-c 实际验证的是“WAIT 覆盖”路径；V4 降级为口径无效。

---

## [v1.35] - 2026-12-04 (成对回放结论：双重结构性 WAIT 锁)

### 新增

- 回放 harness 增加 `--refl-norm / --wait-scale` 与 `r_smooth / r_reflexivity /
  wait_cost / dir_best_cost` 记录，汇总 `wait_over_dir_best_mean`，用于诊断 d_star 量纲。

### 结论（60 origins，Arm L legacy vs Arm A auto/0.15）

- 两臂动作与 `d_star` **完全一致**：WAIT 58 / light_long 1 / light_short 1；`l2_gene` 60/60 最优；
  dr 最优率 0%；修复导致动作变化 0 次。
- auto 实际走 calibrated（`R_smooth` 0.12–0.23 < 0.50），但 `wait_scale` 受 `REFL_NORM=0` 门控，
  calibrated wait 仍为 `R_smooth×R_refl`（0.08–0.15），方向代价 0.42–0.58，margin 0.15 无法翻转。
- **锁 1（路径评分）**：`l2_gene` neutral 均分 0.118，dr 0.00242，差约 50 倍且收益量纲不同。
- **锁 2（d_star 量纲）**：wait 为二维乘积、方向为单维，典型差 3–4 倍。

### 决策

- 暂停模型训练方向；下一项优先“路径评分可比化”（neutral 处理 + 统一 horizon 收益尺度），
  再单独处理 d_star wait 标定。两锁分别立项、分别开关、分别回放验证。

---

## [v1.34] - 2026-12-04 (d_star 回放口径对齐 + 配置漂移收敛 + l2_gene 中性路径诊断)

### 变更

- **回放 harness 支持 d_star 口径覆盖**：`replay_dstar_pipeline.py` 新增
  `--wait-mode/--wait-margin/--smooth-threshold`，在 pipeline 实例化前写入环境变量；
  `meta` 记录实际生效口径。默认沿用环境变量（未设置=legacy），**不再隐式用 legacy 代表生产**。
- **回放记录扩展**：新增 `paths_detail`（每路径 `expected_return/confidence/resistance/score/ess`）、
  `d_star_costs`、`l2_gene_neutral_score/optimal`，并汇总 dr 三分量均值与 neutral 最优率，
  用于直接定位“分数量级不足”与“neutral 路径占优”。
- **配置漂移收敛**：`23-.../deploy/dreambuddy-entry23.service` 删除硬编码
  `EVOLUTION_DSTAR_WAIT_MODE=calibrated` / `MARGIN=0.10`，与仓库根模板一致——
  DSTAR 动态参数唯一来源为 `deploy/systemd/dreambuddy-entry23.service.d/10-dstar.conf`
  （`auto` + `0.15`）。
- **文档口径补正**：`TRADING_FRAMEWORK_AND_SIGNAL_FLOW.md §6.5` 增加“代码默认 legacy、
  生产 drop-in=auto/0.15、unit 禁止硬编码”的说明；`ENGINEERING_INDEX §4.1.1` 登记只读回放工具
  及“N0–N8、跳过 N9”的边界。

### 诊断（未改行为）

- `l2_gene` 路径分数完全由 ESS 构造：`expected_return=ess*0.3`、`confidence=ess`、
  `resistance=1-ess`（`evolution_pipeline.py:780-782`）。因此 `ess≈1.0` 且
  `direction=neutral` 的组合天然得到高分（理论上限 0.3），会压过 `deep_reasoning` 的
  0.003–0.008，并把 `optimal_direction` 固定为 neutral → `action=WAIT`。
  这是当前“动作不变”的更直接原因，属评分构造问题，需单独立项决策，不在本版修改。

---

## [v1.33] - 2026-12-04 (完整 d_star 只读回放 harness)

### 新增

- **`run_symbol(persist=False)` 只读模式**：跳过 `_bridge.update_market`、`shadow_rl.record`、
  `bellman.td_update`，回放不污染生产 ShadowRL 样本与 Bellman 状态。
  单测 `test_TR_EP_04b_persist_false_skips_l3_l4` 验证。
- **`scripts/replay_dstar_pipeline.py`**：按生产同一 `run_symbol` 链回放历史 OHLCV，
  记录 `d_star`、`level0_confidence`、全路径 `score/source/direction`、`optimal_path`、
  `aligned`、最终 `action`，并重算“修复前 deep_reasoning score=0”的反事实 `old_action`。
  产物：`records.json` + `summary.json`（含动作分布、路径来源分布、dr 可达率、成本敏感性）。
- **单测** `test_replay_dstar_pipeline.py`：`decide_action` 对齐规则 + 成本只对已交易仓位生效。

### 冒烟结论（2 origins，persist=False）

- `shadow_rl_samples.jsonl` 行数回放前后完全一致（479025），只读模式生效。
- `deep_reasoning` 路径分数由修复前 0 恢复到 0.0027/0.0080，但 `l2_gene` 同期为 0.09/0.10，
  仍未成为 `optimal_path`；`d_star=WAIT`，最终 `action=WAIT`，修复未改变动作。
- 结论：HJB 修复恢复了“参赛资格”，但当前瓶颈已转为 **dr 分数量级不足 / l2_gene neutral 路径占优**，
  不再是结构性零分。

---

## [v1.32] - 2026-12-04 (P0/P1 生产口径修复：阻力归一化 + 后端回写 + 基准指纹)

### 变更

- **F1 阻力/置信度归一化（修复结构性零分）**：新增 `core/hjb_solver.normalize_total_cost`
  （`resistance = 1 - exp(-total_cost/horizon)`），`MonteCarloPathFinder.find_min_resistance_path`
  返回归一化 `best_resistance` 并保留 `best_resistance_raw`。修复前 H20 原始成本恒 1.5 →
  `confidence = 1 - 1.5` 被截为 0 → 路径评分恒 0；修复后默认 `resistance≈0.072`、`confidence≈0.928`，
  且随 `R_smooth/R_reflexivity` 变化（0.2→0.988 / 0.9→0.861）。
- **r_vector 全链打通**：`evolution_pipeline._discover_paths` → `DeepReasoningEngine.reason(r_vector=...)`
  → `find_min_resistance_path` → `solve_optimal_path`，HJB Lagrangian 真正吃到 R 向量。
- **F2 后端回写**：`reason()["sde_backend"]` 改读 `SDESolver._sde_backend_used`，不再恒报
  `unavailable`；实测 `torchsde`。
- **F5 基准指纹透明化**：`oos_router_ab` 报告新增 `meta.ckpt_identity`（online/benchmark SHA +
  `benchmark_identical_to_online`）。冻结基准与在线同 SHA 属"尚未 promote"的预期状态，
  不再静默当作独立基准；模型层面独立基准需单独立项。
- **测试**：新增 `test_best_resistance_normalized_to_unit_interval`、`test_resistance_reflects_r_vector`、
  `test_reason_reports_actual_sde_backend`；MonteCarlo/DeepReasoning 28 项、HJB/PromotionGate/OOS 67 项、
  EvolutionPipeline/Dominance 62 项全绿，ruff 通过。
- **边界**：未训练、未 promote、未重启 entry23；完整 `d_star` 链路回放待 pipeline harness。

---

## [v1.31] - 2026-12-04 (C3 长历史 + 长价格增量刷新 + 门控反塌缩复验)

### 变更

- **C3 链上长历史（云端已执行）**：`19-数据访问层/scripts/backfill_blockchain_charts.py --timespan all`
  幂等写入 **8,166** 行，`btc_basics` 现 **18,484** 行；`active_addresses/hashrate/tx_count_24h`
  覆盖 **2009-01-03→2026-12-04**，训练段（2022-05→2025-07）C3 覆盖率 **0 → 1.0**。
  写前 `.backup` 至 `backups/dreambuddy_core_20261204_pre_c3onchain.db`（18G，与源同尺寸）；
  全量 `quick_check` 因云盘限速（<1 MB/s）未能在合理时间完成，备份产物保留并记为已知项。
- **长价格增量刷新（代码已落地）**：`build_long_history_price.py` 新增 `append_latest_closes` /
  `--append-latest`（Binance 1h K 线、幂等去重、剔除未收盘、sidecar meta）。云端实测
  **40,246 → 40,258**（+12），最后 open **2026-12-04T04:00Z**，后续周期任务不再依赖静态 CSV。
- **门控反塌缩（代码 + 复验）**：`dimension_moe_auxiliary_losses` 新增逐样本熵；`online_trainer`
  新增 `entropy_loss_weight`（default 0.1，负号入损失）；`fine_tune` 新增 `dimension_availability`，
  把 z-score **之前**的原始可用性掩码透传 drift_net；`finetune_gating` 按训练段逐维平均传入。
  单测新增 `test_dimension_moe_anti_collapse.py`，相关 34 项回归通过。
- **候选复验（NO-GO，不晋级）**：`--dims C1,C2,C3,C6,news --min-coverage 0.75 --epochs 20`
  （news 覆盖 0.7923 系真实数据起点 2022-12-31，阈值由 0.8 下调并记录）。候选
  `dimension_moe_20261204_c3_entropy.pt`（897K），OOS 60 origins：MAE **1144.48**（基线 10970.68），
  Sharpe **-0.0802**（基线 0.8474）、MDD -15.2%（基线 -11.3%）。门控权重由 `[0.973,…]` 改善为
  `[0.870,0.022,0.022,0.020,0.066]`，专家最大相关 **0.958 → 0.941**（仍 >0.9）。
- **结论**：塌缩根因是 C1 专家承载几乎全部可辨识增量（去掉 C1 后门控恢复均衡），非单纯正则不足。
  按硬约束**不 promote、不重启**；生产 ckpt SHA `a023719e…` 与 entry23 全程未变。
  证据：[SPEC §8.5](./SPEC-DimensionMoE-20261203.md)。

---

## [v1.30] - 2026-12-04 (news 回填执行 + 云端候选训练首轮门禁)

### 变更

- **news 生产回填（云端已执行）**：写前备份 `quick_check=ok`；幂等写入 `social_volume/news_count_24h`
  **32,866** 个小时点（7 批次，写后 20 点抽样校验通过）。入库后该指标共 **34,070 点**
  （count=distinct，无重复），区间 **2022-12-31 14:00→2026-12-04 03:00**，其中 2026-10-01 前
  32,866 点。生产 ckpt 的 SHA 与 entry23 服务全程未变。
- **候选训练首轮（含 C3，作废）**：长历史训练段 2022-05→2025-07，覆盖
  `C1=1.0/C2=1.0/C3=0.0/C6=0.9999/news=0.7923`。C3 链上因子在该段无样本（覆盖率 0），
  残差专家产生 NaN（`final_loss=nan`），候选无效。`--min-coverage` 为全有或全无，不能过滤单维。
- **候选训练次轮（去 C3，有效）**：`--dims C1,C2,C6,news`，`final_loss=9.90`、`validation=3.58`、
  `residual_l2=0.0084`，无 NaN；候选 `dimension_moe_20261204_second_noc3.pt`（804KB）。
- **OOS 门禁（NO-GO）**：长历史 60 origins。candidate MAE **1144.65**（基线 11075.84，大幅改善），
  但 Sharpe **-0.5986**（基线 -0.2039，变差）、MDD -10.8%、turnover 0.203；专家最大两两相关 **0.958**
  （>0.9），门控权重 `[0.97,0.01,0.008,0.008]` 塌缩到 C1。`promote=False`、`regressed=False`。
- **决策**：候选不优于基线，按硬约束**不晋级**，保留 soft 等权生产模型，不重启 entry23。
  下一步方向：补 C3 长历史或改用价格派生覆盖、解决路由塌缩后再复验；周期重训需先解决
  静态长价格刷新（否则为"假滚动"）。证据：[SPEC §8.4](./SPEC-DimensionMoE-20261203.md)。

---

## [v1.29] - 2026-12-04 (三维验证收口 + 云端候选训练落地方案)

### 变更

- **C6 overlay 复核（NO-GO）**：当前 252 天 OOS 的 `halving_cos∈[-0.796,-0.713]`，无相位符号变化；
  缩放仅近似恒定降杠杆，过滤门退化。云端 40,246 根长历史价格的完整 OOS 周抽样 72 点仍全为负，
  scale w=0.1/0.2/0.3 均降低 Sharpe 与累计收益，仅减少回撤/换手；当前训练/OOS 切分仍无完整相位对照，
  不在生产组合层启用。证据：[RESULT-20261204-C6-overlay.md](./RESULT-20261204-C6-overlay.md) §8。
- **news 回填复核（FEASIBLE）**：odaily 归档含 196,997 个唯一 id，覆盖 2022-12-31→2026-11-27；
  原训练窗 90/90 天、15,790 条。方案仅回填 2026-10-01 前的 `social_volume/news_count_24h`，
  按发布小时桶与 id 去重，幂等写入，写前备份；不回填口径不可复现的 `total_news_records`。
  `news_backfill_dryrun.py` 新增显式 `--write`、时间边界拒绝与写后 20 点抽样校验；
  4 项 PIT/边界/幂等测试通过，默认 dry-run 保持只读。完整性检查只在备份副本执行，
  19GB 热库跳过全量扫描，避免长读事务阻塞 WAL。
- **长价格显式接入**：训练、OOS 与 replay 共用 `EVO_BTC_CLOSES_PATH`；可指向
  `btc_closes_1h_long.json`，默认仍读旧 253 天文件，不覆盖既有数据产物。
  新增 `EVO_BTC_CLOSES_END_TS` 显式锚定价格末端时间；长历史训练/OOS 必须同时设置，
  避免全库中的未来指标时间戳将价格轴整体平移。新增时间锚点回归测试。
  证据：[RESEARCH-20261204-news-backfill.md](./RESEARCH-20261204-news-backfill.md)。
- **C7 dominance 复核（无长历史）**：唯一可用源仅 190 点/27 天，全市场总市值与 BTC 市值均无长序列，
  不可派生；保持短源、只作推理侧信息，本轮候选训练排除，不伪造历史。
  证据：[RESEARCH-20261204-c7-dominance.md](./RESEARCH-20261204-c7-dominance.md)。
- **云端落地边界**：代码必须经本地→GitHub→云端同步；候选 ckpt 独立输出，首轮 dims 为
  `C1,C2,C3,C6,news`。OOS 同时对比 online/prod、冻结 benchmark、candidate 并做逐维消融；
  Sharpe/MDD/换手未全面优于基线或在线退化均禁止 promote。周期重训只产出候选并滚动复验，不自动上线。
- **文档**：SPEC §8.4 新增三 Agent 结论与云端施工清单；FIXLIST §15、TECHNICAL_DESIGN §14、
  ENGINEERING_INDEX 同步更新。

---

## [v1.28] - 2026-12-03 (Dimension-MoE P1 落实现状 + C6/C7/news 数据诊断)

### 变更

- **P1 实现（本地，未晋级）**：`NeuralSDEModel` 新增 `_DimensionMoEDriftNet`（shared + 按维残差专家、
  zero-init、availability mask、balance/diversity/sparsity 辅助损失）；`online_trainer` 接入辅助损失；
  `finetune_gating.py` 增 `--dimension-moe/--dims/--ablate/--residual-l2-weight` 等参数；
  `oos_router_ab.py` 增 shared-only / shared+equal / shared+learned 对赌 arms 与逐维消融。
- **P1 门禁结论**：60 origins × 200 paths × H20 对赌，learned Sharpe 1.5708 < prod 2.0396、
  MAE 235.46 > 224.57，专家最大相关 0.99999，逐维消融 ΔSharpe 全 0 → `promote=False`，
  保留 soft 等权，P2 不启动。
- **数据诊断**：C6/C7/news 并非无 alpha，而是训练段（截止约 2026-09-18）内无样本；新增
  `docs/RESEARCH-20261203-C6C7news-data-dimension.md` 与 `scripts/audit_factor_coverage.py`（只读覆盖审计）。
- **P0 数据层（P0-1/P0-2/P0-4）**：新增 `scripts/export_factor_panel.py`（白名单整源导出、只读源库、幂等）；
  `core/dimension_mapping.py` 增 `dim_start_aligned_train_end`（`finetune_gating.py --dim-start-align`，
  维度起点对齐训练窗）；`core/exogenous_data_bridge.py` 增 `select_source_series`（ETF farside+etf_flow
  拼接去重、LSR 单源、社媒单源）。均带单测（`test_export_factor_panel.py` / `test_dim_start_align.py` /
  `test_factor_source_governance.py`）。
- **P0 数据层（P0-3）**：新增 `scripts/build_long_history_price.py`（OHLC CSV → 收盘价 JSON，去重 +
  连续/断档报告，输出新文件不覆盖 253d）；11 域 BTC_1H.csv 实跑 40,244 根 2022-05→2026-12 无断档；
  单测 `test_build_long_history_price.py`。
- **云端 P0 复核（只读）**：生产价格仅 6,072 根（253d），训练段截止≈2026-09-18；C6/C7/news 云端数据起点
  09-28~11-05 全部晚于训练段，确认数据历史瓶颈在天端复现；P1 暂缓，先 P2-1 回填 / 长价格扩窗。
- **C7 稳定币改绑长历史**：`stablecoin_total` 由 `stablecoins_top_10`（09-28 起）改绑
  `stablecoin_supply/total_circulating_usd_bln`（云端 2023-08→2026-11，1,200 行），列宽不变；
  新增绑定断言测试。
- **P1-2 C6 价格派生特征（纯函数）**：新增 `core/cycle_price_features.py`（Mayer multiple / ATH drawdown /
  减半相位 sin·cos / 已实现波动分位，均 PIT 安全、FAIL-OPEN）；**不改 36 列宽度**；单测
  `test_cycle_price_features.py`（6 项，含前缀不变性验证无 look-ahead）。
- **P1-2 IC 评估**：BTC 日线 2022-05→2026-12（1,678 根，非重叠采样）。`halving_cos` 在 h5/10/20
  跨前后半同号，IC 0.137/0.140/0.163（h5 t=2.52、hit 0.57）；`mayer_multiple` 弱负同号；
  `ath_drawdown`/波动分位/相位不稳定。结论：halving_cos 进入候选，其余暂缓。
- **P2-2 FDR 复核**：block bootstrap(1000×, block=10) + BH-FDR（21 检验族）：`halving_cos` h5
  CI[0.013,0.225]、名义 p=0.026，但 **FDR q=0.546 未通过**；h10/h20 CI 含 0；其余全不显著。
  结论：halving_cos 仅名义显著，暂不接入训练。
- **2017+ 重验（翻转结论）**：云端 `BTC_1D.csv`（binance，2017-08→2026-11，3,377 日线）重跑 bootstrap+FDR：
  `halving_cos` h5 q=0.042（IC 0.125）、h20 q=0.042（IC 0.222）**通过 FDR**，h10 q=0.084 边缘；
  波动分位/相位仍不显著。结论：halving_cos 为稳健候选，可进入 C6 面板；先前 1,678 样本失败系功效不足。
- **C6 接入 halving_cos**：`build_exogenous_factors_for_cross_attention` 增 `PRICE_DERIVED_OVERRIDES`，
  用价格派生减半周期余弦覆盖 C6 `reserve_risk` 占位列（原训练段恒 0），**列宽/列序不变**；
  新增单测。未重训/未 promote/未部署，待模型 OOS 门禁。
- **C6 OOS 门禁（本地，60 origins）**：新 C6 列重训候选 `shared+learned` Sharpe **0.8427 < prod 2.5978**，
  MAE 250.17 > 228.89，`promote=False`；专家最大相关降至 **0.767**，C6 消融 ΔSharpe **+0.070**（正向但不足）。
  保留 soft 等权、未部署。踩坑：零覆盖维度（C7/news）使 diversity 损失 NaN，重训须 `--dims` 仅含可用维 + 关 diversity。
- **soft+C6 微调对照（决定性）**：soft 微调候选 MAE 392/330（15ep/2ep）vs prod 244；**关 C6 覆盖的对照同样退化**
  （MAE 349，各 arm Sharpe/turnover 完全相同）→ 破坏来自**非 MoE 微调流程**（疑似目标/归一化与 eval 不一致），非 C6。
  C6 增益"未被证明而非被证伪"。新增待办：排查该微调路径退化根因。prod 未动、未部署。
- **微调退化根因定位**：`--lr 0` 对照候选≈prod（MAE 243.8 vs 244.2，Sharpe/换手相同）→ 保存/加载与评测忠实，
  退化来自权重更新；C6 开/关候选指标完全一致→输出与因子无关、近常量。机制：`fine_tune` 每步 randn 随机
  Euler rollout（20 步、步间不 detach）的 MSE 把确定性 drift 压向 0，eval 退化为 flat。修复方向：teacher-forcing/
  确定性 rollout+detach，或冻结 drift 仅训因子 + 强化 EWC。
- **修复 A 落地**：`online_trainer` 训练/Fisher/验证 rollout 改为确定性 Euler + 步间 detach，新增 2 条断言测试（39 项回归 + ruff 通过）。
  修复后同流程 A/B（2ep,lr5e-6）：C6 开候选 MAE 286.8/Sharpe -0.147，C6 关 303.2/-0.288，prod 244/1.74 →
  修复改善候选（330→287、349→303）且 **C6 同流程正贡献（MAE −16.3、Sharpe +0.14）**，但绝对仍 < prod、微调净负，promote=False。
- **不劣化护栏**：非 MoE 也启用 val_split=0.15 best-state 还原（4ep,lr5e-6）：C6 开 MAE 227.2/Sharpe 0.410、C6 关 241.1/0.700，prod 244/1.74。
  护栏消除 MAE 退化（候选 MAE≤prod），但 **Sharpe 仍远低**→MSE 微调侵蚀交易边际（MAE≠Sharpe）。gate 仍 promote=False；下一步改 utility_loss 或 C6 组合层 overlay。
- **效用微调 A/B**（utility-loss-weight=0.3）：C6 开 Sharp​e 0.689、C6 关 0.373（prod 1.74），仍远低；零样本 prod±C6 列近无差异。
  总结论：halving_cos 有统计 IC 但**当前架构无可利用模型级增益**，只能作组合层 overlay。prod 未动、未部署。
- **文档**：SPEC-DimensionMoE 增 §1.4（训练窗/导出范围/多源/PIT）与 §8 施工清单（P0-1..P2-3 状态）；
  FIXLIST §15 状态同步；TECHNICAL_DESIGN 增 §14 维度数据生命周期。
- **未晋级/未部署**：本次只落本地实现与门禁证据，未替换生产 ckpt、未重启服务、未部署云端。

---

## [v1.27] - 2026-12-02 (23 下单保证金收敛到 80-150U)

### 变更

- **背景**：entry23 实盘单笔名义 640-2000U（5x 下保证金 128-400U），超出小额验证阶段可接受风险。
- **定容口径**：`entry_loop._DEFAULT_CONFIG` 调整——`max_notional` 2000→**750U**（150U 保证金 × 5x，
  区间上界）；`min_notional` / `min_notional_probe` 500→**400U**（80U 保证金 × 5x，**严格下限**）。
  `budget_per_coin=2000` 与乘子链（轨道 × u_open × 分层倍数 × cap）不变。
- **效果**：常规信号（u_open ≥ 0.2）名义 400-750U、保证金严格 80-150U；低于 400U 名义的信号
  `floor_rejected`。本地 10U 级测试单可显式传 `config={"min_notional": 50}` 覆盖。交易所 minSz
  地板高于 750U 的标的同样 `floor_rejected`（与上限一致）。
- **信号不受影响**：本次仅改执行侧定容上限/地板，`EvolutionPipeline` 信号生成路径未改动。
- **测试**：更新 `tests/test_evolution_entry_loop.py`、`dreambuddy_evolution/tests/test_entry_loop_explore_cap.py`，
  新增 `test_margin_range_80_to_150` 边界用例。

---

## [v1.26] - 2026-12-01 (29 事件影子注入彻底移除，心跳独立)

### 变更

- **背景**：29 事件注入 23 只允许模拟作用，属拆域残留；② 事件主导写入、③ 影子评估+写状态
  两条通道与 `conviction_scorer` / `event_dominance_controller` 兼容层一并清理。
- **删除**：`EventReceiver.write_event_driven_state`（构造 29 `EventDrivenStrategy`、写
  `runtime/event_driven_state.json`）、handler 影子调用、`enable_event_driven_shadow` 开关、
  两个 29 兼容转发层；`EventDrivenStrategy` 模块级导入保留（仅供默认关闭的 ① 路径注入使用）。
- **新增**：`EventReceiver.write_heartbeat`（原子写 `runtime/entry23_heartbeat.json`），
  handler 每根 K 线调用；15 监控 `entry23_heartbeat` 改指该文件（900s/P1），心跳不再依赖 29。
- **保留**：`enable_event_dominance`（29 测试与 49 协议基线依赖该键）、`event_context` 注入
  （`primary_contradiction_detector` / `result_aggregator` 仍在消费）。
- **边界**：50→22 实盘链的 29 veto 直读 29（`veto_reader.py`），不经过 23，不受影响。
- **测试**：新增 `tests/test_entry23_heartbeat.py` 3 例；删除 `test_event_driven_shadow_switch.py`。

---

## [v1.24] - 2026-11-25 (Granger 多重比较校正适当放宽：Bonferroni → per-dim)

### 变更

- **背景**：`Bonferroni(α=0.05/(3×5)≈0.00333)` 使 G 链路长期 `no_significant_granger`，
  多品种×多时段对照实验 G 可用率仅 48.5%。
- **对照实验**（BTC/ETH/SOL 1H + BTC 1D，3 折，`scripts/granger_significance_ablation.py`）：
  per-dim(α≈0.0167) G 可用率 **62.3%**、一致率 36.8%、Sharpe **4.29**；
  不校正@0.05/0.10 可用率 78.0%/88.1% 但 Sharpe 4.16 无优势，故取 per-dim 作为"适当放宽"。
- **实现**：`GrangerPipelineAdapter(..., correction="per_dim")` 为默认；
  `GRANGER_CORRECTION=bonferroni|per_dim|none` 可按环境覆盖；`G_confidence` 按新阈值归一。
- **测试**：新增 4 条单测（阈值解析 / 环境覆盖 / 边界 p 值行为）。

---

## [v1.23] - 2026-11-20 (幽灵仓归因：exchange_sltp 与 ghost_exchange_flat 分离)

### 修复

- **问题**：`GhostPositionCleaned`(P2) 自 2026-11-17 长期 firing。云端 24h 内 12 次
  `ghost_exchange_flat` 实际全部是 50-nn 实盘 1.5%/3% 交易所 OCO 成交后的正常回填
  （回填发生在成交同一分钟），滚动计数恒 >0 即永久告警。
- **修复**：`exit_loop._resolve_ghost_exit()` 回填时归因并返回 `(px, exit_reason)`
  - 取到交易所真实成交价 → `exchange_sltp`（正常路径，仅 `ledger_exchange_sltp_24h` 观察）；
  - 无成交或成交价偏离入场价 >30% → `ghost_exchange_flat`（无法解释的残留，保留 P2）。
  `on_ghost(pos, px, exit_reason)` → `gateway.close_ghost_position(..., exit_reason=...)`
  透传到 22 账本 cooldown。

### 测试

- `dreambuddy_evolution/tests/test_exit_loop_ghost_fill.py`：3 项归因断言；
- `tests/test_evolution_exit_loop.py::test_ghost_position_calls_hook` 同步三参回调契约。

---

## [v1.22] - 2026-11-18 (F8 收口：trade_id 命名空间 + 禁止外部战绩回退)

### 修复

- **根因（v1.21 未覆盖的两层）**：
  1. **`trade_id` 跨源覆盖**：索引以各源的自增 `id` 直接作为全局 `trade_id`。
     `22 fills`（id 12–93）、`ess_reflection.jsonl`、`11-易经 bcrm_trades.db` 的 id 都是小整数，
     后加载的源把 22 账本 19 笔成交覆盖到只剩 3 笔（实测 `ess_reflection` 覆盖 66 次、`bcrm` 覆盖 16 次）。
  2. **无自有样本时回退外部战绩**：`stat_trades = own or real or backtest`，BTC/ETH/SOL 没有 23 自有成交时
     直接统计 `11-易经` 的 76 笔，`sources={'yijing': N}`，等于用别的子系统的胜率驱动 23 的开仓。
- **修复**：
  1. `trade_id = f"{source}:{id}"`（无 id 时同样带 source 前缀），跨源不再互撞；
  2. `ReflectionScanner` 先算 `has_any_own`：只要索引里存在 23 自有成交，就**只用自有成交**；
     完全没有自有样本（新部署）才允许 `real/backtest` 冷启动；
  3. `sources` 统计改为只反映实际参与统计的样本来源。

### 验收（云端 2243ca76，2026-11-18 14:36 CST 重启）

| 项 | v1.21 | v1.22 |
|---|---|---|
| 索引总量 | 191 | **207** |
| `22-ledger` 成交 | 3（被覆盖） | **19（完整）** |
| 自有成交（`23-evolution`） | 1 | **10**（MU 5 / NFLX 2 / BTC 1 / ARB 1 / CRCL 1） |
| BTC | n=2（yijing 2 笔，win 0.5） | **n=1 / win=1.0 / ri=0.716 / eligible=True** |
| ETH / SOL | n=1 / n=3（均为 yijing） | 无自有样本 → 类先验 0.65（`is_prior=True`） |
| MU | — | n=5 / win=1.0 / ri=0.80 |
| ARB / NFLX | — | n=1 / ri=0.716；n=2 / ri=0.758 |

> 说明：v1.21 的「BTC n=2」实际是 11-易经的成交；v1.22 才是 23 自己的战绩。
> 当前自有样本以 `reduce` 分批止盈为主，真实平仓多由 22 reconcile 记录（`realized_pnl=0` 已排除），
> 因此胜率偏高属口径已知局限，后续需 22 侧在平仓时回写真实 PnL。

### 测试

- `tests/test_reflection_sample_quality.py` 增至 6 项：新增「不同源同 id 不互相覆盖」「存在自有成交时不继承外部战绩」；
  与 d_star 校准 8 项合计 **17 passed**。

---

## [v1.21] - 2026-11-18 (F8 修复：reflection 样本质量)

### 修复

- **根因（两层）**：
  1. **已知源路径解析错误**：`TradeIndexBuilder.KNOWN_SOURCES` 的相对路径按 `project_root` 解析，
     而 entry23 以 `23-四层闭环自进化交易架构` 为根启动，`22-执行引擎中心/runtime/position_ledger.db`
     解析后不存在 → **真实交易全部漏读**。现按「含 22-执行引擎中心 的仓库根」解析已知源。
  2. **影子样本冒充真实交易**：`gene_data/shadow_validation/*_samples.jsonl` 与 `data/ess_reflection.jsonl`
     被自动发现当作已平仓交易，其 `pnl` 为占位值（如 -100 / 0）、`exit_reason='运行时检测OKX持仓消失'`；
     加上 22 对账平仓 25 笔 `realized_pnl=0`（`source='22-reconciled'`）→ `win_rate` 恒 0
     → `reflection_ri` 恒 0.5、`eligible=False`。
- **修复**：
  1. `_repo_root()` 向上定位仓库根，已知源统一据此解析（`_glob_sources` + `build_index`）；
  2. fills 查询排除 `source LIKE '%reconcil%'`；
  3. `_normalize_trade` 新增 `is_synthetic`（shadow 样本 / 幽灵仓 / 显式 backtest 标记）与 `pnl_valid`；
  4. `ReflectionScanner.scan` 只统计 `pnl_valid=True` 的记录。
- **不变量**：真实盈亏（含恰好为 0 的保本单）仍计入统计，只排除「收益未知 / 非真实成交」。

### 验收（云端 26cc0a42，2026-11-18）

| 项 | 修复前 | 修复后 |
|---|---|---|
| 索引来源 | 64 条全为 `shadow_validation` 假样本 | 191 条（含 `22-ledger` 真实流水） |
| 23 自己的成交 | 完全未被读取 | 按 `fills.source='23-evolution'` 归属过滤 |
| BTC | n=1（假样本，pnl=-100） | **n=2、win_rate=0.50、ri=0.50、eligible=False** |
| ETH / SOL | n=1 假样本 / n=0 | n=1（0%）/ n=3（33%）→ ri=0.50 |

> 说明：修复后 ri 仍为 0.5，但这是**真实战绩**（23 自身上线以来 BTC 2 笔 1 胜 1 负，
> 未达 `MIN_WIN_RATE=0.55`），不再是假样本把胜率压到 0。此前用 23 目录做根得到的
> `BTC ri=0.80` 是只读到部分流水的假象，已废弃该口径。

### 关键教训

- 「按相对路径找上游数据」在子目录启动的服务里会静默失效 → 必须 `resolve()` 后向上定位仓库根。
- 仓库级交易索引会混入其它子系统（11-易经等）+ 影子样本 → reflection 必须按 `source` 归属过滤。

### 测试

- 新增 `tests/test_reflection_sample_quality.py` 4 项：reconcile 排除、缺失 PnL 标记、胜率只统计有效样本、
  跨目录源解析 + shadow 样本排除。

---

## [v1.20] - 2026-11-18 (d_star 校准口径正式启用 + reflection 样本排查)

### 变更

- **`EVOLUTION_DSTAR_WAIT_MODE=calibrated` 已启用**（云端 drop-in `10-dstar.conf`，margin=0.30）。
  重启后 N4 实测：`wait_mode=calibrated`；ETH/SOL `d_star=long`；BTC `d_star_calibrated=WAIT`
  （`long=0.4577` > `wait=0.5771×0.70=0.4040`，中性区正确拦截）。
- **N4 影子字段覆盖交易分支**：此前仅 WAIT 分支写 `d_star_shadow`，交易分支由 router 新建
  `path_info` 丢字段；现统一在 `d_star` 计算后构造并回填，监控可全量统计。

### 排查（F8）

- `reflection_ri` 恒 0.5 非冷启动：22 `fills` 平仓 43 笔中 **25 笔 `realized_pnl=0`**、1 笔 NULL
  （reconcile/幽灵仓清零计入统计），reflection 用 win_rate → 恒 0 → ri 恒 0.5。
  已由 15 侧 `ReflectionSampleStarved` 告警 + `23_REFLECTION_STARVED` 日报项兜住，PnL 回写待 22 域修复。

---

## [v1.19] - 2026-11-18 (d_star wait 口径校准 + 云端生效验证)

### 修复

- **Level0 wait 量纲失配**：`wait = R_smooth × R_reflexivity` 是两维 [0,1] 乘积，量纲系统性低于
  单维 `R_up/R_down`。实测 `R_smooth` p90=0.164 → wait≈0.07，方向代价最低 0.31 → `d_star=WAIT`
  结构性恒胜。新增 calibrated 口径 `wait=(1-R_smooth)×R_reflexivity` + 中性区
  `min(R_up,R_down) ≤ wait×(1-margin)` 才交易。
- **开关默认 legacy（行为不变）**：`EVOLUTION_DSTAR_WAIT_MODE=legacy|calibrated`（默认 legacy）、
  `EVOLUTION_DSTAR_WAIT_MARGIN`（默认 0.30）。N4 事件新增 `d_star_shadow`
  （`d_star_calibrated` / `costs` / `costs_calibrated` / `wait_mode` / `wait_margin`）供云端影子对比。

### 验证

- **云端生效确认**（重启 `dreambuddy-entry23` 后）：N9 `ess_top_direction=long`（F1 生效）、
  `vol_threshold=1.9303/2.1578`（F2 生效）；`vol_ratio=0.4226/0.2406` → `ripple_is_source=False`
  → `ri=0.5` 属正确行为（无放量），非缺陷。
- **真实 K 线 walk-forward**（`scripts/backtest_ri_gate.py --klines`，BTC/ETH/SOL × 300×1H，5bps/边）：
  legacy 100% WAIT；flip MDD 32.97%(4h)/59.77%(24h)；**flip+30% 中性区 MDD 3.91%(4h)/10.37%(24h)，
  4h 累计 +21.07%** → 裁决采用 flip + 30% 中性区，开关暂关。

### 文档

- §6.5 补「F4 实际事件 n=339」「真实 K 线 walk-forward」「ri 与 d_star 关系」三段结论。
- FIXLIST F4 `[!]`→`[x]`，F7 `[!]`→`[-]`（`0.55` 属 `get_ri_action` 口径，非缺陷）。

---

## [v1.18] - 2026-11-18 (ri 恒 0.5 根因修复 + 恒定值诊断流程固化)

### 修复

- **`ESDirectionProvider` 跳过无方向 top1**：此前只取 ESS 第一组合，而 top1 常为纯离场组合
  （`direction=both`）→ `ess_top_direction=""` → `detect_ripple_source` 恒 False →
  `ripple_ri` 回落 0.50 → `ri=0.50` → `tier=probe`。现按 ESS 降序取首个含 `long/short` 的组合。
- **涟漪放量门槛改为波动率自适应**：`threshold = clamp(1.20+25σ_day, 1.30, 2.50)`（20 日已实现波动率），
  替代固定 2.0；模拟触发率 0.12% → 3.38%（σ_1h=0.003）。`EVOLUTION_RIPPLE_VOL_RATIO/LIQ_CHANGE` 仍可覆盖。
- **新增验证脚本** `scripts/backtest_ri_gate.py`：模拟放量触发率 + d_star 两种 wait 口径对比
  （A -118%/MDD75%，B +0.6%/MDD22%，含 5bps/边），支持 `--events` 读实际 N2 分布。
- **N9 诊断字段**：新增 `ri/tier/ess_top_direction/vol_ratio/ripple_is_source/ripple_ri/reflection_ri/reflection_eligible`。

### 文档

- 新增 §6.5「ri/tier/d_star 诊断基线」，判定 F1–F7 与证据链。
- 新增 [FIXLIST-ri-tier-dstar-20261118.md](./FIXLIST-ri-tier-dstar-20261118.md)，逐项状态可追踪。
- 固化 SKILL：`.trae/skills/dream-signal-chain-diagnosis/SKILL.md`。

---

## [v1.17] - 2026-11-18 (23 与 11 解耦：公共执行下沉 22 + 单一 owner)

### 架构变更

- **23 不再依赖 11**：不 import 11 模块、不写 11 路径。BCRM 方向/BDSM 估值/BTC regime/方向态由
  `adapters/indigenous_factors.py` 自产（`EVOLUTION_INDIGENOUS_FACTORS` 默认 on）；交易索引改读
  22 `runtime/position_ledger.db` 的 `fills`；K 线走 18 `fetch_candles`；事件状态、K 线缓存、
  回测脚本统一落 23 目录。
- **公共执行下沉 22**：SL/TP 补挂 `sltp_reconcile.py`、账本对账 `reconcile_ledger()`、
  幽灵仓清零 `close_ghost_position()`；23 只消费执行结果做反思/ESS。边界见
  [22 TD §7](../../22-执行引擎中心/docs/TECHNICAL_DESIGN.md#7-统一持仓账本与执行兜底2026-11-18)。
- **单一 owner 切换**：云端启用 `dreambuddy-entry23`（300s）与 `dreambuddy-exit23`（60s）；
  `yijing-polling-trader` 停用并 disable；保留 `yijing-data-server`(8765) 与 BCRM/BDSM 非交易能力。

- **监控锚定**：节点→指标→告警→证据的一页索引见
  [15 TD §13.9](../../15-监控告警系统/docs/TECHNICAL_DESIGN.md#139-监控点--交易链路节点锚定索引v2112026-11-18)，
  单一维护点在 15，本文只保留节点语义，不复制映射。

### 稳定性修复

- 平仓数量解析：`float` 保留小数合约，兼容 `net`/单仓，账本与名义价值回退，按 `lotSz`
  向下对齐，不足 1 手升级全平。
- 22 对账：受管源数量以交易所为准、对账源均价同步、关闭陈旧行；历史手工流水不覆盖（幂等）。
- 幽灵仓：`on_ghost` 自动清零账本，不再每轮重复告警。
- 失败归因：exit 失败逐条打印 `symbol/reason`；FO-2 降级日志补 `flags=[...]`。

### 验收

- `22/tests/test_position_ledger.py` 10 项通过；23 exit/ledger 相关 19 项通过。
- 云端 exit23 连续三轮 `checked=6 hold=6 executed=0 failed=0`；交易所持仓 6 = 22 账本 6。

---

## [v1.16] - 2026-11-14 (M1-e：开仓循环下沉 EvolutionEntryLoop)

### 核心成果

23 从「有脑无手」变为**自主承接开仓编排**：`EvolutionEntryLoop` 以可注入 callable 的形式接收 11 侧闸门/定容依赖，在 23 内部完成闸门链 → 定容 → SL/TP 定价 → 22 网关下单，11 只保留薄 adapter 与成交落账。对应 SPEC：`.trae/documents/SPEC-23域信号频率-BCRM方向-执行权收口.md` §M1-e。

### 1. 新增 `execution/entry_loop.py`（`EvolutionEntryLoop`）

- 构造注入 18 个 callable：authority / blacklist / fuse / has_position / cooldown / direction_state / subpool / short_ban / equity / track_mult / asset_class / macro_constraint / used_notional / min_sz / price / sltp / on_shadow / on_opened / on_blocked
- 闸门链（顺序冻结）：execution_authority → 黑名单 → `u_open × cbr_sim` 耦合 → 组合熔断 → 去重 → 冷静期（28800s）→ direction_state → 子池上限 5 → 方向集中度 70%（count≥3 且 tier≠trend）→ probe 上限 2 → 禁空分层豁免 → 40/43 配额门
- 定容：`equity × leverage(min 2000) × 轨道乘数 × u_open × 分层 pos_mult × cap_mode`，钳位 2000；probe 地板 `minSz×px×1.2`（`EVOLUTION_PROBE_MIN_SZ_FLOOR`），standard 地板 250U
- SL/TP：`sltp_fn` 优先，缺省按 tier/ATR 兜底；下单经 `TradeExecutionGateway`（22），`decision_id` 由 `ExecutionOutbox` 幂等去重
- 单闸异常 FAIL-OPEN（`_call()` 捕获并 WARN），不阻塞交易热路径；返回 `{status, gate, reason, notional_usdt, result, decision_id}`
- ATTR 日志：`[P2-S4b][ATTR] exec_path=23.entry_loop→22.gateway`

### 2. 11 侧收口

- 删除 `polling_trader._evolution_build_position`（约 790 行）
- 新增 `_evolution_entry_loop()`（惰性构建 + 注入 16 个 11 侧 callable，gateway 变化时重建）
- 新增 `_evolution_entry_build()`（KlineEventHandler `build_position_callback` 目标，恒返回 None）
- 新增 `_on_evolution_entry_shadow()` / `_on_evolution_entry_opened()`（SL/TP 兜底 + `_verify_algo_sltp` + `position_tracker.open_position`，快照保留 d_star/u_open/ri/ftc/tier）

### 3. 验收证据

- 23 全量 **162 passed**（含新增 `tests/test_evolution_entry_loop.py` 27 项）；11 `-k evolution` **54 passed**；`py_compile` / `ruff` / `black` 通过
- 本地端到端冒烟：伪造 tracker + fake gateway → 下单、SL/TP 兜底、落账均通过
- 云端：commit `e5433117` → origin/main → ff-only 部署 → `yijing-polling-trader.service` active，日志 `[P2-S4b]` 正常、部署后 0 ERROR

---

## [v1.15] - 2026-10-14 (Shadow 验证自动放量门禁)

### 核心成果

把「Shadow 验证 ≥7 天且正向 → 放量」从人工操作变为**自动、可审计、可回滚**：目标开关在影子期（False）每日评估 A2 门禁态，满足「≥7 个自然日且出现过态A」→ 自动 `set_switch(target, True)`。对应 SPEC/PLAN：`SPEC-Shadow验证自动放量门禁.md` / `PLAN-Shadow验证自动放量门禁.md`。

### 1. 新增 `core/shadow_activation_gate.py`（ShadowActivationGate）

- **状态唯一入口，O(1) 读文件、无 DML**；原子写（tempfile + os.replace）；缺失/损坏 → 空状态（FAIL-OPEN，不激活）
- 门禁规则：`valid_days` = 去重有效观测日（`method ∉ {insufficient_samples, error}` 且 `n ≥ 500`）；`has_positive` = 出现态A；`eligible = valid_days ≥ 7 且 has_positive`
- `maybe_activate`：惰性每日 ≤1 次 spawn 评估子进程（`last_eval_attempt_date` 守卫，失败也写）；满足条件 → `set_switch(True)` + `activated_at` + 认知 record（B 级）
- `reconcile_from_disk`：启动恢复放量（补齐 `set_switch` 不落盘的缺口）

### 2. 新增 `core/shadow_ate_evaluator.py` + `scripts/shadow_ate_eval.py`

- `evaluate_and_record`（**含 DML**）在独立子进程运行，交易主链路零 DML 负担
- 复用 `build_ate_samples` → `CausalEngine.estimate_ate` → `classify_ate_state` 产出当日证据

### 3. 接线

- `evolution_pipeline.EvolutionPipeline.__init__` → `reconcile_from_disk`（FAIL-OPEN）
- `contradiction_identifier.PrimaryContradictionIdentifier.identify()` 头部 → `maybe_activate`（O(1)，先于路径分析，保证 <2 路径时也会尝试）

### 4. 开关与硬约束

| 开关 | 状态 |
|------|------|
| `enable_shadow_auto_activation` | **True**（治理设施；本身不改交易行为）|
| `enable_causal_historical_samples` | 默认值保持 **False**（仅运行期放量，不改配置默认）|

- HC-AGI-08：`min_n = 500` 不下调；HC-AGI-02 / FAIL-OPEN 不变；HC-AGI-07 满足条件才放量

### 5. 验收证据

- 新增测试 **19 项全绿**（`test_shadow_activation_gate.py` #1-#12 + spawn 正/反向；`test_shadow_ate_evaluator.py` #13-#14；`test_shadow_gate_wiring.py` 接线 2 项）
- 对照：7 天态B → 不激活；6 天 + 第 7 天态A → 激活；状态文件损坏 → 不激活不抛；`activated_at` 已存在 → reconcile 放量

### 6. 诚实边界

- 源B 为静态文件 → 恒态B → **单靠源B 永不触发**；门禁只保证「真实态A 出现即自动放量」，**不制造效应**（SPEC §12.1）
- 真正能走通的放量路径是源A（实时矛盾样本）累积出真实态A

---

## [v1.14] - 2026-10-14 (A2：因果 ATE 历史样本接入 + 经济显著性三态门禁)

### 核心成果

`CausalEngine.estimate_ate` 从「恒 `insufficient_samples` 中性降级」变为**可估计、可复现、如实报告**；调制契约由 A1 恒定 ×0.95 改为**经济显著性三态门禁**（SPEC-A2 v5）。

### 1. 新增 `core/causal_sample_store.py`（CausalSampleStore）

- **双源独立估计、绝不混合**：源A（`contradiction_samples.json`，≥500 独用）优先；否则源B（`gene_data/shadow_rl_samples.jsonl`，X4 去 R_up 防共线，treatment=`R_up>median` 预注册）
- 退化保护（treatment 单水平 / 类占比过低 → 返回空）；源B 单例内存缓存（mtime+size 失效）；全程 FAIL-OPEN

### 2. `causal_engine.py`：ATE 统计口径强化

- CI 改 **stationary block bootstrap**（块长 ⌈n^(1/3)⌉，seed42），因 causalml 仅 i.i.d. bootstrap（重叠样本失真）
- 返回增补 `ci_method` / `effect_size`(Cohen's d) / `positivity` 诊断 / `trial_count` / `fdr_adjusted`

### 3. `contradiction_identifier.py`：接入 + 三态门禁

- `classify_ate_state`：态A（CI 不含 0 且 |ate|≥τ）→ 方向调制 ×1.15/×0.85；态B（CI⊆(−τ,+τ)）→ no-op；态C → no-op（回收旧恒定 ×0.95）
- τ=SESOI（交易成本折算，默认 0.05，稳健性 {0.02,0.05,0.1}，预注册禁事后反推）
- `label_previous` 标注即落盘；`_enhance_with_causal_ate` 新增历史样本输入 + ATE 结果 TTL 缓存

### 4. 开关与硬约束

| 开关 | 状态 |
|------|------|
| enable_causal_historical_samples | **False**（HC-AGI-07 默认关，Shadow 验证后开启）|

- HC-AGI-08：`MIN_SAMPLES=500` 不下调；HC-AGI-02/FAIL-OPEN 不变

### 5. 验收证据

- 全量源B n=279,570 → `causalml_dml`，ate=0.001631，CI[−0.00185, 0.00512]，d=0.0227，ci_method=`block_bootstrap`；τ 三档均落**态B → no-op**
- 报告：`docs/audit_reports/a2_ate_effectiveness_20261014_171700.md`

---

## [v1.13] - 2026-10-07 (基因创新治理：版本控制+三级审核门禁+FTCEvolutionBridge 接入)

### 核心成果

FTCEvolutionBridge.run_gene_innovation 正式接入交叉验证层质变事件，新增基因库版本控制（快照+回滚）和三级审核门禁（Schema+统计+相对提升）。

### 1. 版本控制 (GeneVersionManager)

- **自动快照**：新基因写入前自动备份整个 `strategy_genes/` 到 `versions/v{timestamp}_{uuid}/`
- **一键回滚**：`rollback(version_id)` 先快照当前状态再恢复指定版本
- **版本清单**：`list_versions()` 返回所有版本元数据（时间戳/基因数/触发源）
- **唯一版本号**：timestamp + uuid 后缀，避免同秒覆盖

### 2. 三级审核门禁 (GeneAuditGate)

| 门禁 | 校验内容 | 来源 |
|------|---------|------|
| 1. Schema | 新基因必须符合 condition schema（防止 bad_genes 错误） | 新增 |
| 2. 统计 | N ≥ 100 且 ESS ≥ 0.5 | 已有 |
| 3. 相对提升 | 新基因 ESS > 现有均值 × 1.1 | 新增 |

- 审核日志写入 `audit_log.jsonl`
- 未通过任一门禁则拒绝写入

### 3. FTCEvolutionBridge 接入

- **触发点**：`_select_optimal_path` 中 `quality_change=True` 时调用 `run_gene_innovation`
- `_get_ftc_evolution_bridge()` 懒初始化
- `ftc_ess_convergence` 从 `_last_shift_result` 获取

### 4. 开关状态

| 开关 | 状态 |
|------|------|
| enable_gene_innovation | True |
| enable_gene_version_snapshot | True |
| enable_gene_audit_gate | True |

### 5. 测试

- 新增 `test_gene_governance.py`（6 测试）
- 43 个相关测试零回归

---

## [v1.12] - 2026-10-07 (Granger 双链路 + head_multipliers 完整接入)

### 核心成果

交叉验证层 4 个开关全部开启，实现完整双链路（Granger 过去 + Attention 现在）+ head_multipliers 跨轮传递到 NeuralSDE。

### 1. Granger 因果链接入

- **数据源**：从 `market_data["close"]` 价格序列派生 3 维度因子
  - technical: 收益率序列（动量）
  - fundamental: 价格偏离 MA20（均值回归）
  - macro: 20 期滚动波动率（波动率制度）
- **收益率**：对数收益率 `diff(log(price))`
- **触发条件**：价格序列长度 ≥ 30
- **输出**：G_dim + G_confidence，无显著因果时 G_dim=None（降级）

### 2. head_multipliers 完整接入

- `deep_reasoning_engine.reason()` 新增 `head_multipliers: Optional[np.ndarray]` 参数
- 传递链：`reason → neural_sde_forecast → NeuralSDE.forecast(head_multipliers=)`
- **跨轮传递**：`_select_optimal_path` 中保存 `self._last_head_multipliers`，下一轮路径发现时传入 `reason()`
- 转换：`CrossValidationGate.head_adjustment_to_array(dict) → (n_heads,) ndarray`

### 3. 开关状态（全部开启）

| 开关 | 状态 |
|------|------|
| enable_cross_validation_gate | True |
| enable_granger_pipeline | True |
| enable_attention_aggregator | True |
| enable_head_multipliers_adjustment | True |

### 4. 测试

- 新增 `test_cv_full_integration.py`（5 测试）
- 57 个相关测试零回归

---

## [v1.11] - 2026-10-07 (交叉验证层接入 evolution_pipeline 主流程)

### 核心成果

CrossValidationGate 正式接入 `_select_optimal_path()` 主流程，4 个 agi_config 开关配置完成（默认 False），confidence_mult 应用于路径评分，质变事件自动记录到认知系统。

### 1. agi_config 开关（4 个，默认 False）

| 开关 | 作用 |
|------|------|
| `enable_cross_validation_gate` | 交叉验证层总开关 |
| `enable_granger_pipeline` | Granger 因果链（G_dim） |
| `enable_attention_aggregator` | Attention 聚合（A_dim） |
| `enable_head_multipliers_adjustment` | head_multipliers 调整 |

### 2. evolution_pipeline 集成

- **集成点**：Phase 2.5（结构断裂检测之后、弹性约束之前）
- **A_dim**：从 `primary_contradiction.dimension` 获取（现在主矛盾）
- **G_dim**：优先 GrangerPipelineAdapter，失败降级为 None（Q4 降级模式）
- **structural_break**：复用 Phase 2 的 `self._last_structural_break`
- **confidence_mult**：应用于路径评分（一致→1.15 加分，分歧→0.9 减分）
- **质变事件**：`quality_change=True` 时调用 `CognitiveBridge.record_quality_change()`
- **返回值**：新增 `cross_validation` 字段

### 3. FAIL-OPEN 保证

- 开关关闭 → `cv_result` 默认 `{confidence_mult:1.0, ...}`，不影响现有评分
- 任何子组件异常 → 捕获并返回中性结果
- `quality_change` 兼容 bool/dict 两种格式

### 4. 测试

- 新增 `test_cv_pipeline_integration.py`（4 测试）
- 44 个相关测试零回归

---

## [v1.10] - 2026-10-07 (矛盾 Transformer 交叉验证层：v0.8 勘误落地 + 前置 P0 修复)

### 核心成果

矛盾论与 Transformer 融合方案 v0.8 发布，SPEC 评审 v1.2 的 8 项勘误全部应用；3 项前置 P0 修复（TDD-PRE-001/002/003）落地并通过 15 项现有测试零回归。

### 1. 文档勘误（8 项，融合方案 v0.7 → v0.8）

- §10.11.1 `divergence_count` 字段表述修正（"已有"→"实现后将包含"），补充 BTC persistence 推荐范围（30m=[5,7]/1h=[7,10]/1d=[10,14]/1w=[14,20]）
- §10.11.2 `reversion_rate` 0.05→0.15（OU 离散过程 r=1-exp(-Δt/τ)，18 期回归 5% 容差；原 0.05 实际需 59 期），EM 算法→OU 离散过程
- §10.11.3 FOMC 对齐逻辑修正（24h 非对齐 FOMC 6 周）
- §10.11.5 Q5 权重表更新（CUSUM→Welch's t-test，HMM→Markov-Regression，threshold 临时 0.4）
- 新增 §5.1.5a 替代框架对比（5 框架 walk-forward，v0.7 夏普 2.85 排 1）
- 新增 §10.11.4a Q4 单链路 SPRT 在线监测（p0=0.75/p1=0.50，ASN≈73）

### 2. 前置 P0 修复（TDD-PRE-001/002/003）

- TDD-PRE-001: [structural_break_detector.py](../dreambuddy_evolution/core/structural_break_detector.py) `detect_correlation_break` 从 `breaks_cusumolsresid`（statsmodels 0.13+ 移除）改为 `scipy.stats.ttest_ind` Welch's t-test，叠加 `abs(mean_diff)>0.3` 效应量阈值
- TDD-PRE-002: `MarkovRegression(maxiter=100)` → `maxiter=500`，修复 HMM 100% ConvergenceWarning
- TDD-PRE-003: [contradiction_shift_accumulator.py](../dreambuddy_evolution/core/contradiction_shift_accumulator.py) 新增 `consecutive_count` 字段 + `quality_change_log.jsonl` 落盘机制，`STRUCTURAL_BREAK_THRESHOLD` 临时 1.0→0.4

### 3. 测试

- 新增 `test_structural_break_detector_fixes.py` / `test_contradiction_shift_accumulator_fixes.py`
- 15 项 `test_phase2_causal.py` 零回归

### 4. TDD-CV 核心实现（交叉验证层）

- TDD-CV-001: [attention_aggregator.py](../dreambuddy_evolution/core/attention_aggregator.py) — head-weight 求和聚合输出 A_dim
- TDD-CV-002: [cross_validation_gate.py](../dreambuddy_evolution/core/cross_validation_gate.py) — §5.1 五步算法 + Q1~Q5 优化（Bayesian 校准 / floor-ceiling-mean reversion / 冷却期 / 三级降级+SPRT / 加权共识）
- TDD-CV-003: head_multipliers 收敛性验证（r=0.15，20 期回归 [0.95, 1.05]）
- TDD-PRE-004: [sprt_monitor.py](../dreambuddy_evolution/core/sprt_monitor.py) — SPRT 序贯概率比检验（p0=0.75/p1=0.50, α=0.05, β=0.10），集成到 CrossValidationGate 降级模式

### 5. TDD-CV-004: 5 框架 walk-forward 对比验证

- [framework_comparison.py](../dreambuddy_evolution/core/framework_comparison.py) — 5 框架（交叉验证/Bayesian/互信息/Shapley/Granger）配对 walk-forward + DSR + PBO + Holm-Bonferroni 校正
- BTC 30m 87598 期实测：F1 交叉验证 OOS 夏普 7.77, DSR=1.0，显著优于 F2/F4/F5（adj_p<0.001），与 F3 互信息相当
- 结果: framework_comparison_result.json（未入库）

### 6. TDD-CV-005: Step 2/4/5 落地 — GrangerPipelineAdapter + head_multipliers 接入 + 自进化闭环阶段1

- TDD-CV-Step2: [granger_pipeline_adapter.py](../dreambuddy_evolution/core/granger_pipeline_adapter.py) — 包装 GrangerCausalityChecker，3 维度 Granger 检验 + Bonferroni 多重比较校正（α/ (3×max_lag)）
  - 修复 [granger_causality_checker.py](../dreambuddy_evolution/core/granger_causality_checker.py) statsmodels 0.15 兼容：`grangercausalitytests(verbose=)` 移除 + `adfuller(result_object=)` 兼容回退
- TDD-CV-Step4: `CrossValidationGate.head_adjustment_to_array()` — dict→(n_heads,) ndarray；`deep_reasoning_engine.neural_sde_forecast(head_multipliers=)` 接入 NeuralSDE.forecast
- TDD-CV-Step5 阶段1: `CognitiveBridge.record_quality_change()` — 质变事件→认知记忆 record（B 级，tags=质变/交叉验证/自进化/矛盾论）；granger_reestimate_trigger 信号已在 CrossValidationGate 输出
  - FTCEvolutionBridge 基因创新触发：待交叉验证层稳定运行后接入（渐进策略，见 §10.12 P1-B）
- TDD-CV-006 消融实验: [poc_cv_ablation.py](../dreambuddy_evolution/core/poc_cv_ablation.py) — 5 组对比（全功能/无Q2/无Q5/无Q4/纯Attention）
  - 结果: E0 全功能夏普 1.57，E2 无 Q5 降至 1.35（-0.22），E4 纯 Attention 归零。Q5 类型加权 + 双链路交叉验证是核心价值来源
  - CrossValidationGate 新增 `enable_structural_break_weighting` 开关（Q5 可独立关闭）

---

## [v1.9] - 2026-10-05 (NeuralSDE 路径依赖升级 + v2 上线 + 第 3 轮 PoC 反模式修正)

### 核心成果

NeuralSDE 第 2/3 轮架构优化完成, 路径依赖 SDE 超越 GARCH 3.3x, v2 已上线为 `neural_sde_v1.pt` (生产最优).

### 1. 第 2 轮 (TDD-010/011/012, 已 PASS)

PoC v2 (200ep MSE + sig_dim=15 + z-score 归一化):
- **MAE=269.51** vs GARCH=881.14, **ratio=0.31** (优于 GARCH 3.3x) ✅ PASS
- 权重: neural_sde_v1_path_sig_v2.pt（未入库）
- 报告: neural_sde_v1_poc_tdd007_v2.json（未入库）
- 测试: 12 个新测试 (TDD-010 z-score / TDD-011 不截断 / TDD-012 QLIKE) + 86 全套无回归

3 个根因修复:
- TDD-010: [neural_sde_model.py](../dreambuddy_evolution/core/neural_sde_model.py) `_compute_log_sig` 拆分 raw + z-score 归一化 (跨样本统计 mean/std), 解决 log_sig 第 3 维 ~7 vs S_t ~2 内部尺度不一致
- TDD-011: `DEFAULT_SIG_DIM=4 → 15` 适配 SignatureEngine esig depth=3 实际输出 (不截断, pad zeros 兼容 numpy 6 维)
- TDD-012: `NeuralSDETrainer(loss_type="qlike"|"mse")` 支持 QLIKE 波动率 loss (验证后确认不适合价格预测, 回退 MSE)

### 2. 第 3 轮 (TDD-013 multitask + 数据扩充, 部分反模式)

TDD-013 多任务 loss (0.7 MSE + 0.3 QLIKE):
- [neural_sde_model.py#L899-L944](../dreambuddy_evolution/core/neural_sde_model.py#L899) `_compute_loss` 添加 `multitask` 分支
- 4 个新测试全通过, 90 个全套测试无回归 (49 NeuralSDE + 41 deep_reasoning)

**4 实验 PoC 矩阵** (含 2 个反模式):

| 实验 | Loss | 数据 | final_loss | NeuralSDE MAE | GARCH MAE | ratio | 闸门 |
|------|------|------|------------|---------------|-----------|-------|------|
| v2 (生产最优) | MSE | 17k (1h, 2y) | 0.0073 | **269.51** | 881.14 | **0.31** | ✅ PASS |
| v3 | multitask | 88k (30m, 5y) | 72.677 | 244676 | 324 | 753.87 | ❌ FAIL |
| v3b | MSE | 88k (30m, 5y) | 0.00219 | 512 | 332 | 1.54 | ❌ FAIL |
| v3c | MSE | 80k (1h, 10y) | 0.00246 | 569.76 | 844.85 | **0.67** | ✅ PASS |

### 3. 两个新反模式 (已记录认知库 VM-1791189381322, A 级)

1. **multitask loss 权重失衡**: QLIKE 分量数值 (~72) 远大于 MSE 分量 (~0.002), 0.3*QLIKE 主导优化 → 价格路径发散 (与纯 QLIKE 同症状). 权重 0.7/0.3 是经验值, 实际需基于 loss 分量尺度归一化后加权.
2. **数据频率改变导致 horizon 时长不可比**: 30m K 线 horizon=20=10h vs 1h K 线 horizon=20=20h, 直接 MAE 不可比; GARCH baseline MAE 也变 (881→332). 必须保持预测窗口时长一致.

### 4. v2 生产上线

- [scripts/train_neural_sde.py](../dreambuddy_evolution/scripts/train_neural_sde.py) `select_best_version()` 自动比对所有版本 MAE, 将最优复制为 `neural_sde_v1.pt`
- v2 (MAE=269.51) 已复制为 [neural_sde_v1.pt](../dreambuddy_evolution/data/neural_sde_v1.pt), [deep_reasoning_engine.py#L81](../dreambuddy_evolution/engines/deep_reasoning_engine.py#L81) 加载此版本
- 训练报告: `neural_sde_v1.training_report.json` (MAE=269.51, ratio=0.31, passed=True, sig_dim=15, loss_type=mse)

### 5. 数据扩充资产

新增 Binance 数据下载脚本: [scripts/download_binance_klines.py](../dreambuddy_evolution/scripts/download_binance_klines.py) (公共 API 无需 auth, 支持 symbol/interval/years 参数)
- `btc_close_10y.json` (79941 点 1h 9y, $4308 → $86417) — v3c 使用
- `btc_close_30m.json` (87598 点 30m 5y) — v3/v3b 使用 (验证为反模式, 不再用)

### 6. 统计严谨性现状修正

修正旧评估 (VM-1791180503233 2026-10-05 早期) "无 p 值/效应量/置信区间/样本外验证" 判断 — 已过时. 实际 80 次出现 p_value/effect_size/confidence_interval/walk_forward 横跨 13 文件 (gene_promotion_stats 18 次, walk_forward_validator 9 次, granger 4 次, reflexivity 7 次). 评分 5/10 → 7/10.

### 决策与遗留

- ✅ **生产模型**: v2 (MAE=269.51, ratio=0.31, 优于 GARCH 3.3x)
- ✅ **备选**: v3c (MAE=569.76, ratio=0.67, 优于 GARCH 1.48x, 大数据集)
- ❌ **放弃**: multitask loss 0.7/0.3 固定权重 (反模式)
- ⏸ **未来**: regime detection + 分 regime 训练 (解决 v3c MAE 退化根因), 或自适应 multitask 权重

### 测试统计

- NeuralSDE 相关测试: 49 个 (4 文件: test_neural_sde_optimization + test_neural_sde_forecast_history + test_path_signature_drift_net + test_neural_sde_model)
- deep_reasoning + signature: 41 个
- 总计: 90 个无回归

---

## [v1.8] - 2026-09-11 (Phase 3 链路断裂修复 — 审计发现的 3 个断裂点)

### 核心发现

Phase 3 审计发现与 Phase 4 完全相同的"写入链路断裂"反模式——模块已实现+测试全通过，但模块间数据流断裂，导致哲学逻辑链未完全闭合。

### 断裂1 — HJB lagrangian 矛盾调制从未生效（环节⑤）

- **根因**: `_value_iteration()` L268 调用 `lagrangian()` 不传 `primary_contradiction`；`_select_optimal_path` 先跑 HJB 后识别矛盾（顺序错误）
- **修复**: 
  - [hjb_solver.py](../../23-四层闭环自进化交易架构/dreambuddy_evolution/core/hjb_solver.py) `solve()` + `_value_iteration()` 新增 `primary_contradiction` 参数
  - `_value_iteration()` 内部调用 `lagrangian()` 时传入 `primary_contradiction`
  - `_select_optimal_path` 调整执行顺序：先识别矛盾 → 再跑 HJB 传入 `primary_contradiction`

### 断裂2 — TrendContinuationScorer 从未接入 pipeline（环节③）

- **根因**: TrendContinuationScorer 模块完整+11测试通过，但 `evolution_pipeline.py` 中无任何调用，`continuation_score` 恒为 0.5
- **修复**: `_select_optimal_path` 在矛盾识别后调用 `TrendContinuationScorer.score()`，为每个路径填充 `continuation_score`/`cause_score`/`effort_result` 字段

### 断裂3 — ContradictionFeedback 回流未闭环（环节④）

- **根因**: `get_feedback()` 的 `adjust_weight({}, outcome)` 传空 dict 而非实际 primary_contradiction；回流结果无人消费
- **修复**: 
  - `_select_optimal_path` 存储识别结果到 `self._last_primary_contradiction`
  - `get_feedback()` 传入 `self._last_primary_contradiction` 而非空 dict
  - 存储 `self._contradiction_weight_factor` 供下次 `identify()` 使用（闭环）

### 测试统计

- 总测试文件：62 个（+3 新增测试类）
- 总测试用例：812 个（+7 新增）
- 全部通过

### 哲学逻辑链修复效果（修正后）

| 环节 | v1.6 声称 | 实际审计 | v1.8 修复后 |
|:---|:---:|:---:|:---:|
| ③ 趋势延续性 | 80% | 40%（空壳） | **80%** |
| ④ 验证回流 | 75% | 50%（半闭环） | **75%** |
| ⑤ 最小阻力 | 90% | 70%（断裂） | **90%** |

---

## [v1.7] - 2026-09-11 (Phase 4 市场理解补齐 — 三个写入链路打通)

### 核心发现

Phase 4 的三个子任务模块已有基础实现，但**写入链路断裂**——模块只读返回结果，从未写回消费方状态，导致功能空壳。本次修复打通三个数据写入链路。

### Gap 2 — RegimeClassifier 写回战略层状态

- **SubSystemBridge**: 新增 `set_btc_regime(regime, cls)` + `attach_trader(trader)` 方法
- **KlineEventHandler**: AGI 增强点 E 输出 `agi_btc_regime` 后写回战略层 shadow 状态（仅非 NEUTRAL）
- **polling_trader**: 创建 KlineEventHandler 后注入 trader 引用到 bridge
- **关键设计**: NEUTRAL 不写回（避免覆盖真实值），写入 `_five_domain_state_shadow.btc_regime[cls]`
- 7 个 TDD 测试（新建 `test_subsystem_bridge_btc_regime.py`）

### Gap 1 — PatternDetector 接入 BCRM2.0 技术评估

- **entry_signal_governor**: `compute_bcrm_entry_weight_factor()` 新增 `pattern_factor: float | None = None` 可选参数
- **降权逻辑**: `_apply_pf()` 对非 veto 决策应用形态因子降权，头肩顶看跌+evo_dir=LONG 时 `weight_factor = max(0.3, base * (1 - abs(pf) * 0.3))`
- **KlineEventHandler**: 存储 `_last_agi_pattern` 供 `_evolution_build_position` 读取
- **polling_trader**: 从 `self._kline_handler._last_agi_pattern` 提取 pattern_factor 传入
- **向后兼容**: 默认 0.0/None 等价旧行为
- 6 个 TDD 测试（扩展 `test_evolution_entry_bcrm_soft_weight.py` Group 4）

### Gap 3 — 三因子共振做空模块

- **ThreeFactorShortDetector**（新建 `three_factor_short.py`）: 头肩顶看跌 + BTC regime=WEAK + ETF 流出三因子全满足时允许 SHORT_BAN 豁免
- **三因子条件**: `pattern_factor <= -0.5` + `btc_regime == "WEAK"` + `etf_flow_norm < -0.1`
- **polling_trader**: 五维状态读取前调用 detector 写入 `_fds.three_factor_short_signal["crypto_usdt"]`
- **安全侧 FAIL-OPEN**: 任一因子缺失/异常 → False（维持 SHORT_BAN 铁律，保守侧）
- **受 `enable_three_factor_short` 开关控制**
- 8 个 TDD 测试（新建 `test_three_factor_short.py`）

### 测试统计

- 总测试文件：59 个（+3 新增）
- 总测试用例：776 个（+21 新增）
- 全部通过

---

## [v1.6] - 2026-09-11 (Phase 3 主要矛盾识别 + 最小阻力路径设计落地)

### 新增 — Phase 3.1 PrimaryContradictionIdentifier

修复 L3 路径计算层哲学断裂：从"所有矛盾平均化下求最小阻力"升级为"识别主要矛盾→主要矛盾下调制阻力→最小阻力路径"。

- **PrimaryContradictionIdentifier**: 三步法主要矛盾识别器（共振检测→冲突裁决→主导性评估）
- **共振检测**: 多路径方向一致度，矛盾论§矛盾主要方面量化
- **冲突裁决**: 4维评分法（力量对比+时间紧迫性+证据一致性+市场影响权重），对齐[矛盾分析法.md](../../2-KNOWLEDGE/3-THEORY/矛盾分析法.md) §三 Step2
- **主导性评估**: Wyckoff Cause/Effect + Effort/Result + Minervini 趋势模板增强矛盾强度
- **8 维矛盾映射**: C1-C8 → 6 路径来源（bdsm/trend_following/bcrm/strategic/deep_reasoning/synthesized/l2_gene）
- HC-AGI-18: 异常 FAIL-OPEN 返回 neutral 兜底
- HC-AGI-23: 至少 2 路径才做矛盾分析
- 10 个 TDD 测试

### 新增 — Phase 3.2 TrendContinuationScorer

- **TrendContinuationScorer**: Minervini SEPA 8 条件趋势模板 + VCP 波动率收缩 + Wyckoff 因果/量价
- **趋势模板**: price>ma150/ma200, ma150>ma200, ma200 上升, ma50>ma150/ma200, 52 周区间
- **VCP**: T2/T1 ≤ 0.75 → 1.0，线性衰减至 0.0
- **Cause**: (consolidation_bars - 10) / 50 标准化
- **Effort/Result**: 量价同向 → 0.8，背离 → 0.3
- HC-AGI-20: 字段缺失取 0.5 中性兜底
- 11 个 TDD 测试

### 扩展 — Phase 3.3 lagrangian 矛盾强度调制

- **lagrangian() 新增 primary_contradiction 参数**: 向后兼容（不传则不调制）
- **对齐主要矛盾**: L × (1 - 0.3×strength) 阻力降低
- **逆向主要矛盾**: L × (1 + 0.5×strength) 阻力升高（重心原则）
- HC-AGI-19: 调制后 L ≥ 0.001 下限保护
- 7 个 TDD 测试（扩展 test_hjb_variational_solver.py）

### 扩展 — Phase 3.4 _select_optimal_path 集成

- **评分公式 v3.0**: base_score × HJB增强 × 矛盾强度增强 × 趋势延续性增强
- **矛盾强度增强**: 对齐加分 ×(1+0.2×strength)，逆向减分 ×(1-0.3×strength)
- **趋势延续性增强**: ×(0.8+0.4×cont)
- **新增开关**: enable_contradiction_identifier / enable_trend_continuation / enable_contradiction_feedback（默认 True）
- **向后兼容**: market_data 可选参数，开关全关等价 v1.5
- 5 个 TDD 测试（扩展 test_evolution_pipeline.py）

### 新增 — Phase 3.5 验证回流闭环

- **ContradictionFeedback**: 验证结果回流调整矛盾权重
- **成功升级**: weight_factor = 1.0 + 0.1×min(1, n_trials/10)
- **失败降级**: weight_factor = max(0.3, 1.0 - 0.2×fail_streak)
- HC-AGI-22: weight_factor ∈ [0.3, 1.5]
- 7 个 TDD 测试

### 哲学逻辑链修复效果

| 环节 | v1.5 实现度 | v1.6 实现度 | 修复方式 |
|:---|:---:|:---:|:---|
| ① 多路径=多矛盾 | 85% | 90% | 路径增加矛盾维度标签 |
| ② 识别主要矛盾 | 30% | **85%** | PrimaryContradictionIdentifier 三步法 |
| ③ 趋势延续性 | 40% | **80%** | TrendContinuationScorer 回流 |
| ④ 回测+小仓验证 | 50% | **75%** | ContradictionFeedback 回流 |
| ⑤ 最小阻力计算 | 70% | **90%** | lagrangian 矛盾调制 |

### 测试统计

- 总测试文件：56 个（+3 新增）
- 总测试用例：755 个（+40 新增）
- 全部通过

---

## [v1.5] - 2026-09-11 (L3 HJB/变分法最优路径求解器 + 哲学差距分析)

### 新增 — Phase 2.6 HJB/变分法最优路径求解器

架构图要求 L3 路径计算层包含"HJB/变分法"最优路径求解，原实现为简化 argmin。本次实现真正的 HJB PDE 数值求解器 + 变分法欧拉-拉格朗日路径优化器。

- **HJBPathSolver**: 离散化 HJB PDE 逆向动态规划，求解值函数 V(p,t) + 最优策略 π*(p,t)，终端条件 V[:,T]=0，GBM 转移概率高斯窗 ±2σ
- **VariationalPathOptimizer**: 蒙特卡洛路径集合上欧拉-拉格朗日梯度下降，compute_action 严格复用 PathIntegralEngine 公式
- **solve_optimal_path 三级降级链**: HJB → 变分法 → argmin（HC-AGI-17）
- **新增硬约束**: HC-AGI-15（网格≥32×16）、HC-AGI-16（收敛1e-6≥3轮）、HC-AGI-17（异常强制降级）
- **新增 AGI 开关**: `enable_hjb_solver` + `enable_variational_opt`（默认 True）
- **DeepReasoningEngine 集成**: `find_min_resistance_path` 优先 HJB/变分法，FAIL-OPEN 降级 argmin
- **EvolutionPipeline 集成**: `_select_optimal_path` 注入 HJB 值函数（30% 权重调整 score；后续 `enable_hjb_dominant=True` 增强模式已提升到 70%）
- 23 个 TDD 测试，715 全量测试 0 失败

### 分析 — L3 哲学逻辑链差距（"主要矛盾→阻力最小"）

从哲学角度深度评估"最优路径=发现主要矛盾→阻力最小"逻辑链的实现程度：

| 环节 | 哲学要求 | 实现度 | 核心差距 |
|:---|:---|:---:|:---|
| ①多路径=多矛盾分析 | 6种路径来源对应6类矛盾 | 85% | 路径间并行收集，无对抗/共振分析 |
| ②识别主要矛盾 | 矛盾间对抗→主导者 | **30%** | **核心断裂**：独立评分取最高，非矛盾间比较识别主导者 |
| ③趋势延续性 | 延续性信号回流路径层 | 40% | trend_strength/ADX 在数据层计算但未回流路径发现层 |
| ④回测+小仓验证 | 验证结果回流确认矛盾 | 50% | ShadowRL/Counterfactual 验证后未回流闭环 |
| ⑤最小阻力计算 | 主要矛盾内求阻力最小 | 70% | HJB 的 Lagrangian 未融入矛盾强度调制 |

**核心结论**: 数学算法层已完备，但哲学意图层存在核心断裂 — 当前是"所有矛盾平均化下求最小阻力"，不是"识别出的主要矛盾下求最小阻力"。

**完善方向**（详见 SPEC-主要矛盾识别与最小阻力路径设计.md）：
1. 新增 `_identify_primary_contradiction()` 步骤：共振检测 + 冲突裁决 + 主导性评估
2. HJB `lagrangian()` 接受矛盾强度调制：主要矛盾方向阻力降低，次要方向阻力升高
3. 趋势延续性信号作为路径 `continuation_score` 字段回流
4. 小仓验证结果回流调整矛盾权重形成闭环

### 测试统计

- 总测试文件：53 个
- 总测试用例：715 个
- 全部通过

---

## [v1.4] - 2026-09-11 (P2+P3 接入)

### 修复 — P2 CBR 系统扩展（形态案例接入）

删除新建的 `case_library.py`，改为扩展现有 CBR 系统（11-易经推理系统/scripts/memory_l4/），统一交易案例归属。

- **CBRCase 新增字段**: `pattern`（价格形态）+ `case_type`（trade/pattern），`to_feature_dict` 同步更新
- **CBRQuery 新增字段**: `pattern`（查询形态特征）
- **相似度权重**: `DEFAULT_CASE_SIM_WEIGHTS` 新增 `pattern: 0.15`；`sim_funcs` 新增 `CategoricalSimilarity` 形态精确匹配
- **regime_gate TOP_DROP 接入 CBR**: 检测到头肩顶时检索历史形态案例（FAIL-OPEN），结果注入 `cbr_context`
- **删除 case_library.py**: 统一归 CBR，避免平行库
- 7 个 TDD 测试（test_p2_cbr_extension.py）

### 修复 — P3 AGI 模块懒初始化接入 pipeline

之前 10 个 AGI 模块（causal_engine/signature_engine/path_integral 等）已完整实现（508-808 行），但未接入 pipeline。新增 5 个懒初始化方法到 `evolution_pipeline.py`：

- **CausalEngine 懒初始化**: `_get_causal_engine()` — Phase 2 因果推断
- **SignatureEngine 懒初始化**: `_get_signature_engine()` — Phase 2.5 签名方法
- **PathIntegralEngine 懒初始化**: `_get_path_integral()` — Phase 2.5 路径积分
- **UncertaintyQuantifier 懒初始化**: `_get_uncertainty_quantifier()` — Phase 5 不确定性量化
- **MetaCognitionGate 懒初始化**: `_get_meta_cognition_gate()` — Phase 5 元认知门
- 所有模块 FAIL-OPEN：异常返回 None，不阻塞交易
- 6 个 TDD 测试（test_p3_agi_pipeline.py）

### 四系统统一关系

```
知识库(Markdown) → knowledge_to_gene → 基因库(JSON)
                                              ↓
                                         FTC 组合 → 开仓
                                              ↓
                                    CBR 记录案例(含形态案例)
                                              ↓
                                    CS 评分(0.4·d* + 0.3·ESS + 0.3·CBR)
                                              ↓
认知系统(MCP) ← recall/record/verify（开发经验，独立闭环）
```

### 测试统计

- 总测试文件：52 个
- 总测试用例：692 个
- 全部通过

---

## [v1.3] - 2026-09-11 (P0+P1 接入)

### 修复 — P0 已实现模块接入实盘链路

之前 RegimeGateSwitch、TrendFollowingEngine、GridTradingEngine、ShadowRLTrainer 四个模块都已实现且测试通过，但 `evolution_pipeline.py` 中没有 import 它们——策略引擎和学习闭环都是空转状态。

- **RegimeGateSwitch 接入 pipeline**: `evolution_pipeline.__init__` 初始化 `_regime_gate`；`_discover_paths` 新增 regime 路由路径（TREND→trend_following, RANGE→grid_trading, CRISIS→pause）
- **TrendFollowingEngine 路由接入**: TREND regime 时 `_discover_paths` 添加 trend_following 路径
- **GridTradingEngine 路由接入**: RANGE regime 时 `_discover_paths` 添加 grid_trading 路径
- **ShadowRLTrainer 接入**: `__init__` 初始化 `shadow_rl_trainer` 实例（FAIL-OPEN）
- **run_symbol 返回 regime**: 新增 regime 检测，返回结果新增 `regime` 字段
- 8 个 TDD 测试（test_pipeline_integration.py）

### 修复 — P1 PatternDetector + weight 接入

- **PatternDetector 接入 regime_gate**: `detect_regime` 新增 `klines` 参数，头肩顶 confidence≥0.5 → 返回 `TOP_DROP`；`route_strategy` 新增 TOP_DROP → `pattern_short` 做空信号
- **基因 weight 接入 shadow_backtest**: 新增 `load_gene_weight()` / `calc_weighted_pnl()` / `should_trade()`；weight=0 跳过交易；shadow JSON 和汇总新增 `weighted_pnl_pct` + `weight` 字段
- 6 个 TDD 测试（test_p1_integration.py）

### 测试统计

- 总测试文件：50 个
- 总测试用例：679 个
- 全部通过

---

## [v1.2] - 2026-09-11

### 新增 — 趋势跟踪+正金字塔加仓引擎

- **`engines/trend_following/trend_following_engine.py`** 趋势跟踪引擎（海龟规则）
  - `DonchianChannel` — 20/55 日通道突破信号
  - `ATRStopCalculator` — 2×ATR 止损，4%~15% 上下限保护（HC-TF-01）
  - `PyramidingPositionSizer` — 正金字塔加仓，最多 4 个 Unit，每 0.5N 加仓 1 Unit（HC-TF-02）
  - `TrendExitRule` — 2N 止损或反向突破离场
  - 10 个 TDD 测试全部通过

### 新增 — 网格交易引擎

- **`engines/grid_trading/grid_trading_engine.py`** 网格交易引擎（ATR 自适应间距）
  - `GridParameterCalculator` — ATR×乘数计算网格间距，单格预算比例
  - `GridRiskGate` — 8% 硬止损，趋势市暂停网格（HC-TF-05）
  - 8 个 TDD 测试全部通过

### 新增 — RegimeGateSwitch 市场状态路由

- **`engines/regime_gate.py`** 市场状态路由闸门
  - `detect_regime()` — ADX + 波动率比率 → TREND/RANGE/CRISIS（HC-TF-03）
  - `route_strategy()` — TREND→趋势跟踪，RANGE→V15+网格，CRISIS→暂停（HC-TF-07 FAIL-OPEN）
  - 8 个 TDD 测试全部通过

### 新增 — ShadowRL 训练闭环（Phase 1 AGI 完成）

- **`core/shadow_rl_trainer.py`** 从骨架升级为完整训练器
  - 新增 `SimplePolicy` 类 — REINFORCE policy gradient（纯 numpy，不依赖 finrl）
  - `train_policy()` — 从骨架升级为真实训练，支持 `epochs` + `gene_id` 参数
  - `predict()` — 状态→动作概率 softmax 输出
  - `act()` — 返回概率最大的离散动作
  - `fit()` — REINFORCE + baseline 策略梯度训练，返回 loss_history + episode_reward
  - 8 个新增 TDD 测试，原有 22 个测试无回归

### 新增 — 扩展回测数据

- BTC 4H K线从 600 bar 扩展到 **1500 bar**（2026-01-04 ~ 2026-09-11，8 个月）
- 影子验证样本从 1201 增至 **3104 条**（超过 ShadowRLTrainer.MIN_SAMPLES=2000 阈值）
- ShadowRL Phase3 **自动激活**（3104 ≥ 2000）
- 5 个基因已 promote（CD-ATR-EXPANDING, CD-KNOW-ICT-ORDERBLOCK, CD-NECKLINE-BREAK, CD-KNOW-HEAD-SHOULDERS, CD-KNOW-MOMENTUM-BREAK）

### 新增 — 双向回测 + 动态方向

- `shadow_backtest.py` 支持双向交易（long + short）
- Donchian 突破根据突破方向动态选择多空（上突破做多/下突破做空）
- ATR 扩张 + ADX 趋势根据 SMA20/+DI/-DI 动态选择方向
- P0~P3 优化：方向动态化→权重调整→新信号→ADX 阈值

### 新增 — 新基因

| 基因 | 类型 | 说明 |
|:---|:---|:---|
| CD-DONCHIAN-20-BREAK | condition | 20 日通道突破 |
| CD-DONCHIAN-55-BREAK | condition | 55 日通道突破 |
| CD-DONCHIAN-10-BREAK | condition | 10 日短期突破 |
| CD-ATR-EXPANDING | condition | ATR 波动率扩张 |
| CD-ADX-GT25-TREND | condition | ADX>25 趋势识别 |
| CD-ADX-LT25-RANGE | condition | ADX<25 震荡识别 |
| CD-BOLL-WIDTH-NARROW | condition | 布林带收窄 |
| CD-NECKLINE-BREAK | condition | 颈线跌破做空 |

### 新增 — AGI 评估报告

- `SPEC-AGI升级蓝图.md` 与行业对比评估完成
- 理论架构领先（签名+路径积分+因果+Neural SDE 独一无二）
- Phase 1 完成度 100%（ShadowRL 训练闭环已落地）

### 更新 — 文档同步

- ENGINEERING_INDEX.md v1.0→v1.2：新增 15+ 引擎模块、21 个 core 模块、48 个测试文件
- TECHNICAL_DESIGN.md v1.1→v1.2：扩展回测结果、ShadowRL 训练闭环验证
- 技术债务更新：ShadowRL Phase3 从"未激活"标记为"已解决"

### 测试统计

- 总测试文件：48 个
- 总测试用例：665 个
- 全部通过

---

## [v1.1] - 2026-09-10

### 新增 — 策略知识→基因库三层准入机制

- **TECHNICAL_DESIGN.md** 新增三层准入设计（§2.4 三层准入架构 + §3 候选基因生成 + §7 影子验证结果）
  - Layer 0 候选区：7 个经典模式 GeneCandidate JSON（Livermore/Wyckoff/Darvas/ICT/VWAP/动量/头肩）
  - Layer 1 影子验证区：N≥10 + 胜率≥50% 准入门槛，BTC 4H 600 bar 回测驱动
  - Layer 2 实盘基因库：现有 N≥100 + ESS≥0.5 门槛不变

### 新增 — 影子验证脚本

- `scripts/shadow_backtest.py` BTC 4H 回测引擎
  - 对每个候选基因逐 bar 计算模式触发 + 模拟开仓/平仓
  - 输出 JSON + JSONL 样本到 `gene_data/shadow_validation/`
  - 回测结果：7 个基因均触发，ICT OrderBlock 最有潜力（N=35, 胜率49%, PnL+0.34%）

### 新增 — 候选基因（7 个 GeneCandidate JSON）

| 基因 | 分类 | 来源文档 |
|:---|:---|:---|
| CD-KNOW-LIVERMORE-PP | trend | Livermore关键点交易法.md |
| CD-KNOW-WYCKOFF-SPRING | reversal | Wyckoff量价四阶段.md |
| CD-KNOW-DARVAS-BOX | trend | DarvasBox箱体突破.md |
| CD-KNOW-ICT-ORDERBLOCK | reversal | ICT-SmartMoney加密版.md |
| CD-KNOW-VWAP-REVERSION | reversal | VWAP均值回归策略.md |
| CD-KNOW-MOMENTUM-BREAK | momentum | 动量反转双策略.md |
| CD-KNOW-HEAD-SHOULDERS | reversal | 经典技术形态汇总.md |

### 更新 — TECHNICAL_DESIGN.md 状态确认

- RAG 热路径代码确认完好（之前误判丢失，实际 4 函数 + 3 接入点 + 2 平仓接入全部存在）
- 自进化监控（yijing_monitor）为 oneshot 脚本，本地由 launchd / 云端由 systemd timer 定时调度，运行正常
- 策略知识不进 CS 公式（硬约束确认）
- 影子模式红线：影子验证区基因只记录不干预参数

---

## [v1.0] - 2026-09-07

### 新增 — 文档四件套

- **ENGINEERING_INDEX.md** v1.0：模块工程索引（目录地图/文件清单/核心流程/配置参数/测试体系）
- **TECHNICAL_DESIGN.md** v1.0：技术设计文档（四层架构/双起点触发/三层仓位/SL-TP兜底/数据管线/权重体系/稳定性证明）
- **API_SPEC.md** v1.0：接口规格文档（13个核心类/函数的完整签名+输入输出字段表）
- **CHANGELOG.md** v1.0：本文件

### 新增 — 高频进化增强（2026-09-06）

#### 双起点触发
- `engines/reflection_scanner.py` 新增 ReflectionScanner（反思学习扫描器）
  - 从系统级交易索引库（TradeIndexBuilder）统计币种历史胜率
  - `reflection_ri` 映射: win_rate 0.5→0.50, 0.6→0.56, 0.7→0.62, 1.0→0.80
  - 样本量折扣: n=1→0.72, n=2→0.85, n≥3→1.0
- `engines/kline_event_handler.py` 双起点聚合: `ri = max(ripple_ri, reflection_ri)`
  - `signal_source` 字段标记哪个起点触发

#### 三层仓位分级
- `engines/kline_event_handler.py` 三层分级替代固定 u=0.1:
  - probe(ri≥0.40, ×0.4) / standard(ri≥0.55, ×0.7) / trend(ri≥0.70, ×1.0)
  - Regime乘数: STRONG_TREND_BULL ×1.20, RANGING ×0.80, TREND_BEAR ×0.50 等

#### SL/TP 兜底
- `polling_trader.py` `_evolution_build_position` 建仓后立即设置止损止盈:
  - probe: SL=5%, TP=10%
  - standard: SL=3%, TP=6%
  - trend: SL=2%, TP=4%
  - Regime调整: ranging→SL×1.3/TP×0.8, trend_up→TP×1.2

#### 系统级交易索引库
- `engines/trade_index_builder.py` 新增 TradeIndexBuilder:
  - 自动发现JSONL+SQLite交易记录源（扫描深度5层）
  - 统一字段口径，按trade_id去重
  - 索引库: `.workbuddy/trade_index/all_trades_index.jsonl`
  - 验证结果: 83笔/25币/4源

#### 50币种池 + 美股代币配额
- `adapters/coin_scanner.py` 增强:
  - US_STOCK_COINS白名单130+支美股
  - US_STOCK_RATIO=0.5 配额
  - 美股成交量门槛300K USDT（加密5M USDT）
- `polling_trader.py` 币种池合并: 基础24 + 扫描50 = 50币

### 新增 — 数据管线打通（2026-09-05）

- `adapters/data_pipeline.py` DataPipelineAdapter 统一数据管线装配器
- `adapters/okx_market.py` OKXMarketAdapter（K线+Ticker+持仓）
- `adapters/data_center.py` DataCenterAdapter（data_center.db衍生品）
- `adapters/sentiment_bridge.py` SentimentBridge（SentimentEngine桥接）
- `adapters/ess_provider.py` ESSDirectionProvider（策略基因ESS方向）
- `adapters/subsystem_bridge.py` SubSystemBridge（子交易系统信号）
- `adapters/cognitive_bridge.py` CognitiveBridge（Phase3预留接口）
- `adapters/capital_rotation.py` CapitalRotationAdapter（资金轮动检测）
- `adapters/traditional_finance.py` TraditionalFinanceBridge（Regime/Kelly/Vol）
- `adapters/ripple_provider.py` RippleDataProvider（涟漪关联币数据）
- `adapters/narrative_adapter.py` NarrativeAdapter（叙事标签适配）
- `adapters/path_library.py` PathLibrary（最优路径库）

### 新增 — FTC金融思维链层（2026-09-06）

- `adapters/ftc_orchestrator.py` FTCOrchestrator（FTC编排器）
- `adapters/ftc_executor.py` FTC执行器
- `adapters/ftc_schema.py` FTC数据模式
- `adapters/ftc_similarity.py` FTC相似度
- `adapters/ftc_combiner.py` FTC组合器
- `adapters/ftc_gene_innovation.py` FTC基因创新
- `adapters/ftc_evolution_bridge.py` FTC进化桥接
- `adapters/ftc_backtest.py` FTC回测

### 已有功能（基线）

- **L1 ResistanceVector**: 5维阻力向量计算（R_up/R_down/R_smooth/R_flow/R_reflexivity）
- **Level0 路径代价**: d* = argmin 代价方向
- **L2 StrategyGene**: 策略基因库 + ESS排序（28条件 + 16动作 + 组合库）
- **L3 ShadowRLTracker**: 影子RL样本追踪（Phase3激活gmax变异）
- **L4 BellmanVTracker**: V(s) TD(0)时序差分更新
- **RippleEngine**: 涟漪扩散引擎（龙头检测 + R1/R2/R3三层扩散）
- **ReflectionEngine**: 后验反思引擎（CS一致性 + 四维奖惩表）
- **TightCouplingOrchestrator**: 紧耦合7步闭环编排器
- **TradeSettlementBridge**: 平仓反思桥接器
- **Modifiers**: 三修饰子（情绪/资金流/叙事）
- **EvolutionPipeline**: 四层闭环pipeline编排器
- **Weights**: 权威权重唯一源（ESS 4:4:2, R_REFL 4:3:3, CS 0.4:0.3:0.3, CM 4:3:3）

### 已知问题

- **`_mode_cache` 属性错误**: ETH/SOL 仓位（在SL/TP代码前开的仓）在SLTP sync时触发 `'PollingTrader' object has no attribute '_mode_cache'`。这是pre-existing bug，`_mode_cache` 在 `__init__` L912 初始化，但evolution仓位的SLTP sync路径可能跳过init。待修复。

---

**文档版本**: v1.4
**最后更新**: 2026-09-11
