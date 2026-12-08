'use client';

const HORIZONS = ['1d', '5d', '20d', '60d'] as const;
type Horizon = (typeof HORIZONS)[number];

export interface HorizonDistribution {
  p10?: number | null;
  p25?: number | null;
  p50?: number | null;
  p75?: number | null;
  p90?: number | null;
  n?: number | null;
  n_eff?: number | null;
}

export interface ForecastBaseline {
  direction?: string | null;
  strength?: number | null;
  confidence?: number | null;
  n?: number | null;
  n_eff?: number | null;
  hit_rate?: number | null;
  degraded?: string[] | null;
  horizons?: Partial<Record<Horizon, HorizonDistribution>> | null;
  next_quadrant?: Record<string, number | null> | null;
  per_quadrant?: Record<string, unknown> | null;
}

export interface ForecastData {
  target?: Record<string, unknown> | null;
  current?: ForecastBaseline | null;
  analog?: ForecastBaseline | null;
  cycle?: ForecastBaseline | null;
  sensitivity?: Record<string, unknown> | null;
}

interface ForecastFanChartProps {
  data: ForecastData | null;
}

function finite(value: number | null | undefined): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

function pct(value: number | null | undefined, digits = 2): string {
  return finite(value) ? `${(value * 100).toFixed(digits)}%` : '—';
}

function DistributionSvg({ title, horizons }: { title: string; horizons: ForecastBaseline['horizons'] }) {
  const rows = HORIZONS.map((key) => horizons?.[key]).filter(
    (row): row is HorizonDistribution => Boolean(row),
  );
  const values = rows.flatMap((row) => [row.p10, row.p25, row.p50, row.p75, row.p90]).filter(finite);
  if (values.length === 0) {
    return <div className="text-[11px] text-slate-500">无数值分布；不以其他基线补值。</div>;
  }

  const rawMin = Math.min(...values);
  const rawMax = Math.max(...values);
  const margin = rawMax === rawMin ? 0.01 : (rawMax - rawMin) * 0.08;
  const min = rawMin - margin;
  const max = rawMax + margin;
  const x = (index: number) => 24 + index * (272 / (HORIZONS.length - 1));
  const y = (value: number) => 126 - ((value - min) / (max - min)) * 104;
  const points = (key: 'p10' | 'p25' | 'p50' | 'p75' | 'p90') =>
    HORIZONS.map((horizon, index) => {
      const value = horizons?.[horizon]?.[key];
      return finite(value) ? `${x(index)},${y(value)}` : null;
    }).filter((point): point is string => Boolean(point));
  const p10 = points('p10');
  const p25 = points('p25');
  const p50 = points('p50');
  const p75 = points('p75');
  const p90 = points('p90');
  const complete = p10.length === HORIZONS.length && p90.length === HORIZONS.length;

  return (
    <svg
      viewBox="0 0 320 150"
      className="h-auto w-full max-w-full"
      role="img"
      aria-label={`${title} P10–P90 预测区间`}
    >
      <line x1="20" y1="126" x2="302" y2="126" stroke="#334155" strokeWidth="1" />
      {complete && (
        <polygon points={[...p10, ...p90.reverse()].join(' ')} fill="#6366f1" opacity="0.12" />
      )}
      {p25.length === HORIZONS.length && p75.length === HORIZONS.length && (
        <polygon points={[...p25, ...p75.reverse()].join(' ')} fill="#818cf8" opacity="0.2" />
      )}
      {p50.length > 1 && (
        <polyline points={p50.join(' ')} fill="none" stroke="#a5b4fc" strokeWidth="2" />
      )}
      {HORIZONS.map((horizon, index) => {
        const median = horizons?.[horizon]?.p50;
        return (
          <g key={horizon}>
            {finite(median) && <circle cx={x(index)} cy={y(median)} r="3" fill="#c7d2fe" />}
            <text x={x(index)} y="143" textAnchor="middle" fontSize="10" fill="#64748b">
              {horizon}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

function BaselineCard({
  kind,
  title,
  baseline,
}: {
  kind: 'current' | 'analog' | 'cycle';
  title: string;
  baseline: ForecastBaseline | null | undefined;
}) {
  const sampleN = baseline?.n ?? baseline?.horizons?.['20d']?.n;
  return (
    <article className="min-w-0 rounded-lg border border-slate-700/50 bg-slate-900/30 p-3 space-y-2">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="text-xs font-semibold text-slate-200">{title}</h3>
          <p className="text-[10px] text-slate-500">
            {kind === 'current' && '只读镜像当前门禁输出'}
            {kind === 'analog' && '加权历史邻域，不作基线融合'}
            {kind === 'cycle' && '象限转移 × 资产桶历史分布'}
          </p>
        </div>
        <span className="text-[10px] text-slate-500">n={sampleN ?? '—'}</span>
      </div>
      {kind === 'current' && (
        <div className="text-xs text-slate-300">
          方向 <span className="font-semibold text-indigo-300">{baseline?.direction || '—'}</span>
          <span className="ml-2 text-[10px] text-slate-500">n={baseline?.n ?? '—'}</span>
        </div>
      )}
      {kind === 'analog' && (
        <div className="text-[11px] text-slate-400">
          命中率 {pct(baseline?.hit_rate, 1)} · n={baseline?.n ?? '—'} · n_eff=
          {finite(baseline?.n_eff) ? baseline.n_eff.toFixed(1) : '—'}
        </div>
      )}
      <DistributionSvg title={title} horizons={baseline?.horizons} />
      <div className="space-y-1">
        {HORIZONS.map((horizon) => {
          const row = baseline?.horizons?.[horizon];
          if (!row) return null;
          const lowN = (row.n ?? 0) < 8;
          return (
            <div
              key={horizon}
              data-testid={`forecast-${kind}-${horizon}`}
              className={`min-w-0 rounded border border-slate-700/40 px-2 py-1.5 text-[10px] ${
                lowN ? 'opacity-50 grayscale' : 'text-slate-300'
              }`}
            >
              <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1">
                <span className="font-mono text-slate-400">{horizon}</span>
                <span>中位 {pct(row.p50)}</span>
                <span>
                  P10–P90 {pct(row.p10)} / {pct(row.p90)}
                </span>
                <span>
                  n={row.n ?? '—'} · n_eff={finite(row.n_eff) ? row.n_eff.toFixed(1) : '—'}
                </span>
                {lowN && <span className="text-slate-400">低样本</span>}
              </div>
            </div>
          );
        })}
      </div>
    </article>
  );
}

export function ForecastFanChart({ data }: ForecastFanChartProps) {
  return (
    <section
      data-testid="forecast-fan-chart"
      aria-label="三组独立预测基线"
      className="min-w-0 space-y-2"
    >
      <div>
        <h2 className="text-xs font-semibold text-slate-200">预测扇形 / 区间带</h2>
        <p className="text-[11px] text-slate-500">
          analog 为唯一主基线；current 与 cycle 仅作独立对照，三组结果禁止融合。
        </p>
      </div>
      <div className="grid min-w-0 grid-cols-1 xl:grid-cols-3 gap-3">
        <BaselineCard kind="current" title="现状输出" baseline={data?.current} />
        <BaselineCard kind="analog" title="历史类比 · 主基线" baseline={data?.analog} />
        <BaselineCard kind="cycle" title="周期先验 · 独立对照" baseline={data?.cycle} />
      </div>
    </section>
  );
}

export default ForecastFanChart;
