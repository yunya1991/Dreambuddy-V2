'use client';

// 周期工作台 · 资产配额（N3）
// 数据源：/api/cycle/allocation（allocation_plan.json 白名单透传）+ /api/cycle/forecast（窗口唯一 SOT）
// 红线：前端零统计重算；未签署只做标签提示、不改精度（与引擎 M4 同口径）；降级不显示替代数值

import type { ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useAllocation } from './useAllocation';
import { useForecast } from './useForecast';
import { useTheoryCycle, type MacroLayer } from './useTheoryCycle';
import { ALLOC_CLASSES, formatWeightPct, type AllocationPlanView } from '@/lib/cycle-allocation';
import { queryKey, queryStaleTime } from '@/lib/query-keys';
import {
  LANE_LABEL,
  buildTendency,
  buildTimeline,
  buildWindowBullets,
  monthToYear,
  type KondratieffPhase,
  type LaneKey,
  type LayerInput,
  type MatrixRow,
  type PhaseEntry,
} from '@/lib/cycle-window';

const LABELS: Record<string, string> = {
  CASH: 'CASH 现金',
  CRYPTO: 'CRYPTO 加密',
  GOLD: 'GOLD 黄金',
  US_EQ: 'US_EQ 美股全市场',
  US_SEC: 'US_SEC 美股科技',
  CN_EQ: 'CN_EQ A股',
  BOND: 'BOND 债券',
  COMM: 'COMM 商品',
};

const LAYER_LABEL: Record<string, string> = {
  kondratieff: '康波',
  kuznets: '库兹涅茨',
  juglar: '朱格拉',
  kitchin: '基钦',
};

const FIXED_DISCLAIMER =
  '参考配额，非投资建议。SAA=战略基准（季度冻结），TAA=有界战术偏离（±5pp 硬顶，相对变动 ≤50%）。';

function fmtPp(v: number | null | undefined): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—';
  return `${v > 0 ? '+' : ''}${v.toFixed(2)}`;
}

function fmtRel(v: number | null | undefined): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—';
  return `${v > 0 ? '+' : ''}${(v * 100).toFixed(1)}%`;
}

function toneClass(v: number | null | undefined): string {
  if (typeof v !== 'number' || !Number.isFinite(v) || v === 0) return 'text-slate-400';
  return v > 0 ? 'text-amber-300' : 'text-sky-300';
}

function Card({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/40 p-4">
      <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-slate-200">{title}</h2>
        {hint ? <span className="text-[10px] text-slate-500">{hint}</span> : null}
      </div>
      {children}
    </section>
  );
}

/** 窗口推演：只读引擎窗口（cycle_forecast.windows）+ 62 契约康波分期 + 表 A（查表取极值），不做价格推断 */
function WindowCard({ plan }: { plan?: AllocationPlanView }) {
  const { data } = useTheoryCycle();
  const theory = data?.success ? data.data : undefined;
  const { data: forecastData } = useForecast();
  const forecast = forecastData?.success ? forecastData.data : undefined;
  const contractQuery = useQuery({
    queryKey: queryKey('theory', 'contract'),
    queryFn: async () => {
      const res = await fetch('/api/theory/contract', { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return (await res.json()) as {
        contract?: {
          cycles?: {
            kondratieff?: {
              phase_table?: { phases?: Array<{ phase?: string; from?: string; to?: string }>; disputed?: boolean };
            };
          };
        };
      };
    },
    staleTime: queryStaleTime('theory'),
    retry: false,
  });

  const kdTable = contractQuery.data?.contract?.cycles?.kondratieff?.phase_table;
  const kdPhases: KondratieffPhase[] = (kdTable?.phases ?? []).filter(
    (p): p is KondratieffPhase => Boolean(p?.phase && p?.from && p?.to),
  );
  const kdDisputed = kdTable?.disputed === true;

  const nowMonth = new Date().toISOString().slice(0, 7);
  const cycles = theory?.cycles;
  const kdMacro = (cycles as unknown as Record<string, MacroLayer | undefined> | undefined)?.kondratieff;
  const kdNesting = theory?.nesting_view?.layers.find((l) => l.cycle === 'kondratieff');

  // 窗口唯一 SOT：cycle_forecast.windows（duration_window 层窗口）；此处只做布局裁剪，不再读原始投影字段
  const phaseOf = (cycle: string): string | null =>
    forecast?.phases.find((p) => p.cycle === cycle)?.phase ?? null;
  const engineWindow = (cycle: LaneKey): [string, string] | null => {
    const win = forecast?.windows.find((w) => w.kind === 'duration_window' && w.cycle === cycle);
    return win?.from && win?.to ? [win.from, win.to] : null;
  };
  const impliedYears = forecast?.nesting.implied_cycle_years ?? {};

  const layers: LayerInput[] = (['kondratieff', 'kuznets', 'juglar', 'kitchin'] as LaneKey[]).map((key) => {
    if (key === 'kondratieff') {
      return {
        key,
        phase: phaseOf(key) ?? kdMacro?.phase ?? kdNesting?.phase ?? null,
        meanCycleYears: kdNesting?.period_years ?? null,
        window: null,
        phaseSince: null,
      };
    }
    const layer = cycles?.[key];
    return {
      key,
      phase: phaseOf(key) ?? layer?.phase ?? null,
      meanCycleYears: impliedYears[key] ?? layer?.mean_cycle_years ?? null,
      window: engineWindow(key),
      phaseSince: layer?.phase_since ?? null,
    };
  });

  const phaseEntries: PhaseEntry[] = (plan?.phases ?? [])
    .filter((p) => p.cycle && p.phase)
    .map((p) => ({
      cycle: p.cycle as string,
      phase: p.phase as string,
      lambda: p.lambda,
      counts_weight: p.counts_weight === true,
      row_index: p.row_index,
    }));
  const matrixRows: MatrixRow[] = (plan?.matrix.rows ?? [])
    .filter((r) => r.key && r.group && r.phase)
    .map((r) => ({
      key: r.key as string,
      group: r.group as string,
      phase: r.phase as string,
      name: r.name ?? (r.key as string),
      counts_weight: r.counts_weight === true,
      delta: r.delta,
    }));

  const lanes = buildTimeline(layers, kdPhases, nowMonth, 10);
  const nowYear = monthToYear(nowMonth) ?? 2026;
  const viewYears = 10;
  const pct = (v: number): number => ((v - nowYear) / viewYears) * 100;
  const yearTicks = Array.from({ length: 6 }, (_, i) => Math.floor(nowYear) + i * 2);

  const horizons = [
    { label: '12 个月窗口', months: 12, dom: '1y' as const },
    { label: '36 个月窗口', months: 36, dom: '3y' as const },
    { label: '10 年窗口', months: 120, dom: '10y' as const },
  ];
  const dominance = forecast?.nesting.dominance_by_horizon ?? theory?.nesting_view?.dominance_by_horizon;
  const fallbackCycle = theory?.nesting_view?.constraint.source_cycle ?? null;

  return (
    <Card title="窗口推演 · 从转折窗到配置倾向" hint="窗口唯一 SOT：cycle_forecast.windows · 不引入新数据">
      <p className="mb-3 text-[11px] text-slate-500">
        紫带 = 引擎产物的各层持续窗口（历史均长外推，只给月份区间）；康波带 = 62 契约人工分期
        {kdDisputed ? '（口径存争议）' : ''}。主导层取引擎 nesting.dominance_by_horizon，缺失显示「—」。
      </p>
      {forecast ? null : (
        <p className="mb-3 text-[10.5px] text-amber-300">
          引擎窗口未就绪（{forecastData?.reason ?? '产物缺失'}）：时间轴不画转折窗，不回退旧投影、不补造。
        </p>
      )}

      {/* 四层时间轴 */}
      <div className="relative mb-3 h-[118px] rounded-lg border border-slate-800 bg-[#0a1526]">
        <div className="absolute inset-y-0 left-[64px] right-2">
          {yearTicks.map((year) => (
            <span key={year} className="absolute inset-y-0 w-px bg-slate-500/20" style={{ left: `${pct(year)}%` }}>
              <span className="absolute bottom-1 left-0 -translate-x-1/2 font-mono text-[9px] text-slate-500">{year}</span>
            </span>
          ))}
          <span className="absolute inset-y-0 left-0 w-px bg-slate-200/70" title={`当前 ${nowMonth}`} />
          {lanes.map((lane, i) => (
            <div key={lane.key} className="absolute left-0 right-0 h-4" style={{ top: 14 + i * 22 }}>
              <span className="absolute -left-[58px] w-[56px] text-right text-[9.5px] text-slate-400">{lane.label}</span>
              {lane.segments.map((seg) => {
                const a = monthToYear(seg.start);
                const b = monthToYear(seg.end);
                if (a === null || b === null || b <= a) return null;
                const left = pct(a);
                const width = pct(b) - pct(a);
                const cls =
                  seg.kind === 'win'
                    ? 'bg-violet-400/65 text-[#0b1120] font-semibold'
                    : seg.kind === 'cur'
                      ? 'bg-indigo-500/20 border border-indigo-400/40 text-indigo-200'
                      : 'bg-slate-500/20 text-slate-400';
                return (
                  <div
                    key={`${lane.key}-${seg.start}-${seg.kind}`}
                    className={`absolute top-0 flex h-4 items-center justify-center overflow-hidden rounded ${cls}`}
                    style={{ left: `${left}%`, width: `${Math.max(width, 0.4)}%` }}
                    title={seg.title}
                  >
                    {seg.label && width >= 12 ? <span className="truncate px-1 text-[9px]">{seg.label}</span> : null}
                  </div>
                );
              })}
              {lane.note ? (
                <span className="absolute right-0 -top-0.5 font-mono text-[8.5px] text-slate-600">{lane.note}</span>
              ) : null}
            </div>
          ))}
        </div>
      </div>

      <div className="mb-3 grid gap-2 sm:grid-cols-3">
        {horizons.map((h) => {
          const bullets = buildWindowBullets(h.months, layers, kdPhases, nowMonth);
          const domKey = dominance?.[h.dom] ?? null;
          const tendency = buildTendency(domKey, phaseEntries, matrixRows, LABELS, fallbackCycle);
          return (
            <div key={h.label} className="rounded-lg border border-slate-800 bg-slate-950/40 p-3">
              <div className="text-[11px] font-semibold text-indigo-200">{h.label}</div>
              <div className="mt-1 font-mono text-[9.5px] text-slate-500">
                {nowMonth} → {`${Math.floor((nowYear * 12 + h.months) / 12)}-${String(((nowYear * 12 + h.months) % 12) + 1).padStart(2, '0')}`}
              </div>
              <ul className="mt-2 space-y-1 text-[10.5px] leading-relaxed text-slate-400">
                {bullets.length === 0 ? (
                  <li className="text-slate-600">窗口内无转折窗（或投影未就绪）</li>
                ) : (
                  bullets.map((b) => (
                    <li key={b.text} className={b.tone === 'kd' ? 'text-amber-200/85' : b.tone === 'win' ? 'text-slate-300' : 'text-slate-500'}>
                      {b.text}
                    </li>
                  ))
                )}
              </ul>
              <div className="mt-2 text-[10px] text-amber-300/90">
                主导层：{domKey ? LANE_LABEL[domKey as LaneKey] ?? domKey : '—'}
                {tendency ? ` · 倾向：${tendency.action}` : ' · 倾向：—（相位缺失）'}
              </div>
              {tendency ? <div className="mt-0.5 font-mono text-[9px] text-slate-600">{tendency.meta}</div> : null}
            </div>
          );
        })}
      </div>
      <p className="text-[10px] text-slate-500">
        推演只回答「窗口内谁在转段」，不回答「涨多少」；倾向句＝按主导层当期相位查表 A 取最大正/负两类（数值与表 A 完全一致，
        2026-12-20 用户授权的前端查表例外），不是新增方向判断。
      </p>
    </Card>
  );
}

export function CycleAllocation() {
  const { data, isLoading, isError } = useAllocation();
  // Hooks 必须无条件按同序调用：follow useForecast 提前到早退之前（rules-of-hooks）
  const { data: forecastData } = useForecast();
  const plan = data?.success ? data.data : undefined;

  if (isLoading) {
    return <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-6 text-xs text-slate-500">加载中…</div>;
  }

  if (isError || !plan) {
    const reason = data?.reason ?? (isError ? '请求失败' : '产物缺失');
    return (
      <div className="space-y-3">
        <Card title="资产配额（SAA · 有界 TAA）" hint="allocation_plan.json · 季度产物">
          <p className="text-[11px] text-amber-300">未就绪：{reason}</p>
          <p className="mt-1 text-[10px] text-slate-500">{data?.hint ?? '需先跑 40/scripts/asset_alloc.py 生成季度产物'}</p>
        </Card>
        <WindowCard />
      </div>
    );
  }

  // 表 B 数值唯一 SOT：cycle_forecast.allocation（引擎产物）；未就绪不回退 allocation_plan
  const engine = forecastData?.success ? forecastData.data?.allocation : undefined;
  const engineReady = Boolean(engine?.saa && engine?.target && engine?.deltas);
  const engineStale = forecastData?.status === 'stale';

  const acknowledged = Boolean(engine?.acknowledged_by);
  const classes = engineReady ? ALLOC_CLASSES.filter((cls) => engine?.target?.[cls] !== undefined) : [];
  const hitRows = new Set(plan.phases.map((p) => p.row_index).filter((v): v is number => typeof v === 'number'));

  const statusOf = (cls: string): { label: string; cls: string } => {
    if ((engine?.band.hit ?? []).includes(cls)) return { label: '触发调整', cls: 'border-amber-500/40 bg-amber-500/10 text-amber-300' };
    if ((engine?.constraints.clamped ?? []).includes(cls)) return { label: '受硬顶约束', cls: 'border-rose-500/40 bg-rose-500/10 text-rose-300' };
    if ((engine?.constraints.clamped_rel ?? []).includes(cls)) return { label: '受相对上限约束', cls: 'border-rose-500/40 bg-rose-500/10 text-rose-300' };
    return { label: '带宽内', cls: 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300' };
  };

  return (
    <div className="space-y-3">
      <WindowCard plan={plan} />

      <Card title="资产配额（SAA · 有界 TAA）" hint={`cycle_forecast.json · ${engine?.as_of_quarter ?? '—'}`}>
        <p className="text-[11.5px] leading-relaxed text-slate-300">{FIXED_DISCLAIMER}</p>
        <div className="mt-2 flex flex-wrap items-center gap-2 text-[10px]">
          <span
            className={`rounded-full border px-2 py-0.5 ${
              acknowledged
                ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                : 'border-amber-500/40 bg-amber-500/10 text-amber-300'
            }`}
          >
            {acknowledged ? '已确认参考' : '未签署参考值'}
          </span>
          <span className="text-slate-500">
            {acknowledged ? `签署人 ${engine?.acknowledged_by}` : '参考值未签署 · 仅供研究，禁止照抄执行'}
          </span>
          <span className="text-slate-600">·</span>
          <span className="text-slate-500">先验 {engine?.prior_level ?? '—'} · 文献 {engine?.literature_evidence ?? '—'}</span>
          {plan.degraded ? <span className="text-rose-300">degraded：{plan.degraded_reasons.join(', ')}</span> : null}
        </div>
        {!acknowledged ? (
          <p className="mt-2 text-[10px] text-slate-500">
            未签署参考值：精度与引擎输出一致（两位小数），但仅供研究；禁止照抄为执行指令。
          </p>
        ) : null}

        <div className="mt-3 flex flex-wrap items-baseline justify-between gap-2 border-t border-slate-800 pt-2.5">
          <span className="text-[11.5px] font-semibold text-slate-200">表 B · 当期快照（8 类）</span>
          <span className="text-[9.5px] text-slate-600">
            as_of {engine?.as_of_quarter ?? '—'} · 带宽 {engine?.band.status ?? '—'}
          </span>
        </div>
        {engineStale ? (
          <p className="mt-1.5 text-[10px] text-amber-300">
            引擎产物与当前 allocation_plan 的 run_hash 不一致或已过期：数值为引擎最后一次输出，禁止当作当期结论。
          </p>
        ) : null}
        {!engineReady ? (
          <p className="mt-2 rounded border border-amber-500/30 bg-amber-500/10 px-2 py-1.5 text-[10.5px] text-amber-300">
            引擎配比未就绪：表 B 不显示数值，也不回退 allocation_plan；请检查 cycle_forecast.json 与季度任务。
          </p>
        ) : null}
        {engineReady ? (
          <div className="mt-1.5 overflow-x-auto">
            <table className="w-full min-w-[720px] text-left text-[11.5px]">
              <thead className="text-[10px] uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="py-1.5 pr-3 font-medium">大类</th>
                  <th className="py-1.5 pr-3 font-medium">SAA</th>
                  <th className="py-1.5 pr-3 font-medium">偏离</th>
                  <th className="py-1.5 pr-3 font-medium">相对</th>
                  <th className="py-1.5 pr-3 font-medium">目标</th>
                  <th className="py-1.5 pr-3 font-medium">状态</th>
                  <th className="py-1.5 font-medium">先验</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {classes.map((cls) => {
                  const status = statusOf(cls);
                  return (
                    <tr key={cls}>
                      <td className="py-1.5 pr-3 text-slate-300">{LABELS[cls] ?? cls}</td>
                      <td className="py-1.5 pr-3 font-mono text-slate-400">{formatWeightPct(engine?.saa?.[cls])}</td>
                      <td className={`py-1.5 pr-3 font-mono ${toneClass(engine?.deltas?.[cls])}`}>
                        {fmtPp(engine?.deltas?.[cls])}
                      </td>
                      <td className={`py-1.5 pr-3 font-mono ${toneClass(engine?.rel_delta?.[cls])}`}>
                        {fmtRel(engine?.rel_delta?.[cls])}
                      </td>
                      <td className="py-1.5 pr-3 font-mono text-slate-200">{formatWeightPct(engine?.target?.[cls])}</td>
                      <td className="py-1.5 pr-3">
                        <span className={`rounded-full border px-1.5 py-0.5 text-[9.5px] ${status.cls}`}>{status.label}</span>
                      </td>
                      <td className="py-1.5 font-mono text-[10px] text-slate-500">{engine?.prior_level ?? 'P1'}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : null}
        <p className="mt-1.5 text-[10px] text-slate-500">
          各单元格独立四舍五入至两位小数，合计可能与 100% 有 ±0.0x 差异；引擎原值保留 5 位小数。
        </p>
        <p className="mt-2 text-[10px] leading-relaxed text-slate-500">
          本期合成 = SAA + Σλ·Δ（绝对 pp 零和）。相位来源：康波/朱格拉/基钦＝62 契约口径，美林＝40 双跑（代理口径
          {' '}
          {plan.source.merrill.quadrant_method ?? 'indpro_cpi_proxy'}）。
        </p>
      </Card>

      <Card title="表 A · 战术偏离矩阵（14 行 × 8 类）" hint="单元格 = 相对 SAA 偏离（pp）· 正暖 / 负冷">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[860px] text-left text-[11px]">
            <thead className="text-[10px] uppercase tracking-wide text-slate-500">
              <tr>
                <th className="py-1.5 pr-3 font-medium">周期态</th>
                {ALLOC_CLASSES.map((cls) => (
                  <th key={cls} className="py-1.5 pr-2 font-medium">
                    {cls}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {plan.matrix.rows.map((row, index) => {
                const noWeight = row.counts_weight === false || row.group === 'kondratieff';
                const isHit = hitRows.has(index);
                return (
                  <tr key={row.key ?? index} className={noWeight ? 'opacity-45' : undefined}>
                    <td className="py-1.5 pr-3 text-slate-300">
                      <span className="inline-flex items-center gap-1.5">
                        {isHit ? <span className="h-3 w-0.5 rounded bg-sky-400" aria-hidden /> : null}
                        {row.name ?? row.key}
                        {isHit ? (
                          <span className="rounded-full border border-sky-500/40 bg-sky-500/10 px-1.5 py-0.5 text-[9px] text-sky-300">
                            当期
                          </span>
                        ) : null}
                        {noWeight ? (
                          <span className="rounded-full border border-slate-700 px-1.5 py-0.5 text-[9px] text-slate-500">不计权</span>
                        ) : null}
                      </span>
                    </td>
                    {ALLOC_CLASSES.map((cls) => (
                      <td key={cls} className={`py-1.5 pr-2 font-mono ${toneClass(row.delta[cls])}`}>
                        {typeof row.delta[cls] === 'number' ? (row.delta[cls] > 0 ? `+${row.delta[cls]}` : row.delta[cls]) : '—'}
                      </td>
                    ))}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <p className="mt-2 text-[10px] leading-relaxed text-slate-500">
          偏离值为先验规则（{plan.prior_level ?? 'P1'}，未检验），不是回测最优解；数值随 params_version（
          {plan.params_version ?? '—'}）版本化。康波 4 行 λ=0 整组置灰。
        </p>
      </Card>
    </div>
  );
}

export default CycleAllocation;
