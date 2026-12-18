'use client';

// 基钦分支 · BTC 4 年减半（P2 接入 11 域）
// 只渲染形态 level 曲线（理论形态 vs 在线预测），不渲染价格、不给目标位
// 契约：theory_contract.cycles.halving（parent_cycle=kitchin，shadow_record_only，不计权）

import { useEffect, useState } from 'react';
import { useHalvingCycle } from './useHalvingCycle';

const W = 600;
const H = 100;
const PAD_Y = 8;

interface HNode {
  id: string;
  label: string;
  date: string;
  /** 曲线内节点才有横向位置（百分比）；里程碑以卡片内 chip 形式呈现，不虚构 x 坐标 */
  leftPct?: number;
  rows: Array<[string, string]>;
  note?: string;
}

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

function toPath(values: number[], min: number, max: number, from = 0): string {
  const span = max - min || 1;
  const n = values.length;
  if (n === 0) return '';
  const denom = Math.max(1, n - 1);
  return values
    .map((v, i) => {
      const x = ((i + from) / denom) * W;
      const y = PAD_Y + ((max - v) / span) * (H - 2 * PAD_Y);
      return `${i === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');
}

function num(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
}

function fmt(v: number | null | undefined, digits = 2): string {
  return typeof v === 'number' && Number.isFinite(v) ? v.toFixed(digits) : '—';
}

export function CycleHalvingBranch() {
  const query = useHalvingCycle();
  const payload = query.data;
  const data = payload?.success ? payload.data : undefined;
  const [selected, setSelected] = useState<HNode | null>(null);

  useEffect(() => {
    if (!selected) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setSelected(null);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [selected]);

  if (query.isLoading) {
    return (
      <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-3.5">
        <div className="h-4 w-40 animate-pulse rounded bg-slate-800" />
        <div className="mt-3 h-24 animate-pulse rounded bg-slate-800/60" />
      </div>
    );
  }

  if (!data) {
    return (
      <div className="rounded-xl border border-amber-800/40 bg-amber-950/20 p-3.5">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[11.5px] font-semibold text-amber-200">基钦分支 · BTC 减半</span>
          <span className="rounded border border-slate-700 bg-slate-800/60 px-1.5 py-0.5 text-[9.5px] text-slate-400">
            shadow_record_only · 不计权
          </span>
        </div>
        <p className="mt-2 text-[11px] text-amber-300/90">
          11 域数据未就绪（fail-open）：{payload?.reason ?? query.error?.message ?? 'unknown'}
        </p>
        {payload?.hint && <p className="mt-1 text-[10px] text-slate-500">{payload.hint}</p>}
      </div>
    );
  }

  const classic = data.classic_cycle.filter((v): v is number => typeof v === 'number');
  const forecastAll = data.forecast.filter((v): v is number => typeof v === 'number');
  const forecastLen = Math.min(forecastAll.length, classic.length);
  const forecast = forecastLen > 0 ? forecastAll.slice(-forecastLen) : [];
  const histCount = Math.max(0, classic.length - forecastLen);

  const values = [...classic, ...forecast];
  const min = Math.min(...values);
  const max = Math.max(...values);
  const avg = values.length > 0 ? values.reduce((a, b) => a + b, 0) / values.length : 0;

  const cycle4y = data.cycle4y;
  const progress = num(cycle4y?.progress);
  const daysSince = num(cycle4y?.t_rel_current);
  const stageName = cycle4y?.current_stage_name ?? '—';
  const halvingDate = cycle4y?.anchor?.halving_date ?? '—';
  const totalDays = num(cycle4y?.total_days);

  const metrics = data.metrics ?? {};
  const mae = num(metrics.mae) ?? num(metrics.overall_mae) ?? num(metrics.mae_all);
  const rmse = num(metrics.rmse) ?? num(metrics.overall_rmse) ?? num(metrics.rmse_all);

  // 数据截止与滞后：以 11 返回数组最后一根为准（其 t_rel_current 正是用该根计算），
  // 不能用抓取时间冒充数据时间，也不能取 max（会掩盖上游取窗顺序问题）
  const dateStrs = data.dates.filter((d): d is string => typeof d === 'string');
  const dataCutoff = dateStrs.length > 0 ? dateStrs[dateStrs.length - 1] : null;
  const staleDays =
    dataCutoff && !Number.isNaN(Date.parse(dataCutoff))
      ? Math.floor((Date.now() - Date.parse(dataCutoff)) / 86400000)
      : null;

  // 曲线内可点节点：历史/预测分界 + 数据截止（位置按 11 返回的索引对齐，不虚构 x 坐标）
  const totalIdx = Math.max(1, classic.length - 1);
  const pctOf = (i: number) => (Math.max(0, Math.min(totalIdx, i)) / totalIdx) * 100;

  const chartNodes: HNode[] = [];
  if (histCount > 0 && histCount < classic.length) {
    chartNodes.push({
      id: 'divider',
      label: '历史 / 预测分界',
      date: `第 ${histCount} / ${classic.length} 点`,
      leftPct: pctOf(histCount),
      rows: [
        ['分界', `第 ${histCount} 点（共 ${classic.length} 点）`],
        ['左侧', '已实现形态拟合（实线）'],
        ['右侧', `在线预测（虚线，${forecastLen} 点，不计权）`],
        ['锚定减半日', halvingDate],
        ['当前阶段', stageName],
      ],
      note: '分界右侧为在线预测：只作背景/影子参考，不构成价格目标。',
    });
  }
  chartNodes.push({
    id: 'cutoff',
    label: '数据截止点',
    date: dataCutoff ?? '—',
    leftPct: pctOf(dateStrs.length - 1),
    rows: [
      ['数据截止', dataCutoff ?? '—'],
      ['轨迹滞后', staleDays !== null ? `${staleDays}d` : '—'],
      ['抓取时间', payload?.fetched_at?.slice(0, 19).replace('T', ' ') ?? '—'],
      ['当前阶段', stageName],
    ],
    note: '以 11 返回 dates 末根为准（不用抓取时间冒充数据时间）；缺失点位不补造。',
  });

  // 减半里程碑：4y 理论形态锚点，卡片内 chip 呈现（时间轴与历史价格轴不同源，不硬贴到曲线上）
  const milestoneNodes: HNode[] = (data.cycle4y?.milestones ?? [])
    .filter((m) => m && (m.label || m.name))
    .map((m, i) => {
      const label = m.label ?? m.name ?? `里程碑 ${i + 1}`;
      const rows: Array<[string, string]> = [
        ['里程碑', label],
        ['锚定日期', m.date ?? '—'],
      ];
      if (typeof m.t_rel === 'number') rows.push(['减半后', `${m.t_rel} 天`]);
      if (data.cycle4y?.anchor?.method) rows.push(['曲线方法', data.cycle4y.anchor.method]);
      rows.push(['当前阶段', stageName]);
      return {
        id: `ms-${i}`,
        label,
        date: m.date ?? '',
        rows,
        note: '理论形态锚点（4y 教科书曲线，PCHIP），非实际价格预测，不构成目标位。',
      };
    });

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3.5">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[11.5px] font-semibold text-slate-200">基钦分支 · BTC 减半（4y）</span>
        <span className="rounded border border-slate-700 bg-slate-800/60 px-1.5 py-0.5 font-mono text-[9.5px] text-slate-400">
          {data.symbol}
        </span>
        <span className="rounded border border-indigo-500/35 bg-indigo-500/10 px-1.5 py-0.5 text-[9.5px] text-indigo-300">
          源：11 /api/morph/cycle
        </span>
        <span className="rounded border border-slate-600 border-dashed px-1.5 py-0.5 text-[9.5px] text-slate-400">
          shadow_record_only · 不计权
        </span>
        {data.correction_applied && (
          <span className="rounded border border-emerald-600/35 bg-emerald-500/10 px-1.5 py-0.5 text-[9.5px] text-emerald-300">
            在线修正已应用
          </span>
        )}
        {dataCutoff && (
          <span className="rounded border border-slate-700 bg-slate-800/60 px-1.5 py-0.5 font-mono text-[9.5px] text-slate-400">
            数据截止 {dataCutoff}
          </span>
        )}
        {staleDays !== null && staleDays > 7 && (
          <span className="rounded border border-amber-600/40 bg-amber-500/10 px-1.5 py-0.5 text-[9.5px] text-amber-300">
            轨迹滞后 {staleDays}d
          </span>
        )}
      </div>

      <div className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 sm:grid-cols-4">
        <div className="flex items-baseline justify-between border-b border-slate-800/60 pb-0.5 text-[10.5px]">
          <span className="text-slate-500">当前阶段</span>
          <span className="text-slate-300">{stageName}</span>
        </div>
        <div className="flex items-baseline justify-between border-b border-slate-800/60 pb-0.5 text-[10.5px]">
          <span className="text-slate-500">减半后</span>
          <span className="font-mono text-slate-300">
            {daysSince !== null ? `${Math.round(daysSince)}d` : '—'}
            {totalDays ? ` / ${Math.round(totalDays)}d` : ''}
          </span>
        </div>
        <div className="flex items-baseline justify-between border-b border-slate-800/60 pb-0.5 text-[10.5px]">
          <span className="text-slate-500">进度</span>
          <span className="font-mono text-slate-300">{progress !== null ? `${(progress * 100).toFixed(1)}%` : '—'}</span>
        </div>
        <div className="flex items-baseline justify-between border-b border-slate-800/60 pb-0.5 text-[10.5px]">
          <span className="text-slate-500">锚定减半日</span>
          <span className="font-mono text-slate-300">{halvingDate}</span>
        </div>
      </div>

      {progress !== null && (
        <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-slate-800">
          <div className="h-full rounded-full bg-indigo-500/70" style={{ width: `${clamp(progress * 100, 0, 100)}%` }} />
        </div>
      )}

      <div className="relative mt-2.5 rounded border border-slate-800 bg-[#0a1526]">
        {classic.length > 1 ? (
          <svg viewBox={`0 0 ${W} ${H}`} width="100%" height="130" preserveAspectRatio="none" role="img" aria-label="BTC 减半形态曲线">
            <line
              x1={0}
              x2={W}
              y1={PAD_Y + ((max - avg) / (max - min || 1)) * (H - 2 * PAD_Y)}
              y2={PAD_Y + ((max - avg) / (max - min || 1)) * (H - 2 * PAD_Y)}
              stroke="rgba(148,163,184,0.25)"
              strokeDasharray="3 4"
            />
            <path d={toPath(classic, min, max)} fill="none" stroke="#cbd5e1" strokeWidth={1.4} vectorEffect="non-scaling-stroke" />
            {forecast.length > 1 && (
              <path
                d={toPath(forecast, min, max, histCount)}
                fill="none"
                stroke="#818cf8"
                strokeWidth={1.4}
                strokeDasharray="5 3"
                vectorEffect="non-scaling-stroke"
              />
            )}
            {histCount > 0 && (
              <line
                x1={(histCount / Math.max(1, classic.length - 1)) * W}
                x2={(histCount / Math.max(1, classic.length - 1)) * W}
                y1={0}
                y2={H}
                stroke="rgba(226,232,240,0.45)"
                strokeDasharray="3 3"
                vectorEffect="non-scaling-stroke"
              />
            )}
          </svg>
        ) : (
          <div className="flex h-24 items-center justify-center text-[10px] text-slate-600">无可用形态点（fail-open，不补造）</div>
        )}

        {classic.length > 1 && (
          <div className="pointer-events-none absolute inset-0">
            {chartNodes.map((node) => {
              const active = selected?.id === node.id;
              return (
                <button
                  key={node.id}
                  type="button"
                  onClick={() => setSelected(active ? null : node)}
                  aria-pressed={active}
                  aria-label={`${node.label} ${node.date}`}
                  title={`${node.label} ${node.date}`}
                  className={`pointer-events-auto absolute inset-y-0 w-4 -translate-x-1/2 rounded-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-400/70 ${
                    active ? 'bg-sky-400/15 ring-1 ring-sky-400/60' : 'hover:bg-slate-300/10'
                  }`}
                  style={{ left: `${node.leftPct ?? 0}%` }}
                >
                  <span
                    className={`mx-auto block h-full w-0.5 ${
                      node.id === 'divider' ? 'bg-slate-200/50' : 'bg-slate-300/40'
                    }`}
                  />
                </button>
              );
            })}
          </div>
        )}
      </div>

      <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2 text-[9.5px] text-slate-600">
        <span className="flex items-center gap-3">
          <span className="flex items-center gap-1">
            <i className="inline-block h-0 w-3.5 border-t-2 border-slate-300" />
            理论形态（halving-anchored PCHIP）
          </span>
          <span className="flex items-center gap-1">
            <i className="inline-block h-0 w-3.5 border-t-2 border-dashed border-indigo-400" />
            在线预测
          </span>
          <span>纵轴 = 形态 level（非价格）</span>
          <span className="text-sky-400/70">┆ 分界/截止可点</span>
        </span>
        <span className="font-mono">
          MAE {fmt(mae, 3)} · RMSE {fmt(rmse, 3)} · 抓取 {payload?.fetched_at?.slice(0, 10) ?? '—'}
        </span>
      </div>

      {milestoneNodes.length > 0 && (
        <div className="mt-1.5">
          <div className="mb-1 text-[9px] text-slate-500">
            理论里程碑（4y 形态锚点 · 点击查看，非价格预测）
          </div>
          <div className="flex flex-wrap gap-1">
            {milestoneNodes.map((node) => {
              const active = selected?.id === node.id;
              return (
                <button
                  key={node.id}
                  type="button"
                  onClick={() => setSelected(active ? null : node)}
                  aria-pressed={active}
                  aria-label={`${node.label} ${node.date}`}
                  className={`rounded border px-1.5 py-0.5 text-[9px] focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-400/70 ${
                    active
                      ? 'border-sky-400/60 bg-sky-400/10 text-sky-200'
                      : 'border-slate-700 bg-slate-800/50 text-slate-400 hover:border-slate-500 hover:text-slate-200'
                  }`}
                >
                  {node.label}
                  {node.date && <span className="ml-1 font-mono text-slate-500">{node.date.slice(0, 7)}</span>}
                </button>
              );
            })}
          </div>
        </div>
      )}

      {selected && (
        <div className="mt-1.5 rounded border border-sky-500/30 bg-sky-500/5 px-2.5 py-1.5">
          <div className="flex items-start justify-between gap-2">
            <div className="text-[10.5px] font-semibold text-sky-200">
              {selected.label}
              <span className="ml-1.5 font-mono text-[9.5px] font-normal text-sky-300/80">{selected.date}</span>
            </div>
            <button
              type="button"
              onClick={() => setSelected(null)}
              aria-label="关闭节点详情"
              className="shrink-0 rounded border border-slate-700 px-1 text-[10px] leading-4 text-slate-400 hover:border-slate-500 hover:text-slate-200"
            >
              ×
            </button>
          </div>
          <dl className="mt-1 grid grid-cols-1 gap-x-3 gap-y-0.5 text-[9.5px] sm:grid-cols-2">
            {selected.rows.map(([k, v]) => (
              <div key={k} className="flex gap-1.5">
                <dt className="shrink-0 text-slate-500">{k}</dt>
                <dd className="text-slate-300">{v}</dd>
              </div>
            ))}
          </dl>
          {selected.note && <p className="mt-1 text-[9px] leading-relaxed text-slate-500">{selected.note}</p>}
        </div>
      )}

      <p className="mt-1.5 text-[9.5px] leading-relaxed text-slate-600">
        拐点为事后机械识别（历史新高 + ≥45% 回撤），非实时前瞻记录；只允许背景/影子用法，禁止价格目标与方向票。
      </p>
    </div>
  );
}

export default CycleHalvingBranch;
