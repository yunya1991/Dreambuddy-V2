'use client';

import { useEffect, useMemo, useState } from 'react';

interface Horizon {
  p10?: number | null;
  p50?: number | null;
  p90?: number | null;
  n?: number | null;
  n_eff?: number | null;
}

interface BaselineItem {
  target: {
    event_type?: string;
    event_subtype?: string;
    bucket?: string;
    release_at?: string;
    phase?: string;
    meta?: { as_of?: string; features_as_of?: string; degraded?: string[] };
  };
  analog: {
    direction?: 'up' | 'down' | 'neutral';
    direction_prob?: { up?: number; down?: number; neutral?: number };
    hit_rate?: number | null;
    n?: number | null;
    n_eff?: number | null;
    weight_status?: string;
    degraded?: string[];
    horizons?: Record<'1d' | '5d' | '20d' | '60d', Horizon>;
  } | null;
}

interface Envelope {
  ok: boolean;
  availability: 'ok' | 'partial' | 'none';
  degraded: string[];
  as_of: string;
  data: { items: BaselineItem[]; primary_baseline: 'analog'; shadow: true } | null;
}

const EVENT_LABELS: Record<string, string> = { fomc: 'FOMC', cpi: 'CPI', nfp: '非农', ppi: 'PPI' };
const BUCKET_LABELS: Record<string, string> = {
  crypto_l1l2: 'Crypto L1/L2', crypto_l3l4: 'Crypto L3/L4', us_index: 'US 指数', us_etf: 'US ETF',
  us_stock: 'US 个股', precious_metal: '贵金属', energy: '能源', industrial_metal: '工业金属',
  rates_credit: '利率/信用', fx: '外汇', apac_index: '亚太指数', cn_equity: '中国权益',
};
const DIRECTION_LABELS = { up: '上行', down: '下行', neutral: '中性' } as const;

function pct(value: number | null | undefined, digits = 1): string {
  return typeof value === 'number' && Number.isFinite(value) ? `${(value * 100).toFixed(digits)}%` : '—';
}

function time(value: string | null | undefined): string {
  if (!value) return '—';
  const parsed = new Date(value);
  return Number.isFinite(parsed.getTime()) ? parsed.toLocaleString('zh-CN', { hour12: false }) : value;
}

export function BaselineSignalPanel() {
  const [result, setResult] = useState<Envelope | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [eventType, setEventType] = useState('');
  const [bucket, setBucket] = useState('');
  const [horizon, setHorizon] = useState<'1d' | '5d' | '20d' | '60d'>('20d');

  useEffect(() => {
    let alive = true;
    const params = new URLSearchParams();
    if (eventType) params.set('event_type', eventType);
    if (bucket) params.set('bucket', bucket);
    fetch(`/api/fundamental/event-cycle/baseline?${params}`, { cache: 'no-store' })
      .then((response) => response.json())
      .then((body: Envelope) => alive && setResult(body))
      .catch((reason) => alive && setError(String(reason)));
    return () => { alive = false; };
  }, [eventType, bucket]);

  const items = useMemo(() => result?.data?.items || [], [result]);
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-sm font-bold text-slate-200">Analog 主基线信号预测</h2>
          <p className="mt-1 text-xs text-slate-500">
            基于 as-of 历史相似事件的方向概率与收益分位区间；仅作影子预测展示，不直接下单。
          </p>
        </div>
        <span className="rounded border border-indigo-500/30 bg-indigo-500/10 px-2 py-1 text-[10px] text-indigo-300">
          primary_baseline = analog
        </span>
      </div>

      <div className="flex flex-wrap gap-2">
        <select aria-label="事件类型" value={eventType} onChange={(e) => setEventType(e.target.value)} className="rounded bg-slate-800 px-2 py-1.5 text-xs text-slate-300">
          <option value="">全部事件</option><option value="fomc">FOMC</option><option value="cpi">CPI</option><option value="nfp">非农</option><option value="ppi">PPI</option>
        </select>
        <select aria-label="资产组" value={bucket} onChange={(e) => setBucket(e.target.value)} className="rounded bg-slate-800 px-2 py-1.5 text-xs text-slate-300">
          <option value="">全部资产组</option>{Object.entries(BUCKET_LABELS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
        <select aria-label="预测期限" value={horizon} onChange={(e) => setHorizon(e.target.value as typeof horizon)} className="rounded bg-slate-800 px-2 py-1.5 text-xs text-slate-300">
          <option value="1d">1 日</option><option value="5d">5 日</option><option value="20d">20 日</option><option value="60d">60 日</option>
        </select>
      </div>

      {result && result.availability !== 'ok' && (
        <div className="rounded border border-amber-700/40 bg-amber-950/20 p-3 text-[11px] text-amber-300">
          数据降级：{[...result.degraded].join('、') || 'none'}。缺失项不补零，低样本结果应谨慎解读。
        </div>
      )}
      {error && <div className="rounded border border-red-800/40 p-3 text-xs text-red-300">加载失败：{error}</div>}
      {!result && !error && <div className="text-xs text-slate-500">加载基线预测…</div>}
      {result && !result.data && <div className="text-xs text-slate-500">当前筛选下无基线预测。</div>}

      {items.length > 0 && (
        <div className="overflow-x-auto rounded-lg border border-slate-800">
          <table className="w-full min-w-[1080px] text-left text-[11px]">
            <thead className="bg-slate-900/50 text-slate-500">
              <tr><th className="p-2">事件 / 资产组</th><th className="p-2">发布时间</th><th className="p-2">基线方向</th><th className="p-2">方向概率（上 / 下 / 中）</th><th className="p-2">{horizon} 中位收益</th><th className="p-2">P10–P90 区间</th><th className="p-2">样本 n / n_eff</th><th className="p-2">数据质量</th></tr>
            </thead>
            <tbody>
              {items.map((item, index) => {
                const analog = item.analog;
                const distribution = analog?.horizons?.[horizon];
                const direction = analog?.direction;
                const degraded = [...(item.target.meta?.degraded || []), ...(analog?.degraded || [])];
                return (
                  <tr key={`${item.target.event_type}-${item.target.bucket}-${index}`} className="border-t border-slate-800 text-slate-300">
                    <td className="p-2"><span className="text-slate-200">{EVENT_LABELS[item.target.event_type || ''] || item.target.event_type || '—'}</span><span className="ml-2 text-slate-500">{BUCKET_LABELS[item.target.bucket || ''] || item.target.bucket || '—'}</span></td>
                    <td className="p-2 text-slate-400">{time(item.target.release_at)}</td>
                    <td className={`p-2 font-semibold ${direction === 'up' ? 'text-emerald-400' : direction === 'down' ? 'text-red-400' : 'text-slate-300'}`}>{direction ? DIRECTION_LABELS[direction] : '—'}</td>
                    <td className="p-2">{pct(analog?.direction_prob?.up)} / {pct(analog?.direction_prob?.down)} / {pct(analog?.direction_prob?.neutral)}</td>
                    <td className="p-2 text-slate-200">{pct(distribution?.p50, 2)}</td>
                    <td className="p-2">{pct(distribution?.p10, 2)} — {pct(distribution?.p90, 2)}</td>
                    <td className="p-2">{distribution?.n ?? analog?.n ?? '—'} / {typeof (distribution?.n_eff ?? analog?.n_eff) === 'number' ? (distribution?.n_eff ?? analog?.n_eff)!.toFixed(1) : '—'}</td>
                    <td className="max-w-[220px] p-2 text-[10px] text-amber-400/80">{[...new Set(degraded)].join('、') || '正常'}{analog?.weight_status ? ` · 权重${analog.weight_status}` : ''}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <p className="text-[10px] leading-5 text-slate-500">
        口径：方向概率为历史邻域加权频率，区间为历史收益经验分布，不是收益承诺。挑战者模型与统计对照仅用于内部优化，不在本页展示，也不会改变 analog 主基线。
      </p>
    </div>
  );
}

export default BaselineSignalPanel;
