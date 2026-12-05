'use client';

import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { V3Card } from '@/components';
import { fundamentalApi } from '@/lib/v3/api';
import type {
  PredictionMarketFilters,
  PredictionMarketItem,
} from '@/lib/v3/api/fundamental';
import { queryKey } from '@/lib/query-keys';
import { ImpliedProbabilityHint, IMPLIED_PROBABILITY_NOTE } from './ImpliedProbabilityHint';

const DEFAULT_FILTERS: PredictionMarketFilters = { limit: 20, sort: 'heat' };

function percent(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value) ? `${(value * 100).toFixed(1)}%` : '—';
}

function points(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  return `${value >= 0 ? '+' : ''}${(value * 100).toFixed(1)}pp`;
}

function amount(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value)
    ? new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 }).format(value)
    : '—';
}

function time(value: string | null | undefined): string {
  if (!value) return '—';
  const parsed = new Date(value);
  return Number.isFinite(parsed.getTime()) ? parsed.toLocaleString('zh-CN', { hour12: false }) : value;
}

export function safePredictionSourceUrl(raw: string, venue: string): string | null {
  try {
    const url = new URL(raw);
    const domain = venue === 'kalshi' ? 'kalshi.com' : venue === 'polymarket' ? 'polymarket.com' : '';
    if (url.protocol !== 'https:' || !domain) return null;
    if (url.hostname !== domain && !url.hostname.endsWith(`.${domain}`)) return null;
    return url.toString();
  } catch {
    return null;
  }
}

export function PredictionMarketPanel() {
  const [draft, setDraft] = useState<PredictionMarketFilters>(DEFAULT_FILTERS);
  const [filters, setFilters] = useState<PredictionMarketFilters>(DEFAULT_FILTERS);
  const [selected, setSelected] = useState<PredictionMarketItem | null>(null);
  const hotlist = useQuery({
    queryKey: queryKey('fundamental', 'prediction-market', filters as Record<string, unknown>),
    queryFn: () => fundamentalApi.getPredictionMarketHotlist(filters),
    staleTime: 60_000,
  });
  const asOf = hotlist.data?.meta.as_of || undefined;
  const detail = useQuery({
    queryKey: queryKey('fundamental', 'prediction-market-detail', {
      market_uid: selected?.market_uid,
      as_of: asOf,
    }),
    queryFn: () => fundamentalApi.getPredictionMarketDetail(selected!.market_uid, asOf),
    enabled: Boolean(selected),
  });
  const history = useQuery({
    queryKey: queryKey('fundamental', 'prediction-market-history', {
      outcome_uid: selected?.outcome_uid,
      as_of: asOf,
    }),
    queryFn: async () => {
      const end = asOf || selected!.quote_ts;
      const start = new Date(Date.parse(end) - 24 * 3600 * 1000).toISOString();
      const base = {
        outcome_uid: selected!.outcome_uid,
        start,
        end,
        as_of: asOf,
      };
      const raw = await fundamentalApi.getPredictionMarketHistory({ ...base, interval: 'raw' });
      if (!raw.ok || !raw.data || raw.data.points.length > 0) return raw;
      const hourly = await fundamentalApi.getPredictionMarketHistory({ ...base, interval: '1h' });
      if (!hourly.ok || !hourly.data) return hourly;
      return {
        ...hourly,
        data: { ...hourly.data, requested_interval: 'raw', fallback_interval: '1h' },
      };
    },
    enabled: Boolean(selected && detail.data?.ok),
  });

  const set = (key: keyof PredictionMarketFilters, value: string) =>
    setDraft((current) => ({ ...current, [key]: value || undefined }));
  const payload = hotlist.data;
  const items = payload?.data?.items ?? [];
  const meta = payload?.meta;
  const unavailableSources = (meta?.source_status ?? []).filter(
    (source) => !['ok', 'no_data'].includes(String(source.status)),
  );

  return (
    <div className="space-y-4">
      <V3Card padding="md">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h3 className="text-sm font-semibold text-slate-200">预测市场热榜</h3>
            <p className="mt-1 text-[11px] text-slate-500">
              概率为市场报价隐含值，未经校准，不构成交易建议。
            </p>
          </div>
          <span className="text-[10px] text-slate-500">
            {meta?.last_success_at ? `更新于 ${time(meta.last_success_at)}` : '统一口径 pm_heat_v1'}
          </span>
        </div>

        <form
          className="mt-4 grid grid-cols-2 gap-2 md:grid-cols-4 xl:grid-cols-8"
          onSubmit={(event) => {
            event.preventDefault();
            setFilters({ ...draft });
          }}
        >
          <select
            aria-label="平台"
            className="rounded bg-slate-800 px-2 py-1.5 text-xs text-slate-300"
            value={draft.venues?.[0] ?? ''}
            onChange={(event) => setDraft((current) => ({
              ...current,
              venues: event.target.value ? [event.target.value] : undefined,
            }))}
          >
            <option value="">全部平台</option>
            <option value="polymarket">Polymarket</option>
            <option value="kalshi">Kalshi</option>
          </select>
          <input aria-label="类别" placeholder="类别" className="rounded bg-slate-800 px-2 py-1.5 text-xs" value={draft.category ?? ''} onChange={(event) => set('category', event.target.value)} />
          <input aria-label="主题" placeholder="主题 crypto" className="rounded bg-slate-800 px-2 py-1.5 text-xs" value={draft.topic ?? ''} onChange={(event) => set('topic', event.target.value)} />
          <input aria-label="资产" placeholder="资产 BTC" className="rounded bg-slate-800 px-2 py-1.5 text-xs" value={draft.symbol ?? ''} onChange={(event) => set('symbol', event.target.value)} />
          <input aria-label="关键词" placeholder="关键词" className="rounded bg-slate-800 px-2 py-1.5 text-xs" value={draft.query ?? ''} onChange={(event) => set('query', event.target.value)} />
          <input aria-label="闭市起始" type="datetime-local" className="rounded bg-slate-800 px-2 py-1.5 text-xs" onChange={(event) => set('close_after', event.target.value ? new Date(event.target.value).toISOString() : '')} />
          <input aria-label="闭市截止" type="datetime-local" className="rounded bg-slate-800 px-2 py-1.5 text-xs" onChange={(event) => set('close_before', event.target.value ? new Date(event.target.value).toISOString() : '')} />
          <select aria-label="排序" className="rounded bg-slate-800 px-2 py-1.5 text-xs text-slate-300" value={draft.sort ?? 'heat'} onChange={(event) => set('sort', event.target.value)}>
            <option value="heat">热度</option>
            <option value="abs_probability_change">24h 概率变化</option>
            <option value="volume_24h">24h 量</option>
            <option value="close_time">闭市时间</option>
          </select>
          <button type="submit" className="rounded bg-indigo-600 px-3 py-1.5 text-xs text-white hover:bg-indigo-500">应用筛选</button>
        </form>

        {meta?.stale && (
          <div className="mt-3 rounded border border-amber-700/40 bg-amber-950/20 px-3 py-2 text-[11px] text-amber-300">
            数据可能已过期；展示的是 {time(meta.last_success_at)} 的最后一次成功结果，原始 As-Of 为 {meta.as_of ?? '—'}。
          </div>
        )}
        {unavailableSources.length > 0 && (
          <div className="mt-2 text-[11px] text-amber-400">
            缺失平台：{unavailableSources.map((source) => String(source.venue)).join('、')}；当前结果不代表全量热榜。
          </div>
        )}
      </V3Card>

      <V3Card padding="md">
        {hotlist.isLoading && <div className="h-40 animate-pulse rounded bg-slate-800/50" aria-label="预测市场加载中" />}
        {hotlist.isError && (
          <div className="rounded border border-red-800/30 bg-red-950/20 p-4 text-xs text-red-300">
            预测市场数据加载失败：{(hotlist.error as Error)?.message || '未知错误'}
            <button className="ml-3 underline" onClick={() => hotlist.refetch()}>重试</button>
          </div>
        )}
        {!hotlist.isLoading && payload && !payload.ok && (
          <div className="rounded border border-red-800/30 bg-red-950/20 p-4 text-xs text-red-300">
            预测市场数据不可用：{payload.error_code || 'internal_unavailable'}
          </div>
        )}
        {!hotlist.isLoading && payload?.ok && items.length === 0 && (
          <div className="py-10 text-center text-xs text-slate-500">
            <p>当前筛选下无符合质量条件的市场</p>
            <button className="mt-3 text-indigo-400" onClick={() => { setDraft(DEFAULT_FILTERS); setFilters(DEFAULT_FILTERS); }}>清除筛选</button>
          </div>
        )}
        {items.length > 0 && (
          <div className="overflow-x-auto">
            <p className="mb-1.5 text-[10px] text-slate-500">{IMPLIED_PROBABILITY_NOTE}</p>
            <table className="w-full min-w-[1180px] text-left text-[11px]">
              <thead className="text-slate-500">
                <tr className="border-b border-slate-800">
                  <th className="py-2 pr-3">排名</th><th className="py-2 pr-3">平台</th><th className="py-2 pr-3">父事件 / 市场问题</th><th className="py-2 pr-3">Outcome</th><th className="py-2 pr-3">隐含概率<ImpliedProbabilityHint /></th><th className="py-2 pr-3">24h 变化</th><th className="py-2 pr-3">Bid–Ask</th><th className="py-2 pr-3">Spread</th><th className="py-2 pr-3">24h 量</th><th className="py-2 pr-3">OI / 流动性</th><th className="py-2 pr-3">闭市时间</th><th className="py-2 pr-3">报价时间</th><th className="py-2 pr-3">质量</th><th className="py-2">来源</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => {
                  const sourceUrl = safePredictionSourceUrl(item.source_url, item.venue);
                  return (
                    <tr key={item.outcome_uid} className="border-b border-slate-800/60 text-slate-300 hover:bg-slate-800/30">
                      <td className="py-2 pr-3">{item.rank}</td>
                      <td className="py-2 pr-3 capitalize">{item.venue}</td>
                      <td className="max-w-[300px] py-2 pr-3">
                        <button className="text-left hover:text-indigo-300" onClick={() => setSelected(item)}>
                          <span className="block truncate text-[10px] text-slate-500">{item.event_title}</span>
                          <span className="block truncate">{item.market_question}</span>
                        </button>
                      </td>
                      <td className="py-2 pr-3">{item.outcome_label}</td>
                      <td className="py-2 pr-3 font-medium text-slate-100" title={item.price_basis}>{percent(item.implied_probability)}</td>
                      <td className="py-2 pr-3">{points(item.probability_change_24h)}</td>
                      <td className="py-2 pr-3">{item.bid.toFixed(3)}–{item.ask.toFixed(3)}</td>
                      <td className="py-2 pr-3">{(item.spread * 100).toFixed(1)}pp</td>
                      <td className="py-2 pr-3">{amount(item.volume_24h)} {item.volume_unit ?? ''}</td>
                      <td className="py-2 pr-3">{amount(item.open_interest)} / {amount(item.liquidity)}</td>
                      <td className="py-2 pr-3">{time(item.close_time)}</td>
                      <td className="py-2 pr-3" title={`${item.quote_age_s}s`}>{time(item.quote_ts)}</td>
                      <td className="max-w-[130px] py-2 pr-3 text-[10px] text-amber-400">{[...item.quality_flags, ...item.missing_fields].join(', ') || '正常'}</td>
                      <td className="py-2">{sourceUrl ? <a href={sourceUrl} target="_blank" rel="noopener noreferrer" className="text-indigo-400">原市场</a> : '—'}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </V3Card>

      {selected && (
        <V3Card padding="md">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-slate-200">市场详情：{selected.market_question}</h3>
            <button className="text-xs text-slate-500" onClick={() => setSelected(null)}>关闭</button>
          </div>
          {detail.isLoading && <div className="mt-3 h-20 animate-pulse rounded bg-slate-800/50" />}
          {detail.data?.data && (
            <div className="mt-4 space-y-4 text-xs">
              <div className="grid gap-2 md:grid-cols-2">
                <p><span className="text-slate-500">规则版本：</span>{detail.data.data.market_version_id || '—'}</p>
                <p><span className="text-slate-500">结算来源：</span>{detail.data.data.resolution_source || '—'}</p>
              </div>
              <p className="whitespace-pre-wrap text-slate-400">{detail.data.data.rules_text || '规则正文缺失'}</p>
              <div className="overflow-x-auto">
                <table className="w-full text-left">
                  <thead><tr className="text-slate-500"><th className="py-2">Outcome</th><th>Mid</th><th>Bid</th><th>Ask</th><th>Last</th></tr></thead>
                  <tbody>
                    {detail.data.data.outcomes.map((outcome) => (
                      <tr key={outcome.outcome_uid} className="border-t border-slate-800">
                        <td className="py-2">{outcome.label}</td><td>{percent(outcome.quote?.mid)}</td><td>{outcome.quote?.bid ?? '—'}</td><td>{outcome.quote?.ask ?? '—'}</td><td>{outcome.quote?.last ?? '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div>
                <h4 className="mb-2 text-slate-300">
                  {history.data?.data?.interval === '1h' ? '1h 概率历史（缺口不插值）' : '原始概率历史（缺口不插值）'}
                </h4>
                {history.isLoading && <p className="text-slate-500">历史加载中…</p>}
                {history.data?.data?.points.length === 0 && <p className="text-slate-500">当前窗口无历史点</p>}
                {(history.data?.data?.points ?? []).map((point) => (
                  <div key={point.source_ts} className="flex justify-between border-t border-slate-800 py-1 text-[11px]">
                    <span>{time(point.source_ts)}</span><span>{percent(point.mid ?? point.close)}</span>
                  </div>
                ))}
                {(history.data?.data?.gaps ?? []).map((gap) => <p key={`${gap.start}-${gap.end}`} className="text-amber-400">缺口：{time(gap.start)} — {time(gap.end)}</p>)}
              </div>
            </div>
          )}
        </V3Card>
      )}
    </div>
  );
}

export default PredictionMarketPanel;
