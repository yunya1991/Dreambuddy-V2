import { NextResponse } from 'next/server';
import { execFile } from 'child_process';
import { promisify } from 'util';
import path from 'path';

const execFileAsync = promisify(execFile);

export const runtime = 'nodejs';
export const revalidate = 60;

// 代币池快照：分类取 40 域，交易池取 config/token_registry.json，覆盖取 DAL（只读）。
// 进程内 60s 缓存；失败返回 503，由前端显式降级，不伪造数据。
const CACHE_TTL_MS = 60_000;
let cache: { at: number; data: unknown } | null = null;
let inFlight: Promise<any> | null = null;

async function runPool(): Promise<any> {
  const scriptPath = path.join(process.cwd(), 'scripts', 'visual_pool.py');
  const pythonBin = process.env.COGNITIVE_PYTHON || process.env.PYTHON || 'python3';
  const { stdout } = await execFileAsync(pythonBin, [scriptPath], {
    maxBuffer: 20 * 1024 * 1024,
    timeout: 60000,
  });
  const lines = stdout.trim().split('\n').filter((line: string) => line.trim().startsWith('{'));
  return JSON.parse(lines[lines.length - 1] || '{}');
}

export async function GET() {
  if (cache && Date.now() - cache.at < CACHE_TTL_MS) {
    return NextResponse.json(cache.data);
  }
  if (!inFlight) inFlight = runPool();
  try {
    const data = await inFlight;
    if (data?.ok) cache = { at: Date.now(), data };
    return NextResponse.json(data);
  } catch (err: any) {
    return NextResponse.json(
      {
        ok: false,
        classes: [],
        pool: [],
        summary: {},
        error: err?.message || String(err),
      },
      { status: 503 },
    );
  } finally {
    inFlight = null;
  }
}
