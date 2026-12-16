'use client';

import { useEffect, useState } from 'react';
import { V3Card, V3Badge, IconClose } from '@/components';
import { EVENT_CLASS_LABELS, fmtImportance, levelVariant, safeHttpUrl, sentimentClass, topicLabel } from './news-types';
import { NewsTimestamp } from './NewsTimestamp';
import type { NewsWindowKey } from './NewsSearchHeader';

// ============== 类型（exec_news_search 返回 items 契约） ==============
interface SmartNewsItem {
  ts?: string;
  title?: string;
  topic?: string;
  event_type?: string | null;
  event_class?: string | null;
  symbols?: string[];
  sentiment?: string | null;
  importance?: number | null;
  origin?: string | null;
  source_url?: string | null;
}

interface SmartNewsData {
  window_h?: number;
  source?: string;
  matched?: number;
  scanned?: number;
  coverage_note?: string | null;
  unclassified_ratio?: number | null;
  items?: SmartNewsItem[];
}

interface QueryResponse {
  ok: boolean;
  data?: {
    success?: boolean;
    intent?: string;
    handled?: boolean;
    degraded?: boolean;
    answer?: string;
    data?: SmartNewsData;
    route_signal?: {
      decision?: string;
      reasons?: string[];
    } | null;
  } | null;
  error?: string;
}

export type NewsSmartRequest = {
  keyword: string;
  window: NewsWindowKey;
  /** 自增序号：同一关键词重复提交也要触发新请求 */
  seq: number;
};

// windowWord 仅含时间词；"最近" 始终前置，因为它是 L1 event_listing 正则的
// 第二组触发词（有哪些/最近/今天…），缺失会导致 intent=unknown 被推给 L2。
const WINDOW_WORDS: Record<NewsWindowKey, string> = {
  '24h': '24小时',
  '7d': '',
  '30d': '30天',
};

function buildMessage(keyword: string, window: NewsWindowKey): string {
  const word = WINDOW_WORDS[window];
  const windowPart = word ? `最近${word}` : '最近';
  const trimmed = keyword.trim();
  return trimmed ? `${trimmed} ${windowPart}新闻` : `${windowPart}新闻`;
}

function fmtRatio(value?: number | null): string {
  return typeof value === 'number' && Number.isFinite(value) ? `${Math.round(value * 100)}%` : '--';
}

/**
 * 智能问答结果区：只负责消费顶部搜索栏下发的 request，
 * 自身不再持有搜索框/窗口控件（历史版本放在页面最底部，入口与主搜索割裂）。
 */
export function NewsSmartAnswer({
  request,
  onClose,
}: {
  request: NewsSmartRequest | null;
  onClose?: () => void;
}) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // handled=false（L1 未直答、已交上级链路）时的显式提示：此前静默丢弃会表现为"搜了没反应"
  const [notice, setNotice] = useState<string | null>(null);
  const [result, setResult] = useState<SmartNewsData | null>(null);
  const [answer, setAnswer] = useState<string | null>(null);

  useEffect(() => {
    if (!request) return;
    const controller = new AbortController();
    let active = true;

    setLoading(true);
    setError(null);
    setNotice(null);
    setResult(null);
    setAnswer(null);

    (async () => {
      try {
        const response = await fetch('/api/data/query', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ message: buildMessage(request.keyword, request.window) }),
          signal: controller.signal,
        });
        const json = (await response.json()) as QueryResponse;
        if (!active) return;
        if (!json.ok || !json.data) {
          setError(json.error || '检索失败，请稍后重试');
          return;
        }
        if (json.data.handled === false) {
          // L1 未直答（门控/无执行器）：必须显式告知，不能静默丢弃
          const reasons = (json.data.route_signal?.reasons ?? []).filter(Boolean).join('、');
          setNotice(
            reasons
              ? `本次未走 L1 检索直答（${reasons}），已交由上级链路处理`
              : '本次未走 L1 检索直答，已交由上级链路处理',
          );
          return;
        }
        setAnswer(json.data.answer ?? null);
        setResult(json.data.data ?? null);
      } catch (err) {
        if (!active) return;
        setError(err instanceof Error ? err.message : '网络异常');
      } finally {
        if (active) setLoading(false);
      }
    })();

    return () => {
      active = false;
      controller.abort();
    };
  }, [request]);

  if (!request) return null;

  const items = result?.items ?? [];
  const matched = result?.matched ?? 0;

  return (
    <V3Card padding="md" className="space-y-2">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold text-slate-200">智能问答结果</h3>
          <p className="truncate text-[10px] text-slate-500">
            {request.keyword.trim() || '（未填关键词）'} · 最近{WINDOW_WORDS[request.window] || '7天'} · 走 /api/data/query L1 路由
          </p>
        </div>
        {onClose && (
          <button
            type="button"
            aria-label="关闭智能问答"
            onClick={onClose}
            className="flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-slate-500 hover:bg-slate-700/50 hover:text-slate-200"
          >
            <IconClose className="h-3 w-3" />
          </button>
        )}
      </div>

      {loading && <p className="text-[10px] text-slate-500">正在检索并组织回答…</p>}

      {error && (
        <div className="rounded-lg border border-rose-500/20 bg-rose-900/10 px-3 py-2">
          <p className="text-xs text-rose-400">检索失败：{error}</p>
        </div>
      )}

      {notice && (
        <div className="rounded-lg border border-amber-500/20 bg-amber-900/10 px-3 py-2">
          <p className="text-xs text-amber-400">{notice}</p>
        </div>
      )}

      {result && (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-slate-500">
            <span>命中 <span className="text-slate-300">{matched}</span> 条</span>
            <span>扫描 {result.scanned ?? 0} 条</span>
            <span>未分类 {fmtRatio(result.unclassified_ratio)}</span>
            <span>窗口 {result.window_h ?? '--'}h</span>
          </div>

          {matched === 0 && (
            <div className="space-y-1 rounded-lg border border-slate-700/30 bg-slate-800/30 px-3 py-2">
              <p className="text-xs text-slate-400">{answer || '未检索到相关新闻'}</p>
              {result.coverage_note && (
                <p className="text-[10px] text-amber-400/80">注意：{result.coverage_note}</p>
              )}
            </div>
          )}

          {matched > 0 && answer && <p className="text-xs text-slate-300">{answer}</p>}

          {matched > 0 && items.length > 0 && (
            <div className="space-y-1.5">
              {items.map((item, index) => {
                const href = safeHttpUrl(item.source_url);
                return (
                  <div
                    key={`${item.ts ?? index}-${index}`}
                    className="space-y-1 rounded-lg border border-slate-700/20 bg-slate-800/30 p-2.5"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[10px] text-slate-500">
                        #{index + 1} · {topicLabel(item.topic)}
                      </span>
                      <V3Badge variant={levelVariant(item.importance)} label={fmtImportance(item.importance)} />
                    </div>
                    {href ? (
                      <a
                        href={href}
                        target="_blank"
                        rel="noopener noreferrer"
                        title={`${item.title || ''}${item.origin ? ` · 来源：${item.origin}` : ''}`}
                        className="block text-xs text-slate-200 line-clamp-2 hover:text-indigo-400 hover:underline"
                      >
                        {item.title || '(无标题)'}
                      </a>
                    ) : (
                      <p className="text-xs text-slate-200 line-clamp-2">{item.title || '(无标题)'}</p>
                    )}
                    {((item.symbols?.length ?? 0) > 0 || item.event_class) && (
                      <div className="flex flex-wrap items-center gap-1">
                        {(item.symbols ?? []).slice(0, 3).map((symbol) => (
                          <span
                            key={symbol}
                            className="rounded bg-indigo-500/15 px-1 py-0.5 text-[10px] leading-none text-indigo-300"
                          >
                            {symbol}
                          </span>
                        ))}
                        {(item.symbols?.length ?? 0) > 3 && (
                          <span className="text-[10px] text-slate-500">+{(item.symbols?.length ?? 0) - 3}</span>
                        )}
                        {item.event_class && (
                          <span className="rounded bg-slate-700/40 px-1 py-0.5 text-[10px] leading-none text-slate-400">
                            {EVENT_CLASS_LABELS[item.event_class] ?? item.event_class}
                          </span>
                        )}
                      </div>
                    )}
                    <p className="text-[10px] text-slate-500">
                      <span className={sentimentClass(item.sentiment)}>{item.sentiment || '未知'}</span>
                      {' · '}
                      <NewsTimestamp iso={item.ts} />
                    </p>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}
    </V3Card>
  );
}
