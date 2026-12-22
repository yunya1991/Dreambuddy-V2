// cycle_predict.json#analog_assets / allocation_tilt 白名单裁剪（纯函数，无 Next 依赖，便于单测）
// 红线（SPEC-64 §6-bis）：
//  ① grade_analog 的 V5 回测 verdict=no_edge（hit_rate 63.41% == always_long，edge 0，IC 0.027）
//     → 只作「历史比较描述」，禁止作为配置信号，禁止与档位并列成建议；
//  ② 只透传相对基准的 pp 偏离，不含绝对仓位/买卖动作/目标价；
//  ③ 缺失即 null，禁止补造；前端零重算（不做任何比例换算）。

export const ANALOG_SOURCE = '40-周期神经网络系统/cycle_predict.json';
export const ANALOG_BACKTEST_SOURCE = '40-周期神经网络系统/cycle_analog_backtest.json';

export const ANALOG_DISCLAIMER_TEXT =
  '案例类比为历史相似性描述，非因果预测、非交易指令；档位表示相对基准的倾斜程度，不含绝对仓位；相位口径以引擎实测为准。';

/** 强度档位来自 40/scripts/cycle_score_core.py#strength_grade */
export const ANALOG_GRADE_LABEL: Record<string, string> = {
  '-2': '减配',
  '-1': '偏减',
  '0': '维持',
  '1': '偏增',
  '2': '增配',
};

export const ANALOG_LABEL_TONE: Record<string, string> = {
  强: 'border-emerald-500/45 bg-emerald-500/10 text-emerald-300',
  中: 'border-amber-500/45 bg-amber-500/10 text-amber-300',
  弱: 'border-slate-700 bg-slate-800/40 text-slate-400',
  负: 'border-rose-500/45 bg-rose-500/10 text-rose-300',
  无方向: 'border-slate-700 bg-slate-800/40 text-slate-500',
};

/** 无方向/降级原因（口径照抄 strength_grade 判据，不新增阈值） */
export const ANALOG_REASON_LABEL: Record<string, string> = {
  strong: '≥1.0σ 且胜率≥70%',
  mid: '≥0.3σ 且胜率≥55%',
  negative: '≤−1.0σ 且胜率≤30%',
  weak: '未达中档（弱）',
  n_eff_lt_5: '有效样本 <5',
  signal_below_half_sigma: '|预测| <0.5σ 噪声带',
  no_proxy: '无代理序列',
  metadata_unavailable: '元数据缺失',
};

/** 合成原因来自 cycle_predict.py#compose_grade */
export const ANALOG_COMPOSE_LABEL: Record<string, string> = {
  dual_confirmed: '相位 × 类比双确认',
  signal_conflict: '相位与类比反向 → 归零',
  single_signal_missing: '单侧信号缺失 → 归零',
  phase_weight_unavailable: '相位权重不可用 → 归零',
};

export const ANALOG_TIER_LABEL: Record<string, string> = {
  experimental: '未验证',
  insufficient: '样本不足',
  validated: '已验证',
};

export const SYNTHESIS_MODE_LABEL: Record<string, string> = {
  phase_pool_only: '仅相位池相似度',
  multi_dim: '多维相似度',
};

const DIM_LABEL: Record<string, string> = {
  cycle: '周期位置',
  fund: '基本面',
  tech: '技术图表',
  senti: '情绪与资金',
  macro: '美联储与宏观',
};

export const ANALOG_DIM_ORDER = ['cycle', 'fund', 'tech', 'senti', 'macro'] as const;
export const SIM_PART_ORDER = ['dims', 'phase_ring', 'dir_strength', 'cycle_gap'] as const;

export const SIM_PART_LABEL: Record<string, string> = {
  dims: '五维强度接近度',
  phase_ring: '环形相位接近度',
  dir_strength: '方向强度接近度',
  cycle_gap: '完整周期数距离',
};

export const SIM_PART_WEIGHT: Record<string, number> = {
  dims: 0.7,
  phase_ring: 0.15,
  dir_strength: 0.1,
  cycle_gap: 0.05,
};

function asRecord(v: unknown): Record<string, unknown> {
  return v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : {};
}

function numOrNull(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
}

function strOrNull(v: unknown): string | null {
  return typeof v === 'string' && v.length > 0 ? v : null;
}

function boolOrNull(v: unknown): boolean | null {
  return typeof v === 'boolean' ? v : null;
}

function strArray(v: unknown): string[] {
  return Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : [];
}

/** 定点小数（只用于消掉浮点尾差，不做业务截断） */
function round(v: number, digits: number): number {
  const f = 10 ** digits;
  return Math.round(v * f) / f;
}

export interface AnalogBand80 {
  q10: number | null;
  q90: number | null;
  interpretation: string | null;
}

export interface AnalogCaseLibrary {
  nCases: number | null;
  nRaw: number | null;
  horizonMonths: number | null;
  periodMonths: number | null;
  nowAgeMonths: number | null;
  dedupRule: string | null;
  excludedOppositeDirection: number | null;
  assetsWithoutProxy: string[];
  simBreakdown: Record<string, { mean: number | null; std: number | null }>;
  simVarianceOk: boolean | null;
}

export interface AnalogCase {
  t: string | null;
  sim: number | null;
  phase: string | null;
  simDetail: Record<string, number | null>;
  dims: Record<string, number | null>;
  fwdH6: Record<string, number | null>;
  retH6: number | null;
  selected: boolean | null;
}

export interface AnalogAssetRow {
  asset: string;
  /** allocation_tilt.tilt[] */
  action: string | null;
  grade: number | null;
  gradePhase: number | null;
  gradeAnalog: number | null;
  ppRange: [number, number] | null;
  tiltPp: number | null;
  composeReason: string | null;
  /** analog_assets.<asset> */
  label: string | null;
  reason: string | null;
  direction: string | null;
  n: number | null;
  nEff: number | null;
  predSelected: number | null;
  predEqual: number | null;
  predKernel: number | null;
  variantSelected: string | null;
  hUsed: number | null;
  wWin: number | null;
  poolEqualMedian: number | null;
  strengthAdjust: number | null;
  band80: AnalogBand80 | null;
  sigmaH: number | null;
  horizonMonths: number | null;
  singleSource: boolean | null;
  sampleMonths: string[];
  analogs: AnalogCase[];
  tier: string | null;
}

export interface AnalogSubset {
  label: string | null;
  n: number | null;
  nEff: number | null;
  pred: number | null;
  median: number | null;
  winRate: number | null;
  band80: [number, number] | null;
  bandWidth: number | null;
}

export interface AnalogLayerEffect {
  layer: string | null;
  strengthSource: string | null;
  currentStrength: number | null;
  tercile: string | null;
  subsetA: AnalogSubset;
  subsetB: AnalogSubset;
  constraintRatio: number | null;
  bandWidthRatio: number | null;
  authoredCoefficient: boolean | null;
  note: string | null;
}

export interface AnalogTimelineRow {
  quarter: string | null;
  rev: number | null;
  supersedesRev: number | null;
  phaseKey: string | null;
  composite: number | null;
  grades: Record<string, number | null>;
  actions: Record<string, string | null>;
  ppRange: Record<string, [number, number] | null>;
  tier: string | null;
  analogIncluded: boolean | null;
  note: string | null;
  writtenAt: string | null;
}

export interface AnalogForecastRow {
  quarter: string | null;
  offset: number | null;
  phase: string | null;
  phaseSwitched: boolean | null;
  pTurn: number | null;
  cumPTurn: number | null;
  composite: number | null;
  grades: Record<string, number | null>;
  actions: Record<string, string | null>;
  conditionalPp: Record<string, number | null>;
  note: string | null;
}

export interface AnalogForecast {
  horizonQuarters: number | null;
  baseQuarter: string | null;
  scenarioRule: string | null;
  rows: AnalogForecastRow[];
}

export interface AnalogTimeline {
  schema: string | null;
  asOfQuarter: string | null;
  paramsVersion: string | null;
  rows: AnalogTimelineRow[];
  forecast: AnalogForecast | null;
}

export interface AnalogCrossSectionItem {
  ticker: string | null;
  months: number | null;
  ret3m: number | null;
  ret6m: number | null;
  ret12m: number | null;
  tier: string | null;
  rank: number | null;
}

export interface AnalogCrossSection {
  pool: string | null;
  method: string | null;
  rankBy: string | null;
  n: number | null;
  nScored: number | null;
  note: string | null;
  items: AnalogCrossSectionItem[];
}

export interface AnalogFactorDim {
  key: string;
  label: string;
  score: number | null;
  coverageRatio: number | null;
}

export interface AnalogHCalibration {
  hUsed: number | null;
  hCalibrated: boolean | null;
  variantSelected: string | null;
  lockedReason: string | null;
  kernelAdmissible: boolean | null;
  cvMae: number | null;
  equalBaselineMae: number | null;
  nEffMedian: number | null;
  candidates: Array<{ h: number | null; foldsUsed: number | null; mae: number | null; nEffMedian: number | null }>;
}

export interface AnalogBacktest {
  spec: string | null;
  horizonMonths: number | null;
  holdoutFrom: string | null;
  nSamples: number | null;
  nDirectional: number | null;
  hitRate: number | null;
  alwaysLongRate: number | null;
  edgeOverAlwaysLong: number | null;
  maePred: number | null;
  maeZeroBaseline: number | null;
  spearmanIc: number | null;
  verdict: string | null;
  thresholds: Record<string, number | null>;
  conditions: Record<string, boolean | null>;
}

export interface AnalogTiltView {
  baseRef: string | null;
  baseAsOf: string | null;
  wEff: number | null;
  wEffReason: string | null;
  applied: boolean | null;
  composeRule: string | null;
  signalConflictRate: number | null;
  constraints: Record<string, number | string | null>;
  /** allocation_plan.json#target 基准配比（%），按资产直读；产物缺失 → 空对象 */
  baseWeights: Record<string, number | null>;
  /** 基准 + tilt_pp 的参考配比（%），服务端一次算好，前端不重算 */
  afterWeights: Record<string, number | null>;
  /** 基准合计（%） */
  baseTotal: number | null;
  /** 倾斜后合计（%） */
  afterTotal: number | null;
  /** 倾斜后 − 100（pp）；≠0 表示 tilt 未做预算中性投影，显示「未分配」 */
  unallocatedPp: number | null;
  /** 配比所属季度（allocation_plan.as_of_quarter） */
  baseQuarter: string | null;
}

export interface AnalogData {
  asOfMonth: string | null;
  dataCutoff: string | null;
  generatedAt: string | null;
  mode: string | null;
  status: string | null;
  similarityMode: string | null;
  /** 相位口径：引擎实测（predictions.kitchin） */
  phase: { cycle: string; phase: string | null; since: string | null; elapsedMonths: number | null };
  /** 案例库窗口（in_sample，禁止 holdout 泄漏）；来源 predictions.kitchin.episode_pool */
  caseWindow: { startYear: number | null; endYear: number | null };
  warnings: string[];
  dataGaps: string[];
  disclaimer: string | null;
  tilt: AnalogTiltView;
  assets: AnalogAssetRow[];
  caseLibrary: AnalogCaseLibrary;
  factors: {
    asOfMonth: string | null;
    dims: AnalogFactorDim[];
    weightsUsed: Record<string, number | null>;
    weightsRenormalized: boolean | null;
    composite: number | null;
    note: string | null;
  };
  hCalibration: AnalogHCalibration;
  layerEffect: AnalogLayerEffect[];
  timeline: AnalogTimeline | null;
  sectors: AnalogCrossSection;
  leaders: AnalogCrossSection;
  backtest: AnalogBacktest | null;
}

export interface AnalogApiBody {
  success: boolean;
  degraded: boolean;
  source: string;
  modified_at?: string | null;
  reason?: string | null;
  hint?: string | null;
  data?: AnalogData;
}

export interface ArtifactLike {
  ok: boolean;
  data?: unknown;
  modified_at?: string;
  error?: string;
}

function pickBand80(v: unknown): AnalogBand80 | null {
  const b = asRecord(v);
  if (Object.keys(b).length === 0) return null;
  return {
    q10: numOrNull(b.q10),
    q90: numOrNull(b.q90),
    interpretation: strOrNull(b.interpretation),
  };
}

function pickCase(raw: unknown): AnalogCase | null {
  const c = asRecord(raw);
  if (Object.keys(c).length === 0) return null;
  const detailRaw = asRecord(c.sim_detail);
  const simDetail: Record<string, number | null> = {};
  for (const key of SIM_PART_ORDER) simDetail[key] = numOrNull(detailRaw[key]);
  return {
    t: strOrNull(c.t),
    sim: numOrNull(c.sim),
    phase: strOrNull(c.phase),
    simDetail,
    dims: pickNumberMap(c.dims),
    fwdH6: pickNumberMap(c.fwd_h6),
    retH6: numOrNull(c.ret_h6),
    selected: boolOrNull(c.selected),
  };
}

function pickBand80Pair(v: unknown): [number, number] | null {
  if (!Array.isArray(v) || v.length !== 2) return null;
  const a = numOrNull(v[0]);
  const b = numOrNull(v[1]);
  return a === null || b === null ? null : [a, b];
}

function pickSubset(v: unknown): AnalogSubset {
  const s = asRecord(v);
  return {
    label: strOrNull(s.label),
    n: numOrNull(s.n),
    nEff: numOrNull(s.n_eff),
    pred: numOrNull(s.pred),
    median: numOrNull(s.median),
    winRate: numOrNull(s.win_rate),
    band80: pickBand80Pair(s.band80),
    bandWidth: numOrNull(s.band_width),
  };
}

export function pickLayerEffect(raw: unknown): AnalogLayerEffect[] {
  const list = Array.isArray(raw) ? raw : [];
  return list.map((item) => {
    const e = asRecord(item);
    return {
      layer: strOrNull(e.layer),
      strengthSource: strOrNull(e.strength_source),
      currentStrength: numOrNull(e.current_strength),
      tercile: strOrNull(e.tercile),
      subsetA: pickSubset(e.subset_A),
      subsetB: pickSubset(e.subset_B),
      constraintRatio: numOrNull(e.constraint_ratio),
      bandWidthRatio: numOrNull(e.band_width_ratio),
      authoredCoefficient: boolOrNull(e.authored_coefficient),
      note: strOrNull(e.note),
    };
  });
}

export function pickTimeline(raw: unknown): AnalogTimeline | null {
  const t = asRecord(raw);
  const rowsRaw = Array.isArray(t.rows) ? t.rows : [];
  const forecastRaw = asRecord(t.forecast);
  const forecastRowsRaw = Array.isArray(forecastRaw.rows) ? forecastRaw.rows : [];
  if (Object.keys(t).length === 0 || (rowsRaw.length === 0 && forecastRowsRaw.length === 0)) return null;
  const rows: AnalogTimelineRow[] = rowsRaw.map((item) => {
    const r = asRecord(item);
    const grades: Record<string, number | null> = {};
    for (const [k, v] of Object.entries(asRecord(r.grades))) grades[k] = numOrNull(v);
    const actions: Record<string, string | null> = {};
    for (const [k, v] of Object.entries(asRecord(r.actions))) actions[k] = strOrNull(v);
    const ppRange: Record<string, [number, number] | null> = {};
    for (const [k, v] of Object.entries(asRecord(r.pp_range))) ppRange[k] = pickBand80Pair(v);
    return {
      quarter: strOrNull(r.quarter),
      rev: numOrNull(r.rev),
      supersedesRev: numOrNull(r.supersedes_rev),
      phaseKey: strOrNull(r.phase_key),
      composite: numOrNull(r.composite),
      grades,
      actions,
      ppRange,
      tier: strOrNull(r.tier),
      analogIncluded: boolOrNull(r.analog_included),
      note: strOrNull(r.note),
      writtenAt: strOrNull(r.written_at),
    };
  });
  // 只保留每个季度 max(rev) 的行（禁止混用不同 rev）
  const latest = new Map<string, AnalogTimelineRow>();
  for (const row of rows) {
    const q = row.quarter ?? '';
    const prev = latest.get(q);
    if (!prev || (row.rev ?? 0) >= (prev.rev ?? 0)) latest.set(q, row);
  }
  return {
    schema: strOrNull(t.schema),
    asOfQuarter: strOrNull(t.as_of_quarter),
    paramsVersion: strOrNull(t.params_version),
    rows: [...latest.values()].sort((a, b) => String(a.quarter ?? '').localeCompare(String(b.quarter ?? ''))),
    forecast:
      forecastRowsRaw.length === 0
        ? null
        : {
            horizonQuarters: numOrNull(forecastRaw.horizon_quarters),
            baseQuarter: strOrNull(forecastRaw.base_quarter),
            scenarioRule: strOrNull(forecastRaw.scenario_rule),
            rows: forecastRowsRaw.map((item) => {
              const r = asRecord(item);
              const conditionalPp: Record<string, number | null> = {};
              for (const [k, v] of Object.entries(asRecord(r.conditional_pp))) conditionalPp[k] = numOrNull(v);
              const grades: Record<string, number | null> = {};
              for (const [k, v] of Object.entries(asRecord(r.grades))) grades[k] = numOrNull(v);
              const actions: Record<string, string | null> = {};
              for (const [k, v] of Object.entries(asRecord(r.actions))) actions[k] = strOrNull(v);
              return {
                quarter: strOrNull(r.quarter),
                offset: numOrNull(r.offset),
                phase: strOrNull(r.phase),
                phaseSwitched: boolOrNull(r.phase_switched),
                pTurn: numOrNull(r.p_turn),
                cumPTurn: numOrNull(r.cum_p_turn),
                composite: numOrNull(r.composite),
                grades,
                actions,
                conditionalPp,
                note: strOrNull(r.note),
              };
            }),
          },
  };
}

function pickRow(tilt: Record<string, unknown>, analog: Record<string, unknown>, asset: string): AnalogAssetRow {
  const pp = Array.isArray(tilt.pp_range) ? tilt.pp_range : null;
  const ppRange: [number, number] | null =
    pp && pp.length === 2 && numOrNull(pp[0]) !== null && numOrNull(pp[1]) !== null
      ? [pp[0] as number, pp[1] as number]
      : null;
  return {
    asset,
    action: strOrNull(tilt.action),
    grade: numOrNull(tilt.grade),
    gradePhase: numOrNull(tilt.grade_phase),
    gradeAnalog: numOrNull(tilt.grade_analog),
    ppRange,
    tiltPp: numOrNull(tilt.tilt_pp),
    composeReason: strOrNull(tilt.compose_reason),
    label: strOrNull(analog.label),
    reason: strOrNull(analog.reason),
    direction: strOrNull(analog.direction),
    n: numOrNull(analog.n),
    nEff: numOrNull(analog.n_eff),
    predSelected: numOrNull(analog.pred_selected),
    predEqual: numOrNull(analog.pred_equal),
    predKernel: numOrNull(analog.pred_kernel),
    variantSelected: strOrNull(analog.variant_selected),
    hUsed: numOrNull(analog.h_used),
    wWin: numOrNull(analog.w_win),
    poolEqualMedian: numOrNull(analog.pool_equal_median),
    strengthAdjust: numOrNull(analog.strength_adjust),
    band80: pickBand80(analog.band80),
    sigmaH: numOrNull(analog.sigma_h),
    horizonMonths: numOrNull(analog.horizon_months),
    singleSource: boolOrNull(analog.single_source),
    sampleMonths: strArray(analog.sample_months),
    analogs: (Array.isArray(analog.analogs) ? analog.analogs : [])
      .map(pickCase)
      .filter((c): c is AnalogCase => c !== null),
    tier: strOrNull(analog.tier) ?? strOrNull(tilt.tier),
  };
}

function pickCaseLibrary(v: unknown): AnalogCaseLibrary {
  const c = asRecord(v);
  const breakdownRaw = asRecord(c.sim_breakdown);
  const simBreakdown: Record<string, { mean: number | null; std: number | null }> = {};
  for (const key of SIM_PART_ORDER) {
    const part = asRecord(breakdownRaw[key]);
    if (Object.keys(part).length === 0) continue;
    simBreakdown[key] = { mean: numOrNull(part.mean), std: numOrNull(part.std) };
  }
  return {
    nCases: numOrNull(c.n_cases),
    nRaw: numOrNull(c.n_raw),
    horizonMonths: numOrNull(c.horizon_months),
    periodMonths: numOrNull(c.period_months),
    nowAgeMonths: numOrNull(c.now_age_months),
    dedupRule: strOrNull(c.dedup_rule),
    excludedOppositeDirection: numOrNull(c.excluded_opposite_direction),
    assetsWithoutProxy: strArray(c.assets_without_proxy),
    simBreakdown,
    simVarianceOk: boolOrNull(c.sim_variance_ok),
  };
}

function pickCrossSection(v: unknown): AnalogCrossSection {
  const c = asRecord(v);
  const items = Array.isArray(c.items) ? c.items : [];
  return {
    pool: strOrNull(c.pool),
    method: strOrNull(c.method),
    rankBy: strOrNull(c.rank_by),
    n: numOrNull(c.n),
    nScored: numOrNull(c.n_scored),
    note: strOrNull(c.note),
    items: items.map((raw) => {
      const it = asRecord(raw);
      return {
        ticker: strOrNull(it.ticker),
        months: numOrNull(it.months),
        ret3m: numOrNull(it.ret_3m),
        ret6m: numOrNull(it.ret_6m),
        ret12m: numOrNull(it.ret_12m),
        tier: strOrNull(it.tier),
        rank: numOrNull(it.rank),
      };
    }),
  };
}

function pickHCalibration(v: unknown): AnalogHCalibration {
  const h = asRecord(v);
  const candidates = Array.isArray(h.candidates_evaluated) ? h.candidates_evaluated : [];
  return {
    hUsed: numOrNull(h.h_used),
    hCalibrated: boolOrNull(h.h_calibrated),
    variantSelected: strOrNull(h.variant_selected),
    lockedReason: strOrNull(h.locked_reason),
    kernelAdmissible: boolOrNull(h.kernel_admissible),
    cvMae: numOrNull(h.cv_mae),
    equalBaselineMae: numOrNull(h.equal_baseline_mae),
    nEffMedian: numOrNull(h.n_eff_median),
    candidates: candidates.map((raw) => {
      const c = asRecord(raw);
      return {
        h: numOrNull(c.h),
        foldsUsed: numOrNull(c.folds_used),
        mae: numOrNull(c.mae),
        nEffMedian: numOrNull(c.n_eff_median),
      };
    }),
  };
}

function pickNumberMap(v: unknown): Record<string, number | null> {
  const out: Record<string, number | null> = {};
  for (const [k, val] of Object.entries(asRecord(v))) out[k] = numOrNull(val);
  return out;
}

/** 回测产物（cycle_analog_backtest.json）：V5 无前视滚动回测 */
export function pickAnalogBacktest(raw: unknown): AnalogBacktest | null {
  const b = asRecord(raw);
  if (Object.keys(b).length === 0) return null;
  const thresholds = pickNumberMap(b.thresholds);
  const conditionsRaw = asRecord(b.conditions);
  const conditions: Record<string, boolean | null> = {};
  for (const [k, v] of Object.entries(conditionsRaw)) conditions[k] = boolOrNull(v);
  return {
    spec: strOrNull(b.spec),
    horizonMonths: numOrNull(b.horizon_months),
    holdoutFrom: strOrNull(b.holdout_from),
    nSamples: numOrNull(b.n_samples),
    nDirectional: numOrNull(b.n_directional),
    hitRate: numOrNull(b.hit_rate),
    alwaysLongRate: numOrNull(b.always_long_rate),
    edgeOverAlwaysLong: numOrNull(b.edge_over_always_long),
    maePred: numOrNull(b.mae_pred),
    maeZeroBaseline: numOrNull(b.mae_zero_baseline),
    spearmanIc: numOrNull(b.spearman_ic),
    verdict: strOrNull(b.verdict),
    thresholds,
    conditions,
  };
}

/** 基准配比 → 参考配比（基准 + tilt_pp）；只做一次加法，缺失保持 null，不补 0 */
function pickAllocationWeights(
  planRaw: unknown,
  tiltByAsset: Map<string, Record<string, unknown>>,
): Pick<AnalogTiltView, 'baseWeights' | 'afterWeights' | 'baseTotal' | 'afterTotal' | 'unallocatedPp' | 'baseQuarter'> {
  const plan = asRecord(planRaw);
  const targetRaw = asRecord(plan.target);
  const baseWeights: Record<string, number | null> = {};
  const afterWeights: Record<string, number | null> = {};
  let baseSum = 0;
  let afterSum = 0;
  let hasBase = false;
  let hasAfter = false;
  for (const [asset, v] of Object.entries(targetRaw)) {
    const w = numOrNull(v);
    baseWeights[asset] = w;
    const tp = numOrNull(tiltByAsset.get(asset)?.tilt_pp);
    const after = w === null ? null : w + (tp ?? 0);
    afterWeights[asset] = after;
    if (w !== null) {
      baseSum += w;
      hasBase = true;
    }
    if (after !== null) {
      afterSum += after;
      hasAfter = true;
    }
  }
  const baseTotal = hasBase ? round(baseSum, 4) : null;
  const afterTotal = hasAfter ? round(afterSum, 4) : null;
  return {
    baseWeights,
    afterWeights,
    baseTotal,
    afterTotal,
    unallocatedPp: baseTotal === null || afterTotal === null ? null : round(afterTotal - baseTotal, 4),
    baseQuarter: strOrNull(plan.as_of_quarter),
  };
}

/** 裁剪 cycle_predict.json → 类比推演视图（白名单，不做任何计算） */
export function pickAnalogData(
  raw: unknown,
  backtestRaw?: unknown,
  timelineRaw?: unknown,
  planRaw?: unknown,
): AnalogData | null {
  const d = asRecord(raw);
  if (Object.keys(d).length === 0) return null;

  const tiltRaw = asRecord(d.allocation_tilt);
  const tiltRows = Array.isArray(tiltRaw.tilt) ? tiltRaw.tilt : [];
  const analogRaw = asRecord(d.analog_assets);

  const tiltByAsset = new Map<string, Record<string, unknown>>();
  for (const row of tiltRows) {
    const r = asRecord(row);
    const asset = strOrNull(r.asset);
    if (asset) tiltByAsset.set(asset, r);
  }

  const assets: AnalogAssetRow[] = [];
  const seen = new Set<string>();
  for (const row of tiltRows) {
    const asset = strOrNull(asRecord(row).asset);
    if (!asset || seen.has(asset)) continue;
    seen.add(asset);
    assets.push(pickRow(asRecord(row), asRecord(analogRaw[asset]), asset));
  }
  // 仅出现在 analog_assets 而不在 tilt 里的资产也保留（不丢信息）
  for (const asset of Object.keys(analogRaw)) {
    if (seen.has(asset)) continue;
    seen.add(asset);
    assets.push(pickRow({}, asRecord(analogRaw[asset]), asset));
  }

  const constraintsRaw = asRecord(tiltRaw.constraints);
  const constraints: Record<string, number | string | null> = {};
  for (const [k, v] of Object.entries(constraintsRaw)) {
    constraints[k] = typeof v === 'string' ? v : numOrNull(v);
  }

  const factorsRaw = asRecord(d.factors_now);
  const dimsRaw = asRecord(factorsRaw.dims);
  const dims: AnalogFactorDim[] = ANALOG_DIM_ORDER.map((key) => {
    const dim = asRecord(dimsRaw[key]);
    return {
      key,
      label: DIM_LABEL[key] ?? key,
      score: numOrNull(dim.score),
      coverageRatio: numOrNull(dim.coverage_ratio),
    };
  });

  const qualityRaw = asRecord(d.quality);
  const kitchinRaw = asRecord(asRecord(d.predictions).kitchin);
  const episodePoolRaw = asRecord(kitchinRaw.episode_pool);

  return {
    asOfMonth: strOrNull(d.as_of_month),
    dataCutoff: strOrNull(d.data_cutoff),
    generatedAt: strOrNull(d.generated_at),
    mode: strOrNull(d.mode),
    status: strOrNull(d.status),
    similarityMode: strOrNull(qualityRaw.similarity_mode),
    phase: {
      cycle: 'kitchin',
      phase: strOrNull(kitchinRaw.phase_now),
      since: strOrNull(kitchinRaw.phase_since),
      elapsedMonths: numOrNull(kitchinRaw.elapsed_months),
    },
    caseWindow: {
      startYear: numOrNull(episodePoolRaw.in_sample_start_year),
      endYear: numOrNull(episodePoolRaw.in_sample_end_year),
    },
    warnings: strArray(qualityRaw.warnings),
    dataGaps: strArray(d.data_gaps),
    disclaimer: strOrNull(d.disclaimer),
    tilt: {
      baseRef: strOrNull(tiltRaw.base_ref),
      baseAsOf: strOrNull(tiltRaw.base_as_of),
      wEff: numOrNull(tiltRaw.w_eff),
      wEffReason: strOrNull(tiltRaw.w_eff_reason),
      applied: boolOrNull(tiltRaw.applied),
      composeRule: strOrNull(tiltRaw.compose_rule),
      signalConflictRate: numOrNull(tiltRaw.signal_conflict_rate),
      constraints,
      ...pickAllocationWeights(planRaw, tiltByAsset),
    },
    assets,
    caseLibrary: pickCaseLibrary(d.case_library),
    factors: {
      asOfMonth: strOrNull(factorsRaw.as_of_month),
      dims,
      weightsUsed: pickNumberMap(factorsRaw.weights_used),
      weightsRenormalized: boolOrNull(factorsRaw.weights_renormalized),
      composite: numOrNull(factorsRaw.composite),
      note: strOrNull(factorsRaw.note),
    },
    hCalibration: pickHCalibration(d.h_calibration),
    layerEffect: pickLayerEffect(d.layer_effect),
    timeline: pickTimeline(timelineRaw),
    sectors: pickCrossSection(d.sector_cross_section),
    leaders: pickCrossSection(d.leader_cross_section),
    backtest: pickAnalogBacktest(backtestRaw),
  };
}

/** API 响应组装（缺产物 → degraded，不返回任何数值） */
export function buildAnalogResponse(
  predict: ArtifactLike,
  backtest: ArtifactLike,
  timeline?: ArtifactLike,
  plan?: ArtifactLike,
): AnalogApiBody {
  if (!predict.ok) {
    return {
      success: false,
      degraded: true,
      source: ANALOG_SOURCE,
      reason: predict.error ?? 'artifact unreadable',
      hint: '需先跑 40/scripts/cycle_predict.py 生成 cycle_predict.json；缺失时前端灰显，不补造类比数值',
    };
  }
  const data = pickAnalogData(
    predict.data,
    backtest.ok ? backtest.data : undefined,
    timeline?.ok ? timeline.data : undefined,
    plan?.ok ? plan.data : undefined,
  );
  if (!data) {
    return {
      success: false,
      degraded: true,
      source: ANALOG_SOURCE,
      reason: 'artifact malformed',
      hint: '产物解析失败：仅灰显，不补造类比数值',
    };
  }
  return {
    success: true,
    degraded: data.assets.length === 0,
    source: ANALOG_SOURCE,
    modified_at: predict.modified_at ?? null,
    data,
  };
}
