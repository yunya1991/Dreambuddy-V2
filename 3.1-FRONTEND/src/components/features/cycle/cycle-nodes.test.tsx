import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { CycleMacroRows } from './CycleMacroRows';
import { CycleHalvingBranch } from './CycleHalvingBranch';
import { CycleCurves } from './CycleCurves';

// 曲线重点节点（P5）：节点对齐 + 点击详情
// 回归点：库兹涅茨/朱格拉序列是降采样月份（有 1–3 月空档），节点日期须按最近点对齐，否则静默丢节点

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

const theoryPayload = {
  success: true,
  data: {
    generated_at: '2026-12-18T00:00:00Z',
    contract_version: 'v1',
    contract_ok: true,
    data_cutoff: '2021-07',
    direction_policy: '不含方向量',
    disclaimer: null,
    cycles: {
      kuznets: {
        mode: 'cf',
        phase: 'contraction',
        gate: 'ok',
        confidence: null,
        degraded: null,
        n_cycles: 3,
        mean_cycle_years: 16.08,
        months_since_turn: 2,
        turning_point: '2021-05',
        // 2021-05 在序列中缺月（序列为 1–3 月空档采样）→ 必须落到最近点 2021-04
        turning_points: [{ t: '2021-05', type: 'peak' }],
        endpoint_low_conf: false,
        endpoint_low_conf_periods: 6,
        counts_weight: null,
        as_of_period: '2021-07',
        phase_since: null,
        data_lag_months: null,
        structural_break: [],
        series_name: 'HOUST',
        band_years: [15, 25],
        series: [
          { t: '2020-12', v: -10 },
          { t: '2021-04', v: 18 },
          { t: '2021-07', v: 12 },
        ],
        projection: {
          method: 'historical_mean_half_cycle',
          anchor: '2021-05',
          window: ['2023-01', '2025-01'],
          counts_weight: false,
          note: '仅时间窗口',
        },
      },
      juglar: {
        mode: 'cf',
        phase: 'contraction',
        gate: 'ok',
        confidence: null,
        degraded: null,
        n_cycles: 1,
        mean_cycle_years: 8.38,
        months_since_turn: 1,
        turning_point: '2021-04',
        turning_points: [],
        endpoint_low_conf: true,
        endpoint_low_conf_periods: 1,
        counts_weight: null,
        as_of_period: '2021-07',
        phase_since: null,
        data_lag_months: 2,
        structural_break: [],
        series_name: 'GPDI',
        band_years: [7, 11],
        series: [
          { t: '2020-12', v: -10 },
          { t: '2021-04', v: 18 },
          { t: '2021-07', v: 12 },
        ],
        projection: null,
      },
      kitchin: {
        mode: 'shadow',
        phase: 'active_restock',
        gate: 'ok',
        confidence: null,
        degraded: null,
        n_cycles: null,
        mean_cycle_years: null,
        months_since_turn: null,
        turning_point: null,
        turning_points: [],
        endpoint_low_conf: false,
        endpoint_low_conf_periods: null,
        counts_weight: false,
        as_of_period: '2021-07',
        phase_since: '2020-08',
        data_lag_months: 2,
        structural_break: ['2021-04'],
        series_name: 'BUSINV',
        band_years: [3, 5],
        series: [
          { t: '2020-12', inventory_yoy: 1, sales_yoy: 2 },
          { t: '2021-04', inventory_yoy: 3, sales_yoy: 4 },
          { t: '2021-07', inventory_yoy: 5, sales_yoy: 6 },
        ],
        projection: null,
      },
    },
    nesting: { ratio: '1:3:6:18', consistent: true, violations: [] },
    data_quality: { degraded: [], endpoint_low_conf_periods: 6 },
  },
};

const halvingPayload = {
  success: true,
  degraded: false,
  source: '40-周期神经网络系统/theory_cycle.json#halving',
  modified_at: '2026-12-19T00:00:00Z',
  data: {
    generated_at: '2026-12-19T00:00:00Z',
    contract_version: '0.6.0',
    parent_cycle: 'kitchin',
    is_branch: true,
    mode: 'shadow_record_only',
    counts_weight: false,
    computed_by_40: true,
    method: 'halving_aligned_pchip',
    total_days: 1460,
    anchor: { halving_date: '2024-04-20', method: 'PCHIP + 历史锚点均值', historical_cycles: [] },
    milestones: [
      { t_rel: 0, label: '减半复苏', date: '2024-04-20' },
      { t_rel: 180, label: '主升浪加速', date: '2024-10-17' },
    ],
    t_rel_current: 438,
    progress: 0.3,
    current_level: 1.1,
    current_stage_name: '稳健扩张',
    as_of: '2025-07-02',
    series: { t_rel: [0, 365, 730, 1460], level: [0, 2.2, 0, 0] },
    actual: {
      source: '19 DAL mm_metrics BTC/USDT close_1d',
      as_of: '2025-07-02',
      n_days: 438,
      base_close: 100,
      last_close: 80,
      peak: { t_rel: 200, date: '2024-11-06', close: 120 },
      trough: { t_rel: 438, date: '2025-07-02', close: 80 },
      drawdown_from_peak_pct: -33.3,
      current_drawdown_pct: -33.3,
      degraded: null,
      series: { t_rel: [0, 365, 438], close: [100, 90, 80], norm: [1, 0.5, 0] },
    },
    deviation: {
      align: 'minmax_log_norm_0_1',
      series: {
        t_rel: [0, 365, 438],
        theory: [0.2, 0.9, 0.4],
        actual: [1, 0.5, 0],
        gap: [0.8, -0.4, -0.4],
      },
      current_gap: -0.4,
      mae: 0.53,
      max_abs_gap: 0.8,
    },
    calibration: {
      method: 'bounded_partial_adjustment',
      window_days: 180,
      phase_shift_days: 60,
      level_offset: 0.1,
      mae_raw: 0.4,
      mae_calibrated: 0.2,
      improvement_pct: 50,
      applied: true,
      at_bound: false,
      credibility: 'low',
      theory_trough: { t_rel: 365, date: '2025-04-20', close: null },
      actual_trough: { t_rel: 438, date: '2025-07-02', close: 80 },
      phase_lag_days: 73,
      calibrated_series: { t_rel: [0, 365, 438], level: [0.1, 0.8, 0.3] },
      note: '校准只做相位/幅度有界平移，形状保持；不外推、不构成目标价',
    },
    note: '仅背景/影子用途，不计权',
  },
};

describe('CycleMacroRows 重点节点', () => {
  afterEach(() => {
    jest.restoreAllMocks();
  });

  it('降采样月份空档下按最近点对齐，不静默丢节点', async () => {
    mockFetch({ '/api/cycle/theory': theoryPayload });
    renderWithQuery(<CycleMacroRows />);

    // 库兹涅茨：1 个转折点（缺月对齐）+ 数据截止 + 投影窗 = 3 个节点
    expect(await screen.findByText('3 个节点 · 点击查看')).toBeInTheDocument();
    // 朱格拉：无转折点、序列太短画不出端点区，只剩数据截止 = 1 个节点
    expect(screen.getByText('1 个节点 · 点击查看')).toBeInTheDocument();
    // 基钦：结构性断点 + 数据截止 = 2 个节点
    expect(screen.getByText('2 个节点 · 点击查看')).toBeInTheDocument();
  });

  it('点击转折点显示阶段与判定口径，且不出现价格目标', async () => {
    mockFetch({ '/api/cycle/theory': theoryPayload });
    renderWithQuery(<CycleMacroRows />);

    fireEvent.click(await screen.findByRole('button', { name: '峰值转折点 2021-05' }));

    expect(screen.getByText('峰值 peak（顶部转折）')).toBeInTheDocument();
    expect(screen.getByText('事后机械识别（Bry-Boschan；端点期做降级处理）')).toBeInTheDocument();
    expect(screen.getByText('该层当前相位')).toBeInTheDocument();
    expect(screen.queryByText(/目标价|目标位/)).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: '关闭节点详情' }));
    await waitFor(() => expect(screen.queryByText('峰值 peak（顶部转折）')).toBeNull());
  });

  it('投影窗与结构性断点也可点开', async () => {
    mockFetch({ '/api/cycle/theory': theoryPayload });
    renderWithQuery(<CycleMacroRows />);

    fireEvent.click(await screen.findByRole('button', { name: /^投影时间窗/ }));
    expect(screen.getByText('不计权（counts_weight=false）')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '结构性断点 2021-04' }));
    expect(screen.getByText('结构性断点（产物标注）')).toBeInTheDocument();
  });
});

describe('CycleMacroRows 曲线卡 4 格（DESIGN-62 L936-948）', () => {
  afterEach(() => {
    jest.restoreAllMocks();
  });

  it('缺 nesting_view / 违例时显「—」，不补造期望均长、偏差与相位位置', async () => {
    mockFetch({ '/api/cycle/theory': theoryPayload });
    renderWithQuery(<CycleMacroRows />);

    expect(await screen.findByText('3 个节点 · 点击查看')).toBeInTheDocument();
    expect(screen.getAllByText('半段未定').length).toBe(3);
    expect(screen.getAllByText('方向恒 null · 不计权').length).toBe(3);
    // 3 层 ×（期望均长/偏差/相位位置）+ 基钦实测均长缺失 = 10 个「—」，全部取自产物缺省
    expect(screen.getAllByText('—').length).toBeGreaterThanOrEqual(6);
  });

  it('有违例与 nesting_view 时按层取值，偏差 >20% 高亮', async () => {
    mockFetch({
      '/api/cycle/theory': {
        ...theoryPayload,
        data: {
          ...theoryPayload.data,
          nesting: {
            ratio: '1:3:6:18',
            consistent: false,
            violations: [
              { layer: 'kitchin', mean_cycle_years: 5.62, expected_cycle_years: 3.33, deviation_pct: 68.8 },
            ],
          },
          nesting_view: {
            layers: [
              { cycle: 'kuznets', phase_deg: 303.1, phase_half: 'second' },
              { cycle: 'juglar', phase_deg: 273.1, phase_half: 'second' },
              { cycle: 'kitchin', phase_deg: 89.9, phase_half: 'first' },
            ],
          },
        },
      },
    });
    renderWithQuery(<CycleMacroRows />);

    expect(await screen.findByText('+68.8%')).toBeInTheDocument();
    expect(screen.getByText('3.33 年')).toBeInTheDocument();
    expect(screen.getByText('303.1°')).toBeInTheDocument();
    expect(screen.getAllByText('后半').length).toBe(2);
    expect(screen.getByText('前半')).toBeInTheDocument();
    expect(screen.getByText('+68.8%')).toHaveClass('text-amber-300');
  });
});

describe('CycleCurves 康波卡 4 格（DESIGN-62 L937-941）', () => {
  afterEach(() => {
    jest.restoreAllMocks();
  });

  const contractPayload = {
    success: true,
    contract: {
      cycles: {
        kondratieff: {
          phase_table: {
            disputed: true,
            phases: [
              { phase: 'recovery', from: '1982', to: '1991' },
              { phase: 'prosperity', from: '1991', to: '2005' },
              { phase: 'recession', from: '2005', to: '2019' },
              { phase: 'depression', from: '2019', to: '2030' },
            ],
          },
          phase_table_version: 'kd.v1',
          evidence_level: 'B',
        },
      },
    },
  };

  it('当前段/距段末/口径读契约，相位位置与半段读 nesting_view', async () => {
    mockFetch({
      '/api/theory/contract': contractPayload,
      '/api/cycle/theory': {
        ...theoryPayload,
        data: {
          ...theoryPayload.data,
          nesting_view: {
            layers: [{ cycle: 'kondratieff', phase_deg: 334.8, phase_half: 'second' }],
          },
        },
      },
    });
    renderWithQuery(<CycleCurves currentYear={2025} />);

    expect(await screen.findByText('萧条 2019–2030')).toBeInTheDocument();
    expect(screen.getByText('334.8°')).toBeInTheDocument();
    expect(screen.getByText('5.0 年')).toBeInTheDocument();
    expect(screen.getByText('kd.v1 · 争议')).toBeInTheDocument();
    expect(screen.getByText('后半')).toBeInTheDocument();
    expect(screen.queryByText(/^目标价/)).toBeNull();
  });

  it('nesting_view 缺失时相位位置显「—」、半段显未定，不补造', async () => {
    mockFetch({ '/api/theory/contract': contractPayload, '/api/cycle/theory': theoryPayload });
    renderWithQuery(<CycleCurves currentYear={2025} />);

    expect(await screen.findByText('萧条 2019–2030')).toBeInTheDocument();
    expect(screen.getAllByText('—').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('半段未定').length).toBeGreaterThanOrEqual(1);
  });
});

describe('CycleHalvingBranch 重点节点', () => {
  afterEach(() => {
    jest.restoreAllMocks();
  });

  it('当前定位可点，并渲染理论里程碑 chip', async () => {
    mockFetch({ '/api/cycle/halving': halvingPayload });
    renderWithQuery(<CycleHalvingBranch />);

    expect(
      await screen.findByText('理论与实际（窗口内 min-max 形态对齐）'),
    ).toBeInTheDocument();
    expect(screen.getByText('校准 已生效')).toBeInTheDocument();
    expect(screen.getByText('相位滞后')).toBeInTheDocument();

    fireEvent.click(await screen.findByRole('button', { name: '当前定位 / 数据截止 2025-07-02' }));
    expect(screen.getAllByText('438d / 1460d').length).toBeGreaterThan(0);
    expect(screen.getByText('形态 level')).toBeInTheDocument();

    expect(screen.getByRole('button', { name: '减半复苏 2024-04-20' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '主升浪加速 2024-10-17' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '减半复苏 2024-04-20' }));
    expect(screen.getByText('锚定日期')).toBeInTheDocument();
    expect(screen.getByText('理论形态锚点（4y 教科书曲线，PCHIP），非实际价格预测，不构成目标位。')).toBeInTheDocument();
  });

  it('40 产物不可用时 fail-open，不补造节点', async () => {
    mockFetch({ '/api/cycle/halving': { success: false, reason: 'artifact unreadable' } });
    renderWithQuery(<CycleHalvingBranch />);

    expect(await screen.findByText(/40 产物未就绪/)).toBeInTheDocument();
    expect(screen.queryByText('理论里程碑（4y 形态锚点 · 点击查看，非价格预测）')).toBeNull();
  });
});
