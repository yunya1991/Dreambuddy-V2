import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { CycleAllocation } from './CycleAllocation';

// 回归：表 B 与引擎 M4 必须同精度、同类序（2026-12-21 不一致问题）
jest.mock('./useAllocation', () => ({ useAllocation: jest.fn() }));
jest.mock('./useForecast', () => ({ useForecast: jest.fn() }));
jest.mock('./useTheoryCycle', () => ({ useTheoryCycle: jest.fn() }));

import { useAllocation } from './useAllocation';
import { useForecast } from './useForecast';
import { useTheoryCycle } from './useTheoryCycle';

const SAA = { CASH: 17, CRYPTO: 12, GOLD: 12, US_EQ: 20, US_SEC: 21, CN_EQ: 9, BOND: 5, COMM: 4 };
const TARGET = {
  CASH: 18.29625,
  CRYPTO: 10.97625,
  GOLD: 13.71625,
  US_EQ: 18.50625,
  US_SEC: 19.50625,
  CN_EQ: 8.49625,
  BOND: 4.88625,
  COMM: 5.61625,
};
const DELTAS = Object.fromEntries(Object.keys(TARGET).map((k) => [k, TARGET[k as keyof typeof TARGET] - SAA[k as keyof typeof SAA]]));
const REL = Object.fromEntries(Object.keys(TARGET).map((k) => [k, DELTAS[k] / SAA[k as keyof typeof SAA]]));

function plan() {
  return {
    schema: 'allocation_plan.v1',
    generated_at: '2026-12-21T00:00:00Z',
    as_of_quarter: '2026-Q4',
    params_version: 'params.v1',
    saa_version: 'saa.v1',
    method: 'bounded_taa',
    prior_level: 'P1',
    literature_evidence: 'C',
    acknowledged_by: null,
    acknowledged_at: null,
    disclaimer: '参考配额，非投资建议。',
    direction: null,
    source: {
      theory_cycle: { path: 'theory_cycle.json', generated_at: null, contract_version: 'v1' },
      merrill: { path: null, quadrant: 'recovery', quadrant_method: 'indpro_cpi_proxy', proxy: true, dual_run_agree: true },
      snapshot: null,
    },
    phases: [],
    matrix: { cell_cap: 5, rows: [] },
    saa: SAA,
    taa_raw: null,
    taa_neutral: null,
    target: TARGET,
    deltas: DELTAS,
    rel_delta: REL,
    constraints: {
      cap: 5,
      rel_cap: 0.5,
      invariant: 100,
      budget_neutral: 'absolute_pp',
      iterations: 2,
      clamped: [],
      clamped_rel: [],
      scale_factor: 1,
    },
    band: { trigger_pp: 5, destination_pp: 3, hit: [], status: 'inside_band' },
    turnover: { est_annual_pct: 1.2, limit_pct: 20, alarm: false },
    diagnostics: {
      max_abs_delta: 1.72,
      max_abs_rel_delta: 0.14,
      corr_us_eq_us_sec: null,
      corr_window: null,
    },
    run_hash: 'sha256:24cb4',
    idempotency_key: '2026-Q4',
    degraded: false,
    degraded_reasons: [],
  };
}

function forecast() {
  return {
    success: true,
    status: 'ok',
    data: {
      status: 'ok',
      as_of_quarter: '2026-Q4',
      as_of_month: '2026-12',
      phases: [],
      windows: [],
      nesting: { implied_cycle_years: {} },
      allocation: {
        status: 'available',
        as_of_quarter: '2026-Q4',
        acknowledged_by: null,
        acknowledged_at: null,
        prior_level: 'P1',
        literature_evidence: 'C',
        saa: SAA,
        target: TARGET,
        deltas: DELTAS,
        rel_delta: REL,
        band: { trigger_pp: 5, destination_pp: 3, hit: [], status: 'inside_band' },
        constraints: { cap: 5, rel_cap: 0.5, clamped: [], clamped_rel: [] },
        run_hash: 'sha256:24cb4',
      },
    },
  };
}

function renderPage(forecastOverride?: unknown) {
  (useAllocation as jest.Mock).mockReturnValue({ data: { success: true, data: plan() }, isLoading: false, isError: false });
  (useForecast as jest.Mock).mockReturnValue({
    data: forecastOverride ?? forecast(),
    isLoading: false,
  });
  (useTheoryCycle as jest.Mock).mockReturnValue({ data: { success: false }, isLoading: false });
  global.fetch = jest.fn(async () => ({ ok: true, json: async () => ({ contract: {} }) })) as unknown as typeof fetch;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <CycleAllocation />
    </QueryClientProvider>,
  );
}

describe('CycleAllocation · 表 B 与引擎 M4 同口径', () => {
  it('未签署时仍显示两位小数（不再截断整数）', () => {
    renderPage();
    expect(screen.getByText('18.30%')).toBeInTheDocument();
    expect(screen.getByText('19.51%')).toBeInTheDocument();
    expect(screen.queryByText('18%')).toBeNull();
  });

  it('固定类序 CASH → COMM，与 M4 一致', () => {
    renderPage();
    const rows = screen.getAllByRole('row');
    expect(rows[1].textContent).toContain('CASH 现金');
    expect(rows[8].textContent).toContain('COMM 商品');
  });

  it('保留未签署标识与禁止照抄提示', () => {
    renderPage();
    expect(screen.getByText('未签署参考值')).toBeInTheDocument();
    expect(screen.getByText(/禁止照抄为执行指令/)).toBeInTheDocument();
  });

  it('引擎未就绪时表 B 不显示数值，也不回退 allocation_plan', () => {
    renderPage({ success: false, status: 'not_ready' });
    expect(screen.getByText(/引擎配比未就绪/)).toBeInTheDocument();
    expect(screen.queryByText('18.30%')).toBeNull();
  });
});
