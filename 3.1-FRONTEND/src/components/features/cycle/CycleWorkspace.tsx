'use client';

// 周期工作台（P1：单入口四 Tab）
// 总览 / 曲线 = 62 契约 + 40 运行时只读；证据 = 62 契约原文；研究建议 = 40 现有面板
// 红线：零推断、零重算，不产方向票

import { useEffect, useState } from 'react';
import { CycleOverview } from './CycleOverview';
import { CycleCurves } from './CycleCurves';
import { CycleThinkingPanel } from './CycleThinkingPanel';
import { TheoryContractPanel } from '@/components/features/cycle-theory/TheoryContractPanel';

export type CycleTab = 'overview' | 'curves' | 'evidence' | 'research';

const TABS: { id: CycleTab; title: string; sub: string }[] = [
  { id: 'overview', title: '总览', sub: '相位 · 时间轴' },
  { id: 'curves', title: '曲线', sub: '实际 vs 投影' },
  { id: 'evidence', title: '证据', sub: '等级 · 门槛 · 争议' },
  { id: 'research', title: '研究建议', sub: '40 运行时' },
];

export function CycleWorkspace({ initialTab, currentYear }: { initialTab: CycleTab; currentYear: number }) {
  const [tab, setTab] = useState<CycleTab>(initialTab);

  // Tab 与 URL 同步，便于分享/回退；不触发导航与数据重取
  useEffect(() => {
    const url = new URL(window.location.href);
    if (url.searchParams.get('tab') !== tab) {
      url.searchParams.set('tab', tab);
      window.history.replaceState(null, '', url.toString());
    }
  }, [tab]);

  return (
    <div className="space-y-3">
      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        {TABS.map((item) => {
          const active = tab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => setTab(item.id)}
              className={`rounded-xl border px-3.5 py-2.5 text-left transition-colors ${
                active
                  ? 'border-indigo-500/55 bg-gradient-to-b from-indigo-500/12 to-indigo-500/[0.03]'
                  : 'border-slate-800 bg-slate-900/40 hover:border-slate-700'
              }`}
            >
              <span className={`text-[13px] font-semibold ${active ? 'text-indigo-200' : 'text-slate-300'}`}>
                {item.title}
              </span>
              <span className="mt-0.5 block text-[10px] text-slate-500">{item.sub}</span>
            </button>
          );
        })}
      </div>

      {tab === 'overview' && <CycleOverview currentYear={currentYear} />}
      {tab === 'curves' && <CycleCurves currentYear={currentYear} />}
      {tab === 'evidence' && <TheoryContractPanel />}
      {tab === 'research' && <CycleThinkingPanel />}
    </div>
  );
}

export default CycleWorkspace;
