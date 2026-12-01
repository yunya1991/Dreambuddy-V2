// ============================================
// Fundamental 域客户端 — 基本面域 API
// ============================================

import api from '../../api-client';
import type { PredictionMarketEnvelope, PredictionMarketMeta } from '../../prediction-market';

export type { PredictionMarketEnvelope, PredictionMarketMeta } from '../../prediction-market';

export interface FundamentalSnapshot {
  [key: string]: unknown;
}

export interface PredictionMarketItem {
  rank: number;
  market_uid: string;
  outcome_uid: string;
  venue: 'polymarket' | 'kalshi';
  event_title: string;
  market_question: string;
  outcome_label: string;
  canonical_category?: string | null;
  topics?: string[];
  symbols?: string[];
  implied_probability: number;
  price_basis: string;
  bid: number;
  ask: number;
  spread: number;
  last?: number | null;
  probability_change_24h: number;
  baseline_at: string;
  volume_24h: number;
  volume_unit?: string | null;
  notional_usd?: number | null;
  open_interest?: number | null;
  liquidity?: number | null;
  close_time: string;
  quote_ts: string;
  received_at: string;
  quote_age_s: number;
  snapshot_age_s: number;
  heat_score: number;
  score_version: string;
  components: Record<string, number>;
  quality_flags: string[];
  missing_fields: string[];
  degraded: boolean;
  source_url: string;
}

export interface PredictionMarketHotlistData {
  items: PredictionMarketItem[];
  as_of: string;
  score_version: string;
  [key: string]: unknown;
}

export interface PredictionOutcomeDetail {
  outcome_uid: string;
  source_outcome_id?: string;
  label: string;
  ordinal?: number;
  quote?: {
    bid?: number | null;
    ask?: number | null;
    mid?: number | null;
    last?: number | null;
    price_basis?: string;
    quality_flags?: string[];
  } | null;
}

export interface PredictionMarketDetailData {
  market_uid: string;
  question?: string;
  description?: string;
  rules_text?: string | null;
  resolution_source?: string | null;
  market_version_id?: string;
  outcomes: PredictionOutcomeDetail[];
  links?: Array<Record<string, unknown>>;
  [key: string]: unknown;
}

export interface PredictionHistoryPoint {
  source_ts: string;
  mid?: number | null;
  bid?: number | null;
  ask?: number | null;
  close?: number | null;
  [key: string]: unknown;
}

export interface PredictionMarketHistoryData {
  outcome_uid: string;
  interval?: string;
  requested_interval?: string;
  fallback_interval?: string;
  points: PredictionHistoryPoint[];
  quality_flags?: string[];
  gaps?: Array<{ start: string; end: string }>;
  [key: string]: unknown;
}

export interface PredictionMarketFilters {
  venues?: string[];
  category?: string;
  topic?: string;
  symbol?: string;
  query?: string;
  q?: string;
  entity?: string;
  standard_event?: string;
  close_after?: string;
  close_before?: string;
  sort?: string;
  order?: string;
  limit?: number;
  group_by_market?: boolean;
  active_only?: boolean;
  as_of?: string;
  score_version?: string;
}

export interface PredictionHistoryFilters {
  outcome_uid: string;
  start: string;
  end: string;
  as_of?: string;
  interval?: string;
  strict_history?: boolean;
}

function queryString(values: Record<string, unknown>): string {
  const params = new URLSearchParams();
  Object.entries(values).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return;
    params.set(key, Array.isArray(value) ? value.join(',') : String(value));
  });
  const encoded = params.toString();
  return encoded ? `?${encoded}` : '';
}

async function predictionRequest<T>(
  operation: 'hotlist' | 'search' | 'detail' | 'history',
  values: Record<string, unknown>,
): Promise<PredictionMarketEnvelope<T>> {
  const envelope = await api.envelope<T>(
    `/api/fundamental/prediction-market/${operation}${queryString(values)}`,
    { method: 'GET' },
  );
  return {
    ok: envelope.success,
    data: envelope.data ?? null,
    error_code: envelope.error_code ?? null,
    meta: (envelope.meta ?? {}) as PredictionMarketMeta,
  };
}

export const fundamentalApi = {
  /** 获取基本面快照 */
  getSnapshot: () =>
    api.get<FundamentalSnapshot>('/api/fundamental/snapshot'),

  getPredictionMarketHotlist: (filters: PredictionMarketFilters = {}) =>
    predictionRequest<PredictionMarketHotlistData>('hotlist', { ...filters }),

  getPredictionMarketSearch: (filters: PredictionMarketFilters = {}) =>
    predictionRequest<{ items: Array<Record<string, unknown>> }>('search', { ...filters }),

  getPredictionMarketDetail: (marketUid: string, asOf?: string) =>
    predictionRequest<PredictionMarketDetailData>('detail', { market_uid: marketUid, as_of: asOf }),

  getPredictionMarketHistory: (filters: PredictionHistoryFilters) =>
    predictionRequest<PredictionMarketHistoryData>('history', { ...filters }),
};
