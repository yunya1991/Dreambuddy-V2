/**
 * 数字一致性门单测：底座内数字放行，编造数字拦截，序数/年份不误伤。
 */

import { buildBaseReport, type ResearchDataset } from "./base-report";
import { buildAllowedFromTexts, buildAllowedNumbers, checkNumberConsistency } from "./numeric-gate";
import { buildResearchSpec } from "./spec-builder";

const DATASET: ResearchDataset = {
  price: {
    symbol: "XAG",
    value: 43.27,
    unit: "USD/oz",
    as_of: "2026-12-17",
    source: "FXStreet",
    supports: [41.37],
  },
  gold: { value: 3709.1, as_of: "2026-12-17", source: "Reuters" },
  gsr_assumption: { gold: 3709.1, ratios: [85, 80], source: "等距情景" },
  scenarios: {
    current: 43,
    unit: "USD/oz",
    items: [{ name: "中性", low: 48, high: 58 }],
  },
};

const spec = buildResearchSpec({
  taskId: "silver-gate",
  text: "白银价格潜力分析：2027年还有多大上涨空间？",
});
const report = buildBaseReport({ spec, dataset: DATASET });
const allowed = buildAllowedNumbers({ report, spec });

describe("数字一致性门", () => {
  it("引用底座数字直接通过", () => {
    const gate = checkNumberConsistency(
      "现价 43.27，中性情景 48–58，相对 43 有 +11.6% ~ +34.9% 空间；金银比 85.72。",
      allowed,
    );
    expect(gate.ok).toBe(true);
    expect(gate.unverified).toEqual([]);
  });

  it("允许四舍五入引用（47.06 → 47.1）", () => {
    const gate = checkNumberConsistency("金银比 80 对应 46.4 附近", allowed);
    expect(gate.unverified).toEqual([]);
  });

  it("底座外的数字被拦截", () => {
    const gate = checkNumberConsistency("目标价 52.3，另有 999 的极端情形", allowed);
    expect(gate.ok).toBe(false);
    expect(gate.unverified).toEqual([52.3, 999]);
  });

  it("序数、年份、小整数不误伤", () => {
    const gate = checkNumberConsistency(
      "三个角度看 2027 年：第 2 点是 5 年周期，共 4 类风险。",
      allowed,
    );
    expect(gate.ok).toBe(true);
  });

  it("小数不做小值放行", () => {
    const gate = checkNumberConsistency("工业需求增长 4.7%", allowed);
    expect(gate.ok).toBe(false);
    expect(gate.unverified).toEqual([4.7]);
  });
});

describe("buildAllowedFromTexts（L2 出口 shadow 用）", () => {
  it("把多来源文本里的数值都列入允许集合，空值不报错", () => {
    const allowed = buildAllowedFromTexts(["现价 48335.8", "MA20：47055.15", null, undefined]);
    expect(allowed.has("48335.8")).toBe(true);
    expect(allowed.has("47055.15")).toBe(true);
  });

  it("模型自造数字会被判为未回溯（shadow 只记录）", () => {
    const allowed = buildAllowedFromTexts(["现价 48335.8"]);
    const verdict = checkNumberConsistency("目标价 52000 美元", allowed);
    expect(verdict.ok).toBe(false);
    expect(verdict.unverified.join(",")).toContain("52000");
  });
});
