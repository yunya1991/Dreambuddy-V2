'use client';

// 周期总览（P1：纯前端合并，零计算、零推断）
// 数据：/api/theory/contract（62 契约只读）+ /api/cycle（40 运行时只读）
// 红线：只渲染契约字段与后端产物；缺数据灰显「未接入」，不补造相位

import { useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { queryKey, queryStaleTime } from '@/lib/query-keys';
import { useHalvingCycle } from './useHalvingCycle';
import { useTheoryCycle, type MacroLayer } from './useTheoryCycle';

interface PhaseRow {
  phase?: string;
  from?: string;
  to?: string;
}

interface ContractCycle {
  evidence_level?: string;
  compute_policy?: { allowed?: string[] };
  phase_table?: { cycle?: string; phases?: PhaseRow[]; disputed?: boolean };
  phase_table_version?: string;
}

interface TheoryContract {
  cycles?: Record<string, ContractCycle>;
  nesting?: { ratio?: string; ratio_meaning?: string; consistency_rule?: string; evidence_level?: string };
  consumer_rules?: { fail_open?: string };
}

interface TheoryApiResponse {
  success: boolean;
  fail_open?: boolean;
  contract?: TheoryContract;
  version?: string | null;
  reviewed_by?: string | null;
  error?: string;
}

interface CycleApiResponse {
  success: boolean;
  effective_confidence?: string | null;
  cycle_state?: {
    real_cycle?: {
      anchor?: string;
      current_month?: string;
      state?: string;
      last_change?: string;
      confidence?: string;
    };
  };
  strategy_mapping?: {
    inputs?: { quadrant?: string; quadrant_confidence?: string; effective_confidence?: string };
    strategy_suggestion?: { stance?: string; position_band_pct?: [number, number] };
  };
  error?: string;
}

const PHASE_LABEL: Record<string, string> = {
  recovery: '回升',
  prosperity: '繁荣',
  recession: '衰退',
  depression: '萧条',
  expansion: '扩张',
  contraction: '收缩',
  undetermined_endpoint: '端点未定',
  passive_destock: '被动去库',
  active_restock: '主动补库',
  passive_restock: '被动补库',
  active_destock: '主动去库',
};

const PHASE_STYLE: Record<string, string> = {
  recovery: 'bg-emerald-500/15',
  prosperity: 'bg-amber-500/15',
  recession: 'bg-orange-500/15',
  depression: 'bg-red-500/15',
};

const TIMELINE_FROM = 1982;
const TIMELINE_TO = 2035;

function pct(year: number): number {
  const raw = ((year - TIMELINE_FROM) / (TIMELINE_TO - TIMELINE_FROM)) * 100;
  return Math.max(0, Math.min(100, raw));
}

function phaseAt(phases: PhaseRow[] | undefined, year: number): PhaseRow | null {
  if (!phases) return null;
  return phases.find((p) => Number(p.from) <= year && year < Number(p.to)) ?? null;
}

function yearOf(month?: string | null): number | null {
  if (!month) return null;
  const year = Number(String(month).slice(0, 4));
  return Number.isFinite(year) ? year : null;
}

function MacroBands({
  layer,
  currentYear,
  tone,
}: {
  layer?: MacroLayer | null;
  currentYear: number;
  tone: 'normal' | 'shadow';
}) {
  if (!layer || !layer.phase) {
    return (
      <div className="absolute inset-0 flex items-center justify-center bg-slate-800/20 text-[10px] text-slate-600">
        未接入（fail-open，不补造）
      </div>
    );
  }
  const startYear = yearOf(layer.phase_since ?? layer.turning_point);
  const endYear = yearOf(layer.as_of_period) ?? currentYear;
  const proj = layer.projection?.window;
  const projFrom = proj && proj.length === 2 ? yearOf(proj[0]) : null;
  const projTo = proj && proj.length === 2 ? yearOf(proj[1]) : null;
  const fill = tone === 'shadow' ? 'bg-sky-500/10' : 'bg-emerald-500/12';
  return (
    <>
      {startYear !== null && (
        <div
          className={`absolute inset-y-0 flex items-center justify-center text-[9.5px] text-slate-200 ${
            layer.phase === 'contraction' ? 'bg-orange-500/15' : fill
          }`}
          style={{ left: `${pct(startYear)}%`, width: `${Math.max(0, pct(endYear) - pct(startYear))}%` }}
        >
          {PHASE_LABEL[layer.phase] ?? layer.phase}
          {layer.counts_weight === false ? ' · 不计权' : ''}
        </div>
      )}
      {projFrom !== null && projTo !== null && (
        <div
          className="absolute inset-y-0 border border-dashed border-indigo-400/40 bg-indigo-500/10"
          style={{ left: `${pct(projFrom)}%`, width: `${Math.max(0.6, pct(projTo) - pct(projFrom))}%` }}
          title={`投影时间窗 ${proj?.[0]} ~ ${proj?.[1]}（历史均长外推，不计权）`}
        />
      )}
    </>
  );
}

function Chip({
  name,
  meta,
  tag,
  tone = 'normal',
}: {
  name: string;
  meta: string;
  tag: string;
  tone?: 'normal' | 'disputed' | 'pending' | 'shadow';
}) {
  const tagCls =
    tone === 'disputed'
      ? 'border-amber-500/40 bg-amber-500/10 text-amber-300'
      : tone === 'pending'
        ? 'border-slate-700 bg-slate-800/50 text-slate-500'
        : tone === 'shadow'
          ? 'border-slate-600 border-dashed bg-slate-800/40 text-slate-400'
          : 'border-slate-700 bg-slate-800/60 text-slate-400';
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/50 px-3 py-2.5">
      <div className="text-[12px] font-semibold text-slate-200">{name}</div>
      <div className="mt-0.5 text-[10px] text-slate-500">{meta}</div>
      <span className={`mt-1.5 inline-block rounded border px-1.5 py-0.5 text-[9px] ${tagCls}`}>{tag}</span>
    </div>
  );
}

function TimelineRow({
  label,
  children,
  cursor,
}: {
  label: string;
  children: ReactNode;
  cursor: number;
}) {
  return (
    <div className="grid grid-cols-[76px_1fr] items-center gap-2">
      <div className="text-right text-[10.5px] text-slate-500">{label}</div>
      <div className="relative h-6 overflow-hidden rounded border border-slate-800 bg-[#0a1526]">
        {children}
        {cursor >= 0 && cursor <= 100 && (
          <div className="pointer-events-none absolute inset-y-0 w-px bg-slate-100/80" style={{ left: `${cursor}%` }} />
        )}
      </div>
    </div>
  );
}

export function CycleOverview({ currentYear }: { currentYear: number }) {
  const theoryQuery = useQuery({
    queryKey: queryKey('theory', 'contract'),
    queryFn: async (): Promise<TheoryApiResponse> => {
      const res = await fetch('/api/theory/contract', { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return (await res.json()) as TheoryApiResponse;
    },
    staleTime: queryStaleTime('theory'),
    retry: false,
  });

  const cycleQuery = useQuery({
    queryKey: queryKey('cycle', 'research'),
    queryFn: async (): Promise<CycleApiResponse> => {
      const res = await fetch('/api/cycle', { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return (await res.json()) as CycleApiResponse;
    },
    staleTime: queryStaleTime('cycle'),
    retry: false,
  });

  const halvingQuery = useHalvingCycle();
  const halving4y = halvingQuery.data?.success ? halvingQuery.data.data?.cycle4y : null;
  const halvingProgress = typeof halving4y?.progress === 'number' ? halving4y.progress : null;
  const halvingDays = typeof halving4y?.t_rel_current === 'number' ? halving4y.t_rel_current : null;

  const macroQuery = useTheoryCycle();
  const macro = macroQuery.data?.success ? macroQuery.data.data : undefined;
  const kuznets = macro?.cycles?.kuznets;
  const juglar = macro?.cycles?.juglar;
  const kitchin = macro?.cycles?.kitchin;

  const contract = theoryQuery.data?.contract;
  const kondratieff = contract?.cycles?.kondratieff;
  const phases = kondratieff?.phase_table?.phases ?? [];
  const currentPhase = phaseAt(phases, currentYear);
  const cursor = pct(currentYear + 0.5);

  const rc = cycleQuery.data?.cycle_state?.real_cycle;
  const quadrant = cycleQuery.data?.strategy_mapping?.inputs?.quadrant;
  const confidence =
    cycleQuery.data?.effective_confidence ?? cycleQuery.data?.strategy_mapping?.inputs?.effective_confidence;
  const contractReady = Boolean(theoryQuery.data?.success && contract);

  const chipKondratieff =
    currentPhase || phases.length > 0
      ? `${currentPhase ? (PHASE_LABEL[currentPhase.phase ?? ''] ?? currentPhase.phase) : '相位未定'} ${currentPhase?.from ?? ''}${
          currentPhase?.to ? ` → ${currentPhase.to}` : ''
        }`
      : '契约未就绪';

  return (
    <div className="space-y-3">
      {!contractReady && (
        <div className="rounded-lg border border-amber-800/40 bg-amber-950/20 px-3 py-2 text-[11px] text-amber-300/90">
          理论契约未就绪（fail-open）：{theoryQuery.error?.message ?? theoryQuery.data?.error ?? 'contract unavailable'}
        </div>
      )}

      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        <Chip
          name="康波"
          meta={chipKondratieff}
          tag={kondratieff?.phase_table?.disputed ? '口径存争议' : 'background_label'}
          tone={kondratieff?.phase_table?.disputed ? 'disputed' : 'normal'}
        />
        <Chip
          name="库兹涅茨 / 地产"
          meta={
            kuznets?.phase
              ? `${PHASE_LABEL[kuznets.phase] ?? kuznets.phase} · ${kuznets.n_cycles ?? '—'} 轮 / ${kuznets.mean_cycle_years ?? '—'}y`
              : macroQuery.isError
                ? '40 产物不可用（fail-open）'
                : '未接入'
          }
          tag={kuznets?.gate === 'ok' ? 'phase_prior（条件）' : '降级'}
          tone={kuznets?.gate === 'ok' ? 'normal' : 'pending'}
        />
        <Chip
          name="朱格拉"
          meta={
            juglar?.phase
              ? `${PHASE_LABEL[juglar.phase] ?? juglar.phase} · ${juglar.n_cycles ?? '—'} 轮 / ${juglar.mean_cycle_years ?? '—'}y`
              : macroQuery.isError
                ? '40 产物不可用（fail-open）'
                : '未接入'
          }
          tag={juglar?.gate === 'ok' ? 'phase_prior（条件）' : '降级'}
          tone={juglar?.gate === 'ok' ? 'normal' : 'pending'}
        />
        <Chip
          name="基钦 / 库存"
          meta={
            kitchin?.phase
              ? `${PHASE_LABEL[kitchin.phase] ?? kitchin.phase} · ${kitchin.n_cycles ?? '—'} 轮 / ${kitchin.mean_cycle_years ?? '—'}y${
                  halvingProgress !== null ? ` · 减半 ${(halvingProgress * 100).toFixed(0)}%` : ''
                }`
              : halvingProgress !== null
                ? `影子 · 减半分支 ${(halvingProgress * 100).toFixed(0)}%`
                : '影子记录 · 含减半分支'
          }
          tag="不计权（shadow_record_only）"
          tone="shadow"
        />
      </div>

      <div className="grid gap-3 lg:grid-cols-[1.55fr_1fr]">
        <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3.5">
          <div className="mb-2 flex items-center justify-between">
            <h3 className="text-[11px] font-semibold tracking-wider text-slate-500">多周期分层时间轴</h3>
            <span className="text-[10px] text-slate-600">
              横轴 {TIMELINE_FROM} → {TIMELINE_TO}（仅布局映射，不做相位推断）
            </span>
          </div>

          <div className="space-y-1.5">
            <TimelineRow label="康波 45–60y" cursor={cursor}>
              {phases.length > 0 ? (
                phases.map((p) => {
                  const from = Number(p.from);
                  const to = Number(p.to);
                  if (!Number.isFinite(from) || !Number.isFinite(to) || to <= from) return null;
                  return (
                    <div
                      key={`${p.phase}-${p.from}`}
                      className={`absolute inset-y-0 flex items-center justify-center border-r border-dashed border-slate-500/25 text-[9.5px] text-slate-300 ${
                        PHASE_STYLE[p.phase ?? ''] ?? 'bg-slate-500/10'
                      } ${p.phase === 'depression' && kondratieff?.phase_table?.disputed ? 'opacity-80' : ''}`}
                      style={{ left: `${pct(from)}%`, width: `${pct(to) - pct(from)}%` }}
                      title={p.phase === 'depression' && kondratieff?.phase_table?.disputed ? '第五次康波萧条期口径存争议' : undefined}
                    >
                      {PHASE_LABEL[p.phase ?? ''] ?? p.phase ?? '—'}
                    </div>
                  );
                })
              ) : (
                <div className="absolute inset-0 flex items-center justify-center text-[10px] text-slate-600">契约无相位表</div>
              )}
            </TimelineRow>

            <TimelineRow label="库兹涅茨 15–25y" cursor={-1}>
              <MacroBands layer={kuznets} currentYear={currentYear} tone="normal" />
            </TimelineRow>

            <TimelineRow label="朱格拉 7–11y" cursor={-1}>
              <MacroBands layer={juglar} currentYear={currentYear} tone="normal" />
            </TimelineRow>

            <TimelineRow label="基钦 3–5y" cursor={-1}>
              <MacroBands layer={kitchin} currentYear={currentYear} tone="shadow" />
            </TimelineRow>

            <TimelineRow label="└ 减半 4y" cursor={-1}>
              {halvingProgress !== null ? (
                <>
                  <div
                    className="absolute inset-y-0 left-0 bg-indigo-500/15"
                    style={{ width: `${Math.max(0, Math.min(100, halvingProgress * 100))}%` }}
                  />
                  <div className="absolute inset-0 flex items-center justify-between px-2 text-[9.5px] text-slate-400">
                    <span>基钦分支 · {halving4y?.current_stage_name ?? '—'}</span>
                    <span className="font-mono">
                      {halvingDays !== null ? `第 ${Math.round(halvingDays)}d · ` : ''}
                      {(halvingProgress * 100).toFixed(1)}%
                    </span>
                  </div>
                </>
              ) : (
                <div className="absolute inset-0 flex items-center justify-center bg-slate-800/20 text-[10px] text-slate-600">
                  11 域未就绪（fail-open，不补造）
                </div>
              )}
            </TimelineRow>
          </div>

          <div className="mt-2 flex items-center justify-between text-[9.5px] text-slate-600">
            <span>{TIMELINE_FROM}</span>
            <span>竖线 = 当前年份（{currentYear}）</span>
            <span>{TIMELINE_TO}</span>
          </div>
        </div>

        <div className="space-y-3">
          <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3.5">
            <h3 className="mb-2 text-[11px] font-semibold tracking-wider text-slate-500">相位组合与校验</h3>
            <div className="flex items-center justify-between border-b border-slate-800/70 py-1 text-[11px] last:border-0">
              <span className="text-slate-500">嵌套比例</span>
              <span className="font-mono text-slate-300">{contract?.nesting?.ratio ?? '—'}</span>
            </div>
            <div className="flex items-center justify-between border-b border-slate-800/70 py-1 text-[11px] last:border-0">
              <span className="text-slate-500">一致性校验</span>
              {macro?.nesting?.consistent === false ? (
                <span className="text-amber-300">
                  {(macro.nesting.violations ?? [])
                    .map((v) => `${v.layer} ${v.mean_cycle_years}y/期望${v.expected_cycle_years}y`)
                    .join('；') || '违例'}
                </span>
              ) : macro?.nesting?.consistent ? (
                <span className="text-emerald-300">无违例</span>
              ) : (
                <span className="text-slate-400">未校验（40 产物未接入）</span>
              )}
            </div>
            <div className="flex items-center justify-between border-b border-slate-800/70 py-1 text-[11px] last:border-0">
              <span className="text-slate-500">理论周期数据截止</span>
              <span className="font-mono text-slate-300">{macro?.data_cutoff ?? '—'}</span>
            </div>
            <div className="flex items-center justify-between border-b border-slate-800/70 py-1 text-[11px] last:border-0">
              <span className="text-slate-500">契约版本</span>
              <span className="font-mono text-slate-300">v{theoryQuery.data?.version ?? '—'}</span>
            </div>
            {contract?.nesting?.consistency_rule && (
              <p className="mt-1.5 text-[10px] leading-relaxed text-slate-600">{contract.nesting.consistency_rule}</p>
            )}
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3.5">
            <h3 className="mb-2 text-[11px] font-semibold tracking-wider text-slate-500">与真实周期印证（40）</h3>
            <div className="flex items-center justify-between border-b border-slate-800/70 py-1 text-[11px] last:border-0">
              <span className="text-slate-500">美林象限</span>
              <span className="text-slate-300">{quadrant ?? (cycleQuery.isError ? '40 未就绪' : '—')}</span>
            </div>
            <div className="flex items-center justify-between border-b border-slate-800/70 py-1 text-[11px] last:border-0">
              <span className="text-slate-500">有效置信度</span>
              <span className="text-slate-300">{confidence ?? '—'}</span>
            </div>
            <div className="flex items-center justify-between border-b border-slate-800/70 py-1 text-[11px] last:border-0">
              <span className="text-slate-500">真实周期状态</span>
              <span className="text-slate-300">{rc?.state ?? '—'}</span>
            </div>
            <div className="flex items-center justify-between py-1 text-[11px]">
              <span className="text-slate-500">理论 vs 真实背离</span>
              <span className="text-slate-400">无记录（理论周期未接入运行时）</span>
            </div>
            <p className="mt-1.5 text-[10px] leading-relaxed text-slate-600">
              理论=预期，FEDFUNDS=真实；背离只降置信度、不改方向，不参与下单。
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}

export default CycleOverview;
