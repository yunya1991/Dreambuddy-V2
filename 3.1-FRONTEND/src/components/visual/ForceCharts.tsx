'use client';

// 八维 C3 力量视图图表（G1）：独立力量总览 + 价格锚定详情。
// 硬约束：前端零统计重算——force / d / s / w / c / 关系标签全部来自后端 payload；
// 缺口显示为断线/灰带，不补 0；实时态不展示未来收益（research=null）。

import { useMemo, useState } from 'react';
import {
  CartesianGrid,
  ComposedChart,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
  usePlotArea,
  useXAxisScale,
  useYAxisScale,
} from 'recharts';
import type { EightDimFactor, EightDimPriceContext, EightDimPriceRelation } from './types';

const DAY = 86400;
const UP = '#10b981';
const DOWN = '#f43f5e';
const CB_UP = '#3b82f6';
const CB_DOWN = '#f59e0b';
const MA20_COLOR = '#fbbf24';
const MA60_COLOR = '#a78bfa';
const FACTOR_COLORS = ['#60a5fa', '#34d399', '#fbbf24', '#f472b6', '#a78bfa', '#22d3ee'];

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
      return '无稳定关系';
  }
}

function relationChipClass(rel: EightDimPriceRelation | null | undefined): string {
  if (!rel || rel.label === null) return 'border-slate-700 bg-slate-800/40 text-slate-400';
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
                <span className={on ? 'text-slate-300' : 'text-slate-600'}>{f.factor_name}</span>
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
                name={f.factor_name}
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

// ── 蜡烛层：Recharts v3 hooks 读取尺度，自行绘制 wick/body 与力量条带
interface CandleRow {
  t: number;
  open: number | null;
  high: number | null;
  low: number | null;
  close: number | null;
  ma20: number | null;
  ma60: number | null;
  force: number | null;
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
                <line
                  x1={x}
                  x2={x}
                  y1={yh as number}
                  y2={yl as number}
                  stroke={color}
                  strokeWidth={1}
                />
                <rect
                  x={x - width / 2}
                  y={top}
                  width={width}
                  height={bodyH}
                  fill={color}
                  opacity={0.9}
                />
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

function PriceTooltip({
  active,
  payload,
  factors,
}: {
  active?: boolean;
  payload?: { payload?: Record<string, unknown> }[];
  factors: EightDimFactor[];
}) {
  if (!active || !payload || payload.length === 0) return null;
  const row = payload[0].payload as CandleRow & Record<string, number | null>;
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
      <div className="mt-1 space-y-0.5 border-t border-slate-800 pt-1">
        {factors.map((f) => {
          const val = row[`force_${f.factor_name}`];
          if (typeof val !== 'number') return null;
          return (
            <p key={f.factor_name} className="font-mono text-[10px] text-slate-300">
              {f.factor_name} force {fmt(val, 3)}
            </p>
          );
        })}
      </div>
    </div>
  );
}

// ── 价格锚定主图：真实 OHLC + MA20/60 + 力量条带 + 可选右轴力量线
export function PriceForceChart({
  priceContext,
  factors,
}: {
  priceContext: EightDimPriceContext | null;
  factors: EightDimFactor[];
}) {
  const [showForceLine, setShowForceLine] = useState(true);
  const [showRibbon, setShowRibbon] = useState(true);
  const [logScale, setLogScale] = useState(false);
  const [colorBlind, setColorBlind] = useState(false);
  const [replayEnd, setReplayEnd] = useState<number | null>(null);

  const up = colorBlind ? CB_UP : UP;
  const down = colorBlind ? CB_DOWN : DOWN;

  const forceFactors = factors.filter((f) => (f.force?.series?.length ?? 0) > 0);
  const priceSeries = priceContext?.series ?? [];

  const data = useMemo<CandleRow[]>(() => {
    const merged = priceSeries.map((p) => ({
      t: p.t,
      open: p.open,
      high: p.high,
      low: p.low,
      close: p.close,
      ma20: p.ma20,
      ma60: p.ma60,
      force: null as number | null,
      forceByName: {} as Record<string, number>,
    }));
    const byDay = new Map<number, (typeof merged)[number]>();
    for (const row of merged) byDay.set(dayOf(row.t), row);
    for (const f of forceFactors) {
      for (const p of f.force?.series ?? []) {
        const row = byDay.get(dayOf(p.t));
        if (!row) continue;
        row.forceByName[f.factor_name] = p.force ?? 0;
        if (row.force === null && typeof p.force === 'number') row.force = p.force;
      }
    }
    return merged.map((row) => {
      const out: CandleRow & Record<string, number | null> = {
        t: row.t,
        open: row.open,
        high: row.high,
        low: row.low,
        close: row.close,
        ma20: row.ma20,
        ma60: row.ma60,
        force: row.force,
      };
      for (const f of forceFactors) {
        out[`force_${f.factor_name}`] = row.forceByName[f.factor_name] ?? null;
      }
      return out;
    });
  }, [priceSeries, forceFactors]);

  const endIdx = replayEnd ?? data.length;
  const shown = data.slice(0, Math.max(1, endIdx));
  const latest = priceContext?.latest ?? null;

  if (priceSeries.length === 0) {
    return (
      <section className="rounded-xl border border-slate-800 bg-slate-900/40 p-3">
        <div className="rounded-lg border border-dashed border-slate-800 bg-slate-950/30 px-3 py-6 text-center text-[11px] text-slate-500">
          价格上下文不可用（后端未产出 price_context）— 力量图不阻塞，不补造价格
        </div>
      </section>
    );
  }

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/40 p-3">
      <header className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-[12px] font-medium text-slate-200">
            {priceContext?.leader ?? 'BTC'} 价格锚定
          </h3>
          <p className="text-[9.5px] text-slate-500">
            {latest
              ? `价格截至 ${fmtDate(latest.t)} · ${latest.trend ?? '—'} · ret20d ${fmt(latest.ret_20d)} · atr ${fmt(latest.atr_pct)}`
              : '—'}
            {priceContext?.has_ohlc === false ? ' · 无 OHLC，降级收盘线' : ''}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-[9.5px] text-slate-400">
          <label className="flex cursor-pointer items-center gap-1">
            <input
              type="checkbox"
              checked={showRibbon}
              onChange={(e) => setShowRibbon(e.target.checked)}
              className="h-3 w-3 accent-indigo-500"
            />
            力量条带
          </label>
          <label className="flex cursor-pointer items-center gap-1">
            <input
              type="checkbox"
              checked={showForceLine}
              onChange={(e) => setShowForceLine(e.target.checked)}
              className="h-3 w-3 accent-indigo-500"
            />
            力量线
          </label>
          <label className="flex cursor-pointer items-center gap-1">
            <input
              type="checkbox"
              checked={logScale}
              onChange={(e) => setLogScale(e.target.checked)}
              className="h-3 w-3 accent-indigo-500"
            />
            对数轴
          </label>
          <label className="flex cursor-pointer items-center gap-1">
            <input
              type="checkbox"
              checked={colorBlind}
              onChange={(e) => setColorBlind(e.target.checked)}
              className="h-3 w-3 accent-indigo-500"
            />
            色盲
          </label>
        </div>
      </header>

      <ResponsiveContainer width="100%" height={320}>
        <ComposedChart data={shown} syncId="eight-dim-force" margin={{ top: 6, right: 8, bottom: 0, left: 0 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
          <XAxis
            xAxisId="price-x"
            dataKey="t"
            type="number"
            scale="time"
            domain={['dataMin', 'dataMax']}
            tickFormatter={(t) => fmtDate(Number(t)).slice(5)}
            tick={{ fontSize: 9, fill: '#64748b' }}
            minTickGap={48}
          />
          <YAxis
            yAxisId="price"
            domain={['auto', 'auto']}
            scale={logScale ? 'log' : 'linear'}
            tick={{ fontSize: 9, fill: '#64748b' }}
            width={56}
            tickFormatter={(v) => Number(v).toFixed(0)}
          />
          <YAxis
            yAxisId="force"
            orientation="right"
            domain={[-1, 1]}
            hide={!showForceLine}
            tick={{ fontSize: 9, fill: '#64748b' }}
            width={34}
            tickFormatter={(v) => Number(v).toFixed(1)}
          />
          <Tooltip content={<PriceTooltip factors={forceFactors} />} />
          <ReferenceLine yAxisId="force" y={0} stroke="#475569" strokeDasharray="4 3" />
          <CandleLayer
            rows={shown as unknown as CandleRow[]}
            xAxisId="price-x"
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
          {showForceLine &&
            forceFactors.map((f, i) => (
              <Line
                key={f.factor_name}
                yAxisId="force"
                type="monotone"
                dataKey={`force_${f.factor_name}`}
                name={f.factor_name}
                stroke={factorColor(i)}
                strokeWidth={1.1}
                dot={false}
                connectNulls={false}
                isAnimationActive={false}
              />
            ))}
        </ComposedChart>
      </ResponsiveContainer>

      <div className="mt-2 flex flex-wrap items-center gap-2 text-[9.5px] text-slate-500">
        <span>回放</span>
        <input
          type="range"
          min={1}
          max={data.length}
          value={shown.length}
          onChange={(e) => setReplayEnd(Number(e.target.value))}
          className="h-1 min-w-[120px] flex-1 accent-indigo-500"
        />
        <span className="font-mono text-slate-400">{fmtDate(shown[shown.length - 1]?.t)}</span>
        {replayEnd !== null && replayEnd < data.length ? (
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
        K 线下条带编码 force 方向/强度；右轴力量线区间 [-1,1]，与左轴价格刻度不对齐；
        色盲模式改为蓝-橙。
      </p>
    </section>
  );
}

// ── 因子力量卡：语义 / d / s / 轨迹 / w / c / force / 质量
export function FactorForceCard({ factor, index }: { factor: EightDimFactor; index: number }) {
  const force = factor.force;
  const latest = force?.latest;
  const relation = factor.price_relation;
  const dir = latest?.direction ?? 0;
  const dirText = dir > 0 ? '▲ 多' : dir < 0 ? '▼ 空' : '— 中性';

  return (
    <section className="min-w-0 rounded-xl border border-slate-800 bg-slate-900/40 p-3">
      <header className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-1.5">
          <span
            className="inline-block h-2 w-2 rounded-full"
            style={{ backgroundColor: factorColor(index) }}
          />
          <div className="min-w-0">
            <h3 className="truncate text-[12px] font-medium text-slate-200">
              {factor.semantics?.display_name ?? factor.factor_name}
            </h3>
            <p className="text-[9.5px] text-slate-500">
              {factor.factor_name} · {factor.semantics?.force_axis ?? '—'} ·{' '}
              {factor.semantics?.direction_polarity ?? '—'}
            </p>
          </div>
        </div>
        <span
          className={`shrink-0 rounded border px-1.5 py-0.5 text-[9px] ${relationChipClass(relation)}`}
        >
          {relationLabelText(relation)}
        </span>
      </header>

      {!force || !force.available || !latest ? (
        <div className="rounded-lg border border-dashed border-slate-800 bg-slate-950/30 px-3 py-4 text-center text-[10px] text-slate-500">
          力量不可用{factor.unavailable_reason ? `：${factor.unavailable_reason}` : '（样本不足/未开放）'}
        </div>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-1.5 text-[10px] sm:grid-cols-4">
            {[
              ['方向 d', dirText],
              ['强度 s', fmt(latest.strength)],
              ['分位', fmt(latest.percentile)],
              ['轨迹 m', `${latest.trajectory} · ${fmt(latest.trajectory_multiplier, 1)}`],
              ['权重 w', fmt(force.competition?.weight)],
              ['V/A c', fmt(latest.va_modifier)],
              ['force', fmt(latest.force, 3)],
              ['加权', fmt(force.weighted_force, 3)],
            ].map(([k, v]) => (
              <div key={k} className="rounded border border-slate-800 bg-slate-950/40 px-1.5 py-1">
                <dt className="text-slate-500">{k}</dt>
                <dd className="truncate font-mono text-slate-200">{v}</dd>
              </div>
            ))}
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-1 text-[9px] text-slate-500">
            <span className="text-slate-600">质量：</span>
            <span
              className={`rounded border px-1 py-0.5 ${
                force.competition?.gate_passed
                  ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300'
                  : 'border-amber-500/30 bg-amber-500/10 text-amber-300'
              }`}
            >
              {force.competition?.gate_passed ? '通过' : (force.competition?.gate_reasons?.join('/') || '受限')}
            </span>
            {force.competition ? (
              <span className="font-mono text-slate-500">
                {force.competition.group} · {force.competition.stage}
              </span>
            ) : null}
            {relation?.label ? (
              <span className="font-mono text-slate-500">
                滞后 {relation.lag_days ?? '—'}d · corr {fmt(relation.corr)} · {relation.stability ?? '—'}
              </span>
            ) : null}
          </div>
        </>
      )}
    </section>
  );
}

// ── 关系证据面板：领先/共振/滞后 + 未来收益（仅研究模式）
export function PriceRelationDrawer({ factors }: { factors: EightDimFactor[] }) {
  const [open, setOpen] = useState(true);
  const list = factors.filter((f) => f.price_relation || f.research);
  if (list.length === 0) return null;

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/40 p-3">
      <header className="flex items-center justify-between gap-2">
        <div>
          <h3 className="text-[12px] font-medium text-slate-200">价格关系证据</h3>
          <p className="text-[9.5px] text-slate-500">
            领先/共振/滞后由后端因果互相关给出；前端只读标签，不重算
          </p>
        </div>
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          className="rounded border border-slate-700 bg-slate-800/60 px-1.5 py-0.5 text-[9px] text-slate-300"
        >
          {open ? '收起' : '展开'}
        </button>
      </header>
      {open && (
        <div className="mt-2 overflow-x-auto">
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
                    <td className="px-2 py-1 text-[10px] text-slate-300">{f.factor_name}</td>
                    <td className="px-2 py-1">
                      <span
                        className={`rounded border px-1 py-0.5 text-[9px] ${relationChipClass(rel)}`}
                      >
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
      )}
    </section>
  );
}
