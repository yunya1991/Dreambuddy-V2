/**
 * Tab 切换纯逻辑（T6.1 / T6.2）
 *
 * 红线：切 Tab 必须保留 symbol / entry 等既有 query，否则一键入场链路断掉（P1-1）。
 */

import { TABS, buildTabSearch, resolveTab } from '../tabs';

describe('resolveTab', () => {
  it('Tab 数 = 2，默认 Tab1', () => {
    expect(TABS).toHaveLength(2);
    expect(TABS[0].key).toBe('today');
    expect(TABS[1].key).toBe('cycle-valuation');
  });

  it('未知值回落 Tab1', () => {
    expect(resolveTab(null)).toBe('today');
    expect(resolveTab('junk')).toBe('today');
    expect(resolveTab('cycle-valuation')).toBe('cycle-valuation');
  });
});

describe('buildTabSearch', () => {
  it('切到 Tab2 时保留 symbol / entry', () => {
    expect(buildTabSearch('symbol=BTC&entry=100', 'cycle-valuation')).toBe(
      'symbol=BTC&entry=100&tab=cycle-valuation',
    );
  });

  it('切回 Tab1 时删除 tab，其余参数仍在', () => {
    expect(buildTabSearch('symbol=BTC&entry=100&tab=cycle-valuation', 'today')).toBe(
      'symbol=BTC&entry=100',
    );
  });

  it('无既有参数时只产生 tab', () => {
    expect(buildTabSearch('', 'cycle-valuation')).toBe('tab=cycle-valuation');
    expect(buildTabSearch('', 'today')).toBe('');
  });

  it('重复切换幂等（不产生 tab=tab 叠加）', () => {
    const once = buildTabSearch('symbol=ETH', 'cycle-valuation');
    const twice = buildTabSearch(once, 'cycle-valuation');
    expect(twice).toBe(once);
  });
});
