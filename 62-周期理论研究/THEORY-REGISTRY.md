# THEORY-REGISTRY — 周期理论条目登记

> 版本：v0.7（2026-12-18，R18 端点缺陷修复：首尾对称端点保护 + 端点相位降级 + 半周期硬校验）　权威性：本文件与 `theory_contract.v1.json` 为周期理论口径的 SSoT
> 规则：每条理论必须三栏齐备（可计算 / 仅叙 / 明确拒绝），缺一不入契约（SPEC §4.2）
> 证据分级：**A** 同行评审/官方一手；**B** 央行/机构/券商；**C** 研报/媒体/本仓；**D** 待核实

## 0. 来源说明（重要）

本 registry 的文献结论由 `40/docs/RESEARCH-周期理论应用-v0.1.md` 迁入并经同行评审（`40/docs/REVIEW-周期理论应用-v0.1.md`）。原始文献编号 S1–S25 见 §6。
**周金涛体系**：综述层 `docs/DISTILL-涛动周期论-v1.md`（归档），证据层已迁至 `63-金融书籍蒸馏`（14 张卡 + `DISTILL-v2.md`，L4 公开研报 2 篇 + 访谈 1 篇）；证据等级一律 C，原书 10 项待核仍未全解。

## 1. 周期条目（四条主线 + 1 分支）

### 1.1 康波（长波，45–60 年）

- **定义**：技术革命集群 + 资本积累 + 商品/价格长波驱动；四阶段（回升→繁荣→衰退→萧条）
- **可计算项**：**无**。样本约 2 轮，任何滤波/FFT/统计推断无效
- **仅叙事项**：文献相位表（`kd.v1`）、资产映射的文献观点（衰退期商品牛等，C 级，仅展示）
- **研报级证据（R2/v2，63 域卡片）**：①嵌套比例本人原话「包含 3 个房地产周期、6 个中周期、18 个库存周期」（tot-001/U1）；②四阶段长度 10/20/10/10（tot-004/U1）；③第五次康波繁荣止于 2004 美国增长高点、2005 起确认衰退（tot-002/U3 表 1）；④康波=长期总价格水平的升/降（tot-006/U2）
- **明确拒绝**：
  - 康波相位 → 方向票 / 仓位先验 / 调制器（不可检验）
  - 用能源消费 56 年周期作"可算代理"（预印本，作者自认置信度差）
  - "2019/2030 人生三次机会"作规则（单点预言，口径不可复现）
  - 以「康波商品价格最低点」判定衰退→萧条的转换点（tot-008/U2；最低点无品种/名义实际口径）
- **争议**：中周期 6 vs 9；第五次康波衰退期 2005–2019 vs 2005–2016；四阶段长度 10/20/10/10 vs 回升 20 年（均标 `disputed`，不据此断言单一权威相位）
- **文献基座**：Kondratieff 长波假说（价格与产出长波）→ 熊彼特三周期（创新集群）→ 范·杜因四阶段分期（前四次康波依据）；Solomou(1987) 明确拒绝 1856–1973 康波分期；Goldstein(1988) 以生产领先价格 10–15 年重算后转为支持；综述统计 15 项实证 **10 支持 / 5 反对** 且结论「争论不会收敛」；NBER 章节指「第 4 次康波」分期「至少可以说可疑」
- **反例 / 证伪线索**：①1970s–80s 的低迷程度显著轻于被同类归为萧条的 1872–83 与 1929–37，分期不成立；②同一"支持"结论依赖 10–15 年可变滞后才达显著，属事后拟合；③能源消费 56 年周期的置信度被原作者自评为「按科学标准很差」（预印本，不采信）
- **证据**：A（实证争议：Solomou 1987 否定、15 项研究 10:5、NBER 指第 4 次康波可疑）+ C（分期表）

### 1.2 库兹涅茨 / 地产（15–25 年）

- **定义**：住宅/建筑投资、人口迁移驱动
- **可计算项**：`HOUST`（1959→815 obs，约 3.3 轮）为主代理；`CSUSHPINSA`（1987→477 obs，约 2 轮）为辅
- **仅叙事项**：建筑周期与城镇化叙事
- **明确拒绝**：方向票
- **文献基座**：Kuznets(1930) 15–25 年平均约 20 年，以建筑业兴衰为标志（亦称建筑/房地产周期）
- **反例 / 证伪线索**：人口迁移与城镇化阶段差异导致跨国外推不可比；房价序列短（1987→）易把单轮上行误判为"周期"
- **证据**：B
- **状态**：已接入（2026-12-18 R15，R18 修正）：HOUST 采集并回填 19 DAL；40 P1b 实测 3 轮、均长 16.08y、当前 phase=**contraction**（`gate=ok`、`confidence=medium`，自 2021-05 峰后 66 个月）；仍只作 `phase_prior`

### 1.3 朱格拉（中周期，7–11 年）

- **定义**：设备投资/产能更新驱动
- **可计算项**：`GPDI`（1947→，季频）主代理 + `NEWORDER`（1992→417 obs）辅助；CF 带通 + Bry-Boschan
- **仅叙事项**：资本开支周期与利率/信贷条件的关系
- **明确拒绝**：方向票；`CAPUT` 缺失时不得声称"产能利用率相位"
- **文献基座**：Juglar(1862)《法国、英国、美国的商业恐慌与其周期的再现》，以固定资产更新/设备投资解释 7–11 年波动
- **反例 / 证伪线索**：投资周期受利率与信贷条件调制，"长度"并不稳定；用 GPDI 总量代理会混入住宅分项
- **证据**：B
- **状态**：已接入（2026-12-18 R15，R18 修正）：GPDI 为季频，引擎按观测频率推断通带（7–11y → 28–44 观测）；实测 8 轮、均长 8.38y、当前 phase=**contraction**（`gate=ok`，自 2024-10 峰后 26 个月）；`CAPUT` 免 key 不可达，产能利用率缺失时置信度降一档

### 1.4 基钦 / 库存（3–5 年）

- **定义**：库存与需求错配（梅茨勒机制）；四阶段：被动去库→主动补库→被动补库→主动去库
- **可计算项（两套，禁止混用）**：
  - CN：工业企业产成品存货同比 × 营业收入同比（营收需 PPI 平减）—— 数据本仓为零
  - US：库存/销售比（`ISRATIO`）× 销售变动（`BUSINV/ISRATIO`）—— 1992→417 obs，约 8.5 轮
- **仅叙事项**：库存周期与商品价格拐点的先后关系
- **明确拒绝**：
  - 方向票；`modulator`/`phase_prior`（增量检验未通过，见 §2）
  - 把美版相位套到加密/A 股叙事（`proxy_domain` 不同）
- **文献基座**：Kitchin 3–5 年库存周期；Metzler 库存加速机制；中国券商四阶段口径（产成品存货同比 × 工业企业营业收入同比）；美版为库存/销售比 × 销售变动
- **反例 / 证伪线索**：①两序列均为名义值，PPI 大幅波动期会假切换；②2020-03 供应链重构造成结构断点；③本仓实证：控制美林象限后对 SPX 无增量、对 BTC 60 日仅边缘且样本外 MAE 更差
- **证据**：B（研报交叉验证）
- **状态**：允许 `background_label` + `shadow_record_only`（只记录、不计权）；2026-12-18 R15 已接入 BUSINV/ISRATIO（418+418 obs），40 P1b 实测 6 轮、均长 5.62y、当前 phase=active_restock（`gate=ok`，`counts_weight=false`）；与 1:3:6:18 期望 3.33y 偏差 68.8%，记一致性告警（只告警不推断）

### 1.5 基钦分支：BTC 减半（4 年）

> 2026-12-18 用户决策：减半不再作为独立第五周期，归入基钦（`parent_cycle=kitchin` / `is_branch=true`）；4 年与基钦 3–5 年同属短周期族，减半只是供给侧时间锚，只做分支研究。

- **定义**：协议减半（每 210,000 块≈4 年）使新增供给收缩，叠加周期叙事；不是宏观周期，不参与 1:3:6:18 嵌套
- **可计算项**：`BTC/USDT 日线`（OKX，2011-08→）→ 对齐减半日归一化价格（减半日=1.0，横轴 0→1400 天）；减半日期为协议决定（A 级事实）
- **仅叙事项**：历史顶部/底部时间窗（减半后 369/525/548 天；顶部后 413/363/382 天）标带；涨幅逐轮收窄
- **明确拒绝**：
  - 方向票 / `phase_prior` / `modulator` / 写入 `macro_constraint` caps（四项全禁）
  - 价格目标位、目标区间（等同方向主张）
  - Stock-to-Flow / 彩虹带 / Pi Cycle Top 作为当前判据（样本外失效）
- **文献基座**：减半供给时间表（协议层）；S22 事后识别的时间聚类；S27 对齐减半叠加形态；S26 S2F 样本外失效记录
- **反例 / 证伪线索**：①样本仅 3 轮；②拐点由「历史新高 + ≥45% 回撤」事后识别，无实时前瞻记录；③对齐后涨幅逐轮收窄，固定阈值在波动率压缩后失效
- **证据**：C（预印本 + 媒体复盘 + 机构研究）
- **状态**：允许 `background_label` + `shadow_record_only`（只记录、不计权）；解禁需实时前瞻记录 + 多重检验显著 + 与美林 max|corr|<0.7；**计算源=40 `scripts/halving_theory.py`（唯一，产物 `theory_cycle.json#halving`；参数 `config/halving_params.json`）**；11 已于 2026-12-19 删除 4y 曲线与弹性边界/锚点大调整

## 2. 实证登记（含否证）

| 日期 | 检验 | 样本 | 结果 | 后果 |
|---|---|---|---|---|
| 2026-12-16 | 库存四阶段相位对前瞻收益的增量（控制 P2 美林象限，HAC） | 美版 1994–2026，月度；SPX 404 / BTC 147 | SPX 20d p=0.226、SPX 60d p=0.162、BTC 20d p=0.333、BTC 60d p=0.0499（4 组合多重检验不显著） | 禁止 `modulator` / `phase_prior` |
| 2026-12-16 | 走前样本外（BTC 60d，n_oos=97） | 2018-09→2026-09 | 符号准确率 60.8% vs 纯美林 54.6%；MAE 0.259 vs 0.245（更差）；corr 0.279 vs 0.283 | 仅允许影子记录；解禁需重测 |

> 解禁三条件（缺一不可）：多重检验校正后仍显著 + 走前样本外不劣化（含 MAE）+ 与美林 max|corr| < 0.7。

## 3. 口径冲突登记

| 项 | 版本 A（采用） | 版本 B | 处置 |
|---|---|---|---|
| 康波内中周期数量 | 6（1:3:6:18） | 9 次投资周期 | 冻结 A，B 记 `alternatives` |
| 第五次康波衰退期 | 2005–2019 | 2005–2016 | 并存 + `disputed=true` |
| 第五次康波萧条期 | 2019–2030 | 2016– | 同上 |
| 前四次康波分期依据 | 范·杜因《创新随时间的波动》 | 媒体转述 | 以原书为准 |
| 库存阶段判据 | CN 双同比增速 | US 库存销售比 | 分 method + proxy_domain |
| 康波四阶段长度 | 回升 10 / 繁荣 20 / 衰退 10 / 萧条 10（U1，tot-004） | 回升 20 年（S18 转述） | 并存，待原书；两版和值均在 45–60 年内，不影响长度区间 |
| 三次财富机会节点 | 1999 / 2009 / 2019（U1，tot-013） | 2008 / 2019 / 2030（S19，tot-003） | 两条均为单点预言，**均拒绝作规则**；仅登记不裁决 |
| 减半周期计算归属 | 40 `halving_theory.py`（减半锚点 PCHIP，形态 level） | 43 域 `cycle4y_t_rel`（近 1460 日价格区间位置） | 40 为减半唯一源；43 字段是价格位置代理（`proxy_domain=price_position_1460d`），**禁止混用** |
| 减半能否定方向 | 62 契约 `halving` 四项全禁（`direction_vote/phase_prior/modulator/macro_constraint`） | 无 | 11 的 4y 出口与弹性边界已删除（2026-12-19），不存在交易域内 4y 用法；40 产物 `direction` 恒 null |

## 4. 待研究（R1–R6，见 SPEC §七）

| 编号 | 任务 | 状态 |
|---|---|---|
| R1 | 四层文献基座（定义/证据/反例） | **完成**（v0.2，§1 各层已补文献基座 + 反例） |
| R2 | 周金涛《涛动周期论》《人生就是一场康波》蒸馏 | **v2 完成（L4）**：证据层 14 张卡迁入 63 域，`DISTILL-v2.md`；10 项待核 0 全解 / 6 部分 / 3 未解（美林改造、地产判定、局限声明），原书到手前证据上限锁 C |
| R3 | 口径冲突裁决定稿 | **定稿**：§3 共 7 条（新增四阶段长度、三次机会节点），待人工签署 |
| R4 | 资产映射证据强度分级 | **完成**：契约 `asset_mapping` 5 条，全部 `display_only`（新增 2 条黄金映射，card_ref 指向 63 卡） |
| R5 | 契约定稿 + schema 校验 | **定稿**：v0.2.0 过 schema 0 违规；`reviewed_by=zhangjiangtao`（2026-12-16 人工签署），AC6 闭环 |
| R6 | 移交 40：fail-open 回归 | **完成**（2026-12-18 补记）：40 [p1b_theory_cycle.py](../../40-周期神经网络系统/scripts/p1b_theory_cycle.py) 只读本契约（`theory_contract.v1.json`）；契约缺失 / schema 不符 / `reviewed_at` 超 180 天 → 全层降级、不输出相位、`exit 0` 不阻塞日更；40 侧 15 项测试含 fail-open 用例。原「阻塞」状态系 2026-12-17 复测时 40 尚无消费端 |
| R7 | 前端只读展示通道 | **完成**（2026-12-17）：`/dashboard/cycle-theory` + `GET /api/theory/contract`；只读、零重算、契约缺失 fail-open 灰显；资产映射一律 `display_only` |
| R8 | 周期曲线与两页重构 | **已落地**（调研+设计稿 2026-12-18，分期 P1–P5）：P1 单入口四 Tab = R11；P2 减半归入基钦分支 = R12；P3 宏观三周期 = R15；P4 相位投影 = R16；P5 契约 `halving` 条目 = R9。文档：[RESEARCH-周期曲线与页面重构-v0.1.md](./docs/RESEARCH-周期曲线与页面重构-v0.1.md) + [设计稿](./docs/assets/DESIGN-周期视图-v0.1.html) |
| R9 | 新增 `halving` 契约条目 | **完成**（2026-12-18，用户确认）：契约 v0.3.0，五条周期；`allowed=background_label+shadow_record_only`，四项 `forbidden` 全含；schema 同步（`cycles` 增加 halving 且 required）；AC1 校验通过 |
| R10 | 减半计算源确权 | **完成**（2026-12-18，用户确认）：11 域 `bcrm2/cycle4y_theory` + `/api/morph/cycle` 为唯一计算源；契约 v0.3.1 增 `canonical_source`、`consumer_rules.scope_note`；实证天数修正为 369/525/548（以 11 真实顶部日期为准）；40 P1b 只做宏观三周期 |
| R11 | 前端 P1 单入口合并 | **完成**（2026-12-18）：`/dashboard/cycle` 四 Tab（总览/曲线/证据/研究建议）；`CycleOverview`（5 联 chip + 契约相位带 + 当前游标 + 一致性/印证）、`CycleCurves`（P1 仅康波相位带 + 四层占位）、`CycleWorkspace`；`/dashboard/cycle-theory` → `?tab=evidence` 重定向；零计算、零推断、缺数据灰显 |
| R12 | 减半归入基钦分支 + P2 接 11 | **完成**（2026-12-18，用户确认）：契约 v0.4.0（`parent_cycle=kitchin` / `is_branch=true` / `branches:["halving"]`）；新增代理 `/api/cycle/halving`（env `YIJING_DATA_SERVER_URL`，5s 超时，fail-open，剔除 `price_hist`）；`CycleHalvingBranch` 渲染形态 level + 在线预测/METRICS；总览与曲线均改为基钦下的缩进分支；11 模块实测 `cycle4y_theory` = 972d / 66.58% / 恐慌 |
| R13 | 11 减半取窗修复 + 轨迹回填 | **完成**（2026-12-18，用户确认）：① 删除 `morph_cycle_predictor` 对 storage 已升序结果的二次反转，`hist` 取最新窗口；新增 T_A6 回归，8/8 通过；② 拉 OKX 300 根日线跑 `run_evolution_pipeline --sqlite-db` 回填 300 frame（写前备份 `backups/evolution-20261218-pre-backfill.db`），DB max 2026-12-17、`quick_check ok`；③ API 实测 731d/深度衰退 → **971d/66.51%/恐慌**（数据截止 2026-12-17，滞后 1 天）；冷启动校准因有效标签 28<200 跳过（维持未校准 regime_probs） |
| R14 | 11 每日轨迹回填定时 | **完成**（2026-12-18）：新增 [daily_backfill.sh](../../11-易经推理系统/scripts/memory_l4/bcrm2/scripts/daily_backfill.sh)（mkdir 锁防重入 + 滚动备份 `evolution-prev.db` + OKX 拉 300 根 + pipeline 幂等 upsert；日志 `11-易经推理系统/logs/evolution_daily.log`）与 `~/Library/LaunchAgents/com.dreambuddy.evolution_daily.plist`（每日 03:30，`plutil -lint` OK）；脚本手动实跑通过（300 frame，snap_t 2026-12-17）。**launchctl 被本机权限策略拒绝（sandbox 12013），需用户手动执行一次 `launchctl bootstrap` 完成注册** |
| R15 | P3 宏观三周期数据 + 引擎 + 前端曲线 | **完成**（2026-12-18，用户确认「18 域新增采集」方案）：① 18 `fred_collector.SERIES` 与 `scheduler.default_tasks` 新增 HOUST/BUSINV/ISRATIO（5+6 项测试通过）；② 云端用 `backfill_fred_series_to_dal.py --series HOUST BUSINV ISRATIO --apply` 幂等回填 19 DAL（写前 `.backup`，815/418/418 行）；③ 40 新增 [p1b_theory_cycle.py](../../40-周期神经网络系统/scripts/p1b_theory_cycle.py) + `config/theory_cycle_params.json` + 12 项测试（CF 带通、Bry-Boschan、频率自适应、端点低置信、契约 fail-open、原子写、direction 恒 null、投影只给时间窗）；④ 产物 `theory_cycle.json` 接入日更链（fail-open 不阻塞）；⑤ 前端 `/api/cycle/theory` + 曲线 Tab 三行实线（基钦双线 + 影子标注 + 嵌套一致性告警）；⑥ 契约升 v0.5.0 仅同步 data_requirements 采集状态。**遗留**：本地 19 DAL 全量镜像因磁盘余量不足（需 1.3×+10G，当时可用 8.9G）未同步，本地首版产物用云端只读导出的 4 序列临时库生成；本地日更 P1b 会降级到 `data_not_collected`，需扩容或等镜像同步后重跑 |
| R16 | P4 相位投影 + 43 字段消歧义 | **完成**（2026-12-18）：① P1b 产物每层新增 `projection`（`method=historical_mean_half_cycle` / kitchin `phase_duration_quarter`，`window=[start,end]`、`counts_weight=false`、`basis=history_only`，只给月份区间不给数值）；② 前端右端淡紫带 + 投影 chip，图例明示「不计权、非价格」；③ 43 `cycle4y_t_rel` 在 [macro_evidence_sources.json](../../43-战略承接推演层/config/macro_evidence_sources.json) 补 `proxy_domain=price_position_1460d` 与 note（不改字段名、不改计算） |
| R17 | 总览接入 P1b + FRED 序列日更 | **完成**（2026-12-18）：① 总览四卡与分层时间轴改读 `/api/cycle/theory`（相位 / 轮次 / 均长 / 投影窗 / 一致性校验 / 数据截止），新增 `useTheoryCycle` 共享 hook；② 新增 [fred_dal_refresh.sh](../../18-数据获取中心/scripts/fred_dal_refresh.sh)（mkdir 锁 + 幂等 upsert + CLI 自动 .backup），云端 crontab 每日 23:20 刷新 HOUST/BUSINV/ISRATIO/GPDI → 19 DAL（40 日更 00:02 之前完成）；实跑 1970 行、before/after 一致（幂等），P1b 重跑仍 `degraded=false` |
| R18 | 端点缺陷修复（方案 1–3） | **完成**（2026-12-18，用户确认「先修端点缺陷，按方案1-3执行」）：① **端点保护首尾对称**——首尾各 `guard_obs = min_phase_obs/2` 个观测不参与极值识别（原实现只保护末端，且首点「恰好是窗口最大」同样会造峰：库兹涅茨 1959-01 峰即此类伪信号）；② **端点相位降级**——`obs_since < confirm_obs`（`max(endpoint_low_conf_periods, guard_obs+1)`）时相位改写 `undetermined_endpoint`，并保留 `last_confirmed_phase` / `last_confirmed_turning_point`；③ **最短相位修正**——`min_phase_obs = 周期中值 × 0.25`（原为 `band[0] × 0.5 / 2`，朱格拉 7–11y 只折算成 1.75y，过松）；另加 `min_half_obs = band[0] × 0.4` 半周期硬校验（峰谷距短于半周期且振幅未扩大 → 判为同一相位内噪声）；`months_since_turn` 改真实日历月差（原为观测数，季频下错标）。**修复前后实测（HOUST/GPDI）**：库兹涅茨 扩张/4 轮/15.75y → **收缩/3 轮/16.08y**；朱格拉 扩张/10 轮/7.99y → **收缩/8 轮/8.38y**（原末端伪谷 `2026-11`/`2026-12` 已消失）；测试 12 → 15 项全通过；`direction` 仍恒 null，未改任何门禁阈值与红线 |
| R19 | P5 曲线重点节点交互 + 丢节点修复 | **完成**（2026-12-18，用户选「卡内详情条」+ 全量节点）：① 三周期卡新增节点层——算法转折点（峰/谷）、结构性断点（`structural_break`，原未上图）、投影时间窗、端点低置信区、数据截止点，均原生 `button` 可点可键盘操作；② 康波相位块可点（时长/判定口径/契约版本/争议标记/证据等级）；③ 减半分支：历史-预测分界与数据截止可点，`cycle4y.milestones` 以卡内 chip 呈现（4y 形态轴与历史价格轴不同源，不硬贴曲线）；④ 点击在卡内展开详情条，只复述产物字段，×/Esc 关闭；⑤ **修复静默丢节点**——库兹涅茨/朱格拉序列为降采样月份（间隔 1–3 月），原按月份字符串精确匹配丢掉 `2002-12`/`2012-02`，改 `year*12+month` 最近点对齐（容差 ±3 月），线上库兹涅茨节点 4→6；⑥ `/api/cycle/theory` 白名单补 `last_confirmed_phase`/`last_confirmed_turning_point`/`phase_months`/`confirmed`/`endpoint_low_conf_periods`；⑦ 新增 [cycle-nodes.test.tsx](../../3.1-FRONTEND/src/components/features/cycle/cycle-nodes.test.tsx) 5 例（对齐回归/点击详情/投影窗与断点/里程碑 chip/11 域 fail-open）。交互惯例对齐 FRED/NBER（区域带+参考日期表、事后定年标注）、TradingView（事件竖线+点开详情）、AnyChart/ApexCharts（click 非 hover-only、键盘可达）；无方向量、无价格目标 |
| R20 | 减半宏观迁出 11 域 | **完成**（2026-12-19，用户确认 P4「彻底删除」）：① 40 新增 [halving_theory.py](../../40-周期神经网络系统/scripts/halving_theory.py) + [halving_params.json](../../40-周期神经网络系统/config/halving_params.json)（PCHIP + 16 锚点 + 11 里程碑，参数外置），P1b 产物 `theory_cycle.json.halving` 升级为完整块（`computed_by_40=true`/`counts_weight=false`/`direction=null`/series/milestones/t_rel_current）；② 契约升 v0.6.0，`canonical_source` 改源 40，`methods` 增 `halving_aligned_pchip_theory`；③ 前端 `/api/cycle/halving` 改读 40 产物并拆卡（不再混画 11 FFT 预测/MAE）；④ 11 删除 `cycle4y_theory`、轨道三弹性边界、锚点大调整、`/api/morph/cycle_bounds` 与 11 个边界测试文件（predictor 1719→707 行），`morph_anchor_state` 表不再创建；⑤ 文档同步 11 TECHNICAL_DESIGN、62 SPEC/registry；23/43 零改动 |
| R21 | 减半实际/偏差/有界校准 | **完成**（2026-12-19，Fed 预期管理口径）：40 `market_alignment` 只读 19 DAL `BTC/USDT close_1d`，按减半后窗口 min-max 对齐输出理论/实际/偏差，校准用有界部分调整（δ±120d、β±0.15、改善≥10%、重叠≥120d、触界 `at_bound`）；契约 v0.7.0 增 `actual_deviation_calibration`；前端新增对齐图与校准条；实际曲线为历史收盘归一化，不含价格目标/方向票，理论曲线不变 |
| R22 | 三线视图（理论/实际/校正）定稿 | **完成**（2026-12-19，三轮评审通过）：[SPEC-62-理论实际校正三线-v0.4.md](./SPEC-62-理论实际校正三线-v0.4.md)（v0.4.3）。冻结台账 K=3、滚动 origin 评估、覆盖率/Clark-West 门禁、三态禁 forecast；v0.4.3 补"p1b 改造归属"与 AC24（三线位于 `curves` 内） |
| R23 | 太阳黑子周期板块 | **已落地**（2026-12-20，v0.5，[REVIEW-SOLAR-v0.4](./docs/REVIEW-SOLAR-v0.4.md) P0×4/P1×7/P2×5 已闭环）：[SPEC-62-太阳黑子周期板块-v0.1.md](./SPEC-62-太阳黑子周期板块-v0.1.md)。独立产物 `solar_cycle.json`（顶层键 `solar`）+ `p1c_solar.py` + `/api/cycle/solar`；前端**双子页**（真实数据 / 天体周期对比）；对比为**四组映射** M1 康波×太阳活动长周期 / M2 库兹涅茨×Hale / M3 朱格拉×Schwabe / M4 库存×ENSO，判定用 `n_eff`（AR1）+ `independent_cycles ≥ 8` 双门槛，`results[].period_option` 承载 M1 双口径；预注册 + BH-FDR（族固定 16）；`candidate` 亦不计权 |
| R24 | 周期资产配置参考表（SAA + 有界 TAA） | **已落地**（2026-12-20，v0.1.2；R1/R2 引擎 + API + 前端 Tab）：[SPEC-62-周期资产配置表-v0.1.md](./SPEC-62-周期资产配置表-v0.1.md)。8 类 SAA（CASH 17 / CRYPTO 12 / GOLD 12 / US_EQ 20 / US_SEC 21 / CN_EQ 9 / BOND 5 TLT / COMM 4 PDBC）；λ 美林 0.47 / 朱格拉 0.29 / 基钦 0.24，**康波 λ=0 不计权**（[AUDIT](./docs/AUDIT-62-三线-黑子-配置-对齐评估-v0.1.md) D1）；独立产物 `allocation_plan.json`；带宽 5pp/3pp；不接 11 域 |
| R25 | 四周期嵌套融合（内部三线 × 外部关联） | **N2 已落地**（2026-12-20）：SPEC v0.7 三轮通过（43 条闭环）→ N1 输出 `nesting_view`（15 项测试）→ N2 API 白名单（[cycle-nesting.ts](../../3.1-FRONTEND/src/lib/cycle-nesting.ts)）+「四周期嵌套理论」双子页（[PLAN-62-N2](./PLAN-62-N2-四周期嵌套前端-v0.1.md)，Jest 16 项全绿）。三图：[arch](./docs/DESIGN-62-N2-arch.md) / [data](./docs/DESIGN-62-N2-data.md) / [frontend](./docs/DESIGN-62-cycle-tabs-frontend.html)。遗留：仓库产物待重跑 p1b 以脱降级 |
| R26 | 周期工作台六 Tab 收口（N3 资产配额 / N4 太阳黑子 / N5 验证区） | **完成**（2026-12-20）：N3 `asset_alloc.py`（SAA + 有界 TAA，康波 λ=0，cap 5pp / rel 50% / 3 次迭代）→ `allocation_plan.json` + `/api/cycle/allocation` + [cycle-allocation.ts](../../3.1-FRONTEND/src/lib/cycle-allocation.ts) + `CycleAllocation.tsx`；N4 `solar_cycle.py`（独立产物 `solar_cycle.json`，许可四字段、13 月平滑、周次峰谷、SC25 预测对照、预注册 BH-FDR 四组映射）→ `/api/cycle/solar` + [cycle-solar.ts](../../3.1-FRONTEND/src/lib/cycle-solar.ts) + `CycleSolar.tsx` 双子页；N5 嵌套子页验证区 V1/V2 保持「未接入」占位（技术图表路由未接、新闻 API 需本地令牌），不计权、不写产物。测试：40 pytest 新增 27 项、前端 Jest 新增 10 项、`tsc --noEmit` 通过 |

## 5. 与 40 域文档的关系

- `40/docs/RESEARCH-周期理论应用-v0.1.md` 是**工程视角快照**（含数据实测、引擎设计、前端设计），不是口径 SSoT。
- 二者冲突时以本 registry + 契约为准；40 侧相关段落应在 R6 时改为引用本域契约版本号。
- 该文 §8 原计划「在既有 `/dashboard/cycle` 内加理论周期页签」，实际按用户决策落为**独立一级入口** `/dashboard/cycle-theory`（62 契约只读展示，不做相位计算），以本 registry 与前端实现为准。
- 2026-12-18 新增 [RESEARCH-周期曲线与页面重构-v0.1.md](./docs/RESEARCH-周期曲线与页面重构-v0.1.md) 与 [设计稿](./docs/assets/DESIGN-周期视图-v0.1.html)：提议把 `/dashboard/cycle` 与 `/dashboard/cycle-theory` 合并为单一入口四 Tab，并新增 40 `P1b` 产物 `theory_cycle.json`（含减半周期）。**该提议待评审，通过前 R7 现状不变。**

### 5.1 三份子 SPEC 的统一约定（2026-12-20，[AUDIT](./docs/AUDIT-62-三线-黑子-配置-对齐评估-v0.1.md)）

| 项 | 约定 |
|---|---|
| **Tab 统一清单** | `/dashboard/cycle` 固定 **6 个**：`overview / curves / allocation / solar / evidence / research`。**三线属 `curves` 内，不单独占 Tab**；新增 Tab 必须先改本表 |
| **产物挂载三规则** | ① 与周期同源、同日更 → 嵌 `cycles.<layer>` 或 `theory_cycle.json` 顶层键；② 节拍不同（月/季） → **独立文件 + 独立 route**（`solar_cycle.json`、`allocation_plan.json`）；③ 需 schema 隔离 → 顶层新键 + 自带 `schema` 字段 |
| **p1b 改造归属** | `p1b_theory_cycle.py` **只由三线 SPEC 改造**；黑子走 `p1c_solar.py`，配置走 `asset_alloc.py` |
| **证据术语** | `literature_evidence`（A/B/C，文献）｜`prior_level`（P1/P2/P3，本仓先验）｜`data_quality`（high/medium/low，运行态）。**注意**：本 registry 旧文中的 `D` 与认知体系 `D=已证伪` 同形不同义，新文一律改用 `P1` 表示"待核实/自拟先验" |

## 6. 参考文献

| ID | 来源 | 级别 | 用途 |
|---|---|---|---|
| S1 | [Long Waves, Technological Innovation, and Relative Decline (International Organization)](https://www.cambridge.org/core/journals/international-organization/article/abs/long-waves-technological-innovation-and-relative-decline/AE18617B10E2627664B4C6874E8BE402) | A | 15 项实证 10 支持/5 反对；Solomou 拒绝康波分期 |
| S2 | [The Regularity of Business Cycles (NBER)](https://www.nber.org/chapters/c10379.pdf) | A | 第 4 次康波分期可疑；1970s–80s 低迷程度不匹配 |
| S3 | [A Hard-Science Approach to Kondratieff's Cycle (arXiv 2410.05285)](https://arxiv.org/pdf/2410.05285v2) | C（预印本） | 能源消费 56 年周期，仅作旁证、不采信 |
| S4 | [周金涛访谈（新浪 2016）](http://finance.sina.cn/2016-03-23/detail-ifxqnnkr9885746.d.html) | C | 1:3:6:18 嵌套比例 |
| S5 | [世间再无周金涛（36氪/虎嗅 2025）](https://www.36kr.com/p/3579473486068864) | C | 3 地产/9 投资/18 库存；2016 预判与"四年之约" |
| S6 | [周金涛康波周期理论精要（京华世家）](https://www.jinghuawealth.com/news/info/1254.html) | C | 1982–1991 / 1991–2004 / 2005–2019 / 2019–2030 |
| S7 | [四大经济周期阶段（东方财富研报 PDF）](https://pdf.dfcfw.com/pdf/H3_AP202007081390299373_1.pdf) | B/C | 前四次依范·杜因；第五次 1991–2005 / 2005–2016 / 2016– |
| S8 | [库存周期是把握今年行情的胜负手（东方财富研报）](https://pdf.dfcfw.com/pdf/H3_AP202302211583450155_1.pdf) | B | 产成品存货同比 × 营业收入同比 |
| S9 | [库存周期与普林格时钟（新浪财经研报）](https://stock.finance.sina.com.cn/stock/go.php/vReport_Show/kind/lastest/rptid/741779603834/index.phtml) | B | 四阶段判定规则 |
| S10 | [基钦周期：经济内涵与金融影响（金融时报）](https://www.financialnews.com.cn/ll/sx/202309/t20230911_278688.html) | B | 基钦周期与四阶段 |
| S11 | [Business Cycle Dating Methods 实时表现（St. Louis Fed WP 2005-021）](http://research.stlouisfed.org/wp/2005/2005-021.pdf) | A | Bry-Boschan / Harding-Pagan |
| S12 | [Estimating Turning Points Using Large Data Sets (NBER w16532)](https://www.nber.org/system/files/working_papers/w16532/w16532.pdf) | A | 大数据集转折点估计 |
| S13 | [OECD CLI FAQ](https://read.oecd-ilibrary.org/en/data/insights/data-explainers/2024/04/composite-leading-indicators-frequently-asked-questions.html) | A | CLI 只给转折点定性信息 |
| S14 | [Cycle Extraction: PAT vs HP vs CF（OECD）](https://web-archive-storage.oecd.org/aemint-web-archive-prod/web-archive/81/81a4c9971fc8d8c1b449f6e4f3785b39787856519c3db14df75dabfb9fb40a0a.pdf) | A | 滤波方法与修正特征 |
| S15 | [论长波（中国人民大学）](http://crpe.ruc.edu.cn/EN/article/downloadArticleFile.do?attachType=PDF&id=676) | A/B | 四周期长度定义 |
| S16 | [了解四大经济周期（中国经济周刊）](http://paper.people.com.cn/zgjjzk/pc/content/202502/17/content_30061564.html) | B | 朱格拉≈10 年、设备投资驱动 |
| S17 | [中国投资者网·经济周期](https://www.investor.org.cn/xxzx/tjzl/tjnrgmjytx/bk/kj/202302/P020230316545374245330.pdf) | B | 库兹涅茨 15–25 年、建筑周期 |
| S18 | [「周期天王」20 大预言（新浪财经）](https://finance.sina.com.cn/roll/2017-05-09/doc-ifyexxhw2934791.shtml) | C | 康波四阶段定义（衰退 10 年/萧条 10 年/回升 20 年） |
| S19 | [人生就是一场康波（新浪财经 2019）](https://finance.sina.com.cn/wm/2019-07-11/doc-ihytcitm1363640.shtml) | C | 三次人生机会 2008/2019/2030 |
| S20 | [康波周期之辩（网易）](https://www.163.com/dy/article/L7CVQS1I05568W0A.html) | C | 萧条未尽 vs 回升已启 |
| S21 | [什么是周期分析法（国家统计局）](https://www.stats.gov.cn/zs/tjws/tjfx/202301/t20230101_1903967.html) | A | 先行/同步/滞后指标法 |
| S22 | [Bitcoin Runs on a Clock (arXiv 2607.26188)](https://arxiv.org/pdf/2607.26188v2) | C | 减半时钟 525/546/534 天；振幅衰减 |
| S23 | [29/docs/RESEARCH-周期regime与三底leadlag-v0.1.md](../29-事件驱动策略系统/docs/RESEARCH-周期regime与三底leadlag-v0.1.md) | C（实测） | 云端 FRED 深度（部分数字与 2026-12-16 实测不符，以实测为准） |
| S24 | [42/docs/INTEGRATION-50-v0.1.md](../42-神经网络交易协调层/docs/INTEGRATION-50-v0.1.md) | 契约 | `40-cycle` 已不作方向票来源 |
| S25 | [3.1-FRONTEND/src/app/dashboard/cycle/page.tsx](../3.1-FRONTEND/src/app/dashboard/cycle/page.tsx) | 本仓实现 | 前端周期研究页现状 |
| S26 | [Morningstar: What is Bitcoin's scarcity worth（S2F 样本外失效）](https://www.morningstar.com.au/insights/personal-finance/236029/what-is-bitcoins-scarcity-worth) | C | 固定阈值/目标价不可外推 |
| S27 | [腾讯新闻：比特币的老指标，还剩几个能用](http://news.qq.com/rain/a/20261123A0CUKK00) | C | 对齐减半日叠加；顶部时间重合、涨幅逐轮收窄 |
| S28 | [11-易经推理系统 bcrm2/morph_cycle_predictor.py](../11-易经推理系统/scripts/memory_l4/bcrm2/morph_cycle_predictor.py) | 本仓实现 | 减半周期唯一计算源：`cycle4y_theory` / `/api/morph/cycle` / `/api/morph/metrics` |
| S29 | [CXO Advisory: Calendar Effects Research Guide — Sunspot Cycle and Stock Market Returns](https://www.cxoadvisory.com/guides/calendar-effects/) | B（机构描述性） | 黑子 vs S&P500：1871–2018 月度 r=−0.02（R²=0.00）、年度 r=−0.07（R²=0.01）；支撑"禁止叠加" |
| S30 | [Stock returns and investors' mood: Good day sunshine or spurious correlation?](https://isiarticles.com/bundles/Article/pre/pdf/94468.pdf) | A（期刊） | 大样本下太阳黑子"统计显著但经济影响可忽略"，属 Type I 误差 |
| S31 | [Investigation of the Sunspots and GDP Nexus: The Case of Balkan Countries](http://www.ekof.bg.ac.rs/wp-content/uploads/2015/12/237-03.pdf) | C（小样本、未校正） | 对立证据：11 国 8 国显著负相关、高纬更强；**不构成因果** |
| S32 | [IMF WP/00/203: El Niño and World Primary Commodity Prices — Warm Water or Hot Air?](https://www.elibrary.imf.org/downloadpdf/view/journals/001/2000/203/article-A001-en.pdf) | A/B（IMF） | ENSO 1σ → 商品实际价格 +3.5~4pp（2 季后）；解释约 20% 商品价格波动；**只能当状态变量/短领先指标** |
| S33 | [IMF WP/15/78: Fair Weather or Foul? The Macroeconomic Effects of El Niño](https://www.elibrary.imf.org/doc/IMF001/22476-9781475535495/22476-9781475535495/Other_formats/Source_PDF/22476-9781484345504.pdf) | A/B（IMF） | 国别异质：澳/智/印尼/印度/日/新西兰/南非产出降，美/欧增长增强，普遍短期通胀 |
| S34 | [Solomou, Phases of Economic Growth 1850–1973 — Conclusions](https://www.cambridge.org/core/books/abs/phases-of-economic-growth-1850-1973/conclusions/E31845FD217E1401DD45B2FE1D7D2CE6) | A（专著） | 明确"拒绝 1850 后的康波分期"，支撑康波 λ=0 |
| S35 | [《涛动周期论》对投资的启示（上海证券报，2019-12-02）](https://paper.cnstock.com/html/2019-12/02/content_1253798.htm) | C | 熊彼特三周期口径：1 康波 ≈ **6** 朱格拉 + 18 基钦（与周金涛 9 次投资周期不同源） |
| S36 | [世间再无周金涛（36氪）](https://36kr.com/p/3579473486068864) | C | 周金涛四周期口径：3 地产 / **9** 投资 / 18 库存；反证"技术革命提前 8 年爆发" |
| S37 | [周金涛"康波理论及宏观对冲框架"学术报告（南开，2015）](https://nkiie.nankai.edu.cn/2015/0415/c11876a127309/page.htm) | C | 康波四阶段定义与五轮技术特征 |
| S38 | [Perez, Technological Revolutions and the Role of Government](https://carlotaperez.org/wp-content/downloads/media/articles-and-blogs/Perez-Kondratieff-medalpaper.pdf) | A | 技术革命 Installation / Turning Point / Deployment 机制（"量变质变"外部支撑） |
| S39 | [Deep Transitions（Perez 五阶段转述）](https://www.tipconsortium.net/wp-content/uploads/2018/03/Deep_transition_2016.pdf) | A | Irruption / Frenzy / Turning Point / Synergy / Maturity 命名 |
| S40 | [康波2019：一个段子引发的讨论（腾讯新闻，2019）](https://view.inews.qq.com/a/20191210A0MHJR00) | C | 正面评价：2019-01 沪指 2440 点为阶段大底 |
| U1 | [「周期天王」周金涛专访（每经/新浪转载 2016-03-23）](http://finance.sina.cn/2016-03-23/detail-ifxqnnkr9885746.d.html) | C（公开媒体） | 四阶段长度 10/20/10/10；1:3:6:18 原话；大周期制约次级；三次机会 1999/2009/2019 |
| U2 | [康波中的价格波动（中信建投研报 PDF 2015-09-16）](https://xqdoc.imedao.com/15fa624a63c4d53fd0fddfec.pdf) | C（券商研报） | 康波=价格波动；商品双头；2016–2018 转换点；第三库存周期波段 |
| U3 | [康波体系下的黄金价格（中信建投策略深度 PDF 2016-08-16）](http://pdf.dfcfw.com/pdf/H3_AP201608170017131284_1.pdf) | C（券商研报） | 黄金三层逻辑；五轮康波分期表（第五波为周金涛划分） |
