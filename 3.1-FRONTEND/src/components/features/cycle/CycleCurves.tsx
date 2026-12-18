'use client';

// 周期曲线（P3：零计算）
// 康波相位带读契约；宏观三周期读 40 P1b 产物（theory_cycle.json）；减半分支读 11 域
// 红线：不画价格目标、不做滤波自算、不做统计投影

import { useQuery } from '@tanstack/react-query';
import { queryKey, queryStaleTime } from '@/lib/query-keys';
import { CycleHalvingBranch } from './CycleHalvingBranch';
import { CycleMacroRows } from './CycleMacroRows';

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

  return (
    <div className="space-y-3">
      <div className="rounded-lg border border-amber-700/40 bg-amber-950/25 px-3 py-2 text-[11px] text-amber-300/90">
        P1 康波相位带来自契约人工相位表；P2 已接入 11 域减半分支；P3
        已接入宏观三周期（库兹涅茨 / 朱格拉 / 基钦，40 P1b 产物）；P4 已接入相位投影（右端浅带 =
        下一转折时间窗，历史均长外推、不计权）。任何图都不表示价格。
      </div>

      <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3.5">
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <span className="text-[11.5px] font-semibold text-slate-200">康波 · 长波相位带</span>
          <span className="rounded border border-slate-700 bg-slate-800/60 px-1.5 py-0.5 font-mono text-[9.5px] text-slate-400">
            {kondratieff?.phase_table_version ?? 'kd.v1'}
          </span>
          {kondratieff?.phase_table?.disputed && (
            <span className="rounded border border-amber-500/35 bg-amber-500/10 px-1.5 py-0.5 text-[9.5px] text-amber-300">
              口径存争议（disputed）
            </span>
          )}
          <span className="text-[9.5px] text-slate-600">禁止滤波/FFT 自算长波相位（样本约 2 轮）</span>
        </div>

        <div className="relative h-16 overflow-hidden rounded border border-slate-800 bg-[#0a1526]">
          {phases.length > 0 ? (
            phases.map((p) => {
              const from = Number(p.from);
              const to = Number(p.to);
              if (!Number.isFinite(from) || !Number.isFinite(to) || to <= from) return null;
              return (
                <div
                  key={`${p.phase}-${p.from}`}
                  className={`absolute inset-y-0 flex flex-col items-center justify-center border-r border-dashed border-slate-500/25 ${
                    PHASE_STYLE[p.phase ?? ''] ?? 'bg-slate-500/10'
                  }`}
                  style={{ left: `${pct(from)}%`, width: `${pct(to) - pct(from)}%` }}
                >
                  <span className="text-[10px] text-slate-200">{PHASE_LABEL[p.phase ?? ''] ?? p.phase ?? '—'}</span>
                  <span className="mt-0.5 font-mono text-[9px] text-slate-500">
                    {p.from} → {p.to}
                  </span>
                </div>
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
          <span>竖线 = 当前年份（{currentYear}）· 无统计投影</span>
          <span>{END}</span>
        </div>
      </div>

      <div className="text-[10.5px] font-semibold text-slate-300">
        实际与投影（实线=实际，右端淡紫带=下一转折时间窗口，不计权、非价格）
      </div>
      <CycleMacroRows />

      <div className="border-l-2 border-slate-800 pl-3">
        <div className="mb-1.5 text-[10px] text-slate-500">└ 基钦分支 · 4 年减半（供给侧时间锚，P2 已接入 11 域）</div>
        <CycleHalvingBranch />
      </div>

      <div className="text-[9.5px] leading-relaxed text-slate-600">
        端点规则：末端 6 期灰底为端点低置信（CF 滤波器端点必然偏差）；投影规则：右端淡紫带 =
        下一转折时间窗（锚点 + 均长/2 ± 均长/4），只给月份区间、不给数值、不计权；任何图不出现目标价。
      </div>
    </div>
  );
}

export default CycleCurves;
