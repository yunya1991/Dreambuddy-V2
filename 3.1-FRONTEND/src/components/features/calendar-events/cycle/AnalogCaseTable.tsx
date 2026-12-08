'use client';

import { useState } from 'react';

export interface AnalogCase {
  case_id?: string | null;
  release_at: string;
  event_type: string;
  surprise?: number | null;
  regime?: { quadrant?: string | null } | null;
  outcome?: Record<string, number | string | null> | null;
  similarity?: number | { distance?: number | null } | null;
}

interface AnalogCaseTableProps {
  items: AnalogCase[];
}

const QUADRANT_LABELS: Record<string, string> = {
  reflation: '再通胀',
  recovery: '复苏',
  overheat: '过热',
  stagflation: '滞胀',
};

function finite(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

function returnPct(value: unknown): string {
  return finite(value) ? `${(value * 100).toFixed(2)}%` : '—';
}

function similarityText(value: AnalogCase['similarity']): string {
  if (finite(value)) return `${(value * 100).toFixed(1)}%`;
  if (value && finite(value.distance)) return `距离 ${value.distance.toFixed(3)}`;
  return '—';
}

export function AnalogCaseTable({ items }: AnalogCaseTableProps) {
  const [openCase, setOpenCase] = useState<string | null>(null);
  if (items.length === 0) {
    return <div className="text-xs text-slate-500">无符合当前事件类型与资产桶的历史案例。</div>;
  }

  return (
    <div data-testid="analog-case-list" className="min-w-0 max-w-full space-y-2">
      <div className="hidden md:grid md:grid-cols-6 gap-2 px-2 text-[10px] text-slate-500">
        <span>发布日期</span>
        <span>事件</span>
        <span>意外</span>
        <span>象限</span>
        <span>20d 收益</span>
        <span>相似度</span>
      </div>
      {items.map((item, index) => {
        const key = item.case_id || `${item.release_at}-${item.event_type}-${index}`;
        const open = openCase === key;
        const quadrant = item.regime?.quadrant || 'unknown';
        return (
          <article key={key} className="min-w-0 rounded-lg border border-slate-700/50 bg-slate-800/20">
            <button
              type="button"
              aria-expanded={open}
              aria-controls={`case-details-${key}`}
              onClick={() => setOpenCase(open ? null : key)}
              className="grid w-full min-w-0 grid-cols-2 md:grid-cols-6 gap-2 px-2.5 py-2 text-left text-[11px] hover:bg-slate-800/40"
              aria-label={`${open ? '收起' : '展开'}案例 ${item.release_at}`}
            >
              <span className="min-w-0 break-all font-mono text-slate-400">{item.release_at}</span>
              <span className="uppercase text-slate-200">{item.event_type}</span>
              <span className="text-slate-300">
                <span className="md:hidden text-slate-500">意外 </span>
                {finite(item.surprise) ? item.surprise.toFixed(2) : '—'}
              </span>
              <span className="text-indigo-300">{QUADRANT_LABELS[quadrant] || quadrant}</span>
              <span className="text-slate-200">
                <span className="md:hidden text-slate-500">20d </span>
                {returnPct(item.outcome?.car_20d)}
              </span>
              <span className="text-slate-300">
                <span className="md:hidden text-slate-500">相似度 </span>
                {similarityText(item.similarity)}
              </span>
            </button>
            {open && (
              <div
                id={`case-details-${key}`}
                className="min-w-0 border-t border-slate-700/50 bg-slate-900/30 px-2.5 py-2.5"
              >
                <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-[10px] text-slate-500">
                  <span>1/5/20/60 日结局</span>
                  <span>案例 outcome 快照；无逐日路径时不绘制虚构走势</span>
                </div>
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                  {(['1d', '5d', '20d', '60d'] as const).map((horizon) => (
                    <div key={horizon} className="rounded border border-slate-700/40 p-2">
                      <div className="text-[10px] text-slate-500">{horizon} CAR</div>
                      <div className="text-xs font-semibold text-slate-200">
                        {returnPct(item.outcome?.[`car_${horizon}`])}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </article>
        );
      })}
    </div>
  );
}

export default AnalogCaseTable;
