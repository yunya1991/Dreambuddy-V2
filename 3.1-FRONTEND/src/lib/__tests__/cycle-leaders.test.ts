import { LEADER_ASSETS, pickLeaderRow, pickLeaderRows } from '@/lib/cycle-leaders';

// N5 · V1 龙头资产统计白名单裁剪
// 红线：只做读数换算（近 1y / 距 52 周高），缺失与畸形一律 null + degraded，不补造、不产方向

function chartPayload(closes: number[], highs: number[], ts = 1766188800) {
  return {
    chart: {
      result: [
        {
          meta: { regularMarketTime: ts },
          timestamp: closes.map((_, i) => ts - (closes.length - i) * 86400),
          indicators: { quote: [{ close: closes, high: highs }] },
        },
      ],
      error: null,
    },
  };
}

function risingSeries(n: number) {
  const closes = Array.from({ length: n }, (_, i) => 100 + i);
  const highs = closes.map((v) => v * 1.01);
  return { closes, highs };
}

describe('cycle-leaders · pickLeaderRow', () => {
  it('正常 payload → 近 1y 与距 52 周高按首尾收盘/区间最高换算，单位为 %', () => {
    const { closes, highs } = risingSeries(252);
    const row = pickLeaderRow(LEADER_ASSETS[0], chartPayload(closes, highs));
    // 首 100 → 末 351：+251%
    expect(row.ret_1y).toBe(251);
    // 最高 351 * 1.01 = 354.51 → 351/354.51 - 1 ≈ -0.99%
    expect(row.dist_52w).toBe(-0.99);
    expect(row.last).toBe(351);
    expect(row.points).toBe(252);
    expect(row.degraded).toBeNull();
    expect(row.as_of).toBe(new Date(1766188800 * 1000).toISOString().slice(0, 10));
  });

  it('Yahoo error 码 → 读数 null 且 degraded 透出原始 code', () => {
    const row = pickLeaderRow(LEADER_ASSETS[1], {
      chart: { result: null, error: { code: 'Not Found', description: 'No data found' } },
    });
    expect(row.ret_1y).toBeNull();
    expect(row.dist_52w).toBeNull();
    expect(row.degraded).toBe('Not Found');
    expect(row.label).toBe('NVDA');
  });

  it('点数不足 MIN_POINTS → 不换算，标记 insufficient_points', () => {
    const row = pickLeaderRow(LEADER_ASSETS[2], chartPayload([100, 101, 102], [103, 104, 105]));
    expect(row.points).toBe(3);
    expect(row.ret_1y).toBeNull();
    expect(row.dist_52w).toBeNull();
    expect(row.degraded).toBe('insufficient_points');
  });

  it('畸形 payload 不抛错，fail-open 为 malformed_payload', () => {
    expect(() => pickLeaderRow(LEADER_ASSETS[3], null)).not.toThrow();
    expect(pickLeaderRow(LEADER_ASSETS[3], null).degraded).toBe('no_result');
    expect(pickLeaderRow(LEADER_ASSETS[3], 'not-an-object').degraded).toBe('no_result');
  });

  it('quote 中混入 null 时不污染换算（只取有效数值）', () => {
    const closes = [...Array.from({ length: 30 }, (_, i) => 50 + i), null];
    const highs = [...Array.from({ length: 30 }, () => 90), null];
    const row = pickLeaderRow(LEADER_ASSETS[0], chartPayload(closes as number[], highs as number[]));
    expect(row.points).toBe(30);
    expect(row.ret_1y).toBe(58);
    expect(row.dist_52w).toBe(-12.22);
  });
});

describe('cycle-leaders · pickLeaderRows', () => {
  it('顺序与 LEADER_ASSETS 对齐；失败标的占位不静默丢弃', () => {
    const { closes, highs } = risingSeries(40);
    const rows = pickLeaderRows([chartPayload(closes, highs), null, null, null, null]);
    expect(rows).toHaveLength(LEADER_ASSETS.length);
    expect(rows.map((r) => r.key)).toEqual(LEADER_ASSETS.map((s) => s.key));
    expect(rows[0].degraded).toBeNull();
    expect(rows.filter((r) => r.degraded !== null)).toHaveLength(LEADER_ASSETS.length - 1);
  });

  it('白名单只声明 5 个代表资产，层标签非空（对应层列必有值）', () => {
    expect(LEADER_ASSETS.map((s) => s.symbol)).toEqual(['BTC-USD', 'NVDA', 'GC=F', 'HG=F', 'TLT']);
    expect(LEADER_ASSETS.every((s) => s.layer.length > 0)).toBe(true);
  });
});
