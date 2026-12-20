// allocation_plan.v1 白名单裁剪（纯函数，无 Next 依赖，便于单测）
// 红线：direction 恒 null（A8）；不引入 macro_constraint/caps（A9）；目标/偏离缺省一律 null（fail-open）

export const ALLOC_CLASSES = ['CASH', 'CRYPTO', 'GOLD', 'US_EQ', 'US_SEC', 'CN_EQ', 'BOND', 'COMM'] as const;

/** 权重展示唯一口径：两位小数 + %（资产配额表 B 与引擎 M4 共用，避免两处漂移） */
export function formatWeightPct(v: number | null | undefined): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—';
  return `${v.toFixed(2)}%`;
}

export interface AllocPhaseRow {
  cycle: string | null;
  phase: string | null;
  lambda: number | null;
  counts_weight: boolean | null;
  literature_evidence: string | null;
  row_index: number | null;
}

export interface AllocMatrixRow {
  key: string | null;
  group: string | null;
  phase: string | null;
  name: string | null;
  counts_weight: boolean | null;
  delta: Record<string, number>;
}

export interface AllocationPlanView {
  schema: string | null;
  generated_at: string | null;
  as_of_quarter: string | null;
  params_version: string | null;
  saa_version: string | null;
  method: string | null;
  prior_level: string | null;
  literature_evidence: string | null;
  acknowledged_by: string | null;
  acknowledged_at: string | null;
  disclaimer: string | null;
  /** A8：恒 null，永不表示方向 */
  direction: null;
  source: {
    theory_cycle: { path: string | null; generated_at: string | null; contract_version: string | null };
    merrill: {
      path: string | null;
      quadrant: string | null;
      quadrant_method: string | null;
      proxy: boolean | null;
      dual_run_agree: boolean | null;
    };
    snapshot: string | null;
  };
  phases: AllocPhaseRow[];
  matrix: { cell_cap: number | null; rows: AllocMatrixRow[] };
  saa: Record<string, number> | null;
  taa_raw: Record<string, number> | null;
  taa_neutral: Record<string, number> | null;
  target: Record<string, number> | null;
  deltas: Record<string, number> | null;
  rel_delta: Record<string, number> | null;
  constraints: {
    cap: number | null;
    rel_cap: number | null;
    invariant: number | null;
    budget_neutral: string | null;
    iterations: number | null;
    clamped: string[];
    clamped_rel: string[];
    scale_factor: number | null;
  };
  band: { trigger_pp: number | null; destination_pp: number | null; hit: string[]; status: string | null };
  turnover: { est_annual_pct: number | null; limit_pct: number | null; alarm: boolean | null };
  diagnostics: {
    max_abs_delta: number | null;
    max_abs_rel_delta: number | null;
    corr_us_eq_us_sec: number | null;
    corr_window: string | null;
  };
  run_hash: string | null;
  idempotency_key: string | null;
  degraded: boolean;
  degraded_reasons: string[];
}

function asRecord(v: unknown): Record<string, unknown> {
  return typeof v === 'object' && v !== null ? (v as Record<string, unknown>) : {};
}

function numOrNull(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
}

function strOrNull(v: unknown): string | null {
  return typeof v === 'string' ? v : null;
}

function boolOrNull(v: unknown): boolean | null {
  return typeof v === 'boolean' ? v : null;
}

function strArray(v: unknown): string[] {
  return Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : [];
}

/** 8 类权重齐全才返回（缺一即视为不完整，不补 0） */
function pickWeights(v: unknown): Record<string, number> | null {
  const raw = asRecord(v);
  const out: Record<string, number> = {};
  for (const cls of ALLOC_CLASSES) {
    const value = raw[cls];
    if (typeof value !== 'number' || !Number.isFinite(value)) return null;
    out[cls] = value;
  }
  return out;
}

function pickPhase(v: unknown): AllocPhaseRow {
  const p = asRecord(v);
  return {
    cycle: strOrNull(p.cycle),
    phase: strOrNull(p.phase),
    lambda: numOrNull(p.lambda),
    counts_weight: boolOrNull(p.counts_weight),
    literature_evidence: strOrNull(p.literature_evidence),
    row_index: numOrNull(p.row_index),
  };
}

function pickMatrixRow(v: unknown): AllocMatrixRow {
  const r = asRecord(v);
  const deltaRaw = asRecord(r.delta);
  const delta: Record<string, number> = {};
  for (const cls of ALLOC_CLASSES) {
    const value = deltaRaw[cls];
    if (typeof value === 'number' && Number.isFinite(value)) delta[cls] = value;
  }
  return {
    key: strOrNull(r.key),
    group: strOrNull(r.group),
    phase: strOrNull(r.phase),
    name: strOrNull(r.name),
    counts_weight: boolOrNull(r.counts_weight),
    delta,
  };
}

export function pickAllocationPlan(raw: unknown): AllocationPlanView | null {
  try {
    const plan = asRecord(raw);
    if (!Object.keys(plan).length) return null;

    const source = asRecord(plan.source);
    const theory = asRecord(source.theory_cycle);
    const merrill = asRecord(source.merrill);
    const matrix = asRecord(plan.matrix);
    const constraints = asRecord(plan.constraints);
    const band = asRecord(plan.band);
    const turnover = asRecord(plan.turnover);
    const diagnostics = asRecord(plan.diagnostics);

    return {
      schema: strOrNull(plan.schema),
      generated_at: strOrNull(plan.generated_at),
      as_of_quarter: strOrNull(plan.as_of_quarter),
      params_version: strOrNull(plan.params_version),
      saa_version: strOrNull(plan.saa_version),
      method: strOrNull(plan.method),
      prior_level: strOrNull(plan.prior_level),
      literature_evidence: strOrNull(plan.literature_evidence),
      acknowledged_by: strOrNull(plan.acknowledged_by),
      acknowledged_at: strOrNull(plan.acknowledged_at),
      disclaimer: strOrNull(plan.disclaimer),
      direction: null, // A8：恒 null，永不透传方向量
      source: {
        theory_cycle: {
          path: strOrNull(theory.path),
          generated_at: strOrNull(theory.generated_at),
          contract_version: strOrNull(theory.contract_version),
        },
        merrill: {
          path: strOrNull(merrill.path),
          quadrant: strOrNull(merrill.quadrant),
          quadrant_method: strOrNull(merrill.quadrant_method),
          proxy: boolOrNull(merrill.proxy),
          dual_run_agree: boolOrNull(merrill.dual_run_agree),
        },
        snapshot: strOrNull(source.snapshot),
      },
      phases: Array.isArray(plan.phases) ? plan.phases.map(pickPhase) : [],
      matrix: {
        cell_cap: numOrNull(matrix.cell_cap),
        rows: Array.isArray(matrix.rows) ? matrix.rows.map(pickMatrixRow) : [],
      },
      saa: pickWeights(plan.saa),
      taa_raw: pickWeights(plan.taa_raw),
      taa_neutral: pickWeights(plan.taa_neutral),
      target: pickWeights(plan.target),
      deltas: pickWeights(plan.deltas),
      rel_delta: pickWeights(plan.rel_delta),
      constraints: {
        cap: numOrNull(constraints.cap),
        rel_cap: numOrNull(constraints.rel_cap),
        invariant: numOrNull(constraints.invariant),
        budget_neutral: strOrNull(constraints.budget_neutral),
        iterations: numOrNull(constraints.iterations),
        clamped: strArray(constraints.clamped),
        clamped_rel: strArray(constraints.clamped_rel),
        scale_factor: numOrNull(constraints.scale_factor),
      },
      band: {
        trigger_pp: numOrNull(band.trigger_pp),
        destination_pp: numOrNull(band.destination_pp),
        hit: strArray(band.hit),
        status: strOrNull(band.status),
      },
      turnover: {
        est_annual_pct: numOrNull(turnover.est_annual_pct),
        limit_pct: numOrNull(turnover.limit_pct),
        alarm: boolOrNull(turnover.alarm),
      },
      diagnostics: {
        max_abs_delta: numOrNull(diagnostics.max_abs_delta),
        max_abs_rel_delta: numOrNull(diagnostics.max_abs_rel_delta),
        corr_us_eq_us_sec: numOrNull(diagnostics.corr_us_eq_us_sec),
        corr_window: strOrNull(diagnostics.corr_window),
      },
      run_hash: strOrNull(plan.run_hash),
      idempotency_key: strOrNull(plan.idempotency_key),
      degraded: plan.degraded === true,
      degraded_reasons: strArray(plan.degraded_reasons),
    };
  } catch {
    return null; // fail-open：畸形产物不得让 API 抛错
  }
}
