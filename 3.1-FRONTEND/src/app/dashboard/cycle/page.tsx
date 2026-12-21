import { CycleWorkspace, type CycleTab } from '@/components/features/cycle/CycleWorkspace';

// 「资产配额」Tab 已下线（信息被总览 + 引擎输出覆盖）；旧深链 ?tab=allocation 回退到总览
const RETIRED_TABS: Record<string, CycleTab> = { allocation: 'overview' };

const VALID_TABS: CycleTab[] = ['overview', 'curves', 'analog', 'solar', 'evidence', 'research'];

/**
 * 周期（单入口）
 *
 * 合并原「周期研究（40）」与「周期理论（62）」两页：
 * - 总览 / 曲线：62 契约 + 40 运行时只读
 * - 证据：62 契约原文（四周期 / 康波相位 / 资产映射 / 冲突与缺口）
 * - 研究建议：40 周期思考卡片
 *
 * 红线约束：
 * - 只读消费 /api/cycle 与 /api/theory/contract，不触发任何下单动作
 * - 前端零推断、零重算；缺数据灰显「未接入」，不补造
 */
export default async function CyclePage({ searchParams }: { searchParams: Promise<{ tab?: string }> }) {
  const sp = await searchParams;
  const requested = sp.tab ?? '';
  const initialTab: CycleTab = VALID_TABS.includes(requested as CycleTab)
    ? (requested as CycleTab)
    : (RETIRED_TABS[requested] ?? 'overview');

  return (
    <div className="space-y-4 p-6">
      <header>
        <div className="flex flex-wrap items-baseline gap-2">
          <h1 className="text-lg font-semibold text-slate-100">周期</h1>
          <span className="rounded border border-amber-600/35 bg-amber-500/10 px-1.5 py-0.5 text-[10px] text-amber-300">
            研究视图 · 不产方向票
          </span>
        </div>
        <p className="mt-1 text-xs text-slate-500">
          62-周期理论口径 × 40-周期神经网络系统运行时 · 康波/库兹涅茨/朱格拉/基钦/BTC 减半 · 只读、零推断
        </p>
      </header>
      <CycleWorkspace initialTab={initialTab} currentYear={new Date().getFullYear()} />
    </div>
  );
}
