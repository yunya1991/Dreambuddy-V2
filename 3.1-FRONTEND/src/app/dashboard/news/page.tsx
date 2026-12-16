'use client';

import { useState } from 'react';
import { HotNewsPanel } from '@/components/features/news/HotNewsPanel';
import { NewsArchivePanel } from '@/components/features/news/NewsArchivePanel';
import { NewsCoveragePanel } from '@/components/features/news/NewsCoveragePanel';
import {
  NewsSearchHeader,
  type NewsSearchMode,
  type NewsWindowKey,
} from '@/components/features/news/NewsSearchHeader';
import { NewsSmartAnswer, type NewsSmartRequest } from '@/components/features/news/NewsSmartAnswer';

const TABS = [
  { key: 'hot', label: '热点榜', hint: '24h 影响力榜与事件详情' },
  { key: 'archive', label: '历史检索', hint: '30 天结构化明细与分面筛选' },
  { key: 'coverage', label: '覆盖与质量', hint: '实体识别、29 事件准入与覆盖趋势' },
] as const;

type TabKey = (typeof TABS)[number]['key'];

export default function NewsPage() {
  const [tab, setTab] = useState<TabKey>('hot');
  const [keyword, setKeyword] = useState('');
  const [windowKey, setWindowKey] = useState<NewsWindowKey>('7d');
  const [mode, setMode] = useState<NewsSearchMode>('keyword');
  const [smartRequest, setSmartRequest] = useState<NewsSmartRequest | null>(null);

  // 关键词检索 → 交给历史检索 Tab（顶部条件即唯一筛选入口）；
  // 智能问答 → 结果就近展示在搜索栏下方，不打断当前 Tab。
  function handleSubmit() {
    if (mode === 'smart') {
      setSmartRequest({
        keyword,
        window: windowKey,
        seq: (smartRequest?.seq ?? 0) + 1,
      });
      return;
    }
    setSmartRequest(null);
    setTab('archive');
  }

  const activeTab = TABS.find((item) => item.key === tab);

  return (
    <div className="space-y-4 p-6">
      <div>
        <h1 className="text-lg font-bold text-slate-200">新闻监控</h1>
        <p className="text-xs text-slate-500">
          热点影响 · 30天检索 · 实体/地区/预期差 · 29事件质量与资产先验（描述性信息，非价格预测）
        </p>
      </div>

      <NewsSearchHeader
        keyword={keyword}
        windowKey={windowKey}
        mode={mode}
        onKeywordChange={setKeyword}
        onWindowChange={setWindowKey}
        onModeChange={setMode}
        onSubmit={handleSubmit}
        onClear={() => {
          setKeyword('');
          setSmartRequest(null);
        }}
      />

      <NewsSmartAnswer request={smartRequest} onClose={() => setSmartRequest(null)} />

      <div className="flex flex-wrap items-center gap-1 border-b border-gray-700/30">
        {TABS.map((item) => (
          <button
            key={item.key}
            type="button"
            aria-pressed={tab === item.key}
            title={item.hint}
            onClick={() => setTab(item.key)}
            className={`-mb-px border-b-2 px-3 py-1.5 text-xs ${
              tab === item.key
                ? 'border-indigo-500 text-indigo-300'
                : 'border-transparent text-slate-500 hover:text-slate-300'
            }`}
          >
            {item.label}
          </button>
        ))}
        {activeTab && <span className="ml-2 text-[10px] text-slate-600">{activeTab.hint}</span>}
      </div>

      {tab === 'hot' && <HotNewsPanel />}
      {tab === 'archive' && <NewsArchivePanel keyword={keyword} windowKey={windowKey} />}
      {tab === 'coverage' && <NewsCoveragePanel />}
    </div>
  );
}
