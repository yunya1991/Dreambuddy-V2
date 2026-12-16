export type AssetValuationStatus =
  | 'allowed'
  | 'not_allowed'
  | 'not_emitted'
  | 'method_not_configured'
  | 'computed_on_demand';

export interface CoverageMemberSummary {
  available?: boolean;
  vertical_required: boolean;
  methods: Record<string, boolean>;
  covered_methods: number;
  applicable_methods: number;
  ratio: number | null;
  has_vertical: boolean;
  real_method_count: number;
  capabilities?: Record<string, unknown>;
}

export interface ValuationListItem {
  symbol: string;
  asset_class: string;
  peer_group: string;
  leader: string;
  status: AssetValuationStatus;
  primary_blocker: string | null;
  blockers: string[];
  data_quality: string | null;
  as_of: string | null;
  weighted_percentile: number | null;
  undervalued_score: number | null;
  interval: [number, number] | null;
  interval_basis: string | null;
  coverage: CoverageMemberSummary;
  vertical_required: boolean;
  has_vertical: boolean;
}

export interface OverviewData {
  schema: string;
  source: {
    snapshot_date: string | null;
    generated_at: string | null;
    snapshot_file: string | null;
    coverage_generated_at: string | null;
    coverage_available: boolean;
    mode?: 'snapshot' | 'on_demand';
  };
  summary: {
    registered_asset_count: number;
    allowed_count: number;
    visible_item_count: number;
    hypothesis_status: string;
    coverage: {
      covered_methods: number;
      applicable_methods: number;
      ratio: number | null;
    } | null;
    pending_history_count: number | null;
    coverage_error?: string;
  };
  items: ValuationListItem[];
}

export interface ValuationMethodRow {
  method?: string;
  name?: string;
  available?: boolean;
  raw?: number | null;
  vertical?: number | null;
  horizontal?: number | null;
  residual?: number | null;
  percentile?: number | null;
  effective_weight?: number | null;
  weight?: number | null;
  provenance?: string | null;
  data_at?: string | null;
  sample_n?: number | null;
  sample_size?: number | null;
  degraded?: string[];
  [key: string]: unknown;
}

export interface CompositeValuation {
  weighted_percentile?: number | null;
  undervalued_score?: number | null;
  interval?: [number, number] | null;
  interval_basis?: string | null;
  real_weight_ratio?: number | null;
  post_cap_real_weight_ratio?: number | null;
  imputed_weight_ratio?: number | null;
  quality_score?: number | null;
  quality_gate?: number | null;
  evidence_confidence?: number | null;
  composite_allowed?: boolean;
  blockers?: string[];
  degraded?: string[];
  [key: string]: unknown;
}

export interface MacroValuation {
  enabled?: boolean;
  regime?: string | null;
  regime_confidence?: number | null;
  macro_support?: number | null;
  degraded?: string[];
  [key: string]: unknown;
}

export interface DetailData extends ValuationListItem {
  composite: CompositeValuation;
  methods: ValuationMethodRow[];
  macro: MacroValuation;
  peer_center: Record<string, unknown>;
  degraded: string[];
  health: Record<string, unknown>;
  coverage_error: string | null;
  source: OverviewData['source'];
  snapshot: Record<string, unknown> | null;
}

export interface CoverageGroup {
  peer_group: string;
  asset_class: string;
  leader: string;
  member_count: number;
  min_members_ok: boolean;
  closure_ratio: number;
  vertical_ratio: number;
  closed: boolean;
  status: string;
  blockers?: string[];
  members: Record<string, CoverageMemberSummary & {
    capabilities?: Record<string, unknown>;
  }>;
}

export interface CoverageData {
  generated_at: string;
  min_members: number;
  g1_close_ratio: number;
  groups: CoverageGroup[];
  pending: Array<{ peer_group: string; symbols: string[]; reason: string }>;
  summary?: Record<string, unknown>;
}

export interface HypothesisResult {
  hypothesis?: string;
  status: string;
  n?: number | null;
  passed?: boolean | null;
  confirmed?: boolean;
  p_value?: number | null;
  p_value_one_sided?: number | null;
  p_value_adjusted?: number | null;
  effect_size?: number | null;
  degraded?: string[];
  missing?: string[];
  protocol?: { min_n?: number; primary_threshold?: string; required_fields?: string[] };
  [key: string]: unknown;
}

export interface HypothesesData {
  status: string;
  protocol_approved: boolean;
  confirmed: boolean;
  generated_at: string | null;
  source: string | null;
  report: {
    hypotheses?: Record<string, HypothesisResult>;
    family?: string[];
    note?: string;
    [key: string]: unknown;
  } | null;
  data_audit: {
    snapshots?: {
      snapshot_files?: number | null;
      coin_days?: number | null;
      v2_allowed_coin_days?: number | null;
      high_waterline_events?: number | null;
      [key: string]: unknown;
    };
    [key: string]: unknown;
  } | null;
  h9: {
    status: string;
    generated_at: string | null;
    source: string | null;
    report: Record<string, unknown> | null;
    min_observations: number;
    target_range: [number, number];
    confidence?: number;
  };
}

export interface MethodsData {
  registry_updated_at: string | null;
  min_members: number;
  peer_groups: Array<{
    peer_group: string;
    asset_class: string;
    leader: string;
    configured_weights: Record<string, number>;
    member_count: number;
  }>;
  real_weight_min_ratio: number;
  imputed_weight_max_ratio: number;
  quality: { full_gate: number; weak_gate: number; weak_threshold: number; missing_gate: number };
  vertical_min_history: number;
  macro: Record<string, number>;
  bootstrap: {
    min_history: number;
    full_history?: number;
    short_history_confidence_factor?: number;
    iterations: number;
    block_size: number;
    confidence: number;
    method_independence_assumption: string;
  };
  undervalued_score_formula: string;
  notice: string;
}
