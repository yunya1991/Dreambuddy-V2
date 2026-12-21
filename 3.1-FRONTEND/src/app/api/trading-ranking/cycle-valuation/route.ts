import { NextResponse } from 'next/server';
import { execFile } from 'child_process';
import { promisify } from 'util';
import path from 'path';
import { PYTHON_BIN } from '@/lib/runtime-paths';

const execFileAsync = promisify(execFile);

// Tab2「周期估值策略」BFF：P2 资产类别推荐 + P3 估值模块排名 + P4 技术指标排名
// 边界：本路由不读 theory_cycle.json（四周期 P1 由 /api/cycle/forecast 提供）
export const runtime = 'nodejs';
export const revalidate = 0; // 实时拉产物，不缓存

export async function GET() {
  const scriptPath = path.join(process.cwd(), 'scripts', 'v15_cycle_valuation.py');
  const pythonBin = process.env.TRADING_PYTHON || PYTHON_BIN;

  try {
    const { stdout } = await execFileAsync(pythonBin, [scriptPath], {
      maxBuffer: 10 * 1024 * 1024,
      // P4 回落走 14 域 v15-api 实时决策（池内币集合，云端 mode=off 无影子日志），
      // 首次计算需拉 K 线，故超时放宽到 60s；v15-api 侧有 TTL 缓存
      timeout: 60000,
    });
    // 防御性解析：只取最后一行 JSON（脚本前面可能有告警噪音）
    const lines = stdout
      .trim()
      .split('\n')
      .filter((l: string) => l.trim());
    const jsonLine =
      lines.find((l: string) => l.trim().startsWith('{')) || lines[lines.length - 1];
    const data = JSON.parse(jsonLine);
    return NextResponse.json(data);
  } catch (err: unknown) {
    // FAIL-OPEN：503 + degraded，前端各区块走空态而不整页崩
    return NextResponse.json(
      {
        success: false,
        schema: 'cycle_valuation_view.v1',
        degraded: true,
        degraded_reasons: ['bff_error'],
        error: err instanceof Error ? err.message : String(err),
        allocation: null,
        valuation: null,
        technical: null,
      },
      { status: 503 },
    );
  }
}
