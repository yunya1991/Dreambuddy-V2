'use client';

// 代币池（G2 两层结构）：分类取 40 域 asset_classes.py，交易池取 config/token_registry.json，
// 覆盖取 DAL mm_metrics；类内/跨类相关、Beta、滞后、层次聚类由后端 pool_analysis.v2 下发。
// 前端零统计重算；缺失/不足一律显式灰显，不补 0、不插值。

import { useEffect, useMemo, useState } from 'react';
import type {
  PoolAnalysis,
  PoolCluster,
  PoolCrossLeader,
  PoolExtension,
  PoolIntraClass,
  PoolIntraRow,
  PoolLagMatrix,
  PoolMatrix,
  PoolMember,
  TokenPoolPayload,
} from './types';

const STATUS_LABEL: Record<string, string> = {
  ok: '可用',
  available: '可用',
  insufficient: '样本不足',
  partial: '部分',
  missing: '缺失',
  no_source: '无源',
};

const STATUS_TONE: Record<string, string> = {
  ok: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300',
  available: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300',
  insufficient: 'border-amber-500/30 bg-amber-500/10 text-amber-300',
  partial: 'border-amber-500/30 bg-amber-500/10 text-amber-300',
  missing: 'border-slate-700 bg-slate-900/60 text-slate-500',
  no_source: 'border-slate-700 bg-slate-900/60 text-slate-500',
};

const STATUS_FILTERS: { id: string; label: string }[] = [
  { id: 'all', label: '全部状态' },
  { id: 'available', label: '可用' },
  { id: 'partial', label: '部分' },
  { id: 'missing', label: '缺失' },
  { id: 'no_source', label: '无源' },
];

const CLUSTER_TONES = [
  'border-sky-500/30 bg-sky-500/10 text-sky-300',
  'border-violet-500/30 bg-violet-500/10 text-violet-300',
  'border-emerald-500/30 bg-emerald-500/10 text-emerald-300',
  'border-amber-500/30 bg-amber-500/10 text-amber-300',
  'border-rose-500/30 bg-rose-500/10 text-rose-300',
];

type ViewId = 'intra' | 'cross' | 'coverage';
type MatrixMode = 'corr' | 'beta' | 'down';

const VIEW_TABS: { id: ViewId; label: string }[] = [
  { id: 'intra', label: '类内结构' },
  { id: 'cross', label: '跨类龙头' },
  { id: 'coverage', label: '资产覆盖' },
];

function clusterTone(cluster?: string | null): string {
  if (!cluster) return 'border-slate-700 bg-slate-900/60 text-slate-500';
  const match = /^C(\d+)$/.exec(cluster);
  const index = match ? Number(match[1]) - 1 : 0;
  return CLUSTER_TONES[index % CLUSTER_TONES.length];
}

function fmt(value?: number | null, digits = 2): string {
  return value === null || value === undefined ? '—' : value.toFixed(digits);
}

function fmtPct(value?: number | null): string {
  return value === null || value === undefined ? '—' : `${(value * 100).toFixed(1)}%`;
}

function fmtLag(value?: number | null): string {
  if (value === null || value === undefined) return '—';
  if (value === 0) return '0';
  return value > 0 ? `+${value}` : String(value);
}

function StatusChip({ status }: { status: string }) {
  return (
    <span
      className={`inline-flex items-center rounded-full border px-1.5 py-0.5 text-[10px] ${
        STATUS_TONE[status] ?? STATUS_TONE.missing
      }`}
    >
      {STATUS_LABEL[status] ?? status}
    </span>
  );
}

function ClusterChip({ cluster }: { cluster?: string | null }) {
  return (
    <span
      className={`inline-flex items-center rounded-full border px-1.5 py-0.5 text-[10px] ${clusterTone(cluster)}`}
    >
      {cluster ?? '—'}
    </span>
  );
}

function SummaryCard({ label, value, tone = 'default' }: { label: string; value: number; tone?: string }) {
  const color =
    tone === 'ok' ? 'text-emerald-300' : tone === 'warn' ? 'text-amber-300' : 'text-slate-200';
  return (
    <div className="rounded-lg border border-slate-800 bg-slate-900/40 px-3 py-2">
      <p className="text-[10px] text-slate-500">{label}</p>
      <p className={`mt-0.5 text-lg font-semibold ${color}`}>{value}</p>
    </div>
  );
}

function WindowSwitch({ windows, value, onChange }: { windows: number[]; value: number; onChange: (days: number) => void }) {
  return (
    <div className="inline-flex rounded-lg border border-slate-700 bg-slate-900 p-0.5">
      {windows.map((days) => (
        <button
          key={days}
          type="button"
          onClick={() => onChange(days)}
          className={`rounded-md px-2 py-0.5 text-[10px] ${
            value === days ? 'bg-indigo-500/20 text-indigo-200' : 'text-slate-400 hover:text-slate-200'
          }`}
        >
          {days}日
        </button>
      ))}
    </div>
  );
}

function heatColor(value: number | null | undefined, mode: MatrixMode): string {
  if (value === null || value === undefined) return 'rgba(51,65,85,0.45)';
  const scale = mode === 'beta' ? 2 : 1;
  const alpha = 0.15 + Math.min(1, Math.abs(value) / scale) * 0.75;
  return value >= 0 ? `rgba(16,185,129,${alpha})` : `rgba(239,68,68,${alpha})`;
}

function MatrixHeatmap({ data, mode }: { data?: PoolMatrix; mode: MatrixMode }) {
  if (!data || data.symbols.length < 2) {
    return <p className="px-2 py-3 text-[11px] text-slate-500">矩阵不可用（样本不足）</p>;
  }
  const dense = data.symbols.length > 12;
  const cellWidth = dense ? 'w-6' : 'w-9';
  return (
    <div className="overflow-auto rounded-lg border border-slate-800 bg-slate-950/40 p-2">
      <div className="inline-block">
        <div className="flex">
          <div className="w-16 shrink-0" />
          {data.symbols.map((symbol) => (
            <div
              key={symbol}
              className={`${cellWidth} shrink-0 text-center text-[8px] text-slate-500`}
              style={{ writingMode: 'vertical-rl' }}
            >
              {symbol}
            </div>
          ))}
        </div>
        {data.matrix.map((row, i) => (
          <div key={data.symbols[i]} className="flex items-center">
            <div className="w-16 shrink-0 pr-1 text-right font-mono text-[9px] text-slate-400">
              {data.symbols[i]}
            </div>
            {row.map((value, j) => (
              <div
                key={`${i}-${j}`}
                title={`${data.symbols[i]} × ${data.symbols[j]}: ${fmt(value)}`}
                className={`h-5 ${cellWidth} shrink-0 border border-slate-900/40 text-center text-[7px] leading-5 text-slate-200`}
                style={{ backgroundColor: heatColor(value, mode) }}
              >
                {value === null || value === undefined ? '' : value.toFixed(1)}
              </div>
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}

function ClusterCards({ clusters, emptyHint }: { clusters: PoolCluster[]; emptyHint: string }) {
  if (!clusters.length) {
    return <p className="text-[10px] text-slate-500">{emptyHint}</p>;
  }
  return (
    <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
      {clusters.map((cluster) => (
        <div key={cluster.id} className={`rounded-lg border px-3 py-2 ${clusterTone(cluster.id)}`}>
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold">{cluster.id}</span>
            <span className="text-[10px] opacity-80">
              {cluster.size} 个{cluster.exploratory ? ' · 探索' : ''}
            </span>
          </div>
          <p className="mt-1 break-words text-[10px] opacity-80">{cluster.members.join(' · ')}</p>
        </div>
      ))}
    </div>
  );
}

// M3.1 聚类横切面：把已算好的 corr/beta/down_corr/best_lag 按 cluster 归并展示，
// 纯读 active.rows/clusters，不新增统计；无稳定分群时诚实留空。
function ClusterCrossSection({ active }: { active: PoolIntraClass }) {
  const clusters = active.clusters ?? [];
  if (!clusters.length) {
    return (
      <p className="text-[10px] text-slate-500">M3.1 聚类横切面：暂无稳定分群（不伪造）</p>
    );
  }
  return (
    <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
      {clusters.map((cluster) => {
        const members = cluster.members.filter((name) => name in active.rows);
        const lead = members[0];
        const row = lead ? active.rows[lead] : undefined;
        return (
          <div key={cluster.id} className={`rounded-lg border px-3 py-2 ${clusterTone(cluster.id)}`}>
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold">{cluster.id}</span>
              <span className="text-[10px] opacity-80">{cluster.size} 个</span>
            </div>
            <p className="mt-1 font-mono text-[10px] opacity-90">
              代表 {lead ?? '—'} · corr {fmt(row?.corr)} · beta {fmt(row?.beta)}
            </p>
            <p className="font-mono text-[10px] opacity-80">
              下跌相关 {fmt(row?.down_corr)} · 最佳滞后 {fmtLag(row?.best_lag)}
            </p>
            <p className="mt-1 break-words text-[10px] opacity-70">{cluster.members.join(' · ')}</p>
          </div>
        );
      })}
    </div>
  );
}

function StabilityLine({
  stability,
  eligible,
}: {
  stability: { method: string; score: number | null; k?: number; reason?: string };
  eligible: number;
}) {
  const methodLabel =
    stability.method === 'silhouette'
      ? `silhouette 选 k`
      : stability.method === 'threshold'
        ? '距离阈值切分（silhouette 偏低）'
        : '未形成稳定分群';
  return (
    <p className="text-[10px] text-slate-500">
      聚类：{eligible} 个成员 · {methodLabel} · k={stability.k ?? 0} · score={fmt(stability.score, 3)}
      {stability.reason ? ` · ${stability.reason}` : ''}
    </p>
  );
}

function IntraRow({ symbol, row, leader, marketAnchor }: { symbol: string; row: PoolIntraRow; leader: string; marketAnchor: string | null }) {
  const dim = row.status !== 'ok';
  return (
    <tr className={`border-t border-slate-800/70 ${dim ? 'opacity-60' : ''}`}>
      <td className="whitespace-nowrap px-2.5 py-1.5 font-mono text-[11px] text-slate-200">
        {symbol}
        {symbol === leader && (
          <span className="ml-1 rounded bg-indigo-500/20 px-1 text-[9px] text-indigo-300">龙头</span>
        )}
        {marketAnchor && symbol === marketAnchor && (
          <span className="ml-1 rounded bg-sky-500/20 px-1 text-[9px] text-sky-300">市场锚</span>
        )}
      </td>
      <td className="whitespace-nowrap px-2.5 py-1.5">
        <StatusChip status={row.status} />
      </td>
      <td className="whitespace-nowrap px-2.5 py-1.5 text-right font-mono text-[11px] text-slate-300">{fmt(row.corr)}</td>
      <td className="whitespace-nowrap px-2.5 py-1.5 text-right font-mono text-[11px] text-slate-300">{fmt(row.beta)}</td>
      <td className="whitespace-nowrap px-2.5 py-1.5 text-right font-mono text-[11px] text-slate-300">{fmt(row.down_corr)}</td>
      <td className="whitespace-nowrap px-2.5 py-1.5 text-right font-mono text-[11px] text-slate-300">{fmtLag(row.best_lag)}</td>
      <td className="whitespace-nowrap px-2.5 py-1.5 text-right font-mono text-[11px] text-slate-300">{fmtLag(row.t_arrive)}</td>
      <td className="whitespace-nowrap px-2.5 py-1.5 text-right font-mono text-[11px] text-slate-300">{fmtPct(row.vol_annual)}</td>
      <td className="whitespace-nowrap px-2.5 py-1.5 text-right font-mono text-[11px] text-slate-300">{fmtPct(row.momentum_60d)}</td>
      {marketAnchor && (
        <>
          <td className="whitespace-nowrap px-2.5 py-1.5 text-right font-mono text-[11px] text-slate-400">{fmt(row.corr_market)}</td>
          <td className="whitespace-nowrap px-2.5 py-1.5 text-right font-mono text-[11px] text-slate-400">{fmt(row.beta_market)}</td>
        </>
      )}
      <td className="whitespace-nowrap px-2.5 py-1.5">
        <ClusterChip cluster={row.cluster} />
      </td>
      <td className="whitespace-nowrap px-2.5 py-1.5 text-right font-mono text-[11px] text-slate-400">{row.sample_n}</td>
    </tr>
  );
}

function IntraView({
  analysis,
  active,
  windowDays,
  onWindow,
}: {
  analysis: PoolAnalysis;
  active: PoolIntraClass | null;
  windowDays: number;
  onWindow: (days: number) => void;
}) {
  if (!active) {
    return <p className="rounded-lg border border-slate-800 px-3 py-6 text-center text-[11px] text-slate-500">分析层无类别数据</p>;
  }
  const leaderRow = active.rows[active.leader];
  const matrix = active.corr_matrix?.[String(windowDays)];
  const marketAnchor = active.market_anchor;
  return (
    <div className="space-y-3">
      <div className="grid gap-2 sm:grid-cols-3">
        <div className="rounded-lg border border-indigo-500/20 bg-indigo-500/5 px-3 py-2">
          <p className="text-[10px] text-slate-500">本类龙头</p>
          <p className="mt-0.5 font-mono text-sm font-semibold text-indigo-200">
            {active.leader}
            <span className="ml-1 text-[10px] font-normal text-slate-400">{leaderRow?.sample_n ?? 0} 样本</span>
          </p>
          <p className="mt-0.5 text-[10px] text-slate-500">
            波动 {fmtPct(leaderRow?.vol_annual)} · 60日动量 {fmtPct(leaderRow?.momentum_60d)}
          </p>
        </div>
        <div className="rounded-lg border border-slate-800 bg-slate-900/40 px-3 py-2">
          <p className="text-[10px] text-slate-500">类内广度（{active.eligible} 个可用成员）</p>
          <p className="mt-0.5 text-sm font-semibold text-slate-200">
            MA200 上方 {active.breadth.above_ma200}/{active.breadth.total}
          </p>
          <p className="mt-0.5 text-[10px] text-slate-500">
            正动量 {active.breadth.positive_momentum}/{active.breadth.total}
            {marketAnchor ? ` · 市场锚 ${marketAnchor}` : ''}
          </p>
        </div>
        <div className="rounded-lg border border-slate-800 bg-slate-900/40 px-3 py-2">
          <p className="text-[10px] text-slate-500">聚类稳定性</p>
          <p className="mt-0.5 text-sm font-semibold text-slate-200">
            k={active.stability.k ?? 0} · score={fmt(active.stability.score, 3)}
          </p>
          <p className="mt-0.5 text-[10px] text-slate-500">
            {active.stability.method === 'silhouette' ? 'average linkage + silhouette' : active.stability.method}
          </p>
          {active.pc1_explained != null && (
            <p className="mt-0.5 text-[10px] text-slate-500">PC1 解释方差 {fmtPct(active.pc1_explained)}</p>
          )}
          {active.stability_windows && Object.keys(active.stability_windows).length > 0 && (
            <p className="mt-0.5 text-[10px] text-slate-500">
              窗口一致性{' '}
              {Object.entries(active.stability_windows)
                .map(([key, value]) => `${key.replace('_vs_120', '/120')}=${fmt(value, 2)}`)
                .join(' · ')}
            </p>
          )}
        </div>
      </div>

      <div className="overflow-x-auto rounded-lg border border-slate-800">
        <table className="min-w-full text-left">
          <thead className="bg-slate-900/70 text-[10px] text-slate-500">
            <tr>
              <th className="px-2.5 py-1.5 font-medium">标的</th>
              <th className="px-2.5 py-1.5 font-medium">状态</th>
              <th className="px-2.5 py-1.5 text-right font-medium">vs {active.leader} 相关</th>
              <th className="px-2.5 py-1.5 text-right font-medium">Beta</th>
              <th className="px-2.5 py-1.5 text-right font-medium">下跌相关</th>
              <th className="px-2.5 py-1.5 text-right font-medium">最佳滞后</th>
              <th className="px-2.5 py-1.5 text-right font-medium">到达滞后</th>
              <th className="px-2.5 py-1.5 text-right font-medium">年化波动</th>
              <th className="px-2.5 py-1.5 text-right font-medium">60日动量</th>
              {marketAnchor && (
                <>
                  <th className="px-2.5 py-1.5 text-right font-medium">vs {marketAnchor} 相关</th>
                  <th className="px-2.5 py-1.5 text-right font-medium">市场 Beta</th>
                </>
              )}
              <th className="px-2.5 py-1.5 font-medium">聚类</th>
              <th className="px-2.5 py-1.5 text-right font-medium">样本</th>
            </tr>
          </thead>
          <tbody>
            {active.members.map((symbol) => (
              <IntraRow
                key={symbol}
                symbol={symbol}
                row={active.rows[symbol] ?? { status: 'insufficient', corr: null, beta: null, down_corr: null, best_lag: null, corr_at_best: null, t_arrive: null, vol_annual: null, momentum_60d: null, corr_market: null, beta_market: null, cluster: null, sample_n: 0 }}
                leader={active.leader}
                marketAnchor={marketAnchor}
              />
            ))}
            {active.members.length === 0 && (
              <tr>
                <td colSpan={marketAnchor ? 13 : 11} className="px-3 py-6 text-center text-[11px] text-slate-500">
                  该类在 DAL 暂无可分析成员（不补造）
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="space-y-1">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="text-[10px] text-slate-500">类内相关性热力图（成员 × 成员）</p>
          <WindowSwitch windows={analysis.windows} value={windowDays} onChange={onWindow} />
        </div>
        <MatrixHeatmap data={matrix} mode="corr" />
      </div>

      <div className="space-y-1">
        <p className="text-[10px] text-slate-500">类内聚类</p>
        <ClusterCards clusters={active.clusters} emptyHint="成员不足 3 个，不聚类（诚实留空）" />
        <StabilityLine stability={active.stability} eligible={active.eligible} />
      </div>

      <div className="space-y-1">
        <p className="text-[10px] text-slate-500">M3.1 聚类横切面（corr / beta / 下跌相关 / 最佳滞后）</p>
        <ClusterCrossSection active={active} />
      </div>
    </div>
  );
}

function LagMatrixTable({ data, anchors }: { data?: PoolLagMatrix; anchors: string[] }) {
  if (!data) {
    return <p className="px-2 py-3 text-[11px] text-slate-500">滞后矩阵不可用</p>;
  }
  const symbols = data.symbols?.length ? data.symbols : anchors;
  return (
    <div className="overflow-auto rounded-lg border border-slate-800">
      <table className="min-w-full text-left">
        <thead className="bg-slate-900/70 text-[10px] text-slate-500">
          <tr>
            <th className="px-2 py-1 font-medium">响应 ↓ / 锚 →</th>
            {symbols.map((anchor) => (
              <th key={anchor} className="px-2 py-1 text-right font-medium">
                {anchor}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {symbols.map((response, i) => (
            <tr key={response} className="border-t border-slate-800/70">
              <td className="whitespace-nowrap px-2 py-1 font-mono text-[10px] text-slate-300">{response}</td>
              {symbols.map((anchor, j) => {
                if (i === j) {
                  return (
                    <td key={anchor} className="px-2 py-1 text-right text-[10px] text-slate-600">
                      —
                    </td>
                  );
                }
                const lag = data.best_lag[i]?.[j] ?? null;
                const corr = data.corr_at_best[i]?.[j] ?? null;
                const arrive = data.t_arrive[i]?.[j] ?? null;
                return (
                  <td
                    key={anchor}
                    title={`最佳滞后 ${fmtLag(lag)} · corr ${fmt(corr)} · 到达滞后 ${fmtLag(arrive)}`}
                    className="px-2 py-1 text-right font-mono text-[10px]"
                    style={{ color: corr !== null && corr !== undefined && corr < 0 ? '#fda4af' : '#a7f3d0' }}
                  >
                    {fmtLag(lag)}
                    <span className="ml-1 text-[8px] text-slate-500">{fmt(corr, 1)}</span>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="px-2 py-1 text-[9px] text-slate-600">
        正滞后 = 响应滞后于锚（锚领先）；负滞后 = 响应领先。括号内为最佳滞后处相关。
      </p>
    </div>
  );
}

function ExtensionsTable({ extensions, anchors, windowDays }: { extensions: PoolExtension[]; anchors: string[]; windowDays: number }) {
  if (!extensions.length) return null;
  return (
    <div className="overflow-x-auto rounded-lg border border-slate-800">
      <table className="min-w-full text-left">
        <thead className="bg-slate-900/70 text-[10px] text-slate-500">
          <tr>
            <th className="px-2 py-1 font-medium">扩展</th>
            <th className="px-2 py-1 font-medium">状态</th>
            {anchors.map((anchor) => (
              <th key={anchor} className="px-2 py-1 text-right font-medium">
                {anchor}
              </th>
            ))}
            <th className="px-2 py-1 text-right font-medium">样本</th>
          </tr>
        </thead>
        <tbody>
          {extensions.map((item) => (
            <tr key={item.symbol} className="border-t border-slate-800/70">
              <td className="whitespace-nowrap px-2 py-1 font-mono text-[10px] text-slate-200">
                {item.symbol}
                <span className="ml-1 text-[9px] text-slate-500">{item.label}</span>
              </td>
              <td className="px-2 py-1">
                <StatusChip status={item.status} />
              </td>
              {anchors.map((anchor) => (
                <td
                  key={anchor}
                  title={`${item.symbol} vs ${anchor} · corr ${fmt(item.corr[anchor])} · beta ${fmt(item.beta[anchor])}`}
                  className="px-2 py-1 text-right font-mono text-[10px] text-slate-300"
                >
                  {fmt(item.corr[anchor])}
                </td>
              ))}
              <td className="px-2 py-1 text-right font-mono text-[10px] text-slate-500">{item.sample_n}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="px-2 py-1 text-[9px] text-slate-600">
        扩展区不参与 G1 定义；数值为 {windowDays} 日窗口相关（悬停看 Beta）。
      </p>
    </div>
  );
}

function CrossView({
  cross,
  windowDays,
  onWindow,
  mode,
  onMode,
}: {
  cross: PoolCrossLeader;
  windowDays: number;
  onWindow: (days: number) => void;
  mode: MatrixMode;
  onMode: (mode: MatrixMode) => void;
}) {
  const matrix =
    mode === 'corr'
      ? cross.corr_matrix?.[String(windowDays)]
      : mode === 'beta'
        ? cross.beta_matrix?.[String(windowDays)] ?? cross.beta_matrix?.['120']
        : cross.down_corr_matrix?.[String(windowDays)] ?? cross.down_corr_matrix?.['120'];
  const grangerOk = Object.values(cross.granger?.pairs ?? {}).filter((item) => item.status === 'ok');
  const grangerSig = grangerOk.filter((item) => (item.min_p ?? 1) < 0.05);
  const rollingOk = Object.values(cross.rolling_corr?.pairs ?? {}).filter(
    (item) => item.status === 'ok'
  );
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-1.5">
        {cross.anchors.map((anchor) => {
          const row = cross.rows[anchor];
          return (
            <div key={anchor} className={`rounded-lg border px-2 py-1 ${clusterTone(row?.cluster)}`}>
              <span className="font-mono text-[11px]">{anchor}</span>
              <span className="ml-1 text-[9px] opacity-80">
                {row?.status === 'ok' ? `${row.sample_n} 样本` : '样本不足'}
                {row?.proxy ? ' · 代理' : ''}
              </span>
              <span className="ml-1 text-[9px] opacity-80">{row?.cluster ?? ''}</span>
            </div>
          );
        })}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="inline-flex rounded-lg border border-slate-700 bg-slate-900 p-0.5">
          <button
            type="button"
            onClick={() => onMode('corr')}
            className={`rounded-md px-2 py-0.5 text-[10px] ${mode === 'corr' ? 'bg-indigo-500/20 text-indigo-200' : 'text-slate-400'}`}
          >
            相关矩阵
          </button>
          <button
            type="button"
            onClick={() => onMode('beta')}
            className={`rounded-md px-2 py-0.5 text-[10px] ${mode === 'beta' ? 'bg-indigo-500/20 text-indigo-200' : 'text-slate-400'}`}
          >
            Beta
          </button>
          <button
            type="button"
            onClick={() => onMode('down')}
            className={`rounded-md px-2 py-0.5 text-[10px] ${mode === 'down' ? 'bg-indigo-500/20 text-indigo-200' : 'text-slate-400'}`}
          >
            下跌相关
          </button>
        </div>
        {mode === 'corr' ? (
          <WindowSwitch windows={[60, 120, 250]} value={windowDays} onChange={onWindow} />
        ) : (
          <span className="text-[10px] text-slate-600">Beta / 下跌相关固定 120 日</span>
        )}
      </div>

      <MatrixHeatmap data={matrix} mode={mode} />

      <div className="space-y-1">
        <p className="text-[10px] text-slate-500">领先滞后矩阵（行=响应，列=锚；120 日）</p>
        <LagMatrixTable data={cross.lag_matrix?.['120']} anchors={cross.anchors} />
      </div>

      <div className="space-y-1">
        <p className="text-[10px] text-slate-500">
          因果与滚动相关（P3，Granger lag≤{cross.granger?.max_lag ?? 2}，滚动 {cross.rolling_corr?.window ?? 60} 日）
        </p>
        <p className="text-[11px] text-slate-400">
          {grangerOk.length > 0
            ? `Granger 显著 ${grangerSig.length}/${grangerOk.length} 对（p<0.05）`
            : 'Granger 不可用（统计库缺失或样本不足），不生成 p 值'}
          {rollingOk.length > 0 ? ` · 滚动相关可用 ${rollingOk.length} 对` : ' · 滚动相关样本不足'}
        </p>
      </div>

      <div className="space-y-1">
        <p className="text-[10px] text-slate-500">龙头聚类</p>
        <ClusterCards clusters={cross.clusters} emptyHint="有效锚不足 3 个，不聚类" />
        <StabilityLine stability={cross.stability} eligible={cross.anchors.length} />
      </div>

      <div className="space-y-1">
        <p className="text-[10px] text-slate-500">扩展区（SPY / NVDA，不参与 G1）</p>
        <ExtensionsTable extensions={cross.extensions} anchors={cross.anchors} windowDays={windowDays} />
      </div>
    </div>
  );
}

function CoverageRow({ row }: { row: PoolMember }) {
  const dim = row.status !== 'available';
  return (
    <tr className={`border-t border-slate-800/70 ${dim ? 'opacity-60' : ''}`}>
      <td className="whitespace-nowrap px-2.5 py-1.5 font-mono text-[11px] text-slate-200">{row.symbol}</td>
      <td className="px-2.5 py-1.5 text-[11px] text-slate-400">{row.label || row.pool_name || '—'}</td>
      <td className="whitespace-nowrap px-2.5 py-1.5 text-[11px] text-slate-400">{row.pool_category || '—'}</td>
      <td className="whitespace-nowrap px-2.5 py-1.5 text-[11px] text-slate-400">{row.in_pool ? '是' : '—'}</td>
      <td className="whitespace-nowrap px-2.5 py-1.5">
        <StatusChip status={row.status} />
        {row.stale && (
          <span className="ml-1 rounded bg-amber-500/15 px-1 py-0.5 text-[9px] text-amber-300">
            陈旧 {row.age_days ?? '?'}d
          </span>
        )}
      </td>
      <td className="whitespace-nowrap px-2.5 py-1.5 text-right font-mono text-[11px] text-slate-300">{row.sample_n || 0}</td>
      <td className="whitespace-nowrap px-2.5 py-1.5 font-mono text-[10px] text-slate-500">{row.span || '—'}</td>
      <td className="whitespace-nowrap px-2.5 py-1.5 text-[10px] text-slate-500">
        {row.source || '—'}
        {row.proxy && <span className="ml-1 text-amber-400/80">代理</span>}
        {row.tokenized && <span className="ml-1 text-sky-400/80">代币化</span>}
      </td>
    </tr>
  );
}

function CoverageView({
  payload,
  statusFilter,
  onStatus,
  poolOnly,
  onPoolOnly,
}: {
  payload: TokenPoolPayload;
  statusFilter: string;
  onStatus: (value: string) => void;
  poolOnly: boolean;
  onPoolOnly: (value: boolean) => void;
}) {
  const rows = useMemo(() => {
    if (poolOnly) return payload.pool ?? [];
    const seen = new Set<string>();
    const out: PoolMember[] = [];
    for (const cls of payload.classes ?? []) {
      for (const member of cls.members ?? []) {
        const key = `${cls.id}:${member.symbol}`;
        if (seen.has(key)) continue;
        seen.add(key);
        out.push(member);
      }
    }
    return out;
  }, [payload, poolOnly]);
  const visible = rows.filter((row) => statusFilter === 'all' || row.status === statusFilter);
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <div className="inline-flex rounded-lg border border-slate-700 bg-slate-900 p-0.5">
          <button
            type="button"
            onClick={() => onPoolOnly(true)}
            className={`rounded-md px-2.5 py-1 text-[11px] ${poolOnly ? 'bg-indigo-500/20 text-indigo-200' : 'text-slate-400 hover:text-slate-200'}`}
          >
            仅交易池
          </button>
          <button
            type="button"
            onClick={() => onPoolOnly(false)}
            className={`rounded-md px-2.5 py-1 text-[11px] ${!poolOnly ? 'bg-indigo-500/20 text-indigo-200' : 'text-slate-400 hover:text-slate-200'}`}
          >
            全部 40 域成员
          </button>
        </div>
        <select
          value={statusFilter}
          onChange={(event) => onStatus(event.target.value)}
          className="rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-300"
        >
          {STATUS_FILTERS.map((item) => (
            <option key={item.id} value={item.id}>
              {item.label}
            </option>
          ))}
        </select>
        <span className="ml-auto text-[10px] text-slate-600">
          显示 {visible.length} / {rows.length}
        </span>
      </div>

      <div className="overflow-x-auto rounded-lg border border-slate-800">
        <table className="min-w-full text-left">
          <thead className="bg-slate-900/70 text-[10px] text-slate-500">
            <tr>
              <th className="px-2.5 py-1.5 font-medium">标的</th>
              <th className="px-2.5 py-1.5 font-medium">名称</th>
              <th className="px-2.5 py-1.5 font-medium">池类别</th>
              <th className="px-2.5 py-1.5 font-medium">交易池</th>
              <th className="px-2.5 py-1.5 font-medium">数据状态</th>
              <th className="px-2.5 py-1.5 text-right font-medium">样本数</th>
              <th className="px-2.5 py-1.5 font-medium">区间</th>
              <th className="px-2.5 py-1.5 font-medium">来源</th>
            </tr>
          </thead>
          <tbody>
            {visible.map((row) => (
              <CoverageRow key={`${row.class}:${row.symbol}`} row={row} />
            ))}
            {visible.length === 0 && (
              <tr>
                <td colSpan={8} className="px-3 py-6 text-center text-[11px] text-slate-500">
                  当前筛选下无标的（不补造）
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function TokenPoolBoard({ embedded = false }: { embedded?: boolean }) {
  const [payload, setPayload] = useState<TokenPoolPayload | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [view, setView] = useState<ViewId>('intra');
  const [classId, setClassId] = useState('');
  const [windowDays, setWindowDays] = useState(120);
  const [crossMode, setCrossMode] = useState<MatrixMode>('corr');
  const [statusFilter, setStatusFilter] = useState('all');
  const [poolOnly, setPoolOnly] = useState(true);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    fetch('/api/visual/pool')
      .then(async (res) => ({ ok: res.ok, data: (await res.json()) as TokenPoolPayload }))
      .then(({ ok, data }) => {
        if (!alive) return;
        if (!ok || !data.ok) {
          setError(data.error || '代币池快照不可用');
          setPayload(null);
        } else {
          setError('');
          setPayload(data);
          setWindowDays(data.analysis?.default_window ?? 120);
        }
      })
      .catch((err) => {
        if (alive) setError(err?.message || String(err));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, []);

  const analysis = payload?.analysis ?? null;
  const intraClasses = analysis?.intra_class ?? [];

  const activeClass = useMemo(() => {
    if (!intraClasses.length) return null;
    return (
      intraClasses.find((item) => item.class_id === classId) ??
      intraClasses.find((item) => item.members.length > 0) ??
      intraClasses[0]
    );
  }, [intraClasses, classId]);

  const counts = useMemo(() => {
    const acc: Record<string, number> = {};
    for (const row of payload?.pool ?? []) acc[row.status] = (acc[row.status] ?? 0) + 1;
    return acc;
  }, [payload]);

  if (loading) {
    return <div className="rounded-lg border border-dashed border-slate-800 px-3 py-6 text-center text-[11px] text-slate-500">代币池加载中…</div>;
  }
  if (error || !payload) {
    return (
      <div className="rounded-lg border border-rose-500/20 bg-rose-500/5 px-3 py-6 text-center text-[11px] text-rose-300">
        代币池快照不可用：{error || 'empty'}
      </div>
    );
  }

  return (
    <section className="space-y-3">
      {!embedded && (
        <header>
          <h2 className="text-sm font-semibold text-slate-100">代币池</h2>
          <p className="mt-1 text-[11px] text-slate-500">
            两层结构：类内（成员 vs 本类龙头）+ 跨类（BTC/XAU/CL/US500/JP225/TLT 六大 G1 龙头）；
            覆盖取 DAL 实际历史，缺失诚实灰显
          </p>
        </header>
      )}

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <SummaryCard label="池内标的" value={payload.summary?.pool_total ?? (payload.pool ?? []).length} />
        <SummaryCard label="可用（≥250 天）" value={counts.available ?? 0} tone="ok" />
        <SummaryCard label="部分（<250 天）" value={counts.partial ?? 0} tone="warn" />
        <SummaryCard label="缺失 / 无源" value={(counts.missing ?? 0) + (counts.no_source ?? 0)} tone="warn" />
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <div className="inline-flex rounded-lg border border-slate-700 bg-slate-900 p-0.5">
          {VIEW_TABS.map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => setView(tab.id)}
              className={`rounded-md px-2.5 py-1 text-[11px] ${
                view === tab.id ? 'bg-indigo-500/20 text-indigo-200' : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>
        <span className="ml-auto text-[10px] text-slate-600">
          数据截至 {payload.as_of || analysis?.as_of || '—'}
          {analysis ? ` · 分析窗口 ${analysis.windows.join('/')} 日` : ''}
        </span>
      </div>

      {view === 'coverage' ? (
        <CoverageView
          payload={payload}
          statusFilter={statusFilter}
          onStatus={setStatusFilter}
          poolOnly={poolOnly}
          onPoolOnly={setPoolOnly}
        />
      ) : !analysis ? (
        <p className="rounded-lg border border-slate-800 px-3 py-6 text-center text-[11px] text-slate-500">
          分析层暂不可用（FAIL-OPEN）；资产覆盖仍可查看。
        </p>
      ) : view === 'intra' ? (
        <div className="space-y-3">
          <div className="flex flex-wrap gap-1.5">
            {intraClasses.map((item) => (
              <button
                key={item.class_id}
                type="button"
                onClick={() => setClassId(item.class_id)}
                className={`rounded-full border px-2.5 py-1 text-[11px] ${
                  activeClass?.class_id === item.class_id
                    ? 'border-indigo-500/40 bg-indigo-500/15 text-indigo-200'
                    : 'border-slate-700 bg-slate-900/50 text-slate-400 hover:text-slate-200'
                }`}
              >
                {item.label}
                <span className="ml-1 text-[9px] opacity-70">{item.eligible}/{item.members.length}</span>
              </button>
            ))}
          </div>
          <IntraView analysis={analysis} active={activeClass} windowDays={windowDays} onWindow={setWindowDays} />
        </div>
      ) : analysis.cross_leader ? (
        <CrossView
          cross={analysis.cross_leader}
          windowDays={windowDays}
          onWindow={setWindowDays}
          mode={crossMode}
          onMode={setCrossMode}
        />
      ) : (
        <p className="rounded-lg border border-slate-800 px-3 py-6 text-center text-[11px] text-slate-500">跨类龙头数据不可用</p>
      )}

      <p className="text-[10px] text-slate-600">
        状态口径：可用 ≥ {payload.min_days ?? 250} 天；部分 &lt; 250 天；缺失 0 行；无源 = 无可用数据源（如 A 股）。
        相关/Beta 为后端日线对数收益口径，样本不足显示 —；proxy / 代币化 标的已显式标注，不跨源补齐。
      </p>
    </section>
  );
}

export default TokenPoolBoard;
