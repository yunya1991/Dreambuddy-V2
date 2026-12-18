import { NextResponse } from 'next/server';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

// P2：减半周期数据代理（唯一计算源 = 11-易经推理系统）
// 只读、聚合、透传；裁决口径见 62 theory_contract.cycles.halving（parent_cycle=kitchin）
// 红线：不返回 price_hist / 不生成价格目标 / 不改写 level 量纲

const BASE = process.env.YIJING_DATA_SERVER_URL || 'http://127.0.0.1:8765';
const TIMEOUT_MS = 5000;
const SOURCE = '11-易经推理系统/api/morph/cycle';

async function fetchJson(path: string): Promise<unknown> {
  const res = await fetch(`${BASE}${path}`, {
    cache: 'no-store',
    signal: AbortSignal.timeout(TIMEOUT_MS),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

function asRecord(v: unknown): Record<string, unknown> {
  return v && typeof v === 'object' ? (v as Record<string, unknown>) : {};
}

function asArray(v: unknown): unknown[] {
  return Array.isArray(v) ? v : [];
}

export async function GET() {
  const fetchedAt = new Date().toISOString();
  try {
    const [cycleRes, metricsRes] = await Promise.allSettled([
      fetchJson('/api/morph/cycle?symbol=BTCUSDT&hist=60&forecast=20'),
      fetchJson('/api/morph/metrics?symbol=BTCUSDT&lookback=30'),
    ]);

    if (cycleRes.status !== 'fulfilled') {
      throw new Error(cycleRes.reason instanceof Error ? cycleRes.reason.message : 'morph cycle unreachable');
    }
    const raw = asRecord(cycleRes.value);
    if (raw.ok !== true) {
      throw new Error(typeof raw.error === 'string' ? raw.error : 'morph cycle not ok');
    }

    const series = asRecord(raw.series);
    const params = asRecord(raw.params);
    const cycle4y = params.cycle_4y ? asRecord(params.cycle_4y) : null;
    const correction = asRecord(raw.correction);
    const metricsRaw = metricsRes.status === 'fulfilled' ? asRecord(metricsRes.value) : null;

    return NextResponse.json({
      success: true,
      degraded: false,
      source: SOURCE,
      fetched_at: fetchedAt,
      data: {
        symbol: typeof raw.symbol === 'string' ? raw.symbol : 'BTCUSDT',
        dates: asArray(raw.dates),
        classic_cycle: asArray(series.classic_cycle),
        current_stage: asArray(series.current_stage),
        forecast: asArray(series.forecast),
        forecast_points: asArray(raw.forecast_points),
        correction_applied: Boolean(correction.applied),
        cycle4y,
        metrics: metricsRaw && metricsRaw.ok === true ? (metricsRaw.metrics ?? null) : null,
      },
    });
  } catch (error) {
    return NextResponse.json({
      success: false,
      degraded: true,
      source: SOURCE,
      fetched_at: fetchedAt,
      reason: error instanceof Error ? error.message : String(error),
      hint: '11 data_server 需运行且加载 /api/morph/cycle；当前 8765 若为旧进程会返回 not_found，需重启到当前代码',
    });
  }
}
