/**
 * 研究双轨契约（ResearchSpec）。
 *
 * 动笔前先固定章节骨架，并把每个章节标注为 D 轨或 A 轨：
 *   D 轨：确定性可算（取数 + 派生计算），零 token、可复现、可独立交付；
 *   A 轨：大模型增强（判断 / 情景 / 风险 / 权衡），只能引用 D 轨数值，不可重算。
 */

export type ResearchTrack = "D" | "A";

export type ResearchType =
  | "precious_metal"
  | "asset_compare"
  | "allocation"
  | "generic";

export interface ResearchSlot {
  id: string;
  title: string;
  track: ResearchTrack;
  /** D 槽：所需数据集键；A 槽：必须引用的 D 槽 id */
  inputs: string[];
  required: boolean;
}

export interface ResearchSpec {
  spec_id: string;
  version: 1;
  status: "draft" | "confirmed";
  type: ResearchType;
  /** 识别到的研究标的（silver / gold / nvidia 等归一化 id） */
  subjects: string[];
  /** 研究周期，如 "2027"；未提及则为 null */
  horizon: string | null;
  slots: ResearchSlot[];
  source_text: string;
}
