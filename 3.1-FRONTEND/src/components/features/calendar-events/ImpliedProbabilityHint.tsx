import React from 'react';

// 「隐含概率」注解：前端多处展示该字段，统一口径避免歧义。
export const IMPLIED_PROBABILITY_HINT =
  '隐含概率 = 该命题 YES 合约的中间价 (bid+ask)/2，代表预测市场用真金白银投票出的共识概率，不是系统预测；成交量和流动性小的市场噪声较大。';

export const IMPLIED_PROBABILITY_NOTE =
  '隐含概率 = YES 合约中间价 (bid+ask)/2，代表市场共识概率，非系统预测；量小/价差大时参考价值有限。';

export function ImpliedProbabilityHint() {
  return (
    <span
      className="ml-1 cursor-help text-slate-500 hover:text-slate-300"
      title={IMPLIED_PROBABILITY_HINT}
      aria-label={IMPLIED_PROBABILITY_HINT}
      role="img"
    >
      ⓘ
    </span>
  );
}
