import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { TokenPoolBoard } from '../TokenPoolBoard';

const BASE_MEMBER = {
  role: 'member',
  class: 'crypto',
  session: 'continuous_24h',
  proxy: false,
  tokenized: false,
  degraded_reason: '',
  in_pool: true,
  pool_name: 'BTC',
  pool_category: 'crypto',
  pool_enabled: true,
  risk_flag: '',
};

const PAYLOAD = {
  ok: true,
  schema: 'visual_pool.v2',
  as_of: '2026-12-09',
  min_days: 250,
  classes: [],
  pool: [
    {
      ...BASE_MEMBER,
      symbol: 'BTC',
      label: '比特币',
      role: 'leader',
      series_id: 'BTC::close_usd',
      status: 'available',
      sample_n: 1120,
      span: '2023-11-15~2026-12-09',
      source: 'okx',
    },
    {
      ...BASE_MEMBER,
      symbol: 'BNB',
      label: 'BNB',
      series_id: 'BNB::close_usd',
      status: 'missing',
      sample_n: 0,
      span: '',
      source: '',
      degraded_reason: 'not_collected',
    },
  ],
  summary: { class_total: 11, pool_total: 2, pool_available: 1, pool_partial: 0, pool_missing: 1 },
  analysis: {
    schema: 'pool_analysis.v2',
    generated_at: '2026-12-10T00:00:00Z',
    as_of: '2026-12-09',
    method: 'pearson_log_return_average_linkage',
    windows: [60, 120, 250],
    default_window: 120,
    min_samples: 60,
    intra_class: [
      {
        class_id: 'crypto',
        label: '加密',
        leader: 'BTC',
        market_anchor: null,
        session: 'continuous_24h',
        members: ['BTC', 'BNB'],
        eligible: 1,
        rows: {
          BTC: {
            status: 'ok',
            corr: 1,
            beta: 1,
            down_corr: 1,
            best_lag: 0,
            corr_at_best: 1,
            t_arrive: 0,
            vol_annual: 0.42,
            momentum_60d: -0.05,
            corr_market: null,
            beta_market: null,
            cluster: 'C1',
            sample_n: 120,
          },
          BNB: {
            status: 'insufficient',
            corr: null,
            beta: null,
            down_corr: null,
            best_lag: null,
            corr_at_best: null,
            t_arrive: null,
            vol_annual: null,
            momentum_60d: null,
            corr_market: null,
            beta_market: null,
            cluster: null,
            sample_n: 0,
          },
        },
        corr_matrix: {
          '60': { symbols: ['BTC'], matrix: [[1]] },
          '120': { symbols: ['BTC', 'BNB'], matrix: [[1, null], [null, 1]] },
          '250': { symbols: ['BTC'], matrix: [[1]] },
        },
        clusters: [{ id: 'C1', size: 1, members: ['BTC'], centroid: {}, exploratory: true }],
        stability: { method: 'threshold', score: 0.1, k: 1 },
        breadth: { above_ma200: 1, positive_momentum: 0, total: 1 },
      },
    ],
    cross_leader: {
      anchors: ['BTC', 'XAU', 'CL', 'US500', 'JP225', 'TLT'],
      rows: {
        BTC: { status: 'ok', sample_n: 120, cluster: 'C1', label: '比特币', proxy: false },
        XAU: { status: 'ok', sample_n: 120, cluster: 'C1', label: '黄金', proxy: false },
        CL: { status: 'ok', sample_n: 120, cluster: 'C2', label: 'WTI 原油', proxy: true },
        US500: { status: 'ok', sample_n: 120, cluster: 'C2', label: '标普500', proxy: true },
        JP225: { status: 'ok', sample_n: 120, cluster: 'C2', label: '日经225', proxy: true },
        TLT: { status: 'insufficient', sample_n: 40, cluster: null, label: '美债10年收益率', proxy: true },
      },
      corr_matrix: {
        '60': { symbols: ['BTC'], matrix: [[1]] },
        '120': { symbols: ['BTC', 'XAU'], matrix: [[1, 0.48], [0.48, 1]] },
        '250': { symbols: ['BTC'], matrix: [[1]] },
      },
      beta_matrix: { '120': { symbols: ['BTC', 'XAU'], matrix: [[1, 1.1], [0.9, 1]] } },
      down_corr_matrix: { '120': { symbols: ['BTC', 'XAU'], matrix: [[1, 0.7], [0.7, 1]] } },
      lag_matrix: {
        '120': {
          symbols: ['BTC', 'XAU'],
          best_lag: [[0, 1], [-2, 0]],
          corr_at_best: [[1, 0.4], [0.5, 1]],
          t_arrive: [[0, 1], [-1, 0]],
        },
      },
      clusters: [{ id: 'C1', size: 2, members: ['BTC', 'XAU'], centroid: {}, exploratory: false }],
      stability: { method: 'silhouette', score: 0.52, k: 2 },
      extensions: [
        {
          symbol: 'SPY',
          label: '标普500 ETF',
          status: 'ok',
          sample_n: 120,
          corr: { BTC: 0.51, XAU: 0.2, CL: -0.1, US500: 0.9, JP225: 0.4, TLT: 0.1 },
          beta: { BTC: 0.8, XAU: 0.2, CL: -0.1, US500: 1.1, JP225: 0.6, TLT: 0.1 },
        },
      ],
    },
  },
};

describe('TokenPoolBoard（代币池 G2 两层）', () => {
  const originalFetch = global.fetch;

  afterEach(() => {
    global.fetch = originalFetch;
  });

  it('渲染类内结构，缺失不伪造', async () => {
    global.fetch = jest.fn(async () => ({
      ok: true,
      json: async () => PAYLOAD,
    })) as unknown as typeof fetch;

    render(<TokenPoolBoard embedded />);

    await waitFor(() => expect(screen.getByText('类内结构')).toBeInTheDocument());
    expect(screen.getAllByText('BTC').length).toBeGreaterThan(0);
    expect(screen.getAllByText('BNB').length).toBeGreaterThan(0);
    expect(screen.getByText(/vs BTC 相关/)).toBeInTheDocument();
    expect(screen.getByText(/数据截至 2026-12-09/)).toBeInTheDocument();
    expect(screen.getAllByText('C1').length).toBeGreaterThan(0);
    expect(screen.getByText(/类内相关性热力图/)).toBeInTheDocument();
  });

  it('切到跨类龙头显示滞后矩阵与扩展区', async () => {
    global.fetch = jest.fn(async () => ({
      ok: true,
      json: async () => PAYLOAD,
    })) as unknown as typeof fetch;

    render(<TokenPoolBoard embedded />);
    await waitFor(() => expect(screen.getByText('跨类龙头')).toBeInTheDocument());
    fireEvent.click(screen.getByText('跨类龙头'));

    expect(screen.getByText(/领先滞后矩阵/)).toBeInTheDocument();
    expect(screen.getAllByText(/扩展区/).length).toBeGreaterThan(0);
    expect(screen.getByText(/龙头聚类/)).toBeInTheDocument();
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
