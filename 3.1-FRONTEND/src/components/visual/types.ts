// SPEC-54 图规格前端类型（与 contracts/capability_result.schema.json $defs.visual 对齐）

export type VisualKind = 'table' | 'series' | 'matrix' | 'tree' | 'graph';

export interface VisualNodeMeta {
  capability?: string;
  series_id?: string;
  unit?: string;
  reason?: string;
  proxy?: boolean;
  sign_flip?: number;
}

export interface VisualNode {
  id: string;
  label: string;
  value: number | null;
  children?: VisualNode[];
  meta: VisualNodeMeta;
}

export interface VisualPoint {
  x: string | number;
  y: number | null;
  [key: string]: string | number | null | undefined;
}

export interface VisualColumn {
  key: string;
  label: string;
  type?: 'string' | 'number' | 'percent' | 'date';
}

export interface VisualSpec {
  id?: string;
  kind: VisualKind;
  spec_version: string;
  title: string;
  source_capability: string;
  n_scope: 'global' | 'per_row' | 'per_cell';
  dataset: Record<string, unknown>;
  encodings: Record<string, string>;
  annotations?: MatrixAnnotations;
  quality_ref: string;
  truncated: boolean;
  caveat: string;
}

export interface RecommendItem {
  id: string;
  title: string;
  kind: string;
  reason: string;
}

// ── 能力参数 schema（SPEC-54 R1 / R8）：与 l1agg.capabilities.param_schema 逐字段对应
export type CapabilityArgType =
  | 'scalar'
  | 'series'
  | 'series_map'
  | 'asset_list'
  | 'pair'
  | 'macro_pair'
  | 'events'
  | 'labels'
  | 'json';

export type CapabilityArgSource = 'auto' | 'user' | 'derived' | 'unsupported';

export interface CapabilityArgSchema {
  name: string;
  type: CapabilityArgType;
  required: boolean;
  default: unknown;
  source: CapabilityArgSource;
  derived_by?: string | null;
  options?: string[];
}

export interface CapabilitySchema {
  capability_id: string;
  accepts_extra: boolean;
  args: CapabilityArgSchema[];
  requires_symbol: boolean;
  requires_benchmark: boolean;
  unsupported?: string | null;
}

// ── matrix 附加注解（SPEC-54 matrix：数值矩阵走 dataset.values，状态/符号走 annotations）
export interface MatrixAxis {
  key: string;
  label: string;
  weight?: number | null;
}

export interface MatrixCell {
  state: LightState | string;
  strength: number | null;
  bucket: string;
  sign: number;
  flags?: string[];
}

export interface MatrixRowMeta {
  label?: string;
  class?: string;
  as_of?: string | null;
  strength?: number | null;
  summary?: Record<string, number>;
}

export interface MatrixAnnotations {
  axes?: MatrixAxis[];
  cells?: Record<string, MatrixCell>;
  rows?: Record<string, MatrixRowMeta>;
  light_weights_hash?: string;
  thresholds?: { lit_pct?: number; warm_pct?: number };
  thresholds_uncalibrated?: boolean;
}

// ── D-E19 点亮投影（SPEC-54 §5.3）：五态 + 四轴，前端只读不重算
export type LightState = 'lit' | 'warm' | 'dim' | 'conflict' | 'unavailable';
export type LightBucket = 'high' | 'mid' | 'low' | 'none';
export type LightAxisKey = 'trend' | 'inertia' | 'cycle' | 'foresight';

export interface LightAxis {
  state: LightState;
  strength: number | null;
  bucket: LightBucket;
  evidence?: Record<string, unknown>;
  flags?: string[];
}

export interface LightRow {
  symbol: string;
  class: string;
  as_of?: string | null;
  axes: Partial<Record<LightAxisKey, LightAxis>>;
  strength: number | null;
  summary: {
    lit_n: number;
    warm_n: number;
    conflict_n: number;
    unavailable_n: number;
  };
  light_weights_hash?: string;
  n?: number;
  min_rows?: number;
  status?: string;
  flags?: string[];
}

export interface LightsMeta {
  light_weights?: Record<string, number>;
  light_weights_hash?: string;
  light_weights_mode?: string;
  thresholds?: { lit_pct?: number; warm_pct?: number };
  thresholds_uncalibrated?: boolean;
  min_rows?: number;
  flags?: string[];
  [key: string]: unknown;
}

export interface PersistenceRow {
  symbol: string;
  available: boolean;
  consecutive_lit: number | null;
  lit_ratio: number | null;
  flips: number | null;
  periods?: number;
  state?: LightState;
}

export interface PersistencePayload {
  available: boolean;
  periods?: number;
  rows: PersistenceRow[];
}

export interface LightsPayload {
  ok: boolean;
  rows: LightRow[];
  meta?: LightsMeta;
  answer?: string | null;
  quality?: Record<string, unknown> | null;
  /** T9-2 逐期回放（仅在 `?history=N` 时下发；缺期不补造） */
  history?: { as_of: string; rows: LightRow[] }[];
  /** 持续性（由逐期快照投影，仅在 `?history=N` 时下发） */
  persistence?: PersistencePayload;
  history_error?: string;
}

export interface SlopeRow {
  window: number;
  slope: number | null;
  se?: number | null;
  t?: number | null;
  r2?: number | null;
  n?: number | null;
  degraded?: boolean;
  degraded_reason?: string | null;
}

export interface PanelMetrics {
  trend?: {
    ema?: Record<string, number> | null;
    ema_order?: string | null;
    slope_table?: SlopeRow[];
    kalman?: { level?: number | null; band?: number[] | null; slope?: number | null; slope_se?: number | null };
  };
  volatility?: { annualized?: number | null; window?: number | null; sample_n?: number | null; capability?: string };
  drawdown?: {
    mdd?: number | null;
    current?: number | null;
    peak_date?: string | null;
    trough_price?: number | null;
    peak_price?: number | null;
    peak_to_trough_days?: number | null;
    duration_days?: number | null;
    recovery_days?: number | null;
    recovered?: boolean | null;
    capability?: string;
  };
  crowding?: {
    score?: number | null;
    percentile?: number | null;
    level?: string | null;
    n?: number | null;
    as_of?: string | null;
    capability?: string;
  };
}

export interface BaseMetrics {
  percentile?: {
    value: number | null;
    lookback?: number | null;
    sample_n?: number | null;
    capability?: string;
  } | null;
  panel_metrics?: PanelMetrics | null;
  as_of?: string | null;
}

// ── 代币池 / 资产类别覆盖快照（G2-0，只读；后端 visual_pool.py 产出）
export type PoolStatus = 'available' | 'partial' | 'missing' | 'no_source';

export interface PoolMember {
  symbol: string;
  label: string;
  role: 'leader' | 'member' | string;
  class: string;
  session: string;
  series_id: string;
  status: PoolStatus | string;
  sample_n: number;
  span: string;
  source: string;
  proxy: boolean;
  tokenized: boolean;
  degraded_reason: string;
  in_pool: boolean;
  pool_name: string;
  pool_category: string;
  pool_enabled: boolean;
  risk_flag: string;
  /** 新鲜度：序列最后日期（来自 span）与相对全池最新日的滞后天数 */
  last_date?: string | null;
  age_days?: number | null;
  stale?: boolean;
}

export interface PoolClass {
  id: string;
  label: string;
  leader: string;
  g1_anchor: boolean;
  session: string;
  members: PoolMember[];
}

export interface PoolIntraRow {
  status: 'ok' | 'insufficient' | string;
  corr: number | null;
  beta: number | null;
  down_corr: number | null;
  best_lag: number | null;
  corr_at_best: number | null;
  t_arrive: number | null;
  vol_annual: number | null;
  momentum_60d: number | null;
  corr_market: number | null;
  beta_market: number | null;
  cluster: string | null;
  sample_n: number;
}

export interface PoolMatrix {
  symbols: string[];
  matrix: (number | null)[][];
}

export interface PoolCluster {
  id: string;
  size: number;
  members: string[];
  centroid?: Record<string, number>;
  exploratory?: boolean;
}

export interface PoolStability {
  method: string;
  score: number | null;
  k?: number;
  reason?: string;
}

export interface PoolBreadth {
  above_ma200: number;
  positive_momentum: number;
  total: number;
}

export interface PoolIntraClass {
  class_id: string;
  label: string;
  leader: string;
  market_anchor: string | null;
  session: string;
  members: string[];
  eligible: number;
  rows: Record<string, PoolIntraRow>;
  corr_matrix: Record<string, PoolMatrix>;
  clusters: PoolCluster[];
  stability: PoolStability;
  /** P3：不同窗口聚类一致性（调整兰德指数）与第一主成分解释方差占比 */
  stability_windows?: Record<string, number | null>;
  pc1_explained?: number | null;
  breadth: PoolBreadth;
}

export interface PoolCrossRow {
  status: 'ok' | 'insufficient' | string;
  sample_n: number;
  cluster: string | null;
  series_id?: string;
  label?: string;
  proxy?: boolean;
}

export interface PoolLagMatrix {
  symbols: string[];
  best_lag: (number | null)[][];
  corr_at_best: (number | null)[][];
  t_arrive: (number | null)[][];
}

export interface PoolExtension {
  symbol: string;
  label?: string;
  status: string;
  sample_n: number;
  corr: Record<string, number | null>;
  beta: Record<string, number | null>;
}

export interface PoolRollingStats {
  status: string;
  points?: number;
  latest?: number | null;
  mean?: number | null;
  min?: number | null;
  max?: number | null;
}

export interface PoolGrangerStats {
  status: string;
  reason?: string;
  pvalues?: Record<string, number | null>;
  min_p?: number | null;
  min_lag?: number | null;
  sample_n?: number;
}

export interface PoolCrossLeader {
  anchors: string[];
  rows: Record<string, PoolCrossRow>;
  corr_matrix: Record<string, PoolMatrix>;
  beta_matrix: Record<string, PoolMatrix>;
  down_corr_matrix: Record<string, PoolMatrix>;
  /** P3：滚动 60 日相关摘要 + Granger 检验（统计库缺失时 status=unavailable） */
  rolling_corr?: {
    window: number;
    step?: number;
    pairs: Record<string, PoolRollingStats>;
  };
  granger?: {
    max_lag: number;
    pairs: Record<string, PoolGrangerStats>;
  };
  lag_matrix: Record<string, PoolLagMatrix>;
  clusters: PoolCluster[];
  stability: PoolStability;
  extensions: PoolExtension[];
}

export interface PoolAnalysis {
  schema: string;
  generated_at?: string;
  as_of?: string | null;
  method: string;
  windows: number[];
  default_window: number;
  min_samples: number;
  intra_class: PoolIntraClass[];
  cross_leader: PoolCrossLeader | null;
}

export interface TokenPoolPayload {
  ok: boolean;
  schema?: string;
  as_of?: string | null;
  generated_at?: string;
  min_days?: number;
  classes?: PoolClass[];
  pool?: PoolMember[];
  analysis?: PoolAnalysis | null;
  summary?: {
    class_total?: number;
    pool_total?: number;
    pool_available?: number;
    pool_partial?: number;
    pool_missing?: number;
    pool_no_source?: number;
  };
  error?: string;
}

export interface VisualOverview {
  ok: boolean;
  as_of?: string | null;
  base?: string;
  assets?: string[];
  unavailable?: { asset: string; reason: string }[];
  visuals?: VisualSpec[];
  /** 八维状态面板投影（23 域 feature_layer；独立字段，不混入 visuals 列表） */
  eight_dim?: EightDimPayload | null;
  lights?: LightsPayload | null;
  base_metrics?: BaseMetrics | null;
  recommended?: RecommendItem[];
  degraded?: boolean;
  generated_at?: string;
  error?: string;
}

// ── 八维状态面板（23 域 feature_layer 投影）：前端只消费，不重算任何统计
// 契约对齐 feature_layer/projection.py build_eight_dim_payload；字段只带数值与 definition/anchor id，
// 不带窗口/阈值/公式（展示/训练隔离）。t 为 unix 秒时间戳。
export type EightDimStatus = 'available' | 'unavailable';

export interface EightDimSeriesPoint {
  t: number;
  raw: number | null;
  /** 主图技术化序列（transform 后）；旧 payload 可能缺省 */
  transformed?: number | null;
  anchor: number | null;
  abs_dev: number | null;
  dev: number | null;
  pct: number | null;
  status: string;
  /** 金融语义方向：1=多、-1=空、0=中性；null/缺省=不可定向（后端按语义规则给出） */
  dir?: number | null;
  /** 方向信号强度（z 量级，仅条件规则因子给出） */
  signal?: number | null;
}

/** WP-R3 完整时序分页元数据：本页切片 + 向前翻页游标（next_before）。 */
export interface EightDimSeriesMeta {
  total_points: number;
  returned_points: number;
  has_more: boolean;
  next_before: number | null;
  limit: number | null;
  before: number | null;
  start: number | null;
  end: number | null;
  as_of: number;
  snapshot_id: string;
}

/** 顶层分页回显：后续页必须回传首次 as_of/snapshot_id 保证固定快照。 */
export interface EightDimSeriesPage {
  as_of: number;
  snapshot_id: string;
  before: number | null;
  start: number | null;
  end: number | null;
  limit: number | null;
}

export interface EightDimLatest {
  t: number;
  raw: number | null;
  anchor: number | null;
  dev: number | null;
  pct: number | null;
  status: string;
}

export interface EightDimAnchorRef {
  type: string;
  id: string;
  feature_definition_id?: string;
}

export interface EightDimFactor {
  factor_name: string;
  /** 金融语义展示名（后端 factor_semantics 下发，前端不翻译） */
  display_name?: string;
  /** 取数来源等级：own=本类 realization / proxy=同类替代 / public=公共分量 */
  source_kind?: 'own' | 'proxy' | 'public' | string | null;
  feature_definition_id: string | null;
  anchor: EightDimAnchorRef | null;
  n: number;
  status: EightDimStatus | string;
  unavailable_reason?: string;
  series: EightDimSeriesPoint[];
  /** 序列分页元数据（WP-R3）；旧 payload 可能缺省 */
  series_meta?: EightDimSeriesMeta;
  latest: EightDimLatest | null;
  /** C4 当下真实观测的金融语义方向；与历史统计/训练门槛分离 */
  current_assessment?: EightDimCurrentAssessment | null;
  available_anchors: EightDimAnchorRef[];
  /** 技术化方法/角色/龙头/价值状态（R2 负结果时 value_validation_status=insufficient） */
  feature_method_id?: string | null;
  feature_role?: string | null;
  leader_asset?: string | null;
  value_validation_status?: string | null;
  /** 因子级血缘（WP-R1）：单位/原生频率/覆盖/年龄/退化/PIT */
  unit?: string | null;
  native_frequency?: string | null;
  n_calendar_days?: number | null;
  coverage_ratio?: number | null;
  age_days?: number | null;
  degenerate_ratio?: number | null;
  pit_unsafe?: boolean | null;
  /** 因子级最小日历天数门槛（C1 衍生品=1 天早期展示，其余 250 天） */
  min_calendar_days?: number | null;
  /** 数据仍在积累（样本 < 90 天）：只展示原始轨迹，避免误读 */
  warming_up?: boolean | null;
  /** 语义轴/极性等只读语义（G1 力量视图） */
  semantics?: EightDimSemantics | null;
  /** L1-L4 四层力量投影；非力量维度为 null */
  force?: EightDimForce | null;
  /** 因子与龙头收益的领先/共振/滞后关系；非力量维度为 null */
  price_relation?: EightDimPriceRelation | null;
  /** 研究模式未来收益；live 恒为 null */
  research?: EightDimResearch | null;
  /** raw 全局分位带（p10/p50/p90），供因子从图画尾部带；样本不足为 null */
  raw_percentiles?: { p10: number; p50: number; p90: number; n: number } | null;
}

export interface EightDimCurrentAssessment {
  direction: -1 | 0 | 1 | null;
  strength: number | null;
  direction_label: string | null;
  basis: string | null;
  basis_label?: string | null;
  calibrated: boolean;
  as_of?: number | null;
  observation_ts?: number | null;
  release_ts?: number | null;
  release_age_days?: number | null;
  /** 最新原始观测；概率为 0..1，月度指标保留原单位 */
  latest_value?: number | null;
  previous_value?: number | null;
  value_change?: number | null;
  reason?: string | null;
}

export interface EightDimSemantics {
  display_name: string;
  force_axis: 'directional' | 'positional' | 'non_directional' | string;
  direction_polarity: string;
  level_polarity: string;
  extremum_reading: string;
  force_channel: string;
  competition_group: string;
  leader_asset: string;
  direction_rule: string;
  level_direction_rule: string;
  /** 条件定向规则（extreme_reversal / oi_price_quadrant）；空=无 */
  conditional_rule?: string;
}

export interface EightDimCompetition {
  group: string;
  key: string | null;
  leader_asset: string;
  weight: number | null;
  equal_weight: number | null;
  sensitivity: number | null;
  applied: boolean;
  insufficient: boolean;
  excluded: string[];
  stage: string;
  gate_passed: boolean;
  gate_reasons: string[];
}

export interface EightDimForceLatest {
  t: number;
  direction: number | null;
  strength: number | null;
  percentile: number | null;
  trajectory: string;
  trajectory_multiplier: number | null;
  va_modifier: number | null;
  force: number | null;
  duration?: number;
}

export interface EightDimForcePoint extends EightDimForceLatest {
  duration?: number;
}

export interface EightDimForce {
  available: boolean;
  reason: string;
  sensitivity: number | null;
  competition: EightDimCompetition | null;
  weighted_force: number | null;
  series: EightDimForcePoint[];
  latest: EightDimForceLatest | null;
}

export type EightDimRelationLabel = 'leading' | 'coincident' | 'lagging' | 'unstable' | null;

export interface EightDimPriceRelation {
  label: EightDimRelationLabel;
  lag_days: number | null;
  corr: number | null;
  stability: string | null;
  sample_n: number;
  as_of: number | null;
  /** 全滞后相关曲线 lag ∈ [-20,+20]（已计算，PIT 安全），供证据抽屉画图 */
  lag_curve?: Array<{ lag: number; corr: number }>;
  /** 后端判定原因：insufficient_samples / below_threshold / non_directional 等 */
  note?: string;
  /** 统计标签所需配对数（样本不足时前端展示 积累中 n/required） */
  required_samples?: number;
}

export interface EightDimResearch {
  future_ret_7d: number | null;
  future_ret_30d: number | null;
  note: string;
}

/** 维度内两个因子之间的关系证据（只读后端互相关结果） */
export interface EightDimIntraRelation {
  a: string;
  a_label: string;
  b: string;
  b_label: string;
  label: EightDimRelationLabel;
  lag_days: number | null;
  corr: number | null;
  sample_n: number;
  required_samples?: number;
  note?: string;
  insufficient?: boolean;
  lag_curve?: Array<{ lag: number; corr: number }>;
}

/** 各维归一化力量 × 价格关系（维度力量 = 可定向因子方向信号 z 等权均值） */
export interface EightDimDimensionPriceRelation {
  dimension: string;
  n_factors: number;
  /** 可静态定向的因子数（conditional 极性不计入） */
  n_directional: number;
  /** 其中用价格联读定向的因子数（OI 四象限，仅作结构确认） */
  n_endogenous?: number;
  strength_n: number;
  label: EightDimRelationLabel;
  lag_days: number | null;
  corr: number | null;
  stability: string | null;
  sample_n: number;
  required_samples?: number;
  note?: string;
  lag_curve?: Array<{ lag: number; corr: number }>;
  /** 归一化维度力量逐日序列 + 同日收盘价（最近 500 日），供前端直接画「力量 vs 价格」 */
  series?: Array<{ t: number; strength: number | null; close: number | null }>;
}

export interface EightDimPriceLatest {
  t: number;
  open: number | null;
  high: number | null;
  low: number | null;
  close: number | null;
  ma20: number | null;
  ma60: number | null;
  /** 逐日 regime（MA20/MA60 交叉），仅供背景底纹，不进入力量方向 */
  regime?: 'up' | 'down' | 'range' | null;
  trend: 'up' | 'down' | 'range' | null;
  ret_20d: number | null;
  atr_pct: number | null;
  ma_slope: 'up' | 'down' | 'flat' | null;
}

export interface EightDimPricePoint {
  t: number;
  open: number | null;
  high: number | null;
  low: number | null;
  close: number | null;
  ma20: number | null;
  ma60: number | null;
  /** 逐日 regime（MA20/MA60 交叉），仅供背景底纹 */
  regime?: 'up' | 'down' | 'range' | null;
}

export interface EightDimPriceContext {
  leader: string;
  as_of: number | null;
  has_ohlc: boolean;
  latest: EightDimPriceLatest | null;
  series: EightDimPricePoint[];
}

export interface EightDimForceScope {
  dimensions: string[];
  research: boolean;
  as_of: number | null;
}

export interface EightDimDimension {
  dimension: string;
  label: string;
  status: EightDimStatus | string;
  /** 该维取数来源（own/proxy/public）；无注册因子时为空 */
  source?: 'own' | 'proxy' | 'public' | string | null;
  /** 各来源等级因子计数（own/proxy/public） */
  source_mix?: Record<string, number>;
  /** 该维不可用原因（无源/回填中），不伪造占位 */
  unavailable_reason?: string;
  factors: EightDimFactor[];
}

/** 资产类别两级选择器（后端 asset_definitions 下发，前端不硬编码类别） */
export interface EightDimAssetClassSpec {
  asset_class: string;
  label: string;
  leader: string;
  members: string[];
  enabled: boolean;
  disabled_reason?: string;
  dimension_gaps?: Record<string, string>;
}

/** 点亮门禁：own 可用维 ≥ required 才点亮，未达标灰显 */
export interface EightDimLighting {
  lit: boolean;
  own_available_dimensions: string[];
  required: number;
  reason?: string;
}

export interface EightDimMatrix {
  title: string;
  rows: string[];
  row_labels: string[];
  /** 每维代表因子最新多空方向：1=多、-1=空、0=中性、null=不可定向 */
  row_directions?: Array<number | null>;
  /** 每维取数来源等级（own/proxy/public），与 rows 同序 */
  row_sources?: string[];
  cols: string[];
  col_labels: string[];
  values: (number | null)[][];
  status: string[];
  value_unit: string;
  market_level_proxy?: boolean;
}

export interface EightDimTable {
  columns: string[];
  rows: (string | number | null)[][];
}

export interface EightDimStateLayer {
  available: boolean;
  reason: string;
}

export interface EightDimPayload {
  as_of: number;
  snapshot_id?: string;
  /** 分页回显（WP-R3）；旧 payload 可能缺省 */
  series_page?: EightDimSeriesPage;
  asset_scope?: string;
  /** 资产类别（一等公民）：crypto/precious_metal/... 与类内标的 */
  asset_class?: string;
  asset?: string;
  /** 前端请求的标的（类内非龙头无 own 序列时会与 asset 不同） */
  requested_asset?: string;
  /** 回退原因：请求标的暂无本类 own 序列，已回退龙头 */
  asset_fallback_reason?: string;
  asset_label?: string;
  asset_classes?: EightDimAssetClassSpec[];
  /** 点亮门禁（own 可用维 ≥2） */
  lighting?: EightDimLighting;
  symbols?: string[];
  availability_basis?: string;
  dimensions: EightDimDimension[];
  matrix: EightDimMatrix;
  table: EightDimTable;
  unavailable: string[];
  state_layer: EightDimStateLayer;
  /** G1 力量视图：龙头价格上下文；非力量维度/加载失败为 null */
  price_context?: EightDimPriceContext | null;
  /** G1 力量视图门控：本轮计算力量的维度与 research 标记 */
  force_scope?: EightDimForceScope | null;
  /** 维度内因子两两关系（按 |corr| 降序；top3 带 lag 曲线） */
  intra_dimension_relations?: Record<string, EightDimIntraRelation[]> | null;
  /** 各维归一化力量（方向信号 z 等权均值）× 价格关系 */
  dimension_price_relations?: Record<string, EightDimDimensionPriceRelation> | null;
  force_layers?: {
    stage: string;
    layers: string[];
    semantics_hash?: string;
    competition_protocol?: string;
  } | null;
  available?: boolean;
  cached?: boolean;
  error?: string;
  reason?: string;
}

// ── 八维数据健康矩阵（23 域 feature_layer/health_matrix；可观测旁路，不触发全量投影重建）
// 契约对齐 scripts/visual_eight_dim_health.py 输出；只带元数据与血缘，不带序列点，
// 保证冷启动 <2s。first/last 为 unix 秒时间戳；t=now 与 as_of 同口径。
export type EightDimHealthStatus = 'available' | 'stale' | 'unavailable' | string;

export interface EightDimHealthFactor {
  dimension: string;
  factor: string;
  status: EightDimHealthStatus;
  unavailable_reason: string;
  n_calendar_days: number;
  coverage_ratio: number;
  age_days: number;
  pit_unsafe: boolean;
  degenerate_ratio: number;
  value_validation_status: string;
  /** 首/末观测点 unix 秒；不可用时为 0 */
  first: number;
  last: number;
  n_points: number;
  feature_method_id: string | null;
  feature_role: string | null;
  leader_asset: string | null;
  unit: string | null;
  native_frequency: string | null;
  /** 因子级最小日历天数门槛；缺省回退 summary.min_calendar_days */
  min_calendar_days?: number;
  /** 数据仍在积累（样本 < 90 天） */
  warming_up?: boolean;
  /** C4 当下真实观测方向；不改变历史健康状态 */
  current_assessment?: EightDimCurrentAssessment | null;
}

export interface EightDimHealthDimension {
  dimension: string;
  label: string;
  n_factors: number;
  n_available: number;
  n_stale: number;
  n_unavailable: number;
  n_degenerate: number;
  n_pit_unsafe: number;
}

export interface EightDimHealthSummary {
  total: number;
  available: number;
  stale: number;
  unavailable: number;
  degenerate: number;
  pit_unsafe: number;
  min_calendar_days: number;
}

export interface EightDimHealth {
  ok: boolean;
  as_of: number;
  snapshot_id: string;
  generated_at: string;
  asset_scope: string;
  dimensions: EightDimHealthDimension[];
  factors: EightDimHealthFactor[];
  summary: EightDimHealthSummary;
  /** 脚本端磁盘缓存命中标记；进程内缓存命中时为 undefined */
  cached?: boolean;
  build_seconds?: number;
  error?: string;
}

/** 单位 → 展示格式（后端只给原始值，前端只做格式化，不做统计） */
export function formatValue(value: number | null | undefined, unit?: string): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  switch (unit) {
    case 'rate':
    case 'ratio':
      return `${(value * 100).toFixed(2)}%`;
    case 'percent':
      return `${value.toFixed(2)}%`;
    case 'rho':
      return value.toFixed(3);
    case 'q':
      return Math.abs(value) < 1e-4 ? value.toExponential(1) : value.toFixed(4);
    case 't':
      return value.toFixed(2);
    case 'obs':
    case 'bar':
      return value.toFixed(0);
    default:
      return Math.abs(value) >= 1000
        ? value.toLocaleString('en-US', { maximumFractionDigits: 2 })
        : value.toFixed(3);
  }
}

export function formatCell(value: unknown, type?: string): string {
  if (value === null || value === undefined) return '—';
  if (type === 'percent' && typeof value === 'number') return `${(value * 100).toFixed(2)}%`;
  if (type === 'number' && typeof value === 'number') {
    return Number.isInteger(value) ? String(value) : value.toFixed(4);
  }
  return String(value);
}
