'use client';

// 八维状态面板（首期）：消费 visual_overview payload.eight_dim（23 域 feature_layer 投影）。
// 硬约束：前端零统计重算——raw / anchor / dev / pct 全部来自后端因果物化；
// 缺失/不可用维度灰显，不补 0、不插值、不跨类代填；
// 状态切换层（HMM/CUSUM）首期占位，不伪造状态带。
// 数据为 crypto 市场级代理（asset_scope=crypto_market_level），不假装 per-symbol 差异。

import { useEffect, useMemo, useState } from 'react';
import type { CSSProperties } from 'react';
import {
  CartesianGrid,
  ComposedChart,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { V3Badge, V3Empty } from '@/components';
import type {
  EightDimDimension,
  EightDimFactor,
  EightDimMatrix,
  EightDimPayload,
  EightDimSeriesPoint,
  VisualOverview,
} from './types';

function fmtTs(t: number): string {
  if (!Number.isFinite(t)) return '';
  const d = new Date(t * 1000);
  if (Number.isNaN(d.getTime())) return '';
  const mm = String(d.getMonth() + 1).padStart(2, '0');
  const dd = String(d.getDate()).padStart(2, '0');
  return `${mm}-${dd}`;
}

function fmtDate(t: number): string {
  if (!Number.isFinite(t)) return '—';
  const d = new Date(t * 1000);
  return Number.isNaN(d.getTime()) ? '—' : d.toISOString().slice(0, 10);
}

function fmt(v: number | null | undefined, digits = 3): string {
  return typeof v === 'number' && Number.isFinite(v) ? v.toFixed(digits) : '—';
}

const TOOLTIP_STYLE = {
  background: '#0f172a',
  border: '1px solid #1e293b',
  borderRadius: 8,
  fontSize: 11,
};

async function parseOverview(response: Response): Promise<VisualOverview> {
  const payload = (await response.json()) as VisualOverview;
  if (!response.ok || !payload.ok) {
    const detail = payload.error || 'overview_failed';
    throw new Error(response.ok ? detail : `HTTP ${response.status}: ${detail}`);
  }
  return payload;
}

// 偏离热力：>0 暖（rose）/ <0 冷（emerald），强度 |z|/3 归一；用内联 style 避免 Tailwind JIT 动态类名失效
function devCellStyle(dev: number | null): CSSProperties {
  if (dev === null || !Number.isFinite(dev)) return { backgroundColor: 'rgba(30,41,59,0.5)' };
  const mag = Math.min(1, Math.abs(dev) / 3);
  const alpha = 0.12 + mag * 0.45;
  return {
    backgroundColor: dev > 0 ? `rgba(244,63,94,${alpha})` : `rgba(16,185,129,${alpha})`,
  };
}

const STATUS_STYLE: Record<string, string> = {
  available: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300',
  ok: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300',
  unavailable: 'border-slate-800 bg-slate-900/60 text-slate-500',
};

function statusChip(status: string): string {
  return STATUS_STYLE[status] ?? 'border-slate-700 bg-slate-800/40 text-slate-400';
}

function FactorChart({ factor }: { factor: EightDimFactor }) {
  const series = factor.series ?? [];
  if (series.length === 0) {
    return (
      <div className="rounded-lg border border-dashed border-slate-800 bg-slate-900/30 px-3 py-5 text-center text-[11px] text-slate-500">
        {factor.unavailable_reason
          ? `无序列：${factor.unavailable_reason}`
          : '无序列（后端未产出，不补造）'}
      </div>
    );
  }
  const data = series.map((p: EightDimSeriesPoint) => ({
    x: fmtTs(p.t),
    raw: p.raw,
    anchor: p.anchor,
    dev: p.dev,
    pct: p.pct,
  }));
  return (
    <div className="space-y-2">
      <div className="rounded-lg border border-slate-800/60 bg-slate-900/30 p-2">
        <p className="mb-1 text-[10px] text-slate-500">
          raw + 主锚（{factor.anchor?.type ?? '—'} · {factor.anchor?.id ?? '—'}）
        </p>
        <ResponsiveContainer width="100%" height={190}>
          <ComposedChart data={data} margin={{ top: 6, right: 10, bottom: 0, left: 0 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
            <XAxis dataKey="x" tick={{ fontSize: 9, fill: '#64748b' }} minTickGap={40} />
            <YAxis tick={{ fontSize: 9, fill: '#64748b' }} width={56} domain={['auto', 'auto']} />
            <Tooltip contentStyle={TOOLTIP_STYLE} labelStyle={{ color: '#94a3b8' }} />
            <Line
              type="monotone"
              dataKey="raw"
              name="raw"
              stroke="#60a5fa"
              strokeWidth={1.4}
              dot={false}
              connectNulls={false}
              isAnimationActive={false}
            />
            <Line
              type="monotone"
              dataKey="anchor"
              name="anchor"
              stroke="#a78bfa"
              strokeWidth={1.1}
              dot={false}
              connectNulls={false}
              isAnimationActive={false}
            />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      <div className="rounded-lg border border-slate-800/60 bg-slate-900/30 p-2">
        <p className="mb-1 text-[10px] text-slate-500">偏离（robust z）</p>
        <ResponsiveContainer width="100%" height={110}>
          <ComposedChart data={data} margin={{ top: 6, right: 10, bottom: 0, left: 0 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
            <XAxis dataKey="x" tick={{ fontSize: 9, fill: '#64748b' }} minTickGap={40} />
            <YAxis tick={{ fontSize: 9, fill: '#64748b' }} width={56} domain={['auto', 'auto']} />
            <Tooltip contentStyle={TOOLTIP_STYLE} labelStyle={{ color: '#94a3b8' }} />
            <ReferenceLine y={0} stroke="#475569" strokeDasharray="4 3" />
            <Line
              type="monotone"
              dataKey="dev"
              name="dev"
              stroke="#fbbf24"
              strokeWidth={1.2}
              dot={false}
              connectNulls={false}
              isAnimationActive={false}
            />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      {factor.latest && (
        <div className="grid grid-cols-2 gap-1.5 text-[10px] sm:grid-cols-4">
          {[
            ['raw', fmt(factor.latest.raw)],
            ['anchor', fmt(factor.latest.anchor)],
            ['dev', fmt(factor.latest.dev)],
            ['pct', fmt(factor.latest.pct, 3)],
          ].map(([k, v]) => (
            <div key={k} className="rounded border border-slate-800 bg-slate-950/40 px-1.5 py-1">
              <dt className="text-slate-500">{k}</dt>
              <dd className="font-mono text-slate-200">{v}</dd>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function FactorCard({ factor }: { factor: EightDimFactor }) {
  return (
    <section className="min-w-0 rounded-xl border border-slate-800 bg-slate-900/40 p-3">
      <header className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <h3 className="truncate text-[12px] font-medium text-slate-200">{factor.factor_name}</h3>
          <p className="text-[9.5px] text-slate-500">
            主锚 {factor.anchor?.type ?? '—'} · {factor.anchor?.id ?? '—'} · n {factor.n}
            {factor.feature_definition_id ? (
              <span className="ml-1.5 font-mono text-slate-700">{factor.feature_definition_id}</span>
            ) : null}
          </p>
        </div>
        <span className={`shrink-0 rounded border px-1.5 py-0.5 text-[9px] ${statusChip(factor.status)}`}>
          {factor.status}
        </span>
      </header>
      <FactorChart factor={factor} />
      {/* 状态层占位：Phase 1e 未开放，不伪造状态带 */}
      <div className="mt-2 rounded-lg border border-dashed border-slate-800 bg-slate-950/30 px-3 py-2 text-center text-[10px] text-slate-600">
        状态切换层（Phase 1e · HMM/CUSUM）未开放 — 不伪造状态带
      </div>
      {factor.available_anchors.length > 0 && (
        <div className="mt-2 flex flex-wrap items-center gap-1">
          <span className="text-[9px] text-slate-600">可选锚：</span>
          {factor.available_anchors.map((a) => (
            <span
              key={`${a.type}-${a.id}`}
              className={`rounded border px-1 py-0.5 font-mono text-[9px] ${
                factor.anchor?.type === a.type && factor.anchor?.id === a.id
                  ? 'border-indigo-500/40 bg-indigo-500/15 text-indigo-200'
                  : 'border-slate-800 bg-slate-900 text-slate-500'
              }`}
            >
              {a.type}:{a.id}
            </span>
          ))}
        </div>
      )}
    </section>
  );
}

function MatrixHeatmap({ matrix }: { matrix: EightDimMatrix }) {
  const colLabels = matrix.col_labels.length ? matrix.col_labels : matrix.cols;
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse">
        <thead>
          <tr>
            <th className="px-2 py-1 text-left text-[9px] font-normal text-slate-500">维度</th>
            {colLabels.map((c, i) => (
              <th key={c} className="px-2 py-1 text-center text-[9px] font-normal text-slate-500">
                {c}
                {i === 0 ? (
                  <span className="ml-1 text-slate-700">· {matrix.value_unit}</span>
                ) : null}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {matrix.rows.map((row, ri) => {
            const rowValues = matrix.values[ri] ?? [];
            const rowStatus = matrix.status[ri];
            return (
              <tr key={row} className="border-b border-slate-800/50 last:border-0">
                <td className="px-2 py-1 text-[10.5px] text-slate-300">
                  <span className="font-mono">{row}</span>
                  <span className="ml-1.5 text-slate-500">{matrix.row_labels[ri]}</span>
                </td>
                {colLabels.map((_, ci) => {
                  const dev = rowValues[ci] ?? null;
                  const unavail = rowStatus === 'unavailable' || dev === null;
                  return (
                    <td key={ci} className="px-2 py-1 text-center">
                      {unavail ? (
                        <span className="block rounded bg-slate-800/60 py-1 text-[9px] text-slate-600">
                          unavailable
                        </span>
                      ) : (
                        <span
                          className="block rounded py-1 font-mono text-[10px]"
                          style={{
                            ...devCellStyle(dev),
                            color: Math.abs(dev as number) > 1.5 ? '#e2e8f0' : '#cbd5e1',
                          }}
                        >
                          {fmt(dev, 2)}
                        </span>
                      )}
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function EightDimBoard({ embedded = false }: { embedded?: boolean }) {
  const [eight, setEight] = useState<EightDimPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [active, setActive] = useState<string>('');

  useEffect(() => {
    let alive = true;
    setLoading(true);
    fetch('/api/visual/overview', { cache: 'no-store' })
      .then(parseOverview)
      .then((payload) => {
        if (!alive) return;
        const ed = payload.eight_dim ?? null;
        setEight(ed);
        setActive((cur) => {
          if (cur) return cur;
          const firstAvail = ed?.dimensions.find((d) => d.status === 'available')?.dimension;
          return firstAvail ?? ed?.dimensions[0]?.dimension ?? '';
        });
      })
      .catch((err: unknown) => {
        if (alive) setError(err instanceof Error ? err.message : 'fetch_failed');
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, []);

  const activeDim = useMemo<EightDimDimension | undefined>(
    () => eight?.dimensions.find((d) => d.dimension === active),
    [eight, active],
  );

  const unavailableNote = useMemo(() => {
    if (!activeDim || activeDim.status !== 'unavailable') return '';
    return (
      eight?.unavailable.find((n) => n.startsWith(activeDim.dimension)) ??
      `${activeDim.dimension} ${activeDim.label}：不可用`
    );
  }, [eight, activeDim]);

  const available = eight?.available !== false && Boolean(eight?.dimensions?.length);

  return (
    <div className="space-y-4">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          {embedded ? (
            <p className="text-[11px] text-slate-500">
              八维 · raw/锚/偏离只读，状态切换层 Phase 1e 占位
            </p>
          ) : (
            <>
              <h1 className="text-lg font-semibold text-slate-100">八维状态</h1>
              <p className="mt-1 text-xs text-slate-500">
                结构·动态·统计锚与偏离的只读可视化；不重算统计、不伪造缺失、不启动训练
              </p>
            </>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {eight?.as_of ? (
            <V3Badge variant="info" label={`数据截至 ${fmtDate(eight.as_of)}`} />
          ) : null}
          {eight?.cached ? <V3Badge variant="default" label="缓存命中" /> : null}
          {eight?.asset_scope ? (
            <V3Badge variant="default" label={eight.asset_scope} />
          ) : null}
        </div>
      </header>

      {error && (
        <V3Empty title="八维服务暂不可用" description={`${error}；可稍后刷新重试`} />
      )}

      {loading && !eight && (
        <div className="h-24 animate-pulse rounded-lg bg-slate-800/40" />
      )}

      {eight && !available && (
        <V3Empty
          title="八维数据暂不可用"
          description={eight.reason || eight.error || '后端未产出 eight_dim（FAIL-OPEN）；不占位伪造。'}
        />
      )}

      {eight && available && (
        <>
          {/* 维度选择 */}
          <nav className="flex flex-wrap items-center gap-1.5">
            {eight.dimensions.map((d) => {
              const on = d.dimension === active;
              const nAvail = d.factors.filter((f) => f.status === 'available').length;
              return (
                <button
                  key={d.dimension}
                  type="button"
                  onClick={() => setActive(d.dimension)}
                  className={`rounded-lg border px-2.5 py-1.5 text-left transition-colors ${
                    on
                      ? 'border-indigo-500/55 bg-indigo-500/10'
                      : 'border-slate-800 bg-slate-900/40 hover:border-slate-700'
                  }`}
                >
                  <span
                    className={`flex items-center gap-1.5 text-[11px] font-semibold ${
                      on ? 'text-indigo-200' : 'text-slate-300'
                    }`}
                  >
                    <span className="font-mono">{d.dimension}</span>
                    <span className="text-slate-400">{d.label}</span>
                    <span
                      className={`ml-0.5 inline-block h-1.5 w-1.5 rounded-full ${
                        d.status === 'available' ? 'bg-emerald-400' : 'bg-slate-600'
                      }`}
                    />
                    <span className="font-mono text-[9px] text-slate-600">
                      {nAvail}/{d.factors.length}
                    </span>
                  </span>
                </button>
              );
            })}
          </nav>

          {/* 维度详情 */}
          {activeDim ? (
            activeDim.status === 'unavailable' ? (
              <V3Empty
                title={`${activeDim.dimension} ${activeDim.label} 暂不可用`}
                description={
                  unavailableNote || '样本不足或无数据，不计算锚点偏离，不补造。'
                }
              />
            ) : (
              <div className="grid gap-3 lg:grid-cols-2">
                {activeDim.factors.map((f) => (
                  <FactorCard key={f.factor_name} factor={f} />
                ))}
              </div>
            )
          ) : null}

          {/* 偏离热力矩阵 */}
          <section className="rounded-xl border border-slate-800 bg-slate-900/40 p-3.5">
            <header className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-[12.5px] font-medium text-slate-200">{eight.matrix.title}</h2>
                <p className="text-[10px] text-slate-500">
                  每维取首个可用因子最新 robust-z 偏离；单位 {eight.matrix.value_unit}
                </p>
              </div>
              {eight.matrix.market_level_proxy && (
                <V3Badge variant="warning" label="市场级代理" />
              )}
            </header>
            <MatrixHeatmap matrix={eight.matrix} />
            <p className="mt-2 text-[10px] text-slate-500">
              偏离 {'>'} 0 暖（rose）/ {'<'} 0 冷（emerald），强度按 |z|/3 归一；首期单列 crypto，跨资产列后续立项采集。
            </p>
          </section>

          {/* 因子明细表 */}
          <section className="rounded-xl border border-slate-800 bg-slate-900/40 p-3.5">
            <header className="mb-2">
              <h2 className="text-[12.5px] font-medium text-slate-200">因子明细</h2>
              <p className="text-[10px] text-slate-500">
                P0 因子清单 × 主锚；n 为有效观测点，latest_dev / latest_pct 取最新物化值
              </p>
            </header>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse">
                <thead>
                  <tr className="border-b border-slate-800">
                    {eight.table.columns.map((c) => (
                      <th
                        key={c}
                        className="px-2 py-1 text-left text-[9px] font-normal text-slate-500"
                      >
                        {c}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {eight.table.rows.map((row, ri) => (
                    <tr key={ri} className="border-b border-slate-800/50 last:border-0">
                      {row.map((cell, ci) => {
                        const col = eight.table.columns[ci];
                        const isNum =
                          col === 'n' || col === 'latest_dev' || col === 'latest_pct';
                        return (
                          <td
                            key={ci}
                            className={`px-2 py-1 text-[10px] ${
                              isNum
                                ? 'text-right font-mono text-slate-300'
                                : 'text-slate-400'
                            }`}
                          >
                            {cell === null || cell === undefined ? '—' : String(cell)}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          {/* 诚实口径 */}
          <section className="rounded-xl border border-slate-800 bg-slate-900/40 p-3.5">
            <h2 className="text-[12.5px] font-medium text-slate-200">数据口径与状态诚实</h2>
            <dl className="mt-2 grid grid-cols-1 gap-2 text-[11px] sm:grid-cols-2">
              <div>
                <dt className="text-slate-500">available_at 口径</dt>
                <dd className="text-slate-300">
                  {eight.availability_basis ?? '—'}（观测日结束即视为可见，不宣称真实发布滞后）
                </dd>
              </div>
              <div>
                <dt className="text-slate-500">资产范围</dt>
                <dd className="text-slate-300">
                  {eight.asset_scope ?? '—'}；symbols {eight.symbols?.join(' / ') ?? '—'}
                </dd>
              </div>
              <div>
                <dt className="text-slate-500">不可用维度</dt>
                <dd className="text-slate-300">
                  {eight.unavailable.length ? eight.unavailable.join('；') : '无'}
                </dd>
              </div>
              <div>
                <dt className="text-slate-500">状态切换层</dt>
                <dd className="text-slate-300">{eight.state_layer.reason}</dd>
              </div>
            </dl>
            <p className="mt-2 text-[10px] leading-relaxed text-slate-500">
              前端零统计重算：raw / anchor / dev / pct 全部来自 23 域 feature_layer 因果物化（PIT 单边，前缀不变）；
              C6 / C7 本地样本不足或无数据 → 灰显 unavailable，不补 0、不插值、不跨类代填；
              物化结果仅用于可视化，不进入训练（训练接入须另起 SPEC 预注册）。
            </p>
          </section>
        </>
      )}
    </div>
  );
}

export default EightDimBoard;
