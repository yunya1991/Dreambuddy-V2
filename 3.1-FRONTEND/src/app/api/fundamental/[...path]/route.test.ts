const mockQuery = jest.fn();

jest.mock('next/server', () => ({
  NextResponse: {
    json: (body: unknown, init?: { status?: number }) => ({
      status: init?.status ?? 200,
      body,
    }),
  },
}));

jest.mock('@/lib/prediction-market', () => {
  const actual = jest.requireActual('@/lib/prediction-market');
  return { ...actual, queryPredictionMarket: mockQuery };
});

import { GET } from './route';

type MockResponse = { status: number; body: Record<string, unknown> };

function request(path: string[], query = '') {
  return {
    nextUrl: new URL(`http://localhost/api/fundamental/${path.join('/')}${query ? `?${query}` : ''}`),
  } as never;
}

function params(path: string[]) {
  return { params: Promise.resolve({ path }) };
}

describe('/api/fundamental/prediction-market', () => {
  beforeEach(() => mockQuery.mockReset());

  it('passes the complete URLSearchParams and preserves the complete envelope', async () => {
    const envelope = {
      ok: true,
      data: { items: [{ rank: 1 }] },
      error_code: null,
      meta: { as_of: '2026-12-01T08:00:00Z', stale: false, source_status: [] },
    };
    mockQuery.mockResolvedValue(envelope);
    const res = (await GET(
      request(['prediction-market', 'hotlist'], 'topic=crypto&limit=5'),
      params(['prediction-market', 'hotlist']),
    )) as unknown as MockResponse;

    expect(res.status).toBe(200);
    expect(res.body).toEqual(envelope);
    expect(mockQuery).toHaveBeenCalledWith('hotlist', expect.any(URLSearchParams));
    expect(mockQuery.mock.calls[0][1].get('topic')).toBe('crypto');
    expect(mockQuery.mock.calls[0][1].get('limit')).toBe('5');
  });

  it('maps not_found and upstream failures without replacing the payload', async () => {
    mockQuery.mockResolvedValue({
      ok: false,
      data: null,
      error_code: 'not_found',
      meta: { as_of: '2026-12-01T08:00:00Z' },
    });
    const missing = (await GET(
      request(['prediction-market', 'detail'], 'market_uid=missing'),
      params(['prediction-market', 'detail']),
    )) as unknown as MockResponse;
    expect(missing.status).toBe(404);
    expect(missing.body.error_code).toBe('not_found');

    mockQuery.mockResolvedValue({
      ok: false,
      data: null,
      error_code: 'source_unavailable',
      meta: { degraded: true },
    });
    const unavailable = (await GET(
      request(['prediction-market', 'hotlist']),
      params(['prediction-market', 'hotlist']),
    )) as unknown as MockResponse;
    expect(unavailable.status).toBe(503);
  });

  it('does not route prediction-market/detail into module snapshot handling', async () => {
    mockQuery.mockResolvedValue({ ok: true, data: { market_uid: 'polymarket:1' }, error_code: null, meta: {} });
    await GET(
      request(['prediction-market', 'detail'], 'market_uid=polymarket%3A1'),
      params(['prediction-market', 'detail']),
    );
    expect(mockQuery).toHaveBeenCalledWith('detail', expect.any(URLSearchParams));
  });
});
