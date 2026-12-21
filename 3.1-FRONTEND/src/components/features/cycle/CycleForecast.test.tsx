import React from 'react';
import { render, screen } from '@testing-library/react';
import { pickForecast, type ForecastApiBody } from '@/lib/cycle-forecast';

// E2 · 引擎输出子页渲染口径
// 红线：M1 固定展示「拐点预测/改造美林 不可用」；M2 显式显示 as_of_month；M3 标「本仓映射」；
//      M4 数值只透传；未就绪整页灰显；不补造

const mockState: { body: ForecastApiBody | undefined; loading: boolean; error: boolean } = {
  body: undefined,
  loading: false,
  error: false,
};

jest.mock('./useForecast', () => ({
  useForecast: () => ({
    data: mockState.body,
    isLoading: mockState.loading,
    isError: mockState.error,
  }),
}));

import { CycleForecast } from './CycleForecast';

function raw() {
  return {
    schema: 'cycle_forecast.v1',
    engine_version: 'cycle_forecast.v1.0',
    rule_set_version: 'jwz_rules.v1',
    generated_at: '2026-12-20T16:27:30+00:00',
    as_of_quarter: '2026-Q4',
    as_of_month: '2026-12',
    data_cutoff: '2026-10',
    status: 'ok',
    not_a_forecast: true,
    degraded: [],
    stale_inputs: [],
    stale_reasons: [],
    capability: {
      phase_position: 'available',
      nesting: 'available',
      clock: 'available_proxy',
      modified_merrill: 'unavailable',
      window: 'partial',
      preregistered_window: 'not_implemented',
      point_turn: 'unavailable',
      asset_map: 'partial',
      allocation: 'available',
      direction_vote: 'forbidden',
    },
    phases: [{ cycle: 'kitchin', phase: 'active_restock', direction: null }],
    nesting: {
      implied_cycle_years: { kitchin: 5.62 },
      dominance_by_horizon: { '1y': 'kitchin', '3y': 'juglar', '10y': 'kuznets', '30y': 'kondratieff' },
    },
    clock: { merrill: { quadrant: 'stagflation' }, phase_tag: null, modified_merrill: { status: 'unresolved' } },
    windows: [
      {
        id: 'W-KITCHIN-DUR',
        kind: 'duration_window',
        cycle: 'kitchin',
        phase: 'active_restock',
        from: '2028-03',
        to: '2031-01',
        months_remaining: 49,
        evidence_level: 'B',
        counts_weight: false,
        window_quality: 'duration_frequency',
        status: 'scheduled',
      },
      {
        id: 'W-HALV-TOP',
        kind: 'historical_cluster',
        cycle: 'halving',
        from: null,
        to: null,
        months_remaining: null,
        evidence_level: 'C',
        counts_weight: false,
        window_quality: 'historical_cluster',
        status: 'not_scored',
        offset_days: [369, 548],
      },
    ],
    preregistered_available: false,
    asset_map: [
      {
        cycle: 'kondratieff',
        phase: 'depression',
        asset: 'GOLD',
        claim: '黄金的相对投资价值更高',
        claim_origin: '原文',
        class_mapping_origin: '本仓映射',
        evidence_level: 'C',
        apply_scope: 'display_only',
      },
    ],
    gaps: [
      { item: '房地产（REITs）', status: 'class_missing', impact: '库兹涅茨层无法映射到可配资产' },
      { item: '改造美林时钟规则', status: 'evidence_missing', impact: 'clock.modified_merrill 恒 unresolved' },
    ],
    rules: {
      version: 'jwz_rules.v1',
      effective: ['R01', 'R02'],
      unresolved: ['R05'],
      rejected: ['R06'],
      not_triggered: [],
      gap_only: ['R10'],
    },
    allocation: {
      status: 'available',
      as_of_quarter: '2026-Q4',
      params_version: 'alloc_params.v2',
      saa_version: 'saa.v2',
      prior_level: 'P1',
      saa: { CASH: 17, CRYPTO: 12, GOLD: 12, US_EQ: 20, US_SEC: 21, CN_EQ: 9, BOND: 5, COMM: 4 },
      target: { CASH: 18.3, CRYPTO: 10.98, GOLD: 13.72, US_EQ: 18.51, US_SEC: 19.51, CN_EQ: 8.5, BOND: 4.89, COMM: 5.62 },
      deltas: { CASH: 1.3, CRYPTO: -1.02, GOLD: 1.72, US_EQ: -1.49, US_SEC: -1.49, CN_EQ: -0.5, BOND: -0.11, COMM: 1.62 },
      constraints: { cap: 5, rel_cap: 0.5, clamped: [], clamped_rel: [] },
      band: { trigger_pp: 5, destination_pp: 3, hit: [], status: 'inside_band' },
      turnover: { est_annual_pct: 0, limit_pct: 20, alarm: false },
      kondratieff_constraint: null,
      kondratieff_constraint_status: 'not_implemented',
      run_hash: 'sha256:aaa',
    },
    disclaimer: '本产物为周期定位与规则化参考',
  };
}

function body(overrides: Record<string, unknown> = {}): ForecastApiBody {
  const view = pickForecast({ ...raw(), ...overrides })!;
  return {
    success: true,
    degraded: view.status !== 'ok',
    status: view.status,
    usable_for_engine_context: view.status === 'ok',
    source: '40-周期神经网络系统/cycle_forecast.json',
    data: view,
  };
}

beforeEach(() => {
  mockState.body = body();
  mockState.loading = false;
  mockState.error = false;
});

describe('CycleForecast · M1–M5', () => {
  it('M1 固定展示拐点预测不可用与改造美林不可用', () => {
    render(<CycleForecast />);
    expect(screen.getByTestId('cap-point_turn').textContent).toContain('不可用');
    expect(screen.getByTestId('cap-modified_merrill').textContent).toContain('不可用');
    expect(screen.getByTestId('cap-direction_vote').textContent).toContain('禁止');
    expect(screen.getByTestId('forecast-m1').textContent).toContain('状态 ok');
  });

  it('M2 显示引擎窗口、未开始状态与 as_of_month（C2：不重算）', () => {
    render(<CycleForecast />);
    const m2 = screen.getByTestId('forecast-m2');
    expect(m2.textContent).toContain('2028-03 → 2031-01');
    expect(m2.textContent).toContain('未开始');
    expect(m2.textContent).toContain('369–548 天');
    expect(m2.textContent).toContain('as_of_month=2026-12');
  });

  it('M3 标注类归属为本仓映射并列出缺口', () => {
    render(<CycleForecast />);
    const m3 = screen.getByTestId('forecast-m3');
    expect(m3.textContent).toContain('本仓映射');
    expect(m3.textContent).toContain('房地产（REITs）');
    expect(m3.textContent).toContain('display_only');
  });

  it('M4 只透传数值：SAA/Target/偏离单位正确', () => {
    render(<CycleForecast />);
    const m4 = screen.getByTestId('forecast-m4');
    expect(m4.textContent).toContain('18.30');
    expect(m4.textContent).toContain('+1.72');
    expect(m4.textContent).toContain('SAA + 有界 TAA，P1 先验未检验');
    expect(m4.textContent).toContain('康波约束 not_implemented');
  });

  it('M5 显示规则台账与缺口', () => {
    render(<CycleForecast />);
    const m5 = screen.getByTestId('forecast-m5');
    expect(m5.textContent).toContain('jwz_rules.v1');
    expect(m5.textContent).toContain('R05');
    expect(m5.textContent).toContain('改造美林时钟规则');
  });

  it('固定免责块常显', () => {
    render(<CycleForecast />);
    expect(screen.getByTestId('forecast-disclaimer').textContent).toContain('不含方向判断、价格目标或交易指令');
  });
});

describe('CycleForecast · M0 转折时点（什么时候转）', () => {
  function withPrediction(overrides: Record<string, unknown> = {}) {
    const view = raw();
    const windows = [
      {
        ...view.windows[0],
        point_est: '2028-12',
        ci50: ['2028-03', '2029-09'],
        ci90: ['2028-03', '2029-09'],
        p_turn_in_12m: 0.3333,
        prediction_tier: 'insufficient',
        prediction_tier_reason: 'brier_skill_negative',
        prediction_status: 'consistency_violation',
        prediction_n_durations: 18,
        quarter_table: [
          { quarter: '2027-Q1', p_turn: 0, cum_p_turn: 0 },
          { quarter: '2027-Q2', p_turn: 0.3333, cum_p_turn: 0.3333 },
        ],
        prediction_metrics: {
          coverage_50: 0.4554,
          coverage_90: 0.7143,
          brier_skill: -0.586,
          mae_months: 12.2679,
          n_episodes: 6,
          n_month_obs: 112,
          evaluated_at: '2026-12-21T15:14:31+08:00',
        },
        prediction_disagreement: {
          variants: { km: 24, circular_residual: 24, sensitivity_span: 50 },
          disagreement_months: 26,
          threshold_ratio: 0.5,
        },
        ...overrides,
      },
      view.windows[1],
    ];
    mockState.body = body({ windows });
  }

  it('渲染点估 / 50% 带 / 12 月占比 / 定档与回测指标', () => {
    withPrediction();
    render(<CycleForecast />);
    const m0 = screen.getByTestId('forecast-m0');
    expect(m0.textContent).toContain('2028-12');
    expect(m0.textContent).toContain('2028-03 → 2029-09');
    expect(m0.textContent).toContain('33.3%');
    expect(m0.textContent).toContain('n=18');
    expect(m0.textContent).toContain('未达标');
    expect(m0.textContent).toContain('区间越界·已夹值');
    expect(m0.textContent).toContain('Brier skill < 0');
    expect(m0.textContent).toContain('45.5%');
    expect(m0.textContent).toContain('分歧 26 月');
    expect(m0.textContent).toContain('2027-Q2');
  });

  it('pending_confirmation 只显示「待确认」，不显示日期', () => {
    withPrediction({ prediction_status: 'pending_confirmation' });
    render(<CycleForecast />);
    const m0 = screen.getByTestId('forecast-m0');
    expect(m0.textContent).toContain('待确认');
    expect(m0.textContent).not.toContain('2028-12');
  });

  it('无预测字段时灰显空态，不补造', () => {
    render(<CycleForecast />);
    const m0 = screen.getByTestId('forecast-m0');
    expect(m0.textContent).toContain('本期未组装出转折日期');
  });
});

describe('CycleForecast · 空态与降级', () => {
  it('windows=[] → 「无窗口」，不补造', () => {
    mockState.body = body({ windows: [] });
    render(<CycleForecast />);
    expect(screen.getByTestId('forecast-m2').textContent).toContain('无窗口');
  });

  it('asset_map=[] → 空态卡', () => {
    mockState.body = body({ asset_map: [] });
    render(<CycleForecast />);
    expect(screen.getByTestId('forecast-m3').textContent).toContain('暂无文献映射');
  });

  it('stale → 顶部横幅显示原因码', () => {
    const stale = body({ status: 'stale', stale_reasons: ['allocation_hash_mismatch'] });
    mockState.body = stale;
    render(<CycleForecast />);
    expect(screen.getByTestId('forecast-stale').textContent).toContain('allocation_hash_mismatch');
  });

  it('not_ready → 整页未就绪，不渲染空表', () => {
    mockState.body = {
      success: false,
      degraded: true,
      status: 'not_ready',
      source: '40-周期神经网络系统/cycle_forecast.json',
      reason: 'file not found',
      hint: '需先跑 40/scripts/cycle_forecast.py --write 生成季度产物',
    };
    render(<CycleForecast />);
    expect(screen.getByText(/引擎未就绪/)).toBeTruthy();
    expect(screen.queryByTestId('forecast-m2')).toBeNull();
  });

  it('加载中显示占位', () => {
    mockState.loading = true;
    render(<CycleForecast />);
    expect(screen.getByText('加载中…')).toBeTruthy();
  });
});
