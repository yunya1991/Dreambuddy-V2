# SPEC-54e L1 对话式联想推荐（追问去重 + 下一跳 + L2 升级）

- 版本：v0.4（2026-12-01，v0.3 + 深度文章联想维度 + 核心观点两档；用户已确认方案 C）
- 状态：v0.1–v0.4 已评审（§十一）；P0.5 已落地，待验收
- 关联：SPEC-54（能力聚合层 / §14 MERS / §15 Discovery）、SPEC-54d（卡片动态推荐）、SPEC-41-L1 新闻意图检索、`48-涌现架构`（ASIL D2/D3 闭环 + D1 深度文章三层解构）、`18-数据获取中心`（深度文章事件与正文主库）
- 涉及模块：`54-L1架构能力聚合层`、`3.1-FRONTEND`、`39-金融语义蒸馏系统`（只读制品）、`18-数据获取中心`（只读事件/正文）、`48-涌现架构`（只 import F3）

## §0 Executive Summary

当前 L1 答案末尾固定打印 4 条追问（价格回显 / 龙头对照 / 相关性指标 / 延续性强度），
不区分会话上下文与已问能力，导致「刚问完延续性，下一轮仍推荐延续性」。
本 SPEC 将其升级为**确定性、可解释、无幻觉的会话级联想推荐**：

1. 候选人不再是 4 条固定文案，而是「能力 × 实体 × 维度」候选池（含新闻、基本面、事件、指标序列）；
2. 以会话内 `asked` 集合去重，当前能力与已问能力不再出现；
3. 用「相关性 × 数据可用性 × 新颖度」确定性打分 + MMR 重排，最多 3 条；
4. 结构化 `suggestions` 下发，前端渲染为可点击 chip；文本列表仅作兜底；
5. LLM 不进入「选哪条」的决策路径，只允许在 P1 做文案润色（默认关闭）；
6. **再进一步：L1 答不出来时推荐升级 L2（大模型），并把缺口回流给 `48-涌现架构`**——
   形成「联想推荐 → 能力缺口 → D2/D3 涌现新能力 → 下次 L1 可直答」的闭环。
7. **v0.3 追加：对 16 个成熟项目/范式做逐项评估与源码级逆向解析**，产出继承清单
   （继承 3 / 部分继承 9 / 延后 1 / 拒绝 3），并规定「继承必须过消融 + 黄金集」的验证门槛（§3.4–§3.8）。
8. **v0.4 追加：新增「深度文章」联想维度（`deep_article`）**，复用同一套 RRF+MMR 与 chip 链路；
   新增确定性 L1 执行器 `exec_deep_article_search`（联想 chip 与直接提问共用同一执行器）。
   **定位（2026-12-01 用户裁决）**：文章内容只做**信息展示与参考**，默认给**多篇不同观点**提供思考维度；
   **不用于训练、不写入任何库、不作为推理/交易证据**。分工是「文章提供多种路径，涌现架构提供最优路径」。
   单篇结构化主张（F3）仅作展示标签、可关闭；自然语言摘要仅在用户点击后走 L2（详见 §4.9）。

### 0.1 关键决策（ADR）

| 编号 | 决策 | 理由 |
|---|---|---|
| ADR-1 | 不引入序列推荐模型（GRU4Rec/SASRec/SR-GNN） | 会话仅 3–5 跳、候选 ≤24、无日志；复现研究显示简单启发式常优于神经模型 |
| ADR-2 | 不引入向量库 / ANN / 双塔召回 | 候选规模是十级，穷举成本远低于维护成本 |
| ADR-3 | 会话状态用确定性集合 `asked`，不用 LLM 推断 | 可复现、可测试；避免「模型觉得你问过」 |
| ADR-4 | 候选生成走「能力-实体邻接图」；相关性可用性以 MERS 注册表 `status` 为准 | 与 §14 MERS 对齐口径，不新建关系强度；注意 `l1agg/mers.py:4` 明确「不开放 L1 推荐出口」，本 SPEC 只读注册表、不复用其打分 |
| ADR-5 | 可用性门控先于排序 | 「推荐了但答不出来」比少推荐更伤体验；禁止推荐不可执行项 |
| ADR-6 | 建议走结构化字段，答案正文口径不变 | 降低回归面；前端可渲染 chip，其他消费方不受影响 |
| ADR-7 | Bandit 只在 P2 做「坑位重排」，默认关闭 | 无点击日志冷启动，先验不稳会放大噪声 |
| ADR-8 | L1 答不出来时**推荐** L2，但不自动切换 | 大模型有成本/隐私/不确定性；必须用户显式点击 |
| ADR-9 | 升级缺口 append-only 聚合，直接写入 `48-涌现架构` gap 流 | 单一事实源；同缺口 `count` 聚合，≥2 次升级为工具增强任务 |
| ADR-10 | 多路信号用 **RRF（k=60）** 融合，不用加权求和 | 三路信号量纲不同且无标注可校准；RRF 只依赖名次、无参数需调，Cormack 2009 实测 MAP 提升 4–5%（p≈0.008） |
| ADR-11 | 维度稀有度用 **IDF** 降权，热门维度（price）不再霸榜 | 与 ES MLT 的 `min_doc_freq/max_doc_freq` 同一动机：抑制「到处都是」的词/维度 |
| ADR-12 | 图邻接用 **α^hop 衰减（α=0.7，hop≤2）**，不做随机游走/PPR | 无点击图可游走；hitting-time/PPR 的前提（query-click 二部图）在本系统不存在 |
| ADR-13 | 拒绝 ANN（faiss/milvus）与 DPP，P0 用穷举 + MMR | 候选 ≤24、查询量级 10³，Faiss 官方指引明确「少量查询用 Flat 精确检索」；DPP 在 K=3 时收益不抵实现与解释成本 |
| ADR-14 | `deep_article` 作为第 10 个联想维度（现有 8 基础维 + prediction_market = 9），复用 RRF+MMR，不新建排序器 | 候选规模仍 ≤24，避免双实现漂移；新维度自动参与维度 IDF |
| ADR-15 | 深度文章事实源唯一为 `18/.../data_center/events/{events,bodies}.jsonl` | 单一事实源；**禁止**读 `backfill/` 目录，避免训练侧语料与运行时口径分叉 |
| ADR-16 | 深度判定 `subtype=="article"` 优先、`content_len>=800` 兜底，不引入 LLM 分类 | 采集器已显式标注 `subtype`（wallstreetcn `/articles`）；规则可复现、零 token |
| ADR-17 | 核心观点定位为**展示性参考**：默认给多篇文章的不同观点；F3 单篇主张仅作展示标签（可关闭），自然语言摘要必须用户点击触发 L2 | 主链路零模型调用、可审计；展示内容不构成推理证据，成本/隐私由用户显式承担 |
| ADR-18 | v0.4 按**实体命中**生成 `deep_article` 候选，不按 sector 外推；BTC/ETH 可由 `symbols` 命中 | 与 ADR-5「不推荐不可执行项」一致：实体无深度文章时不生成候选 |
| ADR-19 | 深度文章为**只读展示层**：不用于训练、不写入任何库（含认知库/案例库）、不作为推理或交易信号输入 | 2026-12-01 用户裁决；与 D1「文章不入推理链路」不冲突——展示不是推理；文章提供多路径，涌现架构提供最优路径 |

### 0.2 不做什么

- 不做用户画像/长期兴趣建模（无账号级行为数据）；
- 不做新闻/研报的语义召回重排（新闻能力内部已有检索口径，本 SPEC 只做「是否推荐去看」）；
- 不改变 L1 答案的统计口径与措辞模板；
- 不新增写操作、不写库、不产生交易信号。

---

## §一、背景与现状（已核验）

### 1.1 现有链路

| 层 | 位置 | 现状 |
|---|---|---|
| 追问生成 | `54-L1架构能力聚合层/l1agg/hooks.py` `build_hooks()` | 固定 4 项，入参只有 `symbol/at_day/subject`，无会话状态 |
| 文案拼接 | `hooks.py` `format_hooks()` | 无条件追加「您还可以继续问」4 行文本 |
| 挂载点 | `3.1-FRONTEND/scripts/data_query_executor.py` `_attach_hooks()` | 价格/龙头/相关性/延续性/指标序列等答案尾部均挂载；延续性答案自身也挂载延续性 |
| L1 入口 | `3.1-FRONTEND/scripts/l1_route_signal.py` | 仅把 `intent + message` 交给执行器，不传会话历史 |
| 服务端透传 | `src/app/api/agent/chat/route.ts` `tryL1Direct()` | 只取 `answer` 文本，`data.hooks` 被丢弃 |
| 前端渲染 | `AgentChatPanel.tsx` | L1 直答纯文本；`ChatPanel.tsx:196-200` **已消费** `d.suggestions`（`l1Suggestions`），但后端从不产出该字段，链路空转 |

### 1.2 根因

1. **无状态模板**：追问集合与「本轮问的是什么、此前问过什么」无关；
2. **无当前能力排除**：生成时不知道 `current_intent`；
3. **无可用性门控**：不检查新闻制品/相关性注册表是否 ready；
4. **结构化能力被丢弃**：执行器已返回 `data.hooks`，但 Agent 工作台只拿到文本，无法做 chip 与埋点。

### 1.3 能力盘点（可用于联想的数据资产）

| 资产 | 事实来源 | 可用于下一跳的字段 |
|---|---|---|
| 能力注册表 98 条（含 `chart_spec`）；manifest 内 47 个不同 `intent` 字符串 | `54/capability_manifest.yaml`（`grep '^\\s*-\\s*id:'` 计 98） | `id / intent / data_scope / min_n / executor` |
| 关系能力 | `l1agg/relations.py` | `top_correlated.topk[].label/metric_name`、`leader_gap.peer`、`persistence_strength.strength/sample_n` |
| 价格回显 | `l1agg/price_echo.py` | `at_day / anchor / change.pct` |
| MERS 关系注册表 | `54/data/relationship_registry.db`（§14.5） | `target/metric/method/rank_ic/n/status/eval_at/data_version` |
| 新闻 24h | `39/hot_news.json` | `generated_at / window_h / top[] / clusters[]` |
| 新闻 30d | `39/news_digest.json` | `generated_at / window_days / items[].symbols|topics|event_type|importance|sentiment` |
| 深度文章 | `18-数据获取中心/data_center/events/events.jsonl` + `bodies.jsonl` | `subtype=article`（wallstreetcn 深度）、`content_len`、`title/source/source_url/event_time`、`body_ref→content_text` |
| 核心观点（涌现） | `18/.../processing/factor_extractor.py` F3 | `dominant_factor / dominant_dimension / direction / horizon / confidence_in_text / supporting_factors / opposing_factors / evidence_spans`（结构化，非自然语言） |
| 卡片推荐 | `artifacts/cards/recommendation.json`（SPEC-54d） | `rule_id / wilson5 / wilson20 / n` |
| L1 执行器 | `data_query_executor.py` + `l1_route_signal.py` | 19 个可执行意图（含 `event_listing` 新闻检索） |

结论：**联想所需的实体与数据都在本地，缺口只有「状态、候选生成、可用性、排序、呈现」五件事。**

---

## §二、目标与非目标

### 2.1 目标

| 编号 | 目标 | 可验证结果 |
|---|---|---|
| G1 | 同一会话内同一实体不重复推荐已问能力 | 连续两轮不出现同一 `(intent, entity)` |
| G2 | 能基于本轮结果产生「下一跳」联想 | 延续性答案后出现新闻/相关性/事件类候选 |
| G3 | 推荐必须可执行 | 每条建议的 query 由 L1 执行器返回非 degraded |
| G4 | 推荐确定可复现 | 相同输入 → 相同 3 条（字节级一致） |
| G5 | 前端可点击 | chip 点击后按普通消息重发并重新走 L1 门控 |

### 2.2 非目标

- 不做个性化长期兴趣、不做跨用户协同过滤；
- 不做自然语言自由生成问法（P1 可选润色，默认关闭）；
- 不做推荐效果自动优化（P2 才允许 bandit，且需日志门槛）。

---

## §三、行业调研与选型

### 3.1 传统成熟工程做法

| 系统/范式 | 核心做法 | 对本项目的启示 |
|---|---|---|
| Amazon item-to-item CF | 共现矩阵离线计算相似品 | 无行为日志时不可用；仅当有曝光/点击后作为 P2 输入 |
| YouTube 两阶段 | 候选生成 → 排序 | 候选生成对我们退化为「能力×实体笛卡尔积」，排序保留 |
| Airbnb / LinkedIn 相关推荐 | 图邻接 + 业务规则 + 少量特征 | **最契合**：资产→赛道→龙头→指标→事件 的邻接图 |
| Google/Bing related searches | 查询共现 / 会话共点击 / 语义相似 | 无日志时只能退化为「图谱 + 文本相似」 |
| Elasticsearch More Like This | 倒排文本近邻 | 适合新闻能力内部召回，不适合跨能力决策 |
| 推荐系统四段漏斗 | 召回→粗排→精排→重排 | 8–24 候选场景只保留**重排**（去重/多样性/坑位） |
| MMR | `score − λ·max_sim(已选)` 保证多样性 | 直接用于「去重 + 维度分散」 |

### 3.2 GitHub 成熟项目（可借鉴点）

| 仓库 | 定位 | 借鉴方式 |
|---|---|---|
| `recommenders-team/recommenders`（原 Microsoft，LF AI&Data） | 推荐最佳实践与评估工具 | 借用评估切分/基线思想，不用其模型 |
| `RUCAIBox/RecBole` | 统一推荐实验库 | 后续做离线对比实验的脚手架 |
| `tensorflow/recommenders` | Two-tower 召回 | 仅当实体规模上千再考虑 |
| `benfred/implicit` | ALS/BPR | 有行为日志后做 i2i |
| `facebookresearch/faiss` / `milvus-io/milvus` | 向量检索 | 后期语义召回 |
| `alibaba/EasyRec`(TorchEasyRec) / `PaddlePaddle/PaddleRec` | 中文生态推荐模型集 | 参考工程组织，不引入依赖 |
| `pytorch/torchrec` | 大规模稀疏训练 | 明确过度设计，不采用 |

### 3.3 关键结论

1. 无日志 + 小候选 + 短会话 ⇒ **不要上序列模型/协同过滤**；规则 + 图谱 + 名次融合是当前最优基线。
2. 重排（去重/多样性/坑位上限）才是本场景的核心，正好对应现状缺口。
3. Bandit 只做 P2 的坑位微调，需 ≥1000 次曝光后再启用；先验来自 P0 分数。
4. LLM 只做「把结构化候选写成一句话」，不得决定候选集合。
5. 「继承」的对象是**排序与评估方法**，不是模型：MMR/RRF/IDF/跳数衰减可确定复现；任何学习型召回都要有交互日志才成立（§3.4 已逐项给出反证）。

> 调研来源见附录 A。

### 3.4 逐项目评估矩阵（v0.3 新增）

**评估口径**：机制（逆向要点）→ 一手证据（官方源码/文档/论文，可复核）→ 与本场景适配性 → 继承方式 → 验证方法 → 结论。
结论只有四种：**继承**（可直接落地）、**部分继承**（只取形态/公式/阈值）、**延后**（有条件触发）、**拒绝**（给出反证）。

**规模账（决定一切的前提）**：Amazon 商品百万级、YouTube 视频十亿级、Airbnb 房源百万级；本系统 `capability_manifest.yaml` 98 条能力（manifest 内 47 个不同 `intent` 字符串，与 19 个 L1 可执行意图**不是同一枚举**，不可混用），维度 8 个，单会话实体 1–3 个 ⇒ **候选池 ≤24，全组合 98×8=784**。
任何「离线训练 / ANN / 分布式」方案在这里都比穷举贵 3–6 个数量级，故默认拒绝，只吸收「排序与评估」层。

| # | 项目/范式 | 机制（逆向要点） | 一手证据（可复核锚点） | 适配性 | 继承方式 | 验证方法 | 结论 |
|---|---|---|---|---|---|---|---|
| 1 | Amazon item-to-item CF | 商品向量维度=购买过它的用户；**离线**构建 similar-items 表；在线只查表；最坏 O(N²M)，实际 O(NM) | Linden/Smith/York, *IEEE Internet Computing* 2003，§Recommendation Algorithms / §Item-to-Item CF（余弦公式、复杂度段落） | 低（无购买日志）；但「离线表 + 在线查表」形态可借 | 只借**形态**：候选邻接在内存一次性构建（784 条边），不持久化；cosine 算法本身拒绝 | 邻接构建 O(98×8) 耗时；在线零 I/O 查表 | **部分继承** |
| 2 | YouTube 两阶段 | 候选生成与排序是两个独立模型，先召回再精排 | Covington et al., RecSys 2016 摘要原文："split according to the classic two-stage information retrieval dichotomy" | 高 | `generate_candidates()` / `rank_candidates()` 两个纯函数强分离，候选上限 24 | 两函数分别单测；候选集不含不可执行项 | **继承**（接口形态） |
| 3 | Airbnb / LinkedIn 图邻接 | 实体图为骨架，1–2 跳扩展候选，再叠业务规则与少量特征 | Airbnb *Listing Embeddings*（KDD 2018 工程博客）、LinkedIn *People You May Know* 工程博客（**次级证据，未取原文，仅作方向参考**） | 中（资产→赛道→龙头→指标→事件天然成图，但无 embedding 与行为特征） | 三类节点（asset/metric/event）+ 1 跳 0.7、2 跳 0.49，禁止无关联跨资产 | 跳数分布统计；1 跳占比 ≥80% | **部分继承**（仅结构） |
| 4 | Google/Bing related searches | query-click 二部图上随机游走，按 hitting time 排序；论文称「无需扭曲启发式与重调参」即可保证语义一致性 | Mei et al., CIKM 2008《Query suggestion using hitting time》摘要 + 第三方综述转述 | 低（本系统**没有** query-click 图） | 只借「多跳邻接 + 名次」思想；随机游走/hitting time/PPR **拒绝**（前提不成立） | —（不可验证，故不落地） | **部分继承**（思想）/ 拒绝（算法） |
| 5 | Elasticsearch More Like This | 选代表性 term 组 query；`max_query_terms=25`、`min_term_freq=2`、`min_doc_freq=5`、`max_doc_freq=∞`、`minimum_should_match="30%"` | Elastic 官方文档 *more_like_this query* §Parameters（已抓取，默认值逐项核对） | 中 | 阈值语义映射：`max_query_terms`→`limit=3`；`min_doc_freq`→维度需在 ≥1 个可用实体上成立；`minimum_should_match`→3 条中至少 1 条来自本轮结果派生 | 每条建议标注来源边（基础/派生），派生占比 ≥1/3 | **部分继承**（阈值口径） |
| 6 | 推荐四段漏斗 | 召回→粗排→精排→重排；重排做多样性/坑位 | Slate-Aware Ranking（arXiv:2302.12427）；工业界通用范式 | 中 | 只保留**重排**；候选 24 直接进重排，跳过粗排/精排 | 重排后维度数 ≥2 | **部分继承** |
| 7 | MMR | `MMR = argmax_{di∈R\S}[λ·Sim1(di,q) − (1−λ)·max_{dj∈S}Sim2(di,dj)]`；λ=1 退化为纯相关，λ=0 退化为纯多样性 | Carbonell & Goldstein, SIGIR 1998；公式转录见 arXiv:2407.04573、arXiv:2211.10808（λ 语义说明） | 高 | λ=0.7；`Sim2` 定义在 `dimension/intent/entity` 三元上（见 §3.6） | 消融 A6/A7：多样性 vs NDCG | **继承** |
| 8 | DPP（greedy MAP） | 用行列式点过程做集合级多样性，贪心 MAP + 增量分解加速 | Chen/Zhang/Zhou, arXiv:1709.05135（NeurIPS 2018）摘要 | 中 | K=3 时 MMR 已够；DPP 需核矩阵与 Cholesky 增量更新，解释与审计成本高 | 仅当 MMR 后维度数仍 <2 的会话 >20% 时再评估 | **延后** |
| 9 | RRF | `RRF(d)=Σ_r 1/(k+r(d))`，k=60；只依赖名次、不依赖分数量纲；实测 MAP 提升 4–5% | Cormack/Clarke/Büttcher, SIGIR 2009，§1 公式 + 表 1（k=50–80 平稳，p≈0.008） | 高（三路异构信号无标注可校准） | 作为基础分融合器：relevance / availability / novelty 三路名次融合（见 §3.6） | 消融 A5：RRF vs 线性加权 | **继承** |
| 10 | recommenders-team/recommenders | 五任务最佳实践：prepare / model / **evaluate** / optimize / operationalize；提供评估与切分工具 | 仓库 README §Introduction（"five key tasks"） | 中 | 只借评估协议：黄金会话切分、基线对比、覆盖率 | 见 §3.7 指标表 | **部分继承**（仅评估协议） |
| 11 | RecBole | 统一的 Top-K 指标 numpy 实现：Hit / MRR / MAP / Recall / NDCG / Precision / GAUC | `recbole/evaluator/metrics.py`（master @2026-11-30 抓取；以类名定位：`class MRR/MAP/Recall/NDCG/Precision`，**不引用易漂移的行号**） | 高 | NDCG@K / MRR / MAP / Recall 公式原样复用到评估脚本 | 与 RecBole 实现对拍（同输入同输出） | **继承**（公式） |
| 12 | TensorFlow Recommenders | Two-tower 召回 + `FactorizedTopK` **全库**评估（不采样负例） | 仓库 README quickstart（`tfrs.metrics.FactorizedTopK`） | 中 | 只借评估口径：对**完整候选池**打分排序，不做负采样 | 评估脚本断言候选池大小=生成器输出 | **部分继承**（评估口径） |
| 13 | implicit | ALS / BPR / Logistic MF / item-item cosine·TFIDF·BM25 | 仓库 README §算法清单 | 低（无 user-item 交互） | 只借 TF-IDF/BM25 的**稀有度加权**思想 → 维度 IDF（见 §3.6） | 消融 A4：IDF 开/关 | **部分继承**（IDF），模型拒绝 |
| 14 | faiss / milvus | ANN 索引选型；官方指引：查询仅 10³–10⁴ 时「直接计算（Flat）最划算」，HNSW 适合小数据但要全内存 | Faiss wiki *Guidelines to choose an index* §"Will you perform few searches?" | 低 | 不引入；候选 24 直接线性扫描 | 触发条件：候选 >10⁴ 且 p95 >50ms 再评估 | **拒绝** |
| 15 | EasyRec / PaddleRec | 召回（match）/ 排序（rank）/ 多任务（multitask）三层工程结构 + 配置化模型库 | EasyRec README（candidate generation / scoring / multi-task）；PaddleRec README_CN 目录结构 | 中（工程组织） | 只借三层命名与「配置驱动」用于目录/文档，不引入任何依赖 | 文档结构评审 | **部分继承**（结构） |
| 16 | torchrec | 大规模稀疏 embedding 分片 + 模型并行训练 | 官方仓库定位（大规模模型并行） | 极低 | 无 | — | **拒绝** |

**矩阵结论**：16 项中 **继承 3**（YouTube 两阶段 / MMR / RRF）、**部分继承 9**（Amazon 形态、图邻接结构、MLT 阈值、四段漏斗、recommenders 评估协议、RecBole 公式、TF Recommenders 全库评估、implicit 的 IDF、EasyRec/PaddleRec 结构）、**延后 1**（DPP）、**拒绝 3**（随机游走/hitting time、ANN/faiss/milvus、torchrec）。
「继承」只发生在**排序与评估**层；所有学习型召回/训练/向量库一律不进入本系统运行时。

### 3.5 逆向解析：可继承的公式与接口（v0.3 新增）

> 原则：只复用**可确定性复现**的部分；每条给出出处与在本仓库的落点。

**R1 MMR（继承，λ=0.7）**

```
MMR = argmax_{d_i ∈ R\S} [ λ·Sim1(d_i, q) − (1−λ)·max_{d_j ∈ S} Sim2(d_i, d_j) ]
```

- `Sim1` = 归一化后的 RRF 基础分（§3.6 Stage 2）；
- `Sim2` 取值：同 dimension=1.0、同 intent=0.8、同 entity=0.3、其余 0；
- 出处：Carbonell & Goldstein 1998；λ 语义（1=纯相关、0=纯多样性）见 arXiv:2211.10808。

**R2 RRF（继承，k=60）**

```
base(c) = Σ_{r ∈ {rel, avail, nov}} 1 / (60 + rank_r(c))
```

- 只依赖名次，三路信号量纲不一致也不需要校准；
- 出处：Cormack 2009 §1；k 在 50–80 区间 MAP 平坦（表 1），取 60。

**R3 图跳数衰减（继承，α=0.7，hop≤2）**

```
relevance(c) = α^hop,  hop ∈ {0,1,2}  →  1.0 / 0.7 / 0.49
```

- hop>2 不生成候选（避免跨赛道乱联想）；
- 出处：Airbnb/LinkedIn 图邻接实践的简化（无 embedding，仅结构）。

**R4 维度 IDF（继承，来自 implicit 的 TF-IDF/BM25 思想）**

```
idf(d) = ln(1 + N / n_d)          # N=候选总数，n_d=该维度候选数
idf_norm(d) = idf(d) / max_{d'} idf(d')
```

- 目的：抑制「每个资产都有 price」导致的 price 霸榜，等价于 MLT 的 `max_doc_freq`；
- 退化安全：当所有维度各 1 条时 `idf_norm≡1`，不影响排序。

**R5 两阶段接口（继承 YouTube）**

```python
def generate_candidates(*, symbol: str, current: dict, derived: dict,
                        availability: dict) -> list[dict]: ...   # 纯函数，无 I/O
def rank_candidates(cands: list[dict], *, asked: set[tuple],
                    limit: int = 3, lam: float = 0.7) -> list[dict]: ...
```

- `generate_candidates` 只做邻接扩展 + 可用性过滤；`rank_candidates` 只做 RRF + MMR + 配额；
- 两函数均不读时钟/网络/数据库，时间与可用性由调用方注入（保证字节级可复现）。

**R6 可用性阈值映射（继承 MLT 口径）**

| MLT 参数 | 本系统对应 | 取值 |
|---|---|---|
| `max_query_terms` | 建议条数上限 | 3 |
| `min_term_freq` | 维度最小样本 | 沿用各能力 `min_n`（price/compare 30，correlation 120，persistence 样本非空） |
| `min_doc_freq` | 维度需成立的实体数 | ≥1（当前资产） |
| `max_doc_freq` | 过热维度抑制 | 由 R4 IDF 承担，不硬截断 |
| `minimum_should_match` | 结果派生边最少条数 | 3 条中 ≥1 条 |

**R7 离线评估指标（继承 RecBole 公式）**

```
NDCG@K = (1/|U|) Σ_u [ (Σ_{i=1..K} δ(i∈R(u)) / log2(i+1)) / (Σ_{i=1..min(|R(u)|,K)} 1/log2(i+1)) ]
MRR@K  = (1/|U|) Σ_u 1/rank_u*
MAP@K  = (1/|U|) Σ_u (1/min(|R̂(u)|,K)) Σ_j I(R̂_j∈R(u))·Precision@j
Recall@K = (1/|U|) Σ_u |R̂(u)∩R(u)| / |R(u)|
Hit@K  = (1/|U|) Σ_u δ(R̂(u)∩R(u) ≠ ∅)
```

- 注意 MAP 的分母是 `min(|R̂(u)|, K)` 而非 `|R(u)|`（RecBole 源码注释明确说明，避免推荐条数不足时被不公平压制）。

**R8 全候选池评估（继承 TF Recommenders）**

- 评估时对**完整候选池**排序，不做负采样；候选池大小写入报告，防止「池子变小 → 指标虚高」。

**R9 小样本置信下界（复用本仓库既有实现，不新写）**

- `l1agg/mers.py:46 wilson_lower_bound(successes, n, z=1.96)` 已实现并有基准测试（`tests/test_mers.py:271-280`）；
- 用途：**只作为可用性门控降级判据**——`avail_conf = wilson_lower_bound(窗口内有观测天数, 窗口天数)`，`avail_conf < 0.5` 时把该维度判为 `stale`；**不乘进名次分**（否则 ready 低样本会被 stale 高样本反超，且名次随天数漂移）；
- 纪律：禁止在 `suggest.py` 复制一份实现，必须 import 复用（单一事实源）。

**R10 规模否决记录（逆向结论，不是代码）**

- Amazon 需要离线表是因为百万级商品 × 上亿用户；本系统 98×8=784 条边，构建耗时微秒级 → **不做离线表、不加缓存、不加索引**；
- 该结论写入代码注释，防止后续「照搬大厂」引入无谓复杂度。

### 3.6 打分与重排（v0.3 修订，替换原 §4.5）

**Stage 0 硬过滤**：`availability=missing` 直接剔除；`(intent,entity)∈asked` 剔除；`current` 剔除。

**Stage 1 三路名次**（每路独立排序，并列按 `(intent, entity, id)` 字典序，保证确定性）：

| 路 | 排序键（降序） | 说明 |
|---|---|---|
| `rel` | `relevance` | 0 跳 1.0 / 1 跳 0.7 / 2 跳 0.49 |
| `avail` | `availability_score` | ready=1.0；stale=0.3；再乘 `freshness`（24h×1.0 / 7d×0.8 / 更久×0.5）。**Wilson 只做门控降级**（`avail_conf<0.5` → 直接判 stale），不参与乘算，避免 ready 低样本被 stale 高样本反超 |
| `nov` | `novelty` | 未问过=1.0；换实体=0.6；已问=0（已过滤） |

**Stage 2 RRF 融合**

```
base(c) = 1/(60+rank_rel(c)) + 1/(60+rank_avail(c)) + 1/(60+rank_nov(c))
s(c)    = base(c) / max_{c'} base(c')
```

**Stage 3 MMR 重排**

```
pick argmax_{c∈C\S} [ 0.7·s(c) − 0.3·max_{d∈S} sim(c,d) ]，直到 |S|=3 或候选耗尽
```

**Stage 4 配额校验**：若前 3 条维度数 <2，用第 4 名不同维度替换末位；保证至少 1 条「换实体或换维度」候选（若存在）。

**与旧线性公式的关系**：旧 `0.35*novelty + 0.35*relevance + 0.20*availability + 0.10*freshness` 保留为实现开关 `SUGGEST_SCORER=linear`，仅用于消融 A5 对比；默认 `rrf`。
选择依据：三路信号无标注可校准，线性权重是拍脑袋；RRF 只依赖名次且有论文级实证（§3.4 #9）。

**freshness 的去留**：不再进入主分，降级为 `availability_score` 的一个乘子（制品 24h 内 ×1.0、7d 内 ×0.8、更久 ×0.5），避免第四路信号稀释 RRF。

### 3.7 验证分析方案（v0.3 新增）

#### 3.7.1 黄金会话集（冻结夹具）

- 规模：30 个会话 × 3–5 轮 = 约 120 轮；覆盖 加密/美股/宏观/大宗 四类资产 × 新闻新鲜/过期 × 相关性可用/缺失。
- 字段：`session_id, turns[{message, intent, entity, answer_facts}], expected_next[{intent, entity, dimension, label_source}]`。
- **标签分层（避免自己考自己）**：
  | 层 | 来源 | 用途 | 是否作 NDCG 门槛 |
  |---|---|---|---|
  | L0 | 白名单规则生成（延续性→news/correlation 等） | 单元冒烟 / 自洽检查 | **否**（与 §4.2 生成规则同源，只证明实现一致） |
  | L1 | **真实下一轮提问**（历史会话或影子日志中用户实际点的下一条） | NDCG@3 主标签 | 是（累计 ≥50 轮后启用） |
  | L2 | 人工抽检 30 条（评审时一次性打标） | 校准 L0/L1 偏差 | 抽样校验 |
- 基线：随机 3 条 / 「热门维度」固定顺序 / 现状固定 4 钩子；新方案必须同时优于三者中的「固定 4 钩子」。
- 冻结：L0/L2 标签评审后冻结为 JSON fixture，只增不改（变更升版本号）；L1 标签随影子日志滚动追加，评估时按时间切分（前 70% 调参、后 30% 报告）。
- 落点：`54-L1架构能力聚合层/tests/fixtures/golden_sessions.json`。

#### 3.7.2 指标与门槛

| 指标 | 定义 | 门槛 | 类型 |
|---|---|---|---|
| Executability@3 | 建议中 `handled=true` 且 `degraded!=true` 的占比 | **100%** | 硬门禁 |
| DupRate | 与 `asked`/`current` 重复的建议占比 | **0%** | 硬门禁 |
| CurrentLeak | `current` 出现在建议中的次数 | **0** | 硬门禁 |
| DimDiv@3 | `distinct(dimension)/3` | ≥0.67 的会话 ≥80% | 目标 |
| Determinism | 同输入两次 `sha256(json)` 一致率 | **100%** | 硬门禁 |
| Latency p95 | 纯函数执行耗时（不含执行器） | ≤15ms | 目标 |
| GroundedReasonRate | `reason` 含本轮结果具体事实（数值/枚举）的占比 | ≥0.8 | 目标 |
| NDCG@3 | 对照 **L1 真实下一轮标签**（≥50 轮后启用；不足时仅信息性报告） | ≥0.75 且优于「固定 4 钩子」基线 | 回归门禁 |
| Coverage | 30 会话覆盖的不同 intent 数 / 19 个可执行意图 | ≥0.5 | 观察 |
| Novelty | `1 − Jaccard(建议维度, 已问维度)` 均值 | ≥0.7 | 观察 |

> 无点击日志时的**可跟随性代理**：`GroundedReasonRate`（理由是否引用本轮真实数字）+ `Executability@3`（点了能否答出来）。两者都可离线确定性计算，不依赖埋点。

#### 3.7.3 消融实验（预注册，离线跑黄金集）

| 组 | 配置 | 观察 |
|---|---|---|
| A0 | 现状：固定 4 钩子 | 基线（DupRate/Executability 必然不达标，用于证明问题存在） |
| A1 | + asked 去重 + current 排除 | DupRate→0 |
| A2 | + 可用性门控 | Executability→100% |
| A3 | + 跳数衰减（R3） | NDCG 变化 |
| A4 | + 维度 IDF（R4） | 维度分布熵、price 占比 |
| A5 | RRF（R2）vs 线性加权 | NDCG@3、DimDiv |
| A6 | + MMR（R1） | DimDiv↑，NDCG 允许 ≤5% 回撤 |
| A7 | −MMR | 证明 MMR 必要性 |
| A8 | 全量（默认配置） | 所有硬门禁 |

判定规则：
1. 任一硬门禁不达标 → 不上线；
2. NDCG@3 相对 A0 允许 −5% 以内（多样性换相关性），但不得低于 0.75；
3. A6 相对 A7 若 DimDiv 提升 <0.1 且 NDCG 下降 >5% → 回退 MMR（记录为负向结论）。

#### 3.7.4 影子模式（P1，不阻塞 P0）

- 只记录、不展示：`suggestion_shown`（若已展示）、`suggestion_clicked`、`next_intent_matched`；
- `followability = clicked/shown`，`acceptance = next_intent_matched/shown`；
- 满 1000 次曝光后才允许 P2 bandit 评估（对应 ADR-7 门槛）。

#### 3.7.5 失败与回滚阈值

- p95 >50ms 连续 3 天 → 关闭 `SUGGESTIONS_ENABLED`；
- Executability <99%（线上抽样 200 条）→ 回滚到 v0.2 的 4 钩子文本（保留 current 排除）；
- 建议点击率 <2% 且展示 >5000 次 → 视为无效功能，降级为「仅在 L1 未命中时展示 escalation」。

### 3.8 继承结论与落点（v0.3 新增）

| 继承项 | 来源 | 落点 | 阶段 | 验证 |
|---|---|---|---|---|
| 两阶段接口 | YouTube | `l1agg/suggest.py::generate_candidates/rank_candidates` | P0 | 单测 + 黄金集 |
| MMR | Carbonell 1998 | 同上 `rank_candidates` | P0 | A6/A7 消融 |
| RRF | Cormack 2009 | 同上 `rank_candidates` | P0 | A5 消融 |
| 跳数衰减 | Airbnb/LinkedIn | `generate_candidates` | P0 | A3 |
| 维度 IDF | implicit(TF-IDF) | `rank_candidates` | P0 | A4 |
| Wilson 下界 | 本仓库 `mers.py` | `avail_conf` | P0 | `test_mers` 既有基准 |
| MLT 阈值口径 | Elastic | 可用性门控 + 配额 | P0 | AC3/AC5 |
| 评估指标公式 | RecBole | `tests/eval/suggest_eval.py` | P0 | 与 RecBole 对拍 |
| 全库评估 | TF Recommenders | 同上 | P0 | 候选池大小断言 |
| 评估协议 | recommenders | 黄金集 + 基线 | P0 | 报告 |

**拒绝项（含反证）**：随机游走/hitting time（无 click 图，Mei 2008 前提不成立）；ANN/faiss/milvus（候选 24，Faiss 官方指引「few searches → Flat」）；torchrec（规模不匹配）；DPP（延后，触发条件见 §3.4 #8）；Amazon cosine / implicit ALS+BPR / YouTube 双塔（无 user-item 交互日志）。

---

## §四、总体设计

### 4.1 分层与数据流

```
L1 执行器（产出 answer + data + 本轮实体）
        ↓
suggest 引擎（纯函数，无 I/O）
  1) generate_candidates：能力×实体邻接图（hop≤2）+ 本轮结果派生
  2) 可用性门控：制品新鲜度 / MERS 注册表 / 最小样本 → availability
  3) rank_candidates：三路名次（rel/avail/nov）→ RRF(k=60) → MMR(λ=0.7)
  4) 配额：上限 3 条 + 维度分散 + 并列字典序
        ↓
结构化 suggestions（随 answer 一起返回）
        ↓
前端：AgentChatPanel 渲染 chip；点击 → 普通消息重发（重新走 L1）
```

### 4.2 候选生成（P0）

候选单元：`(intent, entity, dimension)`。维度定义：

| dimension | 典型 intent | 实体来源 |
|---|---|---|
| price | `price_query` | 当前资产 / peer |
| compare | `leader_compare` | 当前资产 + 赛道龙头 |
| correlation | `top_correlation` | 当前资产（联想 top1 指标） |
| persistence | `persistence_strength` | 当前资产 |
| news | `event_listing` | 当前资产 + 最近 24h 主题 |
| fundamental | `fundamental_valuation` | 当前资产 |
| event | `calendar_event` / `event_analysis` | 当前资产 + 事件类型 |
| series | `metric_series` | 相关性 top1 指标 |
| deep_article | `deep_article_search` | 当前资产 / 市场主题（v0.4 仅传统金融） |

生成规则（确定性白名单）：

1. 基础边：同资产 → 10 个维度各一条（若可用）；
2. 结果派生边：
   - `top_correlation` → top1 指标 → `metric_series`（该指标近 30 日）
   - `persistence_strength` → 该资产 → `news` + `calendar_event`
   - `price_query` → 该资产 → `persistence_strength` / `leader_compare`
   - `event_listing` → 命中主题 → `event_analysis` / `fundamental_valuation`
3. 深度文章边：同资产近 30d 存在 `subtype=="article"` 或 `content_len>=800` 且标题/实体命中 → 生成 1 条（hop=0）；
   `persistence_strength / price_query / event_listing` 之后作为派生下一跳（hop=1）；
4. 禁止边：跨资产无关联的维度（除非用户显式对比）。

### 4.3 会话状态与去重（P0）

```json
{
  "asked": [
    {"intent": "persistence_strength", "entity": "ETH"},
    {"intent": "price_query", "entity": "ETH"}
  ],
  "current": {"intent": "persistence_strength", "entity": "ETH"}
}
```

规则：
- `(intent, entity)` 已问 → 不推荐；**同 intent 换 entity 允许一次**（换资产联想）；
- `current` 永远排除；
- 窗口变化（如新闻 24h → 30d）视为新候选，但同一会话最多出现一次；
- `asked` 由前端从会话消息元数据汇总（`intent + entity`），服务端只做校验与截断（≤50 条）。

### 4.4 可用性门控（P0）

| 维度 | ready 判据 | 不满足时 |
|---|---|---|
| news（24h） | `hot_news.generated_at` ≤ 24h 且 `top` 非空 | 不生成候选 |
| news（30d） | `news_digest.generated_at` ≤ 36h 且 `items` 非空 | 不生成候选 |
| deep_article | 注入事实：近 30d 存在 `subtype=="article"` 或 `content_len>=800`，且标题/`symbols` 命中当前资产或主题 → ready；仅有 30–90d 旧文 → stale；无命中 → missing | 不生成候选（**实体级判定**，不按 sector 外推；BTC/ETH 可由 `symbols` 命中） |
| correlation | MERS 注册表存在 `status ∈ {stable, candidate}` 且 `eval_at` ≤ 7d | 降级到静态能力（不推荐） |
| persistence / compare / price | 资产在 `leader_registry` 且覆盖天数满足 `min_n` | 不生成候选 |
| fundamental / event | DAL 最新观测在阈值内（默认 7d / 事件窗口内） | 不生成候选 |

> **本地事实**：`54-L1架构能力聚合层/data/relationship_registry.db` 在本地工作区**不存在**（仅云端有）。本地开发/单测一律走注入的 `availability` 桩；运行时缺失即 `correlation=unavailable`（FAIL-OPEN 为少推荐，不报错）。
>
> **本地事实（v0.4）**：深度文章主库 `18-数据获取中心/data_center/events/{events,bodies}.jsonl` 在本地存在且持续更新（2026-12-01 实测 12,603 事件 / 12,668 正文），但 `sector` 全为 `macro`；odaily/英文 crypto 深度仅在 `backfill/` 目录、未入 events，故 v0.4 只对传统金融主题生成 `deep_article` 候选。

实现约束：门控只读**轻量元数据**（文件 `generated_at`、注册表一行、manifest `min_n`），
禁止为候选预跑重查询；任何异常按 `unavailable` 处理，FAIL-OPEN 为「少推荐」而非报错。

### 4.5 打分与重排（P0）

> v0.3 修订：主方案改为「RRF 融合 + MMR 重排」，公式与出处见 §3.5 R1/R2/R3/R4 与 §3.6，此处只保留执行口径摘要。

```
Stage 0 过滤：missing 可用性 / asked 命中 / current
Stage 1 三路名次：rel(relevance) / avail(availability×avail_conf) / nov(novelty)
Stage 2 RRF：base = Σ 1/(60+rank_r)，再按最大值归一化为 s
Stage 3 MMR：argmax[0.7*s − 0.3*max_sim(已选)]，取 3 条
Stage 4 配额：维度数 <2 时用第 4 名不同维度替换末位
```

- `relevance`：0 跳=1.0、1 跳=0.7、2 跳=0.49（`α^hop`，α=0.7，hop≤2）；
- `availability_score`：ready=1.0、stale=0.3，再乘 `freshness`（24h×1.0 / 7d×0.8 / 更久×0.5）；`avail_conf<0.5` 只做降级判据，不参与乘算（理由见 §3.5 R9）；
- `novelty`：未问过=`idf_norm(dimension)`、换实体=0.6×`idf_norm`、已问=0（已过滤）；
- 旧线性公式保留为 `SUGGEST_SCORER=linear`，仅供 §3.7.3 消融 A5 使用，默认 `rrf`；
- 并列一律按 `(intent, entity, id)` 字典序，保证字节级确定性。

### 4.6 输出契约

```json
{
  "suggestions": [
    {
      "id": "sug:deep_article_search:NVDA:deep_article",
      "kind": "next_question",
      "intent": "deep_article_search",
      "dimension": "deep_article",
      "entity": "NVDA",
      "label": "英伟达相关深度文章",
      "query": "英伟达深度文章",
      "reason": "看完价格，需要长文逻辑交叉验证",
      "score": 0.83,
      "availability": "ready",
      "evidence_ref": "events.jsonl#body_id=2046af0a01332504"
    }
  ]
}
```

- `query` 必须能被现有执行器消费（沿用 hooks 的可执行短语约束）；
- `reason` 使用固定模板，不调用 LLM；
- `evidence_ref` 指向制品/注册表，便于审计与复盘；
- `core_view` **不属于**联想候选契约：单篇/多篇观点在执行器结果 `data.core_views` 中返回（§4.9.3），
  避免候选生成期伪造对正文的依赖。

### 4.7 接口改动

| 位置 | 改动 |
|---|---|
| `l1agg/suggest.py`（新增） | 两个纯函数：`generate_candidates(...)` + `rank_candidates(..., limit=3, lam=0.7)`；另导出 `build_suggestions()` 编排壳；**v0.4** 新增 `deep_article` 维度与 `_label/_reason` 分支 |
| `data_query_executor.py` `exec_deep_article_search`（新增，v0.4） | 在 `sys.path` 显式加入 `18-数据获取中心` 根路径；确定性检索 `events/bodies`：实体/主题 + 30d 窗口 + `subtype=="article"` 优先 + 长文兜底；返回多篇 `data.core_views`（标题/来源/时间/URL/首段摘要 + 可选 F3 展示标签）；按 `(mtime,size)` 缓存；零 LLM、零写库 |
| `l1_route_signal.py`（v0.4） | `_EXECUTOR_ATTRS["deep_article_search"]="exec_deep_article_search"`；新增意图正则（深度/深度文章/研报/长文/解读）；加入 `EXECUTOR_AVAILABILITY_INTENTS` |
| `src/lib/l1-intent-registry.ts`（v0.4） | 新增 `deep_article_search` 的 `fallbackPattern`，保证前端 L1 门控可命中 |
| `l1agg/availability.py`（v0.4） | `DIMENSIONS` 增 `deep_article`；新增 `_deep_article(state, now, 30d)` 分支，读注入事实 `{has_recent_article, newest_ts, degraded}`：30d 内=ready、30–90d=stale、其余=missing；**不复用** `_observed`（其只读 mtime 且超期返回 missing） |
| `data_query_executor.py` | `_attach_hooks()` 改为 `_attach_suggestions()`：保留文本兜底，新增结构化字段；透传 `current` / `asked` |
| `l1_route_signal.py` | 透传 `asked / session_id` 到执行器上下文；`_unknown_result` 增加 `escalation` 候选（当前 `handled=false` 直接返回，无结构化出口） |
| `src/app/api/agent/chat/route.ts` `tryL1Direct()` | **必须改**：现仅传 `message/intent/trace_id`（`route.ts:81` 附近），需加 `asked[]`、`session_id`；L1 非直答时不再 `return null` 丢弃（L206-221），改为把 `data.suggestions`/escalation 透传给调用方 |
| `route.ts` Agent 关闭分支 | 现 L929-939 只回通用提示；需在同一分支产出至少 1 条 `escalate_l2`（文案：开启 Agent），否则 AC9/AC10 不可达 |
| `POST /api/data/query` | 入参新增可选 `asked[]`、`session_id`；响应 `data.suggestions` |
| `POST /api/agent/chat` | 入参新增 `asked_suggestions[]`、`session_id`；L1 直答时以 `data-suggestions` part 下发 |
| `AgentChatPanel.tsx` | 消费 `data-suggestions` 渲染 chip；点击重发；点击后把该条 `(intent,entity)` 追加进 `asked` |
| `ChatPanel.tsx` | 已消费 `d.suggestions`（L196-200），无需新增结构；仅需保证字段同名同 shape |

**`asked` 数据流（P0 明确）**：前端按会话内存累计（消息元数据里的 `intent+entity`，点击 chip 后立即追加）→ 随请求上传（两个入口都传）→ 服务端校验并截断 ≤50 条、排序后传给执行器 → `suggest.py` 只用排序后的元组列表，禁止直接迭代 `set`。

---

## §4.8 升级推荐（L2）与能力缺口闭环

### 4.8.1 触发条件矩阵

| 条件 | 事实来源 | 推荐策略 |
|---|---|---|
| `handled=false, reason=l1_no_executor` | `l1_route_signal.py` | 置 1 条 escalation，排第 1：说明「超出当前确定性能力」 |
| `handled=false, reason=analysis_requires_l2` | 同上 | escalation 排第 1（分析/研判类本就应交 L2） |
| `handled=false, reason=compound_query` | `l1_route_signal.py:711` | escalation 排第 1（复合问题需拆解推理） |
| `handled=false, reason=intent_unknown` | `l1_route_signal.py:493` | escalation 排第 1（没有可路由意图） |
| `handled=false, reason=recall_empty`（语义意图） | `34-前端应用训练系统/core/route_confidence.py:64` | escalation 排第 1 |
| `handled=true, degraded=true` | 执行器（产物缺失/样本不足） | 先给替代 L1 问法（换窗口/换资产），escalation 作次级候选 |
| L1 命中但候选池全部 `unavailable` | suggest 引擎 | escalation 排第 1，说明「该资产当前无可用数据」 |
| Agent 关闭且 L1 未命中 | `route.ts:L929-L939` | escalation 文案改为「开启 AI Agent 让大模型分析（按 token 扣积分）」 |

### 4.8.2 升级候选契约

```json
{
  "id": "esc:l1_no_executor:8f3a2c",
  "kind": "escalate_l2",
  "dimension": "escalation",
  "entity": "ETH",
  "label": "让大模型分析这个问题",
  "query": "<原始问题>",
  "reason": "当前确定性能力没有对应执行器（l1_no_executor）",
  "missing_capability": "portfolio_reasoning",
  "l1_reason": "l1_no_executor",
  "action": {"type": "enable_agent_and_resend"},
  "score": 1.0,
  "availability": "ready | requires_model",
  "evidence_ref": "route_signal:l1_no_executor"
}
```

### 4.8.3 交互行为

1. **不自动切换**：escalation 只是 chip；点击后才调用大模型。
2. Agent 关闭时点击：先打开开关 → 带 `escalation=true` 与原问题重发；
   Agent 已开启且 L1 未命中已自动转 L2 时，不再重复展示 escalation。
3. 无模型配置：`availability=requires_model`，点击只给配置指引，不发起调用、不扣积分。
4. L2 回答打标 `l2_takeover`，正文注明「大模型分析，非确定性数据」，与 L1 直答区分。

### 4.8.4 能力缺口闭环（与 `48-涌现架构`）

1. 每次 escalation 生成一条 gap（append-only JSONL），**字段必须对齐 `emergence_loop.py` 的消费口径**（`_load_open_gaps` 只筛 `status=="open"`；下游 L552-579 实际读取 `gap_id/gap_type/evidence/expected_value`）：
   ```json
   {"gap_id":"gap:l1_suggest:<hash8>","gap_type":"missing_capability",
    "ts":"2026-11-30T12:00:00Z","question_hash":"<sha256-16>","question":"<原文>",
    "intent_guess":"portfolio_reasoning","l1_reason":"l1_no_executor","entity":"ETH",
    "evidence":"route_signal:l1_no_executor","expected_value":"L1 可直接回答同类问题",
    "source":"l1_suggest","status":"open","count":1,"promote":false}
   ```
   缺 `gap_id/gap_type/evidence/expected_value` 会让 D2 走 `plan=None → keep_open`，闭环空转（已核实）。
2. 同 `(question_hash, intent_guess)` 聚合：`count+=1`，不新增行；`count>=2` 置 `promote:true`
   （与既有「能力缺口工单」规则一致：同类聚合、复现 ≥2 次升级为工具增强任务）。
3. `48-涌现架构/asil/emergence_loop.py` 的 `D2EmergenceLoop._load_open_gaps()` 直接消费该流
   （字段与 `gaps.jsonl` 对齐），进入「open gap → 方案生成 → Oracle/45 门禁 → 裁决 → 积分卡」。
4. D3 意图涌现（RuleVariant）可把高频 escalation 聚类为新的确定性意图候选；
   验证通过后登记进 `capability_manifest.yaml`，下一次同类问题由 L1 直答。
5. 缺口写入失败一律 FAIL-OPEN：不影响答案与建议展示。

### 4.8.5 排序与配额

- L1 未命中：escalation 固定第 1 位，`next_question` 最多 2 条；
- L1 降级：替代 L1 问法优先（第 1–2 位），escalation 第 3 位；
- 每轮最多 1 条 escalation；同一 gap 在同一会话只展示一次。

### 4.8.6 安全与合规

- escalation 的 `query` 只允许原始问题与公开实体，禁止拼接账号、持仓凭证、Key 等敏感信息；
- 必须用户显式点击，禁止静默扣积分或后台调用；
- L2 结果不回写认知库、不产生交易信号。

---

## §4.9 深度文章联想与观点展示（v0.4，展示性只读）

### 4.9.0 定位与边界（2026-12-01 用户裁决）

- 文章内容只做**信息展示与参考**：默认给**多篇不同观点**，帮助用户看到不同思考维度；
- **不用于训练、不写入任何库（含认知库/案例库/回测库）、不作为推理或交易信号输入**；
- 分工：**文章提供多种路径，涌现架构（48）提供最优路径**；
- 与 D1「文章不进入推理链路」不冲突：本功能是**展示层读取**，不是推理输入。

### 4.9.1 数据事实与边界（实测 2026-12-01）

| 事实 | 值 | 影响 |
|---|---|---|
| 主库 | `events.jsonl` 约 1.26 万条；`bodies.jsonl` 约 1.27 万条（实时增长，数字统一写“约”） | 运行时唯一事实源 |
| 深度标记 | `subtype=="article"`（wallstreetcn 深度，约 160 行）；`content_len>=800` 兜底（合计约 270 条候选） | 判定无需 LLM |
| 去重后 | `article` 唯一标题约 110 个，存在重复行 | 输出按 `body_id`/URL 去重 |
| 资产覆盖 | `symbols` 含 BTC/ETH 的 article 约 7 篇；NVDA 约 57 篇；AAPL/MSFT 主要靠标题命中（少） | **实体级门控**，不按 sector 外推 |
| 观点标签 | F3 `extract_dominance_claim()` 结构化输出 | 仅展示，零 token |

### 4.9.2 候选与检索口径

- 候选单元：`(deep_article_search, entity, deep_article)`；
- 可用性：实体级近 30d 命中 → ready；30–90d → stale；无 → missing（§4.4）；
- 检索（`exec_deep_article_search`）：
  1. 实体/主题归一（复用 `_resolve_symbol` + `ENTITY_ALIASES` + 主题词）；
  2. 时间窗与门控**一致**：默认 30d；问句含「历史/上月」→ 90d；「最近/最新」仍 30d，只影响排序不缩小窗口；
  3. 命中：标题或 `symbols` 含实体/主题别名；
  4. 排序：`subtype=="article"` 优先 → `content_len` 降序 → `event_time` 降序；
  5. 去重后上限 5 条；0 命中输出扫描量/深度量，**禁止编造**；
  6. `degraded`：主库缺失或近 30d 实体无深度文章时置 true 并说明。
- 答案形态：多篇列表（标题 + 来源 + 时间 + 原文链接 + 首段摘要 ≤120 字），**不做 LLM 摘要**。

### 4.9.3 观点展示（多篇不同视角，展示性）

执行器结果 `data.core_views` 返回数组，每篇一条：

```json
{
  "body_id": "2046af0a01332504",
  "title": "阻止美联储加息的最快方式：美股“以死相逼”",
  "source": "wallstreetcn",
  "event_time": "2026-11-22T03:52:52Z",
  "url": "https://wallstreetcn.com/articles/...",
  "excerpt": "首段摘要（≤120 字）",
  "view": {
    "text": "作者主张（仅展示，非本项目观点）：主导因素 macro.rate，方向偏空，周期 days，文中置信 0.8",
    "source": "emergence_f3",
    "claim": {"dominant_factor": "macro.rate", "direction": "bearish", "horizon": "days", "confidence_in_text": 0.8}
  }
}
```

- `view` 为**展示标签**：由 F3 `extract_dominance_claim(content_text, doc_id, published_at)` 生成，固定前缀「作者主张（仅展示，非本项目观点）」；
- 多篇观点**并列呈现**，不合成单一结论、不排序出“最优文章”；最优路径由 48 涌现架构负责；
- `DEEP_ARTICLE_F3_LABEL=false` 可关闭 `view`，只保留文章列表；
- 无因素 → 省略 `view`，**禁止**拼造观点。

### 4.9.4 与涌现架构的关系（只读展示，不复制、不越界）

- 48 的 F1/F2/F3 是训练侧（SPEC-D1：文章不进入推理链路）；本功能**只在展示层调用 F3 规则函数**生成标签，不读训练产物、不把标签当证据；
- **禁止**把 `factor_prior.json` 的聚合结论当作某篇文章的观点（聚合 ≠ 单篇主张）；
- 不因本功能回写认知库、不产生交易信号、不写入案例库/回测库。

### 4.9.5 FAIL-OPEN、开关与性能

| 开关 | 默认 | 作用 |
|---|---|---|
| `DEEP_ARTICLE_ENABLED` | `true` | 关闭后不生成 `deep_article` 候选与执行器 |
| `DEEP_ARTICLE_WINDOW_DAYS` | `30` | 检索/门控窗口 |
| `DEEP_ARTICLE_F3_LABEL` | `true` | 是否展示 F3 单篇主张标签 |
| `CORE_VIEW_LLM_ENABLED` | `false` | 打开后才允许 L2 摘要（P1，不在 P0.5） |

- 性能：events/bodies 按 `(mtime,size)` 缓存解析结果；仅对命中 Top5 解析正文，禁止每次全量重读；p95 预算 ≤300ms（首读冷启动除外）；
- 任何异常：候选不生成、执行器返回 `degraded=true` 的空列表、`core_views` 省略；**不影响**原答案与其他联想。

---

## §五、实施计划

| 阶段 | 内容 | 验收出口 |
|---|---|---|
| P0（1 迭代） | `suggest.py`：`generate_candidates`（邻接+派生+可用性）+ `rank_candidates`（RRF+MMR+配额）+ `build_suggestions` 编排壳；执行器替换 `_attach_hooks`；**route.ts 透传 asked 并在 Agent 关闭/未命中分支产出 escalation**；黄金会话夹具 + 评估脚本 + 单测/契约测试 | G1/G3/G4 通过；§3.7.2 硬门禁全绿；现有 L1 答案无回归 |
| P0.5（v0.4，1 迭代） | `exec_deep_article_search` + `deep_article` 维度 + **实体级**可用性门控 + 路由/前端意图注册 + 多篇 `core_views` 展示 + F3 展示标签（可关）+ 缓存 + 单测/契约测试；L2 摘要不在本阶段 | 深度文章 chip 可点击并命中 L1；多篇观点并列展示、不合成结论；无实体命中不推荐；不写任何库；现有答案无回归 |
| P1（1 迭代） | 结果派生下一跳（相关性 top1 → 指标序列；延续性 → 新闻/事件）；前端 AgentChatPanel chip（含 escalation）；`/api/agent/chat` 透传 asked；**escalation 写入 48-涌现架构 gap 流（聚合）** | G2/G5 通过；新闻缺失时自动不推荐；gap 可被 D2 读取 |
| P2（按需） | Thompson Sampling 仅对 3 个坑位重排；曝光/点击埋点；**高频 escalation 聚类进 D3 意图涌现，验证后登记新能力** | 累计 ≥1000 曝光且离线 NDCG 有提升才上线；新意图通过门禁 |

---

## §六、验收标准

| AC | 判据 |
|---|---|
| AC1 | 连续两轮问 ETH：第二轮建议中无 `persistence_strength:ETH`，且无 `current` |
| AC2 | 相同 `message + asked + current` 输入，两次运行 `suggestions` JSON 字节级一致；序列化固定为 `json.dumps(sort_keys=True, ensure_ascii=False, separators=(",",":"))`，`score` 统一 `round(...,6)`，`asked` 排序后参与计算（禁止裸 `set` 迭代） |
| AC3 | `hot_news.json` 缺失或 `generated_at` > 24h 时，不出现 news 维度 |
| AC4 | 每条建议 `query` 送 L1 执行器均返回 `handled=true` 且 `degraded!=true`（新闻缺失场景除外，按 AC3 已过滤） |
| AC5 | 返回 ≤3 条，且维度数 ≥2（存在可用维度时） |
| AC6 | 决策路径无模型调用（单测 mock 模型客户端断言零调用） |
| AC7 | Agent 工作台 chip 可点击并重新走 L1；点击后该条进入下一轮 `asked` |
| AC8 | 现有 `test_hooks.py` 与 L1 回归用例通过；答案正文统计口径不变 |
| AC9 | `l1_no_executor / analysis_requires_l2 / compound_query / intent_unknown / recall_empty` 任一命中时，出现且仅出现 1 条 `escalate_l2`，并排第 1（`recall_empty` 事实源在 `34-前端应用训练系统/core/route_confidence.py:64`，不在 `l1_route_signal.py`） |
| AC10 | Agent 关闭时点击 escalation：先引导开启开关，再重发原问题；不点击不调用大模型、不扣积分 |
| AC11 | 每次 escalation 写入 gap（或同缺口 `count+1`），字段含 `gap_id/gap_type/evidence/expected_value/status`，可被 `D2EmergenceLoop._load_open_gaps()` 读取并进入 `plan_diagnostics` |
| AC12 | 无模型配置时 `availability=requires_model`，点击不发起调用、不扣积分 |
| AC13 | escalation `query` 不含账号/持仓凭证/Key 等敏感字段（单测断言） |
| AC14 | 三路名次并列均按 `(intent, entity, id)` 字典序；RRF 基础分随名次单调不增（单测构造并列用例） |
| AC15 | `SUGGEST_SCORER ∈ {rrf, linear}` 两模式均返回 ≤3 条且字段完整，可用于 §3.7.3 消融 A5 |
| AC16 | 候选池各维度条数相同时 `idf_norm≡1`（退化安全），排序与不加 IDF 完全一致 |
| AC17 | `avail_conf` 必须调用 `l1agg.mers.wilson_lower_bound`，且**只用于 `avail_conf<0.5` 的 stale 降级判定**（不得乘进名次分）；`suggest.py` 内不得重复实现 Wilson 公式（AST/import 断言） |
| AC18 | 黄金集评估脚本输出 Executability@3 / DupRate / NDCG@3 / DimDiv@3 / Determinism；NDCG 使用 L1 真实下一轮标签（<50 轮时仅报告不计门槛），且必须优于「固定 4 钩子」基线；前三项达 §3.7.2 门槛 |
| AC19 | 纯函数 1000 次调用 p95 ≤15ms（不含执行器 I/O） |
| AC20 | `deep_article` 候选与执行器只读 `18/.../data_center/events/{events,bodies}.jsonl`；AST/import 断言**不引用** `backfill/`；写接口 mock 断言**零写**（认知库/案例库/回测库） |
| AC21 | 实体级近 30d 无 `subtype=="article"` 且无 `content_len>=800` 命中时，不出现 `deep_article` 候选；30–90d 旧文只出 `stale` |
| AC22 | `deep_article_search` 命中实体返回 `handled=true` 且 `degraded=false`；0 命中返回 `handled=true` + 扫描量/深度量，**不编造**；可用性 ready 时执行器必须 ≥1 命中（窗口一致） |
| AC23 | `data.core_views` 为多篇数组（1–5 篇）；`view.source=="emergence_f3"` 时必须与同输入 `extract_dominance_claim` 一致；`DEEP_ARTICLE_F3_LABEL=false` 时无 `view` |
| AC24 | 主链路零模型调用（mock 断言）；本功能不写入认知库/案例库/回测库（写接口 mock 断言零调用）；`l2_summary` 仅 P1 点击产生 |
| AC25 | BTC/ETH 若 `symbols` 命中 article 则可生成候选，否则 missing；**不得**再出现“crypto 恒 missing”表述 |
| AC26 | 多篇观点**并列展示**，不合成单一结论、不输出“最优文章”；`core_views` 顺序按 §4.9.2 排序键稳定可复现 |
| AC27 | events/bodies 解析按 `(mtime,size)` 缓存；同一请求不重复全量读；p95 ≤300ms（冷启动除外） |
| AC28 | 展示内容统一带「作者主张（仅展示，非本项目观点）」前缀；输出不含训练/写入/交易字段 |

---

## §七、测试策略

1. **纯函数单测**（pytest）：去重、换实体、MMR 分散、RRF 并列确定性、IDF 退化、可用性过滤、ZIP 配额；
2. **契约测试**：`suggestions` schema、`query` 可执行性（用执行器注册表校验 intent 存在）；
3. **黄金样本**：`tests/fixtures/golden_sessions.json`（30 会话冻结）→ 快照 + 指标断言（§3.7.2）；
4. **指标对拍**：`tests/eval/suggest_eval.py` 的 NDCG/MRR/MAP/Recall 与 RecBole 公式在同一合成数据上输出一致（误差 <1e-9）；
5. **消融**：§3.7.3 A0–A8 一键脚本，输出 Markdown 表（CI 不跑，发布前跑）；
6. **前端**：chip 渲染与点击（testing-library）；
7. **回归**：L1 直答答案文本与 `route_signal` 不变。
8. **深度文章（v0.4）**：`exec_deep_article_search` 单测（实体命中 / 时间窗 / `subtype` 优先 / 长文兜底 / 0 命中 / 主库缺失 FAIL-OPEN）+ `core_view` F3 复现性 + 路由命中 + 前端 chip 点击。

---

## §八、风险与回滚

| 风险 | 处置 |
|---|---|
| 推荐循环（同资产维度来回打转） | 维度分散约束 + `asked` 去重 + 至少一条换实体；P2 bandit 设探索上限 |
| 可用性误判导致「推荐了答不出」 | AC4 冒烟覆盖；门控异常一律 unavailable |
| 低样本 ready 被 stale 反超、名次随天数漂移 | Wilson 只做 `avail_conf<0.5` 的 stale 降级判据，不乘名次（§3.5 R9）；AC17 固化 |
| 会话状态刷新丢失 | P0 前端内存 + 请求透传；P1 可迁 task-board `intent.decided` 事件 |
| 推荐文案冗长 | chip 只显示短 label；完整 query 与 reason 进 tooltip |
| 回归面扩散 | 答案正文不动，只新增结构化字段；`_attach_suggestions` FAIL-OPEN 为空数组 |
| 升级推荐造成成本/延迟投诉 | 仅显式点击；chip 标注「按 token 扣积分」；默认不自动切换 |
| 缺口流膨胀 | 同 `(question_hash, intent_guess)` 聚合 `count`；D2/D3 定期消费并关闭；设上限告警 |
| Agent 未配置时误导用户 | `availability=requires_model`，点击只给配置指引，不发起调用 |
| RRF 抬升「弱相关但名次靠前」的候选 | Stage 0 硬过滤 relevance=0 的项；MMR 再压同质；A5 消融对比线性方案 |
| IDF 在候选过少时失真 | 退化安全（单条/等频时 `idf_norm≡1`）；AC16 固化 |
| 黄金集标签主观、被后续改动污染 | 标签由白名单规则生成 + 一次性人工确认 + 冻结；只增不改，变更升版本号 |
| 双打分器（rrf/linear）长期并存 | 只保留一个迭代；A5 结论出来后删除 `linear` 分支（写入 P1 待办） |
| 深度文章被误判为快讯（或反之） | `subtype=="article"` 优先，`content_len>=800` 仅兜底；门控只读事件元数据 |
| 展示观点被误用为推理/训练/交易输入 | 固定前缀「仅展示，非本项目观点」；不写任何库（mock 断言零写）；不产生交易信号；涌现架构仍是唯一最优路径输出口 |
| 多篇观点被误读为“已合成结论” | 并列展示、不合成、不排名“最优文章”；提示“观点仅供参考” |
| L2 摘要成本/时延 | `CORE_VIEW_LLM_ENABLED` 默认关闭；P1 才做；仅点击触发；按 `body_id` 缓存 |
| 实体无深度文章导致「联想很窄」 | 实体级门控，无命中不推荐；odaily→events 合并列为 P1 前置项 |
| 长文正文读取拖慢 L1 | events/bodies 按 `(mtime,size)` 缓存；仅解析命中 Top5 正文首段；p95 ≤300ms（冷启动除外） |

回滚：`SUGGESTIONS_ENABLED=false` 退回 4 钩子文本（保留 `current` 排除，避免立刻看到重复问题）；
`ESCALATION_ENABLED=false` 独立关闭 L2 升级推荐与 gap 写入，不影响普通联想。

---

## §九、待决策

1. `asked` 状态放前端会话还是服务端 task-board？（建议 P0 前端，P1 迁服务端）
2. 基本面/事件维度的可用性阈值（7d / 事件窗口）是否与监测系统共用口径？
3. 新闻维度是否需要「主题级」而非「资产级」联想（依赖 `news_digest.topics` 的覆盖率）？
4. P2 bandit 是否值得做，取决于是否愿意采集 chip 曝光/点击。
5. gap 流是否直接复用 `48-涌现架构` 既有 gaps 路径？（建议复用，避免第二份事实源）
6. escalation 是否展示预估 token/积分区间？（建议展示区间，不做精确承诺）
7. L1 `degraded` 时是否默认推荐 L2？（建议推荐但必须点击，不自动切换）
8. 主打分器最终选 RRF 还是线性？（建议 RRF；以 §3.7.3 A5 消融结果为准，NDCG 差距 <2% 时选 RRF）
9. 黄金集 `expected_next` 由谁一次性确认？（建议产品/用户本人评审时确认，之后冻结）
10. `linear` 分支保留多久？（建议 1 个迭代后删除，避免双实现漂移）
11. **（v0.4 已决）** 深度文章覆盖：先传统金融（events 主库），crypto 待 odaily 入 events 后扩展。
12. **（v0.4 已决）** 核心观点形态：方案 C（默认 F3 结构化主张 + 点击触发 L2 摘要）。
13. **（v0.4 已决）** 落点：扩展本 SPEC 至 v0.4，不新开 SPEC。
14. **（v0.4 已决）** 入口：联想 chip 与直接提问共用 `exec_deep_article_search`。

---

## §十、评审纪要与修复对照（v0.3）

> 独立评审结论：「机制方向可信；availability×Wilson 名次机制、asked/escalation 链路断点、gap 字段不兼容、manifest 计数与意图不同源四处必须修正」。下表为逐条修复结果，全部已回写到正文与 AC。

| # | 评审发现 | 修复 | 落点 |
|---|---|---|---|
| 1 | ready(1.0) 与 stale(0.3) 同乘 Wilson，低样本 ready 反被反超；名次随天数漂移 | Wilson 改为只做 `avail_conf<0.5 → stale` 的门控降级，不乘名次 | §3.5 R9、§3.6、§4.5、AC17 |
| 2 | `asked` 链路断在 `route.ts:81`（仅传 message/intent/trace_id）；非直答 `return null`；Agent 关闭分支无结构化出口 | §4.7 明确 route.ts 三处必改 + `asked` 数据流（前端累计→上传→服务端排序截断） | §4.7 |
| 3 | AC9 仅列 4 个原因码，漏 `intent_unknown`；`recall_empty` 不在 `l1_route_signal.py` | 补 `intent_unknown`（L493），修正 `recall_empty` 事实源为 `34/core/route_confidence.py:64` | §4.8.1、AC9 |
| 4 | gap 字段缺 `gap_id/gap_type/evidence/expected_value`，D2 会 `plan=None → keep_open` 空转 | 按 `emergence_loop.py` 下游消费口径补齐 schema | §4.8.4、AC11 |
| 5 | ADR-4「排序复用 MERS 关系强度」与 `mers.py:4`「不开放 L1 推荐出口」冲突 | 改为「只读注册表 status 做可用性口径，不复用其打分」 | ADR-4 |
| 6 | 「98 条 / 43 类意图」计数不准，且与 19 个执行器意图非同一枚举 | 改为「98 条（含 chart_spec）/ manifest 内 47 个不同 intent 字符串 / 19 个 L1 执行器意图（`_EXECUTOR_ATTRS`）」并注明不可混用 | §1.3、§3.4 规模账 |
| 7 | §1.1 称 `ChatPanel` 未复用 `l1Suggestions`，与代码不符 | 更正为「已消费 `d.suggestions`（L196-200），但后端从不产出」 | §1.1 |
| 8 | NDCG 标签由白名单生成，与排序规则同源，等于自己考自己 | 标签分层 L0（规则，仅冒烟）/ L1（真实下一轮，主门槛）/ L2（人工抽检），并加三基线 | §3.7.1、§3.7.2、AC18 |
| 9 | 本地不存在 `data/relationship_registry.db`，correlation 门控恒 unavailable | 明确本地用注入桩、运行时缺失 FAIL-OPEN | §4.4 |
| 10 | Airbnb/LinkedIn 为未取原文的次级证据却判「继承」 | 降级为「部分继承（仅结构）」并标注证据强度 | §3.4 #3 |

遗留（不阻塞 P0）：`rrf/linear` 双打分器只保留一个迭代（§九-10）；DDD/DPP 触发条件见 §3.4 #8。

---

## §十一、v0.4 评审纪要与修复对照（2026-12-01）

> 独立评审（子代理只读核对代码+数据）结论：不可直接落地；4 个 P0。用户裁决 P0-1 后按下表修复。

| # | 级别 | 评审发现 | 修复 | 落点 |
|---|---|---|---|---|
| 1 | P0 | 运行时用 F3 单篇主张作答案，越过 D1「文章不进入推理链路」 | **用户裁决**：深度文章为只读展示层，多篇不同观点，不训练/不写库/不作推理或交易证据；涌现架构提供最优路径 | ADR-19、§4.9.0、§4.9.4 |
| 2 | P0 | `_observed` 只读 mtime、超期返回 missing，无实体命中；会 ready 但 0 命中 | 新增 `_deep_article(state, now, 30d)` 分支，读注入事实 `{has_recent_article,newest_ts,degraded}` | §4.7、§4.4、§4.9.2 |
| 3 | P0 | “crypto 恒 missing”事实错误（BTC/ETH 可由 `symbols` 命中） | 改为实体级判定；删除 sector 外推 | §4.9.1、ADR-18、AC25 |
| 4 | P0 | `data_query_executor` 的 `sys.path` 不含 18，直接 import F3 会失败 | 执行器显式加入 `18-数据获取中心` 根路径，并懒加载 F3 | §4.7 |
| 5 | P1 | 维度计数错：现有 9（含 prediction_market），deep_article 是第 10 | 改为“第 10 个/10 个维度” | ADR-14、§4.2 |
| 6 | P1 | `core_view` 放在 next_question 候选契约，候选期无正文 | 移出候选，改为执行器结果 `data.core_views`（多篇） | §4.6、§4.9.3 |
| 7 | P1 | 每次全量读 10MB 正文与 p95 冲突；云端主库未验证 | 按 `(mtime,size)` 缓存、仅解析 Top5 正文；缺失 FAIL-OPEN；p95 ≤300ms | §4.9.5、AC27、§八 |
| 8 | P1 | 门控 30d 与查询“最新→7d”不一致 | 统一 30d；“历史/上月”才 90d；“最近”只影响排序 | §4.9.2、AC22 |
| 9 | P1 | article 重复行多、多为宏观综述，单篇观点弱相关 | 按 `body_id`/URL 去重；实体级双命中；默认多篇并列 | §4.9.1、§4.9.3、AC26 |
| 10 | P1 | AAPL/MSFT 不在 symbols，与 `DEFAULT_STOCK_POOL` 口径不一致 | 门控与执行器统一“标题或 symbols 命中” | §4.9.2 |
| 11 | P2 | 计数漂移（12,603/12,668 → 12,614/12,679） | 文档统一写“约”，避免精确数 | §4.9.1 |
| 12 | P2 | `evidence_ref` 示例 `body_id=…` 与 `bodies.jsonl#id` 不一致 | 改为 `bodies.jsonl#<id>` | §4.6 |
| 13 | P2 | 缺开关关闭、缓存幂等、云端缺失等 AC | 新增 AC26–AC28 | §六 |
| 14 | P2 | “sector 全 macro ⇒ crypto 缺失”属错误外推 | 删除该外推，改实体级 | §4.9.1 |

遗留（不阻塞 P0.5）：L2 摘要（`CORE_VIEW_LLM_ENABLED`）留 P1；odaily→events 合并留 P1。

---

## 附录 A：调研来源

- 推荐系统多级漏斗与 Slate-Aware Ranking：<https://arxiv.org/pdf/2302.12427>
- 神经推荐可复现性与简单基线：<https://arxiv.org/pdf/1907.06902v1>、<https://dl.acm.org/doi/fullHtml/10.1145/3434185>
- 序列模型对比（GRU4Rec vs GNN）：<https://dl.acm.org/doi/pdf/10.1145/3705328.3748156>
- 探索-利用（ε-greedy / UCB）：<https://d2l.ai/chapter_reinforcement-learning/exploration.html>
- 知识图谱冷启动可解释推荐：<https://arxiv.org/pdf/2406.07420.pdf>
- Elasticsearch More Like This（参数与默认值已逐项核对）：<https://www.elastic.co/docs/reference/query-languages/query-dsl/query-dsl-mlt-query>
- 混合检索 RRF（工程视角）：<https://www.elastic.co/blog/improving-information-retrieval-elastic-stack-hybrid>
- Tool Selector 短清单范式（τ-bench）：<https://arxiv.org/html/2508.20931>
- Predict-next-question（Elastic LangGraph）：<https://www.elastic.co/search-labs/blog/build-rag-workflow-langgraph-elasticsearch>
- **Amazon item-to-item CF**：Linden/Smith/York 2003，<https://www.cs.umd.edu/~samir/498/Amazon-Recommendations.pdf>（§Recommendation Algorithms、§Item-to-Item CF）
- **YouTube 两阶段**：Covington/Adams/Sargin, RecSys 2016，<https://research.google/pubs/deep-neural-networks-for-youtube-recommendations/>
- **Query suggestion / hitting time**：Mei et al., CIKM 2008，<https://dl.acm.org/doi/10.1145/1458082.1458145>
- **MMR**：Carbonell & Goldstein, SIGIR 1998；公式与 λ 语义转录见 <https://arxiv.org/html/2407.04573v2>、<https://arxiv.org/pdf/2211.10808v1.pdf>
- **DPP（greedy MAP）**：Chen/Zhang/Zhou, NeurIPS 2018，<https://arxiv.org/abs/1709.05135>
- **RRF**：Cormack/Clarke/Büttcher, SIGIR 2009，<https://plg.uwaterloo.ca/~gvcormac/cormacksigir09-rrf.pdf>（§1 公式、表 1 k 敏感性）
- **faiss 索引选型**：<https://github.com/facebookresearch/faiss/wiki/Guidelines-to-choose-an-index>（"Will you perform few searches?"）
- **RecBole 指标实现**：<https://raw.githubusercontent.com/RUCAIBox/RecBole/master/recbole/evaluator/metrics.py>
- **implicit**：<https://raw.githubusercontent.com/benfred/implicit/main/README.md>
- **TF Recommenders**：<https://raw.githubusercontent.com/tensorflow/recommenders/main/README.md>
- **recommenders（LF AI & Data）**：<https://raw.githubusercontent.com/recommenders-team/recommenders/main/README.md>
- **EasyRec**：<https://raw.githubusercontent.com/alibaba/EasyRec/master/README.md>
- **PaddleRec**：<https://raw.githubusercontent.com/PaddlePaddle/PaddleRec/master/README_CN.md>
- **torchrec**：<https://github.com/pytorch/torchrec>
- **milvus**：<https://github.com/milvus-io/milvus>

## 附录 B：本仓库事实锚点

- 固定 4 钩子：`l1agg/hooks.py:L110-L163`
- 钩子挂载：`3.1-FRONTEND/scripts/data_query_executor.py:L150-L161`（延续性挂载 `L2331-L2334`）
- L1 入口：`3.1-FRONTEND/scripts/l1_route_signal.py:L940`、`L151-L173`
- 服务端透传：`src/app/api/agent/chat/route.ts:L183-L229`
- 前端承接：`src/components/features/chat/ChatPanel.tsx:L36-L39`、`L197-L200`
- MERS 消费协议：`SPEC-54-L1架构能力聚合层.md` §14.7
- 新闻制品字段：`39-金融语义蒸馏系统/hot_news.json`、`news_digest.json`
- L1 未命中原因码：`3.1-FRONTEND/scripts/l1_route_signal.py:L842-L1000`（`l1_no_executor / analysis_requires_l2 / compound_query / recall_empty`）
- Agent 关闭与未配置提示：`src/app/api/agent/chat/route.ts:L915-L961`
- 缺口闭环入口：`48-涌现架构/asil/emergence_loop.py:L469-L507`（D2 `_load_open_gaps`）、`L1-L6`（D3 意图涌现 + D2 架构涌现）
- 深度文章主库：`18-数据获取中心/data_center/events/events.jsonl`、`bodies.jsonl`（`subtype=="article"` 判深度；`body_ref` 解析正文）
- 深度文章采集：`18-数据获取中心/data_center/collectors/tradefin/wallstreetcn_collector.py`（`/articles` 深度 + `/articles/{id}?extract=1` 正文）
- 涌现 F3：`18-数据获取中心/data_center/processing/factor_extractor.py:L380-L463`（`extract_dominance_claim`）
- 联想维度表：`54-L1架构能力聚合层/l1agg/suggest.py:L37-L51`
- 可用性维度：`54-L1架构能力聚合层/l1agg/availability.py:L28-L39`、`L112-L148`
- 执行器注册：`3.1-FRONTEND/scripts/l1_route_signal.py:L223-L253`、`L311-L322`
- 前端意图注册：`3.1-FRONTEND/src/lib/l1-intent-registry.ts:L186-L191`
