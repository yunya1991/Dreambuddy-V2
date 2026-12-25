/**
 * D 轨取数：把研究规格需要的数据集换成系统真实读数。
 *
 * 硬口径：
 *   - 行情只走 L1 market.price（零 token、可复现），不做正则猜价之外的加工；
 *   - 黄金优先取标的行情，否则用 L1 宏观快照的 gold 字段；
 *   - 供需、工业需求、配置权重属外部研究假设，系统没有数据源时一律记入 missing，不猜。
 */

import {
  fetchMacroSnapshot,
  parseTechnicalIndicators,
  runCapability,
} from "@/lib/agent/capability-registry";
import type { ResearchSpec } from "@/types/research-spec";
import type { ResearchDataset, TechnicalSnapshot } from "./base-report";

const QUOTE_SYMBOL: Record<string, { symbol: string; unit: string }> = {
  silver: { symbol: "XAG", unit: "USD/oz" },
  gold: { symbol: "XAU", unit: "USD/oz" },
  bitcoin: { symbol: "BTC", unit: "USDT" },
};

const DATASET_LABEL: Record<string, string> = {
  price: "行情",
  technical: "历史行情与技术指标",
  gold: "黄金报价",
  supply_demand: "供需数据",
  industrial: "工业需求",
  gsr_assumption: "金银比假设",
  scenarios: "情景区间",
  allocation: "配置权重",
};

export interface ResearchFetchResult {
  dataset: ResearchDataset;
  /** 已取到的数据集键 */
  filled: string[];
  /** 规格需要但没取到的数据集键 */
  missing: string[];
  /** 取数过程中的降级说明（如实标注，不阻断） */
  notes: string[];
}

export function describeDatasetKeys(keys: string[]): string {
  return keys.map((key) => DATASET_LABEL[key] ?? key).join("、");
}

function today(): string {
  return new Date().toISOString().slice(0, 10);
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? value as Record<string, unknown> : {};
}

function number(value: unknown): number | undefined {
  return typeof value === "number" && Number.isFinite(value) ? value : undefined;
}

function technicalSnapshot(raw: unknown, symbol: string): TechnicalSnapshot | undefined {
  const data = record(raw);
  const capabilities = record(data.capabilities);
  const [ma, rsi, macd, atr, boll, volume, levels] = [1, 2, 3, 4, 5, 6, 7].map((id) => {
    const block = record(capabilities[`D-B0${id}`]);
    return block.gate === "ok" ? block : {};
  });
  const close = number(ma.price);
  const ma20 = number(ma.ma20);
  const count = number(data.sample_n);
  if (data.symbol !== symbol || data.gate !== "ok" || close === undefined ||
      ma20 === undefined || count === undefined || count <= 0 ||
      typeof data.span !== "string" || !data.span ||
      (data.bar !== "1d" && data.bar !== "1h")) return undefined;
  const notes: string[] = [];
  if (data.is_stale === true) notes.push("样本已滞后，仅描述所示区间，不代表实时趋势");
  if (Array.isArray(data.degraded) && data.degraded.length) {
    notes.push("部分技术指标未覆盖，未显示的指标不作判断");
  }
  return {
    symbol, bar: data.bar, sample_n: count, span: data.span, close, ma20,
    ma60: number(ma.ma60), price_vs_ma20: number(ma.price_vs_ma20),
    rsi14: number(rsi.rsi14), rsi_zone: typeof rsi.zone === "string" ? rsi.zone : undefined,
    macd: { dif: number(macd.dif), dea: number(macd.dea),
      cross: macd.cross === "golden" ? "金叉" : macd.cross === "death" ? "死叉" : undefined },
    atr14: number(atr.atr14), atr_pct: number(atr.atr_pct),
    boll: { upper: number(boll.upper), mid: number(boll.mid), lower: number(boll.lower), pctb: number(boll.boll_pos) },
    vol_ratio: number(volume.vol_ratio),
    support: number(levels.support), resistance: number(levels.resistance),
    support_dist: number(levels.support_dist), resistance_dist: number(levels.resistance_dist),
    support_touches: number(levels.support_touches), resistance_touches: number(levels.resistance_touches),
    source: typeof data.source === "string" ? data.source : "L1 market.technical_indicator",
    notes,
  };
}

/** 金银比等距情景：从当前比值下移到 50，每档 5，用于敏感性表（只做标注清楚的情景假设） */
function gsrLadder(current: number): number[] {
  if (!(current > 50)) return [Math.round(current * 100) / 100];
  const start = Math.floor(current / 5) * 5;
  const ratios: number[] = [];
  for (let ratio = start; ratio >= 50; ratio -= 5) ratios.push(ratio);
  return ratios;
}

export async function fetchResearchDataset(
  spec: ResearchSpec,
): Promise<ResearchFetchResult> {
  const dataset: ResearchDataset = {};
  const filled: string[] = [];
  const missing: string[] = [];
  const notes: string[] = [];
  const asOf = today();

  const required = new Set(
    spec.slots
      .filter((slot) => slot.track === "D" && slot.required)
      .flatMap((slot) => slot.inputs),
  );

  const primary = spec.subjects.find((id) => QUOTE_SYMBOL[id]);
  const technical = required.has("technical") && primary === "bitcoin"
    ? runCapability("market.technical_indicator", { symbol: "BTC" })
      .then((res) => res.ok ? technicalSnapshot(res.data, "BTC") : undefined)
      .catch(() => undefined)
    : undefined;
  if (!primary) {
    notes.push("标的不在行情支持列表内，未取行情");
  } else {
    const quote = QUOTE_SYMBOL[primary];
    try {
      const result = await runCapability("market.price", {
        symbol: quote.symbol,
      });
      const indicators = parseTechnicalIndicators(result.output ?? "");
      if (result.ok && indicators.price !== undefined) {
        const stamp = result.data?.ts;
        const ms = typeof stamp === "string" || typeof stamp === "number" ? Number(stamp) : NaN;
        const observed = ms > 0 && ms <= 8.64e15 ? new Date(ms).toISOString() : undefined;
        dataset.price = {
          symbol: quote.symbol,
          value: indicators.price,
          unit: quote.unit,
          as_of: primary === "bitcoin" ? observed ?? "来源未提供" : asOf,
          source: `L1 market.price（${quote.symbol}）`,
          supports:
            indicators.support !== undefined ? [indicators.support] : undefined,
          resistances:
            indicators.resistance !== undefined
              ? [indicators.resistance]
              : undefined,
        };
        filled.push("price");
      } else {
        notes.push(`行情未取到：${result.error ?? result.note ?? "L1 未命中"}`);
      }
    } catch (e) {
      notes.push(`行情取数异常：${e instanceof Error ? e.message : "unknown"}`);
    }
  }

  // 黄金：本身是标的时取行情，否则用宏观快照（供金银比计算）
  if (spec.subjects.includes("gold")) {
    try {
      const result = await runCapability("market.price", { symbol: "XAU" });
      const indicators = parseTechnicalIndicators(result.output ?? "");
      if (result.ok && indicators.price !== undefined) {
        dataset.gold = {
          value: indicators.price,
          as_of: asOf,
          source: "L1 market.price（XAU）",
        };
        filled.push("gold");
      }
    } catch {
      /* FAIL-OPEN：黄金报价缺失只影响金银比 */
    }
  } else if (spec.subjects.some((id) => id === "silver" || id === "platinum") ||
      spec.slots.some((slot) => slot.track === "D" && slot.inputs.includes("gsr_assumption"))) {
    try {
      const snapshot = await fetchMacroSnapshot();
      const gold = snapshot.metrics.gold;
      if (gold !== undefined) {
        dataset.gold = {
          value: gold,
          as_of: snapshot.timestamp ?? asOf,
          source: "L1 宏观快照 gold",
        };
        filled.push("gold");
      }
    } catch {
      /* FAIL-OPEN */
    }
  }

  // 金银比敏感性：需要行情与黄金同时存在，档位为标注清楚的等距情景
  if (dataset.price && dataset.gold &&
      spec.slots.some((slot) => slot.track === "D" && slot.inputs.includes("gsr_assumption"))) {
    const current = dataset.gold.value / dataset.price.value;
    dataset.gsr_assumption = {
      gold: dataset.gold.value,
      ratios: gsrLadder(current),
      source: `假设黄金维持 ${dataset.gold.value}，金银比从当前等距下移至 50`,
    };
    filled.push("gsr_assumption");
  }

  if (technical) {
    dataset.technical = await technical;
    if (dataset.technical) filled.push("technical");
    else notes.push("历史行情与技术指标不可用或样本不足，不能用单点报价代替");
  }

  for (const key of required) {
    if (!filled.includes(key)) missing.push(key);
  }

  return { dataset, filled, missing, notes };
}
