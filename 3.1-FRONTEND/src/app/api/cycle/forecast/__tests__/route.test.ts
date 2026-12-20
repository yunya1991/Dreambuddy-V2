import {
  FORECAST_ALLOWED_KEYS,
  buildForecastResponse,
  pickForecast,
  usableForEngineContext,
} from '@/lib/cycle-forecast';

// E2 · /api/cycle/forecast 白名单（cycle_forecast.v1）
// 红线：不返回输入绝对路径/source_digest/调试字段；direction 恒 null；
//      缺失/schema 不符 → not_ready；run_hash 不一致 / 超 180 天 → stale

const TARGET = { CASH: 18.3, CRYPTO: 10.98, GOLD: 13.72, US_EQ: 18.51, US_SEC: 19.51, CN_EQ: 8.5, BOND: 4.89, COMM: 5.62 };

function rawForecast() {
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
    phases: [
      {
        cycle: 'kondratieff',
        phase: 'depression',
        phase_from: '2019',
        phase_to: '2030',
        direction: 'down', // 故意注入：白名单必须抹成 null
        source: 'theory_cycle.json#/cycles/kondratieff',
      },
    ],
    nesting: {
      ratio: '1:3:6:18',
      implied_cycle_years: { kuznets: 16.08, juglar: 8.38, kitchin: 5.62 },
      violations: [],
      consistent: false,
      constraint_tier: null,
      ratio_verdict: 'violated',
      dominance_by_horizon: { '1y': 'kitchin', '3y': 'juglar', '10y': 'kuznets', '30y': 'kondratieff' },
      status: 'available',
      debug_field: 'drop-me', // 故意注入：白名单必须丢弃
    },
    clock: {
      merrill: { quadrant: 'stagflation', method: 'indpro_cpi_proxy', proxy: true, dual_run_agree: false, as_of: '2026-12-13' },
      phase_tag: { tier: null, source_cycle: 'kondratieff', source_phase: 'depression', effect: 'tag_only' },
      modified_merrill: { status: 'unresolved', implemented_as: 'baseline_quadrant_plus_phase_tag' },
    },
    windows: [
      {
        id: 'W-KITCHIN-DUR',
        kind: 'duration_window',
        cycle: 'kitchin',
        phase: 'active_restock',
        from: '2028-03',
        to: '2031-01',
        unit: 'month',
        granularity: 'month',
        horizon_months: 34,
        months_remaining: 49,
        asset_classes: [],
        evidence_level: 'B',
        counts_weight: false,
        window_quality: 'duration_frequency',
        status: 'scheduled',
      },
      {
        id: 'W-HALV-TOP',
        kind: 'historical_cluster',
        cycle: 'halving',
        phase: null,
        from: null,
        to: null,
        unit: 'day_offset',
        months_remaining: null,
        asset_classes: [],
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
    gaps: [{ item: '房地产（REITs）', status: 'class_missing', impact: '库兹涅茨层无法映射到可配资产' }],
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
      method: 'saa_plus_bounded_taa',
      prior_level: 'P1',
      literature_evidence: 'B',
      saa: { CASH: 17, CRYPTO: 12, GOLD: 12, US_EQ: 20, US_SEC: 21, CN_EQ: 9, BOND: 5, COMM: 4 },
      target: TARGET,
      deltas: { CASH: 1.3, CRYPTO: -1.02, GOLD: 1.72, US_EQ: -1.49, US_SEC: -1.49, CN_EQ: -0.5, BOND: -0.11, COMM: 1.62 },
      constraints: { cap: 5, rel_cap: 0.5, clamped: [], clamped_rel: [], factor: 0.8 }, // factor 必须丢弃
      band: { trigger_pp: 5, destination_pp: 3, hit: [], status: 'inside_band' },
      turnover: { est_annual_pct: 0, limit_pct: 20, alarm: false },
      kondratieff_constraint: { caps: { CASH: 99 } }, // 必须抹成 null
      kondratieff_constraint_status: 'not_implemented',
      run_hash: 'sha256:aaa',
      idempotency_key: '2026-Q4|alloc_params.v2|saa.v2',
    },
    disclaimer: '本产物为周期定位与规则化参考',
    input_paths: ['/Users/someone/repo/40/theory_cycle.json'], // 禁止字段
    source_digest: 'sha256:deadbeef', // 禁止字段
  };
}

const FORECAST_READ = { ok: true, data: rawForecast(), modified_at: '2026-12-20T16:27:30.000Z' };
const ALLOCATION_READ = { ok: true, data: { run_hash: 'sha256:aaa' }, modified_at: '2026-12-20T10:43:56.000Z' };

describe('pickForecast · 白名单', () => {
  it('顶层字段集合与 SPEC §5 白名单完全一致', () => {
    const view = pickForecast(rawForecast())!;
    expect(Object.keys(view).sort()).toEqual([...FORECAST_ALLOWED_KEYS].sort());
  });

  it('丢弃绝对路径/source_digest/调试字段，direction 抹成 null', () => {
    const view = pickForecast(rawForecast())!;
    const blob = JSON.stringify(view);
    expect(blob).not.toContain('/Users/someone');
    expect(blob).not.toContain('source_digest');
    expect(blob).not.toContain('debug_field');
    expect(blob).not.toContain('"factor"');
    expect(view.phases[0].direction).toBeNull();
    expect(view.allocation.kondratieff_constraint).toBeNull();
    expect(view.nesting).not.toHaveProperty('debug_field');
    expect(view.allocation.constraints).not.toHaveProperty('factor');
  });

  it('窗口保留 offset_days 与 scheduled 状态', () => {
    const view = pickForecast(rawForecast())!;
    const halving = view.windows.find((w) => w.id === 'W-HALV-TOP')!;
    expect(halving.offset_days).toEqual([369, 548]);
    expect(halving.from).toBeNull();
    expect(view.windows.find((w) => w.id === 'W-KITCHIN-DUR')!.status).toBe('scheduled');
  });

  it('schema 非 cycle_forecast.v1 → null（API not_ready）', () => {
    expect(pickForecast({ ...rawForecast(), schema: 'cycle_forecast.v2' })).toBeNull();
    expect(pickForecast({})).toBeNull();
    expect(pickForecast(null)).toBeNull();
  });
});

describe('buildForecastResponse · 三态', () => {
  it('正常：success=true，status=ok，usable=true', () => {
    const body = buildForecastResponse(FORECAST_READ, ALLOCATION_READ, new Date('2026-12-21T00:00:00Z'));
    expect(body.success).toBe(true);
    expect(body.status).toBe('ok');
    expect(body.usable_for_engine_context).toBe(true);
    expect(usableForEngineContext(body.data!)).toBe(true);
    expect(body.data!.allocation.target).toEqual(TARGET);
  });

  it('产物缺失 → not_ready 且不返回 data（不补造）', () => {
    const body = buildForecastResponse({ ok: false, error: 'file not found' }, ALLOCATION_READ);
    expect(body.success).toBe(false);
    expect(body.status).toBe('not_ready');
    expect(body.degraded).toBe(true);
    expect(body.data).toBeUndefined();
  });

  it('schema 不符 → not_ready', () => {
    const body = buildForecastResponse({ ok: true, data: { schema: 'other.v1' } }, ALLOCATION_READ);
    expect(body.status).toBe('not_ready');
    expect(body.data).toBeUndefined();
  });

  it('run_hash 不一致 → stale + allocation_hash_mismatch，usable=false', () => {
    const body = buildForecastResponse(FORECAST_READ, {
      ok: true,
      data: { run_hash: 'sha256:bbb' },
    }, new Date('2026-12-21T00:00:00Z'));
    expect(body.status).toBe('stale');
    expect(body.data!.stale_reasons).toContain('allocation_hash_mismatch');
    expect(body.usable_for_engine_context).toBe(false);
    // 数值不因 stale 被改写
    expect(body.data!.allocation.target).toEqual(TARGET);
  });

  it('生成时间超 180 天 → stale + artifact_expired', () => {
    const body = buildForecastResponse(FORECAST_READ, ALLOCATION_READ, new Date('2027-08-01T00:00:00Z'));
    expect(body.status).toBe('stale');
    expect(body.data!.stale_reasons).toContain('artifact_expired');
    expect(body.usable_for_engine_context).toBe(false);
  });

  it('allocation 产物缺失时不误判 hash 不一致', () => {
    const body = buildForecastResponse(FORECAST_READ, { ok: false, error: 'file not found' }, new Date('2026-12-21T00:00:00Z'));
    expect(body.status).toBe('ok');
    expect(body.data!.stale_reasons).toEqual([]);
  });
});
