import { NextRequest, NextResponse } from 'next/server';
import { execFile } from 'child_process';
import { promisify } from 'util';
import path from 'path';
import {
  loadOverviewDiskCache,
  saveOverviewDiskCache,
} from '@/lib/visual/overview-disk-cache';

const execFileAsync = promisify(execFile);

export const runtime = 'nodejs';
export const revalidate = 60;

// 资产池由前端按「回测排行 Top 标的」传入；符号白名单只做格式约束，不代替后端注册表校验
function normalizeSymbols(raw: string | null): string[] {
  if (!raw) return [];
  return raw
    .split(',')
    .map(s => s.trim().toUpperCase())
    .filter(s => /^[A-Z0-9^]{1,12}$/.test(s))
    .slice(0, 16);
}

// 八维资产类别（SPEC-20261216 P0-C）：类别 → 类内标的；只做格式约束，
// 类别/标的合法性由后端 asset_definitions 判定（未知类别不回退，显式灰显）。
function normalizeCategory(raw: string | null): string {
  if (!raw) return '';
  return raw
    .trim()
    .toLowerCase()
    .replace(/[^a-z_]/g, '')
    .slice(0, 32);
}

function normalizeAsset(raw: string | null): string {
  if (!raw) return '';
  return raw
    .trim()
    .toUpperCase()
    .replace(/[^A-Z0-9^.-]/g, '')
    .slice(0, 16);
}

async function runOverview(
  symbols: string[],
  history: number,
  research: boolean,
  page: EightPage,
  category: string,
  asset: string,
): Promise<any> {
  const scriptPath = path.join(process.cwd(), 'scripts', 'visual_overview.py');
  const args = [scriptPath];
  if (symbols.length > 0) args.push('--symbols', symbols.join(','));
  if (category) args.push('--category', category);
  if (asset) args.push('--asset', asset);
  if (history > 0) args.push('--history', String(history));
  if (research) args.push('--research');
  // 八维完整时序分页（WP-R3）：只切 eight_dim 展示序列，不影响 visuals/matrix。
  if (page.asOf !== null) args.push('--as-of', String(page.asOf));
  if (page.before !== null) args.push('--before', String(page.before));
  if (page.start !== null) args.push('--start', String(page.start));
  if (page.end !== null) args.push('--end', String(page.end));
  if (page.limit !== null) args.push('--limit', String(page.limit));
  if (page.snapshotId) args.push('--snapshot-id', page.snapshotId);
  const pythonBin = process.env.COGNITIVE_PYTHON || process.env.PYTHON || 'python3';
  // 影带回放需要逐期重跑 D-E19（约 +1.6s/期）；云端外部行情源抖动时单次可达 90s+，
  // 故超时放宽到 120s，并由磁盘 last-good 缓存兜底（失败不空图）。
  const { stdout } = await execFileAsync(pythonBin, args, {
    maxBuffer: 20 * 1024 * 1024,
    timeout: 120000,
  });
  const lines = stdout.trim().split('\n').filter((l: string) => l.trim().startsWith('{'));
  return JSON.parse(lines[lines.length - 1] || '{}');
}

interface EightPage {
  asOf: number | null;
  before: number | null;
  start: number | null;
  end: number | null;
  limit: number | null;
  snapshotId: string;
}

function intParam(raw: string | null): number | null {
  if (raw === null || raw.trim() === '') return null;
  const n = Number(raw);
  return Number.isFinite(n) && Number.isInteger(n) ? n : null;
}

function parseEightPage(request: NextRequest): EightPage {
  const params = request.nextUrl.searchParams;
  const limit = intParam(params.get('limit'));
  return {
    asOf: intParam(params.get('as_of')),
    before: intParam(params.get('before')),
    start: intParam(params.get('start')),
    end: intParam(params.get('end')),
    // 上限防止一次拉全量拖垮 overview；0 表示显式空页。
    limit: limit === null ? null : Math.min(5000, Math.max(0, limit)),
    snapshotId: (params.get('snapshot_id') || '').trim().replace(/[^A-Za-z0-9_.:-]/g, '').slice(0, 64),
  };
}

function pageCacheKey(page: EightPage): string {
  return [
    page.asOf ?? '',
    page.before ?? '',
    page.start ?? '',
    page.end ?? '',
    page.limit ?? '',
    page.snapshotId,
  ].join(':');
}

// 进程内 60s 缓存（按资产池分键）+ 同 key 进行中请求合并；失败结果不缓存。
const CACHE_TTL_MS = 60_000;
const cache = new Map<string, { at: number; data: any }>();
const inFlight = new Map<string, Promise<any>>();
export async function GET(request: NextRequest) {
  const symbols = normalizeSymbols(request.nextUrl.searchParams.get('symbols'));
  // 点亮影带期数（T9-2）：0 = 不回溯（保持旧 payload）；上限 45 期，避免超时
  const history = Math.min(45, Math.max(0, Number(request.nextUrl.searchParams.get('history')) || 0));
  // 研究模式：开启后下发未来收益/领先平移线（PIT 原则，默认关，live 不含未来）
  const research = request.nextUrl.searchParams.get('research') === '1';
  // 八维分页：后续页须回传首次 as_of/snapshot_id，保证固定快照。
  const page = parseEightPage(request);
  // 八维资产类别：category:asset 分键，不同类别/标的不共用缓存。
  const category = normalizeCategory(request.nextUrl.searchParams.get('category'));
  const asset = normalizeAsset(request.nextUrl.searchParams.get('asset'));
  const scope = `${category}:${asset}`;
  const cacheKey = `${symbols.join(',')}|h${history}|r${
    research ? 1 : 0
  }|c${scope}|${pageCacheKey(page)}`;

  const enqueue = (): Promise<any> => {
    const existing = inFlight.get(cacheKey);
    if (existing) return existing;
    const pending = runOverview(symbols, history, research, page, category, asset)
      .then((data) => {
        if (data?.ok) {
          cache.set(cacheKey, { at: Date.now(), data });
          void saveOverviewDiskCache(cacheKey, data);
        }
        return data;
      })
      .finally(() => {
        if (inFlight.get(cacheKey) === pending) inFlight.delete(cacheKey);
      });
    inFlight.set(cacheKey, pending);
    return pending;
  };

  const hit = cache.get(cacheKey);
  if (hit && Date.now() - hit.at < CACHE_TTL_MS) {
    return NextResponse.json(hit.data);
  }

  // SWR：有上一份成功快照就立即返回（stale），后台刷新；避免外部行情源抖动时整页空白/长等待。
  const disk = hit ? null : await loadOverviewDiskCache(cacheKey);
  const fallback = hit?.data ?? (disk?.ok ? disk : null);
  if (fallback?.ok) {
    cache.set(cacheKey, { at: hit?.at ?? 0, data: fallback });
    void enqueue().catch(() => undefined);
    return NextResponse.json({ ...fallback, stale: true });
  }

  try {
    return NextResponse.json(await enqueue());
  } catch (err: any) {
    // FAIL-OPEN：无缓存时显式降级，不伪造图
    return NextResponse.json(
      {
        ok: false,
        visuals: [],
        recommended: [],
        degraded: true,
        error: err?.message || String(err),
      },
      { status: 503 },
    );
  }
}
