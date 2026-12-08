'use client';

export interface CycleRegime {
  growth?: string | null;
  inflation?: string | null;
  quadrant?: string | null;
  prob?: Record<string, number | null> | null;
}

interface RegimeQuadrantCardProps {
  regime: CycleRegime | null;
  nextQuadrant?: Record<string, number | null> | null;
}

const QUADRANTS = [
  { id: 'reflation', label: '再通胀', growth: '↓', inflation: '↓' },
  { id: 'recovery', label: '复苏', growth: '↑', inflation: '↓' },
  { id: 'overheat', label: '过热', growth: '↑', inflation: '↑' },
  { id: 'stagflation', label: '滞胀', growth: '↓', inflation: '↑' },
] as const;

function pct(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value) ? `${(value * 100).toFixed(1)}%` : '—';
}

function heatClass(value: number | null | undefined, current: boolean): string {
  if (current) return 'border-indigo-400 bg-indigo-500/20 text-indigo-100';
  if (typeof value !== 'number') return 'border-slate-700/50 bg-slate-800/20 text-slate-500';
  if (value >= 0.4) return 'border-indigo-500/30 bg-indigo-500/10 text-slate-200';
  if (value >= 0.15) return 'border-slate-600/60 bg-slate-800/50 text-slate-300';
  return 'border-slate-700/50 bg-slate-900/20 text-slate-400';
}

export function RegimeQuadrantCard({ regime, nextQuadrant }: RegimeQuadrantCardProps) {
  return (
    <section
      data-testid="regime-quadrant-card"
      className="min-w-0 rounded-lg border border-slate-700/50 bg-slate-800/30 p-3 space-y-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-xs font-semibold text-slate-200">美林四象限 · 当前位置</h2>
          <p className="text-[11px] text-slate-500">颜色表示当前软分类概率，下一相位来自周期转移矩阵。</p>
        </div>
        <span className="text-[11px] text-slate-400">
          增长 {regime?.growth || '—'} · 通胀 {regime?.inflation || '—'}
        </span>
      </div>
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">
        {QUADRANTS.map((quadrant) => {
          const probability = regime?.prob?.[quadrant.id];
          const current = regime?.quadrant === quadrant.id;
          return (
            <div
              key={quadrant.id}
              data-testid={`quadrant-${quadrant.id}`}
              data-current={current ? 'true' : 'false'}
              className={`min-w-0 rounded-lg border p-2.5 space-y-1.5 ${heatClass(probability, current)}`}
            >
              <div className="flex items-center justify-between gap-1">
                <span className="text-xs font-semibold">{quadrant.label}</span>
                {current && (
                  <span className="rounded border border-indigo-300/40 px-1 py-0.5 text-[9px] text-indigo-200">
                    当前位置
                  </span>
                )}
              </div>
              <div className="text-[10px] opacity-70">
                增长 {quadrant.growth} / 通胀 {quadrant.inflation}
              </div>
              <div className="text-lg font-semibold">{pct(probability)}</div>
              <div className="text-[10px] opacity-75">
                下一相位 {pct(nextQuadrant?.[quadrant.id])}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}

export default RegimeQuadrantCard;
