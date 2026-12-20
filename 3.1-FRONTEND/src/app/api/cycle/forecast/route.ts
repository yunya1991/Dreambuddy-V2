import { NextResponse } from 'next/server';
import { readCycleArtifact } from '@/lib/cycle-data';
import { buildForecastResponse } from '@/lib/cycle-forecast';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

// 周期预测引擎输出（只读白名单）
// 数据源：40/cycle_forecast.json（季度产物，cycle_forecast.py --write）
// 红线：不返回输入绝对路径/source_digest；缺失 → not_ready；run_hash 不一致/超 180 天 → stale；
//      前端零重算，不补造相位/窗口/配比

export async function GET() {
  const forecast = readCycleArtifact('cycle_forecast.json');
  const allocation = readCycleArtifact('allocation_plan.json');
  return NextResponse.json(buildForecastResponse(forecast, allocation));
}
