/**
 * @jest-environment node
 */
import { NextRequest } from 'next/server';

jest.mock('@/lib/agent/providers', () => ({ resolveAgentModel: jest.fn() }));
jest.mock('@/lib/agent/prompt-runtime', () => ({
  renderAgentSystemPrompt: jest.fn(() => ({ block: '', systemPrompt: '', meta: null, injected: false, version: '' })),
}));
jest.mock('@/lib/agent/mcp-multi-shell', () => ({ getAgentMcpTools: jest.fn() }));
jest.mock('@/lib/agent/capability-tools', () => ({ createCapabilityTools: jest.fn() }));
jest.mock('@/lib/agent/chat-prompt', () => ({
  AGENT_MAX_OUTPUT_TOKENS: 1000,
  AGENT_MAX_STEPS: 5,
  AGENT_TEMPERATURE: 0,
  AGENT_JUDGE_MAX_OUTPUT_TOKENS: 1000,
  buildChatSystem: jest.fn(),
  parseStepVerdict: jest.fn(),
}));
jest.mock('@/lib/agent/tool-telemetry', () => ({
  inspectToolResult: jest.fn(),
  recordRunSummary: jest.fn(),
  recordStep: jest.fn(),
  withToolTelemetry: jest.fn(),
}));
jest.mock('@/lib/agent/tool-profiles', () => ({
  filterToolsByProfile: jest.fn(),
  resolveToolProfile: jest.fn(),
}));
jest.mock('@/lib/product/entitlement', () => ({ isEntitled: jest.fn() }));
jest.mock('@/lib/auth-role', () => ({ isAdminSession: jest.fn() }));
jest.mock('@/lib/l1-base-url', () => ({ l1BaseUrl: () => 'http://localhost' }));
jest.mock('@/lib/billing/meter', () => ({
  estimateChatCu: jest.fn(),
  hasCompute: jest.fn(),
  reserveCu: jest.fn(),
  settleReservation: jest.fn(),
}));
jest.mock('@/lib/agent/distill-outbox', () => ({ maybeWriteSessionSummary: jest.fn() }));
jest.mock('@/lib/l1-answer-guard', () => ({
  buildTakeoverContext: jest.fn(),
  reviewL1Answer: jest.fn().mockResolvedValue({
    verdict: 'pass',
    reasons: [],
    missing: [],
    gateMs: 1,
    judgeMs: 0,
  }),
}));
jest.mock('@/lib/monitor-bus', () => ({ emitMonitorEvent: jest.fn() }));
jest.mock('@/lib/agent/run-trace', () => ({
  createTraceHandle: jest.fn(() => ({
    history: [],
    start: jest.fn(() => jest.fn()),
  })),
}));
jest.mock('@/lib/task-board/server-store', () => ({
  readTaskBoard: jest.fn().mockResolvedValue({ spec: null }),
  appendTaskEvents: jest.fn().mockResolvedValue(undefined),
}));
jest.mock('@/lib/task-board/gate-block', () => ({
  blockingGates: jest.fn(() => []),
  buildGatePendingPayload: jest.fn(),
}));
jest.mock('@/lib/task-board/gate-policy', () => ({ getGateMode: jest.fn() }));
jest.mock('@/lib/task-board/spec-builder', () => ({
  assessComplexity: jest.fn(),
  buildTaskSpec: jest.fn(),
  inferIntent: jest.fn(),
}));
jest.mock('ai', () => ({
  ...jest.requireActual('ai'),
  generateText: jest.fn(),
  streamText: jest.fn(),
}));

import { POST } from './route';
import { generateText, streamText } from 'ai';
import { resolveAgentModel } from '@/lib/agent/providers';
import { getAgentMcpTools } from '@/lib/agent/mcp-multi-shell';
import { readTaskBoard } from '@/lib/task-board/server-store';
import { assessComplexity } from '@/lib/task-board/spec-builder';
import { createTraceHandle } from '@/lib/agent/run-trace';
import { hasCompute } from '@/lib/billing/meter';
import { isAdminSession } from '@/lib/auth-role';
import { isEntitled } from '@/lib/product/entitlement';
import { filterToolsByProfile, resolveToolProfile } from '@/lib/agent/tool-profiles';
import { withToolTelemetry } from '@/lib/agent/tool-telemetry';
import { createCapabilityTools } from '@/lib/agent/capability-tools';

const RELATED_MARKET = {
  market_uid: 'polymarket:btc-up',
  outcome_uid: 'polymarket:btc-up:yes',
  venue: 'polymarket',
  implied_probability: 0.62,
  association_id: 'assoc-1',
};

/** 壳 sacg_orchestrate 的出参形态（含机械环节：iterations/loop/budget/stop_reason） */
const SACG_KERNEL_PAYLOAD = JSON.stringify({
  ok: true,
  stages: ['S', 'A', 'C', 'G'],
  plan: { intent_hint: null, spec: null, plan_items: ['维度1', '维度2', '维度3'] },
  nodes: [
    { node_id: 'N1', objective: '维度1' },
    { node_id: 'N2', objective: '维度2' },
  ],
  node_results: [
    {
      node_id: 'N1',
      action: 'CONTINUE',
      output: {
        via: 'dsh',
        need: 'data',
        role: 'l1_reader',
        tool: 'l1_query',
        data: { price: 90000 },
      },
    },
    {
      node_id: 'N2',
      action: 'CONTINUE',
      output: {
        via: 'dsh',
        need: 'analysis',
        role: 'research',
        tool: 'unified_search',
        data: { hits: [1, 2, 3] },
      },
    },
    // 同一节点重跑的空结果不应覆盖有效证据
    { node_id: 'N2', action: 'REDO', output: { via: null, need: 'analysis', data: null } },
  ],
  iterations: [{ round: 1, executed: ['N1', 'N2'], decisions: [], verdict: 'degraded' }],
  loop: { enabled: true, rounds_used: 1 },
  budget: { cu_total: 12, cu_used: 4 },
  stop_reason: { stop_reason: 'no_next_context', steps: 3, cost_cu: 4, resumable: false },
  exploration: { enabled: true, rounds: 1, brainstorms: [], evidence: [], gaps: [] },
});

describe('POST /api/agent/chat prediction-market attachments', () => {
  afterEach(() => {
    jest.restoreAllMocks();
  });

  it('preserves structured related markets and suggestions in the L1 UI stream', async () => {
    jest.spyOn(global, 'fetch').mockResolvedValue(Response.json({
      ok: true,
      data: {
        handled: true,
        answer: '原热点回答\n相关预测市场：62.00%',
        intent: 'event_listing',
        data: {
          related_prediction_markets: [RELATED_MARKET],
          suggestions: [{ label: '预测市场', query: 'BTC 相关预测市场' }],
        },
        route_signal: { decision: 'L1_DIRECT' },
      },
    }));

    const response = await POST(new NextRequest('http://localhost/api/agent/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        agent_enabled: false,
        messages: [{
          id: 'user-1',
          role: 'user',
          parts: [{ type: 'text', text: 'BTC 最近有什么热点和事件' }],
        }],
      }),
    }));
    const raw = await response.text();
    const events = raw
      .split('\n')
      .filter((line) => line.startsWith('data: ') && line !== 'data: [DONE]')
      .map((line) => JSON.parse(line.slice(6)));

    expect(events.find((event) => event.type === 'data-prediction-markets')?.data).toEqual({
      related_prediction_markets: [RELATED_MARKET],
    });
    expect(events.find((event) => event.type === 'data-suggestions')?.data).toEqual({
      suggestions: [{ label: '预测市场', query: 'BTC 相关预测市场' }],
    });
    expect(events.some((event) => event.type === 'text-delta' && event.delta.includes('原热点回答'))).toBe(true);
  });
});

describe('POST /api/agent/chat 单链路：研究类提问走 L2', () => {
  const parseEvents = (raw: string) =>
    raw
      .split('\n')
      .filter((line) => line.startsWith('data: ') && line !== 'data: [DONE]')
      .map((line) => JSON.parse(line.slice(6)) as Record<string, unknown>);

  /** L2 出口：streamText 只需提供 toUIMessageStream（route 会 merge 进主 UI 流） */
  const l2Stream = () => ({
    toUIMessageStream: () =>
      new ReadableStream({
        start(controller) {
          controller.enqueue({ type: 'text-start', id: 't1' });
          controller.enqueue({
            type: 'text-delta',
            id: 't1',
            delta: '结论：中期空头，短期反弹',
          });
          controller.enqueue({ type: 'text-end', id: 't1' });
          controller.close();
        },
      }),
  });

  const post = (extra: Record<string, unknown> = {}) =>
    POST(
      new NextRequest('http://localhost/api/agent/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          agent_enabled: true,
          ...extra,
          messages: [
            {
              id: 'user-1',
              role: 'user',
              parts: [{ type: 'text', text: '分析比特币价格趋势' }],
            },
          ],
        }),
      }),
    );

  beforeEach(() => {
    (createTraceHandle as jest.Mock).mockImplementation(() => ({
      history: [],
      start: jest.fn(() => jest.fn()),
      attach: jest.fn(),
      emit: jest.fn(),
    }));
    (readTaskBoard as jest.Mock).mockResolvedValue({
      spec: { status: 'confirmed', fields: [] },
    });
    (assessComplexity as jest.Mock).mockReturnValue({ level: 'quick', score: 0 });
    (resolveAgentModel as jest.Mock).mockReturnValue({ modelId: 'local-qwen' });
    (hasCompute as jest.Mock).mockResolvedValue(true);
    (isAdminSession as jest.Mock).mockResolvedValue(false);
    (isEntitled as jest.Mock).mockReturnValue(true);
    (resolveToolProfile as jest.Mock).mockReturnValue({ id: 'workbench' });
    (filterToolsByProfile as jest.Mock).mockImplementation((tools) => tools);
    (withToolTelemetry as jest.Mock).mockImplementation((tools) => tools);
    (createCapabilityTools as jest.Mock).mockReturnValue({});
    (streamText as jest.Mock).mockImplementation(() => l2Stream());
    (getAgentMcpTools as jest.Mock).mockResolvedValue({
      sacg_orchestrate: { execute: jest.fn().mockResolvedValue(SACG_KERNEL_PAYLOAD) },
    });
    // L1 未命中 → 进 L2；研究类提问不再有第三条旁路
    // 每次调用返回新 Response：同一实例被 json() 读两次会抛 Body is unusable
    jest.spyOn(global, 'fetch').mockImplementation(async () =>
      Response.json({ ok: true, data: { handled: false } }),
    );
  });

  afterEach(() => {
    jest.restoreAllMocks();
    jest.clearAllMocks();
  });

  it('研究类提问进 L2：下发 SACG 载荷，正文由 L2 模型产出，且不再出现研究双轨', async () => {
    const events = parseEvents(await (await post()).text());

    const sacgPart = events.find((event) => event.type === 'data-sacg');
    expect(sacgPart).toBeTruthy();
    const data = sacgPart?.data as Record<string, unknown>;
    // SACG 机械环节（S 规划/A 拆解/budget/stop_reason）原样进流
    expect(data.sacg_stop_reason).toMatchObject({ stop_reason: 'no_next_context' });
    expect((data.plan as Record<string, unknown>).plan_items).toHaveLength(3);

    // 旁路已删：轨迹里不应再有「研究双轨」环节
    const labels = events
      .filter((event) => event.type === 'data-trace')
      .map((event) => String((event.data as Record<string, unknown>)?.label ?? ''));
    expect(labels.some((label) => label.includes('研究双轨'))).toBe(false);

    // 正文来自 L2（streamText），且不再出现研究底座标记
    expect(
      events.some(
        (event) => event.type === 'text-delta' && String(event.delta).includes('结论：中期空头'),
      ),
    ).toBe(true);
    expect(JSON.stringify(events)).not.toContain('【数据底座');
    expect(JSON.stringify(events)).not.toContain('第1段·中文推理');
  });

  it('模型不可用时不拖第三条链路：明确提示未配置模型', async () => {
    (resolveAgentModel as jest.Mock).mockReturnValue(null);

    const events = parseEvents(await (await post()).text());

    expect(events.some((event) => event.type === 'data-sacg')).toBe(false);
    const text = events
      .filter((event) => event.type === 'text-delta')
      .map((event) => String(event.delta))
      .join('');
    expect(text).toContain('未配置对话模型');
    expect(text).not.toContain('【数据底座');
  });

  it('整链只出一种语言：zh 默认走中文环节文案，locale=en 全切英文', async () => {
    const labels: string[] = [];
    (createTraceHandle as jest.Mock).mockImplementation(() => ({
      history: [],
      start: jest.fn((_stage: string, label: string) => {
        labels.push(String(label));
        return jest.fn();
      }),
      attach: jest.fn(),
      emit: jest.fn(),
    }));

    const zhEvents = parseEvents(await (await post()).text());
    const zhData = zhEvents.find((event) => event.type === 'data-sacg')?.data as Record<
      string,
      unknown
    >;
    expect(zhData.reasoning_lang).toBe('zh');
    expect(labels.some((label) => label.includes('SACG·S 规划'))).toBe(true);

    labels.length = 0;
    const enEvents = parseEvents(await (await post({ locale: 'en' })).text());
    const enData = enEvents.find((event) => event.type === 'data-sacg')?.data as Record<
      string,
      unknown
    >;
    expect(enData.reasoning_lang).toBe('en');
    expect(labels.some((label) => label.includes('SACG·S plan'))).toBe(true);
    expect(labels.some((label) => label.includes('SACG·S 规划'))).toBe(false);
  });

  it('模型不可用时研究类提问回落 L1 底座（research_snapshot）', async () => {
    (resolveAgentModel as jest.Mock).mockReturnValue(null);
    // 首次 L1 试探未命中；仅在显式透传 research_snapshot 时返回底座
    (globalThis as { fetch?: unknown }).fetch = jest.fn(async (_url: unknown, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body ?? '{}')) as { intent?: string };
      if (body.intent === 'research_snapshot') {
        return Response.json({
          ok: true,
          data: {
            handled: true,
            intent: 'research_snapshot',
            answer: '【数据底座 · 确定性轨道】\n- 现价：48335.8 USDT',
            route_signal: { decision: 'L1_DIRECT' },
          },
        });
      }
      return Response.json({ ok: true, data: { handled: false } });
    });

    const events = parseEvents(await (await post()).text());
    const text = events
      .filter((event) => event.type === 'text-delta')
      .map((event) => String(event.delta))
      .join('');

    expect(text).toContain('【数据底座');
    expect(text).toContain('以上为确定性底座，未做推理结论');
    expect(events.some((event) => event.type === 'text-delta' && String(event.delta).includes('未配置对话模型'))).toBe(false);
  });

  it('研究类提问先做能力检索，只装载命中项而不是全量目录', async () => {
    const spanDetails = new Map<string, string>();
    (createTraceHandle as jest.Mock).mockImplementation(() => ({
      history: [],
      start: jest.fn(
        (_stage: string, label: string) => (status: string, detail?: string) => {
          spanDetails.set(String(label), `${status}|${detail ?? ''}`);
        },
      ),
      attach: jest.fn(),
      emit: jest.fn(),
    }));

    await (await post()).text();

    const detail = spanDetails.get('能力检索') ?? '';
    expect(detail).toContain('装载');
    expect(detail).toMatch(/market\.|dsh\.|research\./);
    expect(detail).not.toContain('装载 32 条');
  });
});
