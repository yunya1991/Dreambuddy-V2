/**
 * @jest-environment node
 */
import { parseTechnicalIndicators, runCapability } from "./capability-registry";

describe("parseTechnicalIndicators 文本兜底", () => {
  it("解析 L1 实时行情话术（含千分位与 USDT 单位）", () => {
    const answer =
      "BTC 实时价格（OKX BTC-USDT）：48649.2 USDT，24h涨跌 +3.81%，24h最高 48764，最低 46124.2";
    expect(parseTechnicalIndicators(answer).price).toBe(48649.2);

    const withComma =
      "BTC 最新价（OKX BTC-USDT）：48,649.2 USDT，24h最高 48,764，最低 46,124.2";
    expect(parseTechnicalIndicators(withComma).price).toBe(48649.2);
  });

  it("仍兼容旧话术「现价 48649.2」", () => {
    expect(parseTechnicalIndicators("现价 48649.2，RSI14 55.1").price).toBe(48649.2);
  });

  it("取不到价格时返回空对象，不猜数", () => {
    expect(parseTechnicalIndicators("未取到行情数据").price).toBeUndefined();
  });

  it("结构化 capabilities 优先于文本兜底", () => {
    const answer = "BTC 实时价格（OKX BTC-USDT）：1.0 USDT";
    const indicators = parseTechnicalIndicators(answer, {
      capabilities: { "D-B01": { gate: "ok", price: 48649.2 } },
    });
    expect(indicators.price).toBe(48649.2);
  });
});

describe("runCapability http POST 能力（研究底座）", () => {
  const originalFetch = (globalThis as { fetch?: unknown }).fetch;

  afterEach(() => {
    (globalThis as { fetch?: unknown }).fetch = originalFetch;
  });

  const stubFetch = (payload: Record<string, unknown>) => {
    const mock = jest.fn().mockResolvedValue(Response.json(payload));
    (globalThis as { fetch?: unknown }).fetch = mock;
    return mock;
  };

  it("按 POST 发送 body，且只透传能力声明的参数", async () => {
    const fetchMock = stubFetch({ ok: true, data: { text: "【数据底座", blocks: [] } });

    const result = await runCapability("research.base_snapshot", {
      message: "分析比特币价格趋势",
      blocks: ["trend_structure"],
      symbol: "BTC", // 未在 params 声明 → 不应进 body
    });

    expect(result.ok).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [URL, RequestInit];
    expect(String(url)).toContain("/api/research/base-snapshot");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({
      message: "分析比特币价格趋势",
      blocks: ["trend_structure"],
    });
  });

  it("能力返回 ok:false 时标记降级，不当作可用证据", async () => {
    stubFetch({ ok: false, degraded: true, error: "L1 未命中" });

    const result = await runCapability("research.base_snapshot", { message: "分析比特币价格趋势" });

    expect(result.ok).toBe(false);
    expect(result.degraded).toBe(true);
  });
});
