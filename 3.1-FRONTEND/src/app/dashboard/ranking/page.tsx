'use client';

// ============================================
// 今日热门资产 / 周期估值策略 — 固定专题页（双 Tab）
// Tab1 Top10 列表 + 决策卡 + 品类筛选 + 一键入场 + 底部回测数据（原内容，行为不变）
// Tab2 周期估值策略：P1 四周期相位 / P2 资产类别 / P3 估值排名 / P4 技术排名
// 切 Tab 走 router.replace 并保留 symbol / entry 等既有 query（一键入场依赖）
// ============================================

import { Suspense, useState } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useQuery } from '@tanstack/react-query';
import { RankingCard } from '@/components/features/ranking/RankingCard';
import { PrefillOrderBanner } from '@/components/features/ranking/PrefillOrderBanner';
import { RankingMonitor } from '@/components/features/ranking/RankingMonitor';
import { CycleValuationPanel } from '@/components/features/ranking/CycleValuationPanel';
import { mockRankingItems, mockBacktestMetrics, type CategoryType, type TradingRankingItem, type RankingBacktestMetrics } from '@/components/features/ranking/types';
import { fetchTradingRanking } from '@/lib/v3/api/ranking';
import { queryKey, queryStaleTime } from '@/lib/query-keys';
import { TABS, buildTabSearch, resolveTab, type TabKey } from './tabs';

const filters: { key: 'all' | CategoryType; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'crypto', label: '加密货币' },
  { key: 'commodity', label: '大宗商品' },
  { key: 'index', label: '美股/指数' },
];

export default function RankingPage() {
  return (
    <Suspense fallback={<div className="p-4 text-xs text-slate-500">加载中...</div>}>
      <RankingPageInner />
    </Suspense>
  );
}

export function RankingPageInner() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const tab = resolveTab(searchParams.get('tab'));

  const switchTab = (next: TabKey) => {
    const qs = buildTabSearch(searchParams.toString(), next);
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
  };

  return (
    <div className="p-4 max-w-4xl mx-auto">
      {/* Tab 导航（2 项，Tab1 为默认） */}
      <div className="mb-4 flex gap-1 rounded-xl bg-slate-900/60 p-1" role="tablist">
        {TABS.map(t => (
          <button
            key={t.key}
            role="tab"
            aria-selected={tab === t.key}
            onClick={() => switchTab(t.key)}
            className={`flex-1 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
              tab === t.key
                ? 'bg-indigo-600/30 text-indigo-300'
                : 'text-slate-400 hover:text-slate-300'
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {tab === 'today' ? <TodayRankingTab /> : <CycleValuationPanel />}
    </div>
  );
}

function TodayRankingTab() {
  const [filter, setFilter] = useState<'all' | CategoryType>('all');

  // 接口不可用/返回空时保持 mock 降级（queryFn 返回 null）
  const rankingQuery = useQuery({
    queryKey: queryKey('ranking', 'today'),
    queryFn: fetchTradingRanking,
    staleTime: queryStaleTime('ranking'),
    // 后端榜单缓存 1h，页面保持同步自动刷新（含事件新闻）
    refetchInterval: 60 * 60 * 1000,
  });

  const apiItems = rankingQuery.data?.items?.length
    ? (rankingQuery.data.items as TradingRankingItem[])
    : null;
  const items = apiItems ?? mockRankingItems;
  const metrics = (rankingQuery.data?.metrics as RankingBacktestMetrics | null) ?? mockBacktestMetrics;
  const loading = rankingQuery.isLoading;
  const dataSource: 'api' | 'mock' = apiItems ? 'api' : 'mock';

  const filtered = filter === 'all'
    ? items
    : items.filter(item => item.category === filter);

  return (
    <div>
      {/* 标题 */}
      <div className="mb-4">
        <h1 className="text-lg font-bold text-slate-200">今日热门资产</h1>
        <p className="text-xs text-slate-500">
          每交易日更新 · 三组信号对比（A 原模式 / B 神经网络 / C 自进化）· 五维评分
          {dataSource === 'mock' && !loading && (
            <span className="ml-2 text-amber-500/70">（演示数据）</span>
          )}
        </p>
      </div>

      {/* 预填订单 Banner（URL 含 symbol/entry 时显示） */}
      <div className="mb-3">
        <Suspense fallback={null}>
          <PrefillOrderBanner />
        </Suspense>
      </div>

      {/* 品类筛选 */}
      <div className="flex gap-2 mb-3">
        {filters.map(f => (
          <button
            key={f.key}
            onClick={() => setFilter(f.key)}
            className={`px-3 py-1 rounded-lg text-xs font-medium transition-colors ${
              filter === f.key
                ? 'bg-indigo-600/30 text-indigo-300 border border-indigo-500/30'
                : 'bg-slate-800/50 text-slate-400 hover:text-slate-300 border border-transparent'
            }`}
          >
            {f.label}
          </button>
        ))}
      </div>

      {/* Top10 列表 */}
      <div className="space-y-2">
        {loading ? (
          <div className="text-center py-8 text-slate-500 text-xs">加载中...</div>
        ) : filtered.length === 0 ? (
          <div className="text-center py-8 text-slate-500 text-xs">该品类暂无推荐</div>
        ) : (
          filtered.map(item => (
            <RankingCard key={`${item.rank}-${item.symbol}`} item={item} />
          ))
        )}
      </div>

      {/* 回测数据看板（底部） */}
      <div className="mt-6 pt-4 border-t border-slate-800">
        <RankingMonitor metrics={metrics} />
      </div>

      {/* 底部说明 */}
      <div className="mt-6 pt-4 border-t border-slate-800">
        <p className="text-[10px] text-slate-600 text-center">
          评分基于多因子模型 · 仅供参考，不构成投资建议 · 请根据自身风险承受能力决策
        </p>
      </div>
    </div>
  );
}
