'use client';

// 理论周期 · 宏观三周期曲线（P3）
// 数据源：/api/cycle/theory → 40/theory_cycle.json（P1b 引擎，62 契约口径）
// 红线：零统计重算 / 零相位推断 / 不画目标价；产物缺失或降级 → 灰显不补造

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
  endpoint_low_conf: boolean;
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
  };
}
interface Line {
  points: Array<{ i: number; y: number }>;
  color: string;
  dashed?: boolean;
}

function MiniChart({
  lines,
  markers,
  endpointCount,
  hasProjection,
}: {
  lines: Line[];
  markers: number[];
  endpointCount: number;
  hasProjection: boolean;
}) {
  const all = lines.flatMap((l) => l.points.map((p) => p.y));
  if (all.length < 2) return null;
  const min = Math.min(...all, 0);
  const max = Math.max(...all, 0);
  const span = max - min || 1;
  const total = Math.max(...lines.map((l) => (l.points.length ? l.points[l.points.length - 1].i : 0)), 1);
  const historyWidth = hasProjection ? 86 : 100;
  const x = (i: number) => (i / total) * historyWidth;
  const y = (v: number) => 34 - ((v - min) / span) * 30;
  const shadeFrom = total - Math.max(0, endpointCount) + 1;

  return (
    <svg viewBox="0 0 100 40" preserveAspectRatio="none" className="h-14 w-full">
      {hasProjection && (
        <rect
          x={historyWidth}
          y={0}
          width={100 - historyWidth}
          height={40}
          className="fill-indigo-500/10 stroke-indigo-400/40"
          strokeDasharray="2 2"
          strokeWidth={0.5}
        />
      )}
      {endpointCount > 0 && shadeFrom > 0 && shadeFrom < total && (
        <rect
          x={x(shadeFrom)}
          y={0}
          width={Math.max(0, historyWidth - x(shadeFrom))}
          height={40}
          className="fill-slate-400/10"
        />
      )}
      <line x1={0} y1={y(0)} x2={historyWidth} y2={y(0)} className="stroke-slate-600/50" strokeDasharray="2 2" strokeWidth={0.5} />
      {markers.map((i) => (
        <line key={`m-${i}`} x1={x(i)} y1={0} x2={x(i)} y2={40} className="stroke-sky-400/40" strokeDasharray="1 2" strokeWidth={0.5} />
      ))}
      {lines.map((line, idx) => (
        <polyline
          key={`l-${idx}`}
          fill="none"
          strokeWidth={1.1}
          strokeDasharray={line.dashed ? '2 1.5' : undefined}
          className={line.color}
          points={line.points.map((p) => `${x(p.i)},${y(p.y)}`).join(' ')}
        />
      ))}
    </svg>
  );
}

function LayerCard({
  title,
  subtitle,
  layer,
  footnote,
}: {
  title: string;
  subtitle: string;
  layer: Layer;
  footnote?: string;
}) {
  const rows = layer.series ?? [];
  const indexOf = new Map<string, number>();
  rows.forEach((row, i) => {
    if (row.t) indexOf.set(row.t, i);
  });
  const markers = (layer.turning_points ?? [])
    .map((tp) => (tp.t ? indexOf.get(tp.t) : undefined))
    .filter((i): i is number => typeof i === 'number');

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
      </div>

      {lines.some((l) => l.points.length >= 2) ? (
        <div className="mt-2 rounded border border-slate-800 bg-[#0b1422] px-1 py-1">
          <MiniChart
            lines={lines}
            markers={markers}
            endpointCount={layer.endpoint_low_conf ? 6 : 0}
            hasProjection={Boolean(layer.projection?.window?.length)}
          />
        </div>
      ) : (
        <div className="mt-2 flex h-14 items-center justify-center rounded border border-dashed border-slate-800 bg-[#0b1422] text-[10px] text-slate-600">
          {layer.degraded ? `降级：${layer.degraded}` : '产物未提供序列（不补造）'}
        </div>
      )}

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
            <span>竖虚线=算法转折点</span>
            <span>右端淡紫带=下一转折时间窗（不计权）</span>
          </>
        )}
        {layer.endpoint_low_conf && <span>末端灰底=低置信（端点）</span>}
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

export function CycleMacroRows() {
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

  return (
    <div className="space-y-2.5">
      <LayerCard
        title="库兹涅茨 / 地产（15–25y）"
        subtitle="HOUST 新屋开工 · CF 带通 + Bry-Boschan"
        layer={data.cycles.kuznets}
        footnote="phase_prior（条件）"
      />
      <LayerCard
        title="朱格拉（7–11y）"
        subtitle="GPDI 私人国内投资 · CF 带通 + Bry-Boschan"
        layer={data.cycles.juglar}
        footnote="GPDI 为总量代理"
      />
      <LayerCard
        title="基钦 / 库存（3–5y）"
        subtitle="BUSINV 库存同比（实线）vs 销售同比（虚线，销售 = BUSINV/ISRATIO）"
        layer={data.cycles.kitchin}
        footnote="四阶段仅影子记录；解禁需增量检验三项同时满足"
      />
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
