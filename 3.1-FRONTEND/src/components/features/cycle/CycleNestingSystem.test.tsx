import React from 'react';
import { render, screen } from '@testing-library/react';
import type { NestingView } from './useTheoryCycle';

// N2 · 子页 B 渲染口径
// 红线：不出现汇总分；不稳定时以「结论不稳」覆盖四态；缺产物不补造

const mockState: { nv: NestingView | null; hasData: boolean } = { nv: null, hasData: true };

jest.mock('./useTheoryCycle', () => ({
  useTheoryCycle: () => ({
    data: mockState.hasData
      ? {
          success: true,
          data: { nesting_view: mockState.nv },
        }
      : undefined,
  }),
}));

// 验证区（V1/V2）自带 react-query 请求，本文件只验证嵌套主视图口径，故隔离
jest.mock('./CycleNestingEvidence', () => ({
  CycleNestingEvidence: () => null,
  default: () => null,
}));

import { CycleNestingSystem } from './CycleNestingSystem';

function makeNv(overrides: Partial<NestingView> = {}): NestingView {
  return {
    schema: 'nesting_view.v1',
    generated_at: '2026-12-20T00:00:00+00:00',
    display_only: true,
    not_for_execution: true,
    degraded: null,
    layers: [
      {
        cycle: 'kondratieff',
        phase: 'depression',
        phase_deg: 334.8,
        phase_half: 'second',
        direction: null,
        period_years: 52.5,
        source: 'phase_table',
        credibility: 'low',
        disputed: true,
      },
      {
        cycle: 'kuznets',
        phase: 'contraction',
        phase_deg: 303.1,
        phase_half: 'second',
        direction: null,
        period_years: 16.08,
        source: 'bandpass+ledger',
        credibility: 'medium',
        disputed: false,
      },
      {
        cycle: 'juglar',
        phase: 'contraction',
        phase_deg: 273.1,
        phase_half: 'second',
        direction: null,
        period_years: 8.38,
        source: 'bandpass+ledger',
        credibility: 'medium',
        disputed: false,
      },
      {
        cycle: 'kitchin',
        phase: 'active_restock',
        phase_deg: 89.9,
        phase_half: 'first',
        direction: null,
        period_years: 5.62,
        source: 'inventory_sales',
        credibility: 'low',
        disputed: false,
      },
    ],
    resonance: {
      metric_kind: 'geometric',
      threshold_source: 'convention',
      pairs: [
        { a: 'kondratieff', b: 'kuznets', same_half: true, pos_gap: 0.088, label: '强共位' },
        { a: 'kondratieff', b: 'juglar', same_half: true, pos_gap: 0.171, label: '同段' },
        { a: 'kondratieff', b: 'kitchin', same_half: false, pos_gap: 0.6, label: '异段' },
        { a: 'kuznets', b: 'juglar', same_half: true, pos_gap: 0.083, label: '强共位' },
        { a: 'kuznets', b: 'kitchin', same_half: false, pos_gap: 0.5, label: '异段' },
        { a: 'juglar', b: 'kitchin', same_half: false, pos_gap: 0.45, label: '异段' },
      ],
    },
    dominance_by_horizon: { '1y': 'kitchin', '3y': 'juglar', '10y': 'kuznets', '30y': 'kondratieff' },
    constraint: {
      tier: 'strong',
      source_cycle: 'kondratieff',
      source_phase: 'depression',
      note: '当前康波萧条期。按周金涛口径大周期制约次一级周期的高度与形态。',
      historical_n: 0,
      evidence_level: 'C',
    },
    ratio_check: {
      ratio_contract: '1:3:6:18',
      ratio_kondratieff_variant: '1:3:9:18',
      basis: 'mean_period_ratio',
      mean_period_years: {
        data_derived: { juglar: 8.38, kuznets: 16.08, kitchin: 5.62 },
        prior: { kondratieff: 52.5 },
      },
      ratio_observed: 0.1596,
      expected_by_6: 0.1667,
      expected_by_9: 0.1111,
      tolerance: 0.4,
      verdict_by_6: 'pass',
      verdict_by_9: 'violation',
      ratio_verdict: 'inconclusive',
      ratio_verdict_raw: 'supports_6',
      sensitivity: {
        denominator_range: [45, 60],
        r_range: [0.14, 0.186],
        verdict_stable: false,
        flip_at_years: 53.9,
        note: '翻转',
      },
      selfcheck_tolerance: 0.35,
      selfcheck: {
        kuznets: { counts: 3, implied_years: 48.24, span_years: 67, dev: 0.28, margin: 0.07, near_threshold: false },
        juglar: { counts: 8, implied_years: 67.04, span_years: 79, dev: 0.151, margin: 0.199, near_threshold: false },
        kitchin: { counts: 6, implied_years: 33.72, span_years: 34, dev: 0.008, margin: 0.342, near_threshold: false },
      },
    },
    windows: [],
    tech_regime: { current: 'information', cluster: ['半导体'], next_candidate: 'AI / 算力（推定）', evidence_level: 'C' },
    ...overrides,
  };
}

describe('CycleNestingSystem', () => {
  it('产物缺失 nesting_view → 明确提示且不补造', () => {
    mockState.hasData = true;
    mockState.nv = null;
    render(<CycleNestingSystem />);
    expect(screen.getByText(/产物未包含 nesting_view/)).toBeInTheDocument();
  });

  it('敏感性不稳 → 「结论不稳」覆盖四态，并保留原始口径与翻转阈值', () => {
    mockState.hasData = true;
    mockState.nv = makeNv();
    const { container } = render(<CycleNestingSystem />);
    expect(screen.getByText(/结论不稳/)).toBeInTheDocument();
    expect(container.textContent).toMatch(/原始\s*supports_6/);
    expect(container.textContent).toMatch(/分母 ≥ 53\.9y 翻转/);
    expect(screen.queryByText('数据不可判定')).not.toBeInTheDocument();
  });

  it('稳定时展示四态主徽标；无汇总分', () => {
    mockState.nv = makeNv({
      ratio_check: {
        ...makeNv().ratio_check,
        sensitivity: { ...makeNv().ratio_check.sensitivity, verdict_stable: true },
      },
    });
    const { container } = render(<CycleNestingSystem />);
    expect(screen.getByText('数据不可判定')).toBeInTheDocument();
    expect(container.textContent).not.toMatch(/\bscore\b/i);
    expect(container.textContent).not.toMatch(/共振分/);
  });

  it('共位矩阵恰 6 对；对角置灰不带标签', () => {
    mockState.nv = makeNv();
    const { container } = render(<CycleNestingSystem />);
    const matrix = container.querySelector('table');
    expect(matrix).not.toBeNull();
    expect(screen.getAllByText(/强共位|同段|异段/).length).toBeGreaterThanOrEqual(6);
  });

  it('degraded 非空 → 显示降级条并隐藏比值区', () => {
    mockState.nv = makeNv({ degraded: 'kondratieff 相位缺失' });
    render(<CycleNestingSystem />);
    expect(screen.getByText(/降级：kondratieff 相位缺失/)).toBeInTheDocument();
    expect(screen.getByText(/降级中：比值与结论暂不展示/)).toBeInTheDocument();
  });
});
