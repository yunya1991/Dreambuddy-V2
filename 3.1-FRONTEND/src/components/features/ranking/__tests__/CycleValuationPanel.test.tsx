/**
 * CycleValuationPanel 契约测试（T6.3 / T6.5 / T6.6 / T6.7 / A20 / A23）
 *
 * 红线：
 * - 四块顺序固定 P1→P4，P2/P3/P4 最多 5 行
 * - 四块独立空态：任一上游缺失只影响自己，并显示原因码
 * - P2 常驻「参考配额，仅影响新开仓，不收缩已持仓」；P4 标注「只展示」
 * - 前端零重算：不做排序，输入顺序即渲染顺序
 */

import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ALLOC_NOTE, TECH_NOTE, CycleValuationPanel } from '../CycleValuationPanel';
import { fetchCycleForecastPhases, fetchCycleValuation } from '@/lib/v3/api/cycle-valuation';

jest.mock('@/lib/v3/api/cycle-valuation', () => ({
  fetchCycleValuation: jest.fn(),
  fetchCycleForecastPhases: jest.fn(),
}));

const viewMock = fetchCycleValuation as unknown as jest.Mock;
const phasesMock = fetchCycleForecastPhases as unknown as jest.Mock;

function wrap() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <CycleValuationPanel />
    </QueryClientProvider>,
  );
}

const PHASES = [
  { cycle: 'kondratieff', phase: 'depression', phase_from: '2019', phase_to: '2030', disputed: true },
  { cycle: 'kuznets', phase: 'contraction', phase_from: null, phase_to: null, disputed: null },
  { cycle: 'juglar', phase: 'contraction', phase_from: null, phase_to: null, disputed: null },
  { cycle: 'kitchin', phase: 'active_restock', phase_from: null, phase_to: null, disputed: null },
];

function view(overrides: Record<string, unknown> = {}) {
  return {
    success: true,
    schema: 'cycle_valuation_view.v1',
    generated_at: '2026-12-21T02:11:00+08:00',
    degraded: false,
    degraded_reasons: [],
    allocation: {
      status: 'ok',
      reason: null,
      as_of_quarter: '2026-Q4',
      generated_at: '2026-12-20T10:43:56+00:00',
      saa_version: 'saa.v2',
      prior_level: 'P1',
      band: { status: 'inside_band', hit: [] },
      classes: [
        { asset: 'COMM', rel_delta: 0.404, target_pct: 5.6162, saa_pct: 4.0 },
        { asset: 'GOLD', rel_delta: 0.143, target_pct: 4.572, saa_pct: 4.0 },
        { asset: 'CASH', rel_delta: 0.076, target_pct: 25.19, saa_pct: 23.4 },
      ],
      total_classes: 8,
    },
    valuation: {
      status: 'ok',
      reason: null,
      as_of: '2026-12-20',
      coins: [
        { symbol: 'ZEC', tier: 'L1', v: 0.81, percentile: 9.475, reason: null },
        { symbol: 'BTC', tier: 'L1', v: -0.75, percentile: 87.5, reason: null },
      ],
      total_ranked: 2,
    },
    technical: {
      status: 'ok',
      reason: null,
      as_of: '2026-12-21T02:00:00+08:00',
      coins: [
        { symbol: 'BTC', tech_conf: 75, tech_tier: 'Tier3', tech_main: 'macd_bull' },
      ],
      total_ranked: 1,
    },
    ...overrides,
  };
}

beforeEach(() => {
  viewMock.mockReset();
  phasesMock.mockReset();
});

describe('CycleValuationPanel', () => {
  it('四块顺序固定 P1→P4，且常驻文案齐全', async () => {
    viewMock.mockResolvedValue(view());
    phasesMock.mockResolvedValue(PHASES);
    const { container } = wrap();

    await screen.findByTestId('cv-block-p1');
    await waitFor(() => expect(screen.getByText('COMM')).toBeInTheDocument());

    const order = Array.from(container.querySelectorAll('[data-testid^="cv-block-"]')).map(el =>
      el.getAttribute('data-testid'),
    );
    expect(order).toEqual(['cv-block-p1', 'cv-block-p2', 'cv-block-p3', 'cv-block-p4']);

    expect(screen.getByText(ALLOC_NOTE)).toBeInTheDocument();
    expect(screen.getByText(TECH_NOTE)).toBeInTheDocument();
    expect(screen.getByText('库兹涅茨')).toBeInTheDocument();
    expect(screen.getByText('萧条')).toBeInTheDocument();
  });

  it('P2/P3/P4 最多 5 行（后端多给也不多渲染）', async () => {
    const many = (prefix: string, n: number) =>
      Array.from({ length: n }, (_, i) => `${prefix}${i}`);
    viewMock.mockResolvedValue(
      view({
        allocation: {
          ...view().allocation,
          classes: many('A', 7).map((asset, i) => ({
            asset,
            rel_delta: 1 - i * 0.01,
            target_pct: 1,
            saa_pct: 1,
          })),
        },
        valuation: {
          ...view().valuation,
          coins: many('C', 7).map((symbol, i) => ({
            symbol,
            tier: 'L1',
            v: 1 - i * 0.01,
            percentile: 10,
            reason: null,
          })),
        },
        technical: {
          ...view().technical,
          coins: many('T', 7).map((symbol, i) => ({
            symbol,
            tech_conf: 90 - i,
            tech_tier: 'Tier1',
            tech_main: 'x',
          })),
        },
      }),
    );
    phasesMock.mockResolvedValue(PHASES);
    wrap();

    await waitFor(() => expect(screen.getByText('A0')).toBeInTheDocument());
    expect(screen.queryByText('A5')).not.toBeInTheDocument();
    expect(screen.queryByText('C5')).not.toBeInTheDocument();
    expect(screen.queryByText('T5')).not.toBeInTheDocument();
    expect(screen.getAllByTestId('cv-row')).toHaveLength(15); // 3 块 × 5 行
  });

  it('零重算：渲染顺序 = 后端顺序', async () => {
    viewMock.mockResolvedValue(
      view({
        allocation: {
          ...view().allocation,
          classes: [
            { asset: 'ZZZ', rel_delta: -0.5, target_pct: 1, saa_pct: 1 },
            { asset: 'AAA', rel_delta: 0.5, target_pct: 1, saa_pct: 1 },
          ],
        },
      }),
    );
    phasesMock.mockResolvedValue(PHASES);
    wrap();

    await waitFor(() => expect(screen.getByText('ZZZ')).toBeInTheDocument());
    const assets = screen.getAllByText(/^(ZZZ|AAA)$/).map(el => el.textContent);
    expect(assets).toEqual(['ZZZ', 'AAA']); // 前端不按 rel_delta 重排
  });

  it('四块独立空态：上游全缺时仍渲染四块 + 原因码', async () => {
    viewMock.mockResolvedValue(
      view({
        degraded: true,
        degraded_reasons: ['val_all_disabled', 'shadow_missing'],
        allocation: { status: 'unavailable', reason: 'alloc_missing', classes: [] },
        valuation: {
          status: 'unavailable',
          reason: 'val_all_disabled',
          as_of: null,
          coins: [],
          total_ranked: 0,
        },
        technical: {
          status: 'unavailable',
          reason: 'shadow_missing',
          as_of: null,
          coins: [],
          total_ranked: 0,
        },
      }),
    );
    phasesMock.mockResolvedValue(null);
    const { container } = wrap();

    await waitFor(() => expect(screen.getByTestId('cv-reason-p2')).toBeInTheDocument());
    expect(container.querySelectorAll('[data-testid^="cv-block-"]')).toHaveLength(4);
    expect(screen.getByTestId('cv-reason-p1')).toHaveTextContent('forecast_not_ready');
    expect(screen.getByTestId('cv-reason-p2')).toHaveTextContent('alloc_missing');
    expect(screen.getByTestId('cv-reason-p3')).toHaveTextContent('val_all_disabled');
    expect(screen.getByTestId('cv-reason-p4')).toHaveTextContent('shadow_missing');
    expect(screen.queryAllByTestId('cv-row')).toHaveLength(0);
    expect(screen.getByText(/部分数据源不可用/)).toBeInTheDocument();
  });

  it('BFF 503（返回 null）时四块走空态而不崩', async () => {
    viewMock.mockResolvedValue(null);
    phasesMock.mockResolvedValue(null);
    wrap();

    await waitFor(() => expect(screen.getByTestId('cv-reason-p2')).toBeInTheDocument());
    expect(screen.getByTestId('cv-reason-p2')).toHaveTextContent('alloc_missing');
    expect(screen.getByText(ALLOC_NOTE)).toBeInTheDocument();
  });

  it('P4 渲染资产类别徽标（美股/币），缺省时不渲染', async () => {
    viewMock.mockResolvedValue(
      view({
        technical: {
          status: 'ok',
          reason: null,
          as_of: null,
          coins: [
            {
              symbol: 'NVDA',
              tech_conf: 88,
              tech_tier: 'A',
              tech_main: 'macd_bull',
              asset_class: 'us_stock',
            },
            {
              symbol: 'BTC',
              tech_conf: 70,
              tech_tier: 'B',
              tech_main: 'rsi_neutral',
              asset_class: 'crypto',
            },
            { symbol: 'ETH', tech_conf: 60, tech_tier: 'C', tech_main: 'x' },
          ],
          total_ranked: 3,
        },
      }),
    );
    phasesMock.mockResolvedValue(PHASES);
    wrap();

    await waitFor(() => expect(screen.getByText('NVDA')).toBeInTheDocument());
    const badges = screen.getAllByTestId('cv-asset-class').map(el => el.textContent);
    expect(badges).toEqual(['美股', '币']); // ETH 无 asset_class → 不渲染徽标
  });
});
