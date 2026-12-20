import { NextRequest, NextResponse } from 'next/server';
import { execFile } from 'child_process';
import { promisify } from 'util';
import path from 'path';
import { CYCLE_NEWS_LIMIT, CYCLE_NEWS_WINDOWS, pickCycleNews, type CycleNewsWindow } from '@/lib/cycle-news';

const execFileAsync = promisify(execFile);

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

// 验证区 V2：新闻聚合（只读旁证）
// 数据源：scripts/news_items.py（只读 39 域 news_digest.json / hot_news.json）
// 与 /api/news/items 的区别：本路由供同源页面服务端调用，不需要前端携带本地令牌；
// 只放行 window / topic 两个参数，条数固定上限，绝不透传写操作。

const SCRIPT_TIMEOUT_MS = 15000;
const MAX_BUFFER = 20 * 1024 * 1024;
const CACHE_TTL_MS = 60_000;
const PYTHON_BIN =
  process.env.NEWS_PYTHON || process.env.COGNITIVE_PYTHON || process.env.PYTHON || 'python3';

const cache = new Map<string, { at: number; body: Record<string, unknown> }>();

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

function normalizeWindow(raw: string | null): CycleNewsWindow {
  return CYCLE_NEWS_WINDOWS.includes(raw as CycleNewsWindow) ? (raw as CycleNewsWindow) : '24h';
}

function normalizeTopic(raw: string | null): string | null {
  const topic = (raw || '').trim();
  return /^[A-Za-z0-9_-]{1,40}$/.test(topic) ? topic : null;
}

export async function GET(request: NextRequest) {
  const search = request.nextUrl.searchParams;
  const window = normalizeWindow(search.get('window'));
  const topic = normalizeTopic(search.get('topic'));
  const cacheKey = `${window}|${topic ?? ''}`;

  const hit = cache.get(cacheKey);
  if (hit && Date.now() - hit.at < CACHE_TTL_MS) {
    return NextResponse.json(hit.body);
  }

  const args = [
    path.join(process.cwd(), 'scripts', 'news_items.py'),
    '--window',
    window,
    '--limit',
    String(CYCLE_NEWS_LIMIT),
    '--lang',
    'all',
  ];
  if (topic) args.push('--topic', topic);

  try {
    const { stdout } = await execFileAsync(PYTHON_BIN, args, {
      maxBuffer: MAX_BUFFER,
      timeout: SCRIPT_TIMEOUT_MS,
    });
    const digest = pickCycleNews(parseLastJsonLine(stdout), window);
    if (!digest) {
      return NextResponse.json({
        success: false,
        degraded: true,
        source: '39-金融语义蒸馏系统/news_digest.json',
        window,
        reason: 'E_SCHEMA',
        hint: 'news_items.py 输出不可解析；仅灰显，不补造新闻',
      });
    }
    const body = {
      success: true,
      source: '39-金融语义蒸馏系统/news_digest.json',
      limit: CYCLE_NEWS_LIMIT,
      topic_filter: topic,
      data: digest,
    };
    cache.set(cacheKey, { at: Date.now(), body });
    return NextResponse.json(body);
  } catch (err) {
    console.error('[api/cycle/news]', err);
    return NextResponse.json({
      success: false,
      degraded: true,
      source: '39-金融语义蒸馏系统/news_digest.json',
      window,
      reason: err instanceof Error ? err.message : 'E_CYCLE_NEWS',
      hint: '新闻脚本执行失败：仅灰显，不补造新闻',
    });
  }
}

export async function POST() {
  return NextResponse.json({ ok: false, error: 'E_READ_ONLY' }, { status: 405 });
}
