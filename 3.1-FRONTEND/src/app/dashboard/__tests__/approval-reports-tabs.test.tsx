import React from 'react';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import GatesPage from '@/app/dashboard/gates/page';
import ApprovalGatePage from '@/app/dashboard/board/approval/page';
import ReportsPage from '@/app/dashboard/reports/page';
import { NAV_ITEMS } from '@/lib/navigation';
import { listPendingGateTasks } from '@/lib/task-board/server-store';
import { boardApi } from '@/lib/v3/api';

jest.mock('next/link', () => ({
  __esModule: true,
  default: ({ href, children, ...props }: React.AnchorHTMLAttributes<HTMLAnchorElement> & { href: string }) => (
    <a href={href} {...props}>{children}</a>
  ),
}));

jest.mock('@/lib/task-board/server-store', () => ({
  listPendingGateTasks: jest.fn(),
}));

jest.mock('@/lib/task-board/gate-policy', () => ({
  GATE_RISK: {},
  getGateMode: () => 'manual',
}));

jest.mock('@/components/features/reports/ReportsScreen', () => ({
  ReportsScreen: () => <div>报告内容</div>,
}));

jest.mock('@/lib/v3/api', () => ({
  boardApi: {
    getPendingApprovals: jest.fn(),
  },
}));

const mockedListPendingGateTasks = listPendingGateTasks as jest.Mock;
const mockedGetPendingApprovals = boardApi.getPendingApprovals as jest.Mock;

const TABS = [
  { label: '门禁待办', href: '/dashboard/gates' },
  { label: '人工审批', href: '/dashboard/board/approval' },
  { label: '报告', href: '/dashboard/reports' },
] as const;

function expectTabs(activeLabel: string) {
  expect(screen.getByRole('navigation', { name: '审批与报告' })).toBeInTheDocument();
  for (const tab of TABS) {
    const link = screen.getByRole('link', { name: tab.label });
    expect(link).toHaveAttribute('href', tab.href);
    if (tab.label === activeLabel) {
      expect(link).toHaveAttribute('aria-current', 'page');
    } else {
      expect(link).not.toHaveAttribute('aria-current');
    }
  }
}

function renderApprovalPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } },
  });
  return render(
    <QueryClientProvider client={client}>
      <ApprovalGatePage />
    </QueryClientProvider>,
  );
}

describe('审批与报告合并导航', () => {
  beforeEach(() => {
    mockedListPendingGateTasks.mockReset().mockResolvedValue([]);
    mockedGetPendingApprovals.mockReset().mockResolvedValue([]);
  });

  it('一级导航只保留审批与报告总 tab，默认门禁待办并继承审批角标', () => {
    const item = NAV_ITEMS.find((nav) => nav.id === 'approval-reports');
    expect(item).toMatchObject({
      label: '审批与报告',
      href: '/dashboard/gates',
      badgeKey: 'approval_pending',
      matchPaths: ['/dashboard/board/approval', '/dashboard/reports'],
    });
    expect(NAV_ITEMS.some((nav) => ['gates', 'approval', 'reports'].includes(nav.id))).toBe(false);
  });

  it('门禁待办页展示三个子 tab，并标记当前页', async () => {
    render(await GatesPage());
    expectTabs('门禁待办');
  });

  it('人工审批页展示三个子 tab，并标记当前页', async () => {
    renderApprovalPage();
    expect(await screen.findByText('暂无待审批项')).toBeInTheDocument();
    expectTabs('人工审批');
  });

  it('报告页展示三个子 tab，并标记当前页', () => {
    render(<ReportsPage />);
    expectTabs('报告');
  });
});
