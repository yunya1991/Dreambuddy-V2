import * as fs from "fs";
import * as path from "path";
import { systemDir } from "./runtime-paths";

/**
 * 62-周期理论研究 理论契约只读数据层
 *
 * 红线约束（SPEC-62 §二 / §4.3）：
 * - 只读消费 `theory_contract.v1.json`，前端不做任何口径改写、不重算相位
 * - 契约缺失 / 解析失败 → fail-open：不展示任何推断内容，也不阻塞页面
 * - 契约只增不改，版本与 reviewed_by 由 62 域人工维护
 */

export const THEORY_DOMAIN_DIR = systemDir("62-周期理论研究");

/** 只读白名单（禁止路径穿越 / 任意文件读取） */
const THEORY_FILES = ["theory_contract.v1.json"] as const;

export const THEORY_CONTRACT_FILE = "theory_contract.v1.json";

export const THEORY_DISCLAIMER =
  "理论口径来源，不含任何方向判断；仅展示，不产方向票";

export interface TheoryContractReadResult {
  ok: boolean;
  data?: unknown;
  error?: string;
  file: string;
  size_bytes?: number;
  modified_at?: string;
}

/** 只读读取理论契约（fail-open：任何异常只返回 ok=false） */
export function readTheoryContract(): TheoryContractReadResult {
  const fileName = THEORY_CONTRACT_FILE;
  if (!THEORY_FILES.includes(fileName as (typeof THEORY_FILES)[number])) {
    return { ok: false, error: "file not in theory contract whitelist", file: fileName };
  }
  const filePath = path.resolve(THEORY_DOMAIN_DIR, fileName);
  const root = path.resolve(THEORY_DOMAIN_DIR);
  if (!filePath.startsWith(root + path.sep)) {
    return { ok: false, error: "path traversal rejected", file: fileName };
  }
  try {
    if (!fs.existsSync(filePath)) {
      return { ok: false, error: "contract not found", file: fileName };
    }
    const content = fs.readFileSync(filePath, "utf-8");
    const stat = fs.statSync(filePath);
    return {
      ok: true,
      data: JSON.parse(content),
      file: fileName,
      size_bytes: stat.size,
      modified_at: stat.mtime.toISOString(),
    };
  } catch (err) {
    return {
      ok: false,
      error: `failed to read ${fileName}: ${err instanceof Error ? err.message : String(err)}`,
      file: fileName,
    };
  }
}
