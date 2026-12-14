import api from '@/lib/api-client';
import type {
  CoverageData,
  DetailData,
  HypothesesData,
  MethodsData,
  OverviewData,
} from './types';

const BASE = '/api/fundamental/valuation';

export function getOverview(signal?: AbortSignal): Promise<OverviewData> {
  return api.get<OverviewData>(`${BASE}/overview`, undefined, {
    signal,
    timeout: 65_000,
  });
}

export function getDetail(symbol: string, signal?: AbortSignal): Promise<DetailData> {
  return api.get<DetailData>(`${BASE}/detail`, { symbol }, {
    signal,
    timeout: 35_000,
  });
}

export function getCoverage(signal?: AbortSignal): Promise<CoverageData> {
  return api.get<CoverageData>(`${BASE}/coverage`, undefined, {
    signal,
    timeout: 65_000,
  });
}

export function getHypotheses(signal?: AbortSignal): Promise<HypothesesData> {
  return api.get<HypothesesData>(`${BASE}/hypotheses`, undefined, {
    signal,
    timeout: 35_000,
  });
}

export function getMethods(signal?: AbortSignal): Promise<MethodsData> {
  return api.get<MethodsData>(`${BASE}/methods`, undefined, {
    signal,
    timeout: 35_000,
  });
}
