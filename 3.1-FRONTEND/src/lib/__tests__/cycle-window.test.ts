import fs from 'fs';
import path from 'path';
import {
  buildTendency,
  buildTimeline,
  buildWindowBullets,
  monthDiff,
  monthToYear,
  type KondratieffPhase,
  type LayerInput,
  type MatrixRow,
} from '@/lib/cycle-window';

// 窗口推演纯函数：只做裁剪 / 均长算术 / 查表 A 取极值
// 红线：不引入新数据、不插值、不产价格判断

const KD: KondratieffPhase[] = [
  { phase: 'depression', from: '2019', to: '2030' },
  { phase: 'recovery', from: '2030', to: '2035' },
];

function layer(overrides: Partial<LayerInput> = {}): LayerInput {
  return {
    key: 'juglar',
    phase: 'contraction',
    meanCycleYears: 8.6,
    window: ['2026-11', '2031-01'],
    phaseSince: '2024-03',
    ...overrides,
  };
}

describe('cycle-window · 月份工具', () => {
  it('monthToYear / monthDiff 正确换算，非法输入不抛错', () => {
    expect(monthToYear('2026-11')).toBeCloseTo(2026.8333, 3);
    expect(monthToYear('bad')).toBeNull();
    expect(monthToYear(null)).toBeNull();
    expect(monthDiff('2028-03', '2026-12')).toBe(15);
    expect(monthDiff('2026-11', '2026-12')).toBe(-1);
  });
});

describe('cycle-window · buildTimeline', () => {
  it('已进入转折窗的层只画紫带（不再有当前段）', () => {
    const lanes = buildTimeline([layer()], [], '2026-12', 10);
    const juglar = lanes.find((l) => l.key === 'juglar');
    expect(juglar?.segments).toHaveLength(1);
    expect(juglar?.segments[0].kind).toBe('win');
    expect(juglar?.segments[0].title).toContain('2026-11 ~ 2031-01');
  });

  it('转折窗在未来时先画当前段再画紫带', () => {
    const lanes = buildTimeline(
      [layer({ key: 'kitchin', phase: 'active_restock', window: ['2028-03', '2031-01'], meanCycleYears: 4 })],
      [],
      '2026-12',
      10,
    );
    const kitchin = lanes.find((l) => l.key === 'kitchin');
    expect(kitchin?.segments.map((s) => s.kind)).toEqual(['cur', 'win']);
    expect(kitchin?.segments[0].label).toContain('主动补库');
  });

  it('无投影窗 → 空段 + 明确 note，不补造', () => {
    const lanes = buildTimeline([layer({ window: null })], [], '2026-12', 10);
    expect(lanes.find((l) => l.key === 'juglar')?.segments).toHaveLength(0);
    expect(lanes.find((l) => l.key === 'juglar')?.note).toContain('无引擎窗口');
  });

  it('康波用契约分期：当前段标 cur，后续段标 now，末尾提示不补造', () => {
    const lanes = buildTimeline([], KD, '2026-12', 10);
    const kd = lanes.find((l) => l.key === 'kondratieff');
    expect(kd?.segments.map((s) => s.kind)).toEqual(['cur', 'now']);
    expect(kd?.segments[0].label).toBe('萧条（契约分期）');
    expect(kd?.note).toContain('止于 2035');
  });

  it('契约缺失 → 康波 lane 灰显 note，不猜相位', () => {
    const lanes = buildTimeline([], [], '2026-12', 10);
    const kd = lanes.find((l) => l.key === 'kondratieff');
    expect(kd?.segments).toHaveLength(0);
    expect(kd?.note).toContain('phase_table 不可用');
  });
});

describe('cycle-window · buildWindowBullets', () => {
  it('窗口外的转折窗不列；落入视野的列出实际区间与当前相位', () => {
    const layers = [
      layer({ key: 'kitchin', window: ['2027-06', '2027-12'], phase: 'active_destock', meanCycleYears: 4 }),
      layer({ key: 'juglar', window: ['2029-01', '2031-01'] }),
    ];
    const bullets = buildWindowBullets(12, layers, [], '2026-12');
    expect(bullets.map((b) => b.text)).toEqual([
      '基钦 2027-06 ~ 2027-12 转折窗（当前 主动去库）',
      '基钦 窗口内约 0.3 个完整段（按均长 4.00y 推算）',
    ]);
  });

  it('已开启且未结束的转折窗标「进行中」，不再漏报', () => {
    const bullets = buildWindowBullets(12, [layer({ window: ['2026-11', '2031-01'] })], [], '2026-12');
    expect(bullets[0].text).toBe('朱格拉 2026-11 起已入窗（窗止 2031-01，进行中 · 当前 收缩）');
  });

  it('约 N 个完整段按均长推算并显式标注（10 年窗口）', () => {
    const bullets = buildWindowBullets(120, [layer({ window: ['2027-01', '2031-01'] })], [], '2026-12');
    expect(bullets[1].text).toBe('朱格拉 窗口内约 1.2 个完整段（按均长 8.60y 推算）');
    expect(bullets[1].tone).toBe('phase');
  });

  it('康波转段只在视野内时提示，且不写方向', () => {
    const bullets = buildWindowBullets(120, [], KD, '2026-12');
    const kd = bullets.find((b) => b.tone === 'kd');
    expect(kd?.text).toBe('康波 2030 转段（契约分期：萧条 → 回升）');
    expect(bullets.find((b) => b.tone === 'kd')?.text).not.toMatch(/加|减|多|空/);
  });
});

const ROWS: MatrixRow[] = [
  {
    key: 'kondratieff.depression',
    group: 'kondratieff',
    phase: 'depression',
    name: '康波·萧条',
    counts_weight: false,
    delta: { COMM: 6, GOLD: 4, US_SEC: -3, CASH: 0 },
  },
  {
    key: 'kitchin.active_restock',
    group: 'kitchin',
    phase: 'active_restock',
    name: '基钦·主动补库',
    counts_weight: true,
    delta: { COMM: 4, EQ: 3, US_SEC: -3 },
  },
];

const CLASS_LABELS: Record<string, string> = { COMM: '商品', GOLD: '黄金', US_SEC: '美债', EQ: '股票' };

describe('cycle-window · buildTendency', () => {
  it('按主导层相位查表 A 取最大正/负，标注 λ 与不计权', () => {
    const t = buildTendency(
      'kondratieff',
      [{ cycle: 'kondratieff', phase: 'depression', lambda: 0, counts_weight: false, row_index: 0 }],
      ROWS,
      CLASS_LABELS,
    );
    expect(t?.action).toBe('加 商品 +6 · 减 美债 -3');
    expect(t?.meta).toBe('表 A · 康波·萧条 · λ=0.00（不计权）');
  });

  it('计权行不追加「不计权」，λ 保留两位', () => {
    const t = buildTendency(
      'kitchin',
      [{ cycle: 'kitchin', phase: 'active_restock', lambda: 0.29, counts_weight: true, row_index: 1 }],
      ROWS,
      CLASS_LABELS,
    );
    expect(t?.meta).toBe('表 A · 基钦·主动补库 · λ=0.29');
  });

  it('row_index 缺失时按 cycle+phase 回退匹配；主导层缺失返回 null', () => {
    const t = buildTendency(
      'kitchin',
      [{ cycle: 'kitchin', phase: 'active_restock', lambda: 0.29, counts_weight: true, row_index: null }],
      ROWS,
      CLASS_LABELS,
    );
    expect(t?.action).toBe('加 商品 +4 · 减 美债 -3');
    expect(buildTendency(null, [], ROWS, CLASS_LABELS)).toBeNull();
    expect(buildTendency('merrill', [], ROWS, CLASS_LABELS)).toBeNull();
  });

  it('主导层（库兹涅茨）无表 A 行 → 回退背景层并显式标注，不补造', () => {
    const t = buildTendency(
      'kuznets',
      [{ cycle: 'kondratieff', phase: 'depression', lambda: 0, counts_weight: false, row_index: 0 }],
      ROWS,
      CLASS_LABELS,
      'kondratieff',
    );
    expect(t?.background).toBe(true);
    expect(t?.action).toBe('加 商品 +6 · 减 美债 -3');
    expect(t?.meta).toContain('背景档位');
    expect(t?.meta).toContain('主导层无表 A 行，不补造');
  });
});

describe('cycle-window · 窗口 SOT（E2-T9）', () => {
  it('布局适配器不再从原始投影字段推导窗口', () => {
    const src = fs.readFileSync(path.join(process.cwd(), 'src/lib/cycle-window.ts'), 'utf-8');
    expect(src).not.toContain('projection');
    expect(src).not.toContain('.projection');
  });
});
