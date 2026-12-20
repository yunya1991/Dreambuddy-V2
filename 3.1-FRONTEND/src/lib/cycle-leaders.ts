// 验证区 V1 · 龙头资产统计（只读旁证 · 不计权 · 不写任何产物）
// 数据源：scripts/cycle_leader_stats.py（只读 19 数据访问层 mm_metrics，经 54/L1 龙头注册表统一取数）
//         与「数据研究 · 技术图表 › 核心资产走势」同源
// 红线：只做白名单裁剪与单位归一，不产方向、不给评分、不参与任何推荐；
//       单标的不在 payload 中 → degraded 且读数为 null（前端显示「—」，不补造）。

export type LeaderUnit = 'pct' | 'pp';

export interface LeaderAssetSpec {
  /** 54/L1 龙头注册表 symbol */
  symbol: string;
  /** 展示短名 */
  key: string;
  /** 中文名 */
  label: string;
  /** 对应层（设计稿 V1「对应层」列，静态对照，不参与计权） */
  layer: string;
  /** pct = 价格相对变化（%）；pp = 收益率点位变化（百分点） */
  unit: LeaderUnit;
}

/** 层 → 代表资产（设计稿 v0.5 V1 表；顺序即表格行序） */
export const LEADER_ASSETS: readonly LeaderAssetSpec[] = [
  { symbol: 'BTC', key: 'BTC', label: 'BTC', layer: '基钦 · 流动性', unit: 'pct' },
  { symbol: 'NVDA', key: 'NVDA', label: 'NVDA', layer: '康波 · 技术簇', unit: 'pct' },
  { symbol: 'XAU', key: 'XAU', label: '黄金', layer: '康波 · 萧条', unit: 'pct' },
  { symbol: 'XCU', key: 'XCU', label: '铜', layer: '朱格拉 · 设备', unit: 'pct' },
  { symbol: 'US10Y', key: 'US10Y', label: '10Y 美债', layer: '库兹涅茨 · 利率', unit: 'pp' },
] as const;

export interface LeaderRow {
  key: string;
  label: string;
  symbol: string;
  layer: string;
  unit: LeaderUnit;
  /** 近 1y：pct = %；pp = 百分点。缺失为 null */
  ret_1y: number | null;
  /** 距 52 周高：pct = %；pp = 百分点。缺失为 null */
  dist_52w: number | null;
  last: number | null;
  /** 数据截止日（YYYY-MM-DD） */
  as_of: string | null;
  /** 窗口首日（短历史标的用于披露实际跨度） */
  since: string | null;
  /** 首末实际跨度（天） */
  span_days: number | null;
  /** 实际跨度不足 1y（不补齐、不前向填充） */
  partial: boolean;
  /** 有效点数 */
  points: number;
  /** 失败原因（null = 正常） */
  degraded: string | null;
}

function asRecord(v: unknown): Record<string, unknown> {
  return typeof v === 'object' && v !== null ? (v as Record<string, unknown>) : {};
}

function strOrNull(v: unknown): string | null {
  return typeof v === 'string' && v.trim() ? v.trim() : null;
}

function numOrNull(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
}

function baseRow(spec: LeaderAssetSpec): LeaderRow {
  return {
    key: spec.key,
    label: spec.label,
    symbol: spec.symbol,
    layer: spec.layer,
    unit: spec.unit,
    ret_1y: null,
    dist_52w: null,
    last: null,
    as_of: null,
    since: null,
    span_days: null,
    partial: false,
    points: 0,
    degraded: null,
  };
}

/**
 * payload（cycle_leader_stats/v1）→ 行数组。
 * fail-open：payload 畸形、标的缺失均占位为 degraded 行，顺序恒定 = LEADER_ASSETS。
 */
export function pickLeaderRows(raw: unknown): LeaderRow[] {
  try {
    const payload = asRecord(raw);
    const rawRows = Array.isArray(payload.rows) ? payload.rows : [];
    const bySymbol = new Map<string, Record<string, unknown>>();
    for (const item of rawRows) {
      const row = asRecord(item);
      const symbol = strOrNull(row.symbol);
      if (symbol) bySymbol.set(symbol, row);
    }

    return LEADER_ASSETS.map((spec) => {
      const row = bySymbol.get(spec.symbol);
      if (!row) return { ...baseRow(spec), degraded: 'missing_row' };
      const unit: LeaderUnit = row.unit === 'pp' ? 'pp' : spec.unit;
      const degraded = strOrNull(row.degraded);
      return {
        ...baseRow(spec),
        unit,
        ret_1y: degraded ? null : numOrNull(row.ret_1y),
        dist_52w: degraded ? null : numOrNull(row.dist_52w),
        last: numOrNull(row.last),
        as_of: strOrNull(row.as_of),
        since: strOrNull(row.since),
        span_days: numOrNull(row.span_days),
        partial: row.partial === true,
        points: numOrNull(row.points) ?? 0,
        degraded,
      };
    });
  } catch {
    return LEADER_ASSETS.map((spec) => ({ ...baseRow(spec), degraded: 'malformed_payload' }));
  }
}

/** 口径列文案：不足 1y 标实际月数，否则标有效点数 */
export function leaderBasisLabel(row: LeaderRow): string {
  if (row.degraded) return '降级';
  if (row.partial && typeof row.span_days === 'number') return `${Math.max(1, Math.round(row.span_days / 30))}m`;
  return `${row.points}`;
}

/** 单位格式化：pct → +12.3% ；pp → +0.82pp */
export function formatLeaderValue(v: number | null, unit: LeaderUnit, digits = 1): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—';
  const sign = v > 0 ? '+' : '';
  return `${sign}${v.toFixed(digits)}${unit === 'pp' ? 'pp' : '%'}`;
}
