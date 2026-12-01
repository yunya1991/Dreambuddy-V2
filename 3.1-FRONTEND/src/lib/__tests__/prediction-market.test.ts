import {
  PredictionMarketRequestError,
  createPredictionMarketQuerier,
  parsePredictionMarketParams,
} from '../prediction-market';

const META = {
  query_id: 'q1',
  as_of: '2026-12-01T08:00:00Z',
  degraded: false,
  stale: false,
  last_success_at: '2026-12-01T07:59:00Z',
  source_status: [{ venue: 'polymarket', status: 'ok' }],
  score_version: 'pm_heat_v1',
  schema_version: 'pm_v1',
};

describe('prediction market server adapter', () => {
  it('parses whitelist filters and typed values', () => {
    const params = new URLSearchParams({
      venues: 'polymarket,kalshi',
      topic: 'crypto',
      limit: '5',
      group_by_market: 'false',
      sort: 'close_time',
      ignored: 'must-not-leak',
    });
    expect(parsePredictionMarketParams('hotlist', params)).toEqual({
      venues: ['kalshi', 'polymarket'],
      topic: 'crypto',
      limit: 5,
      group_by_market: false,
      sort: 'close_time',
      order: 'asc',
    });
  });

  it.each([
    ['hotlist', 'limit=0'],
    ['hotlist', 'order=sideways'],
    ['hotlist', 'as_of=2026-12-01T08:00:00'],
    ['detail', ''],
    ['history', 'outcome_uid=polymarket%3A1%3Ayes'],
  ])('rejects invalid %s params: %s', (operation, raw) => {
    expect(() => parsePredictionMarketParams(operation, new URLSearchParams(raw))).toThrow(
      PredictionMarketRequestError,
    );
  });

  it('passes standard_event through the public search whitelist', async () => {
    const caller = jest.fn().mockResolvedValue({
      ok: true,
      data: { items: [] },
      error_code: null,
      meta: META,
    });
    const query = createPredictionMarketQuerier(caller, () => 0);

    await query('search', new URLSearchParams('standard_event=FOMC&limit=3'));

    expect(caller).toHaveBeenCalledWith(
      'dal_query',
      expect.objectContaining({
        command: 'prediction_market_search',
        standard_event: 'FOMC',
        limit: 3,
      }),
      10000,
    );
  });

  it('calls dal_query with top-level command and preserves the full envelope', async () => {
    const caller = jest.fn().mockResolvedValue({
      ok: true,
      data: { items: [{ market_uid: 'polymarket:1' }] },
      error_code: null,
      meta: META,
    });
    const query = createPredictionMarketQuerier(caller, () => 0);
    const result = await query('hotlist', new URLSearchParams('topic=crypto'));

    expect(caller).toHaveBeenCalledWith(
      'dal_query',
      expect.objectContaining({ command: 'prediction_market_hotlist', topic: 'crypto' }),
      10000,
    );
    expect(caller.mock.calls[0][1].node_output).toBeUndefined();
    expect(result).toEqual({
      ok: true,
      data: { items: [{ market_uid: 'polymarket:1' }] },
      error_code: null,
      meta: META,
    });
  });

  it('uses an isolated 60s cache keyed by normalized params', async () => {
    let now = 0;
    const caller = jest.fn().mockResolvedValue({ ok: true, data: { items: [] }, error_code: null, meta: META });
    const query = createPredictionMarketQuerier(caller, () => now);
    await query('hotlist', new URLSearchParams('topic=crypto&limit=5'));
    await query('hotlist', new URLSearchParams('limit=5&topic=crypto'));
    expect(caller).toHaveBeenCalledTimes(1);
    await query('hotlist', new URLSearchParams('topic=crypto&limit=6'));
    expect(caller).toHaveBeenCalledTimes(2);
    now = 60_001;
    await query('hotlist', new URLSearchParams('topic=crypto&limit=5'));
    expect(caller).toHaveBeenCalledTimes(3);
  });

  it('returns stale last success on failure without changing its as_of', async () => {
    let now = 0;
    const caller = jest
      .fn()
      .mockResolvedValueOnce({ ok: true, data: { items: [{ rank: 1 }] }, error_code: null, meta: META })
      .mockResolvedValueOnce({ ok: false, data: null, error_code: 'source_unavailable', meta: { degraded: true } });
    const query = createPredictionMarketQuerier(caller, () => now);
    await query('hotlist', new URLSearchParams('topic=crypto'));
    now = 60_001;
    const stale = await query('hotlist', new URLSearchParams('topic=crypto'));

    expect(stale.ok).toBe(true);
    expect(stale.data).toEqual({ items: [{ rank: 1 }] });
    expect(stale.meta).toMatchObject({
      as_of: META.as_of,
      last_success_at: META.last_success_at,
      stale: true,
      degraded: true,
    });
  });

  it('does not fabricate an empty hotlist when no cache exists', async () => {
    const caller = jest.fn().mockResolvedValue({
      ok: false,
      data: null,
      error_code: 'source_unavailable',
      meta: { degraded: true },
    });
    const query = createPredictionMarketQuerier(caller, () => 0);
    const result = await query('hotlist', new URLSearchParams());
    expect(result.ok).toBe(false);
    expect(result.data).toBeNull();
    expect(result.error_code).toBe('source_unavailable');
  });
});
