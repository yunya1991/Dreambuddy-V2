# RESEARCH-20261127 — Rust 在 AI 领域的最新架构趋势

> **版本**: v0.1
> **日期**: 2026-11-27
> **状态**: 调研报告（结论待决策，不构成实施授权）
> **定位**: 在上一篇 [AI 时代架构重构与 Rust 化调研](./RESEARCH-20261127-AI-NATIVE-ARCH-AND-RUST.md) 基础上，聚焦 **Rust 在 AI 栈中的真实位置**：推理、Agent 运行时、网关、检索、数据格式、沙箱、协议、可观测。
> **服务对象**: [DESIGN-20261127-ENGINEERING-ARCHITECTURE.md](./DESIGN-20261127-ENGINEERING-ARCHITECTURE.md) §14（语言与运行时边界）
> **证据分级**: A=官方文档/官方发布；B=一手工程复盘；C=二手聚合/评测文章（只作线索）

---

## 0. 摘要（五条）

1. **2026 年 Rust 已跨过"实验"进入"生产可用"，但只在推理与 Agent 层；训练仍牢牢在 Python。** 一句话选型规则：**用 Rust 把 Python 移出生产服务路径，不要用 Rust 重造训练路径。**
2. **推理侧已形成三档**：Candle（Adopt，轻量嵌入、无 Python 运行时）、mistral.rs（Trial，OpenAI 兼容的自托管服务）、Burn/CubeCL（Assess，多后端 GPU 内核，训练仍早期）。
3. **Agent 运行时出现"单二进制 + 扩展优先"范式**：Rig（可移植 core + 可选 runtime）、Goose（Rust 原生、扩展优先、MCP）、ADK-Rust（agent/workflow/tool/state 统一类型系统）。二手评测称 Rust 原生 Agent 框架内存约低 5×、延迟低 25–44%，但需回原文核对。
4. **数据与检索平面已经 Rust 化**：Qdrant 原生 Rust、Chroma 从 Python 重写为 Rust core、Lance/Vortex 为 AI 原生列式格式、DataFusion/Polars 为嵌入式查询引擎。**结论：向量检索与列式格式不要自研。**
5. **协议与沙箱成为新的架构边界**：官方 `rmcp` 3.12 实现 MCP `2026-07-28` 稳定规范（无状态核心 + 发现协商）；WASM（Wasmtime/Wassette）成为 Agent 工具沙箱的主流选项，但 2026 年出现过 Wasmtime 文件系统沙箱绕过 CVE——沙箱不是银弹。

---

## 1. 趋势全景（先看这张表）

| 趋势 | 代表项目 | 成熟度 | 对 DreamBuddy 的动作 |
|---|---|---|---|
| T1 推理运行时 Rust 化 | Candle / mistral.rs / Burn+CubeCL | Adopt / Trial / Assess | 仅小型本地模型（FinBERT 类）评估 Candle/ort；LLM 仍走云 API |
| T2 Agent 运行时与 Harness | Rig / Goose / ADK-Rust | Trial | 借"单二进制 + 扩展优先 + 类型化事件"设计，不替换 DSH |
| T3 AI Gateway / LLMOps | TensorZero（Rust，<1ms P99） | Trial（项目风险高） | 借"网关 + 观测 + 评测同库"模式，不引入其部署 |
| T4 检索与列式数据平面 | Qdrant / Chroma(Rust core) / Lance / Vortex / DataFusion | Adopt（选型）/ Assess（格式） | **不自研向量库**；契约用 Arrow IPC，格式再评估 Lance/Vortex |
| T5 Agent 沙箱与插件 | Wasmtime / Wassette / Firecracker | Trial | 53 Cordis 插件优先 WASM 组件，而非进程内 import |
| T6 Agent 协议 | rmcp（MCP 2026-07-28） | Adopt（客户端）/ Trial（服务端） | 47 网关可评估 rmcp；内部热路径仍 in-process |
| T7 可观测与评测闭环 | TensorZero、OTel、ClickHouse | Trial | 借"trace + feedback + eval 同库"，落到我们的三台账 |

---

## 2. 七条趋势详解

### T1 推理运行时：Rust 的定位是"删掉生产环境里的 Python"

| 项目 | 定位 | 关键事实 | 成熟度 |
|---|---|---|---|
| **Candle**（Hugging Face） | 极简 ML/推理框架，PyTorch 风格 API，CUDA/Metal | `candle-transformers` 2026-01 到 0.9.2；无需 Python 运行时，容器更小、冷启动更快；仍是 pre-1.0 | **Adopt**（推理） |
| **mistral.rs** | 多模态 LLM 推理/服务引擎，OpenAI/Anthropic 兼容端点 | 45+ 模型架构、PagedAttention、连续批处理、投机解码、量化；可从树莓派跑到 CUDA 机器 | **Trial**（自托管服务） |
| **Burn + CubeCL** | Rust 张量库/训练框架，多后端 GPU 内核 | 0.20 统一 CPU/GPU kernel（CUDA/ROCm/Metal/Vulkan/WebGPU）；0.21 框架开销最多降 8×；训练生态仍早期 | **Assess** |

**架构含义**：Rust 推理的价值不在"比 Python 快多少"，而在**部署面缩小**——没有 Python 运行时、没有 venv 漂移、单二进制、冷启动可控。这正好对应我们云端部署的痛点。

### T2 Agent 运行时：从"框架"变成"运行时 + 扩展"

- **Rig**：可移植 core（provider/tool/vector-store 契约）+ 可选 runtime，agent loop 在其上；可编译到 WASM。定位是"库"，不是平台。
- **Goose**（Linux Foundation AAIF）：Rust 原生、单二进制、扩展优先、MCP、多阶段安全审查栈；2.0 把 CLI/桌面/服务统一到一套 agent 协议。
- **ADK-Rust**：Google ADK 的 Rust 移植，agent/workflow/tool/state/server 编译进同一类型系统；同时支持 MCP/A2A/ACP/AWP 客户端与服务端角色。
- **共同范式**：**agent 是一等异步组件，发出类型化事件；扩展通过协议加载，不通过 import 加载。**

### T3 AI Gateway：Rust 网关 + 观测/评测同库

TensorZero 用 Rust 写网关，官方称极端负载下 P99 额外开销 <1ms；把推理 trace、下游指标、自然语言反馈统一存 ClickHouse，并在同一系统里做启发式/LLM judge 评测与实验。

**但要注意项目风险**：有资料显示其主仓库已被归档（需核实）。这说明 **Rust AI 基础设施也可能"项目死亡"**——选型要看治理与退出成本，不只看性能。

### T4 检索与数据平面：已经 Rust 化，且分工清晰

| 项目 | 角色 | 关键点 |
|---|---|---|
| Qdrant | 向量搜索引擎 | 全 Rust、SIMD + 自研存储 Gridstore；官方明确"生产 AI 关键路径不能有 GC 停顿" |
| Chroma | 嵌入式/服务端向量库 | 核心已从 Python 重写为 Rust，支持进程内运行 |
| Lance | AI 原生列式格式 | 内置 ANN 索引，适合向量+多模态数据 |
| Vortex | 列式压缩/扫描格式 | 无原生向量索引；零拷贝 Arrow 互操作；官方称随机读比 Parquet 快 100×、扫描快 10–20×（需按场景验证） |
| DataFusion / Polars | 嵌入式查询引擎 | Rust + Arrow，可作为其他系统的底座；Python 绑定成熟 |

**架构含义**：检索与列式格式是"买/用"而不是"造"的领域。我们自研向量索引或列存格式，投入产出比极低。

### T5 沙箱与插件：WASM 成为 Agent 工具的执行边界

- Wasm 插件只能访问宿主显式导入的 host functions，不能直接 syscall、不能越界访问内存、默认无文件/网络权限。
- **Wassette**（微软）：通过 MCP 运行 Wasm Component，从 OCI registry 拉取，deny-by-default 权限。
- **Wasmer SDK**：本地沙箱，无需 Docker/VM，可作为库嵌入 Python/JS/Rust 应用。
- **反面证据**：2026 年 Wasmtime 出现 CVE-2026-47261（沙箱可写只读文件），说明**沙箱实现本身也要持续打补丁**；高安全场景仍需 Firecracker/gVisor 级隔离。

### T6 协议：MCP 稳定版 + 官方 Rust SDK

`rmcp` 3.12 实现 MCP `2026-07-28` 稳定规范，兼容 `2025-11-25` 及更早；新特性包括服务发现与协商、传输中立。工程文章指出：MCP 工具调用是 I/O 密集，Rust 的价值不是速度，而是**用所有权与类型系统把工具边界钉死**（长驻进程、批量部署时尤其明显）。

### T7 可观测与评测：从"日志"变成"数据集"

TensorZero 的模式值得注意：**每一次推理的 trace + 反馈 + 评测结果进同一个库**，然后用这份数据做优化。这与我们"三台账 + golden + 门禁"的方向一致，差别是它把"评测"做成了产品能力。

---

## 3. 三种架构形态对比

| 形态 | 组成 | 优点 | 代价 | 适用 |
|---|---|---|---|---|
| **Python-centric** | 全 Python，Rust 仅工具链（uv/ruff/tokenizers） | 迭代最快、生态最全 | 部署面大、尾延迟不可控、GC 抖动 | 研究/早期产品 |
| **Rust-centric** | 全 Rust（Rig/ADK-Rust/Burn） | 单二进制、内存安全、尾延迟稳 | LLM/训练生态弱、人才与迭代成本高 | 边缘/嵌入式/高并发服务 |
| **Hybrid（推荐）** | Python 做控制面与模型，Rust 做数据面与热路径；契约用 Arrow/JSON | 兼顾迭代速度与运行稳定性；可逐组件替换 | 多一套工具链与契约治理 | 我们当前阶段 |

**Hybrid 的成败只看一件事**：契约是否语言无关、组件是否可单独拔掉。否则就退化成"两套系统互相调用"。

---

## 4. 对 DreamBuddy 的具体映射

| 我们的位置 | 建议 | 依据 |
|---|---|---|
| L0 数据/特征/回测 | 用 DataFusion/Polars 思路（列式+向量化）；Rust sidecar 试点候选 | T4；上一篇的 Rust 试点结论 |
| L0 向量检索（4-MEMORY/2-KNOWLEDGE/41 索引） | **不自研**，评估 Qdrant（服务端）或 Chroma（嵌入式） | T4；自研索引 ROI 极低 |
| L0 事件台账 | Rust sidecar 首选试点（高写入、schema 稳定） | D-13；T4/T7 |
| L1 小型本地模型（FinBERT/分类器） | 评估 Candle/ort，仅当延迟或部署面成为瓶颈 | T1 |
| L1 交易热路径 | 行情归一化/下单网关可选 Rust；模型推理留 Python | 上一篇结论 |
| L2 编排/研究 | 保持 Python | T1/T2 的生态现实 |
| 47 MCP 网关 | 评估 `rmcp` 做客户端/服务端；内部仍 in-process | T6 |
| 53 Cordis 插件生态 | **优先 WASM Component 沙箱**，deny-by-default 权限；不用进程内 import | T5；与"先消费→再封装→后治理"一致 |
| 可观测 | 三台账 + golden + 评测同库；可参考 TensorZero 的数据模型 | T7 |

---

## 5. 风险与反趋势

| 风险 | 证据 | 对策 |
|---|---|---|
| 项目死亡 | TensorZero 主仓库被归档（待核实） | 选型看治理与退出成本；契约隔离，保证可替换 |
| 沙箱本身有漏洞 | Wasmtime CVE-2026-47261 | 沙箱 + 最小权限 + 及时升级；高安全场景用 microVM |
| 生态年轻/破坏性变更 | Candle pre-1.0；Burn 0.x；swiftide 0.x | 锁版本、隔离在边界内、不进入核心契约 |
| 维护者 bus factor | mistral.rs 开发集中 | 只用于可替换的服务层，不深度绑定 |
| 多语言运维成本 | 双工具链、双 CI、跨语言调试 | 只在 S2 引一个 sidecar；G-LANG 门禁 |
| 性能叙事失真 | 多为厂商/二手 benchmark | 用自己的 golden 与 shadow 验证，不采信绝对值 |

---

## 6. 对 S0–S3 的修订建议

| 阶段 | 建议增补 |
|---|---|
| S0 | 契约补 Arrow IPC/JSON Schema；新增 **G-RUST** 门禁：Rust 组件不得跨层回调、不得共享内存、必须可单独 kill |
| S1 | 不变（纯 Python） |
| S2 | Rust 试点候选扩为三个，按 ROI 排序：① 事件台账写入 ② 指标计算 ③ MCP 网关（rmcp）；仍只选一个 |
| S3 | 新增两项评估：① 向量检索用 Qdrant/Chroma 替换自研 ② 53 插件改 WASM 沙箱 |
| 全局 | 新增"依赖退出成本"评审：任何 Rust 依赖必须能在一个迭代内替换回 Python |

---

## 7. 决策点（待确认）

| ID | 决策 | 推荐 | 影响 |
|---|---|---|---|
| D-17 | 向量检索是否自研 | **不自研**；S3 评估 Qdrant（服务端）或 Chroma（嵌入式） | 决定 4/2/41 的检索底座 |
| D-18 | 53 插件执行模型 | **WASM Component 沙箱 + deny-by-default**（S3 评估） | 决定插件安全边界 |
| D-19 | 47 MCP 网关实现 | 现状 Python；**S2 可把 rmcp 列入试点候选** | 决定网关语言与并发模型 |
| D-20 | 列式格式 | **S0 只锁 Arrow IPC**；Lance/Vortex 进 S3 评估 | 决定存储格式演进路径 |

---

## 8. 参考来源

**推理与训练**
- [Rust for AI: A Crate Radar on the Agent and Inference Stack — Decebal Dobrica](https://decebaldobrica.com/blog/2026-06-18-rust-ai-crate-radar-agents-inference)
- [Candle (HuggingFace Rust ML) — AI Wiki](https://aiwiki.ai/wiki/candle_hf)
- [mistral.rs — crates.io](https://crates.io/crates/mistralrs/0.7.0-alpha.4)
- [mistral.rs — EveryDev](https://www.everydev.ai/tools/mistral-rs)
- [Burn 0.20.0: Unifying CPU & GPU kernels with CubeCL](https://burn.dev/blog/release-0.20.0/)
- [Burn 0.21.0: Up to 8× Lower Framework Overhead](https://burn.dev/blog/release-0.21.0/)
- [burn 0.22.0 — docs.rs（后端矩阵）](https://docs.rs/crate/burn/0.22.0)

**Agent 运行时**
- [Rig 文档：portable core, optional runtime](https://www.rig.rs/docs)
- [goose 2.0 beta：new architecture and clients](https://goose-docs.ai/blog/2026/04/08/goose-acp-and-new-tui/)
- [ADK-Rust：Build Production AI Agents in Rust](https://adk-rust.com/en)
- [adk-rs：Rust port of Google ADK — docs.rs](https://docs.rs/crate/adk-rs/latest)

**网关 / 可观测**
- [TensorZero Gateway Overview](https://www.tensorzero.com/docs/gateway/)
- [TensorZero vs LiteLLM](https://www.tensorzero.com/docs/comparison/litellm)
- [7 Open-Source LiteLLM Alternatives (2026) — API7（含归档提示）](https://api7.ai/litellm-alternative)

**检索 / 数据格式**
- [Qdrant：built entirely in Rust](https://qdrant.tech/)
- [Qdrant：Why Rust-native（Series B 公告）](https://qdrant.tech/blog/series-b-announcement/)
- [Best Open Source Vector Databases in 2026 — Chat2DB（Chroma Rust core）](https://chat2db.ai/resources/blog/best-open-source-vector-databases-2026)
- [Vortex 官网](https://vortex.dev/)
- [Lance vs Vortex — Zilliz](https://zilliz.com/ai-faq/lance-vs-vortex)
- [Apache DataFusion Introduction](https://datafusion.apache.org/user-guide/introduction.html)
- [Polars Open Source](https://pola.rs/open-source/)

**沙箱 / 协议**
- [Sandboxing LLM Agent Tool Plugins with WebAssembly](https://www.systemshardening.com/articles/wasm/wasm-ai-plugin-sandboxing/)
- [Wassette: WebAssembly-based tools for AI agents — Microsoft](https://opensource.microsoft.com/blog/2025/08/06/introducing-wassette-webassembly-based-tools-for-ai-agents/)
- [Wasmer SDK: Local Sandboxes for AI Agents](https://wasmer.io/posts/wasmer-local-sandboxes-for-ai-agents)
- [CVE-2026-47261: Wasmtime 文件系统沙箱绕过](https://helixar.ai/press/cve-2026-47261-wasmtime-wasi-sandbox-bypass/)
- [rmcp 3.12.0（MCP 2026-07-28）](https://crates.io/crates/rmcp/3.12.0)
- [Building MCP Servers in Rust — mech.app](https://www.mech.app/articles/building-mcp-servers-in-rust-what-the-rmcp-sdk-reveals-about-type-safe-agent-tool-boundaries/)

> 注：二手来源的倍数与百分比（如"内存低 5×""延迟低 25–44%""随机读快 100×"）未作为设计依据，仅用于判断趋势方向。
