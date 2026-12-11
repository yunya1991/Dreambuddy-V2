import { NextRequest, NextResponse } from 'next/server';
import { execFile } from 'child_process';
import { promisify } from 'util';
import path from 'path';

const execFileAsync = promisify(execFile);

export const runtime = 'nodejs';
export const revalidate = 60;

// 健康端点是可观测旁路：只物化 35 因子元数据，不触发 build_eight_dim_payload 全量投影。
// 本地冷启动实测 ~1.5s（含 python 启动+import），磁盘缓存命中 <0.1s。
async function runHealth(asOf: number | null): Promise<any> {
  const scriptPath = path.join(process.cwd(), 'scripts', 'visual_eight_dim_health.py');
  const args = [scriptPath];
  if (asOf !== null) args.push('--as-of', String(asOf));
  const pythonBin = process.env.COGNITIVE_PYTHON || process.env.PYTHON || 'python3';
  const { stdout } = await execFileAsync(pythonBin, args, {
    maxBuffer: 20 * 1024 * 1024,
    // 健康端点应快；留足冷启动余量，超时即 FAIL-OPEN 不阻塞前端。
    timeout: 20000,
  });
  const lines = stdout.trim().split('\n').filter((l: string) => l.trim().startsWith('{'));
  return JSON.parse(lines[lines.length - 1] || '{}');
}

function intParam(raw: string | null): number | null {
  if (raw === null || raw.trim() === '') return null;
  const n = Number(raw);
  return Number.isFinite(n) && Number.isInteger(n) ? n : null;
}

// 进程内 60s 缓存（按 as_of 分键）+ 同 key 进行中请求合并；失败结果不缓存。
const CACHE_TTL_MS = 60_000;
const cache = new Map<string, { at: number; data: any }>();
const inFlight = new Map<string, Promise<any>>();

export async function GET(request: NextRequest) {
  const asOf = intParam(request.nextUrl.searchParams.get('as_of'));
  const cacheKey = `as_of=${asOf ?? ''}`;
  const hit = cache.get(cacheKey);
  if (hit && Date.now() - hit.at < CACHE_TTL_MS) {
    return NextResponse.json(hit.data);
  }

  let pending = inFlight.get(cacheKey);
  if (!pending) {
    pending = runHealth(asOf);
    inFlight.set(cacheKey, pending);
  }

  try {
    const data = await pending;
    if (data?.ok) cache.set(cacheKey, { at: Date.now(), data });
    return NextResponse.json(data);
  } catch (err: any) {
    // FAIL-OPEN：前端显式降级，不伪造健康数据
    return NextResponse.json(
      {
        ok: false,
        as_of: asOf ?? 0,
        snapshot_id: '',
        generated_at: '',
        asset_scope: '',
        dimensions: [],
        factors: [],
        summary: {
          total: 0,
          available: 0,
          stale: 0,
          unavailable: 0,
          degenerate: 0,
          pit_unsafe: 0,
          min_calendar_days: 0,
        },
        degraded: true,
        error: err?.message || String(err),
      },
      { status: 503 },
    );
  } finally {
    if (inFlight.get(cacheKey) === pending) inFlight.delete(cacheKey);
  }
}
