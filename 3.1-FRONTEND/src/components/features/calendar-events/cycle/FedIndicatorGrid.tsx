'use client';

interface FedIndicatorGridProps {
  features: Record<string, unknown>;
}

type IndicatorId = 'yield_curve' | 'inflation' | 'sahm' | 'nfci' | 'policy_path';

const INDICATORS: Array<{
  id: IndicatorId;
  label: string;
  keys: string[];
  hint: string;
}> = [
  {
    id: 'yield_curve',
    label: '收益率曲线 10Y–2Y',
    keys: ['yield_curve_10y2y', 't10y2y'],
    hint: '期限利差，百分点',
  },
  {
    id: 'inflation',
    label: '通胀动量',
    keys: ['inflation_3m_annualized', 'core_pce_3m_annualized', 'cpi_yoy'],
    hint: '可得序列的 3M 折年 / YoY',
  },
  {
    id: 'sahm',
    label: '就业 Sahm',
    keys: ['sahm', 'sahm_rule', 'employment_sahm'],
    hint: '就业恶化观察值',
  },
  {
    id: 'nfci',
    label: 'NFCI',
    keys: ['nfci'],
    hint: '金融条件指数',
  },
  {
    id: 'policy_path',
    label: '政策路径',
    keys: ['policy_path_bps', 'fed_policy_path_bps', 'pm_implied_bps'],
    hint: '市场隐含路径，bps',
  },
];

function numeric(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

function firstValue(features: Record<string, unknown>, keys: string[]): number | null {
  for (const key of keys) {
    const value = features[key];
    if (numeric(value)) return value;
  }
  return null;
}

function display(id: IndicatorId, value: number | null): string {
  if (value === null) return '—';
  if (id === 'inflation') return `${(value * 100).toFixed(2)}%`;
  if (id === 'policy_path') return `${value.toFixed(0)} bps`;
  return value.toFixed(2);
}

export function FedIndicatorGrid({ features }: FedIndicatorGridProps) {
  return (
    <div
      data-testid="fed-indicator-grid"
      className="grid min-w-0 grid-cols-2 md:grid-cols-3 xl:grid-cols-5 gap-2"
    >
      {INDICATORS.map((indicator) => {
        const value = firstValue(features, indicator.keys);
        return (
          <article
            key={indicator.id}
            data-testid={`fed-indicator-${indicator.id}`}
            className="min-w-0 rounded-lg border border-slate-700/50 bg-slate-800/30 p-2.5"
          >
            <div className="text-[10px] text-slate-500">{indicator.label}</div>
            <div className="mt-1 break-all text-sm font-semibold text-slate-200">
              {display(indicator.id, value)}
            </div>
            <div className="mt-1 text-[10px] text-slate-500">{indicator.hint}</div>
            <div className="mt-1 text-[9px] text-slate-600">快照 n=1</div>
          </article>
        );
      })}
    </div>
  );
}

export default FedIndicatorGrid;
