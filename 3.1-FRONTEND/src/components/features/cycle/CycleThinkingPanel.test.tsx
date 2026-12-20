import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { pickForecast, type ForecastApiBody } from '@/lib/cycle-forecast';

// 研究建议页 · 引擎入口卡
// 红线：只做状态与导航，不复刻 M1–M5；未就绪灰显不补造；配比与 P4 运行时建议不同源需明示

const mockForecast: { body: ForecastApiBody | undefined; loading: boolean } = {
  body: undefined,
  loading: false,
};

jest.mock('./useForecast', () => ({
  useForecast: () => ({ data: mockForecast.body, isLoading: mockForecast.loading, isError: false }),
}));

jest.mock('@tanstack/react-query', () => ({
  useQuery: () => ({
    data: {
      success: true,
      disclaimer: '研究建议，非交易信号',
      effective_confidence: 'medium',
      cycle_state: { real_cycle: { anchor: 'indpro_cpi', current_month: '2026-12', state: 'depression' } },
      strategy_mapping: { inputs: { quadrant: 'stagflation' }, strategy_suggestion: { stance: 'hold' } },
    },
    isLoading: false,
    isError: false,
  }),
}));

import { CycleThinkingPanel } from './CycleThinkingPanel';

function raw() {
  return {
    schema: 'cycle_forecast.v1',
    generated_at: '2026-12-20T16:27:30+00:00',
    as_of_quarter: '2026-Q4',
    as_of_month: '2026-12',
    status: 'ok',
    degraded: [],
    stale_inputs: [],
    stale_reasons: [],
    phases: [
      { cycle: 'kondratieff', phase: 'depression' },
      { cycle: 'kitchin', phase: 'active_restock' },
    ],
    windows: [
      {
        id: 'W-KITCHIN-DUR',
        kind: 'duration_window',
        cycle: 'kitchin',
        from: '2028-03',
        to: '2031-01',
        months_remaining: 49,
        status: 'scheduled',
      },
      { id: 'W-HALV-TOP', kind: 'historical_cluster', cycle: 'halving', from: null, to: null, offset_days: [369, 548] },
    ],
    allocation: { status: 'available', as_of_quarter: '2026-Q4' },
  };
}

function body(overrides: Record<string, unknown> = {}): ForecastApiBody {
  const view = pickForecast({ ...raw(), ...overrides })!;
  return {
    success: true,
    degraded: view.status !== 'ok',
    status: view.status,
    source: '40-周期神经网络系统/cycle_forecast.json',
    data: view,
  };
}

beforeEach(() => {
  mockForecast.body = body();
  mockForecast.loading = false;
});

describe('EngineEntryCard · 研究建议页', () => {
  it('展示状态、相位、窗口与配比状态，且不出现 M1–M5 表', () => {
    render(<CycleThinkingPanel />);
    const card = screen.getByTestId('engine-entry');
    expect(card.textContent).toContain('ok');
    expect(card.textContent).toContain('康波 萧条');
    expect(card.textContent).toContain('2028-03 → 2031-01');
    expect(card.textContent).toContain('未开始');
    expect(card.textContent).toContain('剩余 49 个月');
    expect(card.textContent).toContain('可用（工具口径 2026-Q4）');
    expect(card.textContent).toContain('与下方 P4 运行时建议不同源');
    expect(screen.queryByTestId('forecast-m2')).toBeNull();
  });

  it('点击入口按钮跳转引擎子页', () => {
    const onOpenEngine = jest.fn();
    render(<CycleThinkingPanel onOpenEngine={onOpenEngine} />);
    fireEvent.click(screen.getByText(/查看完整能力/));
    expect(onOpenEngine).toHaveBeenCalledTimes(1);
  });

  it('未传回调时给出位置提示，不渲染按钮', () => {
    render(<CycleThinkingPanel />);
    expect(screen.getByText(/完整内容见「四周期嵌套理论 → 引擎输出」/)).toBeTruthy();
    expect(screen.queryByText(/查看完整能力/)).toBeNull();
  });

  it('引擎未就绪 → 灰显原因，不补造相位/窗口', () => {
    mockForecast.body = {
      success: false,
      degraded: true,
      status: 'not_ready',
      source: '40-周期神经网络系统/cycle_forecast.json',
      reason: 'file not found',
      hint: '需先跑 cycle_forecast.py --write',
    };
    render(<CycleThinkingPanel />);
    const card = screen.getByTestId('engine-entry');
    expect(card.textContent).toContain('引擎未就绪：file not found');
    expect(card.textContent).not.toContain('当前相位');
  });

  it('stale → 显示原因码', () => {
    mockForecast.body = body({ status: 'stale', stale_reasons: ['allocation_hash_mismatch'] });
    render(<CycleThinkingPanel />);
    expect(screen.getByTestId('engine-entry').textContent).toContain('allocation_hash_mismatch');
  });

  it('无持续窗口 → 明确「不补造」', () => {
    mockForecast.body = body({ windows: [] });
    render(<CycleThinkingPanel />);
    expect(screen.getByTestId('engine-entry').textContent).toContain('无持续窗口（不补造）');
  });
});
