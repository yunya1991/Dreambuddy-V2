'use client';

import { Fragment, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { V3Card, V3Badge } from '@/components';
import { queryKey, queryStaleTime } from '@/lib/query-keys';
import { fetchModuleSnapshot } from '../fundamental/ModuleDetail';
import { NewsEventDetails } from './NewsEventDetails';
import { NewsTimestamp } from './NewsTimestamp';
import {
  EVENT_CLASS_LABELS,
  FILTER_REASON_LABELS,
  REVIEW_REASON_LABELS,
  event29Label,
  fmtImportance,
  fmtPct,
  itemAssetClasses,
  itemEventClass,
  itemRegions,
  itemSymbols,
  itemTimestamp,
  levelVariant,
  safeHttpUrl,
  sentimentClass,
  topicLabel,
  type GateState29,
  type HotNewsSummary,
  type NewsItem,
  type ThemeCluster,
} from './news-types';

const ASSET_FILTERS = ['equity_us', 'equity_cn', 'equity_hk', 'crypto', 'commodity', 'fx', 'rates', 'index', 'macro'];

function asItems(value: unknown): NewsItem[] {
  if (!Array.isArray(value)) return [];
  return value.filter(
    (item): item is NewsItem =>
      !!item && typeof item === 'object' && typeof (item as NewsItem).title === 'string',
  );
}

function asClusters(value: unknown): ThemeCluster[] {
  if (!Array.isArray(value)) return [];
  return value.filter(
    (item): item is ThemeCluster =>
      !!item && typeof item === 'object' && typeof (item as ThemeCluster).topic === 'string',
  );
}

function asSummary(value: unknown): HotNewsSummary {
  return value && typeof value === 'object' ? (value as HotNewsSummary) : {};
}

function TitleCell({ item }: { item: NewsItem }) {
  const text = item.title_short || item.title;
  const href = safeHttpUrl(item.source_url);
  if (href) {
    return (
      <a
        href={href}
        target="_blank"
        rel="noopener noreferrer"
        className="text-slate-200 hover:text-indigo-400 hover:underline"
        onClick={(event) => event.stopPropagation()}
      >
        {text}
      </a>
    );
  }
  return <span className="text-slate-200">{text}</span>;
}

function EntityBadges({ item }: { item: NewsItem }) {
  const symbols = itemSymbols(item);
  const shown = symbols.slice(0, 3);
  const regions = itemRegions(item);
  const eventClass = itemEventClass(item);
  return (
    <div className="mt-0.5 flex flex-wrap items-center gap-1">
      {shown.map((symbol) => (
        <span key={symbol} className="rounded bg-indigo-500/15 px-1 py-0.5 text-[10px] leading-none text-indigo-300">
          {symbol}
        </span>
      ))}
      {symbols.length > shown.length && <span className="text-[10px] text-slate-500">+{symbols.length - shown.length}</span>}
      {regions.slice(0, 3).map((region) => (
        <span key={region} className="rounded bg-slate-700/30 px-1 py-0.5 text-[10px] leading-none text-slate-500">
          {region}
        </span>
      ))}
      <span className="rounded bg-slate-700/40 px-1 py-0.5 text-[10px] leading-none text-slate-400">
        {EVENT_CLASS_LABELS[eventClass] ?? eventClass}
      </span>
    </div>
  );
}

function Event29Cell({ item }: { item: NewsItem }) {
  const event = item.event29;
  if (!event) return <span className="text-slate-600">--</span>;
  const variant = event.passes_news_filter ? (event.tighten_only ? 'warning' : 'info') : 'default';
  return (
    <div className="space-y-0.5" title={FILTER_REASON_LABELS[event.filter_reason || ''] || event.filter_reason || ''}>
      <p className="text-[11px] text-slate-300">
        {event29Label(event.event_type_29)}
        {event.needs_review && <span className="ml-1 text-amber-500/80" title={(event.review_reasons ?? []).map((reason) => REVIEW_REASON_LABELS[reason] || reason).join('；')}>待复核</span>}
      </p>
      <V3Badge
        variant={event.needs_review ? 'warning' : variant}
        label={event.needs_review ? '分类待复核' : FILTER_REASON_LABELS[event.filter_reason || ''] || '未评估'}
      />
    </div>
  );
}

function GateStrip({ gate }: { gate?: GateState29 | null }) {
  if (!gate) return null;
  if (!gate.available) {
    return <span className="text-[10px] text-slate-600">29 门禁状态不可用（不影响新闻）</span>;
  }
  return (
    <span className={gate.stale ? 'text-[10px] text-amber-500/80' : 'text-[10px] text-slate-500'}>
      29 最近门禁：{gate.state || '--'} · <NewsTimestamp iso={gate.updated_at} />
      {gate.stale ? ' · 状态已过期，仅作历史参考' : ''}
    </span>
  );
}

export function HotNewsPanel() {
  const [openId, setOpenId] = useState<string | null>(null);
  const [assetFilter, setAssetFilter] = useState('all');
  const [regionFilter, setRegionFilter] = useState('all');
  const [showAll, setShowAll] = useState(false);
  const { data, isFetching, isError, error, refetch } = useQuery({
    queryKey: queryKey('fundamental', 'module-snapshot', { module: 'news' }),
    queryFn: () => fetchModuleSnapshot('news'),
    staleTime: queryStaleTime('fundamental'),
  });

  const breakdown = data?.metrics?.breakdown ?? {};
  const allItems = useMemo(() => {
    const full = asItems(breakdown.hot_news_items);
    return full.length > 0 ? full : asItems(breakdown.hot_news_top10);
  }, [breakdown.hot_news_items, breakdown.hot_news_top10]);
  const clusters = asClusters(breakdown.theme_clusters);
  const summary = asSummary(breakdown.hot_news_summary);
  const gate = (breakdown.event29 as { gate?: GateState29 } | undefined)?.gate;

  const regionOptions = useMemo(() => {
    const counts = new Map<string, number>();
    allItems.forEach((item) => itemRegions(item).forEach((region) => counts.set(region, (counts.get(region) ?? 0) + 1)));
    return Array.from(counts.entries()).sort((a, b) => b[1] - a[1]).slice(0, 8);
  }, [allItems]);

  const visible = allItems.filter((item) => {
    if (assetFilter !== 'all' && !itemAssetClasses(item).includes(assetFilter)) return false;
    if (regionFilter !== 'all' && !itemRegions(item).includes(regionFilter)) return false;
    return true;
  });
  const displayed = showAll ? visible : visible.slice(0, 10);
  const top3 = visible.slice(0, 3);
  const loading = isFetching && !data;
  const errorMsg = isError ? ((error as Error | null)?.message ?? '获取数据失败') : null;

  if (loading) {
    return (
      <V3Card padding="md">
        <p className="text-sm text-slate-500">加载新闻影响力榜与事件画像中…</p>
      </V3Card>
    );
  }

  if (errorMsg && !data) {
    return (
      <V3Card padding="md">
        <div className="flex items-center justify-between gap-3">
          <p className="text-sm text-rose-400">新闻影响力榜加载失败：{errorMsg}</p>
          <button onClick={() => void refetch()} className="rounded-lg bg-indigo-600/20 px-3 py-1.5 text-xs text-indigo-400 hover:bg-indigo-600/30">
            重试
          </button>
        </div>
      </V3Card>
    );
  }

  if (allItems.length === 0) {
    return (
      <V3Card padding="md">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <p className="text-sm font-semibold text-slate-200">热点雷达 · 新闻影响力榜</p>
            <p className="mt-0.5 text-[10px] text-slate-500">近 24h 暂无可评分热点（39 语义流未产出或模型不可用）</p>
          </div>
          <button onClick={() => void refetch()} disabled={isFetching} className="rounded-lg bg-slate-800 px-3 py-1.5 text-xs text-slate-400 hover:bg-slate-700 disabled:opacity-50">
            {isFetching ? '刷新中…' : '刷新'}
          </button>
        </div>
      </V3Card>
    );
  }

  return (
    <V3Card padding="none" className="overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-gray-700/30 px-4 py-3">
        <div className="flex items-center gap-2">
          <h3 className="text-sm font-semibold text-slate-200">热点雷达 · 新闻影响力榜</h3>
          <V3Badge variant="info" label={`${summary.window_h ?? 24}h · ${allItems.length}条`} />
          {summary.degraded && <V3Badge variant="warning" label="降级" />}
        </div>
        <span className="text-[10px] text-slate-500">更新 <NewsTimestamp iso={summary.generated_at} absolute /></span>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-gray-700/20 px-4 py-2">
        <p className="text-[10px] text-slate-500">
          全量 {summary.total ?? '--'} · 高影响 {summary.high_impact ?? 0} · 去重合并 {summary.dedup_saved ?? 0} ·
          均分 {fmtImportance(summary.avg_importance)} · 主题 {clusters.length}
        </p>
        <GateStrip gate={gate} />
      </div>

      <div className="space-y-1.5 border-b border-gray-700/20 px-4 py-2">
        <div className="flex flex-wrap gap-1.5">
          {[{ key: 'all', label: '全部资产', count: allItems.length }]
            .concat(
              ASSET_FILTERS.map((key) => ({
                key,
                label: key === 'equity_us' ? '美股' : key === 'equity_cn' ? 'A股' : key === 'equity_hk' ? '港股' : key === 'crypto' ? '加密' : key === 'commodity' ? '商品' : key === 'fx' ? '外汇' : key === 'rates' ? '利率' : key === 'index' ? '指数' : '宏观',
                count: allItems.filter((item) => itemAssetClasses(item).includes(key)).length,
              })).filter((option) => option.count > 0),
            )
            .map(({ key, label, count }) => (
              <button
                key={key}
                onClick={() => setAssetFilter(key)}
                className={`rounded-full border px-2 py-0.5 text-[10px] transition-colors ${
                  assetFilter === key
                    ? 'border-indigo-500/40 bg-indigo-500/20 text-indigo-300'
                    : 'border-transparent bg-slate-800/40 text-slate-400 hover:text-slate-200'
                }`}
              >
                {label} {count}
              </button>
            ))}
        </div>
        {regionOptions.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[10px] text-slate-600">地区</span>
            {[{ key: 'all', count: allItems.length }, ...regionOptions.map(([key, count]) => ({ key, count }))].map(({ key, count }) => (
              <button
                key={key}
                onClick={() => setRegionFilter(key)}
                className={`rounded px-1.5 py-0.5 text-[10px] ${regionFilter === key ? 'bg-slate-700/60 text-slate-200' : 'text-slate-500 hover:text-slate-300'}`}
              >
                {key === 'all' ? '全部' : key} {count}
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="grid grid-cols-1 gap-2 p-4 pb-2 md:grid-cols-3">
        {top3.map((item) => {
          const key = `${item.event_id ?? item.rank}-card`;
          const body = (
            <>
              <div className="flex items-center justify-between gap-2">
                <V3Badge variant={levelVariant(item.importance)} label={fmtImportance(item.importance)} />
                <span className="text-[10px] text-slate-500">
                  {topicLabel(item.topic)} · {itemRegions(item).join('/') || '地区--'}
                </span>
              </div>
              <p className="line-clamp-2 text-xs text-slate-200">{item.title_short || item.title}</p>
              <EntityBadges item={item} />
              <p className="text-[10px] text-slate-500">
                <span className={sentimentClass(item.sentiment?.label)}>
                  {item.sentiment?.label ?? '未知'} {item.sentiment?.score?.toFixed?.(2) ?? '--'}
                </span>{' '}
                · 置信 {fmtPct(item.sentiment?.confidence)} · {item.source_count ?? 1} 源 · <NewsTimestamp iso={itemTimestamp(item)} />
              </p>
              {item.event29 && (
                <p className="truncate text-[10px] text-slate-500">
                  29 {event29Label(item.event29.event_type_29)} · 质量 {item.event29.quality?.toFixed?.(2) ?? '--'} ·{' '}
                  {item.event29.needs_review ? '分类待复核，方向已抑制' : FILTER_REASON_LABELS[item.event29.filter_reason || ''] || '未评估'}
                </p>
              )}
            </>
          );
          return (
            <div key={key} className="space-y-1 rounded-lg bg-slate-800/40 p-3">
              {body}
            </div>
          );
        })}
      </div>

      <div className="hidden px-4 pb-2 md:block">
        <table className="w-full text-xs">
          <thead>
            <tr className="border-b border-gray-700/30 text-[10px] text-slate-500">
              <th className="w-8 py-1.5 text-left font-normal">#</th>
              <th className="py-1.5 text-left font-normal">标题 / 实体 / 地区</th>
              <th className="w-28 py-1.5 text-left font-normal">29 事件 / 准入</th>
              <th className="w-28 py-1.5 text-left font-normal">情绪 / 置信</th>
              <th className="w-16 py-1.5 text-right font-normal">影响度</th>
              <th className="w-20 py-1.5 text-right font-normal">时间</th>
              <th className="w-14 py-1.5 text-right font-normal">源/合并</th>
            </tr>
          </thead>
          <tbody>
            {displayed.map((item) => {
              const key = `${item.event_id ?? item.id ?? item.rank}`;
              const expanded = openId === key;
              return (
                <Fragment key={key}>
                  <tr className="cursor-pointer border-b border-gray-800/40 hover:bg-slate-800/30" onClick={() => setOpenId(expanded ? null : key)}>
                    <td className="py-1.5 text-slate-500">{item.rank ?? '--'}</td>
                    <td className="py-1.5 pr-2">
                      <TitleCell item={item} />
                      <EntityBadges item={item} />
                    </td>
                    <td className="py-1.5"><Event29Cell item={item} /></td>
                    <td className="py-1.5">
                      <span className={sentimentClass(item.sentiment?.label)}>
                        {item.sentiment?.label ?? '未知'} {typeof item.sentiment?.score === 'number' ? item.sentiment.score.toFixed(2) : '--'}
                      </span>
                      <div className="text-[10px] text-slate-600">置信 {fmtPct(item.sentiment?.confidence)}</div>
                    </td>
                    <td className="py-1.5 text-right"><V3Badge variant={levelVariant(item.importance)} label={fmtImportance(item.importance)} /></td>
                    <td className="py-1.5 text-right text-slate-500"><NewsTimestamp iso={itemTimestamp(item)} /></td>
                    <td className="py-1.5 text-right text-slate-500">{item.source_count ?? 1}/{item.dup_count ?? 0}</td>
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

      <div className="space-y-1.5 px-4 pb-2 md:hidden">
        {displayed.map((item) => {
          const key = `${item.event_id ?? item.id ?? item.rank}-m`;
          const expanded = openId === key;
          return (
            <div key={key} className="space-y-1 rounded-lg bg-slate-800/30 p-2.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[10px] text-slate-500">#{item.rank ?? '--'} · {topicLabel(item.topic)}</span>
                <V3Badge variant={levelVariant(item.importance)} label={fmtImportance(item.importance)} />
              </div>
              <div className="text-xs"><TitleCell item={item} /><EntityBadges item={item} /></div>
              <div className="flex items-center justify-between gap-2 text-[10px] text-slate-500">
                <span className={sentimentClass(item.sentiment?.label)}>
                  {item.sentiment?.label ?? '未知'} · 置信 {fmtPct(item.sentiment?.confidence)} · <NewsTimestamp iso={itemTimestamp(item)} />
                </span>
                <button onClick={() => setOpenId(expanded ? null : key)} className="text-indigo-400">{expanded ? '收起' : '详情'}</button>
              </div>
              <Event29Cell item={item} />
              {expanded && <NewsEventDetails item={item} />}
            </div>
          );
        })}
      </div>

      {visible.length > 10 && (
        <div className="px-4 pb-2 text-center">
          <button onClick={() => setShowAll((value) => !value)} className="rounded-lg bg-slate-800/70 px-4 py-1 text-[10px] text-slate-300 hover:bg-slate-700">
            {showAll ? '收起至前10条' : `显示全部 ${visible.length} 条热点`}
          </button>
        </div>
      )}

      {clusters.length > 0 && (
        <div className="flex flex-wrap gap-1.5 border-t border-gray-700/20 px-4 py-2">
          {clusters.map((cluster) => (
            <V3Badge key={cluster.topic} variant="default" label={`${cluster.label || topicLabel(cluster.topic)} ${cluster.count}`} />
          ))}
        </div>
      )}

      <div className="flex items-center justify-between gap-2 border-t border-gray-700/20 px-4 py-2">
        <span className="text-[10px] text-slate-600">39 语义蒸馏 · 标签/情绪/影响力为描述性数据；29 矩阵为先验，非收益预测</span>
        <button onClick={() => void refetch()} disabled={isFetching} className="rounded-lg bg-slate-800 px-3 py-1 text-[10px] text-slate-400 hover:bg-slate-700 disabled:opacity-50">
          {isFetching ? '刷新中…' : '刷新'}
        </button>
      </div>
    </V3Card>
  );
}
