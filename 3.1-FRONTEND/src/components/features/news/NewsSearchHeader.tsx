'use client';

import type { FormEvent } from 'react';
import { V3Card, IconSearch, IconClose } from '@/components';

export type NewsWindowKey = '24h' | '7d' | '30d';
export type NewsSearchMode = 'keyword' | 'smart';

export const NEWS_WINDOWS: { key: NewsWindowKey; label: string }[] = [
  { key: '24h', label: '24小时' },
  { key: '7d', label: '7天' },
  { key: '30d', label: '30天' },
];

const MODES: { key: NewsSearchMode; label: string; hint: string }[] = [
  { key: 'keyword', label: '关键词检索', hint: '结构化明细：按关键词过滤历史新闻' },
  { key: 'smart', label: '智能问答', hint: '自然语言：走 L1 路由，可直接回答或列出结果' },
];

type Props = {
  keyword: string;
  windowKey: NewsWindowKey;
  mode: NewsSearchMode;
  onKeywordChange: (value: string) => void;
  onWindowChange: (value: NewsWindowKey) => void;
  onModeChange: (value: NewsSearchMode) => void;
  onSubmit: () => void;
  onClear: () => void;
};

/**
 * 新闻页顶部常驻统一搜索栏：关键词/时间窗口/检索模式三件套只在这里维护，
 * 下方各 Tab 只消费结果，避免出现多套互不一致的筛选入口。
 */
export function NewsSearchHeader({
  keyword,
  windowKey,
  mode,
  onKeywordChange,
  onWindowChange,
  onModeChange,
  onSubmit,
  onClear,
}: Props) {
  function handleSubmit(event?: FormEvent) {
    event?.preventDefault();
    onSubmit();
  }

  const activeHint = MODES.find((item) => item.key === mode)?.hint;

  return (
    <V3Card padding="md">
      <form onSubmit={handleSubmit} className="space-y-2">
        <div className="flex items-center gap-2">
          <div className="relative flex-1">
            <IconSearch className="absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-600" />
            <input
              type="text"
              aria-label="新闻搜索"
              value={keyword}
              onChange={(event) => onKeywordChange(event.target.value)}
              placeholder="搜索新闻：关键词如 以太坊 / 美联储 / CPI，或整句提问如 最近有哪些加密监管新闻"
              className="w-full rounded-lg border border-slate-700/50 bg-slate-900/50 py-1.5 pl-8 pr-8 text-xs text-slate-200 placeholder-slate-600 focus:border-indigo-500/50 focus:outline-none"
            />
            {keyword && (
              <button
                type="button"
                aria-label="清空关键词"
                onClick={onClear}
                className="absolute right-2 top-1/2 flex h-4 w-4 -translate-y-1/2 items-center justify-center rounded-full text-slate-500 hover:bg-slate-700/50 hover:text-slate-200"
              >
                <IconClose className="h-3 w-3" />
              </button>
            )}
          </div>
          <button
            type="submit"
            className="rounded-lg bg-indigo-600/20 px-3 py-1.5 text-xs text-indigo-400 hover:bg-indigo-600/30"
          >
            搜索
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[10px] text-slate-500">窗口</span>
          {NEWS_WINDOWS.map((item) => (
            <button
              key={item.key}
              type="button"
              aria-pressed={windowKey === item.key}
              onClick={() => onWindowChange(item.key)}
              className={`rounded px-2 py-0.5 text-[10px] ${
                windowKey === item.key
                  ? 'bg-indigo-600/20 text-indigo-300'
                  : 'text-slate-500 hover:text-slate-300'
              }`}
            >
              {item.label}
            </button>
          ))}
          <span className="mx-1 h-3 w-px bg-slate-700" />
          {MODES.map((item) => (
            <button
              key={item.key}
              type="button"
              aria-pressed={mode === item.key}
              onClick={() => onModeChange(item.key)}
              className={`rounded px-2 py-0.5 text-[10px] ${
                mode === item.key ? 'bg-indigo-600/20 text-indigo-300' : 'text-slate-500 hover:text-slate-300'
              }`}
            >
              {item.label}
            </button>
          ))}
          {activeHint && <span className="text-[10px] text-slate-600">{activeHint}</span>}
        </div>
      </form>
    </V3Card>
  );
}
