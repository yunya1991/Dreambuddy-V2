import {
  LEADER_ASSETS,
  formatLeaderValue,
  leaderBasisLabel,
  pickLeaderRows,
  type LeaderRow,
} from '@/lib/cycle-leaders';

// N5 · V1 龙头资产统计白名单裁剪
// 红线：只做顺序对齐 + 单位归一；缺失/降级一律 null + degraded，不补造、不产方向

function rawRow(overrides: Record<string, unknown> = {}) {
  return {
    symbol: 'BTC',
    label: 'BTC',
    layer: '基钦 · 流动性',
    unit: 'pct',
    last: 45373.2,
    ret_1y: -49.44,
    dist_52w: -53.11,
    as_of: '2026-12-17',
    since: '2025-12-21',
    span_days: 361,
    partial: false,
    points: 362,
    degraded: null,
    ...overrides,
  };
}

function payload(rows: unknown[]) {
  return {
    schema: 'cycle_leader_stats/v1',
    generated_at: '2026-12-20T11:22:08+00:00',
    source: '19-数据访问层 dreambuddy_core.db · l1agg.align.load_leader',
    window_days: 365,
    degraded: false,
    rows,
  };
}

describe('cycle-leaders · pickLeaderRows', () => {
  it('顺序恒为 LEADER_ASSETS；读数与单位原样透传（US10Y 为 pp）', () => {
    const rows = pickLeaderRows(
      payload([
        rawRow({ symbol: 'US10Y', label: '10Y 美债', unit: 'pp', ret_1y: 0.82, dist_52w: -0.32, points: 261 }),
        rawRow(),
        rawRow({ symbol: 'NVDA', label: 'NVDA' }),
        rawRow({ symbol: 'XAU', label: '黄金' }),
        rawRow({ symbol: 'XCU', label: '铜' }),
      ]),
    );
    expect(rows.map((r) => r.symbol)).toEqual(LEADER_ASSETS.map((s) => s.symbol));
    expect(rows[0].ret_1y).toBe(-49.44);
    expect(rows[0].dist_52w).toBe(-53.11);
    expect(rows[0].unit).toBe('pct');
    expect(rows[4].unit).toBe('pp');
    expect(rows[4].ret_1y).toBe(0.82);
    expect(rows[0].degraded).toBeNull();
  });

  it('单标的 degraded → 读数置 null（不展示可疑值），原因透出', () => {
    const rows = pickLeaderRows(
      payload([rawRow({ symbol: 'XCU', ret_1y: -7.26, dist_52w: -20.27, degraded: 'not_collected: XCU' })]),
    );
    const copper = rows.find((r) => r.symbol === 'XCU') as LeaderRow;
    expect(copper.degraded).toBe('not_collected: XCU');
    expect(copper.ret_1y).toBeNull();
    expect(copper.dist_52w).toBeNull();
  });

  it('payload 缺某标的 → 占位 missing_row，顺序不塌陷', () => {
    const rows = pickLeaderRows(payload([rawRow()]));
    expect(rows).toHaveLength(LEADER_ASSETS.length);
    expect(rows.filter((r) => r.degraded === 'missing_row')).toHaveLength(LEADER_ASSETS.length - 1);
  });

  it('畸形 payload → 全行 degraded 且不抛错', () => {
    expect(() => pickLeaderRows(null)).not.toThrow();
    expect(pickLeaderRows(null).every((r) => r.degraded !== null)).toBe(true);
    expect(pickLeaderRows('bad').every((r) => r.degraded !== null)).toBe(true);
    expect(pickLeaderRows({ rows: 'not-an-array' }).every((r) => r.degraded === 'missing_row')).toBe(true);
  });

  it('短历史标的保留 partial 与实际跨度，不被补成 1y', () => {
    const rows = pickLeaderRows(payload([rawRow({ symbol: 'XCU', partial: true, span_days: 288, points: 272 })]));
    const copper = rows.find((r) => r.symbol === 'XCU') as LeaderRow;
    expect(copper.partial).toBe(true);
    expect(copper.span_days).toBe(288);
    expect(leaderBasisLabel(copper)).toBe('10m');
  });
});

describe('cycle-leaders · 展示辅助', () => {
  it('leaderBasisLabel：正常标点数 / 降级标降级', () => {
    const rows = pickLeaderRows(payload([rawRow()]));
    expect(leaderBasisLabel(rows[0])).toBe('362');
    expect(leaderBasisLabel({ ...rows[0], degraded: 'x' })).toBe('降级');
  });

  it('formatLeaderValue：pct 用 %、pp 用 pp，缺失为「—」', () => {
    expect(formatLeaderValue(-49.44, 'pct')).toBe('-49.4%');
    expect(formatLeaderValue(0.82, 'pp')).toBe('+0.8pp');
    expect(formatLeaderValue(0, 'pct')).toBe('0.0%');
    expect(formatLeaderValue(null, 'pct')).toBe('—');
  });
});
