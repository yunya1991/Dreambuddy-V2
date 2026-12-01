import { fundamentalApi } from '@/lib/v3/api';

describe('fundamentalApi prediction market', () => {
  const originalFetch = global.fetch;

  afterEach(() => {
    global.fetch = originalFetch;
    jest.restoreAllMocks();
  });

  it('preserves prediction meta and serializes filters in the API layer', async () => {
    jest.spyOn(console, 'warn').mockImplementation(() => {});
    global.fetch = jest.fn(async () => ({
      ok: true,
      status: 200,
      statusText: 'OK',
      headers: { get: () => null },
      json: async () => ({
        ok: true,
        data: { items: [{ market_uid: 'polymarket:1' }] },
        error_code: null,
        meta: {
          as_of: '2026-12-01T08:00:00Z',
          stale: true,
          last_success_at: '2026-12-01T07:59:00Z',
          source_status: [{ venue: 'kalshi', status: 'unavailable' }],
        },
      }),
    })) as unknown as typeof fetch;

    const result = await fundamentalApi.getPredictionMarketHotlist({
      venues: ['polymarket'],
      topic: 'crypto',
      limit: 5,
      group_by_market: false,
    });

    expect(result.ok).toBe(true);
    expect(result.data?.items).toEqual([{ market_uid: 'polymarket:1' }]);
    expect(result.meta.stale).toBe(true);
    expect(result.meta.last_success_at).toBe('2026-12-01T07:59:00Z');
    const url = String((global.fetch as jest.Mock).mock.calls[0][0]);
    expect(url).toContain('/api/fundamental/prediction-market/hotlist?');
    expect(url).toContain('venues=polymarket');
    expect(url).toContain('topic=crypto');
    expect(url).toContain('limit=5');
    expect(url).toContain('group_by_market=false');
  });
});
