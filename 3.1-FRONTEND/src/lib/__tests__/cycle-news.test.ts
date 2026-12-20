import { CYCLE_NEWS_LIMIT, pickCycleNews, pickNewsTopics } from '@/lib/cycle-news';

// N5 · V2 新闻聚合白名单裁剪
// 红线：只白名单字段 + 截断条数；不做情感再推断、不打分、不补造标题

function item(overrides: Record<string, unknown> = {}) {
  return {
    event_id: 'evt-1',
    title: '存储芯片合约价连续第三月上涨',
    published_at: '2026-12-19T08:00:00+00:00',
    topics: ['tech_cluster', 'semiconductor'],
    sentiment: { label: '利好', score: 0.6 },
    importance: 78,
    source_url: 'https://example.com/a',
    ...overrides,
  };
}

function payload(items: unknown[], facets: Record<string, unknown> = {}) {
  return {
    schema: 'news_items/v1',
    generated_at: '2026-12-20T01:00:00+00:00',
    source: 'news_digest',
    window: '7d',
    total: 120,
    matched: 12,
    degraded: false,
    degraded_reason: '',
    facets: { topics: { tech_cluster: 9, macro: 5, crypto_reg: 5, geopolitics: 1 }, ...facets },
    items,
  };
}

describe('cycle-news · pickCycleNews', () => {
  it('正常 payload → 白名单字段透出，条数受上限约束', () => {
    const digest = pickCycleNews(payload([item()]), '7d');
    expect(digest).not.toBeNull();
    expect(digest?.window).toBe('7d');
    expect(digest?.source).toBe('news_digest');
    expect(digest?.items[0]).toEqual({
      event_id: 'evt-1',
      title: '存储芯片合约价连续第三月上涨',
      published_at: '2026-12-19T08:00:00+00:00',
      topic: 'tech_cluster',
      sentiment: '利好',
      importance: 78,
      url: 'https://example.com/a',
    });
  });

  it(`超过 ${CYCLE_NEWS_LIMIT} 条只保留前 ${CYCLE_NEWS_LIMIT} 条`, () => {
    const items = Array.from({ length: 20 }, (_, i) => item({ event_id: `evt-${i}`, title: `标题 ${i}` }));
    const digest = pickCycleNews(payload(items), '24h');
    expect(digest?.items).toHaveLength(CYCLE_NEWS_LIMIT);
    expect(digest?.items[0].title).toBe('标题 0');
  });

  it('无标题条目丢弃；中文缺失时回退 title_short', () => {
    const digest = pickCycleNews(
      payload([item({ title: '' }), item({ event_id: 'evt-2', title: undefined, title_short: '短标题' })]),
      '30d',
    );
    expect(digest?.items).toHaveLength(1);
    expect(digest?.items[0].title).toBe('短标题');
  });

  it('降级透传 degraded 原因，不补造条目', () => {
    const digest = pickCycleNews(
      payload([], { topics: {} }),
      '24h',
    );
    expect(digest?.items).toEqual([]);
    expect(digest?.degraded).toBe(false);
    const degraded = pickCycleNews({ ...payload([]), degraded: true, degraded_reason: 'digest 缺失' }, '24h');
    expect(degraded?.degraded).toBe(true);
    expect(degraded?.degraded_reason).toBe('digest 缺失');
  });

  it('空/畸形 payload → null（不抛错）', () => {
    expect(pickCycleNews(null, '24h')).toBeNull();
    expect(pickCycleNews('bad', '24h')).toBeNull();
  });
});

describe('cycle-news · pickNewsTopics', () => {
  it('按计数降序取前 N，同数按名称稳定排序', () => {
    const topics = pickNewsTopics(payload([item()]), 4);
    expect(topics.map((t) => t.topic)).toEqual(['tech_cluster', 'crypto_reg', 'macro', 'geopolitics']);
    expect(topics.map((t) => t.n)).toEqual([9, 5, 5, 1]);
  });

  it('facets 缺失 → 空数组（不猜主题）', () => {
    expect(pickNewsTopics({ items: [] })).toEqual([]);
    expect(pickNewsTopics(null)).toEqual([]);
  });
});
