// ============================================
// Cycle Valuation 域客户端 — Tab2「周期估值策略」
// ============================================
// 两个数据源，职责严格分离：
// - /api/cycle/forecast       → 仅 P1 四周期相位（62 域产物，前端只经 HTTP 读）
// - /api/trading-ranking/cycle-valuation → P2/P3/P4（14 域 BFF，已排序并截断 Top5）
// 前端不做任何排序/归一：后端给什么就渲染什么。

import type { ForecastPhase } from '@/lib/cycle-forecast';

export interface CycleValuationClassRow {
  asset: string;
  rel_delta: number;
  target_pct: number;
  saa_pct: number;
}

export interface CycleValuationAllocation {
  status: string;
  reason: string | null;
  as_of_quarter: string | null;
  generated_at: string | null;
  saa_version: string | null;
  prior_level: string | null;
  band: { status: string | null; hit: string[] };
  classes: CycleValuationClassRow[];
  total_classes: number;
}

export interface CycleValuationCoinRow {
  symbol: string | null;
  tier: string | null;
  v: number | null;
  percentile: number | null;
  reason: string | null;
}

export interface CycleValuationRankBlock {
  status: string;
  reason: string | null;
  as_of: string | null;
  coins: CycleValuationCoinRow[];
  total_ranked: number;
}

export interface CycleValuationTechRow {
  symbol: string | null;
  tech_conf: number | null;
  tech_tier: string | null;
  tech_main: string | null;
  /** 资产类别：`us_stock`＝美股代币（仅展示，不进 V15 下单）；`crypto`＝加密 */
  asset_class?: string | null;
}

export interface CycleValuationTechBlock {
  status: string;
  reason: string | null;
  /** 数据来源：shadow＝影子日志；decisions＝14 域 v15-api 实时决策回落 */
  source?: string | null;
  as_of: string | null;
  coins: CycleValuationTechRow[];
  total_ranked: number;
}

export interface CycleValuationPayload {
  success: boolean;
  schema: string;
  generated_at?: string;
  degraded: boolean;
  degraded_reasons: string[];
  allocation: CycleValuationAllocation | null;
  valuation: CycleValuationRankBlock | null;
  technical: CycleValuationTechBlock | null;
}

/** 拉取 P2/P3/P4；503/失败返回 null（各区块走空态） */
export async function fetchCycleValuation(): Promise<CycleValuationPayload | null> {
  try {
    const res = await fetch('/api/trading-ranking/cycle-valuation', { cache: 'no-store' });
    if (!res.ok) return null;
    const body = (await res.json()) as CycleValuationPayload;
    if (!body || typeof body !== 'object') return null;
    return body;
  } catch {
    return null;
  }
}

/** 拉取 P1 四周期相位；产物缺失/schema 不符返回 null（区块走空态） */
export async function fetchCycleForecastPhases(): Promise<ForecastPhase[] | null> {
  try {
    const res = await fetch('/api/cycle/forecast', { cache: 'no-store' });
    if (!res.ok) return null;
    const body = (await res.json()) as { success?: boolean; data?: { phases?: unknown } };
    if (!body?.success || !body.data) return null;
    const phases = body.data.phases;
    return Array.isArray(phases) ? (phases as ForecastPhase[]) : null;
  } catch {
    return null;
  }
}

export const cycleValuationApi = {
  view: fetchCycleValuation,
  phases: fetchCycleForecastPhases,
};
