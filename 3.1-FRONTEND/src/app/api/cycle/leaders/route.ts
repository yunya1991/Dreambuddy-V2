import { NextResponse } from 'next/server';
import { execFile } from 'child_process';
import { promisify } from 'util';
import path from 'path';
import { pickLeaderRows } from '@/lib/cycle-leaders';

const execFileAsync = promisify(execFile);

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

// 验证区 V1：龙头资产统计（只读旁证）
// 数据源：scripts/cycle_leader_stats.py → 19 数据访问层 mm_metrics（经 54/L1 龙头注册表取数）
//         与「数据研究 · 技术图表 › 核心资产走势」同源，云端不依赖外部行情源
// 红线：零写盘、零产物、不计权、不产方向；单标的失败 → 该行 null + degraded（不补造）

const SCRIPT_TIMEOUT_MS = 20000;
const MAX_BUFFER = 8 * 1024 * 1024;
const CACHE_TTL_MS = 120_000;
const PYTHON_BIN = process.env.COGNITIVE_PYTHON || process.env.PYTHON || 'python3';

interface CachedPayload {
  at: number;
  body: Record<string, unknown>;
}

let cache: CachedPayload | null = null;
let inFlight: Promise<Record<string, unknown>> | null = null;

/** l1agg 包所在目录（54/L1 架构能力聚合层）注入 PYTHONPATH，避免脚本内 sys.path 拼接 */
function pythonEnv(): NodeJS.ProcessEnv {
  const l1Dir = path.resolve(process.cwd(), '..', '54-L1架构能力聚合层');
  const prev = process.env.PYTHONPATH;
  return { ...process.env, PYTHONPATH: prev ? `${l1Dir}${path.delimiter}${prev}` : l1Dir };
}

function parseLastJsonLine(stdout: string): unknown {
  const lines = stdout.trim().split('\n');
  for (let i = lines.length - 1; i >= 0; i -= 1) {
    const line = lines[i].trim();
    if (!line.startsWith('{')) continue;
    try {
      return JSON.parse(line);
    } catch {
      // 继续向前找
    }
  }
  return null;
}

async function buildPayload(): Promise<Record<string, unknown>> {
  const scriptPath = path.join(process.cwd(), 'scripts', 'cycle_leader_stats.py');
  const { stdout } = await execFileAsync(PYTHON_BIN, [scriptPath], {
    maxBuffer: MAX_BUFFER,
    timeout: SCRIPT_TIMEOUT_MS,
    env: pythonEnv(),
  });
  const parsed = parseLastJsonLine(stdout);
  const rows = pickLeaderRows(parsed);
  const source = (parsed as { source?: unknown }).source;
  return {
    success: parsed !== null,
    degraded: rows.some((row) => row.degraded !== null),
    source: typeof source === 'string' ? source : '19-数据访问层 dreambuddy_core.db · l1agg.align.load_leader',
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
        if (body.success && !body.degraded) cache = { at: Date.now(), body };
        return body;
      })
      .finally(() => {
        inFlight = null;
      });
  }

  try {
    return NextResponse.json(await inFlight);
  } catch (err) {
    console.error('[api/cycle/leaders]', err);
    // FAIL-OPEN：保留上一份成功读数（若有），不补造
    if (cache) {
      return NextResponse.json({ ...cache.body, stale: true, cached: true });
    }
    return NextResponse.json({
      success: false,
      degraded: true,
      source: '19-数据访问层 dreambuddy_core.db · l1agg.align.load_leader',
      reason: err instanceof Error ? err.message : 'leaders_unavailable',
      rows: [],
    });
  }
}
