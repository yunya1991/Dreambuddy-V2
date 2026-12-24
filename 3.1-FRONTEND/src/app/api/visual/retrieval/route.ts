import { NextRequest, NextResponse } from 'next/server';
import { readFile } from 'fs/promises';
import path from 'path';

// M2.2 检索包只读透传：仅读 29 域 runtime/packets/<event_id>.json。
export const runtime = 'nodejs';
export const revalidate = 0;

const PACKETS_DIR =
  process.env.DREAMBUDDY_PACKET_DIR ||
  path.join(process.cwd(), '..', '29-事件驱动策略系统', 'runtime', 'packets');

function safeId(raw: string | null): string {
  return (raw || '').trim().replace(/[^A-Za-z0-9._-]/g, '').slice(0, 96);
}

export async function GET(request: NextRequest) {
  const eventId = safeId(request.nextUrl.searchParams.get('event_id'));
  if (!eventId) {
    return NextResponse.json({ ok: false, error: 'event_id_required' }, { status: 400 });
  }
  try {
    const packet = JSON.parse(await readFile(path.join(PACKETS_DIR, `${eventId}.json`), 'utf8'));
    return NextResponse.json({ ok: true, packet });
  } catch (err: unknown) {
    const code = (err as NodeJS.ErrnoException)?.code;
    if (code === 'ENOENT') {
      return NextResponse.json({ ok: false, error: 'packet_not_built' }, { status: 404 });
    }
    if (err instanceof SyntaxError) {
      return NextResponse.json({ ok: false, error: 'packet_corrupt' }, { status: 422 });
    }
    return NextResponse.json(
      { ok: false, error: 'packet_unavailable', detail: err instanceof Error ? err.message : String(err) },
      { status: 503 },
    );
  }
}
