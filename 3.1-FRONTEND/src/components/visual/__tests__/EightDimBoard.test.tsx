import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { DimensionChart } from '@/components/visual/EightDimBoard';
import type { EightDimDimension, EightDimFactor } from '@/components/visual/types';

function factor(
  name: string,
  status: 'available' | 'unavailable',
  n = 3,
): EightDimFactor {
  const series =
    status === 'available'
      ? Array.from({ length: n }, (_, i) => ({
          t: 1700000000 + i * 86400,
          raw: 1 + i * 0.1,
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
});
