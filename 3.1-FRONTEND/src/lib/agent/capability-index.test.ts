/**
 * @jest-environment node
 */
import { CORE_CAPABILITY_IDS, selectCapabilities, tokenize } from "./capability-index";
import { buildCapabilityPrompt } from "./capability-registry";

/** 12 题标注集：只标「必须命中」的能力，用于算 Recall@8（千问建议的指标体系） */
const LABELED: Array<{ q: string; expect: string[] }> = [
  { q: "分析比特币价格趋势", expect: ["market.price", "market.technical_indicator"] },
  { q: "BTC 现在贵不贵，估值分位多少", expect: ["dsh.valuation"] },
  { q: "各维度结论打架，帮我裁决主要矛盾", expect: ["dsh.c_drive"] },
  { q: "有没有数据缺口，底座能取到吗", expect: ["research.base_snapshot"] },
  { q: "完整研判一下 SOL 值不值得做", expect: ["trading.analysis_pipeline"] },
  { q: "回测一下这个策略的历史胜率", expect: ["trading.backtest"] },
  { q: "美联储加息对流动性有什么影响", expect: ["data.macro_snapshot"] },
  { q: "我的组合和持仓该怎么配", expect: ["dsh.portfolio"] },
  { q: "多空分歧很大，来一场正反方辩论", expect: ["dsh.debate"] },
  { q: "链上巨鲸最近在干什么", expect: ["data.onchain_cycle"] },
  { q: "最近有什么新闻和快讯", expect: ["news.listing"] },
  { q: "持仓回撤了，仓位该怎么控", expect: ["dsh.risk"] },
];

describe("selectCapabilities（G1 能力检索）", () => {
  const original = process.env.AGENT_CAPABILITY_RETRIEVAL;

  afterEach(() => {
    process.env.AGENT_CAPABILITY_RETRIEVAL = original;
    if (original === undefined) delete process.env.AGENT_CAPABILITY_RETRIEVAL;
  });

  it("标注集 Recall@8 ≥ 0.75，且每题至少命中一项", () => {
    let covered = 0;
    let total = 0;
    for (const item of LABELED) {
      const pick = selectCapabilities(item.q);
      expect(pick.mode).toBe("retrieval");
      expect(pick.ids.length).toBeLessThanOrEqual(8);
      const hits = item.expect.filter((id) => pick.ids.includes(id));
      expect(hits.length).toBeGreaterThan(0);
      covered += hits.length;
      total += item.expect.length;
    }
    expect(covered / total).toBeGreaterThanOrEqual(0.75);
  });

  it("口语改写靠别名召回（不依赖注册表 when 的原词）", () => {
    const pick = selectCapabilities("这币现在多少钱");
    expect(pick.ids).toContain("market.price");
  });

  it("多轮指代：把上一轮问题一起传入可命中", () => {
    const pick = selectCapabilities(["分析比特币价格趋势", "那它的估值分位呢"]);
    expect(pick.ids).toContain("dsh.valuation");
  });

  it("无命中回退核心集，而不是回退全量 32 条", () => {
    const pick = selectCapabilities("嗯嗯好的");
    expect(pick.mode).toBe("fallback_core");
    expect(pick.ids).toEqual(CORE_CAPABILITY_IDS);
    expect(pick.ids.length).toBeLessThan(10);
  });

  it("limit 生效，且不设下限（单命中只装 1 条）", () => {
    const many = selectCapabilities("比特币价格趋势估值风险回测新闻宏观链上", { limit: 3 });
    expect(many.ids).toHaveLength(3);
  });

  it("AGENT_CAPABILITY_RETRIEVAL=off 时回退全量（A/B 对照用）", () => {
    process.env.AGENT_CAPABILITY_RETRIEVAL = "off";
    const pick = selectCapabilities("分析比特币价格趋势");
    expect(pick.mode).toBe("all");
    expect(pick.ids.length).toBeGreaterThan(20);
  });

  it("分词：中文 bigram 与拉丁词都能切出", () => {
    const tokens = tokenize("BTC 的 MA20 与布林带");
    expect(tokens).toContain("btc");
    expect(tokens).toContain("ma20");
    expect(tokens).toContain("布林");
  });
});

describe("检索式装载的 prompt 体积收益", () => {
  it("典型问题下能力目录字符数至少降 50%", () => {
    const full = buildCapabilityPrompt();
    const pick = selectCapabilities("分析比特币价格趋势");
    const scoped = buildCapabilityPrompt(pick.ids);
    expect(scoped.length).toBeLessThan(full.length * 0.5);
    // 调度规则（硬约束）必须保留
    expect(scoped).toContain("【调度规则】");
    expect(scoped).toContain("system_capabilities");
  });
});
