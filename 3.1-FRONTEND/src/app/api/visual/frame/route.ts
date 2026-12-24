import { NextRequest, NextResponse } from 'next/server';
import { readFile } from 'fs/promises';
import path from 'path';

// M2.1 横切面只读透传：仅读 29 域 runtime/frames 已落盘 JSON。
// 零重算（ADR-V13）：不 import 29 域 Python、不调 visual_pool、不写任何统计。
export const runtime = 'nodejs';
export const revalidate = 0;

const FRAMES_DIR =
  process.env.DREAMBUDDY_FRAME_DIR ||
  path.join(process.cwd(), '..', '29-事件驱动策略系统', 'runtime', 'frames');

function safePart(part: string): string {
  const clean = part.replace(/[^A-Za-z0-9.-]/g, '_');
  return clean || 'unknown';
}

// as_of 支持 ISO 日期或 epoch 秒；非法返回 null（由调用方 400，不做猜测）。
function toIsoDay(raw: string | null): string | null {
  if (!raw) return null;
  const text = raw.trim();
  if (/^\d{4}-\d{2}-\d{2}$/.test(text)) return text;
  const epoch = Number(text);
  if (!Number.isFinite(epoch)) return null;
  return new Date(epoch * 1000).toISOString().slice(0, 10);
}

export async function GET(request: NextRequest) {
  const params = request.nextUrl.searchParams;
  const symbol = (params.get('symbol') || '').trim().toUpperCase().slice(0, 24);
  const day = toIsoDay(params.get('as_of'));
  if (!symbol || !day) {
    return NextResponse.json({ ok: false, error: 'symbol_and_as_of_required' }, { status: 400 });
  }
  const file = path.join(FRAMES_DIR, day, `${safePart(symbol)}@${day}.json`);
  try {
    const frame = JSON.parse(await readFile(file, 'utf8'));
    const degraded: string[] = Array.isArray(frame?.degraded) ? frame.degraded : [];
    if (degraded.includes('as_of_mismatch')) {
      return NextResponse.json({ ok: false, error: 'as_of_mismatch', frame }, { status: 422 });
    }
    return NextResponse.json({ ok: true, frame });
  } catch (err: unknown) {
    const code = (err as NodeJS.ErrnoException)?.code;
    if (code === 'ENOENT') {
      return NextResponse.json({ ok: false, error: 'frame_not_built' }, { status: 404 });
    }
    if (err instanceof SyntaxError) {
      return NextResponse.json({ ok: false, error: 'frame_corrupt' }, { status: 422 });
    }
    return NextResponse.json(
      { ok: false, error: 'panel_unavailable', detail: err instanceof Error ? err.message : String(err) },
      { status: 503 },
    );
  }
}
