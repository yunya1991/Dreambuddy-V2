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

const ENV_KEYS = ['COGNITIVE_PYTHON', 'PYTHON'] as const;
const originalEnv = Object.fromEntries(ENV_KEYS.map(key => [key, process.env[key]]));

// last-good 磁盘缓存是跨进程状态：每个用例前清空，避免上一条成功响应污染下一次 503 断言。
beforeEach(async () => {
  const fs = require('fs/promises');
  const path = require('path');
  await fs.rm(path.join(process.cwd(), '.cache', 'visual-overview'), {
    recursive: true,
    force: true,
  });
});

async function runOverview(env: Partial<Record<(typeof ENV_KEYS)[number], string>>) {
  for (const key of ENV_KEYS) delete process.env[key];
  Object.assign(process.env, env);
  jest.resetModules();
  mockExecFile.mockReset();
  mockExecFile.mockResolvedValue({ stdout: '{"ok":true,"visuals":[],"recommended":[]}' });

  const { GET } = require('./route') as typeof import('./route');
  const request = { nextUrl: { searchParams: { get: () => null } } };
  await GET(request as any);
  return mockExecFile.mock.calls[0][0];
}

afterAll(() => {
  for (const key of ENV_KEYS) {
    const value = originalEnv[key];
    if (value === undefined) delete process.env[key];
    else process.env[key] = value;
  }
});

describe('GET /api/visual/overview Python 解释器', () => {
  it('优先使用 COGNITIVE_PYTHON', async () => {
    await expect(
      runOverview({ COGNITIVE_PYTHON: '/venv/bin/python', PYTHON: '/other/bin/python' }),
    ).resolves.toBe('/venv/bin/python');
  });

  it('COGNITIVE_PYTHON 缺失时使用 PYTHON', async () => {
    await expect(runOverview({ PYTHON: '/other/bin/python' })).resolves.toBe('/other/bin/python');
  });

  it('环境变量均缺失时回退 python3', async () => {
    await expect(runOverview({})).resolves.toBe('python3');
  });
});

describe('GET /api/visual/overview 请求合并', () => {
  function request() {
    return { nextUrl: { searchParams: { get: () => null } } } as any;
  }

  beforeEach(() => {
    jest.resetModules();
    mockExecFile.mockReset();
  });

  it('相同参数的进行中请求只启动一个 Python 子进程', async () => {
    const resolvers: Array<(value: { stdout: string }) => void> = [];
    mockExecFile.mockImplementation(
      () => new Promise((resolve) => {
        resolvers.push(resolve);
      }),
    );
    const { GET } = require('./route') as typeof import('./route');

    const pending = Promise.all([GET(request()), GET(request())]);
    // GET 会先检查磁盘 last-good 缓存（异步），等子进程真正发起后再放行。
    while (resolvers.length === 0) {
      await new Promise((resolve) => setTimeout(resolve, 10));
    }
    resolvers.forEach((resolve) => resolve({ stdout: '{"ok":true,"visuals":[],"recommended":[]}' }));
    await pending;

    expect(mockExecFile).toHaveBeenCalledTimes(1);
  });

  it('失败不缓存，后续请求可以重试', async () => {
    mockExecFile
      .mockRejectedValueOnce(new Error('timeout'))
      .mockResolvedValueOnce({ stdout: '{"ok":true,"visuals":[],"recommended":[]}' });
    const { GET } = require('./route') as typeof import('./route');

    const failed = await GET(request());
    const retried = await GET(request());

    expect(failed.status).toBe(503);
    expect(retried.status).toBe(200);
    expect(mockExecFile).toHaveBeenCalledTimes(2);
  });
});
