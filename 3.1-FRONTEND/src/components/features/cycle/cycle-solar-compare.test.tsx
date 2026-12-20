import React from 'react';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { CycleSolar } from './CycleSolar';

// C1 叠加总览（DESIGN-62 L644-699）：同一日历轴，SSN 曲线 + 经济四层相位色块带
// 回归点：C1 曾被实现成「独立 SSN 图 + 4 个纯文本格子（英文相位码）」，与设计稿叠加图不一致

function renderWithQuery(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

function mockFetch(payloads: Record<string, unknown>) {
  const fn = jest.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    const hit = Object.keys(payloads).find((key) => url.includes(key));
    return {
      ok: Boolean(hit),
      status: hit ? 200 : 404,
      json: async () => payloads[hit ?? ''],
    } as unknown as Response;
  });
  global.fetch = fn as unknown as typeof fetch;
  return fn;
}

const solarPayload = {
  success: true,
  data: {
    degraded: null,
    schema: 'solar_view.v1',
    data_source: 'WDC-SILSO',
    retrieved_at: '2026-12-20',
    attribution: 'Source: WDC-SILSO',
    series_version: 'v1',
    data_cutoff: '2026-11',
    preliminary: { from: null },
    current_cycle: {},
    series: {
      monthly: [],
      smoothed: [
        { t: '1960-01', v: 100 },
        { t: '1968-11', v: 156 },
        { t: '1979-12', v: 232 },
        { t: '1989-11', v: 82 },
        { t: '2001-11', v: 180 },
        { t: '2014-04', v: 116 },
        { t: '2024-10', v: 160 },
      ],
      f107: [],
    },
    cycles: [
      { number: 22, start: '1964-10', peak: '1968-11', peak_ssn: 156.6, end: '1976-03', length_years: null, rise_years: null, decline_years: null, disputed: false },
      { number: 24, start: '1986-09', peak: '1989-11', peak_ssn: 82, end: '1996-05', length_years: null, rise_years: null, decline_years: null, disputed: false },
      { number: 27, start: '2019-12', peak: '2024-10', peak_ssn: 160.9, end: null, length_years: null, rise_years: null, decline_years: null, disputed: null },
    ],
    forecast_check: null,
    grand_minima: [],
    comparison: { results: [], mappings: [], method: {}, overall: {} },
  },
};

const theoryPayload = {
  success: true,
  data: {
    cycles: {
      kuznets: {
        mean_cycle_years: 16.08,
        as_of_period: '2026-11',
        turning_points: [
          { t: '1993-12', type: 'trough' },
          { t: '2002-12', type: 'peak' },
          { t: '2012-02', type: 'trough' },
          { t: '2021-05', type: 'peak' },
        ],
      },
      juglar: {
        mean_cycle_years: 8.38,
        as_of_period: '2026-12',
        turning_points: [
          { t: '2010-10', type: 'trough' },
          { t: '2015-04', type: 'peak' },
          { t: '2019-07', type: 'trough' },
          { t: '2024-10', type: 'peak' },
        ],
      },
      kitchin: { mean_cycle_years: 5.62, as_of_period: '2026-10', turning_points: [] },
    },
  },
};

const contractPayload = {
  success: true,
  contract: {
    cycles: {
      kondratieff: {
        phase_table: {
          phases: [
            { phase: 'recovery', from: '1982', to: '1991' },
            { phase: 'prosperity', from: '1991', to: '2004' },
            { phase: 'recession', from: '2005', to: '2019' },
            { phase: 'depression', from: '2019', to: '2030' },
          ],
        },
      },
    },
  },
};

describe('CycleSolar C1 叠加总览', () => {
  afterEach(() => {
    jest.restoreAllMocks();
  });

  it('同一日历轴叠加 SSN 与四层相位段（含 SC 周编号、康波四段中文标签）', async () => {
    mockFetch({
      '/api/cycle/solar': solarPayload,
      '/api/cycle/theory': theoryPayload,
      '/api/theory/contract': contractPayload,
    });
    renderWithQuery(<CycleSolar sub="compare" />);

    expect(await screen.findByRole('img', { name: 'SSN 周期与经济四层相位叠加对比' })).toBeInTheDocument();
    // SC 周编号按峰值年份标注；弱峰（<130）附峰值
    expect(screen.getByText('SC22')).toBeInTheDocument();
    expect(screen.getByText('SC24（82）')).toBeInTheDocument();
    expect(screen.getByText('SC27')).toBeInTheDocument();
    // 康波相位段来自契约相位表（中文标签，契约就绪后渲染）
    expect(await screen.findByText('回升')).toBeInTheDocument();
    for (const label of ['繁荣', '衰退', '萧条']) {
      expect(screen.getAllByText(label).length).toBeGreaterThanOrEqual(1);
    }
    // 经济层行长标签带产物均长；基钦缺转折点 → 明确未就绪，不补造
    expect(screen.getByText('康波（契约分期）')).toBeInTheDocument();
    expect(await screen.findByText('库兹涅茨（16.08y）')).toBeInTheDocument();
    expect(screen.getByText('朱格拉（8.38y）')).toBeInTheDocument();
    expect(screen.getByText('基钦（5.62y）')).toBeInTheDocument();
    expect(await screen.findByText('相位段未就绪（产物缺转折点）')).toBeInTheDocument();
    // 设计稿口径注记，且不出现价格/方向表述
    expect(screen.getByText(/不做周期长度归一化/)).toBeInTheDocument();
    expect(screen.queryByText(/目标价|买入|卖出/)).toBeNull();
  });

  it('契约与理论产物缺失时 fail-open，不补造相位段', async () => {
    mockFetch({ '/api/cycle/solar': solarPayload });
    renderWithQuery(<CycleSolar sub="compare" />);

    expect(await screen.findByText('契约相位表未就绪（不补造）')).toBeInTheDocument();
    expect(screen.getAllByText('相位段未就绪（产物缺转折点）').length).toBe(3);
  });
});
