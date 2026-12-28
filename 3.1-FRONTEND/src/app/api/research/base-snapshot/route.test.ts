/**
 * @jest-environment node
 */
import { NextRequest } from 'next/server';

jest.mock('@/lib/research/spec-builder', () => ({
  buildResearchSpec: jest.fn(),
}));
jest.mock('@/lib/research/dataset-fetcher', () => ({
  fetchResearchDataset: jest.fn(),
}));

import { POST } from './route';
import { buildResearchSpec } from '@/lib/research/spec-builder';
import { fetchResearchDataset } from '@/lib/research/dataset-fetcher';

const SPEC = {
  spec_id: 'spec-test',
  task_id: 't1',
  kind: 'generic',
  subjects: ['bitcoin'],
  horizon: null,
  slots: [
    { id: 'price_snapshot', title: '当前价格与关键位', track: 'D', inputs: ['price'], required: true },
    { id: 'trend_structure', title: '趋势与技术面', track: 'D', inputs: ['technical'], required: true },
    { id: 'onchain_structure', title: '链上结构', track: 'D', inputs: ['onchain'], required: false },
  ],
};

const DATASET = {
  price: {
    symbol: 'BTC',
    value: 48401.9,
    unit: 'USDT',
    as_of: '2026-12-28 06:11Z 取数时刻（上游未提供报价时间）',
    source: 'L1 market.price（BTC）',
  },
  technical: {
    symbol: 'BTC',
    bar: '1d',
    sample_n: 363,
    span: '2025-12-29~2026-12-26',
    close: 49345.75,
    ma20: 47055.15,
    ma60: 59774.97,
    price_vs_ma20: 0.0487,
    rsi14: 47.7,
    rsi_zone: '中性',
    macd: { dif: -2034.85, dea: -3232.71 },
    atr14: 2739.37,
    atr_pct: 0.0555,
    boll: { upper: 50538.81, mid: 47055.15, lower: 43571.49, pctb: 0.83 },
    vol_ratio: 0.52,
    support: 45649.23,
    resistance: 51100.24,
    support_dist: 0.0749,
    resistance_dist: 0.0356,
    support_touches: 14,
    resistance_touches: 4,
    source: 'l0.market.candles',
    notes: [],
  },
  onchain: { metrics: { mvrv: 1.4 }, as_of: '2026-12-28', source: '19-DAL', notes: [] },
};

const post = (body: unknown) =>
  POST(
    new NextRequest('http://localhost/api/research/base-snapshot', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  );

beforeEach(() => {
  (buildResearchSpec as jest.Mock).mockReturnValue(SPEC);
  (fetchResearchDataset as jest.Mock).mockResolvedValue({
    dataset: DATASET,
    filled: ['price', 'technical'],
    missing: ['onchain'],
    notes: [],
  });
});

afterEach(() => {
  jest.clearAllMocks();
});

describe('POST /api/research/base-snapshot', () => {
  it('返回确定性底座文本与覆盖信息，不含任何判断', async () => {
    const res = await post({ message: '分析比特币价格趋势' });
    const json = await res.json();

    expect(res.status).toBe(200);
    expect(json.ok).toBe(true);
    expect(json.data.text).toContain('【数据底座');
    expect(json.data.text).toContain('现价：48401.9 USDT');
    expect(json.data.text).toContain('MA60：59774.97');
    expect(json.data.text).toContain('链上结构');
    expect(json.data.coverage).toMatchObject({ filled: ['price', 'technical'], missing: ['onchain'] });
    // 底座只陈述数据，不出现方向性结论（免责声明里的「建议」不算结论）
    expect(json.data.text).not.toContain('看多');
    expect(json.data.text).not.toContain('看空');
  });

  it('blocks 白名单只裁剪块，不改数值口径', async () => {
    const res = await post({ message: '分析比特币价格趋势', blocks: ['trend_structure'] });
    const json = await res.json();

    expect(json.data.blocks.map((b: { slot_id: string }) => b.slot_id)).toEqual(['trend_structure']);
    expect(json.data.text).toContain('趋势与技术面');
    expect(json.data.text).not.toContain('当前价格与关键位');
    expect(json.data.text).toContain('MA60：59774.97');
  });

  it('未知 block 被忽略并回报，不静默吞掉', async () => {
    const res = await post({ message: '分析比特币价格趋势', blocks: ['trend_structure', 'made_up'] });
    const json = await res.json();

    expect(json.data.ignored_blocks).toEqual(['made_up']);
    expect(json.data.blocks).toHaveLength(1);
  });

  it('缺少 message 返回 400', async () => {
    const res = await post({ blocks: ['trend_structure'] });
    expect(res.status).toBe(400);
    expect((await res.json()).ok).toBe(false);
  });

  it('取数异常时 FAIL-OPEN 返回降级而不是抛错', async () => {
    (fetchResearchDataset as jest.Mock).mockRejectedValue(new Error('L1 未命中'));
    const res = await post({ message: '分析比特币价格趋势' });
    const json = await res.json();

    expect(res.status).toBe(200);
    expect(json).toMatchObject({ ok: false, degraded: true, error: 'L1 未命中' });
  });
});
