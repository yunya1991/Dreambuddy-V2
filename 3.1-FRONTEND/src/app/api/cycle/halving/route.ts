import { NextResponse } from 'next/server';
import { readCycleArtifact } from '@/lib/cycle-data';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

// 基钦分支 · BTC 4y 减半（只读 40 P1b 产物）
// 数据源：40/theory_cycle.json#halving（scripts/halving_theory.py 计算，62 契约口径）
// 红线：零统计重算、不补造、不返回价格目标/方向量；实际曲线为历史收盘归一化，仅形态对齐

const SOURCE = '40-周期神经网络系统/theory_cycle.json#halving';

function asRecord(v: unknown): Record<string, unknown> {
  return v && typeof v === 'object' ? (v as Record<string, unknown>) : {};
}

function asArray(v: unknown): unknown[] {
  return Array.isArray(v) ? v : [];
}

function asNumber(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
}

function asString(v: unknown): string | null {
  return typeof v === 'string' ? v : null;
}

function numArray(v: unknown): number[] {
  return asArray(v).filter((x): x is number => typeof x === 'number' && Number.isFinite(x));
}

function toPoint(v: unknown) {
  const p = asRecord(v);
  if (!Object.keys(p).length) return null;
  return { t_rel: asNumber(p.t_rel), date: asString(p.date), close: asNumber(p.close) };
}

function toActual(v: unknown) {
  const a = asRecord(v);
  if (!Object.keys(a).length) return null;
  const s = asRecord(a.series);
  return {
    source: asString(a.source),
    as_of: asString(a.as_of),
    n_days: asNumber(a.n_days),
    base_close: asNumber(a.base_close),
    last_close: asNumber(a.last_close),
    peak: toPoint(a.peak),
    trough: toPoint(a.trough),
    drawdown_from_peak_pct: asNumber(a.drawdown_from_peak_pct),
    current_drawdown_pct: asNumber(a.current_drawdown_pct),
    degraded: asString(a.degraded),
    series: { t_rel: numArray(s.t_rel), close: numArray(s.close), norm: numArray(s.norm) },
  };
}

function toDeviation(v: unknown) {
  const d = asRecord(v);
  if (!Object.keys(d).length) return null;
  const s = asRecord(d.series);
  return {
    align: asString(d.align),
    series: {
      t_rel: numArray(s.t_rel),
      theory: numArray(s.theory),
      actual: numArray(s.actual),
      gap: numArray(s.gap),
    },
    current_gap: asNumber(d.current_gap),
    mae: asNumber(d.mae),
    max_abs_gap: asNumber(d.max_abs_gap),
  };
}

function toCalibration(v: unknown) {
  const c = asRecord(v);
  if (!Object.keys(c).length) return null;
  const cs = asRecord(c.calibrated_series);
  return {
    method: asString(c.method),
    window_days: asNumber(c.window_days),
    phase_shift_days: asNumber(c.phase_shift_days),
    level_offset: asNumber(c.level_offset),
    mae_raw: asNumber(c.mae_raw),
    mae_calibrated: asNumber(c.mae_calibrated),
    improvement_pct: asNumber(c.improvement_pct),
    applied: c.applied === true,
    at_bound: c.at_bound === true,
    credibility: asString(c.credibility),
    theory_trough: toPoint(c.theory_trough),
    actual_trough: toPoint(c.actual_trough),
    phase_lag_days: asNumber(c.phase_lag_days),
    calibrated_series:
      cs.t_rel || cs.level
        ? { t_rel: numArray(cs.t_rel), level: numArray(cs.level) }
        : null,
    note: asString(c.note),
  };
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
      actual: toActual(halving.actual),
      deviation: toDeviation(halving.deviation),
      calibration: toCalibration(halving.calibration),
      note: typeof halving.note === 'string' ? halving.note : null,
    },
  });
}
