import { pickSolar } from '@/lib/cycle-solar';

// N4 · /api/cycle/solar 白名单（solar_cycle.v1）
// 红线：许可四字段缺一即 null（AC1）、direction 恒 null、counts_weight 恒 false（AC7）、results 白名单（AC6）

function rawSolar() {
  return {
    schema: 'solar_cycle.v1',
    data_source: 'noaa_swpc',
    source_url: 'https://services.swpc.noaa.gov/json/solar-cycle/observed-solar-cycle-indices.json',
    license: 'public_domain_us_gov',
    attribution: 'Source: WDC-SILSO, Royal Observatory of Belgium, Brussels, DOI: 10.24414/qnza-ac80 (via NOAA SWPC)',
    series_version: 'silsov2_swpc',
    retrieved_at: '2026-12-20T01:00:00+00:00',
    data_cutoff: '2026-10',
    stale_days: 10,
    preliminary_months: 6,
    preliminary: { from: '2026-05', to: '2026-10' },
    current_cycle: {
      number: 25,
      start: '2019-12',
      status: 'declining',
      peak_month: '2024-10',
      peak_ssn_smoothed: 160.9,
      months_since_peak: 25,
      cycle_elapsed_ratio: 0.56,
      latest_smoothed_ssn: 88.4,
      latest_month: '2026-10',
    },
    series: {
      monthly: [{ t: '1749-01', v: 96.7 }],
      smoothed: [{ t: '1749-07', v: 90.1 }],
      f107: [],
      downsample: { target_points: 600, method: 'decimate_keep_extrema' },
    },
    cycles: [
      { number: 1, start: '1755-03', peak: '1761-06', peak_ssn: 86.5, end: '1766-05', length_years: 11.3, rise_years: 6.3, decline_years: 4.7, disputed: false },
    ],
    grand_minima: [{ name: 'Dalton', from: 1790, to: 1830 }],
    forecast_check: {
      panel: 'NOAA/NASA/ISES Solar Cycle 25 Prediction Panel (2019)',
      predicted_peak: 115,
      predicted_range: [105, 125],
      predicted_peak_window: ['2024-11', '2026-03'],
      observed_peak: 160.9,
      observed_peak_month: '2024-10',
      deviation_pct: 39.9,
      above_range_pct: 28.7,
      outside_range: true,
      verdict: '点估计与区间均被实测超出',
    },
    comparison: {
      method: {
        alignment: 'calendar',
        fdr: 'benjamini_hochberg',
        fdr_family_size: 16,
        alpha: 0.05,
        r_threshold: 0.3,
        min_eff_n: 120,
        min_independent_cycles: 8,
        preregistered: true,
        prereg_id: 'SOLAR-ECON-2026-12',
        prereg_sha256: 'a'.repeat(64),
      },
      mappings: [
        {
          id: 'M1',
          economic_layer: 'kondratieff',
          economic_years: 52.5,
          astro_cycle: 'solar_long_period',
          period_options: [
            { option: 'p55_60', period_years: [55, 60], length_ratio: [0.88, 0.96] },
            { option: 'p80_90', period_years: [80, 90], length_ratio: [0.58, 0.66] },
          ],
          disputed: true,
          data_source: 'solar_activity_centennial_reconstruction',
          data_source_status: 'pending',
          sample_cycles: 2,
          counts_weight: false,
        },
      ],
      results: [
        {
          mapping_id: 'M1',
          period_option: 'p55_60',
          layer: 'kondratieff',
          lag_months: 0,
          n: 1260,
          n_eff: 2,
          independent_cycles: 2,
          r_pearson: null,
          r_spearman: null,
          p_raw: null,
          p_fdr: null,
          verdict: 'insufficient_n',
          economic_series: [1, 2, 3], // 故意注入：白名单必须丢弃（AC13）
        },
      ],
      overall: { candidates: 0, verdict: 'insufficient_n', excluded_mappings: ['M1', 'M2'], fdr_family_kept: 16, note: 'x' },
    },
    direction: 'up', // 故意注入
    counts_weight: true, // 故意注入
    degraded: null,
  };
}

describe('pickSolar', () => {
  it('许可四字段缺一即返回 null（AC1）', () => {
    for (const key of ['data_source', 'license', 'attribution', 'retrieved_at']) {
      const raw = rawSolar();
      delete (raw as Record<string, unknown>)[key];
      expect(pickSolar(raw)).toBeNull();
    }
  });

  it('direction 恒 null、counts_weight 恒 false（AC7）', () => {
    const view = pickSolar(rawSolar())!;
    expect(view.direction).toBeNull();
    expect(view.counts_weight).toBe(false);
  });

  it('results 白名单：丢弃经济序列等白名单外键（AC6/AC13）', () => {
    const view = pickSolar(rawSolar())!;
    expect(view.comparison.results[0]).not.toHaveProperty('economic_series');
    expect(view.comparison.results[0].verdict).toBe('insufficient_n');
    expect(JSON.stringify(view)).not.toContain('economic_series');
  });

  it('序列点只保留 t / v，且有界', () => {
    const view = pickSolar(rawSolar())!;
    expect(view.series.monthly[0]).toEqual({ t: '1749-01', v: 96.7 });
    expect(view.series.smoothed).toHaveLength(1);
  });

  it('M1 双口径长度比直接取产物字段（AC22 前端零除法）', () => {
    const view = pickSolar(rawSolar())!;
    expect(view.comparison.mappings[0].period_options.map((o) => o.length_ratio)).toEqual([
      [0.88, 0.96],
      [0.58, 0.66],
    ]);
  });

  it('畸形产物 fail-open 返回 null', () => {
    expect(pickSolar(null)).toBeNull();
    expect(pickSolar({})).toBeNull();
  });
});
