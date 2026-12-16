import path from 'path';
import fs from 'fs/promises';
import crypto from 'crypto';

const DISK_CACHE_DIR = path.join(process.cwd(), '.cache', 'visual-overview');

function diskCachePath(cacheKey: string): string {
  const hash = crypto.createHash('sha1').update(cacheKey).digest('hex');
  return path.join(DISK_CACHE_DIR, `${hash}.json`);
}

export async function saveOverviewDiskCache(cacheKey: string, data: any): Promise<void> {
  try {
    await fs.mkdir(DISK_CACHE_DIR, { recursive: true });
    await fs.writeFile(diskCachePath(cacheKey), JSON.stringify(data), 'utf8');
  } catch {
    // 缓存写失败不影响主链路
  }
}

export async function loadOverviewDiskCache(cacheKey: string): Promise<any | null> {
  try {
    const raw = await fs.readFile(diskCachePath(cacheKey), 'utf8');
    return JSON.parse(raw);
  } catch {
    return null;
  }
}
