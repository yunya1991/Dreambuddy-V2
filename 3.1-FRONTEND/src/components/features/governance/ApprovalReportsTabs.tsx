import Link from 'next/link';

const TABS = [
  { id: 'gates', label: '门禁待办', href: '/dashboard/gates' },
  { id: 'approval', label: '人工审批', href: '/dashboard/board/approval' },
  { id: 'reports', label: '报告', href: '/dashboard/reports' },
] as const;

type TabId = (typeof TABS)[number]['id'];

export function ApprovalReportsTabs({ activeTab }: { activeTab: TabId }) {
  return (
    <nav aria-label="审批与报告" className="flex gap-1 overflow-x-auto border-b border-slate-800 pb-2">
      {TABS.map((tab) => {
        const active = tab.id === activeTab;
        return (
          <Link
            key={tab.id}
            href={tab.href}
            aria-current={active ? 'page' : undefined}
            className={`px-3 py-1.5 rounded-lg text-xs whitespace-nowrap transition-colors ${
              active
                ? 'bg-indigo-600/20 text-indigo-400'
                : 'text-slate-500 hover:bg-slate-800 hover:text-slate-300'
            }`}
          >
            {tab.label}
          </Link>
        );
      })}
    </nav>
  );
}
