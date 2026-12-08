'use client';

import { useEffect, useState } from 'react';

interface Metric {
  mean?: number | null;
  ci_low?: number | null;
  ci_high?: number | null;
  n?: number | null;
}

interface ComparisonGroup {
  key: string;
  n?: number;
  n_clusters?: number;
  brier_vs_analog?: Metric;
  crps_vs_analog?: Metric;
}

interface ComparisonData {
  primary_baseline: 'analog';
  verdict: 'reject';
  shadow: true;
  meta?: { n_joined?: number; seed?: number; b?: number };
  overall?: {
    n?: number;
    n_clusters?: number;
    brier_vs_analog?: Metric;
    brier_vs_matrix?: Metric;
    crps_vs_analog?: Metric;
    coverage_vs_analog?: Metric;
  };
  groups?: ComparisonGroup[];
}

interface Envelope {
  ok: boolean;
  availability: 'ok' | 'partial' | 'none';
  degraded: string[];
  data: ComparisonData | null;
}

const METRICS: Array<{ key: keyof NonNullable<ComparisonData['overall']>; label: string; note: string }> = [
  { key: 'brier_vs_analog', label: 'Brier vs Analog', note: '基线 − 挑战者，正值为挑战者更优' },
  { key: 'brier_vs_matrix', label: 'Brier vs Matrix', note: '基线 − 挑战者，正值为挑战者更优' },
  { key: 'crps_vs_analog', label: 'CRPS vs Analog', note: '基线 − 挑战者，正值为挑战者更优' },
  { key: 'coverage_vs_analog', label: '80% 覆盖率差', note: '挑战者 − 基线，正值为挑战者更高' },
];

function number(value: number | null | undefined, digits = 4): string {
  return typeof value === 'number' && Number.isFinite(value) ? value.toFixed(digits) : '—';
}

function MetricValue({ metric }: { metric?: Metric }) {
  if (!metric) return <span className="text-slate-600">—</span>;
  return (
    <div>
      <div className={typeof metric.mean === 'number' && metric.mean > 0 ? 'text-emerald-400' : 'text-slate-200'}>
        {number(metric.mean)}
      </div>
      <div className="text-[10px] text-slate-500">
        95% CI [{number(metric.ci_low)}, {number(metric.ci_high)}] · n={metric.n ?? '—'}
      </div>
    </div>
  );
}

export function ChallengerComparisonPanel() {
  const [result, setResult] = useState<Envelope | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let alive = true;
    fetch('/api/fundamental/event-cycle/comparison', { cache: 'no-store' })
      .then(async (response) => {
        const body = (await response.json()) as Envelope;
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        return body;
      })
      .then((body) => alive && setResult(body))
      .catch((reason) => alive && setError(String(reason)))
      .finally(() => alive && setLoading(false));
    return () => { alive = false; };
  }, []);

  if (loading) return <div className="text-xs text-slate-500">加载挑战者对照…</div>;
  if (error) return <div className="rounded border border-red-800/40 p-3 text-xs text-red-300">加载失败：{error}</div>;
  if (!result?.data) {
    return (
      <div className="rounded border border-amber-700/40 bg-amber-950/20 p-3 text-xs text-amber-300">
        挑战者实验产物尚未生成（{result?.degraded.join(', ') || 'none'}）；页面不会伪造指标，也不影响 Analog 主基线。
      </div>
    );
  }

  const data = result.data;
  return (
    <div className="space-y-4">
      <div className="rounded-lg border border-amber-600/40 bg-amber-950/20 p-3">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="rounded border border-amber-500/40 px-2 py-0.5 font-semibold text-amber-300">影子观察 · reject</span>
          <span className="text-slate-300">C1：跨组池化 Elastic-net 多分类 Logistic + 分位回归</span>
          <span className="text-slate-500">主基线仍为 {data.primary_baseline}</span>
        </div>
        <p className="mt-2 text-[11px] leading-5 text-amber-200/80">
          本页仅展示预注册 walk-forward 的只读对照。挑战者未通过全组准入门且 CRPS 改善置信区间下界未大于 0，
          因此未晋升、未接入事件门禁或交易链路，不构成交易建议。
        </p>
      </div>

      <div className="text-[11px] text-slate-500">
        配对 event-cluster bootstrap · B={data.meta?.b ?? '—'} · seed={data.meta?.seed ?? '—'} ·
        配对样本 n={data.meta?.n_joined ?? data.overall?.n ?? '—'} · 聚簇 {data.overall?.n_clusters ?? '—'}
      </div>

      <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-4">
        {METRICS.map(({ key, label, note }) => (
          <div key={key} className="rounded-lg border border-slate-700/50 bg-slate-800/30 p-3">
            <div className="text-xs font-semibold text-slate-300">{label}</div>
            <div className="mt-1 text-[10px] text-slate-500">{note}</div>
            <div className="mt-2 text-sm"><MetricValue metric={data.overall?.[key] as Metric | undefined} /></div>
          </div>
        ))}
      </div>

      <div className="overflow-x-auto rounded-lg border border-slate-800">
        <table className="w-full min-w-[760px] text-left text-[11px]">
          <thead className="bg-slate-900/50 text-slate-500">
            <tr><th className="p-2">事件 / 资产组</th><th className="p-2">n / clusters</th><th className="p-2">Brier 差（基线−挑战者）</th><th className="p-2">CRPS 差（基线−挑战者）</th></tr>
          </thead>
          <tbody>
            {(data.groups || []).map((group) => (
              <tr key={group.key} className="border-t border-slate-800 text-slate-300">
                <td className="p-2 font-mono">{group.key}</td>
                <td className="p-2">{group.n ?? '—'} / {group.n_clusters ?? '—'}</td>
                <td className="p-2"><MetricValue metric={group.brier_vs_analog} /></td>
                <td className="p-2"><MetricValue metric={group.crps_vs_analog} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export default ChallengerComparisonPanel;
