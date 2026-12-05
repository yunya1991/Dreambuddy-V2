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

function request(limit = '5') {
  return {
    nextUrl: { searchParams: { get: (key: string) => (key === 'limit' ? limit : null) } },
  } as any;
}

describe('GET /api/visual/research 请求合并', () => {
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
    resolvers.forEach((resolve) => resolve({ stdout: '{"ok":true}' }));
    const responses = await pending;

    expect(mockExecFile).toHaveBeenCalledTimes(1);
    expect(responses.map((response) => response.status)).toEqual([200, 200]);
  });

  it('失败不缓存，后续请求可以重试', async () => {
    mockExecFile
      .mockRejectedValueOnce(new Error('timeout'))
      .mockResolvedValueOnce({ stdout: '{"ok":true}' });
    const { GET } = require('./route') as typeof import('./route');

    const failed = await GET(request());
    const retried = await GET(request());

    expect(failed.status).toBe(503);
    expect(retried.status).toBe(200);
    expect(mockExecFile).toHaveBeenCalledTimes(2);
  });
});
