import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { DimensionChart, EightDimBoard } from '@/components/visual/EightDimBoard';
import type { EightDimDimension, EightDimFactor } from '@/components/visual/types';

function factor(
  name: string,
  status: 'available' | 'unavailable',
  n = 3,
  extra: Partial<EightDimFactor> = {},
): EightDimFactor {
  const series =
    status === 'available'
      ? Array.from({ length: n }, (_, i) => ({
          t: 1700000000 + i * 86400,
          raw: 1 + i * 0.1,
          transformed: 0.01 + i * 0.001,
          anchor: 1.1 + i * 0.1,
          abs_dev: 0,
          dev: 0,
          pct: 0.5,
          status: 'ok',
        }))
      : [];
  return {
    factor_name: name,
    feature_definition_id: status === 'available' ? `fd-${name}` : null,
    anchor: status === 'available' ? { type: 'dynamic', id: 'ema20' } : null,
    n: series.length,
    status,
    unavailable_reason: status === 'available' ? '' : 'insufficient_or_no_data',
    series,
    latest: null,
    available_anchors: [],
    ...extra,
  };
}

function dim(factors: EightDimFactor[]): EightDimDimension {
  return {
    dimension: 'C1',
    label: '资金面/衍生品',
    status: factors.some(f => f.status === 'available') ? 'available' : 'unavailable',
    factors,
  };
}

describe('DimensionChart（八维状态 维度图）', () => {
  it('全部因子不可用时显示诚实占位，不补造', () => {
    render(<DimensionChart dimension={dim([factor('funding_rate', 'unavailable')])} />);
    expect(screen.getByText(/全部因子不可用/)).toBeInTheDocument();
  });

  it('C4 短历史概率仍显示当下真实方向，并明确未校准', () => {
    render(
      <DimensionChart
        dimension={{
          ...dim([
            factor('fed_hike_prob', 'unavailable', 0, {
              current_assessment: {
                direction: -1,
                strength: 0.804,
                direction_label: '加息预期偏空',
                basis: 'current_policy_probability',
                calibrated: false,
                observation_ts: 1797206400,
                release_ts: null,
                reason: null,
              },
            }),
          ]),
          dimension: 'C4',
          label: '宏观日历',
        }}
      />,
    );

    expect(screen.getByText('加息预期偏空')).toBeInTheDocument();
    expect(screen.getByText('80.4%')).toBeInTheDocument();
    expect(screen.getByText(/当下语义 · 未校准/)).toBeInTheDocument();
    expect(screen.getByText(/历史样本不足/)).toBeInTheDocument();
  });

  it('C4 月度方向无强度时仍显示两期变化和发布事件', () => {
    render(
      <DimensionChart
        dimension={{
          ...dim([
            factor('cpi_z_momentum', 'available', 300, {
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
          dimension: 'C4',
          label: '宏观日历',
        }}
      />,
    );

    expect(screen.getByText('最近两期变化')).toBeInTheDocument();
    expect(screen.getByText(/发布 2026-12-10 · 4d 前/)).toBeInTheDocument();
    expect(screen.queryByText('无真实观测')).not.toBeInTheDocument();
  });

  it('可用因子可显隐，不可用因子禁用', async () => {
    const user = userEvent.setup();
    render(
      <DimensionChart
        dimension={dim([factor('funding_rate', 'available'), factor('open_interest', 'unavailable')])}
      />,
    );

    const avail = screen.getByRole('button', { name: /funding_rate/ });
    expect(avail).toHaveAttribute('aria-pressed', 'true');
    await user.click(avail);
    expect(avail).toHaveAttribute('aria-pressed', 'false');

    expect(screen.getByRole('button', { name: /open_interest/ })).toBeDisabled();
  });

  it('不同单位因子阻断同轴叠加，切换单位后可单独查看', async () => {
    const user = userEvent.setup();
    render(
      <DimensionChart
        dimension={dim([
          factor('funding_rate', 'available', 3, { unit: 'pct' }),
          factor('open_interest', 'available', 3, { unit: 'usd' }),
        ])}
      />,
    );
    expect(screen.getByText(/单位不同，已阻断跨因子叠加/)).toBeInTheDocument();
    const oi = screen.getByRole('button', { name: /open_interest/ });
    expect(oi).toHaveAttribute('aria-pressed', 'false');
    await user.click(screen.getByRole('button', { name: /usd/ }));
    expect(oi).toHaveAttribute('aria-pressed', 'true');
  });

  it('未通过特征价值验证的因子灰显并说明原因，仍展示原始轨迹', () => {
    render(
      <DimensionChart
        dimension={dim([
          factor('funding_rate', 'available', 3, {
            unit: 'pct',
            value_validation_status: 'insufficient',
          }),
        ])}
      />,
    );
    expect(screen.getByText('样本不足')).toBeInTheDocument();
    expect(screen.getByText(/灰显：/)).toBeInTheDocument();
    expect(screen.getByText(/仍展示原始轨迹/)).toBeInTheDocument();
    expect(screen.getByText(/副图 · 偏离/)).toBeInTheDocument();
    expect(screen.getByText(/副图 · 分位/)).toBeInTheDocument();
  });

  it('已验证因子显示状态徽标（技术化主图）', () => {
    render(
      <DimensionChart
        dimension={dim([
          factor('funding_rate', 'available', 3, {
            unit: 'pct',
            value_validation_status: 'state_validated',
          }),
        ])}
      />,
    );
    expect(screen.getByText('状态已验证')).toBeInTheDocument();
    expect(screen.queryByText(/灰显：/)).not.toBeInTheDocument();
  });

  it('按 series_meta.has_more 提供「加载更早序列」并回调维度', async () => {
    const user = userEvent.setup();
    const onLoadOlder = jest.fn();
    render(
      <DimensionChart
        dimension={dim([
          factor('funding_rate', 'available', 3, {
            value_validation_status: 'state_validated',
            series_meta: {
              total_points: 100,
              returned_points: 3,
              has_more: true,
              next_before: 1700000000,
              limit: 3,
              before: null,
              start: null,
              end: null,
              as_of: 1700172800,
              snapshot_id: 'snap-test',
            },
          }),
        ])}
        onLoadOlder={onLoadOlder}
      />,
    );
    await user.click(screen.getByRole('button', { name: /加载更早序列/ }));
    expect(onLoadOlder).toHaveBeenCalledWith('C1');
  });
});

describe('EightDimBoard 视图切换（Task 7 / TR-7.1）', () => {
  const overviewPayload = {
    ok: true,
    eight_dim: {
      available: true,
      as_of: 1700000000,
      dimensions: [],
      matrix: {
        title: '偏离热力',
        cols: [],
        col_labels: [],
        rows: [],
        row_labels: [],
        values: [],
        status: [],
        value_unit: 'z',
        market_level_proxy: false,
      },
      table: { columns: [], rows: [] },
      unavailable: [],
      state_layer: { reason: 'Phase 1e 未开放' },
      availability_basis: 'eod',
      asset_scope: 'crypto_market_level',
      symbols: ['BTC'],
      cached: false,
    },
  };
  const healthPayload = {
    ok: true,
    as_of: 1796842800,
    snapshot_id: 'test',
    generated_at: '2026-12-10T00:00:00Z',
    asset_scope: 'crypto_market_level',
    dimensions: [],
    factors: [],
    summary: { total: 0, available: 0, stale: 0, unavailable: 0, degenerate: 0, pit_unsafe: 0, min_calendar_days: 250 },
  };

  beforeEach(() => {
    global.fetch = jest.fn((url: string) => {
      const u = String(url);
      const body = u.includes('/eight-dim/health') ? healthPayload : overviewPayload;
      return Promise.resolve({ ok: true, json: async () => body });
    }) as unknown as typeof fetch;
  });

  it('C4 力量视图实际渲染当下方向，且不把短历史因子伪装成可用', async () => {
    const c4 = {
      ...dim([
        factor('cpi_z_momentum', 'available', 30, {
          semantics: { display_name: 'CPI z 动量' } as EightDimFactor['semantics'],
          current_assessment: {
            direction: 1,
            strength: null,
            direction_label: '降温偏多',
            basis: 'latest_observation_change',
            calibrated: false,
            release_ts: Date.UTC(2026, 11, 10) / 1000,
            release_age_days: 4,
          },
        }),
        factor('fed_hike_prob', 'unavailable', 0, {
          semantics: { display_name: '美联储加息概率' } as EightDimFactor['semantics'],
          unavailable_reason: 'insufficient_calendar_days',
          current_assessment: {
            direction: -1,
            strength: 0.804,
            direction_label: '加息预期偏空',
            basis: 'current_policy_probability',
            calibrated: false,
          },
        }),
      ]),
      dimension: 'C4',
      label: '宏观日历',
    };
    const payload = {
      ...overviewPayload,
      eight_dim: {
        ...overviewPayload.eight_dim,
        dimensions: [c4],
        force_scope: { dimensions: ['C4'] },
      },
    };
    global.fetch = jest.fn((url: string) => {
      const u = String(url);
      const body = u.includes('/eight-dim/health') ? healthPayload : payload;
      return Promise.resolve({ ok: true, json: async () => body });
    }) as unknown as typeof fetch;

    render(<EightDimBoard />);

    expect(await screen.findByText('当下宏观方向 · 按最新真实观测持续定向；非发布日不代表新事件')).toBeInTheDocument();
    const cpiCard = screen.getByTestId('c4-current-observation-cpi_z_momentum');
    const hikeCard = screen.getByTestId('c4-current-observation-fed_hike_prob');
    expect(within(cpiCard).getByText('降温偏多')).toBeInTheDocument();
    expect(within(hikeCard).getByText('加息预期偏空')).toBeInTheDocument();
    expect(within(hikeCard).getByText('80.4%')).toBeInTheDocument();
    expect(screen.getByText(/力量不可用：insufficient_calendar_days/)).toBeInTheDocument();
    expect(screen.getAllByText(/历史样本不足，250d 门槛不变/).length).toBeGreaterThan(0);
  });

  it('维度页签计数包含已有当下真实观测的短历史因子', async () => {
    const c4 = {
      ...dim([
        factor('cpi_z_momentum', 'available', 30, {
          semantics: { display_name: 'CPI z 动量' } as EightDimFactor['semantics'],
          current_assessment: { direction: 1, strength: null, direction_label: '降温偏多', basis: 'latest_observation_change', calibrated: false },
        }),
        factor('fed_hike_prob', 'unavailable', 0, {
          semantics: { display_name: '美联储加息概率' } as EightDimFactor['semantics'],
          unavailable_reason: 'insufficient_calendar_days',
          current_assessment: { direction: -1, strength: 0.804, direction_label: '加息预期偏空', basis: 'current_policy_probability', calibrated: false },
        }),
        factor('no_data_factor', 'unavailable', 0, {
          semantics: { display_name: '无数据因子' } as EightDimFactor['semantics'],
          current_assessment: null,
        }),
      ]),
      dimension: 'C4',
      label: '宏观日历',
    };
    global.fetch = jest.fn((url: string) => {
      const body = String(url).includes('/eight-dim/health')
        ? healthPayload
        : { ...overviewPayload, eight_dim: { ...overviewPayload.eight_dim, dimensions: [c4], force_scope: { dimensions: ['C4'] } } };
      return Promise.resolve({ ok: true, json: async () => body });
    }) as unknown as typeof fetch;

    render(<EightDimBoard />);

    expect(await screen.findByText('当下宏观方向 · 按最新真实观测持续定向；非发布日不代表新事件')).toBeInTheDocument();
    expect(screen.getByText('2/3')).toBeInTheDocument();
    expect(screen.queryByText('1/3')).not.toBeInTheDocument();
  });

  it('可在图表视图与健康矩阵间切换', async () => {
    const user = userEvent.setup();
    render(<EightDimBoard />);

    expect(screen.getByRole('button', { name: '图表视图' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '健康矩阵' }));
    expect(await screen.findByText('数据健康矩阵')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '图表视图' }));
    expect(screen.queryByText('数据健康矩阵')).not.toBeInTheDocument();
  });
});
