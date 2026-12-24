import { NextRequest, NextResponse } from 'next/server';
import { readFile } from 'fs/promises';
import path from 'path';

// M2.3 决策包只读透传：仅读 29 域 runtime/decisions/<event_id>.json。
// verdict/direction 原样展示，前端不合并、不重算、不反转。
export const runtime = 'nodejs';
export const revalidate = 0;

const DECISIONS_DIR =
  process.env.DREAMBUDDY_DECISION_DIR ||
  path.join(process.cwd(), '..', '29-事件驱动策略系统', 'runtime', 'decisions');

function safeId(raw: string | null): string {
  return (raw || '').trim().replace(/[^A-Za-z0-9._-]/g, '').slice(0, 96);
}

export async function GET(request: NextRequest) {
  const eventId = safeId(request.nextUrl.searchParams.get('event_id'));
  if (!eventId) {
    return NextResponse.json({ ok: false, error: 'event_id_required' }, { status: 400 });
  }
  try {
    const decision = JSON.parse(await readFile(path.join(DECISIONS_DIR, `${eventId}.json`), 'utf8'));
    return NextResponse.json({ ok: true, decision });
  } catch (err: unknown) {
    const code = (err as NodeJS.ErrnoException)?.code;
    if (code === 'ENOENT') {
      return NextResponse.json({ ok: false, error: 'decision_not_built' }, { status: 404 });
    }
    if (err instanceof SyntaxError) {
      return NextResponse.json({ ok: false, error: 'decision_corrupt' }, { status: 422 });
    }
    return NextResponse.json(
      {
        ok: false,
        error: 'decision_unavailable',
        detail: err instanceof Error ? err.message : String(err),
      },
      { status: 503 },
    );
  }
}
