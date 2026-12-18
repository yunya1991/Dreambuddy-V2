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
