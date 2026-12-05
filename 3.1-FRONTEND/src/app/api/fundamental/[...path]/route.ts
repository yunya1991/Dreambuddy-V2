import { NextRequest, NextResponse } from 'next/server';
import { execFile } from 'child_process';
import { promisify } from 'util';
import path from 'path';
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
async function runAggregator(): Promise<any> {
  const scriptPath = path.join(process.cwd(), 'scripts', 'fundamental_snapshot.py');
  // 云端冷启动聚合脚本实测约 15.7s，原 15s 超时会间歇性杀进程导致 503；
  // 放宽到 60s（结果有 60s 缓存，仅冷启动付此代价）
  const { stdout } = await execFileAsync('python3', [scriptPath], {
    maxBuffer: 10 * 1024 * 1024,
    timeout: 60000,
    killSignal: 'SIGKILL',
  });
  return JSON.parse(stdout.trim());
}

// S1: 进程内 60s 缓存（聚合脚本约 0.8s，命中后 <10ms），失败结果不缓存避免粘住故障
const AGG_CACHE_TTL_MS = 60_000;
let aggCache: { at: number; data: any } | null = null;

async function runAggregatorCached(): Promise<any> {
  if (aggCache && Date.now() - aggCache.at < AGG_CACHE_TTL_MS) return aggCache.data;
  const data = await runAggregator();
  if (!data?.degraded) aggCache = { at: Date.now(), data };
  return data;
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

  // 29 域事件驱动推理链路看板：最新 VetoState + 最近审计历史（含 chain_trace）
  if (subPath === 'event-reasoning') {
    try {
      const data = await runAggregatorCached();
      return NextResponse.json(
        data?.modules?.['event-reasoning'] || {
          current: null,
          history: [],
          meta: { source: ['empty'], data_quality: 'empty' },
        },
      );
    } catch (err: any) {
      return NextResponse.json(
        {
          current: null,
          history: [],
          meta: { source: ['error'], data_quality: 'empty' },
          error: err?.message || String(err),
        },
        { status: 503 },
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
      const data = await runAggregatorCached();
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
  return handleFundamental(path, request.nextUrl.searchParams.get('days'), request.nextUrl.searchParams);
}
