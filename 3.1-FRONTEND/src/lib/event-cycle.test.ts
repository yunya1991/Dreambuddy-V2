import { mkdtemp, rm, writeFile } from 'fs/promises';
import os from 'os';
import path from 'path';
import { queryEventCycle } from '@/lib/event-cycle';

const NOW = new Date('2020-01-03T00:00:00Z').getTime();

function fixture() {
  return {
    schema_version: '1.0',
    as_of: '2020-01-02T00:00:00+00:00',
    availability: 'partial',
    degraded: ['pm_missing'],
    shadow: true,
    regime: { trade_date: '2020-01-02', quadrant: 'recovery', growth: 'up', inflation: 'down', prob: { recovery: 1 } },
    coverage: { verdict: 'PASS' },
    targets: {
      'fomc:us_index': { event_type: 'fomc', bucket: 'us_index', features: { vix: 16, nfci: null } },
    },
    forecasts: [
      {
        target: { event_type: 'fomc', bucket: 'us_index', release_at: '2020-01-03T19:00:00Z', features: { vix: 16 } },
        current: null,
        analog: { n: 12, horizons: { '20d': { p10: -0.02, p90: 0.03, n: 12 } }, neighbors: [{ case_id: 'past-1', distance: 0.2 }] },
        cycle: { n: 30, horizons: {} },
        sensitivity: {},
      },
    ],
    calibration: {
      overall: { admitted: false, label: '仅观察' },
      eval_plan: { primary_baseline: 'analog' },
      groups: [{ event_type: 'fomc', bucket: 'us_index', n: 59, admission: { admitted: false, reasons: ['matrix_baseline_missing'] } }],
    },
  };
}

describe('event-cycle 只读 API 查询', () => {
  let root: string;
  beforeEach(async () => {
    root = await mkdtemp(path.join(os.tmpdir(), 'event-cycle-'));
    await writeFile(path.join(root, 'cycle_snapshot.json'), JSON.stringify(fixture()));
    await writeFile(
      path.join(root, 'event_cases.jsonl'),
      `${JSON.stringify({ case_id: 'past-1', event_type: 'fomc', bucket: 'us_index', release_at: '2019-12-01T00:00:00Z', outcome: { car_20d: 0.01 } })}\n` +
        `${JSON.stringify({ case_id: 'future', event_type: 'fomc', bucket: 'us_index', release_at: '2020-01-04T00:00:00Z' })}\n`,
    );
  });
  afterEach(async () => rm(root, { recursive: true, force: true }));

  it('state 返回象限、特征、覆盖和影子标记', async () => {
    const result = await queryEventCycle('state', new URLSearchParams('as_of=2020-01-03T00:00:00Z'), root, NOW);
    expect(result.ok).toBe(true);
    expect(result.availability).toBe('partial');
    expect(result.data.regime.quadrant).toBe('recovery');
    expect(result.data.features.vix).toBe(16);
    expect(result.data.coverage.verdict).toBe('PASS');
    expect(result.data.shadow).toBe(true);
  });

  it('forecast 精确筛选并保留三组并列基线', async () => {
    const result = await queryEventCycle('forecast', new URLSearchParams('event_type=fomc&bucket=us_index&as_of=2020-01-03T00:00:00Z'), root, NOW);
    expect(result.data.analog.n).toBe(12);
    expect(result.data.cycle.n).toBe(30);
    expect(result.data.current).toBeNull();
    const missing = await queryEventCycle('forecast', new URLSearchParams('event_type=cpi&bucket=us_index&as_of=2020-01-03T00:00:00Z'), root, NOW);
    expect(missing.availability).toBe('none');
    expect(missing.degraded).toContain('no_matching_forecast');
  });

  it('as_of 早于快照时禁止返回未来快照', async () => {
    const result = await queryEventCycle('state', new URLSearchParams('as_of=2020-01-01T00:00:00Z'), root, NOW);
    expect(result.availability).toBe('none');
    expect(result.degraded).toContain('as_of_before_snapshot');
    expect(result.data).toBeNull();
  });

  it('cases 过滤未来记录、限制条数并附相似度', async () => {
    const result = await queryEventCycle('cases', new URLSearchParams('event_type=fomc&bucket=us_index&limit=1&as_of=2020-01-03T00:00:00Z'), root, NOW);
    expect(result.data.items).toHaveLength(1);
    expect(result.data.items[0].case_id).toBe('past-1');
    expect(result.data.items[0].similarity).toEqual({ distance: 0.2 });
  });

  it('calibration 只接受预注册窗口并保留仅观察门', async () => {
    const ok = await queryEventCycle('calibration', new URLSearchParams('event_type=fomc&bucket=us_index&window=registered&as_of=2020-01-03T00:00:00Z'), root, NOW);
    expect(ok.data.groups).toHaveLength(1);
    expect(ok.data.overall.label).toBe('仅观察');
    const bad = await queryEventCycle('calibration', new URLSearchParams('window=best&as_of=2020-01-03T00:00:00Z'), root, NOW);
    expect(bad.availability).toBe('none');
    expect(bad.degraded).toContain('window_not_preregistered');
  });

  it('comparison 返回配对指标、逐组明细与只读 reject 影子状态', async () => {
    await writeFile(path.join(root, 'model_comparison.json'), JSON.stringify({
      meta: { n_joined: 2, seed: 42 },
      overall: {
        n: 2,
        brier_vs_analog: { mean: 0.04, ci_low: 0.01, ci_high: 0.07, n: 2 },
        crps_vs_analog: { mean: -0.001, ci_low: -0.003, ci_high: 0.001, n: 2 },
      },
      per_group: { 'fomc/us_index': { n: 2, brier_vs_analog: { mean: 0.04, ci_low: 0.01, n: 2 } } },
    }));
    const result = await queryEventCycle('comparison', new URLSearchParams('as_of=2020-01-03T00:00:00Z'), root, NOW);
    expect(result.availability).toBe('partial');
    expect(result.data.primary_baseline).toBe('analog');
    expect(result.data.verdict).toBe('reject');
    expect(result.data.shadow).toBe(true);
    expect(result.data.groups).toHaveLength(1);
    expect(result.data.overall.brier_vs_analog.ci_low).toBe(0.01);
  });

  it('comparison 缺产物时 FAIL-OPEN，不伪造挑战者指标', async () => {
    const result = await queryEventCycle('comparison', new URLSearchParams('as_of=2020-01-03T00:00:00Z'), root, NOW);
    expect(result.ok).toBe(true);
    expect(result.availability).toBe('none');
    expect(result.degraded).toContain('comparison_unavailable');
    expect(result.data).toBeNull();
  });

  it('文件缺失或 as_of 非法均 FAIL-OPEN 为 none', async () => {
    const missing = await queryEventCycle('state', new URLSearchParams(), path.join(root, 'missing'), NOW);
    expect(missing.ok).toBe(true);
    expect(missing.availability).toBe('none');
    const invalid = await queryEventCycle('state', new URLSearchParams('as_of=bad'), root, NOW);
    expect(invalid.availability).toBe('none');
    expect(invalid.degraded).toContain('bad_as_of');
  });
});
