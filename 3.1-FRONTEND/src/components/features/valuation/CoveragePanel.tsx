'use client';

import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { getCoverage } from '@/lib/valuation/api';
import type { CoverageGroup, CoverageMemberSummary } from '@/lib/valuation/types';
import { formatRatio, formatTime } from './format';

function groupStatusLabel(status: string): string {
  if (status === 'closed') return '已关闭';
  if (status === 'partial') return '部分覆盖';
  if (status === 'insufficient_members') return '成员不足';
  if (status === 'no_source') return '无数据源';
  return status;
}

function MemberCard({
  symbol,
  member,
}: {
  symbol: string;
  member: CoverageMemberSummary & { capabilities?: Record<string, unknown> };
}) {
  const [expanded, setExpanded] = useState(false);
  return (
    <div className="rounded-lg border border-slate-800 p-3">
      <div className="flex flex-wrap items-center gap-3 text-xs">
        <button
          onClick={() => setExpanded((value) => !value)}
          aria-label={`展开成员 ${symbol}`}
          aria-expanded={expanded}
          className="font-semibold text-slate-200 focus:outline-none focus:ring-1 focus:ring-indigo-400"
        >
          {expanded ? '▾' : '▸'} {symbol}
        </button>
        <span className="text-slate-500">真实方法数：{Number(member.real_method_count || 0)}</span>
        <span className="text-slate-500">纵向历史：{member.has_vertical ? '有' : '无'}</span>
        <span className="text-slate-500">
          180 周要求：{member.vertical_required === false ? '不适用' : '必需'}
        </span>
      </div>
      <div className="mt-2 flex flex-wrap gap-1.5">
        {Object.entries(member.methods || {}).map(([name, value]) => (
          <span key={name} className={`rounded px-2 py-1 text-[10px] ${value ? 'bg-emerald-500/10 text-emerald-400' : 'bg-slate-800 text-slate-500'}`}>
            {name}: {value ? 'true' : 'false'}
          </span>
        ))}
      </div>
      {expanded && (
        <pre className="mt-2 overflow-auto text-[10px] text-slate-500">
          {JSON.stringify(member.capabilities || {}, null, 2)}
        </pre>
      )}
    </div>
  );
}

function GroupRow({ group }: { group: CoverageGroup }) {
  const [expanded, setExpanded] = useState(false);
  const members = Object.entries(group.members || {});
  return (
    <>
      <tr className="border-t border-slate-800/70 text-xs text-slate-300">
        <td className="px-3 py-3">
          <button
            onClick={() => setExpanded((value) => !value)}
            aria-label={`${expanded ? '收起' : '展开'}可比组 ${group.peer_group}`}
            className="text-left font-mono text-indigo-300 focus:outline-none focus:ring-1 focus:ring-indigo-400"
          >
            {expanded ? '▾' : '▸'} {group.peer_group}
          </button>
        </td>
        <td className="px-3 py-3">{group.leader}</td>
        <td className="px-3 py-3">{group.member_count} {group.min_members_ok ? '✓' : '✗'}</td>
        <td className="px-3 py-3">{formatRatio(group.closure_ratio)}</td>
        <td className="px-3 py-3">{formatRatio(group.vertical_ratio)}</td>
        <td className="px-3 py-3">{groupStatusLabel(group.status)}</td>
        <td className="px-3 py-3 text-[10px] text-slate-500">{(group.blockers || []).join(', ') || '—'}</td>
      </tr>
      {expanded && (
        <tr className="border-t border-slate-800/50 bg-slate-950/40">
          <td colSpan={7} className="p-3">
            <div className="space-y-2">
              {members.map(([symbol, member]) => (
                <MemberCard key={symbol} symbol={symbol} member={member} />
              ))}
            </div>
          </td>
        </tr>
      )}
    </>
  );
}

export function CoveragePanel() {
  const query = useQuery({
    queryKey: ['valuation', 'coverage'],
    queryFn: ({ signal }) => getCoverage(signal),
    staleTime: 250_000,
    retry: false,
  });
  if (query.isLoading) return <div className="h-64 animate-pulse rounded-xl bg-slate-800/40" />;
  if (query.isError || !query.data) {
    return (
      <div className="rounded-xl border border-red-900/50 bg-red-950/20 p-5 text-xs text-red-300">
        <p>覆盖质量暂时不可用；这不是“无数据”。</p>
        <button onClick={() => query.refetch()} className="mt-3 rounded bg-red-900/40 px-3 py-1.5">重试</button>
      </div>
    );
  }
  const data = query.data;
  return (
    <div className="space-y-4">
      <p className="text-[10px] text-slate-500">
        checked_at: {formatTime(data.generated_at)} · G1 close ≥ {formatRatio(data.g1_close_ratio)} · min_members={data.min_members}
      </p>
      <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/50">
        <table className="w-full min-w-[900px] text-left">
          <thead className="text-[10px] text-slate-500">
            <tr>
              {['可比组', 'leader', '成员数', 'closure', 'vertical', '状态', '原因'].map((h) => <th key={h} className="px-3 py-2 font-normal">{h}</th>)}
            </tr>
          </thead>
          <tbody>{data.groups.map((group) => <GroupRow key={group.peer_group} group={group} />)}</tbody>
        </table>
      </div>

      <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-4">
        <h2 className="text-sm font-semibold text-slate-200">待登记资产</h2>
        <p className="mt-1 text-[10px] text-slate-500">pending 不进入主榜和注册资产 KPI 分母。</p>
        <div className="mt-3 space-y-2">
          {data.pending.length ? data.pending.map((item) => (
            <div key={item.peer_group} className="rounded-lg bg-slate-950/50 p-3 text-xs">
              <span className="font-mono text-slate-300">{item.peer_group}</span>
              <span className="ml-3 text-slate-400">{item.symbols.join(', ')}</span>
              <span className="ml-3 text-[10px] text-slate-500">{item.reason}</span>
            </div>
          )) : <p className="text-xs text-slate-500">无待登记资产。</p>}
        </div>
      </section>
    </div>
  );
}
