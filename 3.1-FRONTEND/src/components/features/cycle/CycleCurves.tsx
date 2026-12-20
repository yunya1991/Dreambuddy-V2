'use client';

// 周期曲线（P3：零计算）
// 康波相位带读契约；宏观三周期与减半分支都读 40 P1b 产物（theory_cycle.json）
// 红线：不画价格目标、不做滤波自算、不做统计投影

import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { queryKey, queryStaleTime } from '@/lib/query-keys';
import { CycleHalvingBranch } from './CycleHalvingBranch';
import { CycleMacroRows, DevCell } from './CycleMacroRows';
import { useTheoryCycle } from './useTheoryCycle';

interface PhaseRow {
  phase?: string;
  from?: string;
  to?: string;
}

interface TheoryApiResponse {
  success: boolean;
  contract?: {
    cycles?: {
      kondratieff?: {
        phase_table?: { phases?: PhaseRow[]; disputed?: boolean };
        phase_table_version?: string;
        distill_evidence_level?: string;
        evidence_level?: string;
      };
    };
  };
  version?: string | null;
  error?: string;
}

const PHASE_LABEL: Record<string, string> = {
  recovery: '回升',
  prosperity: '繁荣',
  recession: '衰退',
  depression: '萧条',
};

const PHASE_STYLE: Record<string, string> = {
  recovery: 'bg-emerald-500/15',
  prosperity: 'bg-amber-500/15',
  recession: 'bg-orange-500/15',
  depression: 'bg-red-500/15',
};

const START = 1982;
const END = 2035;

function pct(year: number): number {
  return Math.max(0, Math.min(100, ((year - START) / (END - START)) * 100));
}

export function CycleCurves({ currentYear }: { currentYear: number }) {
  const [selectedKey, setSelectedKey] = useState<string | null>(null);

  useEffect(() => {
    if (!selectedKey) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setSelectedKey(null);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [selectedKey]);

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

  const kondratieff = query.data?.contract?.cycles?.kondratieff;
  const phases = kondratieff?.phase_table?.phases ?? [];
  const cursor = pct(currentYear + 0.5);
  const selectedPhase = selectedKey ? phases.find((p) => `${p.phase}-${p.from}` === selectedKey) : undefined;
  const selectedFrom = selectedPhase ? Number(selectedPhase.from) : NaN;
  const selectedTo = selectedPhase ? Number(selectedPhase.to) : NaN;

  // 康波 4 格：相位位置/半段读 nesting_view（/api/cycle/theory），当前段/距段末读契约相位表；缺失一律「—」
  const theory = useTheoryCycle();
  const kdLayer = theory.data?.data?.nesting_view?.layers?.find((layer) => layer.cycle === 'kondratieff');
  const kdDeg = typeof kdLayer?.phase_deg === 'number' ? kdLayer.phase_deg : null;
  const kdHalf = kdLayer?.phase_half ?? null;
  const activePhase = phases.find((p) => {
    const from = Number(p.from);
    const to = Number(p.to);
    return Number.isFinite(from) && Number.isFinite(to) && currentYear >= from && currentYear < to;
  });
  const activeTo = activePhase ? Number(activePhase.to) : NaN;
  const yearsToEnd = Number.isFinite(activeTo) ? activeTo - currentYear : null;

  return (
    <div className="space-y-3">
      <div className="rounded-lg border border-amber-700/40 bg-amber-950/25 px-3 py-2 text-[11px] text-amber-300/90">
        理论 = 历史均长归一形态（时间锚，非价格）；实际 = 带通/库存销售实测；阴影 = 端点低置信区；右端紫带 =
        下一转折时间窗。任何一条线都不是价格预测，不产生买卖方向。
      </div>

      <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3.5">
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <span className="text-[11.5px] font-semibold text-slate-200">康波</span>
          <span className="font-mono text-[9.5px] text-slate-600">契约 phase_table · 52.5y</span>
          <span
            className={`rounded border px-1.5 py-0.5 text-[9.5px] ${
              kdHalf === 'second'
                ? 'border-amber-500/40 bg-amber-500/10 text-amber-300'
                : kdHalf === 'first'
                  ? 'border-indigo-400/40 bg-indigo-500/10 text-indigo-300'
                  : 'border-slate-700 bg-slate-800/60 text-slate-500'
            }`}
          >
            {kdHalf === 'second' ? '后半' : kdHalf === 'first' ? '前半' : '半段未定'}
          </span>
          <span
            className={`rounded border px-1.5 py-0.5 text-[9.5px] ${
              activePhase
                ? (PHASE_STYLE[activePhase.phase ?? ''] ?? 'border-slate-700 bg-slate-800/60 text-slate-300')
                : 'border-slate-700 bg-slate-800/60 text-slate-500'
            }`}
          >
            {activePhase ? (PHASE_LABEL[activePhase.phase ?? ''] ?? activePhase.phase ?? '相位未定') : '相位未定'}
          </span>
          {kondratieff?.phase_table?.disputed && (
            <span className="rounded border border-amber-500/35 bg-amber-500/10 px-1.5 py-0.5 text-[9.5px] text-amber-300">
              口径存争议（disputed）
            </span>
          )}
          <span className="ml-auto rounded border border-slate-600/60 bg-slate-700/30 px-1.5 py-0.5 text-[9.5px] text-slate-400">
            方向恒 null · 不计权
          </span>
        </div>

        <div className="relative h-16 overflow-hidden rounded border border-slate-800 bg-[#0a1526]">
          {phases.length > 0 ? (
            phases.map((p) => {
              const from = Number(p.from);
              const to = Number(p.to);
              if (!Number.isFinite(from) || !Number.isFinite(to) || to <= from) return null;
              const key = `${p.phase}-${p.from}`;
              const active = selectedKey === key;
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => setSelectedKey(active ? null : key)}
                  aria-pressed={active}
                  aria-label={`${PHASE_LABEL[p.phase ?? ''] ?? p.phase ?? '相位'} ${p.from} 至 ${p.to}`}
                  title={`${PHASE_LABEL[p.phase ?? ''] ?? p.phase ?? '相位'} ${p.from} → ${p.to}`}
                  className={`absolute inset-y-0 flex flex-col items-center justify-center overflow-hidden border-r border-dashed border-slate-500/25 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-400/70 ${
                    PHASE_STYLE[p.phase ?? ''] ?? 'bg-slate-500/10'
                  } ${active ? 'ring-1 ring-inset ring-sky-300/70' : 'hover:brightness-125'}`}
                  style={{ left: `${pct(from)}%`, width: `${pct(to) - pct(from)}%` }}
                >
                  <span className="text-[10px] text-slate-200">{PHASE_LABEL[p.phase ?? ''] ?? p.phase ?? '—'}</span>
                  <span className="mt-0.5 font-mono text-[9px] text-slate-500">
                    {p.from} → {p.to}
                  </span>
                </button>
              );
            })
          ) : (
            <div className="flex h-full items-center justify-center text-[10px] text-slate-600">
              {query.isError ? '契约读取失败（fail-open，不补造）' : '契约未提供康波相位表（不补造）'}
            </div>
          )}
          <div className="pointer-events-none absolute inset-y-0 w-px bg-slate-100/80" style={{ left: `${cursor}%` }} />
        </div>
        <div className="mt-1.5 flex items-center justify-between text-[9.5px] text-slate-600">
          <span>{START}</span>
          <span>竖线 = 当前年份（{currentYear}）· 点相位块查看阶段说明 · 无统计投影</span>
          <span>{END}</span>
        </div>

        <div className="mt-2 grid grid-cols-2 gap-1.5 sm:grid-cols-4">
          <DevCell k="相位位置" v={kdDeg !== null ? `${kdDeg.toFixed(1)}°` : '—'} />
          <DevCell
            k="当前段"
            v={
              activePhase
                ? `${PHASE_LABEL[activePhase.phase ?? ''] ?? activePhase.phase ?? '—'} ${activePhase.from}–${activePhase.to}`
                : '—'
            }
          />
          <DevCell k="距段末（契约）" v={yearsToEnd !== null ? `${yearsToEnd.toFixed(1)} 年` : '—'} />
          <DevCell
            k="口径"
            v={`${kondratieff?.phase_table_version ?? '—'} · ${kondratieff?.phase_table?.disputed ? '争议' : '无争议'}`}
          />
        </div>

        {selectedPhase && (
          <div className="mt-1.5 rounded border border-sky-500/30 bg-sky-500/5 px-2.5 py-1.5">
            <div className="flex items-start justify-between gap-2">
              <div className="text-[10.5px] font-semibold text-sky-200">
                {PHASE_LABEL[selectedPhase.phase ?? ''] ?? selectedPhase.phase ?? '相位'}
                <span className="ml-1.5 font-mono text-[9.5px] font-normal text-sky-300/80">
                  {selectedPhase.from} → {selectedPhase.to}
                </span>
              </div>
              <button
                type="button"
                onClick={() => setSelectedKey(null)}
                aria-label="关闭阶段说明"
                className="shrink-0 rounded border border-slate-700 px-1 text-[10px] leading-4 text-slate-400 hover:border-slate-500 hover:text-slate-200"
              >
                ×
              </button>
            </div>
            <dl className="mt-1 grid grid-cols-1 gap-x-3 gap-y-0.5 text-[9.5px] sm:grid-cols-2">
              <div className="flex gap-1.5">
                <dt className="shrink-0 text-slate-500">时长</dt>
                <dd className="text-slate-300">
                  {Number.isFinite(selectedFrom) && Number.isFinite(selectedTo)
                    ? `${selectedTo - selectedFrom} 年（相位表起止差）`
                    : '—'}
                </dd>
              </div>
              <div className="flex gap-1.5">
                <dt className="shrink-0 text-slate-500">判定口径</dt>
                <dd className="text-slate-300">人工相位表（契约冻结，禁止滤波/FFT 自算）</dd>
              </div>
              <div className="flex gap-1.5">
                <dt className="shrink-0 text-slate-500">契约版本</dt>
                <dd className="font-mono text-slate-300">{kondratieff?.phase_table_version ?? 'kd.v1'}</dd>
              </div>
              <div className="flex gap-1.5">
                <dt className="shrink-0 text-slate-500">争议标记</dt>
                <dd className={kondratieff?.phase_table?.disputed ? 'text-amber-300' : 'text-slate-300'}>
                  {kondratieff?.phase_table?.disputed ? '存争议（disputed）' : '无争议标记'}
                </dd>
              </div>
              <div className="flex gap-1.5">
                <dt className="shrink-0 text-slate-500">证据等级</dt>
                <dd className="font-mono text-slate-300">
                  {kondratieff?.evidence_level ?? kondratieff?.distill_evidence_level ?? '—'}
                </dd>
              </div>
            </dl>
            <p className="mt-1 text-[9px] leading-relaxed text-slate-500">
              长波样本仅约 2 轮：相位边界为人工判定并冻结，本图不据此产生方向或价格判断；实时判定较事后定年存在滞后。
            </p>
          </div>
        )}
      </div>

      <div className="text-[10.5px] font-semibold text-slate-300">
        四周期曲线（实线=实际，右端淡紫带=下一转折时间窗口，不计权、非价格）
      </div>
      <CycleMacroRows kitchinExtra={<CycleHalvingBranch />} />

      <div className="text-[9.5px] leading-relaxed text-slate-600">
        口径：康波只读契约人工相位表（样本约 2 轮，禁止滤波/FFT 自算）；库兹涅茨 / 朱格拉 = CF 带通 +
        Bry-Boschan 转折点；基钦 = 库存/销售四阶段。偏差 = 实测均长 vs 期望均长，连续 2 期同向且 &gt; 20%
        才升级展示。端点规则：末端 6 期灰底为端点低置信（CF 滤波器端点必然偏差）；投影窗 = 锚点 + 均长/2 ±
        均长/4，只给月份区间、不给数值、不计权；任何图都不出现目标价。
      </div>
    </div>
  );
}

export default CycleCurves;
