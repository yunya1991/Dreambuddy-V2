'use client';

import { Fragment, useEffect, useMemo, useState } from 'react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { V3Badge, V3Card, IconSearch, IconClose } from '@/components';
import { queryKey } from '@/lib/query-keys';
import { NewsEventDetails } from './NewsEventDetails';
import { NewsTimestamp } from './NewsTimestamp';
import {
  EVENT_CLASS_LABELS,
  FILTER_REASON_LABELS,
  event29Label,
  fmtImportance,
  fmtPct,
  itemEventClass,
  itemRegions,
  itemSymbols,
  itemTimestamp,
  levelVariant,
  safeHttpUrl,
  sentimentClass,
  topicLabel,
  type NewsItemsResponse,
} from './news-types';

const WINDOWS = [
  { value: '24h', label: '24小时' },
  { value: '7d', label: '7天' },
  { value: '30d', label: '30天' },
] as const;

const PAGE_SIZE = 20;
const MIN_IMPORTANCE = ['', '50', '70', '85'];

type Filters = {
  window: string;
  q: string;
  topic: string;
  asset_class: string;
  event_class: string;
  region: string;
  sentiment: string;
  min_importance: string;
};

const INITIAL_FILTERS: Filters = {
  window: '7d',
  q: '',
  topic: '',
  asset_class: '',
  event_class: '',
  region: '',
  sentiment: '',
  min_importance: '',
};

async function fetchNewsItems(params: Record<string, string | number>): Promise<NewsItemsResponse> {
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value !== '' && value !== undefined && value !== null) search.set(key, String(value));
  });
  const response = await fetch(`/api/fundamental/news/items?${search.toString()}`, { cache: 'no-store' });
  const payload = (await response.json()) as NewsItemsResponse;
  if (!response.ok) throw new Error(payload.error || `HTTP ${response.status}`);
  return payload;
}

function FacetSelect({
  label,
  value,
  onChange,
  options,
  allLabel = '全部',
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: Array<[string, number]>;
  allLabel?: string;
}) {
  return (
    <label className="flex items-center gap-1 text-[10px] text-slate-500">
      <span className="shrink-0">{label}</span>
      <select
        aria-label={`${label}筛选`}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="max-w-[150px] rounded border border-slate-700/50 bg-slate-900/70 px-1.5 py-1 text-[11px] text-slate-300 focus:border-indigo-500/50 focus:outline-none"
      >
        <option value="">{allLabel}</option>
        {options.map(([key, count]) => (
          <option key={key} value={key}>{key} ({count})</option>
        ))}
      </select>
    </label>
  );
}

export function NewsArchivePanel() {
  const [draftKeyword, setDraftKeyword] = useState('');
  const [filters, setFilters] = useState<Filters>(INITIAL_FILTERS);
  const [offset, setOffset] = useState(0);
  const [openId, setOpenId] = useState<string | null>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      const keyword = draftKeyword.trim();
      setFilters((current) => (current.q === keyword ? current : { ...current, q: keyword }));
      setOffset(0);
    }, 350);
    return () => window.clearTimeout(timer);
  }, [draftKeyword]);

  const params = useMemo<Record<string, string | number>>(() => ({
    ...filters,
    limit: PAGE_SIZE,
    offset,
    enrich29: 1,
  }), [filters, offset]);

  const query = useQuery({
    queryKey: queryKey('fundamental', 'news-items', params),
    queryFn: () => fetchNewsItems(params),
    placeholderData: keepPreviousData,
    staleTime: 15_000,
    retry: 1,
  });

  const data = query.data;
  const items = data?.items ?? [];
  const matched = data?.matched ?? 0;
  const page = Math.floor(offset / PAGE_SIZE) + 1;
  const totalPages = Math.max(1, Math.ceil(matched / PAGE_SIZE));
  const hasFilters = Object.entries(filters).some(([key, value]) => key !== 'window' && value !== '');

  function updateFilter<K extends keyof Filters>(key: K, value: Filters[K]) {
    setFilters((current) => ({ ...current, [key]: value }));
    setOffset(0);
    setOpenId(null);
  }

  function reset() {
    setDraftKeyword('');
    setFilters(INITIAL_FILTERS);
    setOffset(0);
    setOpenId(null);
  }

  return (
    <V3Card padding="none" className="overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-gray-700/30 px-4 py-3">
        <div className="flex items-center gap-2">
          <h3 className="text-sm font-semibold text-slate-200">历史明细 · 多维检索</h3>
          <V3Badge variant="default" label={`${data?.window_h ?? (filters.window === '30d' ? 720 : filters.window === '7d' ? 168 : 24)}h`} />
          {data?.source && <V3Badge variant="info" label={data.source === 'news_digest' ? '30天摘要库' : '24h热榜'} />}
        </div>
        <span className="text-[10px] text-slate-500">
          {query.isFetching ? '查询中…' : `命中 ${matched} 条 · 扫描 ${data?.scanned ?? '--'} 条`}
        </span>
      </div>

      <div className="space-y-2 border-b border-gray-700/20 px-4 py-3">
        <div className="flex items-center gap-2">
          <div className="relative flex-1">
            <IconSearch className="absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-600" />
            <input
              value={draftKeyword}
              onChange={(event) => setDraftKeyword(event.target.value)}
              placeholder="搜索标题、主体、事件类型、实体名称或代码…"
              className="w-full rounded-lg border border-slate-700/50 bg-slate-900/50 py-1.5 pl-8 pr-8 text-xs text-slate-200 placeholder-slate-600 focus:border-indigo-500/50 focus:outline-none"
            />
            {draftKeyword && (
              <button
                type="button"
                aria-label="清空关键词"
                onClick={() => setDraftKeyword('')}
                className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-500 hover:text-slate-200"
              >
                <IconClose className="h-3 w-3" />
              </button>
            )}
          </div>
          <button onClick={() => void query.refetch()} disabled={query.isFetching} className="rounded-lg bg-slate-800 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-700 disabled:opacity-50">
            刷新
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <span className="mr-1 text-[10px] text-slate-500">窗口</span>
          {WINDOWS.map((window) => (
            <button
              key={window.value}
              onClick={() => updateFilter('window', window.value)}
              className={`rounded px-2 py-0.5 text-[10px] ${filters.window === window.value ? 'bg-indigo-600/20 text-indigo-300' : 'text-slate-500 hover:text-slate-300'}`}
            >
              {window.label}
            </button>
          ))}
          <span className="mx-1 h-3 w-px bg-slate-700" />
          <FacetSelect label="主题" value={filters.topic} onChange={(value) => updateFilter('topic', value)} options={Object.entries(data?.facets?.topics ?? {}).sort((a, b) => b[1] - a[1])} />
          <FacetSelect label="资产" value={filters.asset_class} onChange={(value) => updateFilter('asset_class', value)} options={Object.entries(data?.facets?.asset_class ?? {}).sort((a, b) => b[1] - a[1])} />
          <FacetSelect label="事件" value={filters.event_class} onChange={(value) => updateFilter('event_class', value)} options={Object.entries(data?.facets?.event_class ?? {}).sort((a, b) => b[1] - a[1])} />
          <FacetSelect label="地区" value={filters.region} onChange={(value) => updateFilter('region', value)} options={Object.entries(data?.facets?.region ?? {}).sort((a, b) => b[1] - a[1])} />
          <FacetSelect label="情绪" value={filters.sentiment} onChange={(value) => updateFilter('sentiment', value)} options={Object.entries(data?.facets?.sentiment ?? {}).sort((a, b) => b[1] - a[1])} />
          <label className="flex items-center gap-1 text-[10px] text-slate-500">
            <span>影响≥</span>
            <select aria-label="最低影响度筛选" value={filters.min_importance} onChange={(event) => updateFilter('min_importance', event.target.value)} className="rounded border border-slate-700/50 bg-slate-900/70 px-1.5 py-1 text-[11px] text-slate-300 focus:outline-none">
              {MIN_IMPORTANCE.map((value) => <option key={value || 'all'} value={value}>{value || '不限'}</option>)}
            </select>
          </label>
          {hasFilters && <button onClick={reset} className="text-[10px] text-indigo-400 hover:text-indigo-300">清空筛选</button>}
        </div>
      </div>

      {data?.coverage_note && (
        <div className="border-b border-amber-500/10 bg-amber-500/5 px-4 py-1.5 text-[10px] text-amber-400/80">
          {data.coverage_note}
        </div>
      )}
      {query.isError && (
        <div className="m-3 rounded-lg border border-rose-500/20 bg-rose-900/10 px-3 py-2 text-xs text-rose-400">
          明细查询失败：{(query.error as Error).message}。热点榜仍可使用。
          <button onClick={() => void query.refetch()} className="ml-2 text-rose-300 underline">重试</button>
        </div>
      )}

      <div className="hidden px-4 md:block">
        <table className="w-full text-xs">
          <thead>
            <tr className="border-b border-gray-700/30 text-[10px] text-slate-500">
              <th className="w-8 py-1.5 text-left font-normal">#</th>
              <th className="py-1.5 text-left font-normal">标题 / 主体 / 实体</th>
              <th className="w-32 py-1.5 text-left font-normal">分类 / 地区</th>
              <th className="w-32 py-1.5 text-left font-normal">29 事件 / 准入</th>
              <th className="w-28 py-1.5 text-left font-normal">情绪 / 置信</th>
              <th className="w-16 py-1.5 text-right font-normal">影响度</th>
              <th className="w-24 py-1.5 text-right font-normal">时间</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item, index) => {
              const key = item.event_id || item.id || `${itemTimestamp(item)}-${index}`;
              const expanded = openId === key;
              const href = safeHttpUrl(item.source_url);
              const actors = Array.from(new Set([item.tags?.actor, item.event29?.actor].filter(Boolean)));
              return (
                <Fragment key={key}>
                  <tr className="cursor-pointer border-b border-gray-800/40 hover:bg-slate-800/30" onClick={() => setOpenId(expanded ? null : key)}>
                    <td className="py-1.5 text-slate-600">{offset + index + 1}</td>
                    <td className="py-1.5 pr-2">
                      {href ? (
                        <a href={href} target="_blank" rel="noopener noreferrer" onClick={(event) => event.stopPropagation()} className="line-clamp-1 text-slate-200 hover:text-indigo-400 hover:underline">
                          {item.title_short || item.title}
                        </a>
                      ) : <span className="line-clamp-1 text-slate-200">{item.title_short || item.title}</span>}
                      <div className="mt-0.5 flex flex-wrap gap-1 text-[10px] text-slate-500">
                        {actors.map((actor) => <span key={actor} className="text-slate-400">{actor}</span>)}
                        {itemSymbols(item).slice(0, 4).map((symbol) => <span key={symbol} className="text-indigo-300/80">{symbol}</span>)}
                        <span>{item.origin || '--'}</span>
                      </div>
                    </td>
                    <td className="py-1.5 text-[10px] text-slate-500">
                      <div>{topicLabel(item.topic)} · {EVENT_CLASS_LABELS[itemEventClass(item)] || itemEventClass(item)}</div>
                      <div>{itemRegions(item).join(' / ') || '--'} · {item.scope || 'scope--'}</div>
                    </td>
                    <td className="py-1.5 text-[10px]">
                      <div className="text-slate-300">{event29Label(item.event29?.event_type_29)}</div>
                      <div className={item.event29?.needs_review ? 'text-amber-500/80' : item.event29?.passes_news_filter ? 'text-slate-500' : 'text-slate-600'}>
                        {item.event29?.needs_review
                          ? '分类待复核 · 方向抑制'
                          : FILTER_REASON_LABELS[item.event29?.filter_reason || ''] || (item.event29 ? '未评估' : '画像不可用')}
                      </div>
                    </td>
                    <td className="py-1.5 text-[10px]">
                      <div className={sentimentClass(item.sentiment?.label)}>{item.sentiment?.label ?? '未知'} {typeof item.sentiment?.score === 'number' ? item.sentiment.score.toFixed(2) : '--'}</div>
                      <div className="text-slate-600">置信 {fmtPct(item.sentiment?.confidence)}</div>
                    </td>
                    <td className="py-1.5 text-right"><V3Badge variant={levelVariant(item.importance)} label={fmtImportance(item.importance)} /></td>
                    <td className="py-1.5 text-right text-[10px] text-slate-500" title={itemTimestamp(item)}>
                      <span className="mr-1"><NewsTimestamp iso={itemTimestamp(item)} /></span>
                      <button
                        onClick={(event) => {
                          event.stopPropagation();
                          setOpenId(expanded ? null : key);
                        }}
                        className="text-indigo-400 hover:text-indigo-300"
                        aria-label={`${expanded ? '收起' : '展开'}新闻详情：${item.title}`}
                      >
                        {expanded ? '收起' : '详情'}
                      </button>
                    </td>
                  </tr>
                  {expanded && (
                    <tr className="bg-slate-800/20">
                      <td />
                      <td colSpan={6} className="py-2 pr-2"><NewsEventDetails item={item} /></td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>

      <div className="space-y-1.5 px-4 py-2 md:hidden">
        {items.map((item, index) => {
          const key = item.event_id || item.id || `${itemTimestamp(item)}-m-${index}`;
          const expanded = openId === key;
          return (
            <div key={key} className="rounded-lg bg-slate-800/30 p-2.5">
              <div className="flex justify-between gap-2 text-[10px] text-slate-500">
                <span>{topicLabel(item.topic)} · {itemRegions(item).join('/') || '--'}</span>
                <V3Badge variant={levelVariant(item.importance)} label={fmtImportance(item.importance)} />
              </div>
              <div className="mt-1 text-xs text-slate-200">{item.title}</div>
              <div className="mt-1 flex items-center justify-between text-[10px] text-slate-500">
                <span className={sentimentClass(item.sentiment?.label)}>{item.sentiment?.label ?? '未知'} · <NewsTimestamp iso={itemTimestamp(item)} /></span>
                <button onClick={() => setOpenId(expanded ? null : key)} className="text-indigo-400">{expanded ? '收起' : '详情'}</button>
              </div>
              {expanded && <div className="mt-2"><NewsEventDetails item={item} /></div>}
            </div>
          );
        })}
      </div>

      {items.length === 0 && !query.isLoading && !query.isError && (
        <div className="px-4 py-10 text-center text-xs text-slate-500">
          当前筛选条件下没有新闻。可放宽时间窗口、降低影响度或清空筛选。
        </div>
      )}
      {query.isLoading && <div className="px-4 py-10 text-center text-xs text-slate-500">正在检索新闻明细与29事件画像…</div>}

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-gray-700/20 px-4 py-2 text-[10px] text-slate-500">
        <span>
          第 {page}/{totalPages} 页 · 每页 {PAGE_SIZE} 条 · 分面计数已排除当前维度自身筛选
          {data?.event29?.available === false ? ' · 29画像降级，不影响新闻查询' : ''}
        </span>
        <div className="flex items-center gap-2">
          <button
            disabled={offset === 0 || query.isFetching}
            onClick={() => { setOffset(Math.max(0, offset - PAGE_SIZE)); setOpenId(null); }}
            className="rounded bg-slate-800 px-2.5 py-1 text-slate-300 disabled:opacity-40"
          >上一页</button>
          <button
            disabled={!data?.has_more || query.isFetching}
            onClick={() => { setOffset(offset + PAGE_SIZE); setOpenId(null); }}
            className="rounded bg-slate-800 px-2.5 py-1 text-slate-300 disabled:opacity-40"
          >下一页</button>
        </div>
      </div>
    </V3Card>
  );
}
