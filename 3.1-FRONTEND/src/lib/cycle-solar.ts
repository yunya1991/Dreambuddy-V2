// solar_cycle.v1 白名单裁剪（纯函数，无 Next 依赖，便于单测）
// 红线：许可四字段缺一即 null（AC1）；direction 恒 null、counts_weight 恒 false（AC7）；
// 禁止任何资产价格 / 经济数值序列（AC6/AC13）；畸形产物 fail-open

export interface SolarPoint {
  t: string;
  v: number;
}

export interface SolarCycleRow {
  number: number | null;
  start: string | null;
  peak: string | null;
  peak_ssn: number | null;
  end: string | null;
  length_years: number | null;
  rise_years: number | null;
  decline_years: number | null;
  disputed: boolean | null;
}

export interface SolarMappingOption {
  option: string | null;
  period_years: number[];
  length_ratio: number[];
}

export interface SolarMapping {
  id: string | null;
  economic_layer: string | null;
  economic_years: number | null;
  astro_cycle: string | null;
  period_years: number | null;
  period_range: number[];
  period_options: SolarMappingOption[];
  length_ratio: number[];
  encoding: string | null;
  data_source: string | null;
  data_source_status: string | null;
  disputed: boolean | null;
  sample_cycles: number | null;
  sample_cycles_basis: string | null;
  counts_weight: boolean | null;
}

export interface SolarResult {
  mapping_id: string | null;
  period_option: string | null;
  layer: string | null;
  lag_months: number | null;
  n: number | null;
  n_eff: number | null;
  independent_cycles: number | null;
  r_pearson: number | null;
  r_spearman: number | null;
  p_raw: number | null;
  p_fdr: number | null;
  verdict: string | null;
}

export interface SolarView {
  schema: string | null;
  data_source: string | null;
  source_url: string | null;
  license: string | null;
  attribution: string | null;
  series_version: string | null;
  retrieved_at: string | null;
  data_cutoff: string | null;
  stale_days: number | null;
  preliminary_months: number | null;
  preliminary: { from: string | null; to: string | null };
  current_cycle: {
    number: number | null;
    start: string | null;
    status: string | null;
    peak_month: string | null;
    peak_ssn_smoothed: number | null;
    months_since_peak: number | null;
    cycle_elapsed_ratio: number | null;
    latest_smoothed_ssn: number | null;
    latest_month: string | null;
  } | null;
  series: { monthly: SolarPoint[]; smoothed: SolarPoint[]; f107: SolarPoint[] };
  cycles: SolarCycleRow[];
  grand_minima: Array<{ name: string | null; from: number | null; to: number | null }>;
  forecast_check: {
    panel: string | null;
    predicted_peak: number | null;
    predicted_range: number[];
    predicted_peak_window: string[];
    observed_peak: number | null;
    observed_peak_month: string | null;
    deviation_pct: number | null;
    above_range_pct: number | null;
    outside_range: boolean | null;
    verdict: string | null;
  } | null;
  comparison: {
    method: {
      alignment: string | null;
      fdr: string | null;
      fdr_family_size: number | null;
      alpha: number | null;
      r_threshold: number | null;
      min_eff_n: number | null;
      min_independent_cycles: number | null;
      preregistered: boolean | null;
      prereg_id: string | null;
      prereg_sha256: string | null;
    };
    mappings: SolarMapping[];
    results: SolarResult[];
    overall: {
      candidates: number | null;
      verdict: string | null;
      excluded_mappings: string[];
      fdr_family_kept: number | null;
      note: string | null;
    };
  };
  /** AC7：恒 null */
  direction: null;
  /** AC7：恒 false */
  counts_weight: false;
  degraded: string | null;
}

function asRecord(v: unknown): Record<string, unknown> {
  return typeof v === 'object' && v !== null ? (v as Record<string, unknown>) : {};
}

function numOrNull(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
}

function strOrNull(v: unknown): string | null {
  return typeof v === 'string' ? v : null;
}

function boolOrNull(v: unknown): boolean | null {
  return typeof v === 'boolean' ? v : null;
}

function numArray(v: unknown): number[] {
  return Array.isArray(v) ? v.filter((x): x is number => typeof x === 'number' && Number.isFinite(x)) : [];
}

function strArray(v: unknown): string[] {
  return Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : [];
}

function pickPoints(v: unknown): SolarPoint[] {
  if (!Array.isArray(v)) return [];
  const out: SolarPoint[] = [];
  for (const item of v) {
    const p = asRecord(item);
    if (typeof p.t === 'string' && typeof p.v === 'number' && Number.isFinite(p.v)) {
      out.push({ t: p.t, v: p.v });
    }
  }
  return out;
}

function pickMapping(v: unknown): SolarMapping {
  const m = asRecord(v);
  return {
    id: strOrNull(m.id),
    economic_layer: strOrNull(m.economic_layer),
    economic_years: numOrNull(m.economic_years),
    astro_cycle: strOrNull(m.astro_cycle),
    period_years: numOrNull(m.period_years),
    period_range: numArray(m.period_range),
    period_options: Array.isArray(m.period_options)
      ? m.period_options.map((item) => {
          const o = asRecord(item);
          return { option: strOrNull(o.option), period_years: numArray(o.period_years), length_ratio: numArray(o.length_ratio) };
        })
      : [],
    length_ratio: numArray(m.length_ratio),
    encoding: strOrNull(m.encoding),
    data_source: strOrNull(m.data_source),
    data_source_status: strOrNull(m.data_source_status),
    disputed: boolOrNull(m.disputed),
    sample_cycles: numOrNull(m.sample_cycles),
    sample_cycles_basis: strOrNull(m.sample_cycles_basis),
    counts_weight: boolOrNull(m.counts_weight),
  };
}

function pickResult(v: unknown): SolarResult {
  const r = asRecord(v);
  return {
    mapping_id: strOrNull(r.mapping_id),
    period_option: strOrNull(r.period_option),
    layer: strOrNull(r.layer),
    lag_months: numOrNull(r.lag_months),
    n: numOrNull(r.n),
    n_eff: numOrNull(r.n_eff),
    independent_cycles: numOrNull(r.independent_cycles),
    r_pearson: numOrNull(r.r_pearson),
    r_spearman: numOrNull(r.r_spearman),
    p_raw: numOrNull(r.p_raw),
    p_fdr: numOrNull(r.p_fdr),
    verdict: strOrNull(r.verdict),
  };
}

export function pickSolar(raw: unknown): SolarView | null {
  try {
    const solar = asRecord(raw);
    if (!Object.keys(solar).length) return null;

    // AC1：许可四字段缺一即 schema 失败 → 直接返回 null（API 标记 malformed）
    for (const key of ['data_source', 'license', 'attribution', 'retrieved_at'] as const) {
      if (!(key in solar)) return null;
    }

    const series = asRecord(solar.series);
    const prelim = asRecord(solar.preliminary);
    const cc = asRecord(solar.current_cycle);
    const fc = asRecord(solar.forecast_check);
    const comparison = asRecord(solar.comparison);
    const method = asRecord(comparison.method);
    const overall = asRecord(comparison.overall);

    return {
      schema: strOrNull(solar.schema),
      data_source: strOrNull(solar.data_source),
      source_url: strOrNull(solar.source_url),
      license: strOrNull(solar.license),
      attribution: strOrNull(solar.attribution),
      series_version: strOrNull(solar.series_version),
      retrieved_at: strOrNull(solar.retrieved_at),
      data_cutoff: strOrNull(solar.data_cutoff),
      stale_days: numOrNull(solar.stale_days),
      preliminary_months: numOrNull(solar.preliminary_months),
      preliminary: { from: strOrNull(prelim.from), to: strOrNull(prelim.to) },
      current_cycle: solar.current_cycle
        ? {
            number: numOrNull(cc.number),
            start: strOrNull(cc.start),
            status: strOrNull(cc.status),
            peak_month: strOrNull(cc.peak_month),
            peak_ssn_smoothed: numOrNull(cc.peak_ssn_smoothed),
            months_since_peak: numOrNull(cc.months_since_peak),
            cycle_elapsed_ratio: numOrNull(cc.cycle_elapsed_ratio),
            latest_smoothed_ssn: numOrNull(cc.latest_smoothed_ssn),
            latest_month: strOrNull(cc.latest_month),
          }
        : null,
      series: {
        monthly: pickPoints(series.monthly),
        smoothed: pickPoints(series.smoothed),
        f107: pickPoints(series.f107),
      },
      cycles: Array.isArray(solar.cycles)
        ? solar.cycles.map((item) => {
            const c = asRecord(item);
            return {
              number: numOrNull(c.number),
              start: strOrNull(c.start),
              peak: strOrNull(c.peak),
              peak_ssn: numOrNull(c.peak_ssn),
              end: strOrNull(c.end),
              length_years: numOrNull(c.length_years),
              rise_years: numOrNull(c.rise_years),
              decline_years: numOrNull(c.decline_years),
              disputed: boolOrNull(c.disputed),
            };
          })
        : [],
      grand_minima: Array.isArray(solar.grand_minima)
        ? solar.grand_minima.map((item) => {
            const g = asRecord(item);
            return { name: strOrNull(g.name), from: numOrNull(g.from), to: numOrNull(g.to) };
          })
        : [],
      forecast_check: solar.forecast_check
        ? {
            panel: strOrNull(fc.panel),
            predicted_peak: numOrNull(fc.predicted_peak),
            predicted_range: numArray(fc.predicted_range),
            predicted_peak_window: strArray(fc.predicted_peak_window),
            observed_peak: numOrNull(fc.observed_peak),
            observed_peak_month: strOrNull(fc.observed_peak_month),
            deviation_pct: numOrNull(fc.deviation_pct),
            above_range_pct: numOrNull(fc.above_range_pct),
            outside_range: boolOrNull(fc.outside_range),
            verdict: strOrNull(fc.verdict),
          }
        : null,
      comparison: {
        method: {
          alignment: strOrNull(method.alignment),
          fdr: strOrNull(method.fdr),
          fdr_family_size: numOrNull(method.fdr_family_size),
          alpha: numOrNull(method.alpha),
          r_threshold: numOrNull(method.r_threshold),
          min_eff_n: numOrNull(method.min_eff_n),
          min_independent_cycles: numOrNull(method.min_independent_cycles),
          preregistered: boolOrNull(method.preregistered),
          prereg_id: strOrNull(method.prereg_id),
          prereg_sha256: strOrNull(method.prereg_sha256),
        },
        mappings: Array.isArray(comparison.mappings) ? comparison.mappings.map(pickMapping) : [],
        results: Array.isArray(comparison.results) ? comparison.results.map(pickResult) : [],
        overall: {
          candidates: numOrNull(overall.candidates),
          verdict: strOrNull(overall.verdict),
          excluded_mappings: strArray(overall.excluded_mappings),
          fdr_family_kept: numOrNull(overall.fdr_family_kept),
          note: strOrNull(overall.note),
        },
      },
      direction: null, // AC7：恒 null
      counts_weight: false, // AC7：恒 false
      degraded: strOrNull(solar.degraded),
    };
  } catch {
    return null; // fail-open
  }
}
