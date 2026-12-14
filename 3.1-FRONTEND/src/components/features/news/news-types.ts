export interface NewsSentiment {
  score?: number | null;
  confidence?: number | null;
  label?: string | null;
}

export interface NewsEntity {
  symbol?: string | null;
  name?: string | null;
  asset_class?: string | null;
  exchange?: string | null;
  role?: string | null;
  confidence?: number | null;
  evidence?: string | null;
}

export interface NewsTags {
  version?: string;
  event_class?: string;
  event_type?: string;
  legacy_type?: string;
  topics?: string[];
  actor?: string | null;
  surprise?: number | string | null;
  capacity?: number | null;
  confidence?: number | null;
  region?: string[];
  asset_class?: string[];
}

export interface NewsTarget29 {
  target: string;
  kind: 'bucket' | 'symbol' | string;
  bucket?: string | null;
  sign: number;
  direction: 'long' | 'short' | 'neutral' | string;
}

export interface NewsEvent29 {
  event_type_29?: string | null;
  sub_type?: string | null;
  actor?: string | null;
  surprise?: number | string | null;
  credibility?: number | null;
  capacity?: number | null;
  quality?: number | null;
  quality_notes?: string[];
  tighten_only?: boolean;
  matrix_tighten_only?: boolean;
  strength_multiplier?: number | null;
  corroboration?: number | null;
  passes_news_filter?: boolean;
  filter_reason?: string | null;
  mapping_source?: 'raw_type' | 'title_keyword' | 'topic' | 'title_override' | 'none' | string;
  needs_review?: boolean;
  review_reasons?: string[];
  targets_visible?: boolean;
  suppressed_target_count?: number;
  targets?: NewsTarget29[];
  direction_scope?: string | null;
  semantics?: string;
}

export interface NewsItem {
  rank?: number | null;
  event_id?: string;
  id?: string;
  title: string;
  title_short?: string;
  lang?: string;
  topic?: string;
  topics?: string[];
  event_type?: string | null;
  event_class?: string | null;
  legacy_type?: string | null;
  tags?: NewsTags;
  symbols?: string[];
  entities?: NewsEntity[];
  scope?: string | null;
  sentiment?: NewsSentiment | null;
  importance?: number | null;
  parts?: Record<string, number | null>;
  published_at?: string;
  ts?: string;
  origin?: string | null;
  source_url?: string | null;
  body_ref?: string | null;
  source_count?: number | null;
  dup_count?: number | null;
  recomputed?: boolean | null;
  event29?: NewsEvent29 | null;
}

export interface ThemeCluster {
  topic: string;
  label: string;
  count: number;
  avg_importance: number;
}

export interface HotNewsSummary {
  total?: number;
  scored?: number;
  clusters?: number;
  dedup_saved?: number;
  high_impact?: number;
  avg_importance?: number;
  generated_at?: string;
  window_h?: number;
  model?: { name?: string; normalized?: string } | string | null;
  degraded?: boolean;
}

export interface NewsFacet {
  [value: string]: number;
}

export interface NewsItemsResponse {
  schema?: string;
  source?: string;
  generated_at?: string;
  window?: string;
  window_h?: number;
  total?: number;
  scanned?: number;
  matched?: number;
  limit?: number;
  offset?: number;
  returned?: number;
  has_more?: boolean;
  coverage?: Record<string, number>;
  coverage_basis?: string;
  coverage_note?: string | null;
  topic_dist?: Record<string, number>;
  tag_dist?: Record<string, unknown>;
  facets?: {
    topics?: NewsFacet;
    asset_class?: NewsFacet;
    event_class?: NewsFacet;
    region?: NewsFacet;
    sentiment?: NewsFacet;
  };
  event29?: {
    available?: boolean;
    as_of?: string;
    reason?: string;
    gate?: GateState29 | null;
    track?: NewsTrack29 | null;
  };
  items?: NewsItem[];
  error?: string;
}

export interface NewsTrackTarget29 {
  asset_class: string;
  direction: string;
  strength: number;
  score?: number;
  heat?: number;
  symbols?: string[];
  event_ids?: string[];
  actor?: string | null;
  credibility?: number | null;
  capacity?: number | null;
  quality?: number | null;
  tighten_only?: boolean;
}

export interface NewsTrack29 {
  as_of?: string;
  degraded?: boolean;
  degraded_reason?: string;
  sentiment_score?: number;
  ingest_stats?: {
    considered?: number;
    passed?: number;
    filtered_ratio?: number;
    filter_reasons?: Record<string, number>;
  };
  tighten_event_count?: number;
  targets?: NewsTrackTarget29[];
  direction_targets?: NewsTrackTarget29[];
  direction_eligible_event_count?: number;
  review_event_count?: number;
  direction_semantics?: string;
  symbol_hits?: Record<string, unknown>;
}

export interface GateState29 {
  available?: boolean;
  /** 状态不可用原因或最近门禁原因 */
  reason?: string | null;
  updated_at?: string;
  age_s?: number | null;
  stale?: boolean;
  state?: string | null;
  mode?: string | null;
  thresholds?: Record<string, unknown>;
  open_block?: unknown;
  news_ingest?: NewsTrack29['ingest_stats'] | null;
}

export interface DigestMeta {
  generated_at?: string;
  window_days?: number;
  max_window_days?: number;
  coverage?: Record<string, number>;
  coverage_basis?: string;
  coverage_tags?: {
    entities_coverage?: number;
    other_ratio?: number;
    multi_entity_ratio?: number;
  };
  topic_dist?: Record<string, number>;
  tag_dist?: Record<string, unknown>;
  stats?: Record<string, number>;
  degraded?: boolean;
}

export const TOPIC_LABELS: Record<string, string> = {
  rates_policy: '利率与央行',
  inflation: '通胀',
  labor: '就业',
  growth: '增长景气',
  crypto_reg: '加密监管',
  geopolitics: '地缘政治',
  earnings: '财报业绩',
  capital_action: '资本运作',
  tech_ai: '科技与 AI',
  commodities: '商品',
  other: '其他',
};

export const ASSET_LABELS: Record<string, string> = {
  equity_us: '美股',
  equity_cn: 'A股',
  equity_hk: '港股',
  crypto: '加密',
  commodity: '商品',
  commodities: '商品',
  fx: '外汇',
  rates: '利率',
  rates_credit: '利率信用',
  index: '指数',
  macro: '宏观',
  precious_metal: '贵金属',
  energy: '能源',
  industrial_metal: '工业金属',
  us_index: '美股指数',
  us_stock: '美股',
  us_etf: '美股ETF',
  apac_index: '亚太指数',
  cn_equity: 'A股',
  crypto_l1l2: '公链/L2',
  crypto_l3l4: 'L3/L4',
};

export const EVENT_CLASS_LABELS: Record<string, string> = {
  macro: '宏观',
  corporate: '公司',
  regulatory_legal: '监管法律',
  geopolitics: '地缘',
  crypto: '加密',
  tech: '科技',
  market: '行情',
  other: '其他',
};

export const EVENT29_LABELS: Record<string, string> = {
  monetary_policy: '货币政策',
  macro_data: '宏观数据',
  fiscal_policy: '财政政策',
  regulation_enforcement: '监管执法',
  geopolitical_conflict: '地缘冲突',
  product_tech: '产品技术',
  crypto_specific: '加密专项',
  capital_action: '资本运作',
  earnings: '财报',
  unclassified: '未分类',
};

export const REVIEW_REASON_LABELS: Record<string, string> = {
  market_movers_vs_policy_type: '行情类型与政策分类冲突',
  commodity_topic_vs_regulatory_type: '商品主题与监管分类冲突',
  market_event_class_vs_nonmarket_type: '行情事件与非行情分类冲突',
  inferred_from_title_keyword: '标题关键词推断，待复核',
  inferred_from_topic: '主题推断，待复核',
  inferred_from_title_override: '标题纠偏，待复核',
};

export const MAPPING_SOURCE_LABELS: Record<string, string> = {
  raw_type: '39原始类型映射（标签仍可能有误）',
  title_keyword: '标题关键词推断',
  topic: '主题推断',
  title_override: '标题纠偏',
  none: '无可靠映射',
};

export const FILTER_REASON_LABELS: Record<string, string> = {
  eligible: '通过新闻准入',
  low_importance: '影响度不足',
  low_corroboration: '多源印证不足',
  out_of_window: '超出时效窗口',
  matrix_tighten_only: '矩阵仅允许收紧',
  quality_tighten_only: '质量不足，仅收紧',
  unknown: '准入原因未知',
};

export function topicLabel(topic?: string | null): string {
  return topic ? TOPIC_LABELS[topic] || topic : '其他';
}

export function assetLabel(value?: string | null): string {
  return value ? ASSET_LABELS[value] || value : '--';
}

export function eventClassLabel(value?: string | null): string {
  return value ? EVENT_CLASS_LABELS[value] || value : '未分类';
}

export function event29Label(value?: string | null): string {
  return value ? EVENT29_LABELS[value] || value : '--';
}

export function fmtNumber(value: unknown, digits = 1): string {
  return typeof value === 'number' && Number.isFinite(value) ? value.toFixed(digits) : '--';
}

export function fmtScore(value?: number | null): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '--';
  return `${value >= 0 ? '+' : ''}${value.toFixed(2)}`;
}

export function fmtPct(value?: number | null, digits = 0): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '--';
  return `${(value * 100).toFixed(digits)}%`;
}

export function fmtImportance(value?: number | null): string {
  return fmtNumber(value, 1);
}

export function levelVariant(value?: number | null): 'danger' | 'warning' | 'default' {
  if (typeof value !== 'number' || !Number.isFinite(value)) return 'default';
  if (value >= 70) return 'danger';
  if (value >= 50) return 'warning';
  return 'default';
}

export function sentimentVariant(label?: string | null): 'success' | 'danger' | 'default' {
  if (label === '利好' || label === 'positive' || label === 'bullish') return 'success';
  if (label === '利空' || label === 'negative' || label === 'bearish') return 'danger';
  return 'default';
}

export function sentimentClass(label?: string | null): string {
  if (sentimentVariant(label) === 'success') return 'text-emerald-400';
  if (sentimentVariant(label) === 'danger') return 'text-rose-400';
  return 'text-slate-400';
}

export function relTime(iso?: string | null): string {
  if (!iso) return '--';
  const timestamp = Date.parse(iso);
  if (Number.isNaN(timestamp)) return '--';
  const diff = Date.now() - timestamp;
  if (diff < 0) return '刚刚';
  const minutes = Math.floor(diff / 60000);
  if (minutes < 60) return `${Math.max(minutes, 1)} 分钟前`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时前`;
  return `${Math.floor(hours / 24)} 天前`;
}

export function absTime(iso?: string | null): string {
  if (!iso) return '--';
  const timestamp = Date.parse(iso);
  return Number.isNaN(timestamp) ? '--' : new Date(timestamp).toLocaleString('zh-CN');
}

export function safeHttpUrl(url?: string | null): string | null {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:' ? parsed.toString() : null;
  } catch {
    return null;
  }
}

export function itemTimestamp(item: NewsItem): string | undefined {
  return item.published_at || item.ts;
}

export function itemAssetClasses(item: NewsItem): string[] {
  const fromTags = item.tags?.asset_class;
  if (Array.isArray(fromTags) && fromTags.length > 0) return fromTags;
  const fromEntities = (item.entities ?? []).map((entity) => entity.asset_class).filter((x): x is string => !!x);
  return fromEntities.length > 0 ? Array.from(new Set(fromEntities)) : [];
}

export function itemRegions(item: NewsItem): string[] {
  return item.tags?.region ?? [];
}

export function itemEventClass(item: NewsItem): string {
  return item.event_class || item.tags?.event_class || 'other';
}

export function itemSymbols(item: NewsItem): string[] {
  const values = [...(item.symbols ?? [])];
  for (const entity of item.entities ?? []) {
    if (entity.symbol) values.push(entity.symbol);
  }
  return Array.from(new Set(values.filter(Boolean))) as string[];
}
