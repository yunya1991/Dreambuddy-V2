import path from 'path';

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
    json: (body: unknown, init?: { status?: number; headers?: Record<string, string> }) => ({
      body,
      status: init?.status ?? 200,
      headers: init?.headers ?? {},
    }),
  },
}));

type CliResult = { stdout: string; stderr?: string };

function ok(data: unknown): CliResult {
  return { stdout: JSON.stringify({ success: true, data }) };
}

function cliError(code: string, message = 'safe error', httpStatus = 503) {
  return Object.assign(new Error('process failed'), {
    stdout: JSON.stringify({
      success: false,
      error: { code, message, http_status: httpStatus },
    }),
    stderr: '/private/secret/absolute/path',
  });
}

async function call(
  segments = ['valuation', 'overview'],
  params = '',
  method = 'GET',
) {
  const { handleValuationRequest } = require('./dashboard-server') as typeof import('./dashboard-server');
  return handleValuationRequest(segments, new URLSearchParams(params), method) as Promise<any>;
}

beforeEach(() => {
  jest.resetModules();
  mockExecFile.mockReset();
  delete process.env.DREAMBUDDY_ROOT;
  delete process.env.COGNITIVE_PYTHON;
  delete process.env.PYTHON;
  delete process.env.VALUATION_SNAPSHOT_DIR;
  delete process.env.VALUATION_DAL_PATH;
  delete process.env.VALUATION_BACKTEST_REPORT;
  delete process.env.VALUATION_INTERVAL_REPORT;
});

describe('valuation BFF handler', () => {
  it('runs module CLI and returns the standard success envelope', async () => {
    mockExecFile.mockResolvedValue(ok({ schema: 'overview', items: [] }));
    const response = await call();
    expect(response.status).toBe(200);
    expect(response.body).toEqual({
      success: true,
      data: { schema: 'overview', items: [] },
    });
    const [python, args, options] = mockExecFile.mock.calls[0];
    expect(python).toBe('python3');
    // 直接加载轻量 valuation 包，避免 force_vector/__init__.py 预热整套
    // 战略计算模块导致只读查询超过 30 秒。
    expect(args).toEqual(['-m', 'valuation.dashboard_cli', 'overview']);
    expect(options.timeout).toBe(60_000);
    const pythonPaths = options.env.PYTHONPATH.split(path.delimiter);
    expect(pythonPaths[0]).toContain('11-易经推理系统/scripts/memory_l4/force_vector');
    expect(pythonPaths[1]).toMatch(/11-易经推理系统\/scripts\/memory_l4$/);
    expect(options.cwd).toEqual(expect.any(String));
  });

  it('prefers COGNITIVE_PYTHON over PYTHON and the default python3', async () => {
    // 云端 systemd 仅注入 COGNITIVE_PYTHON；必须优先使用，否则系统 python3
    // 缺 numpy 等依赖会导致估值接口运行时 500。beforeEach 已 resetModules，
    // 此处设 env 后模块重新加载，PYTHON_BIN 能正确捕获。
    process.env.COGNITIVE_PYTHON = '/venv/bin/python';
    process.env.PYTHON = '/other/bin/python';
    mockExecFile.mockResolvedValue(ok({ schema: 'methods' }));
    await call(['valuation', 'methods']);
    expect(mockExecFile.mock.calls[0][0]).toBe('/venv/bin/python');
  });

  it('falls back to PYTHON when COGNITIVE_PYTHON is unset', async () => {
    process.env.PYTHON = '/other/bin/python';
    mockExecFile.mockResolvedValue(ok({ schema: 'methods' }));
    await call(['valuation', 'methods']);
    expect(mockExecFile.mock.calls[0][0]).toBe('/other/bin/python');
  });

  it('rejects invalid status and boolean before spawning Python', async () => {
    const invalidStatus = await call(['valuation', 'overview'], 'status=bogus');
    expect(invalidStatus.status).toBe(400);
    expect(invalidStatus.body.error.code).toBe('invalid_status');

    const invalidBool = await call(['valuation', 'overview'], 'allowed_only=yes');
    expect(invalidBool.status).toBe(400);
    expect(invalidBool.body.error.code).toBe('invalid_query');
    expect(mockExecFile).not.toHaveBeenCalled();
  });

  it('validates detail symbol and maps missing registration to 404', async () => {
    const invalid = await call(['valuation', 'detail'], 'symbol=../etc');
    expect(invalid.status).toBe(400);
    expect(invalid.body.error.code).toBe('invalid_symbol');

    mockExecFile.mockRejectedValueOnce(cliError('symbol_not_registered', 'not found', 404));
    const missing = await call(['valuation', 'detail'], 'symbol=UNKNOWN');
    expect(missing.status).toBe(404);
    expect(missing.body.error.code).toBe('symbol_not_registered');
    expect(missing.body.error.message).not.toContain('/private');
  });

  it('maps corrupt latest snapshot to 503 without leaking stderr', async () => {
    mockExecFile.mockRejectedValueOnce(cliError('latest_snapshot_invalid'));
    const response = await call();
    expect(response.status).toBe(503);
    expect(response.body).toEqual({
      success: false,
      error: {
        code: 'latest_snapshot_invalid',
        message: '最新估值快照不可用',
      },
    });
  });

  it('rejects POST and unknown endpoints', async () => {
    const post = await call(['valuation', 'overview'], '', 'POST');
    expect(post.status).toBe(405);
    const unknown = await call(['valuation', 'recompute']);
    expect(unknown.status).toBe(404);
    expect(mockExecFile).not.toHaveBeenCalled();
  });

  it('deduplicates in-flight identical requests', async () => {
    let resolve!: (value: CliResult) => void;
    mockExecFile.mockImplementation(
      () => new Promise<CliResult>((done) => { resolve = done; }),
    );
    const first = call();
    const second = call();
    await Promise.resolve();
    resolve(ok({ schema: 'overview' }));
    const [a, b] = await Promise.all([first, second]);
    expect(a.status).toBe(200);
    expect(b.status).toBe(200);
    expect(mockExecFile).toHaveBeenCalledTimes(1);
  });

  it('caches successful overview responses for 30 seconds', async () => {
    const now = jest.spyOn(Date, 'now');
    now.mockReturnValue(1_000_000);
    mockExecFile.mockResolvedValue(ok({ schema: 'overview' }));
    await call();
    now.mockReturnValue(1_029_999);
    await call();
    expect(mockExecFile).toHaveBeenCalledTimes(1);
    now.mockReturnValue(1_030_001);
    await call();
    expect(mockExecFile).toHaveBeenCalledTimes(2);
    now.mockRestore();
  });

  it('does not cache failures and allows a retry', async () => {
    mockExecFile
      .mockRejectedValueOnce(cliError('latest_snapshot_invalid'))
      .mockResolvedValueOnce(ok({ schema: 'overview' }));
    const failed = await call();
    const retried = await call();
    expect(failed.status).toBe(503);
    expect(retried.status).toBe(200);
    expect(mockExecFile).toHaveBeenCalledTimes(2);
  });

  it('uses command-specific timeout and report environment', async () => {
    process.env.VALUATION_BACKTEST_REPORT = '/tmp/report.json';
    mockExecFile.mockResolvedValue(ok({ status: 'audit_not_generated' }));
    await call(['valuation', 'hypotheses']);
    const [, , options] = mockExecFile.mock.calls[0];
    expect(options.timeout).toBe(30_000);
    expect(options.env.VALUATION_BACKTEST_REPORT).toBe('/tmp/report.json');
  });
});
