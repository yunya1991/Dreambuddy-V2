import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { EightDimHealthPanel } from '@/components/visual/EightDimHealthPanel';
import type { EightDimHealth, EightDimHealthDimension, EightDimHealthFactor } from '@/components/visual/types';

const DIMS = ['C1', 'C2', 'C3', 'C4', 'C6', 'C7', 'C8', 'news'];

function mkFactor(i: number, over: Partial<EightDimHealthFactor> = {}): EightDimHealthFactor {
  return {
    dimension: DIMS[i % DIMS.length],
    factor: `factor_${i}`,
    status: 'available',
    unavailable_reason: '',
    n_calendar_days: 300,
    coverage_ratio: 0.95,
    age_days: 1,
    pit_unsafe: false,
    degenerate_ratio: 0,
    value_validation_status: 'candidate_frozen',
    first: 1700000000,
    last: 1796000000,
    n_points: 300,
    feature_method_id: null,
    feature_role: null,
    leader_asset: null,
    unit: null,
    native_frequency: null,
    ...over,
  };
}

function mkPayload(factors: EightDimHealthFactor[], minCalendarDays = 250): EightDimHealth {
  const dimensions: EightDimHealthDimension[] = DIMS.map((d) => {
    const list = factors.filter((f) => f.dimension === d);
    return {
      dimension: d,
      label: d,
      n_factors: list.length,
      n_available: list.filter((f) => f.status === 'available').length,
      n_stale: list.filter((f) => f.status === 'stale').length,
      n_unavailable: list.filter((f) => f.status === 'unavailable').length,
      n_degenerate: list.filter((f) => (f.degenerate_ratio ?? 0) > 0.5).length,
      n_pit_unsafe: list.filter((f) => f.pit_unsafe).length,
    };
  }).filter((d) => d.n_factors > 0);
  return {
    ok: true,
    as_of: 1796842800,
    snapshot_id: 'test',
    generated_at: '2026-12-10T00:00:00Z',
    asset_scope: 'crypto_market_level',
    dimensions,
    factors,
    summary: {
      total: factors.length,
      available: factors.filter((f) => f.status === 'available').length,
      stale: factors.filter((f) => f.status === 'stale').length,
      unavailable: factors.filter((f) => f.status === 'unavailable').length,
      degenerate: 0,
      pit_unsafe: factors.filter((f) => f.pit_unsafe).length,
      min_calendar_days: minCalendarDays,
    },
  };
}

const fetchMock = jest.fn();

beforeEach(() => {
  fetchMock.mockReset();
  global.fetch = fetchMock as unknown as typeof fetch;
});

function mockHealth(payload: EightDimHealth, ok = true) {
  fetchMock.mockResolvedValue({ ok, json: async () => payload });
}

function rowOf(factorName: string): HTMLElement {
  return screen.getByText(factorName).closest('tr') as HTMLElement;
}

describe('EightDimHealthPanel（八维数据健康矩阵）', () => {
  it('渲染 35 因子并显示汇总概览（TR-7.1）', async () => {
    mockHealth(mkPayload(Array.from({ length: 35 }, (_, i) => mkFactor(i))));
    render(<EightDimHealthPanel />);
    await screen.findByText('因子总数');
    expect(screen.getByText('数据健康矩阵')).toBeInTheDocument();
    const factorButtons = screen.getAllByRole('button', { name: /^factor_\d+$/ });
    expect(factorButtons).toHaveLength(35);
    // 汇总：因子总数 35
    const totalCell = screen.getByText('因子总数').closest('div') as HTMLElement;
    expect(within(totalCell).getByText('35')).toBeInTheDocument();
  });

  it('状态颜色按严重度分级（unavailable 红 / stale 黄 / pit 橙 / 低覆盖黄 / 退化紫 / 正常绿）', async () => {
    const factors = [
      mkFactor(0, { factor: 'f_ok', coverage_ratio: 0.95 }),
      mkFactor(1, { factor: 'f_stale', status: 'stale' }),
      mkFactor(2, { factor: 'f_pit', pit_unsafe: true }),
      mkFactor(3, { factor: 'f_low', coverage_ratio: 0.5 }),
      mkFactor(4, { factor: 'f_deg', degenerate_ratio: 0.8 }),
      mkFactor(5, { factor: 'f_unavail', status: 'unavailable', n_calendar_days: 40 }),
    ];
    mockHealth(mkPayload(factors));
    render(<EightDimHealthPanel />);
    await screen.findByText('因子总数');

    const toneOf = (name: string, label: string) => {
      const chip = within(rowOf(name)).getByText(label);
      return chip.className;
    };
    expect(toneOf('f_ok', '可用')).toContain('emerald');
    expect(toneOf('f_stale', '陈旧')).toContain('amber');
    expect(toneOf('f_pit', 'PIT 不安全')).toContain('orange');
    expect(toneOf('f_low', '低覆盖')).toContain('yellow');
    expect(toneOf('f_deg', '退化')).toContain('fuchsia');
    expect(toneOf('f_unavail', '不可用')).toContain('rose');
  });

  it('显示缺口天数：距最小日历天数阈值的差额（TR-7.1）', async () => {
    mockHealth(
      mkPayload([mkFactor(0, { factor: 'f_gap', status: 'unavailable', n_calendar_days: 100 })], 250),
    );
    render(<EightDimHealthPanel />);
    await screen.findByText('因子总数');
    // 250 - 100 = 150
    expect(within(rowOf('f_gap')).getByText('150d')).toBeInTheDocument();
  });

  it('C4 当下方向与历史健康并列展示，不把 FedWatch 标成历史可用', async () => {
    mockHealth(
      mkPayload([
        mkFactor(3, {
          factor: 'fed_hike_prob',
          dimension: 'C4',
          status: 'unavailable',
          unavailable_reason: 'insufficient_calendar_days',
          n_calendar_days: 12,
          current_assessment: {
            direction: -1,
            strength: 0.804,
            direction_label: '加息预期偏空',
            basis: 'current_policy_probability',
            calibrated: false,
            observation_ts: 1797206400,
          },
        }),
      ]),
    );
    render(<EightDimHealthPanel />);
    await screen.findByText('因子总数');

    const row = rowOf('fed_hike_prob');
    expect(within(row).getByText('加息预期偏空')).toBeInTheDocument();
    expect(within(row).getByText('80.4%')).toBeInTheDocument();
    expect(within(row).getByText(/未校准/)).toBeInTheDocument();
    expect(within(row).getByText('不可用')).toBeInTheDocument();
    expect(within(row).getByText('238d')).toBeInTheDocument();
  });

  it('C4 月度指标展示最近发布日期与距今天数', async () => {
    mockHealth(
      mkPayload([
        mkFactor(3, {
          factor: 'cpi_z_momentum',
          dimension: 'C4',
          current_assessment: {
            direction: 1,
            strength: null,
            direction_label: '降温偏多',
            basis: 'latest_observation_change',
            calibrated: false,
            observation_ts: Date.UTC(2026, 10, 1) / 1000,
            release_ts: Date.UTC(2026, 11, 10) / 1000,
            release_age_days: 4,
          },
        }),
      ]),
    );
    render(<EightDimHealthPanel />);
    await screen.findByText('因子总数');

    const row = rowOf('cpi_z_momentum');
    expect(within(row).getByText('降温偏多')).toBeInTheDocument();
    expect(within(row).getByText(/发布 2026-12-10 · 4d 前/)).toBeInTheDocument();
  });

  it('点击因子名下钻回调（dimension, factor）（TR-7.1）', async () => {
    const user = userEvent.setup();
    const onDrill = jest.fn();
    mockHealth(mkPayload([mkFactor(0, { factor: 'funding_rate', dimension: 'C1' })]));
    render(<EightDimHealthPanel onDrill={onDrill} />);
    await screen.findByText('因子总数');
    await user.click(screen.getByRole('button', { name: 'funding_rate' }));
    expect(onDrill).toHaveBeenCalledWith('C1', 'funding_rate');
  });

  it('FAIL-OPEN：ok=false 时显示降级空态，不伪造数据', async () => {
    mockHealth(
      { ...mkPayload([]), ok: false, error: 'panel db not found' },
      true,
    );
    render(<EightDimHealthPanel />);
    expect(await screen.findByText(/健康矩阵暂不可用/)).toBeInTheDocument();
    expect(screen.getByText(/FAIL-OPEN/)).toBeInTheDocument();
  });
});
