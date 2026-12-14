import { NAV_ITEMS } from './navigation';

describe('asset valuation navigation', () => {
  it('adds a first-level platform item between fundamental and calendar', () => {
    const ids = NAV_ITEMS.map((item) => item.id);
    const valuation = NAV_ITEMS.find((item) => item.id === 'valuation');
    expect(valuation).toMatchObject({
      label: '资产估值',
      href: '/dashboard/valuation',
      section: 'platform',
    });
    expect(ids.indexOf('valuation')).toBe(ids.indexOf('fundamental') + 1);
    expect(ids.indexOf('valuation')).toBeLessThan(ids.indexOf('calendar-events'));
  });
});
