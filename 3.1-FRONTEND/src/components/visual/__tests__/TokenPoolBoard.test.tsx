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

    await waitFor(() => expect(screen.getByText('BTC')).toBeInTheDocument());
    expect(screen.getAllByText('BNB').length).toBeGreaterThan(0);
    expect(screen.getAllByText('可用').length).toBeGreaterThan(0);
    expect(screen.getAllByText('缺失').length).toBeGreaterThan(0);
    expect(screen.getByText(/数据截至 2026-12-07/)).toBeInTheDocument();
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
