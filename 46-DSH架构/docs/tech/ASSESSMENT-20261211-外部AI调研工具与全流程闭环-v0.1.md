# ASSESSMENT-20261211：外部 AI 调研工具与全流程闭环 v0.1

> **日期**：2026-12-11 ｜ **范围**：前端能力开关、外部 AI（千问/元宝/DeepSeek 网页版或 API）、本地工具、应用工具、DSH 闭环编排
> **方法**：仓库代码只读审计 + 官方条款/文档核查 + 本地依赖实测；**未做网页版真实压测，未做账号风控实验**
> **一句话**：方向成立，但主价值不在“免 token 调网页版”，而在**把外部 AI 降级为可开关、只读、可复核的“研究员工具”**，再用本地评测/回测做最终裁决。你们已经有这套闭环约 70% 的骨架（D3D + 45 + GateFlow），缺的是**能力开关、证据契约、停止条件**三件套。

---

## §0 结论（先看五条）

1. **你说的闭环，本质就是已有的 D3D 脑暴决策闭环**：`调研 → 提案 → 辩论 → 实验 → 决策 → 授权 → 派发 → 再验收`，且已明确“执行归 DSH、提案归 Hermes、决策归 Council、授权归人”。见 [SPEC-P0-D3D v0.2](./SPEC-P0-D3D-BRAINSTORM-DECISION-LOOP-v0.2.md)、[brainstorm_ticket.py](../../../34-前端应用训练系统/core/brainstorm_ticket.py)、[assist_request.py](../../../34-前端应用训练系统/core/assist_request.py)。
2. **“网页版当模型”不是最优落点**。网页版账号单流、会过期、有风控与封号风险、ToS 明确限制自动化；而 `qwen-turbo` 约 ¥0.3/¥0.6 每百万 token，1,000 问/天约 ¥28/月。**省下的钱远小于维护与事故成本**。
3. **Browser-Use 不适合放进每次提问的主链路**。它每一步都要 LLM 判断，反而增加 token 与延迟；“Playwright 管生命周期 + Browser-Use 判断”只适合做**登录/反爬/页面改版时的修复助手**，不适合做生产问答通路。
4. **真正该先建的是“外部研究员工具”契约**：外部 AI 只返回 `claims + sources + confidence + testable_predictions`，无执行权、无写权限；每条结论要么有来源，要么标记为假设；进入方案前必须能被本地数据/回测/45 评测复核。
5. **开关必须是策略而不是提示词**：默认关闭、按会话开启、有预算/超时/最大轮次、可一键 kill；在 Router/工具层强制执行，不能靠模型自觉。

**建议路线**：P0 先做“官方 API 版外部研究员 + 闭环门禁 + 证据账本”（合规、可验证、低成本）；P1 接入 D3D Ticket 与 45 评测；P2 再把网页版作为**单用户、低频、只读**的实验通道挂在开关后面；P3 才做应用工具（浏览器/外部 App）的动作执行，并保留人工审批。

---

## §1 需求转译：把你的话变成 5 条可判定需求

| ID | 需求 | 可判定标准 |
|---|---|---|
| R1 | **联网/外部 AI 开关** | 默认关；用户显式开启；前端可见当前状态；有调用上限、超时、成本预算；可随时关闭 |
| R2 | **外部 AI 只做研究/提案** | 不写生产库、不下单、不改配置、不直接创建 DSH Ticket；只读工具白名单 |
| R3 | **全流程闭环** | 调研→评估→规划→落地→评测验证；失败可回到“再探讨”，但有最大轮次与停止条件 |
| R4 | **验证归本地** | 采纳与否由本地数据/回测/45 评测决定，不由外部 AI 的自信程度决定 |
| R5 | **全链路可审计** | 每次外部调用有 `trace_id`、提供方、耗时、成本、来源、证据引用；可回放 |

> 关键区分：**“联网搜索”与“外部 AI 调研”是两种能力**。前者是取网页事实（已有 Tavily），后者是让另一个模型做归纳/方案/反例。开关应能分别控制。

---

## §2 现状盘点（代码事实）

### 2.1 闭环骨架已经存在（这是最大的复用点）

| 能力 | 现状 | 证据 |
|---|---|---|
| D3D 脑暴决策闭环 | v0.2 契约已落地；T0–T3 分级、状态机、七条不变式 | [SPEC-P0-D3D v0.2](./SPEC-P0-D3D-BRAINSTORM-DECISION-LOOP-v0.2.md) §0–§2 |
| 外援请求 AssistRequest | 默认异步非阻塞、只读、`allowed_tools/forbidden_tools`、预算、每 Ticket ≤2 次、同 need 去重 | [assist_request.py](../../../34-前端应用训练系统/core/assist_request.py#L32-L69) |
| 决策记录与派发 | 只消费 `adopted` 且未过期、哈希一致的 DecisionRecord；否则不派发 | [decision_record.py](../../../34-前端应用训练系统/core/decision_record.py)、[brainstorm_dispatcher.py](../../../34-前端应用训练系统/core/brainstorm_dispatcher.py#L56-L102) |
| 审批唯一真相 | GateFlow 是唯一审批写入口，ApprovalBridge 唯一写入者 | [D3D HI-3/HI-7](./SPEC-P0-D3D-BRAINSTORM-DECISION-LOOP-v0.2.md#L25-L34) |
| 统一评测收口 | PASS / BLOCK / INCONCLUSIVE；证据包、统计置信、可复算 | [45-评测系统 SPEC](../../../45-评测系统/SPEC-评测系统.md#L16-L35) |
| 前后端对话入口 | `/api/agent/chat`：L1 确定性直答优先（零 token）→ 未命中再走 LLM | [route.ts](../../../3.1-FRONTEND/src/app/api/agent/chat/route.ts#L1-L17) |
| 模型 Provider | env 驱动 `openai-compatible`，可指向 Qwen/DeepSeek/本地网关 | [providers.ts](../../../3.1-FRONTEND/src/lib/agent/providers.ts#L108-L143) |
| 算力计量 | `reserve → settle`，按 token/工具/回测等维度记 CU | [meter.ts](../../../3.1-FRONTEND/src/lib/billing/meter.ts#L1-L39) |
| 联网搜索 | Tavily 已用于数据补齐与路径 C 兜底 | [tavily-service.ts](../../../3.1-FRONTEND/src/lib/tavily-service.ts#L1-L90) |

**判断**：不需要再造一个“通用 Agent 主循环”。需要的是在 D3D 上增加一个 **Research Provider 适配器**，以及一个**能力开关/策略层**。

### 2.2 工具底座也已具备

| 类型 | 已有能力 | 证据 |
|---|---|---|
| 浏览器 | Playwright 多模式（内置 Chromium / CDP 连接真实 Chrome / headed/headless） | [browser_connector.py](../../../30-真实环境交互系统/core/browser_connector.py#L30-L81) |
| AI 浏览器 | Browser-Use 包装 + 三重验证（DOM/截图/网络） | [ai_agent.py](../../../30-真实环境交互系统/core/ai_agent.py#L1-L21) |
| 无头常驻先例 | MRA 的 Playwright `launch_persistent_context`、Chrome Cookie 导入、人工登录兜底 | [twitter.py](../../../59-通用组件管理/components/mobile-reservation-assist/skill/scripts/twitter.py#L216-L293) |
| 网页兜底 | 18 域 Playwright 渲染后再解析 | [playwright_fallback.py](../../../18-数据获取中心/data_center/crawler/playwright_fallback.py#L14-L31) |
| 工具注册 | 47 MCP 能力注册表与网关 | [mcp_capabilities.yaml](../../../47-MCP管理系统/registry/mcp_capabilities.yaml) |
| 常驻进程 | 本地 27+ LaunchAgents（含 datacenter/dc-scheduler/dreamos/mra 等） | [start-local-all.sh](../../../37-一键启动脚本/start-local-all.sh#L9-L42) |
| 本地依赖实测 | `playwright 1.63.0`、`browser-use 0.12.6` 已安装 | 2026-12-11 本机实测 |

**判断**：技术可行性不是瓶颈；瓶颈是**治理与验证**。

---

## §3 三条外部 AI 接入路线对比

| 维度 | A. 官方 API / 兼容网关 | B. 网页版协议客户端 | C. Playwright UI + Browser-Use 判断 |
|---|---|---|---|
| 做法 | 走 Qwen/DeepSeek 官方 API 或 openai-compatible 网关 | 用网页端 token/cookie 调其内部接口（含 PoW） | 真浏览器点页面，Browser-Use 每步用 LLM 决策 |
| 合规 | ✅ 官方许可 | ⚠️ 非官方，受 ToS 限制 | ⚠️ 非官方，且更像“自动化操作账号” |
| 稳定性 | 高（有 SLA） | 中（token 过期、接口/WAF 变更） | 低（页面改版、验证码、风控） |
| 并发 | 按配额 | 免费账号通常单流 | 单浏览器上下文，基本串行 |
| 额外 token | 仅问答本身 | 几乎为零 | **每步都要 LLM，反而更贵** |
| 维护成本 | 低 | 中（协议/凭据/风控） | 高（选择器、视觉判断、人工接管） |
| 适用 | 生产主链路 | 单用户低频旁路 | 登录/反爬/改版修复助手 |

**结论**：
- **A 作为默认**：合规、低成本、可计量、可缓存。
- **B 作为可选实验通道**：只在“确实需要强模型且量很小”的个人场景开启；必须串行 + 缓存 + 熔断。
- **C 不进入问答主链路**：只用于“登录态修复、验证码人工接管、页面结构探测”。

### 3.1 为什么“零 token”是个伪命题

- Browser-Use 的每一步判断都需要模型；官方模型按百万 token 计价（输出约 $1–$15/M），复杂任务单次可达数万 token。
- 网页版虽然不烧 API token，但消耗的是**账号额度 + 账号风险 + 你的维护时间**，不是零成本。
- 真正接近零成本的是：**L1 确定性直答 + 结果缓存 + 小模型路由**（现有 `/api/agent/chat` 已具备前两项）。

---

## §4 能力开关设计（Capability Switch）

### 4.1 开关要管什么

| 维度 | 规则 |
|---|---|
| 默认值 | `external_ai.enabled=false`、`web_search.enabled=false` |
| 作用域 | 按会话/任务开启，不全局永久打开 |
| 预算 | `max_calls`、`max_cost_cny`、`timeout_s`、`max_rounds` |
| 权限 | 只读；禁止 `place_order`、`record`、写库、改配置 |
| 数据边界 | 出站字段白名单；禁止持仓、密钥、PII、交易参数 |
| 可见性 | 前端显示“正在使用外部 AI/联网”，回答标注来源与“未验证” |
| 终止 | 一键关闭 + 全局 kill switch + 失败熔断 |

### 4.2 注册表示例

```yaml
capabilities:
  - id: research.external_ai
    kind: ai_tool            # local | ai_tool | app_tool
    default: off
    scope: session
    read_only: true
    providers: [openai_compatible, qwen_web, deepseek_web]
    budget: {max_calls: 3, max_cost_cny: 0.5, timeout_s: 120, max_rounds: 3}
    outbound:
      allow: [public_question, public_url]
      deny: [positions, api_keys, account_ids, pii]
    requires_approval: false
    audit: true
```

### 4.3 强制点

- **Router 层**：`source=external_ai` 的请求只能命中 `read_only` 工具白名单。
- **工具层**：被禁工具直接返回 `ok:false, error_code=forbidden`，不依赖提示词约束。
- **审批层**：高风险动作仍走 GateFlow；外部 AI 不持有审批票。
- **计量层**：外部 AI 调用记 `plugin_runtime` 或新增 `external_research` 维度，避免绕过账本。

---

## §5 闭环编排设计（在 D3D 上扩展，不另起炉灶）

### 5.1 角色与权责

| 角色 | 定位 | 能做 | 不能做 |
|---|---|---|---|
| DSH | 执行内核 | 执行、回执、产出事实包 | 接受外部 AI 直接派活 |
| A 层 | 验收入口 | 识别缺口、立案 | 设计重做方案 |
| **Research Provider（新增）** | 外部研究员 | 调研、归纳、方案、反例、引用 | 写库、下单、改 Gate、自己批准 |
| Council | 决策层 | 辩论、对照实验、形成 DecisionRecord | 代替人工做高风险终审 |
| 人工/飞书 | 授权 | 高风险授权/否决 | 被 Agent 代替签字 |

> 这正好承接你上一轮的“网页版 AI 帮我们分析调研、出方案”，但把它固定在 **研究员席位**，而不是“另一个执行器”。

### 5.2 证据契约（最关键的新增件）

外部 AI 的返回不能是一段自由文本，必须是结构化对象：

```json
{
  "provider": "qwen-web",
  "question": "为什么近期某类策略回撤扩大？",
  "claims": [
    {
      "text": "结论一句话",
      "type": "fact | hypothesis",
      "source_url": "https://...",
      "quote": "原文片段",
      "confidence": 0.6
    }
  ],
  "conflicts": ["与本地数据冲突之处"],
  "testable_predictions": ["可用回测/数据验证的预测"],
  "cost": {"tokens": 0, "cny": 0},
  "trace_id": "rp-..."
}
```

**门禁规则**：
- `type=fact` 且无 `source_url/quote` → 降级为 `hypothesis`，不得进入方案。
- 进入 `DecisionRecord` 的每条事实，必须有本地可复核引用（数据表/回测/评测 run）。
- 外部 AI 的“建议”可以进入辩论，但**不能直接成为任务标题**。

### 5.3 闭环状态机与停止条件

沿用 D3D 状态机：

```text
open → researching → proposed → debating → experimenting
     → decided → authorized → dispatched → closed
                      ↘ escalated（超时/分歧过大）
                      ↘ cancelled（缺口消失/重复）
```

新增停止条件（防止无限“再探讨”）：

| 条件 | 动作 |
|---|---|
| 45 评测/回测 PASS | 结束 |
| 达到 `max_rounds`（建议 2–3） | 升级人工或转为“已知缺口” |
| 新增有效 claim 数 = 0 | 结束（信息增益耗尽） |
| 预算耗尽 | 结束并标注 partial |
| 连续两轮结论冲突且无法实验裁决 | 升级人工 |

### 5.4 端到端链路

```text
[前端：对话/开关/看板]
        │  开启 research.external_ai
        ▼
[DSH Router + Ticket/Mandate] ──────────► [GateFlow 唯一审批]
        │
        ├── 本地工具：DAL / 回测 / 45 评测 / 部署
        ├── AI 工具：官方 API / 网页版通道 / Tavily 搜索
        └── 应用工具：浏览器动作 / MCP / 外部 App
        │
        ▼  统一返回 ResearchResult / AssistResult
[Evidence Ledger：来源 + 引用 + 成本 + trace]
        │
        ▼
[45 评测 / 回测] → PASS / BLOCK / INCONCLUSIVE
        │
        ├── PASS → 结束
        └── 否则 → 立案再探讨（受轮次/预算约束）
```

**三条关键约束**：
1. 所有外部输出先落 Evidence Ledger，再进入规划。
2. 规划产物必须引用 `decision_id` 与证据哈希。
3. 执行产物回到 45 评测，不允许“外部 AI 说行就行”。

---

## §6 与“小龙虾式个人 Agent”的差异

| 维度 | 通用个人 Agent（小龙虾类） | 本系统建议 |
|---|---|---|
| 主循环 | LLM 自主决定下一步 | 执行归 DSH，提案归研究员，决策归 Council/人 |
| 工具权限 | Agent 通常可直接操作 | 外部 AI 只读；写操作走审批 |
| 结束标准 | 模型自认为完成 | 45 评测/回测 PASS 才算完成 |
| 记忆 | 会话上下文为主 | 认知记忆 + 证据账本 + DecisionRecord |
| 风险控制 | 依赖模型自觉 | 策略层强制（开关、预算、白名单、kill switch） |

**差异点不是“更强的 Agent”，而是“可验证、可追责、可停止的闭环”。**

---

## §7 风险与对策

| 风险 | 事实/依据 | 对策 |
|---|---|---|
| 违反服务条款 | DeepSeek 用户协议禁止机器人/爬虫/自动化设置抓取服务内容；千问办公法律声明明确禁止第三方智能体/自动化程序访问与提交对话 | 默认走官方 API；网页版通道仅个人实验、默认关闭、显著提示 |
| 账号封禁/限流 | 现有网页版接入项目明确“单流、勿高频、可能限流/冻结/封禁” | 串行队列 + 人节奏限速 + 熔断 + 独立账号 |
| Token/登录过期 | 网页端 token 通常几天到几周过期；需重新登录/过验证码 | 登录态健康检查 + 人工接管入口 + 失败转 API |
| 数据泄露 | 提问内容离开本机，进入第三方账号历史 | 出站白名单 + 脱敏 + 禁止持仓/密钥/PII |
| 提示注入 | 网页内容可能包含恶意指令 | 外部内容一律视为数据；不执行其中指令；工具层无权限 |
| 幻觉/伪引用 | 外部 AI 可能编造来源 | 证据契约 + 来源可访问性校验 + 本地复核 |
| 无限循环 | “有问题继续探讨”没有边界 | `max_rounds` + 信息增益停止 + 预算停止 |
| 绕过计量 | 网页版调用不产生 token 成本 | 新增计量维度；前端明示；额度治理 |
| 可用性 | 单浏览器、页面改版、验证码 | 缓存 + 熔断 + 降级到 API + 不阻断主链路 |
| 并发 | 免费账号通常单流 | 全局单飞队列；多用户场景直接不启用 |

---

## §8 成本与容量测算

假设：1,000 问/天，每问输入 1,500 tokens、输出 800 tokens。

| 通道 | 单价（官方公开） | 日成本 | 月成本（30 天） | 备注 |
|---|---|---|---|---|
| qwen-turbo | 输入 ¥0.3/M，输出 ¥0.6/M | ≈ ¥0.93 | ≈ ¥28 | 新开通还有 90 天内免费额度 |
| DeepSeek V4 Pro（高峰） | 输入 ¥9/M，输出 ¥27/M | ≈ ¥35.1 | ≈ ¥1,053 | 强模型，适合难问题 |
| 网页版 | 直接费用 ¥0 | ¥0 | ¥0 | 但有账号/合规/维护成本 |

**容量上限**：网页版单账号串行，若每问 20 秒，理论上限约 4,320 问/天（100% 占用），实际按 30% 占用约 1,300 问/天，且不能并发。**多用户前端不可行**；单用户低频可行。

**结论**：当中等模型即可满足时，API 成本约 ¥28/月，低于任何一次网页版通道故障的排查成本。

---

## §9 分阶段路线与门禁

### P0：外部研究员（官方 API 版）+ 开关 + 证据契约

- 新增 `research.external_ai` 能力注册与开关（默认关）。
- 实现 `ResearchProvider` 适配器：输入问题/上下文，输出 `ResearchResult`。
- 落 Evidence Ledger（来源、引用、成本、trace）。
- 闭环停止条件与预算控制。
- **不放网页版、不放 Browser-Use。**
- 门禁：无来源 claim 不得进入方案；外部调用 100% 可审计。

### P1：接入 D3D 与 45 评测

- 把 ResearchResult 接到 `AssistRequest` / `BrainstormTicket`。
- 建立 20–30 条 golden 任务，A/B 对比“有/无外部研究”的闭环成功率与成本。
- 45 评测新增“研究质量”评测器：引用覆盖率、claim 可验证率、冲突识别率。
- 门禁：A/B 有显著增益才继续；无增益则回退为纯本地流程。

### P2：网页版实验通道（可选）

- 协议级客户端（token/cookie + PoW），不做 UI 点击。
- 单用户、串行、缓存、熔断、人工登录接管。
- 前端明确标注“网页版（实验、可能失败）”。
- 门禁：7 天成功率 ≥95%、P95 延迟 ≤60s、每 100 次人工干预 ≤1 次；否则关闭。

### P3：应用工具动作执行

- 浏览器/MCP/外部 App 的动作工具，全部走审批与沙箱。
- 仅允许可逆、低风险动作；高风险动作人工确认。
- 门禁：零未授权写操作；所有动作可回放。

---

## §10 验收指标

| 指标 | 目标 |
|---|---|
| 引用覆盖率（claims 带来源比例） | ≥90% |
| claim 本地可复核率 | ≥80% |
| 闭环任务成功率（PASS/总数） | 相对基线提升 ≥10% 才保留 |
| 单任务成本 | 不超过预算上限 |
| 人工干预率 | ≤10% |
| 未授权写操作 | 0 |
| 外部通道 P95 延迟（若启用） | ≤60s |
| 网页版 7 天成功率（若启用） | ≥95% |

---

## §11 需要同步的文档/契约

| 对象 | 变更 |
|---|---|
| D3D SPEC | 增补 `ResearchProvider` 角色、`ResearchResult` 契约、停止条件 |
| 47 能力注册表 | 新增 `research.external_ai`、`web_search` 两个能力项 |
| 3.1 前端 | 增加“联网搜索/外部 AI”开关与状态徽标；透传 `trace_id` |
| 45 评测 | 新增研究质量评测器与 golden 集 |
| 35 认知 | 仅记录“有代价的教训/否决”，不记录问答轨迹 |

---

## §12 待你决策

1. **部署范围**：只服务本地单用户，还是未来要上云端多用户？（决定网页版通道是否有一票否决权）
2. **首要目标**：省钱，还是提升调研/方案质量？（决定先做 API 还是先做网页版）
3. **下一步**：先出 P0 SPEC（推荐），还是直接做一个小 PoC（单能力 + 20 条任务）？

---

## 参考来源

- [DeepSeek 用户协议（禁止机器人/爬虫/自动化抓取）](https://platform.deepseek.com/downloads/DeepSeek%20%E7%94%A8%E6%88%B7%E5%8D%8F%E8%AE%AE.pdf)
- [Qwen Usage Policy（平台滥用/模型抓取）](https://chat.qwen.ai/legal-agreement/usage-policy)
- [千问办公法律声明（禁止第三方智能体/自动化访问）](https://terms.alicdn.com/legal-agreement/terms/common_product_agreement/20261010113521202/20261010113521202.html)
- [dsh-deepseek-web（单流、token 过期、封号风险）](https://awesome-dsh-plugin.com/p/zgrajdnhj7806-svg/dsh-deepseek-web/)
- [dscli-agent（网页版作为模型、Cloudflare 人工检查）](https://pypi.org/project/dscli-agent/)
- [Browser-Use Models（按 token 计价）](https://docs.browser-use.com/open-source/models)
- [阿里云百炼 qwen-turbo 价格](https://help.aliyun.com/zh/model-studio/qwen-turbo)
- [DeepSeek API 价格](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)
- [腾讯元宝搜索 B 端 API（官方替代）](https://cloud.tencent.com/document/product/1806/121811)
- 本地代码证据：见 §2 各表链接
