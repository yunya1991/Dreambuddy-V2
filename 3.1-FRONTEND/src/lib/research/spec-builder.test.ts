/**
 * 研究规格契约单测：类型识别、槽位双轨标注、A 槽只引用 D 槽。
 */

import {
  buildResearchSpec,
  extractHorizon,
  extractSubjects,
  inferResearchType,
  isResearchQuestion,
} from "./spec-builder";
import type { ResearchSpec } from "@/types/research-spec";

const SILVER_QUESTION =
  "白银价格潜力分析：2027年还有多大上涨空间？";
const ALLOCATION_QUESTION =
  "白银 vs 英伟达：2027年资金应该配置在哪一个？";
const COMPARE_QUESTION =
  "黄金、白银、铜、铂金 2027 年哪个最有可能涨 30%？";

function spec(text: string): ResearchSpec {
  return buildResearchSpec({ taskId: "t1", text });
}

describe("研究标的与周期识别", () => {
  it("识别白银与 2027 年", () => {
    expect(extractSubjects(SILVER_QUESTION)).toEqual(["silver"]);
    expect(extractHorizon(SILVER_QUESTION)).toBe("2027");
  });

  it("同时识别白银与英伟达", () => {
    expect(extractSubjects(ALLOCATION_QUESTION)).toEqual(["silver", "nvidia"]);
  });

  it("无周期时返回 null", () => {
    expect(extractHorizon("白银现在贵吗")).toBeNull();
  });
});

describe("研究类型判定", () => {
  it("单标的贵金属 → precious_metal", () => {
    expect(inferResearchType(SILVER_QUESTION)).toBe("precious_metal");
  });

  it("配置类提问 → allocation", () => {
    expect(inferResearchType(ALLOCATION_QUESTION)).toBe("allocation");
  });

  it("多标的横向比较 → asset_compare", () => {
    expect(inferResearchType(COMPARE_QUESTION)).toBe("asset_compare");
  });

  it("无研究标的 → generic", () => {
    expect(inferResearchType("分析一下这个行业的潜在机会")).toBe("generic");
  });
});

describe("研究类提问识别", () => {
  it("白银潜力分析属于研究类", () => {
    expect(isResearchQuestion(SILVER_QUESTION)).toBe(true);
  });

  it("纯行情询价不属于研究类", () => {
    expect(isResearchQuestion("白银现在多少钱")).toBe(false);
  });
});

describe("槽位双轨标注", () => {
  it("白银规格 5 个 D 槽 + 5 个 A 槽", () => {
    const built = spec(SILVER_QUESTION);
    expect(built.slots.filter((slot) => slot.track === "D")).toHaveLength(5);
    expect(built.slots.filter((slot) => slot.track === "A")).toHaveLength(5);
    expect(built.spec_id).toBe("t1:research:v1");
    expect(built.status).toBe("draft");
  });

  it("每种研究类型的 A 槽都必须引用本模板的 D 槽", () => {
    for (const question of [
      SILVER_QUESTION,
      ALLOCATION_QUESTION,
      COMPARE_QUESTION,
      "分析一下这个行业的潜在机会",
    ]) {
      const built = spec(question);
      const dIds = new Set(
        built.slots
          .filter((slot) => slot.track === "D")
          .map((slot) => slot.id),
      );
      for (const slot of built.slots.filter((item) => item.track === "A")) {
        expect(slot.inputs.length).toBeGreaterThan(0);
        for (const input of slot.inputs) {
          expect(dIds.has(input)).toBe(true);
        }
      }
    }
  });

  it("配置类规格包含分批金额槽位", () => {
    const built = spec(ALLOCATION_QUESTION);
    expect(built.slots.map((slot) => slot.id)).toContain("allocation_split");
  });
});
