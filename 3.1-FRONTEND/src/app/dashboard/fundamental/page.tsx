'use client';

import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import { ModuleDetail } from '@/components/features/fundamental/ModuleDetail';
import { FlowPanel } from '@/components/features/fundamental/FlowPanel';
import { OnchainPanel } from '@/components/features/fundamental/OnchainPanel';
import { MacroPanel } from '@/components/features/fundamental/MacroPanel';
import { SentimentPanel } from '@/components/features/fundamental/SentimentPanel';
import { ValuationPanel } from '@/components/features/fundamental/ValuationPanel';
import { OverviewPanel } from '@/components/features/fundamental/OverviewPanel';
import { IntermarketPanel } from '@/components/features/fundamental/IntermarketPanel';
import { BreadthPanel } from '@/components/features/fundamental/BreadthPanel';
import { Web3Panel } from '@/components/features/fundamental/Web3Panel';

const tabModules: Record<string, string> = {
  flow: 'flow',
  valuation: 'valuation',
  narrative: 'narrative',
  breadth: 'breadth',
  intermarket: 'intermarket',
};

const tabs = [
  { id: 'overview', label: '总览' },
  { id: 'onchain', label: '链上数据' },
  { id: 'macro', label: '宏观指标' },
  { id: 'sentiment', label: '市场情绪' },
  { id: 'flow', label: '资金流向' },
  { id: 'web3', label: '聪明钱与持仓监控' },
  { id: 'valuation', label: '估值模型' },
  { id: 'narrative', label: '叙事分析' },
  { id: 'breadth', label: '市场广度' },
  { id: 'intermarket', label: '跨市场' },
];

// 旧深链迁移（DESIGN-20261205 C-5）：经济日历/预测市场/事件推演已拆为一级模块。
const LEGACY_TAB_REDIRECT: Record<string, string> = {
  calendar: 'overview',
  'prediction-market': 'markets',
  'event-reasoning': 'reasoning',
};

export default function FundamentalPage() {
  const [activeTab, setActiveTab] = useState('overview');
  const router = useRouter();

  useEffect(() => {
    const requested = new URLSearchParams(window.location.search).get('tab');
    const target = requested ? LEGACY_TAB_REDIRECT[requested] : undefined;
    if (target) {
      router.replace(`/dashboard/calendar-events?tab=${target}`);
      return;
    }
    // 资产估值详情仅通过白名单 tab 打开旧链上面板；无参数/非法值仍停留在总览。
    if (requested && tabs.some(tab => tab.id === requested)) {
      setActiveTab(requested);
    }
  }, [router]);

  return (
    <div className="p-6 space-y-4">
      <div>
        <h1 className="text-lg font-bold text-slate-200">基本面分析</h1>
        <p className="text-xs text-slate-500">多维基本面评估系统</p>
      </div>
      <div className="flex gap-1 overflow-x-auto pb-2">
        {tabs.map(tab => (
          <button key={tab.id} onClick={() => setActiveTab(tab.id)}
            className={`px-3 py-1.5 rounded-lg text-xs whitespace-nowrap transition-colors ${activeTab === tab.id ? 'bg-indigo-600/20 text-indigo-400' : 'text-slate-500 hover:bg-slate-800 hover:text-slate-300'}`}>
            {tab.label}
          </button>
        ))}
      </div>
      <div>
        {activeTab === 'overview' && <OverviewPanel />}
        {activeTab === 'onchain' && <OnchainPanel />}
        {activeTab === 'macro' && <MacroPanel />}
        {activeTab === 'sentiment' && <SentimentPanel />}
        {activeTab === 'flow' && <FlowPanel />}
        {activeTab === 'web3' && <Web3Panel />}
        {activeTab === 'intermarket' && <IntermarketPanel />}
        {activeTab === 'breadth' && <BreadthPanel />}
        {activeTab === 'valuation' && (
          <div className="space-y-4">
            <ValuationPanel />
            <ModuleDetail
              key={activeTab}
              module={tabModules[activeTab]}
              title={tabs.find(t => t.id === activeTab)?.label || activeTab}
            />
          </div>
        )}
        {activeTab !== 'overview' && activeTab !== 'onchain' && activeTab !== 'macro' && activeTab !== 'sentiment' && activeTab !== 'flow' && activeTab !== 'web3' && activeTab !== 'valuation' && activeTab !== 'intermarket' && activeTab !== 'breadth' && tabModules[activeTab] && (
          <ModuleDetail
            key={activeTab}
            module={tabModules[activeTab]}
            title={tabs.find(t => t.id === activeTab)?.label || activeTab}
          />
        )}
      </div>
    </div>
  );
}
