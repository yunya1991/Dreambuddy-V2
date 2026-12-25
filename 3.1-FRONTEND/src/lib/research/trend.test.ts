import { fetchMacroSnapshot, runCapability } from "@/lib/agent/capability-registry";
import { runResearchDualTrack } from "./dual-track";

jest.mock("@/lib/agent/capability-registry", () => ({
  runCapability: jest.fn(),
  fetchMacroSnapshot: jest.fn(),
  parseTechnicalIndicators: () => ({ price: 50000 }),
}));

const run = jest.mocked(runCapability);
const text = "分析比特币价格趋势";

beforeEach(() => {
  jest.clearAllMocks();
  jest.mocked(fetchMacroSnapshot).mockResolvedValue({
    metrics: { gold: 3000 }, indicators: {}, missing: [],
  });
  run.mockImplementation(async (capability) => ({
    capability,
    ok: true,
    data: capability === "market.price"
      ? { last: "50000", ts: "1798156800000", instId: "BTC-USDT" }
      : {
        symbol: "BTC", bar: "1d", source: "dal_mm_metrics", sample_n: 90,
        span: "2026-09-25~2026-12-23", gate: "ok", is_stale: true, stale_days: 2,
        capabilities: {
          "D-B01": { gate: "ok", price: 47067.71, ma20: 46382.23, price_vs_ma20: 0.0148 },
          "D-B02": { gate: "ok", rsi14: 41.3 },
          "D-B04": { gate: "insufficient_history", atr14: 0 },
        },
      },
  }));
});

it("向底稿和模型交付同一份 BTC 技术证据，不串入黄金和可选情景", async () => {
  const base = await runResearchDualTrack({ text, taskId: "base" });
  const generate = jest.fn(async ({ system }: { system: string }) => {
    expect(system).not.toContain("50000");
    return "结论：日线仍需观察\n证据：RSI14 为 41.3\n缺口：无";
  });
  const enhanced = await runResearchDualTrack({ text, taskId: "enhanced", deps: { generate } });
  expect(base.coverage).toEqual({ filled: ["price", "technical"], missing: [] });
  expect(base.answer).toContain("趋势与技术面");
  expect(base.answer).toContain("2026-12-23");
  expect(base.answer).toContain("滞后");
  expect(base.answer).toContain("USDT");
  expect(base.answer).not.toMatch(/黄金报价|情景区间|ATR14：0/);
  expect(fetchMacroSnapshot).not.toHaveBeenCalled();
  expect(generate.mock.calls).toHaveLength(1);
  expect(enhanced.mode).toBe("enhanced");
  expect(enhanced.answer).toContain("41.3");
});

it("趋势数据不可用时只报告真实技术面缺项", async () => {
  run.mockImplementation(async (capability) => ({
    capability, ok: capability === "market.price",
  }));
  const result = await runResearchDualTrack({ text, taskId: "offline" });
  expect(result.coverage.missing).toEqual(["technical"]);
  expect(result.answer).toContain("历史行情与技术指标");
  expect(result.answer).not.toMatch(/情景区间|黄金报价/);
});

it("非加密研究不请求 BTC 技术面，也不报该项缺口", async () => {
  const result = await runResearchDualTrack({ text: "分析英伟达投资潜力", taskId: "equity" });
  expect(run).not.toHaveBeenCalled();
  expect(result.coverage.missing).toEqual(["price"]);
});

it.each(["empty", "timeout", "unsupported number"])("增强 %s 时保留技术面底稿", async (kind) => {
  const result = await runResearchDualTrack({
    text, taskId: "model-failure", deps: {
      generate: async () => {
        if (kind === "timeout") throw new Error("model timeout");
        return kind === "empty" ? " " : "目标价 99999.99";
      },
    },
  });
  expect(result.mode).not.toBe("enhanced");
  expect(result.answer).toContain("趋势与技术面");
  expect(result.answer).not.toContain("99999.99");
});
