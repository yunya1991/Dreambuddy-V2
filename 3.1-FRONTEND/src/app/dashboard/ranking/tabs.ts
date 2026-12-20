// ============================================
// ranking 页双 Tab 的纯逻辑（可单测，不依赖 React/Next）
// ============================================

export const TABS = [
  { key: 'today', label: '今日热门资产' },
  { key: 'cycle-valuation', label: '周期估值策略' },
] as const;

export type TabKey = (typeof TABS)[number]['key'];

/** 由 query 推导当前 Tab（非法值回落 Tab1，保证导航项不变） */
export function resolveTab(raw: string | null): TabKey {
  return raw === 'cycle-valuation' ? 'cycle-valuation' : 'today';
}

/**
 * 生成切换 Tab 后的 query string。
 * 必须保留 symbol / entry 等既有参数（一键入场链路依赖，P1-1）。
 */
export function buildTabSearch(current: string, next: TabKey): string {
  const params = new URLSearchParams(current);
  if (next === 'today') {
    params.delete('tab');
  } else {
    params.set('tab', next);
  }
  return params.toString();
}
