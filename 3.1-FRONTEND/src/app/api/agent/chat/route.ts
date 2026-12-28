/**
 * POST /api/agent/chat
 * 52-LobeHub 协议集成 Phase 1 — 内置 LLM 协议层入口（模型路由 + MCP 消费）。
 *
 * Body: { messages: UIMessage[], provider?: string, model?: string }
 *
 * 流程：L1 确定性直答优先（/api/data/query，命中则零 token 返回，不依赖 LLM）
 * → 未命中再 resolveAgentModel（env 驱动）→ null 则回显「模型未配置」文本流
 * → 否则 MCP client 取 cognition tools → streamText（stopWhen: stepCountIs(5)）
 * → toUIMessageStreamResponse()（供 @ai-sdk/react useChat 消费）。
 *
 * 边界（硬约束）：本层只做模型路由 + MCP 消费；禁止交易/策略/风控/记忆写能力；
 * 认知读写只经 L0 cognition 壳（写工具由服务端拒绝，天然只读）。
 *
 * FAIL-OPEN：任何异常/未配置 → 200 + { ok:false, data:null, degraded:true }，
 * 永不阻塞主链路。只读：GET/PUT/DELETE 返回 405。
 */
import { NextRequest, NextResponse } from "next/server";
import {
  convertToModelMessages,
  createUIMessageStream,
  createUIMessageStreamResponse,
  generateText,
  streamText,
} from "ai";
import type { Tool, UIMessage } from "ai";
import { resolveAgentModel } from "@/lib/agent/providers";
import { getAgentMcpTools } from "@/lib/agent/mcp-multi-shell";
import { createCapabilityTools } from "@/lib/agent/capability-tools";
import { selectCapabilities } from "@/lib/agent/capability-index";
import {
  AGENT_MAX_OUTPUT_TOKENS,
  AGENT_MAX_STEPS,
  AGENT_TEMPERATURE,
  AGENT_JUDGE_MAX_OUTPUT_TOKENS,
  buildChatSystem,
  parseStepVerdict,
} from "@/lib/agent/chat-prompt";
import {
  inspectToolResult,
  recordRunSummary,
  recordStep,
  withToolTelemetry,
} from "@/lib/agent/tool-telemetry";
import {
  filterToolsByProfile,
  resolveToolProfile,
} from "@/lib/agent/tool-profiles";
import { isEntitled } from "@/lib/product/entitlement";
import { isAdminSession } from "@/lib/auth-role";
import { l1BaseUrl } from "@/lib/l1-base-url";
import {
  estimateChatCu,
  hasCompute,
  reserveCu,
  settleReservation,
  type UsageInput,
} from "@/lib/billing/meter";
import { maybeWriteSessionSummary } from "@/lib/agent/distill-outbox";
import {
  buildTakeoverContext,
  reviewL1Answer,
  type GateInput,
  type GateResult,
} from "@/lib/l1-answer-guard";
import { emitMonitorEvent } from "@/lib/monitor-bus";
import { createTraceHandle } from "@/lib/agent/run-trace";
import { buildStopReason, deriveStopReason } from "@/lib/agent/stop-reason";
import { renderAgentSystemPrompt } from "@/lib/agent/prompt-runtime";
import {
  SACG_SPAN_TEXT,
  type ReasoningLang,
  resolveReasoningLang,
  systemLanguageDirective,
} from "@/lib/agent/reasoning-lang";
import { readTaskBoard, appendTaskEvents } from "@/lib/task-board/server-store";
import {
  blockingGates,
  buildGatePendingPayload,
} from "@/lib/task-board/gate-block";
import { getGateMode } from "@/lib/task-board/gate-policy";
import type { TraceSpan } from "@/types/run-trace";
import type { DataQualityItem, IntentDecision, TaskBoardEvent, TaskSummary } from "@/types/task-board";
import {
  assessComplexity,
  buildTaskSpec,
  inferIntent,
  type SelectedSkill,
} from "@/lib/task-board/spec-builder";
import type { ComplexityLevel, IntentType } from "@/lib/planner/planner-types";
import type { DecomposeResult } from "@/lib/task-board/decompose";
import { isResearchQuestion } from "@/lib/research/spec-builder";
import { buildAllowedFromTexts, checkNumberConsistency } from "@/lib/research/numeric-gate";
import { randomUUID } from "crypto";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// 内层 L1 直答超时：必须大于 /api/data/query 的脚本上限（30s），
// 否则冷启动时内层先断，L1 结果永远拿不到而掉到未配置的 LLM 链路
const L1_TIMEOUT_MS = 32_000;

/** L1 门禁的统一提示（关闭 Agent 且 G1 fail 时使用） */
const L1_GATE_FAIL_HINT = "L1 无法可靠回答该问题，请开启 AI Agent 后重试。";

function degraded(reason: string) {
  return NextResponse.json({
    ok: false,
    data: null,
    degraded: true,
    error: reason,
  });
}

/** 取最后一条用户消息的纯文本（L1 只看当前问题，不拼历史）。 */
function extractLastUserText(messages: UIMessage[]): string {
  for (let i = messages.length - 1; i >= 0; i--) {
    const msg = messages[i];
    if (msg?.role !== "user") continue;
    const text = (msg.parts ?? [])
      .filter((p): p is { type: "text"; text: string } => p?.type === "text")
      .map((p) => p.text)
      .join("")
      .trim();
    if (text) return text.slice(0, 2000);
  }
  return "";
}

/** 指代不清的短句（「继续」「这个」）需要先澄清对象，再执行。 */
const AMBIGUOUS_INPUT_RE =
  /^(继续|接着|这个|那个|上面|再来|搞一下|看看|处理一下|弄一下|改一下)[。！？!?\s]*$/;

function needsIntentClarification(text: string): boolean {
  const value = text.trim();
  if (!value) return false;
  return value.length <= 8 && AMBIGUOUS_INPUT_RE.test(value);
}

/** 用 UIMessage 文本流回显一段纯文本（useChat 可直接渲染，避免 JSON 信封导致「无返回」）。 */
/** data-task part 的唯一 id：同一批 agent.updated 的 seq/ts 相同，必须再带实体键 */
function taskEventPartId(event: TaskBoardEvent): string {
  const payload = (event.payload ?? {}) as Record<string, unknown>;
  const entity =
    payload.agent_id ??
    payload.role ??
    payload.gate_id ??
    payload.step_id ??
    payload.spec_id ??
    payload.node_id ??
    event.seq;
  return `${event.task_id}:${event.type}:${String(entity)}:${event.ts}`;
}

function textUiResponse(
  text: string,
  headers?: Record<string, string>,
  spans?: TraceSpan[],
  taskEvents?: TaskBoardEvent[],
  suggestions?: unknown[],
  relatedPredictionMarkets?: unknown[],
  reasoning?: string,
) {
  const stream = createUIMessageStream({
    execute: ({ writer }) => {
      // 先回放已产生的调度轨迹，前端右侧时间线可与正文同时出现
      for (const span of spans ?? []) {
        writer.write({ type: "data-trace", id: span.span_id, data: span });
      }
      // S→A 链路事件（拆解/门禁/派发）随消息下发，右侧看板据此展示
      for (const event of taskEvents ?? []) {
        writer.write({
          type: "data-task",
          id: taskEventPartId(event),
          data: event,
        });
      }
      // SPEC-54e：确定性联想推荐（可点击 chip），随答案一起下发
      if (suggestions && suggestions.length > 0) {
        writer.write({
          type: "data-suggestions",
          id: `suggestions-${randomUUID()}`,
          data: { suggestions },
        });
      }
      if (relatedPredictionMarkets && relatedPredictionMarkets.length > 0) {
        writer.write({
          type: "data-prediction-markets",
          id: `prediction-markets-${randomUUID()}`,
          data: { related_prediction_markets: relatedPredictionMarkets },
        });
      }
      // 思考链先于正文下发：前端折叠区渲染（L2 分支经 sendReasoning 自带，这里为确定性分支补齐）
      if (reasoning && reasoning.trim()) {
        const reasonId = randomUUID();
        writer.write({ type: "reasoning-start", id: reasonId });
        writer.write({ type: "reasoning-delta", id: reasonId, delta: reasoning });
        writer.write({ type: "reasoning-end", id: reasonId });
      }
      const id = randomUUID();
      writer.write({ type: "text-start", id });
      writer.write({ type: "text-delta", id, delta: text });
      writer.write({ type: "text-end", id });
    },
  });
  return createUIMessageStreamResponse({ stream, headers });
}

/**
 * L1 命中后的响应：先秒回确定性答案，再在同一条流里追尾 SACG 编排痕迹。
 *
 * 口径（用户 2026-12-28 确认）：「L1 先秒回，SACG 同时跑并追加结果」。
 * 历史缺陷：L1 命中直接 textUiResponse 返回，而 SACG 入口条件是 `!l1?.handled`，
 * 于是编排根本没跑，前端右侧调度轨迹与子 Agent 卡片永远是空的。
 * 顺序：轨迹快照/任务事件/推荐 → 正文（用户立即看到）→ SACG 轨迹 + data-sacg 载荷。
 * FAIL-OPEN：编排任何异常都不影响已写出的正文。
 */
function l1WithSacgFollowUp({
  answer,
  headers,
  trace,
  taskEvents,
  suggestions,
  relatedPredictionMarkets,
  question,
  hint,
  traceId,
  reasoningLang,
}: {
  answer: string;
  headers?: Record<string, string>;
  trace: ReturnType<typeof createTraceHandle>;
  taskEvents?: TaskBoardEvent[];
  suggestions?: unknown[];
  relatedPredictionMarkets?: unknown[];
  question: string;
  hint?: string;
  traceId: string;
  reasoningLang: ReasoningLang;
}) {
  const stream = createUIMessageStream({
    execute: async ({ writer }) => {
      for (const span of trace.history) {
        writer.write({ type: "data-trace", id: span.span_id, data: span });
      }
      for (const event of taskEvents ?? []) {
        writer.write({
          type: "data-task",
          id: taskEventPartId(event),
          data: event,
        });
      }
      if (suggestions && suggestions.length > 0) {
        writer.write({
          type: "data-suggestions",
          id: `suggestions-${randomUUID()}`,
          data: { suggestions },
        });
      }
      if (relatedPredictionMarkets && relatedPredictionMarkets.length > 0) {
        writer.write({
          type: "data-prediction-markets",
          id: `prediction-markets-${randomUUID()}`,
          data: { related_prediction_markets: relatedPredictionMarkets },
        });
      }
      // 秒回：正文先落，SACG 的痕迹在此之后追加（同一流，不阻塞用户看到答案）
      const id = randomUUID();
      writer.write({ type: "text-start", id });
      writer.write({ type: "text-delta", id, delta: answer });
      writer.write({ type: "text-end", id });

      // 追尾：挂上 sink 让编排产生的 span 实时进流（attach 之前的已回放）
      trace.attach((span) => {
        writer.write({ type: "data-trace", id: span.span_id, data: span });
      });
      try {
        const outcome = await runSacgOrchestration({
          question,
          hint,
          traceId,
          trace,
          reasoningLang,
        });
        if (outcome.uiPart) writer.write(outcome.uiPart);
      } catch (e) {
        console.warn(
          "[AgentChat] L1 追尾 SACG 失败（FAIL-OPEN）:",
          e instanceof Error ? e.message : e,
        );
      }
    },
  });
  // 追尾编排可能耗时数十秒（面板多席 × 本地模型），心跳避免代理按空闲掐断
  return withHeartbeat(createUIMessageStreamResponse({ stream, headers }));
}

interface L1Attempt {
  handled: boolean;
  answer: string;
  intent: string;
  data: unknown;
  routeSignal: GateInput["routeSignal"];
  suggestions: unknown[];
  relatedPredictionMarkets: unknown[];
  /** 数据取回时刻（/api/data/query 注入）；A1 三查的时间依据 */
  fetchedAt?: string;
}

/**
 * A1 三查：来源 / 时间 / 数值。
 *
 * 只判断「有没有」，不做语义判定——4B 的方向与重要度不可信（认知库 VM-1798147269869），
 * 因此这里不评价答案对不对，只把缺项如实暴露给 G 层与前端。
 */
function checkEvidence(attempt: {
  answer: string;
  data: unknown;
  fetchedAt?: string;
}): string[] {
  const gaps: string[] = [];
  const answer = attempt.answer ?? "";
  const data = (attempt.data ?? {}) as Record<string, unknown>;
  const hasSource =
    typeof data.source === "string" && data.source.trim().length > 0;
  if (!hasSource && !/来源[:：]|OKX|交易所|数据库/.test(answer)) gaps.push("来源");
  if (!attempt.fetchedAt) gaps.push("时间");
  if (!/\d/.test(answer)) gaps.push("数值");
  return gaps;
}

/**
 * DreamOS 只读信号（S 段意图 + C1 节点面）。
 *
 * 两条硬约束：
 * 1. 只补信号、不覆盖 3.1 的 inferIntent——实测 DreamOS 对「分析 ETH 趋势」只给
 *    MARKET_QUERY / 0.22 且 clarify_needed=true，拿它决策会把对话卡在澄清上；
 * 2. 全部 FAIL-OPEN——DreamOS 启动预热约 40s，未就绪时对话必须照常。
 */
const DREAMOS_INTENT_TIMEOUT_MS = 800;
const DREAMOS_NODES_TIMEOUT_MS = 500;
const DREAMOS_NODES_TTL_MS = 60_000;

function dreamosBase(): string {
  return process.env.DREAMOS_API_BASE?.trim() ?? "";
}

interface DreamOsIntent {
  intent_type: string;
  confidence: number;
  recommended_chain: string;
}

async function probeDreamOsIntent(text: string): Promise<DreamOsIntent | null> {
  const base = dreamosBase();
  if (!base || !text.trim()) return null;
  try {
    const res = await fetch(new URL("/api/v1/intent", base), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ user_input: text }),
      signal: AbortSignal.timeout(DREAMOS_INTENT_TIMEOUT_MS),
    });
    if (!res.ok) return null;
    const json = (await res.json()) as Record<string, unknown>;
    const type = typeof json.intent_type === "string" ? json.intent_type : "";
    if (!type) return null;
    return {
      intent_type: type,
      confidence: typeof json.confidence === "number" ? json.confidence : 0,
      recommended_chain:
        typeof json.recommended_chain === "string" ? json.recommended_chain : "",
    };
  } catch {
    return null;
  }
}

let dreamOsNodesCache: { total: number; chains: string[]; at: number } | null = null;

async function fetchDreamOsNodes(): Promise<{ total: number; chains: string[] } | null> {
  const cached = dreamOsNodesCache;
  if (cached && Date.now() - cached.at < DREAMOS_NODES_TTL_MS) {
    return { total: cached.total, chains: cached.chains };
  }
  const base = dreamosBase();
  if (!base) return null;
  try {
    const res = await fetch(new URL("/api/v1/nodes", base), {
      signal: AbortSignal.timeout(DREAMOS_NODES_TIMEOUT_MS),
    });
    if (!res.ok) return null;
    const json = (await res.json()) as {
      total?: unknown;
      nodes?: Array<{ chain?: unknown }>;
    };
    const total = typeof json.total === "number" ? json.total : 0;
    if (total <= 0) return null;
    const chains = [
      ...new Set(
        (json.nodes ?? [])
          .map((node) => String(node.chain ?? ""))
          .filter(Boolean),
      ),
    ].sort();
    dreamOsNodesCache = { total, chains, at: Date.now() };
    return { total, chains };
  } catch {
    return null;
  }
}

type SacgKernelResult = Record<string, unknown>;

/**
 * 调 34-core SACG 内核（经 l2.dreamos MCP 壳的 sacg_orchestrate）。
 *
 * 为什么抽成函数：研究分支与 L2 主路径都要用，但主路径已加载 tools、
 * 研究分支在 tools 构建之前进入——统一入口后两处口径不会再分叉。
 * FAIL-OPEN：未挂载壳 / 执行异常 / 内核返回失败都返回 null，调用方原样降级。
 */
async function callSacgKernel({
  question,
  hint,
  traceId,
  tools,
  explore,
  maxRounds,
}: {
  question: string;
  hint?: string;
  traceId: string;
  tools?: Record<string, unknown>;
  explore?: boolean;
  maxRounds?: number;
}): Promise<SacgKernelResult | null> {
  if (process.env.SACG_KERNEL_DETERMINISTIC === "false") return null;
  try {
    const pool = tools ?? (await getAgentMcpTools());
    const key = Object.keys(pool).find((name) => name.includes("sacg_orchestrate"));
    if (!key) {
      // 必须留痕：编排「没跑」与「跑了失败」在前端同样是一片空白，日志是唯一区分依据
      console.warn("[AgentChat] SACG 内核未挂载：工具池里没有 sacg_orchestrate");
      return null;
    }
    const sacgTool = pool[key] as unknown as {
      execute: (input: unknown, ctx: unknown) => Promise<unknown>;
    };
    const rawOut = await sacgTool.execute(
      {
        question,
        l1_intent_hint: hint || undefined,
        ...(explore === undefined ? {} : { explore }),
        ...(maxRounds === undefined ? {} : { max_rounds: maxRounds }),
      },
      { toolCallId: `sacg-${traceId}`, messages: [] },
    );
    // MCP 返回可能是 JSON 字符串 / content 数组 / {content:[…]}
    const rawAny = rawOut as
      | string
      | Array<{ text?: string }>
      | { content?: Array<{ text?: string }> };
    const rawText =
      typeof rawAny === "string"
        ? rawAny
        : Array.isArray(rawAny)
          ? rawAny[0]?.text
          : rawAny?.content?.[0]?.text;
    const parsed = rawText
      ? (JSON.parse(rawText) as SacgKernelResult)
      : (rawOut as SacgKernelResult);
    if (!parsed?.ok) {
      console.warn(
        "[AgentChat] SACG 内核返回失败：",
        JSON.stringify(parsed).slice(0, 300),
      );
    }
    return parsed?.ok ? parsed : null;
  } catch (e) {
    // 必须留痕：否则前端只是「什么都不显示」，无法判断是没挂载、超时还是内核异常
    console.warn(
      "[AgentChat] SACG 内核调用异常：",
      e instanceof Error ? e.message : String(e),
    );
    return null;
  }
}

/** 安全取数组/对象（内核返回是松 JSON，禁止直接断言形状）。 */
function asArray(value: unknown): Array<Record<string, unknown>> {
  return Array.isArray(value)
    ? value.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object")
    : [];
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? (value as Record<string, unknown>) : {};
}

function clipText(value: unknown, max = 80): string {
  const text = String(value ?? "").trim();
  return text.length > max ? `${text.slice(0, max)}…` : text;
}

/**
 * SACG 机械环节 → 轨迹 + 原始载荷（前端显性可见 S/A/C/G 与 Loop 轮次）。
 *
 * 口径（2026-12-27 用户确认）：环节是机械的 loop，推理发生在大模型与节点内部；
 * 因此每一轮 iterations / 脑暴 / 停止原因都要能在前端逐条看到，而不是只留一句推理。
 * 命名：内核 stop_reason 在此改名为 sacg_stop_reason —— 它与 Agent 步骤自己的
 * stop_reason（buildStopReason 产出）同名不同义，混用会被前端误读。
 */
function emitSacgMechanics(
  sacg: SacgKernelResult,
  trace: ReturnType<typeof createTraceHandle>,
  lang: ReasoningLang = "zh",
): { type: "data-sacg"; id: string; data: Record<string, unknown> } {
  const text = SACG_SPAN_TEXT[lang];
  const plan = asRecord(sacg.plan);
  const planItems = Array.isArray(plan.plan_items) ? plan.plan_items : [];
  const nodes = asArray(sacg.nodes);
  const iterations = asArray(sacg.iterations);
  const loop = asRecord(sacg.loop);
  const budget = sacg.budget ? asRecord(sacg.budget) : null;
  const stop = sacg.stop_reason ? asRecord(sacg.stop_reason) : null;
  const exploration = asRecord(sacg.exploration);
  const brainstorms = asArray(exploration.brainstorms);
  const nodeResults = asArray(sacg.node_results);
  const objectiveById = new Map(
    nodes.map((node) => [String(node.node_id ?? ""), String(node.objective ?? "")]),
  );
  // 同一节点可能被 Loop 重跑：保留「最后一次有输出的」那次，避免把重试空结果当结论
  const nodeRuns = new Map<string, Record<string, unknown>>();
  for (const result of nodeResults) {
    const nodeId = String(result.node_id ?? "");
    if (!nodeId) continue;
    const output = asRecord(result.output);
    const hasData =
      output.data !== undefined &&
      output.data !== null &&
      !(Array.isArray(output.data) && output.data.length === 0);
    const prev = nodeRuns.get(nodeId);
    const prevHasData = prev ? asRecord(prev.output).data !== undefined : false;
    if (!prev || (hasData && !prevHasData)) nodeRuns.set(nodeId, result);
  }

  trace.start("S2", text.sPlan(planItems.length))(
    planItems.length > 1 ? "done" : "degraded",
    `${String(plan.intent_hint ?? text.noHint)} | ${planItems.slice(0, 5).map(clipText).join(" / ")}`,
  );
  trace.start("A1", text.aDecompose(nodes.length))(
    nodes.length > 0 ? "done" : "failed",
    nodes
      .slice(0, 5)
      .map((node) => `${String(node.node_id ?? "?")}:${clipText(node.objective, 40)}`)
      .join(" | "),
  );
  // 逐节点子 Agent：每个维度由谁执行（role/tool/panel）、通道、拿到多少证据
  for (const [nodeId, result] of nodeRuns) {
    const output = asRecord(result.output);
    const data = output.data;
    const evidence =
      Array.isArray(data) && data.length > 0
        ? `${data.length} 项`
        : data && typeof data === "object"
          ? `${Object.keys(data as Record<string, unknown>).length} 字段`
          : data
            ? "1 项"
            : "空";
    const executor =
      output.route === "panel"
        ? `DSH 多席（${asArray(asRecord(output.data).seats).length} 席）`
        : output.role
          ? `${String(output.role)}/${String(output.tool ?? "-")}`
          : output.capability
            ? String(output.capability)
            : String(output.route ?? "-");
    // DSH 子 Agent：必须在环节里显性列出派了哪些维度 + digest（否则界面上等于没派）
    const dshInfo = { ...asRecord(output.dsh), ...asRecord(asRecord(output.data).dsh) };
    const dshUnits = asArray(asRecord(dshInfo.plan).units).map((unit) =>
      String(asRecord(unit).executor ?? "-"),
    );
    const dshDigest = typeof dshInfo.digest === "string" ? dshInfo.digest : "";
    const dshTxt = dshUnits.length
      ? ` | 子Agent=${dshUnits.join(",")} ${clipText(dshDigest, 90)}`
      : typeof dshInfo.error === "string"
        ? ` | 子Agent异常=${clipText(dshInfo.error, 60)}`
        : "";
    trace.start("C2", text.subAgent(nodeId))(
      output.via ? "done" : "degraded",
      `${clipText(objectiveById.get(nodeId) ?? "", 26)} | need=${String(
        output.need ?? "-",
      )} executor=${executor} via=${String(output.via ?? "无")} 证据=${evidence}${dshTxt}`,
    );
  }
  for (const item of brainstorms) {
    trace.start("C2", text.brainstorm(String(item.node_id ?? "B?")))(
      item.ok === false ? "degraded" : "done",
      `route=${String(item.route ?? "?")} ${text.hypotheses}=${asArray(item.hypotheses).length} ${
        text.evidence
      }=${Array.isArray(item.needed_evidence) ? item.needed_evidence.length : 0}${
        item.debate_id ? ` debate=${String(item.debate_id)}` : ""
      }`,
    );
  }
  for (const iteration of iterations) {
    const decisions = asArray(iteration.decisions);
    const actions = decisions
      .map((row) => `${String(row.node_id ?? "?")}:${String(row.action ?? "?")}`)
      .join(",");
    trace.start("C2", text.loopRound(String(iteration.round ?? "?")))(
      String(iteration.verdict ?? "") === "pass" ? "done" : "degraded",
      `executed=${asArray(iteration.executed).length} decisions=${decisions.length}${
        actions ? ` [${actions}]` : ""
      } verdict=${String(iteration.verdict ?? "none")}`,
    );
  }
  if (stop) {
    const stopReason = String(stop.stop_reason ?? "none");
    trace.start("G1", text.loopStop)(
      stopReason === "no_next_context" ? "degraded" : "done",
      `sacg_stop_reason=${stopReason} steps=${String(stop.steps ?? "?")} cost_cu=${String(
        stop.cost_cu ?? "?",
      )} rounds=${String(loop.rounds_used ?? "?")} resumable=${String(stop.resumable ?? "?")}`,
    );
  }
  if (budget) {
    trace.start("C3", text.budget)(
      "done",
      `used=${String(budget.used_cu ?? budget.cost_cu ?? "?")} total=${String(
        budget.total_cu ?? budget.cu_total ?? "?",
      )}`,
    );
  }

  return {
    type: "data-sacg",
    id: `sacg-${randomUUID()}`,
    data: {
      // 展示语言（整链一种）：前端可据它决定是否显示「已切英文」
      reasoning_lang: lang,
      stages: sacg.stages,
      plan: { intent_hint: plan.intent_hint, spec: plan.spec, plan_items: planItems },
      nodes,
      // 逐节点子 Agent 执行摘要：哪个维度、派给谁（role/tool 或 panel）、通道、是否拿到证据
      node_runs: [...nodeRuns.entries()].map(([nodeId, result]) => {
        const output = asRecord(result.output);
        return {
          node_id: nodeId,
          objective: objectiveById.get(nodeId) ?? "",
          need: output.need ?? null,
          role: output.role ?? null,
          tool: output.tool ?? null,
          capability: output.capability ?? null,
          route: output.route ?? null,
          via: output.via ?? null,
          ok: Boolean(output.via),
        };
      }),
      iterations,
      exploration: {
        rounds: exploration.rounds,
        gaps: exploration.gaps,
        brainstorms,
        channels: exploration.channels,
        evidence: exploration.evidence,
      },
      loop,
      budget,
      // DSH 子 Agent 独立卡片数据：每维度方向/信号，与 LLM 推理分开呈现
      sub_agents: [...nodeRuns.entries()].flatMap(([nodeId, output]) => {
        const dsh = { ...asRecord(output.dsh), ...asRecord(asRecord(output.data).dsh) };
        const brief = Array.isArray(dsh.brief) ? dsh.brief : [];
        return brief.map((item) => ({ node_id: nodeId, ...asRecord(item) }));
      }),
      // 口径分离：内核 stop_reason → sacg_stop_reason（不与 Agent 步骤的 stop_reason 混用）
      sacg_stop_reason: stop,
    },
  };
}

interface SacgOrchestration {
  promptBlock: string;
  spanSummary: string;
  uiPart: { type: "data-sacg"; id: string; data: Record<string, unknown> } | null;
  /** 内核原始返回（研究分支要用 node_evidence/exploration），失败为 null */
  raw: SacgKernelResult | null;
}

/**
 * 编排失败也要有可见载荷：否则前端「什么都没发生」，
 * 用户无法区分「没跑」和「跑了失败」——这正是历史上"轨迹不显示"的观感来源。
 */
function sacgFailurePart(
  reason: string,
  lang: ReasoningLang,
): { type: "data-sacg"; id: string; data: Record<string, unknown> } {
  return {
    type: "data-sacg",
    id: `sacg-${randomUUID()}`,
    data: {
      reasoning_lang: lang,
      error: reason,
      stages: null,
      plan: null,
      nodes: [],
      node_runs: [],
      iterations: [],
      exploration: null,
      loop: null,
      budget: null,
      sub_agents: [],
      sacg_stop_reason: null,
    },
  };
}

/**
 * 跑一次 SACG 编排：内核调用 + 轨迹打点 + 前端载荷。
 *
 * 为什么抽成函数：L1 命中后的追尾与 L2 主路径都要跑同一套编排。
 * 历史上 L1 分支自己 return、编排只在 `!l1?.handled` 里跑，导致 L1 命中时
 * 前端既看不到调度轨迹也看不到子 Agent 卡片（用户反复反馈"还是不显示"）。
 * FAIL-OPEN：未挂载 / 内核失败 / 渲染异常都返回空结果，但一定带 data-sacg 载荷。
 */
async function runSacgOrchestration({
  question,
  hint,
  traceId,
  trace,
  reasoningLang,
  tools,
  explore,
}: {
  question: string;
  hint?: string;
  traceId: string;
  trace: ReturnType<typeof createTraceHandle>;
  reasoningLang: ReasoningLang;
  tools?: Record<string, unknown>;
  explore?: boolean;
}): Promise<SacgOrchestration> {
  const outcome: SacgOrchestration = {
    promptBlock: "",
    spanSummary: "",
    uiPart: null,
    raw: null,
  };
  const endSacg = trace.start("S2", "SACG 内核编排（确定性）");
  if (tools && !Object.keys(tools).some((name) => name.includes("sacg_orchestrate"))) {
    endSacg("skipped", "未挂载 sacg_orchestrate（SACG_KERNEL_DISABLED?）");
    outcome.uiPart = sacgFailurePart("SACG 内核未挂载（sacg_orchestrate 不在工具池）", reasoningLang);
    return outcome;
  }
  const sacg = await callSacgKernel({ question, hint, traceId, tools, explore });
  if (!sacg) {
    endSacg("failed", "内核返回失败、超时或不可用");
    outcome.uiPart = sacgFailurePart("SACG 内核调用失败（超时/异常，详见服务端日志）", reasoningLang);
    return outcome;
  }
  outcome.raw = sacg;
  try {
    const acceptance = (sacg.acceptance ?? {}) as Record<string, unknown>;
    const nodeResults = (sacg.node_results ?? []) as Array<Record<string, unknown>>;
    // 「分配给子 Agent」必须是独立可见环节：节点 → 维度执行器。
    // 没有这一步，用户只能看到面板在跑，无法确认任务是否真的分配给了 DSH 子 Agent。
    const assignLines = nodeResults.flatMap((result) => {
      const output = asRecord(result.output);
      const dsh = { ...asRecord(output.dsh), ...asRecord(asRecord(output.data).dsh) };
      const executors = asArray(asRecord(dsh.plan).units)
        .map((unit) => String(asRecord(unit).executor ?? ""))
        .filter(Boolean);
      return executors.length
        ? [`${String(result.node_id ?? "?")} → ${executors.join(" / ")}`]
        : [];
    });
    trace.start("C2", "分配给子 Agent")(
      assignLines.length ? "done" : "degraded",
      assignLines.length
        ? assignLines.join(" ｜ ")
        : "未分配到子 Agent（节点结果里没有 dsh.plan.units）",
    );
    const rendered = renderAgentSystemPrompt({
      variables: {
        sacg: {
          stages: sacg.stages,
          acceptance,
          // 只带前 3 个节点，避免上下文膨胀
          node_results: nodeResults.slice(0, 3),
        },
      },
      tools: Object.keys(tools ?? {}).filter((n) => !n.includes("sacg")),
    });
    outcome.promptBlock = rendered.block;
    outcome.spanSummary = `stages=${JSON.stringify(sacg.stages)} acceptance=${String(
      acceptance.verdict,
    )} nodes=${nodeResults.length} prompt=v${rendered.version} injected=${rendered.injected}`;
    // 机械环节逐个进轨迹（前端右侧时间线可见），原始载荷随流下发
    outcome.uiPart = emitSacgMechanics(sacg, trace, reasoningLang);
    endSacg(
      "done",
      `${outcome.spanSummary}${rendered.error ? ` err=${rendered.error}` : ""}`,
    );
  } catch (e) {
    // FAIL-OPEN：SACG 渲染异常不阻塞对话，但仍要让前端看到「编排跑过且失败」
    const reason = e instanceof Error ? e.message : "sacg_render_failed";
    endSacg("failed", reason);
    outcome.uiPart = sacgFailurePart(`SACG 渲染失败：${reason}`, reasoningLang);
  }
  return outcome;
}

/**
 * L1 确定性直答（零 token、不依赖模型）：命中且门控为 L1_DIRECT 时返回答案文本。
 * FAIL-OPEN：脚本超时/异常/未命中一律返回 null，继续走 L2 LLM。
 */
async function tryL1Direct(
  message: string,
  traceId: string,
  asked: unknown[] = [],
  sessionId = "",
  intent = "",
): Promise<L1Attempt | null> {
  const base = l1BaseUrl();
  try {
    const res = await fetch(new URL("/api/data/query", base), {
      method: "POST",
      headers: { "Content-Type": "application/json", "x-request-id": traceId },
      body: JSON.stringify({
        message,
        trace_id: traceId,
        asked,
        session_id: sessionId,
        ...(intent ? { intent } : {}),
      }),
      signal: AbortSignal.timeout(L1_TIMEOUT_MS),
    });
    const json = (await res.json()) as {
      ok?: boolean;
      data?: {
        handled?: boolean;
        answer?: string;
        intent?: string;
        data?: unknown;
        suggestions?: unknown;
        related_prediction_markets?: unknown;
        route_signal?: GateInput["routeSignal"];
        /** /api/data/query 注入的取回时刻 */
        fetched_at?: string;
      };
    };
    const data = json?.data;
    if (json?.ok !== true || !data) return null;
    const decision = String(data?.route_signal?.decision ?? "").toUpperCase();
    const answer = typeof data?.answer === "string" ? data.answer.trim() : "";
    const payload = (data?.data ?? {}) as {
      suggestions?: unknown;
      related_prediction_markets?: unknown;
    };
    const directSuggestions = Array.isArray(payload.suggestions) ? payload.suggestions : [];
    const handoffSuggestions = Array.isArray(data?.suggestions) ? data.suggestions : [];
    const suggestions =
      directSuggestions.length > 0 ? directSuggestions : handoffSuggestions;
    const relatedPredictionMarkets = Array.isArray(payload.related_prediction_markets)
      ? payload.related_prediction_markets
      : Array.isArray(data.related_prediction_markets)
        ? data.related_prediction_markets
        : [];
    const handled = data?.handled === true && decision === "L1_DIRECT" && !!answer;
    return {
      handled,
      answer,
      intent: String(data?.intent ?? "unknown"),
      data: data?.data,
      routeSignal: data?.route_signal,
      suggestions,
      relatedPredictionMarkets,
      fetchedAt:
        typeof data?.fetched_at === "string" ? data.fetched_at : undefined,
    };
  } catch (e) {
    console.warn(
      "[AgentChat] L1 直答降级:",
      e instanceof Error ? e.message : e,
    );
    return null;
  }
}

/**
 * L2 不可用时的研究底座回落（2026-12-28 单链路口径）：
 * 研究类提问改由 L1 `research_snapshot` 直答，只出确定性读数，不给判断。
 * 非研究类或 L1 未命中一律返回 null，调用方保持原有降级文案。
 */
async function researchBaseAnswer(
  message: string,
  traceId: string,
): Promise<string | null> {
  if (!isResearchQuestion(message)) return null;
  const attempt = await tryL1Direct(message, traceId, [], "", "research_snapshot").catch(
    () => null,
  );
  if (!attempt?.handled || !attempt.answer) return null;
  return `${attempt.answer}\n\n（AI Agent 模型不可用，以上为确定性底座，未做推理结论）`;
}

/**
 * L2 门禁 judge（G3 灰区轻审）：低延迟模型由 AGENT_JUDGE_MODEL 指定，
 * 未配置时沿用 AGENT_MODEL；仍缺配置 → 抛错，由 guard 按 timeout 放行。
 */
async function judgeL1Answer(prompt: string): Promise<string> {
  const model = resolveAgentModel({
    model: process.env.AGENT_JUDGE_MODEL?.trim() || undefined,
    provider: process.env.AGENT_JUDGE_PROVIDER?.trim() || undefined,
    baseURL: process.env.AGENT_JUDGE_BASE_URL?.trim() || undefined,
    apiKey: process.env.AGENT_JUDGE_API_KEY?.trim() || undefined,
  });
  if (!model) throw new Error("judge_model_unavailable");
  const { text } = await generateText({
    model,
    prompt,
    temperature: 0,
    // 思考链与裁决正文共享输出预算：给 200 会被 reasoning 吃光、裁决恒为空。
    // 本地模型不计费，这里只防跑飞，不压真实上限。
    maxOutputTokens: AGENT_JUDGE_MAX_OUTPUT_TOKENS,
  });
  return text;
}

/**
 * 步骤评审：每完成一步，交给独立评审模型判定能否推进。
 * 与 L1 门禁共用低延迟 judge 模型；不可用时抛错，由调用方标记 pending 放行。
 */
async function reviewStepReport(input: {
  title: string;
  summary: string;
  toolNames: string[];
}): Promise<string> {
  return judgeL1Answer(
    [
      "你是独立评审模型，只评审这一步的汇报是否可推进，不回答任务本身。",
      `步骤：${input.title}`,
      `工具：${input.toolNames.join("、") || "无"}`,
      `汇报：${input.summary}`,
      "判定标准：是否给出可核验依据、是否出现无来源数字、是否与步骤目标一致。",
      "只输出一行：PASS 或 FAIL，后接一句理由。",
    ].join("\n"),
  );
}

function gateHeaders(gate: GateResult): Record<string, string> {  const headers: Record<string, string> = {
    "x-l1-gate": gate.verdict,
    "x-l1-gate-ms": String(gate.gateMs),
  };
  if (gate.reasons.length > 0) {
    headers["x-l1-gate-reasons"] = gate.reasons.join(",").slice(0, 300);
  }
  return headers;
}

/** 门禁结果打点（FAIL-OPEN：监控失败绝不影响主链路） */
function emitGateEvent(
  traceId: string,
  gate: GateResult,
  agentEnabled: boolean,
) {
  try {
    emitMonitorEvent({
      trace_id: traceId,
      uid: "anonymous",
      layer: "router",
      phase: "routed",
      status: gate.verdict === "fail" ? "denied" : "completed",
      intent: "l1_gate",
      duration_ms: gate.gateMs,
      message_preview: `l1_gate=${gate.verdict}${agentEnabled ? "+agent" : ""}`,
      extra: {
        verdict: gate.verdict,
        reasons: gate.reasons,
        missing: gate.missing,
        judge_ms: gate.judgeMs,
      },
    });
  } catch {
    /* ignore */
  }
}

/**
 * 给流式响应注入 SSE 心跳注释（每 3s 一行 `: keepalive`）。
 * 模型首 token 前有 10s+ 静默，移动网络/企业代理会按空闲超时掐断连接，
 * 浏览器侧表现为 "network error"。心跳不进入 UIMessage 协议，客户端解析器会忽略。
 */
function withHeartbeat(response: Response, intervalMs = 3000): Response {
  const body = response.body;
  if (!body) return response;
  const reader = body.getReader();
  const encoder = new TextEncoder();
  let timer: ReturnType<typeof setInterval> | null = null;

  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      timer = setInterval(() => {
        try {
          controller.enqueue(encoder.encode(": keepalive\n\n"));
        } catch {
          if (timer) clearInterval(timer);
        }
      }, intervalMs);
    },
    async pull(controller) {
      const { done, value } = await reader.read();
      if (done) {
        if (timer) clearInterval(timer);
        controller.close();
        return;
      }
      controller.enqueue(value);
    },
    cancel(reason) {
      if (timer) clearInterval(timer);
      void reader.cancel(reason).catch(() => {});
    },
  });

  const headers = new Headers(response.headers);
  headers.set("X-Accel-Buffering", "no");
  return new Response(stream, { status: response.status, headers });
}

/**
 * 把本轮路由判定写入任务事件流（L0）。
 *
 * 只记录已经发生的事实：L1 命中/未命中、是否启用 Agent、是否由 L2 接管。
 * 不臆造 SPEC / OKR；意图门因此会进入待确认，治理抽屉才有真实待办。
 * FAIL-OPEN：写盘失败不影响对话主链路。
 */
async function emitIntentEvent(
  taskId: string,
  rawInput: string,
  decision: string,
  reason: string,
  requiresConfirmation = false,
): Promise<void> {
  const payload: IntentDecision = {
    raw_input: rawInput.slice(0, 500),
    gates: [
      { key: "brainstorm", label: "多 Agent 脑暴", hit: false, reason },
      { key: "reverse_parse", label: "逆向解析", hit: false, reason },
      { key: "external_collect", label: "外部采集", hit: false, reason },
    ],
    decision,
    requires_confirmation: requiresConfirmation,
  };
  try {
    await appendTaskEvents(taskId, [
      {
        task_id: taskId,
        trace_id: taskId,
        seq: 0,
        ts: Date.now(),
        type: "intent.decided",
        payload,
      },
    ]);
  } catch (e) {
    console.warn(
      "[AgentChat] 意图事件写入失败（FAIL-OPEN）:",
      e instanceof Error ? e.message : e,
    );
  }
}

/**
 * 按意图 + 深度从 SKILL 注册表取候选。
 * 深度越深，允许的 SKILL 越多；deep 额外并入方法论类（superpowers-*）。
 * FAIL-OPEN：注册表不可用时返回空列表，SPEC 字段仍然齐全。
 */
async function resolveSkills(
  intent: IntentType,
  level: ComplexityLevel,
): Promise<SelectedSkill[]> {
  try {
    const { ensureRegistryInitialized } = await import(
      "@/lib/planner/skills-registry-init"
    );
    const registry = ensureRegistryInitialized() as unknown as {
      query?: (params: Record<string, unknown>) => unknown;
      getAll?: () => unknown;
    };
    const matched = Array.isArray(registry.query?.({ intent }))
      ? (registry.query?.({ intent }) as Array<{
          metadata?: { id?: string; name?: string; category?: string };
        }>)
      : [];
    const all = Array.isArray(registry.getAll?.())
      ? (registry.getAll?.() as Array<{
          metadata?: { id?: string; name?: string; category?: string };
        }>)
      : [];
    const methodology =
      level === "deep"
        ? all.filter((skill) => {
            const id = String(skill.metadata?.id ?? "");
            const category = String(skill.metadata?.category ?? "");
            return id.startsWith("superpowers-") || category.includes("methodology");
          })
        : [];

    const seen = new Set<string>();
    return [...matched, ...methodology]
      .map((skill) => ({
        id: String(skill.metadata?.id ?? ""),
        name: String(skill.metadata?.name ?? skill.metadata?.id ?? ""),
        category: String(skill.metadata?.category ?? ""),
      }))
      .filter((skill) => {
        if (!skill.id || seen.has(skill.id)) return false;
        seen.add(skill.id);
        return true;
      });
  } catch {
    return [];
  }
}

/**
 * 任何任务都出 SPEC：意图识别后立即写一版草稿，
 * 简单问题只压缩调研深度与工具预算，字段不删。
 */
async function emitSpecEvent(
  taskId: string,
  text: string,
  intent: IntentType,
): Promise<void> {
  try {
    const assessment = assessComplexity(text, intent);
    const skills = await resolveSkills(intent, assessment.level);
    const spec = buildTaskSpec({
      taskId,
      text,
      intent,
      skills,
      assessment,
    });
    await appendTaskEvents(taskId, [
      {
        task_id: taskId,
        trace_id: taskId,
        seq: 0,
        ts: Date.now(),
        type: "spec.updated",
        payload: spec,
      },
    ]);
  } catch (e) {
    console.warn(
      "[AgentChat] SPEC 写入失败（FAIL-OPEN）:",
      e instanceof Error ? e.message : e,
    );
  }
}

/**
 * S→A 链路 · S 阶段（S_A_CHAIN_ENABLED 控制，默认关闭）：
 * SPEC 确认后先拆解 → okr.updated。任何异常 FAIL-OPEN 返回 null。
 */
async function runSaLayerDecompose(
  taskId: string,
  text: string,
  intent: IntentType,
  level: ComplexityLevel,
  score: number,
): Promise<{ result: DecomposeResult; events: TaskBoardEvent[] } | null> {
  if (process.env.S_A_CHAIN_ENABLED !== "true") return null;
  try {
    // 启用能力域注册：读取 SKILL.md 显式 manifest（字段不全的 skill 自动跳过）
    const registrar = await import(
      "@/lib/task-board/capability-domain-registrar"
    );
    const registration = registrar.ensureDomainsRegistered();
    const registeredCount = registration.reduce(
      (sum, item) => sum + item.registered.length,
      0,
    );
    if (registeredCount > 0) {
      console.info(
        `[AgentChat] 能力域注册新增 ${registeredCount} 个：${registration
          .flatMap((item) => item.registered)
          .join(",")}`,
      );
    }

    const { decomposeTask } = await import("@/lib/task-board/decompose");
    const result = await decomposeTask({ taskId, text, intent, level, score });
    const events: TaskBoardEvent[] = [
      {
        task_id: taskId,
        trace_id: taskId,
        seq: 0,
        ts: Date.now(),
        type: "okr.updated",
        payload: { objective: result.objective, krs: result.krs },
      },
    ];
    await appendTaskEvents(taskId, events);
    console.info(
      `[AgentChat] S 层拆解完成 strategy=${result.strategy} krs=${result.krs.length} degraded=${result.degraded}`,
    );
    return { result, events };
  } catch (e) {
    console.warn(
      "[AgentChat] S 层拆解失败（FAIL-OPEN）:",
      e instanceof Error ? e.message : e,
    );
    return null;
  }
}

export interface DebateSignal {
  verdict?: "WIN" | "INCONCLUSIVE";
  degraded?: boolean;
}

/**
 * S→A 链路 · A 阶段：Debate 裁决 → dispatch 门 → 派发 AgentRun。
 * 门未通过时子 Agent 一律 waiting，绝不写 running。
 */
async function runSaLayerDispatch(
  taskId: string,
  result: DecomposeResult,
  level: ComplexityLevel,
  score: number,
  debate: DebateSignal,
): Promise<TaskBoardEvent[]> {
  try {
    const [gate, dispatcher] = await Promise.all([
      import("@/lib/task-board/okr-gate"),
      import("@/lib/task-board/dispatcher"),
    ]);
    const snapshot = await readTaskBoard(taskId);
    const okrSeq = snapshot.cursors["okr.updated:okr"] ?? 0;
    const decision = gate.resolveDispatchGate({
      objective: result.objective,
      krs: result.krs,
      level,
      score,
      debateVerdict: debate.verdict,
      debateDegraded: debate.degraded,
    });
    const events: TaskBoardEvent[] = [
      {
        task_id: taskId,
        trace_id: taskId,
        seq: 0,
        ts: Date.now(),
        type: "gate.updated",
        payload: gate.buildDispatchGate(
          decision,
          gate.dispatchGateEvidenceRef(okrSeq),
          Date.now(),
        ),
      },
    ];

    const runs = dispatcher.planAgentRuns(result.krs, { decision });
    if (runs.length > 0) {
      events.push(...dispatcher.buildAgentDispatchEvents(taskId, taskId, runs));
    }
    await appendTaskEvents(taskId, events);
    console.info(
      `[AgentChat] dispatch 门 status=${decision.status} reasons=${decision.reasons.join(",") || "none"} agents=${runs.length}`,
    );
    return events;
  } catch (e) {
    console.warn(
      "[AgentChat] A 层派发失败（FAIL-OPEN）:",
      e instanceof Error ? e.message : e,
    );
    return [];
  }
}

/**
 * SPEC 确认后的脑暴前置步：调用现成的 /api/agent/brainstorm，
 * 结果先汇报再交独立评审；评审不通过则调用方停止推进。
 * 只读编排结果，不在这里改编排器本身。
 */
async function runBrainstormPreStep(
  request: NextRequest,
  taskId: string,
  traceId: string,
  text: string,
  nPerSide: number,
): Promise<{
  ok: boolean;
  summary: string;
  verdict: "pass" | "fail" | "pending";
  degraded: boolean;
}> {
  let summary = "";
  try {
    const response = await fetch(new URL("/api/agent/brainstorm", request.url), {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ intent: text, nPerSide }),
      signal: AbortSignal.timeout(170_000),
    });
    const data = (await response.json().catch(() => null)) as
      | {
          ok?: boolean;
          error?: string;
          route?: string;
          route_label?: string;
          candidates?: unknown[];
        }
      | null;
    if (data?.ok) {
      const count = Array.isArray(data.candidates)
        ? data.candidates.length
        : nPerSide * 2;
      summary = `脑暴完成：${data.route_label || data.route || "debate"}，候选 ${count} 个`;
    } else {
      summary = `脑暴降级：${data?.error ?? `HTTP ${response.status}`}`;
    }
  } catch (e) {
    summary = `脑暴失败：${e instanceof Error ? e.message : "unknown"}`;
  }

  let verdict: "pass" | "fail" | "pending" = "pending";
  let reviewer = "评审模型未配置";
  let comment = "评审模型不可用，已放行并标注";
  try {
    const raw = await reviewStepReport({
      title: "多 Agent 择优脑暴",
      summary,
      toolNames: ["brainstorm"],
    });
    verdict = /fail|不通过|驳回|不合格|\bno\b/i.test(raw) ? "fail" : "pass";
    reviewer = process.env.AGENT_JUDGE_MODEL || "judge";
    comment = raw.slice(0, 200);
  } catch {
    // FAIL-OPEN：评审不可用不阻塞，但标记 pending
  }

  try {
    await appendTaskEvents(taskId, [
      {
        task_id: taskId,
        trace_id: traceId,
        seq: 0,
        ts: Date.now(),
        type: "step.reported",
        payload: {
          step_id: `${taskId}:step:0`,
          index: 0,
          title: "多 Agent 择优脑暴",
          summary,
          verdict,
          reviewer,
          comment,
          ts: Date.now(),
        },
      },
    ]);
  } catch {
    // 事件失败不影响主流程
  }

  return {
    ok: verdict !== "fail",
    summary,
    verdict,
    degraded: verdict === "pending",
  };
}

export async function POST(request: NextRequest) {
  let body: {
    messages?: UIMessage[];
    provider?: string;
    model?: string;
    /** 对话来源；profile 由服务端按产品开通状态决定，前端不能自选 profile */
    surface?: "workbench" | "trading";
    /** AI Agent 开关：false = 只走 L1 确定性直答；true = 允许大模型并按积分结算 */
    agent_enabled?: boolean;
    /** 关联任务：存在未确认门禁时返回 409，阻止带着未授权状态继续推进 */
    task_id?: string;
    /** 用户已在对话内确认意图澄清；跳过同一轮的重复拦截 */
    intent_confirmed?: boolean;
    /** 用户已在对话内确认 SPEC；仅作为确认标记，服务端仍以 L0 状态为准 */
    spec_confirmed?: boolean;
    /** SPEC-54e：会话去重上下文（前端汇总 intent+entity，服务端只校验与截断） */
    asked?: unknown;
    session_id?: string;
    /** 推理语言（默认中文；en/english 整体切英文，前端只展示一种语言） */
    locale?: string;
    lang?: string;
  };
  try {
    body = await request.json();
  } catch {
    return degraded("invalid_json_body");
  }

  if (!Array.isArray(body?.messages)) {
    return degraded("messages_required");
  }

  // 推理语言：默认中文；满意度口径是「整链一种语言」，思考链与轨迹环节文案同步切换
  const reasoningLang: ReasoningLang = resolveReasoningLang(
    body,
    request.headers.get("x-agent-lang"),
  );

  // 对话侧门禁拦截：任务有未确认门禁时不再推进，返回 409 + 待确认清单。
  const taskId =
    (typeof body.task_id === "string" && body.task_id.trim()) ||
    request.headers.get("x-task-id")?.trim() ||
    "";
  if (taskId) {
    const snapshot = await readTaskBoard(taskId);
    if (blockingGates(snapshot).length > 0) {
      // 409 必须留痕：否则前端只看到「没反应」，无法判断是门禁还是别的拦截
      console.warn(
        "[agent/chat] 409 GATE_PENDING",
        JSON.stringify({
          task_id: taskId,
          gates: blockingGates(snapshot).map((g) => `${g.gate_id}:${g.kind}:${g.status}`),
        }),
      );
      return NextResponse.json(
        buildGatePendingPayload(snapshot, getGateMode()),
        { status: 409 },
      );
    }
  }

  const traceId = request.headers.get("x-request-id")?.trim() || randomUUID();
  // 未传 agent_enabled 的旧客户端保持原行为（视为开启）
  const agentEnabled = body.agent_enabled !== false;
  /** L1 门禁失败后注入给 L2 的接管上下文（非空即表示本次由 L2 接管） */
  let takeoverContext: string | null = null;

  // L1 确定性直答优先：行情/数据/技术面等意图命中时零 token 返回，不依赖 LLM 配置。
  // AI Agent 开启时，L1 直答必须先过 L2 门禁（G1 规则门 + G3 灰区轻审）；
  // 判定 fail → 同一路由接管重答（agent 开）或统一提示（agent 关）。
  const userText = extractLastUserText(body.messages);
  /** O0 调度轨迹：与 reasoning 同流透传，前端右侧时间线消费 */
  const trace = createTraceHandle(traceId);

  // 意图澄清：只做当前这一轮的弹窗，不落成门禁、不进治理待办
  if (
    userText &&
    body.intent_confirmed !== true &&
    needsIntentClarification(userText)
  ) {
    // 409 必须留痕：记录被判为「意图不明确」的原文，便于判断是否误判
    console.warn(
      "[agent/chat] 409 INTENT_CLARIFICATION",
      JSON.stringify({ text: userText.slice(0, 60), len: userText.length }),
    );
    return NextResponse.json(
      {
        success: false,
        task_id: taskId || traceId,
        error: {
          code: "INTENT_CLARIFICATION",
          message: "意图不明确：请补充要处理的对象或范围",
        },
      },
      { status: 409 },
    );
  }

  // SPEC 硬门禁：仅在 AI Agent 开启时生效；关闭时只走规则直答，不产出 SPEC
  const boardTaskId = taskId || traceId;
  if (userText && agentEnabled) {
    const beforeSpec = await readTaskBoard(boardTaskId);
    if (!beforeSpec.spec) {
      await emitSpecEvent(boardTaskId, userText, inferIntent(userText));
      const created = await readTaskBoard(boardTaskId);
      return NextResponse.json(
        {
          success: false,
          task_id: boardTaskId,
          error: {
            code: "SPEC_CONFIRM_REQUIRED",
            message: "已生成 SPEC，请确认后继续",
          },
          spec: created.spec,
        },
        { status: 409 },
      );
    }
    if (beforeSpec.spec.status !== "confirmed") {
      return NextResponse.json(
        {
          success: false,
          task_id: boardTaskId,
          error: {
            code: "SPEC_CONFIRM_REQUIRED",
            message: "SPEC 尚未确认，请确认后继续",
          },
          spec: beforeSpec.spec,
        },
        { status: 409 },
      );
    }
  }

  // SPEC 确认后：S 层先拆解（feature flag 默认关闭），Debate 裁决后再过 dispatch 门
  let saDecomposed: DecomposeResult | null = null;
  let saLevel: ComplexityLevel = "quick";
  let saScore = 0;
  /** S→A 链路事件：随本次响应下发给前端看板（否则只落服务端，界面不可见） */
  const preTaskEvents: TaskBoardEvent[] = [];
  if (userText && agentEnabled) {
    const saIntent = inferIntent(userText);
    const saAssessment = assessComplexity(userText, saIntent);
    saLevel = saAssessment.level;
    saScore = saAssessment.score;
    const sa = await runSaLayerDecompose(
      taskId || traceId,
      userText,
      saIntent,
      saLevel,
      saScore,
    );
    saDecomposed = sa?.result ?? null;
    if (sa) preTaskEvents.push(...sa.events);
  }

  // SPEC 确认后才允许脑暴前置步；轻量任务在 SPEC 里明确「不启用」
  let brainstormStepCount = 0;
  let brainstormContext = "";
  let debateSignal: DebateSignal = {};
  if (userText) {
    const confirmedSpec = await readTaskBoard(boardTaskId);
    const value =
      confirmedSpec.spec?.fields.find((field) => field.key === "brainstorm")
        ?.value ?? "";
    const matched = /启用（(\d+) 路/.exec(value);
    // 脑暴是高成本编排：仅在 AI Agent 开启时执行，关闭时按规则直答
    if (matched && body.agent_enabled) {
      const result = await runBrainstormPreStep(
        request,
        boardTaskId,
        traceId,
        userText,
        Number(matched[1]),
      );
      brainstormStepCount = 1;
      if (!result.ok) {
        return textUiResponse(
          `择优脑暴评审未通过，已停止推进。\n\n${result.summary}`,
          undefined,
          trace.history,
        );
      }
      // Debate 裁决进入 dispatch 门：pass=WIN；评审不可用=降级（转人工）
      debateSignal =
        result.verdict === "pass"
          ? { verdict: "WIN" }
          : { verdict: "INCONCLUSIVE", degraded: true };
      brainstormContext = `\n\n【择优脑暴结论（SPEC 已确认）】\n${result.summary}`;
    }
  }

  // 裁决之后才允许派发：门未通过时子 Agent 只会 waiting
  if (saDecomposed && !saDecomposed.skip_dispatch) {
    preTaskEvents.push(
      ...(await runSaLayerDispatch(
        taskId || traceId,
        saDecomposed,
        saLevel,
        saScore,
        debateSignal,
      )),
    );
  }

  let l1: L1Attempt | null = null;

  if (userText) {
    const endS1 = trace.start("S1", "意图识别与 L1 试探");
    const l1Asked = Array.isArray(body.asked) ? body.asked : [];
    const l1SessionId = typeof body.session_id === "string" ? body.session_id : "";
    l1 = await tryL1Direct(userText, traceId, l1Asked, l1SessionId);
    // DreamOS 意图只在 L1 未命中时探测：直答是 0.9s 内的零 token 路径，不给它加 800ms
    let dreamosNote = "";
    if (!l1?.handled) {
      const dIntent = await probeDreamOsIntent(userText);
      dreamosNote = dIntent
        ? ` · dreamos=${dIntent.intent_type}/${dIntent.confidence.toFixed(2)}/chain=${dIntent.recommended_chain || "-"}`
        : " · dreamos=unavailable";
    }
    endS1(
      l1?.handled ? "done" : "skipped",
      `${l1?.handled ? `L1 命中：${l1.intent}` : "未命中，转 L2"}${dreamosNote}`,
    );
    if (l1?.handled) {
      const gateInput: GateInput = {
        message: userText,
        intent: l1.intent,
        answer: l1.answer,
        data: l1.data,
        routeSignal: l1.routeSignal,
      };
      const endGate = trace.start("A1", "L1 门禁复核", { role: "gate" });
      const gate = await reviewL1Answer(gateInput, {
        allowJudge: agentEnabled,
        judge: agentEnabled ? judgeL1Answer : undefined,
      });
      endGate(
        gate.verdict === "fail" ? "failed" : "done",
        gate.reasons.join(",") || gate.verdict,
      );
      const headers = gateHeaders(gate);
      emitGateEvent(traceId, gate, agentEnabled);

      if (gate.verdict !== "fail") {
        // A1 三查：来源 / 时间 / 数值。只暴露缺项，不改写答案（4B 方向不可信）
        const gapList = checkEvidence(l1);
        const endEvidence = trace.start("A1", "证据三查", { role: "gate" });
        endEvidence(
          gapList.length === 0 ? "done" : "degraded",
          gapList.length === 0 ? "来源/时间/数值齐全" : `缺：${gapList.join(",")}`,
        );
        trace.start("L1", "L1 确定性直答", { role: "l1" })("done", l1.intent);
        trace.start("G1", "输出简报", { role: "g" })("done", "未调用大模型");
        await emitIntentEvent(
          boardTaskId,
          userText,
          `L1 直答：${l1.intent}`,
          "命中确定性数据查询",
        );
        return l1WithSacgFollowUp({
          answer: l1.answer,
          headers,
          trace,
          taskEvents: preTaskEvents,
          suggestions: l1.suggestions,
          relatedPredictionMarkets: l1.relatedPredictionMarkets,
          question: userText,
          hint: l1.intent,
          traceId,
          reasoningLang,
        });
      }
      if (!agentEnabled) {
        trace.start("G1", "输出简报", { role: "g" })("done", "门禁未过且 Agent 关闭");
        return textUiResponse(L1_GATE_FAIL_HINT, headers, trace.history, preTaskEvents);
      }
      takeoverContext = buildTakeoverContext(gateInput, gate);
      console.info(
        "[AgentChat] L1 门禁未通过，L2 接管:",
        gate.reasons.join(",") || "unknown",
      );
    }
  }

  // 关闭 AI Agent：只保留 L1 规则回答，不调用大模型、不产生积分。
  // 未传 agent_enabled 的旧客户端保持原行为（向后兼容）。
  if (body.agent_enabled === false) {
    await emitIntentEvent(
      boardTaskId,
      userText,
      "仅规则回答（AI Agent 未启用）",
      "AI Agent 未启用",
    );
    // SPEC-54e §4.8.1/§4.8.3：Agent 关闭且 L1 未命中时，给出开启 Agent 的 escalation chip
    const escalationChips = (l1?.suggestions ?? []).map((item) => {
      const rec = (item ?? {}) as Record<string, unknown>;
      if (rec.kind === "escalate_l2") {
        return {
          ...rec,
          label: "开启 AI Agent 让大模型分析（按 token 扣积分）",
          action: { type: "enable_agent_and_resend" },
        };
      }
      return rec;
    });
    // 研究类提问仍要能拿到确定性底座：走 L1 research_snapshot，不依赖模型
    const baseOnly = await researchBaseAnswer(userText, traceId);
    if (baseOnly) {
      trace.start("L1", "L1 底座回落", { role: "l1" })(
        "done",
        "AI Agent 未启用 → research_snapshot",
      );
      return textUiResponse(
        baseOnly,
        undefined,
        trace.history,
        preTaskEvents,
        escalationChips,
      );
    }
    return textUiResponse(
      "AI Agent 未启用：当前只回答规则类问题。\n\n打开工作台右上角「AI Agent」开关后可使用完整推理（按 token 扣积分）。",
      undefined,
      trace.history,
      preTaskEvents,
      escalationChips,
    );
  }

  try {
    const model = resolveAgentModel({
      provider: body.provider,
      model: body.model,
    });
    if (!model) {
      // 模型不可用时研究类提问仍要能拿到确定性底座（单链路口径，不偷偷走第三方轨）
      const baseOnly = await researchBaseAnswer(userText, traceId);
      if (baseOnly) {
        trace.start("L1", "L1 底座回落", { role: "l1" })(
          "done",
          "模型不可用 → research_snapshot",
        );
        return textUiResponse(baseOnly, undefined, trace.history, preTaskEvents);
      }
      if (takeoverContext) {
        return textUiResponse(
          "L1 回答未通过复核，但当前未配置对话模型（AGENT_API_KEY / AGENT_BASE_URL），无法由 L2 接管重答。",
          { "x-l1-gate": "fail", "x-l2-takeover": "1" },
          trace.history,
          preTaskEvents,
        );
      }
      // 未配置 AGENT_API_KEY / baseURL：用文本流显式告知（JSON 信封会让 useChat 静默无返回）
      return textUiResponse(
        "当前未配置对话模型（AGENT_API_KEY / AGENT_BASE_URL），只能回答 L1 确定性查询（行情、数据、技术面、风控等）。\n\n请先在服务端配置模型后再试。",
        undefined,
        trace.history,
        preTaskEvents,
      );
    }

    // 管理员账号不设配额上限：跳过余额门禁（用量仍照常记账，仅不限制）
    const adminUnlimited = await isAdminSession();

    // AI Agent 显式启用时才校验积分；余额不足直接拒绝，避免静默降级
    if (!adminUnlimited && body.agent_enabled === true && !(await hasCompute())) {
      return NextResponse.json(
        {
          ok: false,
          data: null,
          error: {
            code: "INSUFFICIENT_CU",
            message: "AI Agent 积分不足，请充值后再启用。",
          },
        },
        { status: 403 },
      );
    }

    // SPEC-52 F4：交易产品零余额锁定（平台只读仍可用）；管理员不受限
    if (!adminUnlimited && body.surface === "trading" && !(await hasCompute())) {
      return NextResponse.json(
        {
          ok: false,
          data: null,
          error: {
            code: "INSUFFICIENT_CU",
            message: "CU 余额不足，交易产品已锁定。",
          },
        },
        { status: 403 },
      );
    }

    // SPEC-52 F6：服务端注入工具 profile（前端只声明 surface，不自选 profile）
    const profile = resolveToolProfile({
      surface: body.surface === "trading" ? "trading" : "workbench",
      entitled: isEntitled(),
    });

    // 系统能力工具（只读分析）始终可用；MCP tools 失败不致命，退化为仅能力工具
    const endS2 = trace.start("S2", "上下文与工具准备");
    // 看板同源图表：工具执行时先入队，writer 挂载后立即下发
    type ChartPart = { type: "data-chart"; id: string; data: { visual: unknown } };
    const chartQueue: ChartPart[] = [];
    let chartWriter: { write: (chunk: ChartPart) => void } | null = null;
    const chartSink = (capabilityId: string, visuals: unknown[]) => {
      for (const [index, visual] of visuals.entries()) {
        const part: ChartPart = {
          type: "data-chart",
          id: `chart-${capabilityId}-${index}-${Date.now()}`,
          data: { visual },
        };
        if (chartWriter) chartWriter.write(part);
        else chartQueue.push(part);
      }
    };
    const capabilityTools = createCapabilityTools(trace, { onVisuals: chartSink });
    let tools: Record<string, Tool> = { ...capabilityTools };
    try {
      const allTools = await getAgentMcpTools();
      tools = { ...capabilityTools, ...filterToolsByProfile(allTools, profile) };
    } catch (e) {
      console.warn(
        "[AgentChat] MCP tools 降级:",
        e instanceof Error ? e.message : e,
      );
    }
    endS2("done", `${Object.keys(tools).length} 个工具可用`);

    // C1 能力发现：把「注册表暴露了多少能力 / 本次挂载了多少工具」显式记账，
    // 否则 C 层只剩单次 C2 调用，看不出编排面（S→A→C→G 的 C 起点）。
    const endC1 = trace.start("C1", "能力发现", { role: "c" });
    // DreamOS 节点面（183 个，60s 缓存）：只做可观测，节点明细不进 prompt
    const dNodes = await fetchDreamOsNodes();
    endC1(
      "done",
      `能力工具 ${Object.keys(capabilityTools).length} 项 / 合计 ${Object.keys(tools).length} 个${
        dNodes ? ` · DreamOS 节点 ${dNodes.total}` : " · DreamOS 未接入"
      }`,
    );

    // P0 埋点：工具层包装只记录、不改变执行语义（FAIL-OPEN）
    let stepCursor = brainstormStepCount;
    const telemetryCtx = {
      traceId,
      taskId: boardTaskId,
      surface: body.surface === "trading" ? "trading" : "workbench",
      profile: profile.id,
      model: (body.model ?? process.env.AGENT_MODEL ?? "unknown").trim(),
      getStep: () => stepCursor,
    };
    tools = withToolTelemetry(tools, telemetryCtx) ?? tools;

    // SPEC-52 F4：预扣 → 结算（账本只追加；未产生 usage 时预扣自动释放）
    const reservation = reserveCu(traceId, estimateChatCu(0));

    // ── SACG 确定性编排（不经模型决策）──────────────────────────────
    // L1 未命中时，由 34-core 内核跑完 S→A→C→G（C 经 DSH 壳取数），
    // 再把 plan/nodes/acceptance 交给 57 渲染成合规上下文块（含宪法 + prompt 版本）。
    // 模型只负责表述，不再自行决定"要不要编排"。
    //
    // 口径（2026-12-26 用户确认）：**全量编排，禁止按问题类型分流跳过**。
    // 分析类 L1 必然 not_handled → acceptance 恒 degraded，仍照跑（多约 4s），
    // 换来编排链路唯一、trace 可比。开关只有整链路关闭（SACG_KERNEL_DETERMINISTIC=false）。
    let sacgPromptBlock = "";
    let sacgSpanSummary = "";
    // SACG 机械环节（iterations/exploration/loop/stop_reason）的原始载荷：
    // 整个内核结果只用于拼 prompt 时，前端只能看到 reasoning——机械 loop 必须显性可见。
    // 约定：内核的 stop_reason 在此改名为 sacg_stop_reason，避免与 Agent 步骤
    // 自己的 stop_reason（onFinish 里 buildStopReason 产出的那个）同名不同义。
    let sacgUiPart: { type: "data-sacg"; id: string; data: Record<string, unknown> } | null =
      null;
    if (!l1?.handled && process.env.SACG_KERNEL_DETERMINISTIC !== "false") {
      const outcome = await runSacgOrchestration({
        question: userText,
        hint: l1?.intent,
        traceId,
        trace,
        reasoningLang,
        tools: tools as unknown as Record<string, unknown>,
        // 2026-12-28 口径：L2 = SACG + DSH 子 Agent + L1 数据/新闻单链路。
        // explore=false 只会装 DshCapabilityExecutor（固定单角色单工具），
        // 四维子 Agent 与多席位面板只在 ExploratoryExecutor 里，必须显式开启；
        // 代价是分析类问题最坏多 3–5 分钟静默（前端有心跳保护）。
        explore: true,
      });
      sacgPromptBlock = outcome.promptBlock;
      sacgSpanSummary = outcome.spanSummary;
      sacgUiPart = outcome.uiPart;
    }

    // 检索式能力装载（G1）：先按问题挑 3–8 条，再拼目录；命中为空回退核心集。
    // query 带最近 2 轮用户文本，缓解「那它呢」这类多轮指代漏召。
    const recentUserTexts = (body.messages ?? [])
      .filter((message) => message.role === "user")
      .slice(-2)
      .flatMap((message) =>
        (message.parts ?? [])
          .filter((part) => part.type === "text")
          .map((part) => (part as { text?: string }).text ?? ""),
      )
      .filter(Boolean);
    const capPick = selectCapabilities([...recentUserTexts, userText]);
    const endCapPick = trace.start("S1", "能力检索", { role: "orchestrator" });
    endCapPick(
      "done",
      `${capPick.mode}｜装载 ${capPick.ids.length} 条：${capPick.ids.join(",")}`,
    );

    const system = [
      buildChatSystem(profile, [takeoverContext, brainstormContext], {
        capabilityIds: capPick.ids,
      }),
      // 推理语言：模型思考链与正文都跟 locale 走（默认中文）
      systemLanguageDirective(reasoningLang),
      sacgPromptBlock,
    ]
      .filter(Boolean)
      .join("\n\n");

    const endL2 = trace.start("L2", "模型推理", { role: profile.id });
    // 逐步执行：每步先汇报，再由独立评审模型判定；单次 FAIL 只记录，连续失败才阻断
    // 脑暴已占用 step 0，模型步骤从其后继续编号
    let stepIndex = brainstormStepCount;
    let stepReviewFailed = false;
    let consecutiveStepFails = 0;
    const runStartedAt = Date.now();
    const result = streamText({
      model,
      system,
      temperature: AGENT_TEMPERATURE,
      // 不显式设置时沿用上游默认（DeepSeek 默认 4096），长回答会被静默截断
      maxOutputTokens: AGENT_MAX_OUTPUT_TOKENS,
      messages: convertToModelMessages(body.messages),
      tools,
      stopWhen: ({ steps }) => stepReviewFailed || steps.length >= AGENT_MAX_STEPS,
      // 收尾保护：4B 会把全部步数花在工具调用上，最后一轮强制不给工具，
      // 让它把已取到的证据写成【结论】【依据】【缺口】（S→A→C→G 的 G 层）。
      prepareStep: ({ stepNumber }) =>
        stepNumber >= AGENT_MAX_STEPS - 1 ? { toolChoice: "none" as const } : undefined,
      onStepFinish: async (step) => {
        const index = stepIndex++;
        stepCursor = stepIndex;
        const toolNames = (step.toolCalls ?? []).map((call) => call.toolName);
        const title =
          toolNames.length > 0
            ? `调用工具：${toolNames.join("、")}`
            : "模型推理";
        const summary = (
          step.text?.trim() ||
          (toolNames.length > 0 ? toolNames.join("、") : "完成一步")
        ).slice(0, 300);

        let verdict: "pass" | "fail" | "pending" = "pending";
        let reviewer = "评审模型未配置";
        let comment = "评审模型不可用，已放行并标注";
        try {
          const raw = await reviewStepReport({ title, summary, toolNames });
          const parsed = parseStepVerdict(raw);
          // unknown 视为放行：评审输出不是契约的一部分，不能让它误杀工具链
          verdict = parsed === "fail" ? "fail" : "pass";
          reviewer = process.env.AGENT_JUDGE_MODEL || "judge";
          comment = raw.slice(0, 200);
        } catch {
          // FAIL-OPEN：评审不可用不阻塞，但状态明确标记 pending
        }
        // 单次 FAIL 只记录；连续两次 FAIL 或涉及提案类工具才阻断后续步骤
        if (verdict === "fail") {
          consecutiveStepFails += 1;
          const touchesProposal = toolNames.some((name) =>
            name.startsWith("propose_"),
          );
          if (consecutiveStepFails >= 2 || touchesProposal) {
            stepReviewFailed = true;
          }
        } else {
          consecutiveStepFails = 0;
        }

        await recordStep(
          telemetryCtx,
          index,
          (step.toolCalls ?? []).map((call) => ({
            toolCallId: call.toolCallId,
            toolName: call.toolName,
          })),
          verdict,
          summary,
        );

        try {
          await appendTaskEvents(boardTaskId, [
            {
              task_id: boardTaskId,
              trace_id: traceId,
              seq: 0,
              ts: Date.now(),
              type: "step.reported",
              payload: {
                step_id: `${boardTaskId}:step:${index}`,
                index,
                title,
                summary,
                verdict,
                reviewer,
                comment,
                ts: Date.now(),
              },
            },
          ]);
        } catch (e) {
          console.warn(
            "[AgentChat] 步骤事件写入失败（FAIL-OPEN）:",
            e instanceof Error ? e.message : e,
          );
        }
      },
      onFinish: async (event) => {
        // GAP-20 通约：loop 出口唯一由 stop_reason 表达
        // （56 contracts/stop_reason.schema.json v1.1 / G-L2-10），
        // 这里只映射一次，trace / telemetry / 前端均只读，不二次推导。
        const stopReason = buildStopReason({
          traceId,
          stopReason: deriveStopReason({
            finishReason: event.finishReason,
            stepReviewFailed,
            steps: event.steps.length,
            maxSteps: AGENT_MAX_STEPS,
          }),
          steps: event.steps.length,
          tokensUsed:
            (event.usage?.inputTokens ?? 0) + (event.usage?.outputTokens ?? 0),
          detail: {
            finish_reason: event.finishReason,
            max_steps: AGENT_MAX_STEPS,
            step_review_failed: stepReviewFailed,
          },
        });
        if (event.finishReason === "length") {
          console.warn(
            "[AgentChat] 输出被截断（服务端 max-tokens / 上下文窗口触顶）:",
            AGENT_MAX_OUTPUT_TOKENS ?? "server-default",
            `steps=${event.steps.length}`,
          );
        }
        endL2(
          "done",
          `steps=${event.steps.length} tokens=${event.usage?.inputTokens ?? 0}/${event.usage?.outputTokens ?? 0} stop=${stopReason.stop_reason} resumable=${stopReason.resumable}`,
        );
        // Phase 3 蒸馏桥出口：会话轮数 ≥2 且有实质工具结果时写 session_summary 到 outbox。
        // FAIL-OPEN：maybeWriteSessionSummary 内部已 catch，此处再兜底绝不影响流响应。
        try {
          const hasToolResults = event.steps.some(
            (s) => s.toolResults.length > 0,
          );
          maybeWriteSessionSummary({
            messages: body.messages ?? [],
            hasToolResults,
          });
        } catch (e) {
          console.warn(
            "[AgentChat] distill outbox 失败（FAIL-OPEN）:",
            e instanceof Error ? e.message : e,
          );
        }

        // SPEC-52 F4：按实际 token / 工具调用结算
        try {
          const inputTokens = event.usage?.inputTokens ?? 0;
          const outputTokens = event.usage?.outputTokens ?? 0;
          const toolCalls = event.steps.reduce(
            (count, step) => count + step.toolCalls.length,
            0,
          );
          const inputs: UsageInput[] = [];
          if (inputTokens > 0)
            inputs.push({
              dimension: "llm_input",
              quantity: inputTokens,
              ref: "agent_chat",
            });
          if (outputTokens > 0)
            inputs.push({
              dimension: "llm_output",
              quantity: outputTokens,
              ref: "agent_chat",
            });
          if (toolCalls > 0)
            inputs.push({
              dimension: "tool_call",
              quantity: toolCalls,
              ref: profile.id,
            });
          await settleReservation(reservation, inputs);
        } catch (e) {
          console.warn(
            "[AgentChat] usage 结算失败（FAIL-OPEN）:",
            e instanceof Error ? e.message : e,
          );
        }

        // C3 聚合裁决 + G 沉淀：工具成败汇总成缺口，并落 summary.ready。
        // 本阶段只做统计与如实标注，不替模型裁决方向（DSH Router 属下一阶段）。
        const toolResults = event.steps.flatMap((step) => step.toolResults);
        const failedToolCount = toolResults.filter(
          (item) =>
            !inspectToolResult((item as { output?: unknown }).output ?? item).ok,
        ).length;
        const toolCallCount = event.steps.reduce(
          (count, step) => count + step.toolCalls.length,
          0,
        );
        const rawText =
          (event as unknown as { text?: string }).text?.trim() ?? "";
        const endC3 = trace.start("C3", "聚合裁决", { role: "c" });
        endC3(
          failedToolCount === 0 ? "done" : "degraded",
          `成功 ${toolResults.length - failedToolCount} / 失败 ${failedToolCount}`,
        );

        // A1 证据三查（L2 分支）：来源 / 时间 / 数值，缺项如实标注，不改写答案。
        // 整段 FAIL-OPEN：工具输出体量大/结构异常时不允许把 onFinish 打断成流错误。
        const endA1 = trace.start("A1", "证据三查", { role: "gate" });
        try {
          const a1Gaps: string[] = [];
          if (toolResults.length - failedToolCount <= 0) a1Gaps.push("来源");
          const evidenceText = toolResults
            .map((item) => {
              const value = (item as { output?: unknown }).output ?? item;
              try {
                return typeof value === "string" ? value : JSON.stringify(value);
              } catch {
                return "";
              }
            })
            .join("\n");
          if (!/20\d{2}-\d{2}-\d{2}/.test(evidenceText)) a1Gaps.push("时间");
          if (!/\d/.test(rawText)) a1Gaps.push("数值");
          endA1(
            a1Gaps.length === 0 ? "done" : "degraded",
            a1Gaps.length === 0 ? "来源/时间/数值齐全" : `缺：${a1Gaps.join(",")}`,
          );
        } catch (e) {
          endA1(
            "degraded",
            `三查异常：${e instanceof Error ? e.message : "unknown"}`,
          );
        }

        // A1 数值一致性门（shadow）：把「数字必须可回溯」从研究轨下沉到 L2 出口。
        // 现在只记录不拦截：允许集合来自本轮 SACG 编排块 + 原问题 + 工具结果，
        // 先积累误判率（复述/单位换算会产生合法新数字），稳定后再切拦截。
        const endNumGate = trace.start("A1", "数值一致性门（shadow）", { role: "gate" });
        try {
          if (!rawText) {
            endNumGate("skipped", "无正文可校验");
          } else {
            const allowed = buildAllowedFromTexts([
              userText,
              sacgPromptBlock,
              JSON.stringify(event.steps ?? []),
            ]);
            const verdict = checkNumberConsistency(rawText, allowed);
            endNumGate(
              "done",
              verdict.ok
                ? `可回溯 ${verdict.checked} 个数值`
                : `shadow 未回溯 ${verdict.unverified.slice(0, 6).join(",")}（共 ${
                    verdict.unverified.length
                  } 个，仅记录不拦截）`,
            );
          }
        } catch (e) {
          endNumGate(
            "degraded",
            `门禁异常：${e instanceof Error ? e.message : "unknown"}`,
          );
        }

        const dataQuality: DataQualityItem[] = [];
        if (failedToolCount > 0) {
          dataQuality.push({
            item: `工具失败 ${failedToolCount} 项`,
            status: "missing",
          });
        }
        if (event.finishReason === "length") {
          dataQuality.push({ item: "输出被 maxOutputTokens 截断", status: "partial" });
        }
        const summaryPayload: TaskSummary = {
          conclusion:
            rawText.slice(0, 500) || `本轮完成 ${toolCallCount} 次工具调用`,
          key_points: [],
          data_quality: dataQuality,
        };
        try {
          await appendTaskEvents(boardTaskId, [
            {
              task_id: boardTaskId,
              trace_id: traceId,
              seq: 0,
              ts: Date.now(),
              type: "summary.ready",
              payload: summaryPayload,
            },
          ]);
        } catch (e) {
          console.warn(
            "[AgentChat] G 层沉淀写入失败（FAIL-OPEN）:",
            e instanceof Error ? e.message : e,
          );
        }

        // O0：输出阶段打点（写入失败由 emit 内部吞掉，不影响已完成的响应）
        trace.start("G1", "汇总输出", { role: "g" })(
          "done",
          `工具调用 ${event.steps.reduce(
            (count, step) => count + step.toolCalls.length,
            0,
          )} 次`,
        );

        // P0：轮次汇总（工具失败数按统一判定口径统计，供基线报告直接消费）
        await recordRunSummary(telemetryCtx, {
          steps: event.steps.length,
          toolCalls: event.steps.reduce(
            (count, step) => count + step.toolCalls.length,
            0,
          ),
          toolErrors: event.steps.reduce(
            (count, step) =>
              count +
              step.toolResults.filter(
                (item) =>
                  !inspectToolResult(
                    (item as { output?: unknown }).output ?? item,
                  ).ok,
              ).length,
            0,
          ),
          inputTokens: event.usage?.inputTokens ?? 0,
          outputTokens: event.usage?.outputTokens ?? 0,
          finishReason: event.finishReason,
          latencyMs: Date.now() - runStartedAt,
          stopReason,
        });
      },
    });
    // 轨迹与 reasoning 共用一条 UIMessage 流：前端无需额外连接
    const uiStream = createUIMessageStream({
      execute: async ({ writer }) => {
        // S→A 链路事件先下发，前端看板可立即渲染拆解/门禁/派发
        for (const event of preTaskEvents) {
          writer.write({
            type: "data-task",
            id: taskEventPartId(event),
            data: event,
          });
        }
        trace.attach((span) => {
          writer.write({ type: "data-trace", id: span.span_id, data: span });
        });
        // 回放 attach 之前的阶段（S1/S2），随后由 sink 实时追加
        for (const span of trace.history) {
          writer.write({ type: "data-trace", id: span.span_id, data: span });
        }
        // 图表 sink 挂载：先冲刷工具执行早期入队的图，再实时下发
        chartWriter = writer as unknown as { write: (chunk: ChartPart) => void };
        for (const part of chartQueue.splice(0)) chartWriter.write(part);
        // SACG 机械环节原始载荷（S 规划/A 拆解/脑暴/Loop 轮次/停止原因）随流下发，
        // 前端可据 data-sacg part 做结构化核查；轨迹面板已逐条展示可供肉眼检查。
        if (sacgUiPart) writer.write(sacgUiPart);
        writer.merge(result.toUIMessageStream({ sendReasoning: true }));
      },
    });
    // 意图事实先落 L0：对话输出与右侧工作流从这里开始同步
    await emitIntentEvent(
      boardTaskId,
      userText,
      takeoverContext ? "L1 未过审，L2 接管重答" : "转 L2 推理",
      "未命中确定性数据查询",
    );

    return withHeartbeat(
      createUIMessageStreamResponse({
        stream: uiStream,
        headers: takeoverContext ? { "x-l2-takeover": "1" } : undefined,
      }),
    );
  } catch (e) {
    // FAIL-OPEN：模型调用/网络异常不阻塞主链路。
    // 必须用文本流回显而不是 JSON 信封：JSON 会被 useChat 统一压成
    // 「请求失败：An error occurred.」，真实原因在界面上完全丢失。
    const reason = e instanceof Error ? e.message : "agent_chat_failed";
    console.warn("[AgentChat] degraded:", reason);
    return textUiResponse(
      `请求失败：${reason}\n\n可重试一次；若持续失败，关闭右上角 AI Agent 后改用确定性查询（行情/指标/新闻）。`,
      undefined,
      trace.history,
    );
  }
}

export async function GET() {
  return NextResponse.json(
    {
      error: "Method Not Allowed",
      message: "/api/agent/chat accepts POST only",
    },
    { status: 405 },
  );
}

export async function PUT() {
  return NextResponse.json(
    {
      error: "Method Not Allowed",
      message: "/api/agent/chat accepts POST only",
    },
    { status: 405 },
  );
}

export async function DELETE() {
  return NextResponse.json(
    {
      error: "Method Not Allowed",
      message: "/api/agent/chat accepts POST only",
    },
    { status: 405 },
  );
}
