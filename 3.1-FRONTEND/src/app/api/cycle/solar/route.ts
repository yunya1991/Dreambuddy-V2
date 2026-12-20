import { NextResponse } from 'next/server';
import { readCycleArtifact } from '@/lib/cycle-data';
import { pickSolar } from '@/lib/cycle-solar';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

// N4：太阳黑子（观测 + 官方预测对照 + 四组映射证伪）只读透传
// 数据源：40/solar_cycle.json（独立产物，文件顶层键 solar）
// 红线：direction 恒 null、counts_weight 恒 false、许可四字段缺一即 malformed、前端零重算

function asRecord(v: unknown): Record<string, unknown> {
  return v && typeof v === 'object' ? (v as Record<string, unknown>) : {};
}

export async function GET() {
  const read = readCycleArtifact('solar_cycle.json');
  if (!read.ok) {
    return NextResponse.json({
      success: false,
      degraded: true,
      source: '40-周期神经网络系统/solar_cycle.json',
      reason: read.error ?? 'artifact unreadable',
      hint: '需先跑 40/scripts/p1c_solar.py（依赖 18 域 NOAA 快照）；缺失时前端灰显，不补造观测值',
    });
  }

  const doc = asRecord(read.data);
  const block = 'solar' in doc ? doc.solar : read.data;
  const solar = pickSolar(block);
  if (!solar) {
    return NextResponse.json({
      success: false,
      degraded: true,
      source: '40-周期神经网络系统/solar_cycle.json',
      reason: 'artifact malformed',
      hint: '许可四字段或结构不完整：仅灰显，不补造观测值',
    });
  }

  return NextResponse.json({
    success: true,
    degraded: Boolean(solar.degraded),
    source: '40-周期神经网络系统/solar_cycle.json',
    modified_at: read.modified_at ?? null,
    data: solar,
  });
}
