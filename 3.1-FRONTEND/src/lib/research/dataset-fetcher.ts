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
import type { ResearchDataset } from "./base-report";

const QUOTE_SYMBOL: Record<string, { symbol: string; unit: string }> = {
  silver: { symbol: "XAG", unit: "USD/oz" },
  gold: { symbol: "XAU", unit: "USD/oz" },
  bitcoin: { symbol: "BTC", unit: "USD" },
};

const DATASET_LABEL: Record<string, string> = {
  price: "行情",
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
      .filter((slot) => slot.track === "D")
      .flatMap((slot) => slot.inputs),
  );

  const primary = spec.subjects.find((id) => QUOTE_SYMBOL[id]);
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
        dataset.price = {
          symbol: quote.symbol,
          value: indicators.price,
          unit: quote.unit,
          as_of: asOf,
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
  } else {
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
  if (dataset.price && dataset.gold && required.has("gsr_assumption")) {
    const current = dataset.gold.value / dataset.price.value;
    dataset.gsr_assumption = {
      gold: dataset.gold.value,
      ratios: gsrLadder(current),
      source: `假设黄金维持 ${dataset.gold.value}，金银比从当前等距下移至 50`,
    };
    filled.push("gsr_assumption");
  }

  for (const key of required) {
    if (!filled.includes(key)) missing.push(key);
  }

  return { dataset, filled, missing, notes };
}
