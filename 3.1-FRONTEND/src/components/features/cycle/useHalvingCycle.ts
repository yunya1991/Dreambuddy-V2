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
