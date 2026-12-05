'use client';

import React, { useState } from 'react';
import { createPortal } from 'react-dom';

// 「隐含概率」注解：前端多处展示该字段，统一口径避免歧义。
export const IMPLIED_PROBABILITY_HINT =
  '隐含概率 = 该命题 YES 合约的中间价 (bid+ask)/2，代表预测市场用真金白银投票出的共识概率，不是系统预测；成交量和流动性小的市场噪声较大。';

export const IMPLIED_PROBABILITY_NOTE =
  '隐含概率 = YES 合约中间价 (bid+ask)/2，代表市场共识概率，非系统预测；量小/价差大时参考价值有限。';

export function ImpliedProbabilityHint() {
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);

  const show = (el: HTMLElement) => {
    const rect = el.getBoundingClientRect();
    const width = 300;
    setPos({
      left: Math.max(8, Math.min(rect.left, window.innerWidth - width - 8)),
      top: rect.bottom + 8,
    });
  };

  return (
    <>
      <span
        className="ml-1 cursor-help text-slate-500 hover:text-slate-300"
        aria-label={IMPLIED_PROBABILITY_HINT}
        tabIndex={0}
        onMouseEnter={(e) => show(e.currentTarget)}
        onFocus={(e) => show(e.currentTarget)}
        onMouseLeave={() => setPos(null)}
        onBlur={() => setPos(null)}
      >
        ⓘ
      </span>
      {pos &&
        typeof document !== 'undefined' &&
        createPortal(
          <div
            role="tooltip"
            style={{ position: 'fixed', left: pos.left, top: pos.top, width: 300, zIndex: 9999 }}
            className="rounded-md border border-slate-700 bg-slate-900/95 p-2.5 text-[11px] leading-relaxed text-slate-300 shadow-xl"
          >
            {IMPLIED_PROBABILITY_HINT}
          </div>,
          document.body,
        )}
    </>
  );
}
