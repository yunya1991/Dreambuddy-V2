'use client';

// 周期工作台（单入口六 Tab）
// 总览 / 四周期嵌套理论（三子页：四周期曲线 · 周期嵌套系统 · 引擎输出）/ 类比推演 / 太阳黑子（双子页）/ 证据 / 研究建议
// 红线：零推断、零重算，不产方向票；太阳黑子为独立产物 + 独立路由；类比推演只作历史比较描述
// 2026-12-21：「资产配额」Tab 点击无内容且信息已被总览 + 引擎输出覆盖，从导航移除（组件保留不删）

import { useEffect, useState } from 'react';
import { CycleOverview } from './CycleOverview';
import { CycleCurves } from './CycleCurves';
import { CycleNestingSystem } from './CycleNestingSystem';
import { CycleForecast } from './CycleForecast';
import { CycleAnalog } from './CycleAnalog';
import { CycleSolar } from './CycleSolar';
import { CycleThinkingPanel } from './CycleThinkingPanel';
import { TheoryContractPanel } from '@/components/features/cycle-theory/TheoryContractPanel';

export type CycleTab = 'overview' | 'curves' | 'analog' | 'solar' | 'evidence' | 'research';
export type CycleSub = 'curves' | 'nesting' | 'engine' | 'real' | 'compare';

const TABS: { id: CycleTab; title: string; sub: string }[] = [
  { id: 'overview', title: '总览', sub: '相位 · 时间轴' },
  { id: 'curves', title: '四周期嵌套理论', sub: '四周期 · 嵌套 · 引擎' },
  { id: 'analog', title: '类比推演', sub: '倾斜 · 案例 · 时间线' },
  { id: 'solar', title: '太阳黑子', sub: 'SSN · 官方预测对照' },
  { id: 'evidence', title: '证据', sub: '等级 · 门槛 · 争议' },
  { id: 'research', title: '研究建议', sub: '40 运行时' },
];

const SUBS: Record<'curves' | 'solar', { id: CycleSub; title: string; sub: string }[]> = {
  curves: [
    { id: 'curves', title: '四周期曲线', sub: '理论 · 实际 · 偏差 · 预期窗口' },
    { id: 'nesting', title: '周期嵌套系统', sub: '相位 · 共位 · 约束 · 双口径' },
    { id: 'engine', title: '引擎输出', sub: '能力 · 窗口 · 映射 · 配比' },
  ],
  solar: [
    { id: 'real', title: '真实数据 · 周期与预测', sub: 'A0 · A1–A4' },
    { id: 'compare', title: '与经济四周期对比', sub: 'C1–C4 · 预注册证伪' },
  ],
};

function defaultSub(tab: CycleTab): CycleSub {
  if (tab === 'solar') return 'real';
  return 'curves';
}

export function CycleWorkspace({ initialTab, currentYear }: { initialTab: CycleTab; currentYear: number }) {
  const [tab, setTab] = useState<CycleTab>(initialTab);
  const [sub, setSub] = useState<CycleSub>(defaultSub(initialTab));

  // Tab / 子页与 URL 同步，便于分享/回退；不触发导航与数据重取
  useEffect(() => {
    const url = new URL(window.location.href);
    if (url.searchParams.get('tab') !== tab) {
      url.searchParams.set('tab', tab);
    }
    if (tab === 'curves' || tab === 'solar') {
      if (url.searchParams.get('sub') !== sub) url.searchParams.set('sub', sub);
    } else if (url.searchParams.has('sub')) {
      url.searchParams.delete('sub');
    }
    window.history.replaceState(null, '', url.toString());
  }, [tab, sub]);

  // 深链：?tab=solar&sub=compare / ?sub=nesting|engine / #compare / #nesting / #engine
  useEffect(() => {
    const url = new URL(window.location.href);
    const hash = window.location.hash.replace('#', '');
    const querySub = url.searchParams.get('sub');
    if (querySub === 'nesting' || hash === 'nesting') {
      setTab('curves');
      setSub('nesting');
    } else if (querySub === 'engine' || hash === 'engine') {
      setTab('curves');
      setSub('engine');
    } else if (querySub === 'compare' || hash === 'compare') {
      setTab('solar');
      setSub('compare');
    }
  }, []);

  const changeTab = (next: CycleTab) => {
    setTab(next);
    setSub(defaultSub(next));
  };

  const subTabs = tab === 'curves' || tab === 'solar' ? SUBS[tab] : null;

  return (
    <div className="space-y-3">
      <div className="grid gap-2 sm:grid-cols-3 lg:grid-cols-6">
        {TABS.map((item) => {
          const active = tab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => changeTab(item.id)}
              aria-pressed={active}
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

      {subTabs ? (
        <>
          <div className="flex flex-wrap gap-1.5">
            {subTabs.map((item) => {
              const active = sub === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setSub(item.id)}
                  aria-pressed={active}
                  className={`rounded-lg border px-2.5 py-1.5 text-left transition-colors ${
                    active
                      ? 'border-sky-500/55 bg-sky-500/10'
                      : 'border-slate-800 bg-slate-900/40 hover:border-slate-700'
                  }`}
                >
                  <span className={`text-[11.5px] font-semibold ${active ? 'text-sky-200' : 'text-slate-300'}`}>
                    {item.title}
                  </span>
                  <span className="ml-1.5 text-[9.5px] text-slate-500">{item.sub}</span>
                </button>
              );
            })}
          </div>
          {tab === 'curves' ? (
            sub === 'nesting' ? (
              <CycleNestingSystem />
            ) : sub === 'engine' ? (
              <CycleForecast />
            ) : (
              <CycleCurves currentYear={currentYear} />
            )
          ) : (
            <CycleSolar sub={sub === 'compare' ? 'compare' : 'real'} />
          )}
        </>
      ) : null}

      {tab === 'overview' && <CycleOverview currentYear={currentYear} />}
      {tab === 'analog' && <CycleAnalog />}
      {tab === 'evidence' && <TheoryContractPanel />}
      {tab === 'research' && (
        <CycleThinkingPanel
          onOpenEngine={() => {
            setTab('curves');
            setSub('engine');
          }}
        />
      )}
    </div>
  );
}

export default CycleWorkspace;
