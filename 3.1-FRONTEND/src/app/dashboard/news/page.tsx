'use client';

import { HotNewsPanel } from '@/components/features/news/HotNewsPanel';
import { NewsSearchBar } from '@/components/features/news/NewsSearchBar';
import { NewsArchivePanel } from '@/components/features/news/NewsArchivePanel';
import { NewsCoveragePanel } from '@/components/features/news/NewsCoveragePanel';

export default function NewsPage() {
  return (
    <div className="p-6 space-y-4">
      <div>
        <h1 className="text-lg font-bold text-slate-200">新闻监控</h1>
        <p className="text-xs text-slate-500">
          热点影响 · 30天检索 · 实体/地区/预期差 · 29事件质量与资产先验（描述性信息，非价格预测）
        </p>
      </div>
      <HotNewsPanel />
      <NewsArchivePanel />
      <NewsCoveragePanel />
      <NewsSearchBar />
    </div>
  );
}
