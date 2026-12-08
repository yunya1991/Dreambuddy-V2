import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import CalendarEventsPage from '@/app/dashboard/calendar-events/page';
import FundamentalPage from '@/app/dashboard/fundamental/page';

// DESIGN-20261205：经济日历与预测市场独立为一级模块
let mockTab: string | null = null;
const mockReplace = jest.fn();

jest.mock('next/navigation', () => ({
  useRouter: () => ({ replace: mockReplace }),
  useSearchParams: () => new URLSearchParams(mockTab ? `tab=${mockTab}` : ''),
}));

jest.mock('@/components/features/calendar-events/CalendarPanel', () => ({
  CalendarPanel: () => <div data-testid="calendar-panel">日历面板</div>,
}));
jest.mock('@/components/features/calendar-events/PredictionMarketPanel', () => ({
  PredictionMarketPanel: () => <div data-testid="prediction-market-panel">预测市场面板</div>,
}));
jest.mock('@/components/features/calendar-events/EventReasoningPanel', () => ({
  EventReasoningPanel: () => <div data-testid="event-reasoning-panel">事件推演面板</div>,
}));
jest.mock('@/components/features/calendar-events/cycle/HistoricalCyclePanel', () => ({
  HistoricalCyclePanel: () => <div data-testid="historical-cycle-panel">历史周期面板</div>,
}));
jest.mock('@/components/features/calendar-events/ChallengerComparisonPanel', () => ({
  ChallengerComparisonPanel: () => <div data-testid="challenger-comparison-panel">挑战者对照面板</div>,
}));
jest.mock('@/components/features/fundamental/OverviewPanel', () => ({
  OverviewPanel: () => <div>总览面板</div>,
}));

function makeClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

function renderWith(node: React.ReactElement) {
  return render(<QueryClientProvider client={makeClient()}>{node}</QueryClientProvider>);
}

describe('经济日历与预测市场模块（DESIGN-20261205）', () => {
  beforeEach(() => {
    mockTab = null;
    mockReplace.mockReset();
  });

  it('默认渲染日历总览，并展示五个子 tab', () => {
    renderWith(<CalendarEventsPage />);
    expect(screen.getByTestId('calendar-panel')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '日历总览' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '预测市场' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '事件推演' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '历史周期推演' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '挑战者对照' })).toBeInTheDocument();
  });

  it('挑战者对照支持深链，并保留 reject 影子面板', () => {
    mockTab = 'challenger';
    const { unmount } = renderWith(<CalendarEventsPage />);
    expect(screen.getByTestId('challenger-comparison-panel')).toBeInTheDocument();
    unmount();

    mockTab = null;
    renderWith(<CalendarEventsPage />);
    fireEvent.click(screen.getByRole('button', { name: '挑战者对照' }));
    expect(mockReplace).toHaveBeenCalledWith(
      '/dashboard/calendar-events?tab=challenger',
      { scroll: false },
    );
  });

  it('深链 ?tab=markets 直达预测市场，?tab=reasoning 直达事件推演', () => {
    mockTab = 'markets';
    const { unmount } = renderWith(<CalendarEventsPage />);
    expect(screen.getByTestId('prediction-market-panel')).toBeInTheDocument();
    unmount();

    mockTab = 'reasoning';
    renderWith(<CalendarEventsPage />);
    expect(screen.getByTestId('event-reasoning-panel')).toBeInTheDocument();
  });

  it('切换子 tab 会更新 URL ?tab=', () => {
    renderWith(<CalendarEventsPage />);
    fireEvent.click(screen.getByRole('button', { name: '预测市场' }));
    expect(mockReplace).toHaveBeenCalledWith(
      '/dashboard/calendar-events?tab=markets',
      { scroll: false },
    );
  });

  it('历史周期推演支持深链，并通过 tab 更新 URL', () => {
    mockTab = 'cycle';
    const { unmount } = renderWith(<CalendarEventsPage />);
    expect(screen.getByTestId('historical-cycle-panel')).toBeInTheDocument();
    unmount();

    mockTab = null;
    renderWith(<CalendarEventsPage />);
    fireEvent.click(screen.getByRole('button', { name: '历史周期推演' }));
    expect(mockReplace).toHaveBeenCalledWith(
      '/dashboard/calendar-events?tab=cycle',
      { scroll: false },
    );
  });

  it('基本面页不再包含经济日历/预测市场/事件推理 tab', () => {
    renderWith(<FundamentalPage />);
    expect(screen.getByText('基本面分析')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '经济日历' })).toBeNull();
    expect(screen.queryByRole('button', { name: '预测市场' })).toBeNull();
    expect(screen.queryByRole('button', { name: '事件推理' })).toBeNull();
  });
});
