'use client';

// 八维状态面板（首期）：消费 visual_overview payload.eight_dim（23 域 feature_layer 投影）。
// 硬约束：前端零统计重算——raw / anchor / dev / pct 全部来自后端因果物化；
// 缺失/不可用维度灰显，不补 0、不插值、不跨类代填；
// 状态切换层（HMM/CUSUM）首期占位，不伪造状态带。
// 数据为 crypto 市场级代理（asset_scope=crypto_market_level），不假装 per-symbol 差异。

import { useCallback, useEffect, useMemo, useState } from 'react';
import type { CSSProperties } from 'react';
import {
  Bar,
  Brush,
  CartesianGrid,
  Cell,
  ComposedChart,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { V3Badge, V3Empty } from '@/components';
import {
  FactorForceCard,
  ForceOverviewChart,
  PriceForceChart,
  DimensionRelationPanel,
} from './ForceCharts';
import { EightDimHealthPanel } from './EightDimHealthPanel';
import type {
  EightDimDimension,
  EightDimFactor,
  EightDimMatrix,
  EightDimPayload,
  EightDimPriceContext,
  EightDimSeriesMeta,
  EightDimSeriesPoint,
  VisualOverview,
} from './types';

// 力量视图门控：前端白名单（回滚清空即恢复旧视图），并与后端 force_scope 取交集，
// 保证“后端没算的维度绝不渲染”。
const FORCE_DIMENSIONS = new Set(['C3', 'C1', 'C2', 'C4', 'C6', 'C7', 'C8', 'news']);

function fmtTs(t: number): string {
  if (!Number.isFinite(t)) return '';
  const d = new Date(t * 1000);
  if (Number.isNaN(d.getTime())) return '';
  const mm = String(d.getMonth() + 1).padStart(2, '0');
  const dd = String(d.getDate()).padStart(2, '0');
  return `${mm}-${dd}`;
}

function fmtDate(t: number): string {
  if (!Number.isFinite(t)) return '—';
  const d = new Date(t * 1000);
  return Number.isNaN(d.getTime()) ? '—' : d.toISOString().slice(0, 10);
}

function fmt(v: number | null | undefined, digits = 3): string {
  return typeof v === 'number' && Number.isFinite(v) ? v.toFixed(digits) : '—';
}

const TOOLTIP_STYLE = {
  background: '#0f172a',
  border: '1px solid #1e293b',
  borderRadius: 8,
  fontSize: 11,
};

async function parseOverview(response: Response): Promise<VisualOverview> {
  const payload = (await response.json()) as VisualOverview;
  if (!response.ok || !payload.ok) {
    const detail = payload.error || 'overview_failed';
    throw new Error(response.ok ? detail : `HTTP ${response.status}: ${detail}`);
  }
  return payload;
}

// 偏离热力：中性蓝（不暗示多空方向），颜色深浅只编码 |z| 幅度——
// 设计稿 A17 明确要求：funding_rate 高分位不应被暖色调误读为偏多。用内联 style 避免 Tailwind JIT 动态类名失效。
function devCellStyle(dev: number | null): CSSProperties {
  if (dev === null || !Number.isFinite(dev)) return { backgroundColor: 'rgba(30,41,59,0.5)' };
  const mag = Math.min(1, Math.abs(dev) / 3);
  const alpha = 0.1 + mag * 0.5;
  return { backgroundColor: `rgba(59,130,246,${alpha})` };
}

const STATUS_STYLE: Record<string, string> = {
  available: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300',
  ok: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300',
  unavailable: 'border-slate-800 bg-slate-900/60 text-slate-500',
};

function statusChip(status: string): string {
  return STATUS_STYLE[status] ?? 'border-slate-700 bg-slate-800/40 text-slate-400';
}

function FactorChart({
  factor,
  priceContext,
}: {
  factor: EightDimFactor;
  priceContext?: EightDimPriceContext | null;
}) {
  const series = factor.series ?? [];
  if (series.length === 0) {
    return (
      <div className="rounded-lg border border-dashed border-slate-800 bg-slate-900/30 px-3 py-5 text-center text-[11px] text-slate-500">
        {factor.unavailable_reason
          ? `无序列：${factor.unavailable_reason}`
          : '无序列（后端未产出，不补造）'}
      </div>
    );
  }
  const priceByDay = new Map<number, number>();
  for (const p of priceContext?.series ?? []) {
    if (typeof p.t === 'number' && typeof p.close === 'number') {
      priceByDay.set(Math.floor(p.t / 86400), p.close);
    }
  }
  const hasPrice = priceByDay.size > 0;
  const data = series.map((p: EightDimSeriesPoint) => ({
    x: fmtTs(p.t),
    raw: p.raw,
    anchor: p.anchor,
    dev: p.dev,
    pct: p.pct,
    dir: p.dir ?? null,
    signal: p.signal ?? null,
    price: priceByDay.get(Math.floor(p.t / 86400)) ?? null,
  }));
  const directed = data.filter((d) => d.dir != null);
  const latestDir = directed.length > 0 ? directed[directed.length - 1].dir : null;
  const dirStyle =
    latestDir === 1
      ? { label: '多头', cls: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300' }
      : latestDir === -1
        ? { label: '空头', cls: 'border-rose-500/40 bg-rose-500/10 text-rose-300' }
        : latestDir === 0
          ? { label: '中性', cls: 'border-slate-700 bg-slate-800/40 text-slate-400' }
          : { label: '不可定向', cls: 'border-slate-800 bg-slate-900/40 text-slate-600' };
  const ruleLabel =
    factor.semantics?.conditional_rule === 'extreme_reversal'
      ? '极值反转'
      : factor.semantics?.conditional_rule === 'oi_price_quadrant'
        ? '价格四象限'
        : '';
  return (
    <div className="space-y-2">
      <div className="rounded-lg border border-slate-800/60 bg-slate-900/30 p-2">
        <p className="mb-1 text-[10px] text-slate-500">
          raw + 主锚（{factor.anchor?.type ?? '—'} · {factor.anchor?.id ?? '—'}）
          {hasPrice ? ' · 橙色虚线=价格（右轴）' : ''}
        </p>
        <div className="mb-1 flex items-center gap-1 text-[9px] text-slate-500">
          <span>金融语义方向</span>
          <span className={`rounded border px-1.5 py-0.5 ${dirStyle.cls}`}>{dirStyle.label}</span>
          {ruleLabel ? <span className="text-slate-600">· {ruleLabel}</span> : null}
        </div>
        <ResponsiveContainer width="100%" height={190}>
          <ComposedChart data={data} margin={{ top: 6, right: 10, bottom: 0, left: 0 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
            <XAxis dataKey="x" tick={{ fontSize: 9, fill: '#64748b' }} minTickGap={40} />
            <YAxis
              yAxisId="raw"
              tick={{ fontSize: 9, fill: '#64748b' }}
              width={56}
              domain={['auto', 'auto']}
            />
            {hasPrice ? (
              <YAxis
                yAxisId="price"
                orientation="right"
                tick={{ fontSize: 9, fill: '#f59e0b' }}
                width={48}
                domain={['auto', 'auto']}
                tickFormatter={(v) => Number(v).toFixed(0)}
              />
            ) : null}
            <Tooltip contentStyle={TOOLTIP_STYLE} labelStyle={{ color: '#94a3b8' }} />
            <Line
              yAxisId="raw"
              type="monotone"
              dataKey="raw"
              name="raw"
              stroke="#60a5fa"
              strokeWidth={1.4}
              dot={false}
              connectNulls={false}
              isAnimationActive={false}
            />
            <Line
              yAxisId="raw"
              type="monotone"
              dataKey="anchor"
              name="anchor"
              stroke="#a78bfa"
              strokeWidth={1.1}
              dot={false}
              connectNulls={false}
              isAnimationActive={false}
            />
            {hasPrice ? (
              <Line
                yAxisId="price"
                type="monotone"
                dataKey="price"
                name={`${priceContext?.leader ?? 'BTC'} 收盘价`}
                stroke="#f59e0b"
                strokeWidth={1}
                strokeDasharray="4 3"
                dot={false}
                connectNulls
                isAnimationActive={false}
              />
            ) : null}
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      <div className="rounded-lg border border-slate-800/60 bg-slate-900/30 p-2">
        <p className="mb-1 text-[10px] text-slate-500">偏离（robust z）</p>
        <ResponsiveContainer width="100%" height={110}>
          <ComposedChart data={data} margin={{ top: 6, right: 10, bottom: 0, left: 0 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
            <XAxis dataKey="x" tick={{ fontSize: 9, fill: '#64748b' }} minTickGap={40} />
            <YAxis tick={{ fontSize: 9, fill: '#64748b' }} width={56} domain={['auto', 'auto']} />
            <Tooltip contentStyle={TOOLTIP_STYLE} labelStyle={{ color: '#94a3b8' }} />
            <ReferenceLine y={0} stroke="#475569" strokeDasharray="4 3" />
            <Line
              type="monotone"
              dataKey="dev"
              name="dev"
              stroke="#fbbf24"
              strokeWidth={1.2}
              dot={false}
              connectNulls={false}
              isAnimationActive={false}
            />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      <div className="rounded-lg border border-slate-800/60 bg-slate-900/30 p-2">
        <p className="mb-1 text-[10px] text-slate-500">
          方向带（多=绿 / 空=红 / 中性=灰；按金融语义逐日定向，非统计推断）
        </p>
        <ResponsiveContainer width="100%" height={38}>
          <ComposedChart data={data} margin={{ top: 2, right: 10, bottom: 0, left: 0 }}>
            <XAxis dataKey="x" hide />
            <YAxis hide domain={[-1, 1]} />
            <ReferenceLine y={0} stroke="#475569" />
            <Bar dataKey="dir" isAnimationActive={false}>
              {data.map((d, index) => (
                <Cell
                  key={index}
                  fill={d.dir === 1 ? '#22c55e' : d.dir === -1 ? '#ef4444' : '#334155'}
                />
              ))}
            </Bar>
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      {factor.latest && (
        <div className="grid grid-cols-2 gap-1.5 text-[10px] sm:grid-cols-4">
          {[
            ['raw', fmt(factor.latest.raw)],
            ['anchor', fmt(factor.latest.anchor)],
            ['dev', fmt(factor.latest.dev)],
            ['pct', fmt(factor.latest.pct, 3)],
          ].map(([k, v]) => (
            <div key={k} className="rounded border border-slate-800 bg-slate-950/40 px-1.5 py-1">
              <dt className="text-slate-500">{k}</dt>
              <dd className="font-mono text-slate-200">{v}</dd>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function FactorCard({
  factor,
  priceContext,
}: {
  factor: EightDimFactor;
  priceContext?: EightDimPriceContext | null;
}) {
  return (
    <section className="min-w-0 rounded-xl border border-slate-800 bg-slate-900/40 p-3">
      <header className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <h3 className="truncate text-[12px] font-medium text-slate-200">{factor.factor_name}</h3>
          <p className="text-[9.5px] text-slate-500">
            主锚 {factor.anchor?.type ?? '—'} · {factor.anchor?.id ?? '—'} · n {factor.n}
            {factor.feature_definition_id ? (
              <span className="ml-1.5 font-mono text-slate-700">{factor.feature_definition_id}</span>
            ) : null}
          </p>
        </div>
        <span className={`shrink-0 rounded border px-1.5 py-0.5 text-[9px] ${statusChip(factor.status)}`}>
          {factor.status}
        </span>
        {factor.warming_up ? (
          <span className="shrink-0 rounded border border-amber-500/30 bg-amber-500/10 px-1.5 py-0.5 text-[9px] text-amber-300">
            积累中 {factor.n_calendar_days ?? 0}d
          </span>
        ) : null}
      </header>
      <FactorChart factor={factor} priceContext={priceContext} />
      {/* 状态层占位：Phase 1e 未开放，不伪造状态带 */}
      <div className="mt-2 rounded-lg border border-dashed border-slate-800 bg-slate-950/30 px-3 py-2 text-center text-[10px] text-slate-600">
        状态切换层（Phase 1e · HMM/CUSUM）未开放 — 不伪造状态带
      </div>
      {factor.available_anchors.length > 0 && (
        <div className="mt-2 flex flex-wrap items-center gap-1">
          <span className="text-[9px] text-slate-600">可选锚：</span>
          {factor.available_anchors.map((a) => (
            <span
              key={`${a.type}-${a.id}`}
              className={`rounded border px-1 py-0.5 font-mono text-[9px] ${
                factor.anchor?.type === a.type && factor.anchor?.id === a.id
                  ? 'border-indigo-500/40 bg-indigo-500/15 text-indigo-200'
                  : 'border-slate-800 bg-slate-900 text-slate-500'
              }`}
            >
              {a.type}:{a.id}
            </span>
          ))}
        </div>
      )}
    </section>
  );
}

// 维度图（SPEC ⓪ / PLAN WP-R4）：主图因子曲线 + 副图 dev/pct，三图共享时间轴与缩放下钻。
// 颜色编码图内因子，不编码维度/涨跌。只有真实 OHLC 才允许蜡烛图；单值因子一律 Line。
const DIM_COLORS = [
  '#60a5fa',
  '#34d399',
  '#fbbf24',
  '#f472b6',
  '#a78bfa',
  '#22d3ee',
  '#fb923c',
  '#cbd5e1',
];

// 已通过 R2 分类价值门禁的状态；其余（candidate_frozen/insufficient/value_rejected）不激活技术化主图。
const VALIDATED_VALUE_STATUSES = new Set(['state_validated', 'forward_validated_historical']);
const DEGENERATE_GRAY_THRESHOLD = 0.5;
const UNIT_UNVERIFIED = 'unit_unverified';

const VALUE_STATUS_LABEL: Record<string, string> = {
  state_validated: '状态已验证',
  forward_validated_historical: '前瞻已证',
  value_rejected: '价值否决',
  insufficient: '样本不足',
  candidate_frozen: '待验证',
};

function unitKeyOf(factor: EightDimFactor): string {
  const unit = (factor.unit ?? '').trim();
  return unit || UNIT_UNVERIFIED;
}

function unitLabelOf(key: string): string {
  return key === UNIT_UNVERIFIED ? '单位未登记' : key;
}

function isGrayed(factor: EightDimFactor): boolean {
  return (
    factor.status === 'stale' ||
    (factor.degenerate_ratio ?? 0) > DEGENERATE_GRAY_THRESHOLD ||
    !VALIDATED_VALUE_STATUSES.has(factor.value_validation_status ?? '')
  );
}

function grayReason(factor: EightDimFactor): string {
  const reasons: string[] = [];
  if (factor.status === 'stale') reasons.push('陈旧');
  const deg = factor.degenerate_ratio ?? 0;
  if (deg > DEGENERATE_GRAY_THRESHOLD) reasons.push(`退化 ${(deg * 100).toFixed(0)}%`);
  const status = factor.value_validation_status ?? '';
  if (!VALIDATED_VALUE_STATUSES.has(status)) {
    reasons.push(`特征未通过验证（${VALUE_STATUS_LABEL[status] ?? (status || '未登记')}）`);
  }
  return reasons.join(' · ');
}

function badge(text: string, tone: 'ok' | 'warn' | 'muted'): string {
  const tones: Record<string, string> = {
    ok: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300',
    warn: 'border-amber-500/30 bg-amber-500/10 text-amber-300',
    muted: 'border-slate-700 bg-slate-800/40 text-slate-400',
  };
  return `rounded border px-1 py-0.5 text-[8.5px] ${tones[tone]}`;
}

function precisionFor(values: number[]): number {
  const peak = values.reduce((acc, v) => (Number.isFinite(v) ? Math.max(acc, Math.abs(v)) : acc), 0);
  if (peak >= 1000) return 0;
  if (peak >= 10) return 1;
  if (peak >= 1) return 2;
  return 4;
}

function fmtTsMs(ms: number): string {
  if (!Number.isFinite(ms)) return '';
  const d = new Date(ms);
  if (Number.isNaN(d.getTime())) return '';
  const mm = String(d.getMonth() + 1).padStart(2, '0');
  const dd = String(d.getDate()).padStart(2, '0');
  return `${mm}-${dd}`;
}

function fmtDateMs(ms: number): string {
  if (!Number.isFinite(ms)) return '—';
  const d = new Date(ms);
  return Number.isNaN(d.getTime()) ? '—' : d.toISOString().slice(0, 10);
}

function currentDirectionStyle(dir: number | null | undefined): string {
  return dir === 1
    ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
    : dir === -1
      ? 'border-rose-500/40 bg-rose-500/10 text-rose-300'
      : dir === 0
        ? 'border-slate-600 bg-slate-800/50 text-slate-300'
        : 'border-slate-800 bg-slate-950/40 text-slate-600';
}

function fmtObservationDate(ts?: number | null): string {
  return typeof ts === 'number' && Number.isFinite(ts) ? fmtDateMs(ts * 1000) : '观测期未知';
}

function MacroCurrentStrip({ factors }: { factors: EightDimFactor[] }) {
  if (!factors.some((f) => f.current_assessment)) return null;
  return (
    <div
      className="mb-2 rounded-lg border border-indigo-500/20 bg-indigo-950/10 p-2"
      data-testid="c4-current-assessments"
    >
      <p className="mb-1.5 text-[9.5px] text-slate-500">
        当下宏观方向 · 按最新真实观测持续定向；非发布日不代表新事件
      </p>
      <div className="grid gap-1.5 md:grid-cols-2 xl:grid-cols-5">
        {factors.map((f) => {
          const a = f.current_assessment;
          const dir = a?.direction ?? null;
          const strength = a?.strength;
          const isProbability = a?.basis === 'current_policy_probability';
          let valueText = '无真实观测';
          if (isProbability && strength != null) {
            valueText = `${(strength * 100).toFixed(1)}%`;
          } else if (a?.basis === 'latest_observation_change') {
            valueText =
              dir == null
                ? a.observation_ts != null
                  ? '前值缺失，不猜测'
                  : '无真实观测'
                : '最近两期变化';
          }
          const eventText = a?.release_ts
            ? `发布 ${fmtObservationDate(a.release_ts)}${a.release_age_days != null ? ` · ${a.release_age_days}d 前` : ''}`
            : `观测 ${fmtObservationDate(a?.observation_ts)}`;
          return (
            <div key={f.factor_name} className="rounded border border-slate-800/70 bg-slate-950/40 p-1.5">
              <div className="flex items-center justify-between gap-1">
                <span className="truncate font-mono text-[9px] text-slate-400">{f.factor_name}</span>
                <span className={`shrink-0 rounded border px-1 py-0.5 text-[9px] ${currentDirectionStyle(dir)}`}>
                  {a?.direction_label ?? '不可定向'}
                </span>
              </div>
              <div className="mt-1 flex items-center justify-between gap-1 text-[9px] text-slate-500">
                <span className="font-mono text-slate-300">{valueText}</span>
                <span>{eventText}</span>
              </div>
              <div className="mt-0.5 text-[8.5px] text-amber-400/80">
                当下语义 · 未校准
                {f.status === 'unavailable' || f.unavailable_reason === 'insufficient_calendar_days'
                  ? ' · 历史样本不足，250d 门槛不变'
                  : ''}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

interface DimensionChartProps {
  dimension: EightDimDimension;
  compact?: boolean;
  onExpand?: () => void;
  /** 向前翻页：加载更早的完整时序（WP-R3 契约，父级负责合并） */
  onLoadOlder?: (dimension: string) => void;
  loadingOlder?: boolean;
  /** 龙头价格上下文：叠加到每张因子图，便于直接目视价格关系 */
  priceContext?: EightDimPriceContext | null;
}

export function DimensionChart({
  dimension,
  compact = false,
  onExpand,
  onLoadOlder,
  loadingOlder = false,
  priceContext = null,
}: DimensionChartProps) {
  const available = dimension.factors.filter(
    (f) => f.status === 'available' && (f.series?.length ?? 0) > 0,
  );
  const [hidden, setHidden] = useState<string[]>([]);
  const [showAnchor, setShowAnchor] = useState(false);
  const [showRaw, setShowRaw] = useState(false);
  const [activeUnit, setActiveUnit] = useState('');
  const [range, setRange] = useState<[number, number] | null>(null);

  const colorOf = (name: string) => {
    const idx = available.findIndex((f) => f.factor_name === name);
    return DIM_COLORS[(idx >= 0 ? idx : 0) % DIM_COLORS.length];
  };

  const unitGroups = useMemo(() => {
    const groups = new Map<string, EightDimFactor[]>();
    for (const f of available) {
      const key = unitKeyOf(f);
      const list = groups.get(key) ?? [];
      list.push(f);
      groups.set(key, list);
    }
    return groups;
  }, [available]);
  const units = [...unitGroups.keys()];
  const effectiveUnit = units.includes(activeUnit) ? activeUnit : (units[0] ?? '');
  // 跨因子同轴叠加仅在单位相同时允许；其他单位的因子被阻断，切换单位后单独查看。
  const visible = available.filter(
    (f) => !hidden.includes(f.factor_name) && unitKeyOf(f) === effectiveUnit,
  );
  const blockedUnits = units.filter((u) => u !== effectiveUnit);

  const data = useMemo(() => {
    const map = new Map<number, Record<string, number | null>>();
    for (const f of visible) {
      const validated = VALIDATED_VALUE_STATUSES.has(f.value_validation_status ?? '');
      for (const p of f.series) {
        const tMs = p.t * 1000; // 统一毫秒时间戳，主副图共享同一时间轴
        const row = map.get(tMs) ?? { t: tMs };
        row[f.factor_name] = validated ? (p.transformed ?? p.raw) : p.raw;
        if (showRaw && validated) row[`${f.factor_name}__raw`] = p.raw;
        if (showAnchor) row[`${f.factor_name}__anchor`] = p.anchor;
        row[`${f.factor_name}__dev`] = p.dev;
        row[`${f.factor_name}__pct`] = p.pct;
        map.set(tMs, row);
      }
    }
    return [...map.values()].sort((a, b) => Number(a.t) - Number(b.t));
  }, [visible, showAnchor, showRaw]);

  const mainValues = useMemo(
    () =>
      data.flatMap((row) =>
        visible
          .map((f) => row[f.factor_name])
          .filter((v): v is number => typeof v === 'number' && Number.isFinite(v)),
      ),
    [data, visible],
  );
  const digits = precisionFor(mainValues);

  const tAt = (index: number) => {
    if (data.length === 0) return 0;
    const clamped = Math.max(0, Math.min(data.length - 1, index));
    return Number(data[clamped].t);
  };
  const domain: [number, number] | ['dataMin', 'dataMax'] = range
    ? [tAt(range[0]), tAt(range[1])]
    : ['dataMin', 'dataMax'];
  const syncId = `eight-dim-${dimension.dimension}`;
  const canLoadOlder = !compact && visible.some((f) => f.series_meta?.has_more);

  const toggle = (name: string) =>
    setHidden((prev) => (prev.includes(name) ? prev.filter((n) => n !== name) : [...prev, name]));

  return (
    <section className="min-w-0 rounded-xl border border-slate-800 bg-slate-900/40 p-3">
      <header className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <button
          type="button"
          onClick={onExpand}
          disabled={!onExpand}
          className={`min-w-0 text-left ${onExpand ? 'hover:opacity-80' : 'cursor-default'}`}
        >
          <h3 className="truncate text-[12px] font-medium text-slate-200">
            <span className="mr-1.5 font-mono text-indigo-300">{dimension.dimension}</span>
            {dimension.label}
          </h3>
          <p className="text-[9.5px] text-slate-500">
            {available.length}/{dimension.factors.length} 因子可用 · 主图：已验证用技术化曲线，否则 raw
            {showAnchor ? ' + 主锚' : ''}
            {compact ? ' · 点击展开' : ''}
          </p>
        </button>
        <div className="flex items-center gap-2">
          {!compact && (
            <>
              <label className="flex cursor-pointer items-center gap-1 text-[9.5px] text-slate-500">
                <input
                  type="checkbox"
                  checked={showRaw}
                  onChange={(e) => setShowRaw(e.target.checked)}
                  className="h-3 w-3 accent-indigo-500"
                />
                raw 叠加
              </label>
              <label className="flex cursor-pointer items-center gap-1 text-[9.5px] text-slate-500">
                <input
                  type="checkbox"
                  checked={showAnchor}
                  onChange={(e) => setShowAnchor(e.target.checked)}
                  className="h-3 w-3 accent-indigo-500"
                />
                主锚虚线
              </label>
            </>
          )}
          <span
            className={`shrink-0 rounded border px-1.5 py-0.5 text-[9px] ${statusChip(dimension.status)}`}
          >
            {dimension.status}
          </span>
        </div>
      </header>

      {dimension.dimension === 'C4' && <MacroCurrentStrip factors={dimension.factors} />}

      {available.length === 0 ? (
        <div className="rounded-lg border border-dashed border-slate-800 bg-slate-950/30 px-3 py-5 text-center text-[11px] text-slate-500">
          {dimension.dimension} 全部因子不可用：暂无历史曲线（样本不足或无数据）；有当下真实观测时见上方判断，不补造序列
        </div>
      ) : (
        <>
          <div className={`flex flex-wrap items-center gap-1 ${compact ? 'mb-1' : 'mb-1.5'}`}>
            {dimension.factors.map((f) => {
              const ok = f.status === 'available' && (f.series?.length ?? 0) > 0;
              const on = ok && !hidden.includes(f.factor_name) && unitKeyOf(f) === effectiveUnit;
              return (
                <button
                  key={f.factor_name}
                  type="button"
                  disabled={!ok}
                  aria-pressed={on}
                  onClick={() => {
                    if (!ok) return;
                    if (unitKeyOf(f) !== effectiveUnit) setActiveUnit(unitKeyOf(f));
                    toggle(f.factor_name);
                  }}
                  title={ok ? '点击显隐' : f.unavailable_reason || '不可用'}
                  className={`flex items-center gap-1 rounded border px-1.5 py-0.5 text-[9px] ${
                    ok
                      ? 'border-slate-800 bg-slate-900/60 hover:border-slate-700'
                      : 'cursor-not-allowed border-slate-800/60 bg-slate-950/40'
                  }`}
                >
                  <span
                    className="inline-block h-2 w-2 rounded-full"
                    style={{
                      backgroundColor: ok ? colorOf(f.factor_name) : '#475569',
                      opacity: on ? 1 : 0.3,
                    }}
                  />
                  <span className={on ? 'text-slate-300' : 'text-slate-600'}>{f.factor_name}</span>
                </button>
              );
            })}
          </div>

          {units.length > 1 && (
            <div className="mb-1.5 flex flex-wrap items-center gap-1">
              <span className="text-[9px] text-amber-400/80">单位不同，已阻断跨因子叠加：</span>
              {units.map((u) => (
                <button
                  key={u}
                  type="button"
                  onClick={() => setActiveUnit(u)}
                  aria-pressed={u === effectiveUnit}
                  className={`rounded border px-1 py-0.5 text-[9px] ${
                    u === effectiveUnit
                      ? 'border-indigo-500/50 bg-indigo-500/15 text-indigo-200'
                      : 'border-slate-800 bg-slate-900 text-slate-500'
                  }`}
                >
                  {unitLabelOf(u)} · {unitGroups.get(u)?.length ?? 0}
                </button>
              ))}
              {blockedUnits.length > 0 && (
                <span className="text-[9px] text-slate-600">（切换单位查看，禁止同轴混单位）</span>
              )}
            </div>
          )}

          <div className="rounded-lg border border-slate-800/60 bg-slate-900/30 p-2">
            <p className="mb-1 text-[10px] text-slate-500">
              主图 · {unitLabelOf(effectiveUnit)} · 共享时间轴/缩放/十字光标
            </p>
            <ResponsiveContainer width="100%" height={compact ? 150 : 250}>
              <ComposedChart data={data} syncId={syncId} margin={{ top: 6, right: 10, bottom: 0, left: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                <XAxis
                  dataKey="t"
                  type="number"
                  scale="time"
                  domain={domain}
                  allowDataOverflow
                  tickFormatter={(t) => fmtTsMs(Number(t))}
                  tick={{ fontSize: 9, fill: '#64748b' }}
                  minTickGap={48}
                />
                <YAxis
                  tick={{ fontSize: 9, fill: '#64748b' }}
                  width={56}
                  domain={['auto', 'auto']}
                  tickFormatter={(v) => Number(v).toFixed(digits)}
                />
                <Tooltip
                  contentStyle={TOOLTIP_STYLE}
                  labelStyle={{ color: '#94a3b8' }}
                  labelFormatter={(t) => fmtDateMs(Number(t))}
                  formatter={(value, name) => {
                    const f = visible.find((x) => name === x.factor_name);
                    const unit = f?.unit?.trim();
                    const num = typeof value === 'number' ? value.toFixed(digits) : String(value);
                    return [`${num}${unit ? ` ${unit}` : ''}`, String(name)];
                  }}
                />
                {visible.map((f) => (
                  <Line
                    key={f.factor_name}
                    type="monotone"
                    dataKey={f.factor_name}
                    name={f.factor_name}
                    stroke={colorOf(f.factor_name)}
                    strokeWidth={1.3}
                    strokeOpacity={isGrayed(f) ? 0.35 : 1}
                    dot={false}
                    connectNulls={false}
                    isAnimationActive={false}
                  />
                ))}
                {showRaw &&
                  visible
                    .filter((f) => VALIDATED_VALUE_STATUSES.has(f.value_validation_status ?? ''))
                    .map((f) => (
                      <Line
                        key={`${f.factor_name}-raw`}
                        type="monotone"
                        dataKey={`${f.factor_name}__raw`}
                        name={`${f.factor_name} · raw`}
                        stroke={colorOf(f.factor_name)}
                        strokeDasharray="3 3"
                        strokeWidth={1}
                        dot={false}
                        connectNulls={false}
                        isAnimationActive={false}
                      />
                    ))}
                {showAnchor &&
                  visible.map((f) => (
                    <Line
                      key={`${f.factor_name}-anchor`}
                      type="monotone"
                      dataKey={`${f.factor_name}__anchor`}
                      name={`${f.factor_name} · 锚`}
                      stroke={colorOf(f.factor_name)}
                      strokeDasharray="4 3"
                      strokeWidth={1}
                      dot={false}
                      connectNulls={false}
                      isAnimationActive={false}
                    />
                  ))}
                {!compact && data.length > 2 && (
                  <Brush
                    dataKey="t"
                    height={16}
                    travellerWidth={6}
                    stroke="#475569"
                    tickFormatter={(t) => fmtTsMs(Number(t))}
                    onChange={(e) => {
                      if (typeof e.startIndex === 'number' && typeof e.endIndex === 'number') {
                        setRange([e.startIndex, e.endIndex]);
                      }
                    }}
                  />
                )}
              </ComposedChart>
            </ResponsiveContainer>
          </div>

          {visible.length > 0 && (
            <>
              <div className="mt-2 rounded-lg border border-slate-800/60 bg-slate-900/30 p-2">
                <p className="mb-1 text-[10px] text-slate-500">副图 · 偏离（robust z）</p>
                <ResponsiveContainer width="100%" height={compact ? 72 : 96}>
                  <ComposedChart
                    data={data}
                    syncId={syncId}
                    margin={{ top: 2, right: 10, bottom: 0, left: 0 }}
                  >
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                    <XAxis dataKey="t" type="number" scale="time" domain={domain} allowDataOverflow hide />
                    <YAxis
                      tick={{ fontSize: 8, fill: '#64748b' }}
                      width={56}
                      domain={['auto', 'auto']}
                      tickFormatter={(v) => Number(v).toFixed(1)}
                    />
                    <Tooltip
                      contentStyle={TOOLTIP_STYLE}
                      labelStyle={{ color: '#94a3b8' }}
                      labelFormatter={(t) => fmtDateMs(Number(t))}
                    />
                    <ReferenceLine y={0} stroke="#475569" strokeDasharray="4 3" />
                    {visible.map((f) => (
                      <Line
                        key={`${f.factor_name}-dev`}
                        type="monotone"
                        dataKey={`${f.factor_name}__dev`}
                        name={f.factor_name}
                        stroke={colorOf(f.factor_name)}
                        strokeWidth={1.1}
                        strokeOpacity={isGrayed(f) ? 0.35 : 1}
                        dot={false}
                        connectNulls={false}
                        isAnimationActive={false}
                      />
                    ))}
                  </ComposedChart>
                </ResponsiveContainer>
              </div>
              <div className="mt-2 rounded-lg border border-slate-800/60 bg-slate-900/30 p-2">
                <p className="mb-1 text-[10px] text-slate-500">副图 · 分位（60 日因果经验 CDF）</p>
                <ResponsiveContainer width="100%" height={compact ? 64 : 84}>
                  <ComposedChart
                    data={data}
                    syncId={syncId}
                    margin={{ top: 2, right: 10, bottom: 0, left: 0 }}
                  >
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                    <XAxis dataKey="t" type="number" scale="time" domain={domain} allowDataOverflow hide />
                    <YAxis
                      tick={{ fontSize: 8, fill: '#64748b' }}
                      width={56}
                      domain={[0, 1]}
                      tickFormatter={(v) => Number(v).toFixed(1)}
                    />
                    <Tooltip
                      contentStyle={TOOLTIP_STYLE}
                      labelStyle={{ color: '#94a3b8' }}
                      labelFormatter={(t) => fmtDateMs(Number(t))}
                    />
                    {visible.map((f) => (
                      <Line
                        key={`${f.factor_name}-pct`}
                        type="monotone"
                        dataKey={`${f.factor_name}__pct`}
                        name={f.factor_name}
                        stroke={colorOf(f.factor_name)}
                        strokeWidth={1.1}
                        strokeOpacity={isGrayed(f) ? 0.35 : 1}
                        dot={false}
                        connectNulls={false}
                        isAnimationActive={false}
                      />
                    ))}
                  </ComposedChart>
                </ResponsiveContainer>
              </div>
            </>
          )}

          <div className="mt-2 space-y-1">
            {visible.map((f) => {
              const vs = f.value_validation_status ?? '';
              const coverage = f.coverage_ratio;
              return (
                <div key={`badges-${f.factor_name}`} className="flex flex-wrap items-center gap-1">
                  <span
                    className="inline-block h-2 w-2 rounded-full"
                    style={{ backgroundColor: colorOf(f.factor_name) }}
                  />
                  <span className="mr-1 font-mono text-[9px] text-slate-400">{f.factor_name}</span>
                  <span className={badge(unitLabelOf(unitKeyOf(f)), 'muted')}>
                    {unitLabelOf(unitKeyOf(f))}
                  </span>
                  {f.warming_up && (
                    <span className={badge(`积累中 ${f.n_calendar_days ?? 0}d/90d`, 'warn')}>
                      积累中 {f.n_calendar_days ?? 0}d/90d
                    </span>
                  )}
                  {typeof coverage === 'number' && (
                    <span className={badge(`覆盖 ${(coverage * 100).toFixed(0)}%`, 'muted')}>
                      覆盖 {(coverage * 100).toFixed(0)}%
                    </span>
                  )}
                  {typeof f.age_days === 'number' && f.age_days > 3 && (
                    <span className={badge(`滞后 ${f.age_days.toFixed(0)}d`, 'warn')}>
                      滞后 {f.age_days.toFixed(0)}d
                    </span>
                  )}
                  {(f.degenerate_ratio ?? 0) > DEGENERATE_GRAY_THRESHOLD && (
                    <span className={badge(`退化 ${((f.degenerate_ratio ?? 0) * 100).toFixed(0)}%`, 'warn')}>
                      退化 {((f.degenerate_ratio ?? 0) * 100).toFixed(0)}%
                    </span>
                  )}
                  <span
                    className={badge(
                      VALUE_STATUS_LABEL[vs] ?? vs ?? '未登记',
                      VALIDATED_VALUE_STATUSES.has(vs) ? 'ok' : 'warn',
                    )}
                  >
                    {VALUE_STATUS_LABEL[vs] ?? vs ?? '未登记'}
                  </span>
                  {isGrayed(f) && (
                    <span className="text-[9px] text-slate-500">
                      灰显：{grayReason(f)}；仍展示原始轨迹
                    </span>
                  )}
                </div>
              );
            })}
          </div>

          {!compact && (
            <div className="mt-1 flex flex-wrap items-center justify-between gap-2">
              <p className="text-[9.5px] text-slate-600">
                颜色仅区分图内因子，不编码维度/涨跌；未验证因子只展示原始轨迹，不伪造技术化曲线。
              </p>
              {onLoadOlder && (
                <button
                  type="button"
                  disabled={!canLoadOlder || loadingOlder}
                  onClick={() => onLoadOlder(dimension.dimension)}
                  className={`rounded border px-2 py-0.5 text-[9.5px] ${
                    canLoadOlder && !loadingOlder
                      ? 'border-slate-700 bg-slate-900 text-slate-300 hover:border-slate-600'
                      : 'cursor-not-allowed border-slate-800 bg-slate-950/40 text-slate-600'
                  }`}
                >
                  {loadingOlder ? '加载中…' : canLoadOlder ? '加载更早序列' : '已到最早'}
                </button>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}

function MatrixHeatmap({ matrix }: { matrix: EightDimMatrix }) {
  const colLabels = matrix.col_labels.length ? matrix.col_labels : matrix.cols;
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse">
        <thead>
          <tr>
            <th className="px-2 py-1 text-left text-[9px] font-normal text-slate-500">维度</th>
            {colLabels.map((c, i) => (
              <th key={c} className="px-2 py-1 text-center text-[9px] font-normal text-slate-500">
                {c}
                {i === 0 ? (
                  <span className="ml-1 text-slate-700">· {matrix.value_unit}</span>
                ) : null}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {matrix.rows.map((row, ri) => {
            const rowValues = matrix.values[ri] ?? [];
            const rowStatus = matrix.status[ri];
            return (
              <tr key={row} className="border-b border-slate-800/50 last:border-0">
                <td className="px-2 py-1 text-[10.5px] text-slate-300">
                  <span className="font-mono">{row}</span>
                  <span className="ml-1.5 text-slate-500">{matrix.row_labels[ri]}</span>
                  {(() => {
                    const dir = matrix.row_directions?.[ri];
                    if (dir == null) return null;
                    const text = dir > 0 ? '▲ 多' : dir < 0 ? '▼ 空' : '— 中性';
                    const cls =
                      dir > 0 ? 'text-emerald-300' : dir < 0 ? 'text-rose-300' : 'text-slate-500';
                    return <span className={`ml-1 text-[9px] ${cls}`}>{text}</span>;
                  })()}
                </td>
                {colLabels.map((_, ci) => {
                  const dev = rowValues[ci] ?? null;
                  const unavail = rowStatus === 'unavailable' || dev === null;
                  return (
                    <td key={ci} className="px-2 py-1 text-center">
                      {unavail ? (
                        <span className="block rounded bg-slate-800/60 py-1 text-[9px] text-slate-600">
                          unavailable
                        </span>
                      ) : (
                        <span
                          className="block rounded py-1 font-mono text-[10px]"
                          style={{
                            ...devCellStyle(dev),
                            color: Math.abs(dev as number) > 1.5 ? '#e2e8f0' : '#cbd5e1',
                          }}
                        >
                          {fmt(dev, 2)}
                        </span>
                      )}
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

// WP-R4：把「更早一页」按 t 去重合并进现有序列；只更新 series/series_meta，不重算 latest/矩阵。
function mergeOlderSeries(prev: EightDimPayload, next: EightDimPayload | null): EightDimPayload {
  const nextDims = new Map<string, EightDimDimension>();
  for (const d of next?.dimensions ?? []) nextDims.set(d.dimension, d);
  return {
    ...prev,
    dimensions: prev.dimensions.map((d) => {
      const nd = nextDims.get(d.dimension);
      if (!nd) return d;
      const nextFactors = new Map<string, EightDimFactor>();
      for (const f of nd.factors) nextFactors.set(f.factor_name, f);
      return {
        ...d,
        factors: d.factors.map((f) => {
          const nf = nextFactors.get(f.factor_name);
          if (!nf?.series?.length || !nf.series_meta) return f;
          const seen = new Map<number, EightDimSeriesPoint>();
          for (const p of [...nf.series, ...f.series]) seen.set(p.t, p);
          const series = [...seen.values()].sort((a, b) => a.t - b.t);
          return {
            ...f,
            series,
            series_meta: { ...nf.series_meta, returned_points: series.length },
          };
        }),
      };
    }),
  };
}

type CrossSectionFrame = {
  frame_id?: string;
  symbol?: string;
  bucket?: string;
  as_of?: string;
  dims?: Record<string, Record<string, number | null>>;
  mask?: Record<string, number>;
  dim_reasons?: Record<string, string>;
  degraded?: string[];
  lineage?: { truncated_future_rows?: number };
};

// M2.1 事件横切面抽屉：只读透传 /api/visual/frame，mask=0 灰显；404 走空态而非白屏/自算。
function CrossSectionDrawer({ symbol, asOfEpoch }: { symbol?: string; asOfEpoch?: number | null }) {
  const [open, setOpen] = useState(false);
  const [frame, setFrame] = useState<CrossSectionFrame | null>(null);
  const [state, setState] = useState<'idle' | 'loading' | 'empty' | 'error' | 'ready'>('idle');
  const [detail, setDetail] = useState('');

  const load = useCallback(async () => {
    if (!symbol || !asOfEpoch) {
      setState('empty');
      setDetail('缺少标的或数据截至时间，横切面不可取');
      return;
    }
    setState('loading');
    setDetail('');
    try {
      const qs = new URLSearchParams({ symbol, as_of: String(asOfEpoch) });
      const response = await fetch(`/api/visual/frame?${qs.toString()}`, { cache: 'no-store' });
      const payload = await response.json().catch(() => ({}));
      if (response.status === 404) {
        setFrame(null);
        setState('empty');
        setDetail('该标的该日未构建横切面（frame_not_built），不重算');
        return;
      }
      if (!response.ok || payload?.ok === false) {
        setFrame(null);
        setState('error');
        setDetail(payload?.error ?? `HTTP ${response.status}`);
        return;
      }
      setFrame(payload.frame ?? null);
      setState('ready');
    } catch (err: unknown) {
      setFrame(null);
      setState('error');
      setDetail(err instanceof Error ? err.message : 'fetch_failed');
    }
  }, [symbol, asOfEpoch]);

  useEffect(() => {
    if (open && state === 'idle') void load();
  }, [open, state, load]);

  const dims = Object.entries(frame?.dims ?? {});
  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/40 p-3.5">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-[12.5px] font-medium text-slate-200">M2.1 事件横切面</h2>
          <p className="text-[10px] text-slate-500">
            只读透传 29 域 AssetFrame；mask=0 灰显，缺失不补 0、不插值
          </p>
        </div>
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          className="rounded-lg border border-slate-700 bg-slate-900/50 px-2.5 py-1 text-[10.5px] text-slate-300 hover:border-slate-600"
        >
          {open ? '收起' : '展开'}
        </button>
      </header>
      {open ? (
        <div className="mt-2 space-y-2">
          {state === 'loading' ? <p className="text-[11px] text-slate-500">加载中…</p> : null}
          {state === 'empty' || state === 'error' ? (
            <p className="rounded-lg border border-slate-800 px-3 py-4 text-center text-[11px] text-slate-500">
              {state === 'empty' ? detail : `横切面不可用：${detail}`}
            </p>
          ) : null}
          {state === 'ready' && frame ? (
            <>
              <div className="flex flex-wrap items-center gap-2 text-[10px] text-slate-400">
                <span className="font-mono">{frame.frame_id ?? '—'}</span>
                <span>{frame.bucket ?? '—'}</span>
                <span>{frame.as_of ?? '—'}</span>
                {(frame.degraded ?? []).map((item) => (
                  <span
                    key={item}
                    className="rounded border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 text-amber-200"
                  >
                    {item}
                  </span>
                ))}
                {frame.lineage?.truncated_future_rows ? (
                  <span className="text-rose-300">
                    truncated_future_rows={frame.lineage.truncated_future_rows}
                  </span>
                ) : null}
              </div>
              <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                {dims.map(([dim, factors]) => {
                  const mask = frame.mask?.[dim] ?? 0;
                  return (
                    <div
                      key={dim}
                      className={`rounded-lg border px-3 py-2 ${
                        mask
                          ? 'border-slate-700 bg-slate-950/40'
                          : 'border-slate-800 bg-slate-900/20 opacity-60'
                      }`}
                    >
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-semibold text-slate-200">{dim}</span>
                        <span
                          className={`text-[10px] ${mask ? 'text-emerald-300' : 'text-slate-500'}`}
                        >
                          {mask ? '有值' : '缺失'}
                        </span>
                      </div>
                      <dl className="mt-1 space-y-0.5">
                        {Object.entries(factors).map(([name, value]) => (
                          <div
                            key={name}
                            className="flex items-center justify-between gap-2 text-[10px]"
                          >
                            <dt className="truncate text-slate-500">{name}</dt>
                            <dd
                              className={`font-mono ${
                                value === null || value === undefined
                                  ? 'text-slate-600'
                                  : 'text-slate-300'
                              }`}
                            >
                              {value === null || value === undefined ? '—' : String(value)}
                            </dd>
                          </div>
                        ))}
                      </dl>
                      {!mask && frame.dim_reasons?.[dim] ? (
                        <p className="mt-1 text-[9px] text-slate-500">{frame.dim_reasons[dim]}</p>
                      ) : null}
                    </div>
                  );
                })}
              </div>
            </>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

export function EightDimBoard({ embedded = false }: { embedded?: boolean }) {
  const [eight, setEight] = useState<EightDimPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [active, setActive] = useState<string>('');
  const [view, setView] = useState<'single' | 'grid'>('single');
  // 研究模式：开启后下发未来收益/领先平移线，证据抽屉展开（PIT 原则，默认关，live 不含未来）
  const [research, setResearch] = useState(false);
  const [loadingOlder, setLoadingOlder] = useState(false);
  // 视图切换（Task 7）：图表视图 / 健康矩阵；健康面板独立消费元数据-only 端点
  const [panel, setPanel] = useState<'charts' | 'health'>('charts');

  // WP-R4 分页：固定首次 as_of/snapshot_id 向前翻页，按 t 去重合并；失败不清空现有序列。
  const loadOlder = useCallback(
    async (dimension: string) => {
      if (!eight || loadingOlder) return;
      const dim = eight.dimensions.find((d) => d.dimension === dimension);
      const cursors = (dim?.factors ?? [])
        .map((f) => f.series_meta)
        .filter((m): m is EightDimSeriesMeta => Boolean(m?.has_more && m.next_before))
        .map((m) => m.next_before as number);
      if (cursors.length === 0) return;
      const cursor = Math.min(...cursors);
      setLoadingOlder(true);
      try {
        const qs = new URLSearchParams({
          limit: '730',
          before: String(cursor),
          as_of: String(eight.as_of),
        });
        if (eight.snapshot_id) qs.set('snapshot_id', eight.snapshot_id);
        if (research) qs.set('research', '1');
        const response = await fetch(`/api/visual/overview?${qs.toString()}`, { cache: 'no-store' });
        const payload = await parseOverview(response);
        setEight((cur) => (cur ? mergeOlderSeries(cur, payload.eight_dim ?? null) : cur));
      } catch {
        // FAIL-OPEN：翻页失败保留现有序列，不伪造、不清空。
      } finally {
        setLoadingOlder(false);
      }
    },
    [eight, research, loadingOlder],
  );

  useEffect(() => {
    let alive = true;
    setLoading(true);
    const qs = research ? '?research=1' : '';
    fetch(`/api/visual/overview${qs}`, { cache: 'no-store' })
      .then(parseOverview)
      .then((payload) => {
        if (!alive) return;
        const ed = payload.eight_dim ?? null;
        setEight(ed);
        setActive((cur) => {
          if (cur) return cur;
          const firstAvail = ed?.dimensions.find((d) => d.status === 'available')?.dimension;
          return firstAvail ?? ed?.dimensions[0]?.dimension ?? '';
        });
      })
      .catch((err: unknown) => {
        if (alive) setError(err instanceof Error ? err.message : 'fetch_failed');
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [research]);

  const activeDim = useMemo<EightDimDimension | undefined>(
    () => eight?.dimensions.find((d) => d.dimension === active),
    [eight, active],
  );

  const unavailableNote = useMemo(() => {
    if (!activeDim || activeDim.status !== 'unavailable') return '';
    return (
      eight?.unavailable.find((n) => n.startsWith(activeDim.dimension)) ??
      `${activeDim.dimension} ${activeDim.label}：不可用`
    );
  }, [eight, activeDim]);

  const available = eight?.available !== false && Boolean(eight?.dimensions?.length);

  return (
    <div className="space-y-4">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          {embedded ? (
            <p className="text-[11px] text-slate-500">
              八维 · raw/锚/偏离只读，状态切换层 Phase 1e 占位
            </p>
          ) : (
            <>
              <h1 className="text-lg font-semibold text-slate-100">八维状态</h1>
              <p className="mt-1 text-xs text-slate-500">
                结构·动态·统计锚与偏离的只读可视化；不重算统计、不伪造缺失、不启动训练
              </p>
            </>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setResearch((v) => !v)}
            title="研究模式：开启后展示未来收益 / 领先平移线（live 默认关，PIT 原则）"
            className={`rounded-lg border px-2.5 py-1 text-[10.5px] transition-colors ${
              research
                ? 'border-violet-500/60 bg-violet-500/15 text-violet-200'
                : 'border-slate-700 bg-slate-900/50 text-slate-400 hover:border-slate-600'
            }`}
          >
            研究模式 {research ? '开' : '关'}
          </button>
          {eight?.as_of ? (
            <V3Badge variant="info" label={`数据截至 ${fmtDate(eight.as_of)}`} />
          ) : null}
          {eight?.cached ? <V3Badge variant="default" label="缓存命中" /> : null}
          {eight?.asset_scope ? (
            <V3Badge variant="default" label={eight.asset_scope} />
          ) : null}
        </div>
      </header>

      {/* 视图切换：图表视图 / 健康矩阵（Task 7）；健康面板独立于 overview 可用性 */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2">
        <div className="inline-flex rounded-lg border border-slate-700 bg-slate-900 p-0.5">
          {(['charts', 'health'] as const).map((v) => (
            <button
              key={v}
              type="button"
              onClick={() => setPanel(v)}
              className={`rounded-md px-2.5 py-1 text-[11px] ${
                panel === v ? 'bg-indigo-500/20 text-indigo-200' : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              {v === 'charts' ? '图表视图' : '健康矩阵'}
            </button>
          ))}
        </div>
        <span className="text-[10px] text-slate-600">
          {panel === 'charts' ? '维度图 / 偏离热力 / 因子明细' : '35 因子可观测状态（元数据-only）'}
        </span>
      </div>

      {panel === 'health' && (
        <EightDimHealthPanel
          onDrill={(dimension) => {
            setActive(dimension);
            setPanel('charts');
          }}
        />
      )}

      {panel === 'charts' && error && (
        <V3Empty title="八维服务暂不可用" description={`${error}；可稍后刷新重试`} />
      )}

      {panel === 'charts' && loading && !eight && (
        <div className="h-24 animate-pulse rounded-lg bg-slate-800/40" />
      )}

      {panel === 'charts' && eight && !available && (
        <V3Empty
          title="八维数据暂不可用"
          description={eight.reason || eight.error || '后端未产出 eight_dim（FAIL-OPEN）；不占位伪造。'}
        />
      )}

      {panel === 'charts' && eight && available && (
        <>
          {/* 维度选择 + 视图切换 */}
          <div className="flex flex-wrap items-start justify-between gap-2">
            <nav className="flex flex-wrap items-center gap-1.5">
              {eight.dimensions.map((d) => {
                const on = d.dimension === active;
                // 页签计数 = 有展示数据的因子：历史可用，或已有当下真实观测方向（历史状态不变）。
                const nAvail = d.factors.filter(
                  (f) => f.status === 'available' || f.current_assessment?.direction != null,
                ).length;
                return (
                  <button
                    key={d.dimension}
                    type="button"
                    onClick={() => setActive(d.dimension)}
                    className={`rounded-lg border px-2.5 py-1.5 text-left transition-colors ${
                      on
                        ? 'border-indigo-500/55 bg-indigo-500/10'
                        : 'border-slate-800 bg-slate-900/40 hover:border-slate-700'
                    }`}
                  >
                    <span
                      className={`flex items-center gap-1.5 text-[11px] font-semibold ${
                        on ? 'text-indigo-200' : 'text-slate-300'
                      }`}
                    >
                      <span className="font-mono">{d.dimension}</span>
                      <span className="text-slate-400">{d.label}</span>
                      <span
                        className={`ml-0.5 inline-block h-1.5 w-1.5 rounded-full ${
                          d.status === 'available' ? 'bg-emerald-400' : 'bg-slate-600'
                        }`}
                      />
                      <span className="font-mono text-[9px] text-slate-600">
                        {nAvail}/{d.factors.length}
                      </span>
                    </span>
                  </button>
                );
              })}
            </nav>
            <div className="flex items-center gap-1">
              {(['single', 'grid'] as const).map((v) => (
                <button
                  key={v}
                  type="button"
                  onClick={() => setView(v)}
                  className={`rounded-lg border px-2 py-1 text-[10px] transition-colors ${
                    view === v
                      ? 'border-indigo-500/55 bg-indigo-500/10 text-indigo-200'
                      : 'border-slate-800 bg-slate-900/40 text-slate-500 hover:border-slate-700'
                  }`}
                >
                  {v === 'single' ? '单图' : '网格平铺'}
                </button>
              ))}
            </div>
          </div>

          {/* 维度图（SPEC ⓪）：一维一张，单图 / 网格平铺 */}
          {view === 'grid' ? (
            <div className="grid gap-3 md:grid-cols-2">
              {eight.dimensions.map((d) => (
                <DimensionChart
                  key={d.dimension}
                  dimension={d}
                  compact
                  priceContext={eight.price_context ?? null}
                  onExpand={() => {
                    setActive(d.dimension);
                    setView('single');
                  }}
                />
              ))}
            </div>
          ) : activeDim ? (
            activeDim.status === 'unavailable' ? (
              <V3Empty
                title={`${activeDim.dimension} ${activeDim.label} 暂不可用`}
                description={unavailableNote || '样本不足或无数据，不计算锚点偏离，不补造。'}
              />
            ) : FORCE_DIMENSIONS.has(activeDim.dimension) &&
              (eight.force_scope?.dimensions ?? []).includes(activeDim.dimension) ? (
              <div className="space-y-3">
                {activeDim.dimension === 'C4' && <MacroCurrentStrip factors={activeDim.factors} />}
                {activeDim.factors.some((f) => f.status === 'stale') && (
                  <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-1.5 text-[10px] text-amber-300">
                    存在陈旧因子（stale）：最后更新滞后，读数仅供背景参考，不进入可用集合。
                  </div>
                )}
                <ForceOverviewChart factors={activeDim.factors} />
                <PriceForceChart
                  priceContext={eight.price_context ?? null}
                  factors={activeDim.factors}
                  research={research}
                />
                <div className="grid gap-3 lg:grid-cols-2">
                  {activeDim.factors.map((f, i) => (
                    <FactorForceCard key={f.factor_name} factor={f} index={i} />
                  ))}
                </div>
                <DimensionRelationPanel
                  dimension={activeDim.dimension}
                  intra={eight.intra_dimension_relations?.[activeDim.dimension] ?? []}
                  all={eight.dimension_price_relations ?? {}}
                />
              </div>
            ) : (
              <div className="space-y-3">
                <DimensionChart
                  dimension={activeDim}
                  onLoadOlder={loadOlder}
                  loadingOlder={loadingOlder}
                  priceContext={eight.price_context ?? null}
                />
                {/* 逐因子细看：主锚 / 偏离（SPEC ④⑤ 的只读补充） */}
                <div className="grid gap-3 lg:grid-cols-2">
                  {activeDim.factors.map((f) => (
                    <FactorCard
                      key={f.factor_name}
                      factor={f}
                      priceContext={eight.price_context ?? null}
                    />
                  ))}
                </div>
              </div>
            )
          ) : null}

          {/* 偏离热力矩阵 */}
          <section className="rounded-xl border border-slate-800 bg-slate-900/40 p-3.5">
            <header className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-[12.5px] font-medium text-slate-200">{eight.matrix.title}</h2>
                <p className="text-[10px] text-slate-500">
                  每维取首个可用因子最新 robust-z 偏离；单位 {eight.matrix.value_unit}
                </p>
              </div>
              {eight.matrix.market_level_proxy && (
                <V3Badge variant="warning" label="市场级代理" />
              )}
            </header>
            <MatrixHeatmap matrix={eight.matrix} />
            <p className="mt-2 text-[10px] text-slate-500">
              中性蓝配色：颜色深浅只编码 |z| 幅度，不暗示多空方向（funding_rate 高分位≠偏多）；首期单列 crypto，跨资产列后续立项采集。
            </p>
          </section>

          {/* 因子明细表 */}
          <section className="rounded-xl border border-slate-800 bg-slate-900/40 p-3.5">
            <header className="mb-2">
              <h2 className="text-[12.5px] font-medium text-slate-200">因子明细</h2>
              <p className="text-[10px] text-slate-500">
                P0 因子清单 × 主锚；n 为有效观测点，latest_dev / latest_pct 取最新物化值
              </p>
            </header>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse">
                <thead>
                  <tr className="border-b border-slate-800">
                    {eight.table.columns.map((c) => (
                      <th
                        key={c}
                        className="px-2 py-1 text-left text-[9px] font-normal text-slate-500"
                      >
                        {c}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {eight.table.rows.map((row, ri) => (
                    <tr key={ri} className="border-b border-slate-800/50 last:border-0">
                      {row.map((cell, ci) => {
                        const col = eight.table.columns[ci];
                        if (col === 'latest_dir') {
                          const d = typeof cell === 'number' ? cell : null;
                          const text =
                            d === 1
                              ? '▲ 多'
                              : d === -1
                                ? '▼ 空'
                                : d === 0
                                  ? '— 中性'
                                  : '不可定向';
                          const cls =
                            d === 1
                              ? 'text-emerald-300'
                              : d === -1
                                ? 'text-rose-300'
                                : 'text-slate-500';
                          return (
                            <td key={ci} className={`px-2 py-1 text-[10px] ${cls}`}>
                              {text}
                            </td>
                          );
                        }
                        const isNum =
                          col === 'n' ||
                          col === 'latest_dev' ||
                          col === 'latest_pct' ||
                          col === 'latest_force';
                        return (
                          <td
                            key={ci}
                            className={`px-2 py-1 text-[10px] ${
                              isNum
                                ? 'text-right font-mono text-slate-300'
                                : 'text-slate-400'
                            }`}
                          >
                            {cell === null || cell === undefined ? '—' : String(cell)}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          {/* 诚实口径 */}
          <section className="rounded-xl border border-slate-800 bg-slate-900/40 p-3.5">
            <h2 className="text-[12.5px] font-medium text-slate-200">数据口径与状态诚实</h2>
            <dl className="mt-2 grid grid-cols-1 gap-2 text-[11px] sm:grid-cols-2">
              <div>
                <dt className="text-slate-500">available_at 口径</dt>
                <dd className="text-slate-300">
                  {eight.availability_basis ?? '—'}（观测日结束即视为可见，不宣称真实发布滞后）
                </dd>
              </div>
              <div>
                <dt className="text-slate-500">资产范围</dt>
                <dd className="text-slate-300">
                  {eight.asset_scope ?? '—'}；symbols {eight.symbols?.join(' / ') ?? '—'}
                </dd>
              </div>
              <div>
                <dt className="text-slate-500">不可用维度</dt>
                <dd className="text-slate-300">
                  {eight.unavailable.length ? eight.unavailable.join('；') : '无'}
                </dd>
              </div>
              <div>
                <dt className="text-slate-500">状态切换层</dt>
                <dd className="text-slate-300">{eight.state_layer.reason}</dd>
              </div>
            </dl>
            <p className="mt-2 text-[10px] leading-relaxed text-slate-500">
              前端零统计重算：raw / anchor / dev / pct 全部来自 23 域 feature_layer 因果物化（PIT 单边，前缀不变）；
              样本不足或无数据的因子 → 灰显 unavailable；已有真实观测的短历史因子标注「积累中」；
              不补 0、不插值、不跨类代填；物化结果仅用于可视化，不进入训练（训练接入须另起 SPEC 预注册）。
            </p>
          </section>
        </>
      )}
      <CrossSectionDrawer symbol={eight?.symbols?.[0]} asOfEpoch={eight?.as_of ?? null} />
    </div>
  );
}

export default EightDimBoard;
