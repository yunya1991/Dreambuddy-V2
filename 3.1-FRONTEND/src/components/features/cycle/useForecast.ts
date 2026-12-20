'use client';

// 周期预测引擎输出（D2）：来源 40-周期神经网络系统/cycle_forecast.json（季度产物）
// 只读、fail-open；direction 恒 null；前端零重算，全部数值来自 API

import { useQuery } from '@tanstack/react-query';
import { queryKey, queryStaleTime } from '@/lib/query-keys';
import type { ForecastApiBody } from '@/lib/cycle-forecast';

export function useForecast() {
  return useQuery({
    queryKey: queryKey('theory', 'cycle-forecast'),
    queryFn: async (): Promise<ForecastApiBody> => {
      const res = await fetch('/api/cycle/forecast', { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return (await res.json()) as ForecastApiBody;
    },
    staleTime: queryStaleTime('theory'),
    retry: false,
  });
}

export default useForecast;
