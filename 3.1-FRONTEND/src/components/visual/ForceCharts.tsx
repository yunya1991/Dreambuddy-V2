'use client';

// 八维力量视图图表（G1）：对齐设计稿 v0.6 —— 独立力量总览 + 价格锚定三图联动（价格 / 因子 / 力量分解）
// + 因子力量卡 + 价格关系证据抽屉。
// 硬约束：前端零统计重算——force / d / s / w / c / 关系标签 / regime / lag_curve 全部来自后端 payload；
// 缺口显示为断线/灰带，不补 0；实时态不展示未来收益（research=false 时 research 字段恒为 null）。

import { useMemo, useState } from 'react';
import {
  Area,
  Bar,
  CartesianGrid,
  Cell,
  ComposedChart,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Scatter,
  Tooltip,
  XAxis,
  YAxis,
  usePlotArea,
  useXAxisScale,
  useYAxisScale,
} from 'recharts';
import type {
  EightDimDimensionPriceRelation,
  EightDimFactor,
  EightDimIntraRelation,
  EightDimPriceContext,
  EightDimPriceRelation,
} from './types';

const DAY = 86400;
const UP = '#10b981';
const DOWN = '#f43f5e';
const CB_UP = '#3b82f6';
const CB_DOWN = '#f59e0b';
const MA20_COLOR = '#fbbf24';
const MA60_COLOR = '#a78bfa';
const FORCE_LINE_COLOR = '#6366f1'; // indigo-500：力量线（右轴）
const SHIFT_COLOR = '#c084fc'; // violet-400：研究模式领先平移线
const FACTOR_COLORS = ['#60a5fa', '#34d399', '#fbbf24', '#f472b6', '#a78bfa', '#22d3ee'];
const REGIME_UP = 'rgba(16,185,129,0.06)';
const REGIME_DOWN = 'rgba(244,63,94,0.06)';

const TOOLTIP_STYLE = {
  background: '#0f172a',
  border: '1px solid #1e293b',
  borderRadius: 8,
  fontSize: 11,
};

function fmtDate(t: number | null | undefined): string {
  if (typeof t !== 'number' || !Number.isFinite(t)) return '—';
  const d = new Date(t * 1000);
  return Number.isNaN(d.getTime()) ? '—' : d.toISOString().slice(0, 10);
}

function fmt(v: number | null | undefined, digits = 2): string {
  return typeof v === 'number' && Number.isFinite(v) ? v.toFixed(digits) : '—';
}

function dayOf(t: number): number {
  return Math.floor(t / DAY);
}

export function factorColor(index: number): string {
  return FACTOR_COLORS[index % FACTOR_COLORS.length];
}

export function relationLabelText(rel: EightDimPriceRelation | null | undefined): string {
  if (!rel) return '无关系数据';
  switch (rel.label) {
    case 'leading':
      return '领先';
    case 'coincident':
      return '共振';
    case 'lagging':
      return '滞后';
    case 'unstable':
      return '不稳定';
    default:
      // 样本不足时不再显示「无稳定关系」，改为「积累中 n/required」，
      // 让 C1 刚接入的因子也能看到真实证据（曲线已下发，不给方向结论）。
      if (rel.note === 'insufficient_samples' && (rel.lag_curve?.length ?? 0) > 0) {
        const need = rel.required_samples ?? 120;
        return `积累中 ${rel.sample_n}/${need}`;
      }
      return '无稳定关系';
  }
}

function relationChipClass(rel: EightDimPriceRelation | null | undefined): string {
  if (!rel || rel.label === null) {
    return rel?.note === 'insufficient_samples'
      ? 'border-amber-500/30 bg-amber-500/10 text-amber-300'
      : 'border-slate-700 bg-slate-800/40 text-slate-400';
  }
  switch (rel.label) {
    case 'leading':
      return 'border-sky-500/40 bg-sky-500/10 text-sky-300';
    case 'coincident':
      return 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300';
    case 'lagging':
      return 'border-amber-500/40 bg-amber-500/10 text-amber-300';
    default:
      return 'border-rose-500/40 bg-rose-500/10 text-rose-300';
  }
}

function nearestDay<T>(map: Map<number, T>, t: number, tol = 1): T | undefined {
  const d = dayOf(t);
  const direct = map.get(d);
  if (direct !== undefined) return direct;
  for (let off = 1; off <= tol; off++) {
    const a = map.get(d - off);
    if (a !== undefined) return a;
    const b = map.get(d + off);
    if (b !== undefined) return b;
  }
  return undefined;
}

// ── 力量总览：多因子 force 曲线（只横向找异常，不承担精确读价）
export function ForceOverviewChart({
  factors,
  height = 200,
  syncId = 'eight-dim-force',
}: {
  factors: EightDimFactor[];
  height?: number;
  syncId?: string;
}) {
  const withForce = factors.filter((f) => (f.force?.series?.length ?? 0) > 0);
  const [hidden, setHidden] = useState<string[]>([]);

  const data = useMemo(() => {
    const map = new Map<number, Record<string, number | null>>();
    for (const f of withForce) {
      for (const p of f.force?.series ?? []) {
        const day = dayOf(p.t);
        const row = map.get(day) ?? { t: day };
        if (typeof p.force === 'number') row[f.factor_name] = p.force;
        map.set(day, row);
      }
    }
    return [...map.values()].sort((a, b) => Number(a.t) - Number(b.t));
  }, [withForce]);

  const toggle = (name: string) =>
    setHidden((prev) => (prev.includes(name) ? prev.filter((n) => n !== name) : [...prev, name]));

  if (withForce.length === 0) {
    return (
      <div className="rounded-lg border border-dashed border-slate-800 bg-slate-950/30 px-3 py-5 text-center text-[11px] text-slate-500">
        本维度暂无可用力量序列（样本不足或未开放）— 不补造
      </div>
    );
  }

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/40 p-3">
      <header className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-[12px] font-medium text-slate-200">因子力量总览</h3>
          <p className="text-[9.5px] text-slate-500">
            force = d·s·m·(1+αc)，区间 [-1,1]；仅用于横向找异常
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1">
          {withForce.map((f, i) => {
            const on = !hidden.includes(f.factor_name);
            return (
              <button
                key={f.factor_name}
                type="button"
                aria-pressed={on}
                onClick={() => toggle(f.factor_name)}
                className="flex items-center gap-1 rounded border border-slate-800 bg-slate-900/60 px-1.5 py-0.5 text-[9px] hover:border-slate-700"
              >
                <span
                  className="inline-block h-2 w-2 rounded-full"
                  style={{ backgroundColor: factorColor(i), opacity: on ? 1 : 0.3 }}
                />
                <span className={on ? 'text-slate-300' : 'text-slate-600'}>
                  {f.semantics?.display_name ?? f.factor_name}
                </span>
              </button>
            );
          })}
        </div>
      </header>
      <ResponsiveContainer width="100%" height={height}>
        <ComposedChart data={data} syncId={syncId} margin={{ top: 6, right: 10, bottom: 0, left: 0 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
          <XAxis
            dataKey="t"
            type="number"
            scale="time"
            domain={['dataMin', 'dataMax']}
            tickFormatter={(t) => fmtDate(Number(t) * DAY).slice(5)}
            tick={{ fontSize: 9, fill: '#64748b' }}
            minTickGap={48}
          />
          <YAxis
            domain={[-1, 1]}
            tick={{ fontSize: 9, fill: '#64748b' }}
            width={40}
            tickFormatter={(v) => Number(v).toFixed(1)}
          />
          <Tooltip
            contentStyle={TOOLTIP_STYLE}
            labelStyle={{ color: '#94a3b8' }}
            labelFormatter={(t) => fmtDate(Number(t) * DAY)}
          />
          <ReferenceLine y={0} stroke="#475569" strokeDasharray="4 3" />
          {withForce.map((f, i) =>
            hidden.includes(f.factor_name) ? null : (
              <Line
                key={f.factor_name}
                type="monotone"
                dataKey={f.factor_name}
                name={f.semantics?.display_name ?? f.factor_name}
                stroke={factorColor(i)}
                strokeWidth={1.3}
                dot={false}
                connectNulls={false}
                isAnimationActive={false}
              />
            ),
          )}
        </ComposedChart>
      </ResponsiveContainer>
    </section>
  );
}

// ── 蜡烛行 / 蜡烛层：Recharts v3 hooks 读取尺度，自行绘制 wick/body 与力量条带
interface CandleRow {
  t: number;
  open: number | null;
  high: number | null;
  low: number | null;
  close: number | null;
  ma20: number | null;
  ma60: number | null;
  force: number | null;
  regime?: string | null;
  raw?: number | null;
  direction?: number | null;
  percentile?: number | null;
  force_shifted?: number | null;
  event?: boolean;
}

function CandleLayer({
  rows,
  xAxisId,
  yAxisId,
  up,
  down,
  showRibbon,
}: {
  rows: CandleRow[];
  xAxisId: string;
  yAxisId: string;
  up: string;
  down: string;
  showRibbon: boolean;
}) {
  const xScale = useXAxisScale(xAxisId);
  const yScale = useYAxisScale(yAxisId);
  const area = usePlotArea();
  if (!xScale || !yScale || !area) return null;

  const ribbonY = area.y + area.height - 8;
  const stepOf = (i: number): number => {
    const cur = xScale(rows[i].t);
    const next = i + 1 < rows.length ? xScale(rows[i + 1].t) : undefined;
    const prev = i > 0 ? xScale(rows[i - 1].t) : undefined;
    if (cur === undefined) return 0;
    if (next !== undefined && next > cur) return next - cur;
    if (prev !== undefined && cur > prev) return cur - prev;
    return 8;
  };

  return (
    <g>
      {rows.map((r, i) => {
        const x = xScale(r.t);
        if (x === undefined) return null;
        const step = stepOf(i);
        const width = Math.max(1, Math.min(9, step * 0.6));
        const hasOhlc =
          r.open !== null && r.high !== null && r.low !== null && r.close !== null;
        let candle = null;
        if (hasOhlc) {
          const yo = yScale(r.open as number);
          const yc = yScale(r.close as number);
          const yh = yScale(r.high as number);
          const yl = yScale(r.low as number);
          if ([yo, yc, yh, yl].some((v) => v === undefined)) {
            candle = null;
          } else {
            const rising = (r.close as number) >= (r.open as number);
            const color = rising ? up : down;
            const top = Math.min(yo as number, yc as number);
            const bodyH = Math.max(1, Math.abs((yc as number) - (yo as number)));
            candle = (
              <g key={`c-${r.t}`}>
                <line x1={x} x2={x} y1={yh as number} y2={yl as number} stroke={color} strokeWidth={1} />
                <rect x={x - width / 2} y={top} width={width} height={bodyH} fill={color} opacity={0.9} />
              </g>
            );
          }
        }
        let ribbon = null;
        if (showRibbon && typeof r.force === 'number' && Number.isFinite(r.force)) {
          const mag = Math.min(1, Math.abs(r.force));
          ribbon = (
            <rect
              key={`r-${r.t}`}
              x={x - width / 2}
              y={ribbonY}
              width={Math.max(1, width)}
              height={5}
              fill={r.force >= 0 ? up : down}
              opacity={0.25 + mag * 0.65}
            />
          );
        }
        if (!candle && !ribbon) return null;
        return (
          <g key={`${r.t}`}>
            {candle}
            {ribbon}
          </g>
        );
      })}
    </g>
  );
}

// ── regime 背景底纹层：逐日 up/down 段画极淡背景（仅供视觉，不进入方向）
function RegimeLayer({ rows, xAxisId }: { rows: CandleRow[]; xAxisId: string }) {
  const xScale = useXAxisScale(xAxisId);
  const area = usePlotArea();
  if (!xScale || !area) return null;
  const segs: { color: string; t0: number; t1: number }[] = [];
  let i = 0;
  while (i < rows.length) {
    const r = rows[i];
    const color = r.regime === 'up' ? REGIME_UP : r.regime === 'down' ? REGIME_DOWN : null;
    if (!color) {
      i++;
      continue;
    }
    let j = i;
    while (j < rows.length && rows[j].regime === r.regime) j++;
    segs.push({ color, t0: rows[i].t, t1: rows[j - 1].t });
    i = j;
  }
  if (segs.length === 0) return null;
  const first = rows[0] ? xScale(rows[0].t) : undefined;
  const last = rows.length > 1 ? xScale(rows[rows.length - 1].t) : undefined;
  const step =
    first !== undefined && last !== undefined && rows.length > 1
      ? Math.max(1, ((last as number) - (first as number)) / (rows.length - 1))
      : 8;
  return (
    <g>
      {segs.map((s, k) => {
        const x0 = xScale(s.t0);
        const x1 = xScale(s.t1);
        if (x0 === undefined || x1 === undefined) return null;
        return (
          <rect
            key={k}
            x={(x0 as number) - step / 2}
            y={area.y}
            width={(x1 as number) - (x0 as number) + step}
            height={area.height}
            fill={s.color}
          />
        );
      })}
    </g>
  );
}

function PriceTooltip({
  active,
  payload,
  factorName,
}: {
  active?: boolean;
  payload?: { payload?: Record<string, unknown> }[];
  factorName?: string;
}) {
  if (!active || !payload || payload.length === 0) return null;
  const row = payload[0].payload as unknown as CandleRow;
  if (!row) return null;
  const rows: [string, string][] = [
    ['开', fmt(row.open)],
    ['高', fmt(row.high)],
    ['低', fmt(row.low)],
    ['收', fmt(row.close)],
    ['MA20', fmt(row.ma20)],
    ['MA60', fmt(row.ma60)],
  ];
  return (
    <div style={TOOLTIP_STYLE} className="px-2 py-1.5">
      <p className="mb-1 text-slate-400">{fmtDate(row.t)}</p>
      <div className="grid grid-cols-3 gap-x-3 gap-y-0.5 font-mono">
        {rows.map(([k, v]) => (
          <span key={k} className="text-slate-300">
            {k} {v}
          </span>
        ))}
      </div>
      <div className="mt-1 space-y-0.5 border-t border-slate-800 pt-1 font-mono text-[10px] text-slate-300">
        {factorName ? <p>{factorName} force {fmt(row.force, 3)}</p> : null}
        {typeof row.raw === 'number' ? <p>raw {fmt(row.raw, 3)}</p> : null}
        {row.regime ? <p>regime {row.regime}</p> : null}
      </div>
    </div>
  );
}

type ForceOverlayMode = 'both' | 'ribbon' | 'off';

// ── 价格锚定三图联动：价格主图 + 因子从图 + 力量分解从图（共享 x 轴 / 十字光标）
export function PriceForceChart({
  priceContext,
  factors,
  research = false,
}: {
  priceContext: EightDimPriceContext | null;
  factors: EightDimFactor[];
  research?: boolean;
}) {
  const [overlay, setOverlay] = useState<ForceOverlayMode>('both');
  const [logScale, setLogScale] = useState(false);
  const [colorBlind, setColorBlind] = useState(false);
  const [replayEnd, setReplayEnd] = useState<number | null>(null);

  const up = colorBlind ? CB_UP : UP;
  const down = colorBlind ? CB_DOWN : DOWN;

  const priceSeries = priceContext?.series ?? [];
  const forceFactors = factors.filter((f) => (f.force?.series?.length ?? 0) > 0);
  const selectable = forceFactors.length > 0 ? forceFactors : factors.filter((f) => f.status === 'available');
  const [selectedName, setSelectedName] = useState<string>('');

  const selectedFactor = useMemo<EightDimFactor | undefined>(() => {
    const pool = selectable.length > 0 ? selectable : factors;
    if (pool.length === 0) return undefined;
    if (selectedName && pool.some((f) => f.factor_name === selectedName)) {
      return pool.find((f) => f.factor_name === selectedName);
    }
    return pool[0];
  }, [selectable, factors, selectedName]);

  const selColorIdx = useMemo(() => {
    const idx = forceFactors.findIndex((f) => f.factor_name === selectedFactor?.factor_name);
    return idx >= 0 ? idx : 0;
  }, [forceFactors, selectedFactor]);

  // 对齐：以价格日为公共 x 轴；因子 raw / 力量按最近日（容差 1 天）挂到价格行
  const rows = useMemo<CandleRow[]>(() => {
    const rawByDay = new Map<number, number | null>();
    const forceByDay = new Map<number, { d: number | null; pct: number | null; f: number | null }>();
    const forceSeq: { t: number; pct: number | null }[] = [];
    if (selectedFactor) {
      for (const p of selectedFactor.series ?? []) {
        rawByDay.set(dayOf(p.t), p.raw ?? null);
      }
      for (const p of selectedFactor.force?.series ?? []) {
        forceByDay.set(dayOf(p.t), {
          d: p.direction ?? null,
          pct: p.percentile ?? null,
          f: p.force ?? null,
        });
        forceSeq.push({ t: p.t, pct: p.percentile ?? null });
      }
    }
    // 事件锚点：因子进入极值（pct ≥0.9 或 ≤0.1）的边沿，仅展示用
    const eventDays = new Set<number>();
    let prevExtreme = false;
    for (const p of forceSeq) {
      const extreme = typeof p.pct === 'number' && (p.pct >= 0.9 || p.pct <= 0.1);
      if (extreme && !prevExtreme) eventDays.add(dayOf(p.t));
      prevExtreme = extreme;
    }

    const lag = selectedFactor?.price_relation?.lag_days ?? null;
    const isLeading = selectedFactor?.price_relation?.label === 'leading' && typeof lag === 'number';

    return priceSeries.map((p) => {
      const raw = selectedFactor ? nearestDay(rawByDay, p.t) : undefined;
      const fp = selectedFactor ? nearestDay(forceByDay, p.t) : undefined;
      let shifted: number | null = null;
      if (research && isLeading && lag !== null && fp) {
        const shiftedFp = forceByDay.get(dayOf(p.t) + lag);
        shifted = shiftedFp?.f ?? null;
      }
      return {
        t: p.t,
        open: p.open,
        high: p.high,
        low: p.low,
        close: p.close,
        ma20: p.ma20,
        ma60: p.ma60,
        regime: p.regime ?? null,
        raw: raw === undefined ? null : raw,
        direction: fp?.d ?? null,
        percentile: fp?.pct ?? null,
        force: fp?.f ?? null,
        force_shifted: shifted,
        event: eventDays.has(dayOf(p.t)),
      };
    });
  }, [priceSeries, selectedFactor, research]);

  const endIdx = replayEnd ?? rows.length;
  const shown = rows.slice(0, Math.max(1, endIdx));
  const eventXs = shown.filter((r) => r.event).map((r) => r.t);
  const latest = priceContext?.latest ?? null;
  const selRawBand = selectedFactor?.raw_percentiles ?? null;

  if (priceSeries.length === 0) {
    return (
      <section className="rounded-xl border border-slate-800 bg-slate-900/40 p-3">
        <div className="rounded-lg border border-dashed border-slate-800 bg-slate-950/30 px-3 py-6 text-center text-[11px] text-slate-500">
          价格上下文不可用（后端未产出 price_context）— 力量图不阻塞，不补造价格
        </div>
      </section>
    );
  }

  const showRibbon = overlay !== 'off';
  const showForceLine = overlay === 'both';
  const trendText = latest?.trend === 'up' ? '多头' : latest?.trend === 'down' ? '空头' : '震荡';

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/40 p-3">
      <h3 className="mb-2 text-[12px] font-medium text-slate-200">价格锚定主图 · 三图联动</h3>
      {/* 信息 chips 行 */}
      <div className="mb-2 flex flex-wrap items-center gap-1.5 text-[10px] text-slate-400">
        <span className="rounded border border-slate-700 bg-slate-800/50 px-1.5 py-0.5 font-medium text-slate-200">
          龙头 {priceContext?.leader ?? 'BTC'}
        </span>
        <span className="rounded border border-slate-700 bg-slate-800/50 px-1.5 py-0.5">
          趋势 {trendText}
          {latest?.ma20 != null && latest?.ma60 != null
            ? `（MA20 ${latest.ma20 > latest.ma60 ? '>' : '<'} MA60）`
            : ''}
        </span>
        <span className="rounded border border-slate-700 bg-slate-800/50 px-1.5 py-0.5">
          20d涨幅 {fmt(latest?.ret_20d)}
        </span>
        <span className="rounded border border-slate-700 bg-slate-800/50 px-1.5 py-0.5">
          20d振幅 {fmt(latest?.atr_pct)}
        </span>
        <span className="rounded border border-slate-700 bg-slate-800/50 px-1.5 py-0.5">
          数据截至 {fmtDate(latest?.t)}
        </span>
        <span className="rounded border border-indigo-500/40 bg-indigo-500/10 px-1.5 py-0.5 text-indigo-200">
          十字光标 三图联动
        </span>
        {priceContext?.has_ohlc === false ? (
          <span className="rounded border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 text-amber-300">
            无 OHLC，降级收盘线
          </span>
        ) : null}
      </div>

      {/* 工具栏：力量叠加分段 + 研究模式指示 + 对数/色盲 + 因子选择 */}
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
          <span className="text-slate-500">力量叠加</span>
          {(['both', 'ribbon', 'off'] as const).map((m) => (
            <button
              key={m}
              type="button"
              onClick={() => setOverlay(m)}
              className={`rounded border px-1.5 py-0.5 transition-colors ${
                overlay === m
                  ? 'border-indigo-500/55 bg-indigo-500/15 text-indigo-200'
                  : 'border-slate-800 bg-slate-900/50 text-slate-400 hover:border-slate-700'
              }`}
            >
              {m === 'both' ? '条带+线' : m === 'ribbon' ? '仅条带' : '关闭'}
            </button>
          ))}
          <button
            type="button"
            onClick={() => setLogScale((v) => !v)}
            className={`rounded border px-1.5 py-0.5 transition-colors ${
              logScale
                ? 'border-indigo-500/55 bg-indigo-500/15 text-indigo-200'
                : 'border-slate-800 bg-slate-900/50 text-slate-400 hover:border-slate-700'
            }`}
          >
            对数轴
          </button>
          <button
            type="button"
            onClick={() => setColorBlind((v) => !v)}
            className={`rounded border px-1.5 py-0.5 transition-colors ${
              colorBlind
                ? 'border-indigo-500/55 bg-indigo-500/15 text-indigo-200'
                : 'border-slate-800 bg-slate-900/50 text-slate-400 hover:border-slate-700'
            }`}
          >
            色盲
          </button>
          {research ? (
            <span className="rounded border border-violet-500/50 bg-violet-500/10 px-1.5 py-0.5 text-violet-200">
              研究模式开
            </span>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-1">
          <span className="text-[10px] text-slate-500">因子</span>
          {selectable.length === 0 ? (
            <span className="text-[10px] text-slate-600">无可选</span>
          ) : (
            selectable.map((f) => {
              const on = f.factor_name === selectedFactor?.factor_name;
              return (
                <button
                  key={f.factor_name}
                  type="button"
                  onClick={() => setSelectedName(f.factor_name)}
                  className={`rounded border px-1.5 py-0.5 text-[9.5px] transition-colors ${
                    on
                      ? 'border-sky-500/55 bg-sky-500/15 text-sky-200'
                      : 'border-slate-800 bg-slate-900/50 text-slate-400 hover:border-slate-700'
                  }`}
                >
                  {f.semantics?.display_name ?? f.factor_name}
                </button>
              );
            })
          )}
        </div>
      </div>

      {/* Pane 1：价格主图 */}
      <ResponsiveContainer width="100%" height={300}>
        <ComposedChart
          data={shown}
          syncId="eightdim-linked"
          margin={{ top: 6, right: 8, bottom: 0, left: 0 }}
        >
          <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
          <XAxis
            xAxisId="px"
            dataKey="t"
            type="number"
            scale="time"
            domain={['dataMin', 'dataMax']}
            tickFormatter={(t) => fmtDate(Number(t)).slice(5)}
            minTickGap={48}
            tick={false}
            axisLine={false}
          />
          <YAxis
            yAxisId="price"
            domain={['auto', 'auto']}
            scale={logScale ? 'log' : 'linear'}
            tick={{ fontSize: 9, fill: '#64748b' }}
            width={52}
            tickFormatter={(v) => Number(v).toFixed(0)}
          />
          <YAxis
            yAxisId="force"
            orientation="right"
            domain={[-1, 1]}
            hide={!showForceLine}
            tick={{ fontSize: 9, fill: '#64748b' }}
            width={30}
            tickFormatter={(v) => Number(v).toFixed(1)}
          />
          <Tooltip content={<PriceTooltip factorName={selectedFactor?.semantics?.display_name ?? selectedFactor?.factor_name} />} />
          <ReferenceLine yAxisId="force" y={0} stroke="#475569" strokeDasharray="4 3" />
          {eventXs.map((t) => (
            <ReferenceLine
              key={`ev-${t}`}
              x={t}
              yAxisId="price"
              stroke="#64748b"
              strokeDasharray="3 3"
              strokeWidth={1}
            />
          ))}
          <RegimeLayer rows={shown} xAxisId="px" />
          <CandleLayer
            rows={shown}
            xAxisId="px"
            yAxisId="price"
            up={up}
            down={down}
            showRibbon={showRibbon}
          />
          <Line
            yAxisId="price"
            type="monotone"
            dataKey="ma20"
            name="MA20"
            stroke={MA20_COLOR}
            strokeWidth={1.1}
            dot={false}
            connectNulls={false}
            isAnimationActive={false}
          />
          <Line
            yAxisId="price"
            type="monotone"
            dataKey="ma60"
            name="MA60"
            stroke={MA60_COLOR}
            strokeWidth={1.1}
            strokeDasharray="4 3"
            dot={false}
            connectNulls={false}
            isAnimationActive={false}
          />
          {showForceLine ? (
            <Line
              yAxisId="force"
              type="monotone"
              dataKey="force"
              name="force"
              stroke={FORCE_LINE_COLOR}
              strokeWidth={1.2}
              strokeDasharray="5 3"
              dot={false}
              connectNulls={false}
              isAnimationActive={false}
            />
          ) : null}
          {research ? (
            <Line
              yAxisId="force"
              type="monotone"
              dataKey="force_shifted"
              name="领先平移"
              stroke={SHIFT_COLOR}
              strokeWidth={1.1}
              strokeDasharray="2 3"
              dot={false}
              connectNulls={false}
              isAnimationActive={false}
            />
          ) : null}
        </ComposedChart>
      </ResponsiveContainer>

      {/* Pane 2：因子从图 raw + P10/P90 尾部带 */}
      <ResponsiveContainer width="100%" height={120}>
        <ComposedChart data={shown} syncId="eightdim-linked" margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
          <XAxis
            xAxisId="fx"
            dataKey="t"
            type="number"
            scale="time"
            domain={['dataMin', 'dataMax']}
            tick={false}
            axisLine={false}
          />
          <YAxis
            yAxisId="raw"
            domain={['auto', 'auto']}
            tick={{ fontSize: 9, fill: '#64748b' }}
            width={52}
            tickFormatter={(v) => Number(v).toFixed(0)}
          />
          <Tooltip
            contentStyle={TOOLTIP_STYLE}
            labelFormatter={(t) => fmtDate(Number(t))}
            formatter={(v) => [fmt(Number(v), 3), 'raw']}
          />
          {selRawBand ? (
            <>
              <ReferenceLine yAxisId="raw" y={selRawBand.p90} stroke="#475569" strokeDasharray="4 3" />
              <ReferenceLine yAxisId="raw" y={selRawBand.p10} stroke="#475569" strokeDasharray="4 3" />
            </>
          ) : null}
          <Line
            yAxisId="raw"
            type="monotone"
            dataKey="raw"
            name="raw"
            stroke={factorColor(selColorIdx)}
            strokeWidth={1.2}
            dot={false}
            connectNulls={false}
            isAnimationActive={false}
          />
        </ComposedChart>
      </ResponsiveContainer>

      {/* Pane 3：力量分解 d 柱 + force 线 */}
      <ResponsiveContainer width="100%" height={130}>
        <ComposedChart data={shown} syncId="eightdim-linked" margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
          <XAxis
            xAxisId="dcx"
            dataKey="t"
            type="number"
            scale="time"
            domain={['dataMin', 'dataMax']}
            tickFormatter={(t) => fmtDate(Number(t)).slice(5)}
            tick={{ fontSize: 9, fill: '#64748b' }}
            minTickGap={48}
          />
          <YAxis
            yAxisId="force2"
            domain={[-1, 1]}
            tick={{ fontSize: 9, fill: '#64748b' }}
            width={52}
            tickFormatter={(v) => Number(v).toFixed(1)}
          />
          <Tooltip
            contentStyle={TOOLTIP_STYLE}
            labelFormatter={(t) => fmtDate(Number(t))}
          />
          <ReferenceLine yAxisId="force2" y={0} stroke="#475569" strokeDasharray="4 3" />
          <Bar
            yAxisId="force2"
            dataKey="direction"
            name="d"
            barSize={5}
            isAnimationActive={false}
          >
            {shown.map((r, i) => (
              <Cell
                key={i}
                fill={
                  typeof r.direction === 'number'
                    ? r.direction > 0
                      ? up
                      : r.direction < 0
                        ? down
                        : '#334155'
                    : 'transparent'
                }
              />
            ))}
          </Bar>
          <Line
            yAxisId="force2"
            type="monotone"
            dataKey="force"
            name="force"
            stroke={FORCE_LINE_COLOR}
            strokeWidth={1.3}
            dot={false}
            connectNulls={false}
            isAnimationActive={false}
          />
        </ComposedChart>
      </ResponsiveContainer>

      <div className="mt-2 flex flex-wrap items-center gap-2 text-[9.5px] text-slate-500">
        <span>as-of 回放</span>
        <input
          type="range"
          min={1}
          max={Math.max(1, rows.length)}
          value={shown.length}
          onChange={(e) => setReplayEnd(Number(e.target.value))}
          className="h-1 min-w-[120px] flex-1 accent-indigo-500"
        />
        <span className="font-mono text-slate-400">{fmtDate(shown[shown.length - 1]?.t)}</span>
        {replayEnd !== null && replayEnd < rows.length ? (
          <button
            type="button"
            onClick={() => setReplayEnd(null)}
            className="rounded border border-slate-700 bg-slate-800/60 px-1.5 py-0.5 text-[9px] text-slate-300"
          >
            回到最新
          </button>
        ) : null}
      </div>
      <p className="mt-1 text-[9.5px] text-slate-600">
        K 线下条带编码选中因子 force 方向/强度；三图共享 x 轴与十字光标；
        事件虚线=因子进入极值（pct 90/10 分位边沿）；研究模式叠加领先平移线（紫色）。
        {priceContext?.has_ohlc === false ? ' 无 OHLC 降级为收盘线。' : ''}
      </p>
    </section>
  );
}

// ── 因子卡：双向 force 条（带零线）
function ForceBar({ value, color }: { value: number | null; color: string }) {
  const v = typeof value === 'number' && Number.isFinite(value) ? Math.max(-1, Math.min(1, value)) : 0;
  const pct = v * 50; // -50..+50
  const left = 50 + Math.min(0, pct);
  const width = Math.abs(pct);
  return (
    <div className="relative h-3 w-full rounded bg-slate-800/60">
      <div className="absolute left-1/2 top-0 h-full w-px bg-slate-600" />
      <div
        className="absolute top-0 h-full rounded"
        style={{ left: `${left}%`, width: `${width}%`, backgroundColor: color }}
      />
    </div>
  );
}

// ── 因子卡：raw + 主锚迷你 sparkline
function MiniSparkline({ factor, color }: { factor: EightDimFactor; color: string }) {
  const series = factor.series ?? [];
  if (series.length < 2) {
    return (
      <div className="flex h-14 items-center justify-center rounded border border-dashed border-slate-800 bg-slate-950/30 text-[9px] text-slate-600">
        raw + 主锚：序列不足
      </div>
    );
  }
  const data = series.map((p) => ({ t: p.t, raw: p.raw, anchor: p.anchor }));
  return (
    <ResponsiveContainer width="100%" height={56}>
      <ComposedChart data={data} margin={{ top: 2, right: 4, bottom: 0, left: 0 }}>
        <Line
          type="monotone"
          dataKey="raw"
          name="raw"
          stroke={color}
          strokeWidth={1.2}
          dot={false}
          isAnimationActive={false}
        />
        <Line
          type="monotone"
          dataKey="anchor"
          name="主锚"
          stroke="#64748b"
          strokeWidth={0.9}
          strokeDasharray="3 2"
          dot={false}
          isAnimationActive={false}
        />
        <Tooltip
          contentStyle={TOOLTIP_STYLE}
          labelFormatter={(t) => fmtDate(Number(t))}
        />
      </ComposedChart>
    </ResponsiveContainer>
  );
}

function trajectoryBadge(trajectory: string | undefined, mult: number | null): string {
  const m = typeof mult === 'number' ? mult.toFixed(1) : '—';
  const t = trajectory ?? '—';
  return `${t} ×${m}`;
}

function fmtObservationValue(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  return value.toFixed(6).replace(/0+$/, '').replace(/\.$/, '');
}

function CurrentObservationPanel({ factor }: { factor: EightDimFactor }) {
  const a = factor.current_assessment;
  if (!a) return null;
  const isProbability = a.basis === 'current_policy_probability';
  const rawLatest = a.latest_value ?? (isProbability ? a.strength : null);
  const latest = isProbability
    ? typeof rawLatest === 'number' && Number.isFinite(rawLatest)
      ? `${(rawLatest * 100).toFixed(1)}%`
      : '—'
    : fmtObservationValue(rawLatest);
  const event = a.release_ts
    ? `发布 ${fmtDate(a.release_ts)}${a.release_age_days != null ? ` · ${a.release_age_days}d 前` : ''}`
    : `观测 ${fmtDate(a.observation_ts)}`;
  const tone =
    a.direction === 1
      ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
      : a.direction === -1
        ? 'border-rose-500/40 bg-rose-500/10 text-rose-300'
        : 'border-slate-600 bg-slate-800/50 text-slate-300';

  return (
    <div
      className="mb-2 rounded-lg border border-indigo-500/25 bg-indigo-950/15 px-2.5 py-2"
      data-testid={`c4-current-observation-${factor.factor_name}`}
    >
      <div className="mb-1.5 flex flex-wrap items-center justify-between gap-1">
        <span className="text-[9.5px] font-medium text-indigo-200">当下真实观测</span>
        <span className={`rounded border px-1.5 py-0.5 text-[9px] ${tone}`}>
          {a.direction_label ?? '不可定向'}
        </span>
      </div>
      <div className="flex flex-wrap items-end gap-x-4 gap-y-1 text-[10px]">
        <div>
          <span className="mr-1 text-slate-500">{isProbability ? '当下概率' : '最新值'}</span>
          <span className="font-mono text-[12px] text-slate-100">{latest}</span>
        </div>
        {!isProbability ? (
          <>
            <div>
              <span className="mr-1 text-slate-500">前值</span>
              <span className="font-mono text-slate-300">{fmtObservationValue(a.previous_value)}</span>
            </div>
            <div>
              <span className="mr-1 text-slate-500">两期变化</span>
              <span className="font-mono text-slate-300">{fmtObservationValue(a.value_change)}</span>
            </div>
          </>
        ) : null}
        <span className="ml-auto font-mono text-[9px] text-slate-400">{event}</span>
      </div>
      <div className="mt-1 text-[8.5px] text-amber-400/80">
        当下语义 · 未校准，不替代历史统计
        {a.reason ? ` · ${a.reason}` : ''}
      </div>
    </div>
  );
}

// ── 因子力量卡：对齐设计稿 §2 卡（语义 chips + 指标格 + force/weighted 条 + raw sparkline）
export function FactorForceCard({ factor, index }: { factor: EightDimFactor; index: number }) {
  const force = factor.force;
  const latest = force?.latest;
  const relation = factor.price_relation;
  const sem = factor.semantics;
  const color = factorColor(index);
  const dir = latest?.direction ?? 0;
  const dirText = dir > 0 ? '▲ 多' : dir < 0 ? '▼ 空' : '— 中性';
  const dirColor = dir > 0 ? UP : dir < 0 ? DOWN : '#64748b';
  const forceVal = latest?.force ?? null;
  const weighted = force?.weighted_force ?? null;

  return (
    <section className="min-w-0 rounded-xl border border-slate-800 bg-slate-900/40 p-3">
      <header className="mb-2 flex flex-wrap items-start justify-between gap-2">
        <div className="flex min-w-0 items-center gap-1.5">
          <span className="inline-block h-2 w-2 shrink-0 rounded-full" style={{ backgroundColor: color }} />
          <div className="min-w-0">
            <h3 className="truncate text-[12px] font-medium text-slate-200">
              {sem?.display_name ?? factor.factor_name}
            </h3>
            <p className="text-[9.5px] text-slate-500">{factor.factor_name}</p>
          </div>
        </div>
        <span
          className={`shrink-0 rounded border px-1.5 py-0.5 text-[9px] ${
            force?.available
              ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
              : 'border-rose-500/40 bg-rose-500/10 text-rose-300'
          }`}
        >
          {force?.available ? 'available' : 'unavailable'}
        </span>
      </header>

      {/* L1 / 渠道 / 组 / 极值 chips */}
      <div className="mb-2 flex flex-wrap items-center gap-1 text-[9px]">
        <span className="rounded border border-slate-700 bg-slate-800/50 px-1.5 py-0.5 text-slate-300">
          {sem?.force_axis ?? '—'}
          {sem?.direction_polarity ? ` · ${sem.direction_polarity}` : ''}
        </span>
        <span className="rounded border border-slate-700 bg-slate-800/50 px-1.5 py-0.5 text-slate-400">
          渠道 {sem?.force_channel ?? '—'}
        </span>
        <span className="rounded border border-slate-700 bg-slate-800/50 px-1.5 py-0.5 text-slate-400">
          组 {sem?.competition_group ?? '—'}
        </span>
        <span className="rounded border border-slate-700 bg-slate-800/50 px-1.5 py-0.5 text-slate-400">
          极值 {sem?.extremum_reading ?? '—'}
        </span>
        <span className={`rounded border px-1.5 py-0.5 ${relationChipClass(relation)}`}>
          {relationLabelText(relation)}
        </span>
      </div>

      <CurrentObservationPanel factor={factor} />

      {!force || !force.available || !latest ? (
        <div className="rounded-lg border border-dashed border-slate-800 bg-slate-950/30 px-3 py-4 text-center text-[10px] text-slate-500">
          <div>
            力量不可用{factor.unavailable_reason ? `：${factor.unavailable_reason}` : '（样本不足/未开放）'}
          </div>
          {factor.current_assessment ? (
            <div className="mt-1 text-[9px] text-amber-400/75">
              历史力量与统计仍需 {factor.min_calendar_days ?? 250}d 样本；上方当下观测不改变该门槛。
            </div>
          ) : null}
        </div>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-1.5 text-[10px] sm:grid-cols-3">
            <div className="rounded border border-slate-800 bg-slate-950/40 px-1.5 py-1">
              <dt className="text-slate-500">方向 d</dt>
              <dd className="font-mono" style={{ color: dirColor }}>{dirText}</dd>
            </div>
            <div className="rounded border border-slate-800 bg-slate-950/40 px-1.5 py-1">
              <dt className="text-slate-500">强度 s</dt>
              <dd className="font-mono text-slate-200">
                {fmt(latest.strength)} <span className="text-slate-500">· pct {fmt(latest.percentile)}</span>
              </dd>
            </div>
            <div className="rounded border border-slate-800 bg-slate-950/40 px-1.5 py-1">
              <dt className="text-slate-500">轨迹 m</dt>
              <dd className="font-mono text-slate-200">{trajectoryBadge(latest.trajectory, latest.trajectory_multiplier)}</dd>
            </div>
            <div className="rounded border border-slate-800 bg-slate-950/40 px-1.5 py-1">
              <dt className="text-slate-500">V/A c</dt>
              <dd className="font-mono text-slate-200">{fmt(latest.va_modifier)}</dd>
            </div>
            <div className="rounded border border-slate-800 bg-slate-950/40 px-1.5 py-1">
              <dt className="text-slate-500">竞赛 w</dt>
              <dd className="font-mono text-slate-200">
                {fmt(force.competition?.weight)}
                {force.competition?.sensitivity != null ? (
                  <span className="text-slate-500"> · sens {fmt(force.competition.sensitivity)}</span>
                ) : null}
              </dd>
            </div>
            <div className="rounded border border-slate-800 bg-slate-950/40 px-1.5 py-1">
              <dt className="text-slate-500">质量</dt>
              <dd
                className={`font-mono ${
                  force.competition?.gate_passed ? 'text-emerald-300' : 'text-amber-300'
                }`}
              >
                {force.competition?.gate_passed
                  ? '通过'
                  : force.competition?.gate_reasons?.join('/') || '受限'}
              </dd>
            </div>
          </div>

          {/* force / weighted 双向条（带零线） */}
          <div className="mt-2 space-y-1.5">
            <div className="flex items-center gap-2">
              <span className="w-12 shrink-0 text-[9.5px] text-slate-500">force</span>
              <div className="flex-1"><ForceBar value={forceVal} color={dirColor} /></div>
              <span className="w-12 shrink-0 text-right font-mono text-[10px] text-slate-200">{fmt(forceVal, 3)}</span>
            </div>
            <div className="flex items-center gap-2">
              <span className="w-12 shrink-0 text-[9.5px] text-slate-500">加权</span>
              <div className="flex-1"><ForceBar value={weighted} color={color} /></div>
              <span className="w-12 shrink-0 text-right font-mono text-[10px] text-slate-200">{fmt(weighted, 3)}</span>
            </div>
          </div>

          {/* raw + 主锚 mini sparkline */}
          <div className="mt-2">
            <p className="mb-0.5 text-[9.5px] text-slate-500">
              raw + 主锚（{factor.anchor?.type ?? '—'} · {factor.anchor?.id ?? '—'}）
            </p>
            <MiniSparkline factor={factor} color={color} />
          </div>

          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[9px] text-slate-500">
            {relation?.label ? (
              <span className="font-mono">
                滞后 {relation.lag_days ?? '—'}d · corr {fmt(relation.corr)} · {relation.stability ?? '—'} · n {relation.sample_n}
              </span>
            ) : null}
            {factor.research ? (
              <span className="font-mono text-violet-300">
                未来 7d {fmt(factor.research.future_ret_7d)} · 30d {fmt(factor.research.future_ret_30d)}
              </span>
            ) : null}
          </div>
        </>
      )}
    </section>
  );
}

// ── 关系证据：单因子 lag 曲线 sparkline（corr vs lag -20..+20）
function LagCurveMini({ rel, color }: { rel: EightDimPriceRelation; color: string }) {
  const curve = rel.lag_curve ?? [];
  if (curve.length === 0) {
    return <span className="text-[9px] text-slate-600">无 lag 曲线</span>;
  }
  const data = curve.map((c) => ({ lag: c.lag, corr: c.corr }));
  const best = rel.lag_days;
  return (
    <div className="h-12 w-full">
      <ResponsiveContainer width="100%" height="100%">
        <ComposedChart data={data} margin={{ top: 2, right: 4, bottom: 0, left: 0 }}>
          <ReferenceLine y={0} stroke="#475569" strokeDasharray="3 3" />
          {typeof best === 'number' ? (
            <ReferenceLine x={best} stroke={color} strokeDasharray="2 2" />
          ) : null}
          <Line
            type="monotone"
            dataKey="corr"
            name="corr"
            stroke={color}
            strokeWidth={1.2}
            dot={false}
            isAnimationActive={false}
          />
          <Tooltip
            contentStyle={TOOLTIP_STYLE}
            labelFormatter={(lag) => `lag ${lag}`}
            formatter={(v) => [fmt(Number(v), 3), 'corr']}
          />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}

// ── 关系证据面板：默认折叠（非研究模式）；展开含 lag 曲线 + 领先/共振/滞后表
export function PriceRelationDrawer({
  factors,
  research = false,
}: {
  factors: EightDimFactor[];
  research?: boolean;
}) {
  const [open, setOpen] = useState(research);
  const list = factors.filter((f) => f.price_relation || f.research);
  if (list.length === 0) return null;
  const relCount = list.filter((f) => f.price_relation?.label).length;
  const accumCount = list.filter(
    (f) =>
      f.price_relation &&
      !f.price_relation.label &&
      (f.price_relation.lag_curve?.length ?? 0) > 0,
  ).length;

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/40 p-3">
      <header className="flex items-center justify-between gap-2">
        <div>
          <h3 className="text-[12px] font-medium text-slate-200">价格关系证据</h3>
          <p className="text-[9.5px] text-slate-500">
            领先/共振/滞后由后端因果互相关给出；前端只读标签与 lag 曲线，不重算
            {` · ${list.length} 因子（${relCount} 已出标签，${accumCount} 积累中）`}
            {research ? ' · 研究模式：展开含未来收益' : ' · 默认折叠（研究模式自动展开）'}
          </p>
        </div>
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          className="rounded border border-slate-700 bg-slate-800/60 px-1.5 py-0.5 text-[9px] text-slate-300"
        >
          {open ? '收起' : `展开 ${list.length}`}
        </button>
      </header>
      {open && (
        <div className="mt-2 space-y-2">
          {/* lag 曲线网格 */}
          <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {list
              .filter((f) => f.price_relation)
              .map((f, i) => (
                <div
                  key={f.factor_name}
                  className="rounded border border-slate-800 bg-slate-950/30 p-2"
                >
                  <div className="mb-1 flex items-center justify-between">
                    <span className="text-[10px] text-slate-300">
                      {f.semantics?.display_name ?? f.factor_name}
                    </span>
                    <span className={`rounded border px-1 py-0.5 text-[9px] ${relationChipClass(f.price_relation)}`}>
                      {relationLabelText(f.price_relation)}
                    </span>
                  </div>
                  <LagCurveMini rel={f.price_relation as EightDimPriceRelation} color={factorColor(i)} />
                </div>
              ))}
          </div>
          <div className="overflow-x-auto">
            <table className="w-full border-collapse">
              <thead>
                <tr className="border-b border-slate-800 text-[9px] text-slate-500">
                  <th className="px-2 py-1 text-left font-normal">因子</th>
                  <th className="px-2 py-1 text-left font-normal">关系</th>
                  <th className="px-2 py-1 text-right font-normal">滞后(天)</th>
                  <th className="px-2 py-1 text-right font-normal">corr</th>
                  <th className="px-2 py-1 text-right font-normal">稳定</th>
                  <th className="px-2 py-1 text-right font-normal">样本</th>
                  <th className="px-2 py-1 text-right font-normal">未来 7d / 30d</th>
                </tr>
              </thead>
              <tbody>
                {list.map((f) => {
                  const rel = f.price_relation;
                  return (
                    <tr key={f.factor_name} className="border-b border-slate-800/50 last:border-0">
                      <td className="px-2 py-1 text-[10px] text-slate-300">
                        {f.semantics?.display_name ?? f.factor_name}
                      </td>
                      <td className="px-2 py-1">
                        <span className={`rounded border px-1 py-0.5 text-[9px] ${relationChipClass(rel)}`}>
                          {relationLabelText(rel)}
                        </span>
                      </td>
                      <td className="px-2 py-1 text-right font-mono text-[10px] text-slate-300">
                        {rel?.lag_days ?? '—'}
                      </td>
                      <td className="px-2 py-1 text-right font-mono text-[10px] text-slate-300">
                        {fmt(rel?.corr)}
                      </td>
                      <td className="px-2 py-1 text-right font-mono text-[10px] text-slate-300">
                        {rel?.stability ?? '—'}
                      </td>
                      <td className="px-2 py-1 text-right font-mono text-[10px] text-slate-300">
                        {rel?.sample_n ?? '—'}
                      </td>
                      <td className="px-2 py-1 text-right font-mono text-[10px] text-slate-400">
                        {f.research
                          ? `${fmt(f.research.future_ret_7d)} / ${fmt(f.research.future_ret_30d)}`
                          : '仅研究模式'}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  );
}

// ── 维度内关系 / 各维×价格 双子 tab（2026-12-11 用户裁决）
// 维度内证据回答「谁跟谁同向/谁先动」，不再拿维度内因子去对价格；
// 各维×价格用「可定向因子方向信号 z 等权均值」作为归一化维度力量。
type RelBadge = {
  label: EightDimPriceRelation['label'];
  note?: string;
  sample_n: number;
  required_samples?: number;
  lag_curve?: Array<{ lag: number; corr: number }>;
};

function relBadgeText(rel: RelBadge): string {
  switch (rel.label) {
    case 'leading':
      return '领先';
    case 'coincident':
      return '共振';
    case 'lagging':
      return '滞后';
    case 'unstable':
      return '不稳定';
    default:
      if (rel.note === 'insufficient_samples' && (rel.lag_curve?.length ?? 0) > 0) {
        return `积累中 ${rel.sample_n}/${rel.required_samples ?? 120}`;
      }
      return '无稳定关系';
  }
}

function relBadgeCls(rel: RelBadge): string {
  if (rel.label) {
    if (rel.label === 'leading') return 'border-indigo-500/40 bg-indigo-500/10 text-indigo-200';
    if (rel.label === 'coincident') return 'border-emerald-500/40 bg-emerald-500/10 text-emerald-200';
    if (rel.label === 'lagging') return 'border-amber-500/40 bg-amber-500/10 text-amber-200';
    return 'border-slate-700 bg-slate-800/40 text-slate-300';
  }
  return rel.note === 'insufficient_samples'
    ? 'border-amber-500/30 bg-amber-500/10 text-amber-300'
    : 'border-slate-700 bg-slate-800/40 text-slate-400';
}

const relationCurveAdapter = (
  curve: Array<{ lag: number; corr: number }> | undefined,
  lag: number | null,
): EightDimPriceRelation => ({
  label: null,
  lag_days: lag,
  corr: null,
  stability: null,
  sample_n: 0,
  as_of: null,
  lag_curve: curve ?? [],
});

export function DimensionRelationPanel({
  dimension,
  intra,
  all,
}: {
  dimension: string;
  intra: EightDimIntraRelation[];
  all: Record<string, EightDimDimensionPriceRelation>;
}) {
  const [tab, setTab] = useState<'intra' | 'dimension'>('intra');
  const [picked, setPicked] = useState<string>(dimension);
  const intraList = intra ?? [];
  const dimList = Object.values(all ?? {}).sort((a, b) => a.dimension.localeCompare(b.dimension));
  if (intraList.length === 0 && dimList.length === 0) return null;
  const current = dimList.find((d) => d.dimension === picked) ?? dimList[0];
  const labelCount = intraList.filter((r) => r.label).length;
  const endogenous = dimList.reduce((sum, r) => sum + (r.n_endogenous ?? 0), 0);

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/40 p-3">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => setTab('intra')}
            className={`rounded border px-2 py-0.5 text-[10px] ${
              tab === 'intra'
                ? 'border-indigo-500/55 bg-indigo-500/10 text-indigo-200'
                : 'border-slate-800 bg-slate-900/40 text-slate-500 hover:border-slate-700'
            }`}
          >
            维度内关系（{intraList.length}）
          </button>
          <button
            type="button"
            onClick={() => setTab('dimension')}
            className={`rounded border px-2 py-0.5 text-[10px] ${
              tab === 'dimension'
                ? 'border-indigo-500/55 bg-indigo-500/10 text-indigo-200'
                : 'border-slate-800 bg-slate-900/40 text-slate-500 hover:border-slate-700'
            }`}
          >
            各维 × 价格（{dimList.length}）
          </button>
        </div>
        <span className="text-[9px] text-slate-500">
          {tab === 'intra'
            ? `${dimension} 内因子两两互相关 · ${labelCount} 条已出标签 · 统计标签需 120 对`
            : `维度力量 = 可定向因子方向信号 z 等权均值 · conditional 按区间规则执行${
                endogenous > 0 ? ` · 含 ${endogenous} 个价格联读因子` : ''
              }`}
        </span>
      </header>

      {tab === 'intra' ? (
        <div className="mt-2 overflow-x-auto">
          <table className="w-full border-collapse">
            <thead>
              <tr className="border-b border-slate-800 text-[9px] text-slate-500">
                <th className="px-2 py-1 text-left">因子 A</th>
                <th className="px-2 py-1 text-left">因子 B</th>
                <th className="px-2 py-1 text-left">关系</th>
                <th className="px-2 py-1 text-right">lag</th>
                <th className="px-2 py-1 text-right">corr</th>
                <th className="px-2 py-1 text-right">n</th>
                <th className="px-2 py-1 text-left">证据</th>
              </tr>
            </thead>
            <tbody>
              {intraList.map((r) => (
                <tr key={`${r.a}-${r.b}`} className="border-b border-slate-800/50 last:border-0">
                  <td className="px-2 py-1 text-[10px] text-slate-300">{r.a_label || r.a}</td>
                  <td className="px-2 py-1 text-[10px] text-slate-300">{r.b_label || r.b}</td>
                  <td className="px-2 py-1">
                    <span className={`rounded border px-1 py-0.5 text-[9px] ${relBadgeCls(r)}`}>
                      {relBadgeText(r)}
                    </span>
                  </td>
                  <td className="px-2 py-1 text-right font-mono text-[10px] text-slate-300">
                    {r.lag_days ?? '—'}
                  </td>
                  <td className="px-2 py-1 text-right font-mono text-[10px] text-slate-300">
                    {fmt(r.corr, 3)}
                  </td>
                  <td className="px-2 py-1 text-right font-mono text-[10px] text-slate-400">
                    {r.sample_n}
                  </td>
                  <td className="w-40 px-2 py-1">
                    {r.lag_curve?.length ? (
                      <LagCurveMini
                        rel={relationCurveAdapter(r.lag_curve, r.lag_days)}
                        color={r.corr != null && r.corr < 0 ? DOWN : UP}
                      />
                    ) : (
                      <span className="text-[9px] text-slate-600">仅 top3 展示</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="mt-2 space-y-2">
          {current?.series?.length ? (
            <div className="rounded-lg border border-slate-800/60 bg-slate-900/30 p-2">
              <p className="mb-1 text-[10px] text-slate-500">
                {current.dimension} 归一化力量（左轴 z） vs 龙头收盘价（右轴） · 点击表格行切换维度
              </p>
              <ResponsiveContainer width="100%" height={150}>
                <ComposedChart
                  data={current.series}
                  margin={{ top: 4, right: 4, bottom: 0, left: 0 }}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis
                    dataKey="t"
                    type="number"
                    scale="time"
                    domain={['dataMin', 'dataMax']}
                    tickFormatter={(t) => fmtDate(Number(t)).slice(5)}
                    tick={{ fontSize: 9, fill: '#64748b' }}
                    minTickGap={48}
                  />
                  <YAxis
                    yAxisId="s"
                    domain={['auto', 'auto']}
                    tick={{ fontSize: 9, fill: '#818cf8' }}
                    width={34}
                    tickFormatter={(v) => Number(v).toFixed(1)}
                  />
                  <YAxis
                    yAxisId="p"
                    orientation="right"
                    domain={['auto', 'auto']}
                    tick={{ fontSize: 9, fill: '#f59e0b' }}
                    width={46}
                    tickFormatter={(v) => Number(v).toFixed(0)}
                  />
                  <Tooltip
                    contentStyle={TOOLTIP_STYLE}
                    labelFormatter={(t) => fmtDate(Number(t))}
                  />
                  <ReferenceLine yAxisId="s" y={0} stroke="#475569" strokeDasharray="3 3" />
                  <Line
                    yAxisId="s"
                    type="monotone"
                    dataKey="strength"
                    name="维度力量"
                    stroke="#818cf8"
                    strokeWidth={1.4}
                    dot={false}
                    connectNulls
                    isAnimationActive={false}
                  />
                  <Line
                    yAxisId="p"
                    type="monotone"
                    dataKey="close"
                    name="收盘价"
                    stroke="#f59e0b"
                    strokeWidth={1}
                    strokeDasharray="4 3"
                    dot={false}
                    connectNulls
                    isAnimationActive={false}
                  />
                </ComposedChart>
              </ResponsiveContainer>
            </div>
          ) : null}
          <div className="overflow-x-auto">
          <table className="w-full border-collapse">
            <thead>
              <tr className="border-b border-slate-800 text-[9px] text-slate-500">
                <th className="px-2 py-1 text-left">维度</th>
                <th className="px-2 py-1 text-right">可定向/因子</th>
                <th className="px-2 py-1 text-left">与价格关系</th>
                <th className="px-2 py-1 text-right">lag</th>
                <th className="px-2 py-1 text-right">corr</th>
                <th className="px-2 py-1 text-right">n</th>
                <th className="px-2 py-1 text-left">证据</th>
              </tr>
            </thead>
            <tbody>
              {dimList.map((r) => (
                <tr
                  key={r.dimension}
                  onClick={() => setPicked(r.dimension)}
                  className={`cursor-pointer border-b border-slate-800/50 last:border-0 ${
                    r.dimension === current?.dimension ? 'bg-indigo-500/5' : ''
                  }`}
                >
                  <td className="px-2 py-1 font-mono text-[10px] text-slate-300">{r.dimension}</td>
                  <td className="px-2 py-1 text-right font-mono text-[10px] text-slate-400">
                    {r.n_directional}/{r.n_factors}
                  </td>
                  <td className="px-2 py-1">
                    <span className={`rounded border px-1 py-0.5 text-[9px] ${relBadgeCls(r)}`}>
                      {relBadgeText(r)}
                    </span>
                  </td>
                  <td className="px-2 py-1 text-right font-mono text-[10px] text-slate-300">
                    {r.lag_days ?? '—'}
                  </td>
                  <td className="px-2 py-1 text-right font-mono text-[10px] text-slate-300">
                    {fmt(r.corr, 3)}
                  </td>
                  <td className="px-2 py-1 text-right font-mono text-[10px] text-slate-400">
                    {r.sample_n}
                  </td>
                  <td className="w-40 px-2 py-1">
                    {r.lag_curve?.length ? (
                      <LagCurveMini
                        rel={relationCurveAdapter(r.lag_curve, r.lag_days)}
                        color="var(--chart-indigo, #6366f1)"
                      />
                    ) : (
                      <span className="text-[9px] text-slate-600">无曲线</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        </div>
      )}
    </section>
  );
}
