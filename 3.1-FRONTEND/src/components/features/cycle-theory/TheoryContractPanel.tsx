'use client';

// 周期理论面板（62-周期理论研究 契约只读投影）
// 四个子 Tab：四周期 / 康波相位 / 资产映射 / 冲突与缺口。
// 红线（SPEC-62 §二）：前端零推断、零重算；只渲染契约字段，
// 契约不可用时 fail-open 灰显「未就绪」，不补造任何相位或方向判断。

import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { queryKey, queryStaleTime } from '@/lib/query-keys';

interface TheoryDispute {
  item?: string;
  alternatives?: Array<{ value?: string; source?: string }>;
  resolution?: string;
}

interface TheoryDataRequirement {
  series?: string;
  item?: string;
  span?: string;
  rows?: number;
  cycles_est?: number;
  status?: string;
  impact?: string;
}

interface TheoryEmpirical {
  date?: string;
  verdict?: string;
  detail?: string;
  basis?: string;
  consequence?: string;
}

interface TheoryComputePolicy {
  allowed?: string[];
  forbidden?: string[];
  unlock_condition?: string;
}

interface TheoryCycle {
  definition?: { length_years?: number[]; driver?: string };
  evidence_level?: string;
  primary_source?: string;
  disputes?: TheoryDispute[];
  compute_policy?: TheoryComputePolicy;
  methods?: Array<{ name?: string; params?: Record<string, unknown>; note?: string; trap?: string }>;
  data_requirements?: TheoryDataRequirement[];
  empirical?: TheoryEmpirical;
  phase_table_version?: string;
  phase_table?: { cycle?: string; phases?: Array<{ phase?: string; from?: string; to?: string }>; disputed?: boolean };
  distill_ref?: string;
  distill_evidence_level?: string;
  distill_note?: string;
}

interface TheoryAssetMapping {
  cycle?: string;
  phase?: string;
  claim?: string;
  evidence_level?: string;
  apply_scope?: string;
  card_ref?: string;
  note?: string;
}

interface TheoryContract {
  schema?: string;
  version?: string;
  reviewed_by?: string;
  reviewed_at?: string;
  disclaimer?: string;
  nesting?: { ratio?: string; ratio_meaning?: string; consistency_rule?: string; evidence_level?: string };
  cycles?: Record<string, TheoryCycle>;
  asset_mapping?: TheoryAssetMapping[];
  consumer_rules?: { allowed_consumers?: string[]; read_only?: boolean; fail_open?: string; must_not?: string[] };
}

interface TheoryApiResponse {
  success: boolean;
  fail_open?: boolean;
  disclaimer?: string;
  source?: string;
  version?: string | null;
  reviewed_by?: string | null;
  reviewed_at?: string | null;
  modified_at?: string | null;
  contract?: TheoryContract;
  error?: string;
}

type SubTab = 'cycles' | 'kondratieff' | 'mapping' | 'disputes';

const SUB_TABS: { id: SubTab; title: string; sub: string }[] = [
  { id: 'cycles', title: '四周期', sub: '定义 · 证据 · 用法' },
  { id: 'kondratieff', title: '康波相位', sub: 'kd 相位表 · 争议' },
  { id: 'mapping', title: '资产映射', sub: '仅展示口径' },
  { id: 'disputes', title: '冲突与缺口', sub: '争议 · 数据门槛' },
];

const CYCLE_ORDER = ['kondratieff', 'kuznets', 'juglar', 'kitchin', 'halving'] as const;

const CYCLE_LABEL: Record<string, string> = {
  kondratieff: '康波（长波）',
  kuznets: '库兹涅茨 / 地产',
  juglar: '朱格拉（中周期）',
  kitchin: '基钦 / 库存',
  halving: 'BTC 减半（4 年）',
};

const PHASE_LABEL: Record<string, string> = {
  recovery: '回升',
  prosperity: '繁荣',
  recession: '衰退',
  depression: '萧条',
  passive_destock: '被动去库',
  active_restock: '主动补库',
  passive_restock: '被动补库',
  active_destock: '主动去库',
};

const EVIDENCE_STYLE: Record<string, string> = {
  A: 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300',
  B: 'border-sky-500/35 bg-sky-500/10 text-sky-300',
  C: 'border-amber-500/35 bg-amber-500/10 text-amber-300',
  D: 'border-slate-700 bg-slate-800/50 text-slate-400',
};

const DATA_STATUS_STYLE: Record<string, string> = {
  collected: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300',
  'available-not-collected': 'border-amber-500/30 bg-amber-500/10 text-amber-300',
  unverified: 'border-slate-700 bg-slate-800/50 text-slate-400',
  unavailable: 'border-red-500/30 bg-red-500/10 text-red-300',
  'unavailable-without-api-key': 'border-red-500/30 bg-red-500/10 text-red-300',
};

const DATA_STATUS_LABEL: Record<string, string> = {
  collected: '已采集',
  'available-not-collected': '可得未采集',
  unverified: '未核实',
  unavailable: '不可得',
  'unavailable-without-api-key': '需 API Key',
};

function cycleName(id?: string): string {
  if (!id) return '—';
  return CYCLE_LABEL[id] ?? id;
}

function phaseName(p?: string): string {
  if (!p) return '—';
  return PHASE_LABEL[p] ?? p;
}

function evidenceChip(level?: string) {
  if (!level) return null;
  const cls = EVIDENCE_STYLE[level] ?? EVIDENCE_STYLE.D;
  return (
    <span className={`inline-flex items-center rounded border px-1.5 py-0.5 text-[10px] font-medium ${cls}`}>
      证据 {level}
    </span>
  );
}

function dataStatusChip(status?: string) {
  if (!status) return null;
  const cls = DATA_STATUS_STYLE[status] ?? 'border-slate-700 bg-slate-800/50 text-slate-400';
  return (
    <span className={`inline-flex items-center rounded border px-1.5 py-0.5 text-[10px] ${cls}`}>
      {DATA_STATUS_LABEL[status] ?? status}
    </span>
  );
}

function SectionTitle({ children }: { children: React.ReactNode }) {
  return <h3 className="mb-2 text-[11px] font-semibold tracking-wider text-slate-500">{children}</h3>;
}

function Metric({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="rounded-lg border border-slate-800 bg-slate-900/40 px-3 py-2">
      <div className="text-[10px] text-slate-500">{label}</div>
      <div className="mt-0.5 text-[12px] text-slate-200">{value || '—'}</div>
    </div>
  );
}

function yearSpan(from?: string, to?: string): number | null {
  if (!from || !to) return null;
  const a = Number(from);
  const b = Number(to);
  if (!Number.isFinite(a) || !Number.isFinite(b) || b <= a) return null;
  return Math.round(b - a);
}

/** 四周期卡片 */
function CycleCards({ cycles }: { cycles: Record<string, TheoryCycle> }) {
  const ids = CYCLE_ORDER.filter((id) => cycles[id]);
  const extra = Object.keys(cycles).filter((id) => !(CYCLE_ORDER as readonly string[]).includes(id));

  return (
    <div className="grid gap-3 lg:grid-cols-2">
      {[...ids, ...extra].map((id) => {
        const c = cycles[id];
        const years = c.definition?.length_years;
        const allowed = c.compute_policy?.allowed ?? [];
        const forbidden = c.compute_policy?.forbidden ?? [];
        return (
          <div key={id} className="rounded-xl border border-slate-800 bg-slate-900/50 p-3.5">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-semibold text-slate-100">{cycleName(id)}</span>
              {years && years.length === 2 && (
                <span className="rounded border border-slate-700 bg-slate-800/60 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                  {years[0]}–{years[1]} 年
                </span>
              )}
              {evidenceChip(c.evidence_level)}
            </div>
            <p className="mt-1 text-[11px] leading-relaxed text-slate-400">{c.definition?.driver || '—'}</p>

            <div className="mt-2.5 space-y-1.5">
              <div className="flex flex-wrap items-center gap-1">
                <span className="text-[10px] text-slate-500">允许</span>
                {allowed.length > 0 ? (
                  allowed.map((a) => (
                    <span
                      key={a}
                      className="rounded border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-0.5 font-mono text-[10px] text-emerald-300"
                    >
                      {a}
                    </span>
                  ))
                ) : (
                  <span className="text-[10px] text-slate-600">无</span>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-1">
                <span className="text-[10px] text-slate-500">禁止</span>
                {forbidden.map((f) => (
                  <span
                    key={f}
                    className="rounded border border-red-500/30 bg-red-500/10 px-1.5 py-0.5 font-mono text-[10px] text-red-300/90 line-through decoration-red-400/60"
                  >
                    {f}
                  </span>
                ))}
              </div>
            </div>

            {c.data_requirements && c.data_requirements.length > 0 && (
              <div className="mt-2.5 border-t border-slate-800 pt-2">
                <SectionTitle>数据门槛</SectionTitle>
                <div className="space-y-1">
                  {c.data_requirements.map((d, i) => (
                    <div key={`${d.series ?? d.item ?? i}`} className="flex flex-wrap items-center gap-1.5 text-[11px]">
                      <span className="text-slate-300">{d.series ?? d.item ?? '—'}</span>
                      {d.span && <span className="font-mono text-[10px] text-slate-500">{d.span}</span>}
                      {typeof d.rows === 'number' && (
                        <span className="text-[10px] text-slate-500">{d.rows} 行</span>
                      )}
                      {typeof d.cycles_est === 'number' && (
                        <span className="text-[10px] text-slate-500">≈{d.cycles_est} 轮</span>
                      )}
                      {dataStatusChip(d.status)}
                    </div>
                  ))}
                </div>
              </div>
            )}

            {c.empirical && (
              <div className="mt-2.5 border-t border-slate-800 pt-2">
                <SectionTitle>已有实证（{c.empirical.date ?? '—'}）</SectionTitle>
                <p className="text-[11px] text-slate-300">{c.empirical.verdict || '—'}</p>
                {(c.empirical.basis || c.empirical.detail) && (
                  <p className="mt-1 text-[10.5px] leading-relaxed text-slate-500">
                    {c.empirical.basis || c.empirical.detail}
                  </p>
                )}
              </div>
            )}

            {c.distill_note && (
              <div className="mt-2 rounded-lg bg-slate-800/40 px-2.5 py-1.5 text-[10.5px] leading-relaxed text-slate-500">
                蒸馏（证据 {c.distill_evidence_level ?? '—'}）：{c.distill_note}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

/** 康波相位表（kd.v1，标 disputed） */
function KondratieffPhases({
  cycle,
  nesting,
}: {
  cycle?: TheoryCycle;
  nesting?: TheoryContract['nesting'];
}) {
  if (!cycle?.phase_table) {
    return (
      <div className="rounded-xl border border-dashed border-slate-800 bg-slate-900/30 px-4 py-6 text-center text-[11px] text-slate-500">
        契约未提供康波相位表（不补造）
      </div>
    );
  }
  const phases = cycle.phase_table.phases ?? [];
  return (
    <div className="space-y-3">
      <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3.5">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-sm font-semibold text-slate-100">第五次康波相位表</span>
          <span className="rounded border border-slate-700 bg-slate-800/60 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
            {cycle.phase_table_version ?? 'kd.v1'}
          </span>
          {cycle.phase_table.disputed && (
            <span className="rounded border border-amber-500/35 bg-amber-500/10 px-1.5 py-0.5 text-[10px] text-amber-300">
              口径存争议（disputed）
            </span>
          )}
          {evidenceChip(cycle.distill_evidence_level ?? cycle.evidence_level)}
        </div>
        <p className="mt-1 text-[10.5px] text-slate-500">
          人工版本化查表，契约禁止任何滤波 / FFT 自算长波相位（样本约 2 轮，统计推断无效）
        </p>

        <div className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
          {phases.map((p, i) => (
            <div key={`${p.phase}-${i}`} className="rounded-lg border border-slate-800 bg-slate-900/60 px-3 py-2.5">
              <div className="flex items-center justify-between">
                <span className="text-[12px] font-semibold text-slate-200">{phaseName(p.phase)}</span>
                <span className="font-mono text-[10px] text-slate-600">#{i + 1}</span>
              </div>
              <div className="mt-1 font-mono text-[11px] text-slate-400">
                {p.from ?? '—'} → {p.to ?? '—'}
              </div>
              <div className="mt-0.5 text-[10px] text-slate-600">
                {yearSpan(p.from, p.to) ?? '—'} 年
              </div>
            </div>
          ))}
        </div>
      </div>

      {nesting && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3.5">
          <SectionTitle>嵌套比例（仅一致性校验，不作相位推断）</SectionTitle>
          <div className="grid gap-2 sm:grid-cols-3">
            <Metric label="比例" value={<span className="font-mono">{nesting.ratio ?? '—'}</span>} />
            <Metric label="含义" value={nesting.ratio_meaning ?? '—'} />
            <Metric label="证据" value={evidenceChip(nesting.evidence_level)} />
          </div>
          {nesting.consistency_rule && (
            <p className="mt-2 text-[10.5px] leading-relaxed text-slate-500">{nesting.consistency_rule}</p>
          )}
        </div>
      )}

      {cycle.disputes && cycle.disputes.length > 0 && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3.5">
          <SectionTitle>康波口径争议</SectionTitle>
          <div className="space-y-2">
            {cycle.disputes.map((d, i) => (
              <div key={`${d.item}-${i}`} className="rounded-lg bg-slate-800/40 px-3 py-2">
                <div className="text-[11px] font-medium text-slate-200">{d.item ?? '—'}</div>
                <ul className="mt-1 space-y-0.5">
                  {(d.alternatives ?? []).map((a, j) => (
                    <li key={j} className="text-[10.5px] text-slate-400">
                      · {a.value ?? '—'}
                      <span className="ml-1 font-mono text-slate-600">[{a.source ?? '—'}]</span>
                    </li>
                  ))}
                </ul>
                {d.resolution && (
                  <p className="mt-1 text-[10.5px] text-sky-300/80">处置：{d.resolution}</p>
                )}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

/** 资产映射表（全部 display_only） */
function AssetMappingTable({ items }: { items: TheoryAssetMapping[] }) {
  if (items.length === 0) {
    return (
      <div className="rounded-xl border border-dashed border-slate-800 bg-slate-900/30 px-4 py-6 text-center text-[11px] text-slate-500">
        契约未提供资产映射（不补造）
      </div>
    );
  }
  const nonDisplay = items.filter((m) => m.apply_scope !== 'display_only');
  return (
    <div className="space-y-3">
      <div className="rounded-lg border border-amber-700/40 bg-amber-950/25 px-4 py-2 text-[11px] text-amber-300/90">
        资产映射为文献观点，契约内全部为 <span className="font-mono">display_only</span>（仅展示）；不得读作方向信号
        {nonDisplay.length > 0 && `（另有 ${nonDisplay.length} 条非 display_only，需人工复核）`}
      </div>
      <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/50">
        <table className="w-full min-w-[720px] text-left text-[11px]">
          <thead>
            <tr className="border-b border-slate-800 text-[10px] text-slate-500">
              <th className="px-3 py-2 font-medium">周期</th>
              <th className="px-3 py-2 font-medium">相位</th>
              <th className="px-3 py-2 font-medium">文献观点</th>
              <th className="px-3 py-2 font-medium">证据</th>
              <th className="px-3 py-2 font-medium">用法</th>
              <th className="px-3 py-2 font-medium">卡片引用</th>
            </tr>
          </thead>
          <tbody>
            {items.map((m, i) => (
              <tr key={i} className="border-b border-slate-800/60 last:border-0">
                <td className="whitespace-nowrap px-3 py-2 text-slate-300">{cycleName(m.cycle)}</td>
                <td className="whitespace-nowrap px-3 py-2 text-slate-400">{phaseName(m.phase)}</td>
                <td className="px-3 py-2 text-slate-200">
                  {m.claim ?? '—'}
                  {m.note && <div className="mt-0.5 text-[10px] text-slate-500">{m.note}</div>}
                </td>
                <td className="whitespace-nowrap px-3 py-2">{evidenceChip(m.evidence_level)}</td>
                <td className="whitespace-nowrap px-3 py-2">
                  <span className="rounded border border-slate-700 bg-slate-800/60 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                    {m.apply_scope ?? '—'}
                  </span>
                </td>
                <td className="px-3 py-2 font-mono text-[10px] text-slate-500">
                  {m.card_ref ? (
                    <span title={m.card_ref}>{m.card_ref.split('/').pop()}</span>
                  ) : (
                    '—'
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/** 冲突登记 + 证据缺口 */
function DisputesAndGaps({ cycles, contract }: { cycles: Record<string, TheoryCycle>; contract: TheoryContract }) {
  const disputes: Array<{ cycle: string } & TheoryDispute> = [];
  for (const id of Object.keys(cycles)) {
    for (const d of cycles[id].disputes ?? []) disputes.push({ cycle: id, ...d });
  }
  const gaps: Array<{ cycle: string; req: TheoryDataRequirement }> = [];
  for (const id of Object.keys(cycles)) {
    for (const req of cycles[id].data_requirements ?? []) {
      if (req.status && req.status !== 'collected') gaps.push({ cycle: id, req });
    }
  }
  const empiricals = Object.keys(cycles)
    .map((id) => ({ cycle: id, e: cycles[id].empirical }))
    .filter((x) => x.e);
  const mustNot = contract.consumer_rules?.must_not ?? [];

  return (
    <div className="space-y-3">
      <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3.5">
        <SectionTitle>口径冲突登记（{disputes.length} 条，契约内）</SectionTitle>
        <div className="space-y-2">
          {disputes.map((d, i) => (
            <div key={i} className="rounded-lg bg-slate-800/40 px-3 py-2">
              <div className="flex flex-wrap items-center gap-2">
                <span className="rounded border border-slate-700 bg-slate-900/60 px-1.5 py-0.5 text-[10px] text-slate-400">
                  {cycleName(d.cycle)}
                </span>
                <span className="text-[11px] font-medium text-slate-200">{d.item ?? '—'}</span>
              </div>
              <ul className="mt-1 space-y-0.5">
                {(d.alternatives ?? []).map((a, j) => (
                  <li key={j} className="text-[10.5px] text-slate-400">
                    · {a.value ?? '—'}
                    <span className="ml-1 font-mono text-slate-600">[{a.source ?? '—'}]</span>
                  </li>
                ))}
              </ul>
              {d.resolution && <p className="mt-1 text-[10.5px] text-sky-300/80">处置：{d.resolution}</p>}
            </div>
          ))}
          {disputes.length === 0 && <p className="text-[11px] text-slate-500">契约内无登记争议</p>}
        </div>
        <p className="mt-2 text-[10px] text-slate-600">
          完整冲突台账（含四阶段长度、三次机会节点等）见 62 域 THEORY-REGISTRY.md §3
        </p>
      </div>

      <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3.5">
        <SectionTitle>证据缺口（数据门槛未采集 / 不可得，{gaps.length} 项）</SectionTitle>
        <div className="space-y-1">
          {gaps.map((g, i) => (
            <div key={i} className="flex flex-wrap items-center gap-1.5 text-[11px]">
              <span className="w-28 shrink-0 text-slate-500">{cycleName(g.cycle)}</span>
              <span className="text-slate-300">{g.req.series ?? g.req.item ?? '—'}</span>
              {g.req.span && <span className="font-mono text-[10px] text-slate-500">{g.req.span}</span>}
              {dataStatusChip(g.req.status)}
            </div>
          ))}
          {gaps.length === 0 && <p className="text-[11px] text-slate-500">无未采集门槛</p>}
        </div>
      </div>

      <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3.5">
        <SectionTitle>已有实证结论</SectionTitle>
        <div className="space-y-2">
          {empiricals.map(({ cycle, e }) => (
            <div key={cycle} className="rounded-lg bg-slate-800/40 px-3 py-2">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-[11px] font-medium text-slate-200">{cycleName(cycle)}</span>
                <span className="font-mono text-[10px] text-slate-500">{e?.date ?? '—'}</span>
                <span className="rounded border border-slate-700 bg-slate-900/60 px-1.5 py-0.5 text-[10px] text-slate-300">
                  {e?.verdict ?? '—'}
                </span>
              </div>
              {(e?.detail || e?.basis) && (
                <p className="mt-1 text-[10.5px] leading-relaxed text-slate-500">{e?.detail || e?.basis}</p>
              )}
              {e?.consequence && <p className="mt-0.5 text-[10.5px] text-amber-300/80">后果：{e.consequence}</p>}
            </div>
          ))}
          {empiricals.length === 0 && <p className="text-[11px] text-slate-500">契约内无实证登记</p>}
        </div>
      </div>

      {mustNot.length > 0 && (
        <div className="rounded-xl border border-red-900/40 bg-red-950/20 p-3.5">
          <SectionTitle>下游禁止项（consumer_rules.must_not）</SectionTitle>
          <ul className="space-y-0.5">
            {mustNot.map((m, i) => (
              <li key={i} className="text-[11px] text-red-300/85">
                ✕ {m}
              </li>
            ))}
          </ul>
          {contract.consumer_rules?.fail_open && (
            <p className="mt-1.5 text-[10.5px] text-slate-500">fail-open：{contract.consumer_rules.fail_open}</p>
          )}
        </div>
      )}
    </div>
  );
}

export function TheoryContractPanel() {
  const [tab, setTab] = useState<SubTab>('cycles');

  const query = useQuery({
    queryKey: queryKey('theory', 'contract'),
    queryFn: async (): Promise<TheoryApiResponse> => {
      const res = await fetch('/api/theory/contract', { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return (await res.json()) as TheoryApiResponse;
    },
    staleTime: queryStaleTime('theory'),
    retry: false,
  });

  if (query.isLoading) {
    return (
      <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-6 text-center text-xs text-slate-500">
        理论契约加载中…
      </div>
    );
  }

  if (query.isError) {
    const msg = (query.error as Error | null)?.message ?? '加载失败';
    return (
      <div className="rounded-xl border border-red-900/50 bg-red-950/30 p-4 text-xs text-red-400">
        理论契约读取失败：{msg}（不展示任何推断内容）
      </div>
    );
  }

  const data = query.data;

  // fail-open：契约缺失/解析失败时只灰显，不补造
  if (!data?.success || !data.contract) {
    return (
      <div className="rounded-xl border border-amber-800/40 bg-amber-950/20 p-4 text-xs text-amber-300/90">
        理论契约未就绪（fail-open）：{data?.error ?? 'contract unavailable'}
        <div className="mt-1 font-mono text-[10px] text-slate-500">
          来源 {data?.source ?? '62-周期理论研究/theory_contract.v1.json'}
        </div>
      </div>
    );
  }

  const contract = data.contract;
  const cycles = contract.cycles ?? {};

  return (
    <div className="space-y-3">
      {/* 红线声明 + 版本签署 */}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border border-amber-700/40 bg-amber-950/25 px-4 py-2.5">
        <span className="text-[11px] text-amber-300/90">⚠️ {data.disclaimer ?? contract.disclaimer ?? '仅展示，不产方向票'}</span>
        <span className="font-mono text-[10px] text-slate-500">v{data.version ?? contract.version ?? '—'}</span>
        <span className="text-[10px] text-slate-500">
          签署 {data.reviewed_by ?? contract.reviewed_by ?? '—'} · {data.reviewed_at ?? contract.reviewed_at ?? '—'}
        </span>
        {data.modified_at && (
          <span className="text-[10px] text-slate-600">文件更新 {data.modified_at.slice(0, 19).replace('T', ' ')}</span>
        )}
      </div>

      {/* 子 Tab */}
      <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
        {SUB_TABS.map((item) => {
          const active = tab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => setTab(item.id)}
              className={`rounded-xl border px-3.5 py-2.5 text-left transition-colors ${
                active
                  ? 'border-indigo-500/55 bg-gradient-to-b from-indigo-500/12 to-indigo-500/[0.03]'
                  : 'border-slate-800 bg-slate-900/40 hover:border-slate-700'
              }`}
            >
              <span className={`text-[13px] font-semibold ${active ? 'text-indigo-200' : 'text-slate-300'}`}>
                {item.title}
              </span>
              <span className="mt-0.5 block text-[10px] text-slate-500">{item.sub}</span>
            </button>
          );
        })}
      </div>

      {tab === 'cycles' && <CycleCards cycles={cycles} />}
      {tab === 'kondratieff' && <KondratieffPhases cycle={cycles.kondratieff} nesting={contract.nesting} />}
      {tab === 'mapping' && <AssetMappingTable items={contract.asset_mapping ?? []} />}
      {tab === 'disputes' && <DisputesAndGaps cycles={cycles} contract={contract} />}
    </div>
  );
}

export default TheoryContractPanel;
