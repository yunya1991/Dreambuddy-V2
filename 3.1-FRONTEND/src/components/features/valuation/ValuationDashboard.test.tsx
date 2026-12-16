import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ValuationDashboard } from './ValuationDashboard';

const replace = jest.fn();
let search = '';

jest.mock('next/navigation', () => ({
  useRouter: () => ({ replace }),
  useSearchParams: () => new URLSearchParams(search),
}));

const allowed = {
  symbol: 'BTC', asset_class: 'crypto', peer_group: 'crypto.l1_btc', leader: 'BTC',
  status: 'allowed', primary_blocker: null, blockers: [], data_quality: 'partial',
  as_of: '2026-12-14', weighted_percentile: 20, undervalued_score: 0.6,
  interval: [0.2, 0.8], interval_basis: 'block_bootstrap',
  vertical_required: true, has_vertical: false,
  coverage: { covered_methods: 2, applicable_methods: 3, ratio: 0.6667, methods: { nvt: true, vertical: false } },
};
const blocked = {
  ...allowed, symbol: 'ETH', status: 'not_allowed', primary_blocker: 'real_weight_below_50pct',
  blockers: ['real_weight_below_50pct', 'insufficient_peers'], weighted_percentile: null,
  undervalued_score: null, interval: null,
};
const spy = {
  ...allowed, symbol: 'SPY', asset_class: 'us_etf', peer_group: 'etf.broad', leader: 'SPY',
  status: 'method_not_configured', primary_blocker: 'asset_adapter_unavailable',
  blockers: ['asset_adapter_unavailable'], data_quality: null, weighted_percentile: null,
  undervalued_score: null, interval: null, vertical_required: false, has_vertical: false,
};

const overview = {
  schema: 'valuation_v2.dashboard_overview.v1',
  source: { snapshot_date: '2026-12-14', generated_at: '2026-12-13T16:55:42Z', coverage_generated_at: '2026-12-14T13:11:56Z' },
  summary: {
    registered_asset_count: 3, allowed_count: 1, visible_item_count: 3,
    hypothesis_status: 'protocol_not_approved', pending_history_count: 2,
    coverage: { covered_methods: 2, applicable_methods: 5, ratio: 0.4 },
  },
  items: [blocked, spy, allowed],
};

const detail = {
  ...allowed,
  composite: {
    weighted_percentile: 20, undervalued_score: 0.6, interval: [0.2, 0.8],
    real_weight_ratio: 0.4, post_cap_real_weight_ratio: 0.6, imputed_weight_ratio: 0.4,
    evidence_confidence: 0.8, quality_score: 0.8, quality_gate: 1,
    blockers: [], degraded: ['short_history'],
  },
  methods: [{
    method: 'nvt', available: true, raw: 12.3, vertical: 21, horizontal: 19,
    residual: 18, percentile: 20, effective_weight: 0.6, provenance: 'real',
    data_at: '2026-12-14', sample_n: 180, degraded: ['small_peer_group'],
  }],
  macro: { enabled: false, regime: 'unknown', macro_support: 0, degraded: ['macro_disabled', 'beta_unavailable'] },
  peer_center: { status: 'insufficient_peers' },
  degraded: ['short_history'],
};

const coverage = {
  generated_at: '2026-12-14T13:11:56Z', min_members: 1, g1_close_ratio: 0.6,
  groups: [{
    peer_group: 'crypto.l1_btc', asset_class: 'crypto', leader: 'BTC', member_count: 2,
    min_members_ok: true, closure_ratio: 0.5, vertical_ratio: 0, closed: false, status: 'partial',
    members: { BTC: { methods: { nvt: true, vertical: false }, capabilities: { nvt: true, price: true }, real_method_count: 1, has_vertical: false, vertical_required: true } },
  }],
  pending: [{ peer_group: 'crypto.defi', symbols: ['CRV'], reason: 'pending' }],
};

const methods = {
  registry_updated_at: '2026-12-14', min_members: 1,
  peer_groups: [{ peer_group: 'crypto.l1_btc', configured_weights: { nvt: 0.6, mcap_tvl: 0.4 } }],
  real_weight_min_ratio: 0.5, imputed_weight_max_ratio: 0.3,
  quality: { weak_gate: 0.7 }, vertical_min_history: 12,
  macro: { min_monthly_observations: 60, min_quarterly_observations: 20 },
  bootstrap: { min_history: 12, full_history: 180, iterations: 1000, block_size: 4, confidence: 0.8 },
  undervalued_score_formula: 'formula', notice: '配置不等于验证',
};

const hypotheses = {
  status: 'protocol_not_approved', generated_at: null, protocol_approved: false,
  data_audit: { snapshots: { coin_days: 190, v2_allowed_coin_days: 0 } },
  report: {
    hypotheses: {
      H1: { hypothesis: 'H1', status: 'protocol_not_approved', min_n: 30, missing: ['paired_exits'] },
      H2: { hypothesis: 'H2', status: 'protocol_not_approved', min_n: 30, missing: ['v2_events'] },
    },
  },
  h9: { status: 'audit_not_generated', generated_at: null, min_observations: 30, target_range: [0.75, 0.85] },
};

function json(data: unknown, ok = true, status = 200) {
  return {
    ok,
    status,
    statusText: ok ? 'OK' : 'SERVICE UNAVAILABLE',
    headers: { get: () => null },
    json: async () => ok ? { success: true, data } : { success: false, error: { code: 'test_error', message: 'safe error' } },
  };
}

function renderDashboard() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ValuationDashboard />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  search = '';
  replace.mockReset();
  global.fetch = jest.fn(async (input) => {
    const url = String(input);
    if (url.includes('/overview')) return json(overview) as never;
    if (url.includes('/detail?')) {
      const symbol = new URL(url, 'http://localhost').searchParams.get('symbol');
      const item = symbol === 'SPY' ? spy : symbol === 'ETH' ? blocked : allowed;
      return json({ ...detail, ...item, symbol: item.symbol }) as never;
    }
    if (url.includes('/coverage')) return json(coverage) as never;
    if (url.includes('/hypotheses')) return json(hypotheses) as never;
    if (url.includes('/methods')) return json(methods) as never;
    throw new Error(`unexpected URL ${url}`);
  });
});

describe('ValuationDashboard', () => {
  it('renders KPIs and only shows official values for allowed assets', async () => {
    renderDashboard();
    expect(await screen.findByRole('button', { name: /查看 BTC 详情/ })).toBeInTheDocument();
    const btcRow = screen.getByTestId('valuation-row-BTC');
    expect(within(btcRow).getByText('0.60')).toBeInTheDocument();
    expect(within(btcRow).getByText('20.0')).toBeInTheDocument();
    const ethRow = screen.getByTestId('valuation-row-ETH');
    expect(within(ethRow).getAllByText('—').length).toBeGreaterThan(0);
    expect(within(ethRow).getByText('真实权重不足')).toBeInTheDocument();
    expect(screen.getByText('1 / 3')).toBeInTheDocument();
    expect(screen.getByText('40.0%')).toBeInTheDocument();
    expect(screen.getByText('2')).toBeInTheDocument();
    expect(screen.getByText('协议未批准')).toBeInTheDocument();
  });

  it('filters locally and selects the first visible asset without stale detail', async () => {
    renderDashboard();
    await screen.findByRole('button', { name: /查看 BTC 详情/ });
    const searchBox = screen.getByLabelText('搜索资产');
    fireEvent.change(searchBox, { target: { value: 'SPY' } });
    await waitFor(() => expect(screen.getByTestId('valuation-row-SPY')).toBeInTheDocument());
    expect(screen.queryByTestId('valuation-row-BTC')).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId('asset-detail').textContent).toContain('SPY'));
    expect(replace).toHaveBeenCalled();
  });

  it('renders method evidence, macro degradation and BTC legacy link in detail', async () => {
    search = 'symbol=BTC';
    renderDashboard();
    const detailPanel = await screen.findByTestId('asset-detail');
    await waitFor(() => expect(within(detailPanel).getByText('nvt')).toBeInTheDocument());
    expect(within(detailPanel).getByText('真实权重（封顶前）').parentElement).toHaveTextContent('40%');
    expect(within(detailPanel).getByText('真实权重（封顶后）').parentElement).toHaveTextContent('60%');
    expect(within(detailPanel).getByText('宏观支持未启用')).toBeInTheDocument();
    expect(within(detailPanel).getByText('宏观 β 不可用')).toBeInTheDocument();
    expect(within(detailPanel).getByText('small_peer_group')).toBeInTheDocument();
    expect(within(detailPanel).getByText('短历史（低于完整历史，低置信）')).toBeInTheDocument();
    expect(within(detailPanel).getByRole('link', { name: '查看旧版链上指标' })).toHaveAttribute(
      'href', '/dashboard/fundamental?tab=onchain',
    );
  });

  it('shows a formal status label when a not-emitted asset has no blocker code', async () => {
    search = 'symbol=BTC';
    const originalFetch = global.fetch;
    global.fetch = jest.fn(async (input) => {
      const url = String(input);
      if (url.includes('/detail?')) {
        return json({
          ...detail,
          status: 'not_emitted',
          primary_blocker: null,
          blockers: [],
          weighted_percentile: null,
          undervalued_score: null,
        }) as never;
      }
      return originalFetch(input);
    }) as typeof fetch;
    renderDashboard();
    const detailPanel = await screen.findByTestId('asset-detail');
    await waitFor(() => expect(within(detailPanel).getByText('待生成')).toBeInTheDocument());
  });

  it('shows on-demand values as trial calculations without formal admission', async () => {
    search = 'symbol=BTC';
    const originalFetch = global.fetch;
    global.fetch = jest.fn(async (input) => {
      const url = String(input);
      if (url.includes('/detail?')) {
        return json({
          ...detail,
          status: 'computed_on_demand',
          primary_blocker: null,
          blockers: [],
          weighted_percentile: 64.2,
          undervalued_score: -0.3,
          composite: {
            ...detail.composite,
            composite_allowed: true,
            weighted_percentile: 64.2,
            undervalued_score: -0.3,
          },
          source: { mode: 'on_demand', snapshot_date: null },
          snapshot: { computed_on_demand: true },
        }) as never;
      }
      return originalFetch(input);
    }) as typeof fetch;
    renderDashboard();
    const detailPanel = await screen.findByTestId('asset-detail');
    await waitFor(() => expect(within(detailPanel).getByText('按需试算')).toBeInTheDocument());
    expect(within(detailPanel).getByText('64.2')).toBeInTheDocument();
    expect(within(detailPanel).getByText('-0.30')).toBeInTheDocument();
    expect(within(detailPanel).getByText(/不计入快照 allowed 榜单/)).toBeInTheDocument();
  });

  it('does not show a formal score when on-demand composition is blocked', async () => {
    search = 'symbol=BTC';
    const originalFetch = global.fetch;
    global.fetch = jest.fn(async (input) => {
      const url = String(input);
      if (url.includes('/detail?')) {
        return json({
          ...detail,
          status: 'computed_on_demand',
          primary_blocker: 'no_real_method',
          blockers: ['no_real_method'],
          weighted_percentile: null,
          undervalued_score: null,
          composite: {
            ...detail.composite,
            composite_allowed: false,
            weighted_percentile: null,
            undervalued_score: null,
            blockers: ['no_real_method'],
          },
        }) as never;
      }
      return originalFetch(input);
    }) as typeof fetch;
    renderDashboard();
    const detailPanel = await screen.findByTestId('asset-detail');
    await waitFor(() => expect(within(detailPanel).getByText(/试算合成未准入/)).toBeInTheDocument());
    const percentileLabel = within(detailPanel).getByText('加权估值分位').parentElement;
    expect(percentileLabel).toHaveTextContent('—');
    expect(within(detailPanel).getByText('无真实可用方法')).toBeInTheDocument();
  });

  it('renders coverage groups and pending registration separately', async () => {
    search = 'tab=coverage';
    renderDashboard();
    expect(await screen.findByRole('button', { name: /展开可比组 crypto.l1_btc/ })).toBeInTheDocument();
    expect(screen.getByText('部分覆盖')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /展开可比组 crypto.l1_btc/ }));
    const memberButton = await screen.findByRole('button', { name: /展开成员 BTC/ });
    expect(memberButton).toBeInTheDocument();
    expect(screen.getByText('真实方法数：1')).toBeInTheDocument();
    fireEvent.click(memberButton);
    expect(screen.getByText('待登记资产')).toBeInTheDocument();
    expect(screen.getByText('CRV')).toBeInTheDocument();
    expect(screen.queryByTestId('valuation-row-CRV')).not.toBeInTheDocument();
  });

  it('renders hypotheses as protocol-blocked, not invalid strategy', async () => {
    search = 'tab=hypotheses';
    renderDashboard();
    expect(await screen.findAllByText('协议未批准')).toHaveLength(3);
    expect(screen.getByText('190')).toBeInTheDocument();
    expect(screen.getByText(/区间覆盖率审计未生成；/)).toBeInTheDocument();
    expect(screen.queryByText('策略无效')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '运行回测' })).not.toBeInTheDocument();
  });

  it('renders backend-driven method weights and thresholds', async () => {
    search = 'tab=methods';
    renderDashboard();
    expect(await screen.findByText('Peer group 配置权重')).toBeInTheDocument();
    expect(screen.getByText('crypto.l1_btc')).toBeInTheDocument();
    expect(screen.getByText(/^nvt: 60%$/)).toBeInTheDocument();
    expect(screen.getByText(/至少 12 周/)).toBeInTheDocument();
    expect(screen.getByText(/180 周为完整历史/)).toBeInTheDocument();
    expect(screen.getByText(/1000 次 \/ block 4 周 \/ 80%/)).toBeInTheDocument();
    expect(screen.getByText('配置不等于验证')).toBeInTheDocument();
  });

  it('shows a retryable error instead of empty data when overview fails', async () => {
    global.fetch = jest.fn(async () => json({}, false, 503) as never);
    renderDashboard();
    expect(await screen.findByText('估值数据暂时不可用')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '重试' })).toBeInTheDocument();
    expect(screen.queryByTestId('valuation-row-BTC')).not.toBeInTheDocument();
  });
});
