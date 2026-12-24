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
  answer: string;
  spec: ResearchSpec;
  gate: { ok: boolean; unverified: number[] } | null;
  coverage: { filled: string[]; missing: string[] };
}

function buildEnhanceSystem(spec: ResearchSpec, baseText: string): string {
  const slots = spec.slots
    .filter((slot) => slot.track === "A")
    .map((slot) => `- ${slot.title}`);
  return [
    "你是研究增强轨（A 轨）。下面的数据底座由确定性计算得到，是本次唯一的数字来源。",
    "规则：",
    "1. 只撰写这些增强槽位，每个槽位一段，不带标题以外的新章节：",
    ...slots,
    "2. 任何数字都必须出现在底座中；禁止重算、禁止补充底座没有的数字或来源；",
    "3. 底座缺的槽位直接说明数据缺口，不得用估计值填充；",
    "4. 结论是研究观点，不给下单指令，不承诺收益；",
    "5. 用中文，克制、具体，不重复底座原文。",
    "【数据底座】",
    baseText,
  ].join("\n");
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

  if (!deps.generate) {
    return {
      mode: "base",
      answer: [
        baseText,
        "",
        "——",
        "当前为数据底座版（确定性轨道 · 零 token）。开启 AI Agent 后，可在底座数值上生成判断、情景与风险层。",
      ].join("\n"),
      spec,
      gate: null,
      coverage,
    };
  }

  const system = buildEnhanceSystem(spec, baseText);
  const allowed = buildAllowedNumbers({ report, spec });
  let enhanced = await deps.generate({ system, prompt: text });
  let gate = checkNumberConsistency(enhanced, allowed);

  if (!gate.ok) {
    enhanced = await deps.generate({
      system,
      prompt: [
        text,
        "",
        `【上一次输出未通过数字校验】以下数字在底座中找不到来源：${gate.unverified.join("、")}`,
        "请重写增强段落：删除或替换这些数字，其余结构与结论保持不变。",
      ].join("\n"),
    });
    gate = checkNumberConsistency(enhanced, allowed);
  }

  if (!gate.ok) {
    return {
      mode: "blocked",
      answer: [
        baseText,
        "",
        "——",
        `A 轨增强已被数字一致性门拦截：${gate.unverified.join("、")} 无法回溯到底座，本次只交付数据底座版。`,
      ].join("\n"),
      spec,
      gate,
      coverage,
    };
  }

  return {
    mode: "enhanced",
    answer: [
      baseText,
      "",
      "——",
      "【大模型增强 · A 轨】",
      enhanced.trim(),
      "",
      "> 数字一致性门：通过（增强段所有数值均可回溯到底座）",
    ].join("\n"),
    spec,
    gate,
    coverage,
  };
}
