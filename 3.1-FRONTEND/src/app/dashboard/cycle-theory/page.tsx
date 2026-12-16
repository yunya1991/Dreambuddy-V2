import { TheoryContractPanel } from '@/components/features/cycle-theory/TheoryContractPanel';

/**
 * 周期理论页（62-周期理论研究 契约只读展示）
 *
 * 红线约束（SPEC-62 §二）：
 * - 只展示口径与证据，不产方向票、不下单
 * - 与「周期研究」（40 系统研究建议）分离，不共用产物
 */
export default function CycleTheoryPage() {
  return (
    <div className="space-y-4 p-6">
      <header>
        <h1 className="text-lg font-semibold text-slate-100">周期理论</h1>
        <p className="mt-1 text-xs text-slate-500">
          62-周期理论研究 · 理论契约只读投影（四周期 / 康波相位 / 资产映射 / 冲突与缺口），仅展示口径，不产方向判断
        </p>
      </header>
      <TheoryContractPanel />
    </div>
  );
}
