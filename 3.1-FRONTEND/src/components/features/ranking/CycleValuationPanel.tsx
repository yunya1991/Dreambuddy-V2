'use client';

// ============================================
// Tab2「周期估值策略」四块面板（P1–P4）
// ============================================
// 顺序固定：P1 四周期相位 → P2 资产类别推荐 → P3 估值模块排名 → P4 技术指标排名
// 硬约束：
// - 前端零重算（A19）：不排序、不归一、不补造数值；P2/P3/P4 均取后端已截断的 Top5
// - 四块独立空态（A23）：任一上游缺失只影响自己的区块，并显示原因码
// - P1 只经 /api/cycle/forecast（A21），不直读 theory_cycle.json / cycle_forecast.json

import { useQuery } from '@tanstack/react-query';
import { FORECAST_CYCLE_LABEL, PHASE_LABEL, type ForecastPhase } from '@/lib/cycle-forecast';
import {
  fetchCycleForecastPhases,
  fetchCycleValuation,
  type CycleValuationCoinRow,
  type CycleValuationTechRow,
} from '@/lib/v3/api/cycle-valuation';

export const ALLOC_NOTE = '参考配额，仅影响新开仓，不收缩已持仓';
export const TECH_NOTE = '只展示，不参与选币排序';
export const VALUATION_NOTE = '展示口径 V=(50−分位)/50，非收益预测';

/** 固定展示顺序（常量，非排序） */
export const CYCLE_DISPLAY_ORDER = ['kondratieff', 'kuznets', 'juglar', 'kitchin'] as const;

const BLOCKS = [
  { id: 'p1', title: 'P1 · 四周期相位' },
  { id: 'p2', title: 'P2 · 资产类别推荐' },
  { id: 'p3', title: 'P3 · 估值模块排名' },
  { id: 'p4', title: 'P4 · 技术指标排名' },
] as const;

function Block({
  id,
  title,
  note,
  reason,
  children,
}: {
  id: string;
  title: string;
  note?: string;
  reason?: string | null;
  children?: React.ReactNode;
}) {
  return (
    <section
      data-testid={`cv-block-${id}`}
      className="rounded-xl border border-slate-800 bg-slate-900/40 p-3"
    >
      <div className="flex items-baseline justify-between gap-2">
        <h3 className="text-xs font-semibold text-slate-200">{title}</h3>
        {reason && (
          <span className="text-[10px] text-amber-500/80" data-testid={`cv-reason-${id}`}>
            空态：{reason}
          </span>
        )}
      </div>
      {note && <p className="mt-1 text-[10px] text-slate-500">{note}</p>}
      <div className="mt-2">{children}</div>
    </section>
  );
}

function Empty({ text }: { text: string }) {
  return <p className="py-3 text-center text-[11px] text-slate-500">{text}</p>;
}

function PhaseRow({ phase }: { phase: ForecastPhase }) {
  const cycle = phase.cycle ?? '';
  const label = FORECAST_CYCLE_LABEL[cycle] ?? cycle;
  const phaseLabel = phase.phase ? PHASE_LABEL[phase.phase] ?? phase.phase : '未知';
  const span =
    phase.phase_from || phase.phase_to ? `${phase.phase_from ?? '?'} → ${phase.phase_to ?? '?'}` : '区间未定';

  return (
    <div className="flex items-center justify-between gap-2 py-1 text-[11px]">
      <span className="w-16 shrink-0 text-slate-400">{label}</span>
      <span className="text-slate-200">{phaseLabel}</span>
      <span className="truncate text-slate-500">{span}</span>
      {phase.disputed && <span className="shrink-0 text-amber-500/80">存疑</span>}
    </div>
  );
}

function CoinRow({ coin }: { coin: CycleValuationCoinRow }) {
  return (
    <div data-testid="cv-row" className="flex items-center justify-between gap-2 py-1 text-[11px]">
      <span className="w-14 shrink-0 text-slate-200">{coin.symbol}</span>
      <span className="rounded bg-indigo-600/20 px-1.5 py-0.5 text-[10px] text-indigo-300">
        {coin.tier}
      </span>
      <span className="text-slate-300">V {coin.v === null ? '—' : coin.v.toFixed(3)}</span>
      <span className="truncate text-slate-500">
        分位 {coin.percentile === null ? '—' : coin.percentile.toFixed(1)}
      </span>
    </div>
  );
}

function TechRow({ coin }: { coin: CycleValuationTechRow }) {
  return (
    <div data-testid="cv-row" className="flex items-center justify-between gap-2 py-1 text-[11px]">
      <span className="w-14 shrink-0 text-slate-200">{coin.symbol}</span>
      {coin.asset_class && (
        <span
          data-testid="cv-asset-class"
          className={
            coin.asset_class === 'us_stock'
              ? 'rounded bg-emerald-600/20 px-1.5 py-0.5 text-[10px] text-emerald-300'
              : 'rounded bg-indigo-600/20 px-1.5 py-0.5 text-[10px] text-indigo-300'
          }
        >
          {coin.asset_class === 'us_stock' ? '美股' : '币'}
        </span>
      )}
      <span className="text-slate-300">conf {coin.tech_conf}</span>
      <span className="rounded bg-slate-700/50 px-1.5 py-0.5 text-[10px] text-slate-300">
        {coin.tech_tier ?? '—'}
      </span>
      <span className="truncate text-slate-500">{coin.tech_main ?? '—'}</span>
    </div>
  );
}

export function CycleValuationPanel() {
  const phasesQuery = useQuery({
    queryKey: ['cycle', 'forecast', 'phases'],
    queryFn: fetchCycleForecastPhases,
    staleTime: 5 * 60 * 1000,
    retry: false,
  });

  const viewQuery = useQuery({
    queryKey: ['ranking', 'cycle-valuation'],
    queryFn: fetchCycleValuation,
    staleTime: 60 * 1000,
    refetchInterval: 5 * 60 * 1000,
    retry: false,
  });

  const phases = phasesQuery.data ?? null;
  const view = viewQuery.data ?? null;
  const allocation = view?.allocation ?? null;
  const valuation = view?.valuation ?? null;
  const technical = view?.technical ?? null;

  const phaseRows = CYCLE_DISPLAY_ORDER.map(key => ({
    key,
    phase: (phases ?? []).find(p => p.cycle === key) ?? null,
  }));
  const hasPhase = phaseRows.some(r => r.phase !== null);

  return (
    <div className="space-y-3" data-testid="cycle-valuation-panel">
      {view?.degraded && (
        <div className="rounded-lg border border-amber-600/30 bg-amber-500/10 px-3 py-2 text-[10px] text-amber-400/90">
          部分数据源不可用：{(view.degraded_reasons ?? []).join(' · ') || '未知原因'}
        </div>
      )}

      {BLOCKS.map(block => (
        <Block
          key={block.id}
          id={block.id}
          title={block.title}
          note={
            block.id === 'p2'
              ? ALLOC_NOTE
              : block.id === 'p3'
                ? VALUATION_NOTE
                : block.id === 'p4'
                  ? TECH_NOTE
                  : undefined
          }
          reason={
            block.id === 'p1'
              ? hasPhase
                ? null
                : phasesQuery.isLoading
                  ? null
                  : 'forecast_not_ready'
              : block.id === 'p2'
                ? allocation && allocation.classes.length > 0
                  ? null
                  : allocation?.reason ?? (viewQuery.isLoading ? null : 'alloc_missing')
                : block.id === 'p3'
                  ? valuation && valuation.coins.length > 0
                    ? null
                    : valuation?.reason ?? (viewQuery.isLoading ? null : 'val_unavailable')
                  : technical && technical.coins.length > 0
                    ? null
                    : technical?.reason ?? (viewQuery.isLoading ? null : 'tech_unavailable')
          }
        >
          {block.id === 'p1' &&
            (hasPhase ? (
              phaseRows
                .filter(r => r.phase !== null)
                .map(r => <PhaseRow key={r.key} phase={r.phase as ForecastPhase} />)
            ) : (
              <Empty text="四周期相位暂不可用" />
            ))}

          {block.id === 'p2' &&
            (allocation && allocation.classes.length > 0 ? (
              <>
                <div className="mb-1 flex items-center justify-between text-[10px] text-slate-500">
                  <span>
                    {allocation.as_of_quarter ?? '—'} · {allocation.saa_version ?? '—'} ·{' '}
                    {allocation.prior_level ?? '—'}
                  </span>
                  <span>band {allocation.band?.status ?? '—'}</span>
                </div>
                {allocation.classes.slice(0, 5).map(row => (
                  <div
                    key={row.asset}
                    data-testid="cv-row"
                    className="flex items-center justify-between gap-2 py-1 text-[11px]"
                  >
                    <span className="w-16 shrink-0 text-slate-200">{row.asset}</span>
                    <span className="text-slate-300">
                      rel {row.rel_delta >= 0 ? '+' : ''}
                      {(row.rel_delta * 100).toFixed(1)}%
                    </span>
                    <span className="truncate text-slate-500">
                      目标 {row.target_pct.toFixed(1)}% / SAA {row.saa_pct.toFixed(1)}%
                    </span>
                  </div>
                ))}
              </>
            ) : (
              <Empty text="资产类别推荐暂不可用" />
            ))}

          {block.id === 'p3' &&
            (valuation && valuation.coins.length > 0 ? (
              <>
                {valuation.coins.slice(0, 5).map(coin => (
                  <CoinRow key={coin.symbol ?? 'unknown'} coin={coin} />
                ))}
                <p className="mt-1 text-[10px] text-slate-600">
                  共 {valuation.total_ranked} 个币有值 · as_of {valuation.as_of ?? '—'}
                </p>
              </>
            ) : (
              <Empty text="估值模块无可用币种（上游估值未启用）" />
            ))}

          {block.id === 'p4' &&
            (technical && technical.coins.length > 0 ? (
              <>
                {technical.coins.slice(0, 5).map(coin => (
                  <TechRow key={coin.symbol ?? 'unknown'} coin={coin} />
                ))}
                <p className="mt-1 text-[10px] text-slate-600">
                  共 {technical.total_ranked} 个币有信号 · as_of {technical.as_of ?? '—'} · 来源{' '}
                  {technical.source === 'shadow' ? '影子日志' : '实时决策'}
                </p>
              </>
            ) : (
              <Empty text="技术指标排名暂不可用" />
            ))}
        </Block>
      ))}

      <p className="text-[10px] text-slate-600">
        周期相位与资产配额为宏观参考，不构成投资建议；不接止损、不改既有持仓。
      </p>
    </div>
  );
}
