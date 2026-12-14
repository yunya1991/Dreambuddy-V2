'use client';

import { useQuery } from '@tanstack/react-query';
import { getHypotheses } from '@/lib/valuation/api';
import type { HypothesisResult } from '@/lib/valuation/types';
import { formatNumber, formatTime, hypothesisStatusLabel } from './format';

const HYPOTHESIS_META: Record<string, { title: string; question: string; minN: number }> = {
  H1: { title: '过早退出改善', question: 'early exit 改善 ≥10pp，且 Calmar 不劣化', minN: 30 },
  H2: { title: '高水位后收益', question: '水位 ≥80 后 30 天平均收益 <0，单边 p<0.10', minN: 30 },
  H3: { title: '催化事件超额', question: '催化后 30 天超额 >0，胜率 ≥55%', minN: 50 },
  H7: { title: '残差化增量', question: 'paired excess ≥5pp 或回撤改善 ≥10%', minN: 30 },
  H9: { title: '区间覆盖率', question: '80% bootstrap 区间覆盖率目标 75%–85%', minN: 30 },
};

function resultN(result: HypothesisResult | undefined, approved: boolean): string {
  if (!result) return '—';
  if (result.status === 'protocol_not_approved' || !approved) return '—（未评估）';
  return String(result.n ?? '—');
}

function HypothesisCard({ id, result, approved }: { id: string; result?: HypothesisResult; approved: boolean }) {
  const meta = HYPOTHESIS_META[id];
  const status = result?.status || 'audit_not_generated';
  return (
    <article className="rounded-xl border border-slate-800 bg-slate-900/50 p-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold text-slate-200">{id} · {meta?.title || id}</h3>
          <p className="mt-1 text-[11px] text-slate-500">{result?.protocol?.primary_threshold || meta?.question}</p>
        </div>
        <span className="shrink-0 rounded bg-slate-800 px-2 py-1 text-[10px] text-slate-300">
          {hypothesisStatusLabel(status)}
        </span>
      </div>
      <div className="mt-4 grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
        <div><p className="text-[10px] text-slate-500">实际评估 n</p><p className="mt-1 text-slate-200">{resultN(result, approved)}</p></div>
        <div><p className="text-[10px] text-slate-500">最小样本</p><p className="mt-1 text-slate-200">{result?.protocol?.min_n || meta?.minN || '—'}</p></div>
        <div><p className="text-[10px] text-slate-500">p / Holm 调整 p</p><p className="mt-1 text-slate-200">{formatNumber(result?.p_value, 3)} / {formatNumber(result?.p_value_adjusted, 3)}</p></div>
        <div><p className="text-[10px] text-slate-500">passed / confirmed</p><p className="mt-1 text-slate-200">{String(result?.passed ?? '—')} / {String(result?.confirmed ?? false)}</p></div>
      </div>
      <div className="mt-3 flex flex-wrap gap-1.5">
        {(result?.degraded || result?.missing || []).map((code) => (
          <code key={code} className="rounded bg-slate-800 px-1.5 py-1 text-[10px] text-amber-300">{code}</code>
        ))}
        {!result?.degraded?.length && !result?.missing?.length && <span className="text-[10px] text-slate-500">无额外缺失码</span>}
      </div>
    </article>
  );
}

export function HypothesesPanel() {
  const query = useQuery({
    queryKey: ['valuation', 'hypotheses'],
    queryFn: ({ signal }) => getHypotheses(signal),
    staleTime: 55_000,
    retry: false,
  });
  if (query.isLoading) return <div className="h-64 animate-pulse rounded-xl bg-slate-800/40" />;
  if (query.isError || !query.data) {
    return <div className="rounded-xl border border-red-900/50 bg-red-950/20 p-5 text-xs text-red-300">假设审计状态暂时不可用。</div>;
  }
  const data = query.data;
  if (data.status === 'audit_not_generated') {
    return (
      <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-6 text-sm text-slate-300">
        尚未生成离线审计报告
        <p className="mt-2 text-xs text-slate-500">首期不现场运行回测，也不把缺失报告解释为策略无效。</p>
      </div>
    );
  }
  if (data.status === 'report_invalid') {
    return <div className="rounded-xl border border-red-900/50 bg-red-950/20 p-5 text-xs text-red-300">审计报告格式或 schema 无效；请检查离线报告。</div>;
  }
  const results = data.report?.hypotheses || {};
  const audit = data.data_audit || {};
  const snapshots = audit.snapshots || {};

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-800 bg-slate-900/50 p-4 text-xs">
        <span className="rounded bg-amber-500/10 px-2 py-1 text-amber-300">{hypothesisStatusLabel(data.status)}</span>
        <span className="text-slate-500">报告时间：{data.generated_at ? formatTime(data.generated_at) : '报告时间未知'}</span>
        <span className="text-slate-500">来源：{data.source || '—'}</span>
        <span className="text-slate-500">协议批准：{data.protocol_approved ? '是' : '否'}</span>
        {data.confirmed && <span className="text-emerald-400">已有假设获确认</span>}
      </div>

      {data.status === 'protocol_not_approved' && (
        <p className="rounded-lg border border-amber-900/40 bg-amber-950/20 p-3 text-xs text-amber-300">
          P1-06 预注册协议尚未批准。以下 n=0 是“未评估”，不是真实样本量为 0；真实数据审计计数单独列示。
        </p>
      )}

      <section className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
        <div className="rounded-lg bg-slate-900 p-3"><p className="text-[10px] text-slate-500">快照文件</p><p className="mt-1 text-slate-200">{snapshots.snapshot_files ?? '—'}</p></div>
        <div className="rounded-lg bg-slate-900 p-3"><p className="text-[10px] text-slate-500">币日</p><p className="mt-1 text-slate-200">{snapshots.coin_days ?? '—'}</p></div>
        <div className="rounded-lg bg-slate-900 p-3"><p className="text-[10px] text-slate-500">v2 准入币日</p><p className="mt-1 text-slate-200">{snapshots.v2_allowed_coin_days ?? '—'}</p></div>
        <div className="rounded-lg bg-slate-900 p-3"><p className="text-[10px] text-slate-500">H2 高水位事件</p><p className="mt-1 text-slate-200">{snapshots.high_waterline_events ?? '—'}</p></div>
      </section>

      <div className="grid gap-3 xl:grid-cols-2">
        {['H1', 'H2', 'H3', 'H7'].map((id) => (
          <HypothesisCard key={id} id={id} result={results[id]} approved={data.protocol_approved} />
        ))}
      </div>

      <article className="rounded-xl border border-slate-800 bg-slate-900/50 p-4">
        <h3 className="text-sm font-semibold text-slate-200">H9 · 区间覆盖率</h3>
        <p className="mt-2 text-xs text-slate-500">
          状态：{hypothesisStatusLabel(data.h9.status)} · 最少 {data.h9.min_observations} 个已完成区间观测 · 目标 {formatNumber((data.h9.target_range?.[0] || 0.75) * 100, 0)}%–{formatNumber((data.h9.target_range?.[1] || 0.85) * 100, 0)}%
        </p>
        <p className="mt-2 text-[10px] text-slate-500">
          {data.h9.status === 'audit_not_generated'
            ? '区间覆盖率审计未生成；bootstrap 区间本身不能证明覆盖率有效。'
            : `报告时间：${data.h9.generated_at ? formatTime(data.h9.generated_at) : '未知'}`}
        </p>
      </article>
    </div>
  );
}
