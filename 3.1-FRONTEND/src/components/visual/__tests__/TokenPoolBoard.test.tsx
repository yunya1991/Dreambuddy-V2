import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import { TokenPoolBoard } from '../TokenPoolBoard';

const PAYLOAD = {
  ok: true,
  as_of: '2026-12-07',
  min_days: 250,
  classes: [
    {
      id: 'crypto',
      label: '加密',
      leader: 'BTC',
      g1_anchor: true,
      session: 'continuous_24h',
      members: [],
    },
  ],
  pool: [
    {
      symbol: 'BTC',
      label: '比特币',
      role: 'leader',
      class: 'crypto',
      session: 'continuous_24h',
      series_id: 'BTC::close_usd',
      status: 'available',
      sample_n: 1094,
      span: '2023-11-15~2026-12-07',
      source: 'okx',
      proxy: false,
      tokenized: false,
      degraded_reason: '',
      in_pool: true,
      pool_name: '比特币',
      pool_category: 'crypto',
      pool_enabled: true,
      risk_flag: '',
    },
    {
      symbol: 'BNB',
      label: 'BNB',
      role: 'member',
      class: 'crypto',
      session: 'continuous_24h',
      series_id: 'BNB::close_usd',
      status: 'missing',
      sample_n: 0,
      span: '',
      source: '',
      proxy: false,
      tokenized: false,
      degraded_reason: 'not_collected',
      in_pool: true,
      pool_name: 'BNB',
      pool_category: 'crypto',
      pool_enabled: true,
      risk_flag: '',
    },
  ],
  summary: { class_total: 1, pool_total: 2, pool_available: 1, pool_partial: 0, pool_missing: 1 },
  analysis: {
    schema: 'pool_analysis.v1',
    generated_at: '2026-12-10T00:00:00Z',
    anchor: 'BTC',
    method: 'pearson_log_return',
    window: { days: 120, min_samples: 60, start: '2026-07-16', end: '2026-12-07' },
    k: 1,
    eligible: 1,
    rows: {
      BTC: {
        status: 'ok',
        corr_btc: 1,
        beta_btc: 1,
        down_corr_btc: 1,
        corr_leader: null,
        beta_leader: null,
        down_corr_leader: null,
        leader: 'BTC',
        vol_annual: 0.42,
        momentum_60d: -0.05,
        cluster: 'C1',
        sample_n: 120,
      },
      BNB: {
        status: 'insufficient',
        corr_btc: null,
        beta_btc: null,
        down_corr_btc: null,
        corr_leader: null,
        beta_leader: null,
        down_corr_leader: null,
        leader: 'BTC',
        vol_annual: null,
        momentum_60d: null,
        cluster: null,
        sample_n: 0,
      },
    },
    clusters: [{ id: 'C1', size: 1, members: ['BTC'], centroid: { corr_btc: 1 } }],
    corr_matrix: { symbols: ['BTC', 'BNB'], matrix: [[1, null], [null, 1]] },
  },
};

describe('TokenPoolBoard（代币池 G2）', () => {
  const originalFetch = global.fetch;

  afterEach(() => {
    global.fetch = originalFetch;
  });

  it('渲染池内标的与数据状态，缺失不伪造', async () => {
    global.fetch = jest.fn(async () => ({
      ok: true,
      json: async () => PAYLOAD,
    })) as unknown as typeof fetch;

    render(<TokenPoolBoard embedded />);

    await waitFor(() => expect(screen.getAllByText('BTC').length).toBeGreaterThan(0));
    expect(screen.getAllByText('BNB').length).toBeGreaterThan(0);
    expect(screen.getAllByText('可用').length).toBeGreaterThan(0);
    expect(screen.getAllByText('缺失').length).toBeGreaterThan(0);
    expect(screen.getByText(/数据截至 2026-12-07/)).toBeInTheDocument();
    expect(screen.getByText('相关性(BTC)')).toBeInTheDocument();
    expect(screen.getByText('聚类概览')).toBeInTheDocument();
    expect(screen.getAllByText('C1').length).toBeGreaterThan(0);
    expect(screen.getByText(/相关性矩阵/)).toBeInTheDocument();
  });

  it('接口失败时显式降级', async () => {
    global.fetch = jest.fn(async () => ({
      ok: false,
      json: async () => ({ ok: false, error: 'pool down' }),
    })) as unknown as typeof fetch;

    render(<TokenPoolBoard embedded />);

    await waitFor(() => expect(screen.getByText(/代币池快照不可用/)).toBeInTheDocument());
    expect(screen.getByText(/pool down/)).toBeInTheDocument();
  });
});
