import { redirect } from 'next/navigation';

/**
 * 兼容路由：原「周期理论」页已并入单入口 /dashboard/cycle
 * 保留 302 跳转，避免旧链接/书签失效
 */
export default function CycleTheoryPage() {
  redirect('/dashboard/cycle?tab=evidence');
}
