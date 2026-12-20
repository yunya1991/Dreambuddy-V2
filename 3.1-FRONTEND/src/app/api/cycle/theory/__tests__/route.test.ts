import { pickNestingView } from '@/lib/cycle-nesting';

// N2 · /api/cycle/theory 白名单（nesting_view.v1）
// 红线：direction 恒 null（N-AC2）、pairs 恰 6（N-AC3）、约束无系数（N-AC4）、fail-open

function rawNestingView() {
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
        direction: 'down', // 故意注入：白名单必须抹成 null
        period_years: 52.5,
        source: 'phase_table',
        credibility: 'low',
        disputed: true,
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
      note: '当前康波萧条期。',
      historical_n: 2,
      evidence_level: 'C',
      factor: 0.8, // 故意注入：白名单必须丢弃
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
    tech_regime: {
      current: 'information',
      cluster: ['半导体', '互联网'],
      next_candidate: 'AI / 算力（推定）',
      evidence_level: 'C',
    },
  };
}

describe('pickNestingView 白名单', () => {
  it('产物键缺失 → null（不补造）', () => {
    expect(pickNestingView(undefined)).toBeNull();
    expect(pickNestingView({})).toBeNull();
  });

  it('direction 恒 null：即使产物含方向量也不得透传', () => {
    const nv = pickNestingView(rawNestingView());
    expect(nv).not.toBeNull();
    expect(nv!.layers).toHaveLength(1);
    expect(nv!.layers[0].direction).toBeNull();
  });

  it('pairs 恰 6 条透传；非 6 条置 null', () => {
    const nv = pickNestingView(rawNestingView());
    expect(nv!.resonance.pairs).toHaveLength(6);

    const bad = rawNestingView();
    bad.resonance.pairs = bad.resonance.pairs.slice(0, 5);
    expect(pickNestingView(bad)!.resonance.pairs).toBeNull();
  });

  it('无汇总分、无约束系数（N-AC3 / N-AC4）', () => {
    const json = JSON.stringify(pickNestingView(rawNestingView()));
    expect(json).not.toContain('"score"');
    expect(json).not.toContain('factor');
    expect(json).not.toContain('multiplier');
    expect(json).not.toContain('cap_pct');
  });

  it('双口径四态与敏感性降级字段齐备', () => {
    const rc = pickNestingView(rawNestingView())!.ratio_check;
    expect(rc.ratio_verdict).toBe('inconclusive');
    expect(rc.ratio_verdict_raw).toBe('supports_6');
    expect(rc.sensitivity.verdict_stable).toBe(false);
    expect(rc.sensitivity.flip_at_years).toBe(53.9);
    expect(rc.selfcheck.juglar.counts).toBe(8);
  });

  it('fail-open：畸形结构不抛错', () => {
    expect(() => pickNestingView({ layers: 'x', resonance: 1, ratio_check: [] })).not.toThrow();
    const nv = pickNestingView({ layers: 'x', resonance: 1, ratio_check: [] });
    expect(nv!.layers).toEqual([]);
  });
});
