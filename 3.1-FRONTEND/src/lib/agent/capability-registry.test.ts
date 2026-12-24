import { parseTechnicalIndicators } from "./capability-registry";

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
