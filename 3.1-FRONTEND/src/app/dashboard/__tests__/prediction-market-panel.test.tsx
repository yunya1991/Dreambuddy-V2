import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { PredictionMarketPanel } from '@/components/features/calendar-events/PredictionMarketPanel';
import { fundamentalApi } from '@/lib/v3/api';

jest.mock('@/lib/v3/api', () => ({
  __esModule: true,
  fundamentalApi: {
    getPredictionMarketHotlist: jest.fn(),
    getPredictionMarketDetail: jest.fn(),
    getPredictionMarketHistory: jest.fn(),
  },
}));

const mocked = fundamentalApi as unknown as {
  getPredictionMarketHotlist: jest.Mock;
  getPredictionMarketDetail: jest.Mock;
  getPredictionMarketHistory: jest.Mock;
};

const ITEM = {
  rank: 1,
  market_uid: 'polymarket:1',
  outcome_uid: 'polymarket:1:yes',
  venue: 'polymarket',
  event_title: 'BTC 2026',
  market_question: 'Will BTC close above 100k?',
  outcome_label: 'Yes',
  implied_probability: 0.625,
  price_basis: 'two_sided_mid',
  bid: 0.62,
  ask: 0.63,
  spread: 0.01,
  last: 0.625,
  probability_change_24h: 0.052,
  baseline_at: '2026-11-30T08:00:00Z',
  volume_24h: 12000,
  volume_unit: 'USD',
  notional_usd: 12000,
  open_interest: 8000,
  liquidity: 2000,
  close_time: '2026-12-31T00:00:00Z',
  quote_ts: '2026-12-01T08:00:00Z',
  received_at: '2026-12-01T08:00:01Z',
  quote_age_s: 1,
  snapshot_age_s: 1,
  heat_score: 80,
  score_version: 'pm_heat_v1',
  components: {},
  quality_flags: [],
  missing_fields: [],
  degraded: false,
  source_url: 'https://polymarket.com/event/btc-2026',
};

const ENVELOPE = {
  ok: true,
  data: { items: [ITEM] },
  error_code: null,
  meta: {
    query_id: 'q1',
    as_of: '2026-12-01T08:00:00Z',
    stale: true,
    degraded: true,
    last_success_at: '2026-12-01T07:59:00Z',
    source_status: [{ venue: 'kalshi', status: 'unavailable' }],
    score_version: 'pm_heat_v1',
    schema_version: 'pm_v1',
  },
};

function renderPanel() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><PredictionMarketPanel /></QueryClientProvider>);
}

describe('PredictionMarketPanel', () => {
  beforeEach(() => {
    mocked.getPredictionMarketHotlist.mockReset();
    mocked.getPredictionMarketDetail.mockReset();
    mocked.getPredictionMarketHistory.mockReset();
  });

  it('renders real mid probability, stale status and safe source link', async () => {
    mocked.getPredictionMarketHotlist.mockResolvedValue(ENVELOPE);
    renderPanel();

    await waitFor(() => expect(screen.getByText('Will BTC close above 100k?')).toBeInTheDocument());
    expect(screen.getByText('62.5%')).toBeInTheDocument();
    expect(screen.getByText('+5.2pp')).toBeInTheDocument();
    expect(screen.getByText(/未经校准/)).toBeInTheDocument();
    expect(screen.getByText(/数据可能已过期/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '原市场' })).toHaveAttribute('href', ITEM.source_url);
    expect(screen.queryByRole('button', { name: /购买|下注|下单|连接钱包/ })).not.toBeInTheDocument();
  });

  it('renders an honest empty state', async () => {
    mocked.getPredictionMarketHotlist.mockResolvedValue({
      ...ENVELOPE,
      data: { items: [] },
      meta: { ...ENVELOPE.meta, stale: false, degraded: false, source_status: [] },
    });
    renderPanel();
    await waitFor(() => expect(screen.getByText('当前筛选下无符合质量条件的市场')).toBeInTheDocument());
    expect(screen.queryByText('0.0%')).not.toBeInTheDocument();
  });

  it('does not render a non-official source link', async () => {
    mocked.getPredictionMarketHotlist.mockResolvedValue({
      ...ENVELOPE,
      data: { items: [{ ...ITEM, source_url: 'https://evil.example/phishing' }] },
      meta: { ...ENVELOPE.meta, stale: false, degraded: false },
    });
    renderPanel();
    await waitFor(() => expect(screen.getByText('Will BTC close above 100k?')).toBeInTheDocument());
    expect(screen.queryByRole('link', { name: '原市场' })).not.toBeInTheDocument();
  });

  it('submits venue as a list and both close window bounds', async () => {
    mocked.getPredictionMarketHotlist.mockResolvedValue({
      ...ENVELOPE,
      data: { items: [] },
      meta: { ...ENVELOPE.meta, stale: false, degraded: false, source_status: [] },
    });
    renderPanel();
    await waitFor(() => expect(mocked.getPredictionMarketHotlist).toHaveBeenCalledTimes(1));

    fireEvent.change(screen.getByLabelText('平台'), { target: { value: 'kalshi' } });
    fireEvent.change(screen.getByLabelText('闭市起始'), { target: { value: '2026-12-01T00:00' } });
    fireEvent.change(screen.getByLabelText('闭市截止'), { target: { value: '2026-12-31T00:00' } });
    fireEvent.click(screen.getByRole('button', { name: '应用筛选' }));

    await waitFor(() => expect(mocked.getPredictionMarketHotlist).toHaveBeenCalledWith({
      limit: 20,
      sort: 'heat',
      venues: ['kalshi'],
      close_after: new Date('2026-12-01T00:00').toISOString(),
      close_before: new Date('2026-12-31T00:00').toISOString(),
    }));
  });

  it('loads detail and raw history after selecting a market', async () => {
    mocked.getPredictionMarketHotlist.mockResolvedValue({ ...ENVELOPE, meta: { ...ENVELOPE.meta, stale: false } });
    mocked.getPredictionMarketDetail.mockResolvedValue({
      ok: true,
      data: {
        market_uid: ITEM.market_uid,
        rules_text: 'Settlement rule',
        resolution_source: 'Official source',
        outcomes: [
          { outcome_uid: ITEM.outcome_uid, label: 'Yes', quote: { mid: 0.625, bid: 0.62, ask: 0.63 } },
          { outcome_uid: 'polymarket:1:no', label: 'No', quote: { mid: 0.375, bid: 0.37, ask: 0.38 } },
        ],
      },
      error_code: null,
      meta: {},
    });
    mocked.getPredictionMarketHistory.mockResolvedValue({
      ok: true,
      data: { points: [{ source_ts: '2026-12-01T07:00:00Z', mid: 0.6 }], gaps: [] },
      error_code: null,
      meta: {},
    });
    renderPanel();
    await waitFor(() => screen.getByText('Will BTC close above 100k?'));
    fireEvent.click(screen.getByRole('button', { name: /Will BTC close above 100k/ }));

    await waitFor(() => expect(screen.getByText('Settlement rule')).toBeInTheDocument());
    expect(mocked.getPredictionMarketDetail).toHaveBeenCalledWith(ITEM.market_uid, ENVELOPE.meta.as_of);
    expect(mocked.getPredictionMarketHistory).toHaveBeenCalledWith(
      expect.objectContaining({ outcome_uid: ITEM.outcome_uid, interval: 'raw' }),
    );
    expect(screen.getByText('No')).toBeInTheDocument();
    expect(screen.queryByText(/平均概率/)).not.toBeInTheDocument();
  });

  it('falls back to real hourly candles when raw history has no points', async () => {
    mocked.getPredictionMarketHotlist.mockResolvedValue({ ...ENVELOPE, meta: { ...ENVELOPE.meta, stale: false } });
    mocked.getPredictionMarketDetail.mockResolvedValue({
      ok: true,
      data: {
        market_uid: ITEM.market_uid,
        rules_text: 'Settlement rule',
        outcomes: [{ outcome_uid: ITEM.outcome_uid, label: 'Yes', quote: { mid: 0.625 } }],
      },
      error_code: null,
      meta: {},
    });
    mocked.getPredictionMarketHistory
      .mockResolvedValueOnce({
        ok: true,
        data: { outcome_uid: ITEM.outcome_uid, interval: 'raw', points: [], gaps: [] },
        error_code: null,
        meta: {},
      })
      .mockResolvedValueOnce({
        ok: true,
        data: {
          outcome_uid: ITEM.outcome_uid,
          interval: '1h',
          points: [{ source_ts: '2026-12-01T07:00:00Z', close: 0.605 }],
          gaps: [],
        },
        error_code: null,
        meta: {},
      });
    renderPanel();
    await waitFor(() => screen.getByText('Will BTC close above 100k?'));
    fireEvent.click(screen.getByRole('button', { name: /Will BTC close above 100k/ }));

    await waitFor(() => expect(screen.getByText('60.5%')).toBeInTheDocument());
    expect(mocked.getPredictionMarketHistory).toHaveBeenNthCalledWith(1,
      expect.objectContaining({ outcome_uid: ITEM.outcome_uid, interval: 'raw' }),
    );
    expect(mocked.getPredictionMarketHistory).toHaveBeenNthCalledWith(2,
      expect.objectContaining({ outcome_uid: ITEM.outcome_uid, interval: '1h' }),
    );
    expect(screen.getByText(/1h 概率历史/)).toBeInTheDocument();
  });
});
