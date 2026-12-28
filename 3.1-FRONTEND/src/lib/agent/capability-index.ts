/**
 * 能力检索（G1 最小闭环）：按问题从 capability-registry 里挑 3–8 条装载，
 * 不再把全部能力目录塞进 system prompt。
 *
 * 设计依据（2026-12-28 千问评审）：
 *   - 纯关键词会漏召口语改写 → 每条能力配「别名/示例问法」，并对中文做 bigram；
 *   - 「无命中回退全量」等于把最难的长尾推回小模型 → 回退只给核心集；
 *   - 3–8 条硬下限会截断多工具协作 → 只设上限，不设下限。
 * 不引入 embedding / 新依赖：32 条规模下 BM25 足够，向量化留作 P1（接口已按 ids 收敛）。
 */
import { listCapabilities, type CapabilityEntry } from "./capability-registry";

/** 无命中时的核心集：取数 + 底座 + 技术面 + 冲突裁决，覆盖多数兜底场景 */
export const CORE_CAPABILITY_IDS = [
  "market.price",
  "market.technical_indicator",
  "research.base_snapshot",
  "dsh.technical",
  "dsh.c_drive",
];

/**
 * 别名/示例问法：补词面匹配的漏召（用户口语与注册表 when 措辞往往不一致）。
 * 只写最容易错过的说法，不做同义词穷举。
 */
const ALIASES: Record<string, string[]> = {
  "market.price": ["现价", "多少钱", "报价", "币价", "股价", "现在什么价"],
  "market.series": ["历史行情", "走势", "日线", "周线", "k线", "kline", "序列"],
  "market.technical_indicator": ["均线", "ma20", "ma60", "rsi", "macd", "布林", "atr", "支撑位", "压力位", "量比"],
  "analysis.data_insight": ["异动", "数据洞察", "异常值"],
  "analysis.contradiction": ["矛盾", "冲突", "不一致", "打架"],
  "analysis.path": ["传导", "链条", "情景推演", "路径推演"],
  "news.listing": ["新闻", "资讯", "快讯", "热点"],
  "data.macro_snapshot": ["宏观", "利率", "通胀", "cpi", "fomc", "流动性", "美联储"],
  "data.fundamental_snapshot": ["基本面", "财报", "营收", "估值锚"],
  "data.onchain_cycle": ["链上", "巨鲸", "交易所流入", "mvrv", "周期位置"],
  "chart.visual_capabilities": ["图表", "看板", "可视化", "关系网络"],
  "research.snapshot": ["覆盖", "研究证据", "关系详情"],
  "research.technical_visuals": ["技术看板", "指标图"],
  "research.base_snapshot": ["底座", "缺口", "没数据", "数据缺失", "补数", "快照"],
  "prediction_market.hotlist": ["预测市场", "polymarket", "热门盘口"],
  "prediction_market.search": ["赔率", "下注", "盘口"],
  "trading.backtest": ["回测", "历史表现", "胜率", "复盘数据"],
  "trading.screen_first": ["选股", "筛选", "标的池"],
  "trading.exit_review": ["离场", "止损", "卖出复盘"],
  "trading.bayesian_opt": ["贝叶斯", "参数优化"],
  "trading.analysis_pipeline": ["完整研判", "值不值得", "该不该做", "方向与情景", "目标价"],
  "dsh.technical": ["趋势", "形态", "技术面", "结构"],
  "dsh.macro": ["宏观驱动", "政策", "流动性冲击"],
  "dsh.sentiment": ["情绪", "拥挤度", "资金流", "恐贪"],
  "dsh.valuation": ["估值", "贵不贵", "分位", "重估"],
  "dsh.risk": ["风险", "仓位", "失效条件", "回撤"],
  "dsh.c_drive": ["裁决", "主导矛盾", "综合判断"],
  "dsh.portfolio": ["组合", "持仓", "资产配置"],
  "dsh.debate": ["正反方", "辩论", "裁判", "多空分歧"],
};

/** 结构信号：措辞明确指向某类能力的，直接加权（比词频更可靠） */
const STRUCTURAL_SIGNALS: Array<{ pattern: RegExp; id: string; bonus: number }> = [
  { pattern: /完整研判|值不值得|该不该做|方向与情景|给个结论/, id: "trading.analysis_pipeline", bonus: 3 },
  { pattern: /矛盾|冲突|打架|不一致/, id: "dsh.c_drive", bonus: 2.5 },
  { pattern: /缺口|没数据|数据缺|取不到/, id: "research.base_snapshot", bonus: 2 },
  { pattern: /回测|历史表现|胜率/, id: "trading.backtest", bonus: 2 },
  { pattern: /新闻|快讯|热点/, id: "news.listing", bonus: 1.5 },
];

const K1 = 1.2;
const B = 0.75;

interface Doc {
  id: string;
  tokens: string[];
  len: number;
}

/** 分词：拉丁词 + 中文 bigram（4B 场景下 bigram 比 unigram 稳定） */
export function tokenize(text: string): string[] {
  const lower = (text ?? "").toLowerCase();
  const latin = (lower.match(/[a-z0-9_]+/g) ?? []).filter((t) => t.length > 1);
  const grams: string[] = [];
  for (const chunk of lower.replace(/[^\u4e00-\u9fa5a-z0-9_]+/g, " ").split(/\s+/)) {
    if (!chunk || /^[a-z0-9_]+$/.test(chunk)) continue;
    if (chunk.length === 1) grams.push(chunk);
    for (let i = 0; i < chunk.length - 1; i += 1) grams.push(chunk.slice(i, i + 2));
  }
  return [...latin, ...grams];
}

function docText(cap: CapabilityEntry): string {
  const alias = (ALIASES[cap.id] ?? []).join(" ");
  const params = Object.entries(cap.params ?? {})
    .map(([k, v]) => `${k} ${v}`)
    .join(" ");
  // id/name 重复三次 ≈ 字段加权，不必再单独维护字段权重
  const key = `${cap.id} ${cap.name} ${cap.id} ${cap.name} ${cap.id} ${cap.name}`;
  return `${key} ${cap.when ?? ""} ${alias} ${params}`;
}

function buildDocs(): Doc[] {
  return listCapabilities().map((cap) => {
    const tokens = tokenize(docText(cap));
    return { id: cap.id, tokens, len: tokens.length };
  });
}

export interface CapabilityPick {
  ids: string[];
  scores: Array<{ id: string; score: number }>;
  mode: "retrieval" | "fallback_core" | "all";
}

export interface SelectOptions {
  limit?: number;
  /** 低于该分数视为未命中（默认 0，即任何命中都算） */
  minScore?: number;
  /** 观测用：把打分明细带出（trace/日志），不影响装载 */
  explain?: boolean;
}

/**
 * 按问题挑能力：query 支持多段（建议传最近 2 轮用户文本，缓解多轮指代）。
 * 环境变量 AGENT_CAPABILITY_RETRIEVAL=off → 返回全部（A/B 对照用）。
 */
export function selectCapabilities(
  query: string | string[],
  opts: SelectOptions = {},
): CapabilityPick {
  const docs = buildDocs();
  const allIds = docs.map((d) => d.id);
  if ((process.env.AGENT_CAPABILITY_RETRIEVAL ?? "").toLowerCase() === "off") {
    return { ids: allIds, scores: [], mode: "all" };
  }

  const text = Array.isArray(query) ? query.filter(Boolean).join(" ") : query ?? "";
  const qTokens = tokenize(text);
  if (qTokens.length === 0) return fallback();

  const avgLen = docs.reduce((sum, doc) => sum + doc.len, 0) / Math.max(docs.length, 1);
  const df = new Map<string, number>();
  for (const doc of docs) {
    for (const token of new Set(doc.tokens)) df.set(token, (df.get(token) ?? 0) + 1);
  }

  const scored = docs.map((doc) => {
    const tf = new Map<string, number>();
    for (const token of doc.tokens) tf.set(token, (tf.get(token) ?? 0) + 1);
    let score = 0;
    for (const token of new Set(qTokens)) {
      const freq = tf.get(token);
      if (!freq) continue;
      const idf = Math.log(1 + (docs.length - (df.get(token) ?? 0) + 0.5) / ((df.get(token) ?? 0) + 0.5));
      score += (idf * freq * (K1 + 1)) / (freq + K1 * (1 - B + (B * doc.len) / avgLen));
    }
    for (const signal of STRUCTURAL_SIGNALS) {
      if (signal.id === doc.id && signal.pattern.test(text)) score += signal.bonus;
    }
    return { id: doc.id, score: Number(score.toFixed(3)) };
  });

  const hit = scored
    .filter((item) => item.score > (opts.minScore ?? 0))
    .sort((a, b) => b.score - a.score)
    .slice(0, opts.limit ?? 8);

  if (hit.length === 0) return fallback();
  return { ids: hit.map((h) => h.id), scores: hit, mode: "retrieval" };
}

function fallback(): CapabilityPick {
  return { ids: [...CORE_CAPABILITY_IDS], scores: [], mode: "fallback_core" };
}
