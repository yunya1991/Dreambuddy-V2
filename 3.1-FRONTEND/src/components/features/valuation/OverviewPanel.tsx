'use client';

import { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { getDetail, getOverview } from '@/lib/valuation/api';
import type { DetailData, ValuationListItem } from '@/lib/valuation/types';
import { AssetDetail } from './AssetDetail';
import {
  STATUS_LABELS, blockerText, formatInterval, formatNumber, formatRatio,
} from './format';

const STATUS_OPTIONS = [
  { value: 'all', label: '全部状态' },
  { value: 'allowed', label: '已准入' },
  { value: 'not_allowed', label: '未准入' },
  { value: 'not_emitted', label: '待生成' },
  { value: 'method_not_configured', label: '方法未配置' },
];

function Kpi({ label, value, hint }: { label: string; value: React.ReactNode; hint: string }) {
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4">
      <p className="text-[10px] text-slate-500">{label}</p>
      <p className="mt-1 text-xl font-semibold text-slate-100">{value}</p>
      <p className="mt-1 text-[10px] text-slate-500">{hint}</p>
    </div>
  );
}

function statusClass(status: ValuationListItem['status']): string {
  if (status === 'allowed') return 'bg-emerald-500/10 text-emerald-400';
  if (status === 'not_allowed') return 'bg-amber-500/10 text-amber-400';
  return 'bg-slate-700/30 text-slate-400';
}

export function OverviewPanel({
  selectedSymbol,
  onSelectSymbol,
}: {
  selectedSymbol: string | null;
  onSelectSymbol: (symbol: string | null) => void;
}) {
  const [queryText, setQueryText] = useState('');
  const [assetClass, setAssetClass] = useState('all');
  const [peerGroup, setPeerGroup] = useState('all');
  const [status, setStatus] = useState('all');
  const [allowedOnly, setAllowedOnly] = useState(false);

  const overviewQuery = useQuery({
    queryKey: ['valuation', 'overview'],
    queryFn: ({ signal }) => getOverview(signal),
    staleTime: 25_000,
    retry: false,
  });
  const items = useMemo(() => overviewQuery.data?.items || [], [overviewQuery.data]);

  const visible = useMemo(() => {
    const q = queryText.trim().toUpperCase();
    const filtered = items.filter((item) => {
      if (q && !item.symbol.includes(q)) return false;
      if (assetClass !== 'all' && item.asset_class !== assetClass) return false;
      if (peerGroup !== 'all' && item.peer_group !== peerGroup) return false;
      if (status !== 'all' && item.status !== status) return false;
      if (allowedOnly && item.status !== 'allowed') return false;
      return true;
    });
    return filtered.sort((a, b) => {
      if (a.status === 'allowed' && b.status !== 'allowed') return -1;
      if (b.status === 'allowed' && a.status !== 'allowed') return 1;
      if (a.status === 'allowed' && b.status === 'allowed') {
        return (b.undervalued_score ?? -Infinity) - (a.undervalued_score ?? -Infinity);
      }
      return a.symbol.localeCompare(b.symbol);
    });
  }, [items, queryText, assetClass, peerGroup, status, allowedOnly]);

  useEffect(() => {
    if (overviewQuery.isLoading || overviewQuery.isError) return;
    if (!visible.length) {
      if (selectedSymbol !== null) onSelectSymbol(null);
      return;
    }
    if (selectedSymbol && visible.some((item) => item.symbol === selectedSymbol)) return;
    const firstAllowed = visible.find((item) => item.status === 'allowed');
    const btc = visible.find((item) => item.symbol === 'BTC');
    onSelectSymbol(firstAllowed?.symbol || btc?.symbol || visible[0].symbol);
  }, [overviewQuery.isLoading, overviewQuery.isError, visible, selectedSymbol, onSelectSymbol]);

  const detailSymbol = visible.some((item) => item.symbol === selectedSymbol)
    ? selectedSymbol
    : null;
  const detailQuery = useQuery({
    queryKey: ['valuation', 'detail', detailSymbol],
    queryFn: ({ signal }) => getDetail(detailSymbol as string, signal),
    enabled: Boolean(detailSymbol),
    staleTime: 25_000,
    retry: false,
  });

  if (overviewQuery.isLoading) {
    return <div className="h-72 animate-pulse rounded-xl bg-slate-800/40" />;
  }
  if (overviewQuery.isError || !overviewQuery.data) {
    return (
      <div className="rounded-xl border border-red-900/50 bg-red-950/20 p-5 text-xs text-red-300">
        <p>估值数据暂时不可用</p>
        <button
          onClick={() => overviewQuery.refetch()}
          className="mt-3 rounded bg-red-900/40 px-3 py-1.5"
        >
          重试
        </button>
      </div>
    );
  }

  const summary = overviewQuery.data.summary;
  const classes = Array.from(new Set(items.map((item) => item.asset_class))).sort();
  const groups = Array.from(new Set(items.map((item) => item.peer_group))).sort();
  const hypothesisLabel = summary.hypothesis_status === 'protocol_not_approved'
    ? '协议未批准'
    : summary.hypothesis_status === 'audit_not_generated'
      ? '审计未生成'
      : summary.hypothesis_status === 'report_invalid'
        ? '报告无效'
        : summary.hypothesis_status === 'evaluated' ? '已有检验报告' : '数据不足';

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        <Kpi label="已准入资产" value={`${summary.allowed_count} / ${summary.registered_asset_count}`} hint="仅 composite_allowed 进入正式榜单" />
        <Kpi
          label="方法检查覆盖率"
          value={summary.coverage ? formatRatio(summary.coverage.ratio, 1) : '—'}
          hint={summary.coverage ? `${summary.coverage.covered_methods} / ${summary.coverage.applicable_methods} 项适用检查` : blockerText(summary.coverage_error)}
        />
        <Kpi
          label="待补 180 周历史"
          value={summary.pending_history_count === null ? '—' : summary.pending_history_count}
          hint="仅统计要求纵向估值的资产"
        />
        <Kpi label="假设状态" value={hypothesisLabel} hint="未批准/样本不足不等于策略无效" />
      </div>

      <div className="grid gap-4 lg:grid-cols-12">
        <div className="min-w-0 lg:col-span-5">
          <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3">
            <div className="grid grid-cols-2 gap-2">
              <input
                aria-label="搜索资产"
                value={queryText}
                onChange={(event) => setQueryText(event.target.value)}
                placeholder="搜索 symbol"
                className="col-span-2 rounded-lg border border-slate-700 bg-slate-950/60 px-3 py-2 text-xs text-slate-200 outline-none focus:border-indigo-500 sm:col-span-1"
              />
              <select aria-label="资产类别筛选" value={assetClass} onChange={(event) => setAssetClass(event.target.value)} className="rounded-lg border border-slate-700 bg-slate-950/60 px-2 py-2 text-xs text-slate-300">
                <option value="all">全部类别</option>
                {classes.map((value) => <option key={value} value={value}>{value}</option>)}
              </select>
              <select aria-label="可比组筛选" value={peerGroup} onChange={(event) => setPeerGroup(event.target.value)} className="rounded-lg border border-slate-700 bg-slate-950/60 px-2 py-2 text-xs text-slate-300">
                <option value="all">全部可比组</option>
                {groups.map((value) => <option key={value} value={value}>{value}</option>)}
              </select>
              <select aria-label="状态筛选" value={status} onChange={(event) => setStatus(event.target.value)} className="rounded-lg border border-slate-700 bg-slate-950/60 px-2 py-2 text-xs text-slate-300">
                {STATUS_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
              </select>
              <label className="flex items-center gap-2 px-1 text-xs text-slate-400">
                <input type="checkbox" checked={allowedOnly} onChange={(event) => setAllowedOnly(event.target.checked)} className="accent-indigo-500" />
                仅看可合成
              </label>
            </div>

            <div className="mt-3 max-h-[720px] overflow-auto">
              <table className="w-full min-w-[520px] text-left text-xs">
                <thead className="sticky top-0 bg-slate-900 text-[10px] text-slate-500">
                  <tr>
                    <th className="px-2 py-2 font-normal">资产 / 可比组</th>
                    <th className="px-2 py-2 font-normal">低估分</th>
                    <th className="px-2 py-2 font-normal">分位</th>
                    <th className="px-2 py-2 font-normal">80% 区间</th>
                    <th className="px-2 py-2 font-normal">状态</th>
                  </tr>
                </thead>
                <tbody>
                  {visible.map((item) => {
                    const selected = item.symbol === selectedSymbol;
                    return (
                      <tr
                        key={item.symbol}
                        data-testid={`valuation-row-${item.symbol}`}
                        className={`border-t border-slate-800/70 ${selected ? 'bg-indigo-500/10' : 'hover:bg-slate-800/40'}`}
                      >
                        <td className="px-2 py-2.5">
                          <button
                            onClick={() => onSelectSymbol(item.symbol)}
                            aria-label={`查看 ${item.symbol} 详情`}
                            className="text-left focus:outline-none focus:ring-1 focus:ring-indigo-400"
                          >
                            <span className="block font-semibold text-slate-200">{item.symbol}</span>
                            <span className="block max-w-[150px] truncate text-[10px] text-slate-500">{item.peer_group}</span>
                          </button>
                        </td>
                        <td className="px-2 py-2.5 text-slate-300">{item.status === 'allowed' ? formatNumber(item.undervalued_score, 2) : '—'}</td>
                        <td className="px-2 py-2.5 text-slate-300">{item.status === 'allowed' ? formatNumber(item.weighted_percentile, 1) : '—'}</td>
                        <td className="px-2 py-2.5 text-[10px] text-slate-400">{item.status === 'allowed' ? formatInterval(item.interval) : '—'}</td>
                        <td className="px-2 py-2.5">
                          <span className={`inline-block rounded px-1.5 py-1 text-[10px] ${statusClass(item.status)}`}>
                            {item.status === 'not_allowed'
                              ? blockerText(item.primary_blocker)
                              : STATUS_LABELS[item.status]}
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              {!visible.length && <div className="p-8 text-center text-xs text-slate-500">没有匹配的已注册资产，请调整筛选。</div>}
            </div>
            <p className="mt-2 text-[10px] text-slate-500">
              估值 as_of：{overviewQuery.data.source.snapshot_date || '未知'} · 覆盖检查：{overviewQuery.data.source.coverage_generated_at || (summary.coverage_error ? '读取失败' : '未知')}
            </p>
          </div>
        </div>

        <div className="min-w-0 lg:col-span-7">
          <AssetDetail
            data={(detailQuery.data as DetailData | undefined) || null}
            loading={detailQuery.isLoading || (Boolean(detailSymbol) && detailQuery.isFetching && !detailQuery.data)}
            error={detailQuery.isError}
            onRetry={() => detailQuery.refetch()}
          />
        </div>
      </div>
    </div>
  );
}
