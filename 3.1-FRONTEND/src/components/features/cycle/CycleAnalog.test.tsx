import React from 'react';
import { render, screen } from '@testing-library/react';
import { buildAnalogResponse, type AnalogApiBody } from '@/lib/cycle-analog';

// M0-A3 类比推演：口径与红线渲染
// 红线：no_edge 必须置顶披露；维持态显示「本期维持基准配置（相位权重不可用）」；
//      grade_analog 只作历史比较描述；缺失时间线灰显不补造；无绝对仓位/买卖动作

const mockState: { body: AnalogApiBody | undefined; loading: boolean; error: boolean } = {
  body: undefined,
  loading: false,
  error: false,
};

jest.mock('./useAnalog', () => ({
  useAnalog: () => ({
    data: mockState.body,
    isLoading: mockState.loading,
    isError: mockState.error,
  }),
}));

import { CycleAnalog } from './CycleAnalog';

function rawPredict() {
  return {
    as_of_month: '2026-12',
    data_cutoff: '2026-07',
    generated_at: '2026-12-21T15:14:31+08:00',
    mode: 'live',
    status: 'ok',
    quality: { similarity_mode: 'phase_pool_only', warnings: ['disagreement_high'] },
    predictions: {
      kitchin: {
        phase_now: 'active_restock',
        phase_since: '2024-05',
        elapsed_months: 31,
        episode_pool: { in_sample_start_year: 2000, in_sample_end_year: 2014 },
      },
    },
    data_gaps: ['yfinance 行业 ETF 与龙头尚未采集（PLAN-64 V0）'],
    disclaimer: '预测为概率陈述，非交易指令',
    factors_now: {
      as_of_month: '2024-05',
      dims: {
        fund: { score: 0.325, coverage_ratio: 1.0 },
        tech: { score: 0.1296, coverage_ratio: 1.0 },
        macro: { score: -0.3305, coverage_ratio: 1.0 },
        senti: { score: null, coverage_ratio: 0.0 },
        cycle: { score: 0.8064, coverage_ratio: 1.0 },
      },
      weights_used: { fund: 0.25, tech: 0.15, macro: 0.15, cycle: 0.3 },
      weights_renormalized: true,
      composite: 0.3447,
      note: '情绪维当前无序列，记 null 不插值',
    },
    case_library: {
      n_cases: 34,
      n_raw: 40,
      assets_without_proxy: ['CRYPTO', 'CASH'],
      excluded_opposite_direction: 18,
      horizon_months: 6,
      period_months: 57.59,
      now_age_months: 31,
      dedup_rule: '同年同资产只留 sim 最高',
      sim_breakdown: {
        dims: { mean: 0.8191, std: 0.052 },
        phase_ring: { mean: 0.4076, std: 0.1633 },
        dir_strength: { mean: 0.8494, std: 0.0684 },
        cycle_gap: { mean: 0.9013, std: 0.0272 },
      },
      sim_variance_ok: true,
    },
    layer_effect: [
      {
        layer: 'structure',
        strength_source: '五维综合分（dims 加权 composite）',
        current_strength: 0.3447,
        tercile: 'mid',
        subset_A: {
          label: '同档（mid）',
          n: 12,
          n_eff: 9.4,
          pred: 0.089,
          median: 0.089,
          win_rate: 0.75,
          band80: [-0.01, 0.16],
          band_width: 0.17,
        },
        subset_B: {
          label: '全部候选',
          n: 34,
          n_eff: 26.1,
          pred: 0.061,
          median: 0.05,
          win_rate: 0.68,
          band80: [-0.02, 0.15],
          band_width: 0.17,
        },
        constraint_ratio: 1.46,
        band_width_ratio: 1.0,
        authored_coefficient: false,
        note: 'constraint_ratio=A.pred÷B.pred（实测比值，非作者系数）',
      },
    ],
    h_calibration: {
      h_used: 0.5,
      h_calibrated: true,
      variant_selected: 'equal',
      locked_reason: 'kernel_mae_not_better_than_equal',
      kernel_admissible: false,
      cv_mae: 0.091185,
      equal_baseline_mae: 0.091037,
      n_eff_median: 4.969,
      candidates_evaluated: [{ h: 0.5, folds_used: 34, mae: 0.091185, n_eff_median: 4.969 }],
    },
    analog_assets: {
      US_EQ: {
        n: 6,
        n_eff: 5.968,
        pred_equal: 0.059382,
        pred_kernel: 0.058347,
        pred_selected: 0.059382,
        variant_selected: 'equal',
        h_used: 0.5,
        w_win: 0.8299,
        pool_equal_median: 0.047636,
        strength_adjust: 0.011746,
        band80: { q10: -0.0164, q90: 0.1595, interpretation: '案例分散度，非预测置信区间' },
        tier: 'experimental',
        grade_analog: 1,
        label: '中',
        direction: 'long',
        reason: 'mid',
        sigma_h: 0.092818,
        horizon_months: 6,
        single_source: false,
        sample_months: ['2004-01', '2005-12', '2007-01'],
        analogs: [
          {
            t: '2004-01',
            sim: 0.8123,
            phase: 'active_restock',
            sim_detail: { dims: 0.82, phase_ring: 0.41, dir_strength: 0.85, cycle_gap: 0.9 },
            dims: { cycle: 0.44, fund: 0.21, tech: 0.58, senti: null, macro: 0.08 },
            fwd_h6: { US_EQ: 0.061, COMM: 0.089, GOLD: 0.042 },
            ret_h6: 0.061,
            selected: true,
          },
          {
            t: '2005-12',
            sim: 0.7311,
            phase: 'passive_restock',
            sim_detail: { dims: 0.74, phase_ring: 0.38, dir_strength: 0.8, cycle_gap: 0.88 },
            dims: { cycle: 0.31, fund: 0.12, tech: 0.4, senti: null, macro: -0.05 },
            fwd_h6: { US_EQ: -0.021, COMM: 0.03 },
            ret_h6: -0.021,
            selected: true,
          },
        ],
      },
      CRYPTO: {
        grade_analog: 0,
        label: '无方向',
        reason: 'no_proxy',
        n: 0,
        n_eff: 0.0,
        pred_selected: null,
        tier: null,
        single_source: true,
        sample_months: [],
      },
    },
    allocation_tilt: {
      base_ref: 'allocation_plan.json#target',
      base_as_of: '2026-Q4',
      w_eff: null,
      w_eff_reason: 'tilt_pending_analog_decision',
      applied: false,
      compose_rule: 'min(|grade_phase|,|grade_analog|)·sign；反向或缺失归零',
      signal_conflict_rate: 0.0,
      constraints: { max_single_tilt_pp: 3.0, max_total_turnover_pp: 10.0, cash_floor_pp: 8.0 },
      tilt: [
        {
          asset: 'US_EQ',
          action: 'maintain',
          grade: 0,
          pp_range: [0.0, 0.0],
          tilt_pp: null,
          grade_phase: 0,
          grade_analog: 1,
          compose_reason: 'phase_weight_unavailable',
          tier: 'insufficient',
        },
        {
          asset: 'CRYPTO',
          action: 'maintain',
          grade: 0,
          pp_range: [0.0, 0.0],
          tilt_pp: null,
          grade_phase: 0,
          grade_analog: 0,
          compose_reason: 'single_signal_missing',
          tier: 'insufficient',
        },
      ],
    },
    sector_cross_section: {
      pool: 'sector',
      method: 'cross_section',
      rank_by: 'ret_6m',
      n: 11,
      n_scored: 11,
      note: '截面排序只表示相对强弱，不构成方向预测',
      items: [
        { ticker: 'XLE', months: 337, ret_3m: -0.0239, ret_6m: 0.1287, ret_12m: 0.3146, tier: 'experimental', rank: 1 },
      ],
    },
    leader_cross_section: {
      pool: 'leader',
      method: 'cross_section',
      rank_by: 'ret_6m',
      n: 20,
      n_scored: 20,
      note: '截面排序只表示相对强弱，不构成方向预测',
      items: [
        { ticker: 'ANET', months: 151, ret_3m: 0.1053, ret_6m: 0.2863, ret_12m: 0.546, tier: 'experimental', rank: 1 },
      ],
    },
  };
}

function rawBacktest() {
  return {
    spec: 'SPEC-64 PLAN V5',
    horizon_months: 6,
    holdout_from: '2021-01',
    n_samples: 66,
    n_directional: 41,
    hit_rate: 0.6341,
    always_long_rate: 0.6341,
    edge_over_always_long: 0.0,
    mae_pred: 0.104286,
    mae_zero_baseline: 0.101994,
    spearman_ic: 0.0274,
    thresholds: { min_directional: 20, min_hit_rate: 0.55, min_edge_over_long: 0.05 },
    conditions: { enough_directional: true, hit_rate_ok: true, beats_always_long: false },
    verdict: 'no_edge',
  };
}

function rawTimeline() {
  return {
    schema: 'allocation_timeline.v1',
    as_of_quarter: '2026-Q4',
    params_version: 'p64.v0.4',
    rows: [
      {
        quarter: '2026-Q4',
        rev: 2,
        supersedes_rev: 1,
        phase_key: 'kitchin:active_restock / juglar:contraction',
        composite: 0.3447,
        grades: { US_EQ: 1, COMM: 0, CRYPTO: -1 },
        actions: { US_EQ: 'add', COMM: 'maintain', CRYPTO: 'reduce' },
        pp_range: { US_EQ: [1.0, 2.0], COMM: [0.0, 0.0], CRYPTO: [-1.0, -0.5] },
        tier: 'insufficient',
        analog_included: true,
        note: '历史季度未回溯：类比项依赖当期五维快照',
        written_at: '2026-12-21T23:00:00+08:00',
      },
    ],
    forecast: {
      horizon_quarters: 4,
      base_quarter: '2026-Q4',
      scenario_rule: 'cum_p_turn ≥ 0.5 当季切至 next_phase，否则维持 phase_now',
      w_eff: null,
      rows: [
        {
          quarter: '2027-Q1',
          offset: 1,
          phase: 'active_restock',
          phase_switched: false,
          p_turn: 0.3333,
          cum_p_turn: 0.3333,
          composite: 0.3447,
          grades: { US_EQ: 0, CRYPTO: -1, US_SEC: -1 },
          actions: { US_EQ: 'maintain', CRYPTO: 'reduce', US_SEC: 'reduce' },
          pp_range: { US_EQ: [0.0, 0.0], CRYPTO: [-2.0, -1.0], US_SEC: [-2.0, -1.0] },
          conditional_pp: { US_EQ: 2, COMM: 1, CRYPTO: -1 },
          analog_included: false,
          tier: null,
          note: '档位照抄当期 tilt 快照（grade_from_pp(w_eff×条件 delta)）',
        },
        {
          quarter: '2027-Q2',
          offset: 2,
          phase: 'passive_restock',
          phase_switched: true,
          p_turn: 0.0,
          cum_p_turn: 0.6667,
          composite: 0.3447,
          grades: { US_EQ: 0, CRYPTO: -1, US_SEC: -1 },
          actions: { US_EQ: 'maintain', CRYPTO: 'reduce', US_SEC: 'reduce' },
          pp_range: { US_EQ: [0.0, 0.0], CRYPTO: [-2.0, -1.0], US_SEC: [-2.0, -1.0] },
          conditional_pp: { US_EQ: 2, COMM: 1, CRYPTO: -1 },
          analog_included: false,
          tier: null,
          note: '档位照抄当期 tilt 快照（grade_from_pp(w_eff×条件 delta)）',
        },
      ],
    },
  };
}

function body(): AnalogApiBody {
  return buildAnalogResponse(
    { ok: true, data: rawPredict(), modified_at: '2026-12-21T15:14:31+08:00' },
    { ok: true, data: rawBacktest() },
    { ok: true, data: rawTimeline() },
  );
}

beforeEach(() => {
  mockState.body = body();
  mockState.loading = false;
  mockState.error = false;
});

test('no_edge 置顶披露：类比档位不得作为配置信号', () => {
  render(<CycleAnalog />);
  const banner = screen.getByTestId('analog-backtest-banner');
  expect(banner.textContent).toContain('no_edge');
  expect(banner.textContent).toContain('不得作为配置信号');
});

test('维持态：显示「本期维持基准配置（相位权重不可用）」而非空白', () => {
  render(<CycleAnalog />);
  const mode = screen.getByTestId('analog-tilt-mode');
  expect(mode.textContent).toContain('本期维持基准配置（相位权重不可用）');
  expect(mode.textContent).toContain('tilt_pending_analog_decision');
});

test('倾斜条逐资产：类比徽标 + tier 徽标 + 单源标注', () => {
  render(<CycleAnalog />);
  const usEq = screen.getByTestId('analog-row-US_EQ');
  expect(usEq.textContent).toContain('中');
  expect(usEq.textContent).toContain('未验证');
  expect(usEq.textContent).toContain('维持基准配置');
  const crypto = screen.getByTestId('analog-row-CRYPTO');
  expect(crypto.textContent).toContain('单源');
});

test('类比卡：案例月份与强度推导数值只透传', () => {
  render(<CycleAnalog />);
  const card = screen.getByTestId('analog-case-US_EQ');
  expect(card.textContent).toContain('2004-01');
  expect(card.textContent).toContain('+5.94%');
  expect(card.textContent).toContain('案例分散度');
  const crypto = screen.getByTestId('analog-case-CRYPTO');
  expect(crypto.textContent).toContain('无代理序列');
});

test('审计区：五维分项与相似度判据可见，且不出现买卖动作词', () => {
  render(<CycleAnalog />);
  expect(screen.getByTestId('analog-audit-factors').textContent).toContain('五维打分');
  expect(screen.getByTestId('analog-sim-card').textContent).toContain('环形相位接近度');
  expect(screen.getByTestId('analog-audit-backtest').textContent).toContain('no_edge');
  const all = screen.getByTestId('analog-root').textContent ?? '';
  for (const banned of ['看空', '清仓', '目标价', '买入', '卖出', '仓位比例']) {
    expect(all).not.toContain(banned);
  }
  expect(screen.getByTestId('analog-disclaimer').textContent).toContain('非因果预测');
});

test('产物缺失：整体灰显并给出原因', () => {
  mockState.body = buildAnalogResponse({ ok: false, error: 'file not found' }, { ok: false, error: 'file not found' });
  render(<CycleAnalog />);
  const degraded = screen.getByTestId('analog-degraded');
  expect(degraded.textContent).toContain('file not found');
  expect(degraded.textContent).toContain('不补造');
});

test('四态图例：命中计数来自产物字段（截面 = 板块+龙头条数）', () => {
  render(<CycleAnalog />);
  const legend = screen.getByTestId('analog-state-legend');
  expect(legend.textContent).toContain('相位/类比同向');
  expect(legend.textContent).toContain('截面模式');
  expect(legend.textContent).toContain('样本不足');
  // 夹具：2 条截面（1 板块 + 1 龙头）、2 条样本不足（CRYPTO no_proxy）、0 双确认、0 冲突
  const text = legend.textContent ?? '';
  expect(text).toMatch(/截面模式\s*2/);
  expect(text).toMatch(/样本不足\s*1/);
});

test('A3a 只列 8 类资产类别，板块/龙头不混入', () => {
  render(<CycleAnalog />);
  expect(screen.getByTestId('analog-row-US_EQ')).toBeTruthy();
  expect(screen.queryByTestId('analog-pool-row-XLE')).toBeNull();
  expect(screen.getByTestId('analog-tilt')).not.toBeNull();
});

test('A3a 配比：基准 → 倾斜后；Top3 直显，偏减资产折叠并在表头点名', () => {
  const predict = rawPredict();
  (predict as unknown as { allocation_tilt: Record<string, unknown> }).allocation_tilt = {
    base_ref: 'allocation_plan.json#target',
    base_as_of: '2026-Q4',
    applied: false,
    compose_rule: 'grade_final = grade_phase',
    signal_conflict_rate: 0,
    tilt: [
      { asset: 'US_EQ', action: 'maintain', grade: 0, pp_range: [0, 0], tilt_pp: 0, tier: 'experimental' },
      { asset: 'CRYPTO', action: 'underweight', grade: -1, pp_range: [-2, -1], tilt_pp: -1.0, tier: 'experimental' },
      { asset: 'GOLD', action: 'maintain', grade: 0, pp_range: [0, 0], tilt_pp: 1.0, tier: 'experimental' },
      { asset: 'BOND', action: 'maintain', grade: 0, pp_range: [0, 0], tilt_pp: 0.5, tier: 'experimental' },
    ],
  };
  const plan = {
    ok: true,
    data: { as_of_quarter: '2026-Q4', target: { GOLD: 13.72, BOND: 4.89, US_EQ: 18.51, CRYPTO: 10.98 } },
  };
  mockState.body = buildAnalogResponse({ ok: true, data: predict }, { ok: false }, undefined, plan);
  render(<CycleAnalog />);

  const gold = screen.getByTestId('analog-row-GOLD');
  expect(gold.textContent).toContain('13.72%');
  expect(gold.textContent).toContain('14.72%');
  expect(gold.textContent).toContain('+1.00 pp');

  const more = screen.getByTestId('analog-tilt-more');
  expect(more.textContent).toContain('偏减');
  expect(more.textContent).toContain('CRYPTO 10.98%→9.98%');

  expect(screen.getByTestId('analog-tilt-sum').textContent).toContain('48.10%');
});

test('A3b 逐案卡：日期 / 相似度 / 当时相位与五维 / 后 6 月各资产', () => {
  render(<CycleAnalog />);
  const cases = screen.getByTestId('analog-case-US_EQ-cases');
  expect(cases.textContent).toContain('2004-01');
  expect(cases.textContent).toContain('相似度 0.812');
  expect(cases.textContent).toContain('主动补库');
  expect(cases.textContent).toContain('周期 0.44');
  expect(cases.textContent).toContain('COMM +8.9%');
});

test('A3b2 大周期制约：有产物即出 A/B 对照与实测比值', () => {
  render(<CycleAnalog />);
  const table = screen.getByTestId('analog-layer-effect-table');
  expect(table.textContent).toContain('五维综合分');
  expect(table.textContent).toContain('同档（mid）');
  expect(table.textContent).toContain('authored_coefficient=false');
  expect(table.textContent).toContain('1.46');
});

test('A3c 季度时间线：同季度取 max(rev)，增/减/维持从档位派生', () => {
  render(<CycleAnalog />);
  const table = screen.getByTestId('analog-timeline-table');
  expect(table.textContent).toContain('2026-Q4');
  expect(table.textContent).toContain('US_EQ +1');
  expect(table.textContent).toContain('CRYPTO -1');
  expect(table.textContent).not.toContain('未生成');
});

test('A3c 未来推演：按季度到一年，相位切换与累计概率可见，档位仍守基准', () => {
  render(<CycleAnalog />);
  const fc = screen.getByTestId('analog-timeline-forecast');
  expect(fc.textContent).toContain('2027-Q1');
  expect(fc.textContent).toContain('2027-Q2');
  expect(fc.textContent).toContain('切换');
  expect(fc.textContent).toContain('67%');
  expect(fc.textContent).toContain('CRYPTO -1');
  expect(fc.textContent).toContain('US_EQ +2');
});

test('A3b 类比卡可折叠：summary 显示资产与案例数', () => {
  render(<CycleAnalog />);
  const card = screen.getByTestId('analog-case-US_EQ');
  expect(card.tagName.toLowerCase()).toBe('details');
  expect(card.querySelector('summary')?.textContent).toContain('2 个历史案例');
});

test('顶部口径：基准 / 相位（引擎实测）/ 案例年代跨度', () => {
  render(<CycleAnalog />);
  const phase = screen.getByTestId('analog-phase').textContent ?? '';
  expect(phase).toContain('引擎实测');
  expect(phase).toContain('主动补库');
  expect(phase).toContain('since 2024-05');
  expect(phase).toContain('已 31 月');
});

test('A3b2 产物缺失即灰显，不补造约束系数', () => {
  const raw = rawPredict();
  delete (raw as Record<string, unknown>).layer_effect;
  mockState.body = buildAnalogResponse({ ok: true, data: raw }, { ok: true, data: rawBacktest() });
  render(<CycleAnalog />);
  const block = screen.getByTestId('analog-layer-effect-empty');
  expect(block.textContent).toContain('layer_effect');
  expect(block.textContent).toContain('不补造约束系数');
  expect(block.textContent).toContain('authored_coefficient=false');
});

test('A3c 产物缺失即灰显，不补造季度档位', () => {
  mockState.body = buildAnalogResponse({ ok: true, data: rawPredict() }, { ok: true, data: rawBacktest() });
  render(<CycleAnalog />);
  const block = screen.getByTestId('analog-timeline-empty');
  expect(block.textContent).toContain('allocation_timeline.json');
  expect(block.textContent).toContain('不补造季度档位');
});

test('案例年代跨度取自 episode_pool.in_sample 窗口（2000–2014），非月份首尾', () => {
  render(<CycleAnalog />);
  expect(screen.getByTestId('analog-era').textContent).toContain('2000-01 – 2014-12');
  const audit = screen.getByTestId('analog-audit-cases');
  expect(audit.textContent).toContain('同年同资产只留 sim 最高');
  expect(audit.textContent).toContain('bias_disclosure');
});

test('相似度结构退化：不出方向、不显示 pred', () => {
  const raw = rawPredict();
  raw.case_library.sim_variance_ok = false;
  mockState.body = buildAnalogResponse({ ok: true, data: raw }, { ok: true, data: rawBacktest() });
  render(<CycleAnalog />);
  expect(screen.getByTestId('analog-sim-fail').textContent).toContain('不出方向');
  expect(screen.getByTestId('analog-row-US_EQ').textContent).toContain('相似度结构退化');
  expect(screen.getByTestId('analog-row-US_EQ').textContent).not.toContain('+5.94%');
});
