'use client';

// 代币池（G2）：分类取 40 域 asset_classes.py，交易池取 config/token_registry.json，
// 覆盖取 DAL mm_metrics；相关性/Beta/聚类由后端 pool_analysis.v1 下发。
// 前端零统计重算；缺失/部分一律显式灰显，不补 0、不插值。

import { useEffect, useMemo, useState } from 'react';
import type {
  PoolAnalysis,
  PoolAnalysisRow,
  PoolCluster,
  PoolMember,
  TokenPoolPayload,
} from './types';

const STATUS_LABEL: Record<string, string> = {
  available: '可用',
  partial: '部分',
  missing: '缺失',
  no_source: '无源',
};

const STATUS_TONE: Record<string, string> = {
  available: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300',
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

function Row({ row, analysisRow }: { row: PoolMember; analysisRow?: PoolAnalysisRow }) {
  const dim = row.status !== 'available';
  return (
    <tr className={`border-t border-slate-800/70 ${dim ? 'opacity-60' : ''}`}>
      <td className="whitespace-nowrap px-2.5 py-1.5 font-mono text-[11px] text-slate-200">
        {row.symbol}
        {row.role === 'leader' && (
          <span className="ml-1 rounded bg-indigo-500/20 px-1 text-[9px] text-indigo-300">龙头</span>
        )}
      </td>
      <td className="px-2.5 py-1.5 text-[11px] text-slate-400">{row.label || row.pool_name || '—'}</td>
      <td className="whitespace-nowrap px-2.5 py-1.5 text-[11px] text-slate-400">
        {row.pool_category || '—'}
      </td>
      <td className="whitespace-nowrap px-2.5 py-1.5 text-[11px] text-slate-400">
        {row.in_pool ? '是' : '—'}
      </td>
      <td className="whitespace-nowrap px-2.5 py-1.5">
        <StatusChip status={row.status} />
      </td>
      <td className="whitespace-nowrap px-2.5 py-1.5 text-right font-mono text-[11px] text-slate-300">
        {fmt(analysisRow?.corr_btc)}
      </td>
      <td className="whitespace-nowrap px-2.5 py-1.5 text-right font-mono text-[11px] text-slate-300">
        {fmt(analysisRow?.beta_btc)}
      </td>
      <td className="whitespace-nowrap px-2.5 py-1.5 text-right font-mono text-[11px] text-slate-300">
        {fmt(analysisRow?.down_corr_btc)}
      </td>
      <td className="whitespace-nowrap px-2.5 py-1.5 text-right font-mono text-[11px] text-slate-300">
        {fmtPct(analysisRow?.vol_annual)}
      </td>
      <td className="whitespace-nowrap px-2.5 py-1.5">
        <ClusterChip cluster={analysisRow?.cluster} />
      </td>
      <td className="whitespace-nowrap px-2.5 py-1.5 text-right font-mono text-[11px] text-slate-300">
        {row.sample_n || 0}
      </td>
      <td className="whitespace-nowrap px-2.5 py-1.5 font-mono text-[10px] text-slate-500">
        {row.span || '—'}
      </td>
      <td className="whitespace-nowrap px-2.5 py-1.5 text-[10px] text-slate-500">
        {row.source || '—'}
        {row.proxy && <span className="ml-1 text-amber-400/80">代理</span>}
        {row.tokenized && <span className="ml-1 text-sky-400/80">代币化</span>}
      </td>
    </tr>
  );
}

function ClusterOverview({ clusters }: { clusters: PoolCluster[] }) {
  if (!clusters.length) return null;
  return (
    <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
      {clusters.map((cluster) => (
        <div key={cluster.id} className={`rounded-lg border px-3 py-2 ${clusterTone(cluster.id)}`}>
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold">{cluster.id}</span>
            <span className="text-[10px] opacity-80">{cluster.size} 个</span>
          </div>
          <p className="mt-1 text-[10px] opacity-80 break-words">{cluster.members.join(' · ')}</p>
        </div>
      ))}
    </div>
  );
}

function correlationColor(value: number | null | undefined): string {
  if (value === null || value === undefined) return 'rgba(51,65,85,0.45)';
  const alpha = 0.15 + Math.min(1, Math.abs(value)) * 0.75;
  return value >= 0 ? `rgba(16,185,129,${alpha})` : `rgba(239,68,68,${alpha})`;
}

function CorrelationMatrix({ data }: { data: PoolAnalysis['corr_matrix'] }) {
  if (!data || data.symbols.length < 2) return null;
  return (
    <div className="overflow-auto rounded-lg border border-slate-800 bg-slate-950/40 p-2">
      <div className="inline-block">
        <div className="flex">
          <div className="w-16 shrink-0" />
          {data.symbols.map((symbol) => (
            <div
              key={symbol}
              className="w-7 shrink-0 text-center text-[8px] text-slate-500"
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
                className="h-5 w-7 shrink-0 border border-slate-900/40 text-center text-[7px] leading-5 text-slate-200"
                style={{ backgroundColor: correlationColor(value) }}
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

export function TokenPoolBoard({ embedded = false }: { embedded?: boolean }) {
  const [payload, setPayload] = useState<TokenPoolPayload | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [classFilter, setClassFilter] = useState('all');
  const [statusFilter, setStatusFilter] = useState('all');
  const [clusterFilter, setClusterFilter] = useState('all');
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

  const rows = useMemo(() => {
    if (!payload) return [];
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

  const visible = useMemo(
    () =>
      rows.filter((row) => {
        const analysisRow = analysis?.rows?.[row.symbol];
        return (
          (classFilter === 'all' || row.class === classFilter) &&
          (statusFilter === 'all' || row.status === statusFilter) &&
          (clusterFilter === 'all' || analysisRow?.cluster === clusterFilter)
        );
      }),
    [rows, analysis, classFilter, statusFilter, clusterFilter],
  );

  const counts = useMemo(() => {
    const acc: Record<string, number> = {};
    for (const row of rows) acc[row.status] = (acc[row.status] ?? 0) + 1;
    return acc;
  }, [rows]);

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
            分类口径 = 40 域资产类别；交易池 = token_registry；覆盖 = DAL 实际历史；
            相关性/Beta/聚类由后端日线计算（缺失诚实灰显）
          </p>
        </header>
      )}

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <SummaryCard label="池内标的" value={payload.summary?.pool_total ?? rows.length} />
        <SummaryCard label="可用（≥250 天）" value={counts.available ?? 0} tone="ok" />
        <SummaryCard label="部分（<250 天）" value={counts.partial ?? 0} tone="warn" />
        <SummaryCard label="缺失 / 无源" value={(counts.missing ?? 0) + (counts.no_source ?? 0)} tone="warn" />
      </div>

      {analysis && (
        <div className="rounded-lg border border-slate-800 bg-slate-900/30 px-3 py-2 text-[10px] text-slate-500">
          分析：{analysis.eligible} 个标的参与 · k={analysis.k || '—'} · 窗口{' '}
          {analysis.window.start || '—'} ~ {analysis.window.end || '—'}（{analysis.window.days} 日）
        </div>
      )}

      {analysis && analysis.clusters.length > 0 && (
        <div className="space-y-1">
          <p className="text-[10px] text-slate-500">聚类概览</p>
          <ClusterOverview clusters={analysis.clusters} />
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <div className="inline-flex rounded-lg border border-slate-700 bg-slate-900 p-0.5">
          <button
            type="button"
            onClick={() => setPoolOnly(true)}
            className={`rounded-md px-2.5 py-1 text-[11px] ${poolOnly ? 'bg-indigo-500/20 text-indigo-200' : 'text-slate-400 hover:text-slate-200'}`}
          >
            仅交易池
          </button>
          <button
            type="button"
            onClick={() => setPoolOnly(false)}
            className={`rounded-md px-2.5 py-1 text-[11px] ${!poolOnly ? 'bg-indigo-500/20 text-indigo-200' : 'text-slate-400 hover:text-slate-200'}`}
          >
            全部 40 域成员
          </button>
        </div>

        <select
          value={classFilter}
          onChange={(event) => setClassFilter(event.target.value)}
          className="rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-300"
        >
          <option value="all">全部类别</option>
          {(payload.classes ?? []).map((cls) => (
            <option key={cls.id} value={cls.id}>
              {cls.label}
            </option>
          ))}
        </select>

        <select
          value={statusFilter}
          onChange={(event) => setStatusFilter(event.target.value)}
          className="rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-300"
        >
          {STATUS_FILTERS.map((item) => (
            <option key={item.id} value={item.id}>
              {item.label}
            </option>
          ))}
        </select>

        {analysis && analysis.clusters.length > 0 && (
          <select
            value={clusterFilter}
            onChange={(event) => setClusterFilter(event.target.value)}
            className="rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-300"
          >
            <option value="all">全部聚类</option>
            {analysis.clusters.map((cluster) => (
              <option key={cluster.id} value={cluster.id}>
                {cluster.id}（{cluster.size}）
              </option>
            ))}
          </select>
        )}

        <span className="ml-auto text-[10px] text-slate-600">
          数据截至 {payload.as_of || '—'} · 显示 {visible.length} / {rows.length}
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
              <th className="px-2.5 py-1.5 text-right font-medium">相关性(BTC)</th>
              <th className="px-2.5 py-1.5 text-right font-medium">Beta</th>
              <th className="px-2.5 py-1.5 text-right font-medium">下跌相关</th>
              <th className="px-2.5 py-1.5 text-right font-medium">年化波动</th>
              <th className="px-2.5 py-1.5 font-medium">聚类</th>
              <th className="px-2.5 py-1.5 text-right font-medium">样本数</th>
              <th className="px-2.5 py-1.5 font-medium">区间</th>
              <th className="px-2.5 py-1.5 font-medium">来源</th>
            </tr>
          </thead>
          <tbody>
            {visible.map((row) => (
              <Row
                key={`${row.class}:${row.symbol}`}
                row={row}
                analysisRow={analysis?.rows?.[row.symbol]}
              />
            ))}
            {visible.length === 0 && (
              <tr>
                <td colSpan={13} className="px-3 py-6 text-center text-[11px] text-slate-500">
                  当前筛选下无标的（不补造）
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {analysis && (
        <details className="rounded-lg border border-slate-800 bg-slate-900/20 p-2" open>
          <summary className="cursor-pointer text-[11px] text-slate-400">
            相关性矩阵（日线 {analysis.window.days} 日 · 锚={analysis.anchor}）
          </summary>
          <div className="mt-2">
            <CorrelationMatrix data={analysis.corr_matrix} />
          </div>
        </details>
      )}

      <p className="text-[10px] text-slate-600">
        状态口径：可用 ≥ {payload.min_days ?? 250} 天；部分 &lt; 250 天；缺失 0 行；无源 = 无可用数据源（如 A 股）。
        相关性/Beta 为后端日线对数收益口径，样本不足显示 —；proxy / 代币化 标的已显式标注，不跨源补齐。
      </p>
    </section>
  );
}

export default TokenPoolBoard;
