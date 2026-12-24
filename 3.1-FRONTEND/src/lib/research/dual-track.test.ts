/**
 * 双轨编排单测：底座独立交付、增强通过数字门、连续编造数字被拦截。
 */

import { runResearchDualTrack } from "./dual-track";
import type { ResearchDataset } from "./base-report";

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

const fetchDataset = async () => ({
  dataset: DATASET,
  filled: ["price", "gold", "gsr_assumption", "scenarios"],
  missing: ["supply_demand"],
  notes: [],
});

const TEXT = "白银价格潜力分析：2027年还有多大上涨空间？";

describe("研究双轨编排", () => {
  it("不开 Agent 只交付确定性底座，零 token", async () => {
    const result = await runResearchDualTrack({
      text: TEXT,
      taskId: "t-base",
      deps: { fetchDataset },
    });
    expect(result.mode).toBe("base");
    expect(result.gate).toBeNull();
    expect(result.answer).toContain("【数据底座 · 确定性轨道】");
    expect(result.answer).toContain("未覆盖槽位");
    // 简洁模式：底座仍有数据摘要行，但不再追加「零 token」解释段落
    expect(result.answer).toContain("数据：已用");
    expect(result.answer).not.toContain("零 token");
    expect(result.baseDetail).toContain("未覆盖槽位");
    expect(result.coverage.missing).toEqual(["supply_demand"]);
  });

  it("A 轨数字可回溯时输出增强版", async () => {
    const result = await runResearchDualTrack({
      text: TEXT,
      taskId: "t-enhanced",
      deps: {
        fetchDataset,
        generate: async () =>
          "中性情景 48–58 USD/oz，相对 43 的参考价有 +11.6% ~ +34.9% 空间；金银比 85.72 仍偏高。",
      },
    });
    expect(result.mode).toBe("enhanced");
    expect(result.gate?.ok).toBe(true);
    // 简洁模式：不再铺【大模型增强 · A 轨】与门禁通过提示，只留正文 + 一行数据摘要
    expect(result.answer).toContain("中性情景");
    expect(result.answer).toContain("数据：已用");
    expect(result.answer).not.toContain("【大模型增强 · A 轨】");
    expect(result.answer).not.toContain("数字一致性门：通过");
    expect(result.baseDetail).toContain("【数据底座");
  });

  it("首次出现底座外数字时重写一次", async () => {
    const prompts: string[] = [];
    const result = await runResearchDualTrack({
      text: TEXT,
      taskId: "t-retry",
      deps: {
        fetchDataset,
        generate: async ({ prompt }) => {
          prompts.push(prompt);
          return prompts.length === 1
            ? "目标价 52.3 USD/oz"
            : "中性情景 48–58 USD/oz，参考价 43。";
        },
      },
    });
    expect(prompts).toHaveLength(2);
    expect(prompts[1]).toContain("未通过数字校验");
    expect(result.mode).toBe("enhanced");
  });

  it("连续两次编造数字则只交付底座", async () => {
    const result = await runResearchDualTrack({
      text: TEXT,
      taskId: "t-blocked",
      deps: {
        fetchDataset,
        generate: async () => "目标价 999 USD/oz，涨到 888。",
      },
    });
    expect(result.mode).toBe("blocked");
    expect(result.gate?.ok).toBe(false);
    expect(result.answer).toContain("无法回溯到底座");
    expect(result.answer).toContain("数据：");
    // 编造的数字不得出现在交付文本里
    expect(result.answer).not.toContain("999");
    expect(result.answer).not.toContain("【大模型增强 · A 轨】");
  });

  it("A 轨提示要求极简三行，不重写底座", async () => {
    let system = "";
    await runResearchDualTrack({
      text: TEXT,
      taskId: "t-prompt",
      deps: {
        fetchDataset,
        generate: async ({ system: value }) => {
          system = value;
          return "中性情景 48–58 USD/oz。";
        },
      },
    });
    expect(system).toContain("【数据底座】");
    expect(system).toContain("只写三行");
    expect(system).toContain("禁止重算");
    expect(system).not.toContain("只撰写这些增强槽位");
  });
});
