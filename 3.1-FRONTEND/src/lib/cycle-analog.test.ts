// cycle-analog 白名单裁剪单测
// 红线：缺失即 degraded 且不返回数值；只透传，不做换算；不夹带绝对仓位字段

import { buildAnalogResponse, pickAnalogData, pickAnalogBacktest } from './cycle-analog';

function raw() {
  return {
    as_of_month: '2026-12',
    data_cutoff: '2026-07',
    generated_at: '2026-12-21T15:14:31+08:00',
    mode: 'live',
    status: 'ok',
    quality: { similarity_mode: 'phase_pool_only', warnings: ['phase_state_provisional'] },
    data_gaps: ['缺口示例'],
    disclaimer: '预测为概率陈述，非交易指令',
    factors_now: {
      as_of_month: '2024-05',
      dims: { cycle: { score: 0.8064, coverage_ratio: 1 }, senti: { score: null, coverage_ratio: 0 } },
      weights_used: { cycle: 0.3 },
      weights_renormalized: true,
      composite: 0.3447,
      note: 'note',
    },
    case_library: {
      n_cases: 34,
      n_raw: 40,
      assets_without_proxy: ['CRYPTO'],
      excluded_opposite_direction: 18,
      horizon_months: 6,
      period_months: 57.59,
      now_age_months: 31,
      dedup_rule: '同年同资产只留 sim 最高',
      sim_breakdown: { dims: { mean: 0.8191, std: 0.052 } },
      sim_variance_ok: true,
    },
    h_calibration: { h_used: 0.5, h_calibrated: true, candidates_evaluated: [{ h: 0.5, mae: 0.09 }] },
    analog_assets: {
      GOLD: { n: 5, n_eff: 4.969, pred_selected: 0.021, label: '无方向', reason: 'n_eff_lt_5', sample_months: ['2005-12'] },
      CRYPTO: { n: 0, n_eff: 0.0, label: '无方向', reason: 'no_proxy', single_source: true, sample_months: [] },
      EXTRA: { n: 3, n_eff: 2.1, pred_selected: 0.01, label: '无方向', reason: 'n_eff_lt_5', sample_months: [] },
    },
    allocation_tilt: {
      base_ref: 'allocation_plan.json#target',
      base_as_of: '2026-Q4',
      w_eff: null,
      w_eff_reason: 'tilt_pending_analog_decision',
      applied: false,
      compose_rule: 'rule',
      signal_conflict_rate: 0,
      constraints: { max_single_tilt_pp: 3, budget_neutral: 'absolute_pp' },
      tilt: [
        { asset: 'CASH', action: 'maintain', grade: 0, pp_range: [0, 0], grade_phase: 0, grade_analog: 0, tier: 'insufficient' },
        { asset: 'GOLD', action: 'maintain', grade: 0, pp_range: [0, 0], grade_phase: 0, grade_analog: 0, tier: 'insufficient' },
        { asset: 'CRYPTO', action: 'maintain', grade: 0, pp_range: [0, 0], grade_phase: 0, grade_analog: 0, tier: 'insufficient' },
      ],
    },
    sector_cross_section: { pool: 'sector', items: [{ ticker: 'XLE', ret_6m: 0.1287, rank: 1 }] },
    leader_cross_section: { pool: 'leader', items: [] },
    // 以下字段严禁透传
    saa: { US_EQ: 40 },
    target: { US_EQ: 42 },
  };
}

test('缺失产物 → degraded 且不返回数值', () => {
  const body = buildAnalogResponse({ ok: false, error: 'file not found' }, { ok: false });
  expect(body.success).toBe(false);
  expect(body.degraded).toBe(true);
  expect(body.data).toBeUndefined();
  expect(body.reason).toBe('file not found');
});

test('资产顺序以 allocation_tilt.tilt 为准，analog-only 资产追加在后', () => {
  const view = pickAnalogData(raw());
  expect(view).not.toBeNull();
  expect(view!.assets.map((a) => a.asset)).toEqual(['CASH', 'GOLD', 'CRYPTO', 'EXTRA']);
});

test('只透传：不夹带 saa / target 等绝对仓位字段', () => {
  const body = buildAnalogResponse({ ok: true, data: raw() }, { ok: false });
  const text = JSON.stringify(body);
  expect(text).not.toContain('"saa"');
  expect(text).not.toContain('"target"');
  expect(text).toContain('allocation_plan.json#target'); // base_ref 只是产物引用，不是权重
});

test('缺失字段一律 null / 空数组，不补造', () => {
  const view = pickAnalogData(raw())!;
  const gold = view.assets.find((a) => a.asset === 'GOLD')!;
  expect(gold.band80).toBeNull();
  expect(gold.wWin).toBeNull();
  expect(gold.predKernel).toBeNull();
  expect(gold.tier).toBe('insufficient');
  expect(view.leaders.items).toEqual([]);
  expect(view.backtest).toBeNull();
});

test('回测产物：verdict/edge/IC 直读', () => {
  const bt = pickAnalogBacktest({
    spec: 'SPEC-64 PLAN V5',
    n_samples: 66,
    hit_rate: 0.6341,
    always_long_rate: 0.6341,
    edge_over_always_long: 0.0,
    spearman_ic: 0.0274,
    verdict: 'no_edge',
    conditions: { beats_always_long: false },
    thresholds: { min_edge_over_long: 0.05 },
  });
  expect(bt?.verdict).toBe('no_edge');
  expect(bt?.edgeOverAlwaysLong).toBe(0);
  expect(bt?.conditions.beats_always_long).toBe(false);
  expect(pickAnalogBacktest({})).toBeNull();
});
