'use client';

// 太阳黑子（N4）：来源 40-周期神经网络系统/solar_cycle.json（独立月度产物）
// 只读、fail-open；direction 恒 null、counts_weight 恒 false；前端不直连上游端点

import { useQuery } from '@tanstack/react-query';
import { queryKey, queryStaleTime } from '@/lib/query-keys';
import type { SolarView } from '@/lib/cycle-solar';

export interface SolarResponse {
  success: boolean;
  degraded?: boolean;
  source?: string;
  reason?: string;
  hint?: string;
  modified_at?: string | null;
  data?: SolarView;
}

export function useSolarCycle() {
  return useQuery({
    queryKey: queryKey('theory', 'cycle-solar'),
    queryFn: async (): Promise<SolarResponse> => {
      const res = await fetch('/api/cycle/solar', { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return (await res.json()) as SolarResponse;
    },
    staleTime: queryStaleTime('theory'),
    retry: false,
  });
}

export default useSolarCycle;
