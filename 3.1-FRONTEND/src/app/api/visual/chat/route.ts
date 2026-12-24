import { NextRequest, NextResponse } from 'next/server';
import { execFile } from 'child_process';
import { promisify } from 'util';
import path from 'path';

const execFileAsync = promisify(execFile);

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

// 对话验收链路：前端自然语言 → 29 域 `scripts.ask`（19 取数 → 检索包 → 决策包 → LLM）。
// 本路由只做入参清洗、超时与 JSON 透传；不做任何推理、不写盘、不缓存（证据需可复现）。
const PY_DIR = path.join(process.cwd(), '..', '29-事件驱动策略系统');
const TIMEOUT_MS = 60_000;

function clean(value: unknown, limit: number): string {
  return String(value ?? '')
    .replace(/[\u0000-\u001f\u007f]/g, ' ')
    .trim()
    .slice(0, limit);
}

export async function POST(request: NextRequest) {
  let body: Record<string, unknown>;
  try {
    body = (await request.json()) as Record<string, unknown>;
  } catch {
    return NextResponse.json({ ok: false, error: 'invalid_json' }, { status: 400 });
  }

  const question = clean(body.question, 500);
  const eventId = clean(body.event_id, 64).replace(/[^A-Za-z0-9]/g, '');
  const bucket = clean(body.bucket, 32).replace(/[^a-z0-9_]/g, '');
  const asOf = clean(body.as_of, 32);
  if (!question && !eventId) {
    return NextResponse.json({ ok: false, error: 'question_required' }, { status: 400 });
  }

  const pythonBin = process.env.COGNITIVE_PYTHON || process.env.PYTHON || 'python3';
  const args = ['-m', 'scripts.ask'];
  if (question) args.push(`--question=${question}`);
  if (eventId) args.push(`--event-id=${eventId}`);
  if (bucket) args.push(`--bucket=${bucket}`);
  if (asOf) args.push(`--as-of=${asOf}`);
  args.push('--quiet');

  try {
    const { stdout } = await execFileAsync(pythonBin, args, {
      cwd: PY_DIR,
      timeout: TIMEOUT_MS,
      maxBuffer: 16 * 1024 * 1024,
    });
    const line = stdout
      .trim()
      .split('\n')
      .filter((item) => item.trim().startsWith('{'))
      .pop();
    if (!line) {
      return NextResponse.json({ ok: false, error: 'empty_output' }, { status: 502 });
    }
    const data = JSON.parse(line) as Record<string, unknown>;
    return NextResponse.json(data, { status: data.ok ? 200 : 502 });
  } catch (err: unknown) {
    const detail = err instanceof Error ? err.message : String(err);
    const timedOut = detail.includes('ETIMEDOUT') || detail.includes('timed out');
    return NextResponse.json(
      { ok: false, degraded: true, error: timedOut ? 'ask_timeout' : 'ask_failed', detail },
      { status: 503 },
    );
  }
}
