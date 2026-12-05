import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { ImpliedProbabilityHint } from '@/components/features/calendar-events/ImpliedProbabilityHint';

describe('隐含概率注解', () => {
  it('悬停 ⓘ 后展示文字提示，移出后消失', () => {
    render(<ImpliedProbabilityHint />);
    const dot = screen.getByText('ⓘ');

    expect(screen.queryByRole('tooltip')).toBeNull();
    fireEvent.mouseEnter(dot);

    const tip = screen.getByRole('tooltip');
    expect(tip).toHaveTextContent('YES 合约的中间价');
    expect(tip).toHaveTextContent('不是系统预测');

    fireEvent.mouseLeave(dot);
    expect(screen.queryByRole('tooltip')).toBeNull();
  });
});
