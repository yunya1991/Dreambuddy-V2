# SPEC-54 L1 跨域协同聚合

- **版本**: v0.1 ｜ **日期**: 2026-11-29 ｜ **状态**: 🟡 草案（评审中，未落地）
- **归属**: 54-L1架构能力聚合层（L1 确定性能力的唯一聚合出口）
- **上游约束**: `dreambuddy_l0/search`（UnifiedSearch）、19-DAL Schema、39-金融语义蒸馏、9-基本面评分、23-四维闭环关系评估
- **下游影响**: `/api/data/query`、Agent 工作台、前端平台 tab（基本面/新闻/数据研究·技术图表/今日热门资产）、产品区（策略构建/策略管理）、L2 大模型推理事实底座

---

## §0 Executive Summary

### 0.1 一句话定位

**L1 不止是「域级能力」，更是「跨域能力」。** 本 SPEC 定义 L1 的第二层能力：在**无大模型 API** 参与下，通过
**① 跨域检索贯通**（同一问句召回多个能力域的证据）+ **② 小模型驱动的跨域联想聚合**（相关性推荐，非推理），
为 L2 大模型提供「事实充分、可复现、可追溯」的推理底座，从而具备单纯大模型不具备的确定性事实优势。

### 0.2 用户澄清（2026-11-29，硬约束）

1. **L1 产品链 ≠ 7-产物中台 + 8-FEISHU**。前端平台 tab（基本面/新闻/数据研究·技术图表/今日热门资产）与产品区（策略构建/策略管理）在无大模型 API 下均可确定性产出，**都属于 L1**。已在看板「L1 产品链能力地图」登记（7/7）。
2. **L1 分两级**：
   - **低级（检索）**：规则/关键词检索直答，数据确定，不产生幻觉。
   - **高级（联想）**：本地小模型做**相关性推荐**（embedding/KNN），不是推理，仍是确定性事实。
3. **交易链的推理模型允许被调用，但属单独优化，禁止前端修改**。
4. **数据**主要通过统计学算法（54 聚合 + 19 DAL）；**新闻**主要通过金融语言模型（39 蒸馏）；**其他**主要通过 L0 基础能力。
5. **L1 训练链的核心 = 跨域协同能力的采集、汇总、聚合、过滤**（域级能力训练只是基础）。

### 0.3 三条核心决策（ADR）

| # | 决策 | 依据 |
|---|------|------|
| ADR-C1 | **只聚合不采集**：跨域证据全部来自既有能力出口（54/39/9/23/19），不新建采集器 | 延续 54 ADR-1，避免第四套口径 |
| ADR-C2 | **检索与联想分层**：检索走确定性召回（零 token），联想走本地小模型相关性打分（零大模型 API） | 对齐「L1 是确定性事实」 |
| ADR-C3 | **可追溯优先于覆盖率**：每条联想必须携带 `ref`（来源锚点）+ `reason`（为何关联）+ `score`，禁止无锚点黑箱 | 为 L2 提供可核验事实 |

### 0.4 不做什么

| 禁止 | 原因 |
|---|---|
| 不训练/调用大模型做联想 | 联想是相关性推荐，属 L1；大模型推理归 L2 与交易链 |
| 不写 `mm_*` 生产表 | 只读 DAL；写入只属 18/19 |
| 不新建跨域向量库以外的私有存储（V3 复用 41 bge 索引） | 避免索引分裂 |
| 不在前端内改交易推理模型 | 用户硬约束 |

---

## §0.5 三链能力地图与看板对齐（2026-11-29 补齐）

L1 不是单一链路，而是**产品链 + 训练链 + 横切**三条链并存。看板「层×链矩阵」的 L1 行按「域 + 能力」双口径展示：域列表保留原有编号域，能力以 chips 单列在单元格下方，并各配一节明细表。**能力地图为附加口径，不改 61 域计数**（矩阵仍断言 total==61）。

| 链 | 看板位置 | 域口径 | 能力口径 | 落地 |
|---|---|---|---|---|
| 产品链 | L1×产品链 + 「L1 产品链能力地图」 | `7-产物中台`、`8-FEISHU` | 7 个前端入口（工作台/基本面/新闻/数据研究·图表/热门资产/策略构建/策略管理） | 7/7 |
| 训练链 | L1×训练链 + 「L1 训练链能力地图」 | 无编号域（原为空 → 已补） | 8 项：域级训练、跨域采集/聚合/过滤/工作流、意图联想、语义嵌入、V3 校准 | 7/8（V3 LTR 待落地） |
| 横切 | L1×横切 + 「L1 横切能力地图」 | `15-监控告警`、`36-通信系统层`、`54-聚合层`、`60-Agent工具面` | 7 项：跨域检索、统一信封+质量门禁、意图注册表双端一致、只读 DAL、前端与 L1 同源、**JEV 决策门禁**、**LLM Wiki 工具卡** | 7/7 |

> 一致性约束：三张能力地图全部由 `1-ARCHITECTURE/scripts/build_arch_tracker.py` 的 `collect_new_arch_l1_{product,training,cross}_map()` 从文件系统探针实测生成；看板 `data.js` 与本文档共用同一口径，禁止手填数字。
>
> 命名口径（对齐 [DESIGN-三层三链与L0底座-v0.3 §口径修正](../1-ARCHITECTURE/v2/DESIGN-三层三链与L0底座-v0.3.md)）：产品链的**执行核心**是 L2（SACG 编排 + DSH 执行），`3.1/7/8` 只是入口与出口；本表「L1 产品链能力」严格指**服务产品链的 L1 只读确定性能力**，与「产品链=L2 执行链」是不同层级的描述，不冲突。

---

## §1 现状与缺口

### 1.1 已有能力（证据绑定）

| 能力 | 现状 | 证据 |
|---|---|---|
| 跨域文本检索 | `UnifiedSearch` 已贯通 Backend41(文件) / BackendChroma(知识向量) / BackendRecall(记忆)，min-max 归一化 + ref 去重 + degraded | [unified.py](../dreambuddy_l0/search/unified.py)、[backends.py](../dreambuddy_l0/search/backends.py) |
| 54 能力出口 | 93 个可执行出口、392 方法、六类能力面（now/past/stat/predict/meaning/cross） | [capability_manifest.yaml](./capability_manifest.yaml) |
| 关系推荐 | `recommend_relationship` 按 (target,horizon) 取 Top N 关系强度（BH-FDR 门禁） | [eval_exports.py:383](./l1agg/capabilities/eval_exports.py#L383) |
| 指标字典 | 前端 11 模块 + Tier1/2/3 别名 → (sub, metric) 单点真理源 | [series_catalog.py](./l1agg/series_catalog.py) |
| 多维相关索引 | `top_correlated` 指标×价格相关 + BH-FDR（量价维度） | [relations.py:215](./l1agg/relations.py#L215) |
| 小模型 | bge-base-zh embedding（41）、双 FinBERT 英/中（9）、BM25（2-KNOWLEDGE） | [embed_server.py:57](../41-文件索引系统/scripts/embed_server.py#L57)、[sentiment_engine.py:3](../9-基本面分析/engines/sentiment_engine.py#L3)、[keyword_search.py:144](../2-KNOWLEDGE/9-RAG-INFRA/rag_engine/keyword_search.py#L144) |
| 39→34 语料 | 统一语料处理器已打通 | [unified_corpus_processor.py:47](../34-前端应用训练系统/scripts/unified_corpus_processor.py#L47) |

### 1.2 三个缺口（本 SPEC 要闭合）

| 缺口 | 现状 | 影响 |
|---|---|---|
| **G1 检索未贯通数据域** | UnifiedSearch 只贯通文本域（文件/知识/记忆），未接 54 能力 / 39 语义 / 9 评分 / 23 关系 | 同一问句无法同时召回「价格序列 + 相关指标 + 情绪主题 + 关系强度」 |
| **G2 联想缺语义维度** | 只有 `top_correlated` 的量价相关，无「语义相似 + 共现 + 图距离」多维联想 | 无法做「查 A 顺带推荐语义相关的 B、C」 |
| **G3 无自动聚合工作流** | 无机械化的「采集→汇总→聚合→过滤→校准」流水线 | 跨域协同能力无法规模化产出与自调优 |

---

## §2 目标与非目标

### 2.1 目标

1. **G1 贯通**：给定一句自然语言，`UnifiedSearch` 可跨 7 类来源（文件/知识/记忆/54能力/39语义/9评分/23关系）统一召回，输出统一信封。
2. **G2 联想**：给定锚点（资产/指标/主题），产出 Top K 跨域关联项，每项带 `reason`（共现/语义/图距离）与 `score`。
3. **G3 工作流**：可机械重跑的聚合工作流，产出「跨域关联候选集」并做阈值过滤（复用 54 `min_n`/`quality` 门禁）。
4. **V3 校准**：联想排序可由「采纳/否定」反馈驱动小模型（LTR/逻辑回归）自动调优，形成 L1 训练闭环。

### 2.2 非目标

- 不做跨域**因果**推断（只做相关/联想）。
- 不做大模型生成式摘要（含义解释走 54 模板释义库）。
- 不替换交易链推理模型。

---

## §3 架构设计

### 3.1 三段式演进（V1 → V2 → V3）

```
                    ┌──────────────── 统一信封 UnifiedEnvelope ────────────────┐
问句/锚点 ──▶ V1 跨域检索贯通 ──▶ V2 联想聚合 ──▶ 阈值过滤 ──▶ V3 小模型校准 ──▶ L2 事实底座
                    │   (fanout 7 类来源)  (共现+语义+图距离)  (min_n/quality)  (LTR 反馈闭环)
                    └──────────────────────────────────────────────────────────┘
```

#### V1 · 跨域检索贯通（确定性，零 token）

在 `dreambuddy_l0/search` 现有 3 后端基础上**新增 4 个 backend adapter**，全部实现 `search(query, top_k) -> List[Hit]`，统一 `_norm_hit(text, source, score, ref, meta)` 信封：

| 新后端 | name | 数据来源 | ref 键 |
|---|---|---|---|
| Backend54Capability | `cap54` | 54 `capability_manifest.yaml` 的能力 intent/notes | `capability_id`（如 `D-A04`） |
| Backend39Semantic | `sem39` | 39 蒸馏输出的主题/情绪/实体标签 | `topic_id` / `entity_id` |
| Backend9Score | `score9` | 9 基本面模块评分/阶段 | `module::metric` |
| Backend23Relation | `rel23` | 23 `relationship_eval` 关系表（复用 `recommend_relationship`） | `target::peer::horizon` |

- **失败隔离**：任一后端异常仅标记 `degraded_sources`，全失败返回 `all_sources_unavailable`（沿用现有 FAIL-OPEN 语义）。
- **归一化**：每后端内部 min-max，跨后端不做二次混合（避免量纲不可比），由 V2 负责加权。

#### V2 · 联想聚合（确定性 + 小模型相关性）

给定锚点 `a`，对 V1 召回集做**关联打分**（三信号加权）：

```
score(a, b) = w_co · cooccur(a,b) + w_sem · cosine(emb(a), emb(b)) + w_graph · graph_dist(a,b)
```

- `cooccur`：a、b 在同一问句/同一文档/同一时间窗共现频次（Jaccard 归一）。
- `cosine`：bge-base-zh embedding 余弦（41 索引）。
- `graph_dist`：23 关系图最短路径归一（有边=1/距离）。
- **阈值过滤**：`min_n`（复用 54 能力级最小样本）+ `quality`（54 quality 门禁）+ `score_threshold`（可配，默认 0.35）。
- **输出**：`[{anchor, related: [{id, label, source, score, reason, ref}], filtered_count}]`。

#### V3 · 小模型校准（L1 训练核心）

- **特征**：V2 三信号 + 来源类型 + 时间衰减 + 历史采纳率。
- **模型**：轻量逻辑回归 / LambdaMART（LTR），**本地训练**，不调用大模型 API。
- **闭环**：前端「采纳/否定」→ 反馈落库 → 定期重训 → 影子对比（A/B）→ 达标后替换默认权重。
- **纪律**：重训只调排序权重，不改检索集合；所有模型版本登记 `model_id`。

### 3.2 目录规划（新增，不改动现有）

```
54-L1架构能力聚合层/
├── l1agg/
│   ├── cross_domain/
│   │   ├── __init__.py
│   │   ├── envelope.py          # UnifiedEnvelope 构造/校验
│   │   ├── backends_l1.py       # cap54 / sem39 / score9 / rel23 四个 adapter
│   │   ├── linkage.py           # V2 三信号关联打分 + 阈值过滤
│   │   ├── workflow.py          # G3 机械化聚合工作流（collect→aggregate→filter）
│   │   └── calibrate.py         # V3 LTR/逻辑回归校准（V3 阶段）
│   └── ...（现有模块不动）
└── tests/
    ├── test_cross_domain_backends.py
    ├── test_cross_domain_linkage.py
    └── test_cross_domain_workflow.py
```

### 3.3 统一信封（UnifiedEnvelope）

```json
{
  "query": "BTC 资金费率最近怎么走",
  "anchor": {"type": "asset", "id": "BTC"},
  "hits": [
    {"text": "资金费率", "source": "cap54", "score": 0.92, "ref": "D-A02", "meta": {"unit": "%"}}
  ],
  "related": [
    {"id": "open_interest", "label": "合约持仓量", "source": "score9",
     "score": 0.61, "reason": "cooccur+cosine", "ref": "capital_flow::open_interest_value"}
  ],
  "degraded_sources": [],
  "quality": {"status": "ok", "sample_n": 250, "is_stale": false}
}
```

> 强制：`hits[].ref` 与 `related[].ref` 非空；缺失即视为契约违规（测试拦截）。

---

## §4 工作流（G3 机械化自动聚合）

```
Step 1 collect   从 54 manifest / 39 蒸馏 / 9 评分 / 23 关系 拉取候选集（只读）
Step 2 normalize 统一信封 + ref 去重（复用 UnifiedSearch 逻辑）
Step 3 aggregate V2 三信号关联打分
Step 4 filter    min_n / quality / score_threshold 过滤低关联（用户要求「过滤关联性不高」）
Step 5 persist   写「跨域关联候选集」快照（artifacts/ 或 54 reports/，不写生产表）
Step 6 calibrate （V3）反馈→重训→影子对比→替换权重
```

- **幂等**：同 seed + 同输入 → 同输出（`space_hash` 校验，复用 discovery 预注册思路）。
- **可审计**：每次运行落 `run_id + 输入快照 hash + 过滤统计`。
- **定时**：可由 systemd timer 周期跑（参考 54 MERS `dreambuddy-mers.timer`），先手动跑通再接定时。

---

## §5 验收标准（TDD）

| 编号 | 验收项 | 断言 |
|---|---|---|
| AC-1 | V1 四后端可独立 FAIL-OPEN | 单后端异常 → `degraded_sources` 含之，其余仍返回 |
| AC-2 | 全后端失败 → `all_sources_unavailable` | 返回信封 error_code，不伪装空成功 |
| AC-3 | 统一信封契约 | 每 hit/related 含非空 `text/source/score/ref` |
| AC-4 | V2 关联打分可复现 | 同输入同 seed → 同 `related` 排序 |
| AC-5 | 阈值过滤生效 | 低于 `score_threshold` 或 `min_n` 不足的项被剔除并计入 `filtered_count` |
| AC-6 | 工作流幂等 | 连跑两次 `run_hash` 一致 |
| AC-7 | 不写生产表 | 运行后 `mm_metrics` 行数不变 |
| AC-8 | V3 影子对比 | 新权重仅影子生效，未达门槛不替换默认 |

RED 先行：`tests/test_cross_domain_*.py` 先断言 `ModuleNotFoundError` / `AttributeError`，再 GREEN。

---

## §6 里程碑

| 里程碑 | 内容 | 状态 |
|---|---|---|
| M-V1 | 四后端 adapter + 统一信封 + FAIL-OPEN 测试 | 待开工 |
| M-V2 | 三信号关联打分 + 阈值过滤 + 工作流幂等 | 待开工 |
| M-V3 | LTR 校准 + 反馈闭环 + 影子对比 | 待开工 |
| M-DOC | 传统算法调研并入附录（见 §附录） | 待开工 |

---

## 附录 A · 传统工程「联想推荐 / 聚合」算法调研

将传统推荐/检索工程方法映射到 L1 跨域联想，作为 V2/V3 的算法选型依据。

### A.1 关联规则挖掘（Association Rules）

- **方法**：Apriori / FP-Growth 挖掘「同现项集」→ 支持度 support、置信度 confidence、提升度 lift。
- **映射**：把「同一问句/同文档/同时间窗出现的跨域项」当作交易篮子，挖 `{资金费率} → {持仓量, 多空比}` 规则。
- **L1 用法**：`cooccur` 信号 = 归一化 lift；`min_support` 过滤低关联（对齐 AC-5）。
- **优点**：可解释（规则直读）；纯确定性。**缺点**：长尾稀疏，需与语义相似互补。

### A.2 协同过滤（Collaborative Filtering）

- **User-CF**：找相似用户（同分析师/同策略画像）的历史查询序列 → 推荐未查但可能相关的能力项。
- **Item-CF**：item-item 相似度（余弦/共现）→ 「查过 A 的人常查 B」。
- **L1 用法**：Item-CF 的 item-item 相似矩阵可离线预计算，作为 `w_co` 的稳定底座；User-CF 需匿名化查询日志（隐私边界内）。
- **冷启动**：新 item 用内容特征（embedding）兜底，退化为 A.3。

### A.3 向量召回 / ANN（Approximate Nearest Neighbor）

- **方法**：bge-base-zh embedding + Faiss/HNSW（或 41 现有索引）做近邻检索。
- **映射**：`cosine(emb(a), emb(b))` 语义信号；ANN 保证 P95 时延（对齐 54 RECALL_SLA 800ms）。
- **优点**：解决长尾与同义表达；**缺点**：只有语义相似，缺结构关系 → 与 A.1/A.4 融合。

### A.4 图关系 / 图距离（Graph-based）

- **方法**：23 关系图（关系强度边）上做 shortest-path / Personalized PageRank / Node2Vec。
- **映射**：`graph_dist` 信号；PPR 可为每个锚点给出「相关度扩散」排序，比单跳更平滑。
- **优点**：捕捉多跳结构关联（A 间接影响 C）；**缺点**：依赖关系图质量与时效。

### A.5 学习排序（Learning to Rank, LTR）

- **方法**：Pointwise（逻辑回归/LambdaRank）→ Pairwise（LambdaMART/RankNet）→ Listwise。
- **特征**：A.1–A.4 各信号 + 来源类型 + 时间衰减 + 历史点击/采纳率。
- **映射**：V3 校准层；用「采纳/否定」隐式反馈训练，影子 A/B 达标后替换默认权重。
- **优点**：自动调权、可持续优化；**纪律**：只调排序不改检索集合，模型版本必须可回滚。

### A.6 融合策略（V2 打分口径）

| 信号 | 传统来源 | 权重初值 | 备注 |
|---|---|---|---|
| cooccur | A.1 + A.2(Item-CF) | 0.4 | lift 归一 |
| cosine | A.3(ANN) | 0.4 | bge-base-zh |
| graph_dist | A.4 | 0.2 | 最短路径归一 |
| — | A.5(LTR) | 覆盖上述初值 | V3 阶段接管 |

> 初值为冷启动经验值，V3 用反馈数据校准；不做人工长期硬编码。

---

## 附录 B · 与既有 SPEC 的关系

- 本 SPEC 是 [SPEC-54-L1架构能力聚合层.md](./SPEC-54-L1架构能力聚合层.md) 的**跨域扩展**，复用其能力注册表/quality 门禁/DAL 只读约束，不冲突。
- 与 `dreambuddy_l0/search` 是**扩展关系**：新增 backend adapter，不改现有三后端语义。
- 与 23 四维闭环/EVOLUTION 是**消费关系**：只读关系评估表，不回写。
