import { NextResponse } from 'next/server';
import { readCycleArtifact } from '@/lib/cycle-data';
import { pickAllocationPlan } from '@/lib/cycle-allocation';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

// N3：资产配额（SAA + 有界 TAA）只读透传
// 数据源：40/allocation_plan.json（季度产物，asset_alloc.py）
// 红线：direction 恒 null、前端零重算、缺失 → degraded 且不返回任何数值

export async function GET() {
  const read = readCycleArtifact('allocation_plan.json');
  if (!read.ok) {
    return NextResponse.json({
      success: false,
      degraded: true,
      source: '40-周期神经网络系统/allocation_plan.json',
      reason: read.error ?? 'artifact unreadable',
      hint: '需先跑 40/scripts/asset_alloc.py --as-of <quarter> 生成季度产物；缺失时前端灰显，不补造权重',
    });
  }

  const plan = pickAllocationPlan(read.data);
  if (!plan) {
    return NextResponse.json({
      success: false,
      degraded: true,
      source: '40-周期神经网络系统/allocation_plan.json',
      reason: 'artifact malformed',
      hint: '产物解析失败：仅灰显，不补造权重',
    });
  }

  return NextResponse.json({
    success: true,
    degraded: plan.degraded,
    source: '40-周期神经网络系统/allocation_plan.json',
    modified_at: read.modified_at ?? null,
    data: plan,
  });
}
