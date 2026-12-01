import { randomUUID } from 'crypto';
import { callDshHandler } from './dsh-execution-engine';

export type PredictionMarketOperation = 'hotlist' | 'search' | 'detail' | 'history';

export interface PredictionMarketMeta {
  query_id?: string;
  as_of?: string | null;
  degraded?: boolean;
  stale?: boolean;
  last_success_at?: string | null;
  source_status?: Array<Record<string, unknown>>;
  score_version?: string | null;
  schema_version?: string;
  [key: string]: unknown;
}

export interface PredictionMarketEnvelope<T = unknown> {
  ok: boolean;
  data: T | null;
  error_code: string | null;
  meta: PredictionMarketMeta;
}

type DshResult = {
  ok: boolean;
  data?: unknown;
  error_code?: string | null;
  error?: string;
  meta?: PredictionMarketMeta;
};
type DshCaller = (
  module: string,
  params: Record<string, unknown>,
  timeoutMs: number,
) => Promise<DshResult>;

const COMMANDS: Record<PredictionMarketOperation, string> = {
  hotlist: 'prediction_market_hotlist',
  search: 'prediction_market_search',
  detail: 'prediction_market_detail',
  history: 'prediction_market_history',
};

const STRING_FIELDS: Record<PredictionMarketOperation, string[]> = {
  hotlist: ['category', 'topic', 'symbol', 'query', 'close_after', 'close_before', 'as_of', 'score_version'],
  search: ['q', 'category', 'topic', 'symbol', 'entity', 'standard_event', 'as_of'],
  detail: ['market_uid', 'as_of'],
  history: ['outcome_uid', 'start', 'end', 'as_of', 'interval'],
};

export class PredictionMarketRequestError extends Error {
  readonly code = 'invalid_argument';
  readonly status = 400;

  constructor(message: string) {
    super(message);
    this.name = 'PredictionMarketRequestError';
  }
}

function requiredTime(value: string, field: string): void {
  if (!/(?:Z|[+-]\d{2}:\d{2})$/i.test(value) || !Number.isFinite(Date.parse(value))) {
    throw new PredictionMarketRequestError(`${field} 必须是带时区的 RFC 3339 时间`);
  }
}

function parseBoolean(raw: string, field: string): boolean {
  if (raw === 'true') return true;
  if (raw === 'false') return false;
  throw new PredictionMarketRequestError(`${field} 必须为 true/false`);
}

export function parsePredictionMarketParams(
  operation: string,
  searchParams: URLSearchParams,
): Record<string, unknown> {
  if (!(operation in COMMANDS)) {
    throw new PredictionMarketRequestError(`未知预测市场操作: ${operation}`);
  }
  const op = operation as PredictionMarketOperation;
  const args: Record<string, unknown> = {};
  for (const field of STRING_FIELDS[op]) {
    const value = searchParams.get(field)?.trim();
    if (!value) continue;
    if (['as_of', 'close_after', 'close_before', 'start', 'end'].includes(field)) {
      requiredTime(value, field);
    }
    args[field] = value;
  }

  if (op === 'hotlist' || op === 'search') {
    const venues = searchParams.get('venues')?.trim();
    if (venues) {
      const parsed = venues.split(',').map((item) => item.trim()).filter(Boolean);
      if (!parsed.length || parsed.some((item) => !['polymarket', 'kalshi'].includes(item))) {
        throw new PredictionMarketRequestError('venues 仅支持 polymarket/kalshi');
      }
      args.venues = [...new Set(parsed)].sort();
    }
    const rawLimit = searchParams.get('limit');
    if (rawLimit !== null && rawLimit !== '') {
      const limit = Number(rawLimit);
      if (!Number.isInteger(limit) || limit < 1 || limit > 100) {
        throw new PredictionMarketRequestError('limit 必须位于 [1, 100]');
      }
      args.limit = limit;
    }
  }

  if (op === 'hotlist') {
    const sort = searchParams.get('sort') || 'heat';
    if (!['heat', 'abs_probability_change', 'volume_24h', 'close_time'].includes(sort)) {
      throw new PredictionMarketRequestError('sort 非法');
    }
    if (searchParams.has('sort')) args.sort = sort;
    const order = searchParams.get('order') || (sort === 'close_time' ? 'asc' : 'desc');
    if (!['asc', 'desc'].includes(order)) {
      throw new PredictionMarketRequestError('order 仅支持 asc/desc');
    }
    if (searchParams.has('order') || searchParams.get('sort') === 'close_time') args.order = order;
    const group = searchParams.get('group_by_market');
    if (group !== null && group !== '') args.group_by_market = parseBoolean(group, 'group_by_market');
    if (args.score_version && args.score_version !== 'pm_heat_v1') {
      throw new PredictionMarketRequestError('score_version 仅支持 pm_heat_v1');
    }
  }
  if (op === 'search') {
    const active = searchParams.get('active_only');
    if (active !== null && active !== '') args.active_only = parseBoolean(active, 'active_only');
  }
  if (op === 'detail' && !args.market_uid) {
    throw new PredictionMarketRequestError('market_uid 不能为空');
  }
  if (op === 'history') {
    for (const field of ['outcome_uid', 'start', 'end']) {
      if (!args[field]) throw new PredictionMarketRequestError(`${field} 不能为空`);
    }
    const strict = searchParams.get('strict_history');
    if (strict !== null && strict !== '') args.strict_history = parseBoolean(strict, 'strict_history');
  }
  return args;
}

function errorEnvelope(code: string, reason: string): PredictionMarketEnvelope<null> {
  return {
    ok: false,
    data: null,
    error_code: code,
    meta: {
      query_id: randomUUID(),
      as_of: null,
      degraded: true,
      stale: false,
      last_success_at: null,
      source_status: [],
      schema_version: 'pm_v1',
      reason,
    },
  };
}

export function predictionMarketError(error: unknown): PredictionMarketEnvelope<null> {
  if (error instanceof PredictionMarketRequestError) {
    return errorEnvelope(error.code, error.message);
  }
  return errorEnvelope('internal_unavailable', error instanceof Error ? error.message : String(error));
}

export function predictionMarketHttpStatus(result: PredictionMarketEnvelope): number {
  if (result.ok) return 200;
  if (result.error_code === 'invalid_argument') return 400;
  if (result.error_code === 'not_found') return 404;
  return 503;
}

export function createPredictionMarketQuerier(
  caller: DshCaller = callDshHandler,
  now: () => number = Date.now,
) {
  const cache = new Map<string, { at: number; result: PredictionMarketEnvelope }>();

  return async (
    operation: PredictionMarketOperation,
    searchParams: URLSearchParams,
  ): Promise<PredictionMarketEnvelope> => {
    const args = parsePredictionMarketParams(operation, searchParams);
    const key = JSON.stringify({ operation, args });
    const cached = cache.get(key);
    if (cached && now() - cached.at < 60_000) return cached.result;

    let result: PredictionMarketEnvelope;
    try {
      const raw = await caller(
        'dal_query',
        { command: COMMANDS[operation], ...args },
        10000,
      );
      if (!raw || typeof raw.ok !== 'boolean') {
        result = errorEnvelope('schema_mismatch', 'DSH 返回缺少布尔 ok');
      } else if (raw.ok) {
        result = {
          ok: true,
          data: raw.data ?? null,
          error_code: raw.error_code ?? null,
          meta: raw.meta ?? {},
        };
      } else {
        result = {
          ok: false,
          data: null,
          error_code: raw.error_code || raw.error || 'internal_unavailable',
          meta: raw.meta ?? { degraded: true },
        };
      }
    } catch (error) {
      result = predictionMarketError(error);
    }

    if (result.ok && !result.meta.stale) {
      cache.set(key, { at: now(), result });
      return result;
    }
    if (cached) {
      return {
        ...cached.result,
        meta: { ...cached.result.meta, degraded: true, stale: true },
      };
    }
    return result;
  };
}

export const queryPredictionMarket = createPredictionMarketQuerier();
