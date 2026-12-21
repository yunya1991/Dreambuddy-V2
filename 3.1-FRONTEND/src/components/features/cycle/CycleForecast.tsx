'use client';

// 周期引擎输出（D2 · curves 第 3 子页）
// 数据源：/api/cycle/forecast（40/cycle_forecast.json 白名单透传）
// 红线：零重算、不补造；不出现方向/价格/交易指令；月份/配比单位显式标注

import type { ReactNode } from 'react';
import { useForecast } from './useForecast';
import { ALLOC_CLASSES, formatWeightPct } from '@/lib/cycle-allocation';
import {
  FORECAST_CYCLE_LABEL,
  FORECAST_DISCLAIMER_TEXT,
  PHASE_LABEL,
  PREDICTION_STATUS_LABEL,
  PREDICTION_TIER_LABEL,
  PREDICTION_TIER_REASON_LABEL,
  WINDOW_KIND_LABEL,
  WINDOW_STATUS_LABEL,
  type CycleForecastView,
  type ForecastCapability,
  type ForecastWindow,
} from '@/lib/cycle-forecast';

const CAP_LABEL: Record<keyof ForecastCapability, string> = {
  phase_position: '相位定位',
  nesting: '嵌套',
  clock: '美林时钟',
  modified_merrill: '改造美林',
  window: '时间窗口',
  preregistered_window: '预注册窗口',
  point_turn: '拐点预测',
  asset_map: '资产映射',
  allocation: '资产配比',
  direction_vote: '方向票',
};

const CAP_VALUE_LABEL: Record<string, string> = {
  available: '可用',
  available_proxy: '代理口径',
  partial: '部分',
  display_only: '仅展示',
  unavailable: '不可用',
  not_implemented: '未实现',
  forbidden: '禁止',
};

const CLASS_LABEL: Record<string, string> = {
  CASH: 'CASH 现金',
  CRYPTO: 'CRYPTO 加密',
  GOLD: 'GOLD 黄金',
  US_EQ: 'US_EQ 美股全市场',
  US_SEC: 'US_SEC 美股科技',
  CN_EQ: 'CN_EQ A股',
  BOND: 'BOND 债券',
  COMM: 'COMM 商品',
};

function capTone(value: string | null): string {
  if (value === 'available') return 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300';
  if (value === 'available_proxy' || value === 'partial' || value === 'display_only') {
    return 'border-amber-500/40 bg-amber-500/10 text-amber-300';
  }
  if (value === 'forbidden') return 'border-rose-500/40 bg-rose-500/10 text-rose-300';
  return 'border-slate-700 bg-slate-800/40 text-slate-400';
}

function evidenceTone(level: string | null): string {
  if (level === 'A' || level === 'S') return 'border-emerald-500/40 text-emerald-300';
  if (level === 'B') return 'border-sky-500/40 text-sky-300';
  return 'border-slate-700 text-slate-400';
}

function fmtNum(v: number | null | undefined, digits = 2): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—';
  return v.toFixed(digits);
}

function fmtPp(v: number | null | undefined): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—';
  return `${v > 0 ? '+' : ''}${v.toFixed(2)}`;
}

function windowRange(w: ForecastWindow): string {
  if (w.from && w.to) return `${w.from} → ${w.to}`;
  if (w.offset_days && w.offset_days.length >= 2) {
    return `${w.offset_days[0]}–${w.offset_days[w.offset_days.length - 1]} 天（减半后偏移）`;
  }
  return '—';
}

function Card({
  title,
  hint,
  testId,
  children,
}: {
  title: string;
  hint?: string;
  testId?: string;
  children: ReactNode;
}) {
  return (
    <section data-testid={testId} className="rounded-xl border border-slate-800 bg-slate-900/40 p-4">
      <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-slate-200">{title}</h2>
        {hint ? <span className="text-[10px] text-slate-500">{hint}</span> : null}
      </div>
      {children}
    </section>
  );
}

function Disclaimer() {
  return (
    <p data-testid="forecast-disclaimer" className="text-[10px] leading-relaxed text-slate-500">
      {FORECAST_DISCLAIMER_TEXT}
    </p>
  );
}

function M0({ view }: { view: CycleForecastView }) {
  const rows = view.windows.filter(
    (w) => w.cycle && (w.point_est || w.prediction_status || w.quarter_table.length > 0),
  );
  const primary = rows.find((w) => w.quarter_table.length > 0) ?? rows[0];
  const metrics = primary?.prediction_metrics ?? null;
  const disagreement = primary?.prediction_disagreement ?? null;

  const tierTone = (tier: string | null): string => {
    if (tier === 'validated') return 'border-emerald-500/45 bg-emerald-500/10 text-emerald-300';
    if (tier === 'experimental') return 'border-amber-500/45 bg-amber-500/10 text-amber-300';
    if (tier === 'insufficient') return 'border-rose-500/45 bg-rose-500/10 text-rose-300';
    return 'border-slate-700 bg-slate-800/40 text-slate-400';
  };

  const fmtPct = (v: number | null): string =>
    typeof v === 'number' && Number.isFinite(v) ? `${(v * 100).toFixed(1)}%` : '—';

  const fmtBand = (band: string[] | null): string =>
    band && band.length >= 2 ? `${band[0]} → ${band[band.length - 1]}` : '—';

  return (
    <Card
      title="M0 · 什么时候转（转折时点 · 引擎实测）"
      hint="日期唯一出口：cycle_forecast.windows[]；月数分布来自 cycle_predict（条件生存）"
      testId="forecast-m0"
    >
      {rows.length === 0 ? (
        <p className="text-[11px] text-amber-300">
          本期未组装出转折日期：样本不足或当前段超出历史支撑（不外推、不补造）。
        </p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[860px] text-left text-[11.5px]">
            <thead className="text-[10px] uppercase tracking-wide text-slate-500">
              <tr>
                <th className="py-1.5 pr-3 font-medium">层</th>
                <th className="py-1.5 pr-3 font-medium">当前相位</th>
                <th className="py-1.5 pr-3 font-medium">点估</th>
                <th className="py-1.5 pr-3 font-medium">50% 带</th>
                <th className="py-1.5 pr-3 font-medium">90% 带</th>
                <th className="py-1.5 pr-3 font-medium">12 月内转折占比</th>
                <th className="py-1.5 pr-3 font-medium">状态</th>
                <th className="py-1.5 font-medium">定档</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {rows.map((w) => (
                <tr key={`turn-${w.id ?? w.cycle}`}>
                  <td className="py-1.5 pr-3 text-slate-300">
                    {w.cycle ? FORECAST_CYCLE_LABEL[w.cycle] ?? w.cycle : '—'}
                  </td>
                  <td className="py-1.5 pr-3 text-slate-400">
                    {w.phase ? PHASE_LABEL[w.phase] ?? w.phase : '—'}
                  </td>
                  <td className="py-1.5 pr-3 font-mono text-slate-100">
                    {w.prediction_status === 'pending_confirmation'
                      ? '待确认'
                      : (w.point_est ?? '—')}
                  </td>
                  <td className="py-1.5 pr-3 font-mono text-slate-300">{fmtBand(w.ci50)}</td>
                  <td className="py-1.5 pr-3 font-mono text-slate-400">{fmtBand(w.ci90)}</td>
                  <td className="py-1.5 pr-3 font-mono text-slate-300">
                    {fmtPct(w.p_turn_in_12m)}
                    <span className="ml-1 text-[9.5px] text-slate-600">
                      n={w.prediction_n_durations ?? '—'}
                    </span>
                  </td>
                  <td className="py-1.5 pr-3 text-[10.5px] text-slate-400">
                    {w.prediction_status
                      ? PREDICTION_STATUS_LABEL[w.prediction_status] ?? w.prediction_status
                      : '—'}
                  </td>
                  <td className="py-1.5">
                    <span className={`rounded-full border px-1.5 py-0.5 text-[9.5px] ${tierTone(w.prediction_tier)}`}>
                      {w.prediction_tier
                        ? PREDICTION_TIER_LABEL[w.prediction_tier] ?? w.prediction_tier
                        : '—'}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {primary && primary.quarter_table.length > 0 ? (
        <>
          <h3 className="mt-3 text-[11px] font-semibold text-slate-300">分季度转折占比</h3>
          <div className="mt-1 overflow-x-auto">
            <table className="w-full min-w-[720px] text-left text-[11px]">
              <thead className="text-[10px] uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="py-1 pr-3 font-medium">季度</th>
                  <th className="py-1 pr-3 font-medium">本季占比</th>
                  <th className="py-1 font-medium">累计占比</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {primary.quarter_table.map((row) => (
                  <tr key={`q-${row.quarter}`}>
                    <td className="py-1 pr-3 font-mono text-slate-300">{row.quarter ?? '—'}</td>
                    <td className="py-1 pr-3 font-mono text-slate-400">{fmtPct(row.p_turn)}</td>
                    <td className="py-1 font-mono text-slate-300">{fmtPct(row.cum_p_turn)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      ) : null}

      <div className="mt-3 grid gap-2 sm:grid-cols-2">
        <div className="rounded-lg border border-slate-800 bg-slate-950/40 px-3 py-2 text-[10.5px] leading-relaxed text-slate-400">
          <b className="text-slate-300">定档依据</b>
          <div className="mt-1">
            {primary?.prediction_tier_reason
              ? PREDICTION_TIER_REASON_LABEL[primary.prediction_tier_reason] ??
                primary.prediction_tier_reason
              : '—'}
          </div>
          <div className="mt-1 font-mono text-[10px] text-slate-500">
            coverage50 {fmtPct(metrics?.coverage_50 ?? null)} · coverage90{' '}
            {fmtPct(metrics?.coverage_90 ?? null)} · MAE {fmtNum(metrics?.mae_months, 1)} 月 · Brier
            skill {fmtNum(metrics?.brier_skill, 3)}
          </div>
          <div className="mt-1 text-slate-500">
            有效 episode {metrics?.n_episodes ?? '—'} · 逐月观测 {metrics?.n_month_obs ?? '—'} ·
            评估 {metrics?.evaluated_at ?? '—'}
          </div>
        </div>
        <div className="rounded-lg border border-slate-800 bg-slate-950/40 px-3 py-2 text-[10.5px] leading-relaxed text-slate-400">
          <b className="text-slate-300">三口径分歧</b>
          <div className="mt-1 font-mono text-[10px] text-slate-500">
            KM {disagreement?.variants?.km ?? '—'} 月 · 圆周残余{' '}
            {disagreement?.variants?.circular_residual ?? '—'} 月 · 三跑起点跨度{' '}
            {disagreement?.variants?.sensitivity_span ?? '—'} 月 → 分歧{' '}
            {disagreement?.disagreement_months ?? '—'} 月
          </div>
          <div className="mt-1 text-slate-500">
            相位口径：引擎实测（非外部推演）；三跑起点不一致时以 B 跑为锚，分歧超阈只降档不删数字。
          </div>
        </div>
      </div>

      <p className="mt-2 text-[10px] leading-relaxed text-slate-500">
        区间为<b>条件生存</b>分位（历史「已确认转折」的间隔），<b>不是置信区间</b>；
        p05/p25 可能相等、p75/p95 可能相等，是离散事件格点所致，不是精度。
        「12 月内转折占比」是历史同类段落在 12 月内转折的占比（n&lt;15 时不得读作概率）。
        本页零重算：日期、区间、占比、回测指标全部由 40 引擎写入。
      </p>
    </Card>
  );
}

function M1({ view }: { view: CycleForecastView }) {
  const caps = Object.keys(CAP_LABEL) as Array<keyof ForecastCapability>;
  return (
    <Card title="M1 · 能力与状态条" hint={`${view.schema} · ${view.engine_version ?? '—'}`} testId="forecast-m1">
      <div className="flex flex-wrap items-center gap-2 text-[10px]">
        <span
          className={`rounded-full border px-2 py-0.5 ${
            view.status === 'ok'
              ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
              : 'border-amber-500/40 bg-amber-500/10 text-amber-300'
          }`}
        >
          状态 {view.status}
        </span>
        <span className="text-slate-500">生成 {view.generated_at ?? '—'}</span>
        <span className="text-slate-600">·</span>
        <span className="text-slate-500">季度 {view.as_of_quarter ?? '—'}</span>
        <span className="text-slate-600">·</span>
        <span className="text-slate-500">数据截止 {view.data_cutoff ?? '—'}</span>
        <span className="text-slate-600">·</span>
        <span className="text-slate-500">
          过期输入 {view.stale_inputs.length === 0 ? '无' : view.stale_inputs.join(', ')}
        </span>
      </div>

      <div className="mt-2 flex flex-wrap gap-1.5">
        {caps.map((key) => {
          const value = view.capability[key];
          return (
            <span
              key={key}
              data-testid={`cap-${key}`}
              title={value ?? undefined}
              className={`rounded-full border px-2 py-0.5 text-[10px] ${capTone(value)}`}
            >
              {CAP_LABEL[key]} {value ? CAP_VALUE_LABEL[value] ?? value : '—'}
            </span>
          );
        })}
      </div>

      {view.stale_reasons.length > 0 ? (
        <p className="mt-2 text-[10.5px] text-rose-300">
          stale_reasons：{view.stale_reasons.join(', ')} · usable_for_engine_context=false
        </p>
      ) : null}
      <p className="mt-2 text-[10px] text-slate-500">
        「拐点预测」与「改造美林」为固定展示项，不随降级隐藏；本页不提供方向判断。
      </p>
    </Card>
  );
}

function M2({ view }: { view: CycleForecastView }) {
  return (
    <Card
      title="M2 · 窗口总表"
      hint="单位：起止为月（YYYY-MM），持续期为个月；全部不计权，不构成拐点预测"
      testId="forecast-m2"
    >
      {view.windows.length === 0 ? (
        <p className="text-[11px] text-slate-500">无窗口（产物未提供，不补造）。</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[820px] text-left text-[11.5px]">
            <thead className="text-[10px] uppercase tracking-wide text-slate-500">
              <tr>
                <th className="py-1.5 pr-3 font-medium">层</th>
                <th className="py-1.5 pr-3 font-medium">相位</th>
                <th className="py-1.5 pr-3 font-medium">窗口</th>
                <th className="py-1.5 pr-3 font-medium">类型</th>
                <th className="py-1.5 pr-3 font-medium">质量</th>
                <th className="py-1.5 pr-3 font-medium">状态</th>
                <th className="py-1.5 pr-3 font-medium">剩余月</th>
                <th className="py-1.5 pr-3 font-medium">证据</th>
                <th className="py-1.5 font-medium">计权</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {view.windows.map((w) => (
                <tr key={w.id ?? `${w.cycle}-${w.kind}`}>
                  <td className="py-1.5 pr-3 text-slate-300">
                    {w.cycle ? FORECAST_CYCLE_LABEL[w.cycle] ?? w.cycle : '—'}
                  </td>
                  <td className="py-1.5 pr-3 text-slate-400">
                    {w.phase ? PHASE_LABEL[w.phase] ?? w.phase : '—'}
                  </td>
                  <td className="py-1.5 pr-3 font-mono text-slate-300">{windowRange(w)}</td>
                  <td className="py-1.5 pr-3 text-slate-500">
                    {w.kind ? WINDOW_KIND_LABEL[w.kind] ?? w.kind : '—'}
                  </td>
                  <td className="py-1.5 pr-3 font-mono text-[10px] text-slate-500">{w.window_quality ?? '—'}</td>
                  <td className="py-1.5 pr-3 text-slate-400">
                    {w.status ? WINDOW_STATUS_LABEL[w.status] ?? w.status : '—'}
                  </td>
                  <td className="py-1.5 pr-3 font-mono text-slate-400">
                    {w.months_remaining === null ? '—' : `${w.months_remaining}`}
                  </td>
                  <td className="py-1.5 pr-3">
                    <span className={`rounded-full border px-1.5 py-0.5 text-[9.5px] ${evidenceTone(w.evidence_level)}`}>
                      {w.evidence_level ?? '—'}
                    </span>
                  </td>
                  <td className="py-1.5 text-slate-500">{w.counts_weight ? '计权' : '不计权'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="mt-2 text-[10px] leading-relaxed text-slate-500">
        剩余月与状态由引擎按 <span className="font-mono text-slate-400">as_of_month={view.as_of_month ?? '—'}</span>{' '}
        写入，本页不重算；产物更新前可能滞后。「持续期」= 最近转折点 + 历史均长/2 ± 均长/4，只描述典型区间。
        预注册窗口：{view.preregistered_available ? '可用' : '0 条（未落地）'}。
      </p>
    </Card>
  );
}

function M3({ view }: { view: CycleForecastView }) {
  return (
    <Card
      title="M3 · 资产映射（文献主张 · 仅展示）"
      hint="不进入配比计算，与 M4 偏离无因果推导关系"
      testId="forecast-m3"
    >
      {view.asset_map.length === 0 ? (
        <p className="text-[11px] text-slate-500">暂无文献映射（空态，不补造）。</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[760px] text-left text-[11px]">
            <thead className="text-[10px] uppercase tracking-wide text-slate-500">
              <tr>
                <th className="py-1.5 pr-3 font-medium">周期</th>
                <th className="py-1.5 pr-3 font-medium">相位</th>
                <th className="py-1.5 pr-3 font-medium">资产类</th>
                <th className="py-1.5 pr-3 font-medium">文献主张</th>
                <th className="py-1.5 pr-3 font-medium">类归属</th>
                <th className="py-1.5 pr-3 font-medium">证据</th>
                <th className="py-1.5 font-medium">范围</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {view.asset_map.map((row, index) => (
                <tr key={`${row.cycle}-${row.phase}-${row.asset}-${index}`}>
                  <td className="py-1.5 pr-3 text-slate-300">
                    {row.cycle ? FORECAST_CYCLE_LABEL[row.cycle] ?? row.cycle : '—'}
                  </td>
                  <td className="py-1.5 pr-3 text-slate-400">
                    {row.phase ? PHASE_LABEL[row.phase] ?? row.phase : '—'}
                  </td>
                  <td className="py-1.5 pr-3 font-mono text-slate-400">{row.asset ?? '—'}</td>
                  <td className="py-1.5 pr-3 text-slate-300">
                    {row.claim ?? '—'}
                    <span className="ml-1 text-[9px] text-slate-600">（{row.claim_origin ?? '—'}）</span>
                  </td>
                  <td className="py-1.5 pr-3 text-[10px] text-slate-500">{row.class_mapping_origin ?? '—'}</td>
                  <td className="py-1.5 pr-3">
                    <span className={`rounded-full border px-1.5 py-0.5 text-[9.5px] ${evidenceTone(row.evidence_level)}`}>
                      {row.evidence_level ?? '—'}
                    </span>
                  </td>
                  <td className="py-1.5 text-[10px] text-slate-500">{row.apply_scope ?? '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="mt-2 flex flex-wrap gap-1.5">
        {view.gaps.map((gap, index) => (
          <span
            key={`${gap.item}-${index}`}
            className="rounded-full border border-rose-500/35 bg-rose-500/10 px-2 py-0.5 text-[9.5px] text-rose-300"
            title={gap.impact ?? undefined}
          >
            缺口：{gap.item ?? '—'}（{gap.status ?? '—'}）
          </span>
        ))}
      </div>
      <p className="mt-2 text-[10px] text-slate-500">
        「类归属」= 本仓映射，不是原文表述；无对应资产类时只列缺口，不强行映射。
      </p>
    </Card>
  );
}

function M4({ view }: { view: CycleForecastView }) {
  const alloc = view.allocation;
  const ready = alloc.status === 'available' && alloc.saa && alloc.target && alloc.deltas;
  return (
    <Card title="M4 · 配比摘要（只读透传）" hint={`工具口径 ${alloc.as_of_quarter ?? '—'}`} testId="forecast-m4">
      {!ready ? (
        <p className="text-[11px] text-amber-300">配比未就绪（{alloc.status ?? 'unavailable'}）：不重算、不补造历史值。</p>
      ) : (
        <>
          <div className="mb-2 flex flex-wrap items-center gap-2 text-[10px]">
            <span className="rounded-full border border-slate-700 px-2 py-0.5 text-slate-400">
              口径 SAA + 有界 TAA，{alloc.prior_level ?? 'P1'} 先验未检验
            </span>
            <span className="text-slate-500">
              带宽 {fmtNum(alloc.band.trigger_pp, 1)}pp / 目的地 {fmtNum(alloc.band.destination_pp, 1)}pp · 状态{' '}
              {alloc.band.status ?? '—'}
            </span>
            <span className="text-slate-500">
              换手上限 {fmtNum(alloc.turnover.limit_pct, 0)}% / 估算 {fmtNum(alloc.turnover.est_annual_pct, 0)}%
            </span>
            <span
              className={`rounded-full border px-2 py-0.5 ${
                alloc.kondratieff_constraint_status === 'not_implemented'
                  ? 'border-amber-500/40 bg-amber-500/10 text-amber-300'
                  : 'border-slate-700 text-slate-400'
              }`}
            >
              康波约束 {alloc.kondratieff_constraint_status ?? '—'}
            </span>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[560px] text-left text-[11.5px]">
              <thead className="text-[10px] uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="py-1.5 pr-3 font-medium">资产类</th>
                  <th className="py-1.5 pr-3 font-medium">SAA</th>
                  <th className="py-1.5 pr-3 font-medium">Target</th>
                  <th className="py-1.5 font-medium">偏离 pp</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {ALLOC_CLASSES.map((cls) => {
                  const delta = alloc.deltas?.[cls];
                  return (
                    <tr key={cls}>
                      <td className="py-1.5 pr-3 text-slate-300">{CLASS_LABEL[cls] ?? cls}</td>
                      <td className="py-1.5 pr-3 font-mono text-slate-400">{formatWeightPct(alloc.saa?.[cls])}</td>
                      <td className="py-1.5 pr-3 font-mono text-slate-200">{formatWeightPct(alloc.target?.[cls])}</td>
                      <td
                        className={`py-1.5 font-mono ${
                          typeof delta !== 'number' || delta === 0
                            ? 'text-slate-400'
                            : delta > 0
                              ? 'text-amber-300'
                              : 'text-sky-300'
                        }`}
                      >
                        {fmtPp(delta)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      )}
      <p className="mt-2 text-[10px] leading-relaxed text-slate-500">
        偏离为规则化参考（params {alloc.params_version ?? '—'} / SAA {alloc.saa_version ?? '—'}），不是回测最优解、
        不是投资建议；数值与总览的配额表同源（allocation_plan.json），不重算。各单元格独立四舍五入至两位小数，
        合计可能与 100% 有 ±0.0x 差异（引擎原值保留 5 位小数）。
      </p>
    </Card>
  );
}

function M5({ view }: { view: CycleForecastView }) {
  const rows: Array<[string, string[]]> = [
    ['生效', view.rules.effective],
    ['未复原', view.rules.unresolved],
    ['已拒绝', view.rules.rejected],
    ['未触发', view.rules.not_triggered],
    ['仅缺口', view.rules.gap_only],
  ];
  return (
    <Card title="M5 · 规则与缺口" hint={`规则台账 ${view.rules.version ?? '—'}`} testId="forecast-m5">
      <div className="space-y-1.5">
        {rows.map(([label, ids]) => (
          <div key={label} className="flex flex-wrap items-center gap-1.5">
            <span className="w-14 text-[10px] text-slate-500">{label}</span>
            {ids.length === 0 ? (
              <span className="text-[10px] text-slate-600">—</span>
            ) : (
              ids.map((id) => (
                <span key={`${label}-${id}`} className="rounded border border-slate-700 px-1.5 py-0.5 font-mono text-[9.5px] text-slate-400">
                  {id}
                </span>
              ))
            )}
          </div>
        ))}
      </div>
      <div className="mt-3 overflow-x-auto">
        <table className="w-full min-w-[520px] text-left text-[11px]">
          <thead className="text-[10px] uppercase tracking-wide text-slate-500">
            <tr>
              <th className="py-1.5 pr-3 font-medium">缺口</th>
              <th className="py-1.5 pr-3 font-medium">状态</th>
              <th className="py-1.5 font-medium">影响</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/70">
            {view.gaps.map((gap, index) => (
              <tr key={`${gap.item}-${index}`}>
                <td className="py-1.5 pr-3 text-slate-300">{gap.item ?? '—'}</td>
                <td className="py-1.5 pr-3 font-mono text-[10px] text-amber-300/85">{gap.status ?? '—'}</td>
                <td className="py-1.5 text-slate-500">{gap.impact ?? '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="mt-2 text-[10px] text-slate-500">
        规则状态来自 62 规则台账（{view.rule_set_version ?? '—'}），未复原项不臆造、已拒绝项不落层。
      </p>
    </Card>
  );
}

export function CycleForecast() {
  const { data, isLoading, isError } = useForecast();
  const view = data?.success ? data.data : undefined;

  if (isLoading) {
    return <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-6 text-xs text-slate-500">加载中…</div>;
  }

  if (isError || !view) {
    const reason = data?.reason ?? (isError ? '请求失败' : '产物缺失');
    return (
      <div className="space-y-3">
        <Card title="周期引擎输出" hint="cycle_forecast.json · 季度产物">
          <p className="text-[11px] text-amber-300">引擎未就绪：{reason}</p>
          <p className="mt-1 text-[10px] text-slate-500">
            {data?.hint ?? '需先跑 40/scripts/cycle_forecast.py --write 生成季度产物'}
          </p>
          <p className="mt-2 text-[10px] text-slate-500">未就绪时整页灰显，不显示空表冒充正常，不沿用旧值。</p>
        </Card>
        <Disclaimer />
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {view.status !== 'ok' ? (
        <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-[11px] text-amber-200" data-testid="forecast-stale">
          {view.status}：{view.stale_reasons.length > 0 ? view.stale_reasons.join(', ') : '输入过期或降级'}；下游应灰显，
          不阻断、不补造。
        </div>
      ) : null}
      <M0 view={view} />
      <M1 view={view} />
      <M2 view={view} />
      <M3 view={view} />
      <M4 view={view} />
      <M5 view={view} />
      <Disclaimer />
    </div>
  );
}

export default CycleForecast;
