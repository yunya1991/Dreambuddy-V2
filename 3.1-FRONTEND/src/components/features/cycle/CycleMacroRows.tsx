'use client';

// 理论周期 · 宏观三周期曲线（P3）+ 重点节点可点（P5）
// 数据源：/api/cycle/theory → 40/theory_cycle.json（P1b 引擎，62 契约口径）
// 红线：零统计重算 / 零相位推断 / 不画目标价；节点详情只复述产物已有字段
// 传统金融参照（P5 调研）：
//   · FRED/NBER：区域带（投影窗/端点区）+ 参考日期表，事后定年（hindsight）须显式标注
//   · TradingView：事件竖线 + 点开详情，不在图上堆文字
//   · AnyChart/ApexCharts Event Markers：marker 是可点对象，click 而非 hover-only，键盘可达

import { useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { queryKey, queryStaleTime } from '@/lib/query-keys';

const PHASE_LABEL: Record<string, string> = {
  expansion: '扩张',
  contraction: '收缩',
  undetermined_endpoint: '端点未定',
  active_restock: '主动补库',
  passive_restock: '被动补库',
  passive_destock: '被动去库',
  active_destock: '主动去库',
};

const GATE_LABEL: Record<string, string> = {
  ok: '门禁通过',
  degraded: '降级',
  background_only: '仅背景标签',
};

const PHASE_STYLE: Record<string, string> = {
  expansion: 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300',
  contraction: 'border-orange-500/35 bg-orange-500/10 text-orange-300',
  undetermined_endpoint: 'border-slate-600 bg-slate-800/60 text-slate-400',
  active_restock: 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300',
  passive_restock: 'border-amber-500/35 bg-amber-500/10 text-amber-300',
  passive_destock: 'border-sky-500/35 bg-sky-500/10 text-sky-300',
  active_destock: 'border-rose-500/35 bg-rose-500/10 text-rose-300',
};

const TURN_LABEL: Record<string, string> = {
  peak: '峰值 peak（顶部转折）',
  trough: '谷值 trough（底部转折）',
};

interface Row {
  t?: string;
  v?: number;
  inventory_yoy?: number;
  sales_yoy?: number;
}

interface Layer {
  mode: string | null;
  phase: string | null;
  gate: string;
  confidence: string | null;
  degraded: string | null;
  n_cycles: number | null;
  mean_cycle_years: number | null;
  months_since_turn: number | null;
  turning_point: string | null;
  turning_points: Array<{ t?: string; type?: string }>;
  last_confirmed_phase?: string | null;
  last_confirmed_turning_point?: string | null;
  phase_months?: number | null;
  confirmed?: boolean | null;
  endpoint_low_conf: boolean;
  endpoint_low_conf_periods?: number | null;
  counts_weight: boolean | null;
  as_of_period: string | null;
  phase_since: string | null;
  data_lag_months: number | null;
  structural_break: string[];
  series_name: string | null;
  band_years: number[];
  series: Row[];
  projection: {
    method?: string | null;
    anchor?: string | null;
    window?: string[];
    counts_weight?: boolean | null;
    note?: string | null;
  } | null;
}

interface TheoryCycleResponse {
  success: boolean;
  degraded?: boolean;
  reason?: string;
  hint?: string;
  data?: {
    generated_at: string | null;
    contract_version: string | null;
    contract_ok: boolean;
    data_cutoff: string | null;
    direction_policy: string | null;
    disclaimer: string | null;
    cycles: { kuznets: Layer; juglar: Layer; kitchin: Layer };
    nesting: {
      ratio?: string;
      implied_cycle_years?: Record<string, number>;
      violations?: Array<{ layer?: string; mean_cycle_years?: number; expected_cycle_years?: number; deviation_pct?: number }>;
      consistent?: boolean;
      note?: string;
    };
    data_quality: { degraded: string[]; endpoint_low_conf_periods: number | null };
    nesting_view?: {
      layers?: Array<{ cycle?: string | null; phase_deg?: number | null; phase_half?: 'first' | 'second' | null }>;
    } | null;
  };
}

interface Line {
  points: Array<{ i: number; y: number }>;
  color: string;
  dashed?: boolean;
}

type NodeShape = 'dot' | 'line' | 'band';

interface ChartNode {
  id: string;
  /** 节点类型（用于配色与形状） */
  kind: 'turn' | 'break' | 'cutoff' | 'projection' | 'endpoint';
  label: string;
  date: string;
  shape: NodeShape;
  leftPct: number;
  widthPct?: number;
  yPct?: number;
  rows: Array<[string, string]>;
  note?: string;
}

const DOT_STYLE: Record<ChartNode['kind'], string> = {
  turn: 'bg-sky-400 ring-sky-300/60',
  break: 'bg-fuchsia-400 ring-fuchsia-300/60',
  cutoff: 'bg-slate-200 ring-slate-100/60',
  projection: 'bg-indigo-400 ring-indigo-300/60',
  endpoint: 'bg-slate-400 ring-slate-300/50',
};

const SELECTED_DOT_STYLE: Record<ChartNode['kind'], string> = {
  turn: 'bg-sky-200 ring-sky-200',
  break: 'bg-fuchsia-200 ring-fuchsia-200',
  cutoff: 'bg-white ring-white',
  projection: 'bg-indigo-200 ring-indigo-200',
  endpoint: 'bg-slate-200 ring-slate-200',
};

function geometry(lines: Line[], hasProjection: boolean, endpointCount: number) {
  const all = lines.flatMap((l) => l.points.map((p) => p.y));
  const min = Math.min(...all, 0);
  const max = Math.max(...all, 0);
  const span = max - min || 1;
  const total = Math.max(...lines.map((l) => (l.points.length ? l.points[l.points.length - 1].i : 0)), 1);
  const historyWidth = hasProjection ? 86 : 100;
  const x = (i: number) => (i / total) * historyWidth;
  const y = (v: number) => 34 - ((v - min) / span) * 30;
  const shadeFrom = total - Math.max(0, endpointCount) + 1;
  return { min, max, span, total, historyWidth, x, y, shadeFrom };
}

// 序列可能是降采样月份（库兹涅茨/朱格拉有 1–3 个月空档），节点日期需按“最近点”对齐，否则会静默丢节点
function monthKey(t?: string | null): number | null {
  if (!t) return null;
  const m = /^(\d{4})-(\d{1,2})/.exec(t);
  if (!m) return null;
  return Number(m[1]) * 12 + Number(m[2]) - 1;
}

// 节点全部由产物已有字段推导位置：转折点/断点/截止点按序列时间对齐，投影窗与端点区按索引区间
function buildNodes(layer: Layer, lines: Line[], geo: ReturnType<typeof geometry>): ChartNode[] {
  const nodes: ChartNode[] = [];
  const sampled = (layer.series ?? [])
    .map((row, i) => ({ i, key: monthKey(row.t) }))
    .filter((m): m is { i: number; key: number } => m.key !== null);
  const indexNear = (t?: string | null): number | undefined => {
    const target = monthKey(t);
    if (target === null) return undefined;
    let best: number | undefined;
    let bestDiff = Number.POSITIVE_INFINITY;
    for (const s of sampled) {
      const diff = Math.abs(s.key - target);
      if (diff < bestDiff) {
        bestDiff = diff;
        best = s.i;
      }
    }
    return bestDiff <= 3 ? best : undefined;
  };
  const yByIdx = new Map<number, number>();
  (lines[0]?.points ?? []).forEach((p) => yByIdx.set(p.i, p.y));

  const baseRows: Array<[string, string]> = [];
  if (layer.phase) baseRows.push(['该层当前相位', PHASE_LABEL[layer.phase] ?? layer.phase]);
  if (layer.as_of_period) baseRows.push(['数据截止', layer.as_of_period]);

  (layer.turning_points ?? []).forEach((tp) => {
    if (!tp.t) return;
    const idx = indexNear(tp.t);
    if (typeof idx !== 'number') return;
    const rows: Array<[string, string]> = [
      ['类型', TURN_LABEL[tp.type ?? ''] ?? tp.type ?? '转折点'],
      ['时间', tp.t],
      ['判定口径', '事后机械识别（Bry-Boschan；端点期做降级处理）'],
    ];
    if (layer.mean_cycle_years !== null) {
      rows.push([
        '该层均长',
        `${layer.mean_cycle_years}y${layer.n_cycles !== null ? ` · ${layer.n_cycles} 轮` : ''}`,
      ]);
    }
    if (tp.t === layer.turning_point && layer.months_since_turn !== null) {
      rows.push(['转折后', `${layer.months_since_turn} 月`]);
    }
    rows.push(...baseRows);
    nodes.push({
      id: `turn-${tp.t}`,
      kind: 'turn',
      label: tp.type === 'peak' ? '峰值转折点' : '谷值转折点',
      date: tp.t,
      shape: 'dot',
      leftPct: geo.x(idx),
      yPct: (geo.y(yByIdx.get(idx) ?? 0) / 40) * 100,
      rows,
      note: '转折点属事后识别，实时判定必然滞后；本图只标注位置，不据此推断未来相位。',
    });
  });

  (layer.structural_break ?? []).forEach((d) => {
    const idx = indexNear(d);
    if (typeof idx !== 'number') return;
    nodes.push({
      id: `break-${d}`,
      kind: 'break',
      label: '结构性断点',
      date: d,
      shape: 'line',
      leftPct: geo.x(idx),
      rows: [['类型', '结构性断点（产物标注）'], ['时间', d], ...baseRows],
      note: '断点前后序列不可直接比较；产物只做标注，不重算、不据此推断相位。',
    });
  });

  const cutoffIdx = indexNear(layer.as_of_period);
  if (typeof cutoffIdx === 'number') {
    const rows: Array<[string, string]> = [['数据截止', layer.as_of_period as string]];
    if (layer.data_lag_months !== null) rows.push(['数据滞后', `${layer.data_lag_months} 月`]);
    if (typeof layer.endpoint_low_conf_periods === 'number') {
      rows.push(['端点低置信期数', `${layer.endpoint_low_conf_periods} 期`]);
    }
    if (typeof layer.confirmed === 'boolean') {
      rows.push(['相位确认', layer.confirmed ? '已确认' : '未确认（实时判定）']);
    }
    nodes.push({
      id: 'cutoff',
      kind: 'cutoff',
      label: '数据截止点',
      date: layer.as_of_period as string,
      shape: 'line',
      leftPct: geo.x(cutoffIdx),
      rows,
      note: '截止点右侧为不可得区间：不补造、不外推数值。',
    });
  }

  const projWindow = layer.projection?.window ?? [];
  if (projWindow.length === 2) {
    const rows: Array<[string, string]> = [['窗口', `${projWindow[0]} ~ ${projWindow[1]}`]];
    if (layer.projection?.method) rows.push(['方法', layer.projection.method]);
    if (layer.projection?.anchor) rows.push(['锚点', layer.projection.anchor]);
    rows.push(['计权', layer.projection?.counts_weight === false ? '不计权（counts_weight=false）' : '见产物口径']);
    rows.push(...baseRows);
    nodes.push({
      id: 'projection',
      kind: 'projection',
      label: '投影时间窗',
      date: `${projWindow[0]} ~ ${projWindow[1]}`,
      shape: 'band',
      leftPct: geo.historyWidth,
      widthPct: 100 - geo.historyWidth,
      rows,
      note: layer.projection?.note ?? '仅时间窗口，不含价格、不计权。',
    });
  }

  if (layer.endpoint_low_conf && geo.shadeFrom > 0 && geo.shadeFrom < geo.total) {
    const n = typeof layer.endpoint_low_conf_periods === 'number' ? layer.endpoint_low_conf_periods : 6;
    nodes.push({
      id: 'endpoint',
      kind: 'endpoint',
      label: '端点低置信区',
      date: `末端 ${n} 期`,
      shape: 'band',
      leftPct: geo.x(geo.shadeFrom),
      widthPct: Math.max(0, geo.historyWidth - geo.x(geo.shadeFrom)),
      rows: [
        ['范围', `末端 ${n} 期`],
        ['原因', 'CF 带通滤波端点必然偏差'],
        ['处置', '相位降级为 undetermined_endpoint（端点未定）'],
        ...baseRows,
      ],
      note: '端点区不用于判定相位翻转，等后续数据回填后再确认。',
    });
  }

  return nodes;
}

function MacroChart({
  lines,
  nodes,
  selectedId,
  onSelect,
  endpointCount,
  hasProjection,
}: {
  lines: Line[];
  nodes: ChartNode[];
  selectedId: string | null;
  onSelect: (node: ChartNode | null) => void;
  endpointCount: number;
  hasProjection: boolean;
}) {
  const geo = geometry(lines, hasProjection, endpointCount);

  return (
    <div className="relative">
      <svg viewBox="0 0 100 40" preserveAspectRatio="none" className="h-14 w-full">
        {hasProjection && (
          <rect
            x={geo.historyWidth}
            y={0}
            width={100 - geo.historyWidth}
            height={40}
            className="fill-indigo-500/10 stroke-indigo-400/40"
            strokeDasharray="2 2"
            strokeWidth={0.5}
          />
        )}
        {endpointCount > 0 && geo.shadeFrom > 0 && geo.shadeFrom < geo.total && (
          <rect
            x={geo.x(geo.shadeFrom)}
            y={0}
            width={Math.max(0, geo.historyWidth - geo.x(geo.shadeFrom))}
            height={40}
            className="fill-slate-400/10"
          />
        )}
        <line
          x1={0}
          y1={geo.y(0)}
          x2={geo.historyWidth}
          y2={geo.y(0)}
          className="stroke-slate-600/50"
          strokeDasharray="2 2"
          strokeWidth={0.5}
        />
        {nodes
          .filter((n) => n.kind === 'turn')
          .map((n) => (
            <line
              key={`tl-${n.id}`}
              x1={n.leftPct}
              y1={0}
              x2={n.leftPct}
              y2={40}
              className="stroke-sky-400/40"
              strokeDasharray="1 2"
              strokeWidth={0.5}
            />
          ))}
        {nodes
          .filter((n) => n.kind === 'break')
          .map((n) => (
            <line
              key={`bl-${n.id}`}
              x1={n.leftPct}
              y1={0}
              x2={n.leftPct}
              y2={40}
              className="stroke-fuchsia-400/70"
              strokeDasharray="2 1.5"
              strokeWidth={0.6}
            />
          ))}
        {nodes
          .filter((n) => n.kind === 'cutoff')
          .map((n) => (
            <line
              key={`cl-${n.id}`}
              x1={n.leftPct}
              y1={0}
              x2={n.leftPct}
              y2={40}
              className="stroke-slate-300/70"
              strokeDasharray="1 1.5"
              strokeWidth={0.6}
            />
          ))}
        {lines.map((line, idx) => (
          <polyline
            key={`l-${idx}`}
            fill="none"
            strokeWidth={1.1}
            strokeDasharray={line.dashed ? '2 1.5' : undefined}
            className={line.color}
            points={line.points.map((p) => `${geo.x(p.i)},${geo.y(p.y)}`).join(' ')}
          />
        ))}
      </svg>

      <div className="absolute inset-0">
        {nodes.map((node) => {
          const active = selectedId === node.id;
          const shared = `pointer-events-auto absolute focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-400/70 ${
            active ? 'ring-1 ring-sky-400/60 bg-sky-400/10' : 'hover:bg-slate-300/10'
          }`;
          if (node.shape === 'band') {
            return (
              <button
                key={node.id}
                type="button"
                onClick={() => onSelect(active ? null : node)}
                aria-pressed={active}
                aria-label={`${node.label} ${node.date}`}
                title={`${node.label} ${node.date}`}
                className={`${shared} inset-y-0 rounded-sm`}
                style={{ left: `${node.leftPct}%`, width: `${node.widthPct ?? 4}%` }}
              />
            );
          }
          if (node.shape === 'line') {
            return (
              <button
                key={node.id}
                type="button"
                onClick={() => onSelect(active ? null : node)}
                aria-pressed={active}
                aria-label={`${node.label} ${node.date}`}
                title={`${node.label} ${node.date}`}
                className={`${shared} inset-y-0 w-3 -translate-x-1/2 rounded-sm`}
                style={{ left: `${node.leftPct}%` }}
              >
                <span
                  className={`mx-auto block h-3 w-0.5 rounded-full ${DOT_STYLE[node.kind]} ${
                    active ? 'opacity-100' : 'opacity-70'
                  }`}
                />
              </button>
            );
          }
          return (
            <button
              key={node.id}
              type="button"
              onClick={() => onSelect(active ? null : node)}
              aria-pressed={active}
              aria-label={`${node.label} ${node.date}`}
              title={`${node.label} ${node.date}`}
              className={`${shared} flex h-4 w-4 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full`}
              style={{ left: `${node.leftPct}%`, top: `${node.yPct ?? 50}%` }}
            >
              <span
                className={`block h-1.5 w-1.5 rotate-45 ring-1 ${
                  active ? SELECTED_DOT_STYLE[node.kind] : DOT_STYLE[node.kind]
                }`}
              />
            </button>
          );
        })}
      </div>
    </div>
  );
}

/** 曲线卡 4 格指标（实测/期望/偏差/相位位置）；缺失一律「—」，不补造 */
export function DevCell({ k, v, warm }: { k: string; v: string; warm?: boolean }) {
  return (
    <div className="rounded border border-slate-800 bg-slate-900/60 px-2 py-1">
      <div className="text-[9px] text-slate-500">{k}</div>
      <div className={`mt-0.5 font-mono text-[11px] ${warm ? 'text-amber-300' : 'text-slate-200'}`}>{v}</div>
    </div>
  );
}

function NodeDetail({ node, onClose }: { node: ChartNode; onClose: () => void }) {
  return (
    <div className="mt-1.5 rounded border border-sky-500/30 bg-sky-500/5 px-2.5 py-1.5">
      <div className="flex items-start justify-between gap-2">
        <div className="text-[10.5px] font-semibold text-sky-200">
          {node.label}
          <span className="ml-1.5 font-mono text-[9.5px] font-normal text-sky-300/80">{node.date}</span>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="关闭节点详情"
          className="shrink-0 rounded border border-slate-700 px-1 text-[10px] leading-4 text-slate-400 hover:border-slate-500 hover:text-slate-200"
        >
          ×
        </button>
      </div>
      <dl className="mt-1 grid grid-cols-1 gap-x-3 gap-y-0.5 text-[9.5px] sm:grid-cols-2">
        {node.rows.map(([k, v]) => (
          <div key={k} className="flex gap-1.5">
            <dt className="shrink-0 text-slate-500">{k}</dt>
            <dd className="text-slate-300">{v}</dd>
          </div>
        ))}
      </dl>
      {node.note && <p className="mt-1 text-[9px] leading-relaxed text-slate-500">{node.note}</p>}
    </div>
  );
}

function LayerCard({
  title,
  subtitle,
  layer,
  expectedYears,
  deviationPct,
  phaseDeg,
  phaseHalf,
  footnote,
  children,
}: {
  title: string;
  subtitle: string;
  layer: Layer;
  /** nesting.violations 匹配本层（未违例 → null，「—」不补造） */
  expectedYears: number | null;
  deviationPct: number | null;
  /** nesting_view.layers[].phase_deg（缺失 → null） */
  phaseDeg: number | null;
  phaseHalf: 'first' | 'second' | null;
  footnote?: string;
  children?: ReactNode;
}) {
  const [selected, setSelected] = useState<ChartNode | null>(null);

  useEffect(() => {
    if (!selected) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setSelected(null);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [selected]);

  const rows = layer.series ?? [];
  const lines: Line[] =
    layer.series_name === 'BUSINV'
      ? [
          {
            points: rows
              .map((row, i) => ({ i, y: row.inventory_yoy }))
              .filter((p): p is { i: number; y: number } => typeof p.y === 'number'),
            color: 'stroke-slate-200',
          },
          {
            points: rows
              .map((row, i) => ({ i, y: row.sales_yoy }))
              .filter((p): p is { i: number; y: number } => typeof p.y === 'number'),
            color: 'stroke-indigo-400',
            dashed: true,
          },
        ]
      : [
          {
            points: rows
              .map((row, i) => ({ i, y: row.v }))
              .filter((p): p is { i: number; y: number } => typeof p.y === 'number'),
            color: 'stroke-slate-200',
          },
        ];

  const hasSeries = lines.some((l) => l.points.length >= 2);
  const endpointCount = layer.endpoint_low_conf ? 6 : 0;
  const hasProjection = Boolean(layer.projection?.window?.length);
  const nodes = hasSeries ? buildNodes(layer, lines, geometry(lines, hasProjection, endpointCount)) : [];
  const missing = !layer.phase && !rows.length;

  return (
    <div className="rounded-lg border border-slate-800 bg-slate-900/40 p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[11.5px] font-semibold text-slate-200">{title}</span>
        <span className="text-[9.5px] text-slate-600">{subtitle}</span>
        {layer.phase ? (
          <span
            className={`rounded border px-1.5 py-0.5 text-[9.5px] ${
              PHASE_STYLE[layer.phase] ?? 'border-slate-700 bg-slate-800/60 text-slate-300'
            }`}
          >
            {PHASE_LABEL[layer.phase] ?? layer.phase}
          </span>
        ) : (
          <span className="rounded border border-slate-700 bg-slate-800/60 px-1.5 py-0.5 text-[9.5px] text-slate-500">
            {missing ? '未接入' : '相位未定'}
          </span>
        )}
        <span
          className={`rounded border px-1.5 py-0.5 text-[9.5px] ${
            phaseHalf === 'second'
              ? 'border-amber-500/40 bg-amber-500/10 text-amber-300'
              : phaseHalf === 'first'
                ? 'border-indigo-400/40 bg-indigo-500/10 text-indigo-300'
                : 'border-slate-700 bg-slate-800/60 text-slate-500'
          }`}
        >
          {phaseHalf === 'second' ? '后半' : phaseHalf === 'first' ? '前半' : '半段未定'}
        </span>
        <span className="ml-auto rounded border border-slate-600/60 bg-slate-700/30 px-1.5 py-0.5 text-[9.5px] text-slate-400">
          方向恒 null · 不计权
        </span>
        <span
          className={`rounded border px-1.5 py-0.5 text-[9.5px] ${
            layer.gate === 'ok'
              ? 'border-emerald-600/40 bg-emerald-600/10 text-emerald-300'
              : 'border-amber-600/40 bg-amber-600/10 text-amber-300'
          }`}
        >
          {GATE_LABEL[layer.gate] ?? layer.gate}
        </span>
        {layer.counts_weight === false && (
          <span className="rounded border border-slate-600/60 bg-slate-700/30 px-1.5 py-0.5 text-[9.5px] text-slate-400">
            影子 · 不计权
          </span>
        )}
        {layer.endpoint_low_conf && (
          <span className="rounded border border-slate-700 bg-slate-800/50 px-1.5 py-0.5 text-[9.5px] text-slate-500">
            末端低置信（端点）
          </span>
        )}
        {layer.projection?.window && layer.projection.window.length === 2 && (
          <span className="rounded border border-indigo-500/35 bg-indigo-500/10 px-1.5 py-0.5 text-[9.5px] text-indigo-300">
            投影 {layer.projection.window[0]} ~ {layer.projection.window[1]}（时间窗·不计权）
          </span>
        )}
        {nodes.length > 0 && (
          <span className="rounded border border-sky-500/25 bg-sky-500/5 px-1.5 py-0.5 text-[9.5px] text-sky-300/90">
            {nodes.length} 个节点 · 点击查看
          </span>
        )}
      </div>

      {hasSeries ? (
        <div className="mt-2 rounded border border-slate-800 bg-[#0b1422] px-1 py-1">
          <MacroChart
            lines={lines}
            nodes={nodes}
            selectedId={selected?.id ?? null}
            onSelect={setSelected}
            endpointCount={endpointCount}
            hasProjection={hasProjection}
          />
        </div>
      ) : (
        <div className="mt-2 flex h-14 items-center justify-center rounded border border-dashed border-slate-800 bg-[#0b1422] text-[10px] text-slate-600">
          {layer.degraded ? `降级：${layer.degraded}` : '产物未提供序列（不补造）'}
        </div>
      )}

      {selected && <NodeDetail node={selected} onClose={() => setSelected(null)} />}

      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[9px] text-slate-500">
        {layer.series_name === 'BUSINV' ? (
          <>
            <span>实线=库存同比</span>
            <span>虚线=销售同比（BUSINV/ISRATIO，≈营收）</span>
            <span>右端淡紫带=相位窗口（不计权）</span>
          </>
        ) : (
          <>
            <span>实线=周期分量（CF 带通）</span>
            <span className="text-sky-400/80">◆ 转折点</span>
            <span>右端淡紫带=下一转折时间窗（不计权）</span>
          </>
        )}
        <span className="text-fuchsia-400/80">│ 结构性断点</span>
        <span className="text-slate-300/80">┆ 数据截止</span>
        <span>▭ 投影窗 / 端点区</span>
        {layer.endpoint_low_conf && <span>末端灰底=低置信（端点）</span>}
      </div>

      <div className="mt-2 grid grid-cols-2 gap-1.5 sm:grid-cols-4">
        <DevCell
          k="实测均长"
          v={layer.mean_cycle_years !== null ? `${layer.mean_cycle_years.toFixed(2)} 年` : '—'}
        />
        <DevCell k="期望均长" v={expectedYears !== null ? `${expectedYears.toFixed(2)} 年` : '—'} />
        <DevCell
          k="偏差"
          v={deviationPct !== null ? `${deviationPct >= 0 ? '+' : ''}${deviationPct.toFixed(1)}%` : '—'}
          warm={deviationPct !== null && Math.abs(deviationPct) > 20}
        />
        <DevCell k="相位位置" v={phaseDeg !== null ? `${phaseDeg.toFixed(1)}°` : '—'} />
      </div>

      <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[9.5px] text-slate-600">
        {layer.n_cycles !== null && <span className="font-mono">轮次 {layer.n_cycles}</span>}
        {layer.mean_cycle_years !== null && (
          <span className="font-mono">均长 {layer.mean_cycle_years}y</span>
        )}
        {layer.months_since_turn !== null && (
          <span className="font-mono">转折后 {layer.months_since_turn} 月</span>
        )}
        {layer.as_of_period && <span className="font-mono">数据截止 {layer.as_of_period}</span>}
        {layer.phase_since && <span className="font-mono">相位自 {layer.phase_since}</span>}
        {layer.data_lag_months !== null && <span className="font-mono">滞后 {layer.data_lag_months} 月</span>}
        {layer.band_years.length === 2 && (
          <span className="font-mono">
            带通 {layer.band_years[0]}–{layer.band_years[1]}y
          </span>
        )}
        {footnote && <span>{footnote}</span>}
      </div>
      {children}
    </div>
  );
}

function GrayCard({ title, reason }: { title: string; reason: string }) {
  return (
    <div className="rounded-lg border border-slate-800 bg-slate-900/40 p-3">
      <div className="flex items-center justify-between">
        <span className="text-[11.5px] font-semibold text-slate-300">{title}</span>
        <span className="text-[9.5px] text-slate-600">未接入</span>
      </div>
      <div className="mt-2 flex h-14 items-center justify-center rounded border border-dashed border-slate-800 bg-[#0b1422] text-[10px] text-slate-600">
        {reason}
      </div>
    </div>
  );
}

export function CycleMacroRows({ kitchinExtra }: { kitchinExtra?: ReactNode } = {}) {
  const query = useQuery({
    queryKey: queryKey('theory', 'cycle'),
    queryFn: async (): Promise<TheoryCycleResponse> => {
      const res = await fetch('/api/cycle/theory', { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return (await res.json()) as TheoryCycleResponse;
    },
    staleTime: queryStaleTime('theory'),
    retry: false,
  });

  const data = query.data?.success ? query.data.data : undefined;
  if (!data) {
    return (
      <div className="grid gap-2.5 sm:grid-cols-2">
        <GrayCard title="库兹涅茨 / 地产（15–25y）" reason="40 P1b 产物不可用（fail-open，不补造）" />
        <GrayCard title="朱格拉（7–11y）" reason="40 P1b 产物不可用（fail-open，不补造）" />
        <GrayCard title="基钦 / 库存（3–5y）" reason="40 P1b 产物不可用（fail-open，不补造）" />
      </div>
    );
  }

  const violations = data.nesting.violations ?? [];
  const nestingLayers = data.nesting_view?.layers ?? [];
  // 期望均长 / 偏差只在违例层有值（产物口径），其余层显「—」；相位位置来自 nesting_view，缺失同样显「—」
  const meta = (key: 'kuznets' | 'juglar' | 'kitchin') => {
    const violated = violations.find((item) => item.layer === key);
    const nested = nestingLayers.find((item) => item.cycle === key);
    return {
      expectedYears: typeof violated?.expected_cycle_years === 'number' ? violated.expected_cycle_years : null,
      deviationPct: typeof violated?.deviation_pct === 'number' ? violated.deviation_pct : null,
      phaseDeg: typeof nested?.phase_deg === 'number' ? nested.phase_deg : null,
      phaseHalf: nested?.phase_half ?? null,
    };
  };

  return (
    <div className="space-y-2.5">
      <LayerCard
        title="库兹涅茨 / 地产（15–25y）"
        subtitle="HOUST 新屋开工 · CF 带通 + Bry-Boschan"
        layer={data.cycles.kuznets}
        {...meta('kuznets')}
        footnote="phase_prior（条件）"
      />
      <LayerCard
        title="朱格拉（7–11y）"
        subtitle="GPDI 私人国内投资 · CF 带通 + Bry-Boschan"
        layer={data.cycles.juglar}
        {...meta('juglar')}
        footnote="GPDI 为总量代理"
      />
      <LayerCard
        title="基钦 / 库存（3–5y）"
        subtitle="BUSINV 库存同比（实线）vs 销售同比（虚线，销售 = BUSINV/ISRATIO）"
        layer={data.cycles.kitchin}
        {...meta('kitchin')}
        footnote="四阶段仅影子记录；解禁需增量检验三项同时满足"
      >
        {kitchinExtra && (
          <div className="mt-2.5 border-l-2 border-slate-700 pl-2.5">
            <div className="mb-1 text-[9px] text-slate-500">└ 基钦分支 · 4 年减半（子分支，不独立成卡）</div>
            {kitchinExtra}
          </div>
        )}
      </LayerCard>
      <div className="rounded border border-slate-800 bg-slate-900/30 px-2.5 py-1.5 text-[9.5px] text-slate-500">
        <span className="font-mono">{data.nesting.ratio ?? '1:3:6:18'}</span> 一致性：
        {data.nesting.consistent === false ? (
          <span className="text-amber-300">
            {(data.nesting.violations ?? [])
              .map((v) => `${v.layer} 实测 ${v.mean_cycle_years}y / 期望 ${v.expected_cycle_years}y（偏差 ${v.deviation_pct}%）`)
              .join('；') || '违例'}
          </span>
        ) : (
          <span className="text-emerald-300">无违例</span>
        )}
        <span className="ml-2 text-slate-600">比例仅作校验，不作相位推断</span>
      </div>

      <div className="text-[9.5px] leading-relaxed text-slate-600">
        产物 {data.generated_at?.slice(0, 19).replace('T', ' ') ?? '—'} · 契约 v
        {data.contract_version ?? '—'} · 数据截止 {data.data_cutoff ?? '—'}。{data.direction_policy ?? '不含方向量'}
      </div>
    </div>
  );
}

export default CycleMacroRows;
