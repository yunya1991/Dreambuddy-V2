# RESEARCH-20261127 — AI 时代架构重构与 Rust 化调研（含可借鉴框架）

> **版本**: v0.1
> **日期**: 2026-11-27
> **状态**: 调研报告（**结论待决策，不构成实施授权**）
> **定位**: 回答三个问题——① 大公司 2026 年在怎么重构；② Rust 化到底解决什么问题、边界在哪；③ 哪些架构/框架值得 DreamBuddy 借鉴、哪些不能照搬。
> **服务对象**: [DESIGN-20261127-ENGINEERING-ARCHITECTURE.md](./DESIGN-20261127-ENGINEERING-ARCHITECTURE.md) v0.3（本文为其 §15 语言与运行时边界提供依据）
> **证据分级**: A=官方文档/官方博客/论文；B=工程团队一手复盘；C=二手聚合/媒体（仅作线索，需交叉验证）

---

## 0. 结论先行

1. **2026 年的重构主线不是"换语言"，而是"把不确定性关进编译器与运行时"**：内存安全、尾延迟、单二进制分发、durable execution、显式状态机——四件事指向同一个目标：让失败可定位、可回放、可回退。
2. **Rust 化的真实收益集中在四类场景**：内存安全（Android 内存安全漏洞 76%→<20%）、尾延迟（Discord Read States 500ms 尖峰→~1ms）、嵌入分发（GitHub Copilot 去掉 Node/V8，10 客户端内存 1,383MB→126MB）、重写成本被 AI 压低（Bun 535K 行 11 天 / 约 16.5 万美元；GitHub 832K 行 14.5 周 / 约 12 万美元 token）。
3. **Rust 不修逻辑错误**。Bun 移植后 19 个回归、GitHub "数十个回归且全部能编译"、Ubuntu 的 113 个审计问题里 borrow checker 一个都没抓到。**"能编译"不能当验收**，这正是我们 v0.3 坚持 golden + shadow + 门禁的原因。
4. **普遍架构已收敛为"三平面 + 显式编排 + 能力注册"**：management（意图）/ control（策略下发）/ data（执行）三平面分离；durable execution 把 workflow 当"耐久大脑"、activity 做外部调用；capability registry 管版本、权限、配额。
5. **对 DreamBuddy 的结论：不要整体 Rust 化，做"Python 大脑 + Rust 肌肉 + 语言无关契约"**。Rust 优先落在 L0 数据/事件/回测与 L1 行情/下单边界；L1 模型推理与 L2 编排继续 Python。前提是**契约不暴露 Python 对象**（JSON Schema + Arrow IPC + gRPC），否则换语言就要改契约。

---

## 1. 三个趋势（2026 实际动作）

### 1.1 语言层：Rust 从"新项目选项"变成"存量替换选项"

| 项目 | 动作 | 结果 | 证据 |
|---|---|---|---|
| Bun | 535,496 行 Zig → Rust，11 天、64 个 Claude 实例 | 合并前 100% 既有测试通过；合并后 19 个回归（已修）；约 4% 代码在 `unsafe` | Bun 官方博客 / Pragmatic Engineer（B） |
| GitHub Copilot runtime | TypeScript/Node → 832,378 行 Rust，14.5 周，逐 PR 迁移 | 10 客户端内存 −91%（1,383MB→126MB）；单轮 5.25s→292ms（18×） | GitHub 博客 / Sulat 汇总（B/C） |
| Ubuntu | uutils + sudo-rs 分阶段替换 GNU coreutils/sudo | 26.10 完成；审计发现 113 个问题、44 个 CVE；26.04 暂缓 cp/df/mv/rm | Zellic 审计 / Canonical（B） |
| Cloudflare | FL2 代理替换 NGINX+LuaJIT；tsrs 移植 TS 编译器 | CPU/内存均降一半以上；中位快 10ms；tsrs 最高 8× 速度、内存 −70% | Cloudflare 博客（A/B） |
| Discord | Read States 从 Go 迁 Rust | 500ms 延迟尖峰→稳定 ~1ms；CPU −50%（GC 抖动消失） | 二手技术报道（C） |
| ExpressVPN | Lightway 协议 Rust 重写 | iOS 吞吐近 4×（标准 release 构建） | Rust Foundation（B） |
| Android | 新代码用 Rust（约 500 万行），不重写旧码 | 内存安全漏洞占比 76%(2019)→<20%(2025)；Rust 约 0.2 漏洞/百万行 | Google Security 博客（A） |
| Git | Rust 成为 Git 3.0 强制构建依赖 | 2.55 默认启用 | git-scm 文档（A） |

**动因排序（按证据强度）**：内存安全 > 尾延迟/无 GC > 嵌入分发（去掉运行时）> 吞吐 > 开发体验。
**不是动因**：单纯的"性能数字"。多个案例的性能提升来自架构变化（去 Node、去 LuaJIT、换数据结构），不是 Rust 语言本身。

### 1.2 运行层：durable execution 成为 Agent 系统的默认底座

- **Temporal**：workflow 是"耐久大脑"，**从不直接调用 LLM 或外部服务**，只调度 activity 并等待结果；状态与重试由平台保存，进程崩溃后可续跑。2026 年与 AWS Bedrock AgentCore Runtime 结合，提供 serverless worker（按负载拉起，无需常驻 worker 池）。[Temporal 参考架构]
- **LangGraph**：把 agent 工作流建模为**显式有向图 + 类型化状态**，每个 super-step 做 checkpoint，原生 human-in-the-loop，配置持久化后端后即可 durable execution；生产上常用 supervisor（中心调度）+ specialist workers。[LangChain / AWS 博客]
- **共识**：编排逻辑与副作用分离；每个节点可重放；人工审批是图上的一个节点，不是流程外的旁路。

> 对我们的映射：这正是 v0.3 的 S/A/C/G 与 `trace.nodes` 想做的事，但我们目前是"自研状态机 + 台账"，没有 durable 语义（崩溃后不可续跑）。这是可借鉴的最大单点。

### 1.3 架构层：模块化单体回归 + 三平面 + 能力注册

- **模块化单体重新成为默认**：2026 年多篇架构综述的共同建议是"monolith-first，按运维指标（如百万日请求、50+ 开发者）再拆"。原因之一是 **AI agent 的可维护性**：单仓、边界由编译器/依赖门禁强制，agent 能获得一致上下文；拆成微服务后 agent 容易对邻接服务产生幻觉。另一原因是计算密集型 AI 负载把数据留在进程内，省掉序列化与网络开销。[Rational Partners / 架构综述]
- **三平面分离**：management plane 设意图（配置/模板/版本），control plane 下发并治理（策略、配额、注册表、发布），data plane 只服务请求。AWS AgentCore 的参考实现就是"平台控制面发布版本化模板 + Agent Registry 治理 + 共享推理网关；每个业务域一个隔离 workstream cell"。[AWS / Spice AI]
- **能力注册与治理**：IETF 草案 RICH 明确提出"控制面管能力生命周期与契约，数据面保留原生协议执行"，契约与能力版本不可变。这与我们 `capability_manifest` + `capability_packages.yaml` 的方向一致。

---

## 2. 反例与怀疑：Rust 化不能做什么

调研必须带上反证，否则会得出"全量重写"的错误结论。

| 反例 | 结论 | 对我们的意义 |
|---|---|---|
| Bun 19 个回归 | 多为"两语言语法相同但语义不同"；`unsafe` 仍占约 4% | 逐行翻译必须配 golden 与回放，不能靠"编译通过" |
| GitHub 数十个回归"全部能编译" | "'If it compiles, it's correct' 只能当笑话"；三条经验：E2E 测试关键、**agent 不得编辑 oracle**、**先翻译后重构** | 直接写入我们的迁移 SOP |
| Ubuntu 113 个审计问题 | borrow checker/clippy/cargo audit 一个都没抓到所研究的逻辑漏洞 | 静态检查≠业务正确；门禁必须判业务语义 |
| Zig 作者质疑 | 如果原测试抓不住 Zig bug，凭什么能担保百万行未审 Rust | 测试覆盖率低的模块，禁止先迁移 |
| Linus / Kroah-Hartman | "Rust 不修逻辑错误"；只保护 Rust-only 部分；"不要重写，保留既有 C" | 存量系统以**增量替换**为主，不做大爆炸重写 |
| Prisma / curl(hyper) / Loglog Games 的 Rust 尝试失败 | 生态与团队适配成本被低估；JetBrains 建议增量采用 | 语言选型要看团队与生态，不只看 benchmark |

**一句话**：Rust 把"内存错误"变成"编译错误"，把"逻辑错误"原样留给你。所以 Rust 化的收益上限，取决于你的**验收体系**有多强。

---

## 3. 七个普遍架构模式（可借鉴清单）

| # | 模式 | 代表 | 借鉴什么 | 不借鉴什么 |
|---|---|---|---|---|
| P1 | **三平面分离**（management / control / data） | AWS AgentCore、Spice AI、RICH 草案 | 我们的 `capability_packages`（管理面）+ 门禁/注册表（控制面）+ L1 热路径（数据面）应显式分层，配置变更不走数据面 | 不引入独立管控服务（当前规模不需要） |
| P2 | **Durable execution** | Temporal、LangGraph checkpoint | 给 L2 编排加"可续跑"语义：节点状态落盘、失败从断点恢复、人工审批作为节点 | 不引入 Temporal 全家桶（Go 服务 + 集群），先借鉴语义 |
| P3 | **显式图编排 + 类型化状态** | LangGraph StateGraph | 把 `trace.nodes` 从"日志"升级为"图状态"：节点输入输出、边条件、可重放 | 不用 Python 动态图直接跑生产交易（热路径仍 in-process） |
| P4 | **Supervisor + Worker 池 + 工具预算** | LangGraph supervisor、DSH、Goose | Worker ≤10 工具、按角色隔离；工具调用要有预算与超时 | 不让 supervisor 直接持有交易执行权 |
| P5 | **能力注册 + 版本化模板 + 策略下发** | AWS Agent Registry、RICH | `capability_manifest` 升为"能力生命周期"：owner/version/visibility/quota/deprecation | 不做多租户平台化（当前单主体） |
| P6 | **事件驱动 + 幂等 + 结构化错误** | MCP 2026-07-28 RC、36 Signal Bus | MCP 官方承认还缺三件：身份透传、自适应工具预算、结构化错误语义——**正好是我们的 Mandate/预算/error_code**，说明方向对 | 不把 MCP 当内部总线（热路径仍 in-process） |
| P7 | **嵌入式查询引擎 + 单二进制分发** | DataFusion、Polars、Arrow | L0 特征/指标/回测可用 DataFusion/Polars 思路（列式 + 向量化 + 可嵌入）；部署用单二进制减少环境漂移 | 不重写自有 DAL；先包一层 |

补充：**MCP 的规模事实**——2026 年 7 月 RC 引入无状态核心、Apps/Tasks 扩展、OAuth/OIDC 对齐与正式弃用策略；公开 server 超 1 万、SDK 月下载约 9,700 万、约 78% 企业 AI 团队已有 MCP agent。这说明"能力以协议暴露"已是事实标准，我们的 47 层方向正确，但**不能把协议层当内部调用层**。

---

## 4. 对 DreamBuddy 的映射：哪里该 Rust，哪里必须留 Python

### 4.1 分层判断

| 层/链 | 建议 | 理由 |
|---|---|---|
| **L0 数据面**（18/19/20/21/38） | **Rust 强候选**：采集归一化、清洗、特征、指标、回测、事件台账 | CPU/IO 密集、长期常驻、需要单二进制部署；DataFusion/Polars 已在 Rust 生态 |
| **L0 证据面**（45/48 度量、41 索引） | 事件台账与索引可 Rust；统计检验留 Python | 台账是高写入、低延迟、schema 稳定；统计检验迭代快 |
| **L1-B 交易热路径** | **边界可 Rust**：行情归一化、下单网关、风控前置校验；模型推理留 Python | 尾延迟与稳定性收益最大；但 50/23 的模型推理强依赖 Python 生态 |
| **L1-A/C** | 留 Python（或按需 Rust 化热点） | 规则/服务为主，性能非瓶颈，迁移收益低 |
| **L2 全部** | **必须留 Python** | LLM SDK、评测、研究迭代速度是核心竞争力；Rust 生态不成熟 |
| **MCP 网关 / 47** | Rust 候选（并发连接、单二进制） | 但当前规模不紧迫，排后 |

### 4.2 语言无关契约（先决条件）

若未来要换语言，契约必须满足：

1. **schema 不依赖 Python 类型**：JSON Schema / Protobuf，禁止 `dataclass` 直接作为跨进程契约；
2. **列式数据用 Arrow IPC**，不用 pickle/parquet 临时文件传参；
3. **进程内才用 PyO3**，且只允许值语义（禁止跨语言共享可变引用）；
4. **同一能力双实现时，共享同一组 golden 用例**，否则 shadow 无意义。

> 这条如果现在不做，未来每次 Rust 化都要重写契约——这是"最小骨架"阶段最值得提前锁的一件事。

### 4.3 迁移方法论（直接借用 GitHub 的三条经验）

1. **逐 PR / 逐能力迁移**，不做大爆炸（Bun 全量重写虽成功，但 19 个回归全部漏过 CI）；
2. **agent 不得编辑 oracle**（golden/断言由人维护或独立生成）；
3. **先翻译、后重构**：第一版保持行为等价，重构放第二轮；
4. 每个迁移单元必须挂 **shadow 一致率 + 可回退**（与我们 v0.3 的 DoD 一致）。

---

## 5. 不建议照搬的五件事

| 不做 | 原因 |
|---|---|
| 全量 Rust 重写 | 反例充分；我们的瓶颈是边界与验收，不是语言 |
| 引入 Temporal 集群 | 当前单主体、规模不足；先借 durable 语义，不借运维复杂度 |
| 把 L2 编排 Rust 化 | LLM 生态与迭代速度在 Python；收益远小于成本 |
| 把 MCP 当内部总线 | 热路径必须 in-process；MCP 是边界适配层 |
| 为 benchmark 而优化 | 多数案例的收益来自架构（去 GC、去 Node、列式），不是语言替换 |

---

## 6. 对 v0.3 路线（S0–S3）的修订建议

| 阶段 | 建议增补 | 理由 |
|---|---|---|
| S0 | 契约增加"语言无关"检查：schema 不依赖 Python 类型、列式数据走 Arrow IPC | 现在不做，未来换语言要重写契约 |
| S1 | 保持 Python，不引入 Rust | 先证明骨架与埋点 |
| S2 | 可选"sandbox 试点"：把 **事件台账写入** 或 **指标计算** 用 Rust 实现一版，与 Python 版 shadow 对比 | 低风险、可回退、能验证跨语言契约 |
| S3 | 迁移单元增加两项：`oracle 不可被 AI 编辑`、`先翻译后重构` | GitHub 的实证教训 |
| 全局 | 新增门禁 G-LANG：跨语言契约不得出现 Python 专有类型；新增 `unsafe` 必须登记并评审 | 防止"能编译"替代验收 |

---

## 7. 决策点（待确认）

| ID | 决策 | 推荐 | 影响 |
|---|---|---|---|
| D-12 | 语言策略 | **Python 大脑 + Rust 肌肉 + 语言无关契约**；不整体重写 | 决定 S0 契约设计与后续迁移成本 |
| D-13 | 首个 Rust 试点（若不试点则明确"暂不") | **事件台账写入** 或 **指标计算**（S2 可选，不阻塞主线） | 决定是否现在引入 Rust 工具链 |
| D-14 | durable execution 语义 | **借鉴语义、自研轻量版**（节点状态落盘 + 断点续跑 + 人工节点） | 决定 L2 编排改造范围 |
| D-15 | 跨语言契约格式 | **JSON Schema + Arrow IPC**；进程内才用 PyO3 | 决定契约是否可复用 |
| D-16 | 迁移纪律 | **逐能力迁移 + oracle 不可编辑 + 先翻译后重构** | 决定迁移 SOP |

---

## 8. 参考来源

**语言层 / 重构案例**
- [Built With Rust: ExpressVPN — Rust Foundation](https://rustfoundation.org/media/built-with-rust-expressvpn/)
- [Why Bun, GitHub, Ubuntu and Cloudflare moved to Rust, and what sceptics say — Sulat](https://news.sulat.com/2026/11/14/rust-rewrites/)
- [How Anthropic runs large-scale code migrations with Claude Code — Anthropic](https://claude.com/blog/ai-code-migration)
- [The Pulse: What can we learn from Bun's rapid Rust rewrite with AI? — Pragmatic Engineer](https://blog.pragmaticengineer.com/the-pulse-what-can-we-learn-from-buns-rapid-rust-rewrite-with-ai/)
- [How Discord Uses Rust in 2026 (二手)](https://rustify.rs/articles/rust-at-discord-2026)
- [Anthropic 团队零 Rust 经验起步（二手，36Kr）](https://36kr.com/p/4046323307205764)

**运行层 / 编排**
- [Temporal AI Agent Reference Architecture](https://go.temporal.io/platform-hub/ai-engineering/ai-reference-architecture)
- [Who needs workflows when you have agents? — Temporal](https://temporal.io/blog/who-needs-workflows-when-you-have-agents)
- [Amazon Bedrock AgentCore + Temporal Serverless Workers](https://temporal.io/blog/amazon-bedrock-agentcore-with-temporal-serverless-workers)
- [LangChain vs AutoGen 2026: LangGraph as a durable runtime](https://www.langchain.com/resources/langchain-vs-autogen)
- [Build highly scalable serverless LangGraph multi-agent systems — AWS](https://aws.amazon.com/blogs/machine-learning/build-highly-scalable-serverless-langgraph-multi-agent-systems-in-aws-with-amazon-bedrock-agentcore/)

**架构层 / 平面与治理**
- [What Are Management, Control, and Data Planes? — Spice AI](https://spice.ai/learn/management-control-and-data-planes)
- [Building an Agentic AI Platform on Amazon Bedrock AgentCore — AWS](https://aws.amazon.com/blogs/machine-learning/building-an-agentic-ai-platform-on-amazon-bedrock-agentcore/)
- [RICH: capability control plane / data plane 草案 — IETF](https://www.ietf.org/archive/id/draft-pelov-rich-architecture-00.txt)
- [Microservices vs Monolith: Why AI Agents Change the Answer — Rational Partners](https://rational.partners/insights/microservices-vs-monoliths-in-the-agentic-age)
- [Modular Monolith Instead of Microservices（2026 视角）](https://ntong.thetonggroup.com/wiki/articles/modular-monolith-instead-of-microservices.html)

**协议 / 框架 / 数据面**
- [MCP 2026-07-28 Release Candidate — MCP Blog](https://blog.modelcontextprotocol.io/posts/2026-07-28-release-candidate/)
- [Bridging Protocol and Production: Design Patterns for Deploying AI Agents with MCP — arXiv](https://arxiv.org/pdf/2603.13417)
- [Understanding How Enterprises Adopt MCP — arXiv](https://arxiv.org/pdf/2606.09182v1)
- [Rig: portable core, optional runtime](https://www.rig.rs/docs)
- [goose 2.0 architecture](https://goose-docs.ai/blog/2026/04/08/goose-acp-and-new-tui/)
- [Apache DataFusion Introduction](https://datafusion.apache.org/user-guide/introduction.html)
- [Polars Open Source](https://pola.rs/open-source/)

> 注：标注"二手"或来自聚合站点的数字，引用前需回到官方原文核对；本报告不把这些数字作为验收依据。
