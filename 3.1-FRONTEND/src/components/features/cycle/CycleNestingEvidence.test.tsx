import React from 'react';
import { render, screen } from '@testing-library/react';
import type { LeaderRow } from '@/lib/cycle-leaders';
import type { CycleNewsDigest } from '@/lib/cycle-news';

// N5 · 验证区渲染口径
// 红线：只渲染读数，不做统计重算；缺失显示「—」；不计权、不产方向

const leaderState: { data: unknown; isLoading: boolean } = { data: undefined, isLoading: false };
const newsState: { data: unknown; isLoading: boolean } = { data: undefined, isLoading: false };

jest.mock('./useNestingEvidence', () => ({
  useLeaderStats: () => leaderState,
  useCycleNews: () => newsState,
}));

import { CycleNestingEvidence } from './CycleNestingEvidence';

function row(overrides: Partial<LeaderRow> = {}): LeaderRow {
  return {
    key: 'BTC',
    label: 'BTC',
    symbol: 'BTC',
    layer: '基钦 · 流动性',
    unit: 'pct',
    ret_1y: -12.4,
    dist_52w: -21,
    last: 88000,
    as_of: '2026-12-17',
    since: '2025-12-21',
    span_days: 361,
    partial: false,
    points: 362,
    degraded: null,
    ...overrides,
  };
}

function digest(overrides: Partial<CycleNewsDigest> = {}): CycleNewsDigest {
  return {
    window: '7d',
    source: 'news_digest',
    generated_at: '2026-12-20T01:00:00+00:00',
    degraded: false,
    degraded_reason: null,
    total: 120,
    matched: 12,
    topics: [
      { topic: 'tech_cluster', n: 9 },
      { topic: 'macro', n: 5 },
    ],
    items: [
      {
        event_id: 'evt-1',
        title: '存储芯片合约价连续第三月上涨',
        published_at: '2026-12-19T08:00:00+00:00',
        topic: 'tech_cluster',
        sentiment: '利好',
        importance: 78,
        url: 'https://example.com/a',
      },
    ],
    ...overrides,
  };
}

function reset(leader: unknown, news: unknown) {
  leaderState.data = leader;
  newsState.data = news;
}

describe('CycleNestingEvidence', () => {
  it('V1 读数按 % 渲染；降级行显示「—」与降级标记', () => {
    reset(
      {
        success: true,
        generated_at: '2026-12-20T02:00:00+00:00',
        rows: [row(), row({ key: 'GOLD', label: '黄金', ret_1y: 14.6, dist_52w: -3 }), row({ key: 'TLT', label: '长端美债', ret_1y: null, dist_52w: null, degraded: 'HTTP 503' })],
      },
      { success: true, data: digest() },
    );
    render(<CycleNestingEvidence />);
    expect(screen.getByText('V1 · 龙头资产统计')).toBeInTheDocument();
    expect(screen.getByText('-12.4%')).toBeInTheDocument();
    expect(screen.getByText('+14.6%')).toBeInTheDocument();
    expect(screen.getByText('降级')).toBeInTheDocument();
    // 降级行两个读数都是「—」
    expect(screen.getAllByText('—').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/不产生信号、不计权/)).toBeInTheDocument();
  });

  it('V1 失败态 → 明确原因，不补造读数表', () => {
    reset({ success: false, reason: 'leaders_unavailable' }, { success: true, data: digest() });
    render(<CycleNestingEvidence />);
    expect(screen.getByText(/leaders_unavailable/)).toBeInTheDocument();
    expect(screen.queryByText('-12.4%')).not.toBeInTheDocument();
  });

  it('V2 渲染窗口切换、主题 chip、条目与命中统计', () => {
    reset({ success: true, rows: [row()] }, { success: true, data: digest() });
    render(<CycleNestingEvidence />);
    expect(screen.getByText('24 小时')).toBeInTheDocument();
    expect(screen.getByText('7 天')).toBeInTheDocument();
    expect(screen.getByText('30 天')).toBeInTheDocument();
    // 主题 chip + 条目标签各渲染一次
    expect(screen.getAllByText('tech_cluster')).toHaveLength(2);
    expect(screen.getByText('存储芯片合约价连续第三月上涨')).toBeInTheDocument();
    expect(screen.getByText(/扫描 120 \/ 命中 12/)).toBeInTheDocument();
  });

  it('V2 无匹配条目 → 明示不补造，仍保留窗口切换', () => {
    reset({ success: true, rows: [row()] }, { success: true, data: digest({ items: [], topics: [] }) });
    render(<CycleNestingEvidence />);
    expect(screen.getByText(/窗口内无匹配条目（不补造）/)).toBeInTheDocument();
    expect(screen.getByText('24 小时')).toBeInTheDocument();
  });

  it('V2 降级 → 透出 reason，不补造标题', () => {
    reset({ success: true, rows: [row()] }, { success: false, reason: 'E_SCHEMA' });
    render(<CycleNestingEvidence />);
    expect(screen.getByText(/E_SCHEMA/)).toBeInTheDocument();
  });
});
