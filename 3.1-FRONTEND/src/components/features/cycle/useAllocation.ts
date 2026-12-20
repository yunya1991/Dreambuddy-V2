'use client';

// 资产配额（N3）：来源 40-周期神经网络系统/allocation_plan.json（季度产物）
// 只读、fail-open；direction 恒 null；前端零重算，数值全部来自 API

import { useQuery } from '@tanstack/react-query';
import { queryKey, queryStaleTime } from '@/lib/query-keys';
import type { AllocationPlanView } from '@/lib/cycle-allocation';

export interface AllocationResponse {
  success: boolean;
  degraded?: boolean;
  source?: string;
  reason?: string;
  hint?: string;
  modified_at?: string | null;
  data?: AllocationPlanView;
}

export function useAllocation() {
  return useQuery({
    queryKey: queryKey('theory', 'cycle-allocation'),
    queryFn: async (): Promise<AllocationResponse> => {
      const res = await fetch('/api/cycle/allocation', { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return (await res.json()) as AllocationResponse;
    },
    staleTime: queryStaleTime('theory'),
    retry: false,
  });
}

export default useAllocation;
