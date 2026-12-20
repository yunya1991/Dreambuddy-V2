// 验证区 V1 · 龙头资产统计（只读旁证 · 不计权 · 不写任何产物）
// 数据源：Yahoo Finance chart v8（range=1y / interval=1d），与 /api/market/yahoo 同源同口径
// 红线：只做白名单裁剪与读数换算（近 1y 收益、距 52 周高），不产方向、不给评分、不参与任何推荐；
//       单标的失败 → 该行 degraded 且读数为 null（前端显示「—」，不补造）。

export interface LeaderAssetSpec {
  /** Yahoo symbol（白名单，禁止把 URL/参数透传出去） */
  symbol: string;
  /** 展示短名 */
  key: string;
  /** 中文名 */
  label: string;
  /** 对应层（设计稿 V1「对应层」列，静态对照，不参与计权） */
  layer: string;
}

/** 层 → 代表资产（设计稿 v0.5 V1 表；可替换，但须同步层标签） */
export const LEADER_ASSETS: readonly LeaderAssetSpec[] = [
  { symbol: 'BTC-USD', key: 'BTC', label: 'BTC', layer: '基钦 · 流动性' },
  { symbol: 'NVDA', key: 'NVDA', label: 'NVDA', layer: '康波 · 技术簇' },
  { symbol: 'GC=F', key: 'GOLD', label: '黄金', layer: '康波 · 萧条' },
  { symbol: 'HG=F', key: 'COPPER', label: '铜', layer: '朱格拉 · 设备' },
  { symbol: 'TLT', key: 'TLT', label: '长端美债', layer: '库兹涅茨 · 利率' },
] as const;

export interface LeaderRow {
  key: string;
  label: string;
  symbol: string;
  layer: string;
  /** 近 1y 收益（%，首尾收盘价比）；缺失为 null */
  ret_1y: number | null;
  /** 距 52 周最高价（%，收盘/区间最高 − 1）；缺失为 null */
  dist_52w: number | null;
  /** 最新收盘价 */
  last: number | null;
  /** 数据截止日（YYYY-MM-DD） */
  as_of: string | null;
  /** 有效收盘点数 */
  points: number;
  /** 口径标签（披露单位与来源） */
  basis: string;
  /** 失败原因（null = 正常） */
  degraded: string | null;
}

const MIN_POINTS = 20;

function asRecord(v: unknown): Record<string, unknown> {
  return typeof v === 'object' && v !== null ? (v as Record<string, unknown>) : {};
}

function numArray(v: unknown): number[] {
  if (!Array.isArray(v)) return [];
  return v.filter((x): x is number => typeof x === 'number' && Number.isFinite(x));
}

function round2(v: number): number {
  return Math.round(v * 100) / 100;
}

function isoDateFromSeconds(v: unknown): string | null {
  if (typeof v !== 'number' || !Number.isFinite(v) || v <= 0) return null;
  const d = new Date(v * 1000);
  return Number.isNaN(d.getTime()) ? null : d.toISOString().slice(0, 10);
}

/**
 * 单标的裁剪：Yahoo chart v8 payload → 一行读数。
 * fail-open：payload 畸形、无 result、点数不足均返回 null 读数并标注 degraded。
 */
export function pickLeaderRow(spec: LeaderAssetSpec, raw: unknown): LeaderRow {
  const base: LeaderRow = {
    key: spec.key,
    label: spec.label,
    symbol: spec.symbol,
    layer: spec.layer,
    ret_1y: null,
    dist_52w: null,
    last: null,
    as_of: null,
    points: 0,
    basis: 'Yahoo 日线 · 1y 区间',
    degraded: null,
  };

  try {
    const chart = asRecord(asRecord(raw).chart);
    const results = Array.isArray(chart.result) ? chart.result : [];
    const result = asRecord(results[0]);
    if (!Object.keys(result).length) {
      const err = asRecord(chart.error);
      const code = typeof err.code === 'string' && err.code ? err.code : 'no_result';
      return { ...base, degraded: code };
    }

    const indicators = asRecord(result.indicators);
    const quotes = Array.isArray(indicators.quote) ? indicators.quote : [];
    const quote = asRecord(quotes[0]);
    const closes = numArray(quote.close);
    const highs = numArray(quote.high);
    const meta = asRecord(result.meta);
    const ts = numArray(result.timestamp);
    const asOf =
      isoDateFromSeconds(meta.regularMarketTime) ??
      isoDateFromSeconds(ts.length ? ts[ts.length - 1] : null);

    if (closes.length < MIN_POINTS) {
      return { ...base, as_of: asOf, points: closes.length, degraded: 'insufficient_points' };
    }

    const last = closes[closes.length - 1];
    const first = closes[0];
    const maxHigh = highs.reduce((acc, v) => (v > acc ? v : acc), -Infinity);

    const ret = first > 0 ? round2((last / first - 1) * 100) : null;
    const dist = Number.isFinite(maxHigh) && maxHigh > 0 ? round2((last / maxHigh - 1) * 100) : null;

    return {
      ...base,
      ret_1y: ret,
      dist_52w: dist,
      last: round2(last),
      as_of: asOf,
      points: closes.length,
      basis: `Yahoo 日线 · 1y/${closes.length} 点`,
      degraded: null,
    };
  } catch {
    return { ...base, degraded: 'malformed_payload' };
  }
}

/** 批量裁剪（顺序稳定，缺失标的也占位为 degraded 行，不静默丢弃） */
export function pickLeaderRows(raws: unknown[]): LeaderRow[] {
  return LEADER_ASSETS.map((spec, i) => pickLeaderRow(spec, raws[i]));
}
