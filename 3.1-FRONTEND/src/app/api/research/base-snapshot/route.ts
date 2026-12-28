/**
 * POST /api/research/base-snapshot — 研究确定性底座（只读、零模型）。
 *
 * 定位（2026-12-28 口径）：单链路后研究能力不再有独立轨道，
 * 底座以「能力」形式由 L2 按需调用：本路由 = capability `research.base_snapshot` 的实现。
 *
 * 硬口径：
 *   - 只取数 + 只算派生值，不调模型、不给判断；
 *   - 缺数如实进 missing/notes，不补零；
 *   - blocks 只做白名单裁剪，不改变每个块的取值口径。
 */
import { NextRequest, NextResponse } from "next/server";
import { buildResearchSpec } from "@/lib/research/spec-builder";
import { fetchResearchDataset } from "@/lib/research/dataset-fetcher";
import { buildBaseReport, formatBaseReport } from "@/lib/research/base-report";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 30;

/** 允许裁剪的块（与 base-report.buildDBlock 支持的 slot_id 对齐） */
const ALLOWED_BLOCKS = new Set([
  "price_snapshot",
  "data_snapshot",
  "trend_structure",
  "onchain_structure",
  "macro_backdrop",
  "supply_demand",
  "industrial_structure",
  "gsr_sensitivity",
  "scenario_table",
  "derived_metrics",
  "allocation_split",
]);

interface BaseSnapshotBody {
  message?: unknown;
  blocks?: unknown;
}

function parseBlocks(raw: unknown): { blocks?: string[]; ignored: string[] } {
  if (raw === undefined || raw === null) return { ignored: [] };
  const list = Array.isArray(raw) ? raw.map(String) : String(raw).split(",");
  const wanted = list.map((item) => item.trim()).filter(Boolean);
  const allowed = wanted.filter((item) => ALLOWED_BLOCKS.has(item));
  const ignored = wanted.filter((item) => !ALLOWED_BLOCKS.has(item));
  return { blocks: allowed.length > 0 ? allowed : undefined, ignored };
}

export async function POST(request: NextRequest) {
  let body: BaseSnapshotBody = {};
  try {
    body = (await request.json()) as BaseSnapshotBody;
  } catch {
    body = {};
  }
  const message = typeof body.message === "string" ? body.message.trim() : "";
  if (!message) {
    return NextResponse.json(
      { ok: false, error: "message 必填：需要研究问题原文才能组装底座" },
      { status: 400 },
    );
  }

  const { blocks, ignored } = parseBlocks(body.blocks);
  try {
    const spec = buildResearchSpec({ taskId: `research-base-${Date.now()}`, text: message });
    const fetched = await fetchResearchDataset(spec);
    const report = buildBaseReport({ spec, dataset: fetched.dataset ?? {} });
    // 白名单裁剪：只影响返回哪些块，不重算任何数值
    const scoped = blocks
      ? { ...report, blocks: report.blocks.filter((item) => blocks.includes(item.slot_id)) }
      : report;
    const data = {
      spec_id: spec.spec_id,
      text: formatBaseReport(scoped),
      blocks: scoped.blocks,
      coverage: {
        filled: fetched.filled,
        missing: fetched.missing,
        notes: fetched.notes,
      },
      ignored_blocks: ignored,
      as_of: new Date().toISOString(),
    };
    return NextResponse.json({ ok: true, data });
  } catch (e) {
    // FAIL-OPEN：底座取数失败不阻塞 L2，如实返回降级原因
    return NextResponse.json({
      ok: false,
      degraded: true,
      error: e instanceof Error ? e.message : "base_snapshot_failed",
    });
  }
}
