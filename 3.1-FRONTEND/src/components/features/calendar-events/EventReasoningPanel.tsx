'use client';

import { useCallback, useEffect, useState } from 'react';

interface MacroSummary {
  available: boolean;
  event_type: string | null;
  phase: string | null;
  regime: string | null;
  direction: string | null;
  strength: number | null;
  confidence: number | null;
  open_block: string | null;
  tighten_only: boolean | null;
  reason: string | null;
  chain_trace: string[];
}

interface ArbiterSummary {
  mode?: string | null;
  version?: string | null;
  applied?: boolean | null;
  killed?: boolean | null;
  reason?: string | null;
  error?: string | null;
}

interface AssetImpact {
  bucket: string;
  direction?: string | null;
  sensitivity?: number | null;
  block_side?: string | null;
  blockable?: boolean | null;
  event_class?: string | null;
  event_type?: string | null;
  tier?: string | null;
  strength?: number | null;
  confidence?: number | null;
  expires_at?: string | null;
  reason?: string | null;
  conflict?: boolean;
  sources?: Array<Record<string, unknown>>;
}

interface OpenBlockState {
  mode?: string | null;
  by_bucket?: Record<
    string,
    { mode?: string | null; reason?: string | null; decision_id?: string | null }
  > | null;
}

interface CurrentState {
  updated_at: string | null;
  state: string | null;
  mode: string | null;
  reason: string | null;
  open_block_global?: OpenBlockState | null;
  active_since: string | null;
  active_direction: string | null;
  targets: unknown[];
  macro: MacroSummary;
  arbiter?: ArbiterSummary | null;
  asset_impacts?: AssetImpact[];
}

interface HistoryItem {
  audit_id: string | null;
  updated_at: string | null;
  state: string | null;
  reason: string | null;
  macro: MacroSummary;
}

interface ShadowClose {
  shadow: boolean;
  ts: string | null;
  symbol: string | null;
  pos_side: string | null;
  qty: number | null;
  entry_px: number | null;
  veto_strength: number | null;
  asset_class: string | null;
  event_id: string | null;
  elapsed_h: number | null;
  would_be_pnl: number | null;
  px_24h_later: number | null;
}

interface EventReasoningData {
  current: CurrentState | null;
  history: HistoryItem[];
  shadow_closes?: ShadowClose[];
  meta: { source: string[]; data_quality: string; last_update?: string | null };
  timestamp?: string;
  error?: string;
}

function fmtTime(v: string | null | undefined): string {
  if (!v) return '—';
  const d = new Date(v);
  return Number.isFinite(d.getTime()) ? d.toLocaleString('zh-CN', { hour12: false }) : v;
}

function fmtNum(v: number | null | undefined, digits = 2): string {
  return typeof v === 'number' && Number.isFinite(v) ? v.toFixed(digits) : '—';
}

function directionColor(dir: string | null | undefined): string {
  if (dir === 'short') return 'text-red-400';
  if (dir === 'long') return 'text-emerald-400';
  return 'text-slate-400';
}

function stateColor(s: string | null | undefined): string {
  if (s === 'active') return 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30';
  if (s === 'inactive') return 'bg-slate-700/40 text-slate-400 border-slate-600/40';
  return 'bg-slate-700/40 text-slate-400 border-slate-600/40';
}

const BUCKET_LABELS: Record<string, string> = {
  crypto_l1l2: 'Crypto L1/L2',
  crypto_l3l4: 'Crypto L3/L4',
  us_index: 'US 指数',
  us_etf: 'US ETF',
  us_stock: 'US 个股',
  precious_metal: '贵金属',
  energy: '能源',
  industrial_metal: '工业金属',
  rates_credit: '利率/信用',
  fx: '外汇',
  apac_index: '亚太指数',
  cn_equity: '中国权益',
};

const BUCKET_GROUPS: Array<{ key: string; label: string; buckets: string[] }> = [
  { key: 'crypto', label: '加密资产', buckets: ['crypto_l1l2', 'crypto_l3l4'] },
  { key: 'us_equity', label: '美股', buckets: ['us_index', 'us_etf', 'us_stock'] },
  { key: 'commodity', label: '商品', buckets: ['precious_metal', 'energy', 'industrial_metal'] },
  { key: 'rates_fx', label: '利率与外汇', buckets: ['rates_credit', 'fx'] },
  { key: 'asia', label: '亚太 / 中国', buckets: ['apac_index', 'cn_equity'] },
];

function blockSideLabel(side: string | null | undefined): string {
  if (side === 'long') return '拦多';
  if (side === 'short') return '拦空';
  if (side === 'both') return '双向禁开';
  return '仅观察 / 收紧';
}

function blockSideClass(side: string | null | undefined): string {
  if (side === 'both') return 'border-red-500/40 bg-red-500/10 text-red-300';
  if (side === 'long' || side === 'short') return 'border-amber-500/40 bg-amber-500/10 text-amber-300';
  return 'border-slate-600/40 bg-slate-700/40 text-slate-400';
}

function blockSideBar(side: string | null | undefined): string {
  if (side === 'both') return 'bg-red-400';
  if (side === 'long' || side === 'short') return 'bg-amber-400';
  return 'bg-slate-500';
}

// chain_trace 中与方向结论相关的步骤高亮
function traceStepClass(step: string): string {
  if (step.includes('→')) {
    if (step.includes('short') || step.includes('block_both') || step.includes('tighten_only')) {
      return 'border-red-500/30 bg-red-500/5';
    }
    if (step.includes('long')) return 'border-emerald-500/30 bg-emerald-500/5';
    return 'border-indigo-500/30 bg-indigo-500/5';
  }
  return 'border-slate-700 bg-slate-800/40';
}

function ChainTrace({ trace, compact = false }: { trace: string[]; compact?: boolean }) {
  if (!trace || trace.length === 0) {
    return <div className="text-xs text-slate-500 italic">无推理链（chain_trace 为空）</div>;
  }
  return (
    <ol className={`space-y-1.5 ${compact ? '' : ''}`}>
      {trace.map((step, i) => (
        <li
          key={i}
          className={`flex gap-2 items-start rounded border px-2.5 py-1.5 text-xs ${traceStepClass(step)}`}
        >
          <span className="shrink-0 w-5 text-right font-mono text-slate-500">{i + 1}</span>
          <span className="text-slate-200 break-all">{step}</span>
        </li>
      ))}
    </ol>
  );
}

function AssetImpactCard({ impact }: { impact: AssetImpact }) {
  const sensitivity =
    typeof impact.sensitivity === 'number' ? Math.max(0, Math.min(1, impact.sensitivity)) : 0;
  const conflict = Boolean(impact.conflict);
  return (
    <div
      className={`rounded-lg border p-2.5 space-y-1.5 ${
        conflict ? 'border-red-500/40 bg-red-500/5' : 'border-slate-700/50 bg-slate-800/30'
      }`}
    >
      <div className="flex items-center justify-between gap-1">
        <span className="text-xs font-semibold text-slate-200">
          {BUCKET_LABELS[impact.bucket] || impact.bucket}
        </span>
        <div className="flex items-center gap-1">
          {impact.event_class && (
            <span
              className={`text-[10px] px-1 py-0.5 rounded border ${
                impact.event_class === 'A_calendar'
                  ? 'border-indigo-500/40 bg-indigo-500/10 text-indigo-300'
                  : 'border-cyan-500/40 bg-cyan-500/10 text-cyan-300'
              }`}
            >
              {impact.event_class === 'A_calendar' ? 'A' : 'B'}
            </span>
          )}
          {impact.tier && (
            <span className="text-[10px] px-1 py-0.5 rounded bg-slate-700/50 text-slate-400">
              {impact.tier}
            </span>
          )}
        </div>
      </div>
      <div className="flex items-center justify-between text-[11px]">
        <span className={`font-semibold ${directionColor(impact.direction)}`}>
          {impact.direction || 'neutral'}
        </span>
        <span className={`px-1.5 py-0.5 rounded border ${blockSideClass(impact.block_side)}`}>
          {blockSideLabel(impact.block_side)}
        </span>
      </div>
      {typeof impact.confidence === 'number' && impact.confidence < 0.55 && (
        <div className="text-[10px] text-amber-400/80">
          方向为事件矩阵的预期影响方向；置信度偏低，门禁按低置信处理，仅供观察
        </div>
      )}
      <div>
        <div className="flex justify-between text-[10px] text-slate-500">
          <span>敏感度</span>
          <span>{fmtNum(sensitivity, 2)}</span>
        </div>
        <div className="h-1.5 rounded bg-slate-700/50 overflow-hidden">
          <div
            className={`h-full ${blockSideBar(impact.block_side)}`}
            style={{ width: `${Math.round(sensitivity * 100)}%` }}
          />
        </div>
      </div>
      <div className="grid grid-cols-2 gap-1 text-[10px] text-slate-500">
        <span>
          强度 <span className="text-slate-300">{fmtNum(impact.strength)}</span>
        </span>
        <span>
          置信 <span className="text-slate-300">{fmtNum(impact.confidence)}</span>
        </span>
      </div>
      {impact.expires_at && (
        <div className="text-[10px] text-slate-500">到期 {fmtTime(impact.expires_at)}</div>
      )}
      {impact.reason && (
        <div className="text-[10px] text-slate-500 break-all">{impact.reason}</div>
      )}
      {conflict && <div className="text-[10px] text-red-400">A/B 冲突 → 该桶双边禁开</div>}
    </div>
  );
}

function AssetImpactBoard({
  impacts,
  arbiter,
  openBlockGlobal,
}: {
  impacts: AssetImpact[];
  arbiter?: ArbiterSummary | null;
  openBlockGlobal?: OpenBlockState | null;
}) {
  const byBucket = new Map(impacts.map((impact) => [impact.bucket, impact]));
  return (
    <div className="rounded-lg border border-slate-700/50 bg-slate-900/20 p-3 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="text-xs font-semibold text-slate-200">资产影响看板（按资产族）</div>
          <div className="text-[11px] text-slate-500">
            同一事件对不同资产影响不同；仅风险桶拦截开仓，观察桶只展示。当前 open_block:{' '}
            {openBlockGlobal?.mode || 'none'}
          </div>
        </div>
        {arbiter && (
          <div className="flex flex-wrap items-center gap-1 text-[10px]">
            <span className="px-1.5 py-0.5 rounded border border-slate-600/40 bg-slate-700/40 text-slate-300">
              {arbiter.mode || '—'}
            </span>
            <span
              className={`px-1.5 py-0.5 rounded border ${
                arbiter.applied
                  ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                  : 'border-slate-600/40 bg-slate-700/40 text-slate-400'
              }`}
            >
              {arbiter.applied ? 'live' : 'shadow'}
            </span>
            {arbiter.killed && (
              <span className="px-1.5 py-0.5 rounded border border-red-500/40 bg-red-500/10 text-red-300">
                KILL
              </span>
            )}
            {arbiter.reason && <span className="text-slate-500">{arbiter.reason}</span>}
          </div>
        )}
      </div>
      {impacts.length === 0 && (
        <div className="rounded border border-amber-500/30 bg-amber-500/5 p-2 text-[11px] text-amber-400/90">
          当前无活跃事件影响；arbiter 每 60s 更新，页面每 30s 同步。
        </div>
      )}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
        {BUCKET_GROUPS.map((group) => (
          <div key={group.key} className="space-y-2">
            <div className="text-[11px] font-semibold text-slate-400 border-b border-slate-700/50 pb-1">
              {group.label}
            </div>
            {group.buckets.map((bucket) => {
              const impact = byBucket.get(bucket);
              return impact ? (
                <AssetImpactCard key={bucket} impact={impact} />
              ) : (
                <div
                  key={bucket}
                  className="rounded-lg border border-slate-700/30 bg-slate-800/10 p-2 text-[10px] text-slate-600"
                >
                  {BUCKET_LABELS[bucket] || bucket} · 无影响
                </div>
              );
            })}
          </div>
        ))}
      </div>
    </div>
  );
}

function MacroCard({ macro, label }: { macro: MacroSummary; label: string }) {
  if (!macro || !macro.available) {
    return (
      <div className="rounded-lg border border-slate-700/50 bg-slate-800/30 p-3">
        <div className="text-xs text-slate-500">{label}：无活跃宏观事件推理（macro unavailable）</div>
      </div>
    );
  }
  return (
    <div className="rounded-lg border border-slate-700/50 bg-slate-800/30 p-3 space-y-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs font-semibold text-slate-300">{label}</span>
        <span className="text-[10px] uppercase tracking-wide text-slate-500">{macro.event_type || '—'}</span>
        <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-700/50 text-slate-300">{macro.phase || '—'}</span>
        {macro.regime && (
          <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-700/50 text-slate-400">regime={macro.regime}</span>
        )}
      </div>
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
        <div>
          <div className="text-slate-500">方向</div>
          <div className={`font-semibold ${directionColor(macro.direction)}`}>{macro.direction || 'neutral'}</div>
        </div>
        <div>
          <div className="text-slate-500">强度</div>
          <div className="text-slate-200">{fmtNum(macro.strength)}</div>
        </div>
        <div>
          <div className="text-slate-500">置信度</div>
          <div className="text-slate-200">{fmtNum(macro.confidence)}</div>
        </div>
        <div>
          <div className="text-slate-500">open_block</div>
          <div className="text-slate-200">{macro.open_block || '—'}</div>
        </div>
      </div>
      {macro.reason && (
        <div className="text-xs text-slate-400">
          <span className="text-slate-500">reason：</span>
          {macro.reason}
        </div>
      )}
      <div>
        <div className="text-[11px] text-slate-500 mb-1.5">推理链路 chain_trace</div>
        <ChainTrace trace={macro.chain_trace} />
      </div>
    </div>
  );
}

export function EventReasoningPanel() {
  const [data, setData] = useState<EventReasoningData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [lastRefresh, setLastRefresh] = useState<number>(0);
  const [autoRefresh, setAutoRefresh] = useState(true);

  const load = useCallback(async (force = false, silent = false) => {
    if (!silent) setLoading(true);
    try {
      const res = await fetch(
        `/api/fundamental/event-reasoning${force ? '?force=1' : ''}`,
        { cache: 'no-store' },
      );
      const d: EventReasoningData = await res.json();
      setData(d);
      setError(d?.error || null);
      setLastRefresh(Date.now());
    } catch (e) {
      setError(String(e));
    } finally {
      if (!silent) setLoading(false);
    }
  }, []);

  useEffect(() => {
    load(false, false);
  }, [load]);

  // 30s 自动同步（页面不可见时暂停）；gate 每 60s 更新，API 侧缓存 15s
  useEffect(() => {
    if (!autoRefresh) return;
    const timer = setInterval(() => {
      if (document.visibilityState === 'visible') load(false, true);
    }, 30_000);
    return () => clearInterval(timer);
  }, [autoRefresh, load]);

  const current = data?.current;
  const history = data?.history || [];
  const shadowCloses = data?.shadow_closes || [];
  const isSample = (data?.meta?.source || []).includes('sample_dev');

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-sm font-bold text-slate-200">29 域事件驱动推理链路</h2>
          <p className="text-xs text-slate-500">
            展示宏观事件 → 政策预期 → 实际利率 → 风险资产方向的推理链（chain_trace），便于核查推理是否合理。
          </p>
        </div>
        <div className="flex items-center gap-3">
          <label className="flex items-center gap-1 text-[11px] text-slate-500">
            <input
              type="checkbox"
              checked={autoRefresh}
              onChange={(e) => setAutoRefresh(e.target.checked)}
              className="accent-indigo-500"
            />
            自动 30s
          </label>
          <button
            onClick={() => load(true, false)}
            className="px-3 py-1.5 rounded-lg text-xs bg-indigo-600/20 text-indigo-400 hover:bg-indigo-600/30 transition-colors"
          >
            刷新
          </button>
        </div>
      </div>

      {loading && <div className="text-xs text-slate-500">加载中…</div>}

      {!loading && error && (
        <div className="rounded-lg border border-red-500/30 bg-red-500/5 p-3 text-xs text-red-400">
          加载失败：{error}
        </div>
      )}

      {!loading && !error && (
        <>
          {/* 状态条 */}
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className={`px-2 py-0.5 rounded border ${stateColor(current?.state)}`}>
              state: {current?.state || 'unknown'}
            </span>
            <span className="px-2 py-0.5 rounded border border-slate-600/40 bg-slate-700/40 text-slate-300">
              mode: {current?.mode || '—'}
            </span>
            {current?.arbiter && (
              <span
                className={`px-2 py-0.5 rounded border ${
                  current.arbiter.applied
                    ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                    : 'border-slate-600/40 bg-slate-700/40 text-slate-400'
                }`}
              >
                arbiter: {current.arbiter.mode || '—'} · {current.arbiter.applied ? 'live' : 'shadow'}
                {current.arbiter.killed ? ' · KILL' : ''}
              </span>
            )}
            <span className="text-slate-500">
              数据: {fmtTime(current?.updated_at || data?.meta?.last_update)}
              {lastRefresh ? ` · UI ${new Date(lastRefresh).toLocaleTimeString()}` : ''}
            </span>
            {isSample && (
              <span className="px-2 py-0.5 rounded border border-amber-500/40 bg-amber-500/10 text-amber-400">
                开发样本预览（sample_dev）— 非实盘实时数据
              </span>
            )}
            {current?.active_direction && (
              <span className={`font-semibold ${directionColor(current.active_direction)}`}>
                active_direction: {current.active_direction}
              </span>
            )}
          </div>

          {/* 当前推理 */}
          {current ? (
            <>
              <MacroCard macro={current.macro} label="当前推理（最新 VetoState）" />
              <AssetImpactBoard
                impacts={current.asset_impacts || []}
                arbiter={current.arbiter}
                openBlockGlobal={current.open_block_global}
              />
            </>
          ) : (
            <div className="rounded-lg border border-slate-700/50 bg-slate-800/30 p-3 text-xs text-slate-500">
              无 VetoState 数据（29 域 runtime/event_veto_state.json 缺失或未运行）
            </div>
          )}

          {/* 历史审计 */}
          <div>
            <div className="text-xs font-semibold text-slate-300 mb-2">
              最近审计历史（event_gate_audit · {history.length} 条）
            </div>
            {history.length === 0 ? (
              <div className="text-xs text-slate-500 italic">无审计记录</div>
            ) : (
              <div className="space-y-1.5">
                {history.map((h) => {
                  const key = h.audit_id || String(h.updated_at);
                  const open = expanded[key];
                  return (
                    <div
                      key={key}
                      className="rounded-lg border border-slate-700/50 bg-slate-800/20 p-2.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2 text-xs">
                          <span className="text-slate-500 font-mono">{h.audit_id || '—'}</span>
                          <span className="text-slate-400">{fmtTime(h.updated_at)}</span>
                          <span className={`px-1.5 py-0.5 rounded border ${stateColor(h.state)}`}>
                            {h.state}
                          </span>
                          {h.macro?.available ? (
                            <span className={`font-semibold ${directionColor(h.macro.direction)}`}>
                              {h.macro.event_type} · {h.macro.direction} · conf={fmtNum(h.macro.confidence)}
                            </span>
                          ) : (
                            <span className="text-slate-500">macro unavailable</span>
                          )}
                        </div>
                        {h.macro?.chain_trace?.length > 0 && (
                          <button
                            onClick={() => setExpanded((p) => ({ ...p, [key]: !p[key] }))}
                            className="text-[11px] text-indigo-400 hover:text-indigo-300 shrink-0"
                          >
                            {open ? '收起链路' : `展开链路 (${h.macro.chain_trace.length})`}
                          </button>
                        )}
                      </div>
                      {h.reason && <div className="text-[11px] text-slate-500 mt-1">{h.reason}</div>}
                      {open && h.macro?.chain_trace?.length > 0 && (
                        <div className="mt-2">
                          <ChainTrace trace={h.macro.chain_trace} compact />
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* 影子平仓（G-15） */}
          <div>
            <div className="flex flex-wrap items-center gap-2 mb-2">
              <div className="text-xs font-semibold text-slate-300">
                影子平仓（would-close · {shadowCloses.length} 条）
              </div>
              <span className="text-[10px] px-1.5 py-0.5 rounded border border-amber-500/40 bg-amber-500/10 text-amber-400">
                影子 · 未真实成交
              </span>
            </div>
            <div className="text-[11px] text-slate-500 mb-2">
              影子模式只枚举“本会平”的逆向持仓、不下单；反事实 PnL 为平仓后收益（&gt;0 表示平仓方向正确），仅供参考。
            </div>
            {shadowCloses.length === 0 ? (
              <div className="text-xs text-slate-500 italic">无影子平仓记录</div>
            ) : (
              <div className="space-y-1.5">
                {shadowCloses
                  .slice()
                  .reverse()
                  .map((s, i) => {
                    const pnl = s.would_be_pnl;
                    return (
                      <div
                        key={`${s.symbol}-${s.ts}-${i}`}
                        className="rounded-lg border border-amber-500/20 bg-amber-500/5 p-2.5"
                      >
                        <div className="flex flex-wrap items-center gap-2 text-xs">
                          <span className="text-[10px] px-1.5 py-0.5 rounded border border-amber-500/40 bg-amber-500/10 text-amber-400">
                            影子
                          </span>
                          <span className="font-mono text-slate-200">{s.symbol || '—'}</span>
                          <span className={`font-semibold ${directionColor(s.pos_side)}`}>
                            {s.pos_side || '—'}
                          </span>
                          <span className="text-slate-400">{fmtTime(s.ts)}</span>
                          <span className="text-slate-500">强度 {fmtNum(s.veto_strength)}</span>
                          <span className="text-slate-500">距事件 {fmtNum(s.elapsed_h, 1)}h</span>
                          {s.asset_class && <span className="text-slate-500">{s.asset_class}</span>}
                        </div>
                        <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 mt-1.5 text-[11px]">
                          <div>
                            <span className="text-slate-500">qty </span>
                            <span className="text-slate-200">{fmtNum(s.qty, 4)}</span>
                          </div>
                          <div>
                            <span className="text-slate-500">entry </span>
                            <span className="text-slate-200">{fmtNum(s.entry_px, 4)}</span>
                          </div>
                          <div>
                            <span className="text-slate-500">24h价 </span>
                            <span className="text-slate-200">{fmtNum(s.px_24h_later, 4)}</span>
                          </div>
                          <div>
                            <span className="text-slate-500">反事实PnL </span>
                            <span
                              className={
                                pnl == null
                                  ? 'text-slate-400'
                                  : pnl > 0
                                    ? 'text-emerald-400'
                                    : 'text-red-400'
                              }
                            >
                              {pnl == null ? '待回填' : `${(pnl * 100).toFixed(2)}%`}
                            </span>
                          </div>
                        </div>
                      </div>
                    );
                  })}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
