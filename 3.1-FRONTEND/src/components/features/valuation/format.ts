import type { AssetValuationStatus } from '@/lib/valuation/types';

export const STATUS_LABELS: Record<AssetValuationStatus, string> = {
  allowed: '已准入',
  not_allowed: '未准入',
  not_emitted: '待生成',
  method_not_configured: '方法未配置',
  computed_on_demand: '按需试算',
};

export const BLOCKER_LABELS: Record<string, string> = {
  real_weight_below_50pct: '真实权重不足',
  insufficient_history: '历史不足',
  short_history: '短历史（低于完整历史，低置信）',
  insufficient_peers: '可比成员不足',
  quality_missing: '质量数据缺失',
  no_usable_percentile: '无可用分位',
  macro_disabled: '宏观支持未启用',
  beta_unavailable: '宏观 β 不可用',
  asset_adapter_unavailable: '估值适配器未接入',
  v2_disabled: 'v2 未开启',
  schema_unsupported: 'schema 不支持',
  invalid_v2_payload: 'v2 数据损坏',
  symbol_mismatch: '资产标识不一致',
  composite_not_allowed: '合成未准入',
  no_real_method: '无真实可用方法',
  no_weighted_percentile: '无可用加权分位',
  on_demand_unavailable: '按需试算暂不可用',
  not_in_bdsm_snapshot: '未进入 BDSM 快照',
  computed_on_demand: '按需试算',
};

export function formatNumber(value: unknown, digits = 1): string {
  if (value === null || value === undefined || value === '') return '—';
  const number = typeof value === 'number' ? value : Number(value);
  if (!Number.isFinite(number)) return '—';
  return number.toFixed(digits);
}

export function formatRatio(value: unknown, digits = 0): string {
  if (value === null || value === undefined) return '—';
  const number = Number(value);
  if (!Number.isFinite(number)) return '—';
  return `${(number * 100).toFixed(digits)}%`;
}

export function formatInterval(value: unknown): string {
  if (!Array.isArray(value) || value.length !== 2) return '—';
  return `[${formatNumber(value[0], 2)}, ${formatNumber(value[1], 2)}]`;
}

export function formatTime(value: string | null | undefined): string {
  if (!value) return '未知';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toISOString().replace('.000Z', 'Z');
}

export function blockerText(code: string | null | undefined): string {
  if (!code) return '—';
  return BLOCKER_LABELS[code] || code;
}

export function hypothesisStatusLabel(status: string): string {
  switch (status) {
    case 'protocol_not_approved': return '协议未批准';
    case 'insufficient_data': return '数据不足';
    case 'evaluated': return '已检验';
    case 'audit_not_generated': return '审计未生成';
    case 'report_invalid': return '报告无效';
    default: return status || '未知';
  }
}
