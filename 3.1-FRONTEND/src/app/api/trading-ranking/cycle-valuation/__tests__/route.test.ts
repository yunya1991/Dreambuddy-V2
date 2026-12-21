/**
 * GET /api/trading-ranking/cycle-valuation 契约测试（SPEC §6.1 / A17）
 *
 * 红线：
 * - 只透传 P2/P3/P4 三块，`direction` 一律不出现（契约 forbidden）
 * - 失败 FAIL-OPEN：503 + degraded=true，前端各区块走空态而不整页崩
 * - execFile 超时 10s（纯本地读 JSON，不允许挂住请求）
 */

jest.mock('next/server', () => ({
  NextResponse: {
    json: (body: unknown, init?: { status?: number }) => ({
      status: init?.status ?? 200,
      body,
    }),
  },
}));

jest.mock('child_process', () => ({ execFile: jest.fn() }));
jest.mock('@/lib/runtime-paths', () => ({ PYTHON_BIN: 'python3' }));

import { GET } from '../route';
import { execFile } from 'child_process';

const execFileMock = execFile as unknown as jest.Mock;

type MockResponse = { status: number; body: Record<string, unknown> };

const TOP_LEVEL_KEYS = [
  'allocation',
  'degraded',
  'degraded_reasons',
  'generated_at',
  'schema',
  'success',
  'technical',
  'valuation',
];

function payload() {
  return {
    success: true,
    schema: 'cycle_valuation_view.v1',
    generated_at: '2026-12-21T02:11:00+08:00',
    degraded: false,
    degraded_reasons: [],
    allocation: {
      status: 'ok',
      reason: null,
      as_of_quarter: '2026-Q4',
      generated_at: '2026-12-20T10:43:56+00:00',
      saa_version: 'saa.v2',
      prior_level: 'P1',
      band: { status: 'inside_band', hit: [] },
      classes: [{ asset: 'COMM', rel_delta: 0.404062, target_pct: 5.6162, saa_pct: 4.0 }],
      total_classes: 8,
    },
    valuation: {
      status: 'ok',
      reason: null,
      as_of: '2026-12-20',
      coins: [{ symbol: 'BTC', tier: 'L1', v: 0.8105, percentile: 9.475, reason: null }],
      total_ranked: 1,
    },
    technical: {
      status: 'ok',
      reason: null,
      as_of: '2026-12-21T02:00:00+08:00',
      coins: [{ symbol: 'BTC', tech_conf: 75, tech_tier: 'Tier3', tech_main: 'macd_bull' }],
      total_ranked: 1,
    },
  };
}

function mockStdout(stdout: string) {
  execFileMock.mockImplementation(
    (_bin: string, _args: string[], _opts: unknown, cb: (e: Error | null, r?: unknown) => void) =>
      cb(null, { stdout, stderr: '' }),
  );
}

function mockError(message: string) {
  execFileMock.mockImplementation(
    (_bin: string, _args: string[], _opts: unknown, cb: (e: Error | null, r?: unknown) => void) =>
      cb(new Error(message)),
  );
}

async function call(): Promise<MockResponse> {
  return (await GET()) as unknown as MockResponse;
}

beforeEach(() => execFileMock.mockReset());

describe('GET /api/trading-ranking/cycle-valuation', () => {
  it('正常：原样透传三块，degraded=false', async () => {
    mockStdout(JSON.stringify(payload()));
    const res = await call();

    expect(res.status).toBe(200);
    expect(res.body.success).toBe(true);
    expect(res.body.degraded).toBe(false);
    const valuation = res.body.valuation as { coins: Array<{ tier: string }> };
    const technical = res.body.technical as {
      coins: Array<{ tech_tier: string }>;
    };
    expect(valuation.coins[0].tier).toBe('L1');
    expect(technical.coins[0].tech_tier).toBe('Tier3');
  });

  it('白名单：顶层字段集合固定，且不出现 direction 等禁止字段', async () => {
    mockStdout(JSON.stringify(payload()));
    const res = await call();

    expect(Object.keys(res.body).sort()).toEqual(TOP_LEVEL_KEYS);
    const blob = JSON.stringify(res.body);
    expect(blob).not.toContain('"direction"');
    expect(blob).not.toContain('price_target');
    expect(blob).not.toContain('expected_return');
    expect(blob).not.toContain('point_turn');
  });

  it('脚本失败 → 503 + degraded=true + bff_error', async () => {
    mockError('boom');
    const res = await call();

    expect(res.status).toBe(503);
    expect(res.body.success).toBe(false);
    expect(res.body.degraded).toBe(true);
    expect(res.body.degraded_reasons).toEqual(['bff_error']);
    expect(res.body.valuation).toBeNull();
  });

  it('超时/缓冲参数：timeout=60000ms（P4 首次回落需拉 K 线），maxBuffer=10MB', async () => {
    mockStdout(JSON.stringify(payload()));
    await call();

    const opts = execFileMock.mock.calls[0][2];
    expect(opts.timeout).toBe(60000);
    expect(opts.maxBuffer).toBe(10 * 1024 * 1024);
  });

  it('stdout 有日志噪音时仍取 JSON 行', async () => {
    mockStdout(`[warn] loading\n${JSON.stringify(payload())}\n`);
    const res = await call();

    expect(res.status).toBe(200);
    expect(res.body.schema).toBe('cycle_valuation_view.v1');
  });

  it('stdout 不是 JSON → 503 而不是抛异常', async () => {
    mockStdout('not a json at all');
    const res = await call();

    expect(res.status).toBe(503);
    expect(res.body.degraded).toBe(true);
  });
});
