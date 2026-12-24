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

function request(body: Record<string, unknown>) {
  return { json: async () => body } as any;
}

describe('POST /api/visual/chat 参数与降级', () => {
  beforeEach(() => {
    jest.resetModules();
    mockExecFile.mockReset();
  });

  it('空问题直接 400，不启动子进程', async () => {
    const { POST } = require('./route') as typeof import('./route');
    const response = await POST(request({ question: '   ' }));
    expect(response.status).toBe(400);
    expect((response.body as { error?: string }).error).toBe('question_required');
    expect(mockExecFile).not.toHaveBeenCalled();
  });

  it('透传问题并解析最后一行 JSON', async () => {
    mockExecFile.mockResolvedValue({
      stdout: 'INFO noise\n{"ok":true,"mode":"event","answer":"结论","answer_source":"evidence_digest"}\n',
    });
    const { POST } = require('./route') as typeof import('./route');
    const response = await POST(request({ question: 'CPI 对 BTC 有什么影响', event_id: 'evt1' }));

    expect(response.status).toBe(200);
    expect((response.body as { answer?: string }).answer).toBe('结论');
    const [bin, args, options] = mockExecFile.mock.calls[0];
    expect(bin).toBe('python3');
    expect(args).toEqual(
      expect.arrayContaining(['-m', 'scripts.ask', '--question=CPI 对 BTC 有什么影响', '--event-id=evt1']),
    );
    expect(String(options.cwd)).toContain('29-事件驱动策略系统');
    expect(options.timeout).toBe(60000);
  });

  it('子进程失败返回 503 且标记 degraded', async () => {
    mockExecFile.mockRejectedValue(new Error('timed out'));
    const { POST } = require('./route') as typeof import('./route');
    const response = await POST(request({ question: 'CPI' }));

    expect(response.status).toBe(503);
    const body = response.body as { ok?: boolean; degraded?: boolean; error?: string };
    expect(body.ok).toBe(false);
    expect(body.degraded).toBe(true);
    expect(body.error).toBe('ask_timeout');
  });

  it('非法 JSON 请求体返回 400', async () => {
    const { POST } = require('./route') as typeof import('./route');
    const response = await POST({ json: async () => Promise.reject(new Error('bad')) } as any);
    expect(response.status).toBe(400);
  });
});
