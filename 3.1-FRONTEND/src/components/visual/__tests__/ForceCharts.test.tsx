import { fireEvent, render, screen } from '@testing-library/react';
import {
  DimensionRelationPanel,
  FactorForceCard,
  PriceForceChart,
  PriceRelationDrawer,
} from '@/components/visual/ForceCharts';
import type { EightDimFactor, EightDimPriceContext } from '@/components/visual/types';

function forceFactor(overrides: Partial<EightDimFactor> = {}): EightDimFactor {
  return {
    factor_name: 'hashrate',
    feature_definition_id: 'fd-hashrate',
    anchor: { type: 'dynamic', id: 'ema20' },
    n: 30,
    status: 'available',
    series: [],
    latest: null,
    available_anchors: [],
    semantics: {
      display_name: '算力',
      force_axis: 'directional',
      direction_polarity: 'same_sign',
      level_polarity: 'none',
      extremum_reading: 'continuation',
      force_channel: 'network_activity',
      competition_group: 'miner_economics',
      leader_asset: 'BTC',
      direction_rule: '上升为多',
      level_direction_rule: '',
    },
    force: {
      available: true,
      reason: '',
      sensitivity: 0.31,
      competition: {
        group: 'miner_economics',
        key: 'BTC::miner_economics',
        leader_asset: 'BTC',
        weight: 0.6,
        equal_weight: 0.5,
        sensitivity: 0.31,
        applied: true,
        insufficient: false,
        excluded: [],
        stage: 'semantics_equal_weight',
        gate_passed: true,
        gate_reasons: [],
      },
      weighted_force: 0.306,
      series: [
        {
          t: 1700000000,
          direction: 1,
          strength: 0.51,
          percentile: 0.86,
          trajectory: 'confirm',
          trajectory_multiplier: 1,
          va_modifier: 0.06,
          force: 0.509,
        },
      ],
      latest: {
        t: 1700000000,
        direction: 1,
        strength: 0.51,
        percentile: 0.86,
        trajectory: 'confirm',
        trajectory_multiplier: 1,
        va_modifier: 0.06,
        force: 0.509,
      },
    },
    price_relation: {
      label: 'leading',
      lag_days: -8,
      corr: 0.31,
      stability: '2/3',
      sample_n: 240,
      as_of: 1700000000,
    },
    research: null,
    ...overrides,
  };
}

describe('ForceCharts（C3 力量视图）', () => {
  it('因子力量卡展示 d/s/w/c/force 与关系标签', () => {
    render(<FactorForceCard factor={forceFactor()} index={0} />);
    expect(screen.getByText(/▲ 多/)).toBeInTheDocument();
    expect(screen.getByText('0.509')).toBeInTheDocument();
    expect(screen.getByText('0.306')).toBeInTheDocument();
    expect(screen.getByText('领先')).toBeInTheDocument();
  });

  it('力量不可用时不画 0，显示原因', () => {
    render(
      <FactorForceCard
        factor={forceFactor({ force: null, price_relation: null })}
        index={0}
      />,
    );
    expect(screen.getByText(/力量不可用/)).toBeInTheDocument();
    expect(screen.getByText('无关系数据')).toBeInTheDocument();
  });

  it('C4 短历史概率大卡片展示当下真实概率，同时保留历史不可用原因', () => {
    render(
      <FactorForceCard
        factor={forceFactor({
          factor_name: 'fed_hold_prob',
          status: 'unavailable',
          unavailable_reason: 'insufficient_calendar_days',
          force: null,
          price_relation: null,
          current_assessment: {
            direction: 1,
            strength: 0.196,
            latest_value: 0.196,
            previous_value: null,
            value_change: null,
            direction_label: '持稳预期偏多',
            basis: 'current_policy_probability',
            calibrated: false,
            observation_ts: 1797206400,
          },
        })}
        index={0}
      />,
    );

    expect(screen.getByText('当下真实观测')).toBeInTheDocument();
    expect(screen.getByText('持稳预期偏多')).toBeInTheDocument();
    expect(screen.getByText('19.6%')).toBeInTheDocument();
    expect(screen.getByText('观测 2026-12-14')).toBeInTheDocument();
    expect(screen.getByText('力量不可用：insufficient_calendar_days')).toBeInTheDocument();
    expect(screen.getByText(/历史力量与统计仍需 250d 样本/)).toBeInTheDocument();
  });

  it('C4 月度大卡片展示最新值、前值、变化和发布日期', () => {
    render(
      <FactorForceCard
        factor={forceFactor({
          factor_name: 'cpi_z_momentum',
          status: 'available',
          current_assessment: {
            direction: 1,
            strength: null,
            latest_value: 337.196,
            previous_value: 337.476,
            value_change: -0.28,
            direction_label: '降温偏多',
            basis: 'latest_observation_change',
            calibrated: false,
            observation_ts: 1793491200,
            release_ts: 1796860800,
            release_age_days: 4,
          },
        })}
        index={0}
      />,
    );

    expect(screen.getByText('当下真实观测')).toBeInTheDocument();
    expect(screen.getByText('337.196')).toBeInTheDocument();
    expect(screen.getByText('337.476')).toBeInTheDocument();
    expect(screen.getByText('-0.28')).toBeInTheDocument();
    expect(screen.getByText('发布 2026-12-10 · 4d 前')).toBeInTheDocument();
  });

  it('关系证据面板：live 默认折叠，展开后不显示未来收益', () => {
    render(<PriceRelationDrawer factors={[forceFactor()]} />);
    // 非研究模式默认折叠（设计稿：默认折叠，只在研究模式展开）
    expect(screen.queryByText('仅研究模式')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /展开/ }));
    expect(screen.getByText('仅研究模式')).toBeInTheDocument();
    expect(screen.getByText('-8')).toBeInTheDocument();
  });

  it('样本不足时展示积累中而不是空白', () => {
    render(
      <FactorForceCard
        factor={forceFactor({
          price_relation: {
            label: null,
            lag_days: -2,
            corr: 0.22,
            stability: null,
            sample_n: 34,
            as_of: 1700000000,
            note: 'insufficient_samples',
            required_samples: 120,
            lag_curve: [{ lag: -2, corr: 0.22 }],
          },
        })}
        index={0}
      />,
    );
    expect(screen.getByText('积累中 34/120')).toBeInTheDocument();
  });

  it('维度内关系 / 各维×价格 双子 tab 切换', () => {
    render(
      <DimensionRelationPanel
        dimension="C1"
        intra={[
          {
            a: 'open_interest',
            a_label: '未平仓合约',
            b: 'long_short_ratio',
            b_label: '多空账户比',
            label: null,
            lag_days: -2,
            corr: -0.44,
            sample_n: 25,
            required_samples: 120,
            note: 'insufficient_samples',
            insufficient: true,
            lag_curve: [{ lag: -2, corr: -0.44 }],
          },
        ]}
        all={{
          C1: {
            dimension: 'C1',
            n_factors: 7,
            n_directional: 1,
            strength_n: 30,
            label: null,
            lag_days: 0,
            corr: 0.2,
            stability: null,
            sample_n: 30,
            required_samples: 120,
            note: 'insufficient_samples',
            lag_curve: [{ lag: 0, corr: 0.2 }],
          },
        }}
      />,
    );
    expect(screen.getByText('未平仓合约')).toBeInTheDocument();
    expect(screen.getByText('积累中 25/120')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /各维 × 价格/ }));
    expect(screen.getByText('1/7')).toBeInTheDocument();
  });

  it('价格上下文缺失时降级且不阻塞', () => {
    render(<PriceForceChart priceContext={null} factors={[forceFactor()]} />);
    expect(screen.getByText(/价格上下文不可用/)).toBeInTheDocument();
  });

  it('有价格上下文时渲染价格锚定主图', () => {
    const ctx: EightDimPriceContext = {
      leader: 'BTC/USDT',
      as_of: 1700000000,
      has_ohlc: true,
      latest: {
        t: 1700000000,
        open: 100,
        high: 102,
        low: 99,
        close: 101,
        ma20: 100,
        ma60: 98,
        trend: 'up',
        ret_20d: 0.05,
        atr_pct: 0.02,
        ma_slope: 'up',
      },
      series: [
        { t: 1700000000, open: 100, high: 102, low: 99, close: 101, ma20: 100, ma60: 98 },
      ],
    };
    render(<PriceForceChart priceContext={ctx} factors={[forceFactor()]} />);
    expect(screen.getByText(/价格锚定/)).toBeInTheDocument();
  });
});
