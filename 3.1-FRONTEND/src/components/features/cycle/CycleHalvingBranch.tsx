'use client';

// 基钦分支 · BTC 4 年减半（P3 改读 40 产物 theory_cycle.json#halving）
// 只渲染 4y 理论形态曲线与里程碑，不渲染价格、不给目标位
// 契约：theory_contract.cycles.halving（parent_cycle=kitchin，shadow_record_only，不计权）
// 拆卡：不再与 11 域 FFT 预测曲线混画（11 已删除 4y 计算与出口）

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

function toPath(xs: number[], values: number[], min: number, max: number): string {
  const span = max - min || 1;
  const n = Math.min(xs.length, values.length);
  if (n === 0) return '';
  return values
    .slice(0, n)
    .map((v, i) => {
      const x = clamp(xs[i], 0, 1) * W;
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
          40 产物未就绪（fail-open）：{payload?.reason ?? query.error?.message ?? 'unknown'}
        </p>
        {payload?.hint && <p className="mt-1 text-[10px] text-slate-500">{payload.hint}</p>}
      </div>
    );
  }

  const totalDays = num(data.total_days) ?? 1460;
  const tRel = (data.series?.t_rel ?? []).filter((v): v is number => typeof v === 'number');
  const levels = (data.series?.level ?? []).filter((v): v is number => typeof v === 'number');
  const n = Math.min(tRel.length, levels.length);
  const xs = tRel.slice(0, n).map((t) => t / totalDays);
  const ys = levels.slice(0, n);

  const min = ys.length > 0 ? Math.min(...ys) : 0;
  const max = ys.length > 0 ? Math.max(...ys) : 0;
  const avg = ys.length > 0 ? ys.reduce((a, b) => a + b, 0) / ys.length : 0;

  const progress = num(data.progress);
  const daysSince = num(data.t_rel_current);
  const stageName = data.current_stage_name ?? '—';
  const currentLevel = num(data.current_level);
  const halvingDate = data.anchor?.halving_date ?? '—';
  const method = data.anchor?.method ?? data.method ?? '—';
  const asOf = data.as_of ?? null;
  const staleDays =
    asOf && !Number.isNaN(Date.parse(asOf))
      ? Math.floor((Date.now() - Date.parse(asOf)) / 86400000)
      : null;

  // 实际 / 偏差 / 校准（40 产物透传，前端零重算）
  const actual = data.actual && !data.actual.degraded ? data.actual : null;
  const deviation = data.deviation ?? null;
  const calibration = data.calibration ?? null;
  const devT = deviation?.series?.t_rel ?? [];
  const devTheory = deviation?.series?.theory ?? [];
  const devActual = deviation?.series?.actual ?? [];
  const devGap = deviation?.series?.gap ?? [];
  const devN = Math.min(devT.length, devTheory.length, devActual.length, devGap.length);
  const devX = devT.slice(0, devN).map((t) => t / totalDays);
  const calT = calibration?.calibrated_series?.t_rel ?? [];
  const calL = calibration?.calibrated_series?.level ?? [];
  const calN = Math.min(calT.length, calL.length);
  const calX = calT.slice(0, calN).map((t) => t / totalDays);
  const signed = (v: number | null | undefined, suffix = '') =>
    typeof v === 'number' && Number.isFinite(v) ? `${v >= 0 ? '+' : ''}${v}${suffix}` : '—';

  // 曲线内可点节点：当前定位 + 数据截止（同一位置，合并为一个节点）
  const chartNodes: HNode[] = [];
  if (daysSince !== null) {
    const rows: Array<[string, string]> = [
      ['当前阶段', stageName],
      ['减半后', `${Math.round(daysSince)}d / ${Math.round(totalDays)}d`],
      ['进度', progress !== null ? `${(progress * 100).toFixed(1)}%` : '—'],
      ['形态 level', fmt(currentLevel, 3)],
      ['数据截止', asOf ?? '—'],
      ['轨迹滞后', staleDays !== null ? `${staleDays}d` : '—'],
      ['锚定减半日', halvingDate],
      ['曲线方法', method],
    ];
    if (actual) {
      rows.push([
        '实际收盘',
        actual.last_close != null ? `$${actual.last_close.toLocaleString()}` : '—',
      ]);
      rows.push([
        '峰值→谷底',
        actual.drawdown_from_peak_pct != null
          ? `${actual.drawdown_from_peak_pct.toFixed(1)}%`
          : '—',
      ]);
    }
    if (deviation) {
      rows.push([
        '当前偏差',
        deviation.current_gap != null
          ? `${(deviation.current_gap * 100).toFixed(1)}pp（正=实际强于理论）`
          : '—',
      ]);
    }
    if (calibration) {
      rows.push([
        '相位滞后',
        calibration.phase_lag_days != null ? `${signed(calibration.phase_lag_days)}d` : '—',
      ]);
      rows.push([
        '有界校准',
        calibration.applied
          ? `δ${signed(calibration.phase_shift_days)}d / β${signed(calibration.level_offset)}${
              calibration.at_bound ? '（触界）' : ''
            }`
          : '未生效（改善不足 10%）',
      ]);
      rows.push(['可信度', calibration.credibility === 'ok' ? '可接受' : '低（偏差大）']);
    }
    chartNodes.push({
      id: 'current',
      label: '当前定位 / 数据截止',
      date: asOf ?? '—',
      leftPct: (daysSince / totalDays) * 100,
      rows,
      note: '形态 level 为无量纲理论值，非价格、非收益率；实际/偏差/校准均为只读透传，不补造。',
    });
  }

  // 减半里程碑：4y 理论形态锚点，卡片内 chip 呈现（时间轴与价格轴不同源，不硬贴到曲线上）
  const milestoneNodes: HNode[] = (data.milestones ?? [])
    .filter((m) => m && m.label)
    .map((m, i) => {
      const label = m.label ?? `里程碑 ${i + 1}`;
      const rows: Array<[string, string]> = [
        ['里程碑', label],
        ['锚定日期', m.date ?? '—'],
      ];
      if (typeof m.t_rel === 'number') rows.push(['减半后', `${m.t_rel} 天`]);
      rows.push(['曲线方法', method]);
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
        <span className="rounded border border-indigo-500/35 bg-indigo-500/10 px-1.5 py-0.5 text-[9.5px] text-indigo-300">
          源：40 theory_cycle.json#halving
        </span>
        <span className="rounded border border-slate-600 border-dashed px-1.5 py-0.5 text-[9.5px] text-slate-400">
          shadow_record_only · 不计权
        </span>
        {asOf && (
          <span className="rounded border border-slate-700 bg-slate-800/60 px-1.5 py-0.5 font-mono text-[9.5px] text-slate-400">
            数据截止 {asOf}
          </span>
        )}
        {staleDays !== null && staleDays > 7 && (
          <span className="rounded border border-amber-600/40 bg-amber-500/10 px-1.5 py-0.5 text-[9.5px] text-amber-300">
            产物滞后 {staleDays}d
          </span>
        )}
      </div>

      <div className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 sm:grid-cols-4">
        <div className="flex items-baseline justify-between border-b border-slate-800/60 pb-0.5 text-[10.5px]">
          <span className="text-slate-500">锚定减半日</span>
          <span className="font-mono text-slate-300">{halvingDate}</span>
        </div>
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
      </div>

      {(calibration || actual) && (
        <div className="mt-1 grid grid-cols-2 gap-x-3 gap-y-1 sm:grid-cols-4">
          <div className="flex items-baseline justify-between border-b border-slate-800/60 pb-0.5 text-[10.5px]">
            <span className="text-slate-500">理论底</span>
            <span className="font-mono text-slate-300">{calibration?.theory_trough?.date ?? '—'}</span>
          </div>
          <div className="flex items-baseline justify-between border-b border-slate-800/60 pb-0.5 text-[10.5px]">
            <span className="text-slate-500">实际区间低</span>
            <span className="font-mono text-slate-300">{actual?.trough?.date ?? '—'}</span>
          </div>
          <div className="flex items-baseline justify-between border-b border-slate-800/60 pb-0.5 text-[10.5px]">
            <span className="text-slate-500">相位滞后</span>
            <span className="font-mono text-slate-300">{signed(calibration?.phase_lag_days, 'd')}</span>
          </div>
          <div className="flex items-baseline justify-between border-b border-slate-800/60 pb-0.5 text-[10.5px]">
            <span className="text-slate-500">偏差 MAE</span>
            <span className="font-mono text-slate-300">{fmt(deviation?.mae)}</span>
          </div>
        </div>
      )}

      {progress !== null && (
        <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-slate-800">
          <div className="h-full rounded-full bg-indigo-500/70" style={{ width: `${clamp(progress * 100, 0, 100)}%` }} />
        </div>
      )}

      <div className="relative mt-2.5 rounded border border-slate-800 bg-[#0a1526]">
        {n > 1 ? (
          <svg viewBox={`0 0 ${W} ${H}`} width="100%" height="130" preserveAspectRatio="none" role="img" aria-label="BTC 减半形态曲线">
            <line
              x1={0}
              x2={W}
              y1={PAD_Y + ((max - avg) / (max - min || 1)) * (H - 2 * PAD_Y)}
              y2={PAD_Y + ((max - avg) / (max - min || 1)) * (H - 2 * PAD_Y)}
              stroke="rgba(148,163,184,0.25)"
              strokeDasharray="3 4"
            />
            <path d={toPath(xs, ys, min, max)} fill="none" stroke="#cbd5e1" strokeWidth={1.4} vectorEffect="non-scaling-stroke" />
            {daysSince !== null && (
              <line
                x1={clamp(daysSince / totalDays, 0, 1) * W}
                x2={clamp(daysSince / totalDays, 0, 1) * W}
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

        {n > 1 && (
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
                  <span className="mx-auto block h-full w-0.5 bg-slate-200/50" />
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
          <span>横轴 = 减半后 0–{Math.round(totalDays)} 天</span>
          <span>纵轴 = 形态 level（非价格）</span>
          <span className="text-sky-400/70">┆ 当前定位可点</span>
        </span>
        <span className="font-mono">生成 {data.generated_at?.slice(0, 10) ?? '—'}</span>
      </div>

      {devN > 1 && (
        <div className="mt-3 rounded border border-slate-800 bg-slate-900/30 p-2">
          <div className="flex flex-wrap items-center justify-between gap-1 text-[9.5px]">
            <span className="text-slate-500">理论与实际（窗口内 min-max 形态对齐）</span>
            <span className="text-slate-600">偏差 = 实际 − 理论（正=实际强于理论）</span>
          </div>
          <div className="relative mt-1 rounded border border-slate-800 bg-[#0a1526]">
            <svg
              viewBox={`0 0 ${W} ${H}`}
              width="100%"
              height="130"
              preserveAspectRatio="none"
              role="img"
              aria-label="减半理论、实际与偏差、有界校准"
            >
              <line
                x1={0}
                x2={W}
                y1={H / 2}
                y2={H / 2}
                stroke="rgba(148,163,184,0.25)"
                strokeDasharray="3 4"
              />
              <path
                d={`M0,${H / 2} ${toPath(devX, devGap.slice(0, devN), -1, 1).replace(/^M/, 'L')} L${W},${H / 2} Z`}
                fill="rgba(244,63,94,0.14)"
                stroke="none"
              />
              <path
                d={toPath(devX, devTheory.slice(0, devN), 0, 1)}
                fill="none"
                stroke="#94a3b8"
                strokeWidth={1.2}
                strokeDasharray="4 3"
                vectorEffect="non-scaling-stroke"
              />
              <path
                d={toPath(devX, devActual.slice(0, devN), 0, 1)}
                fill="none"
                stroke="#38bdf8"
                strokeWidth={1.4}
                vectorEffect="non-scaling-stroke"
              />
              {calN > 1 && (
                <path
                  d={toPath(calX, calL.slice(0, calN), 0, 1)}
                  fill="none"
                  stroke="#f59e0b"
                  strokeWidth={1.2}
                  strokeDasharray="1 3"
                  vectorEffect="non-scaling-stroke"
                />
              )}
              <path
                d={toPath(devX, devGap.slice(0, devN), -1, 1)}
                fill="none"
                stroke="rgba(244,63,94,0.75)"
                strokeWidth={0.9}
                vectorEffect="non-scaling-stroke"
              />
            </svg>
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-3 text-[9px] text-slate-600">
            <span className="flex items-center gap-1">
              <i className="inline-block h-0 w-3.5 border-t-2 border-dashed border-slate-400" />
              理论（预注册）
            </span>
            <span className="flex items-center gap-1">
              <i className="inline-block h-0 w-3.5 border-t-2 border-sky-400" />
              实际（收盘归一化）
            </span>
            <span className="flex items-center gap-1">
              <i className="inline-block h-0 w-3.5 border-t-2 border-dotted border-amber-500" />
              有界校准
            </span>
            <span className="flex items-center gap-1">
              <i className="inline-block h-2 w-3.5 bg-rose-500/20" />
              偏差面积（中线=0）
            </span>
          </div>
          {calibration && (
            <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[9.5px]">
              <span className={calibration.applied ? 'text-emerald-300' : 'text-slate-400'}>
                校准 {calibration.applied ? '已生效' : '未生效（改善不足）'}
              </span>
              {calibration.applied && (
                <span className="text-slate-400">
                  δ{signed(calibration.phase_shift_days)}d / β{signed(calibration.level_offset)}
                  {calibration.at_bound ? '（触界）' : ''}
                </span>
              )}
              <span className="text-slate-500">
                MAE {fmt(calibration.mae_raw)} → {fmt(calibration.mae_calibrated)}
              </span>
              {calibration.improvement_pct != null && (
                <span className="text-slate-500">改善 {calibration.improvement_pct}%</span>
              )}
              <span
                className={
                  calibration.credibility === 'ok' ? 'text-slate-400' : 'text-amber-300/80'
                }
              >
                可信度 {calibration.credibility === 'ok' ? '可接受' : '低（偏差大）'}
              </span>
              <span className="text-slate-600">窗口 {calibration.window_days}d</span>
            </div>
          )}
          {calibration?.note && (
            <p className="mt-1 text-[9px] leading-relaxed text-slate-600">{calibration.note}</p>
          )}
        </div>
      )}

      {data.actual?.degraded && (
        <p className="mt-1.5 text-[9.5px] text-amber-300/80">
          实际曲线不可用：{data.actual.degraded}（理论曲线不受影响，不补造）
        </p>
      )}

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
