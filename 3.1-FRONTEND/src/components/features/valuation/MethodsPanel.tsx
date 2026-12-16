'use client';

import { useQuery } from '@tanstack/react-query';
import { getMethods } from '@/lib/valuation/api';
import { formatRatio } from './format';

export function MethodsPanel() {
  const query = useQuery({
    queryKey: ['valuation', 'methods'],
    queryFn: ({ signal }) => getMethods(signal),
    staleTime: 250_000,
    retry: false,
  });
  if (query.isLoading) return <div className="h-64 animate-pulse rounded-xl bg-slate-800/40" />;
  if (query.isError || !query.data) {
    return <div className="rounded-xl border border-red-900/50 p-5 text-xs text-red-300">方法口径暂时不可用。</div>;
  }
  const data = query.data;
  const macro = data.macro || {};
  return (
    <div className="space-y-4">
      <div className="grid gap-3 md:grid-cols-3">
        <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 text-xs text-slate-300">
          <p className="text-[10px] text-slate-500">真实 / 补维约束</p>
          <p className="mt-2">真实方法权重 ≥ {formatRatio(data.real_weight_min_ratio)}</p>
          <p className="mt-1">补维权重 ≤ {formatRatio(data.imputed_weight_max_ratio)}</p>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 text-xs text-slate-300">
          <p className="text-[10px] text-slate-500">Quality gate</p>
          <p className="mt-2">缺失或 quality score &lt; {data.quality?.weak_threshold}：{data.quality?.weak_gate}</p>
          <p className="mt-1">其余：{data.quality?.full_gate}</p>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 text-xs text-slate-300">
          <p className="text-[10px] text-slate-500">纵向历史</p>
          <p className="mt-2">{data.vertical_min_history} 周起可计算，{data.bootstrap?.full_history || 180} 周为完整历史</p>
          <p className="mt-1 text-amber-300">短历史结果降低置信度，不代表完整周期结论</p>
        </div>
      </div>

      <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 text-xs leading-6 text-slate-400">
        <h2 className="mb-2 text-sm font-semibold text-slate-200">统计口径</h2>
        <p>宏观 β：月度至少 {macro.min_monthly_observations} 个、季度至少 {macro.min_quarterly_observations} 个完整观测；最多 {macro.max_predictors} 个预测变量，Newey-West lag={macro.nw_lag}。</p>
        <p>β 先验 N({macro.prior_mean}, {macro.prior_variance})；CI 含 0 或 |t|&lt;{macro.zero_beta_abs_t_below} 时 β=0；{macro.zero_beta_abs_t_below}≤|t|&lt;{macro.shrink_abs_t_below} 且 CI 不含 0 时减半；|t|≥{macro.shrink_abs_t_below} 且 CI 不含 0 才可显著。</p>
        <p>Bootstrap：至少 {data.bootstrap.min_history} 周，{data.bootstrap.iterations} 次 / block {data.bootstrap.block_size} 周 / {formatRatio(data.bootstrap.confidence)}。</p>
        <p>方法独立区间假设：<code className="text-amber-300">{data.bootstrap.method_independence_assumption}</code>。</p>
        <p className="mt-2 font-mono text-[11px] text-slate-500">低估分：{data.undervalued_score_formula}</p>
      </section>

      <section className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/50">
        <div className="flex items-center justify-between p-4">
          <h2 className="text-sm font-semibold text-slate-200">Peer group 配置权重</h2>
          <span className="text-[10px] text-slate-500">updated_at: {data.registry_updated_at || '—'}</span>
        </div>
        <table className="w-full min-w-[760px] text-left text-xs">
          <thead className="text-[10px] text-slate-500">
            <tr>{['可比组', '类别', 'leader', '成员', '配置权重'].map((h) => <th key={h} className="px-3 py-2 font-normal">{h}</th>)}</tr>
          </thead>
          <tbody>
            {data.peer_groups.map((group) => (
              <tr key={group.peer_group} className="border-t border-slate-800/70 text-slate-300">
                <td className="px-3 py-3 font-mono text-indigo-300">{group.peer_group}</td>
                <td className="px-3 py-3">{group.asset_class}</td>
                <td className="px-3 py-3">{group.leader}</td>
                <td className="px-3 py-3">{group.member_count}</td>
                <td className="px-3 py-3">
                  <div className="flex flex-wrap gap-1.5">
                    {Object.entries(group.configured_weights || {}).map(([method, weight]) => (
                      <span key={method} className="rounded bg-slate-800 px-2 py-1 text-[10px]">
                        {method}: {formatRatio(weight)}
                      </span>
                    ))}
                    {!Object.keys(group.configured_weights || {}).length && <span className="text-slate-500">—</span>}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      <p className="rounded-lg bg-amber-950/20 p-3 text-xs text-amber-300">{data.notice || '配置不等于验证'}</p>
    </div>
  );
}
