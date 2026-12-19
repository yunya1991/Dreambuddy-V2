import { NextResponse } from 'next/server';
import { readCycleArtifact } from '@/lib/cycle-data';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

// 基钦分支 · BTC 4y 减半（只读 40 P1b 产物）
// 数据源：40/theory_cycle.json#halving（scripts/halving_theory.py 计算，62 契约口径）
// 红线：零统计重算、不补造、不返回价格/目标/方向量；产物缺失或未计算 → fail-open 灰显

const SOURCE = '40-周期神经网络系统/theory_cycle.json#halving';

function asRecord(v: unknown): Record<string, unknown> {
  return v && typeof v === 'object' ? (v as Record<string, unknown>) : {};
}

function asArray(v: unknown): unknown[] {
  return Array.isArray(v) ? v : [];
}

export async function GET() {
  const read = readCycleArtifact('theory_cycle.json');
  if (!read.ok) {
    return NextResponse.json({
      success: false,
      degraded: true,
      source: SOURCE,
      reason: read.error ?? 'artifact unreadable',
      hint: '需先跑 40/scripts/p1b_theory_cycle.py 生成产物；缺失时前端灰显，不补造曲线',
    });
  }

  const artifact = asRecord(read.data);
  const halving = asRecord(artifact.halving);
  if (halving.computed_by_40 !== true) {
    return NextResponse.json({
      success: false,
      degraded: true,
      source: SOURCE,
      modified_at: read.modified_at ?? null,
      reason: typeof halving.degraded === 'string' ? halving.degraded : 'halving_not_computed',
      hint: '40 产物未计算减半分支（多为契约不可用）；不补造曲线，等待下一次日更',
    });
  }

  const series = asRecord(halving.series);
  const anchor = asRecord(halving.anchor);
  return NextResponse.json({
    success: true,
    degraded: false,
    source: SOURCE,
    modified_at: read.modified_at ?? null,
    data: {
      generated_at: typeof artifact.generated_at === 'string' ? artifact.generated_at : null,
      contract_version: typeof artifact.contract_version === 'string' ? artifact.contract_version : null,
      parent_cycle: typeof halving.parent_cycle === 'string' ? halving.parent_cycle : null,
      is_branch: halving.is_branch === true,
      mode: typeof halving.mode === 'string' ? halving.mode : null,
      counts_weight: halving.counts_weight === false ? false : null,
      computed_by_40: true,
      method: typeof halving.method === 'string' ? halving.method : null,
      total_days: typeof halving.total_days === 'number' ? halving.total_days : null,
      anchor: {
        halving_date: typeof anchor.halving_date === 'string' ? anchor.halving_date : null,
        method: typeof anchor.method === 'string' ? anchor.method : null,
        historical_cycles: asArray(anchor.historical_cycles),
      },
      milestones: asArray(halving.milestones).map((item) => {
        const m = asRecord(item);
        return {
          t_rel: typeof m.t_rel === 'number' ? m.t_rel : null,
          label: typeof m.label === 'string' ? m.label : null,
          date: typeof m.date === 'string' ? m.date : null,
        };
      }),
      t_rel_current: typeof halving.t_rel_current === 'number' ? halving.t_rel_current : null,
      progress: typeof halving.progress === 'number' ? halving.progress : null,
      current_level: typeof halving.current_level === 'number' ? halving.current_level : null,
      current_stage_name:
        typeof halving.current_stage_name === 'string' ? halving.current_stage_name : null,
      as_of: typeof halving.as_of === 'string' ? halving.as_of : null,
      series: {
        t_rel: asArray(series.t_rel).filter((v): v is number => typeof v === 'number'),
        level: asArray(series.level).filter((v): v is number => typeof v === 'number'),
      },
      note: typeof halving.note === 'string' ? halving.note : null,
    },
  });
}
