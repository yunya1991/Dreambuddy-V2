/**
 * @jest-environment node
 *
 * SPEC-54e §3.7.1：chip 曝光/点击埋点接口。
 * 覆盖：合法 click/impression 落盘、非法 action、缺 intent、GET 405。
 */
import { promises as fs } from 'fs';
import os from 'os';
import path from 'path';

import { NextRequest } from 'next/server';

import { GET, POST } from './route';

function makeRequest(body: unknown): NextRequest {
  return new NextRequest('http://localhost/api/data/suggest_feedback', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
}

describe('/api/data/suggest_feedback', () => {
  let eventsPath: string;

  beforeEach(async () => {
    const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'suggest-events-'));
    eventsPath = path.join(dir, 'events.jsonl');
    process.env.SUGGEST_EVENTS_PATH = eventsPath;
  });

  afterEach(() => {
    delete process.env.SUGGEST_EVENTS_PATH;
  });

  it('records a click event with slate fields', async () => {
    const res = await POST(
      makeRequest({
        action: 'click',
        intent: 'leader_compare',
        entity: 'BTC',
        session_id: 's1',
        message_id: 'msg-1',
        rank: 2,
        question: '以太坊趋势延续性强度',
      }),
    );
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ ok: true, persisted: true });
    const lines = (await fs.readFile(eventsPath, 'utf8')).trim().split('\n');
    const row = JSON.parse(lines[0]);
    expect(row).toMatchObject({
      action: 'click',
      intent: 'leader_compare',
      entity: 'BTC',
      session_id: 's1',
      message_id: 'msg-1',
      rank: 2,
      question: '以太坊趋势延续性强度',
    });
    expect(typeof row.ts).toBe('number');
  });

  it('defaults rank to 0 when missing or invalid', async () => {
    await POST(makeRequest({ action: 'impression', intent: 'price_query', rank: 'x' }));
    const row = JSON.parse((await fs.readFile(eventsPath, 'utf8')).trim());
    expect(row.rank).toBe(0);
    expect(row.message_id).toBe('');
    expect(row.question).toBe('');
  });

  it('records an impression event', async () => {
    const res = await POST(makeRequest({ action: 'impression', intent: 'price_query', entity: 'ETH' }));
    expect(res.status).toBe(200);
    const row = JSON.parse((await fs.readFile(eventsPath, 'utf8')).trim());
    expect(row.action).toBe('impression');
  });

  it('rejects invalid action', async () => {
    const res = await POST(makeRequest({ action: 'hover', intent: 'price_query' }));
    expect(res.status).toBe(400);
    expect((await res.json()).error).toBe('invalid_action');
  });

  it('rejects missing intent', async () => {
    const res = await POST(makeRequest({ action: 'click', entity: 'ETH' }));
    expect(res.status).toBe(400);
    expect((await res.json()).error).toBe('intent_required');
  });

  it('rejects invalid json', async () => {
    const req = new NextRequest('http://localhost/api/data/suggest_feedback', {
      method: 'POST',
      body: '{bad',
    });
    const res = await POST(req);
    expect(res.status).toBe(400);
  });

  it('returns 405 for GET', async () => {
    const res = await GET();
    expect(res.status).toBe(405);
  });
});
