// 导航单一事实源（SPEC-20261111-A §3.1 / SPEC-52 F1）
// 所有一级导航入口必须留在 dashboard 壳内；新增入口只改这里，不在 layout 内联。
// SPEC-52：三层结构 = 平台（工作台/通用能力）｜产品（AI 交易）｜运营（概览/监控/治理）。

/** 一级导航模块（按侧栏展示顺序排列） */
export type NavSection = 'platform' | 'product' | 'operations' | 'settings';

export interface NavItem {
  id: string;
  label: string;
  href: string;
  icon: string;
  section: NavSection;
  badgeKey?: 'approval_pending';
  /** 额外视为激活的路径前缀（用于同一入口下的深链页面） */
  matchPaths?: string[];
  /** true 时仅隐藏前端入口，页面路由与代码保留；恢复时改回 false 即可 */
  hidden?: boolean;
}

/** 多条目模块的分组标题；单条目模块（通用设置）不显示标题 */
export const SECTION_LABELS: Partial<Record<NavSection, string>> = {
  platform: '平台',
  product: '产品',
  operations: '运营',
};

// 模块顺序：平台（工作台置顶）→ 产品（AI 交易）→ 运营 → 通用设置（单独置底）
const ALL_NAV_ITEMS: NavItem[] = [
  { id: 'agent', label: 'Agent 工作台', href: '/dashboard/agent', icon: '🤖', section: 'platform' },
  // 2026-11-18：任务看板已内嵌到 Agent 工作台主区，不再单独占一级导航；路由保留作为深链
  { id: 'task-board', label: '任务看板', href: '/dashboard/task', icon: '🗂', section: 'platform', matchPaths: ['/dashboard/task'], hidden: true },
  { id: 'fundamental', label: '基本面', href: '/dashboard/fundamental', icon: '📈', section: 'platform' },
  { id: 'valuation', label: '资产估值', href: '/dashboard/valuation', icon: '⚖️', section: 'platform' },
  { id: 'news', label: '新闻', href: '/dashboard/news', icon: '📰', section: 'platform' },
  // DESIGN-20261205：经济日历/预测市场/事件推演从基本面拆出为一级入口
  { id: 'calendar-events', label: '经济日历与预测市场', href: '/dashboard/calendar-events', icon: '📅', section: 'platform' },
  // 2026-11-17：卡片已迁入「数据研究 · 技术图表」，前端隐藏入口；路由/组件保留，恢复时把 hidden 改为 false
  { id: 'visual', label: '数据与图表', href: '/dashboard/visual', icon: '📉', section: 'platform', hidden: true },
  // SPEC-20261116 §11：数据研究 / 技术图表 合并为一个入口（主 Tab 切换），与「基本面」同级
  {
    id: 'research',
    label: '数据研究 · 技术图表',
    href: '/dashboard/visual/research',
    icon: '🔬',
    section: 'platform',
    matchPaths: ['/dashboard/visual/technical'],
  },
  // 62 理论口径 × 40 运行时：单入口「周期」（总览/曲线/证据/研究建议），不产方向票
  { id: 'cycle', label: '周期', href: '/dashboard/cycle', icon: '🌀', section: 'platform', matchPaths: ['/dashboard/cycle-theory'] },
  { id: 'ranking', label: '今日热门资产', href: '/dashboard/ranking', icon: '🔥', section: 'platform' },
  // 三屏系统：2026-11-15 暂不在前端展示（代码/路由保留），恢复时把 hidden 改为 false
  { id: 'three-screens', label: '三屏系统', href: '/dashboard/three-screens', icon: '🖥', section: 'platform', hidden: true },
  { id: 'plugins', label: '插件', href: '/dashboard/plugins', icon: '🧩', section: 'platform' },

  { id: 'trade', label: 'AI 交易', href: '/dashboard/trade', icon: '⚡', section: 'product' },
  { id: 'classic', label: '策略构建', href: '/dashboard/classic', icon: '📊', section: 'product' },
  { id: 'governance', label: '策略管理', href: '/dashboard/governance', icon: '🏛', section: 'product' },

  { id: 'overview', label: '概览', href: '/dashboard', icon: '◉', section: 'operations' },
  { id: 'monitor', label: 'Agent工作监控', href: '/dashboard/monitor', icon: '🔍', section: 'operations' },
  // 门禁待办 / 人工审批 / 报告合并为一个一级入口，页面内通过子 tab 切换。
  {
    id: 'approval-reports',
    label: '审批与报告',
    href: '/dashboard/gates',
    icon: '🛡️',
    section: 'operations',
    badgeKey: 'approval_pending',
    matchPaths: ['/dashboard/board/approval', '/dashboard/reports'],
  },
  { id: 'memory', label: '记忆管理', href: '/dashboard/memory', icon: '🧠', section: 'operations' },
  { id: 'usage', label: '用量与审计', href: '/dashboard/usage', icon: '🧾', section: 'operations' },

  { id: 'settings', label: '通用设置', href: '/dashboard/settings', icon: '⚙', section: 'settings' },
];

/** 前端实际展示的导航条目（过滤 hidden） */
export const NAV_ITEMS: NavItem[] = ALL_NAV_ITEMS.filter((item) => !item.hidden);
