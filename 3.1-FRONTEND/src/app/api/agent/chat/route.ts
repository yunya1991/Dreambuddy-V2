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
import {
  AGENT_MAX_OUTPUT_TOKENS,
  AGENT_MAX_STEPS,
  AGENT_TEMPERATURE,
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
import { readTaskBoard, appendTaskEvents } from "@/lib/task-board/server-store";
import {
  blockingGates,
  buildGatePendingPayload,
} from "@/lib/task-board/gate-block";
import { getGateMode } from "@/lib/task-board/gate-policy";
import type { TraceSpan } from "@/types/run-trace";
import type { IntentDecision, TaskBoardEvent } from "@/types/task-board";
import {
  assessComplexity,
  buildTaskSpec,
  inferIntent,
  type SelectedSkill,
} from "@/lib/task-board/spec-builder";
import type { ComplexityLevel, IntentType } from "@/lib/planner/planner-types";
import type { DecomposeResult } from "@/lib/task-board/decompose";
import { isResearchQuestion } from "@/lib/research/spec-builder";
import { runResearchDualTrack } from "@/lib/research/dual-track";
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
      const id = randomUUID();
      writer.write({ type: "text-start", id });
      writer.write({ type: "text-delta", id, delta: text });
      writer.write({ type: "text-end", id });
    },
  });
  return createUIMessageStreamResponse({ stream, headers });
}

interface L1Attempt {
  handled: boolean;
  answer: string;
  intent: string;
  data: unknown;
  routeSignal: GateInput["routeSignal"];
  suggestions: unknown[];
  relatedPredictionMarkets: unknown[];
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
    maxOutputTokens: 200,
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
  };
  try {
    body = await request.json();
  } catch {
    return degraded("invalid_json_body");
  }

  if (!Array.isArray(body?.messages)) {
    return degraded("messages_required");
  }

  // 对话侧门禁拦截：任务有未确认门禁时不再推进，返回 409 + 待确认清单。
  const taskId =
    (typeof body.task_id === "string" && body.task_id.trim()) ||
    request.headers.get("x-task-id")?.trim() ||
    "";
  if (taskId) {
    const snapshot = await readTaskBoard(taskId);
    if (blockingGates(snapshot).length > 0) {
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
  // 研究双轨：研究类提问先出确定性底座（零 token 可交付），Agent 开启时再补 A 轨增强。
  // 放在 L1 之前：底座比单点行情直答信息量大，且覆盖「分析类问题 L1 必回退」的场景。
  if (userText && isResearchQuestion(userText)) {
    const endResearch = trace.start("C2", "研究双轨：D 轨底座");
    try {
      const researchModel = agentEnabled
        ? resolveAgentModel({ provider: body.provider, model: body.model })
        : null;
      let researchDeadline: AbortSignal | undefined;
      const result = await runResearchDualTrack({
        text: userText,
        taskId: boardTaskId,
        deps: researchModel
          ? {
              generate: async ({ system, prompt }) => {
                researchDeadline ??= AbortSignal.timeout(35_000);
                const { text: generated } = await generateText({
                  model: researchModel,
                  system,
                  prompt,
                  temperature: 0.3,
                  maxOutputTokens: 1800,
                  abortSignal: researchDeadline,
                  maxRetries: 0,
                });
                return generated;
              },
            }
          : undefined,
      });
      endResearch("done", `${result.mode} missing=${result.coverage.missing.join(",") || "none"}`);
      if (result.gate) {
        trace.start("A1", "数字一致性门")(
          result.gate.ok ? "done" : "failed",
          result.gate.ok
            ? "增强段数值均可回溯"
            : `未回溯数字：${result.gate.unverified.join(",")}`,
        );
      }
      await emitIntentEvent(
        boardTaskId,
        userText,
        `研究双轨：${result.mode}`,
        result.coverage.missing.length > 0
          ? `缺数：${result.coverage.missing.join(",")}`
          : "底座数据已覆盖",
      );
      return textUiResponse(
        result.answer,
        undefined,
        trace.history,
        preTaskEvents,
      );
    } catch (e) {
      // FAIL-OPEN：研究分支异常继续走 L1/L2，不阻断对话
      endResearch("failed", e instanceof Error ? e.message : "unknown");
    }
  }
  if (userText) {
    const endS1 = trace.start("S1", "意图识别与 L1 试探");
    const l1Asked = Array.isArray(body.asked) ? body.asked : [];
    const l1SessionId = typeof body.session_id === "string" ? body.session_id : "";
    l1 = await tryL1Direct(userText, traceId, l1Asked, l1SessionId);
    endS1(l1?.handled ? "done" : "skipped", l1?.handled ? `L1 命中：${l1.intent}` : "未命中，转 L2");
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
        trace.start("L1", "L1 确定性直答", { role: "l1" })("done", l1.intent);
        trace.start("G1", "输出简报", { role: "g" })("done", "未调用大模型");
        await emitIntentEvent(
          boardTaskId,
          userText,
          `L1 直答：${l1.intent}`,
          "命中确定性数据查询",
        );
        return textUiResponse(
          l1.answer,
          headers,
          trace.history,
          preTaskEvents,
          l1.suggestions,
          l1.relatedPredictionMarkets,
        );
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

    const system = buildChatSystem(profile, [takeoverContext, brainstormContext]);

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
        if (event.finishReason === "length") {
          console.warn(
            "[AgentChat] 输出达到 maxOutputTokens 被截断:",
            AGENT_MAX_OUTPUT_TOKENS,
            `steps=${event.steps.length}`,
          );
        }
        endL2(
          "done",
          `steps=${event.steps.length} tokens=${event.usage?.inputTokens ?? 0}/${event.usage?.outputTokens ?? 0}`,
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
    // FAIL-OPEN：模型调用/网络异常不阻塞主链路
    console.warn("[AgentChat] degraded:", e instanceof Error ? e.message : e);
    return degraded(e instanceof Error ? e.message : "agent_chat_failed");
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
