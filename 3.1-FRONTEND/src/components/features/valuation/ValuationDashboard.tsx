'use client';

import { useCallback, useEffect, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { OverviewPanel } from './OverviewPanel';
import { CoveragePanel } from './CoveragePanel';
import { HypothesesPanel } from './HypothesesPanel';
import { MethodsPanel } from './MethodsPanel';

export const VALUATION_TABS = [
  { id: 'overview', label: '估值总览' },
  { id: 'coverage', label: '覆盖与质量' },
  { id: 'hypotheses', label: '假设检验' },
  { id: 'methods', label: '方法口径' },
] as const;

export type ValuationTab = (typeof VALUATION_TABS)[number]['id'];

export function resolveValuationTab(raw: string | null): ValuationTab {
  return VALUATION_TABS.some((tab) => tab.id === raw)
    ? raw as ValuationTab
    : 'overview';
}

export function ValuationDashboard() {
  const router = useRouter();
  const params = useSearchParams();
  const activeTab = resolveValuationTab(params.get('tab'));
  const rawSymbol = params.get('symbol');
  const urlSymbol = rawSymbol && /^[A-Za-z0-9._-]{1,32}$/.test(rawSymbol)
    ? rawSymbol.toUpperCase()
    : null;
  // router.replace 是异步的；本地选中态保证筛选/点击后详情立即切换，
  // 浏览器前进后退造成的 URL 变化仍会通过 effect 同步回来。
  const [localSymbol, setLocalSymbol] = useState<string | null>(urlSymbol);
  useEffect(() => setLocalSymbol(urlSymbol), [urlSymbol]);
  const selectedSymbol = localSymbol;

  const replaceQuery = useCallback((next: URLSearchParams) => {
    router.replace(`/dashboard/valuation?${next.toString()}`, { scroll: false });
  }, [router]);

  const selectTab = (tab: ValuationTab) => {
    const next = new URLSearchParams(params.toString());
    next.set('tab', tab);
    if (tab !== 'overview') next.delete('symbol');
    replaceQuery(next);
  };

  const selectSymbol = useCallback((symbol: string | null) => {
    setLocalSymbol(symbol);
    const next = new URLSearchParams(params.toString());
    next.set('tab', 'overview');
    if (symbol) next.set('symbol', symbol);
    else next.delete('symbol');
    if (next.toString() !== params.toString()) replaceQuery(next);
  }, [params, replaceQuery]);

  return (
    <div className="min-w-0 space-y-4 p-4 sm:p-6">
      <div>
        <h1 className="text-lg font-bold text-slate-200">资产估值</h1>
        <p className="text-xs text-slate-500">贵便宜、证据质量与区间 · 不直接输出买卖点</p>
      </div>
      <div className="flex gap-1 overflow-x-auto pb-2" role="tablist" aria-label="资产估值子页">
        {VALUATION_TABS.map((tab) => (
          <button
            key={tab.id}
            role="tab"
            aria-selected={activeTab === tab.id}
            onClick={() => selectTab(tab.id)}
            className={`whitespace-nowrap rounded-lg px-3 py-1.5 text-xs transition-colors focus:outline-none focus:ring-1 focus:ring-indigo-400 ${
              activeTab === tab.id
                ? 'bg-indigo-600/20 text-indigo-400'
                : 'text-slate-500 hover:bg-slate-800 hover:text-slate-300'
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      <div role="tabpanel">
        {activeTab === 'overview' && (
          <OverviewPanel selectedSymbol={selectedSymbol} onSelectSymbol={selectSymbol} />
        )}
        {activeTab === 'coverage' && <CoveragePanel />}
        {activeTab === 'hypotheses' && <HypothesesPanel />}
        {activeTab === 'methods' && <MethodsPanel />}
      </div>
    </div>
  );
}
