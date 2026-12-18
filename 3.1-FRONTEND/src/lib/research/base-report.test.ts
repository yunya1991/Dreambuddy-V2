/**
 * D 轨底座报告单测：以白银 2027 为样板，验证派生数字与文章口径逐项一致。
 * 数据取自 2026-12-17 行情与 Silver Institute 2026-11 供需预测。
 */

import { buildResearchSpec } from "./spec-builder";
import {
  allocationSplit,
  buildBaseReport,
  formatBaseReport,
  goldSilverRatio,
  gsrSensitivity,
  scenarioTable,
  trancheSplit,
  type ResearchDataset,
} from "./base-report";

const SILVER_QUESTION = "白银价格潜力分析：2027年还有多大上涨空间？";
const ALLOCATION_QUESTION = "白银 vs 英伟达：2027年资金应该配置在哪一个？";

const SILVER_DATASET: ResearchDataset = {
  price: {
    symbol: "XAG",
    value: 43.27,
    unit: "USD/oz",
    as_of: "2026-12-17",
    source: "FXStreet",
    supports: [41.37, 40.9],
    resistances: [44.59, 46.24],
  },
  gold: { value: 3709.1, as_of: "2026-12-17", source: "Reuters" },
  supply_demand: {
    year: "2026",
    unit: "Moz",
    source: "Silver Institute 2026-11",
    demand: 1080,
    mine: 834,
    recycle: 210,
    gap: 35,
  },
  industrial: {
    year: "2026",
    unit: "Moz",
    source: "Silver Institute 2026-11",
    rows: [{ label: "光伏以外工业需求", value: "492 Moz（同比 +4.5%）" }],
  },
  gsr_assumption: {
    gold: 4000,
    ratios: [85, 80, 75, 70, 65, 60, 55, 50],
    source: "假设黄金维持 4000 USD/oz",
  },
  scenarios: {
    current: 43,
    unit: "USD/oz",
    items: [
      { name: "悲观", low: 32, high: 40 },
      { name: "中性", low: 48, high: 58 },
      { name: "乐观", low: 65, high: 80 },
    ],
  },
};

function rowValue(
  report: ReturnType<typeof buildBaseReport>,
  slotId: string,
  label: string,
): string | undefined {
  const block = report.blocks.find((item) => item.slot_id === slotId);
  return block?.rows.find((row) => row.label === label)?.value;
}

describe("派生计算", () => {
  it("金银比 = 黄金 / 白银", () => {
    expect(goldSilverRatio(3709.1, 43.27)).toBe(85.72);
    expect(goldSilverRatio(4000, 0)).toBeNull();
  });

  it("金银比敏感性：黄金 4000 时各比值对应的白银价格", () => {
    const table = gsrSensitivity(4000, [85, 80, 75, 70, 65, 60, 55, 50]);
    expect(table.map((item) => item.silver)).toEqual([
      47.06, 50, 53.33, 57.14, 61.54, 66.67, 72.73, 80,
    ]);
  });

  it("情景涨跌幅以参考价为基准", () => {
    const table = scenarioTable(43, SILVER_DATASET.scenarios!.items);
    expect(table.map((item) => [item.pct_low, item.pct_high])).toEqual([
      [-25.6, -7],
      [11.6, 34.9],
      [51.2, 86],
    ]);
  });

  it("配置金额与分批金额", () => {
    const split = allocationSplit({
      total: 100000,
      weights: [
        { name: "英伟达", weight: 0.6 },
        { name: "白银", weight: 0.4 },
      ],
      tranches: [0.3, 0.3, 0.4],
    });
    expect(split.map((item) => item.amount)).toEqual([60000, 40000]);
    expect(trancheSplit(100000, [0.3, 0.3, 0.4])).toEqual([
      30000, 30000, 40000,
    ]);
  });
});

describe("白银底座报告", () => {
  const spec = buildResearchSpec({ taskId: "silver-2027", text: SILVER_QUESTION });
  const report = buildBaseReport({ spec, dataset: SILVER_DATASET });

  it("所有 D 槽都被数据覆盖，无缺失", () => {
    expect(report.missing).toEqual([]);
    expect(report.blocks.map((block) => block.slot_id)).toEqual([
      "price_snapshot",
      "supply_demand",
      "industrial_structure",
      "gsr_sensitivity",
      "scenario_table",
    ]);
  });

  it("只产出 D 轨块，A 轨留给大模型", () => {
    expect(report.blocks.every((block) => block.track === "D")).toBe(true);
    expect(report.reproducible).toBe(true);
  });

  it("价格块保留关键位", () => {
    expect(rowValue(report, "price_snapshot", "现价")).toBe("43.27 USD/oz");
    expect(rowValue(report, "price_snapshot", "支撑 2")).toBe("40.9 USD/oz");
    expect(rowValue(report, "price_snapshot", "阻力 1")).toBe("44.59 USD/oz");
  });

  it("供需块自动暴露口径差：需求减供应 36 Moz vs 报告缺口 35 Moz", () => {
    expect(rowValue(report, "supply_demand", "隐含缺口（计算）")).toBe(
      "36 Moz",
    );
    const block = report.blocks.find(
      (item) => item.slot_id === "supply_demand",
    );
    expect(block?.notes.join("")).toContain("口径不一致");
  });

  it("金银比块同时给出当前比值与敏感性表", () => {
    expect(rowValue(report, "gsr_sensitivity", "当前金银比")).toBe("85.72");
    expect(rowValue(report, "gsr_sensitivity", "金银比 85")).toBe(
      "47.06 USD/oz",
    );
    expect(rowValue(report, "gsr_sensitivity", "金银比 50")).toBe("80 USD/oz");
  });

  it("情景块涨跌幅与文章表一致", () => {
    expect(rowValue(report, "scenario_table", "悲观")).toBe(
      "32–40 USD/oz（-25.6% ~ -7.0%）",
    );
    expect(rowValue(report, "scenario_table", "中性")).toBe(
      "48–58 USD/oz（+11.6% ~ +34.9%）",
    );
    expect(rowValue(report, "scenario_table", "乐观")).toBe(
      "65–80 USD/oz（+51.2% ~ +86.0%）",
    );
  });

  it("底座版可独立交付：文本含标题且不提示缺数", () => {
    const text = formatBaseReport(report);
    expect(text).toContain("【数据底座 · 确定性轨道】");
    expect(text).toContain("## 情景价格与涨跌幅");
    expect(text).not.toContain("未覆盖槽位");
  });
});

describe("配置底座报告", () => {
  const spec = buildResearchSpec({
    taskId: "silver-nvda",
    text: ALLOCATION_QUESTION,
  });
  const report = buildBaseReport({
    spec,
    dataset: {
      price: SILVER_DATASET.price,
      allocation: {
        total: 100000,
        weights: [
          { name: "英伟达", weight: 0.6 },
          { name: "白银", weight: 0.4 },
        ],
        tranches: [0.3, 0.3, 0.4],
      },
    },
  });

  it("配置比例与分批金额全部由规则算出", () => {
    expect(spec.type).toBe("allocation");
    expect(rowValue(report, "allocation_split", "英伟达")).toBe(
      "60000（占比 60%）",
    );
    expect(rowValue(report, "allocation_split", "白银")).toBe(
      "40000（占比 40%）",
    );
    expect(rowValue(report, "allocation_split", "分批金额")).toBe(
      "30000 / 30000 / 40000",
    );
  });

  it("缺数槽位显式标注，不静默补零", () => {
    expect(report.missing).toEqual(["gsr_sensitivity", "scenario_table"]);
    expect(formatBaseReport(report)).toContain("未覆盖槽位");
  });
});
