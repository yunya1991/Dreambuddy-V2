import { NextResponse } from "next/server";
import {
  THEORY_DISCLAIMER,
  readTheoryContract,
} from "@/lib/theory-contract";

/**
 * GET /api/theory/contract
 * 62-周期理论研究 理论契约只读端点
 *
 * 返回：契约原文（四周期 / 康波相位表 / 资产映射 / 争议）+ 版本与签署信息
 * 红线：只读；契约不可用时 fail-open（200 + success:false），前端灰显「未就绪」而非报错
 */
export async function GET() {
  const result = readTheoryContract();

  if (!result.ok) {
    return NextResponse.json({
      success: false,
      fail_open: true,
      disclaimer: THEORY_DISCLAIMER,
      source: `62-周期理论研究/${result.file}`,
      error: result.error ?? "contract unavailable",
    });
  }

  const contract = result.data as Record<string, unknown> | null;

  return NextResponse.json({
    success: true,
    fail_open: false,
    disclaimer: THEORY_DISCLAIMER,
    source: `62-周期理论研究/${result.file}`,
    version: contract?.version ?? null,
    reviewed_by: contract?.reviewed_by ?? null,
    reviewed_at: contract?.reviewed_at ?? null,
    modified_at: result.modified_at ?? null,
    size_bytes: result.size_bytes ?? null,
    contract: result.data,
  });
}
