/**
 * 数字一致性门：A 轨输出的每个数字都必须能回溯到 D 轨底座。
 *
 * 规则可解释，不依赖大模型：
 *   - 底座报告的行标签/行值/注释/来源 + 原问题文字，构成允许集合；
 *   - 序数、章节编号（<=12 的整数）与年份（1900–2100）放行；
 *   - 小数不做小值放行，必须能找到来源，避免「4.7% 看着不大」式的编造。
 */

import type { ResearchSpec } from "@/types/research-spec";
import type { BaseReport } from "./base-report";

const NUMBER_RE = /-?\d+(?:\.\d+)?/g;

/**
 * 千分位归一：`48,583.2` → `48583.2`。
 * 底座与 A 轨必须同一口径，否则模型写「48,583」会被拆成 48 与 583 判成编造，
 * 明明可回溯的数字被误杀（曾导致「增强段被拦截，只交付底座」）。
 */
function normalizeSeparators(text: string): string {
  let out = text;
  for (let i = 0; i < 3; i += 1) {
    const next = out.replace(/(\d),(\d{3})(?!\d)/g, "$1$2");
    if (next === out) break;
    out = next;
  }
  return out;
}

function variants(value: number): string[] {
  const out = new Set<string>();
  for (const digits of [0, 1, 2]) out.add(value.toFixed(digits));
  return [...out];
}

export function collectNumbers(text: string): number[] {
  const found: number[] = [];
  for (const match of normalizeSeparators(text).matchAll(NUMBER_RE)) {
    const value = Number(match[0]);
    if (Number.isFinite(value)) found.push(value);
  }
  return found;
}

/** 底座 + 原问题中的数字，是 A 轨唯一可引用的数值来源 */
export function buildAllowedNumbers({
  report,
  spec,
}: {
  report: BaseReport;
  spec: ResearchSpec;
}): Set<string> {
  const allowed = new Set<string>();
  const add = (text: string) => {
    for (const value of collectNumbers(text)) {
      for (const variant of variants(value)) allowed.add(variant);
    }
  };
  for (const block of report.blocks) {
    add(block.title);
    add(block.source);
    for (const row of block.rows) {
      add(row.label);
      add(row.value);
    }
    for (const note of block.notes) add(note);
  }
  add(spec.source_text);
  if (spec.horizon) add(spec.horizon);
  return allowed;
}

/**
 * 从任意文本集合构建允许集合（L2 出口 shadow 用）：
 * 来源是本轮 SACG 编排块 + 原问题 + 工具结果，不依赖 BaseReport。
 */
export function buildAllowedFromTexts(
  texts: Array<string | null | undefined>,
): Set<string> {
  const allowed = new Set<string>();
  for (const text of texts) {
    if (!text) continue;
    for (const value of collectNumbers(text)) {
      for (const variant of variants(value)) allowed.add(variant);
    }
  }
  return allowed;
}

function isTolerated(value: number): boolean {
  if (!Number.isInteger(value)) return false;
  return Math.abs(value) <= 12 || (value >= 1900 && value <= 2100);
}

export interface NumericGateResult {
  ok: boolean;
  checked: number;
  /** 在底座中找不到来源的数字（去重） */
  unverified: number[];
}

export function checkNumberConsistency(
  text: string,
  allowed: Set<string>,
): NumericGateResult {
  const numbers = collectNumbers(text);
  const unverified: number[] = [];
  for (const value of numbers) {
    if (isTolerated(value)) continue;
    const hit = variants(value).some((variant) => allowed.has(variant));
    if (!hit && !unverified.includes(value)) unverified.push(value);
  }
  return {
    ok: unverified.length === 0,
    checked: numbers.length,
    unverified,
  };
}
