'use client';

// 周期嵌套系统（N2 · 子页 B）
// 来源：/api/cycle/theory → data.nesting_view（N1 产物，白名单透传）
// 红线：只渲染、零重算；不含方向量（direction 恒 null）；无汇总分；不进入任何计权

import { useTheoryCycle } from './useTheoryCycle';
import type { NestingView, ResonancePair } from './useTheoryCycle';

const CYCLE_LABEL: Record<string, string> = {
  kondratieff: '康波',
  kuznets: '库兹涅茨',
  juglar: '朱格拉',
  kitchin: '基钦',
};

const HALF_LABEL: Record<string, string> = {
  first: '前半段',
  second: '后半段',
};

const TIER_STYLE: Record<string, { border: string; bg: string; text: string; label: string }> = {
  strong: {
    border: 'border-amber-600/45',
    bg: 'bg-amber-600/10',
    text: 'text-amber-200',
    label: '强约束档',
  },
  medium: {
    border: 'border-sky-600/45',
    bg: 'bg-sky-600/10',
    text: 'text-sky-200',
    label: '中约束档',
  },
  weak: {
    border: 'border-slate-600/60',
    bg: 'bg-slate-700/20',
    text: 'text-slate-300',
    label: '弱约束档',
  },
};

const VERDICT_LABEL: Record<string, string> = {
  inconclusive: '数据不可判定',
  supports_6: '支持 1:3:6:18',
  supports_9: '支持 1:3:9:18',
  both_violation: '双口径皆违例',
};

const PAIR_STYLE: Record<string, string> = {
  强共位: 'bg-sky-500/25 text-sky-100 border-sky-400/45',
  同段: 'bg-slate-600/25 text-slate-200 border-slate-500/40',
  异段: 'bg-slate-800/50 text-slate-400 border-slate-700/60',
};

function fmt(v: number | null, digits = 2): string {
  return typeof v === 'number' && Number.isFinite(v) ? v.toFixed(digits) : '—';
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

function PhaseBar({ layer }: { layer: NestingView['layers'][number] }) {
  const deg = layer.phase_deg;
  const pos = typeof deg === 'number' ? Math.max(0, Math.min(1, deg / 360)) : null;
  return (
    <div className="flex items-center gap-2">
      <div className="w-16 shrink-0 text-[10px] text-slate-400">{CYCLE_LABEL[layer.cycle ?? ''] ?? layer.cycle ?? '—'}</div>
      <div className="relative h-3 flex-1 overflow-hidden rounded-full border border-slate-800 bg-[#0a1526]">
        <div className="absolute inset-y-0 left-0 bg-slate-600/25" style={{ width: '50%' }} />
        <div className="absolute inset-y-0 left-1/2 w-px bg-slate-500/50" />
        {pos !== null && (
          <div className="absolute -top-0.5 bottom-0 w-0.5 bg-sky-300" style={{ left: `calc(${(pos * 100).toFixed(2)}% - 1px)` }} />
        )}
      </div>
      <div className="w-24 shrink-0 text-right font-mono text-[9.5px] text-slate-500">
        {layer.phase ?? '—'} · {HALF_LABEL[layer.phase_half ?? ''] ?? '—'}
      </div>
      <div className="w-12 shrink-0 text-right font-mono text-[9.5px] text-slate-500">
        {fmt(deg, 1)}°
      </div>
    </div>
  );
}

export function CycleNestingSystem() {
  const query = useTheoryCycle();
  const data = query.data?.success ? query.data.data : undefined;
  const nv = data?.nesting_view ?? null;

  if (!data) {
    return <GrayCard title="周期嵌套系统" reason="40 P1b 产物不可用（fail-open，不补造）" />;
  }
  if (!nv) {
    return (
      <GrayCard
        title="周期嵌套系统"
        reason="产物未包含 nesting_view（旧产物或生成失败）；请重跑 40/scripts/p1b_theory_cycle.py，本页不补造"
      />
    );
  }

  const pairs = nv.resonance.pairs;
  const order = nv.layers.map((l) => l.cycle ?? '').filter((c) => c.length > 0);
  const rc = nv.ratio_check;
  const unstable = rc.sensitivity.verdict_stable === false;
  const tier = nv.constraint.tier ? TIER_STYLE[nv.constraint.tier] : undefined;

  return (
    <div className="space-y-2.5">
      <div className="rounded border border-slate-800 bg-slate-900/40 px-2.5 py-1.5 text-[9.5px] text-slate-500">
        {nv.schema ?? 'nesting_view.v1'} · 生成 {nv.generated_at?.slice(0, 19).replace('T', ' ') ?? '—'} ·
        「共振」仅指几何共位（各自在自身周期的第几段），<span className="text-slate-300">不表示方向、不表示统计相关、不预示走势</span>
      </div>

      {nv.degraded && (
        <div className="rounded border border-amber-600/40 bg-amber-950/25 px-2.5 py-1.5 text-[10px] text-amber-300">
          降级：{nv.degraded}（数值区已隐藏，其余相位照常展示）
        </div>
      )}

      {/* M1 相位条 */}
      <div className="rounded-lg border border-slate-800 bg-slate-900/40 p-3">
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <span className="text-[11.5px] font-semibold text-slate-200">M1 · 四层相位位置</span>
          <span className="rounded border border-slate-700 bg-slate-800/60 px-1.5 py-0.5 text-[9.5px] text-slate-400">
            位置 = phase_deg / 360
          </span>
          <span className="text-[9.5px] text-slate-600">竖线 = 当前在自身周期的位置；不换算角度、不给方向</span>
        </div>
        <div className="space-y-1.5">
          {nv.layers.length ? (
            nv.layers.map((l, i) => <PhaseBar key={l.cycle ?? `layer-${i}`} layer={l} />)
          ) : (
            <div className="text-[10px] text-slate-600">产物未提供 layers（不补造）</div>
          )}
        </div>
        {!nv.degraded && (
          <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[9.5px] text-slate-600">
            {nv.layers.map((l) => (
              <span key={`meta-${l.cycle ?? ''}`} className="font-mono">
                {CYCLE_LABEL[l.cycle ?? ''] ?? l.cycle}: {fmt(l.period_years, 2)}y
                {l.disputed ? ' · 存争议' : ''}
                {l.credibility ? ` · 证据 ${l.credibility}` : ''}
              </span>
            ))}
          </div>
        )}
      </div>

      {/* M2 共位矩阵 */}
      <div className="rounded-lg border border-slate-800 bg-slate-900/40 p-3">
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <span className="text-[11.5px] font-semibold text-slate-200">M2 · 共位矩阵（4×4，恰 6 对）</span>
          <span className="rounded border border-slate-700 bg-slate-800/60 px-1.5 py-0.5 text-[9.5px] text-slate-400">
            {nv.resonance.metric_kind ?? 'geometric'} · 阈值来源 {nv.resonance.threshold_source ?? 'convention'}
          </span>
          <span className="text-[9.5px] text-slate-600">强共位 = 同段且 pos_gap &lt; 0.15；不给总分</span>
        </div>
        {pairs ? (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-[9.5px]">
              <thead>
                <tr>
                  <th className="border border-slate-800 px-1.5 py-1 text-left text-slate-500">—</th>
                  {order.map((c) => (
                    <th key={`h-${c}`} className="border border-slate-800 px-1.5 py-1 text-slate-400">
                      {CYCLE_LABEL[c] ?? c}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {order.map((row) => (
                  <tr key={`r-${row}`}>
                    <td className="border border-slate-800 px-1.5 py-1 text-slate-400">{CYCLE_LABEL[row] ?? row}</td>
                    {order.map((col) => {
                      if (row === col) {
                        return (
                          <td key={`c-${row}-${col}`} className="border border-slate-800 bg-slate-800/30 px-1.5 py-1 text-center text-slate-700">
                            ·
                          </td>
                        );
                      }
                      const p = pairOf(pairs, row, col);
                      const cls = p?.label ? PAIR_STYLE[p.label] ?? '' : 'text-slate-600';
                      return (
                        <td key={`c-${row}-${col}`} className={`border border-slate-800 px-1.5 py-1 text-center ${cls}`}>
                          {p ? `${p.label ?? '—'} ${fmt(p.pos_gap, 3)}` : '—'}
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
        <div className="mt-1.5 text-[9px] text-slate-600">
          主导层（按视角）：1y → {CYCLE_LABEL[nv.dominance_by_horizon['1y'] ?? ''] ?? nv.dominance_by_horizon['1y'] ?? '—'} · 3y →{' '}
          {CYCLE_LABEL[nv.dominance_by_horizon['3y'] ?? ''] ?? nv.dominance_by_horizon['3y'] ?? '—'} · 10y →{' '}
          {CYCLE_LABEL[nv.dominance_by_horizon['10y'] ?? ''] ?? nv.dominance_by_horizon['10y'] ?? '—'} · 30y →{' '}
          {CYCLE_LABEL[nv.dominance_by_horizon['30y'] ?? ''] ?? nv.dominance_by_horizon['30y'] ?? '—'}
        </div>
      </div>

      {/* M3 约束档 */}
      <div className={`rounded-lg border p-3 ${tier ? `${tier.border} ${tier.bg}` : 'border-slate-800 bg-slate-900/40'}`}>
        <div className="mb-1.5 flex flex-wrap items-center gap-2">
          <span className="text-[11.5px] font-semibold text-slate-200">M3 · 大周期约束（定性档位，无系数）</span>
          {tier ? (
            <span className={`rounded border px-1.5 py-0.5 text-[9.5px] ${tier.border} ${tier.text}`}>{tier.label}</span>
          ) : (
            <span className="rounded border border-slate-700 bg-slate-800/60 px-1.5 py-0.5 text-[9.5px] text-slate-500">未生成</span>
          )}
          <span className="font-mono text-[9.5px] text-slate-500">
            {nv.constraint.source_cycle ?? '—'} · {nv.constraint.source_phase ?? '—'}
          </span>
        </div>
        <p className="text-[10px] leading-relaxed text-slate-300">{nv.constraint.note ?? '产物未提供说明文案（不生成）'}</p>
        <div className="mt-1 font-mono text-[9px] text-slate-500">
          历史同相位样本 n={nv.constraint.historical_n ?? '—'} · 证据 {nv.constraint.evidence_level ?? '—'} · 档位仅决定配色与文案，不参与任何计算
        </div>
      </div>

      {/* M4 双口径一致性 */}
      <div className="rounded-lg border border-slate-800 bg-slate-900/40 p-3">
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <span className="text-[11.5px] font-semibold text-slate-200">M4 · 双口径一致性（{rc.ratio_contract ?? '1:3:6:18'} vs {rc.ratio_kondratieff_variant ?? '1:3:9:18'}）</span>
          <span className="rounded border border-slate-700 bg-slate-800/60 px-1.5 py-0.5 text-[9.5px] text-slate-400">
            basis {rc.basis ?? 'mean_period_ratio'}
          </span>
        </div>
        {nv.degraded ? (
          <div className="text-[10px] text-slate-600">降级中：比值与结论暂不展示</div>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-[10px] text-slate-400">实测比值</span>
              <span className="font-mono text-[13px] text-slate-100">{fmt(rc.ratio_observed, 4)}</span>
              <span className="font-mono text-[9.5px] text-slate-500">
                6 → {fmt(rc.expected_by_6, 4)}（{rc.verdict_by_6 ?? '—'}） · 9 → {fmt(rc.expected_by_9, 4)}（{rc.verdict_by_9 ?? '—'}）
              </span>
            </div>
            <div className="mt-1.5 flex flex-wrap items-center gap-2">
              <span
                className={`rounded border px-2 py-0.5 text-[10px] ${
                  unstable
                    ? 'border-amber-500/45 bg-amber-500/10 text-amber-200'
                    : 'border-slate-600/60 bg-slate-700/25 text-slate-200'
                }`}
              >
                {unstable ? '结论不稳（敏感性翻转）' : VERDICT_LABEL[rc.ratio_verdict ?? ''] ?? rc.ratio_verdict ?? '未计算'}
              </span>
              {unstable && rc.ratio_verdict_raw && (
                <span className="font-mono text-[9.5px] text-slate-500">
                  点估计原判：{VERDICT_LABEL[rc.ratio_verdict_raw] ?? rc.ratio_verdict_raw}
                </span>
              )}
              {unstable && rc.sensitivity.flip_at_years !== null && (
                <span className="font-mono text-[9.5px] text-slate-500">
                  翻转点 {fmt(rc.sensitivity.flip_at_years, 1)}y · 扫描 {fmt(rc.sensitivity.denominator_range[0] ?? null, 0)}–{fmt(rc.sensitivity.denominator_range[1] ?? null, 0)}y
                </span>
              )}
            </div>
            <div className="mt-2 grid gap-1 sm:grid-cols-3">
              {(['kuznets', 'juglar', 'kitchin'] as const).map((k) => {
                const s = rc.selfcheck[k];
                return (
                  <div key={k} className="rounded border border-slate-800 bg-slate-950/40 px-2 py-1 text-[9.5px]">
                    <div className="text-slate-400">{CYCLE_LABEL[k]}</div>
                    <div className="font-mono text-slate-300">
                      dev {fmt(s.dev, 3)} · margin {fmt(s.margin, 3)}
                    </div>
                    <div className="text-slate-600">
                      {s.near_threshold ? '近阈值' : '正常'} · counts {s.counts ?? '—'} · span {fmt(s.span_years, 1)}y
                    </div>
                  </div>
                );
              })}
            </div>
            <div className="mt-1.5 text-[9px] text-slate-600">
              自洽口径：dev = |counts × mean − span| / span，容差 {fmt(rc.selfcheck_tolerance, 2)}；0.30–0.35 记「近阈值」。比值不裁决两版（55–60y 与 80–90y 永久并存）。
            </div>
          </>
        )}
      </div>

      {/* 验证区（只读旁证 · 不计权 · 不写任何产物） */}
      <div className="grid gap-2 sm:grid-cols-2">
        <div className="rounded-lg border border-dashed border-slate-700 bg-slate-900/25 p-3">
          <div className="flex items-center justify-between gap-2">
            <div className="text-[11px] font-semibold text-slate-300">V1 · 龙头资产统计</div>
            <span className="rounded-full border border-slate-700 px-1.5 py-0.5 text-[9px] text-slate-500">未接入</span>
          </div>
          <div className="mt-1 text-[9.5px] leading-relaxed text-slate-500">
            依赖「数据研究 · 技术图表 › 核心资产走势」只读路由（当前未接入）。层 → 代表资产只做对照读数，不产生信号、不计权、不改变任何推荐。
          </div>
        </div>
        <div className="rounded-lg border border-dashed border-slate-700 bg-slate-900/25 p-3">
          <div className="flex items-center justify-between gap-2">
            <div className="text-[11px] font-semibold text-slate-300">V2 · 新闻聚合</div>
            <span className="rounded-full border border-slate-700 px-1.5 py-0.5 text-[9px] text-slate-500">未接入</span>
          </div>
          <div className="mt-1 text-[9.5px] leading-relaxed text-slate-500">
            「新闻 › 关键词 / 时间窗」需本地令牌（`/api/news/items` 强制 X-Dreambuddy-Local-Token），浏览器侧不可直连；只作叙事旁证，不进入任何产物、不计权、不触发配置变动。
          </div>
        </div>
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
