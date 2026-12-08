import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { HistoricalCyclePanel } from './HistoricalCyclePanel';
import { RegimeQuadrantCard } from './RegimeQuadrantCard';
import { AnalogCaseTable } from './AnalogCaseTable';
import { ForecastFanChart } from './ForecastFanChart';
import { FedIndicatorGrid } from './FedIndicatorGrid';
import { CalibrationBadge } from './CalibrationBadge';

const regime = {
  growth: 'up',
  inflation: 'up',
  quadrant: 'overheat',
  prob: { reflation: 0.05, recovery: 0.15, overheat: 0.65, stagflation: 0.15 },
};

const distributions = {
  '1d': { p10: -0.04, p25: -0.02, p50: 0.01, p75: 0.03, p90: 0.05, n: 6, n_eff: 5.5 },
  '5d': { p10: -0.06, p25: -0.03, p50: 0.015, p75: 0.04, p90: 0.07, n: 6, n_eff: 5.5 },
  '20d': { p10: -0.08, p25: -0.04, p50: 0.02, p75: 0.05, p90: 0.09, n: 6, n_eff: 5.5 },
  '60d': { p10: -0.1, p25: -0.05, p50: 0.025, p75: 0.06, p90: 0.11, n: 6, n_eff: 5.5 },
};

const forecast = {
  target: { event_type: 'fomc', bucket: 'crypto_l1l2' },
  current: { direction: 'short', strength: 0.8, confidence: 0.6, n: 6, horizons: distributions },
  analog: { n: 6, n_eff: 5.5, hit_rate: 0.67, degraded: ['low_n'], horizons: distributions },
  cycle: {
    n: 12,
    n_eff: 12,
    next_quadrant: { reflation: 0.1, recovery: 0.2, overheat: 0.5, stagflation: 0.2 },
    per_quadrant: {},
    horizons: Object.fromEntries(
      Object.entries(distributions).map(([key, value]) => [key, { ...value, n: 12, n_eff: 12 }]),
    ),
  },
  sensitivity: {},
};

const historicalCase = {
  case_id: 'case-1',
  release_at: '2024-01-31T19:00:00Z',
  event_type: 'fomc',
  surprise: 0.25,
  regime: { growth: 'up', inflation: 'up', quadrant: 'overheat', prob: regime.prob },
  outcome: { car_1d: -0.01, car_5d: -0.02, car_20d: 0.03, car_60d: 0.04, label: 'up' },
  similarity: 0.82,
};

const calibration = {
  overall: { admitted: false, label: '仅观察', reasons: ['low_n'] },
  groups: [
    {
      event_type: 'fomc',
      bucket: 'crypto_l1l2',
      n: 6,
      hit_rate: { point: 0.67, ci_low: 0.4, ci_high: 0.8 },
      brier: { point: 0.21 },
      intervals: { '20d': { coverage_80: { point: 0.75, ci_low: 0.55, ci_high: 0.88 } } },
      ece: { point: 0.04 },
      drift: {
        ma200_dev_pct: { point: 0.23, alert: true, n_reference: 10, n_current: 6, degraded: [] },
      },
      admission: {
        admitted: false,
        label: '仅观察',
        reasons: ['hit_wilson_not_above_50', 'matrix_baseline_missing'],
      },
    },
  ],
};

const features = {
  yield_curve_10y2y: 0.42,
  inflation_3m_annualized: 0.031,
  sahm: 0.27,
  nfci: -0.12,
  policy_path_bps: 25,
};

const successData: Record<string, unknown> = {
  state: { regime, features, coverage: { macro: 0.8, price_days: 3200 }, shadow: true },
  forecast,
  cases: { items: [historicalCase] },
  calibration,
};

function mockApi(overrides: Record<string, { availability?: string; degraded?: string[]; data?: unknown }> = {}) {
  const fetchMock = jest.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    const endpoint = ['state', 'forecast', 'cases', 'calibration'].find((name) =>
      url.includes(`/event-cycle/${name}`),
    );
    const override = endpoint ? overrides[endpoint] : undefined;
    const body = {
      ok: true,
      availability: override?.availability || 'ok',
      degraded: override?.degraded || [],
      as_of: '2026-12-07T12:00:00Z',
      data: override && 'data' in override ? override.data : endpoint ? successData[endpoint] : null,
    };
    return { ok: true, json: async () => body } as Response;
  });
  global.fetch = fetchMock as unknown as typeof fetch;
  return fetchMock;
}

const originalFetch = global.fetch;

afterEach(() => {
  global.fetch = originalFetch;
});

describe('HistoricalCyclePanel', () => {
  it('展示影子顶栏与首屏三区块，案例和美联储指标默认折叠', async () => {
    const fetchMock = mockApi();
    render(<HistoricalCyclePanel />);

    expect(await screen.findByText('2026-12-07T12:00:00Z')).toBeInTheDocument();
    expect(screen.getByText('影子 / 未参与实盘')).toBeInTheDocument();
    expect(screen.getByTestId('cycle-sample-count')).toHaveTextContent('n=6');
    expect(screen.getByTestId('regime-quadrant-card')).toBeInTheDocument();
    expect(screen.getByTestId('forecast-fan-chart')).toBeInTheDocument();
    expect(screen.getByText('现状输出', { selector: 'h3' })).toBeInTheDocument();
    expect(screen.getByText('历史类比 · 主基线', { selector: 'h3' })).toBeInTheDocument();
    expect(screen.queryByText(historicalCase.release_at)).toBeNull();
    expect(screen.queryByTestId('fed-indicator-grid')).toBeNull();
    expect(screen.queryByRole('button', { name: /应用到门禁/ })).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: /历史案例/ }));
    expect(await screen.findByText(historicalCase.release_at)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /美联储指标/ }));
    expect(screen.getByTestId('fed-indicator-grid')).toBeInTheDocument();

    expect(fetchMock).toHaveBeenCalledWith('/api/fundamental/event-cycle/state', { cache: 'no-store' });
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/fundamental/event-cycle/forecast?event_type=fomc&bucket=crypto_l1l2',
      { cache: 'no-store' },
    );
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/fundamental/event-cycle/cases?event_type=fomc&bucket=crypto_l1l2&limit=20',
      { cache: 'no-store' },
    );
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/fundamental/event-cycle/calibration?event_type=fomc&bucket=crypto_l1l2&window=registered',
      { cache: 'no-store' },
    );
  });

  it('顶栏覆盖摘要只展示标量，不展开嵌套 coverage 大对象', async () => {
    mockApi({
      state: {
        data: {
          regime,
          features,
          coverage: { gate: 'G0', nested: { secret: 'NESTED_SHOULD_NOT_RENDER' } }, // secret-scan: allow
          shadow: true,
        },
      },
    });
    render(<HistoricalCyclePanel />);
    expect(await screen.findByText('2026-12-07T12:00:00Z')).toBeInTheDocument();
    expect(screen.getByText(/数据覆盖：/)).toHaveTextContent('gate=G0');
    expect(screen.queryByText(/NESTED_SHOULD_NOT_RENDER/)).toBeNull();
  });

  it('availability=none 时说明缺失数据类别与补齐方式', async () => {
    mockApi({
      state: { availability: 'none', degraded: ['macro_missing'], data: null },
      forecast: { availability: 'none', degraded: ['no_analog_history'], data: null },
      cases: { availability: 'none', degraded: ['no_cases'], data: { items: [] } },
      calibration: { availability: 'none', degraded: ['no_predictions'], data: null },
    });
    render(<HistoricalCyclePanel />);

    expect(await screen.findByText(/缺少宏观增长\/通胀与象限数据/)).toHaveTextContent(
      '请补齐 INDPRO、CPI/PCE',
    );
    expect(screen.getByText(/缺少历史类比或周期先验数据/)).toHaveTextContent(
      '请补齐历史案例 outcome',
    );
    expect(screen.getByText(/缺少样本外预测与结果回写/)).toHaveTextContent('walk-forward');
    fireEvent.click(screen.getByRole('button', { name: /历史案例/ }));
    expect(screen.getByText(/缺少历史案例与收益结局/)).toHaveTextContent('event_cases.jsonl');
  });
});

describe('周期展示组件', () => {
  it('四象限标出当前位置、相位概率与下一相位概率', () => {
    render(<RegimeQuadrantCard regime={regime} nextQuadrant={forecast.cycle.next_quadrant} />);
    expect(screen.getByTestId('quadrant-overheat')).toHaveAttribute('data-current', 'true');
    expect(screen.getByTestId('quadrant-overheat')).toHaveTextContent('当前位置');
    expect(screen.getByTestId('quadrant-overheat')).toHaveTextContent('65.0%');
    expect(screen.getByTestId('quadrant-overheat')).toHaveTextContent('下一相位 50.0%');
    expect(screen.getByText('增长 up · 通胀 up')).toBeInTheDocument();
  });

  it('三组基线独立展示区间，n<8 灰显并标低样本', () => {
    render(<ForecastFanChart data={forecast} />);
    expect(screen.getByText('现状输出', { selector: 'h3' })).toBeInTheDocument();
    expect(screen.getByText('历史类比 · 主基线', { selector: 'h3' })).toBeInTheDocument();
    expect(screen.getByText('周期先验 · 独立对照', { selector: 'h3' })).toBeInTheDocument();
    expect(screen.getByTestId('forecast-analog-20d')).toHaveClass('opacity-50');
    expect(screen.getByTestId('forecast-analog-20d')).toHaveTextContent('n=6');
    expect(screen.getByTestId('forecast-analog-20d')).toHaveTextContent('低样本');
    expect(screen.getByTestId('forecast-analog-20d')).toHaveTextContent('P10–P90');
    expect(screen.queryByText(/融合预测/)).toBeNull();
  });

  it('历史案例展示意外、象限、收益与相似度，并可展开 60 日结局', () => {
    render(<AnalogCaseTable items={[historicalCase]} />);
    expect(screen.getByText(historicalCase.release_at)).toBeInTheDocument();
    expect(screen.getByText('82.0%')).toBeInTheDocument();
    expect(screen.getByTestId('analog-case-list')).toHaveClass('min-w-0');
    fireEvent.click(screen.getByRole('button', { name: /展开案例/ }));
    expect(screen.getByText('1/5/20/60 日结局')).toBeInTheDocument();
    expect(screen.getByText('4.00%')).toBeInTheDocument();
  });

  it('兼容 API 返回的 distance 相似度对象', () => {
    render(
      <AnalogCaseTable
        items={[{ ...historicalCase, similarity: { distance: 0.1234 } }]}
      />,
    );
    expect(screen.getByText('距离 0.123')).toBeInTheDocument();
  });

  it('美联储指标网格展示五类快照且不为缺值造数', () => {
    render(<FedIndicatorGrid features={{ ...features, policy_path_bps: null }} />);
    expect(screen.getByTestId('fed-indicator-grid')).toBeInTheDocument();
    expect(screen.getByText('收益率曲线 10Y–2Y')).toBeInTheDocument();
    expect(screen.getByText('就业 Sahm')).toBeInTheDocument();
    expect(screen.getByText('NFCI')).toBeInTheDocument();
    expect(screen.getByTestId('fed-indicator-policy_path')).toHaveTextContent('—');
    expect(screen.getAllByText('快照 n=1')).toHaveLength(5);
  });

  it('校准未准入时忽略后端误导标签并展示 CI、n 与低样本', () => {
    render(
      <CalibrationBadge
        overall={{ admitted: false, label: '历史校准参考', reasons: ['low_n'] }}
        groups={calibration.groups}
      />,
    );
    expect(screen.getByText('样本不足/未过准入门，仅供参考')).toBeInTheDocument();
    expect(screen.queryByText('历史校准参考')).toBeNull();
    expect(screen.queryByText(/已校准参考/)).toBeNull();
    expect(screen.getByTestId('calibration-group-fomc-crypto_l1l2')).toHaveClass('opacity-50');
    expect(screen.getByTestId('calibration-group-fomc-crypto_l1l2')).toHaveTextContent('n=6');
    expect(screen.getByTestId('calibration-group-fomc-crypto_l1l2')).toHaveTextContent('低样本');
    expect(screen.getByText('Brier')).toBeInTheDocument();
    expect(screen.getByText('0.210')).toBeInTheDocument();
    expect(screen.getByText(/95% CI \[40.0%, 80.0%\]/)).toBeInTheDocument();
    expect(screen.getByText('80% 区间覆盖率')).toBeInTheDocument();
    expect(screen.getByText('75.0%')).toBeInTheDocument();
    const group = screen.getByTestId('calibration-group-fomc-crypto_l1l2');
    expect(group).toHaveTextContent('ma200_dev_pct PSI=0.230');
    expect(group).toHaveTextContent('告警');
    expect(group).toHaveTextContent('n_ref=10 · n_current=6');
    expect(group).toHaveTextContent('准入原因');
    expect(group).toHaveTextContent('命中率 CI 下界未超过 50%');
    expect(group).toHaveTextContent('缺矩阵基线');
  });
});
