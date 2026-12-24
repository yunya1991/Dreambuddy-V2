# REVIEW-2 — SPEC《信息汇聚 → 检索 → 模型推理 → 标注工程》v0.1 复审

> **复审日期**：2026-12-24
> **复审范围**：**只核 P0 六条是否关闭 + 三图与 SPEC 是否一致**（P1 抽查，P2 不展开）
> **输入**：[第一轮评审](./REVIEW-20261224-SPEC-信息汇聚检索推理标注统一闭环.md) · 修订后 [SPEC](./SPEC-20261224-信息汇聚检索推理标注统一闭环-v0.1.md) · 三图（[arch](./DESIGN-20261224-knowledge-loop-arch.md) / [data](./DESIGN-20261224-knowledge-loop-data.md) / [frontend](./DESIGN-20261224-knowledge-loop-frontend.html)）

---

## 0. 复审结论

**通过 —— 可进 Plan。**

- **P0：6 / 6 关闭**，每条都有可断言的落点（不是"已在文中提及"，而是"能被测试卡住"）。
- **P1：8 / 8 已处理**（其中 2 条改为"提案值 + 首跑复核"，属可接受的显式未定）。
- **图 ↔ SPEC：I-1~I-8 全部一致**（I-6 系第一轮评审**误判**，见 §3，已撤回）。
- 新增 3 条 P2 残留（不阻塞），列在 §4。

---

## 1. P0 关闭核验

| P0 | 原问题 | 修订落点 | 关闭证据（可断言点） | 判定 |
|---|---|---|---|---|
| **P0-1** | 3 个 API 无归属域 | §3.6「实现归属表」 | ①三产物归 **29 域**（`event_driven/{asset_frame,retrieval_packet,decision_packet}.py`）+ 落 `runtime/*.json`；②路由**改名**为 `/api/visual/{frame,retrieval,decision}`，归 3.1 且只 `readFile` 透传；③错误码 4 个（`404 frame_not_built` / `422 as_of_mismatch` / `503 panel_unavailable` / `200+degraded`） | **关闭** |
| **P0-2** | `as_of` 未归一化，frame 爆炸 | §3.1 硬规定 1 + §3.5 + **AC-7** | `as_of` 归一化到**交易日 EOD**；`raw_as_of` 仅留痕不参与取值；AC-7 给出可测断言：20 条秒级事件 → **`frame_id` 只有 1 个**且第二次命中缓存 | **关闭** |
| **P0-3** | 标注"标谁"未定 | §3.4 硬规定 4 + **AC-8** | 命中子集 **≥60%（900 条）**、其余 **≤40%（600 条）**；配额在 `taskgen` 硬约束、导出二次校验；AC-8 判据 `∈[0.55,0.65]`，越界退出码 3 | **关闭** |
| **P0-4** | AC-1 与 §3.1 键集合矛盾 | §3.1 硬规定 2 + **AC-1** | 明确 `dims` **必含 35 键**（17 可用 + 18 占位），`reason ∈ {no_source, not_applicable, missing_at_as_of}`；AC-1 用**双向差集为空**断言，并写了反例（只 17 键 → 判不通过） | **关闭** |
| **P0-5** | 正文 26.2% 的选择偏差未处理 | §7 新增 P0 行 + `body_available` + **AC-9** | 三选一明确选 (a)：按 `body_available` 分层抽样、**分层报告**、α 与一致率分层算；AC-9 判"合并成单一数字的报表不合规"；`text_evidence` 强制带 `body_available` | **关闭** |
| **P0-6** | 数据图 producer 错 + 簇字段未核实 | 数据图边 + §4.2 | ①数据图改为 `ST1(mm_metrics) -.-> K5`，并标"唯一来源"；②§4.2 写入**实读字段**：行级 `corr/beta/down_corr/best_lag/t_arrive/cluster`，簇级 `clusters[]{id,members,centroid}` + `stability{method,score,k}`，`n<3 → reason="lt3"` | **关闭** |

---

## 2. P1 抽查

| P1 | 处理 | 判定 |
|---|---|---|
| P1-1 预算虚高 | 新增 §4.3 **因子白名单**（crypto 专属 20 个 / ETF 1 个 / 跨资产 7 个），§4.4 预算改 **≈10.9 万行/年（降 91%）** 并写明估算前提 | 采纳 |
| P1-2 `c6_cycle_z` 量纲 | 字段改名 **`c6_cycle_pos ∈ [0,1]`**，三因子各自 3 年滚动分位后等权均值，非 null ≥2 才出值；**明确不叫 z**（避免暗示标准正态） | 采纳（比原方案更稳） |
| P1-3 pm 阈值无数值 | 给定 `pm_liquidity ≥ 10,000 USD` **或** 近 24h 报价 ≥20 条 **且** `pm_link` 置信非空；显式标为"提案值，首跑后复核" | 采纳（残余风险已标注） |
| P1-4 正文是否进检索 | `text_evidence` 增 `body`（≤500 字）+ `body_available` | 采纳 |
| P1-5 两套分层判据并存 | **删除 0.85 阈值**，`same_cluster` 一律取 `intra_class.rows[symbol].cluster` 是否等于龙头簇 id | 采纳 |
| P1-6 实现归属/双实现风险 | 由 §3.6 统一收口（29 实现、3.1 代理） | 采纳 |
| P1-7 图缺矩阵节点 | 架构图补 `MX["event_asset_matrix 矩阵共识"] -.-> DP`，并给 R2 加条件边 `仅 p_mag>=tau_hi 时调用`、R3 加 `只调采信 不产方向` | 采纳 |
| P1-8 术语不一致 | 架构图 `event_case_store` → **`event_case_library`**（与代码一致） | 采纳 |

---

## 3. 图 ↔ SPEC 一致性（I 系列全量复核）

| # | 状态 | 复核说明 |
|---|---|---|
| I-1 数据图 K5 驱动错 | **已闭** | 改为 `ST1 -.-> K5`，与 §1.7「覆盖唯一来源 = DAL `mm_metrics`」一致 |
| I-2 `event_case_store` 术语 | **已闭** | 架构图改为 `event_case_library` |
| I-3 3 个 API 已存在形态 | **已闭** | 图改 `/api/visual/{frame,retrieval,decision}`，SPEC §3.6 给出 owner 与错误码，两处一致 |
| I-4 `R2 --> DP` 无条件 | **已闭** | 加条件边 `仅 p_mag>=tau_hi 时调用` |
| I-5 缺矩阵节点 | **已闭** | 补 `MX` 并经 `matrix_consensus` 进 DP |
| I-6 前端图字段"先行" | **评审方误判，撤回** | 实读确认 `rows[symbol]["cluster"] = "C1".."C4"`（`visual_pool.py:772, 881`）与 `down_corr`（`:379, 403-409`）**都是真实键**。第一轮说"簇编号规则未定义 / 下跌相关键名未确认"是**我查得不够**，前端图原写法正确。已在前端图补一行字段清单，避免后续被误改 |
| I-7 前端抽屉展示 pm 超出 SPEC | **已闭** | §6.1 新增「前端展示边界」：八维抽屉**允许只读展示** `market_implied`/`cycle`，但**不参与八维 raw/锚/偏离/热力计算**；标注卡仍必须盲 |
| I-8 `corr_cluster` 权重 0.15 | **原即一致** | 无需改 |

---

## 4. 复审新发现（P2，不阻塞，记入 Plan 注意事项）

1. **`frame_id` 作为文件名有特殊字符风险**：`frame_id = f"{symbol}@{as_of}"`，而 40 域 `fx` 桶的标的形如 `XAU/USD` 之类（含 `/`），直接拼路径会**写到子目录或失败**。Plan 落地时必须先做 `symbol` 归一化（如 `/` → `_`），并在 `AssetFrame.symbol` 保留原值。
2. **`runtime/frames/` 缓存无生命周期**：按日缓存会随交易日线性增长（100 标的 × 250 日 ≈ 2.5 万文件/年）。Plan 需给保留策略（建议：frames 保留 90 天，packets/decisions 永久，因为是训练证据）。
3. **`pm_liquidity` 阈值与 `c6_cycle_pos` 窗口（3 年/250 天）都属"提案值"**：两者都写了"首跑后复核"，复核对齐点必须落在 Plan 的验收步骤里，否则会变成永久的魔法数。

---

## 5. 复审签署

- P0 阻塞项：**0 条残留**
- 图 ↔ SPEC 不一致：**0 条残留**
- 结论：**通过**，下一阶段产出 `PLAN-20261224-信息汇聚检索推理标注-P0-v0.1.md`，Plan 必须引用 SPEC §3.6（归属）、§4.3（白名单）、§6.2（`c6_cycle_pos`）与本文 §4 三条注意事项。
- 建议 Plan 的 P0 顺序：`asset_frame`（含 §4 第 1 条的符号归一化）→ `retrieval_packet` → `decision_packet` → 65 `item.context` 扩展 → 前端 3 路由代理。
