'use client';

// 类比推演（SPEC-64 M0-A3）：来源 /api/cycle/analog（40/cycle_predict.json 白名单透传）
// 只读、fail-open；全部数值来自 API，前端零重算

import { useQuery } from '@tanstack/react-query';
import { queryKey, queryStaleTime } from '@/lib/query-keys';
import type { AnalogApiBody } from '@/lib/cycle-analog';

export function useAnalog() {
  return useQuery({
    queryKey: queryKey('theory', 'cycle-analog'),
    queryFn: async (): Promise<AnalogApiBody> => {
      const res = await fetch('/api/cycle/analog', { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return (await res.json()) as AnalogApiBody;
    },
    staleTime: queryStaleTime('theory'),
    retry: false,
  });
}

export default useAnalog;
