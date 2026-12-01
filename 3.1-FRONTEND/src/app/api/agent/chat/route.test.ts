/**
 * @jest-environment node
 */
import { NextRequest } from 'next/server';

jest.mock('@/lib/agent/providers', () => ({ resolveAgentModel: jest.fn() }));
jest.mock('@/lib/agent/mcp-multi-shell', () => ({ getAgentMcpTools: jest.fn() }));
jest.mock('@/lib/agent/capability-tools', () => ({ createCapabilityTools: jest.fn() }));
jest.mock('@/lib/agent/chat-prompt', () => ({
  AGENT_MAX_OUTPUT_TOKENS: 1000,
  AGENT_MAX_STEPS: 5,
  AGENT_TEMPERATURE: 0,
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

import { POST } from './route';

const RELATED_MARKET = {
  market_uid: 'polymarket:btc-up',
  outcome_uid: 'polymarket:btc-up:yes',
  venue: 'polymarket',
  implied_probability: 0.62,
  association_id: 'assoc-1',
};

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
