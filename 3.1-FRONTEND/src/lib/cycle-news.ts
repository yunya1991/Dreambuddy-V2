// 验证区 V2 · 新闻聚合（只读旁证 · 不计权 · 不写任何产物）
// 数据源：scripts/news_items.py（只读 39 域 news_digest.json / hot_news.json）
// 红线：只白名单裁剪字段（时间去重 + 长短标题），不做情感再推断、不打分、不进任何产物。

export const CYCLE_NEWS_WINDOWS = ['24h', '7d', '30d'] as const;
export type CycleNewsWindow = (typeof CYCLE_NEWS_WINDOWS)[number];

export const CYCLE_NEWS_LIMIT = 8;

export interface CycleNewsItem {
  event_id: string | null;
  title: string;
  published_at: string | null;
  /** 首个主题标签（旁证归类用，非方向） */
  topic: string | null;
  sentiment: string | null;
  importance: number | null;
  url: string | null;
}

export interface CycleNewsDigest {
  window: CycleNewsWindow;
  source: string | null;
  generated_at: string | null;
  degraded: boolean;
  degraded_reason: string | null;
  total: number;
  matched: number;
  topics: Array<{ topic: string; n: number }>;
  items: CycleNewsItem[];
}

function asRecord(v: unknown): Record<string, unknown> {
  return typeof v === 'object' && v !== null ? (v as Record<string, unknown>) : {};
}

function strOrNull(v: unknown): string | null {
  return typeof v === 'string' && v.trim() ? v.trim() : null;
}

function numOrNull(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
}

function pickItem(raw: unknown): CycleNewsItem | null {
  const item = asRecord(raw);
  const title = strOrNull(item.title) ?? strOrNull(item.title_short);
  if (!title) return null;
  const topics = Array.isArray(item.topics) ? item.topics.filter((t): t is string => typeof t === 'string') : [];
  const topic = topics.length ? topics[0] : strOrNull(item.topic);
  const sentiment = asRecord(item.sentiment);
  return {
    event_id: strOrNull(item.event_id),
    title,
    published_at: strOrNull(item.published_at),
    topic,
    sentiment: strOrNull(sentiment.label),
    importance: numOrNull(item.importance),
    url: strOrNull(item.source_url),
  };
}

/** 主题 chip：取服务端 facets 计数前 N，纯排序裁剪，不新增归类 */
export function pickNewsTopics(raw: unknown, limit = 4): Array<{ topic: string; n: number }> {
  const facets = asRecord(asRecord(raw).facets);
  const counts = asRecord(facets.topics);
  return Object.entries(counts)
    .filter((entry): entry is [string, number] => typeof entry[1] === 'number' && entry[1] > 0 && !!entry[0])
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .slice(0, limit)
    .map(([topic, n]) => ({ topic, n }));
}

/** news_items/v1 payload → 验证区 V2 digest（条数上限 CYCLE_NEWS_LIMIT） */
export function pickCycleNews(raw: unknown, window: CycleNewsWindow): CycleNewsDigest | null {
  try {
    const payload = asRecord(raw);
    if (!Object.keys(payload).length) return null;
    const items = Array.isArray(payload.items) ? payload.items : [];
    const picked = items
      .map(pickItem)
      .filter((item): item is CycleNewsItem => item !== null)
      .slice(0, CYCLE_NEWS_LIMIT);
    return {
      window,
      source: strOrNull(payload.source),
      generated_at: strOrNull(payload.generated_at),
      degraded: payload.degraded === true,
      degraded_reason: strOrNull(payload.degraded_reason),
      total: numOrNull(payload.total) ?? 0,
      matched: numOrNull(payload.matched) ?? picked.length,
      topics: pickNewsTopics(payload),
      items: picked,
    };
  } catch {
    return null;
  }
}
