'use client';

import { Suspense } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { CalendarPanel } from '@/components/features/calendar-events/CalendarPanel';
import { PredictionMarketPanel } from '@/components/features/calendar-events/PredictionMarketPanel';
import { EventReasoningPanel } from '@/components/features/calendar-events/EventReasoningPanel';
import { HistoricalCyclePanel } from '@/components/features/calendar-events/cycle/HistoricalCyclePanel';
import { ChallengerComparisonPanel } from '@/components/features/calendar-events/ChallengerComparisonPanel';

// 经济日历与预测市场（DESIGN-20261205）：由基本面页拆出的一级模块。
// 子 tab：日历总览（时间轴+PM摘要）/ 预测市场（热榜/搜索/详情）/ 事件推演（29 域）。
const TABS = [
  { id: 'overview', label: '日历总览' },
  { id: 'markets', label: '预测市场' },
  { id: 'reasoning', label: '事件推演' },
  { id: 'cycle', label: '历史周期推演' },
  { id: 'challenger', label: '挑战者对照' },
] as const;

type TabId = (typeof TABS)[number]['id'];

function resolveTab(raw: string | null): TabId {
  return TABS.some((tab) => tab.id === raw) ? (raw as TabId) : 'overview';
}

function CalendarEventsContent() {
  const router = useRouter();
  const params = useSearchParams();
  const activeTab = resolveTab(params.get('tab'));

  const selectTab = (id: TabId) => {
    const next = new URLSearchParams(params.toString());
    next.set('tab', id);
    router.replace(`/dashboard/calendar-events?${next.toString()}`, { scroll: false });
  };

  return (
    <div className="p-6 space-y-4">
      <div>
        <h1 className="text-lg font-bold text-slate-200">经济日历与预测市场</h1>
        <p className="text-xs text-slate-500">官方日程 × 预测市场共识 × 29 域事件推演</p>
      </div>
      <div className="flex gap-1 overflow-x-auto pb-2">
        {TABS.map((tab) => (
          <button
            key={tab.id}
            onClick={() => selectTab(tab.id)}
            className={`px-3 py-1.5 rounded-lg text-xs whitespace-nowrap transition-colors ${
              activeTab === tab.id
                ? 'bg-indigo-600/20 text-indigo-400'
                : 'text-slate-500 hover:bg-slate-800 hover:text-slate-300'
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>
      <div>
        {activeTab === 'overview' && <CalendarPanel />}
        {activeTab === 'markets' && <PredictionMarketPanel />}
        {activeTab === 'reasoning' && <EventReasoningPanel />}
        {activeTab === 'cycle' && <HistoricalCyclePanel />}
        {activeTab === 'challenger' && <ChallengerComparisonPanel />}
      </div>
    </div>
  );
}

export default function CalendarEventsPage() {
  return (
    <Suspense fallback={<div className="p-6 text-xs text-slate-500">加载中…</div>}>
      <CalendarEventsContent />
    </Suspense>
  );
}
