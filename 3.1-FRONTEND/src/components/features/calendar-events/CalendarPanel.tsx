'use client';

import { useEffect, useState } from 'react';
import { ImpliedProbabilityHint, IMPLIED_PROBABILITY_NOTE } from './ImpliedProbabilityHint';

// ============== 类型（与 fundamental_snapshot._build_calendar 对齐） ==============
interface Proposition {
  entity?: string | null;
  action?: string | null;
  value?: number | null;
  period?: string | null;
  kind?: string | null;
}

interface PMMarket {
  market_uid: string | null;
  venue: string;
  question: string;
  group_item_title: string;
  proposition: Proposition;
  close_time: string | null;
  probability: number | null;
  bid: number | null;
  ask: number | null;
  volume_24h: number | null;
  open_interest: number | null;
  liquidity: number | null;
  quote_ts: string | null;
}

interface PMBlock {
  available: boolean;
  n_markets: number;
  source?: string;
  snapshot_as_of?: string | null;
  degraded?: boolean;
  markets: PMMarket[];
}

interface CalEvent {
  event_id: string | null;
  event_time: string;
  type: string;
  source: string;
  title: string;
  prediction_market: PMBlock;
}

interface PMSummary {
  available: boolean;
  source: string;
  total_linked_markets: number;
  linked_events_in_upcoming: number;
  live_quotes: boolean;
  degraded: boolean;
}

interface CalendarData {
  module?: string;
  ts?: string;
  metrics?: {
    core?: Record<string, number | string>;
    breakdown?: {
      upcoming_events?: CalEvent[];
      recent_events?: CalEvent[];
      by_type?: Record<string, number>;
      prediction_market_summary?: PMSummary;
    };
  };
  error?: string;
}

// ============== 格式化 ==============
function fmtTime(v: string | null | undefined): string {
  if (!v) return '—';
  const d = new Date(v);
  return Number.isFinite(d.getTime()) ? d.toLocaleString('zh-CN', { hour12: false }) : v;
}

function fmtProb(v: number | null | undefined): string {
  return typeof v === 'number' && Number.isFinite(v) ? `${(v * 100).toFixed(1)}%` : '—';
}

function fmtAmount(v: number | null | undefined): string {
  return typeof v === 'number' && Number.isFinite(v)
    ? new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 0 }).format(v)
    : '—';
}

function fmtMetric(v: number | string | null | undefined): string {
  if (typeof v === 'string') return v;
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—';
  return Math.abs(v) >= 100 ? v.toFixed(1) : v.toFixed(3);
}

const TYPE_LABEL: Record<string, string> = {
  fomc: 'FOMC', rate_decision: '利率决议', cpi: 'CPI', nfp: '非农', ppi: 'PPI',
};

function typeBadgeClass(t: string): string {
  if (t === 'fomc' || t === 'rate_decision') return 'bg-indigo-500/15 text-indigo-300 border-indigo-500/30';
  if (t === 'cpi') return 'bg-amber-500/15 text-amber-300 border-amber-500/30';
  if (t === 'nfp') return 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30';
  if (t === 'ppi') return 'bg-sky-500/15 text-sky-300 border-sky-500/30';
  return 'bg-slate-700/40 text-slate-400 border-slate-600/40';
}

function propLabel(p: Proposition): string {
  const parts: string[] = [];
  if (p.entity) parts.push(String(p.entity));
  if (p.action) parts.push(String(p.action));
  if (p.value !== null && p.value !== undefined) {
    const unit = p.kind === 'bps' ? 'bps' : p.kind === 'pct' ? '%' : '';
    parts.push(`${p.value}${unit}`);
  }
  if (p.period) parts.push(`(${p.period})`);
  return parts.join(' ') || '—';
}

function MarketTable({ markets, live }: { markets: PMMarket[]; live: boolean }) {
  return (
    <div className="overflow-x-auto">
      <p className="mb-1.5 text-[10px] text-slate-500">{IMPLIED_PROBABILITY_NOTE}</p>
      <table className="w-full min-w-[760px] text-left text-[11px]">
        <thead className="text-slate-500">
          <tr className="border-b border-slate-800">
            <th className="py-1.5 pr-3">平台</th>
            <th className="py-1.5 pr-3">市场问题 / 命题</th>
            <th className="py-1.5 pr-3">闭市</th>
            <th className="py-1.5 pr-3">隐含概率<ImpliedProbabilityHint /></th>
            <th className="py-1.5 pr-3">24h量</th>
            <th className="py-1.5 pr-3">未平仓</th>
            <th className="py-1.5 pr-3">流动性</th>
            <th className="py-1.5">报价时间</th>
          </tr>
        </thead>
        <tbody>
          {markets.map((m, i) => (
            <tr key={m.market_uid || i} className="border-b border-slate-800/50 text-slate-300">
              <td className="py-1.5 pr-3 capitalize">{m.venue || '—'}</td>
              <td className="max-w-[380px] py-1.5 pr-3">
                <div className="truncate text-slate-200" title={m.question}>{m.question || '—'}</div>
                {m.group_item_title && (
                  <div className="truncate text-[10px] text-slate-500">{m.group_item_title}</div>
                )}
                <div className="text-[10px] text-indigo-300/80">{propLabel(m.proposition)}</div>
              </td>
              <td className="py-1.5 pr-3 text-slate-400">{fmtTime(m.close_time)}</td>
              <td className="py-1.5 pr-3 font-medium text-slate-100">{fmtProb(m.probability)}</td>
              <td className="py-1.5 pr-3">{fmtAmount(m.volume_24h)}</td>
              <td className="py-1.5 pr-3">{fmtAmount(m.open_interest)}</td>
              <td className="py-1.5 pr-3">{fmtAmount(m.liquidity)}</td>
              <td className="py-1.5 text-slate-500">{live ? fmtTime(m.quote_ts) : '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function EventRow({ e }: { e: CalEvent }) {
  const [open, setOpen] = useState(false);
  const pm = e.prediction_market;
  const hasPM = pm?.available && pm.n_markets > 0;
  const live = Boolean(pm?.source === 'dal_live' && !pm?.degraded);

  return (
    <div className="rounded-lg border border-slate-700/50 bg-slate-800/20">
      <button
        onClick={() => hasPM && setOpen((o) => !o)}
        className={`w-full flex items-center gap-3 px-3 py-2.5 text-left ${hasPM ? 'hover:bg-slate-800/40 cursor-pointer' : 'cursor-default'}`}
      >
        <span className="w-36 shrink-0 text-xs text-slate-400 font-mono">{fmtTime(e.event_time)}</span>
        <span className={`shrink-0 text-[10px] px-1.5 py-0.5 rounded border ${typeBadgeClass(e.type)}`}>
          {TYPE_LABEL[e.type] || e.type || '—'}
        </span>
        <span className="flex-1 min-w-0 text-xs text-slate-200 truncate">{e.title || '—'}</span>
        {hasPM ? (
          <span className="flex items-center gap-2 shrink-0">
            <span className="text-[10px] px-1.5 py-0.5 rounded bg-indigo-500/15 text-indigo-300 border border-indigo-500/30">
              {pm.n_markets} 个预测市场
            </span>
            {live ? (
              <span className="text-[10px] text-emerald-400">在线</span>
            ) : (
              <span className="text-[10px] text-amber-400" title="本地影子数据，在线概率/规模待 P2 连续采集部署">影子</span>
            )}
            <span className="text-[10px] text-slate-500">{open ? '收起' : '展开'}</span>
          </span>
        ) : (
          <span className="text-[10px] text-slate-600 shrink-0">无关联预测市场</span>
        )}
      </button>
      {hasPM && open && (
        <div className="border-t border-slate-700/50 px-3 py-2.5 bg-slate-900/30">
          <div className="flex flex-wrap items-center justify-between gap-2 mb-2 text-[10px] text-slate-500">
            <span>
              来源 {pm.source}
              {pm.snapshot_as_of ? ` · 快照 ${fmtTime(pm.snapshot_as_of)}` : ''}
              {pm.degraded ? ' · 在线报价待采集（degraded）' : ''}
            </span>
            <span>概率/规模详见「预测市场」页签</span>
          </div>
          <MarketTable markets={pm.markets} live={live} />
        </div>
      )}
    </div>
  );
}

export function CalendarPanel() {
  const [data, setData] = useState<CalendarData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [lastRefresh, setLastRefresh] = useState<number>(Date.now());

  useEffect(() => {
    let alive = true;
    setLoading(true);
    fetch('/api/fundamental/calendar/snapshot', { cache: 'no-store' })
      .then((r) => r.json())
      .then((d: CalendarData) => {
        if (!alive) return;
        setData(d);
        setError(d?.error || null);
      })
      .catch((e) => {
        if (!alive) return;
        setError(String(e));
      })
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [lastRefresh]);

  const core = data?.metrics?.core || {};
  const coreEntries = Object.entries(core);
  const upcoming = data?.metrics?.breakdown?.upcoming_events || [];
  const recent = data?.metrics?.breakdown?.recent_events || [];
  const pmSummary = data?.metrics?.breakdown?.prediction_market_summary;

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-sm font-bold text-slate-200">经济日历</h2>
          <p className="text-xs text-slate-500">
            19-DAL 官方日程（FOMC / CPI / 非农 / PPI），并关联 29 域预测市场阶梯命题，便于核查事件→市场映射是否合理。
          </p>
        </div>
        <button
          onClick={() => setLastRefresh(Date.now())}
          className="px-3 py-1.5 rounded-lg text-xs bg-indigo-600/20 text-indigo-400 hover:bg-indigo-600/30 transition-colors"
        >
          刷新
        </button>
      </div>

      {loading && <div className="text-xs text-slate-500">加载中…</div>}

      {!loading && error && (
        <div className="rounded-lg border border-red-500/30 bg-red-500/5 p-3 text-xs text-red-400">
          加载失败：{error}
        </div>
      )}

      {!loading && !error && (
        <>
          {/* 核心指标 */}
          {coreEntries.length > 0 && (
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
              {coreEntries.map(([k, v]) => (
                <div key={k} className="rounded-lg border border-slate-700/50 bg-slate-800/30 p-2.5">
                  <div className="text-[10px] text-slate-500">{k}</div>
                  <div className="text-sm font-semibold text-slate-200">{fmtMetric(v)}</div>
                </div>
              ))}
            </div>
          )}

          {/* 预测市场关联摘要 */}
          {pmSummary && (
            <div
              className={`rounded-lg border p-3 text-xs ${
                pmSummary.live_quotes
                  ? 'border-emerald-500/30 bg-emerald-500/5'
                  : 'border-amber-500/30 bg-amber-500/5'
              }`}
            >
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                <span className="font-semibold text-slate-200">预测市场关联</span>
                <span className="text-slate-400">
                  共 <span className="text-slate-200 font-medium">{pmSummary.total_linked_markets}</span> 个市场，
                  覆盖即将到来 <span className="text-slate-200 font-medium">{pmSummary.linked_events_in_upcoming}</span> 个事件
                </span>
                <span className="text-slate-500">来源 {pmSummary.source}</span>
                {pmSummary.live_quotes ? (
                  <span className="text-emerald-400">在线报价已生效（A 阶段连续采集）</span>
                ) : (
                  <span className="text-amber-400">
                    影子数据：在线概率/规模待 P2 连续采集部署后自动填充（degraded）
                  </span>
                )}
              </div>
            </div>
          )}

          {/* 即将到来事件 */}
          <div>
            <div className="text-xs font-semibold text-slate-300 mb-2">
              即将到来事件（{upcoming.length}）
            </div>
            {upcoming.length === 0 ? (
              <div className="text-xs text-slate-500 italic">无即将到来事件</div>
            ) : (
              <div className="space-y-1.5">
                {upcoming.map((e) => (
                  <EventRow key={e.event_id || e.event_time} e={e} />
                ))}
              </div>
            )}
          </div>

          {/* 近期事件 */}
          {recent.length > 0 && (
            <div>
              <div className="text-xs font-semibold text-slate-300 mb-2">
                近期事件（{recent.length}）
              </div>
              <div className="space-y-1.5">
                {recent.map((e) => (
                  <EventRow key={e.event_id || e.event_time} e={e} />
                ))}
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}

export default CalendarPanel;
