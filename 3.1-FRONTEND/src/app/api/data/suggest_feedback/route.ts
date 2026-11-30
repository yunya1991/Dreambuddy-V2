import { promises as fs } from 'fs';
import path from 'path';

import { NextRequest, NextResponse } from 'next/server';

export const runtime = 'nodejs';

/** SPEC-54e §3.7.1：chip 曝光/点击事件落盘（只追加，不读、不改答案、不产生交易信号）。 */
interface FeedbackBody {
  action?: unknown;
  session_id?: unknown;
  intent?: unknown;
  entity?: unknown;
  message_id?: unknown;
  rank?: unknown;
  question?: unknown;
  ts?: unknown;
}

const ACTIONS = new Set(['click', 'impression']);
const MAX_INTENT = 64;
const MAX_ENTITY = 32;
const MAX_SESSION = 64;
const MAX_MESSAGE_ID = 64;
const MAX_QUESTION = 200;

function eventsPath(): string {
  const override = process.env.SUGGEST_EVENTS_PATH;
  if (override) return override;
  // Next.js 进程 cwd = 3.1-FRONTEND；事件写 54 模块 data/（已在 .gitignore 忽略）
  return path.join(process.cwd(), '..', '54-L1架构能力聚合层', 'data', 'suggest_events.jsonl');
}

function str(value: unknown, max: number): string {
  return typeof value === 'string' ? value.trim().slice(0, max) : '';
}

export async function POST(request: NextRequest): Promise<NextResponse> {
  let body: FeedbackBody;
  try {
    body = (await request.json()) as FeedbackBody;
  } catch {
    return NextResponse.json({ ok: false, error: 'invalid_json' }, { status: 400 });
  }

  const action = str(body.action, 16);
  const intent = str(body.intent, MAX_INTENT);
  const entity = str(body.entity, MAX_ENTITY);
  const sessionId = str(body.session_id, MAX_SESSION);
  const messageId = str(body.message_id, MAX_MESSAGE_ID);
  const question = str(body.question, MAX_QUESTION);
  const rank =
    typeof body.rank === 'number' && Number.isFinite(body.rank) && body.rank > 0
      ? Math.floor(body.rank)
      : 0;
  if (!ACTIONS.has(action)) {
    return NextResponse.json({ ok: false, error: 'invalid_action' }, { status: 400 });
  }
  if (!intent) {
    return NextResponse.json({ ok: false, error: 'intent_required' }, { status: 400 });
  }
  const ts = typeof body.ts === 'number' && Number.isFinite(body.ts) ? body.ts : Date.now();
  const row = {
    ts,
    session_id: sessionId,
    intent,
    entity,
    message_id: messageId,
    rank,
    question,
    action,
  };

  try {
    const target = eventsPath();
    await fs.mkdir(path.dirname(target), { recursive: true });
    await fs.appendFile(target, `${JSON.stringify(row)}\n`, 'utf8');
    return NextResponse.json({ ok: true, persisted: true });
  } catch (error) {
    // 埋点失败不影响用户交互：返回 200 但不阻塞
    console.warn('[suggest_feedback] 写入失败:', error instanceof Error ? error.message : error);
    return NextResponse.json({ ok: true, persisted: false });
  }
}

export async function GET(): Promise<NextResponse> {
  return NextResponse.json({ ok: false, error: 'method_not_allowed' }, { status: 405 });
}
