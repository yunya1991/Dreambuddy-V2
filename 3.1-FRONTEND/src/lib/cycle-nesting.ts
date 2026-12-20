// nesting_view.v1 白名单裁剪（纯函数，无 Next 依赖，便于单测）
// 红线：direction 恒 null（N-AC2）；pairs 非 6 条置 null（N-AC3）；无系数（N-AC4）；畸形不抛错（fail-open）

function asRecord(v: unknown): Record<string, unknown> {
  return typeof v === 'object' && v !== null ? (v as Record<string, unknown>) : {};
}

function numOrNull(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
}

function strOrNull(v: unknown): string | null {
  return typeof v === 'string' ? v : null;
}

function numPair(v: unknown): number[] {
  return Array.isArray(v) ? v.filter((x): x is number => typeof x === 'number') : [];
}

function pickResonancePair(raw: unknown) {
  const p = asRecord(raw);
  return {
    a: strOrNull(p.a),
    b: strOrNull(p.b),
    same_half: typeof p.same_half === 'boolean' ? p.same_half : null,
    pos_gap: numOrNull(p.pos_gap),
    label: strOrNull(p.label),
  };
}

function pickSelfcheckEntry(raw: unknown) {
  const s = asRecord(raw);
  return {
    counts: numOrNull(s.counts),
    implied_years: numOrNull(s.implied_years),
    span_years: numOrNull(s.span_years),
    dev: numOrNull(s.dev),
    margin: numOrNull(s.margin),
    near_threshold: typeof s.near_threshold === 'boolean' ? s.near_threshold : null,
  };
}

// N2：nesting_view.v1 白名单（逐键裁剪）
// 红线：direction 恒 null（N-AC2）；pairs 非 6 条置 null（N-AC3）；畸形产物不抛错（fail-open）
export function pickNestingView(raw: unknown) {
  try {
    const nv = asRecord(raw);
    if (!Object.keys(nv).length) return null;

    const layers = (Array.isArray(nv.layers) ? nv.layers : []).map((item) => {
      const l = asRecord(item);
      return {
        cycle: strOrNull(l.cycle),
        phase: strOrNull(l.phase),
        phase_deg: numOrNull(l.phase_deg),
        phase_half: strOrNull(l.phase_half),
        direction: null, // N-AC2：恒 null，永不透传方向量
        period_years: numOrNull(l.period_years),
        source: strOrNull(l.source),
        credibility: strOrNull(l.credibility),
        disputed: typeof l.disputed === 'boolean' ? l.disputed : null,
      };
    });

    const resonance = asRecord(nv.resonance);
    const pairs = (Array.isArray(resonance.pairs) ? resonance.pairs : []).map(pickResonancePair);

    const dominance = asRecord(nv.dominance_by_horizon);
    const constraint = asRecord(nv.constraint);
    const rc = asRecord(nv.ratio_check);
    const mp = asRecord(rc.mean_period_years);
    const derived = asRecord(mp.data_derived);
    const prior = asRecord(mp.prior);
    const sensitivity = asRecord(rc.sensitivity);
    const selfcheck = asRecord(rc.selfcheck);
    const tech = asRecord(nv.tech_regime);

    return {
      schema: strOrNull(nv.schema),
      generated_at: strOrNull(nv.generated_at),
      display_only: nv.display_only === true,
      not_for_execution: nv.not_for_execution === true,
      degraded: strOrNull(nv.degraded),
      layers,
      resonance: {
        metric_kind: strOrNull(resonance.metric_kind),
        threshold_source: strOrNull(resonance.threshold_source),
        pairs: pairs.length === 6 ? pairs : null,
      },
      dominance_by_horizon: {
        '1y': strOrNull(dominance['1y']),
        '3y': strOrNull(dominance['3y']),
        '10y': strOrNull(dominance['10y']),
        '30y': strOrNull(dominance['30y']),
      },
      constraint: {
        tier: strOrNull(constraint.tier),
        source_cycle: strOrNull(constraint.source_cycle),
        source_phase: strOrNull(constraint.source_phase),
        note: strOrNull(constraint.note),
        historical_n: numOrNull(constraint.historical_n),
        evidence_level: strOrNull(constraint.evidence_level),
      },
      ratio_check: {
        ratio_contract: strOrNull(rc.ratio_contract),
        ratio_kondratieff_variant: strOrNull(rc.ratio_kondratieff_variant),
        basis: strOrNull(rc.basis),
        mean_period_years: {
          data_derived: {
            juglar: numOrNull(derived.juglar),
            kuznets: numOrNull(derived.kuznets),
            kitchin: numOrNull(derived.kitchin),
          },
          prior: { kondratieff: numOrNull(prior.kondratieff) },
        },
        ratio_observed: numOrNull(rc.ratio_observed),
        expected_by_6: numOrNull(rc.expected_by_6),
        expected_by_9: numOrNull(rc.expected_by_9),
        tolerance: numOrNull(rc.tolerance),
        verdict_by_6: strOrNull(rc.verdict_by_6),
        verdict_by_9: strOrNull(rc.verdict_by_9),
        ratio_verdict: strOrNull(rc.ratio_verdict),
        ratio_verdict_raw: strOrNull(rc.ratio_verdict_raw),
        sensitivity: {
          denominator_range: numPair(sensitivity.denominator_range),
          r_range: numPair(sensitivity.r_range),
          verdict_stable: typeof sensitivity.verdict_stable === 'boolean' ? sensitivity.verdict_stable : null,
          flip_at_years: numOrNull(sensitivity.flip_at_years),
          note: strOrNull(sensitivity.note),
        },
        selfcheck_tolerance: numOrNull(rc.selfcheck_tolerance),
        selfcheck: {
          kuznets: pickSelfcheckEntry(selfcheck.kuznets),
          juglar: pickSelfcheckEntry(selfcheck.juglar),
          kitchin: pickSelfcheckEntry(selfcheck.kitchin),
        },
      },
      windows: Array.isArray(nv.windows) ? nv.windows.map((w) => asRecord(w)) : [],
      tech_regime: {
        current: strOrNull(tech.current),
        cluster: Array.isArray(tech.cluster) ? tech.cluster.filter((c): c is string => typeof c === 'string') : [],
        next_candidate: strOrNull(tech.next_candidate),
        evidence_level: strOrNull(tech.evidence_level),
      },
    };
  } catch {
    return null; // fail-open：畸形 nesting_view 不得让 API 抛错
  }
}
