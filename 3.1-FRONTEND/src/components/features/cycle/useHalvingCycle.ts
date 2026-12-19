'use client';

// 减半周期数据（基钦分支）：唯一来源 40/theory_cycle.json#halving
// 只读、失败 fail-open；返回值仅形态 level 与时间位置，不含价格目标

import { useQuery } from '@tanstack/react-query';
import { queryKey } from '@/lib/query-keys';

export interface HalvingMilestone {
  t_rel: number | null;
  label: string | null;
  date: string | null;
}

export interface HalvingPoint {
  t_rel: number | null;
  date: string | null;
  close: number | null;
}

export interface HalvingActual {
  source?: string | null;
  as_of?: string | null;
  n_days?: number | null;
  base_close?: number | null;
  last_close?: number | null;
  peak?: HalvingPoint | null;
  trough?: HalvingPoint | null;
  drawdown_from_peak_pct?: number | null;
  current_drawdown_pct?: number | null;
  degraded?: string | null;
  series?: { t_rel?: number[]; close?: number[]; norm?: number[] };
}

export interface HalvingDeviation {
  align?: string | null;
  series?: { t_rel?: number[]; theory?: number[]; actual?: number[]; gap?: number[] };
  current_gap?: number | null;
  mae?: number | null;
  max_abs_gap?: number | null;
}

export interface HalvingCalibration {
  method?: string | null;
  window_days?: number | null;
  phase_shift_days?: number | null;
  level_offset?: number | null;
  mae_raw?: number | null;
  mae_calibrated?: number | null;
  improvement_pct?: number | null;
  applied?: boolean;
  at_bound?: boolean;
  credibility?: string | null;
  theory_trough?: HalvingPoint | null;
  actual_trough?: HalvingPoint | null;
  phase_lag_days?: number | null;
  calibrated_series?: { t_rel?: number[]; level?: number[] } | null;
  note?: string | null;
}

export interface HalvingTheoryData {
  generated_at?: string | null;
  contract_version?: string | null;
  parent_cycle?: string | null;
  is_branch?: boolean;
  mode?: string | null;
  counts_weight?: boolean | null;
  computed_by_40?: boolean;
  method?: string | null;
  total_days?: number | null;
  anchor?: { halving_date?: string | null; method?: string | null; historical_cycles?: unknown[] };
  milestones?: HalvingMilestone[];
  t_rel_current?: number | null;
  progress?: number | null;
  current_level?: number | null;
  current_stage_name?: string | null;
  as_of?: string | null;
  series?: { t_rel?: number[]; level?: number[] };
  actual?: HalvingActual | null;
  deviation?: HalvingDeviation | null;
  calibration?: HalvingCalibration | null;
  note?: string | null;
}

export interface HalvingApiResponse {
  success: boolean;
  degraded?: boolean;
  source?: string;
  modified_at?: string | null;
  reason?: string;
  hint?: string;
  data?: HalvingTheoryData;
}

export function useHalvingCycle() {
  return useQuery({
    queryKey: queryKey('cycle', 'halving'),
    queryFn: async (): Promise<HalvingApiResponse> => {
      const res = await fetch('/api/cycle/halving', { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return (await res.json()) as HalvingApiResponse;
    },
    staleTime: 300_000,
    retry: false,
  });
}

export default useHalvingCycle;
