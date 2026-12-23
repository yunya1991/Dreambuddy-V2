# RESEARCH — 外部经验借鉴（传统金融 / AI 训练框架 / OpenAI·Anthropic）

> 日期：2026-12-23　用途：为 `SPEC-64-训练体系-v0.1.md` v0.3 修订提供依据
> 结论先行：三源经验里，**只有三件事能真正提升本案**——① 传统金融的"模型分级 + 独立验证 + 模型清单"；② MLOps 的"注册表用别名、编排与生命周期分离、评估门禁先于自动重训"；③ 前沿实验室的"分阶段评估 + model card + held-out 一次性门禁 + 成对比较 + 发布扣留"。其余做法要么成本不匹配，要么会破坏我们已有的纪律。
> 备注：搜索到的厂商模型版本号（2026 年最新）不作为依据，只取其中稳定的方法论。

---

## 1. 传统金融：模型风险管理（MRM）

### 1.1 事实

| 事实 | 内容 | 来源 |
|---|---|---|
| 模型定义 | "运用统计、经济或金融理论把输入转化为量化估计的方法/系统"；**2026 修订版明确排除**简单算术、纯确定性规则流程、无理论支撑的软件 | 美联储 SR 11-7；2026 OCC/Fed/FDIC 修订指引 |
| 模型风险 | "基于错误或被误用的模型输出做决策而造成不利后果的可能性" | SR 11-7 |
| 三道防线 | 一防=业务/开发；二防=独立验证与风险控制；三防=内审；另有董事会层"第零道防线" | MRM 最佳实践 |
| 模型清单（inventory） | 必须**准确、完整**，逐模型记录风险、输入、输出、预期用途、控制与干系人；支持汇总层面评估模型风险 | SR 11-7 |
| 独立验证 | 验证须评估模型可靠性与局限，识别模型局限与错误，明确适用边界；**验证的严格程度与模型重要性对齐** | SR 11-7 |
| 分级（Tiering） | 按重要性/关键性/依赖度分 Tier 1/2/3，Tier 1 验证强度最高 | MRM 最佳实践 |
| 固有风险 + 残余风险 | 固有风险由复杂度/不确定性/影响面决定，不可消除；残余风险由控制与验证发现决定，可降低 | MRM 最佳实践 |
| 持续监控 | 三类漂移必须监控：数据漂移、概念漂移、性能退化；**阈值触发重检/重校准** | SR 11-7 衍生实践 |

### 1.2 对我们的直接启示

1. **本案最该抄的是"分级"，不是"全流程"**。现在 7 个域一律要求同一套重流程，等于对 Tier 3 模型过度治理、对 Tier 1 模型治理不足。
2. **"纯确定性规则不算模型"是一条可用的边界判据**：11 域 BCRM 里纯规则部分不必进 64 台账，只有含**统计估计**的部分（阈值标定、案例库打分、LGBM 校准）才纳入——这直接回答了"11 域到底算不算训练"。
3. **独立性**：若 64 既写适配器又决定选型/调参，就失去"二防"资格。适配器必须是纯胶水（C14）。
4. **清单字段**：manifest 现在缺 `intended_use` / `limitations` / `owner` / `materiality` / 下次复核时间——这些是 SR 11-7 明确要求项，也是我们"复用别人模型时判断能不能用"的依据。

---

## 2. AI 训练框架与 MLOps

### 2.1 事实

| 事实 | 内容 | 来源 |
|---|---|---|
| 注册表用别名而非阶段 | MLflow 2.9 起**弃用 Staging/Production/Archived 阶段**，改用可变别名（`champion` / `challenger`）指向版本 | MLflow / MLOps 实践 |
| 注册表职责 | 回答"哪个版本被批准运行、跑在哪里"；存产物 + 血缘（run、code SHA、数据版本、指标），控制各环境用哪个版本 | MLOps 实践 |
| 编排与生命周期分离 | 调度用 Airflow/Kubeflow，跟踪与注册用 MLflow；**先自动化版本与评估门禁，再自动化重训触发** | MLflow |
| 三层监控 | 系统层（延迟/错误/饱和）、数据层（schema/漂移/缺失）、模型层（质量/校准/分群健康） | MLOps 架构实践 |
| 治理 | 访问控制、血缘、审批三项在多团队或合规场景下是必需品 | MLOps 架构实践 |
| 暂存→生产 | 新版本先在 staging 用接近真实的条件测，通过再晋级，且保留回滚到上一版本的完整审计轨迹 | Databricks 生命周期 |

### 2.2 对我们的直接启示

1. **别用 stage 字段做运行期解析**：我们已经踩过"候选与 live 混用"的隐患。改成 registry 别名 `champion` / `challenger`，`promotion_state` 只作审计留痕。
2. **顺序被外部实践反向验证**：先把门禁和版本做好，再谈自动重训。原 P1/P2 顺序要调整为 **P1 共用件 → P1.5 评估门禁 → P2 自动触发**。
3. **三层监控分开记**：现在只有"漂移触发"，缺系统层与数据层的独立口径，出问题无法判断是模型退化还是数据没到位。
4. **血缘三件套**（数据版本、特征版本、代码 SHA）我们已有，但缺"环境快照"（库版本、CPU），补进 `RunRecord.env`。

---

## 3. OpenAI / Anthropic 的经验

### 3.1 事实

| 事实 | 内容 | 来源 |
|---|---|---|
| 训练分阶段 | 预训练 → SFT（用早期模型 transcript + 行为文档）→ RL（先能力阶段、后对齐阶段），每阶段有独立评估 | Anthropic Alignment |
| 行为规范文档 | constitution 定义训练"应当产出什么样的行为"，是训练目标的上游约束 | Anthropic |
| 发布凭证 | model card / system card 固定包含：模型描述、基准能力、可接受用途、局限性、评估与红队结果 | Anthropic Transparency / Claude 2 Model Card |
| 评估体系 | 能力评估 + 安全评估双轨；含人工偏好（Elo 式成对比较）、held-out prompt 集、自动评估 + 人工抽检 | Claude 2 Model Card |
| 发布扣留 | 能力/风险不达标时**主动推迟或限制发布**（general release held back） | Anthropic 发布公告 |
| 评估驱动开发 | 把 prompt/模型/检索/工具/策略变更都当作可测的交付事件，每变更跑 eval，行为会"静默退化"所以要持续评 | OpenAI 实践综述 / LangChain EDD |
| 评估即 CI | eval 纳入 CI，回归集持续增长，失败用例回流 | LLMOps / EDD 实践 |
| 发布清单与回滚演练 | 发布时固定快照、登记版本、canary，并**演练回滚** | LLMOps 实践 |

### 3.2 对我们的直接启示

1. **"训练宪法"**：一次训练只能绑定一个不可变 `TrainingSpec`——这就是我们的 constitution。已在 C11 体现，但要明确"spec 之外的一切改动都不算同一实验"。
2. **成对比较优于绝对阈值**：Anthropic 用 Elo 成对偏好而不是绝对分数。我们对应做法是：候选 vs 现行 champion 在**同一批样本**上做成对胜率，避免 regime 漂移导致的绝对指标误判。这是对"改善 ≥5%"判据的实质补强。
3. **held-out 一次性**：Anthropic 的 held-out prompt 集只在发布前用。我们已有 C6（test 只做一次性门禁），但要补 `holdout_set_id`：用后封存，禁止反复调参复用。
4. **发布扣留**：对应我们的"候选不达标不晋升"——但要做成硬门禁，而不是人工自觉。
5. **model card 段落化**：manifest 不该只有指标，必须有 intended use / out of scope / limitations / 风险，否则下游域不知道"这个模型能不能用在别的品种/周期"。
6. **回滚演练**：不只回滚，要留"演练记录"，否则真出事时发现指针切换有隐性依赖。

### 3.3 明确不借鉴

| 做法 | 为什么不抄 |
|---|---|
| LLM-as-judge 作为唯一裁判 | 我们已有 45 的确定性门禁 + 锁定判据；模型裁判只允许做辅助诊断，不能进准入 |
| 在线持续训练直接上线 | 与 C12/23 域纪律冲突；上线必须过离线门禁 |
| 全量 benchmark 刷榜 | 我们是私有域模型，刷公开榜无意义，容易过拟合评测 |
| 大而全的 eval 平台 | 我们的模型是 <2M 参数轻量模型，评测成本远低于 LLM，用 45 现有能力足够 |

---

## 4. 借鉴 → 落点 → 改哪条

| # | 外部做法 | 我们的落点 | 改动 |
|---|---|---|---|
| B1 | 模型分级 Tiering | manifest 增 `tier`（1/2/3），决定验证强度与审批层级 | SPEC §5.2 + C17 |
| B2 | 模型清单字段 | manifest 增 `intended_use` / `out_of_scope` / `limitations` / `owner` / `materiality` / `last_validated_at` / `next_review_due` | §5.2 |
| B3 | 纯确定性规则不算模型 | 划定纳入边界：11 域只有含统计估计的部分进台账 | §3 边界 + C16 |
| B4 | 三道防线与独立性 | 域=一防、64=二防、45=判定、用户=批准；adapter 不得参与调参 | §3 RACI + C14 |
| B5 | 注册表用别名 | registry 运行期解析 `champion`/`challenger`，`promotion_state` 退为审计字段 | §7 |
| B6 | 编排与生命周期分离 | L3 只调度，L1 管生命周期；顺序改为 共用件 → 门禁 → 自动重训 | §11 P1.5 |
| B7 | 三层监控 | 监控口径拆 system / data / model 三层，分别记 | §8 |
| B8 | 阈值版本化 + 触发即开验证单 | 漂移触发不仅重训，还要开一条验证记录 | §8 |
| B9 | 成对比较 | 候选 vs champion 同批样本胜率，作为主判据的补充 | §9 |
| B10 | held-out 一次性 | 增 `holdout_set_id`，用后封存 | §5.1 + C15 |
| B11 | model card 段落化 | manifest 必须能直接渲染成 model card | §5.2 |
| B12 | 发布清单 + 回滚演练 | 每次晋升产 release manifest + 一次回滚演练记录 | §9 |

---

## 5. 对 64 域设计的净变化

1. **11 域边界变清晰**：不再纠结"BCRM 算不算训练"，用"是否含统计估计"判定。
2. **治理成本可伸缩**：Tier 化后，Tier 3（如 48 实验因子）只走自动门禁，Tier 1（29/23）走独立验证 + shadow + 双人审批。
3. **判据更稳**：绝对指标 + 成对胜率双轨，降低"单窗口改善是偶然"的概率——这正是 29 域负向决策反复出现的原因。
4. **顺序被修正**：评估门禁前移到自动重训之前（原 P2 拆成 P1.5 + P2）。
5. **不引入新系统**：注册表、别名、model card 都落在我们已有的 JSON 台账上，不引入 MLflow。

---

## 6. 来源

- [Supervisory Guidance on Model Risk Management (SR 11-7)](https://www.federalreserve.gov/frrs/guidance/supervisory-guidance-on-model-risk-management.htm)
- [Federal Banking Agencies Issue Revised Guidance on Model Risk Management（2026）](https://www.sullcrom.com/insights/memo/2026/April/OCC-Fed-FDIC-Issue-Revised-Guidance-Model-Risk-Management)
- [The evolution of model risk management — McKinsey](https://www.mckinsey.com/business-functions/risk/our-insights/the-evolution-of-model-risk-management)
- [Best Practices for Effective Model Risk Management](https://sistema.urmh.edu.mx/sas6485-2016-best-practices-for-effective-model-risk-management_Yjo1Mzoz.pdf)
- [SR 26-2 vs SR 11-7 for AI Model Risk Management — Glacis](https://www.glacis.io/guide-sr-11-7)
- [MLOps & Production（model registry / aliases）](https://andrewaltimit.github.io/Documentation/docs/ai-ml/mlops-production.html)
- [AI Pipeline Automation Explained — MLflow](https://www.mlflow.org/articles/ai-pipeline-automation-explained/)
- [Machine learning lifecycle — Databricks](https://docs.databricks.com/aws/en/machine-learning/concepts/ml-lifecycle)
- [MLOps workflows — Azure Databricks](https://learn.microsoft.com/en-ca/azure/databricks/machine-learning/mlops/mlops-workflow)
- [Anthropic's alignment training interventions](https://alignment.anthropic.com/training/interventions/)
- [Model Card and Evaluations for Claude Models](https://github.com/user-attachments/files/17635894/Model-Card-Claude-2.pdf)
- [Anthropic Transparency Hub](https://www.anthropic.com/transparency)
- [Updating Claude's constitution](https://www.anthropic.com/news/updating-claudes-constitution)
- [LLMOps — Ops Atlas](https://www.xopsschool.com/llmops/)
- [LLM Evals as CI — Technology Radar](https://rubinlake.com/en/technology-radar/developer-ai-and-delivery/llm-evals-as-ci)
- [What Is Eval-Driven Development — LangChain](https://www.langchain.com/blog/what-is-eval-driven-development)
- [Building a Golden Eval Dataset from Production Traffic](https://openrouter.ai/blog/tutorials/building-a-golden-eval-dataset-from-production-traffic/)
- [Evaluation-Driven Iteration for LLM Applications (arXiv)](https://arxiv.org/html/2601.22025)
