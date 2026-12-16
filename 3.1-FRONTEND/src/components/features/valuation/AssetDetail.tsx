'use client';

import Link from 'next/link';
import type { DetailData } from '@/lib/valuation/types';
import { blockerText, formatInterval, formatNumber, formatRatio, formatTime, STATUS_LABELS } from './format';

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-4">
      <h3 className="mb-3 text-xs font-semibold text-slate-300">{title}</h3>
      {children}
    </section>
  );
}

function Metric({ label, value, hint }: { label: string; value: React.ReactNode; hint?: string }) {
  return (
    <div>
      <p className="text-[10px] text-slate-500">{label}</p>
      <p className="mt-1 text-sm font-medium text-slate-200">{value}</p>
      {hint && <p className="mt-0.5 text-[10px] text-slate-500">{hint}</p>}
    </div>
  );
}

function CodeList({ values }: { values: unknown }) {
  const list = Array.isArray(values) ? values.map(String) : [];
  if (!list.length) return <span className="text-xs text-slate-500">无</span>;
  return (
    <div className="flex flex-wrap gap-1.5">
      {Array.from(new Set(list)).map((code) => (
        <code key={code} title={code} className="rounded bg-slate-800 px-1.5 py-1 text-[10px] text-amber-300">
          {blockerText(code)}
        </code>
      ))}
    </div>
  );
}

export function AssetDetail({
  data,
  loading,
  error,
  onRetry,
}: {
  data: DetailData | null;
  loading: boolean;
  error: boolean;
  onRetry: () => void;
}) {
  if (loading && !data) {
    return <div data-testid="asset-detail" className="rounded-xl border border-slate-800 p-8 text-xs text-slate-500">加载资产详情…</div>;
  }
  if (error) {
    return (
      <div data-testid="asset-detail" className="rounded-xl border border-red-900/50 bg-red-950/20 p-5 text-xs text-red-300">
        <p>资产详情暂时不可用</p>
        <button onClick={onRetry} className="mt-3 rounded bg-red-900/40 px-3 py-1.5">重试</button>
      </div>
    );
  }
  if (!data) {
    return <div data-testid="asset-detail" className="rounded-xl border border-slate-800 p-8 text-center text-xs text-slate-500">当前筛选下没有可展示资产</div>;
  }

  const composite = data.composite || {};
  const macro = data.macro || {};
  const methods = data.methods || [];
  const allowed = data.status === 'allowed';
  const onDemand = data.status === 'computed_on_demand';
  const showValues = allowed || (onDemand && composite.composite_allowed === true);
  const percentile = showValues ? data.weighted_percentile : null;

  return (
    <div data-testid="asset-detail" className="space-y-3">
      <Section title={`${data.symbol} · ${data.peer_group}`}>
        <div className="flex flex-wrap items-center gap-2 text-[10px] text-slate-500">
          <span>{data.asset_class}</span>
          <span>leader: {data.leader}</span>
          <span>{onDemand ? '数据截至' : '快照'}: {formatTime(data.as_of)}</span>
          <span>质量: {data.data_quality || '—'}</span>
          <span className={allowed ? 'text-emerald-400' : onDemand ? 'text-sky-300' : 'text-amber-400'}>
            {allowed || onDemand
              ? STATUS_LABELS[data.status]
              : data.primary_blocker
                ? blockerText(data.primary_blocker)
                : STATUS_LABELS[data.status]}
          </span>
        </div>
        {onDemand && (
          <p className="mt-3 rounded border border-sky-900/60 bg-sky-950/20 p-2 text-[11px] text-sky-300">
            按需只读试算，未写入 BDSM 快照，不计入快照 allowed 榜单或交易信号。
          </p>
        )}
        {!allowed && !onDemand && <p className="mt-3 rounded bg-amber-950/20 p-2 text-[11px] text-amber-300">未准入，不参与正式排名；以下中间结果仅供诊断。</p>}
        {onDemand && composite.composite_allowed !== true && (
          <p className="mt-2 rounded bg-amber-950/20 p-2 text-[11px] text-amber-300">
            试算合成未准入：以下仅展示方法诊断，不生成正式低估分。
          </p>
        )}
      </Section>

      <Section title="合成估值">
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
          <Metric label="加权估值分位" value={formatNumber(percentile, 1)} hint="0=相对便宜，100=相对昂贵" />
          <Metric label="低估分" value={formatNumber(showValues ? data.undervalued_score : null, 2)} />
          <Metric label="80% 区间（低估分）" value={formatInterval(showValues ? data.interval : null)} hint={showValues ? data.interval_basis || '—' : onDemand ? '试算未准入或未生成区间' : '仅正式 allowed 展示'} />
          <Metric label="Quality gate" value={formatNumber(composite.quality_gate, 2)} />
        </div>
        <div className="mt-4">
          <div
            className="relative h-2 rounded-full bg-gradient-to-r from-emerald-700 via-slate-700 to-red-700"
            role="img"
            aria-label={`加权估值分位 ${percentile === null ? '不可用' : `${percentile.toFixed(1)}，0 为便宜，100 为昂贵`}`}
          >
            {percentile !== null && (
              <span
                className="absolute -top-1 h-4 w-0.5 bg-white"
                style={{ left: `clamp(0%, ${Math.max(0, Math.min(100, percentile))}%, 100%)` }}
              />
            )}
          </div>
          <div className="mt-1 flex justify-between text-[10px] text-slate-500"><span>0 便宜</span><span>50 中性</span><span>100 昂贵</span></div>
        </div>
      </Section>

      <Section title="证据权重与质量">
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
          <Metric label="真实权重（封顶前）" value={formatRatio(composite.real_weight_ratio)} hint="用于 ≥50% 准入判断" />
          <Metric label="真实权重（封顶后）" value={formatRatio(composite.post_cap_real_weight_ratio)} />
          <Metric label="补维权重" value={formatRatio(composite.imputed_weight_ratio)} />
          <Metric label="Evidence confidence" value={formatNumber(composite.evidence_confidence, 2)} />
          <Metric label="Quality score" value={formatNumber(composite.quality_score, 2)} />
          <Metric label="准入状态" value={composite.composite_allowed ? 'allowed' : 'not allowed'} />
        </div>
      </Section>

      <Section title="宏观支持">
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
          <Metric label="enabled" value={String(Boolean(macro.enabled))} />
          <Metric label="regime" value={String(macro.regime || 'unknown')} />
          <Metric label="confidence" value={formatNumber(macro.regime_confidence, 2)} />
          <Metric label="macro support" value={formatNumber(macro.macro_support, 2)} />
        </div>
        <div className="mt-3"><CodeList values={macro.degraded} /></div>
      </Section>

      <Section title="方法明细">
        {methods.length ? (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[820px] text-left text-[10px]">
              <thead className="text-slate-500">
                <tr>
                  {['方法', '可用', 'raw', 'vertical', 'horizontal', 'residual', '分位', '有效权重', '来源', 'data_at', 'n', '降级'].map((h) => <th key={h} className="px-2 py-2 font-normal">{h}</th>)}
                </tr>
              </thead>
              <tbody>
                {methods.map((method, index) => (
                  <tr key={`${String(method.method || method.name || 'method')}-${index}`} className="border-t border-slate-800/70 text-slate-300">
                    <td className="px-2 py-2 font-mono">{String(method.method || method.name || '—')}</td>
                    <td className="px-2 py-2">{method.available === false ? 'false' : 'true'}</td>
                    <td className="px-2 py-2">{formatNumber(method.raw, 2)}</td>
                    <td className="px-2 py-2">{formatNumber(method.vertical, 1)}</td>
                    <td className="px-2 py-2">{formatNumber(method.horizontal, 1)}</td>
                    <td className="px-2 py-2">{formatNumber(method.residual, 1)}</td>
                    <td className="px-2 py-2">{formatNumber(method.percentile, 1)}</td>
                    <td className="px-2 py-2">{formatRatio(method.effective_weight ?? method.weight)}</td>
                    <td className="px-2 py-2">{String(method.provenance || '—')}</td>
                    <td className="px-2 py-2">{String(method.data_at || '—')}</td>
                    <td className="px-2 py-2">{String(method.sample_n ?? method.sample_size ?? '—')}</td>
                    <td className="max-w-[180px] px-2 py-2"><CodeList values={method.degraded} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <p className="text-xs text-slate-500">当前快照没有方法明细。</p>}
      </Section>

      <Section title="阻断、降级与 peer center">
        <p className="mb-2 text-[10px] text-slate-500">Composite blockers</p>
        <CodeList values={composite.blockers?.length ? composite.blockers : data.blockers} />
        <p className="mb-2 mt-4 text-[10px] text-slate-500">Degraded</p>
        <CodeList values={data.degraded?.length ? data.degraded : composite.degraded} />
        <pre className="mt-4 max-h-48 overflow-auto rounded bg-slate-950/60 p-3 text-[10px] text-slate-400">
          {JSON.stringify(data.peer_center || {}, null, 2)}
        </pre>
      </Section>

      {data.symbol === 'BTC' && (
        <Link
          href="/dashboard/fundamental?tab=onchain"
          className="inline-flex rounded-lg border border-slate-700 px-3 py-2 text-xs text-slate-300 hover:bg-slate-800"
        >
          查看旧版链上指标
        </Link>
      )}
    </div>
  );
}
