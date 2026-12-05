import { render, screen } from '@testing-library/react';
import { TechnicalChartBoard } from '../TechnicalChartBoard';

jest.mock('@/lib/visual/research', () => ({
  fetchResearch: jest.fn().mockResolvedValue({ ok: false }),
}));

jest.mock('@/components', () => ({
  V3Badge: ({ children }: { children: React.ReactNode }) => <span>{children}</span>,
  V3Empty: ({ title, description }: { title: string; description: string }) => (
    <div>
      <h2>{title}</h2>
      <p>{description}</p>
    </div>
  ),
}));

jest.mock('../LightsTimeline', () => ({ LightsTimeline: () => null }));
jest.mock('../LightsView', () => ({ LightsView: () => null }));
jest.mock('../OverlayChart', () => ({ OverlayChart: () => null }));
jest.mock('../SignalFeedback', () => ({
  SignalFeedback: () => null,
  SignalFeedbackBuckets: () => null,
}));
jest.mock('../SignalMatrix', () => ({ SignalMatrix: () => null }));
jest.mock('../VisualRenderer', () => ({ VisualRenderer: () => null }));

describe('TechnicalChartBoard 错误处理', () => {
  const originalFetch = global.fetch;

  afterEach(() => {
    global.fetch = originalFetch;
  });

  it('HTTP 503 时显示后端错误，不把错误载荷当成空图数据', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: false,
      status: 503,
      json: async () => ({ ok: false, error: 'visual_overview_timeout' }),
    }) as unknown as typeof fetch;

    render(<TechnicalChartBoard />);

    expect(await screen.findByText('图表服务暂不可用')).toBeInTheDocument();
    expect(screen.getByText(/503/)).toBeInTheDocument();
    expect(screen.getByText(/visual_overview_timeout/)).toBeInTheDocument();
  });
});
