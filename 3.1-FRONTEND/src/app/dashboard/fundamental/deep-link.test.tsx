import React from 'react';
import { render, screen } from '@testing-library/react';

const replace = jest.fn();

jest.mock('next/navigation', () => ({
  useRouter: () => ({ replace }),
}));
jest.mock('@/components/features/fundamental/ModuleDetail', () => ({ ModuleDetail: () => null }));
jest.mock('@/components/features/fundamental/FlowPanel', () => ({ FlowPanel: () => null }));
jest.mock('@/components/features/fundamental/OnchainPanel', () => ({ OnchainPanel: () => <div>旧链上面板</div> }));
jest.mock('@/components/features/fundamental/MacroPanel', () => ({ MacroPanel: () => null }));
jest.mock('@/components/features/fundamental/SentimentPanel', () => ({ SentimentPanel: () => null }));
jest.mock('@/components/features/fundamental/ValuationPanel', () => ({ ValuationPanel: () => null }));
jest.mock('@/components/features/fundamental/OverviewPanel', () => ({ OverviewPanel: () => <div>旧总览</div> }));
jest.mock('@/components/features/fundamental/IntermarketPanel', () => ({ IntermarketPanel: () => null }));
jest.mock('@/components/features/fundamental/BreadthPanel', () => ({ BreadthPanel: () => null }));
jest.mock('@/components/features/fundamental/Web3Panel', () => ({ Web3Panel: () => null }));

import FundamentalPage from './page';

describe('fundamental initial tab deep link', () => {
  beforeEach(() => {
    replace.mockReset();
    window.history.replaceState({}, '', '/dashboard/fundamental?tab=onchain');
  });

  it('opens a whitelisted tab on first mount', async () => {
    render(<FundamentalPage />);
    expect(await screen.findByText('旧链上面板')).toBeInTheDocument();
    expect(screen.queryByText('旧总览')).not.toBeInTheDocument();
  });

  it('ignores unknown tab and keeps overview', async () => {
    window.history.replaceState({}, '', '/dashboard/fundamental?tab=../../secret');
    render(<FundamentalPage />);
    expect(await screen.findByText('旧总览')).toBeInTheDocument();
    expect(screen.queryByText('旧链上面板')).not.toBeInTheDocument();
  });
});
