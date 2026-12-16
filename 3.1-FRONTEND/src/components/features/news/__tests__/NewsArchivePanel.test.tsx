import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { NewsArchivePanel } from '../NewsArchivePanel';

const ITEM = {
  event_id: 'ev-1',
  title: '美联储宣布降息25个基点',
  topic: 'rates_policy',
  event_class: 'macro',
  event_type: 'macro.monetary.rate_decision',
  tags: { actor: '美联储', region: ['US'], asset_class: ['equity_us'], confidence: 0.95 },
  symbols: ['US500'],
  entities: [{ symbol: 'US500', name: '标普500', exchange: 'SPX', role: 'subject', confidence: 0.9 }],
  sentiment: { label: '利好', score: 0.7, confidence: 0.98 },
  importance: 91,
  published_at: '2026-12-14T10:00:00Z',
  origin: 'cls',
  source_url: 'https://example.com/fed',
  source_count: 3,
  dup_count: 2,
  parts: { type: 0.4, corroboration: 1 },
  event29: {
    event_type_29: 'monetary_policy',
    sub_type: 'easing',
    actor: '美联储',
    credibility: 0.64,
    capacity: 0.8,
    quality: 0.7,
    surprise: null,
    quality_notes: ['surprise_missing'],
    corroboration: 1,
    passes_news_filter: true,
    filter_reason: 'eligible',
    tighten_only: false,
    targets: [{ target: 'us_stock', kind: 'bucket', sign: 2, direction: 'long' }],
  },
};

function payload(overrides: Record<string, unknown> = {}) {
  return {
    items: [ITEM],
    matched: 31,
    scanned: 100,
    window_h: 168,
    has_more: true,
    facets: {
      topics: { rates_policy: 10, crypto_reg: 5 },
      asset_class: { equity_us: 8, crypto: 4 },
      event_class: { macro: 9 },
      region: { US: 8, CN: 3 },
      sentiment: { 利好: 7, 利空: 2 },
    },
    event29: { available: true, gate: { available: true, state: 'inactive' } },
    ...overrides,
  };
}

function renderPanel() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <NewsArchivePanel />
    </QueryClientProvider>,
  );
}

describe('NewsArchivePanel', () => {
  const originalFetch = global.fetch;
  const fetchMock = jest.fn();

  beforeEach(() => {
    fetchMock.mockReset();
    fetchMock.mockImplementation(async () => ({ ok: true, json: async () => payload() }));
    global.fetch = fetchMock as unknown as typeof fetch;
  });

  afterEach(() => {
    global.fetch = originalFetch;
  });

  it('查询历史明细并展示主体、地区、情绪置信度和29画像详情', async () => {
    renderPanel();
    expect((await screen.findAllByText('美联储宣布降息25个基点')).length).toBeGreaterThan(0);
    await waitFor(() => expect(fetchMock.mock.calls[0][0]).toContain('/api/fundamental/news/items?'));
    expect(fetchMock.mock.calls[0][0]).toContain('window=7d');
    expect(fetchMock.mock.calls[0][0]).toContain('limit=20');
    expect(fetchMock.mock.calls[0][0]).toContain('enrich29=1');

    fireEvent.click(screen.getByRole('button', { name: '展开新闻详情：美联储宣布降息25个基点' }));
    expect((await screen.findAllByText('新闻事实与标签')).length).toBeGreaterThan(0);
    expect(screen.getAllByText('29 事件质量与矩阵先验').length).toBeGreaterThan(0);
    expect(screen.getAllByText('标普500 · US500 · subject · 90%').length).toBeGreaterThan(0);
    expect(screen.getAllByText('预期差').length).toBeGreaterThan(0);
    expect(screen.queryByText('主体缺失')).not.toBeInTheDocument();
  });

  it('地区筛选与下一页会重新请求并保留服务端分页参数', async () => {
    renderPanel();
    await screen.findAllByText('美联储宣布降息25个基点');

    // 分面筛选默认折叠（关键词与时间窗口统一由顶部搜索栏控制）
    fireEvent.click(screen.getByRole('button', { name: /筛选/ }));
    fireEvent.change(screen.getByLabelText('地区筛选'), { target: { value: 'US' } });
    await waitFor(() => {
      const calls = fetchMock.mock.calls.map((call) => String(call[0]));
      expect(calls.some((url) => url.includes('region=US'))).toBe(true);
    });

    await waitFor(() => expect(screen.getByRole('button', { name: '下一页' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: '下一页' }));
    await waitFor(() => {
      const calls = fetchMock.mock.calls.map((call) => String(call[0]));
      expect(calls.some((url) => url.includes('region=US') && url.includes('offset=20'))).toBe(true);
    });
  });

  it('查询失败时显示局部错误且不伪装为空结果', async () => {
    fetchMock.mockImplementation(async () => ({
      ok: false,
      status: 503,
      json: async () => ({ error: 'E_NEWS_ITEMS', items: [], matched: 0 }),
    }));
    renderPanel();
    expect(await screen.findByText(/明细查询失败/, undefined, { timeout: 6000 })).toBeInTheDocument();
    expect(screen.getByText(/热点榜仍可使用/)).toBeInTheDocument();
  });
});
