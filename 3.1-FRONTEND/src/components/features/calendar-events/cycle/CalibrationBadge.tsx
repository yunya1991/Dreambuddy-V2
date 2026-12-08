'use client';

export interface CalibrationAdmission {
  admitted: boolean;
  label?: string;
  reasons?: string[];
  n?: number;
  shadow_events?: number;
}

export interface CalibrationPoint {
  point?: number | null;
  ci_low?: number | null;
  ci_high?: number | null;
}

export interface CalibrationDriftPoint {
  point?: number | null;
  alert?: boolean;
  n_reference?: number | null;
  n_current?: number | null;
}

export interface CalibrationGroup {
  event_type: string;
  bucket: string;
  n: number;
  hit_rate?: CalibrationPoint | null;
  brier?: CalibrationPoint | null;
  intervals?: Record<string, { coverage_80?: CalibrationPoint | null }> | null;
  ece?: CalibrationPoint | null;
  drift?: Record<string, CalibrationDriftPoint | null> | null;
  admission?: CalibrationAdmission | null;
}

export interface CalibrationData {
  overall: CalibrationAdmission | null;
  groups: CalibrationGroup[];
}

interface CalibrationBadgeProps {
  overall: CalibrationAdmission | null;
  groups?: CalibrationGroup[];
}

const REASON_LABELS: Record<string, string> = {
  low_n: '样本量不足',
  shadow_lt_50: '影子事件不足 50',
  hit_wilson_not_above_50: '命中率 CI 下界未超过 50%',
  matrix_baseline_missing: '缺矩阵基线',
  brier_not_improved: 'Brier 未改善',
  coverage_outside_70_90: '80% 区间覆盖率超范围',
  coverage_ci_too_wide: '覆盖率 CI 过宽',
};

function finite(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

function pct(value: number | null | undefined, digits = 1): string {
  return finite(value) ? `${(value * 100).toFixed(digits)}%` : '—';
}

function decimal(value: number | null | undefined): string {
  return finite(value) ? value.toFixed(3) : '—';
}

function ci(point: CalibrationPoint | null | undefined): string {
  return finite(point?.ci_low) && finite(point?.ci_high)
    ? `95% CI [${pct(point.ci_low)}, ${pct(point.ci_high)}]`
    : '95% CI —';
}

function GroupCard({ group }: { group: CalibrationGroup }) {
  const lowN = group.n < 8;
  const coverage = group.intervals?.['20d']?.coverage_80;
  return (
    <article
      data-testid={`calibration-group-${group.event_type}-${group.bucket}`}
      className={`min-w-0 rounded-lg border border-slate-700/50 bg-slate-900/30 p-2.5 ${
        lowN ? 'opacity-50 grayscale' : ''
      }`}
    >
      <div className="flex flex-wrap items-center gap-2 text-[11px]">
        <span className="font-medium uppercase text-slate-300">{group.event_type}</span>
        <span className="break-all text-slate-500">{group.bucket}</span>
        <span className="text-slate-400">n={group.n}</span>
        {lowN && <span className="text-slate-400">低样本</span>}
        {!lowN && group.n < 20 && <span className="text-amber-400/80">准入低样本</span>}
      </div>
      <div className="mt-2 grid grid-cols-2 lg:grid-cols-4 gap-2">
        <div className="rounded bg-slate-800/50 p-2">
          <div className="text-[10px] text-slate-500">方向命中率</div>
          <div className="text-xs text-slate-200">{pct(group.hit_rate?.point)}</div>
          <div className="text-[9px] text-slate-500">{ci(group.hit_rate)}</div>
        </div>
        <div className="rounded bg-slate-800/50 p-2">
          <div className="text-[10px] text-slate-500">Brier</div>
          <div className="text-xs text-slate-200">{decimal(group.brier?.point)}</div>
          <div className="text-[9px] text-slate-500">n={group.n}</div>
        </div>
        <div className="rounded bg-slate-800/50 p-2">
          <div className="text-[10px] text-slate-500">80% 区间覆盖率</div>
          <div className="text-xs text-slate-200">{pct(coverage?.point)}</div>
          <div className="text-[9px] text-slate-500">{ci(coverage)}</div>
        </div>
        <div className="rounded bg-slate-800/50 p-2">
          <div className="text-[10px] text-slate-500">ECE</div>
          <div className="text-xs text-slate-200">{decimal(group.ece?.point)}</div>
          <div className="text-[9px] text-slate-500">n={group.n}</div>
        </div>
      </div>
      {group.drift && Object.keys(group.drift).length > 0 && (
        <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[10px] text-slate-500">
          <span>漂移</span>
          {Object.entries(group.drift).map(([key, value]) => {
            const point = value?.point;
            const alert = value?.alert === true || (finite(point) && point > 0.2);
            return (
              <span key={key} className={alert ? 'text-amber-400' : ''}>
                {key} PSI={decimal(point)} · {alert ? '告警' : '正常'} · n_ref=
                {value?.n_reference ?? '—'} · n_current={value?.n_current ?? '—'}
              </span>
            );
          })}
          <span>n={group.n}</span>
        </div>
      )}
      {group.admission?.reasons && group.admission.reasons.length > 0 && (
        <div className="mt-2 flex flex-wrap items-center gap-1 text-[10px] text-amber-300/80">
          <span>准入原因</span>
          {group.admission.reasons.map((reason) => (
            <span key={reason} className="rounded bg-amber-500/10 px-1.5 py-0.5">
              {REASON_LABELS[reason] || reason}
            </span>
          ))}
        </div>
      )}
    </article>
  );
}

export function CalibrationBadge({ overall, groups = [] }: CalibrationBadgeProps) {
  const admitted = overall?.admitted === true;
  return (
    <section
      aria-label="校准诊断"
      className={`min-w-0 rounded-lg border p-3 space-y-2 ${
        admitted ? 'border-indigo-500/30 bg-indigo-500/5' : 'border-amber-500/30 bg-amber-500/5'
      }`}
    >
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-xs font-semibold text-slate-200">校准诊断</h2>
        <span
          className={`rounded border px-2 py-0.5 text-[10px] ${
            admitted
              ? 'border-indigo-500/40 bg-indigo-500/10 text-indigo-300'
              : 'border-amber-500/40 bg-amber-500/10 text-amber-300'
          }`}
        >
          {admitted ? '历史校准参考' : '样本不足/未过准入门，仅供参考'}
        </span>
        {admitted && <span className="text-[10px] text-amber-400">仍未参与实盘</span>}
        {finite(overall?.n) && <span className="text-[10px] text-slate-500">n={overall.n}</span>}
      </div>
      {!admitted && overall?.reasons && overall.reasons.length > 0 && (
        <div className="flex flex-wrap gap-1 text-[10px] text-amber-300/80">
          {overall.reasons.map((reason) => (
            <span key={reason} className="rounded bg-amber-500/10 px-1.5 py-0.5">
              {REASON_LABELS[reason] || reason}
            </span>
          ))}
        </div>
      )}
      {groups.length > 0 ? (
        <div className="min-w-0 space-y-2">
          {groups.map((group) => (
            <GroupCard key={`${group.event_type}-${group.bucket}`} group={group} />
          ))}
        </div>
      ) : (
        <p className="text-[11px] text-slate-500">暂无逐事件 × 资产桶校准分组。</p>
      )}
    </section>
  );
}

export default CalibrationBadge;
