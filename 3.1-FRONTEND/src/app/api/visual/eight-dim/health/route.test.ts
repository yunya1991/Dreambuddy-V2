import type { EightDimHealth, EightDimHealthFactor } from '../../../../../components/visual/types';

export {};

const mockExecFile = jest.fn();

jest.mock('child_process', () => ({
  execFile: (...args: unknown[]) => mockExecFile(...args),
}));

jest.mock('util', () => ({
  promisify: (fn: unknown) => fn,
}));

jest.mock('next/server', () => ({
  NextResponse: {
    json: (body: unknown, init?: { status?: number }) => ({
      body,
      status: init?.status ?? 200,
    }),
  },
}));

// 与 scripts/visual_eight_dim_health.py 输出逐字段对齐的最小合法 payload（35 因子 / 8 维）。
// 编译时赋给 EightDimHealth：字段增减会在 tsc 阶段报错，锁定类型契约（TR-6.4）。
function validHealthPayload(): EightDimHealth {
  const dimensions = ['C1', 'C2', 'C3', 'C4', 'C6', 'C7', 'C8', 'news'];
  const factors: EightDimHealthFactor[] = Array.from({ length: 35 }, (_, i) => ({
    dimension: dimensions[i % dimensions.length],
    factor: `factor_${i}`,
    status: i % 2 === 0 ? 'available' : 'unavailable',
    unavailable_reason: i % 2 === 0 ? '' : 'insufficient_calendar_days',
    n_calendar_days: 250 + i,
    coverage_ratio: 0.5 + i * 0.01,
    age_days: i * 0.5,
    pit_unsafe: i % 6 === 0,
    degenerate_ratio: 0,
    value_validation_status: 'candidate_frozen',
    first: 1700000000 + i,
    last: 1796000000 + i,
    n_points: 100 + i,
    feature_method_id: `factor_${i}.r2.1.ema20`,
    feature_role: 'state',
    leader_asset: 'BTC',
    unit: 'USD',
    native_frequency: '1d',
  }));
  return {
    ok: true,
    as_of: 1796842800,
    snapshot_id: 'eight_dim_health_test',
    generated_at: '2026-12-10T00:00:00Z',
    asset_scope: 'global',
    dimensions: dimensions.map((d) => ({
      dimension: d,
      label: d,
      n_factors: 0,
      n_available: 0,
      n_stale: 0,
      n_unavailable: 0,
      n_degenerate: 0,
      n_pit_unsafe: 0,
    })),
    factors,
    summary: {
      total: 35,
      available: 17,
      stale: 0,
      unavailable: 18,
      degenerate: 0,
      pit_unsafe: 6,
      min_calendar_days: 250,
    },
  };
}

const FACTOR_FIELDS: (keyof EightDimHealthFactor)[] = [
  'dimension',
  'factor',
  'status',
  'unavailable_reason',
  'n_calendar_days',
  'coverage_ratio',
  'age_days',
  'pit_unsafe',
  'degenerate_ratio',
  'value_validation_status',
  'first',
  'last',
  'n_points',
  'feature_method_id',
  'feature_role',
  'leader_asset',
  'unit',
  'native_frequency',
];

beforeEach(() => {
  jest.resetModules();
  mockExecFile.mockReset();
});

function loadRoute() {
  return require('./route') as typeof import('./route');
}

function requestWith(params: Record<string, string | null>) {
  return {
    nextUrl: { searchParams: { get: (k: string) => (k in params ? params[k] : null) } },
  } as any;
}

describe('GET /api/visual/eight-dim/health 契约（TR-6.1 / TR-6.4）', () => {
  it('HTTP 200 且返回 35 条因子记录、字段齐全', async () => {
    mockExecFile.mockResolvedValue({ stdout: JSON.stringify(validHealthPayload()) });
    const { GET } = loadRoute();
    const res = await GET(requestWith({}));

    expect(res.status).toBe(200);
    const body = (res as any).body as EightDimHealth;
    expect(body.ok).toBe(true);
    expect(body.factors).toHaveLength(35);
    expect(body.dimensions).toHaveLength(8);
    expect(body.summary.total).toBe(35);
    // 每条因子记录字段齐全（运行时形状守护，与 EightDimHealthFactor 对齐）
    for (const f of body.factors) {
      for (const field of FACTOR_FIELDS) {
        expect(f).toHaveProperty(field as string);
      }
    }
  });

  it('FAIL-OPEN：子进程失败时 503 + ok:false + 降级骨架，不伪造健康数据', async () => {
    mockExecFile.mockRejectedValue(new Error('timeout'));
    const { GET } = loadRoute();
    const res = await GET(requestWith({}));

    expect(res.status).toBe(503);
    const body = (res as any).body as Partial<EightDimHealth> & { degraded?: boolean; error?: string };
    expect(body.ok).toBe(false);
    expect(body.degraded).toBe(true);
    expect(body.factors).toEqual([]);
    expect(body.dimensions).toEqual([]);
    expect(body.summary).toEqual({
      total: 0,
      available: 0,
      stale: 0,
      unavailable: 0,
      degenerate: 0,
      pit_unsafe: 0,
      min_calendar_days: 0,
    });
    expect(typeof body.error).toBe('string');
  });

  it('as_of 查询参数透传给脚本', async () => {
    mockExecFile.mockResolvedValue({ stdout: JSON.stringify(validHealthPayload()) });
    const { GET } = loadRoute();
    await GET(requestWith({ as_of: '1796842800' }));

    const args = mockExecFile.mock.calls[0];
    const argv = args[1] as string[];
    expect(argv).toContain('--as-of');
    expect(argv[argv.indexOf('--as-of') + 1]).toBe('1796842800');
  });

  it('失败不缓存，后续请求可重试', async () => {
    mockExecFile
      .mockRejectedValueOnce(new Error('boom'))
      .mockResolvedValueOnce({ stdout: JSON.stringify(validHealthPayload()) });
    const { GET } = loadRoute();

    const failed = await GET(requestWith({}));
    const retried = await GET(requestWith({}));

    expect(failed.status).toBe(503);
    expect(retried.status).toBe(200);
    expect(mockExecFile).toHaveBeenCalledTimes(2);
  });

  it('相同 as_of 的并发请求只启动一个子进程（inFlight 合并）', async () => {
    const resolvers: Array<(v: { stdout: string }) => void> = [];
    mockExecFile.mockImplementation(
      () => new Promise((resolve) => resolvers.push(resolve)),
    );
    const { GET } = loadRoute();

    const pending = Promise.all([GET(requestWith({ as_of: '1' })), GET(requestWith({ as_of: '1' }))]);
    resolvers.forEach((r) => r({ stdout: JSON.stringify(validHealthPayload()) }));
    await pending;

    expect(mockExecFile).toHaveBeenCalledTimes(1);
  });
});
