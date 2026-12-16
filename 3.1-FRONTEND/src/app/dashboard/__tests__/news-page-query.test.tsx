import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import NewsPage from '@/app/dashboard/news/page';
import FundamentalPage from '@/app/dashboard/fundamental/page';

// DESIGN-20261205：基本面页新增旧深链重定向，依赖 useRouter
jest.mock('next/navigation', () => ({
  useRouter: () => ({ replace: jest.fn() }),
  useSearchParams: () => new URLSearchParams(''),
}));

const ITEMS = [
  {
    rank: 1,
    event_id: 'e1',
    title: '央行降息落地',
    title_short: '央行降息落地',
    topic: 'rates_policy',
    event_type: 'macro',
    importance: 82,
    sentiment: { score: 0.6, label: '利好' },
    source_url: 'https://www.cls.cn/detail/1',
    published_at: '2026-11-15T02:00:00Z',
    source_count: 3,
  },
  {
    rank: 2,
    event_id: 'e2',
    title: '无来源链接的热点',
    topic: 'other',
    event_type: 'other',
    importance: 61,
    sentiment: { score: 0, label: '中性' },
    source_url: null,
    source_count: 1,
  },
  {
    rank: 3,
    event_id: 'e3',
    title: '非 http 协议的热点',
    topic: 'tech_ai',
    event_type: 'news',
    importance: 55,
    sentiment: null,
    source_url: 'javascript:alert(1)',
    source_count: 2,
  },
];

const SNAPSHOT = {
  ts: '2026-11-15T03:00:00Z',
  resistance_3d: { direction: 'UP', direction_score: 0.3, confidence: 0.7, trend_summary: '上行' },
  metrics: {
    core: {},
    breakdown: {
      hot_news_top10: ITEMS,
      theme_clusters: [{ topic: 'rates_policy', label: '利率与央行', count: 2, avg_importance: 70 }],
      hot_news_summary: { total: 3, scored: 3, window_h: 24 },
    },
  },
  signals: [],
  timeseries: [{ ts: 't1', direction_score: 0.1 }],
};

function makeClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

function renderWith(node: React.ReactNode) {
  return render(<QueryClientProvider client={makeClient()}>{node}</QueryClientProvider>);
}

describe('新闻页与头条外链（SPEC-20261115）', () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    global.fetch = jest.fn(async () => ({
      ok: true,
      json: async () => SNAPSHOT,
    })) as unknown as typeof fetch;
  });

  afterEach(() => {
    global.fetch = originalFetch;
  });

  it('新闻页渲染热点雷达与头条卡，path 为 /api/fundamental/news/snapshot', async () => {
    renderWith(<NewsPage />);

    await waitFor(() => expect(screen.getAllByText('热点雷达 · 新闻影响力榜').length).toBeGreaterThan(0));
    expect(global.fetch).toHaveBeenCalledWith('/api/fundamental/news/snapshot', { cache: 'no-store' });
  });

  it('http(s) 头条卡与标题可新窗口跳转，非 http 与缺失链接降级为纯文本', async () => {
    renderWith(<NewsPage />);

    await waitFor(() => expect(screen.getAllByRole('link', { name: '央行降息落地' }).length).toBeGreaterThan(0));

    const links = screen.getAllByRole('link', { name: '央行降息落地' });
    links.forEach((a) => {
      expect(a).toHaveAttribute('href', 'https://www.cls.cn/detail/1');
      expect(a).toHaveAttribute('target', '_blank');
      expect(a).toHaveAttribute('rel', 'noopener noreferrer');
    });

    expect(screen.queryByRole('link', { name: '无来源链接的热点' })).toBeNull();
    expect(screen.queryByRole('link', { name: '非 http 协议的热点' })).toBeNull();
  });

  it('基本面页不再包含「新闻监控」tab', async () => {
    renderWith(<FundamentalPage />);

    await waitFor(() => expect(screen.getByText('基本面分析')).toBeInTheDocument());
    expect(screen.queryByRole('button', { name: '新闻监控' })).toBeNull();
  });
});

describe('新闻页顶部统一搜索 + Tab 分区', () => {
  const originalFetch = global.fetch;

  const ITEMS_PAYLOAD = {
    items: [],
    matched: 0,
    scanned: 0,
    window_h: 168,
    has_more: false,
    facets: { topics: {}, asset_class: {}, event_class: {}, region: {}, sentiment: {} },
  };

  const SMART_PAYLOAD = {
    ok: true,
    data: {
      handled: true,
      intent: 'event_listing',
      answer: '最近 7 天命中 1 条相关新闻',
      data: {
        matched: 1,
        scanned: 12,
        window_h: 168,
        items: [
          {
            ts: '2026-11-15T02:00:00Z',
            title: '美联储宣布降息25个基点',
            topic: 'rates_policy',
            event_class: 'macro',
            importance: 88,
            sentiment: '利好',
            source_url: 'https://www.cls.cn/detail/9',
          },
        ],
      },
    },
  };

  function mockRoutedFetch() {
    const fetchMock = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/fundamental/news/items')) {
        return { ok: true, json: async () => ITEMS_PAYLOAD };
      }
      if (url.includes('/api/data/query')) {
        return { ok: true, json: async () => SMART_PAYLOAD };
      }
      return { ok: true, json: async () => SNAPSHOT };
    });
    global.fetch = fetchMock as unknown as typeof fetch;
    return fetchMock;
  }

  function urls(fetchMock: jest.Mock): string[] {
    return fetchMock.mock.calls.map((call) => decodeURIComponent(String(call[0])));
  }

  afterEach(() => {
    global.fetch = originalFetch;
  });

  it('搜索框常驻页面顶部，默认展示热点榜 Tab', async () => {
    mockRoutedFetch();
    renderWith(<NewsPage />);

    await waitFor(() => expect(screen.getAllByText('热点雷达 · 新闻影响力榜').length).toBeGreaterThan(0));
    expect(screen.getByLabelText('新闻搜索')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '热点榜' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: '历史检索' })).toHaveAttribute('aria-pressed', 'false');
  });

  it('关键词模式提交后切到历史检索，并把关键词与时间窗口带给明细接口', async () => {
    const fetchMock = mockRoutedFetch();
    renderWith(<NewsPage />);

    fireEvent.change(screen.getByLabelText('新闻搜索'), { target: { value: '美联储' } });
    fireEvent.click(screen.getByRole('button', { name: '搜索' }));

    await waitFor(() =>
      expect(screen.getByRole('button', { name: '历史检索' })).toHaveAttribute('aria-pressed', 'true'),
    );
    await waitFor(() => {
      const calls = urls(fetchMock);
      expect(
        calls.some(
          (url) => url.includes('/api/fundamental/news/items?') && url.includes('q=美联储') && url.includes('window=7d'),
        ),
      ).toBe(true);
    });
  });

  it('切到智能问答提交后走 /api/data/query 并在搜索栏下方展示回答', async () => {
    const fetchMock = mockRoutedFetch();
    renderWith(<NewsPage />);

    fireEvent.change(screen.getByLabelText('新闻搜索'), { target: { value: '美联储' } });
    fireEvent.click(screen.getByRole('button', { name: '智能问答' }));
    fireEvent.click(screen.getByRole('button', { name: '搜索' }));

    await waitFor(() => expect(urls(fetchMock).some((url) => url === '/api/data/query')).toBe(true));
    expect(await screen.findByText('智能问答结果')).toBeInTheDocument();
    expect(await screen.findByText('最近 7 天命中 1 条相关新闻')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '热点榜' })).toHaveAttribute('aria-pressed', 'true');
  });
});
