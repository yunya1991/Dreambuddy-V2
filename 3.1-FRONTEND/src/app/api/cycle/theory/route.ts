import { NextResponse } from 'next/server';
import { readCycleArtifact } from '@/lib/cycle-data';
import { pickNestingView } from '@/lib/cycle-nesting';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

// P3：理论周期（宏观三周期）只读透传
// 数据源：40/theory_cycle.json（P1b 引擎产物，62 契约口径）
// 红线：零统计重算、不补造相位、不返回方向量；产物缺失 → fail-open 灰显

function asRecord(v: unknown): Record<string, unknown> {
  return v && typeof v === 'object' ? (v as Record<string, unknown>) : {};
}

function pickLayer(raw: unknown) {
  const layer = asRecord(raw);
  const series = Array.isArray(layer.series) ? layer.series : [];
  return {
    mode: typeof layer.mode === 'string' ? layer.mode : null,
    phase: typeof layer.phase === 'string' ? layer.phase : null,
    gate: typeof layer.gate === 'string' ? layer.gate : 'degraded',
    confidence: typeof layer.confidence === 'string' ? layer.confidence : null,
    degraded: typeof layer.degraded === 'string' ? layer.degraded : null,
    n_cycles: typeof layer.n_cycles === 'number' ? layer.n_cycles : null,
    mean_cycle_years: typeof layer.mean_cycle_years === 'number' ? layer.mean_cycle_years : null,
    months_since_turn: typeof layer.months_since_turn === 'number' ? layer.months_since_turn : null,
    turning_point: typeof layer.turning_point === 'string' ? layer.turning_point : null,
    turning_points: Array.isArray(layer.turning_points) ? layer.turning_points : [],
    // P5 节点详情：仅补充产物已有字段（末次确认相位/转折点、相位月数、确认标记、端点期数）
    last_confirmed_phase: typeof layer.last_confirmed_phase === 'string' ? layer.last_confirmed_phase : null,
    last_confirmed_turning_point:
      typeof layer.last_confirmed_turning_point === 'string' ? layer.last_confirmed_turning_point : null,
    phase_months: typeof layer.phase_months === 'number' ? layer.phase_months : null,
    confirmed: typeof layer.confirmed === 'boolean' ? layer.confirmed : null,
    endpoint_low_conf_periods:
      typeof layer.endpoint_low_conf_periods === 'number' ? layer.endpoint_low_conf_periods : null,
    endpoint_low_conf: Boolean(layer.endpoint_low_conf),
    counts_weight: layer.counts_weight === false ? false : null,
    as_of_period: typeof layer.as_of_period === 'string' ? layer.as_of_period : null,
    phase_since: typeof layer.phase_since === 'string' ? layer.phase_since : null,
    data_lag_months: typeof layer.data_lag_months === 'number' ? layer.data_lag_months : null,
    structural_break: Array.isArray(layer.structural_break) ? layer.structural_break : [],
    series_name: typeof layer.series_name === 'string' ? layer.series_name : null,
    band_years: Array.isArray(layer.band_years) ? layer.band_years : [],
    // P4 投影：仅时间窗口，counts_weight 恒 false（原样透传，前端不重算）
    projection:
      layer.projection && typeof layer.projection === 'object'
        ? {
            method: typeof asRecord(layer.projection).method === 'string' ? asRecord(layer.projection).method : null,
            anchor: typeof asRecord(layer.projection).anchor === 'string' ? asRecord(layer.projection).anchor : null,
            window: Array.isArray(asRecord(layer.projection).window) ? asRecord(layer.projection).window : [],
            counts_weight: asRecord(layer.projection).counts_weight === false ? false : null,
            note: typeof asRecord(layer.projection).note === 'string' ? asRecord(layer.projection).note : null,
          }
        : null,
    // 序列原样透传（后端已降采样），前端不做任何滤波/统计
    series: series.map((item) => asRecord(item)),
  };
}

export async function GET() {
  const read = readCycleArtifact('theory_cycle.json');
  if (!read.ok) {
    return NextResponse.json({
      success: false,
      degraded: true,
      source: '40-周期神经网络系统/theory_cycle.json',
      reason: read.error ?? 'artifact unreadable',
      hint: '需先跑 40/scripts/p1b_theory_cycle.py 生成产物；缺失时前端灰显，不补造相位',
    });
  }

  const artifact = asRecord(read.data);
  const cycles = asRecord(artifact.cycles);
  const dataQuality = asRecord(artifact.data_quality);

  return NextResponse.json({
    success: true,
    degraded: Boolean(artifact.degraded),
    source: '40-周期神经网络系统/theory_cycle.json',
    modified_at: read.modified_at ?? null,
    data: {
      generated_at: typeof artifact.generated_at === 'string' ? artifact.generated_at : null,
      contract_version: typeof artifact.contract_version === 'string' ? artifact.contract_version : null,
      contract_ok: Boolean(artifact.contract_ok),
      data_cutoff: typeof artifact.data_cutoff === 'string' ? artifact.data_cutoff : null,
      direction_policy: typeof artifact.direction_policy === 'string' ? artifact.direction_policy : null,
      disclaimer: typeof artifact.disclaimer === 'string' ? artifact.disclaimer : null,
      cycles: {
        kuznets: pickLayer(cycles.kuznets),
        juglar: pickLayer(cycles.juglar),
        kitchin: pickLayer(cycles.kitchin),
      },
      nesting: asRecord(artifact.nesting),
      nesting_view: pickNestingView(artifact.nesting_view),
      halving: asRecord(artifact.halving),
      data_quality: {
        degraded: Array.isArray(dataQuality.degraded) ? dataQuality.degraded : [],
        coverage: asRecord(dataQuality.coverage),
        endpoint_low_conf_periods:
          typeof dataQuality.endpoint_low_conf_periods === 'number'
            ? dataQuality.endpoint_low_conf_periods
            : null,
      },
    },
  });
}
