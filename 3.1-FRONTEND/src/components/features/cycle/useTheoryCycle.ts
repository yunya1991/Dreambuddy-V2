'use client';

// 宏观三周期（P3/P4）：来源 40-周期神经网络系统/theory_cycle.json（P1b 引擎，62 契约口径）
// 只读、fail-open；不含方向量，投影仅时间窗口

import { useQuery } from '@tanstack/react-query';
import { queryKey, queryStaleTime } from '@/lib/query-keys';

export interface MacroLayer {
  mode: string | null;
  phase: string | null;
  gate: string;
  confidence: string | null;
  degraded: string | null;
  n_cycles: number | null;
  mean_cycle_years: number | null;
  months_since_turn: number | null;
  turning_point: string | null;
  turning_points: Array<{ t?: string; type?: string }>;
  last_confirmed_phase: string | null;
  last_confirmed_turning_point: string | null;
  phase_months: number | null;
  confirmed: boolean | null;
  endpoint_low_conf: boolean;
  endpoint_low_conf_periods: number | null;
  counts_weight: boolean | null;
  as_of_period: string | null;
  phase_since: string | null;
  data_lag_months: number | null;
  structural_break: string[];
  series_name: string | null;
  band_years: number[];
  series: Array<Record<string, unknown>>;
  projection: {
    method?: string | null;
    anchor?: string | null;
    window?: string[];
    counts_weight?: boolean | null;
    note?: string | null;
  } | null;
}

export interface NestingLayer {
  cycle: string | null;
  phase: string | null;
  phase_deg: number | null;
  phase_half: 'first' | 'second' | null;
  /** N-AC2：恒 null，永不表示方向 */
  direction: null;
  period_years: number | null;
  source: string | null;
  credibility: string | null;
  disputed: boolean | null;
}

export interface ResonancePair {
  a: string | null;
  b: string | null;
  same_half: boolean | null;
  pos_gap: number | null;
  label: string | null;
}

export interface SelfcheckEntry {
  counts: number | null;
  implied_years: number | null;
  span_years: number | null;
  dev: number | null;
  margin: number | null;
  near_threshold: boolean | null;
}

/** nesting_view.v1（N1 产物 → /api/cycle/theory 白名单透传） */
export interface NestingView {
  schema: string | null;
  generated_at: string | null;
  display_only: boolean;
  not_for_execution: boolean;
  degraded: string | null;
  layers: NestingLayer[];
  resonance: {
    metric_kind: string | null;
    threshold_source: string | null;
    /** N-AC3：恰 6 条；异常时为 null（不补造） */
    pairs: ResonancePair[] | null;
  };
  dominance_by_horizon: {
    '1y': string | null;
    '3y': string | null;
    '10y': string | null;
    '30y': string | null;
  };
  constraint: {
    tier: 'strong' | 'medium' | 'weak' | null;
    source_cycle: string | null;
    source_phase: string | null;
    note: string | null;
    historical_n: number | null;
    evidence_level: string | null;
  };
  ratio_check: {
    ratio_contract: string | null;
    ratio_kondratieff_variant: string | null;
    basis: string | null;
    mean_period_years: {
      data_derived: { juglar: number | null; kuznets: number | null; kitchin: number | null };
      prior: { kondratieff: number | null };
    };
    ratio_observed: number | null;
    expected_by_6: number | null;
    expected_by_9: number | null;
    tolerance: number | null;
    verdict_by_6: string | null;
    verdict_by_9: string | null;
    ratio_verdict: 'inconclusive' | 'supports_6' | 'supports_9' | 'both_violation' | null;
    ratio_verdict_raw: string | null;
    sensitivity: {
      denominator_range: number[];
      r_range: number[];
      verdict_stable: boolean | null;
      flip_at_years: number | null;
      note: string | null;
    };
    selfcheck_tolerance: number | null;
    selfcheck: Record<'kuznets' | 'juglar' | 'kitchin', SelfcheckEntry>;
  };
  windows: Array<Record<string, unknown>>;
  tech_regime: {
    current: string | null;
    cluster: string[];
    next_candidate: string | null;
    evidence_level: string | null;
  };
}

export interface TheoryCycleData {
  generated_at: string | null;
  contract_version: string | null;
  contract_ok: boolean;
  data_cutoff: string | null;
  direction_policy: string | null;
  disclaimer: string | null;
  cycles: { kuznets: MacroLayer; juglar: MacroLayer; kitchin: MacroLayer };
  nesting: {
    ratio?: string;
    implied_cycle_years?: Record<string, number>;
    violations?: Array<{ layer?: string; mean_cycle_years?: number; expected_cycle_years?: number; deviation_pct?: number }>;
    consistent?: boolean;
    note?: string;
  };
  data_quality: { degraded: string[]; endpoint_low_conf_periods: number | null };
  nesting_view: NestingView | null;
}

export interface TheoryCycleResponse {
  success: boolean;
  degraded?: boolean;
  source?: string;
  reason?: string;
  hint?: string;
  modified_at?: string | null;
  data?: TheoryCycleData;
}

export function useTheoryCycle() {
  return useQuery({
    queryKey: queryKey('theory', 'cycle'),
    queryFn: async (): Promise<TheoryCycleResponse> => {
      const res = await fetch('/api/cycle/theory', { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return (await res.json()) as TheoryCycleResponse;
    },
    staleTime: queryStaleTime('theory'),
    retry: false,
  });
}

export default useTheoryCycle;
