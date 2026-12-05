'use client';

import { useState } from 'react';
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
import { PredictionMarketPanel } from '@/components/features/fundamental/PredictionMarketPanel';
import { EventReasoningPanel } from '@/components/features/fundamental/EventReasoningPanel';
import { CalendarPanel } from '@/components/features/fundamental/CalendarPanel';

const tabModules: Record<string, string> = {
  flow: 'flow',
  valuation: 'valuation',
  narrative: 'narrative',
  breadth: 'breadth',
  calendar: 'calendar',
  intermarket: 'intermarket',
};

const tabs = [
  { id: 'overview', label: '总览' },
  { id: 'onchain', label: '链上数据' },
  { id: 'macro', label: '宏观指标' },
  { id: 'prediction-market', label: '预测市场' },
  { id: 'event-reasoning', label: '事件推理' },
  { id: 'sentiment', label: '市场情绪' },
  { id: 'flow', label: '资金流向' },
  { id: 'web3', label: '聪明钱与持仓监控' },
  { id: 'valuation', label: '估值模型' },
  { id: 'narrative', label: '叙事分析' },
  { id: 'breadth', label: '市场广度' },
  { id: 'calendar', label: '经济日历' },
  { id: 'intermarket', label: '跨市场' },
];

export default function FundamentalPage() {
  const [activeTab, setActiveTab] = useState('overview');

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
        {activeTab === 'prediction-market' && <PredictionMarketPanel />}
        {activeTab === 'event-reasoning' && <EventReasoningPanel />}
        {activeTab === 'sentiment' && <SentimentPanel />}
        {activeTab === 'flow' && <FlowPanel />}
        {activeTab === 'web3' && <Web3Panel />}
        {activeTab === 'intermarket' && <IntermarketPanel />}
        {activeTab === 'breadth' && <BreadthPanel />}
        {activeTab === 'calendar' && <CalendarPanel />}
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
        {activeTab !== 'overview' && activeTab !== 'onchain' && activeTab !== 'macro' && activeTab !== 'sentiment' && activeTab !== 'flow' && activeTab !== 'valuation' && activeTab !== 'intermarket' && activeTab !== 'breadth' && activeTab !== 'calendar' && tabModules[activeTab] && (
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
