'use client';

// 验证区数据（V1 龙头资产 / V2 新闻聚合）只读 hook
// 来源：/api/cycle/leaders（Yahoo 1y 日线）、/api/cycle/news（39 域新闻明细）
// 红线：只读旁证，不计权、不写产物、不产方向

import { useQuery } from '@tanstack/react-query';
import { queryKey, queryStaleTime } from '@/lib/query-keys';
import type { LeaderRow } from '@/lib/cycle-leaders';
import type { CycleNewsDigest, CycleNewsWindow } from '@/lib/cycle-news';

export interface LeaderStatsResponse {
  success: boolean;
  degraded?: boolean;
  source?: string;
  generated_at?: string;
  reason?: string;
  rows?: LeaderRow[];
  stale?: boolean;
  cached?: boolean;
}

export interface CycleNewsResponse {
  success: boolean;
  degraded?: boolean;
  source?: string;
  reason?: string;
  hint?: string;
  limit?: number;
  topic_filter?: string | null;
  data?: CycleNewsDigest;
}

export function useLeaderStats() {
  return useQuery({
    queryKey: queryKey('theory', 'leader-stats'),
    queryFn: async (): Promise<LeaderStatsResponse> => {
      const res = await fetch('/api/cycle/leaders', { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return (await res.json()) as LeaderStatsResponse;
    },
    staleTime: queryStaleTime('theory'),
    retry: false,
  });
}

export function useCycleNews(win: CycleNewsWindow, topic: string | null) {
  return useQuery({
    queryKey: queryKey('theory', 'news', { window: win, topic: topic ?? '' }),
    queryFn: async (): Promise<CycleNewsResponse> => {
      const params = new URLSearchParams({ window: win });
      if (topic) params.set('topic', topic);
      const res = await fetch(`/api/cycle/news?${params.toString()}`, { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return (await res.json()) as CycleNewsResponse;
    },
    staleTime: queryStaleTime('theory'),
    retry: false,
  });
}
