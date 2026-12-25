/**
 * 研究规格构造器：把研究类提问翻译成「章节骨架 + 槽位双轨标注」。
 *
 * 规则可解释，不依赖大模型：
 *   1. 识别研究标的与研究周期；
 *   2. 按研究类型选模板（贵金属 / 资产对比 / 配置决策 / 通用）；
 *   3. 每个槽位固定标注 D（可算）或 A（需推理），A 槽必须声明引用的 D 槽。
 */

import type {
  ResearchSlot,
  ResearchSpec,
  ResearchType,
} from "@/types/research-spec";

const ENTITY_RULES: Array<{ id: string; pattern: RegExp }> = [
  { id: "silver", pattern: /白银|XAG|silver/i },
  { id: "gold", pattern: /黄金|金价|XAU|gold/i },
  { id: "copper", pattern: /铜价|铜矿|copper/i },
  { id: "platinum", pattern: /铂金|platinum/i },
  { id: "nvidia", pattern: /英伟达|NVDA|nvidia/i },
  { id: "bitcoin", pattern: /比特币|BTC|bitcoin/i },
];

const PRECIOUS_METALS = ["silver", "gold", "platinum"];

const ALLOCATION_RE = /配置|仓位|比例|权重|买哪个|哪个更好|该买|选哪个/;
const COMPARE_RE = /对比|比较|哪个|VS|vs|还是/;
const RESEARCH_RE =
  /分析|研究|调研|潜力|预测|展望|判断|空间|机会|配置|对比|比较|怎么配|该买|选哪个/;

export function extractSubjects(text: string): string[] {
  return ENTITY_RULES.filter((rule) => rule.pattern.test(text)).map(
    (rule) => rule.id,
  );
}

export function extractHorizon(text: string): string | null {
  const matched = /(20\d{2})\s*年?/.exec(text);
  return matched ? matched[1] : null;
}

export function inferResearchType(text: string): ResearchType {
  const subjects = extractSubjects(text);
  if (ALLOCATION_RE.test(text) && subjects.length >= 1) return "allocation";
  if (COMPARE_RE.test(text) && subjects.length >= 2) return "asset_compare";
  if (subjects.some((id) => PRECIOUS_METALS.includes(id))) {
    return "precious_metal";
  }
  return "generic";
}

/** 是否属于研究类提问：命中研究标的或研究动词即视为研究类。 */
export function isResearchQuestion(text: string): boolean {
  return extractSubjects(text).length > 0 && RESEARCH_RE.test(text);
}

const SLOT_TEMPLATES: Record<ResearchType, ResearchSlot[]> = {
  precious_metal: [
    {
      id: "price_snapshot",
      title: "当前价格与关键位",
      track: "D",
      inputs: ["price"],
      required: true,
    },
    {
      id: "supply_demand",
      title: "供需缺口",
      track: "D",
      inputs: ["supply_demand"],
      required: true,
    },
    {
      id: "industrial_structure",
      title: "工业需求结构",
      track: "D",
      inputs: ["industrial"],
      required: false,
    },
    {
      id: "gsr_sensitivity",
      title: "金银比敏感性",
      track: "D",
      inputs: ["gsr_assumption"],
      required: false,
    },
    {
      id: "scenario_table",
      title: "情景价格与涨跌幅",
      track: "D",
      inputs: ["scenarios"],
      required: true,
    },
    {
      id: "core_judgment",
      title: "核心判断",
      track: "A",
      inputs: ["price_snapshot", "supply_demand", "scenario_table"],
      required: true,
    },
    {
      id: "scenario_assumptions",
      title: "情景假设与触发条件",
      track: "A",
      inputs: ["scenario_table"],
      required: true,
    },
    {
      id: "risk_ranking",
      title: "风险排序",
      track: "A",
      inputs: ["supply_demand", "industrial_structure"],
      required: true,
    },
    {
      id: "strategy_playbook",
      title: "策略与节奏",
      track: "A",
      inputs: ["price_snapshot", "scenario_table"],
      required: false,
    },
    {
      id: "conclusion",
      title: "结论",
      track: "A",
      inputs: ["scenario_table", "supply_demand"],
      required: true,
    },
  ],
  asset_compare: [
    {
      id: "price_snapshot",
      title: "双方价格与关键位",
      track: "D",
      inputs: ["price"],
      required: true,
    },
    {
      id: "compare_matrix",
      title: "维度对比矩阵",
      track: "D",
      inputs: ["compare_matrix"],
      required: true,
    },
    {
      id: "scenario_table",
      title: "情景收益测算",
      track: "D",
      inputs: ["scenarios"],
      required: true,
    },
    {
      id: "compare_reasoning",
      title: "驱动差异解释",
      track: "A",
      inputs: ["compare_matrix"],
      required: true,
    },
    {
      id: "pick_judgment",
      title: "取舍结论",
      track: "A",
      inputs: ["compare_matrix", "scenario_table"],
      required: true,
    },
    {
      id: "risk_ranking",
      title: "风险排序",
      track: "A",
      inputs: ["compare_matrix"],
      required: true,
    },
  ],
  allocation: [
    {
      id: "price_snapshot",
      title: "双方价格与关键位",
      track: "D",
      inputs: ["price"],
      required: true,
    },
    {
      id: "gsr_sensitivity",
      title: "相对强弱指标",
      track: "D",
      inputs: ["gsr_assumption"],
      required: false,
    },
    {
      id: "allocation_split",
      title: "配置比例与分批金额",
      track: "D",
      inputs: ["allocation"],
      required: true,
    },
    {
      id: "scenario_table",
      title: "情景收益测算",
      track: "D",
      inputs: ["scenarios"],
      required: false,
    },
    {
      id: "compare_drivers",
      title: "驱动差异解释",
      track: "A",
      inputs: ["price_snapshot"],
      required: true,
    },
    {
      id: "pick_judgment",
      title: "配置优先结论",
      track: "A",
      inputs: ["allocation_split", "scenario_table"],
      required: true,
    },
    {
      id: "adjust_triggers",
      title: "比例调整触发条件",
      track: "A",
      inputs: ["allocation_split", "scenario_table"],
      required: true,
    },
    {
      id: "risk_ranking",
      title: "风险排序",
      track: "A",
      inputs: ["price_snapshot"],
      required: true,
    },
  ],
  generic: [
    {
      id: "data_snapshot",
      title: "数据快照",
      track: "D",
      inputs: ["price"],
      required: true,
    },
    {
      id: "derived_metrics",
      title: "派生指标",
      track: "D",
      inputs: ["scenarios"],
      required: false,
    },
    {
      id: "core_judgment",
      title: "核心判断",
      track: "A",
      inputs: ["data_snapshot", "derived_metrics"],
      required: true,
    },
    {
      id: "evidence_chain",
      title: "证据链",
      track: "A",
      inputs: ["data_snapshot"],
      required: true,
    },
    {
      id: "risk_ranking",
      title: "风险排序",
      track: "A",
      inputs: ["data_snapshot"],
      required: true,
    },
    {
      id: "conclusion",
      title: "结论",
      track: "A",
      inputs: ["data_snapshot", "derived_metrics"],
      required: true,
    },
  ],
};

export function buildResearchSpec({
  taskId,
  text,
}: {
  taskId: string;
  text: string;
}): ResearchSpec {
  const source = text.trim();
  const type = inferResearchType(source);
  const subjects = extractSubjects(source);
  const btcTrend = type === "generic" && subjects.includes("bitcoin") &&
    /趋势|走势|技术面|trend/i.test(source);
  const slots = SLOT_TEMPLATES[type].map((slot) => ({
    ...slot,
    inputs: [...slot.inputs],
  }));
  if (btcTrend) {
    slots.splice(1, 1, {
      id: "trend_structure",
      title: "趋势与技术面",
      track: "D",
      inputs: ["technical"],
      required: true,
    });
    for (const slot of slots) {
      if (slot.track === "A") {
        slot.inputs = slot.inputs.map((id) => id === "derived_metrics" ? "trend_structure" : id);
      }
    }
  }
  return {
    spec_id: `${taskId}:research:v1`,
    version: 1,
    status: "draft",
    type,
    subjects,
    horizon: extractHorizon(source),
    slots,
    source_text: source.slice(0, 200),
  };
}
