/**
 * Agent 对话的提示词与循环参数（单一来源）。
 *
 * 路由与离线评测共用本模块，避免「评测跑一套 prompt、线上跑另一套」的漂移。
 */
import { buildCapabilityPrompt, CAPABILITY_PROMPT } from "./capability-tools";
import { profileSystemPrompt, type ToolProfileSpec } from "./tool-profiles";

/**
 * 推理规程（S→A→C→G 新 SACG + DSH + L1）：约束「怎么想」，不约束「想什么」。
 * 口径以 SYSTEM_ARCHITECTURE_OVERVIEW.md §1.2 为准：
 *   S=认知规划 / A=OKR 节点验收（只定标准不执行）/ C=执行驱动（DSH 子 agent + 反思）/ G=压缩沉淀。
 * 4B 的 reasoning 与正文共享 maxOutputTokens，只给四段骨架与硬门，不写冗长流程。
 */
export const REASONING_PROTOCOL = [
  "【推理规程：S→A→C→G（新 SACG，必须遵守）】",
  "S 规划：先复述目标与成功判据，产出本轮计划（要调用哪些能力、各自取什么证据）。",
  "A 验收：为每个节点先定验收标准（字段、时间、来源、单位是否齐全才算通过）；A 层只定标准，不执行。",
  "C 执行驱动：由 DSH 子 agent / 能力调用执行；执行中反思——缺数、超时、维度冲突立即换路或标注降级，禁止用训练记忆补数字。",
  "G 沉淀：压缩结果，固定输出【结论】【依据】（能力名 + 时间 + 来源 + 关键数值）【缺口/降级】。",
  "层职责：L1 是确定性数据层（价格/指标/新闻检索），能直答就不推理；C-drive 贯穿四层调度，维度冲突交 DSH 裁决，禁止自行拼凑矛盾结论。",
].join("\n");

export const CHAT_BASE_PROMPT = [
  "你是 DreamBuddy 内置协议层的对话助手。",
  "你只可使用已注册的工具回答；工具结果须如实引用，不得编造数字或行情。",
  "你具备只读分析能力（取数、多维度分析、矛盾裁决、历史回测），但没有下单、写库、改配置权限。",
  CAPABILITY_PROMPT,
  REASONING_PROTOCOL,
].join("\n");

function readNumber(value: string | undefined, fallback: number, min: number, max: number): number {
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) return fallback;
  return Math.min(max, Math.max(min, parsed));
}

/**
 * 可选上限：未配置 / 空 / `0` / `off` → `undefined`（不下发该参数，等于不限制）。
 * 本机模型不计费，默认就该走这条；只有接远端计费模型时才需要显式压上限。
 */
function readOptionalNumber(
  value: string | undefined,
  min: number,
  max: number,
): number | undefined {
  if (value === undefined) return undefined;
  const raw = value.trim();
  if (!raw || raw === "0" || raw.toLowerCase() === "off") return undefined;
  const parsed = Number(raw);
  if (!Number.isFinite(parsed) || parsed <= 0) return undefined;
  return Math.min(max, Math.max(min, Math.round(parsed)));
}

/** 工具选择/参数填充需要低随机性；可用 AGENT_TEMPERATURE 覆盖。 */
export const AGENT_TEMPERATURE = readNumber(
  process.env.AGENT_TEMPERATURE,
  0.15,
  0,
  1,
);

/** 多跳任务需要比 5 步更多的预算；可用 AGENT_MAX_STEPS 覆盖（上限 12）。 */
export const AGENT_MAX_STEPS = Math.round(
  readNumber(process.env.AGENT_MAX_STEPS, 8, 1, 12),
);

/**
 * 单步最大输出 token。**默认不下发**（undefined = 不限制）：
 * 本机模型不计费，限预算只会让思考链吃掉正文、把答案截成半句；
 * 真正的硬边界由服务端 `--max-tokens` 与模型上下文窗口决定。
 * 接远端计费模型时再显式设 `AGENT_MAX_OUTPUT_TOKENS=<n>`。
 */
export const AGENT_MAX_OUTPUT_TOKENS = readOptionalNumber(
  process.env.AGENT_MAX_OUTPUT_TOKENS,
  512,
  262144,
);

/** 评审/裁决类调用同上：默认不限；曾因 200 让裁决恒为空、门禁形同虚设。 */
export const AGENT_JUDGE_MAX_OUTPUT_TOKENS = readOptionalNumber(
  process.env.AGENT_JUDGE_MAX_OUTPUT_TOKENS,
  512,
  262144,
);

export function buildChatSystem(
  profile: ToolProfileSpec,
  extra: Array<string | null | undefined> = [],
  opts: { capabilityIds?: string[] } = {},
): string {
  // 检索式装载：只把本轮命中的能力目录写进 prompt；不传则沿用全量（离线评测口径）
  const capabilityBlock =
    opts.capabilityIds && opts.capabilityIds.length > 0
      ? buildCapabilityPrompt(opts.capabilityIds)
      : CAPABILITY_PROMPT;
  const base = CHAT_BASE_PROMPT.replace(CAPABILITY_PROMPT, capabilityBlock);
  return [base, profileSystemPrompt(profile), ...extra]
    .filter(Boolean)
    .join("\n");
}

export type StepVerdict = "pass" | "fail" | "unknown";

/**
 * 步评审判定解析：只认「PASS/FAIL 开头」或结构化 JSON，
 * 不再用宽松正则扫全文（旧实现会把「PASS：无 FAIL 项」误判为 fail）。
 * 无法解析 → unknown，由调用方按 FAIL-OPEN 放行。
 */
export function parseStepVerdict(raw: string): StepVerdict {
  const text = (raw ?? "").trim();
  if (!text) return "unknown";

  const jsonText = text.match(/\{[\s\S]*\}/)?.[0];
  if (jsonText) {
    try {
      const verdict = String(
        (JSON.parse(jsonText) as { verdict?: unknown }).verdict ?? "",
      ).toLowerCase();
      if (verdict === "pass" || verdict === "通过") return "pass";
      if (verdict === "fail" || verdict === "不通过") return "fail";
    } catch {
      // 非 JSON，继续按前缀判断
    }
  }

  if (/^PASS\b/i.test(text) || /^通过[：:\s]/.test(text)) return "pass";
  if (/^FAIL\b/i.test(text) || /^不通过[：:\s]/.test(text)) return "fail";
  return "unknown";
}
