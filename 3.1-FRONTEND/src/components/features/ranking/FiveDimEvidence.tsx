'use client';

// ============================================
// 五维证据 — 荐币三组件的增量信息块
// 位置：决策卡「推演」之后追加，不改动原有 7 个 Tab
// 数据：全部来自后端 dimReasons，前端零计算、零排序
// ============================================

import React from 'react';
import { FiveDimScores } from './types';

const DIM_LABELS: Array<{ key: keyof FiveDimScores; label: string }> = [
  { key: 'macro', label: '宏观' },
  { key: 'event', label: '事件' },
  { key: 'sector', label: '赛道' },
  { key: 'earnings', label: '财报' },
  { key: 'tech', label: '技术' },
];

export interface FiveDimEvidenceProps {
  fiveDim?: FiveDimScores | null;
  dimReasons?: Record<string, string> | null;
  missingDims?: string[] | null;
  stars?: number | null;
  signalStrength?: number;
  conflict?: boolean;
}

export function FiveDimEvidence({
  fiveDim,
  dimReasons,
  stars,
  signalStrength,
  conflict,
}: FiveDimEvidenceProps) {
  // 旧数据无五维字段时整块不渲染，保证原有卡片完全不变
  if (!fiveDim) return null;

  const available = DIM_LABELS.filter(({ key }) => typeof fiveDim[key] === 'number');
  const total = available.reduce((sum, { key }) => sum + Number(fiveDim[key] ?? 0), 0);

  return (
    <div className="mt-3 rounded-lg border border-cyan-500/25 bg-cyan-500/5 p-3">
      <div className="mb-2 flex items-center gap-2">
        <span className="text-xs font-medium text-cyan-200">五维证据</span>
        {typeof stars === 'number' && (
          <span className="text-[10px] text-amber-300">{'★'.repeat(Math.round(stars))}</span>
        )}
        <span className="ml-auto text-[10px] text-slate-500">
          {total}/{available.length * 2} 分
          {typeof signalStrength === 'number' ? ` · 强度 ${signalStrength}%` : ''}
        </span>
      </div>
      <div className="space-y-1">
        {DIM_LABELS.map(({ key, label }) => {
          const value = fiveDim[key];
          const missing = value === null || value === undefined;
          const reason = dimReasons?.[key];
          return (
            <div key={key} className="grid grid-cols-[40px_24px_1fr] items-baseline gap-2 text-[11px]">
              <span className="text-slate-400">{label}</span>
              <span
                className={
                  missing
                    ? 'text-center text-slate-600'
                    : value === 0
                      ? 'text-center text-rose-400'
                      : 'text-center text-emerald-400'
                }
              >
                {missing ? '—' : value}
              </span>
              <span className={missing ? 'text-slate-500' : 'text-slate-300'}>
                {reason || (missing ? '无源' : '')}
              </span>
            </div>
          );
        })}
      </div>
      {conflict && (
        <div className="mt-2 text-[10px] text-amber-400">
          ⚠ 决策卡方向与榜单方向冲突，价位指引已清空
        </div>
      )}
    </div>
  );
}
