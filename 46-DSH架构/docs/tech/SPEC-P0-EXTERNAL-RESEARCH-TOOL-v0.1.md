# SPEC-P0：外部 AI 研究员工具（External Research Tool）v0.1

- **版本**：v0.1 ｜ **日期**：2026-12-11 ｜ **状态**：🟡 草案（待评审）
- **归属**：46-DSH架构 / L2-K 决策编排（D3D 扩展）
- **上游**：[ASSESSMENT-20261211-外部AI调研工具与全流程闭环-v0.1](./ASSESSMENT-20261211-外部AI调研工具与全流程闭环-v0.1.md)
- **关系**：本文只做 P0（官方 API 版外部研究员 + 能力开关 + 证据契约 + 最小闭环控制）；网页版通道、Browser-Use、应用工具动作均不在 P0
- **一句话**：给系统加一个**默认关闭、只读、可复核**的“外部研究员”工具；它只产出带来源的结论，不执行任何动作；是否采纳由本地评测/回测决定。

---

## §0 结论与边界

### 0.1 P0 要交付什么

1. 一个能力开关：`research.external_ai`（默认关，按会话开启）。
2. 一个外部研究工具：`external_research`（官方 API，结构化输出）。
3. 一份证据契约：`ResearchResult` + 证据账本 JSONL。
4. 一条最小闭环：研究 → 方案 → 本地复核 → 通过/再探讨（最多 2 轮）。
5. 一套审计与计量：`trace_id`、提供方、模型、token、成本、来源。

### 0.2 P0 明确不做

| 不做 | 原因 |
|---|---|
| 千问/元宝/DeepSeek 网页版通道 | ToS、账号风控、单流、维护成本；见评估 §3/§7 |
| Browser-Use 驱动问答 | 每步消耗 LLM token，反而更贵、更慢 |
| 外部 AI 直接执行工具/写库/下单 | 违反 D3D HI-1/HI-4，外部 AI 无执行权 |
| 云端多用户共享账号 | 账号共享 + 合规 + 单流，直接否决 |
| 自动审批/自动采纳 | 采纳必须过 GateFlow 与本地评测 |

---

## §1 目标与非目标

### 1.1 目标

- **G1** 用户打开开关后，系统能调用外部 AI 做调研/方案/反例，并把结果结构化落库。
- **G2** 每条“事实型”结论必须有来源；无来源自动降级为“假设”。
- **G3** 外部研究结果不直接进入执行，必须经过本地数据/回测/45 评测复核。
- **G4** 全链路可审计、可回放、可计量；默认关闭、可随时 kill。
- **G5** 对现有链路 FAIL-OPEN：外部研究失败不阻断普通对话与交易主链路。

### 1.2 非目标

- 不追求“零 token”；P0 接受按量 API 成本（qwen-turbo 量级）。
- 不建设新的 Agent 主循环；复用 D3D 的 Ticket/DecisionRecord/GateFlow。
- 不替代 45 评测、27 治理、47 MCP 注册。

---

## §2 角色与不变式

### 2.1 角色

| 角色 | 权责 | 新增/复用 |
|---|---|---|
| DSH | 执行、回执、产出事实包 | 复用 |
| A 层 | 验收、立案 | 复用 |
| **Research Provider** | 调研、归纳、方案、反例、引用；只读 | **新增** |
| Council | 辩论、对照实验、DecisionRecord | 复用 |
| 人工/GateFlow | 高风险授权、最终否决 | 复用 |

### 2.2 新增不变式（在 D3D HI-1..7 之上）

| ID | 不变式 |
|---|---|
| **RI-1** | 外部研究工具只能返回数据，不得调用任何写工具或执行工具 |
| **RI-2** | `type=fact` 的 claim 若无 `source_url`，必须降级为 `hypothesis` |
| **RI-3** | 外部研究结果不得直接成为任务标题；必须经 Council/人工转成方案 |
| **RI-4** | 开关状态、预算、轮次必须在 Router/工具层强制执行，不得只写在 prompt |
| **RI-5** | 外部调用的出站内容必须过白名单/脱敏；禁止持仓、密钥、PII |
| **RI-6** | 外部研究失败必须 FAIL-OPEN，不影响主链路 |

---

## §3 契约

### 3.1 能力开关

```json
{
  "capability_id": "research.external_ai",
  "enabled": false,
  "scope": "session",
  "read_only": true,
  "provider": "qwen",
  "model": "qwen-turbo",
  "budget": {
    "max_calls": 3,
    "max_input_tokens": 12000,
    "max_output_tokens": 4000,
    "max_cost_cny": 0.5,
    "timeout_s": 120,
    "max_rounds": 2
  },
  "outbound": {
    "allow": ["question", "public_context"],
    "deny": ["positions", "api_keys", "account_ids", "pii"]
  }
}
```

**三层 gate（全部通过才执行）**：

1. 全局：`EXTERNAL_RESEARCH_ENABLED=true`（默认 `false`）。
2. 会话：请求体 `research_enabled === true`。
3. 策略：能力注册表中 `enabled=true && readonly=true`。

任一层不满足 → 返回 `{ ok:false, error_code:"capability_disabled" }`，不发起外部请求。

### 3.2 ResearchRequest

```ts
interface ResearchRequest {
  question: string;              // 必填，≤2000 字
  context?: string;              // 可选，≤8000 字，已脱敏
  intent: "research" | "critique" | "plan" | "explain";
  max_sources?: number;          // 默认 5，上限 10
  language?: "zh" | "en";
  trace_id: string;
  budget: {
    max_cost_cny: number;
    timeout_s: number;
  };
}
```

### 3.3 ResearchResult（唯一输出形态）

```ts
interface ResearchClaim {
  text: string;
  type: "fact" | "hypothesis";
  source_url?: string;
  quote?: string;
  confidence: number;            // 0–1
}

interface ResearchResult {
  provider: "qwen" | "deepseek" | "openai-compatible";
  model: string;
  question: string;
  summary: string;               // ≤800 字
  claims: ResearchClaim[];        // ≤12 条
  conflicts: string[];            // 与本地事实/彼此冲突
  testable_predictions: string[]; // 可回测/可验证的预测
  cost: { input_tokens: number; output_tokens: number; cny: number };
  latency_ms: number;
  trace_id: string;
  degraded?: boolean;
  error?: string;
}
```

**规范化规则（服务端强制）**：

| 输入情况 | 处理 |
|---|---|
| `claims` 为空 | 返回 `degraded=true`，`summary` 保留但不可入方案 |
| `fact` 无 `source_url` | 改为 `hypothesis`，`confidence = min(confidence, 0.4)` |
| `claims > 12` | 截断并标注 `truncated=true` |
| `summary > 800` 字 | 截断 |
| 输出非 JSON/校验失败 | 一次修复重试；仍失败 → `degraded=true` |

### 3.4 EvidenceRecord（证据账本）

追加写 JSONL，一行一条：

```json
{
  "evidence_id": "EV-...",
  "trace_id": "rp-...",
  "capability_id": "research.external_ai",
  "provider": "qwen",
  "model": "qwen-turbo",
  "question_hash": "sha256:...",
  "result_hash": "sha256:...",
  "claims_count": 5,
  "fact_count": 3,
  "source_urls": ["https://..."],
  "cost_cny": 0.01,
  "latency_ms": 4200,
  "created_at": "2026-12-11T..."
}
```

存储：`RESEARCH_EVIDENCE_DIR`（默认 `3.1-FRONTEND/runtime/research/`），文件名 `research_evidence-YYYYMMDD.jsonl`。只追加、不更新；读取按 `trace_id`。

### 3.5 与 D3D 的映射（P1 接入，P0 先留契约）

- `AssistRequest.task_type = "research"` → 调用 `research.external_ai`。
- `ResearchResult` → `AssistResult`：
  - `output = summary`
  - `evidence_refs = [evidence_id...]`
  - `status = degraded ? "partial" : "resolved"`
  - `cost_usd = cny / 7.2`（仅记录）
- `DecisionRecord` 只能引用 `evidence_refs`，不得引用未落账的外部文本。

---

## §4 执行链路

```text
前端开关 research_enabled=true
        │
POST /api/agent/chat { messages, research_enabled }
        │
  三层 gate 校验（全局/会话/注册表）
        │
   注入工具 external_research（仅本次请求）
        │
模型调用 external_research({ question, context, intent })
        │
POST/内部调用 /api/research/external
        │
ResearchProvider（官方 API，generateObject + zod 校验）
        │
规范化 → EvidenceRecord 追加 → 返回 ResearchResult
        │
模型基于 ResearchResult 组织回答；
fact 必须有来源，hypothesis 必须显式标注
        │
前端展示：来源列表 + “未验证/假设”徽标
```

### 4.1 代码落点（建议）

| 模块 | 路径 | 职责 |
|---|---|---|
| 类型与校验 | `3.1-FRONTEND/src/lib/research/types.ts` | `ResearchRequest/Result/Claim` + zod schema |
| Provider | `3.1-FRONTEND/src/lib/research/provider.ts` | 官方 API 调用、重试、超时、成本估算 |
| 规范化 | `3.1-FRONTEND/src/lib/research/normalize.ts` | fact→hypothesis、截断、去重 |
| 证据账本 | `3.1-FRONTEND/src/lib/research/evidence-ledger.ts` | JSONL 追加与按 trace 读取 |
| API | `3.1-FRONTEND/src/app/api/research/external/route.ts` | gate + provider + ledger，FAIL-OPEN |
| 工具 | `3.1-FRONTEND/src/lib/agent/research-tools.ts` | AI SDK `tool()`，仅开关开启时注入 |
| 注册表 | `3.1-FRONTEND/src/lib/agent/capability-registry.json` | 新增 `research.external_ai` 条目（只读、L2 允许） |
| 前端 | `ChatPanel` / `AgentChatPanel` | 开关 + 来源展示 + 状态徽标 |

> 不在 P0 改 Python D3D 代码；P1 再通过 JSONL/HTTP 把 `AssistRequest` 接到本工具。

### 4.2 超时与降级

| 场景 | 行为 |
|---|---|
| 未配置 API key | `degraded=true`，提示“外部研究未配置”，对话继续 |
| 超时（>120s） | 中止，返回 `partial`，保留已得内容 |
| 429/5xx | 指数退避 1 次；仍失败 → `degraded` |
| 输出校验失败 | 修复重试 1 次；仍失败 → `degraded` |
| 预算超限 | 拒绝本次调用，返回 `budget_exceeded` |

---

## §5 最小闭环控制（P0）

```text
用户问题
  → [可选] 外部研究
  → 本地事实/数据补齐
  → 形成方案（引用 evidence）
  → 本地复核（数据校验 / 回测 / 45 评测 stub）
  → PASS：结束
  → 不通过且轮次 < max_rounds：带着失败原因再研究
  → 轮次/预算耗尽：返回 partial + 缺口清单
```

**停止条件（命中即停）**：

| 条件 | 动作 |
|---|---|
| 本地复核 PASS | 结束 |
| `round >= max_rounds`（P0 默认 2） | 结束，返回缺口 |
| 连续两轮 `claims` 无新增 | 结束（信息增益为 0） |
| 预算/超时耗尽 | 结束，`partial` |
| 用户手动停止 | 立即结束 |

**P0 的“本地复核”可以是轻量 stub**：行情/财务类用现有数据接口校验数字；策略类调用现有回测入口；没有对应评测器时返回 `INCONCLUSIVE`，不允许默认 PASS。

---

## §6 观测与计量

| 指标 | 说明 |
|---|---|
| `research_calls_total` | 调用次数（按 provider/model/结果） |
| `research_fact_ratio` | fact claim 占比 |
| `research_source_coverage` | 带来源 claim / 总 claim |
| `research_degraded_ratio` | 降级比例 |
| `research_cost_cny` | 日/任务成本 |
| `research_latency_p95` | P95 延迟 |
| `research_evidence_orphan` | 无 evidence 的结果数（应为 0） |

计入现有 usage ledger：新增维度 `external_research`（按调用次数或 token），避免绕过计量。

---

## §7 云端多用户：用户“登录自身账号”怎么做

> 回答本轮问题：**可以，但不能让用户把账号密码交给云端代管。**
> 云端不登录、用户本地登录并授权的完整方案与可行性评估见 [云端本地协同评估 v0.1](./ASSESSMENT-20261211-云端本地协同-外部AI本地执行-v0.1.md)。

| 模式 | 做法 | 合规/安全 | 结论 |
|---|---|---|---|
| **D1 BYOK API Key** | 用户填自己的 Qwen/DeepSeek API Key；服务端加密存储或仅请求期使用 | ✅ 官方许可；责任清晰 | **云端默认推荐** |
| D2 官方 OAuth/授权 token | 平台若提供 OAuth，走授权码流程 | ✅ 最佳 | 有则优先 |
| D3 云端远程浏览器登录 | 云端 Chrome + noVNC/WebRTC，用户自己登录 | ⚠️ 仍受 ToS 限制；2FA/验证码、IP 信誉、多租户隔离风险高 | 不建议；单租户专用可评估 |
| D4 用户本机浏览器代理 | 云端下发任务，用户本机扩展/守护进程执行 | ✅ 不存凭据；⚠️ 依赖设备在线；ToS 仍需评估 | 可作为网页版唯一形态 |
| **禁止** | 代存账号密码、共享账号池、绕过验证码 | ❌ 安全责任 + 条款风险 | **硬禁止** |

**硬约束**：

1. 云端**不得**存储用户账号密码；只能存 API Key/OAuth token，且加密（AES-GCM，按用户派生密钥）、可撤销、可轮换。
2. 云端多用户**不启用**网页版 UI 自动化；网页版只允许 D4（用户本机）或单租户实验。
3. 每个用户独立配额、独立审计；禁止账号池与静默复用。
4. 用户授权必须显式、可撤回，并在界面说明“内容将发送给第三方模型”。

---

## §8 安全与合规

| 项 | 要求 |
|---|---|
| 出站脱敏 | 正则 + 字段白名单：密钥、地址、账号、持仓、订单参数一律拦截 |
| 提示注入 | 外部返回内容只作为数据；不拼接为系统指令；工具层无写权限 |
| 来源校验 | `source_url` 必须 http/https、可访问性抽检；失败标记 `unverified_source` |
| 数据保留 | 证据账本只存哈希、来源、摘要；不存完整敏感原文 |
| 条款 | P0 仅官方 API；网页版另行评审（见评估 §7） |
| 审计 | 每次调用记录调用者、会话、能力、预算、结果摘要；保留 ≥90 天 |

---

## §9 实施任务（TDD）

| ID | 任务 | 验收 |
|---|---|---|
| T1 | `types.ts` + zod schema | 单测：合法/非法/边界（claims 超限、summary 超长） |
| T2 | `normalize.ts` | 单测：fact 无来源→hypothesis；无 claims→degraded；去重 |
| T3 | `provider.ts` | 单测：超时、429、非 JSON、预算超限；mock 不真实联网 |
| T4 | `evidence-ledger.ts` | 单测：追加、按 trace 读取、并发追加不丢行 |
| T5 | `/api/research/external` | 路由测试：三层 gate、FAIL-OPEN、错误码 |
| T6 | `research-tools.ts` | 单测：开关关闭不注入；开启可调用；返回结构正确 |
| T7 | 能力注册表 + 前端开关 | 单测/组件测试：默认关、开启后可见、状态徽标 |
| T8 | 计量接入 | 测试：每次调用产生 1 条 usage 记录，金额在预算内 |

**TDD 顺序**：每项先写失败测试 → 最小实现 → 全量回归；禁止先写实现后补测试。

---

## §10 验收门禁（G-P0）

| 门禁 | 标准 |
|---|---|
| **G-P0-1 默认关闭** | 未显式开启时，外部请求数 = 0 |
| **G-P0-2 证据完备** | 100% `ResearchResult` 有 `evidence_id`；fact 无来源率 = 0 |
| **G-P0-3 只读** | 外部研究路径对写工具调用 = 0（静态 + 运行时断言） |
| **G-P0-4 FAIL-OPEN** | provider 全部失败时，普通对话仍 200 返回 |
| **G-P0-5 预算** | 单次/单会话成本不超预算；超限拒绝率 100% |
| **G-P0-6 可回放** | 任取 `trace_id` 可还原：请求、结果摘要、来源、成本 |

---

## §11 风险与回滚

| 风险 | 对策 |
|---|---|
| 外部模型编造来源 | 来源抽检 + `unverified_source` 标记 + 本地复核 |
| 成本失控 | 预算 + 缓存（同 question_hash 24h 内复用）+ 速率限制 |
| 数据泄露 | 出站白名单 + 脱敏 + 审计；敏感任务默认禁用 |
| 与 D3D 双写 | P0 只写证据账本；DecisionRecord 仍由既有流程唯一写入 |
| 回滚 | 关闭 `EXTERNAL_RESEARCH_ENABLED` 即完全回到现状；无 schema 迁移 |

---

## §12 待评审问题

1. P0 的“本地复核 stub”要不要直接接 45，还是先用 23 回测 + 数据校验两条？
2. `external_research` 是暴露给模型自动调用，还是只允许用户显式点“调研”触发？（P0 建议后者，降低滥用）
3. 证据账本落 `3.1-FRONTEND/runtime` 还是统一到 45 storage？（建议先本地，P1 迁 45）
4. 云端 BYOK 的 Key 存储：服务端加密库 vs 请求期透传不落盘？（建议先“不落盘”，最简）

---

## 参考

- [评估：外部 AI 调研工具与全流程闭环 v0.1](./ASSESSMENT-20261211-外部AI调研工具与全流程闭环-v0.1.md)
- [D3D 脑暴决策闭环 v0.2](./SPEC-P0-D3D-BRAINSTORM-DECISION-LOOP-v0.2.md)
- [DSH × Hermes 端到端架构 v1.0](./ARCHITECTURE-DSH-HERMES-END-TO-END-v1.0.md)
- [45 评测系统 SPEC](../../../45-评测系统/SPEC-评测系统.md)
- [能力注册表](../../../3.1-FRONTEND/src/lib/agent/capability-registry.ts)
- [对话入口 route.ts](../../../3.1-FRONTEND/src/app/api/agent/chat/route.ts)
