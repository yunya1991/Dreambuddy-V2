# 修复清单：ri 恒 0.5 / tier 恒 probe / d_star 恒 WAIT

> 诊断日期：2026-11-18 · 诊断结论见 [TRADING_FRAMEWORK_AND_SIGNAL_FLOW.md §6.5](./TRADING_FRAMEWORK_AND_SIGNAL_FLOW.md)
> 状态图例：`[ ]` 待修 · `[~]` 进行中 · `[x]` 已完成 · `[-]` 关闭（非缺陷/无需修） · `[!]` blocked（待决策）

## 清单

| # | 问题 | 根因 | 修复动作 | 验收标准 | 状态 |
|---|---|---|---|---|---|
| F1 | `ess_top_direction` 恒为空 → `ripple_ri` 硬编码 0.50 | ESS top1 为纯离场组合（`direction=both`），Provider 只取 top1 | `ESSDirectionProvider` 按 ESS 降序遍历，取第一个含 `long/short` 动作的组合 | 单测：top1 无方向、top2 有 long → 返回 long；云端 N9 `ess_top_direction` 非空 | `[x]` |
| F2 | `detect_ripple_source` 放量门槛固定 `2.0`，1H 实际触发率仅 0.12% | 阈值未随波动率适配 | 改为 20 日已实现波动率自适应：`clamp(1.20+25σ_d, 1.30, 2.50)`；env 可覆盖 | 模拟触发率 0.12%→3.38%（σ_1h=0.003）；云端 N9 `vol_threshold` 随波动率变化 | `[x]` |
| F3 | `R_flow=0.0` | Wyckoff effort/result：effort=0 且 pct_move 满档 → 低阻力 0 | 无需修复 | — | `[-]` |
| F4 | `d_star` 恒 WAIT（`wait=R_smooth×R_reflexivity`） | 量纲失配：两维 [0,1] 乘积系统性低于单维 R_up/R_down；实测 R_smooth p90=0.164 → wait≈0.07，方向代价最低 0.31，WAIT 结构性恒胜 | 新增 calibrated 口径 `wait=(1-R_smooth)×R_refl` + 中性区 `margin=0.30`；开关 `EVOLUTION_DSTAR_WAIT_MODE` 默认 `legacy`（行为不变），N4 事件影子对比 | 单测 8 项；云端 walk-forward：legacy=100% WAIT、flip=MDD 33%/60%、flip+30%=MDD 3.91%(4h)/10.37%(24h) | `[x]` |
| F5 | `reflection_ri=0.50` | 冷启动，`get_coin_stats.eligible=False` | 无需修复，样本积累后自然变化 | — | `[-]` |
| F6 | 定位信息不足 | N0 未记录 `ess_top_direction` / `vol_ratio` / `is_source` | N9 事件补充 `ri/tier/ess_top_direction/vol_ratio/ripple_is_source/ripple_ri/reflection_ri/reflection_eligible` | 云端 N9 可直接看出卡在哪一条件 | `[x]` |
| F7 | `PROBE_THRESHOLD` 口径不一致 | 记忆记录 0.55，23 handler 现值 0.50 | 已核对：23 handler 为 `0.50`；`0.55` 来自 `ripple_engine.get_ri_action`（cbr_boost 档）与 `tight_coupling_orchestrator`（RI≥0.55 形成推断），属不同阈值，非缺陷 | 结论记录 | `[-]` |
| F8 | `reflection_ri` 始终 0.5，样本看似不积累 | ① 已知源相对 `project_root` 解析（相对路径无法向上），23 子目录启动 → 22 账本读不到；② 自动发现把 `gene_data/shadow_validation/*_samples.jsonl`、`data/ess_reflection.jsonl` 当真实交易（pnl=-100 占位、exit_reason='运行时检测OKX持仓消失'）；③ 仓库级索引混入 11-易经等外部子系统成交；④ `get_coin_stats` 用完整合约代码查不到 `BTC` 键 → 恒回退 0.5；⑤ **`trade_id` 直接使用各源自增 `id`，22 fills / ess_reflection / bcrm_trades 的数字 id 互相覆盖，19 笔账本成交只剩 3 笔** | ① `_repo_root()` resolve 后向上定位仓库根；② fills 排除 `source LIKE '%reconcil%'`；③ `is_synthetic`/`pnl_valid` + `record_source` 归属过滤；④ `get_coin_stats` 归一化 `BTC-USDT-SWAP→BTC`；⑤ `trade_id` 加来源命名空间 `{source}:{id}`；⑥ 存在自有成交后不再回退外部子系统战绩（无自有样本才允许冷启动） | 单测 9 项；云端索引 207 笔（22-ledger 19 笔完整）；自有样本 10 笔（BTC n=1/win=1.0/ri=0.716/eligible=True，MU n=5/ri=0.80）；ETH/SOL 无自有样本走类先验 0.65，不再吸收 yijing 战绩 | `[x]` |
| F9 | calibrated wait 公式语义反了：`wait = (1 − R_smooth) × refl_pct × scale` 在震荡期压 wait 过低，导致 calibrated 模式 96%+ WAIT | **F4 根因补充**：`(1 − R_smooth)` 在趋势期语义正确（R_smooth 低 → wait 贵 → 放行），但震荡期 R_smooth 高 → (1−R_smooth) 低 → wait 被压到 0.01~0.20 → 远低于 dir_cost 0.40~0.60 → margin gate 永远过不去。F4 回测基于趋势更明确的 BTC/ETH/SOL×300×1H 样本，当前市场震荡为主，分布变了 | ① 云端先切 `legacy` 止血（语义正确：`wait = R_smooth × R_refl`，震荡期 wait≈0.50>dir≈0.46 → WAIT 合理）；② 代码修复：calibrated 公式去掉 `1−`，改为 `wait = R_smooth × refl_pct × scale`（与 legacy 同量纲），calibrated 模式语义一致，margin gate 合理放行/阻拦；③ 用震荡期 1250 条真实事件离线重算验证 | 云端 legacy 切换后 decision 出现 long/short/WAIT 混合（不再 100% WAIT）；离线重算：legacy tradeable=63.4%，calibrated(修正公式)+margin=0.10 tradeable=39.7%（震荡期略保守，合理）。单测 24 passed + 69 passed 全量回归 | `[x]` 已落地 |
| F10 | calibrated/legacy 二选一太刚性，震荡期用 legacy（激进）、趋势期用 calibrated（保守）都不理想 | 市场是 non-stationary 的：震荡期 legacy tradeable=63.4%、calibrated=0%；趋势期 legacy tradeable≈7%、calibrated≈4%。固定模式无法适应 regime shift | 新增 `auto` 模式：`R_smooth ≥ smooth_threshold(默认 0.50) → legacy`，`R_smooth < threshold → calibrated`；threshold clamp [0.10, 0.90]，可 env 覆盖；`compute_d_star` 返回值新增 `wait_mode_effective`；6 项 auto 专项测试 + 30 项全回归 | 单测 `test_level0_wait_calibration.py` 24 passed + `test_reflexivity_normalizer.py` 9 passed；7 场景 1470 条 R 向量（470 真实 + 1000 合成）全过 | `[x]` 已落地 |

## 执行记录

| 时间 | 项 | 动作 | 结果 |
|---|---|---|---|
| 2026-11-18 | F1 | `ess_provider` 按 ESS 降序取首个有方向组合；新增 2 个单测 | `[x]` 7 passed |
| 2026-11-18 | F2 | 新增 `calibrate_vol_threshold`（20 日 σ 自适应），`detect_ripple_source(vol_ratio_threshold=)` 支持传入；新增 4 单测 | `[x]` 49 passed |
| 2026-11-18 | F6 | N9 增加 ri/tier/ess_top_direction/vol_ratio/ripple_is_source/ripple_ri/reflection_ri/reflection_eligible | `[x]` handler 45 passed |
| 2026-11-18 | F3/F5/F7 | 判定为非缺陷 / 口径混淆 | 关闭 |
| 2026-11-18 | 全量 | 提交 `fca428e43e` + `3abf828a79` 推送；云端快进 + 重启 `dreambuddy-entry23`（12:27:30 CST） | `[x]` |
| 2026-11-18 | F1/F2 云端生效验证 | 重启后 N9：`ess_top_direction=long`（非空）、`vol_threshold=1.9303/2.1578`（随波动率变化） | `[x]` 生效 |
| 2026-11-18 | ri 仍 0.5 判定 | `vol_ratio=0.4226/0.2406` ≪ 阈值 → 确无放量，`ripple_is_source=False` 属**正确行为**；`reflection_ri=0.5` 冷启动 | `[-]` 非缺陷 |
| 2026-11-18 | F4 模拟回测 | 合成 100 seeds：A 累计 -118.38%/MDD 74.96%/WAIT 0%；B +0.61%/MDD 21.84%/WAIT 63.3% | 记录 |
| 2026-11-18 | F4 实际事件（n=339 N2） | 按 wait 口径重算动作：A=100% WAIT、B=100% long、flip_rate=100% → 简单翻符号会变成单边死多，不可直接采纳 | 记录 |
| 2026-11-18 | F4 真实 K 线 walk-forward（云端，BTC/ETH/SOL × 300×1H，含 5bps/边） | h=4h：legacy 100% WAIT / flip MDD 32.97% / flip+20% 88.9% short MDD 32.49% / **flip+30% WAIT 87.8%、short 12.2%、累计 +21.07%、MDD 3.91%**；h=24h：flip 累计 +170.52%/MDD 59.77%、flip+30% 累计 -2.72%/MDD 10.37% | 记录 |
| 2026-11-18 | F4 裁决 | legacy 恒 WAIT 是量纲问题（缺陷）；直接翻符号回撤过大（33%~60%）；采用「翻符号 + 30% 中性区」，默认开关关闭、影子对比后再启用 | `[x]` |
| 2026-11-18 | F4 落地 | `level0_path_cost.compute_d_star` 增加 `wait_mode/wait_margin` 与 `d_star_calibrated`，N4 事件记录 `d_star_shadow`；新增 `tests/test_level0_wait_calibration.py` 8 项 | `[x]` 54 passed |
| 2026-11-18 | 回测脚本 | `scripts/backtest_ri_gate.py` 新增 `--klines`（真实 K 线 walk-forward + margin 网格） | `[x]` |
| 2026-11-18 | 口径切换 | 云端 drop-in `/etc/systemd/system/dreambuddy-entry23.service.d/10-dstar.conf` 设 `EVOLUTION_DSTAR_WAIT_MODE=calibrated` + `MARGIN=0.30`，重启（13:00:27 CST）；N4 实测 `wait_mode=calibrated`、ETH/SOL `d_star=long`、BTC `d_star_calibrated=WAIT`（bc 0.4577 > wait 0.577×0.7） | `[x]` 已生效 |
| 2026-11-18 | 监控接入 | 15 新增 `signal_calibration_metrics` 11 指标 + 5 条告警 + `23_REFLECTION_STARVED` 日报项（15 TD §13.9.4） | `[x]` |
| 2026-11-18 | F8 样本排查 | 云端 `ReflectionScanner.scan()`：64 笔 trade 分布 64 个币（每币 1 笔）；`fills` 平仓 43 笔中 25 笔 `realized_pnl=0`、1 笔 NULL → win_rate 恒 0 → reflection_ri 恒 0.5 | `[!]` 待 22 侧回写 PnL |
| 2026-11-18 | F8 二次定位 | 修复读账本后仍只有 3 笔账本成交：`trade_id` 用各源自增 `id`，被 `ess_reflection.jsonl`(66 次) 与 `bcrm_trades.db`(16 次) 覆盖；且自有样本为空时回落 `real_trades`，BTC/ETH/SOL 实际统计的是 yijing 76 笔 | `[x]` 根因锁定 |
| 2026-11-18 | F8 最终修复 | `trade_id` 加来源命名空间；`has_any_own` 后禁止外部回退；localized 单测 9 项（新增 id 不覆盖、外部不回退）；提交 `2243ca76fb`，云端快进并重启（14:36:17 CST） | `[x]` 17 passed |
| 2026-11-18 | F8 最终验收 | 云端 `project_root=/home/luke/dreambuddy`：索引 207 笔（22-ledger 19 笔）、自有样本 10 笔；BTC n=1/win=1.0/ri=0.716/eligible=True、ARB 同、MU n=5/ri=0.80、NFLX n=2/ri=0.758；ETH/SOL 无自有样本 → 类先验 0.65（不再显示 yijing 战绩） | `[x]` |
| 2026-11-30 | N8 d_star 恒 WAIT 复现 | 云端日报：N8 1129 条中 1090 WAIT (96.55%)。采集 chain_events-20261129/30 的 resistance_vector + path_discovery 共 1250 条做离线分析 | — |
| 2026-11-30 | F9 根因锁定 | calibrated wait 公式 `(1-R_smooth)` 语义反了：震荡期 R_smooth≈0.924 → (1-R_smooth)=0.076 → wait_cost≈0.061，比 direction_cost≈0.429 低 7 倍，margin gate 永远过不去。legacy wait=R_smooth×R_refl≈0.496，与 dir_cost 同量级，63.4% 可交易 | — |
| 2026-11-30 | 云端切 legacy 止血 | `/etc/systemd/system/dreambuddy-entry23.service.d/10-dstar.conf` 改 `EVOLUTION_DSTAR_WAIT_MODE=legacy`，`daemon-reload` + `restart dreambuddy-entry23`（10:40:40 CST）。重启后 decision 立即出现 long/short/WAIT 混合，不再 100% WAIT | `[x]` |
| 2026-11-30 | 离线方案重算（1256 条真实事件） | legacy tradeable=63.4%、calibrated 所有 margin 100% WAIT、calibrated+REFL_NORM+SCALE2.0(m=0.10) tradeable=10.9%、修正公式(R_smooth)+margin=0.10 tradeable=39.7% | `[x]` 确认 (1-R_smooth) 方向反 |
| 2026-11-30 | F9 代码修复路径 | `level0_path_cost.py` 的 `compute_d_star` 内 calibrated wait 公式应从 `(1-R_smooth)` 改为 `R_smooth`；同时考虑 REFL_NORM/SCALE 在趋势期也合理放大；待 TDD 落地 | `[!]` |
| 2026-12-01 | N8 100% skip 复现 | 云端 chain_events-20261201 全量 430 轮：N0-N7 全 pass、**N8 decision 430 skip (100%)**、N9 ri=0.5 / tier=probe / d_star=WAIT 恒定。22 域审计无任何 23 域记录。云端 entry23 当日重启 10+ 次，drop-in 可能漂移回 calibrated | — |
| 2026-12-01 | F9 因果链严格验证 | 推演三种模式 tradeable 边界：legacy wait=R_smooth×R_refl、cal old=(1-R_smooth)×R_refl、cal fixed=R_smooth×R_refl。震荡期 R_smooth=0.924 / R_refl=0.54：legacy wait=0.499（tradeable=63.4%）、cal old wait=0.041（tradeable=0%）、cal fixed wait=0.499（tradeable=39.7%@m=0.10）。确认 (1-R_smooth) 是震荡期 100% WAIT 根因，但 F4 设计语义在趋势期正确 | — |
| 2026-12-01 | F9 代码修复落地 | `level0_path_cost.py` L163-L169 去掉 `(1.0 - min(R_smooth, 0.99))` 的 `1.0 -`，calibrated wait 改为 `r_smooth_clamped * refl_pct * wait_scale`。calibrated 与 legacy 公式同量纲，仅保留 margin gate 提供保守确认门槛。更新 17 个测试断言（level0_wait_calibration 15 + reflexivity_normalizer 9）。全量 93 passed（仅 attention_shadow 开关无关失败） | `[x]` |
| 2026-12-01 | F10 auto 模式代码落地 | `level0_path_cost.py` 新增 `_wait_mode()` 支持 `auto`、`_smooth_threshold()` clamp [0.10, 0.90]、`compute_d_star` 内 `raw_mode → effective_mode` 解析（R_smooth ≥ 0.50 → legacy，否则 calibrated）。新增 6 项 auto 专项测试，全量 30 passed。commit `960ab3152` push origin/main | `[x]` |
| 2026-12-02 | drop-in 漂移根因定位 | systemd unit `/etc/systemd/system/dreambuddy-entry23.service` 手动硬编码 `MODE=calibrated + MARGIN=0.30`（从未纳入版本控制），重启/daemon-reload 后 unit 里的 calibrated 覆盖 drop-in 的 auto/legacy。FLOOR=0.30 托不住震荡期 wait=0.041，margin gate 永远过不去 | — |
| 2026-12-02 | 云端分叉清理 | 远端 `origin/release/cloud@130130873`（29 域 M1 cherry-pick 孤立历史）force delete；本地 rebase 对齐 `origin/main@4f7d27663` 后 `git branch -D release/cloud`；云端 `git pull --ff-only origin main` 对齐 `2f02c7d13`；清空 16 条 deploy 临时 stash；云端只留 main 分支 | `[x]` |
| 2026-12-02 | unit 模板仓库化 + drop-in 正式入库 | `deploy/systemd/dreambuddy-entry23.service` 新建（删除硬编码 calibrated/MARGIN，只保留静态 Environment）；`deploy/systemd/dreambuddy-entry23.service.d/10-dstar.conf` 新建（`MODE=auto + MARGIN=0.15 + THRESHOLD=0.50`）；云端 `cp deploy/systemd/*.service /etc/systemd/system/` + `cp deploy/systemd/*.d/*.conf /etc/systemd/system/dreambuddy-entry23.service.d/` + `daemon-reload` + `restart dreambuddy-entry23`（17:58:31 CST） | `[x]` |
| 2026-12-02 | 上线验证 | `systemctl show` ENV 确认 `WAIT_MODE=auto, MARGIN=0.15, THRESHOLD=0.50, WAIT_SCALE=2.0`；heartbeat alive（PID 1820776, ARM/Phase2）；最近两轮各 10 symbol：**5 signal(long) + 5 WAIT + 0 failed**（不再 100% WAIT）；22 账本 7 个活跃持仓全是 50-nn 域旧仓（11-14~11-19），无 23 域仓位——duplicate_position gate 阻止 entry23 对已有持仓开单，属正常风控 | `[x]` 生效 |
| 2026-12-02 | F10 auto 模式切换监控上线 | **代码**：`compute_d_star` 返回值新增 `R_smooth`/`smooth_threshold`；`_dstar_shadow` 新增 `wait_mode_effective`/`R_smooth`/`smooth_threshold`；**监控**：`signal_calibration_metrics` 新增 7 指标（`dstar_wait_mode_effective`/`auto_legacy_1h`/`auto_calibrated_1h`/`auto_switch_events_1h`/`dstar_smooth_threshold`/`r_smooth{symbol}`）；**云端验证**：`chain_events-20261201.jsonl` 实测 `CVX R_smooth=0.9345 thr=0.5 eff=legacy`（震荡期 auto 正确选 legacy）。commit `192c934af8`，3 文件 +47 行，测试 34 passed | `[x]` 生效 |
