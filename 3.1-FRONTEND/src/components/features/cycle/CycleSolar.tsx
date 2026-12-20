'use client';

// 周期工作台 · 太阳黑子（N4）
// 子页 A：真实数据 · 周期与预测（A0 / A1–A4）
// 子页 B：与经济四周期对比（C1–C4）
// 红线：只展示科学观测与官方预测对照；不叠加资产价格/经济数值序列；方向恒 null、不计权

import type { ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { queryKey, queryStaleTime } from '@/lib/query-keys';
import { useSolarCycle } from './useSolarCycle';
import { useTheoryCycle } from './useTheoryCycle';
import type { SolarCycleRow, SolarPoint, SolarResult, SolarView } from '@/lib/cycle-solar';

const DISCLAIMER = [
  '本板块只展示太阳活动的科学观测与官方预测对照。',
  '太阳活动与任何经济/资产周期无已证因果关系（太阳强迫 0.05–0.06 W/m² vs 人为 2.3–2.7 W/m²），',
  '本板块不参与计权、不进任何门禁、不产生方向判断。',
  '对比子页的四组预注册检验不改变上述结论：检验结果只用于证伪，不构成任何关联主张。',
];

const FORECAST_COPY = [
  '2019 年 NOAA/NASA/ISES 专家组预测 SC25 峰值 115（区间 105–125）。',
  '实测峰值 2024-10 达 160.9，高于点估计 39.9%、超出区间上限 28.7%。',
  '—— 周期预测可以给出明确区间，也可以被实测打穿；这是周期研究必须面对的基线。',
];

const LAYER_LABEL: Record<string, string> = {
  kondratieff: '康波',
  kuznets: '库兹涅茨',
  juglar: '朱格拉',
  kitchin: '基钦',
  kitchin_inventory: '库存',
};

const ASTRO_LABEL: Record<string, string> = {
  solar_long_period: '太阳活动长周期',
  hale_polarity: 'Hale（22y）',
  schwabe: 'Schwabe（11y）',
  enso_oni: 'ENSO（ONI）',
};

const VERDICT_LABEL: Record<string, string> = {
  candidate: '候选假设 · 待复现',
  no_robust_evidence: '无稳健证据',
  insufficient_n: '样本不足',
  not_run: '未运行',
};

const VERDICT_STYLE: Record<string, string> = {
  candidate: 'border-amber-500/40 bg-amber-500/10 text-amber-300',
  no_robust_evidence: 'border-slate-600/60 bg-slate-700/20 text-slate-300',
  insufficient_n: 'border-slate-700 bg-slate-800/30 text-slate-400',
  not_run: 'border-dashed border-slate-700 text-slate-500',
};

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

function Badge({ verdict }: { verdict: string | null }) {
  const key = verdict ?? 'not_run';
  return (
    <span className={`rounded-full border px-1.5 py-0.5 text-[9.5px] ${VERDICT_STYLE[key] ?? VERDICT_STYLE.not_run}`}>
      {VERDICT_LABEL[key] ?? key}
    </span>
  );
}

function yearOf(month: string): number {
  return Number(month.slice(0, 4)) + (Number(month.slice(5, 7)) - 1) / 12;
}

/** 纯渲染：按年份线性映射横轴（AC17：禁止周期长度归一化） */
function SsnChart({ points, minima, prelimFrom }: { points: SolarPoint[]; minima: SolarView['grand_minima']; prelimFrom: string | null }) {
  if (points.length < 2) return <p className="text-[11px] text-slate-500">序列未就绪</p>;
  const width = 1000;
  const height = 220;
  const left = 44;
  const right = 12;
  const top = 12;
  const bottom = 30;
  const years = points.map((p) => yearOf(p.t));
  const minYear = Math.min(...years);
  const maxYear = Math.max(...years);
  const maxV = Math.max(1, ...points.map((p) => p.v));
  const x = (month: string) => left + ((yearOf(month) - minYear) / Math.max(1e-9, maxYear - minYear)) * (width - left - right);
  const y = (v: number) => top + (1 - v / (maxV * 1.05)) * (height - top - bottom);
  const polyline = points.map((p) => `${x(p.t).toFixed(1)},${y(p.v).toFixed(1)}`).join(' ');
  const peak = points.reduce((best, p) => (p.v > best.v ? p : best), points[0]);
  const prelimX = prelimFrom ? x(prelimFrom) : null;
  const ticks = [minYear, minYear + (maxYear - minYear) / 4, minYear + (maxYear - minYear) / 2, minYear + ((maxYear - minYear) * 3) / 4, maxYear];

  return (
    <svg viewBox={`0 0 ${width} ${height}`} className="w-full" role="img" aria-label="太阳黑子 13 月平滑月均 SSN 长序列">
      {minima.map((g) => {
        if (g.from == null || g.to == null) return null;
        const x1 = left + ((g.from - minYear) / Math.max(1e-9, maxYear - minYear)) * (width - left - right);
        const x2 = left + ((g.to - minYear) / Math.max(1e-9, maxYear - minYear)) * (width - left - right);
        if (x2 < left || x1 > width - right) return null;
        return (
          <g key={`${g.name}-${g.from}`}>
            <rect x={Math.max(left, x1)} y={top} width={Math.max(0, Math.min(width - right, x2) - Math.max(left, x1))} height={height - top - bottom} fill="rgba(148,163,184,0.10)" />
            <text x={Math.max(left, x1) + 3} y={top + 12} fontSize="9" fill="#94a3b8">
              {g.name}
            </text>
          </g>
        );
      })}
      {prelimX != null ? (
        <rect x={prelimX} y={top} width={Math.max(0, width - right - prelimX)} height={height - top - bottom} fill="rgba(148,163,184,0.14)" />
      ) : null}
      <line x1={left} y1={height - bottom} x2={width - right} y2={height - bottom} stroke="#334155" strokeWidth="1" />
      <line x1={left} y1={top} x2={left} y2={height - bottom} stroke="#334155" strokeWidth="1" />
      <polyline points={polyline} fill="none" stroke="#f59e0b" strokeWidth="1.4" strokeLinejoin="round" />
      <circle cx={x(peak.t)} cy={y(peak.v)} r="3.2" fill="#f59e0b" />
      <text x={Math.min(width - right - 70, x(peak.t) + 6)} y={y(peak.v) - 6} fontSize="9.5" fill="#fcd34d">
        {peak.t.slice(0, 4)} {peak.v.toFixed(1)}
      </text>
      <text x={4} y={top + 8} fontSize="9" fill="#64748b">
        {Math.round(maxV)}
      </text>
      <text x={10} y={height - bottom} fontSize="9" fill="#64748b">
        0
      </text>
      {ticks.map((tick) => (
        <text key={tick} x={x(`${Math.floor(tick)}-01`)} y={height - 10} fontSize="9" fill="#64748b">
          {Math.floor(tick)}
        </text>
      ))}
      <text x={width - right - 58} y={top + 10} fontSize="9" fill="#94a3b8">
        preliminary
      </text>
    </svg>
  );
}

function CyclesTable({ cycles }: { cycles: SolarCycleRow[] }) {
  const rows = cycles.slice(-8);
  if (!rows.length) return <p className="text-[11px] text-slate-500">周次表未就绪</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[720px] text-left text-[11.5px]">
        <thead className="text-[10px] uppercase tracking-wide text-slate-500">
          <tr>
            {['周号', '起', '峰', '峰 SSN', '止', '总长(年)', '升段', '降段', 'disputed'].map((h) => (
              <th key={h} className="py-1.5 pr-3 font-medium">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-800/70">
          {rows.map((c) => (
            <tr key={c.number ?? `${c.start}`}>
              <td className="py-1.5 pr-3 font-mono text-slate-300">SC{c.number ?? '—'}</td>
              <td className="py-1.5 pr-3 text-slate-400">{c.start ?? '—'}</td>
              <td className="py-1.5 pr-3 text-slate-400">{c.peak ?? '—'}</td>
              <td className="py-1.5 pr-3 font-mono text-amber-300">{c.peak_ssn ?? '—'}</td>
              <td className="py-1.5 pr-3 text-slate-400">{c.end ?? '—'}</td>
              <td className="py-1.5 pr-3 font-mono text-slate-400">{c.length_years ?? '—'}</td>
              <td className="py-1.5 pr-3 font-mono text-slate-400">{c.rise_years ?? '—'}</td>
              <td className="py-1.5 pr-3 font-mono text-slate-400">{c.decline_years ?? '—'}</td>
              <td className="py-1.5">
                {c.disputed === null ? '—' : c.disputed ? <span className="text-amber-300">需核</span> : <span className="text-emerald-300">false</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ForecastPanel({ solar }: { solar: SolarView }) {
  const fc = solar.forecast_check;
  if (!fc || fc.predicted_peak == null || fc.observed_peak == null) {
    return <p className="text-[11px] text-slate-500">预测对照未就绪</p>;
  }
  const low = fc.predicted_range[0] ?? fc.predicted_peak;
  const high = fc.predicted_range[1] ?? fc.predicted_peak;
  const maxV = Math.max(fc.observed_peak, high) * 1.2;
  const width = 1000;
  const height = 180;
  const scaleY = (v: number) => height - 40 - (v / maxV) * (height - 70);
  return (
    <div>
      <svg viewBox={`0 0 ${width} ${height}`} className="w-full" role="img" aria-label="SC25 预测区间与实测对照">
        <rect x="60" y={scaleY(high)} width={width - 120} height={Math.max(2, scaleY(low) - scaleY(high))} fill="rgba(100,116,139,0.15)" />
        <line x1="60" y1={scaleY(fc.predicted_peak)} x2={width - 60} y2={scaleY(fc.predicted_peak)} stroke="#64748b" strokeDasharray="6 4" />
        <line x1="60" y1={scaleY(fc.observed_peak)} x2={width - 60} y2={scaleY(fc.observed_peak)} stroke="#fb7185" strokeDasharray="2 3" />
        <circle cx={width - 140} cy={scaleY(fc.observed_peak)} r="4" fill="#fb7185" />
        <text x="66" y={scaleY(high) - 6} fontSize="9.5" fill="#94a3b8">
          预测带 {low}–{high}
        </text>
        <text x="66" y={scaleY(fc.predicted_peak) + 12} fontSize="9.5" fill="#94a3b8">
          点估计 {fc.predicted_peak}
        </text>
        <text x={width - 250} y={scaleY(fc.observed_peak) - 8} fontSize="9.5" fill="#fda4af">
          实测峰值 {fc.observed_peak}（{fc.observed_peak_month ?? '—'}）
        </text>
        <text x="6" y={scaleY(maxV) + 10} fontSize="9" fill="#64748b">
          {Math.round(maxV)}
        </text>
      </svg>
      <div className="mt-2 flex flex-wrap items-center gap-2 text-[10px]">
        <span className="rounded-full border border-rose-500/40 bg-rose-500/10 px-2 py-0.5 text-rose-300">
          {fc.outside_range ? '实测超出预测区间' : '实测位于预测区间内'}
        </span>
        <span className="text-slate-500">
          above_range_pct {fc.above_range_pct ?? '—'}% · deviation_pct {fc.deviation_pct ?? '—'}%
        </span>
      </div>
      <div className="mt-2 space-y-0.5 text-[10.5px] leading-relaxed text-slate-400">
        {FORECAST_COPY.map((line) => (
          <p key={line}>{line}</p>
        ))}
      </div>
    </div>
  );
}

function SourceCards({ solar }: { solar: SolarView }) {
  const hasF107 = solar.series.f107.length > 0;
  const cards = [
    { name: '月均 SSN', tag: solar.series.smoothed.length ? 'P0 · 已采' : '待采', body: 'NOAA SWPC 镜像（SILSO v2.0 月均 + 13 月平滑）', foot: `1749– · 月频 · 末端 preliminary · ${solar.retrieved_at ?? '—'}` },
    { name: 'F10.7 射电流量', tag: hasF107 ? 'P1 · 已采' : 'P1 · 待接', body: 'NOAA SWPC · sfu', foot: '1947– · 日频 → 月均' },
    { name: 'aa 地磁指数', tag: 'P2 · 待接', body: 'GFZ Potsdam · nT', foot: '1868– · 3 小时 → 月均' },
    { name: '官方面板预测', tag: solar.forecast_check ? 'P0 · 已采' : '待采', body: 'NOAA / NASA / ISES 2019 专家组', foot: `SC25 峰值 ${solar.forecast_check?.predicted_peak ?? '—'}（${solar.forecast_check?.predicted_range.join('–') || '—'}）· 静态快照` },
  ];
  return (
    <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
      {cards.map((card) => (
        <div key={card.name} className="rounded-lg border border-slate-800 bg-slate-950/40 p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[11.5px] font-semibold text-slate-200">{card.name}</span>
            <span className="rounded-full border border-slate-700 px-1.5 py-0.5 text-[9px] text-slate-400">{card.tag}</span>
          </div>
          <div className="mt-1 text-[10px] text-slate-400">{card.body}</div>
          <div className="mt-0.5 text-[9.5px] text-slate-500">{card.foot}</div>
        </div>
      ))}
      <p className="col-span-full text-[10px] text-slate-500">
        许可：{solar.license ?? '—'} · 采集顺序：真实观测（SSN）→ 辅助序列（F10.7 / aa）→ 官方预测快照；前端只读产物，不直连上游端点。
      </p>
    </div>
  );
}

function RealPage({ solar }: { solar: SolarView }) {
  const cc = solar.current_cycle;
  return (
    <div className="space-y-3">
      <Card title="免责声明" hint="首屏 · 不可关闭">
        <div className="space-y-0.5 text-[10.5px] leading-relaxed text-amber-200/80">
          {DISCLAIMER.map((line) => (
            <p key={line}>{line}</p>
          ))}
        </div>
      </Card>

      <Card title="数据源 · 优先采集真实科学数据" hint="四字段缺一即 schema 失败">
        <SourceCards solar={solar} />
      </Card>

      <Card title="A1 当前相位卡" hint="solar_cycle.json · direction=null · counts_weight=false">
        {cc ? (
          <>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
              {[
                { k: '当前周', v: `SC${cc.number ?? '—'}` },
                { k: '起算', v: cc.start ?? '—' },
                { k: '峰值月', v: cc.peak_month ?? '—' },
                { k: '距峰月数', v: `${cc.months_since_peak ?? '—'} 个月` },
                { k: '周期进度', v: `${Math.round((cc.cycle_elapsed_ratio ?? 0) * 100)} %` },
                { k: '最新平滑 SSN', v: `${cc.latest_smoothed_ssn ?? '—'} 无量纲` },
              ].map((item) => (
                <div key={item.k} className="rounded-lg border border-slate-800 bg-slate-950/40 p-2.5">
                  <div className="text-[9.5px] text-slate-500">{item.k}</div>
                  <div className="mt-0.5 font-mono text-[12px] text-slate-200">{item.v}</div>
                </div>
              ))}
            </div>
            <p className="mt-2 text-[10px] text-slate-500">
              数据截止 {solar.data_cutoff ?? '—'} · 末端 {solar.preliminary_months ?? 6} 个月 preliminary · 陈旧 &gt; 45 天显示琥珀徽标
              {typeof solar.stale_days === 'number' && solar.stale_days > 45 ? (
                <span className="ml-2 rounded-full border border-amber-500/40 bg-amber-500/10 px-2 py-0.5 text-amber-300">
                  数据陈旧 {solar.stale_days} 天
                </span>
              ) : null}
            </p>
          </>
        ) : (
          <p className="text-[11px] text-slate-500">当前相位未就绪</p>
        )}
      </Card>

      <Card title="A2 真实长序列" hint="13 月平滑月均 SSN · 极小期灰带 · preliminary 底纹">
        <SsnChart points={solar.series.smoothed} minima={solar.grand_minima} prelimFrom={solar.preliminary.from} />
        <p className="mt-1 text-[10px] text-slate-500">真实观测值，非拟合；降采样 ≤600 点且保留极值，不做插值填充。</p>
      </Card>

      <Card title="A3 周次峰谷表" hint="以与 ASWFC 官方比对后的产物为准">
        <CyclesTable cycles={solar.cycles} />
      </Card>

      <Card title="A4 科学预测 vs 实况" hint="2019 面板预测带 105–125 · 点估计 115">
        <ForecastPanel solar={solar} />
      </Card>
    </div>
  );
}

function mappingLength(mapping: SolarView['comparison']['mappings'][number]): string {
  const economic = mapping.economic_years ?? '—';
  if (mapping.period_options.length) {
    return `${economic} ↔ ${mapping.period_options.map((o) => `${o.period_years.join('–')}y`).join(' / ')}`;
  }
  if (mapping.period_years != null) return `${economic} ↔ ${mapping.period_years}y`;
  if (mapping.period_range.length === 2) return `${economic} ↔ ${mapping.period_range.join('–')}y`;
  return `${economic} ↔ —`;
}

function mappingRatio(mapping: SolarView['comparison']['mappings'][number]): string {
  // AC22：长度比直接取产物字段，前端零除法
  if (mapping.period_options.length) {
    return mapping.period_options
      .map((o) => `${o.option ?? '—'} ${o.length_ratio.length === 2 ? o.length_ratio.join('–') : '—'}`)
      .join(' / ');
  }
  return mapping.length_ratio.length === 2 ? mapping.length_ratio.join('–') : '—';
}

function lagsFor(results: SolarResult[], mappingId: string | null): SolarResult[] {
  return results.filter((r) => r.mapping_id === mappingId && r.lag_months === 0);
}

function worstVerdict(rows: SolarResult[]): string | null {
  const order = ['candidate', 'no_robust_evidence', 'insufficient_n', 'not_run'];
  let worst = -1;
  for (const row of rows) {
    const idx = order.indexOf(row.verdict ?? 'not_run');
    if (idx > worst) worst = idx;
  }
  return worst >= 0 ? order[worst] : null;
}

interface ContractPhase {
  phase?: string;
  from?: string;
  to?: string;
}

interface ContractResponse {
  success?: boolean;
  contract?: {
    cycles?: { kondratieff?: { phase_table?: { phases?: ContractPhase[] } } };
  };
}

interface WaveLayer {
  mean_cycle_years: number | null;
  as_of_period: string | null;
  turning_points: Array<{ t?: string; type?: string }>;
}

const KD_FILL: Record<string, string> = {
  recovery: 'rgba(52,211,153,.32)',
  prosperity: 'rgba(245,158,11,.32)',
  recession: 'rgba(251,146,60,.32)',
  depression: 'rgba(99,102,241,.48)',
};

const KD_TEXT: Record<string, string> = {
  recovery: '回升',
  prosperity: '繁荣',
  recession: '衰退',
  depression: '萧条',
};

const WAVE_RGB: Record<string, string> = {
  kuznets: '56,189,248',
  juglar: '167,139,250',
  kitchin: '251,113,133',
};

/** C1 叠加图（DESIGN-62 L644-699）：同一日历轴，SSN 曲线 + 经济四层相位色块带，禁止周期长度归一化 */
function OverlayChart({
  points,
  cycles,
  kdPhases,
  layers,
  current,
}: {
  points: SolarPoint[];
  cycles: SolarCycleRow[];
  kdPhases: ContractPhase[];
  layers: Array<{ key: 'kuznets' | 'juglar' | 'kitchin'; layer: WaveLayer | undefined }>;
  current?: { number: number | null; peak_month: string | null; peak_ssn_smoothed: number | null } | null;
}) {
  const width = 1000;
  const height = 306;
  const left = 60;
  const right = 960;
  const axisY = 162;
  const year0 = 1960;
  const valid = points.filter((p) => Number.isFinite(p.v) && p.v >= 0 && yearOf(p.t) >= year0);
  if (valid.length < 2) return <p className="text-[11px] text-slate-500">SSN 序列未就绪（不补造）</p>;

  const year1 = Math.max(2026, Math.ceil(yearOf(valid[valid.length - 1].t)));
  const x = (year: number) => left + ((year - year0) / (year1 - year0)) * (right - left);
  const y = (v: number) => axisY - (Math.min(Math.max(v, 0), 200) / 200) * 116;
  const ssn = valid.map((p) => `${x(yearOf(p.t)).toFixed(1)},${y(p.v).toFixed(1)}`).join(' ');

  const kdBlocks = kdPhases
    .map((p) => ({ phase: p.phase ?? '', from: Number(p.from), to: Number(p.to) }))
    .filter((b) => Number.isFinite(b.from) && Number.isFinite(b.to) && b.to > b.from);

  /** 相位段 = 产物转折点两两之间（末段延到数据截止），只做渲染，不推相位 */
  const waveBlocks = (layer: WaveLayer | undefined) => {
    const tps = (layer?.turning_points ?? [])
      .map((tp) => (tp.t ? yearOf(tp.t) : NaN))
      .filter((v): v is number => Number.isFinite(v))
      .sort((a, b) => a - b);
    if (tps.length < 2) return [];
    const end = layer?.as_of_period ? Math.min(year1, yearOf(layer.as_of_period)) : tps[tps.length - 1];
    const bounds = [...tps, Math.max(end, tps[tps.length - 1])];
    const blocks: Array<{ from: number; to: number; strong: boolean }> = [];
    for (let i = 0; i < bounds.length - 1; i += 1) {
      const from = Math.max(year0, bounds[i]);
      const to = Math.min(year1, bounds[i + 1]);
      if (to > from) blocks.push({ from, to, strong: i % 2 === 0 });
    }
    return blocks;
  };

  const rows: Array<{ key: string; label: string; yTop: number }> = [
    { key: 'kd', label: '康波（契约分期）', yTop: 186 },
    ...layers.map(({ key, layer }, index) => ({
      key,
      label: `${LAYER_LABEL[key]}（${layer?.mean_cycle_years != null ? `${layer.mean_cycle_years.toFixed(2)}y` : '—'}）`,
      yTop: 212 + index * 26,
    })),
  ];
  const rowTop = (key: string) => rows.find((row) => row.key === key)?.yTop ?? 0;

  return (
    <svg viewBox={`0 0 ${width} ${height}`} className="w-full" role="img" aria-label="SSN 周期与经济四层相位叠加对比">
      <text x={left} y={14} fontSize="9" fill="#64748b">
        SSN（13 月平滑）
      </text>
      <text x={2} y={30} fontSize="9" fill="#64748b">
        200
      </text>
      <text x={6} y={axisY} fontSize="9" fill="#64748b">
        0
      </text>
      <line x1={left} y1={axisY} x2={right} y2={axisY} stroke="#334155" strokeWidth="1" />
      <polyline points={ssn} fill="none" stroke="#f59e0b" strokeWidth="1.4" strokeLinejoin="round" />
      {[
        ...cycles.map((c) => ({ number: c.number, peak: c.peak ?? null, ssn: c.peak_ssn ?? null })),
        // 进行中的周次不在 cycles（未收谷），但峰已出现，必须标注，否则末周编号消失
        ...(current?.peak_month
          ? [{ number: current.number, peak: current.peak_month, ssn: current.peak_ssn_smoothed ?? null }]
          : []),
      ].map((c) => {
        if (!c.peak || c.number === null) return null;
        const yr = yearOf(c.peak);
        if (yr < year0 || yr > year1) return null;
        const weak = typeof c.ssn === 'number' && c.ssn < 130;
        return (
          <text key={`sc-${c.number}`} x={x(yr)} y={24} fontSize="9" fill="#64748b" textAnchor="middle">
            {`SC${c.number}${weak ? `（${Math.round(c.ssn as number)}）` : ''}`}
          </text>
        );
      })}

      {rows.map((row) => (
        <text key={`label-${row.key}`} x={64} y={row.yTop + 9} fontSize="9" fill="#64748b">
          {row.label}
        </text>
      ))}

      {kdBlocks.map((b) => {
        const x1 = Math.max(left, x(Math.max(year0, b.from)));
        const x2 = Math.min(right, x(Math.min(year1, b.to)));
        if (x2 <= x1) return null;
        return (
          <g key={`kd-${b.phase}-${b.from}`}>
            <rect x={x1} y={rowTop('kd')} width={x2 - x1} height={12} rx={3} fill={KD_FILL[b.phase] ?? 'rgba(148,163,184,.20)'} />
            {x2 - x1 > 26 ? (
              <text x={x1 + 6} y={rowTop('kd') + 9} fontSize="9" fill="#cbd5e1">
                {KD_TEXT[b.phase] ?? b.phase}
              </text>
            ) : null}
          </g>
        );
      })}
      {kdBlocks.length === 0 ? (
        <text x={200} y={rowTop('kd') + 9} fontSize="9" fill="#475569">
          契约相位表未就绪（不补造）
        </text>
      ) : null}

      {layers.map(({ key, layer }) => {
        const blocks = waveBlocks(layer);
        return (
          <g key={`row-${key}`}>
            {blocks.map((b, index) => {
              const x1 = Math.max(left, x(b.from));
              const x2 = Math.min(right, x(b.to));
              if (x2 <= x1) return null;
              return (
                <rect
                  key={`${key}-${index}`}
                  x={x1}
                  y={rowTop(key)}
                  width={x2 - x1}
                  height={12}
                  rx={3}
                  fill={`rgba(${WAVE_RGB[key]},${b.strong ? '.28' : '.12'})`}
                />
              );
            })}
            {blocks.length === 0 ? (
              <text x={200} y={rowTop(key) + 9} fontSize="9" fill="#475569">
                相位段未就绪（产物缺转折点）
              </text>
            ) : null}
          </g>
        );
      })}

      {[year0, 1980, 2000, year1].map((tick, index, arr) => (
        <text key={`tick-${tick}`} x={x(tick)} y={296} fontSize="9" fill="#64748b" textAnchor={index === arr.length - 1 ? 'end' : 'middle'}>
          {tick}
        </text>
      ))}
    </svg>
  );
}

function ComparePage({ solar }: { solar: SolarView }) {
  const { data: theory } = useTheoryCycle();
  const theoryCycles = theory?.success ? theory.data?.cycles : undefined;
  const contract = useQuery<ContractResponse>({
    queryKey: queryKey('theory', 'contract'),
    queryFn: async () => {
      const res = await fetch('/api/theory/contract', { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return (await res.json()) as ContractResponse;
    },
    staleTime: queryStaleTime('theory'),
    retry: false,
  });
  const kdPhases = contract.data?.contract?.cycles?.kondratieff?.phase_table?.phases ?? [];
  const results = solar.comparison.results;
  const lagZero = results.filter((r) => r.lag_months === 0);

  return (
    <div className="space-y-3">
      <div className="rounded-lg border border-amber-700/40 bg-amber-950/25 px-3 py-2 text-[11px] leading-relaxed text-amber-300/90">
        本子页的研究对象是四组经典配对：<b className="text-amber-200">康波 × 太阳活动长周期</b>、
        <b className="text-amber-200">库兹涅茨 × 海尔（Hale）磁周期</b>、
        <b className="text-amber-200">朱格拉 × 施瓦贝（Schwabe）黑子周期</b>、
        <b className="text-amber-200">库存 × 厄尔尼诺（ENSO）</b>。全部走预注册 + BH-FDR 的证伪流程，不写因果、不进计权。
        样本门槛取<b className="text-amber-200">独立周期 ≥ 8 且 n_eff ≥ 120</b>：M1 / M2 因此直接判「样本不足」，不跑回归。
      </div>

      <Card title="叠加总览 · SSN 周期 vs 经济四层相位" hint="日历轴对齐 · 不做归一化">
        <OverlayChart
          points={solar.series.smoothed}
          cycles={solar.cycles}
          kdPhases={kdPhases}
          current={solar.current_cycle}
          layers={[
            { key: 'kuznets', layer: theoryCycles?.kuznets },
            { key: 'juglar', layer: theoryCycles?.juglar },
            { key: 'kitchin', layer: theoryCycles?.kitchin },
          ]}
        />
        <p className="mt-1.5 text-[10px] leading-relaxed text-slate-500">
          对齐规则：同一日历轴，不做周期长度归一化（SSN ≈ 11y vs 康波 52.5y，换算为同一角度无意义）。经济层相位为契约 /
          带通口径；色块为相位段示意，不表示涨跌。
        </p>
      </Card>

      <Card title="四组映射 · 周期长度与数据源" hint="长度比是「是否可比」的第一道闸门">
        {solar.comparison.mappings.length === 0 ? (
          <p className="text-[11px] text-slate-500">映射未就绪</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[900px] text-left text-[11px]">
              <thead className="text-[10px] uppercase tracking-wide text-slate-500">
                <tr>
                  {['映射', '经济', '天体 / 气候周期', '周期长度', '长度比', '数据源', '样本上限', '判定'].map((h) => (
                    <th key={h} className="py-1.5 pr-3 font-medium">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {solar.comparison.mappings.map((mapping) => {
                  const rows = lagsFor(results, mapping.id);
                  const belowFloor = (mapping.sample_cycles ?? 0) < 8;
                  return (
                    <tr key={mapping.id ?? 'm'} className="align-top">
                      <td className="py-1.5 pr-3 font-mono text-slate-300">{mapping.id ?? '—'}</td>
                      <td className="py-1.5 pr-3 text-slate-300">
                        {LAYER_LABEL[mapping.economic_layer ?? ''] ?? mapping.economic_layer ?? '—'}
                      </td>
                      <td className="py-1.5 pr-3 text-slate-400">
                        {ASTRO_LABEL[mapping.astro_cycle ?? ''] ?? mapping.astro_cycle ?? '—'}
                      </td>
                      <td className="py-1.5 pr-3 font-mono text-slate-300">{mappingLength(mapping)}</td>
                      <td className="py-1.5 pr-3 font-mono text-slate-400">{mappingRatio(mapping)}</td>
                      <td className="py-1.5 pr-3 text-slate-500">
                        {mapping.data_source ?? '—'}
                        {mapping.data_source_status === 'pending' ? (
                          <span className="ml-1 text-[9px] text-amber-400/80">（待接入）</span>
                        ) : null}
                      </td>
                      <td className="py-1.5 pr-3 font-mono text-slate-400">
                        {mapping.sample_cycles != null ? `${mapping.sample_cycles} 轮` : '—'}
                      </td>
                      <td className="py-1.5 pr-3">
                        <span className="inline-flex flex-wrap items-center gap-1">
                          <Badge verdict={belowFloor ? 'insufficient_n' : worstVerdict(rows)} />
                          {mapping.disputed ? (
                            <span className="rounded-full border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 text-[9px] text-amber-300">
                              口径存争议
                            </span>
                          ) : null}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title="相关性结果表 · 4 组 × 滞后阶" hint="数值全部来自产物 · 前端零重算">
        {lagZero.length === 0 ? (
          <p className="text-[11px] text-slate-500">未运行：{solar.comparison.overall.verdict ?? 'not_run'}（产物缺 comparison.results）</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[860px] text-left text-[11px]">
              <thead className="text-[10px] uppercase tracking-wide text-slate-500">
                <tr>
                  {['映射', '经济层', '天体 / 气候周期', '周期长度', 'n（月）', 'n_eff', '独立周期', 'r（Spearman）', 'p_fdr', '判定'].map((h) => (
                    <th key={h} className="py-1.5 pr-3 font-medium">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {lagZero.map((row, index) => {
                  const mapping = solar.comparison.mappings.find((m) => m.id === row.mapping_id);
                  return (
                    <tr key={`${row.mapping_id}-${row.period_option ?? 'x'}-${index}`}>
                      <td className="py-1.5 pr-3 font-mono text-slate-300">
                        {row.mapping_id}
                        {row.period_option ? <span className="ml-1 text-[9px] text-slate-500">{row.period_option}</span> : null}
                      </td>
                      <td className="py-1.5 pr-3 text-slate-400">{LAYER_LABEL[row.layer ?? ''] ?? row.layer ?? '—'}</td>
                      <td className="py-1.5 pr-3 text-slate-400">{ASTRO_LABEL[mapping?.astro_cycle ?? ''] ?? mapping?.astro_cycle ?? '—'}</td>
                      <td className="py-1.5 pr-3 text-slate-400">{mapping ? mappingLength(mapping) : '—'}</td>
                      <td className="py-1.5 pr-3 font-mono text-slate-400">{row.n || '—'}</td>
                      <td className="py-1.5 pr-3 font-mono text-slate-400">{row.n_eff || '—'}</td>
                      <td className="py-1.5 pr-3 font-mono text-slate-400">{row.independent_cycles ?? '—'}</td>
                      <td className="py-1.5 pr-3 font-mono text-slate-300">{row.r_spearman ?? '—'}</td>
                      <td className="py-1.5 pr-3 font-mono text-slate-300">{row.p_fdr ?? '—'}</td>
                      <td className="py-1.5">
                        <Badge verdict={row.verdict} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        <p className="mt-2 text-[10px] leading-relaxed text-slate-500">
          方法链：预注册 4 组 × 4 个滞后阶（−12 / 0 / +12 / +24 月）→ Spearman 为主、Pearson 双算 →
          BH-FDR（族固定 {solar.comparison.method.fdr_family_size ?? 16}，α={solar.comparison.method.alpha ?? 0.05}）→
          仅 |r| ≥ {solar.comparison.method.r_threshold ?? 0.3} 且 FDR 通过且 n_eff ≥ {solar.comparison.method.min_eff_n ?? 120} 才记 candidate。
          预注册 {solar.comparison.method.prereg_id ?? '—'}（sha256 {solar.comparison.method.prereg_sha256?.slice(0, 12) ?? '—'}…）。
          禁止：事后挑选滞后阶或映射组、把相关性写成因果、用结果反推「下一次经济拐点」。
        </p>
      </Card>

      <Card title="证伪设计 · 为什么「样本不足」是最可能的结论" hint="先验判断，非结论">
        <div className="rounded-lg border-l-2 border-slate-600 bg-slate-800/20 p-3 text-[10.5px] leading-relaxed text-slate-400">
          <div className="mb-1 font-semibold text-slate-300">四道闸门的现实约束</div>
          <p>
            ① <b>独立周期门槛</b>：康波 2 轮、Hale 3 轮 &lt; 8 → M1 / M2 直接判 insufficient_n，<b>不跑回归</b>；
            <br />
            ② <b>有效样本</b>：月度 n 自相关严重，AR(1) 校正后的 n_eff ≥ 120 才算过门槛；
            <br />
            ③ <b>长度比</b>：四组落在 0.58–1.87；康波组取决于口径取舍（55–60y 与 Gleissberg 80–90y 并存，必须标 disputed）；
            <br />
            ④ <b>混杂</b>：太阳强迫 0.05–0.06 W/m² vs 人为 2.3–2.7 W/m² 相差约 40 倍；ENSO 与火山、气溶胶交织。
          </p>
        </div>
        <p className="mt-2 text-[10px] text-slate-500">
          判定上限：candidate 也只能表述为「候选假设，待外部数据复现」；insufficient_n 必须显式展示，不得用「趋势一致」替代统计结论。
        </p>
      </Card>
    </div>
  );
}

export function CycleSolar({ sub }: { sub: 'real' | 'compare' }) {
  const { data, isLoading, isError } = useSolarCycle();
  const solar = data?.success ? data.data : undefined;

  if (isLoading) {
    return <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-6 text-xs text-slate-500">加载中…</div>;
  }

  const footer = (
    <p className="rounded-lg border border-slate-800 bg-slate-950/40 px-3 py-2 text-[10px] leading-relaxed text-slate-500">
      {solar?.attribution ?? 'Source: WDC-SILSO, Royal Observatory of Belgium, Brussels, DOI: 10.24414/qnza-ac80 (via NOAA SWPC)'}
      <span className="ml-2 text-slate-600">
        · {solar?.series_version ?? '—'} · 截止 {solar?.data_cutoff ?? '—'} · 入库 {solar?.retrieved_at ?? '—'}
      </span>
    </p>
  );

  if (isError || !solar) {
    return (
      <div className="space-y-3">
        <Card title="太阳黑子 · 未就绪" hint="solar_cycle.json">
          <p className="text-[11px] text-amber-300">未就绪：{data?.reason ?? (isError ? '请求失败' : '产物缺失')}</p>
          <p className="mt-1 text-[10px] text-slate-500">{data?.hint ?? '需先跑 40/scripts/p1c_solar.py 与 18 域采集'}</p>
        </Card>
        {footer}
      </div>
    );
  }

  if (solar.degraded) {
    return (
      <div className="space-y-3">
        <Card title="太阳黑子 · 数据未采集" hint="独立产物 · 失败隔离">
          <p className="text-[11px] text-amber-300">degraded：{solar.degraded}</p>
          <p className="mt-1 text-[10px] text-slate-500">
            采集或计算未完成：页面不显示替代数值；三线产物不受影响（文件隔离）。
          </p>
        </Card>
        <Card title="数据源 · 优先采集真实科学数据" hint="四字段缺一即 schema 失败">
          <SourceCards solar={solar} />
        </Card>
        {footer}
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {sub === 'compare' ? <ComparePage solar={solar} /> : <RealPage solar={solar} />}
      {footer}
    </div>
  );
}

export default CycleSolar;
