// 窗口推演 · 纯函数（无 React/Next 依赖，便于单测）
// 来源：40 cycle_forecast.windows（唯一 SOT，已标准化）+ 62 契约康波 phase_table + allocation_plan 表 A
// 红线：只做布局裁剪 / 均长算术 / 查表 A 取极值；不读原始投影字段、不引入新数据、不新造评分、不产价格判断

export type LaneKey = 'kondratieff' | 'kuznets' | 'juglar' | 'kitchin';

export const LANE_ORDER: readonly LaneKey[] = ['kondratieff', 'kuznets', 'juglar', 'kitchin'] as const;

export const LANE_LABEL: Record<LaneKey, string> = {
  kondratieff: '康波',
  kuznets: '库兹涅茨',
  juglar: '朱格拉',
  kitchin: '基钦',
};

export const PHASE_LABEL: Record<string, string> = {
  recovery: '回升',
  prosperity: '繁荣',
  recession: '衰退',
  depression: '萧条',
  expansion: '扩张',
  contraction: '收缩',
  active_restock: '主动补库',
  passive_restock: '被动补库',
  active_destock: '主动去库',
  passive_destock: '被动去库',
};

export interface KondratieffPhase {
  phase: string;
  from: string;
  to: string;
}

export interface LayerInput {
  key: LaneKey;
  phase: string | null;
  meanCycleYears: number | null;
  /** 引擎窗口（cycle_forecast.windows[].from/to，[起, 止] 月份），此处仅做布局裁剪 */
  window: [string, string] | null;
  phaseSince: string | null;
}

export interface TimelineSegment {
  start: string;
  end: string;
  kind: 'cur' | 'win' | 'now';
  label: string | null;
  title: string;
}

export interface TimelineLane {
  key: LaneKey;
  label: string;
  segments: TimelineSegment[];
  note: string | null;
}

/** 'YYYY-MM' → 年浮点（2026-11 → 2026.833）；非法返回 null */
export function monthToYear(value: unknown): number | null {
  if (typeof value !== 'string' || value.length < 7) return null;
  const year = Number(value.slice(0, 4));
  const month = Number(value.slice(5, 7));
  if (!Number.isFinite(year) || !Number.isFinite(month) || month < 1 || month > 12) return null;
  return year + (month - 1) / 12;
}

/** 月份比较：返回 a - b 的月差（用于窗口判定） */
export function monthDiff(a: string, b: string): number {
  const ya = monthToYear(a);
  const yb = monthToYear(b);
  if (ya === null || yb === null) return 0;
  return Math.round((ya - yb) * 12);
}

function clampRange(start: number, end: number, lo: number, hi: number): [number, number] | null {
  const a = Math.max(start, lo);
  const b = Math.min(end, hi);
  return b > a ? [a, b] : null;
}

/**
 * 四层时间轴：康波用契约分期（历史相位段），其余三层用引擎窗口（cycle_forecast.windows）。
 * 视窗 [nowMonth, nowMonth + years]，超出部分裁掉；无引擎窗口的层给 note，不补造。
 */
export function buildTimeline(
  layers: LayerInput[],
  kdPhases: KondratieffPhase[],
  nowMonth: string,
  years = 10,
): TimelineLane[] {
  const nowYear = monthToYear(nowMonth);
  const lo = nowYear ?? monthToYear('2026-12') ?? 2026;
  const hi = lo + years;

  return LANE_ORDER.map((key) => {
    const label = LANE_LABEL[key];
    if (key === 'kondratieff') {
      if (kdPhases.length === 0) {
        return { key, label, segments: [], note: '契约 phase_table 不可用' };
      }
      const segments: TimelineSegment[] = [];
      for (const phase of kdPhases) {
        const from = monthToYear(`${phase.from}-01`);
        const to = monthToYear(`${phase.to}-01`);
        if (from === null || to === null) continue;
        const range = clampRange(from, to, lo, hi);
        if (!range) continue;
        const isCurrent = nowYear !== null && nowYear >= from && nowYear < to;
        segments.push({
          start: `${phase.from}-01`,
          end: `${phase.to}-01`,
          kind: isCurrent ? 'cur' : 'now',
          label: isCurrent ? `${PHASE_LABEL[phase.phase] ?? phase.phase}（契约分期）` : null,
          title: `康波 ${PHASE_LABEL[phase.phase] ?? phase.phase} ${phase.from}–${phase.to}（契约人工分期，存争议）`,
        });
      }
      const lastTo = kdPhases[kdPhases.length - 1]?.to ?? null;
      const trailing = lastTo && monthToYear(`${lastTo}-01`) !== null && (monthToYear(`${lastTo}-01`) as number) < hi;
      return {
        key,
        label,
        segments,
        note: trailing ? `契约分期止于 ${lastTo}，其后不补造` : null,
      };
    }

    const layer = layers.find((l) => l.key === key);
    if (!layer || !layer.window) {
      return { key, label, segments: [], note: '无引擎窗口（产物未提供，不补造）' };
    }
    const [ws, we] = layer.window;
    const winStart = monthToYear(ws);
    const winEnd = monthToYear(we);
    if (winStart === null || winEnd === null) {
      return { key, label, segments: [], note: '引擎窗口畸形（不补造）' };
    }
    const segments: TimelineSegment[] = [];
    const curRange = clampRange(lo, winStart, lo, hi);
    if (curRange) {
      segments.push({
        start: nowMonth,
        end: ws,
        kind: 'cur',
        label: `当前 ${PHASE_LABEL[layer.phase ?? ''] ?? layer.phase ?? '—'}`,
        title: `${label} 当前相位 ${layer.phase ?? '—'}（引擎窗口开启前）`,
      });
    }
    const winRange = clampRange(winStart, winEnd, lo, hi);
    if (winRange) {
      segments.push({
        start: ws,
        end: we,
        kind: 'win',
        label: winEnd - winStart >= 1 ? `${ws} → ${we}` : null,
        title: `${label} 转折时间窗 ${ws} ~ ${we}（历史均长外推，不计权）`,
      });
    }
    return {
      key,
      label,
      segments,
      note: winEnd < lo ? '转折窗已过期（产物未更新）' : null,
    };
  });
}

export interface WindowBullet {
  text: string;
  tone: 'win' | 'kd' | 'phase';
}

/**
 * 窗口卡要点：转折窗落入视野的层 + 康波分期转段 + 约 N 个完整段（均长算术，显式标注）。
 */
export function buildWindowBullets(
  months: number,
  layers: LayerInput[],
  kdPhases: KondratieffPhase[],
  nowMonth: string,
): WindowBullet[] {
  const bullets: WindowBullet[] = [];
  const horizon = months;

  for (const key of ['kuznets', 'juglar', 'kitchin'] as const) {
    const layer = layers.find((l) => l.key === key);
    if (!layer || !layer.window) continue;
    const [ws, we] = layer.window;
    const startOffset = monthDiff(ws, nowMonth);
    const endOffset = monthDiff(we, nowMonth);
    const ongoing = startOffset < 0 && endOffset >= 0;
    if (!ongoing && (startOffset < 0 || startOffset > horizon)) continue;
    const phaseText = PHASE_LABEL[layer.phase ?? ''] ?? layer.phase ?? '—';
    bullets.push({
      text: ongoing
        ? `${LANE_LABEL[key]} ${ws} 起已入窗（窗止 ${we}，进行中 · 当前 ${phaseText}）`
        : `${LANE_LABEL[key]} ${ws} ~ ${we} 转折窗（当前 ${phaseText}）`,
      tone: 'win',
    });
    if (layer.meanCycleYears && layer.meanCycleYears > 0) {
      const cycles = Math.round(((horizon / 12) / layer.meanCycleYears) * 10) / 10;
      bullets.push({
        text: `${LANE_LABEL[key]} 窗口内约 ${cycles} 个完整段（按均长 ${layer.meanCycleYears.toFixed(2)}y 推算）`,
        tone: 'phase',
      });
    }
  }

  // 康波：只报契约分期转段点（不推断方向）
  const nowYear = monthToYear(nowMonth);
  if (nowYear !== null && kdPhases.length > 0) {
    const idx = kdPhases.findIndex((p) => {
      const from = monthToYear(`${p.from}-01`);
      const to = monthToYear(`${p.to}-01`);
      return from !== null && to !== null && nowYear >= from && nowYear < to;
    });
    const next = idx >= 0 ? kdPhases[idx + 1] : undefined;
    const current = idx >= 0 ? kdPhases[idx] : undefined;
    if (next && current) {
      const gap = monthDiff(`${next.from}-01`, nowMonth);
      if (gap >= 0 && gap <= horizon) {
        bullets.push({
          text: `康波 ${next.from} 转段（契约分期：${PHASE_LABEL[current.phase] ?? current.phase} → ${PHASE_LABEL[next.phase] ?? next.phase}）`,
          tone: 'kd',
        });
      }
    }
  }

  return bullets;
}

export interface PhaseEntry {
  cycle: string;
  phase: string;
  lambda: number | null;
  counts_weight: boolean;
  row_index: number | null;
}

export interface MatrixRow {
  key: string;
  group: string;
  phase: string;
  name: string;
  counts_weight: boolean;
  delta: Record<string, number>;
}

export interface Tendency {
  /** 「加 COMM +6 · 减 US_SEC −3」 */
  action: string;
  /** 「表 A · 康波·萧条 · λ=0.00（不计权）」 */
  meta: string;
  /** 主导层在表 A 无对应行，改用背景层（如康波）档位 */
  background: boolean;
}

/**
 * 倾向句：按主导层当期相位查表 A 对应行，取最大正/负偏离两类。
 * 纯查表（数值与表 A 完全一致），不新造方向、不插值。
 * 主导层无表 A 行（如库兹涅茨）时，若给了 fallbackCycle（nesting 约束来源层）则用其行并标 background。
 */
export function buildTendency(
  dominance: string | null,
  phases: PhaseEntry[],
  rows: MatrixRow[],
  classLabels: Record<string, string>,
  fallbackCycle?: string | null,
): Tendency | null {
  const resolve = (cycle: string | null): { row: MatrixRow; entry: PhaseEntry | null } | null => {
    if (!cycle) return null;
    const entry = phases.find((p) => p.cycle === cycle) ?? null;
    const byIndex =
      entry && typeof entry.row_index === 'number' ? rows[entry.row_index] : undefined;
    const row =
      byIndex ??
      (entry ? rows.find((r) => r.group === entry.cycle && r.phase === entry.phase) : undefined) ??
      rows.find((r) => r.group === cycle && r.phase === phases.find((p) => p.cycle === cycle)?.phase);
    return row ? { row, entry } : null;
  };

  const direct = resolve(dominance);
  const picked = direct ?? resolve(fallbackCycle ?? null);
  if (!picked) return null;
  const background = direct === null;

  const entries = Object.entries(picked.row.delta).filter(
    (pair): pair is [string, number] => typeof pair[1] === 'number' && Number.isFinite(pair[1]) && pair[1] !== 0,
  );
  if (entries.length === 0) return null;
  const sorted = [...entries].sort((a, b) => b[1] - a[1]);
  const top = sorted[0];
  const bottom = sorted[sorted.length - 1];

  const parts: string[] = [];
  if (top[1] > 0) parts.push(`加 ${classLabels[top[0]] ?? top[0]} +${top[1]}`);
  if (bottom[1] < 0) parts.push(`减 ${classLabels[bottom[0]] ?? bottom[0]} ${bottom[1]}`);
  if (parts.length === 0) return null;

  const lambda = picked.entry && typeof picked.entry.lambda === 'number' ? picked.entry.lambda.toFixed(2) : '—';
  const countsWeight = picked.entry ? picked.entry.counts_weight : picked.row.counts_weight;
  return {
    action: parts.join(' · '),
    meta: `${background ? '背景档位 · ' : ''}表 A · ${picked.row.name} · λ=${lambda}${countsWeight ? '' : '（不计权）'}${
      background ? '；主导层无表 A 行，不补造' : ''
    }`,
    background,
  };
}
