# REVIEW — SPEC《信息汇聚 → 检索 → 模型推理 → 标注工程 统一闭环》v0.1

> **评审日期**：2026-12-24
> **评审对象**：[SPEC-20261224-信息汇聚检索推理标注统一闭环-v0.1](./SPEC-20261224-信息汇聚检索推理标注统一闭环-v0.1.md)
> **评审输入**：SPEC + 三图（[arch](./DESIGN-20261224-knowledge-loop-arch.md) / [data](./DESIGN-20261224-knowledge-loop-data.md) / [frontend](./DESIGN-20261224-knowledge-loop-frontend.html)）
> **评审依据**：GOVERNANCE_CHARTER「先调查后发言」、CLAUDE.md 设计门禁（SPEC 三图）、B-001（禁跨域 import）/ B-003（禁 `sys.path.insert`）、64 `label_schema.v1.json`、65 `annotation_task.v1.json`
> **评审方式**：逐节对照源码与 DB 实读（非文本自洽性检查）；凡 SPEC 引用的数字均回溯到文件或 SQL

---

## 0. 结论

**不通过 —— 需修订后复审。** P0 6 条 / P1 7 条 / P2 4 条；三张图各至少 1 条 P0。

不通过的三条硬理由：

1. **新增了 3 个 API 路由却没有归属域与实现方**（`/api/frame`、`/api/retrieval`、`/api/decision`）。跨域新增路由属设计门禁强制项，未定 owner 就进 Plan 必然越界。
2. **标注抽样口径缺失**。闭环最后一跳是"标注回喂 R1/R2/R3"，但 SPEC 没说"标谁"。若随机抽样，产出的 `direction` 与 R2 真实作用域（R1 门控命中子集，约 27% 覆盖）错配，标注做得再多也训不动 R2。
3. **数据图的 producer 关系画错**：图上把 `pool_analysis.v2` 画成由 23 域面板驱动，而 `visual_pool.py` 实际读 DAL `mm_metrics`。图与 SPEC §1.7 自相矛盾。

> 已在评审前自查并修正一处 P0：SPEC §3.4 初稿新造 `label_task.v1`，与 65 域既有 `annotation_task.v1.json` 重复，已改为"扩展 `item.context`"。复审需确认改动到位。

---

## 1. 已核实事实（评审的证据基线）

| # | 事实 | 证据 |
|---|---|---|
| F1 | 18 域 82 个采集器（chain 28 / macro 15 / news 11 / tradefin 12 / finance 6 / bdsm 6 / prediction 2 / coin 2） | `ls 18-数据获取中心/data_center/collectors/*/` |
| F2 | DAL `mm_metrics` 3,549,320 行；`pm_*` 11 表，`pm_markets` 59 / `pm_outcome_quotes` 273,598 | sqlite count |
| F3 | `factor_panel_v1.db` 仅 1 表 `mm_metrics`，1,906,055 行 / 53,085 键；时间戳跨度 1913-01-01 → **2027-11-16**（含未来行） | sqlite min/max |
| F4 | 23 域 35 因子：17 available / 18 unavailable；可用门槛 `n_calendar_days ≥ 250` | `SPEC-20261211-八维数据层夯实` §Background |
| F5 | 40 域 11 类 / 100 成员 / 6 G1 锚 / `validation_universe` 14 | `config/asset_universe.json` `member_counts` |
| F6 | `visual_pool.py` 契约 `pool_analysis.v2`，`intra_class` 项含 `corr / beta / best_lag / t_arrive`，并有 `_cluster_from_distance(dist, max_k, exploratory)` 产簇；文件头写"覆盖唯一来源 = DAL `mm_metrics`" | `3.1-FRONTEND/scripts/visual_pool.py:13,377-437,548` |
| F7 | 前端 `/dashboard/visual` 四主 Tab（research/technical/eight-dim/pool），后端 `/api/visual/{overview,cards,eight-dim,pool,research,signal-feedback,capabilities}` | `VisualHub.tsx:18-43`、`ls src/app/api/visual` |
| F8 | 65 域 `annotation_task.v1.json` 必填 `task_id/schema_id/schema_version/item/assignments/blind/status/created_at`，`item` = `{item_id, source, text, context}` | 实读契约 |
| F9 | 29 域 `analog_forecast` 6 维权重（`corr_cluster` 0.15）、k=12、`n<20` 降级；`cycle_regime` 四象限 | `event_driven/analog_forecast.py:37-48` |
| F10 | 29 事件样本 22,087 行 / 3,506 事件，**仅 title**；正文 join 覆盖 26.2% | 前序实测 |

---

## 2. P0（阻塞，不改不能进 Plan）

### P0-1 新增 3 个 API 无归属域、无实现方
SPEC §10 P0-1~P0-4 产出了 `asset_frame.v1` / `retrieval_packet.v1` / `decision_packet.v1`，数据图 P6 又画了 `GET /api/frame|/api/retrieval|/api/decision`。但全文未回答：**这三个路由写在哪个域？** 3.1 前端（Next.js route，读 29 的 Python 产物）还是 29 域（Flask/FastAPI）？

- 若是 3.1 route → 需定义"29 产物如何到达前端"（文件？HTTP？），否则前端会自己在 route 里再 pivot 一次，形成第二份 `AssetFrame` 实现。
- 若在 29 域 → 跨域新增路由需走 49 交易框架协议或 54 L1 的既有入口，不能自开。

**要求**：明确三者归属、调用协议（文件路径 / HTTP）、失败码。这是 §3.5 之外必须补的一张"实现归属表"。

### P0-2 `frame_id = f"{symbol}@{as_of}"` 的 `as_of` 未归一化
事件时间精确到秒。按现定义，3,506 事件 × 平均 1.6 桶 ≈ **5,600 个不同 `as_of`**，每个都要 pivot 一次 190 万行面板，且同一日内同一标的会被重复构建几十次，`frame_id` 完全不同 → 无法复用、无法缓存、`AssetFrame` 无法被两条事件共享。

**要求**：定义 `as_of` 归一化粒度（建议按交易日 EOD，或按小时桶），并在 `frame_id` 里体现归一化后的口径（如 `BTC@2026-12-01T00:00Z` + `raw_as_of` 另存）。

### P0-3 标注抽样口径缺失（闭环断裂点）
SPEC §3.4 规定了"一条样本产 `direction`/`magnitude`/`semantic_role` 三标签"，但全文没有规定**从哪个池子里抽 1,500 条**。已知约束：R2 只在 R1 门控命中（`p_mag ≥ τ_hi`，约 27% 覆盖）时工作。

- 若从全量随机抽 → 73% 的标注样本落在 R2 永不作用的区间，`direction` 标签浪费。
- 若只从命中子集抽 → 与 §3.4「一次多标」冲突不大，但会让 `magnitude` 标签分布偏移。

**要求**：写明分层抽样比例（建议：命中子集 ≥ 60%、全量其余 40%），并说明两类样本分别喂给哪个环，与 AC-5 对齐。

### P0-4 AC-1 与 §3.1 自相矛盾（键集合口径）
§3.1 的 `dims` 示例只列了 **17 个可用键**；AC-1 却要求"`dims` 键名与 23 域注册名 **100% 对齐（0 差异）**"，而注册表有 **35 个键**（含 18 个不可用）。

**要求**：二选一并写死——(a) `dims` 必含全部 35 键，不可用键显式 `null + mask=0 + reason=no_source`；(b) `dims` 只含 `mask=1` 的键，AC-1 改为"键集合 ⊆ 注册表且无自造键"。当前写法两种都不是。

### P0-5 正文覆盖 26.2% 与"增加正文"目标冲突，未定偏差处理
§7 把"正文缺失"列为 P0，方案是按时间 join 快讯库，覆盖率 **26.2%**。这意味着 73.8% 的标注卡片 `body=unknown`。

- 若照常标注 → 有正文的 26.2% 与无正文的 73.8% 被混在同一金标集，`direction` 标签质量系统性不同，训练时等于引入"是否有正文"这个隐变量。
- 若只标有正文的 → 引入选择偏差（有正文的事件时间分布更集中在 2025-11 之后）。

**要求**：明确规定 `body_coverage` 作为分层变量进入标注与评估（分层报告而非混合），或限定 P0 标注窗口为"有正文覆盖的时段"。二者必须选一。

### P0-6 数据图 producer 关系错误 + 簇字段名未核实
- 〔图错〕数据图 `MT -.->|类内相关 覆盖状态机| K5`：把 `pool_analysis.v2` 画成由 23 域 `factor_panel_v1.db` 驱动。实读 `visual_pool.py` 文件头：**覆盖唯一来源 = DAL `mm_metrics`**，不是 23 面板（F6）。同时 SPEC §1.7 也写"DAL `mm_metrics`"——**图与 SPEC 互相矛盾**。
- 〔契约先行〕SPEC §4.2 声称"读 `intra_class` 的**簇归属**"。实读只有 `_cluster_from_distance(dist, max_k, exploratory) -> records`，**输出字段名未确认**（是 `cluster`/`cluster_id`/`records`？`max_k` 取值？`exploratory` 何时为真？）。SPEC 把它当既成字段直接用，属未核实假设。

**要求**：改图（K5 ← `ST1 mm_metrics`）；并在 §4.2 用"待核实：字段名 `<X>`，P0-1 落地前先读一次真实 payload"标注，或直接贴一次真实输出片段。

---

## 3. P1（应改，不改会在 Plan 阶段返工）

| 编号 | 问题 | 影响 |
|---|---|---|
| P1-1 | §4.3 数据量预算按"14 标的 × 35 因子"算，但 C3/C6/C7 里 `active_addresses/tx_count/hashrate/mvrv/nupl/puell/btc_dominance/stablecoin_total` 是 **crypto 专属**，对 XAU/CL/US500/TLT 无源 | 预算虚高且掩盖"跨桶无源"问题；真实行数会更低但 null 比例更高，需按桶给"适用因子白名单" |
| P1-2 | `cycle.c6_cycle_z` 定义为"C6 三因子合成 z"，但 MVRV（倍数）、NUPL（无量纲）、Puell（倍数）量纲不同，**合成方法未定义**（z-score 后等权？分位平均？） | 算法未定即无法验收，也无法与 23 域既有口径对齐 |
| P1-3 | §6.1 说"按 `pm_liquidity` 设门槛"，**没有阈值** | 59 个市场里多少能进 analog 完全不可复算 |
| P1-4 | `RetrievalPacket.text_evidence` 只列 `title`，未说是否检索正文（26.2% 覆盖的那部分） | 与 §7「增加正文」方向脱节，用户此前明确要试"正文增益" |
| P1-5 | §4.2 用"相关 ≥ 0.85 标 `same_cluster`"，但同节又说"读 `intra_class` 的簇归属"——**两套判据并存**（数值阈值 vs 层次聚类簇），且 §12 问题 4 自己也承认未定 | 实现时必然二选一，Spec 现在自相矛盾 |
| P1-6 | `AssetFrame` 实现归属未定：§5.1 说"29 域只读 builder"，但前端 `/api/visual/eight-dim` 已有八维投影 | 极易出现两份 pivot（29 一份、3.1 route 一份），违反"不建第二套 SSoT" |
| P1-7 | 架构图缺 `matrix`（事件-资产矩阵）节点，但 §3.3 `DecisionPacket.matrix_consensus` 与"direction 可来自矩阵"的硬规定都在 | 图上无法看出方向第二来源，评审无法判断 R2/矩阵的优先级 |
| P1-8 | 术语不一致：图用 `event_case_store`，SPEC §1.5 与代码实为 `event_case_library.py` | 实施时找错文件 |

---

## 4. 三图逐图评审

### 4.1 架构链路图 `DESIGN-20261224-knowledge-loop-arch.md`

| 级别 | 问题 |
|---|---|
| **P0** | 无归属域的 3 个 API 未出现在图上（图只画到"29 产物键"），但数据图又画了它们 → 两图对同一能力口径不同 |
| **P1** | 缺 `matrix` 节点（P1-7）；缺 `R2` 的"仅门控命中才调"这一条件边（图上 `R2 --> DP` 无条件，掩盖了 27% 作用域） |
| **P1** | `event_case_store` 命名与代码不符（P1-8） |
| **P2** | 未标 `P2` 物化宽表的分支（SPEC §10 有，图上无） |

**做得好的地方**：写入口唯一（18→19）在图上清晰；"本次不改"清单与 SPEC 一致；`pool_analysis.v2` 复用被显式画成虚线并标"本次只用不改"。

### 4.2 数据消费图 `DESIGN-20261224-knowledge-loop-data.md`

| 级别 | 问题 |
|---|---|
| **P0** | `MT -.-> K5` 关系错误，应为 `ST1(mm_metrics) -.-> K5`（P0-6） |
| **P1** | P6 新增的 3 个 API 画成"已有形态"，但 SPEC 未定义其归属（P0-1），图先行于契约 |
| **P1** | 字段表里 `layer/same_cluster` 写"来源 3.1 `pool_analysis.v2`"，但未标"字段名待核实" |
| **P2** | 缺 `pm_implied_bps` 与 `ret_20d` 的单位换算示例，实施时仍需口头确认 |

**做得好的地方**：三态缺失语义（有值 / 无源 / 当日缺）与字段单位表是这份 SPEC 最实用的部分，可直接转成 builder 的断言。

### 4.3 前端设计图 `DESIGN-20261224-knowledge-loop-frontend.html`

| 级别 | 问题 |
|---|---|
| **P0** | M3.1 表头用中文「下跌相关 / 最佳滞后」，但 `pool_analysis.v2` 实际字段是 `corr/beta/best_lag`，**没有确认过"下跌相关"的字段名**（文件头提到"下跌相关"但未给键名）→ 图把未定字段画成已定 |
| **P1** | M3.1 表里出现「簇 C1/C3」编号，SPEC 未定义簇命名规则，前端无法渲染 |
| **P1** | M2.1 抽屉里展示 `pm_implied_bps`，但 SPEC 未规定八维抽屉是否允许展示 pm 块（§3.4 只规定了标注卡要盲） → 边界不清 |
| **P2** | 未画「数据与图表」顶部 Tab 的"本次新增"图例到实际 Tab 的对应（只在 M0 表格里写了） |

**做得好的地方**：明确"不新开页面"，把新增压缩成三个挂载点（M2.1/M3.1/M4.1），这是本轮最重要的克制；空态/降级态四宫格与免责块齐全；示例值全部标注「示例」。

---

## 5. 图 ↔ SPEC 不一致清单（单列，必须闭环）

| # | 图 | 图上的说法 | SPEC / 代码的说法 | 判定 |
|---|---|---|---|---|
| I-1 | 数据图 | `MT(factor_panel) → K5(pool_analysis)` | `visual_pool.py` 覆盖来源 = **DAL `mm_metrics`**；SPEC §1.7 同 | **图错，改图** |
| I-2 | 架构图 + 数据图 | `event_case_store` | 代码实为 `event_case_library.py`；SPEC §1.5 用后者 | 图术语错 |
| I-3 | 数据图 | `/api/frame`、`/api/retrieval`、`/api/decision` 已存在形态 | SPEC 未定归属域与实现方 | **契约缺失，补表** |
| I-4 | 架构图 | `R2 --> DP` 无条件 | SPEC §3.3 硬规定"R2 只在 `p_mag ≥ τ_hi` 时调用" | 图漏条件 |
| I-5 | 架构图 | 无矩阵节点 | SPEC §3.3 有 `matrix_consensus` 且"direction 可来自矩阵" | 图漏节点 |
| I-6 | 前端图 | M3.1 列「下跌相关 / 最佳滞后 / 簇 C1」 | `pool_analysis.v2` 只确认了 `corr/beta/best_lag/t_arrive` + `_cluster_from_distance`；下跌相关键名、簇编号规则未确认 | **图先行，需核实** |
| I-7 | 前端图 | M2.1 展示 `pm_implied_bps` | SPEC 只规定"标注卡盲 pm"，八维抽屉未规定 | 图细化超出 SPEC |
| I-8 | 架构图 | `PA -.-> RT`（corr_cluster 权重 0.15） | SPEC §4.2 一致 ✅ | 一致 |

---

## 6. 四查复核

| 查项 | 结论 |
|---|---|
| ①**定义是否准确** | ⚠️ 部分不准：「横切面」定义为 `(symbol, as_of)` 的可见信息全集，但 `as_of` 未归一化（P0-2），定义实际不可执行；「簇归属」被当成既成字段（P0-6） |
| ②**语义是否符合常识** | ✅ 基本成立：C1–C8 表征"环境"、pm 表征"预期"、analog 表征"历史同类"，四者并列不融合，符合金融直觉；「继承横切面不得进训练」是对的（否则把 BTC 链上数据当 SOL 的） |
| ③**数学算法是否正确** | ❌ 两处不成立：`c6_cycle_z` 三因子量纲不同却未定义合成方法（P1-2）；`same_cluster` 同时用"阈值 0.85"与"层次聚类簇"两套判据（P1-5） |
| ④**代码落地是否符合设计** | ⚠️ 大部分可落地（`analog_forecast`/`cycle_regime`/`pm_dal_source`/`visual_pool` 都是现成只读函数），但 `AssetFrame` builder 归属未定（P1-6），且 3 个 API 无实现方（P0-1） |

---

## 7. 硬约束复核

| 约束 | 复核结果 |
|---|---|
| H-1 PIT 唯一口径（`available_at <= as_of`） | ✅ 写清；且 §3.5 要求四段 `as_of` 相等 |
| H-2 未来行截断 | ✅ 有硬约束 + AC-2 因果前缀测试；F3 已证面板含 2027 行，这条不是假想风险 |
| H-3 不填默认值 | ✅ 三态语义 + 多处"禁止 0 填充" |
| H-4 继承不得进训练 | ✅ 表述明确 |
| H-5 单向只读 / 云端唯一写口 | ✅ 与 23 域 NFR-2 口径一致 |
| H-6 B-001/B-003 | ✅ 未引入跨域 import 或 `sys.path`；但 29 读 23 面板是**读 DB 文件**，需在 Plan 里明确"不 import 23 的 Python 模块" |
| H-7 P0 全 shadow | ✅ 与 29 域三环契约一致 |
| H-8 标注盲态 | ⚠️ 已写，但**未规定"盲掉哪些字段"的白名单**（现只列了 `analog_*` 与 `pm_implied_bps`，`AssetFrame.cycle.quadrant` 是否算泄题未定） |

---

## 8. 已站得住的部分（复审时不必推翻）

1. **"四个结构体、不新增服务"的总体判断正确**：四个产物键都能用现成只读函数拼出来，实测各域能力齐全（F1/F4/F6/F7/F9）。
2. **"不新写聚类、不新开页面"经用户确认成立**（2026-12-24 裁决：统计页 = `/dashboard/visual`）。
3. **"标注是闭环最后一跳"的定位正确**：`gold_*.jsonl → R1/R2/R3` 这条回喂边在架构图与 SPEC 一致。
4. **缺失三态语义**（有值 / 无源 / 当日缺）优于二态，可直接转成测试断言。
5. **对 26.2% 正文覆盖率、面板 2027 未来行、`pm_markets` 仅 59 个这三处"坏消息"如实记录**，没有粉饰。

---

## 9. 必须修改清单（复审逐条勾）

- [ ] **P0-1** 补「实现归属表」：三个 API 归谁、走文件还是 HTTP、失败码
- [ ] **P0-2** 定义 `as_of` 归一化粒度，改 `frame_id` 定义
- [ ] **P0-3** 补标注分层抽样比例，与 AC-5 对齐
- [ ] **P0-4** 明确 `dims` 是"全 35 键"还是"仅 mask=1 键"，同步改 AC-1
- [ ] **P0-5** 规定 `body_coverage` 作为分层变量，或限定 P0 标注窗口
- [ ] **P0-6** 改数据图 K5 的驱动边；核实 `intra_class` 簇字段名并写进 §4.2
- [ ] **P1-1~P1-8** 逐条处理（因子白名单 / `c6_cycle_z` 算法 / `pm_liquidity` 阈值 / 正文检索 / `same_cluster` 判据二选一 / `AssetFrame` 归属 / 图补矩阵节点 / 术语统一）
- [ ] **I-1~I-7** 图与 SPEC 一致性逐条闭环（I-8 已一致）
- [ ] 复审前确认 §3.4 已改为复用 65 域 `annotation_task.v1`（本轮已改，待复核）

---

## 10. 下一步

1. 按 §9 清单修订 SPEC 与三图（预计一次修订可覆盖 P0 全部 + P1 大部分）；
2. 修订后走**第二轮评审**（只核 P0 与 I 系列，P1 抽查）；
3. 二轮通过后再出 `PLAN-20261224-信息汇聚检索推理标注-P0-v0.1.md`，Plan 必须引用本评审与本 SPEC 路径。
