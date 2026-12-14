'use client';

import { useQuery } from '@tanstack/react-query';
import { V3Badge, V3Card } from '@/components';
import { queryKey, queryStaleTime } from '@/lib/query-keys';
import { fetchModuleSnapshot } from '../fundamental/ModuleDetail';
import { NewsTimestamp } from './NewsTimestamp';
import {
  FILTER_REASON_LABELS,
  assetLabel,
  fmtNumber,
  fmtPct,
  topicLabel,
  type DigestMeta,
  type GateState29,
  type NewsTrack29,
} from './news-types';

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' ? (value as Record<string, unknown>) : {};
}

function Distribution({ title, values, label }: { title: string; values: Record<string, number>; label?: (key: string) => string }) {
  const entries = Object.entries(values).sort((a, b) => b[1] - a[1]).slice(0, 10);
  if (!entries.length) return null;
  const max = entries[0][1] || 1;
  return (
    <div>
      <p className="mb-2 text-[11px] text-slate-500">{title}</p>
      <div className="space-y-1.5">
        {entries.map(([key, count]) => (
          <div key={key} className="grid grid-cols-[110px_1fr_42px] items-center gap-2 text-[10px]">
            <span className="truncate text-slate-400" title={key}>{label ? label(key) : key}</span>
            <div className="h-1.5 overflow-hidden rounded bg-slate-800">
              <div className="h-full rounded bg-indigo-500/50" style={{ width: `${Math.max(2, (count / max) * 100)}%` }} />
            </div>
            <span className="text-right text-slate-500">{count}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

export function NewsCoveragePanel() {
  const snapshotQuery = useQuery({
    queryKey: queryKey('fundamental', 'module-snapshot', { module: 'news' }),
    queryFn: () => fetchModuleSnapshot('news'),
    staleTime: queryStaleTime('fundamental'),
  });
  const breakdown = asRecord(snapshotQuery.data?.metrics?.breakdown);
  const digest = asRecord(breakdown.news_digest_meta) as DigestMeta;
  const event29 = asRecord(breakdown.event29);
  const track = event29.track as NewsTrack29 | undefined;
  const gate = event29.gate as GateState29 | undefined;
  const coverage = digest.coverage ?? {};
  const coverageEntries = Object.entries(coverage).sort(([a], [b]) => a.localeCompare(b)).slice(-14);
  const coverageMax = Math.max(1, ...coverageEntries.map(([, count]) => count));
  const coverageTotal = Object.values(coverage).reduce((sum, count) => sum + count, 0);
  const entityCoverage = digest.coverage_tags?.entities_coverage;
  const filterReasons = track?.ingest_stats?.filter_reasons ?? {};
  const targets = track?.direction_targets ?? [];

  if (!digest.coverage && !track && !gate?.available) return null;

  return (
    <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
      {coverageEntries.length > 0 && (
        <V3Card padding="md">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-slate-200">30 天采集覆盖与标签质量</h3>
              <p className="mt-0.5 text-[10px] text-slate-500">
                高影响保留样本 · 覆盖 {Object.keys(coverage).length} 天 · 合计 {coverageTotal} 条
                {digest.stats?.total ? `（窗口扫描 ${digest.stats.total} 条）` : ''}
              </p>
            </div>
            <span className="text-[10px] text-slate-600">更新 <NewsTimestamp iso={digest.generated_at} /></span>
          </div>

          <div className="mb-3 flex h-24 items-end gap-1" aria-label="近14天每日新闻覆盖量">
            {coverageEntries.map(([date, count]) => (
              <div key={date} className="group flex min-w-0 flex-1 flex-col items-center justify-end gap-1" title={`${date}: ${count} 条`}>
                <span className="hidden text-[9px] text-slate-500 group-hover:block">{count}</span>
                <div className="w-full rounded-t bg-indigo-500/35 group-hover:bg-indigo-500/60" style={{ height: `${Math.max(3, (count / coverageMax) * 100)}%` }} />
                <span className="w-full truncate text-center text-[8px] text-slate-600">{date.slice(5)}</span>
              </div>
            ))}
          </div>

          <div className="mb-3 grid grid-cols-2 gap-2 md:grid-cols-4">
            {[
              ['实体识别覆盖', fmtPct(entityCoverage)],
              ['其他主题占比', fmtPct(digest.coverage_tags?.other_ratio)],
              ['多实体新闻占比', fmtPct(digest.coverage_tags?.multi_entity_ratio)],
              ['摘要库条目', fmtNumber(digest.stats?.items, 0)],
            ].map(([label, value]) => (
              <div key={label} className="rounded bg-slate-800/40 px-2 py-1.5">
                <p className="text-[10px] text-slate-600">{label}</p>
                <p className="text-sm text-slate-200">{value}</p>
              </div>
            ))}
          </div>

          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <Distribution title="主题分布（高影响保留样本）" values={digest.topic_dist ?? {}} label={topicLabel} />
            <Distribution
              title="事件叶子类型 Top10（保留样本）"
              values={(asRecord(digest.tag_dist).event_type ?? {}) as Record<string, number>}
            />
          </div>
        </V3Card>
      )}

      <V3Card padding="md">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-semibold text-slate-200">29 事件准入与资产方向聚合</h3>
            <p className="mt-0.5 text-[10px] text-slate-500">
              仅展示原始类型映射、无已知冲突、通过新闻准入且非“仅收紧”的事件；当前候选 {track?.direction_eligible_event_count ?? 0} 条。方向为事件类型先验，不是价格预测或实时交易信号。
            </p>
          </div>
          {track?.degraded ? <V3Badge variant="warning" label="聚合降级" /> : <V3Badge variant="info" label="只读" />}
        </div>

        {track ? (
          <>
            <div className="mb-3 grid grid-cols-2 gap-2 md:grid-cols-5">
              {[
                ['评估新闻', track.ingest_stats?.considered ?? 0],
                ['通过准入', track.ingest_stats?.passed ?? 0],
                ['过滤比例', fmtPct(track.ingest_stats?.filtered_ratio)],
                ['仅收紧事件', track.tighten_event_count ?? 0],
                ['分类待复核', track.review_event_count ?? 0],
              ].map(([label, value]) => (
                <div key={label} className="rounded bg-slate-800/40 px-2 py-1.5">
                  <p className="text-[10px] text-slate-600">{label}</p>
                  <p className="text-sm text-slate-200">{value}</p>
                </div>
              ))}
            </div>

            <div className="mb-3 flex flex-wrap gap-1.5">
              {Object.entries(filterReasons).sort((a, b) => b[1] - a[1]).map(([reason, count]) => (
                <V3Badge key={reason} variant="default" label={`${FILTER_REASON_LABELS[reason] || reason} ${count}`} />
              ))}
              {Object.keys(filterReasons).length === 0 && <span className="text-[10px] text-slate-500">无过滤记录</span>}
            </div>
            {track.degraded_reason && <p className="mb-2 text-[10px] text-amber-400/80">降级原因：{track.degraded_reason}</p>}

            {targets.length > 0 ? (
              <div className="space-y-1.5">
                {targets.slice(0, 10).map((target) => (
                  <div key={target.asset_class} className="grid grid-cols-[1fr_54px_60px_60px] items-center gap-2 rounded bg-slate-800/30 px-2 py-1.5 text-[10px]">
                    <div className="min-w-0">
                      <span className="text-slate-300">{assetLabel(target.asset_class)}</span>
                      {target.actor && <span className="ml-1 text-slate-500">· {target.actor}</span>}
                    </div>
                    <span className={target.direction === 'long' ? 'text-emerald-400' : target.direction === 'short' ? 'text-rose-400' : 'text-slate-400'}>
                      {target.direction === 'long' ? '偏多' : target.direction === 'short' ? '偏空' : '中性'}
                    </span>
                    <span className="text-right text-slate-400">强度 {fmtNumber(target.strength, 2)}</span>
                    <span className="text-right text-slate-500">热力 {fmtNumber(target.heat, 2)}</span>
                  </div>
                ))}
              </div>
            ) : (
              <div className="rounded border border-slate-700/30 bg-slate-900/20 p-3 text-[10px] text-slate-500">
                当前没有“原始类型映射、无已知冲突、通过准入且非仅收紧”的资产方向。分类待复核、关键词推断、准入不合格或仅允许收紧的事件均不会在此聚合方向；
                <span className="text-slate-400">“无方向”不等同于中性或观望建议</span>。
              </div>
            )}
          </>
        ) : (
          <p className="text-xs text-slate-500">{`29 聚合不可用：${typeof event29.reason === 'string' ? event29.reason : '未返回'}。新闻查询不受影响。`}</p>
        )}

        {gate?.available && (
          <div className={`mt-3 rounded border px-2.5 py-2 text-[10px] ${gate.stale ? 'border-amber-500/20 bg-amber-500/5 text-amber-400/80' : 'border-slate-700/30 bg-slate-900/20 text-slate-500'}`}>
            最近真实门禁状态：<span className="text-slate-300">{gate.state || '--'}</span> · {gate.mode || '--'} · 更新 <NewsTimestamp iso={gate.updated_at} />
            {gate.stale ? ' · 超过30分钟，状态已过期，仅作历史参考' : ''}
            {gate.reason ? ` · ${gate.reason}` : ''}
          </div>
        )}
      </V3Card>
    </div>
  );
}
