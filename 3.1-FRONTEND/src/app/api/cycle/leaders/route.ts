import { NextResponse } from 'next/server';
import { LEADER_ASSETS, pickLeaderRows } from '@/lib/cycle-leaders';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

// 验证区 V1：龙头资产统计（只读旁证）
// 数据源：Yahoo Finance chart v8（1y / 日线），与 /api/market/yahoo 同源同口径
// 红线：只读外部行情、零写盘、零产物、不计权、不产方向；单标的失败 → 该行 null + degraded

const YAHOO_BASE = 'https://query2.finance.yahoo.com';
const FETCH_TIMEOUT_MS = 8000;
const CACHE_TTL_MS = 5 * 60_000;

interface CachedPayload {
  at: number;
  body: Record<string, unknown>;
}

let cache: CachedPayload | null = null;
let inFlight: Promise<Record<string, unknown>> | null = null;

async function fetchChart(symbol: string): Promise<unknown> {
  const url = `${YAHOO_BASE}/v8/finance/chart/${encodeURIComponent(symbol)}?interval=1d&range=1y`;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    const res = await fetch(url, {
      headers: { 'User-Agent': 'Mozilla/5.0', Accept: 'application/json' },
      signal: controller.signal,
      cache: 'no-store',
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return await res.json();
  } finally {
    clearTimeout(timer);
  }
}

async function buildPayload(): Promise<Record<string, unknown>> {
  const raws = await Promise.all(
    LEADER_ASSETS.map(async (spec) => {
      try {
        return await fetchChart(spec.symbol);
      } catch (err) {
        const code = err instanceof Error ? err.message : 'fetch_failed';
        return { chart: { result: null, error: { code } } };
      }
    }),
  );
  const rows = pickLeaderRows(raws);
  return {
    success: true,
    degraded: rows.some((row) => row.degraded !== null),
    source: 'Yahoo Finance chart v8（1y / 1d）',
    generated_at: new Date().toISOString(),
    cache_ttl_s: Math.round(CACHE_TTL_MS / 1000),
    rows,
  };
}

export async function GET() {
  if (cache && Date.now() - cache.at < CACHE_TTL_MS) {
    return NextResponse.json({ ...cache.body, stale: false, cached: true });
  }

  if (!inFlight) {
    inFlight = buildPayload()
      .then((body) => {
        // 全量降级不写缓存，避免外部源抖动时把空读数钉住 5 分钟
        if (!body.degraded) cache = { at: Date.now(), body };
        return body;
      })
      .finally(() => {
        inFlight = null;
      });
  }

  try {
    return NextResponse.json(await inFlight);
  } catch (err) {
    // FAIL-OPEN：保留上一份成功读数（若有），不补造
    if (cache) {
      return NextResponse.json({ ...cache.body, stale: true, cached: true });
    }
    return NextResponse.json({
      success: false,
      degraded: true,
      source: 'Yahoo Finance chart v8（1y / 1d）',
      reason: err instanceof Error ? err.message : 'leaders_unavailable',
      rows: [],
    });
  }
}
