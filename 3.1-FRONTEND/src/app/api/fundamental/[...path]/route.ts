import { NextRequest, NextResponse } from 'next/server';
import { execFile } from 'child_process';
import { promisify } from 'util';
import path from 'path';
import { queryEventCycle, type EventCycleOperation } from '@/lib/event-cycle';
import { handleValuationRequest } from '@/lib/valuation/dashboard-server';
import {
  predictionMarketError,
  predictionMarketHttpStatus,
  queryPredictionMarket,
  type PredictionMarketOperation,
} from '@/lib/prediction-market';

const execFileAsync = promisify(execFile);

export const runtime = 'nodejs';
export const revalidate = 60; // 60秒缓存

// 所有 /api/fundamental/** 子路径统一走本地 aggregator (替代原 9094 反代)
async function runAggregator(only?: string): Promise<any> {
  const scriptPath = path.join(process.cwd(), 'scripts', 'fundamental_snapshot.py');
  // 云端全量聚合冷启动实测 26s+（10 次 DAL fetch + 13 模块 timeseries）。
  // 单模块端点通过 --only 裁剪，只构建自身；超时仍保留 60s 兜底。
  const args = only ? [scriptPath, '--only', only] : [scriptPath];
  const { stdout } = await execFileAsync('python3', args, {
    maxBuffer: 10 * 1024 * 1024,
    timeout: 60000,
    killSignal: 'SIGKILL',
  });
  return JSON.parse(stdout.trim());
}

const NEWS_PARAMS = [
  'window', 'limit', 'offset', 'topic', 'q', 'min_importance', 'sentiment',
  'asset_class', 'event_class', 'symbol', 'region', 'lang',
] as const;

function parseLastJson(stdout: string): unknown {
  const text = stdout.trim();
  try {
    return JSON.parse(text);
  } catch {
    for (let i = text.lastIndexOf('{'); i >= 0; i = text.lastIndexOf('{', i - 1)) {
      try {
        return JSON.parse(text.slice(i));
      } catch {
        // 忽略 Python 警告行，继续寻找最后的 JSON 对象
      }
    }
  }
  return null;
}

async function runNewsItems(search: URLSearchParams): Promise<Record<string, unknown>> {
  const scriptPath = path.join(process.cwd(), 'scripts', 'news_items.py');
  const args = [scriptPath];
  for (const key of NEWS_PARAMS) {
    const value = search.get(key)?.trim();
    if (!value) continue;
    args.push('--' + key.replace(/_/g, '-'), value.slice(0, key === 'q' ? 120 : 80));
  }
  if (search.get('enrich29') !== '0') args.push('--enrich-29');
  const { stdout } = await execFileAsync('python3', args, {
    maxBuffer: 20 * 1024 * 1024,
    timeout: 35000,
    killSignal: 'SIGKILL',
  });
  const payload = parseLastJson(stdout);
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) throw new Error('E_NEWS_ITEMS_SCHEMA');
  return payload as Record<string, unknown>;
}

// 进程内缓存 + 并发去重（同 key 冷启动只 spawn 一次 python）。
// 云端聚合成本高且数据为日级更新，TTL 从 60s 放宽到 5min，避免多实例反复冷启动。
const AGG_CACHE_TTL_MS = 300_000;
// 29 事件推理看板需要跟随 VetoState（gate 每 60s 更新），30s 轮询时缓存不得超过 15s
const EVENT_REASONING_TTL_MS = 15_000;
type AggCacheEntry = { at: number; data?: any; promise?: Promise<any> };
const aggCache = new Map<string, AggCacheEntry>();

async function runAggregatorCached(only?: string, ttlMs: number = AGG_CACHE_TTL_MS): Promise<any> {
  const key = only || '__all__';
  const hit = aggCache.get(key);
  if (hit?.promise) return hit.promise; // 并发去重：共享同一次冷启动
  if (hit?.data && Date.now() - hit.at < ttlMs) return hit.data;

  const promise = runAggregator(only)
    .then((data) => {
      if (!data?.degraded) aggCache.set(key, { at: Date.now(), data });
      else aggCache.delete(key); // 失败结果不缓存，避免粘住故障
      return data;
    })
    .catch((err) => {
      aggCache.delete(key);
      throw err;
    });
  aggCache.set(key, { at: 0, promise });
  return promise;
}

function clampDays(raw: string | null): number {
  const n = Number(raw || 0);
  if (!Number.isFinite(n) || n <= 0) return 0;
  return Math.min(Math.max(Math.trunc(n), 1), 1825);
}

async function handleFundamental(
  segments: string[],
  daysParam?: string | null,
  searchParams: URLSearchParams = new URLSearchParams(),
): Promise<NextResponse> {
  const subPath = segments.join('/');

  if (segments[0] === 'valuation') {
    return handleValuationRequest(segments, searchParams, 'GET');
  }

  if (
    segments.length === 2 &&
    segments[0] === 'prediction-market' &&
    ['hotlist', 'search', 'detail', 'history'].includes(segments[1])
  ) {
    let result;
    try {
      result = await queryPredictionMarket(segments[1] as PredictionMarketOperation, searchParams);
    } catch (error) {
      result = predictionMarketError(error);
    }
    return NextResponse.json(result, { status: predictionMarketHttpStatus(result) });
  }

  // News 历史明细：dashboard 只读通道；外部技能仍走 /api/news/items 的本地令牌门禁。
  if (segments.length === 2 && segments[0] === 'news' && segments[1] === 'items') {
    try {
      const payload = await runNewsItems(searchParams);
      return NextResponse.json(payload, {
        headers: { 'Cache-Control': 'private, max-age=15' },
      });
    } catch (err: unknown) {
      return NextResponse.json(
        { error: err instanceof Error ? err.message : 'E_NEWS_ITEMS', items: [], matched: 0 },
        { status: 503, headers: { 'Cache-Control': 'no-store' } },
      );
    }
  }

  // 29 历史周期推演：只读快照；空态/缺文件也返回 200 + availability=none。
  if (
    segments.length === 2 &&
    segments[0] === 'event-cycle' &&
    ['state', 'cases', 'forecast', 'calibration', 'baseline'].includes(segments[1])
  ) {
    const result = await queryEventCycle(segments[1] as EventCycleOperation, searchParams);
    return NextResponse.json(result, { status: 200, headers: { 'Cache-Control': 'no-store' } });
  }

  // 29 域事件驱动推理链路看板：最新 VetoState + 最近审计历史（含 chain_trace）
  if (subPath === 'event-reasoning') {
    try {
      const force = searchParams.get('force') === '1';
      const data = force
        ? await runAggregator('event-reasoning')
        : await runAggregatorCached('event-reasoning', EVENT_REASONING_TTL_MS);
      return NextResponse.json(
        data?.modules?.['event-reasoning'] || {
          current: null,
          history: [],
          meta: { source: ['empty'], data_quality: 'empty' },
        },
        { headers: { 'Cache-Control': 'no-store' } },
      );
    } catch (err: any) {
      return NextResponse.json(
        {
          current: null,
          history: [],
          meta: { source: ['error'], data_quality: 'empty' },
          error: err?.message || String(err),
        },
        { status: 503, headers: { 'Cache-Control': 'no-store' } },
      );
    }
  }

  if (subPath === 'snapshot') {
    try {
      return NextResponse.json(await runAggregatorCached());
    } catch (err: any) {
      return NextResponse.json(
        {
          modules: {},
          timestamp: null,
          source: 'error',
          degraded: true,
          error: err?.message || String(err),
        },
        { status: 503 },
      );
    }
  }

  // <module>/snapshot：把聚合结果中单个模块适配为 ModuleDetail 需要的 ModuleSnapshot
  if (segments.length === 2 && segments[1] === 'snapshot') {
    const moduleKey = segments[0];
    try {
      const data = await runAggregatorCached(moduleKey);
      const mod = data?.modules?.[moduleKey];
      if (!mod) {
        return NextResponse.json(
          { error: `未知模块: ${moduleKey}`, available: Object.keys(data?.modules || {}) },
          { status: 404 },
        );
      }
      const quality = mod?.meta?.data_quality || 'unknown';
      // S1: 支持 ?days=30|90|365 窗口切片（序列已在快照中一次性取回，避免重复查库）
      const windowDays = clampDays(daysParam ?? null);
      const rawTimeseries: Array<{ ts?: number; value?: number; direction_score?: number }> =
        mod?.timeseries || [];
      const cutoff = windowDays ? Math.floor(Date.now() / 1000) - windowDays * 86400 : 0;
      const timeseries = cutoff
        ? rawTimeseries.filter((p) => (p.ts || 0) >= cutoff)
        : rawTimeseries;
      const baseMeta = mod?.timeseries_meta || null;
      const timeseries_meta = baseMeta
        ? {
            ...baseMeta,
            days: windowDays || baseMeta.days,
            sample_n: timeseries.length,
            quality:
              timeseries.length === 0
                ? 'empty'
                : timeseries.length < 30
                  ? 'partial'
                  : baseMeta.quality,
          }
        : null;
      return NextResponse.json({
        module: moduleKey,
        ts: mod?.meta?.last_update || data?.timestamp || null,
        resistance_3d: {
          direction: '',
          direction_score: 0,
          confidence: quality === 'good' ? 1 : quality === 'partial' ? 0.5 : 0,
          data_points: Object.keys(mod?.metrics?.core || {}).length,
          trend_summary: `指标快照 · 数据质量 ${quality}`,
        },
        signals: mod?.signals || [],
        metrics: {
          core: mod?.metrics?.core || {},
          breakdown: mod?.metrics?.breakdown || {},
        },
        // S1: 真实历史序列（54 指标字典 → L0 datacenter.series），不再硬编码 []
        timeseries,
        timeseries_meta,
      });
    } catch (err: any) {
      return NextResponse.json(
        { error: err?.message || String(err), resistance_3d: null },
        { status: 503 },
      );
    }
  }

  return NextResponse.json(
    { error: `未实现的基本面子路径: ${subPath}`, available: ['snapshot', '<module>/snapshot'] },
    { status: 404 },
  );
}

export async function GET(
  request: NextRequest,
  { params }: { params: Promise<{ path: string[] }> },
) {
  const { path } = await params;
  return handleFundamental(path, request.nextUrl.searchParams.get('days'), request.nextUrl.searchParams);
}

export async function POST(
  request: NextRequest,
  { params }: { params: Promise<{ path: string[] }> },
) {
  const { path } = await params;
  if (path[0] === 'valuation') {
    return handleValuationRequest(path, request.nextUrl.searchParams, 'POST');
  }
  return handleFundamental(path, request.nextUrl.searchParams.get('days'), request.nextUrl.searchParams);
}
