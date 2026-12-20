'use client';

// N5 · 验证区（V1 龙头资产统计 / V2 新闻聚合）
// 只读旁证：不写任何产物、不计权、不产方向、不改变任何推荐（fail-open，缺失显示「—」）

import { useState, type ReactNode } from 'react';
import { CYCLE_NEWS_WINDOWS, type CycleNewsWindow } from '@/lib/cycle-news';
import { formatLeaderValue, leaderBasisLabel } from '@/lib/cycle-leaders';
import { useCycleNews, useLeaderStats } from './useNestingEvidence';

const WINDOW_LABEL: Record<CycleNewsWindow, string> = {
  '24h': '24 小时',
  '7d': '7 天',
  '30d': '30 天',
};

function pctClass(v: number | null): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return 'text-slate-600';
  if (v > 0) return 'text-emerald-300';
  if (v < 0) return 'text-rose-300';
  return 'text-slate-300';
}

function fmtDay(v: string | null): string {
  if (!v) return '—';
  return v.length >= 10 ? v.slice(5, 10) : v;
}

function Tag({ children, tone = 'slate' }: { children: ReactNode; tone?: 'slate' | 'sky' }) {
  const cls =
    tone === 'sky'
      ? 'border-sky-500/35 bg-sky-500/10 text-sky-200'
      : 'border-slate-700 bg-slate-800/50 text-slate-400';
  return <span className={`rounded border px-1.5 py-0.5 text-[9px] ${cls}`}>{children}</span>;
}

function CardShell({
  title,
  badge,
  children,
}: {
  title: string;
  badge: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="rounded-lg border border-slate-800 bg-slate-900/40 p-3">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="text-[11px] font-semibold text-slate-300">{title}</div>
        {badge}
      </div>
      {children}
    </div>
  );
}

function LeaderStats() {
  const query = useLeaderStats();
  const rows = query.data?.success ? query.data.rows ?? [] : [];
  const reason =
    query.isLoading
      ? '读取中…'
      : query.data && !query.data.success
        ? query.data.reason ?? '行情源不可用'
        : rows.length === 0
          ? '行情源无返回（不补造）'
          : null;

  return (
    <CardShell title="V1 · 龙头资产统计" badge={<Tag tone="sky">Yahoo 1y · 旁证</Tag>}>
      {reason ? (
        <div className="text-[9.5px] leading-relaxed text-slate-500">{reason}</div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-[9.5px]">
            <thead>
              <tr className="text-slate-500">
                <th className="border-b border-slate-800 px-1 py-1 text-left font-normal">资产</th>
                <th className="border-b border-slate-800 px-1 py-1 text-left font-normal">对应层</th>
                <th className="border-b border-slate-800 px-1 py-1 text-right font-normal">近 1y</th>
                <th className="border-b border-slate-800 px-1 py-1 text-right font-normal">距 52 周高</th>
                <th className="border-b border-slate-800 px-1 py-1 text-right font-normal">口径</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.key} title={row.degraded ? `降级：${row.degraded}（不补造）` : `${row.since ?? '—'} ~ ${row.as_of ?? '—'}`}>
                  <td className="border-b border-slate-800/60 px-1 py-1 text-slate-200">{row.label}</td>
                  <td className="border-b border-slate-800/60 px-1 py-1 text-slate-500">{row.layer}</td>
                  <td className={`border-b border-slate-800/60 px-1 py-1 text-right font-mono ${pctClass(row.ret_1y)}`}>
                    {formatLeaderValue(row.ret_1y, row.unit)}
                  </td>
                  <td className={`border-b border-slate-800/60 px-1 py-1 text-right font-mono ${pctClass(row.dist_52w)}`}>
                    {formatLeaderValue(row.dist_52w, row.unit)}
                  </td>
                  <td className={`border-b border-slate-800/60 px-1 py-1 text-right font-mono text-[9px] ${row.partial ? 'text-amber-400/80' : 'text-slate-600'}`}>
                    {leaderBasisLabel(row)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="mt-1.5 text-[9px] leading-relaxed text-slate-600">
        近 1y = 首尾收盘相对变化 · 距 52 周高 = 最新/窗口最高 − 1（价格类 %、利率类 pp，口径列数字 = 有效点数，不足 1y 标实际月数）。
        {query.data?.generated_at ? ` 生成 ${query.data.generated_at.slice(0, 16).replace('T', ' ')}` : ''}
        {query.data?.stale ? ' · 缓存' : ''}
        源：19 数据访问层 mm_metrics（经 54/L1 龙头注册表），与技术图表「核心资产走势」同源；层 → 代表资产只做对照读数，不产生信号、不计权、不改变任何推荐。
      </div>
    </CardShell>
  );
}

function NewsAggregate() {
  const [win, setWin] = useState<CycleNewsWindow>('7d');
  const [topic, setTopic] = useState<string | null>(null);
  const query = useCycleNews(win, topic);
  const digest = query.data?.success ? query.data.data : undefined;
  const items = digest?.items ?? [];
  const topics = digest?.topics ?? [];

  return (
    <CardShell title="V2 · 新闻聚合" badge={<Tag tone="sky">39 域 · 旁证</Tag>}>
      <div className="mb-2 flex flex-wrap items-center gap-1">
        {CYCLE_NEWS_WINDOWS.map((w) => (
          <button
            key={w}
            type="button"
            onClick={() => {
              setWin(w);
              setTopic(null);
            }}
            className={`rounded-full border px-2 py-0.5 text-[9.5px] transition ${
              win === w
                ? 'border-indigo-500/50 bg-indigo-500/15 text-indigo-200'
                : 'border-slate-700 bg-slate-900/50 text-slate-400 hover:text-slate-200'
            }`}
          >
            {WINDOW_LABEL[w]}
          </button>
        ))}
        {topics.length > 0 && <span className="mx-1 h-3 w-px bg-slate-700" />}
        {topics.map((t) => (
          <button
            key={t.topic}
            type="button"
            onClick={() => setTopic(topic === t.topic ? null : t.topic)}
            className={`rounded-full border px-2 py-0.5 text-[9.5px] transition ${
              topic === t.topic
                ? 'border-sky-500/50 bg-sky-500/15 text-sky-200'
                : 'border-slate-700 bg-slate-900/50 text-slate-400 hover:text-slate-200'
            }`}
            title={`匹配 ${t.n} 条（服务端 facets 计数）`}
          >
            {t.topic}
          </button>
        ))}
      </div>

      {query.isLoading ? (
        <div className="text-[9.5px] text-slate-500">读取中…</div>
      ) : !digest ? (
        <div className="text-[9.5px] leading-relaxed text-slate-500">
          新闻明细不可用（{query.data?.reason ?? 'E_UNKNOWN'}）；不补造标题
        </div>
      ) : items.length === 0 ? (
        <div className="text-[9.5px] leading-relaxed text-slate-500">
          窗口内无匹配条目（不补造）
        </div>
      ) : (
        <div className="space-y-0">
          {items.map((item) => (
            <div
              key={item.event_id ?? `${item.published_at}-${item.title}`}
              className="flex items-start gap-2 border-t border-dashed border-slate-800/70 py-1 first:border-t-0"
            >
              <span className="shrink-0 font-mono text-[9px] text-slate-500">{fmtDay(item.published_at)}</span>
              {item.url ? (
                <a
                  href={item.url}
                  target="_blank"
                  rel="noreferrer"
                  className="line-clamp-2 flex-1 text-[9.5px] leading-snug text-slate-300 hover:text-slate-100"
                >
                  {item.title}
                </a>
              ) : (
                <span className="line-clamp-2 flex-1 text-[9.5px] leading-snug text-slate-300">{item.title}</span>
              )}
              {item.topic && <Tag>{item.topic}</Tag>}
            </div>
          ))}
        </div>
      )}

      <div className="mt-1.5 text-[9px] leading-relaxed text-slate-600">
        {digest
          ? `${digest.source ?? 'news_digest'} · 扫描 ${digest.total} / 命中 ${digest.matched} · 窗口 ${WINDOW_LABEL[digest.window]}`
          : '来源 39 域 news_digest.json'}
        {digest?.degraded ? ` · 降级：${digest.degraded_reason ?? '数据源降级'}` : ''}
        。新闻只作叙事旁证，不进入任何产物、不计权、不触发配置变动。
      </div>
    </CardShell>
  );
}

export function CycleNestingEvidence() {
  return (
    <div className="grid gap-2 sm:grid-cols-2">
      <LeaderStats />
      <NewsAggregate />
    </div>
  );
}

export default CycleNestingEvidence;
