'use client';

// 周期工作台 · 资产配额（N3）
// 数据源：/api/cycle/allocation（40/allocation_plan.json 白名单透传）+ /api/cycle/theory（投影窗）
// 红线：前端零统计重算；未签署时目标值只显示整数位；降级不显示替代数值

import type { ReactNode } from 'react';
import { useAllocation } from './useAllocation';
import { useTheoryCycle } from './useTheoryCycle';
import { ALLOC_CLASSES } from '@/lib/cycle-allocation';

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

function fmtWeight(v: number | null | undefined, acknowledged: boolean): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—';
  return acknowledged ? `${v.toFixed(2)}%` : `${Math.round(v)}%`;
}

function fmtWindow(window: unknown): string {
  if (!Array.isArray(window) || window.length < 2) return '—';
  return `${String(window[0])} → ${String(window[1])}`;
}

function toneClass(v: number | null | undefined): string {
  if (typeof v !== 'number' || !Number.isFinite(v) || v === 0) return 'text-slate-400';
  return v > 0 ? 'text-amber-300' : 'text-sky-300';
}

function monthDiff(from: Date, to: Date): number {
  return (to.getFullYear() - from.getFullYear()) * 12 + (to.getMonth() - from.getMonth());
}

function parseMonth(value: unknown): Date | null {
  if (typeof value !== 'string' || value.length < 7) return null;
  const year = Number(value.slice(0, 4));
  const month = Number(value.slice(5, 7));
  if (!Number.isFinite(year) || !Number.isFinite(month)) return null;
  return new Date(year, month - 1, 1);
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

/** 窗口推演：只读 theory 投影窗 + nesting_view 主导层，不做任何推断 */
function WindowCard() {
  const { data } = useTheoryCycle();
  const theory = data?.success ? data.data : undefined;
  const layers = theory?.cycles;
  const dominance = theory?.nesting_view?.dominance_by_horizon;
  const now = new Date();
  const horizons = [
    { label: '12 个月窗口', months: 12, dom: '1y' as const },
    { label: '36 个月窗口', months: 36, dom: '3y' as const },
    { label: '10 年窗口', months: 120, dom: '10y' as const },
  ];
  const rows = (['kuznets', 'juglar', 'kitchin'] as const).map((key) => ({
    key,
    phase: layers?.[key]?.phase ?? null,
    window: layers?.[key]?.projection?.window ?? null,
  }));

  return (
    <Card title="窗口推演 · 从转折窗到配置倾向" hint="依据上层投影窗，不引入新数据">
      <p className="mb-3 text-[11px] text-slate-500">
        各层下一转折时间窗（历史均长外推，只给月份区间）；主导层取 nesting_view.dominance_by_horizon，缺失则显示「—」。
      </p>
      <div className="mb-3 grid gap-2 sm:grid-cols-3">
        {horizons.map((h) => {
          const end = new Date(now.getFullYear(), now.getMonth() + h.months, 1);
          const inside = rows.filter((row) => {
            const start = parseMonth(Array.isArray(row.window) ? row.window[0] : null);
            return start ? monthDiff(now, start) >= 0 && monthDiff(now, start) <= h.months && start <= end : false;
          });
          return (
            <div key={h.label} className="rounded-lg border border-slate-800 bg-slate-950/40 p-3">
              <div className="text-[11px] font-semibold text-slate-300">{h.label}</div>
              <div className="mt-1 font-mono text-[10px] text-slate-500">
                {now.toISOString().slice(0, 7)} → {end.toISOString().slice(0, 7)}
              </div>
              <ul className="mt-2 space-y-1 text-[11px] text-slate-400">
                {inside.length === 0 ? (
                  <li className="text-slate-600">窗口内无转折窗（或投影未就绪）</li>
                ) : (
                  inside.map((row) => (
                    <li key={row.key}>
                      {LAYER_LABEL[row.key]} {fmtWindow(row.window)} 转折窗
                      {row.phase ? `（当前 ${row.phase}）` : ''}
                    </li>
                  ))
                )}
              </ul>
              <div className="mt-2 text-[10px] text-slate-500">
                主导层：{dominance?.[h.dom] ? LAYER_LABEL[dominance[h.dom] as string] ?? dominance[h.dom] : '—'}
              </div>
            </div>
          );
        })}
      </div>
      <p className="text-[10px] text-slate-500">
        推演只回答「窗口内谁在转段」，不回答「涨多少」；具体数值由下方表 A / 表 B 给出。
      </p>
    </Card>
  );
}

export function CycleAllocation() {
  const { data, isLoading, isError } = useAllocation();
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

  const acknowledged = Boolean(plan.acknowledged_by);
  const classes = ALLOC_CLASSES.filter((cls) => plan.target?.[cls] !== undefined || plan.saa?.[cls] !== undefined);
  const hitRows = new Set(plan.phases.map((p) => p.row_index).filter((v): v is number => typeof v === 'number'));
  const sortedB = [...classes].sort((a, b) => (plan.target?.[b] ?? 0) - (plan.target?.[a] ?? 0));

  const statusOf = (cls: string): { label: string; cls: string } => {
    if (plan.band.hit.includes(cls)) return { label: '触发调整', cls: 'border-amber-500/40 bg-amber-500/10 text-amber-300' };
    if (plan.constraints.clamped.includes(cls)) return { label: '受硬顶约束', cls: 'border-rose-500/40 bg-rose-500/10 text-rose-300' };
    if (plan.constraints.clamped_rel.includes(cls)) return { label: '受相对上限约束', cls: 'border-rose-500/40 bg-rose-500/10 text-rose-300' };
    return { label: '带宽内', cls: 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300' };
  };

  return (
    <div className="space-y-3">
      <WindowCard />

      <Card title="资产配额（SAA · 有界 TAA）" hint={`allocation_plan.json · ${plan.as_of_quarter ?? '—'}`}>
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
            {acknowledged ? `签署人 ${plan.acknowledged_by}` : 'acknowledged_by == null → 目标值只显示整数位'}
          </span>
          <span className="text-slate-600">·</span>
          <span className="text-slate-500">先验 {plan.prior_level ?? '—'} · 文献 {plan.literature_evidence ?? '—'}</span>
          {plan.degraded ? <span className="text-rose-300">degraded：{plan.degraded_reasons.join(', ')}</span> : null}
        </div>
        {!acknowledged ? (
          <p className="mt-2 text-[10px] text-slate-500">未签署参考值：目标只显示整数位（18% 而非 18.44%）。</p>
        ) : null}
      </Card>

      <Card title="表 B · 当期快照（8 类）" hint={`as_of ${plan.as_of_quarter ?? '—'} · 带宽 ${plan.band.status ?? '—'}`}>
        <div className="overflow-x-auto">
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
              {sortedB.map((cls) => {
                const status = statusOf(cls);
                return (
                  <tr key={cls}>
                    <td className="py-1.5 pr-3 text-slate-300">{LABELS[cls] ?? cls}</td>
                    <td className="py-1.5 pr-3 font-mono text-slate-400">{plan.saa?.[cls] ?? '—'}</td>
                    <td className={`py-1.5 pr-3 font-mono ${toneClass(plan.deltas?.[cls])}`}>{fmtPp(plan.deltas?.[cls])}</td>
                    <td className={`py-1.5 pr-3 font-mono ${toneClass(plan.rel_delta?.[cls])}`}>{fmtRel(plan.rel_delta?.[cls])}</td>
                    <td className="py-1.5 pr-3 font-mono text-slate-200">{fmtWeight(plan.target?.[cls], acknowledged)}</td>
                    <td className="py-1.5 pr-3">
                      <span className={`rounded-full border px-1.5 py-0.5 text-[9.5px] ${status.cls}`}>{status.label}</span>
                    </td>
                    <td className="py-1.5 font-mono text-[10px] text-slate-500">{plan.prior_level ?? 'P1'}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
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
