// cycle_forecast.v1 白名单裁剪与读时校验（纯函数，无 Next 依赖，便于单测）
// 红线：只返回 SPEC §5 白名单字段；不返回输入绝对路径/source_digest/调试字段；
//      direction 恒 null；前端零重算（months_remaining/status 由引擎写入，页面另显 as_of_month）；
//      产物缺失/schema 不符 → not_ready（API 态，不落盘）；run_hash 不一致 / 超 180 天 → stale

import { ALLOC_CLASSES } from './cycle-allocation';

export const FORECAST_SOURCE = '40-周期神经网络系统/cycle_forecast.json';

export const FORECAST_SCHEMA = 'cycle_forecast.v1';

/** SPEC §5：允许返回的顶层字段（顺序无关，用于测试比对） */
export const FORECAST_ALLOWED_KEYS = [
  'schema',
  'engine_version',
  'rule_set_version',
  'generated_at',
  'as_of_quarter',
  'as_of_month',
  'data_cutoff',
  'status',
  'not_a_forecast',
  'degraded',
  'stale_inputs',
  'stale_reasons',
  'capability',
  'phases',
  'nesting',
  'clock',
  'windows',
  'preregistered_available',
  'asset_map',
  'gaps',
  'rules',
  'allocation',
  'disclaimer',
] as const;

/** SPEC §7 固定免责块（页面与测试共用同一文案） */
export const FORECAST_DISCLAIMER_TEXT =
  '本页为周期定位与规则化参考，不含方向判断、价格目标或交易指令；窗口为历史典型区间，不是拐点预测。';

/** 产物最长有效期（天）；超期即 stale:artifact_expired */
export const FORECAST_MAX_AGE_DAYS = 180;

export const WINDOW_STATUS_LABEL: Record<string, string> = {
  scheduled: '未开始',
  open: '进行中',
  expired: '已过期',
  pending: '待定',
  hit: '命中',
  miss: '未命中',
  not_scored: '未评分',
};

export const WINDOW_KIND_LABEL: Record<string, string> = {
  phase_calendar: '日历',
  duration_window: '持续期',
  historical_cluster: '历史聚类',
  preregistered: '预注册',
};

export const FORECAST_CYCLE_LABEL: Record<string, string> = {
  kondratieff: '康波',
  kuznets: '库兹涅茨',
  juglar: '朱格拉',
  kitchin: '基钦',
  halving: '减半（分支）',
};

export const PHASE_LABEL: Record<string, string> = {
  recovery: '回升',
  prosperity: '繁荣',
  recession: '衰退',
  depression: '萧条',
  expansion: '扩张',
  contraction: '收缩',
  active_restock: '主动补库',
  passive_restock: '被动补库',
  active_destock: '主动去库',
  passive_destock: '被动去库',
  stagflation: '滞胀',
  reflation: '再通胀',
};

export interface ForecastCapability {
  phase_position: string | null;
  nesting: string | null;
  clock: string | null;
  modified_merrill: string | null;
  window: string | null;
  preregistered_window: string | null;
  point_turn: string | null;
  asset_map: string | null;
  allocation: string | null;
  direction_vote: string | null;
}

export interface ForecastPhase {
  cycle: string | null;
  phase: string | null;
  phase_from: string | null;
  phase_to: string | null;
  phase_since: string | null;
  turning_point: string | null;
  as_of_period: string | null;
  data_lag_months: number | null;
  method: string | null;
  mode: string | null;
  confidence: string | null;
  disputed: boolean | null;
  evidence_level: string | null;
  counts_weight: boolean | null;
  /** 恒 null，永不表示方向 */
  direction: null;
  source: string | null;
}

export interface ForecastWindow {
  id: string | null;
  kind: string | null;
  cycle: string | null;
  phase: string | null;
  from: string | null;
  to: string | null;
  unit: string | null;
  granularity: string | null;
  horizon_months: number | null;
  months_remaining: number | null;
  asset_classes: string[];
  asset_class_origin: string | null;
  basis: string | null;
  method_source: string | null;
  inferred_by_us: boolean | null;
  evidence_level: string | null;
  confidence: string | null;
  disputed: boolean | null;
  counts_weight: boolean | null;
  window_quality: string | null;
  status: string | null;
  judge: string | null;
  note: string | null;
  citation: string | null;
  offset_days: number[] | null;
  /** SPEC-63 §4.2 转折时点（日期唯一出口）；null = 未组装/不可用，不补造 */
  point_est: string | null;
  ci50: string[] | null;
  ci90: string[] | null;
  p_turn_in_12m: number | null;
  prediction_tier: string | null;
  prediction_status: string | null;
  prediction_ref: string | null;
  prediction_tier_reason: string | null;
  prediction_n_durations: number | null;
  prediction_metrics: ForecastPredictionMetrics | null;
  prediction_disagreement: ForecastPredictionDisagreement | null;
  quarter_table: ForecastQuarterRow[];
}

/** 回测指标（引擎写入，前端只渲染） */
export interface ForecastPredictionMetrics {
  coverage_50: number | null;
  coverage_90: number | null;
  brier_skill: number | null;
  mae_months: number | null;
  n_episodes: number | null;
  n_month_obs: number | null;
  evaluated_at: string | null;
}

/** 三口径分歧（KM / 圆周残余 / 三跑相位起点跨度），单位月 */
export interface ForecastPredictionDisagreement {
  variants: Record<string, number>;
  disagreement_months: number | null;
  threshold_ratio: number | null;
}

export interface ForecastQuarterRow {
  quarter: string | null;
  p_turn: number | null;
  cum_p_turn: number | null;
}

export const PREDICTION_TIER_LABEL: Record<string, string> = {
  validated: '已验证',
  experimental: '未验证',
  insufficient: '未达标',
};

export const PREDICTION_STATUS_LABEL: Record<string, string> = {
  scheduled: '已排期',
  pending_confirmation: '待确认',
  consistency_violation: '区间越界·已夹值',
  unavailable: '不可用',
};

export const PREDICTION_TIER_REASON_LABEL: Record<string, string> = {
  backtest_not_run: '回测未跑（上限「未验证」）',
  backtest_meets_validated: '回测达 validated 门槛',
  backtest_meets_experimental: '回测达 experimental 门槛',
  episode_count_caps_at_experimental: 'episode 数 < 8，最高只能「未验证」',
  coverage_50_out_of_band: '50% 区间覆盖率不在 0.30–0.70',
  coverage_90_out_of_band: '90% 区间覆盖率不在 0.70–0.99',
  brier_skill_negative: '12 月转折概率 Brier skill < 0（劣于基率）',
  backtest_below_threshold: '回测未过 experimental 门槛',
  no_scored_observations: '无可评分观测',
};

export interface ForecastNesting {
  ratio: string | null;
  implied_cycle_years: Record<string, number>;
  violations: Array<{
    layer: string | null;
    mean_cycle_years: number | null;
    expected_cycle_years: number | null;
    deviation_pct: number | null;
  }>;
  consistent: boolean | null;
  note: string | null;
  constraint_tier: string | null;
  ratio_verdict: string | null;
  dominance_by_horizon: {
    '1y': string | null;
    '3y': string | null;
    '10y': string | null;
    '30y': string | null;
  };
  status: string | null;
}

export interface ForecastClock {
  merrill: {
    quadrant: string | null;
    method: string | null;
    proxy: boolean | null;
    dual_run_agree: boolean | null;
    as_of: string | null;
  } | null;
  phase_tag: {
    tier: string | null;
    source_cycle: string | null;
    source_phase: string | null;
    effect: string | null;
  } | null;
  modified_merrill: {
    status: string | null;
    implemented_as: string | null;
    reason: string | null;
    missing_evidence: string | null;
  } | null;
}

export interface ForecastAssetMap {
  cycle: string | null;
  phase: string | null;
  asset: string | null;
  label: string | null;
  claim: string | null;
  claim_origin: string | null;
  class_mapping_origin: string | null;
  evidence_level: string | null;
  apply_scope: string | null;
  source_ref: string | null;
}

export interface ForecastGap {
  item: string | null;
  status: string | null;
  impact: string | null;
}

export interface ForecastRules {
  version: string | null;
  effective: string[];
  unresolved: string[];
  rejected: string[];
  not_triggered: string[];
  gap_only: string[];
}

export interface ForecastAllocation {
  status: string | null;
  as_of_quarter: string | null;
  saa_version: string | null;
  params_version: string | null;
  method: string | null;
  prior_level: string | null;
  literature_evidence: string | null;
  source_generated_at: string | null;
  /** 签署闸门：null = 未签署（仅标签提示，不改精度） */
  acknowledged_by: string | null;
  acknowledged_at: string | null;
  /** 相对偏离（target/saa − 1），比率不带 % */
  rel_delta: Record<string, number | null> | null;
  saa: Record<string, number> | null;
  target: Record<string, number> | null;
  deltas: Record<string, number> | null;
  constraints: {
    cap: number | null;
    rel_cap: number | null;
    clamped: string[];
    clamped_rel: string[];
  };
  band: { trigger_pp: number | null; destination_pp: number | null; hit: string[]; status: string | null };
  turnover: { est_annual_pct: number | null; limit_pct: number | null; alarm: boolean | null };
  kondratieff_constraint: null;
  kondratieff_constraint_status: string | null;
  run_hash: string | null;
  idempotency_key: string | null;
}

export interface CycleForecastView {
  schema: string;
  engine_version: string | null;
  rule_set_version: string | null;
  generated_at: string | null;
  as_of_quarter: string | null;
  as_of_month: string | null;
  data_cutoff: string | null;
  status: string;
  not_a_forecast: boolean;
  degraded: string[];
  stale_inputs: string[];
  stale_reasons: string[];
  capability: ForecastCapability;
  phases: ForecastPhase[];
  nesting: ForecastNesting;
  clock: ForecastClock;
  windows: ForecastWindow[];
  preregistered_available: boolean | null;
  asset_map: ForecastAssetMap[];
  gaps: ForecastGap[];
  rules: ForecastRules;
  allocation: ForecastAllocation;
  disclaimer: string | null;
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

function numArray(v: unknown): number[] | null {
  if (!Array.isArray(v)) return null;
  const out = v.filter((x): x is number => typeof x === 'number' && Number.isFinite(x));
  return out.length === v.length ? out : null;
}

/** 缺失保持 null（灰显），不折叠成空数组，避免「有但为空」与「没有」混淆 */
function strArrayOrNull(v: unknown): string[] | null {
  if (!Array.isArray(v)) return null;
  const out = v.filter((x): x is string => typeof x === 'string');
  return out.length > 0 ? out : null;
}

/** 8 类权重齐全才返回（缺一即视为不完整，不补 0） */
function pickWeights(v: unknown): Record<string, number> | null {
  const raw = asRecord(v);
  if (!Object.keys(raw).length) return null;
  const out: Record<string, number> = {};
  for (const cls of ALLOC_CLASSES) {
    const value = raw[cls];
    if (typeof value !== 'number' || !Number.isFinite(value)) return null;
    out[cls] = value;
  }
  return out;
}

function pickCapability(v: unknown): ForecastCapability {
  const c = asRecord(v);
  return {
    phase_position: strOrNull(c.phase_position),
    nesting: strOrNull(c.nesting),
    clock: strOrNull(c.clock),
    modified_merrill: strOrNull(c.modified_merrill),
    window: strOrNull(c.window),
    preregistered_window: strOrNull(c.preregistered_window),
    point_turn: strOrNull(c.point_turn),
    asset_map: strOrNull(c.asset_map),
    allocation: strOrNull(c.allocation),
    direction_vote: strOrNull(c.direction_vote),
  };
}

/** 允许单类缺失的相对偏离映射（缺一不视为整体缺失，缺失位为 null） */
function pickNullableMap(v: unknown): Record<string, number | null> | null {
  if (!v || typeof v !== 'object') return null;
  const raw = v as Record<string, unknown>;
  const out: Record<string, number | null> = {};
  for (const cls of ALLOC_CLASSES) {
    const value = raw[cls];
    out[cls] = typeof value === 'number' && Number.isFinite(value) ? value : null;
  }
  return out;
}

function pickPhase(v: unknown): ForecastPhase {
  const p = asRecord(v);
  return {
    cycle: strOrNull(p.cycle),
    phase: strOrNull(p.phase),
    phase_from: strOrNull(p.phase_from),
    phase_to: strOrNull(p.phase_to),
    phase_since: strOrNull(p.phase_since),
    turning_point: strOrNull(p.turning_point),
    as_of_period: strOrNull(p.as_of_period),
    data_lag_months: numOrNull(p.data_lag_months),
    method: strOrNull(p.method),
    mode: strOrNull(p.mode),
    confidence: strOrNull(p.confidence),
    disputed: boolOrNull(p.disputed),
    evidence_level: strOrNull(p.evidence_level),
    counts_weight: boolOrNull(p.counts_weight),
    direction: null, // 红线：恒 null，永不透传方向量
    source: strOrNull(p.source),
  };
}

function pickWindow(v: unknown): ForecastWindow {
  const w = asRecord(v);
  return {
    id: strOrNull(w.id),
    kind: strOrNull(w.kind),
    cycle: strOrNull(w.cycle),
    phase: strOrNull(w.phase),
    from: strOrNull(w.from),
    to: strOrNull(w.to),
    unit: strOrNull(w.unit),
    granularity: strOrNull(w.granularity),
    horizon_months: numOrNull(w.horizon_months),
    months_remaining: numOrNull(w.months_remaining),
    asset_classes: strArray(w.asset_classes),
    asset_class_origin: strOrNull(w.asset_class_origin),
    basis: strOrNull(w.basis),
    method_source: strOrNull(w.method_source),
    inferred_by_us: boolOrNull(w.inferred_by_us),
    evidence_level: strOrNull(w.evidence_level),
    confidence: strOrNull(w.confidence),
    disputed: boolOrNull(w.disputed),
    counts_weight: boolOrNull(w.counts_weight),
    window_quality: strOrNull(w.window_quality),
    status: strOrNull(w.status),
    judge: strOrNull(w.judge),
    note: strOrNull(w.note),
    citation: strOrNull(w.citation),
    offset_days: numArray(w.offset_days),
    point_est: strOrNull(w.point_est),
    ci50: strArrayOrNull(w.ci50),
    ci90: strArrayOrNull(w.ci90),
    p_turn_in_12m: numOrNull(w.p_turn_in_12m),
    prediction_tier: strOrNull(w.prediction_tier),
    prediction_status: strOrNull(w.prediction_status),
    prediction_ref: strOrNull(w.prediction_ref),
    prediction_tier_reason: strOrNull(w.prediction_tier_reason),
    prediction_n_durations: numOrNull(w.prediction_n_durations),
    prediction_metrics: pickPredictionMetrics(w.prediction_metrics),
    prediction_disagreement: pickPredictionDisagreement(w.prediction_disagreement),
    quarter_table: Array.isArray(w.quarter_table)
      ? w.quarter_table.map((item) => {
          const row = asRecord(item);
          return {
            quarter: strOrNull(row.quarter),
            p_turn: numOrNull(row.p_turn),
            cum_p_turn: numOrNull(row.cum_p_turn),
          };
        })
      : [],
  };
}

function pickPredictionMetrics(v: unknown): ForecastPredictionMetrics | null {
  if (v === null || v === undefined || typeof v !== 'object') return null;
  const m = asRecord(v);
  return {
    coverage_50: numOrNull(m.coverage_50),
    coverage_90: numOrNull(m.coverage_90),
    brier_skill: numOrNull(m.brier_skill),
    mae_months: numOrNull(m.mae_months),
    n_episodes: numOrNull(m.n_episodes),
    n_month_obs: numOrNull(m.n_month_obs),
    evaluated_at: strOrNull(m.evaluated_at),
  };
}

function pickPredictionDisagreement(v: unknown): ForecastPredictionDisagreement | null {
  if (v === null || v === undefined || typeof v !== 'object') return null;
  const d = asRecord(v);
  const rawVariants = asRecord(d.variants);
  const variants: Record<string, number> = {};
  for (const [key, value] of Object.entries(rawVariants)) {
    if (typeof value === 'number' && Number.isFinite(value)) variants[key] = value;
  }
  return {
    variants,
    disagreement_months: numOrNull(d.disagreement_months),
    threshold_ratio: numOrNull(d.threshold_ratio),
  };
}

function pickNesting(v: unknown): ForecastNesting {
  const n = asRecord(v);
  const impliedRaw = asRecord(n.implied_cycle_years);
  const implied: Record<string, number> = {};
  for (const [key, value] of Object.entries(impliedRaw)) {
    if (typeof value === 'number' && Number.isFinite(value)) implied[key] = value;
  }
  const dom = asRecord(n.dominance_by_horizon);
  return {
    ratio: strOrNull(n.ratio),
    implied_cycle_years: implied,
    violations: Array.isArray(n.violations)
      ? n.violations.map((item) => {
          const row = asRecord(item);
          return {
            layer: strOrNull(row.layer),
            mean_cycle_years: numOrNull(row.mean_cycle_years),
            expected_cycle_years: numOrNull(row.expected_cycle_years),
            deviation_pct: numOrNull(row.deviation_pct),
          };
        })
      : [],
    consistent: boolOrNull(n.consistent),
    note: strOrNull(n.note),
    constraint_tier: strOrNull(n.constraint_tier),
    ratio_verdict: strOrNull(n.ratio_verdict),
    dominance_by_horizon: {
      '1y': strOrNull(dom['1y']),
      '3y': strOrNull(dom['3y']),
      '10y': strOrNull(dom['10y']),
      '30y': strOrNull(dom['30y']),
    },
    status: strOrNull(n.status),
  };
}

function pickClock(v: unknown): ForecastClock {
  const c = asRecord(v);
  const merrill = c.merrill === null || c.merrill === undefined ? null : asRecord(c.merrill);
  const phaseTag = c.phase_tag === null || c.phase_tag === undefined ? null : asRecord(c.phase_tag);
  const modified =
    c.modified_merrill === null || c.modified_merrill === undefined ? null : asRecord(c.modified_merrill);
  return {
    merrill: merrill
      ? {
          quadrant: strOrNull(merrill.quadrant),
          method: strOrNull(merrill.method),
          proxy: boolOrNull(merrill.proxy),
          dual_run_agree: boolOrNull(merrill.dual_run_agree),
          as_of: strOrNull(merrill.as_of),
        }
      : null,
    phase_tag: phaseTag
      ? {
          tier: strOrNull(phaseTag.tier),
          source_cycle: strOrNull(phaseTag.source_cycle),
          source_phase: strOrNull(phaseTag.source_phase),
          effect: strOrNull(phaseTag.effect),
        }
      : null,
    modified_merrill: modified
      ? {
          status: strOrNull(modified.status),
          implemented_as: strOrNull(modified.implemented_as),
          reason: strOrNull(modified.reason),
          missing_evidence: strOrNull(modified.missing_evidence),
        }
      : null,
  };
}

function pickAssetMap(v: unknown): ForecastAssetMap {
  const a = asRecord(v);
  return {
    cycle: strOrNull(a.cycle),
    phase: strOrNull(a.phase),
    asset: strOrNull(a.asset),
    label: strOrNull(a.label),
    claim: strOrNull(a.claim),
    claim_origin: strOrNull(a.claim_origin),
    class_mapping_origin: strOrNull(a.class_mapping_origin),
    evidence_level: strOrNull(a.evidence_level),
    apply_scope: strOrNull(a.apply_scope),
    source_ref: strOrNull(a.source_ref),
  };
}

function pickGap(v: unknown): ForecastGap {
  const g = asRecord(v);
  return {
    item: strOrNull(g.item),
    status: strOrNull(g.status),
    impact: strOrNull(g.impact),
  };
}

function pickRules(v: unknown): ForecastRules {
  const r = asRecord(v);
  return {
    version: strOrNull(r.version),
    effective: strArray(r.effective),
    unresolved: strArray(r.unresolved),
    rejected: strArray(r.rejected),
    not_triggered: strArray(r.not_triggered),
    gap_only: strArray(r.gap_only),
  };
}

function pickAllocation(v: unknown): ForecastAllocation {
  const a = asRecord(v);
  const constraints = asRecord(a.constraints);
  const band = asRecord(a.band);
  const turnover = asRecord(a.turnover);
  return {
    status: strOrNull(a.status),
    as_of_quarter: strOrNull(a.as_of_quarter),
    saa_version: strOrNull(a.saa_version),
    params_version: strOrNull(a.params_version),
    method: strOrNull(a.method),
    prior_level: strOrNull(a.prior_level),
    literature_evidence: strOrNull(a.literature_evidence),
    source_generated_at: strOrNull(a.source_generated_at),
    acknowledged_by: strOrNull(a.acknowledged_by),
    acknowledged_at: strOrNull(a.acknowledged_at),
    rel_delta: pickNullableMap(a.rel_delta),
    saa: pickWeights(a.saa),
    target: pickWeights(a.target),
    deltas: pickWeights(a.deltas),
    constraints: {
      cap: numOrNull(constraints.cap),
      rel_cap: numOrNull(constraints.rel_cap),
      clamped: strArray(constraints.clamped),
      clamped_rel: strArray(constraints.clamped_rel),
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
    kondratieff_constraint: null,
    kondratieff_constraint_status: strOrNull(a.kondratieff_constraint_status),
    run_hash: strOrNull(a.run_hash),
    idempotency_key: strOrNull(a.idempotency_key),
  };
}

/** 白名单裁剪：schema 必须为 cycle_forecast.v1，否则返回 null（→ API not_ready） */
export function pickForecast(raw: unknown): CycleForecastView | null {
  try {
    const f = asRecord(raw);
    if (f.schema !== FORECAST_SCHEMA) return null;
    return {
      schema: FORECAST_SCHEMA,
      engine_version: strOrNull(f.engine_version),
      rule_set_version: strOrNull(f.rule_set_version),
      generated_at: strOrNull(f.generated_at),
      as_of_quarter: strOrNull(f.as_of_quarter),
      as_of_month: strOrNull(f.as_of_month),
      data_cutoff: strOrNull(f.data_cutoff),
      status: strOrNull(f.status) ?? 'ok',
      not_a_forecast: f.not_a_forecast === true,
      degraded: strArray(f.degraded),
      stale_inputs: strArray(f.stale_inputs),
      stale_reasons: strArray(f.stale_reasons),
      capability: pickCapability(f.capability),
      phases: Array.isArray(f.phases) ? f.phases.map(pickPhase) : [],
      nesting: pickNesting(f.nesting),
      clock: pickClock(f.clock),
      windows: Array.isArray(f.windows) ? f.windows.map(pickWindow) : [],
      preregistered_available: boolOrNull(f.preregistered_available),
      asset_map: Array.isArray(f.asset_map) ? f.asset_map.map(pickAssetMap) : [],
      gaps: Array.isArray(f.gaps) ? f.gaps.map(pickGap) : [],
      rules: pickRules(f.rules),
      allocation: pickAllocation(f.allocation),
      disclaimer: strOrNull(f.disclaimer),
    };
  } catch {
    return null; // fail-open：畸形产物不得让 API 抛错
  }
}

/** generated_at 超 180 天（或不可解析）→ 视为过期 */
export function isForecastExpired(generatedAt: string | null, now: Date = new Date()): boolean {
  if (!generatedAt) return true;
  const ts = Date.parse(generatedAt);
  if (!Number.isFinite(ts)) return true;
  const ageDays = (now.getTime() - ts) / 86_400_000;
  return ageDays > FORECAST_MAX_AGE_DAYS;
}

/**
 * 读时校验：run_hash 与当前 allocation_plan.json 比对 + 180 天有效期。
 * 不等/超期 → status="stale"，stale_reasons 追加原因码；不修改数值字段。
 */
export function applyReadTimeChecks(
  view: CycleForecastView,
  allocationRunHash: string | null,
  now: Date = new Date(),
): CycleForecastView {
  const reasons = new Set(view.stale_reasons);
  if (allocationRunHash && view.allocation.run_hash && allocationRunHash !== view.allocation.run_hash) {
    reasons.add('allocation_hash_mismatch');
  }
  if (isForecastExpired(view.generated_at, now)) reasons.add('artifact_expired');
  const stale_reasons = [...reasons];
  return {
    ...view,
    status: stale_reasons.length > 0 ? 'stale' : view.status,
    stale_reasons,
  };
}

/** 可消费性判定（SPEC §5） */
export function usableForEngineContext(view: CycleForecastView): boolean {
  return view.status === 'ok' && view.stale_reasons.length === 0 && view.stale_inputs.length === 0;
}

export interface ArtifactReadLike {
  ok: boolean;
  data?: unknown;
  error?: string;
  modified_at?: string;
}

export interface ForecastApiBody {
  success: boolean;
  degraded: boolean;
  status: string;
  usable_for_engine_context?: boolean;
  source: string;
  reason?: string;
  hint?: string;
  modified_at?: string | null;
  allocation_modified_at?: string | null;
  data?: CycleForecastView;
}

/**
 * API 响应组装（纯函数）：产物缺失/schema 不符 → not_ready；hash 不一致/超期 → stale。
 * 缺失时 data 不返回任何数值，前端不得回退旧值或补造。
 */
export function buildForecastResponse(
  forecastRead: ArtifactReadLike,
  allocationRead: ArtifactReadLike,
  now: Date = new Date(),
): ForecastApiBody {
  if (!forecastRead.ok) {
    return {
      success: false,
      degraded: true,
      status: 'not_ready',
      source: FORECAST_SOURCE,
      reason: forecastRead.error ?? 'artifact unreadable',
      hint: '需先跑 40/scripts/cycle_forecast.py --write 生成季度产物；缺失时前端灰显，不补造相位/窗口/配比',
    };
  }

  const view = pickForecast(forecastRead.data);
  if (!view) {
    return {
      success: false,
      degraded: true,
      status: 'not_ready',
      source: FORECAST_SOURCE,
      reason: 'artifact schema mismatch',
      hint: `产物 schema 必须为 ${FORECAST_SCHEMA}；不兼容时不回退旧值`,
    };
  }

  const allocRaw = asRecord(allocationRead.ok ? allocationRead.data : null);
  const allocHash = strOrNull(allocRaw.run_hash);
  const checked = applyReadTimeChecks(view, allocHash, now);

  return {
    success: true,
    degraded: checked.status !== 'ok' || checked.degraded.length > 0,
    status: checked.status,
    usable_for_engine_context: usableForEngineContext(checked),
    source: FORECAST_SOURCE,
    modified_at: forecastRead.modified_at ?? null,
    allocation_modified_at: allocationRead.modified_at ?? null,
    data: checked,
  };
}
