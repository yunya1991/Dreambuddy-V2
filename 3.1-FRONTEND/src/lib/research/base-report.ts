/**
 * D 轨底座报告：只用确定性计算填充研究规格里的 D 槽。
 *
 * 硬口径：
 *   - 不调用大模型、不猜数，缺数走 missing 显式标注（不静默补零）；
 *   - 所有派生值（金银比、情景涨跌幅、配置金额）都在这里算完，
 *     A 轨只能引用本报告的数值，不得自行重算。
 */

import type { ResearchSpec } from "@/types/research-spec";

export interface PriceSnapshot {
  symbol: string;
  value: number;
  unit: string;
  as_of: string;
  source: string;
  supports?: number[];
  resistances?: number[];
}

export interface SupplyDemand {
  year: string;
  unit: string;
  source: string;
  demand: number;
  mine: number;
  recycle: number;
  /** 报告口径的年度缺口 */
  gap: number;
}

export interface IndustrialDemand {
  year: string;
  unit: string;
  source: string;
  rows: Array<{ label: string; value: string }>;
}

export interface ScenarioRange {
  name: string;
  low: number;
  high: number;
  driver?: string;
}

export interface AllocationPlan {
  total: number;
  weights: Array<{ name: string; weight: number }>;
  /** 分批建仓比例，如 [0.3, 0.3, 0.4] */
  tranches: number[];
}

export interface ResearchDataset {
  price?: PriceSnapshot;
  gold?: { value: number; as_of: string; source: string };
  supply_demand?: SupplyDemand;
  industrial?: IndustrialDemand;
  gsr_assumption?: { gold: number; ratios: number[]; source: string };
  scenarios?: { current: number; unit: string; items: ScenarioRange[] };
  allocation?: AllocationPlan;
}

export interface ReportRow {
  label: string;
  value: string;
}

export interface ReportBlock {
  slot_id: string;
  title: string;
  track: "D";
  rows: ReportRow[];
  source: string;
  notes: string[];
}

export interface BaseReport {
  spec_id: string;
  track: "D";
  reproducible: true;
  blocks: ReportBlock[];
  /** 规格要求但数据集未覆盖的槽位 */
  missing: string[];
}

function round(value: number, digits = 2): number {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
}

/** 去掉多余的尾零，保证输出稳定（47.06 / 40.9 / 80）；整数不受影响（30000 不变成 3） */
function fmt(value: number, digits = 2): string {
  const text = round(value, digits).toFixed(digits);
  return text.includes(".") ? text.replace(/\.?0+$/, "") : text;
}

export function goldSilverRatio(
  gold: number,
  silver: number,
): number | null {
  if (!(gold > 0) || !(silver > 0)) return null;
  return round(gold / silver, 2);
}

export function gsrSensitivity(
  goldPrice: number,
  ratios: number[],
): Array<{ ratio: number; silver: number | null }> {
  return ratios.map((ratio) => ({
    ratio,
    silver: goldPrice > 0 && ratio > 0 ? round(goldPrice / ratio, 2) : null,
  }));
}

export function scenarioTable(
  current: number,
  items: ScenarioRange[],
): Array<{
  name: string;
  low: number;
  high: number;
  pct_low: number | null;
  pct_high: number | null;
}> {
  return items.map((item) => ({
    name: item.name,
    low: item.low,
    high: item.high,
    pct_low: current > 0 ? round(((item.low - current) / current) * 100, 1) : null,
    pct_high:
      current > 0 ? round(((item.high - current) / current) * 100, 1) : null,
  }));
}

export function allocationSplit(
  plan: AllocationPlan,
): Array<{ name: string; weight: number; amount: number }> {
  return plan.weights.map((item) => ({
    name: item.name,
    weight: item.weight,
    amount: round(plan.total * item.weight, 2),
  }));
}

export function trancheSplit(total: number, tranches: number[]): number[] {
  return tranches.map((ratio) => round(total * ratio, 2));
}

/** 涨跌幅固定保留一位小数并带符号（+11.6% / -7.0%） */
function pctLabel(value: number | null): string {
  if (value === null) return "—";
  const text = round(value, 1).toFixed(1);
  return value >= 0 ? `+${text}%` : `${text}%`;
}

function buildPriceBlock(price: PriceSnapshot): ReportBlock {
  const rows: ReportRow[] = [
    { label: "现价", value: `${fmt(price.value)} ${price.unit}` },
    { label: "报价时间", value: price.as_of },
  ];
  (price.supports ?? []).forEach((value, index) => {
    rows.push({ label: `支撑 ${index + 1}`, value: `${fmt(value)} ${price.unit}` });
  });
  (price.resistances ?? []).forEach((value, index) => {
    rows.push({
      label: `阻力 ${index + 1}`,
      value: `${fmt(value)} ${price.unit}`,
    });
  });
  return {
    slot_id: "price_snapshot",
    title: "当前价格与关键位",
    track: "D",
    rows,
    source: price.source,
    notes: [],
  };
}

function buildSupplyDemandBlock(data: SupplyDemand): ReportBlock {
  const implied = round(data.demand - data.mine - data.recycle, 2);
  const consistent = Math.abs(implied - data.gap) < 0.5;
  const rows: ReportRow[] = [
    { label: "全球需求", value: `${fmt(data.demand)} ${data.unit}` },
    { label: "矿山供应", value: `${fmt(data.mine)} ${data.unit}` },
    { label: "回收供应", value: `${fmt(data.recycle)} ${data.unit}` },
    { label: "报告年度缺口", value: `${fmt(data.gap)} ${data.unit}` },
    { label: "隐含缺口（计算）", value: `${fmt(implied)} ${data.unit}` },
  ];
  return {
    slot_id: "supply_demand",
    title: `${data.year} 供需缺口`,
    track: "D",
    rows,
    source: data.source,
    notes: consistent
      ? ["需求 − 矿山 − 回收 与报告缺口一致"]
      : [
          `口径不一致：需求减供应为 ${fmt(implied)} ${data.unit}，报告缺口 ${fmt(
            data.gap,
          )} ${data.unit}，差 ${fmt(Math.abs(implied - data.gap))} ${data.unit}，需核对来源`,
        ],
  };
}

function buildIndustrialBlock(data: IndustrialDemand): ReportBlock {
  return {
    slot_id: "industrial_structure",
    title: `${data.year} 工业需求结构`,
    track: "D",
    rows: data.rows.map((row) => ({ label: row.label, value: row.value })),
    source: data.source,
    notes: [],
  };
}

function buildGsrBlock(
  dataset: ResearchDataset,
  source: string,
): ReportBlock | null {
  const assumption = dataset.gsr_assumption;
  if (!assumption) return null;
  const rows: ReportRow[] = [];
  const notes: string[] = [];
  if (dataset.price && dataset.gold) {
    const current = goldSilverRatio(dataset.gold.value, dataset.price.value);
    if (current !== null) {
      rows.push({ label: "当前金银比", value: fmt(current) });
      notes.push(
        `当前比值由黄金 ${fmt(dataset.gold.value)} / 白银 ${fmt(
          dataset.price.value,
        )} 计算`,
      );
    }
  }
  for (const item of gsrSensitivity(assumption.gold, assumption.ratios)) {
    rows.push({
      label: `金银比 ${item.ratio}`,
      value: item.silver === null ? "—" : `${fmt(item.silver)} USD/oz`,
    });
  }
  notes.push(`假设黄金维持 ${fmt(assumption.gold)} USD/oz，仅改变金银比`);
  return {
    slot_id: "gsr_sensitivity",
    title: "金银比敏感性",
    track: "D",
    rows,
    source: assumption.source || source,
    notes,
  };
}

function buildScenarioBlock(
  data: NonNullable<ResearchDataset["scenarios"]>,
): ReportBlock {
  const table = scenarioTable(data.current, data.items);
  const rows: ReportRow[] = [
    { label: "参考价", value: `${fmt(data.current)} ${data.unit}` },
  ];
  for (const item of table) {
    rows.push({
      label: item.name,
      value: `${fmt(item.low)}–${fmt(item.high)} ${data.unit}（${pctLabel(
        item.pct_low,
      )} ~ ${pctLabel(item.pct_high)}）`,
    });
  }
  return {
    slot_id: "scenario_table",
    title: "情景价格与涨跌幅",
    track: "D",
    rows,
    source: "情景区间为输入假设，涨跌幅由参考价计算",
    notes: ["涨跌幅 = （区间端点 − 参考价）/ 参考价"],
  };
}

function buildAllocationBlock(plan: AllocationPlan): ReportBlock {
  const split = allocationSplit(plan);
  const rows: ReportRow[] = [
    { label: "计划资金", value: fmt(plan.total) },
    ...split.map((item) => ({
      label: item.name,
      value: `${fmt(item.amount)}（占比 ${fmt(item.weight * 100, 0)}%）`,
    })),
  ];
  const tranches = trancheSplit(plan.total, plan.tranches);
  rows.push({
    label: "分批比例",
    value: plan.tranches.map((ratio) => `${fmt(ratio * 100, 0)}%`).join(" / "),
  });
  rows.push({
    label: "分批金额",
    value: tranches.map((amount) => fmt(amount)).join(" / "),
  });
  return {
    slot_id: "allocation_split",
    title: "配置比例与分批金额",
    track: "D",
    rows,
    source: "按输入权重与分批比例计算",
    notes: ["分批比例之和需为 100%，否则金额合计不等于计划资金"],
  };
}

function buildDBlock(
  slotId: string,
  dataset: ResearchDataset,
): ReportBlock | null {
  switch (slotId) {
    case "price_snapshot":
    case "data_snapshot":
      return dataset.price ? buildPriceBlock(dataset.price) : null;
    case "supply_demand":
      return dataset.supply_demand
        ? buildSupplyDemandBlock(dataset.supply_demand)
        : null;
    case "industrial_structure":
      return dataset.industrial ? buildIndustrialBlock(dataset.industrial) : null;
    case "gsr_sensitivity":
      return buildGsrBlock(dataset, dataset.price?.source ?? "assumption");
    case "scenario_table":
    case "derived_metrics":
      return dataset.scenarios ? buildScenarioBlock(dataset.scenarios) : null;
    case "allocation_split":
      return dataset.allocation ? buildAllocationBlock(dataset.allocation) : null;
    default:
      return null;
  }
}

export function buildBaseReport({
  spec,
  dataset,
}: {
  spec: ResearchSpec;
  dataset: ResearchDataset;
}): BaseReport {
  const blocks: ReportBlock[] = [];
  const missing: string[] = [];
  for (const slot of spec.slots) {
    if (slot.track !== "D") continue;
    const block = buildDBlock(slot.id, dataset);
    if (block) blocks.push(block);
    else missing.push(slot.id);
  }
  return {
    spec_id: spec.spec_id,
    track: "D",
    reproducible: true,
    blocks,
    missing,
  };
}

/** 底座版交付文本：D 轨结论可独立阅读，A 轨只能在此基础上补充。 */
export function formatBaseReport(report: BaseReport): string {
  const lines: string[] = ["【数据底座 · 确定性轨道】"];
  for (const block of report.blocks) {
    lines.push("", `## ${block.title}`);
    for (const row of block.rows) {
      lines.push(`- ${row.label}：${row.value}`);
    }
    for (const note of block.notes) {
      lines.push(`> ${note}`);
    }
    lines.push(`来源：${block.source}`);
  }
  if (report.missing.length > 0) {
    lines.push("", `未覆盖槽位：${report.missing.join("、")}（需补齐数据源，不猜数）`);
  }
  return lines.join("\n");
}
