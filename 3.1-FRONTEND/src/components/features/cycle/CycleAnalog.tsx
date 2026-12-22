'use client';

// 类比推演（SPEC-64 M0-A3）· cycles 工作台第 6 Tab
// 数据源：/api/cycle/analog（40/cycle_predict.json + cycle_analog_backtest.json 白名单透传）
// 红线：① V5 回测 verdict=no_edge → 类比档位只作「历史比较描述」，不作配置信号；
//      ② 只显示相对基准的 pp 偏离，不出现绝对仓位/买卖动作/目标价；
//      ③ 缺失即灰显，禁止补造；④ 前端零重算（百分比/条形仅为展示换算）

import type { ReactNode } from 'react';
import { useAnalog } from './useAnalog';
import {
  ANALOG_COMPOSE_LABEL,
  ANALOG_DIM_ORDER,
  ANALOG_DISCLAIMER_TEXT,
  ANALOG_GRADE_LABEL,
  ANALOG_LABEL_TONE,
  ANALOG_REASON_LABEL,
  ANALOG_TIER_LABEL,
  SIM_PART_LABEL,
  SIM_PART_ORDER,
  SIM_PART_WEIGHT,
  SYNTHESIS_MODE_LABEL,
  type AnalogAssetRow,
  type AnalogCase,
  type AnalogCrossSection,
  type AnalogForecast,
  type AnalogLayerEffect,
  type AnalogTimelineRow,
} from '@/lib/cycle-analog';
import { PHASE_LABEL } from '@/lib/cycle-forecast';

const CLASS_LABEL: Record<string, string> = {
  CASH: '现金',
  CRYPTO: '加密',
  GOLD: '黄金',
  US_EQ: '美股全市场',
  US_SEC: '美股科技',
  CN_EQ: 'A股',
  BOND: '债券',
  COMM: '商品',
};

const DIM_CN: Record<string, string> = {
  cycle: '周期',
  fund: '基本',
  tech: '技术',
  senti: '情绪',
  macro: '宏观',
};

/** 条形满格 pp：与 allocation_tilt.constraints.max_single_tilt_pp 同源（3pp） */
const PP_SCALE = 3;
function pct(v: number | null | undefined, digits = 2): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—';
  return `${v > 0 ? '+' : ''}${(v * 100).toFixed(digits)}%`;
}

function ppPair(range: [number, number] | null): string {
  if (!range) return '—';
  const sign = (v: number) => `${v > 0 ? '+' : ''}${v.toFixed(2)}`;
  return `${sign(range[0])} ~ ${sign(range[1])} pp`;
}

function num(v: number | null | undefined, digits = 2): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—';
  return v.toFixed(digits);
}

function barPct(v: number, scale: number): number {
  return Math.min((Math.abs(v) / scale) * 50, 50);
}

/** 配比（%）：产物直读，只做百分号格式化 */
function weightPct(v: number | null | undefined): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—';
  return `${v.toFixed(2)}%`;
}

function ppSigned(v: number | null | undefined): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—';
  return `${v > 0 ? '+' : ''}${v.toFixed(2)} pp`;
}

/** A3a 排序：档位 ↓ → tilt_pp ↓ → 基准配比 ↓（同档正倾斜优先，再比权重） */
function sortForTilt(rows: AnalogAssetRow[], baseWeights: Record<string, number | null>): AnalogAssetRow[] {
  return [...rows].sort((a, b) => {
    const ga = a.grade ?? 0;
    const gb = b.grade ?? 0;
    if (gb !== ga) return gb - ga;
    const ta = a.tiltPp ?? 0;
    const tb = b.tiltPp ?? 0;
    if (tb !== ta) return tb - ta;
    return (baseWeights[b.asset] ?? -1) - (baseWeights[a.asset] ?? -1);
  });
}

/** 倾斜条：以中线为 0，向右绿（偏增）/向左红（偏减）；0 显灰平条 */
function TiltBar({ range }: { range: [number, number] | null }) {
  const mag = range ? Math.max(Math.abs(range[0]), Math.abs(range[1])) : 0;
  const positive = range ? range[1] > 0 : false;
  if (mag <= 0) {
    return (
      <div className="relative h-[9px] w-full rounded bg-slate-800/70">
        <span className="absolute left-1/2 top-[-3px] h-[15px] w-px bg-slate-600" />
        <span className="absolute left-1/2 top-0 h-full w-[3px] -translate-x-1/2 rounded bg-slate-600" />
      </div>
    );
  }
  const width = `${barPct(mag, PP_SCALE)}%`;
  return (
    <div className="relative h-[9px] w-full rounded bg-slate-800/70">
      <span className="absolute left-1/2 top-[-3px] h-[15px] w-px bg-slate-600" />
      {positive ? (
        <span
          className="absolute top-0 h-full rounded bg-gradient-to-r from-emerald-700 to-emerald-400"
          style={{ left: '50%', width }}
        />
      ) : (
        <span
          className="absolute top-0 h-full rounded bg-gradient-to-l from-rose-700 to-rose-400"
          style={{ right: '50%', width }}
        />
      )}
    </div>
  );
}

function Card({ title, hint, testId, children }: { title: string; hint?: string; testId?: string; children: ReactNode }) {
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

function Badge({ text, tone }: { text: string; tone?: string }) {
  return (
    <span
      className={`inline-block whitespace-nowrap rounded-full border px-1.5 py-[1px] text-[9.5px] ${
        tone ?? 'border-slate-700 bg-slate-800/40 text-slate-400'
      }`}
    >
      {text}
    </span>
  );
}

function tierTone(tier: string | null | undefined): string {
  if (tier === 'validated') return 'border-emerald-500/45 bg-emerald-500/10 text-emerald-300';
  if (tier === 'insufficient') return 'border-slate-700 bg-slate-800/40 text-slate-500';
  return 'border-amber-500/45 bg-amber-500/10 text-amber-300';
}

/** A3a 单行：配比（基准 → 倾斜后）/ 档位条 / 类比描述徽标；点击 summary 展开对应 A3b 类比卡 */
function TiltRow({
  row,
  horizon,
  showPred,
  basePct,
  afterPct,
}: {
  row: AnalogAssetRow;
  horizon: number | null;
  showPred: boolean;
  basePct: number | null;
  afterPct: number | null;
}) {
  const grade = row.grade ?? 0;
  const maintain = grade === 0;
  const label = row.label ?? '无方向';
  const hasWeight = basePct !== null;
  return (
    <details data-testid={`analog-row-${row.asset}`} className="group border-b border-dotted border-slate-800 py-2.5 last:border-0">
      <summary className="grid cursor-pointer list-none grid-cols-1 items-center gap-1.5 sm:grid-cols-[112px_1fr_210px_132px] sm:gap-3">
        <span className="text-[12.5px] font-semibold text-slate-200">
          {row.asset}
          <span className="block text-[10px] font-normal text-slate-500">{CLASS_LABEL[row.asset] ?? '—'}</span>
        </span>

        <TiltBar range={maintain ? null : row.ppRange} />

        <span className="text-[11.5px] text-slate-400">
          <span className="block whitespace-nowrap font-mono text-[11.5px]">
            {hasWeight ? (
              <>
                <span className="text-slate-500">{weightPct(basePct)}</span>
                <span className="mx-1 text-slate-600">→</span>
                <span className="text-slate-200">{weightPct(afterPct)}</span>
                <span
                  className={`ml-1.5 ${
                    (row.tiltPp ?? 0) > 0 ? 'text-emerald-300' : (row.tiltPp ?? 0) < 0 ? 'text-rose-300' : 'text-slate-500'
                  }`}
                >
                  {ppSigned(row.tiltPp)}
                </span>
              </>
            ) : (
              <span className="text-slate-600">无基准配比（非 8 类资产）</span>
            )}
          </span>
          <span className={maintain ? 'text-slate-400' : grade > 0 ? 'text-emerald-300' : 'text-rose-300'}>
            {maintain ? '维持基准配置' : `${ANALOG_GRADE_LABEL[String(grade)] ?? '—'} ${ppPair(row.ppRange)}`}
          </span>
          {row.composeReason ? (
            <span className="ml-1 text-[10px] text-slate-500">
              （{ANALOG_COMPOSE_LABEL[row.composeReason] ?? row.composeReason}）
            </span>
          ) : null}
          <span className="mt-0.5 block text-[10.5px] text-slate-500">
            类比描述：pred {showPred ? pct(row.predSelected) : '—（相似度结构退化）'}（对数收益）· n={row.n ?? '—'} · n_eff{' '}
            {num(row.nEff, 1)} · 胜率 {row.wWin === null ? '—' : `${(row.wWin * 100).toFixed(0)}%`}
            {row.reason ? ` · ${ANALOG_REASON_LABEL[row.reason] ?? row.reason}` : ''}
          </span>
        </span>

        <span className="flex flex-wrap gap-1 sm:justify-end">
          <Badge text={label} tone={ANALOG_LABEL_TONE[label]} />
          <Badge text={ANALOG_TIER_LABEL[row.tier ?? ''] ?? '未评估'} tone={tierTone(row.tier)} />
          {row.composeReason === 'signal_conflict' ? (
            <Badge text="冲突" tone="border-sky-500/45 bg-sky-500/10 text-sky-300" />
          ) : null}
          {row.singleSource ? <Badge text="单源" tone="border-sky-500/45 bg-sky-500/10 text-sky-300" /> : null}
        </span>
      </summary>
      <div className="mt-2 sm:pl-1">
        <AnalogCard row={row} horizon={horizon} showPred={showPred} testIdPrefix="analog-row-case" />
      </div>
    </details>
  );
}

/** A3b 历史类比卡：案例月份 + 强度推导 + 案例分散度（逐案相似度未落盘 → 不展示，不补造） */
function AnalogCard({
  row,
  horizon,
  showPred,
  testIdPrefix = 'analog-case',
}: {
  row: AnalogAssetRow;
  horizon: number | null;
  showPred: boolean;
  testIdPrefix?: string;
}) {
  if (!row.n || row.n <= 0) {
    return (
      <div data-testid={`${testIdPrefix}-${row.asset}`} className="rounded-lg border border-slate-800 bg-slate-950/40 p-2.5">
        <div className="text-[12px] font-semibold text-slate-300">
          {row.asset} <span className="ml-1 text-[10px] text-slate-500">{CLASS_LABEL[row.asset] ?? '—'}</span>
        </div>
        <div className="mt-1 text-[11px] text-slate-500">
          未进入案例池：{ANALOG_REASON_LABEL[row.reason ?? ''] ?? row.reason ?? '无代理序列'} → 不出方向、不出档位
        </div>
      </div>
    );
  }
  return (
    <details
      data-testid={`${testIdPrefix}-${row.asset}`}
      className="rounded-lg border border-slate-800 bg-slate-950/40 p-2.5"
    >
      <summary className="flex cursor-pointer flex-wrap items-baseline justify-between gap-1.5">
        <span className="text-[12px] font-semibold text-slate-200">
          {row.asset}{' '}
          <span className="ml-1 text-[10px] font-normal text-slate-500">{CLASS_LABEL[row.asset] ?? '—'}</span>
        </span>
        <span className="flex flex-wrap items-center gap-1">
          <Badge text={row.label ?? '无方向'} tone={ANALOG_LABEL_TONE[row.label ?? '无方向']} />
          <Badge text={ANALOG_TIER_LABEL[row.tier ?? ''] ?? '未评估'} tone={tierTone(row.tier)} />
          <span className="text-[10px] text-slate-500">
            {row.analogs.length > 0 ? `${row.analogs.length} 个历史案例` : '无逐案明细'} · 展开
          </span>
        </span>
      </summary>
      <div className="mt-1.5">

      {row.analogs.length > 0 ? (
        <div className="mt-2" data-testid={`${testIdPrefix}-${row.asset}-cases`}>
          <div className="grid gap-1 pb-1 text-[9.5px] text-slate-600 sm:grid-cols-[86px_1fr_132px]">
            <span>历史月 / 相似度</span>
            <span>当时相位 · 五维</span>
            <span className="text-right">后 {horizon ?? '—'} 月各资产</span>
          </div>
          {row.analogs.slice(0, 4).map((c) => (
            <CaseRow key={`${row.asset}-${c.t}`} c={c} horizon={horizon} />
          ))}
          {row.analogs.length > 4 ? (
            <details className="mt-1">
              <summary className="cursor-pointer text-[10px] text-slate-500">
                展开其余 {row.analogs.length - 4} 个案例（共 {row.analogs.length} 个，top-8 按相似度）
              </summary>
              <div className="mt-1">
                {row.analogs.slice(4).map((c) => (
                  <CaseRow key={`${row.asset}-${c.t}-x`} c={c} horizon={horizon} />
                ))}
              </div>
            </details>
          ) : null}
        </div>
      ) : (
        <div className="mt-1.5 flex flex-wrap gap-1">
          {row.sampleMonths.map((m) => (
            <span key={m} className="rounded border border-slate-700 bg-slate-800/50 px-1 py-[1px] font-mono text-[10px] text-slate-400">
              {m}
            </span>
          ))}
          {row.sampleMonths.length === 0 ? <span className="text-[10.5px] text-slate-500">案例月份未落盘</span> : null}
        </div>
      )}

      <dl className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 text-[10.5px] text-slate-500 sm:grid-cols-3">
        <div>
          <dt className="inline">pred（选中轨）</dt>
          <dd className="inline font-mono text-slate-300"> {showPred ? pct(row.predSelected) : '—'}</dd>
        </div>
        <div>
          <dt className="inline">等权轨 pred_equal</dt>
          <dd className="inline font-mono text-slate-300"> {showPred ? pct(row.predEqual) : '—'}</dd>
        </div>
        <div>
          <dt className="inline">核加权轨 pred_kernel</dt>
          <dd className="inline font-mono text-slate-300"> {showPred ? pct(row.predKernel) : '—'}</dd>
        </div>
        <div>
          <dt className="inline">胜率 w_win</dt>
          <dd className="inline font-mono text-slate-300"> {row.wWin === null ? '—' : `${(row.wWin * 100).toFixed(0)}%`}</dd>
        </div>
        <div>
          <dt className="inline">σ（案例标准差）</dt>
          <dd className="inline font-mono text-slate-300"> {num(row.sigmaH, 4)}</dd>
        </div>
        <div>
          <dt className="inline">有效样本 n_eff</dt>
          <dd className="inline font-mono text-slate-300"> {num(row.nEff, 2)}</dd>
        </div>
        <div>
          <dt className="inline">历史等权中位</dt>
          <dd className="inline font-mono text-slate-300"> {pct(row.poolEqualMedian)}</dd>
        </div>
        <div>
          <dt className="inline">strength_adjust</dt>
          <dd className="inline font-mono text-slate-300"> {pct(row.strengthAdjust)}</dd>
        </div>
        <div>
          <dt className="inline">选中轨</dt>
          <dd className="inline font-mono text-slate-300"> {row.variantSelected === 'kernel' ? '核加权' : '等权'}</dd>
        </div>
      </dl>

      <div className="mt-1.5 text-[10.5px] text-slate-500">
        案例分散度 band80：
        <span className="font-mono text-slate-300">
          {' '}
          {pct(row.band80?.q10)} ~ {pct(row.band80?.q90)}
        </span>
        <span className="ml-1 text-slate-600">
          （{row.band80?.interpretation ?? '案例分散度，非预测置信区间'}；样本 {row.n} 个、H={horizon ?? row.horizonMonths ?? '—'} 月）
        </span>
      </div>
      {row.analogs.length === 0 ? (
        <div className="mt-1 text-[10px] text-slate-600">产物未输出逐案明细（analogs[]）→ 只展示池级统计，不补造单案</div>
      ) : null}
      </div>
    </details>
  );
}

/** A3b 逐案行：历史月 + 相似度 / 当时相位与五维 / 后 H 月各资产收益 */
function CaseRow({ c, horizon }: { c: AnalogCase; horizon: number | null }) {
  const dimEntries: Array<[string, number]> = [];
  for (const key of ANALOG_DIM_ORDER) {
    const v = c.dims[key];
    if (typeof v === 'number') dimEntries.push([key, v]);
  }
  const fwdEntries = Object.entries(c.fwdH6).filter((entry): entry is [string, number] => entry[1] !== null);
  const simWidth = Math.max(0, Math.min(1, c.sim ?? 0)) * 100;
  return (
    <div className="grid gap-x-2 gap-y-1 border-t border-slate-800/70 py-1.5 text-[10.5px] sm:grid-cols-[86px_1fr_132px]">
      <div>
        <div className="font-mono text-slate-300">{c.t ?? '—'}</div>
        <div className="text-slate-500">相似度 {num(c.sim, 3)}</div>
        <div className="mt-1 h-[5px] w-full rounded bg-slate-800">
          <div className="h-full rounded bg-gradient-to-r from-sky-700 to-sky-400" style={{ width: `${simWidth}%` }} />
        </div>
      </div>
      <div className="text-slate-500">
        <div>
          当时：基钦 <span className="text-slate-300">{PHASE_LABEL[c.phase ?? ''] ?? c.phase ?? '—'}</span>
        </div>
        <div className="mt-0.5 flex flex-wrap gap-x-2 font-mono text-[10px]">
          {dimEntries.map(([k, v]) => (
            <span key={k}>
              {DIM_CN[k] ?? k} {num(v, 2)}
            </span>
          ))}
          {dimEntries.length === 0 ? <span>五维未落盘</span> : null}
        </div>
      </div>
      <div className="text-slate-500 sm:text-right">
        <div>后 {horizon ?? '—'} 月</div>
        <div className="font-mono text-[10px] text-slate-300">
          {fwdEntries.slice(0, 4).map(([k, v]) => (
            <span key={k} className="ml-0 sm:ml-1.5">
              {k} {pct(v, 1)}
            </span>
          ))}
          {fwdEntries.length === 0 ? <span>未落盘</span> : null}
        </div>
      </div>
    </div>
  );
}

const TERCILE_CN: Record<string, string> = { low: '低档', mid: '中档', high: '高档' };

/** A3b2 层强度分组对照：A = 与当期同档的案例，B = 全部候选（实测比值，无作者系数） */
function LayerEffectTable({ rows }: { rows: AnalogLayerEffect[] }) {
  return (
    <div data-testid="analog-layer-effect-table" className="space-y-3">
      {rows.map((e, idx) => (
        <div key={`${e.layer ?? 'layer'}-${idx}`}>
          <div className="text-[10.5px] text-slate-500">
            层 <span className="text-slate-300">{e.layer ?? '—'}</span> ｜ 层强度口径：{e.strengthSource ?? '未声明'} ｜ 当期{' '}
            <span className="font-mono text-slate-300">{num(e.currentStrength, 3)}</span> →{' '}
            <span className="text-slate-300">{TERCILE_CN[e.tercile ?? ''] ?? e.tercile ?? '—'}</span> ｜
            constraint_ratio <span className="font-mono text-slate-300">{num(e.constraintRatio, 2)}</span> ｜
            band_width_ratio <span className="font-mono text-slate-300">{num(e.bandWidthRatio, 2)}</span> ｜
            authored_coefficient=<span className="font-mono">{String(e.authoredCoefficient)}</span>
          </div>
          <table className="mt-1 w-full text-[10.5px]">
            <thead>
              <tr className="text-slate-500">
                <th className="py-1 pr-2 text-left font-normal">分组</th>
                <th className="py-1 pr-2 text-left font-normal">口径</th>
                <th className="py-1 pr-2 text-right font-normal">n</th>
                <th className="py-1 pr-2 text-right font-normal">n_eff</th>
                <th className="py-1 pr-2 text-right font-normal">pred</th>
                <th className="py-1 pr-2 text-right font-normal">中位</th>
                <th className="py-1 pr-2 text-right font-normal">胜率</th>
                <th className="py-1 pr-2 text-right font-normal">band80</th>
                <th className="py-1 text-right font-normal">宽度</th>
              </tr>
            </thead>
            <tbody>
              {[e.subsetA, e.subsetB].map((s, i) => (
                <tr key={i} className="border-t border-slate-800/70">
                  <td className="py-1 pr-2 text-slate-300">{i === 0 ? 'A' : 'B'}</td>
                  <td className="py-1 pr-2 text-slate-400">{s.label ?? '—'}</td>
                  <td className="py-1 pr-2 text-right font-mono text-slate-400">{s.n ?? '—'}</td>
                  <td className="py-1 pr-2 text-right font-mono text-slate-400">{num(s.nEff, 2)}</td>
                  <td className="py-1 pr-2 text-right font-mono text-slate-300">{pct(s.pred, 2)}</td>
                  <td className="py-1 pr-2 text-right font-mono text-slate-400">{pct(s.median, 2)}</td>
                  <td className="py-1 pr-2 text-right font-mono text-slate-400">
                    {s.winRate === null ? '—' : `${(s.winRate * 100).toFixed(0)}%`}
                  </td>
                  <td className="py-1 pr-2 text-right font-mono text-slate-400">
                    {pct(s.band80?.[0], 1)} ~ {pct(s.band80?.[1], 1)}
                  </td>
                  <td className="py-1 text-right font-mono text-slate-400">{num(s.bandWidth, 3)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {e.note ? <div className="mt-0.5 text-[10px] text-slate-600">{e.note}</div> : null}
        </div>
      ))}
      <div className="text-[10px] text-slate-600">
        只展示 A÷B 的实测比值；样本不足（n_eff&lt;5）显示「—」，不补默认值，也不引入任何权重。
      </div>
    </div>
  );
}

/** A3c 季度配额时间线：同季度只取 max(rev)，历史行不回写 */
function TimelineTable({
  rows,
  forecast,
  asOfQuarter,
  paramsVersion,
}: {
  rows: AnalogTimelineRow[];
  forecast: AnalogForecast | null;
  asOfQuarter: string | null;
  paramsVersion: string | null;
}) {
  const bump = (row: AnalogTimelineRow) => {
    const add: string[] = [];
    const cut: string[] = [];
    const keep: string[] = [];
    for (const [asset, grade] of Object.entries(row.grades)) {
      const action = row.actions[asset] ?? null;
      const g = grade ?? 0;
      const text = `${asset} ${g > 0 ? `+${g}` : g}`;
      if (g > 0 || action === 'add') add.push(text);
      else if (g < 0 || action === 'reduce') cut.push(text);
      else keep.push(asset);
    }
    return { add, cut, keep };
  };
  return (
    <div data-testid="analog-timeline-table">
      <div className="mb-1 text-[10.5px] text-slate-500">
        截至季度 {asOfQuarter ?? '—'} ｜ params_version {paramsVersion ?? '—'} ｜ 每周季度运行一次累加，同季度只取 rev 最大行
      </div>
      <table className="w-full text-[10.5px]">
        <thead>
          <tr className="text-slate-500">
            <th className="py-1 pr-2 text-left font-normal">季度</th>
            <th className="py-1 pr-2 text-right font-normal">rev</th>
            <th className="py-1 pr-2 text-left font-normal">相位组合</th>
            <th className="py-1 pr-2 text-right font-normal">综合分</th>
            <th className="py-1 pr-2 text-left font-normal">增</th>
            <th className="py-1 pr-2 text-left font-normal">减</th>
            <th className="py-1 pr-2 text-left font-normal">维持</th>
            <th className="py-1 text-right font-normal">tier</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const b = bump(row);
            return (
              <tr key={`${row.quarter}-${row.rev}`} className="border-t border-slate-800/70 align-top">
                <td className="py-1 pr-2 font-mono text-slate-200">{row.quarter ?? '—'}</td>
                <td className="py-1 pr-2 text-right font-mono text-slate-500">
                  {row.rev ?? '—'}
                  {row.supersedesRev !== null ? <span className="text-slate-600"> ←{row.supersedesRev}</span> : null}
                </td>
                <td className="py-1 pr-2 font-mono text-[10px] text-slate-400">{row.phaseKey ?? '—'}</td>
                <td className="py-1 pr-2 text-right font-mono text-slate-300">{num(row.composite, 3)}</td>
                <td className="py-1 pr-2 text-emerald-300">{b.add.length > 0 ? b.add.join(' · ') : '—'}</td>
                <td className="py-1 pr-2 text-rose-300">{b.cut.length > 0 ? b.cut.join(' · ') : '—'}</td>
                <td className="py-1 pr-2 text-slate-500">{b.keep.length > 0 ? b.keep.join(' · ') : '—'}</td>
                <td className="py-1 text-right text-slate-500">{ANALOG_TIER_LABEL[row.tier ?? ''] ?? row.tier ?? '—'}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <div className="mt-1 text-[10px] text-slate-600">
        {rows[rows.length - 1]?.note ?? '档位为相对基准的档，不含绝对仓位；缺失字段显示「—」，不补造。'}
      </div>

      {forecast && forecast.rows.length > 0 ? (
        <div className="mt-3 border-t border-slate-800 pt-2" data-testid="analog-timeline-forecast">
          <div className="text-[10.5px] text-slate-500">
            未来 {forecast.horizonQuarters ?? forecast.rows.length} 个季度推演（基准 {forecast.baseQuarter ?? '—'}）｜
            {forecast.scenarioRule ?? '相位按转向概率推进'}
          </div>
          <table className="mt-1 w-full text-[10.5px]">
            <thead>
              <tr className="text-slate-500">
                <th className="py-1 pr-2 text-left font-normal">季度</th>
                <th className="py-1 pr-2 text-left font-normal">相位（场景）</th>
                <th className="py-1 pr-2 text-right font-normal">当季转向</th>
                <th className="py-1 pr-2 text-right font-normal">累计</th>
                <th className="py-1 pr-2 text-right font-normal">综合分</th>
                <th className="py-1 pr-2 text-left font-normal">档位</th>
                <th className="py-1 text-right font-normal">条件 delta（分）</th>
              </tr>
            </thead>
            <tbody>
              {forecast.rows.map((row) => {
                const cond = Object.entries(row.conditionalPp)
                  .filter((e): e is [string, number] => e[1] !== null)
                  .sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]))
                  .slice(0, 3);
                return (
                  <tr key={`fc-${row.quarter}`} className="border-t border-slate-800/70">
                    <td className="py-1 pr-2 font-mono text-slate-300">
                      {row.quarter ?? '—'}
                      <span className="ml-1 rounded border border-sky-500/40 bg-sky-500/10 px-1 text-[9px] text-sky-300">
                        推演
                      </span>
                    </td>
                    <td className="py-1 pr-2 text-slate-400">
                      {PHASE_LABEL[row.phase ?? ''] ?? row.phase ?? '—'}
                      {row.phaseSwitched ? <span className="ml-1 text-[9.5px] text-amber-300">切换</span> : null}
                    </td>
                    <td className="py-1 pr-2 text-right font-mono text-slate-400">
                      {row.pTurn === null ? '—' : `${(row.pTurn * 100).toFixed(0)}%`}
                    </td>
                    <td className="py-1 pr-2 text-right font-mono text-slate-400">
                      {row.cumPTurn === null ? '—' : `${(row.cumPTurn * 100).toFixed(0)}%`}
                    </td>
                    <td className="py-1 pr-2 text-right font-mono text-slate-400">{num(row.composite, 3)}</td>
                    <td className="py-1 pr-2">
                      {Object.entries(row.grades).every(([, g]) => !g) ? (
                        <span className="text-slate-500">维持</span>
                      ) : (
                        <span className="text-slate-300">
                          {Object.entries(row.grades)
                            .filter((e): e is [string, number] => typeof e[1] === 'number' && e[1] !== 0)
                            .map(([asset, g]) => `${asset} ${g > 0 ? `+${g}` : g}`)
                            .join(' · ')}
                        </span>
                      )}
                    </td>
                    <td className="py-1 text-right font-mono text-slate-400">
                      {cond.length === 0
                        ? '—'
                        : cond.map(([k, v]) => `${k} ${v > 0 ? '+' : ''}${v}`).join(' · ')}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <div className="mt-1 text-[10px] text-slate-600">
            {forecast.rows[forecast.rows.length - 1]?.note ??
              '推演行只推进相位场景与条件 delta，档位仍守基准；条件 delta 是相位切换后的分值差，不是 pp、不是档位。'}
          </div>
        </div>
      ) : null}
    </div>
  );
}

function CrossSectionTable({ section, testId }: { section: AnalogCrossSection; testId: string }) {
  if (section.items.length === 0) {
    return <div className="text-[11px] text-slate-500">截面排序产物缺失，灰显不补造</div>;
  }
  const rows = [...section.items].sort((a, b) => (a.rank ?? 999) - (b.rank ?? 999)).slice(0, 6);
  return (
    <div data-testid={testId}>
      <div className="mb-1 text-[10.5px] text-slate-500">
        池 {section.pool ?? '—'} · 方法 {section.method ?? '—'} · 排序键 {section.rankBy ?? '—'} · 覆盖{' '}
        {section.nScored ?? '—'}/{section.n ?? '—'}
      </div>
      <table className="w-full text-[11px]">
        <thead>
          <tr className="text-slate-500">
            <th className="py-1 pr-2 text-left font-normal">#</th>
            <th className="py-1 pr-2 text-left font-normal">标的</th>
            <th className="py-1 pr-2 text-right font-normal">3M</th>
            <th className="py-1 pr-2 text-right font-normal">6M（排序键）</th>
            <th className="py-1 pr-2 text-right font-normal">12M</th>
            <th className="py-1 text-right font-normal">月数</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((it) => (
            <tr key={`${it.ticker}-${it.rank}`} className="border-t border-slate-800/70">
              <td className="py-1 pr-2 font-mono text-slate-500">{it.rank ?? '—'}</td>
              <td className="py-1 pr-2 font-mono text-slate-200">{it.ticker ?? '—'}</td>
              <td className="py-1 pr-2 text-right font-mono text-slate-400">{pct(it.ret3m, 1)}</td>
              <td className="py-1 pr-2 text-right font-mono text-slate-300">{pct(it.ret6m, 1)}</td>
              <td className="py-1 pr-2 text-right font-mono text-slate-400">{pct(it.ret12m, 1)}</td>
              <td className="py-1 text-right font-mono text-slate-500">{it.months ?? '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="mt-1 text-[10px] text-slate-600">{section.note ?? '截面只表示相对强弱，不构成方向预测'}</div>
    </div>
  );
}

/** A3d 四态：判定依据全部来自产物字段，不新增阈值 */
function StateLegend({ counts }: { counts: { dual: number; conflict: number; cross: number; insufficient: number } }) {
  const items = [
    { key: 'dual', label: '① 相位/类比同向', count: counts.dual, desc: '只作披露：档位仍取相位项（类比不参与合成，SPEC-64 A-1）', tone: 'border-emerald-500/40 bg-emerald-500/5 text-emerald-200' },
    { key: 'conflict', label: '② 相位/类比反向', count: counts.conflict, desc: '反向只作披露（reason=signal_conflict），档位仍取相位项', tone: 'border-sky-500/40 bg-sky-500/5 text-sky-200' },
    { key: 'cross', label: '③ 截面模式', count: counts.cross, desc: '历史不足 → 只做同池截面排序，不给方向', tone: 'border-violet-500/40 bg-violet-500/5 text-violet-200' },
    { key: 'insufficient', label: '④ 样本不足', count: counts.insufficient, desc: 'n_eff<5 或无代理序列 → 不出方向与档位', tone: 'border-slate-700 bg-slate-800/30 text-slate-400' },
  ];
  return (
    <div data-testid="analog-state-legend" className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
      {items.map((it) => {
        const active = it.count > 0;
        return (
          <div key={it.key} className={`rounded-lg border p-2 text-[10.5px] ${active ? it.tone : 'border-slate-800 bg-slate-950/30 text-slate-600'}`}>
            <div className="flex items-baseline justify-between gap-1">
              <span className="font-semibold">{it.label}</span>
              <span className="font-mono">{it.count}</span>
            </div>
            <div className={`mt-0.5 ${active ? 'opacity-80' : 'opacity-60'}`}>{it.desc}</div>
          </div>
        );
      })}
    </div>
  );
}

export function CycleAnalog() {
  const { data, isLoading, isError } = useAnalog();

  if (isLoading) {
    return <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-6 text-xs text-slate-500">加载中…</div>;
  }

  if (isError || !data?.success || !data.data) {
    const reason = data?.reason ?? (isError ? '请求失败' : '产物缺失');
    return (
      <div data-testid="analog-degraded" className="rounded-xl border border-amber-600/35 bg-amber-500/5 p-4 text-xs text-amber-200">
        <div className="font-semibold">类比推演数据不可用</div>
        <div className="mt-1 text-[11px] text-amber-300/80">
          原因：{reason}
          {data?.hint ? ` ｜ ${data.hint}` : ''}
        </div>
        <div className="mt-1 text-[11px] text-amber-300/60">缺失即灰显，不补造任何类比数值。</div>
      </div>
    );
  }

  const view = data.data;
  const bt = view.backtest;
  const noEdge = bt?.verdict === 'no_edge';
  const horizon = view.caseLibrary.horizonMonths;
  const withCases = view.assets.filter((a) => (a.n ?? 0) > 0);
  const withoutCases = view.assets.filter((a) => (a.n ?? 0) <= 0);
  const maintainAll = view.assets.every((a) => (a.grade ?? 0) === 0);
  const breakdown = view.caseLibrary.simBreakdown;
  const simVarianceFailed = view.caseLibrary.simVarianceOk === false;
  const showPred = !simVarianceFailed;

  const allMonths = view.assets.flatMap((a) => a.sampleMonths).sort();
  const { startYear, endYear } = view.caseWindow;
  const caseWindowLabel =
    startYear !== null && endYear !== null
      ? `${startYear}-01 – ${endYear}-12（in_sample）`
      : allMonths.length > 0
        ? `${allMonths[0]} – ${allMonths[allMonths.length - 1]}（产物案例月份首尾）`
        : null;

  const stateCounts = {
    dual: view.assets.filter((a) => a.composeReason === 'dual_confirmed').length,
    conflict: view.assets.filter((a) => a.composeReason === 'signal_conflict').length,
    cross: view.sectors.items.length + view.leaders.items.length,
    insufficient: view.assets.filter(
      (a) => a.reason === 'n_eff_lt_5' || a.reason === 'no_proxy' || a.reason === 'metadata_unavailable',
    ).length,
  };

  // A3a：只直显 Top3（当下最看好），其余折叠；折叠表头必须点名偏减资产
  const tiltBase = view.tilt.baseWeights ?? {};
  const tiltAfter = view.tilt.afterWeights ?? {};
  const sortedAssets = sortForTilt(view.assets, tiltBase);
  const topAssets = sortedAssets.slice(0, 3);
  const restAssets = sortedAssets.slice(3);
  const cutAssets = restAssets.filter((a) => (a.grade ?? 0) < 0);
  const hasAnyWeight = Object.keys(tiltBase).length > 0;
  const unallocated = view.tilt.unallocatedPp;

  return (
    <div data-testid="analog-root" className="space-y-3">
      <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-3">
        <div className="flex flex-wrap items-baseline gap-2 text-[11.5px] text-slate-400">
          <span className="text-[13px] font-semibold text-slate-200">类比推演 · M0-A3</span>
          <Badge text="历史比较描述，非预测" tone="border-sky-500/45 bg-sky-500/10 text-sky-300" />
          <Badge text="参考配额 · 非执行指令" tone="border-slate-700 bg-slate-800/40 text-slate-400" />
          <span className="ml-auto text-[10px] text-slate-500">
            as_of {view.asOfMonth ?? '—'} · 数据截止 {view.dataCutoff ?? '—'} · 生成 {view.generatedAt ?? '—'}
          </span>
        </div>
        <div className="mt-1.5 grid gap-1 text-[10.5px] text-slate-500 sm:grid-cols-3">
          <span>
            基准：{view.tilt.baseRef ?? '—'}（{view.tilt.baseAsOf ?? '—'}）
          </span>
          <span data-testid="analog-phase">
            相位口径：引擎实测（{PHASE_LABEL[view.phase.cycle] ?? view.phase.cycle}{' '}
            {PHASE_LABEL[view.phase.phase ?? ''] ?? view.phase.phase ?? '—'}
            {view.phase.phase ? `(${view.phase.phase})` : ''} since {view.phase.since ?? '—'}
            {view.phase.elapsedMonths === null ? '' : `，已 ${view.phase.elapsedMonths} 月`}）
          </span>
          <span data-testid="analog-era">案例年代跨度：{caseWindowLabel ?? '未落盘'}</span>
          <span>
            相似度模式：{SYNTHESIS_MODE_LABEL[view.similarityMode ?? ''] ?? view.similarityMode ?? '—'} · 案例库{' '}
            {view.caseLibrary.nCases ?? '—'} 条（原始 {view.caseLibrary.nRaw ?? '—'}，反向剔除{' '}
            {view.caseLibrary.excludedOppositeDirection ?? '—'}）· H={horizon ?? '—'} 月
          </span>
          <span>案例周期长度 {num(view.caseLibrary.periodMonths, 2)} 月（实测）· 当前相位年龄 {view.caseLibrary.nowAgeMonths ?? '—'} 月</span>
        </div>
      </div>

      {noEdge ? (
        <div
          data-testid="analog-backtest-banner"
          className="rounded-xl border border-rose-600/40 bg-rose-500/10 p-3 text-[11.5px] text-rose-200"
        >
          <div className="font-semibold">回测结论：无增量预测力（verdict = no_edge）→ 类比档位不得作为配置信号</div>
          <div className="mt-1 text-[11px] text-rose-200/85">
            命中率 {bt?.hitRate === null || bt?.hitRate === undefined ? '—' : `${(bt.hitRate * 100).toFixed(2)}%`} ＝ 恒定看多{' '}
            {bt?.alwaysLongRate === null || bt?.alwaysLongRate === undefined ? '—' : `${(bt.alwaysLongRate * 100).toFixed(2)}%`} ｜ edge{' '}
            {pct(bt?.edgeOverAlwaysLong)} ｜ Spearman IC {num(bt?.spearmanIc, 3)} ｜ MAE {num(bt?.maePred, 3)} vs 零基准{' '}
            {num(bt?.maeZeroBaseline, 3)} ｜ 样本 {bt?.nSamples ?? '—'}（有向 {bt?.nDirectional ?? '—'}）。
            <br />
            本页只展示「历史相似案例在当时之后发生了什么」，属于历史比较描述；配置档位仍以「维持基准」为准。
          </div>
        </div>
      ) : null}

      {simVarianceFailed ? (
        <div data-testid="analog-sim-fail" className="rounded-xl border border-rose-600/40 bg-rose-500/10 p-3 text-[11.5px] text-rose-200">
          相似度结构退化（某项标准差 ≤0.01）→ 本期不出方向、不显示 pred，选中轨强制为等权。
        </div>
      ) : null}

      <Card
        title="A3a · 资产倾斜条（Top3 · 其余折叠 · 8 大类）"
        hint={`基准 ${view.tilt.baseRef ?? '—'}（${view.tilt.baseAsOf ?? '—'}）· 合计 ${weightPct(view.tilt.baseTotal)} → ${weightPct(
          view.tilt.afterTotal,
        )}`}
        testId="analog-tilt"
      >
        <div
          data-testid="analog-tilt-mode"
          className="mb-2 rounded-lg border border-slate-800 bg-slate-950/40 px-2.5 py-1.5 text-[11px] text-slate-400"
        >
          {maintainAll
            ? `本期维持基准配置（${view.tilt.wEff === null ? '相位权重不可用' : '各资产 pp 未达 1pp 档位门槛'}）`
            : '本期存在档位偏离'}
          <span className="ml-1.5 text-[10px] text-slate-500">
            w_eff = {view.tilt.wEff === null ? 'null' : num(view.tilt.wEff, 3)} · 原因 {view.tilt.wEffReason ?? '—'} · applied=
            {String(view.tilt.applied)} · 合成规则 {view.tilt.composeRule ?? '—'}
          </span>
        </div>

        {hasAnyWeight ? (
          <div data-testid="analog-tilt-order" className="mb-1.5 text-[10px] text-slate-500">
            配比口径：<span className="font-mono">基准（allocation_plan.json#target {view.tilt.baseQuarter ?? ''}）→ 倾斜后（基准 + tilt_pp）</span>；
            只作参考配额，非执行指令。排序：档位 ↓ → tilt_pp ↓ → 基准配比 ↓，只直显前 3。
          </div>
        ) : (
          <div data-testid="analog-tilt-no-weight" className="mb-1.5 text-[10px] text-amber-300/80">
            基准配比缺失（<span className="font-mono">allocation_plan.json#target</span> 未透传）→ 本节不出配比，不补造。
          </div>
        )}

        {topAssets.map((row) => (
          <TiltRow
            key={row.asset}
            row={row}
            horizon={horizon}
            showPred={showPred}
            basePct={tiltBase[row.asset] ?? null}
            afterPct={tiltAfter[row.asset] ?? null}
          />
        ))}

        {restAssets.length > 0 ? (
          <details data-testid="analog-tilt-more" className="border-b border-dotted border-slate-800 py-2">
            <summary className="cursor-pointer text-[11px] text-slate-400">
              其余 {restAssets.length} 类（折叠）
              {cutAssets.length > 0 ? (
                <>
                  {' '}
                  · 其中 <span className="text-rose-300">{cutAssets.length} 类偏减</span>：
                  {cutAssets
                    .map(
                      (a) =>
                        `${a.asset} ${weightPct(tiltBase[a.asset] ?? null)}→${weightPct(tiltAfter[a.asset] ?? null)}（${ppSigned(
                          a.tiltPp,
                        )} / 档位 ${a.grade ?? 0}）`,
                    )
                    .join('、')}
                </>
              ) : (
                ' · 无偏减档'
              )}
            </summary>
            <div className="mt-1">
              {restAssets.map((row) => (
                <TiltRow
                  key={row.asset}
                  row={row}
                  horizon={horizon}
                  showPred={showPred}
                  basePct={tiltBase[row.asset] ?? null}
                  afterPct={tiltAfter[row.asset] ?? null}
                />
              ))}
            </div>
          </details>
        ) : null}

        <div data-testid="analog-tilt-sum" className="mt-2 border-t border-dashed border-slate-800 pt-1.5 text-[10px] text-slate-500">
          合计校验：基准{' '}
          <span className="font-mono text-slate-300">{weightPct(view.tilt.baseTotal)}</span> → 倾斜后{' '}
          <span className="font-mono text-slate-300">{weightPct(view.tilt.afterTotal)}</span>
          {unallocated !== null && Math.abs(unallocated) > 0.005 ? (
            <>
              ，差额{' '}
              <span className={`font-mono ${unallocated < 0 ? 'text-rose-300' : 'text-emerald-300'}`}>
                {ppSigned(unallocated)} 未分配
              </span>
            </>
          ) : null}
          <span className="ml-1 text-slate-600">
            <code>tilt_pp = w_eff × 条件 delta</code>（引擎已做 CASH 吸收式预算中性投影，Σtilt = 0）；
            前端不归一、不摊平，只有上游异常导致合计 ≠ 100% 时才显示差额。
          </span>
        </div>
        <div className="mt-1.5 rounded-lg border border-slate-800 bg-slate-950/40 px-2.5 py-1.5 text-[10px] text-slate-500">
          <b className="text-slate-400">标注口径</b>：
          <Badge text="单源" tone="border-sky-500/45 bg-sky-500/10 text-sky-300" /> = 该资产不在 8 类加权矩阵内，
          grade_final 直接取 grade_analog，<b>没有相位项参与合成</b>，不得显示「相位 × 类比一致」类文案；
          <Badge text="冲突" tone="border-sky-500/45 bg-sky-500/10 text-sky-300" /> = 相位与类比反向，档位归零；
          <Badge text="负" tone="border-rose-500/45 bg-rose-500/10 text-rose-300" /> = grade_analog=−1（≤−1.0σ 且胜率≤30%），
          文案统一为「偏减」。
        </div>
        <div className="mt-1 text-[10px] text-slate-600">
          本节只看 8 类资产类别：档位 = grade_from_pp(w_eff × 条件 delta)，|pp|&lt;1 → 维持、1–2pp → ±1、&gt;2pp → ±2；配比为
          <b className="text-slate-500">参考配额</b>（基准 → 基准 + tilt_pp），pp 区间为相对基准的百分点偏离，条形满格 = ±
          {PP_SCALE} pp（与产物 constraints.max_single_tilt_pp 同源）。只直显「档位最高 → tilt_pp 最大 → 配比最重」的前 3
          类，其余折叠且表头点名偏减资产；板块与龙头的同池截面排序在下方「审计 · 截面全表」，不混入资产类别。
          点击任一行展开该资产类比卡。
        </div>
      </Card>

      <Card
        title="A3b · 历史类比卡（为什么是「强 / 中 / 弱 / 负」）"
        hint={`案例库 ${view.caseLibrary.nCases ?? '—'} 条 · H=${horizon ?? '—'} 月`}
        testId="analog-cases"
      >
        <div className="mb-2 rounded-lg border border-slate-800 bg-slate-950/40 px-2.5 py-1.5 text-[10.5px] text-slate-500">
          当期状态 → 从 <b className="text-slate-400">{caseWindowLabel ?? '案例库'}</b> 案例库中检索历史月，比较它们之后{' '}
          {horizon ?? '—'} 个月的表现。<b className="text-slate-400">相似度以多维数据强度为主（0.70）</b>：
          <span className="font-mono"> 0.70·五维强度 + 0.15·相位环 + 0.10·方向强度 + 0.05·周期数距离</span>。
          周期标签只做方向粗筛，不参与精确匹配。
        </div>
        <div className="mb-2 text-[10.5px] text-slate-500">
          去重规则 {view.caseLibrary.dedupRule ?? '—'}
          {view.caseLibrary.assetsWithoutProxy.length > 0
            ? ` · 无代理序列：${view.caseLibrary.assetsWithoutProxy.join(' / ')}`
            : ''}
        </div>
        <div className="grid gap-2 lg:grid-cols-2">
          {withCases.map((row) => (
            <AnalogCard key={row.asset} row={row} horizon={horizon} showPred={showPred} />
          ))}
        </div>
        {withoutCases.length > 0 ? (
          <div className="mt-2 grid gap-2 lg:grid-cols-2">
            {withoutCases.map((row) => (
              <AnalogCard key={row.asset} row={row} horizon={horizon} showPred={showPred} />
            ))}
          </div>
        ) : null}
        <div className="mt-2 text-[10px] text-slate-600">
          强度判据（照抄引擎）：n_eff &lt; 5 → 无方向；|pred| &lt; 0.5σ → 无方向；≥1.0σ 且胜率≥70% → 强；≥0.3σ 且胜率≥55% →
          中；≤−1.0σ 且胜率≤30% → 负（文案统一为「偏减」档）。
        </div>
      </Card>

      <Card title="A3b2 · 大周期制约（实测，不是规则）" hint="constraint_ratio = A.pred ÷ B.pred" testId="analog-layer-effect">
        {view.layerEffect.length === 0 ? (
          <div
            data-testid="analog-layer-effect-empty"
            className="rounded-lg border border-dashed border-slate-800 bg-slate-950/40 px-2.5 py-2 text-[11px] text-slate-500"
          >
            产物未输出层强度分组对照（<span className="font-mono">layer_effect</span> /{' '}
            <span className="font-mono">constraint_ratio</span>）→ 本节灰显，不补造约束系数。
            <span className="mt-0.5 block text-[10px] text-slate-600">
              口径约定：即使产出，也只显示 <span className="font-mono">A.pred ÷ B.pred</span> 的实测比值，
              <span className="font-mono">authored_coefficient=false</span>，样本不足（n_eff&lt;5）显示「—」、不补默认值。
            </span>
          </div>
        ) : (
          <LayerEffectTable rows={view.layerEffect} />
        )}
      </Card>

      <Card title="A3c · 季度配额时间线" hint="随时间推进的配额演进（append-only）" testId="analog-timeline">
        {view.timeline === null || view.timeline.rows.length === 0 ? (
          <div
            data-testid="analog-timeline-empty"
            className="rounded-lg border border-dashed border-slate-800 bg-slate-950/40 px-2.5 py-2 text-[11px] text-slate-500"
          >
            产物 <span className="font-mono">allocation_timeline.json</span> 未生成 → 灰显，不补造季度档位。
            <span className="mt-0.5 block text-[10px] text-slate-600">
              生成后按 append-only 展示（同季度只取 max(rev)，历史行不回写；rev 与 params_version 必须同时变）。
            </span>
          </div>
        ) : (
          <TimelineTable
            rows={view.timeline.rows}
            forecast={view.timeline.forecast}
            asOfQuarter={view.timeline.asOfQuarter}
            paramsVersion={view.timeline.paramsVersion}
          />
        )}
      </Card>

      <Card title="A3d · 四种信号态（必须实现）" hint="判定依据全部来自产物字段，不新增阈值" testId="analog-states">
        <StateLegend counts={stateCounts} />
      </Card>

      <Card title="A3-SIM · 类比卡相似度构成（为什么「像」要可解释）" hint="明细" testId="analog-sim-card">
        <table className="w-full text-[10.5px]">
          <thead>
            <tr className="text-slate-500">
              <th className="py-1 pr-2 text-left font-normal">项</th>
              <th className="py-1 pr-2 text-right font-normal">权重</th>
              <th className="py-1 pr-2 text-right font-normal">本次均值</th>
              <th className="py-1 pr-2 text-right font-normal">案例池标准差</th>
              <th className="py-1 text-right font-normal">判据</th>
            </tr>
          </thead>
          <tbody>
            {SIM_PART_ORDER.map((key) => {
              const part = breakdown[key];
              const std = part?.std ?? null;
              return (
                <tr key={key} className="border-t border-slate-800/70">
                  <td className="py-1 pr-2 text-slate-300">{SIM_PART_LABEL[key] ?? key}</td>
                  <td className="py-1 pr-2 text-right font-mono text-slate-400">{num(SIM_PART_WEIGHT[key], 2)}</td>
                  <td className="py-1 pr-2 text-right font-mono text-slate-300">{num(part?.mean ?? null, 4)}</td>
                  <td className="py-1 pr-2 text-right font-mono text-slate-300">{num(std, 4)}</td>
                  <td className="py-1 text-right">
                    <Badge
                      text={std === null ? '缺' : std > 0.01 ? '有方差' : '重构失败'}
                      tone={
                        std === null
                          ? undefined
                          : std > 0.01
                            ? 'border-emerald-500/45 bg-emerald-500/10 text-emerald-300'
                            : 'border-rose-500/45 bg-rose-500/10 text-rose-300'
                      }
                    />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <div className="mt-1 text-[10px] text-slate-600">
          sim_variance_ok = {String(view.caseLibrary.simVarianceOk)} ｜ 四项标准差须全部 &gt; 0.01，否则判重构失败
          {simVarianceFailed ? '（本期退化：不出方向、不显示 pred、轨道强制等权）' : ''}
        </div>
      </Card>

      <details className="rounded-xl border border-slate-800 bg-slate-900/40 p-3">
        <summary className="cursor-pointer text-[12px] font-semibold text-slate-300">
          审计 · ① 五维分项 ② 案例检索明细 ③ 回测指标 ④ 免责与口径（另含 h 标定 / 截面全表 / 约束与缺口）
        </summary>
        <div className="mt-2 space-y-3">
          <div data-testid="analog-audit-factors">
            <div className="mb-1 text-[11px] font-semibold text-slate-400">
              五维打分（as_of {view.factors.asOfMonth ?? '—'}，综合分 {num(view.factors.composite, 4)}）
            </div>
            <table className="w-full text-[10.5px]">
              <thead>
                <tr className="text-slate-500">
                  <th className="py-1 pr-2 text-left font-normal">维度</th>
                  <th className="py-1 pr-2 text-right font-normal">分值 (−1…1)</th>
                  <th className="py-1 pr-2 text-right font-normal">覆盖度</th>
                  <th className="py-1 text-right font-normal">当期权重</th>
                </tr>
              </thead>
              <tbody>
                {ANALOG_DIM_ORDER.map((key) => {
                  const dim = view.factors.dims.find((d) => d.key === key);
                  return (
                    <tr key={key} className="border-t border-slate-800/70">
                      <td className="py-1 pr-2 text-slate-300">{dim?.label ?? key}</td>
                      <td className="py-1 pr-2 text-right font-mono text-slate-300">{num(dim?.score ?? null, 4)}</td>
                      <td className="py-1 pr-2 text-right font-mono text-slate-400">{num(dim?.coverageRatio ?? null, 2)}</td>
                      <td className="py-1 text-right font-mono text-slate-400">{num(view.factors.weightsUsed[key] ?? null, 2)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            <div className="mt-1 text-[10px] text-slate-600">
              权重已重归一：{String(view.factors.weightsRenormalized)} ｜ {view.factors.note ?? '—'}
            </div>
          </div>

          <div data-testid="analog-audit-sim" className="text-[10.5px] text-slate-500">
            相似度构成已上提为 A3-SIM 卡片（四项权重 / 本次均值 / 案例池标准差 / 判据见上方），此处不再重复表格。
          </div>

          <div data-testid="analog-audit-cross">
            <div className="mb-1 text-[11px] font-semibold text-slate-400">截面全表（板块 / 龙头，同池排序）</div>
            <div className="grid gap-3 lg:grid-cols-2">
              <CrossSectionTable section={view.sectors} testId="analog-sector-table" />
              <CrossSectionTable section={view.leaders} testId="analog-leader-table" />
            </div>
            <div className="mt-1 text-[10px] text-slate-600">
              加密（CRYPTO）与现金（CASH）无案例代理序列，不进入类比与截面。
            </div>
          </div>

          <div data-testid="analog-audit-cases">
            <div className="mb-1 text-[11px] font-semibold text-slate-400">案例检索明细（每资产 top-N 命中月 / 同年去重）</div>
            <table className="w-full text-[10.5px]">
              <thead>
                <tr className="text-slate-500">
                  <th className="py-1 pr-2 text-left font-normal">资产</th>
                  <th className="py-1 pr-2 text-left font-normal">命中月份</th>
                  <th className="py-1 text-right font-normal">条数</th>
                </tr>
              </thead>
              <tbody>
                {view.assets.map((a) => (
                  <tr key={a.asset} className="border-t border-slate-800/70">
                    <td className="py-1 pr-2 font-mono text-slate-300">{a.asset}</td>
                    <td className="py-1 pr-2 font-mono text-slate-400">{a.sampleMonths.length > 0 ? a.sampleMonths.join(' / ') : '—'}</td>
                    <td className="py-1 text-right font-mono text-slate-400">{a.sampleMonths.length}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="mt-1 text-[10px] text-slate-600">
              去重规则 {view.caseLibrary.dedupRule ?? '—'} ｜ 排除反向案例 {view.caseLibrary.excludedOppositeDirection ?? '—'} 条 ｜
              案例年代跨度 {caseWindowLabel ?? '未落盘'}
              <span className="mt-0.5 block text-slate-600">
                偏差声明 bias_disclosure（幸存者偏差 / 案例库窗口 / holdout 泄漏检查）产物未落盘 → 本节不展示，不代拟。
              </span>
            </div>
          </div>

          <div>
            <div className="mb-1 text-[11px] font-semibold text-slate-400">h 标定（核带宽）</div>
            <div className="text-[10.5px] text-slate-500">
              h_used {num(view.hCalibration.hUsed, 2)} · h_calibrated {String(view.hCalibration.hCalibrated)} · 选中轨{' '}
              {view.hCalibration.variantSelected === 'kernel' ? '核加权' : '等权'} · kernel_admissible{' '}
              {String(view.hCalibration.kernelAdmissible)} · 锁定原因 {view.hCalibration.lockedReason ?? '—'} · CV MAE{' '}
              {num(view.hCalibration.cvMae, 6)} vs 等权基准 {num(view.hCalibration.equalBaselineMae, 6)}
            </div>
            {view.hCalibration.candidates.length > 0 ? (
              <table className="mt-1 w-full text-[10.5px]">
                <thead>
                  <tr className="text-slate-500">
                    <th className="py-1 pr-2 text-left font-normal">h</th>
                    <th className="py-1 pr-2 text-right font-normal">折数</th>
                    <th className="py-1 pr-2 text-right font-normal">MAE</th>
                    <th className="py-1 text-right font-normal">n_eff 中位</th>
                  </tr>
                </thead>
                <tbody>
                  {view.hCalibration.candidates.map((c) => (
                    <tr key={String(c.h)} className="border-t border-slate-800/70">
                      <td className="py-1 pr-2 font-mono text-slate-300">{num(c.h, 2)}</td>
                      <td className="py-1 pr-2 text-right font-mono text-slate-400">{c.foldsUsed ?? '—'}</td>
                      <td className="py-1 pr-2 text-right font-mono text-slate-300">{num(c.mae, 6)}</td>
                      <td className="py-1 text-right font-mono text-slate-400">{num(c.nEffMedian, 3)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : null}
          </div>

          {bt ? (
            <div data-testid="analog-audit-backtest">
              <div className="mb-1 text-[11px] font-semibold text-slate-400">回测（{bt.spec ?? 'V5'} · holdout 自 {bt.holdoutFrom ?? '—'}）</div>
              <div className="text-[10.5px] text-slate-500">
                verdict {bt.verdict ?? '—'} · 样本 {bt.nSamples ?? '—'}（有向 {bt.nDirectional ?? '—'}）· 命中率{' '}
                {bt.hitRate === null ? '—' : `${(bt.hitRate * 100).toFixed(2)}%`} · 恒定看多{' '}
                {bt.alwaysLongRate === null ? '—' : `${(bt.alwaysLongRate * 100).toFixed(2)}%`} · edge {pct(bt.edgeOverAlwaysLong)} · IC{' '}
                {num(bt.spearmanIc, 4)} · MAE {num(bt.maePred, 6)} vs 零基准 {num(bt.maeZeroBaseline, 6)}
              </div>
              <div className="mt-1 flex flex-wrap gap-1">
                {Object.entries(bt.conditions).map(([k, v]) => (
                  <Badge
                    key={k}
                    text={`${k}=${String(v)}`}
                    tone={
                      v
                        ? 'border-emerald-500/45 bg-emerald-500/10 text-emerald-300'
                        : 'border-rose-500/45 bg-rose-500/10 text-rose-300'
                    }
                  />
                ))}
              </div>
              <div className="mt-1 text-[10px] text-slate-600">
                强度单调性 strength_monotonic：产物未输出 → 未评估（不补造）｜ 信号冲突率 {pct(view.tilt.signalConflictRate, 1)}
              </div>
            </div>
          ) : (
            <div data-testid="analog-audit-backtest" className="text-[10.5px] text-slate-500">
              回测产物缺失：未评估，不补默认值
            </div>
          )}

          <div className="text-[10.5px] text-slate-500">
            <div className="font-semibold text-slate-400">约束与缺口</div>
            <div className="mt-0.5">
              单笔最大倾斜 {String(view.tilt.constraints.max_single_tilt_pp ?? '—')} pp · 总换手上限{' '}
              {String(view.tilt.constraints.max_total_turnover_pp ?? '—')} pp · 现金地板 {String(view.tilt.constraints.cash_floor_pp ?? '—')} pp
            </div>
            {view.warnings.length > 0 ? <div className="mt-0.5">质量告警：{view.warnings.join(' / ')}</div> : null}
            {view.dataGaps.length > 0 ? (
              <ul className="mt-0.5 list-disc pl-4">
                {view.dataGaps.map((gap) => (
                  <li key={gap}>{gap}</li>
                ))}
              </ul>
            ) : null}
          </div>
        </div>
      </details>

      <p data-testid="analog-disclaimer" className="text-[10px] leading-relaxed text-slate-500">
        {ANALOG_DISCLAIMER_TEXT}
        {view.disclaimer ? ` ｜ 引擎免责：${view.disclaimer}` : ''}
      </p>
    </div>
  );
}

export default CycleAnalog;
