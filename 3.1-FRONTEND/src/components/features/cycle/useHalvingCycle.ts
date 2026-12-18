'use client';

// 减半周期数据（基钦分支）：唯一来源 11-易经推理系统 /api/morph/cycle
// 只读、失败 fail-open；返回值仅形态 level，不含价格目标

import { useQuery } from '@tanstack/react-query';
import { queryKey } from '@/lib/query-keys';

export interface HalvingCycle4y {
  total_days?: number;
  anchor?: { halving_date?: string; method?: string; historical_cycles?: unknown[] };
  milestones?: { name?: string; label?: string; date?: string; t_rel?: number }[];
  param_ranges?: Record<string, unknown>;
  t_rel_current?: number;
  progress?: number;
  current_level?: number;
  current_stage_name?: string;
  series?: { t_rel?: number[]; level?: number[] };
}

export interface HalvingCycleData {
  symbol: string;
  dates: unknown[];
  classic_cycle: number[];
  current_stage: number[];
  forecast: number[];
  forecast_points: unknown[];
  correction_applied: boolean;
  cycle4y: HalvingCycle4y | null;
  metrics: Record<string, unknown> | null;
}

export interface HalvingApiResponse {
  success: boolean;
  degraded?: boolean;
  source?: string;
  fetched_at?: string;
  reason?: string;
  hint?: string;
  data?: HalvingCycleData;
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
