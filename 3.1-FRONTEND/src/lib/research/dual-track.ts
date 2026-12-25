/**
 * 研究双轨编排：D 轨底座（可复现）→ 数字一致性门 → A 轨增强（大模型）。
 *
 * 交付语义：
 *   base     —— 未开 Agent / 未配置模型：只交付确定性底座，零 token；
 *   enhanced —— A 轨输出全部数字可回溯到底座，底座 + 增强分层输出；
 *   blocked  —— A 轨连续两次出现底座无法解释的数字：只交付底座，并说明拦截原因。
 */

import type { ResearchSpec } from "@/types/research-spec";
import {
  buildBaseReport,
  formatBaseReport,
  type ResearchDataset,
} from "./base-report";
import {
  describeDatasetKeys,
  fetchResearchDataset,
  type ResearchFetchResult,
} from "./dataset-fetcher";
import { buildAllowedNumbers, checkNumberConsistency } from "./numeric-gate";
import { buildResearchSpec } from "./spec-builder";

export interface DualTrackDeps {
  /** 取数（测试注入用；默认走 L1 真实数据） */
  fetchDataset?: (spec: ResearchSpec) => Promise<ResearchFetchResult>;
  /** A 轨生成（未传则不生成，只交付底座） */
  generate?: (input: { system: string; prompt: string }) => Promise<string>;
}

export interface DualTrackResult {
  mode: "base" | "enhanced" | "blocked";
  /** 简要版：结论 + 3 条证据 + 数据缺口，默认给用户看的形态 */
  answer: string;
  /** 完整确定性底座（不再默认铺在正文里，供前端折叠/审计） */
  baseDetail: string;
  spec: ResearchSpec;
  gate: { ok: boolean; unverified: number[] } | null;
  coverage: { filled: string[]; missing: string[] };
}

function buildEnhanceSystem(spec: ResearchSpec, baseText: string): string {
  return [
    "你是研究增强轨（A 轨）。下面的数据底座由确定性计算得到，是本次唯一的数字来源。",
    "输出必须极简：只写三行，不要标题、不要分节、不要复述底座、不要写「核心判断/证据链/风险排序/结论」这类小标题。",
    "第 1 行：结论：一句话（有方向写方向；数据不足就写「数据不足，无法判断」，不得编造）",
    "第 2 行：证据：1) …；2) …；3) …（每条引用底座里的具体数值，最多 3 条）",
    "第 3 行：缺口：一句话（没有缺口写「无」）",
    "规则：任何数字都必须出现在底座中，禁止重算或补数；不给下单指令、不承诺收益；中文。",
    "【数据底座】",
    baseText,
  ].join("\n");
}

/** 模型爱写「缺口：无」，与确定性缺口冲突时以底座为准（模型无权宣布缺口已补齐）。 */
function alignGapLine(text: string, fetched: ResearchFetchResult): string {
  if (fetched.missing.length === 0) return text;
  const labels = describeDatasetKeys(fetched.missing);
  return text
    .split("\n")
    .map((line) => (/^缺口[:：]/.test(line.trim()) ? `缺口：${labels}` : line))
    .join("\n");
}

/** 一行数据摘要：已用哪些真实数据、缺哪些（便于用户一眼判断可信度）。 */
function composeDataLine(fetched: ResearchFetchResult): string {
  const used =
    fetched.filled.length > 0
      ? `已用 ${describeDatasetKeys(fetched.filled)}`
      : "未取到任何真实数据";
  const gap =
    fetched.missing.length > 0
      ? `；缺口 ${describeDatasetKeys(fetched.missing)}`
      : "；无缺口";
  return `${used}${gap}`;
}

function composeCoverageNote(coverage: {
  filled: string[];
  missing: string[];
  notes?: string[];
}): string[] {
  const lines: string[] = [];
  if (coverage.filled.length > 0) {
    lines.push(
      `已用系统真实数据：${describeDatasetKeys(coverage.filled)}`,
    );
  }
  if (coverage.missing.length > 0) {
    lines.push(
      `缺数（未取到不猜）：${describeDatasetKeys(coverage.missing)}`,
    );
  }
  // 取数失败原因必须可追溯：否则「缺数」等于黑箱，用户无法判断是数据源没接还是解析没命中
  if (coverage.notes && coverage.notes.length > 0) {
    lines.push(`取数说明：${coverage.notes.slice(0, 3).join("；")}`);
  }
  return lines;
}

export async function runResearchDualTrack({
  text,
  taskId,
  deps = {},
}: {
  text: string;
  taskId: string;
  deps?: DualTrackDeps;
}): Promise<DualTrackResult> {
  const spec = buildResearchSpec({ taskId, text });
  const fetched = deps.fetchDataset
    ? await deps.fetchDataset(spec)
    : await fetchResearchDataset(spec);
  // 显式标注数据集为空时不留 undefined
  const dataset: ResearchDataset = fetched.dataset ?? {};
  const report = buildBaseReport({ spec, dataset });
  const baseText = [formatBaseReport(report), ...composeCoverageNote(fetched)]
    .filter(Boolean)
    .join("\n");
  const coverage = { filled: fetched.filled, missing: fetched.missing };
  const dataLine = composeDataLine(fetched);
  const baseAnswer = [baseText, "", `数据：${dataLine}`].join("\n");
  const baseResult: DualTrackResult = {
    mode: "base", answer: baseAnswer, baseDetail: baseText, spec, gate: null, coverage,
  };

  if (!deps.generate) return baseResult;

  const isTrend = spec.slots.some((slot) => slot.id === "trend_structure");
  const modelReport = isTrend
    ? { ...report, blocks: report.blocks.filter((block) => block.slot_id === "trend_structure") }
    : report;
  if (isTrend && !modelReport.blocks.length) return baseResult;
  const system = buildEnhanceSystem(spec, isTrend ? formatBaseReport(modelReport) : baseText) +
    (isTrend ? "\n只概括最后观测日及该样本内已给出的关系；不称为实时，不自行比较数值，不作因果归因。" : "");
  const allowed = buildAllowedNumbers({ report: modelReport, spec });
  const generate = deps.generate;
  const attempt = async (prompt: string): Promise<string | null> => {
    try {
      return (await generate({ system, prompt })).trim() || null;
    } catch {
      return null;
    }
  };
  const unavailable = {
    ...baseResult,
    answer: `模型增强暂不可用，以下是已核实的数据底稿。\n\n${baseAnswer}`,
  };
  let enhanced = await attempt(text);
  if (!enhanced) return unavailable;
  let gate = checkNumberConsistency(enhanced, allowed);

  if (!gate.ok) {
    enhanced = await attempt([
        text,
        "",
        `【上一次输出未通过数字校验】以下数字在底座中找不到来源：${gate.unverified.join("、")}`,
        "请重写增强段落：删除或替换这些数字，其余结构与结论保持不变。",
      ].join("\n"));
    if (!enhanced) return unavailable;
    gate = checkNumberConsistency(enhanced, allowed);
  }

  if (!gate.ok) {
    return {
      mode: "blocked",
      answer: [
        "增强结论未通过校验：A 轨输出含无法回溯到底座的数字，以下保留数据底稿。",
        baseAnswer,
      ].join("\n\n"),
      baseDetail: baseText,
      spec,
      gate,
      coverage,
    };
  }

  return {
    mode: "enhanced",
    answer: [alignGapLine(enhanced.trim(), fetched), `数据：${dataLine}`].join("\n"),
    baseDetail: baseText,
    spec,
    gate,
    coverage,
  };
}
