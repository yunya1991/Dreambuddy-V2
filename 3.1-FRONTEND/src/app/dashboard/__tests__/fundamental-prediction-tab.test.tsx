import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import FundamentalPage from '../fundamental/page';

jest.mock('@/components/features/fundamental/OverviewPanel', () => ({ OverviewPanel: () => <div>总览面板</div> }));
jest.mock('@/components/features/fundamental/PredictionMarketPanel', () => ({
  PredictionMarketPanel: () => <div data-testid="prediction-market-panel">预测市场面板</div>,
}));

describe('基本面预测市场 Tab', () => {
  it('switches to the independent prediction market panel', () => {
    render(<FundamentalPage />);
    fireEvent.click(screen.getByRole('button', { name: '预测市场' }));
    expect(screen.getByTestId('prediction-market-panel')).toBeInTheDocument();
    expect(screen.queryByText('总览面板')).not.toBeInTheDocument();
  });
});
