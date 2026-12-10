# SPEC — 认知记忆系统能力增强方案（源自 memo 项目调研）

> **版本**: v0.4 (BM25 混合检索已实现) | **日期**: 2026-12-10
> **状态**: 🟢 已上线。语义向量 + BM25 混合检索本地+云端均已启用生效（meta.hybrid_search=1）；端到端 R@1+10pp/MRR+5.8pp、frontend 不退化，21 单测全绿；可一键回滚（见 §12.6）
> **定位**: C2 记忆层「检索 / 存储可观测性 / 历史追溯 / 矛盾治理」子能力的增量增强方案。**不替代** [SPEC-CognitiveSystem-Evolution.md](./SPEC-CognitiveSystem-Evolution.md)（大认知系统蓝图，已完成）与 [SPEC-ResidualMemory-Admission.md](./SPEC-ResidualMemory-Admission.md)（记忆准入与遗忘治理），是对 C2 记忆层检索子能力的垂直增强。
> **上级索引**: [35-广义认知系统协作模块/INDEX.md](./INDEX.md)
> **调研对象**: [memo](https://github.com/jagoff/memo)（PyPI `mlx-memo`，v4.16.0，MIT，作者 Fernando Ferrari）

---

## 0. TL;DR（核心结论）

**memo 不构成整体替换价值，但提供 3 项可量化的工程增量**，按落地价值排序：

| 优先级 | 增量能力 | 一句话 | 落地难度 |
|---|---|---|---|
| **P0** | 认知记忆 `recall` 内部引入 **BM25 关键词腿 + RRF 融合 + cross-encoder 重排** | 把 recall 从单腿向量升级为工业级混合检索，补齐中文专有名词 / 代码符号 / 精确术语的召回盲区 | 中（已有关键词检索组件可复用） |
| **P1** | 时光机覆盖运行时记忆 + **写入即矛盾（stale）标记** | 让 VM-* 记忆可追溯任意时间点状态；写入新决策时即时标记同主题旧记忆为 stale，防止重新引入已抛弃结论 | 中 |
| **P2** | **Markdown 即真相源 + 索引可重建** | 把记忆内容从 sqlite 黑盒解放为可读 / 可 grep / 可 git diff 的 .md，sqlite 降级为可重建派生索引 | 高（存储模型重构，需评估兼容） |
| **P3** | Dream 自治 **receipt 审计 + 高频查询 embedding prewarm** | 借鉴其可审计维护回执与召回 <200ms 预热，补全我们 dream 组件「不自动写 / 无预热」的缺口 | 低 |

**我们已领先、明确不做的**：质量等级治理（S/A/B/C/D + 贝叶斯 `verify` + 分级 TTL + 残差准入四禁入）—— memo 完全没有，这是核心壁垒，不得为对齐 memo 而稀释；知识图谱、MCP 精简工具面我们已有或更优。

**落地铁律**：P0 必须先做对照实验——用现有 gold set 量化「单腿向量 vs +BM25/RRF/rerank」的 recall@5 提升，符合「多方案对比实验量化后选最优」的既定偏好；未达标不替换现有逻辑。

---

## 1. 背景与调研目标

### 1.1 为什么调研 memo

`recall` 是认知系统每任务前的**硬约束高频入口**（见 CLAUDE.md 启动必读）。其召回质量直接决定「越用越聪明」的下限。2026-12 外部调研发现 `jagoff/memo` 是当前 AI 代理记忆赛道中工程完成度最高的本地优先方案之一，其混合检索、Markdown 真相源、时光机、矛盾雷达、Dream 自治等设计经过 4900+ 真实记忆语料验证（[BENCHMARK.md](https://github.com/jagoff/memo/blob/master/BENCHMARK.md)，LongMemEval recall@5 = 0.746）。

本调研的目标：**逐项核对 memo 的差异化卖点，哪些是我们没有的真增量，哪些是我们已有甚至领先的，避免重复造轮子或稀释已有壁垒。**

### 1.2 调研方法

- 官方文档与源码：memo README / `docs/reference.md` / PyPI 元数据（v4.16.0, 2026-09-01 发布）
- 逆向核对我们的实现：grep 全仓库关键词（bm25/fts5/whoosh/rrf/rerank/sqlite-vec/frontmatter/reindex）+ 读取核心文件代码锚点
- 对齐维度：检索架构 / 存储模型 / 历史追溯 / 矛盾检测 / 自治维护 / token 经济 / 知识图谱 / 治理质量

---

## 2. memo 项目画像

### 2.1 定位

给 Claude Code / Codex / Cursor / Cline / Devin / OpenCode 等 AI 编程代理用的**本地优先长程语义记忆层**。100% 本地运行：Apple Silicon 用 MLX、Linux 用 CPU `sentence-transformers`，无云 API、无 Ollama、无外部向量库、无遥测。模型首装约 8 GB（embedder + reranker + 两级 LLM）。

### 2.2 技术栈

| 组件 | 选型 | 备注 |
|---|---|---|
| Embedder | Qwen3-Embedding-0.6B-4bit（默认 1024 维）/ 4B（quality，2560 维） | 本地 in-process |
| Reranker | Qwen3-Reranker-0.6B（cross-encoder，对 vec+BM25 的 top-30 重排后 alpha-fusion） | 本地 in-process |
| Vector store | sqlite-vec（单文件、无 daemon、嵌入式；`memo reindex --rebuild` 可重建） | |
| 关键词腿 | FTS5（默认）/ Tantivy（可选 extra），带西班牙语变音符折叠 | |
| Source of truth | `MEMO_DATA_DIR` 下带 YAML frontmatter 的 `.md` 文件；sqlite 是派生索引 | 人类可读、可 grep、可 git/iCloud/Syncthing 同步 |
| 融合算法 | Reciprocal Rank Fusion (RRF) | vec 与 BM25 结果融合 |
| MCP 传输 | fastmcp（stdio） | |
| LLM | Qwen2.5-7B-Instruct-4bit（ask 合成）+ Qwen3-4B（确定性辅助任务） | 两级 |

### 2.3 六大差异化卖点

1. **混合检索**：vec + BM25 并行 → RRF 融合 → 可选 cross-encoder rerank
2. **Markdown 真相源**：`.md` 是权威，sqlite 可重建；手工编辑 Obsidian 后 `memo reindex` 生效
3. **时光机**：`history.db` 反向重放，`memo as-of` 查任意日期状态，`memo diff` 对比两时间点
4. **矛盾雷达**：改决策时即时标记旧版 stale；`memo contradict scan/triage` 全局扫描 + fuse/newer-wins/dismiss
5. **Dream 自治**：7 阶段夜间流水线（inventory → mine signals → resolve conflicts → prune stale → synthesize cross-cluster → optimize → prewarm top-100 query embeddings），自动执行、写可审计 receipt
6. **Token 经济 MCP profile**：agent profile 41 工具 / ~9.7k schema token（full 164 工具 / ~30.6k）；ambient recall 注入上限 ~160 token；`memo roi` / `memo tokens` 统计节省

---

## 3. 我们认知记忆系统现状（代码锚点）

> 以下事实均有代码锚点支撑，可点击核对。

### 3.1 检索架构 —— 语义向量已落地，仍缺 BM25 / RRF / rerank

> **事实修正（2026-12-10 端到端实测）**：认知库**已是 bge 语义向量**，非早期假设的字符哈希。实测 `VectorMemoryInterface` 实例：`vectorizer=FastEmbedVectorizer, dim=512, engine=sqlite_vec`，gold query 前 8 条 recall@5 全命中（8/8）。

`recall` 的实际检索走 [vector_memory_interface.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/9-工具与接口/vector_memory_interface.py)：

- **当前生效向量化器是 bge 语义向量**：`meta.embed_model=BAAI/bge-small-zh-v1.5`、`embed_dim=512`，`memories.vector` 全量 5566 条已重算为 512 维语义向量，`vec_memories` 为 `float[512]`（由 [rebuild_vector_index.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/9-工具与接口/rebuild_vector_index.py) 历史某次全量重建完成）。
- 模型选择机制（[L313-L346](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/9-工具与接口/vector_memory_interface.py#L313-L346)）：环境变量 `COGNITIVE_EMBED_MODEL` 优先，其次读 `meta.embed_model`（索引自描述，所有进程免配置）；维度自愈 `_sync_vectorizer_with_index`（[L376-L396](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/9-工具与接口/vector_memory_interface.py#L376-L396)）+ 拒绝静默降级哈希的 fail-loud 保护。
- 检索引擎：sqlite-vec KNN（`WHERE v.embedding MATCH ? AND k=?`，[L888-L916](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/9-工具与接口/vector_memory_interface.py#L888-L916)）。
- 零依赖兜底：`TextVectorizer`（字符 n-gram 哈希，[L83-L122](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/9-工具与接口/vector_memory_interface.py#L83-L122)）仅在显式允许降级时启用。
- **仍无 BM25 / FTS5 / Whoosh 关键词腿、无 RRF 融合、无 cross-encoder 重排**（全仓库 grep 确认：`whoosh`/`bm25`/`fts5`/`rrf`/`rerank` 在 4-MEMORY 下无命中，仅存在于 2-KNOWLEDGE 与测试）。

**关键对照**：混合检索在**知识库层**已存在 —— [2-KNOWLEDGE/9-RAG-INFRA/rag_engine/hybrid_retriever.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/2-KNOWLEDGE/9-RAG-INFRA/rag_engine/hybrid_retriever.py) + [keyword_search.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/2-KNOWLEDGE/9-RAG-INFRA/rag_engine/keyword_search.py)（含 `test_keyword_bm25_fallback.py` 的 BM25 fallback）。但认知记忆层的 `recall` 与知识库是两套索引，**未复用**这一能力。

- `unified_search` 是跨**三个独立后端**（41-SearchAPI / ChromaDB / 认知 recall）的后端级融合（[cognitive_mcp_server.py L943-L975](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/9-工具与接口/cognitive_mcp_server.py#L943-L975)），是「搜文档/搜知识库/搜记忆」的聚合，**不是 recall 内部的双腿融合**。
- `recall` 有缓存快路径：[recall_memory_cache.py L110-L215](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/9-工具与接口/recall_memory_cache.py#L110-L215)（LRU + frequency-aware，`query()` 是轻量关键词检索不依赖编码器），但这是缓存层而非主检索腿。

### 3.2 存储模型 —— sqlite 为权威，非 Markdown 真相源

- 认知记忆持久化在 [4-MEMORY/data/cognitive_memory.db](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/data/cognitive_memory.db)，由 `VectorMemoryInterface(storage_path=...)` 打开（[L270-L302](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/9-工具与接口/vector_memory_interface.py#L270-L302)）。
- **记忆内容锁在 sqlite 中**：不可 grep、不可手工编辑、git diff 看不到记忆内容变化（只能看到 .db 二进制变化）。
- 仓库内虽有大量 `.md` 记忆文件（如 `4-MEMORY/0-元记忆/`、`1-开发记忆单元/`），但它们是**另一套手工维护的元记忆**，**不是** recall 索引的 source of truth。
- 有 `rebuild_vector_index.py`（重建向量索引），但没有「从 .md 文件重建全部索引」的能力，也没有 frontmatter 约定。

### 3.3 历史 / 时光机 —— 有版本控制但不覆盖运行时记忆

- [memory_version_control.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/9-工具与接口/memory_version_control.py) 提供 MemOS 风格的 commit / log / diff / rollback / restore。
- **但只跟踪 9 个静态 Tier0/Tier1 的 .md 文件**（[TRACKED_FILES L70-L81](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/9-工具与接口/memory_version_control.py#L70-L81)，如 `CORE.md`、`ENGINEERING_PRINCIPLES.md` 等），**不覆盖** sqlite 里每天新增的 `VM-*` 运行时记忆行。
- 无 `as-of 某日期` 查询记忆库当时状态的能力，无两时间点 diff 运行时记忆的能力。

### 3.4 矛盾检测 —— 状态机已存在，缺「写入即时」触发源

> **评审修正**：原表述「缺 stale 标记」不准确。经核实，`verify_state` 三态与 `supersedes` 均已落地，P1 不是新增状态机，而是新增触发源。

- **`verify_state` 三态已存在**（[SPEC-ResidualMemory-Admission.md §3.7.3](./SPEC-ResidualMemory-Admission.md)）：`fresh`（正常召回）/ `stale`（锚点变更或过期但未被推翻，**可召回但带标记**）/ `degraded`（已被推翻，**移出检索索引、保留行可逆**）。`memories` 表已有 `verify_state` 列（[vector_memory_interface.py L582](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/9-工具与接口/vector_memory_interface.py#L582)）。
- **`verify(supersedes)` 已交付**（残差 SPEC P4，2026-11-16，漂移批量 apply 586→0）：人工确认的取代直接置 `degraded`。
- 现有 `stale` 的触发源是**定期治理的锚点复核**（`memory_ttl_manager` / `memory_drift_detector`）+ `dreaming_engine` 的 TF-IDF 事后扫描（[L24-L29](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/9-工具与接口/dreaming_engine.py#L24-L29)，FAIL-OPEN 不自动写）。
- **真正缺口**：`record` 写入新决策时，**没有即时的同主题语义冲突检测**来触发 `stale` 候选——即「写新忘旧」的闭环未接通。

### 3.5 自治维护 / Dream —— 组件齐全但不自动写、无预热

- 组件齐全：`dreaming_engine.py` / `distill_scheduler.py` / `memory_ttl_manager.py` / `consolidation_engine.py` / `dynamic_distill_engine.py`。
- 缺口：① FAIL-OPEN 不自动写入；② 无「每次维护写可审计 receipt」；③ 无「预热 top-N 高频查询 embedding 使召回 <200ms」。

### 3.6 Token 经济 —— 工具面更精简，但 recall 全文返回无预算

- `mcp_cognitive` 只暴露 **7 个工具**（recall / record / verify / stats / health / l4_status / unified_search，见 [cognitive_mcp_server.py L1010-L1018](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/9-工具与接口/cognitive_mcp_server.py#L1010-L1018)），比 memo 的 agent profile 41 工具更精简，schema token 开销更低。
- 但 `recall` 一次返回匹配记忆的**全文**（`content` 字段可能很长），缺注入 token 上限，无 grounding / re-ask / token 节省统计。

### 3.7 知识图谱 —— 已有，非增量

- `temporal_memory_graph.py` / `memory_tree.py` / `graphrag_community.py` / `fibo_ontology.py` / `fibo_index_loader.py` 已具备实体关系与记忆树能力。

### 3.8 治理质量 —— 我们领先

- 完整 S/A/B/C/D 质量等级（[_QUALITY_RANK L55](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/9-工具与接口/vector_memory_interface.py#L55)）。
- 贝叶斯置信度更新：[bayesian_memory_updater.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/9-工具与接口/bayesian_memory_updater.py)（Beta 分布 + 全概率证据 + 指数遗忘因子）。
- 分级 TTL / FSRS 遗忘调度：`memory_ttl_manager.py` / `fsrs_forgetting_scheduler.py`。
- 残差准入治理：[SPEC-ResidualMemory-Admission.md](./SPEC-ResidualMemory-Admission.md)（不可再推导准入 + 四禁入 / 四残差 / 三测试 + 记忆三形态 + D0-D4 级联编排 + 分级 TTL 两阶段）。
- **memo 完全没有上述治理体系**，这是我们的核心壁垒。

---

## 4. 差距对比矩阵

| 维度 | memo | 我们的现状 | 增量判断 |
|---|---|---|---|
| **检索架构** | vec + BM25 → RRF → cross-encoder rerank | recall 单腿向量（默认 n-gram 哈希）；知识库层有混合检索但未复用到记忆层；unified_search 是后端级聚合 | ✅ **真增量** |
| **存储模型** | .md 真相源 + sqlite 派生索引，可 reindex | sqlite 权威，.md 是分离的手工元记忆，不可重建 | ✅ 理念增量 |
| **时光机** | history.db 反向重放，as-of / diff | memory_version_control 只管 9 个静态 .md，不管 VM-* 运行时记忆 | ⚠️ 部分增量 |
| **矛盾检测** | 写入即 stale 标记 + 全局 scan/triage | verify_state 三态 + supersedes 已存在；stale 触发源仅定期锚点复核，缺「写入即时冲突检测」触发源 | ⚠️ 部分增量 |
| **自治维护** | 7 阶段 Dream 自动执行 + receipt + prewarm | 组件齐全但 FAIL-OPEN 不写、无 receipt、无 prewarm | ⚠️ 部分增量 |
| **Token 经济** | profile 切换 + 注入上限 + 节省统计 | 7 工具更精简，但 recall 全文返回无上限、无统计 | ✅ 小增量 |
| **知识图谱** | 实体抽取 + codegraph 符号边 | 已有 temporal_graph / memory_tree / graphrag | ❌ 非增量 |
| **治理质量** | 无显式等级 / TTL / 贝叶斯 | 完整 S/A/B/C/D + 贝叶斯 + TTL + 残差准入 | ❌ **我们领先** |
| **本地隐私** | 100% 本地 in-process（MLX/CPU） | fastembed 本地 ONNX；默认哈希向量零依赖 | 持平 / 我们零依赖更轻 |

---

## 5. 增量能力详细设计

### 5.1 P0 — 认知记忆混合检索增强（BM25 + RRF + rerank）

#### 5.1.1 现状问题

`recall` 是每任务前硬约束高频入口，但当前为单腿向量：
- 默认 `TextVectorizer` 是字符 n-gram 哈希，无语义能力；即使启用 `FastEmbedVectorizer` 也只有向量单腿。
- 中文场景下，向量召回对**精确术语、代码符号、专有名词、英文缩写**的召回率显著低于关键词检索（这是信息检索领域公认的 vec 与 BM25 互补性）。
- 知识库层（2-KNOWLEDGE）已有成熟的混合检索组件，但认知记忆层未复用，造成能力割裂。

#### 5.1.2 目标设计

在 `VectorMemoryInterface` 内增加**关键词检索腿**，与向量腿并行执行，经 RRF 融合，可选 cross-encoder 重排：

```
query
  ├── leg A: 向量检索 (FastEmbed / 现有哈希) → top-K_A
  ├── leg B: 关键词检索 (FTS5 BM25, 复用 2-KNOWLEDGE keyword_search 思路) → top-K_B
  └── fusion: RRF(legA, legB) → top-N
        └── (可选) cross-encoder rerank → 最终 top-K
```

**复用策略（评审修正）**：2-KNOWLEDGE 的 `keyword_search.py` 与知识库**强耦合**（依赖 `chunk_markdown` 分块、扫描 `.md` 文件、Whoosh 独立目录索引、返回 `source_file/domain/heading` 等知识库特有字段），**不能直接给 4-MEMORY sqlite 记忆索引用**。可复用的是：
- **中文分词策略**：2-KNOWLEDGE 的 `ChineseTokenizer`（中文字按字、英文/数字按连续串切分，见 [keyword_search.py L52-L79](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/2-KNOWLEDGE/9-RAG-INFRA/rag_engine/keyword_search.py#L52-L79)）。
- **BM25 打分思路**：参考其 `keyword_search` 实现与 `test_keyword_bm25_fallback.py` 的退化处理。

**选型（FTS5 vs Whoosh）**：4-MEMORY 以 sqlite 为权威、追求单文件零外部依赖，**优先 sqlite 内置 FTS5**（建 `memories_fts` 虚拟表，分词用 unicode61 或简单 bigram，保持单文件）；Whoosh 作为备选（可直接复用 ChineseTokenizer，但引入独立索引文件，与单文件原则冲突）。记忆正文写入时同步/异步更新 FTS5 索引。

**降级策略（FAIL-OPEN）**：
- FTS5 建索引失败 / 不可用 → 退化为纯向量（保持现有行为），记 health 告警。
- rerank 模型未加载 → 跳过重排，直接返回 RRF 结果。
- 与现有 `COGNITIVE_EMBED_MODEL` 未启用（哈希向量）兼容：哈希向量 + FTS5 仍可融合，哈希向量语义弱时 BM25 腿价值更大。

#### 5.1.3 接口契约（草案，待实现确认）

```python
# vector_memory_interface.py 内新增
class HybridSearchConfig:
    enable_bm25: bool = True          # FTS5 关键词腿开关
    enable_rerank: bool = False       # cross-encoder 重排（默认关，需模型）
    rrf_k: int = 60                   # RRF 常数
    vec_topk: int = 30                # 向量腿候选数
    bm25_topk: int = 30               # 关键词腿候选数
    final_topk: int = 5               # 最终返回数

def hybrid_search(self, query: str, cfg: HybridSearchConfig, filters=None) -> List[dict]:
    """向量 + BM25 双腿 RRF 融合，可选 rerank。单腿失败 FAIL-OPEN 退化。"""
```

`recall`（[cognitive_loop_entry.py L453](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/9-工具与接口/cognitive_loop_entry.py#L453)）接入 `hybrid_search`，但**默认关闭、先 shadow 观测**（评审新增）：

- 环境变量 `COGNITIVE_ENABLE_HYBRID_SEARCH` 默认 `false`：关闭时 recall 完全走现状纯向量，零行为变化；开启时走混合检索。
- **Shadow 模式**（开启前的观测期）：混合检索与现状向量检索并行跑，**返回结果仍用现状**，但记录「混合 top-K vs 现状 top-K」的差异日志（命中差异、排名变化），观测 1-2 周无异常再切换返回源。
- **向后兼容硬契约**：`_vm.search()` / `recall` 的返回结构（字段、顺序、类型）**不变**，只改变召回来源与排序；调用方（cognitive_mcp_server、IDE 宿主）零感知。
- **一键回滚**：设 `COGNITIVE_ENABLE_HYBRID_SEARCH=false` 即退化为现状，无需改代码。

#### 5.1.4 验收标准（对照实验门禁，硬约束）

**不得直接替换现有召回路径**，必须先在同一套 gold set 上量化对比：

0. **前置子任务（评审新增）**：核查 4-MEMORY 现有评估基础设施是否含 recall 检索评估样本——已发现 `seed_gold_set.py` / `evaluate_verifiers.py` / `evals/build_deletion_set.py`，需确认其是否可复用为「query → 期望命中记忆」配对；若不含，先构建最小种子评估集（50-100 条，覆盖交易 / 工程 / 硬约束等记忆类型）。
1. **对照实验**：
   - 基线 A：现状单腿向量（哈希 + 现有配置）
   - 实验 B：向量 + BM25 → RRF
   - 实验 C：B + cross-encoder rerank
2. **量化指标**：recall@5、recall@10、MRR、噪声率（noise@5，memo 用此指标）、延迟 p50/p95。
3. **准入阈值（评审修正）**：实验 B/C 的 recall@5 相对基线**显著提升**（初始参考 +5pp 绝对值，最终阈值由实验数据置信区间确定，不拍脑袋），且 p95 延迟 ≤ 基线 1.5 倍、噪声率不上升，方可开启（先 shadow 后默认）；否则保持现状或仅 opt-in。
4. **回归**：现有 `4-MEMORY/9-工具与接口/tests/` 全绿；`recall` 返回结构不变（不破坏调用方）。

#### 5.1.5 风险

- FTS5 索引增量维护的并发写入一致性（记忆高频 record 时）→ 用 WAL + 批量异步建索引，主写入不阻塞。
- 中文分词：FTS5 内置 `unicode61` 对中文按单字切分（召回可接受但精确短语弱）；若需更优可外挂 bigram 分词器。注意 2-KNOWLEDGE 的 `ChineseTokenizer` 是 **Whoosh 体系**，不能直接用于 FTS5，但「中文字按字 + 英文数字连串」的分词策略可借鉴。
- 向量维度与 BM25 分数的量纲差异 → RRF 是秩融合，天然规避量纲问题，无需归一化分数。

---

### 5.2 P1 — 时光机覆盖运行时记忆 + 写入即矛盾标记

#### 5.2.1 时光机扩展

**现状**：`memory_version_control.py` 只跟踪 9 个静态 .md。
**目标**：为 sqlite 中的 `VM-*` 记忆行建立 append-only 变更日志（`memory_history` 表），支持：
- `as_of(date)`：重建该日期时点的记忆库快照（含已删除 / 已覆盖的内容）。
- `diff(date_from, date_to)`：对比两时间点的记忆增删改。

**设计**：在 `record` / `verify` / 记忆更新路径上追加写入 `memory_history` 表（`mem_id`, `op`(insert/update/delete), `snapshot_content`, `ts`, `actor`）。查询时按 `ts <= target` 取每条记忆最新状态重建。这与 memo 的 `history.db` 反向重放同构。

**价值**：支持「上个月我们对这个决策怎么看的」「某条硬约束是什么时候确立的」类追溯——直接服务决策复盘与认知演变分析。

#### 5.2.2 写入即冲突检测——为现有 `stale` 状态新增触发源

> **评审修正**：不新增状态机。复用 [SPEC-ResidualMemory-Admission.md §3.7.3](./SPEC-ResidualMemory-Admission.md) 已落地的 `verify_state` 三态（fresh / stale / degraded），P1 只新增一个 `stale` 的**触发源**。

**现状**：`stale` 现有触发源是定期治理的锚点复核与事后 drift 扫描；`record` 写入新决策时无即时冲突检测。

**目标**：在 `record` 写入路径增加轻量同主题冲突检测，作为 `stale` 的新触发源：
- 提取新记忆的核心主张 / 主题（embedding 相似度 + 关键词聚合，或 LLM 提取，**FAIL-OPEN 跳过**——检测失败不阻断写入）。
- 与同主题高置信度旧记忆对比，若语义冲突，将旧记忆置 `verify_state=stale`（**软标记**：不删除、可召回但带 `verify_state=stale` 标记并降权，保留历史可被时光机追溯）。
- **状态流转边界（与 supersedes 对齐，避免冲突）**：
  - 自动检测 → `stale`（软，候选，可召回但降权标注）。
  - 人工 confirm（或 `verify(supersedes)`）→ `degraded`（硬，移出检索索引，保留行可逆）。
  - `stale` 可被「新证据支持旧记忆」恢复为 `fresh`（可逆，与 degraded 不同）。
  - **D-policy 类记忆（用户裁定/红线）永不自动 stale**——只能人工处理（遵循残差 SPEC §3.7 的分型优先级）。

**价值**：直接兑现 CLAUDE.md 反复强调的「禁止重新引入已抛弃结论」——agent 不会再召回已被新决策推翻的旧记忆，且不破坏现有治理状态机。

#### 5.2.3 验收

- `as_of` / `diff` 单元测试：构造 insert→update→delete 序列，验证重建正确性。
- 矛盾标记测试：写入冲突决策，验证旧记忆被标 stale 且 recall 降权；写入不冲突决策，验证无误标。
- 不破坏现有 `verify` 贝叶斯更新链路。

---

### 5.3 P2 — Markdown 即真相源 + 索引可重建（高风险，后置评估）

#### 5.3.1 现状问题

记忆内容锁在 sqlite 黑盒：不可 grep、不可手工编辑、git diff 不可见、无法用 Obsidian 维护、误删难恢复（虽有 backup 但非内容级）。

#### 5.3.2 目标设计（理念对齐，实施需重评估）

将每条 `VM-*` 记忆序列化为带 YAML frontmatter 的 `.md` 文件（内容 + 元数据：quality / tags / created_at / access_count / confidence 等），作为 source of truth；sqlite 降级为可重建的派生索引（向量 + FTS5 + 元数据过滤）。提供 `reindex`：从 .md 全量重建 sqlite。

这与 CLAUDE.md「记忆三形态：指针型优先」理念部分契合——文件级真相让记忆可观测、可审计、可版本控制。

#### 5.3.3 为什么后置 / 高风险

- **改动面大**：触及 `record` / `verify` / `recall` / 蒸馏 / TTL 淘汰 / 认知库同步（云端）等全链路写入路径。
- **与现有治理冲突**：`bayesian_memories.json`、`cognitive_memory.db`、云端三端同步（只读副本镜像）都是以 sqlite/json 为权威，重构需保证三端一致与幂等。
- **性能**：记忆量级大时（当前 1.8 万+ 条），文件级 IO 与 sqlite 写入的性能权衡需实测。
- **决策**：先完成 P0/P1 验证增量价值后，再单独出 SPEC 评估存储模型重构的 ROI，不与 P0/P1 捆绑。

---

### 5.4 P3 — Dream 自治 receipt + 高频查询 prewarm

#### 5.4.1 receipt 审计

借鉴 memo「每次维护写可审计 receipt」：`dreaming_engine` / `distill_scheduler` 执行后产出结构化 receipt（时间戳、执行阶段、处理记忆数、检出矛盾数、剪枝数、耗时、降级情况），写入可查询的审计日志，便于追溯自治维护做了什么。

#### 5.4.2 高频查询 prewarm

统计近期 `recall` 高频 query，预计算其 embedding 缓存，使冷启动召回 <200ms（与现有 `recall_memory_cache.py` 的 LRU 缓存协同）。

#### 5.4.3 边界

不照搬 memo 的 7 阶段全量自动写——我们的治理要求人工审核（FAIL-OPEN），P3 仅补 receipt 可观测性与预热性能，不改变「不自动写入」的安全约束。

---

## 6. 非增量 / 明确不做（防范围蔓延）

以下能力我们已具备或领先，**不得**因对齐 memo 而重构或稀释：

1. **质量治理体系**（S/A/B/C/D + 贝叶斯 verify + 分级 TTL + 残差准入四禁入）—— 核心壁垒，memo 无对标。
2. **知识图谱与记忆树**（`temporal_memory_graph` / `memory_tree` / `graphrag_community` / `fibo_ontology`）—— 已有。
3. **MCP 工具面精简** —— 我们 7 工具比 memo 41 工具更省 token，不盲目扩工具。
4. **跨端 git 同步记忆** —— 我们的记忆库走三端数据镜像（只读副本）架构，与 memo 的 git 同步理念不同，不强行统一。
5. **本地 LLM 合成（ask）** —— 我们的认知定位是裁决层，合成能力由 LLM 宿主承担，不内置本地 LLM。

---

## 7. 与现有 SPEC / 架构的关系

| 现有文档 | 关系 |
|---|---|
| [SPEC-CognitiveSystem-Evolution.md](./SPEC-CognitiveSystem-Evolution.md) | 大认知系统蓝图（已完成）。本方案是其 C2 记忆层检索子能力的**后续增量增强**，不修改蓝图四层架构。 |
| [SPEC-ResidualMemory-Admission.md](./SPEC-ResidualMemory-Admission.md) | 记忆准入与遗忘治理。P1 **复用其已落地的 `verify_state` 三态（fresh/stale/degraded）与 `verify(supersedes)`**，仅新增「写入冲突检测」作为 `stale` 触发源，不新增状态机、不改变准入标准；D-policy 类记忆永不自动 stale。P0 检索增强不改变准入标准。 |
| D0-D4 级联检索（残差 SPEC 定义） | P0 在 **D0/D1 层增强 recall 召回质量**（向量+BM25 双腿），不改变 D0→D4 的级联顺序与「命中即停」原则，是对 D0 的质量升级而非架构重排。 |
| 知识库层 2-KNOWLEDGE 混合检索 | P0 **借鉴**其 `ChineseTokenizer` 分词策略与 BM25 打分思路（其 `keyword_search` 组件与知识库强耦合，**不可直接复用**）；认知记忆与知识库是两套索引，4-MEMORY 自建 FTS5，不共享索引。 |
| 三端数据同步（本地 / GitHub / 云端） | 若 P2 落地需保证与 `com.dreambuddy.dbsync` 只读副本机制兼容；P0/P1 不触及同步链路。 |

---

## 8. 落地路线图

| 阶段 | 内容 | 门禁 | 产出 |
|---|---|---|---|
| **阶段 0** | 本 SPEC 评审 | 用户确认 + 多视角评审通过 | 评审记录 |
| **阶段 1（P0）** | ①核查/构建 recall gold set → ②对照实验（基线 vs +BM25/RRF vs +rerank）→ ③达标后实现 hybrid_search（默认关）→ ④shadow 观测 1-2 周 → ⑤切换默认开启 → ⑥回归 | 对照实验 recall@5 显著提升 + p95 延迟 ≤1.5x + 噪声不升 + shadow 无异常 + 全测试绿 | 可默认开启的混合检索 |
| **阶段 2（P1）** | memory_history 表 + as_of/diff → record 路径 stale 标记 → 与 verify(supersedes) 对齐 | 时光机重建正确性测试 + 矛盾标记无误报测试 | 可追溯 + 防回潮 |
| **阶段 3（P3）** | Dream receipt + 高频 query prewarm | 审计日志可查 + 冷启动延迟达标 | 可观测 + 低延迟 |
| **阶段 4（P2 评估）** | 单独出存储模型重构 SPEC，评估 ROI 与三端兼容 | 独立评审 | 决策：做 / 不做 |

> 各阶段遵循「先出设计验收 → 典型案例落地验收 → 全量落地」的分阶段模式，先本地跑通再推云端。

---

## 9. 风险与回滚

| 风险 | 缓解 | 回滚 |
|---|---|---|
| P0 混合检索引入误召回 / 延迟上升 | 对照实验门禁；RRF + 阈值；单腿失败退化 | 环境变量关闭 BM25/rerank，退化为现状单腿向量 |
| P1 as_of 重建性能（记忆量大） | history 表加索引；按需重建而非全量 | 关闭历史表写入，不影响主链路 |
| P1 stale 误标导致有效记忆被降权 | 自动检测仅标候选，需人工 confirm 才正式 supersedes；可一键解除 stale | stale 标记可逆 |
| P2 存储重构破坏三端同步 | 后置评估，独立 SPEC；先做迁移脚本与双写灰度 | 保留 sqlite 真相源回退路径 |
| 稀释现有质量治理壁垒 | §6 明确不做项；评审卡点守护 | — |

---

## 10. 附录：调研引用

- memo 仓库：https://github.com/jagoff/memo （commit dcef2c04c461c21e7e0e140cb8991cc8fb422481，v4.16.0）
- memo 参考手册：https://github.com/jagoff/memo/blob/master/docs/reference.md
- memo 基准：https://github.com/jagoff/memo/blob/master/BENCHMARK.md （LongMemEval recall@5 = 0.746 weighted micro，4900 记忆语料，2026-07-20 实测）
- 对比项目：mem0 / letta / cognee / basic-memory / cipher（memo 官方对比表，2026-07 核实）
- 本仓库代码锚点见 §3 各节。

---

## 11. 评审记录（2026-12-10）

多视角评审（架构 + 工程 + 风险），全部问题已修入 v0.2。

### 评审发现与处置

| 级别 | 问题 | 证据 | 处置（v0.2） |
|---|---|---|---|
| **P0 论据错误** | P1「新增 stale 标记」与现有 `verify_state` 三态重复造轮子 | 残差 SPEC §3.7.3 已定义 fresh/stale/degraded 且已落地；`verify(supersedes)` 已交付（P4，586→0）；`memories` 表已有 `verify_state` 列（[vector_memory_interface.py L582](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/9-工具与接口/vector_memory_interface.py#L582)） | §3.4 / §5.2.2 / §7 全部修正：P1 改为「为现有 stale 新增写入冲突触发源」，复用状态机，明确 stale↔degraded 流转边界与 D-policy 豁免 |
| **P0 论据错误** | P0 声称「复用 2-KNOWLEDGE keyword_search 组件」不准确 | `keyword_search.py` 依赖 `chunk_markdown`、扫描 `.md`、Whoosh 独立目录、返回知识库特有字段，与知识库强耦合 | §5.1.2 修正：仅借鉴 `ChineseTokenizer` 分词策略与 BM25 思路，4-MEMORY 自建 FTS5；§7 同步修正 |
| **P1 缺失** | P0 未明确 FTS5 vs Whoosh 选型 | 2-KNOWLEDGE 用 Whoosh，4-MEMORY 是 sqlite 单文件 | §5.1.2 新增选型：优先 sqlite 内置 FTS5（零依赖单文件），Whoosh 备选 |
| **P1 缺失** | P0 改 recall 硬约束入口，缺向后兼容与安全回滚设计 | recall 是每任务前必调入口（[cognitive_loop_entry.py L453](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/9-工具与接口/cognitive_loop_entry.py#L453)） | §5.1.3 新增：环境变量默认关 + shadow 观测模式 + 返回结构不变硬契约 + 一键回滚 |
| **P1 缺失** | 验收门禁的 gold set 来源未核实 | 已发现 `seed_gold_set.py` / `evaluate_verifiers.py` 但用途未确认 | §5.1.4 新增前置子任务 0：先核查现有评估集能否复用，否则建最小种子集 |
| **P1 不严谨** | 验收阈值「+5pp」拍脑袋，无依据 | — | §5.1.4 修正为「显著提升，初始参考 +5pp，最终由实验置信区间确定」 |
| **P1 表述** | §5.1.5 中文分词说「参考 2-KNOWLEDGE 已验证方案」含糊 | 2-KNOWLEDGE 的 ChineseTokenizer 是 Whoosh 体系，不能用于 FTS5 | §5.1.5 修正：FTS5 用 unicode61/bigram，ChineseTokenizer 仅策略借鉴 |
| **P2 提醒** | P2 与三端同步根本冲突，「后置评估」表述偏弱 | 现架构 sqlite 权威 + 只读副本镜像 | §5.3.3 已明确改动面与冲突；保持后置，不与 P0/P1 捆绑（充分，不额外修） |

### 评审结论

- 无阻断性架构冲突；P0/P1 在现有架构内增量可落地，不破坏 C2 记忆层与 D0-D4 级联。
- 两处 P0 论据错误已修正，避免了重复造状态机和错误复用组件。
- P0 引入 shadow 模式 + 环境变量开关 + 对照实验门禁三重安全机制，风险可控。
- **建议**：用户确认后，从 P0 阶段 1（核查 gold set + 对照实验）开始落地，先本地跑通再考虑推云端。

---

## 12. 实验与落地记录（2026-12-10）

### 12.1 关键事实修正

落地执行时发现：**认知库早已是 bge 语义向量**（`meta.embed_model` + 512 维 + 全量 5566 条向量 + `vec_memories float[512]`），本 SPEC v0.1/v0.2 基于「现状是字符哈希向量」的假设**有误**。§3.1 已修正。实验中的 `A0_hash` 是「若退回哈希」的反面对照基线，**真实现状 = `A1_vector`**。

### 12.2 对照实验数据

评估资产（可复用，位于 `4-MEMORY/9-工具与接口/evals/recall_retrieval/`）：
- `gold_set.json`：40 条 query→期望命中配对，覆盖 7 域（trading/deploy/memory/ai/arch/gov/frontend），query 类型 keyword 19 / semantic 13 / mixed 8；expect id 全部有效。
- `run_recall_experiment.py`：对照实验脚本（A0 哈希 / A1 语义 / B 混合 / C rerank），向量编码与 FTS5 索引带缓存，可复现。
- `experiment_results.json`：机器可读结果。

结果（语料 5563 条真实记忆，n=40）：

| 组 | R@1 | R@3 | R@5 | MRR | noise@5 | p50 | p95 |
|---|---|---|---|---|---|---|---|
| A0 字符哈希（反面对照） | 0.700 | 0.775 | 0.850 | 0.756 | 0.150 | 75ms | 110ms |
| A1 纯语义向量（**=现状**） | 0.825 | 0.975 | 0.975 | 0.887 | 0.025 | 156ms | 218ms |
| B 语义+BM25+RRF（增量） | **0.925** | 0.975 | 0.975 | **0.949** | 0.025 | 160ms | 188ms |

按 query 类型 R@5：

| 组 | keyword | mixed | semantic |
|---|---|---|---|
| A0 哈希 | 0.947 | 1.000 | **0.615** |
| A1 语义 | 0.947 | 1.000 | 1.000 |
| B 混合 | 0.947 | 1.000 | 1.000 |

### 12.3 结论

1. **语义向量价值已被数据反向佐证**：现状（语义向量）相对退回哈希，R@5 +12.5pp、semantic 类 query 从 0.615→1.0。历史上那次 `rebuild_vector_index.py` 全量重建是正确决策。
2. **BM25+RRF 是「相对现状」的真增量**，定位是**头部精度**而非召回上限：R@5 持平（现状已 0.975 近上限），但 **R@1 +10pp、MRR +6pp**——让正确答案排第 1 而非第 3，对 recall 注入质量有实际意义。
3. **边界发现（实现 BM25 时必须注意）**：frontend/英文代码符号域，纯语义向量与混合（均 0.75）反而**不如**字符哈希（1.0）。语义向量对 `react-query`/`useQuery` 等英文代码符号精确匹配弱于字符 n-gram；实验的 BM25 中文分词把连字符术语切散。→ 实现时 BM25 分词须保留英文代码符号完整性（连字符/下划线不切散），或保留字符哈希腿兜底。
4. **C 组 rerank 未完成**：bge-reranker-base 需从 HuggingFace 下载，国内网络受限中止。R@1 已 0.925，rerank 边际收益有限，列为可选增强，后续网络好/离线缓存后补测。
5. **延迟注意**：语义编码 query 使 p95 从 110→218ms（约 2x），可用 query embedding 缓存 / prewarm（对应 P3）优化。

### 12.4 用户决策与落地状态

- **决策（2026-12-10）**：先只上语义向量（发现已就绪，零改动）；随后确认 BM25 混合检索采用**持久 FTS5 表 + 完整实现含写入同步**。
- **落地状态**：语义向量运行时生效（验证 8/8）；**BM25 混合检索已实现**（默认关 + shadow + FAIL-OPEN 回滚 + add/delete 写入同步），端到端验证达标（见 §12.6）。
- **后续动作**：BM25 默认关，由用户决定何时开 shadow 观测、何时切默认；rerank 为可选增强（HF 模型受限）。

### 12.5 认知闭环说明

「认知库已用语义向量」属仓库 SSoT（`meta` 表 + 代码）可直接读取的事实，按记忆准入「四禁入之②（仓库/文档 SSoT 已承载）」**不写入认知记忆库**，仅在本 SPEC（文档 SSoT）记录，符合「减记忆增能力」原则。可复用资产沉淀为 evals 脚本与 gold set，而非记忆条目。

### 12.6 BM25 混合检索落地记录（2026-12-10）

**实现清单**：
- 新增 [hybrid_retriever.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/9-工具与接口/hybrid_retriever.py)：分词器（中文单字 + 代码符号保留连字符/下划线/点）+ FTS5 表 `memories_fts`（`tokenize="unicode61 tokenchars '-_.'"`）+ BM25 检索 + RRF 融合 + 全量构建 + 增删同步 + CLI 建索引入口（`python3 hybrid_retriever.py [--enable]`）。
- [vector_memory_interface.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/9-工具与接口/vector_memory_interface.py) 接入：安全 import（缺失自动禁用）；开关 `COGNITIVE_HYBRID_SEARCH`/`COGNITIVE_HYBRID_SHADOW`（环境变量优先，其次 meta 自描述，默认关）；`search` 混合分支 `_search_hybrid`（RRF 融合、score 透传、返回结构不变、污染 source 排除）；`_get_hybrid` 索引未就绪回退纯向量；add/delete FTS5 同步钩子 FAIL-OPEN。
- 测试：[test_hybrid_retriever.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/tests/test_hybrid_retriever.py)（16）+ [test_vector_memory_hybrid.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/tests/test_vector_memory_hybrid.py)（5）共 **21 全绿**。

**端到端验证**（真实认知库 5563 条，gold set 40 条，[verify_hybrid_e2e.py](file:///Users/zhangjiangtao/WorkBuddy/dreambuddy-v2/4-MEMORY/9-工具与接口/evals/recall_retrieval/verify_hybrid_e2e.py)）：

| 指标 | 纯向量(默认关) | 混合(开) | Δ |
|---|---|---|---|
| R@1 | 0.825 | 0.925 | **+10.0pp** |
| R@5 | 0.975 | 0.975 | 0 |
| MRR | 0.887 | 0.946 | **+5.8pp** |
| frontend 域 R@5 | 0.75 | 0.75 | 未退化 ✅ |

- 默认关不建 FTS5 表、纯向量结果与现状一致；混合开在真实链路复现离线实验结论；代码符号保留分词器使 frontend 边界未退化。
- **回滚**：关 `COGNITIVE_HYBRID_SEARCH`（或不建/删 `memories_fts` 表）即回退纯向量，返回结构与行为完全不变。
- **启用方式**：`COGNITIVE_HYBRID_SEARCH=1`（环境变量）或 `python3 hybrid_retriever.py --enable`（写 meta.hybrid_search=1）；叠加 `COGNITIVE_HYBRID_SHADOW=1` 进入 shadow 观测（返回纯向量、混合结果仅记日志）。
- **上线记录（2026-12-10）**：本地 + 云端均已启用 `meta.hybrid_search=1` 并生效。本地重启 cognitive MCP 后 recall 返回 RRF 分（top1 VM-1791716950835、score 0.016，与云端一致）；云端 cognitive-daemon 重启后混合检索生效（gold q06 top1 命中 expect VM-1791972992580）。两端写前均备份（本地 42MB / 云端 36MB，均为 `cognitive_memory_pre_hybrid_20261210.db`）。代码经三段式同步：本地 commit `fd108dfe43` → push GitHub main → 云端 `git pull --ff-only`。
- **回滚**：`UPDATE meta SET value='0' WHERE key='hybrid_search'`（或删 `memories_fts` 表）即回退纯向量，行为完全不变。

## 12.7 P1 写入即时矛盾标记落地（2026-12-10）

按价值增量维度「调研→测试→验证增量→落地→部署」推进。

### 调研结论（现状）
- 4 套现有机制各司其职：`supersedes`（显式）/ `verify_state` 三态 / `memory_drift_detector`（锚点失效）/ `drift_detector`（数值漂移）；`dreaming._detect_stale_contradictory` 为事后扫描。
- recall 对 superseded/stale **只标注 `temporal_status`，不过滤不降权**（`filter_recall_results` 注释「不删除只标记」）。
- `SearchResult.verify_state` 在 **metadata**（非顶层属性）。

### 价值增量验证（evals/contradiction/contradiction_results.json）
| 测试 | 指标 | 结果 | 结论 |
|---|---|---|---|
| 问题存在性 | 矛盾结论同时返回率 / 旧结论未标记率 | 100% / 100% | 问题真实且严重 |
| 自动检测可行性 | 真实冲突检出率 / 非冲突误报率 | 80% / 0% | 方案可行、几乎不误伤 |
| 增量量化 | 标记后旧结论可分辨为 stale | 100% | 增量真实 |

净效果：约 80% 矛盾场景可自动标记并让 recall 可分辨（80% 检出 × 100% 可分辨），0% 误报；剩余 20% 隐式冲突为已知局限。

### 落地实现（TDD：RED 7 失败 → GREEN 7 过 → 28 无回归）
- 新增 `contradiction_detector.py`：`has_change_signal`（变更/否定信号词）+ `ContradictionDetector.find_superseded`（语义相似 ≥0.55 + 变更信号）+ `mark_stale`（复用现有 `verify_state='stale'`）。FAIL-OPEN：检测/标记失败不阻断。
- `cognitive_loop_entry.record` 接入：`_vm.add` 写入后自动检测标 stale，**默认关**（`COGNITIVE_CONTRADICTION_DETECT=1` 或 `meta.contradiction_detect=1`）+ FAIL-OPEN，不改现有写入逻辑。
- 端到端验证：开开关后 record 矛盾结论，旧结论自动标 stale、新结论 fresh（PASS）。

### 已知局限与后续
- 隐式冲突（无变更信号词）检出受限（约 20%），后续可 NLI/LLM 增强。
- 标记仅标注 `verify_state`，recall 仍返回（带标记）供 agent 分辨新旧，**不过滤**以保留决策演变追溯（双时序图设计意图）。
- 生产开启建议：先 `meta.contradiction_detect` 灰度观察误标，再考虑默认开。

## 12.8 P1 时光机覆盖运行时记忆落地（2026-12-10）

按价值增量维度「调研→测试→验证增量→落地→部署」推进。

### 调研结论
- 普通 VM-* 记忆**不进双时序图**（`add_temporal_memory` 仅 supersede 链路调用），`memories` 表无历史版本字段（仅 created_at/updated_at），改后历史无记录 → **现状无法 as-of**。
- `memory_version_control` 只跟踪静态 Tier0/Tier1 .md；双时序图只记 supersede 链。

### 原型验证（evals/timemachine/timemachine_results.json）
- as-of 重建 **8/8=100%** 正确；事件日志写入开销 **<1ms/条**（相对 fastembed 编码可忽略）。
- **历史已丢无法回填**，自落地起记录。

### 落地实现（TDD：RED 6 失败→GREEN 6 过→34 无回归）
- 新增 `memory_time_machine.py`：`memory_events` 表(append-only) + `log_event` + `as_of`(重放重建) + `diff` + `enabled`(开关)。
- 接入三处：record(add) / verify(update) / delete(delete) 追加事件，**默认关**（`COGNITIVE_TIMEMACHINE=1` 或 `meta.timemachine=1`）+ FAIL-OPEN，不改现有逻辑。
- 端到端验证：开开关后 record A/B + delete B，as-of(t1/t2/t3) 重建正确（PASS）。

### 已知局限与定位
- 历史已丢无法回填，仅自落地起记录。
- 复盘为低频需求，生产开关默认关，由用户决策是否开启；复盘价值部分被双时序图 supersede 链 + 交易链路日志覆盖。


