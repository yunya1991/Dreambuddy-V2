import { pickAllocationPlan } from '@/lib/cycle-allocation';

// N3 · /api/cycle/allocation 白名单（allocation_plan.v1）
// 红线：direction 恒 null、不引入 macro_constraint/caps、缺类权重不补 0、畸形 fail-open

function rawPlan() {
  return {
    schema: 'allocation_plan.v1',
    generated_at: '2026-12-20T10:00:00+00:00',
    as_of_quarter: '2026-Q4',
    params_version: 'alloc_params.v2',
    saa_version: 'saa.v2',
    method: 'saa_plus_bounded_taa',
    prior_level: 'P1',
    literature_evidence: 'B',
    acknowledged_by: null,
    acknowledged_at: null,
    disclaimer: '参考配额，非投资建议',
    direction: 'down', // 故意注入：白名单必须抹成 null
    macro_constraint: { caps: { CASH: 99 } }, // 故意注入：必须丢弃
    source: {
      theory_cycle: { path: '40/theory_cycle.json', generated_at: '2026-12-20T00:00:00Z', contract_version: '0.7.0' },
      merrill: {
        path: '40/runtime/merrill_dual_run_20261213.json',
        quadrant: 'stagflation',
        quadrant_method: 'indpro_cpi_proxy',
        proxy: true,
        dual_run_agree: false,
      },
      snapshot: '40/snapshots/alloc/2026-Q4.json',
    },
    phases: [
      { cycle: 'merrill', phase: 'stagflation', lambda: 0.47, counts_weight: true, literature_evidence: 'B', row_index: 6 },
    ],
    matrix: {
      cell_cap: 4,
      rows: [
        {
          key: 'merrill.stagflation',
          group: 'merrill',
          phase: 'stagflation',
          name: '美林·滞胀（↓G↑I）',
          counts_weight: true,
          delta: { CASH: 2, CRYPTO: -2, GOLD: 3, US_EQ: -3, US_SEC: -3, CN_EQ: -1, BOND: -1, COMM: 3, EXTRA: 9 },
        },
      ],
    },
    saa: { CASH: 17, CRYPTO: 12, GOLD: 12, US_EQ: 20, US_SEC: 21, CN_EQ: 9, BOND: 5, COMM: 4 },
    taa_raw: { CASH: 1.28, CRYPTO: -1.04, GOLD: 1.7, US_EQ: -1.51, US_SEC: -1.51, CN_EQ: -0.52, BOND: -0.13, COMM: 1.6 },
    taa_neutral: { CASH: 1.3, CRYPTO: -1.02, GOLD: 1.72, US_EQ: -1.49, US_SEC: -1.49, CN_EQ: -0.5, BOND: -0.11, COMM: 1.62 },
    target: { CASH: 18.3, CRYPTO: 10.98, GOLD: 13.72, US_EQ: 18.51, US_SEC: 19.51, CN_EQ: 8.5, BOND: 4.89, COMM: 5.62 },
    deltas: { CASH: 1.3, CRYPTO: -1.02, GOLD: 1.72, US_EQ: -1.49, US_SEC: -1.49, CN_EQ: -0.5, BOND: -0.11, COMM: 1.62 },
    rel_delta: { CASH: 0.0762, CRYPTO: -0.0853, GOLD: 0.143, US_EQ: -0.0747, US_SEC: -0.0711, CN_EQ: -0.056, BOND: -0.0228, COMM: 0.4041 },
    constraints: {
      cap: 5,
      rel_cap: 0.5,
      invariant: 8,
      crypto_cap: 20,
      cash_floor: 8,
      budget_neutral: 'absolute_pp',
      iterations: 2,
      clamped: [],
      clamped_rel: [],
      scale_factor: 1,
      factor: 0.8, // 故意注入：白名单必须丢弃
    },
    band: { trigger_pp: 5, destination_pp: 3, hit: [], status: 'inside_band' },
    turnover: { est_annual_pct: 0, limit_pct: 20, alarm: false },
    diagnostics: { max_abs_delta: 1.72, max_abs_rel_delta: 0.4041, corr_us_eq_us_sec: null, corr_window: '3y_weekly' },
    run_hash: 'sha256:0'.padEnd(71, '0'),
    idempotency_key: '2026-Q4|alloc_params.v2|saa.v2',
    degraded: false,
    degraded_reasons: [],
  };
}

describe('pickAllocationPlan', () => {
  it('direction 恒 null，macro_constraint/caps 不进入白名单', () => {
    const view = pickAllocationPlan(rawPlan());
    expect(view).not.toBeNull();
    expect(view!.direction).toBeNull();
    const blob = JSON.stringify(view);
    expect(blob).not.toContain('macro_constraint');
    expect(blob).not.toContain('"caps"');
    expect(blob).not.toContain('"down"');
  });

  it('保留 8 类权重与 14 行矩阵口径，丢弃矩阵外列', () => {
    const view = pickAllocationPlan(rawPlan())!;
    expect(view.saa).toEqual({ CASH: 17, CRYPTO: 12, GOLD: 12, US_EQ: 20, US_SEC: 21, CN_EQ: 9, BOND: 5, COMM: 4 });
    expect(view.matrix.rows[0].delta).not.toHaveProperty('EXTRA');
    expect(view.matrix.rows[0].delta.GOLD).toBe(3);
    expect(view.constraints).not.toHaveProperty('factor');
  });

  it('未签署时 acknowledged_by 为 null（前端据此显示未签署标签，不改精度）', () => {
    const view = pickAllocationPlan(rawPlan())!;
    expect(view.acknowledged_by).toBeNull();
    expect(view.prior_level).toBe('P1');
  });

  it('缺一类权重时 target 为 null，不补 0', () => {
    const raw = rawPlan();
    delete (raw.target as Record<string, unknown>).COMM;
    const view = pickAllocationPlan(raw)!;
    expect(view.target).toBeNull();
    expect(view.saa).not.toBeNull();
  });

  it('畸形产物 fail-open 返回 null', () => {
    expect(pickAllocationPlan(null)).toBeNull();
    expect(pickAllocationPlan({})).toBeNull();
  });
});
