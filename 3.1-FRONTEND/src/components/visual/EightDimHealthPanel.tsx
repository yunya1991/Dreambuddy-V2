'use client';

// 八维数据健康矩阵面板（Task 7 / AC-7）：消费 `/api/visual/eight-dim/health`
// （23 域 feature_layer 元数据-only 健康端点），按维度分组展示 35 因子的可观测状态。
//
// 硬约束（SPEC 八维可视化）：
//   - 前端零统计重算：覆盖率/年龄/退化率/价值验证状态全部来自后端，本组件只做格式化与颜色分级；
//   - 缺失/不可用不伪造：unavailable 因子如实标注原因，不补 0、不插值；
//   - 只读旁路：不触发全量投影，冷启动 <2s（后端保证），热缓存首屏 <3s。
//
// 状态颜色分级（TR-7.2）：unavailable 红 / stale 黄 / pit_unsafe 橙 /
// 低覆盖(<0.8) 黄 / 退化(>0.5) 紫 / 正常绿，按严重度取首个命中。

import { useCallback, useEffect, useMemo, useState } from 'react';
import { V3Badge, V3Empty } from '@/components';
import type { EightDimHealth, EightDimHealthFactor } from './types';

/** 低覆盖阈值：覆盖率低于此值标黄（与 SPEC AC-7 一致） */
const LOW_COVERAGE = 0.8;
/** 退化率阈值：退化占比高于此值标紫 */
const DEGENERATE_THRESHOLD = 0.5;

type Tone = 'ok' | 'stale' | 'pit' | 'low' | 'degenerate' | 'unavailable';

const TONE_STYLE: Record<Tone, string> = {
  ok: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300',
  stale: 'border-amber-500/30 bg-amber-500/10 text-amber-300',
  pit: 'border-orange-500/30 bg-orange-500/10 text-orange-300',
  low: 'border-yellow-500/30 bg-yellow-500/10 text-yellow-300',
  degenerate: 'border-fuchsia-500/30 bg-fuchsia-500/10 text-fuchsia-300',
  unavailable: 'border-rose-500/30 bg-rose-500/10 text-rose-300',
};

const STATUS_LABEL: Record<string, string> = {
  available: '可用',
  stale: '陈旧',
  unavailable: '不可用',
  degenerate: '退化',
};

const VALUE_STATUS_LABEL: Record<string, string> = {
  state_validated: '状态已验证',
  forward_validated_historical: '前瞻已证',
  value_rejected: '价值否决',
  insufficient: '样本不足',
  candidate_frozen: '待验证',
};

/**
 * 严重度优先的颜色分级：unavailable > stale > pit_unsafe > degenerate > 低覆盖 > 正常。
 * 返回 tone（颜色）与徽标文案（状态 + 命中原因）。
 */
function classify(f: EightDimHealthFactor): { tone: Tone; label: string } {
  if (f.status === 'unavailable') return { tone: 'unavailable', label: STATUS_LABEL.unavailable };
  if (f.status === 'stale') return { tone: 'stale', label: STATUS_LABEL.stale };
  if (f.pit_unsafe) return { tone: 'pit', label: 'PIT 不安全' };
  if ((f.degenerate_ratio ?? 0) > DEGENERATE_THRESHOLD) return { tone: 'degenerate', label: STATUS_LABEL.degenerate };
  if ((f.coverage_ratio ?? 0) > 0 && (f.coverage_ratio ?? 0) < LOW_COVERAGE) return { tone: 'low', label: '低覆盖' };
  return { tone: 'ok', label: STATUS_LABEL[f.status] ?? f.status };
}

function fmtPct(v: number | null | undefined): string {
  return typeof v === 'number' && Number.isFinite(v) ? `${(v * 100).toFixed(0)}%` : '—';
}

function fmtAge(d: number | null | undefined): string {
  return typeof d === 'number' && Number.isFinite(d) ? `${d.toFixed(1)}d` : '—';
}

function fmtDegenerate(v: number | null | undefined): string {
  return typeof v === 'number' && Number.isFinite(v) && v > 0 ? `${(v * 100).toFixed(0)}%` : '—';
}

// 缺口天数：距最小日历天数阈值的差额（纯展示派生，非统计重算）。
// 因子自带门槛优先（C1 衍生品=1 天），缺省回退 summary 的 250 天。
function gapDays(f: EightDimHealthFactor, minCalendarDays: number): number {
  const threshold = f.min_calendar_days ?? minCalendarDays;
  if (!Number.isFinite(threshold) || threshold <= 0) return 0;
  return Math.max(0, threshold - (f.n_calendar_days ?? 0));
}

function currentTone(direction: number | null | undefined): string {
  if (direction === 1) return 'text-emerald-300';
  if (direction === -1) return 'text-rose-300';
  if (direction === 0) return 'text-slate-300';
  return 'text-slate-600';
}

function fmtAssessmentDate(ts: number | null | undefined): string | null {
  if (typeof ts !== 'number' || !Number.isFinite(ts)) return null;
  const date = new Date(ts * 1000);
  return Number.isNaN(date.getTime()) ? null : date.toISOString().slice(0, 10);
}

function CurrentAssessmentCell({ factor }: { factor: EightDimHealthFactor }) {
  const a = factor.current_assessment;
  if (factor.dimension !== 'C4') return <span className="text-slate-700">—</span>;
  if (!a) return <span className="text-slate-600">—</span>;
  const isProbability = a.basis === 'current_policy_probability';
  const probability =
    isProbability && typeof a.strength === 'number' && Number.isFinite(a.strength)
      ? `${(a.strength * 100).toFixed(1)}%`
      : null;
  const releaseDate = fmtAssessmentDate(a.release_ts);
  const observationDate = fmtAssessmentDate(a.observation_ts);
  const event = releaseDate
    ? `发布 ${releaseDate}${a.release_age_days != null ? ` · ${a.release_age_days}d 前` : ''}`
    : observationDate
      ? `观测 ${observationDate}`
      : '无真实观测';
  return (
    <div className="min-w-[132px]" title={a.reason ?? a.basis_label ?? undefined}>
      <div className={`whitespace-nowrap text-[9.5px] ${currentTone(a.direction)}`}>
        {a.direction_label ?? '不可定向'}
        {probability ? <span className="ml-1 font-mono text-slate-300">{probability}</span> : null}
      </div>
      <div className="whitespace-nowrap text-[8.5px] text-slate-500">{event}</div>
      <div className="whitespace-nowrap text-[8px] text-amber-400/75">
        当下语义 · 未校准
        {factor.status === 'unavailable' ? ' · 250d 门槛不变' : ''}
      </div>
    </div>
  );
}

async function fetchHealth(): Promise<EightDimHealth> {
  const res = await fetch('/api/visual/eight-dim/health', { cache: 'no-store' });
  const payload = (await res.json()) as EightDimHealth;
  if (!res.ok || !payload.ok) {
    throw new Error(payload.error || 'health_failed');
  }
  return payload;
}

export interface EightDimHealthPanelProps {
  /** 下钻：点击因子行后回调，父级切换到该因子的图表视图 */
  onDrill?: (dimension: string, factor: string) => void;
}

export function EightDimHealthPanel({ onDrill }: EightDimHealthPanelProps) {
  const [data, setData] = useState<EightDimHealth | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const load = useCallback(() => {
    let alive = true;
    setLoading(true);
    setError('');
    fetchHealth()
      .then((payload) => {
        if (alive) setData(payload);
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
  }, []);

  useEffect(() => load(), [load]);

  // 按维度分组：保持后端 dimensions 顺序（8 维），只保留有因子的维度。
  const grouped = useMemo(() => {
    if (!data) return [];
    const byDim = new Map<string, EightDimHealthFactor[]>();
    for (const f of data.factors) {
      const list = byDim.get(f.dimension) ?? [];
      list.push(f);
      byDim.set(f.dimension, list);
    }
    const order = data.dimensions.map((d) => d.dimension);
    return order
      .map((dim) => ({
        dimension: dim,
        label: data.dimensions.find((d) => d.dimension === dim)?.label ?? dim,
        factors: byDim.get(dim) ?? [],
      }))
      .filter((g) => g.factors.length > 0);
  }, [data]);

  const minCalendarDays = data?.summary.min_calendar_days ?? 0;

  return (
    <div className="space-y-4">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-[12.5px] font-medium text-slate-200">数据健康矩阵</h2>
          <p className="text-[10px] text-slate-500">
            35 因子可观测状态：覆盖率 / 年龄 / 缺口 / PIT / 退化率 / 价值验证；颜色按严重度分级
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {data?.asset_scope ? <V3Badge variant="default" label={data.asset_scope} /> : null}
          {data?.cached ? <V3Badge variant="default" label="缓存命中" /> : null}
          {typeof data?.build_seconds === 'number' ? (
            <V3Badge variant="default" label={`构建 ${data.build_seconds.toFixed(2)}s`} />
          ) : null}
          <button
            type="button"
            onClick={load}
            className="rounded-lg border border-slate-700 bg-slate-900/50 px-2.5 py-1 text-[10.5px] text-slate-400 transition-colors hover:border-slate-600"
          >
            刷新
          </button>
        </div>
      </header>

      {loading && !data && (
        <div className="h-24 animate-pulse rounded-lg bg-slate-800/40" />
      )}

      {error && (
        <V3Empty title="健康矩阵暂不可用" description={`${error}；可稍后刷新重试（FAIL-OPEN，不伪造数据）`} />
      )}

      {data && data.ok && (
        <>
          {/* 汇总概览 */}
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
            {[
              { k: '因子总数', v: String(data.summary.total) },
              { k: '可用', v: String(data.summary.available) },
              { k: '不可用', v: String(data.summary.unavailable) },
              { k: '陈旧', v: String(data.summary.stale) },
              { k: 'PIT 不安全', v: String(data.summary.pit_unsafe) },
              { k: '最小日历天数', v: String(data.summary.min_calendar_days) },
            ].map((item) => (
              <div key={item.k} className="rounded-lg border border-slate-800 bg-slate-900/40 px-2.5 py-2">
                <dt className="text-[9.5px] text-slate-500">{item.k}</dt>
                <dd className="mt-0.5 font-mono text-[15px] text-slate-200">{item.v}</dd>
              </div>
            ))}
          </div>

          {/* 按维度分组表格 */}
          {grouped.map((group) => (
            <section key={group.dimension} className="rounded-xl border border-slate-800 bg-slate-900/40 p-3">
              <header className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-[12px] font-medium text-slate-200">
                  <span className="mr-1.5 font-mono text-indigo-300">{group.dimension}</span>
                  {group.label}
                </h3>
                <span className="text-[9.5px] text-slate-500">
                  {group.factors.filter((f) => f.status === 'available').length}/{group.factors.length} 可用
                </span>
              </header>
              <div className="overflow-x-auto">
                <table className="w-full border-collapse">
                  <thead>
                    <tr className="border-b border-slate-800">
                      {['因子', '状态', '当下方向/事件', '覆盖', '年龄', '缺口', 'PIT', '退化', '价值验证'].map((c) => (
                        <th key={c} className="px-2 py-1 text-left text-[9px] font-normal text-slate-500">
                          {c}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {group.factors.map((f) => {
                      const cls = classify(f);
                      const gap = gapDays(f, minCalendarDays);
                      const vvs = f.value_validation_status ?? '';
                      return (
                        <tr key={`${f.dimension}-${f.factor}`} className="border-b border-slate-800/50 last:border-0">
                          <td className="px-2 py-1 text-[10px]">
                            <button
                              type="button"
                              onClick={() => onDrill?.(f.dimension, f.factor)}
                              disabled={!onDrill}
                              title={onDrill ? `下钻到 ${f.factor} 的图表时序` : f.factor}
                              className={`font-mono text-left ${
                                onDrill
                                  ? 'text-indigo-300 hover:text-indigo-200 hover:underline'
                                  : 'cursor-default text-slate-300'
                              }`}
                            >
                              {f.factor}
                            </button>
                          </td>
                          <td className="px-2 py-1">
                            <span className={`inline-block rounded border px-1.5 py-0.5 text-[8.5px] ${TONE_STYLE[cls.tone]}`}>
                              {cls.label}
                            </span>
                            {f.warming_up ? (
                              <span className="ml-1 inline-block rounded border border-amber-500/30 bg-amber-500/10 px-1.5 py-0.5 text-[8.5px] text-amber-300">
                                积累中 {f.n_calendar_days ?? 0}d
                              </span>
                            ) : null}
                          </td>
                          <td className="px-2 py-1">
                            <CurrentAssessmentCell factor={f} />
                          </td>
                          <td className="px-2 py-1 text-right font-mono text-[10px] text-slate-300">
                            {fmtPct(f.coverage_ratio)}
                          </td>
                          <td className="px-2 py-1 text-right font-mono text-[10px] text-slate-300">
                            {fmtAge(f.age_days)}
                          </td>
                          <td className="px-2 py-1 text-right font-mono text-[10px] text-slate-400">
                            {gap > 0 ? `${gap}d` : '—'}
                          </td>
                          <td className="px-2 py-1 text-center text-[9.5px]">
                            {f.pit_unsafe ? (
                              <span className="text-orange-300">不安全</span>
                            ) : (
                              <span className="text-slate-600">安全</span>
                            )}
                          </td>
                          <td className="px-2 py-1 text-right font-mono text-[10px] text-slate-300">
                            {fmtDegenerate(f.degenerate_ratio)}
                          </td>
                          <td className="px-2 py-1 text-[9.5px] text-slate-400">
                            {VALUE_STATUS_LABEL[vvs] ?? vvs ?? '—'}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>
          ))}

          <p className="text-[10px] leading-relaxed text-slate-500">
            颜色分级：不可用(红) / 陈旧(黄) / PIT 不安全(橙) / 低覆盖&lt;80%(黄) / 退化&gt;50%(紫) / 正常(绿)；
            「缺口」= 距最小日历天数阈值的差额（纯展示派生）；「当下方向/事件」仅 C4 按最新真实观测给出，
            与历史健康判定分离且未校准，不代表今日新发布；点击因子名下钻到其图表时序。
            前端零统计重算，所有数值来自 23 域健康端点。
          </p>
        </>
      )}
    </div>
  );
}

export default EightDimHealthPanel;
