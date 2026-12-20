'use client';

// 周期嵌套系统（N2 · 子页 B）
// 来源：/api/cycle/theory → data.nesting_view（N1 产物，白名单透传）
// 红线：只渲染、零重算；不含方向量（direction 恒 null）；无汇总分；不进入任何计权
// 版式对齐 DESIGN-62 L259-334：单卡内 M1 相位条 / M2 共位矩阵 / M3 约束提示条 / M4 双口径徽标

import { useTheoryCycle } from './useTheoryCycle';
import type { NestingLayer, NestingView, ResonancePair } from './useTheoryCycle';
import { CycleNestingEvidence } from './CycleNestingEvidence';

const CYCLE_LABEL: Record<string, string> = {
  kondratieff: '康波',
  kuznets: '库兹涅茨',
  juglar: '朱格拉',
  kitchin: '基钦',
};

const HALF_LABEL: Record<string, string> = {
  first: '前半',
  second: '后半',
};

const PHASE_LABEL: Record<string, string> = {
  depression: '萧条',
  recession: '衰退',
  recovery: '复苏',
  prosperity: '繁荣',
  expansion: '扩张',
  contraction: '收缩',
};

const VERDICT_LABEL: Record<string, string> = {
  inconclusive: '数据不可判定',
  supports_6: '支持 1:3:6:18',
  supports_9: '支持 1:3:9:18',
  both_violation: '双口径皆违例',
};

const TIER_LABEL: Record<string, string> = {
  strong: 'strong',
  medium: 'medium',
  weak: 'weak',
};

const PAIR_STYLE: Record<string, string> = {
  强共位: 'border-emerald-500/45 bg-emerald-500/10 text-emerald-300',
  同段: 'border-slate-800 bg-slate-900/50 text-slate-200',
  异段: 'border-slate-800 bg-slate-900/50 text-slate-500',
};

function fmt(v: number | null, digits = 2): string {
  return typeof v === 'number' && Number.isFinite(v) ? v.toFixed(digits) : '—';
}

function Code({ children }: { children: React.ReactNode }) {
  return <code className="font-mono text-slate-300">{children}</code>;
}

function GrayCard({ title, reason }: { title: string; reason: string }) {
  return (
    <div className="rounded-lg border border-slate-800 bg-slate-900/40 p-3">
      <div className="text-[11.5px] font-semibold text-slate-300">{title}</div>
      <div className="mt-1 text-[10px] text-slate-500">{reason}</div>
    </div>
  );
}

function pairOf(pairs: ResonancePair[], a: string, b: string): ResonancePair | undefined {
  return pairs.find((p) => (p.a === a && p.b === b) || (p.a === b && p.b === a));
}

/** M1 轨道：25/50/75 三刻度 + 后半段底纹 + 当前相位圆点（不换算角度、不给方向） */
function Track({ layer }: { layer: NestingLayer }) {
  const deg = layer.phase_deg;
  const pos = typeof deg === 'number' ? Math.max(0, Math.min(1, deg / 360)) : null;
  const half = layer.phase_half;
  return (
    <div className="grid grid-cols-[150px_1fr_118px] items-center gap-3 border-t border-dashed border-slate-800/60 py-1.5 first:border-t-0">
      <div className="text-[11.5px] text-slate-200">
        {CYCLE_LABEL[layer.cycle ?? ''] ?? layer.cycle ?? '—'}
        <small className="block text-[9.5px] font-normal text-slate-500">
          {layer.source ?? '—'} · {fmt(layer.period_years, 2)}y
          {layer.disputed ? ' · 存争议' : ''}
        </small>
      </div>
      <div className="relative h-3.5 rounded-full border border-slate-800 bg-slate-500/10">
        <span className="absolute inset-y-0 left-1/2 right-0 rounded-r-full border-l border-dashed border-slate-500/25 bg-slate-500/[0.07]" />
        {[25, 50, 75].map((tick) => (
          <span key={tick} className="absolute inset-y-0.5 w-px bg-slate-500/30" style={{ left: `${tick}%` }} />
        ))}
        {pos !== null && (
          <span
            className="absolute top-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-[#0b1120] bg-indigo-400 shadow-[0_0_0_1px_rgba(129,140,248,0.6)]"
            style={{ left: `${(pos * 100).toFixed(2)}%` }}
          />
        )}
      </div>
      <div className="text-right text-[10.5px] text-slate-400">
        <span className="font-mono">{fmt(deg, 1)}°</span>
        <span
          className={`ml-1.5 inline-block rounded-full border px-1.5 py-px text-[9px] ${
            half === 'second'
              ? 'border-amber-500/40 text-amber-300'
              : half === 'first'
                ? 'border-indigo-400/40 text-indigo-300'
                : 'border-slate-700 text-slate-500'
          }`}
        >
          {HALF_LABEL[half ?? ''] ?? '半段未定'}
        </span>
      </div>
    </div>
  );
}

export function CycleNestingSystem() {
  const query = useTheoryCycle();
  const data = query.data?.success ? query.data.data : undefined;
  const nv = data?.nesting_view ?? null;

  // 嵌套主视图缺失时只灰显本块；验证区（V1/V2）与 nesting_view 无关，照常渲染
  if (!data) {
    return (
      <div className="space-y-2.5">
        <GrayCard title="周期嵌套系统" reason="40 P1b 产物不可用（fail-open，不补造）" />
        <CycleNestingEvidence />
      </div>
    );
  }
  if (!nv) {
    return (
      <div className="space-y-2.5">
        <GrayCard
          title="周期嵌套系统"
          reason="产物未包含 nesting_view（旧产物或生成失败）；请重跑 40/scripts/p1b_theory_cycle.py，本页不补造"
        />
        <CycleNestingEvidence />
      </div>
    );
  }

  const pairs = nv.resonance.pairs;
  const order = nv.layers.map((l) => l.cycle ?? '').filter((c) => c.length > 0);
  const layerOf = (key: string) => nv.layers.find((l) => l.cycle === key);
  const rc = nv.ratio_check;
  const unstable = rc.sensitivity.verdict_stable === false;
  const flip = rc.sensitivity.flip_at_years;
  const tier = nv.constraint.tier;
  const kondratieff = layerOf('kondratieff');
  const juglar = layerOf('juglar');
  const sourceCycle = CYCLE_LABEL[nv.constraint.source_cycle ?? ''] ?? nv.constraint.source_cycle ?? '—';
  const sourcePhase = PHASE_LABEL[nv.constraint.source_phase ?? ''] ?? nv.constraint.source_phase ?? '—';

  return (
    <div className="space-y-2.5">
      <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3.5">
        <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="text-[13px] font-semibold text-slate-200">四周期嵌套（{nv.schema ?? 'nesting_view.v1'}）</h2>
          <span className="text-[9.5px] text-slate-600">display_only · 不新增 Tab · 不计权</span>
        </div>
        <p className="mb-3 text-[10px] leading-relaxed text-slate-500">
          四层相位并列展示，<b className="text-slate-200">不构成调制关系</b>；约束仅作预期管理提示。
        </p>

        {nv.degraded && (
          <div className="mb-2 rounded border border-amber-600/40 bg-amber-950/25 px-2.5 py-1.5 text-[10px] text-amber-300">
            降级：{nv.degraded}（数值区已隐藏，其余相位照常展示）
          </div>
        )}

        {/* M1 相位条 */}
        <div className="mb-1 text-[11px] text-slate-500">M1 相位条 · 各层在自身周期的位置</div>
        <div>
          {nv.layers.length ? (
            nv.layers.map((l, i) => <Track key={l.cycle ?? `layer-${i}`} layer={l} />)
          ) : (
            <div className="text-[10px] text-slate-600">产物未提供 layers（不补造）</div>
          )}
        </div>
        <p className="mt-2 text-[10px] leading-relaxed text-slate-500">
          半段标记表示「走到自身周期的前半/后半」，<b className="text-slate-200">不表示涨跌方向</b>
          （direction 恒 null）。
        </p>

        <div className="my-3 h-px bg-slate-800" />

        {/* M2 共位矩阵 */}
        <div className="mb-2 text-[11px] text-slate-500">M2 共位矩阵 · 悬停看 pos_gap（几何量，不表示统计相关性）</div>
        {pairs ? (
          <div className="overflow-x-auto">
            <table className="w-full border-separate border-spacing-1.5 text-[11px]">
              <thead>
                <tr>
                  <th className="w-[132px]" />
                  {order.map((c) => (
                    <th key={`h-${c}`} className="pb-0.5 text-center text-[10px] font-normal text-slate-500">
                      {CYCLE_LABEL[c] ?? c}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {order.map((row) => (
                  <tr key={`r-${row}`}>
                    <td className="w-[132px] text-[11px] text-slate-400">{CYCLE_LABEL[row] ?? row}</td>
                    {order.map((col) => {
                      if (row === col) {
                        return (
                          <td
                            key={`c-${row}-${col}`}
                            className="rounded-lg border border-dashed border-slate-800 bg-slate-500/5 px-1.5 py-2 text-center text-slate-600"
                          >
                            —
                          </td>
                        );
                      }
                      const p = pairOf(pairs, row, col);
                      const cls = p?.label
                        ? PAIR_STYLE[p.label] ?? 'border-slate-800 bg-slate-900/50 text-slate-300'
                        : 'border-slate-800 bg-slate-900/50 text-slate-600';
                      return (
                        <td
                          key={`c-${row}-${col}`}
                          title={p ? `pos_gap ${fmt(p.pos_gap, 3)}` : undefined}
                          className={`rounded-lg border px-1.5 py-2 text-center ${cls}`}
                        >
                          {p ? (
                            <>
                              <b className="block text-[11px] font-semibold">{p.label ?? '—'}</b>
                              <s className="mt-0.5 block text-[9px] font-normal no-underline opacity-80">
                                {fmt(p.pos_gap, 3)}
                              </s>
                            </>
                          ) : (
                            '—'
                          )}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="text-[10px] text-amber-300">产物共位对异常（非 6 条），矩阵整块灰显、不补造</div>
        )}
        <p className="mt-1.5 text-[10px] leading-relaxed text-slate-500">
          共位为几何量：各层 0 点由各自台账定义，不共享日历锚。
        </p>

        <div className="my-3 h-px bg-slate-800" />

        {/* M3 约束提示条 */}
        <div className="mb-2 text-[11px] text-slate-500">M3 约束提示条</div>
        <div
          className={`rounded-lg border-l-[3px] px-3.5 py-3 ${
            tier === 'strong'
              ? 'border-amber-500 bg-amber-500/10'
              : tier === 'medium'
                ? 'border-sky-500 bg-sky-500/10'
                : 'border-slate-600 bg-slate-800/20'
          }`}
        >
          <div
            className={`flex flex-wrap items-center gap-2 text-[11.5px] font-semibold ${
              tier === 'strong' ? 'text-amber-200' : tier === 'medium' ? 'text-sky-200' : 'text-slate-300'
            }`}
          >
            <span>
              档位 {TIER_LABEL[tier ?? ''] ?? '未生成'} · 来源 {sourceCycle}
              {sourcePhase}
            </span>
            <span className="ml-auto rounded border border-slate-700 bg-slate-900/60 px-1.5 py-0.5 font-mono text-[9px] font-normal text-slate-400">
              historical_n = {nv.constraint.historical_n ?? '—'} · 证据 {nv.constraint.evidence_level ?? '—'}
            </span>
          </div>
          <p className="mt-1.5 text-[11px] leading-relaxed text-slate-300">
            {nv.constraint.note ?? '产物未提供说明文案（不生成）'}
          </p>
        </div>

        <div className="my-3 h-px bg-slate-800" />

        {/* M4 双口径徽标 */}
        <div className="mb-2 text-[11px] text-slate-500">M4 双口径徽标（6 / 9）</div>
        {nv.degraded ? (
          <div className="text-[10px] text-slate-600">降级中：比值与结论暂不展示</div>
        ) : (
          <div className="flex flex-wrap items-center gap-3 rounded-lg border border-slate-800 bg-slate-900/55 px-3.5 py-3">
            <span
              className={`rounded border px-2.5 py-1 text-[11.5px] font-semibold ${
                unstable
                  ? 'border-amber-500/45 bg-amber-500/10 text-amber-300'
                  : 'border-slate-600/60 bg-slate-700/25 text-slate-200'
              }`}
            >
              {unstable ? '结论不稳（依赖康波分期口径）' : (VERDICT_LABEL[rc.ratio_verdict ?? ''] ?? rc.ratio_verdict ?? '未计算')}
            </span>
            <span className="text-[10.5px] leading-relaxed text-slate-500">
              r = juglar <Code>{fmt(juglar?.period_years ?? null, 2)}</Code> ÷{' '}
              <Code>{fmt(kondratieff?.period_years ?? null, 1)}</Code> = <Code>{fmt(rc.ratio_observed, 4)}</Code> · 按 6{' '}
              <Code>{rc.verdict_by_6 ?? '—'}</Code> / 按 9 <Code>{rc.verdict_by_9 ?? '—'}</Code> · 原始{' '}
              <Code>{rc.ratio_verdict_raw ?? '—'}</Code>
              {unstable && flip !== null ? (
                <>
                  {' '}
                  · 分母 ≥ <Code>{fmt(flip, 1)}y</Code> 翻转 → <Code>verdict_stable=false</Code> 覆盖四态文案
                </>
              ) : null}
            </span>
          </div>
        )}
      </div>

      {/* 验证区（只读旁证 · 不计权 · 不写任何产物） */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3.5">
        <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="text-[13px] font-semibold text-slate-200">验证区 · 旁证不计权</h2>
          <span className="text-[9.5px] text-slate-600">只读既有能力，不写任何产物</span>
        </div>
        <CycleNestingEvidence />
      </div>

      {nv.tech_regime.current && (
        <div className="text-[9.5px] leading-relaxed text-slate-600">
          技术范式（事后归因，不预测时点）：当前 {nv.tech_regime.current} · 簇 {nv.tech_regime.cluster.join(' / ') || '—'} · 下一候选{' '}
          {nv.tech_regime.next_candidate ?? '—'}（证据 {nv.tech_regime.evidence_level ?? '—'}）
        </div>
      )}
    </div>
  );
}

export default CycleNestingSystem;
