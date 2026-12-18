#!/usr/bin/env node
/**
 * ESLint ratchet（只降不升）——《五层工程护栏体系》v1.1 §6 P0③。
 *
 * 现状：存量 583 个 error，直接判红会让 CI 永久红（违反"地基未绿前禁止 blocking"）。
 * 因此以 ratchet 方式接入：当前 error 数 > 基线 → exit 1（新增违规阻断）；
 * <= 基线 → 通过，下降时提示下调基线。
 */
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const baseline = JSON.parse(readFileSync(resolve(root, "eslint-baseline.json"), "utf8"));

let raw = "";
try {
  raw = execFileSync("npx", ["eslint", ".", "--ext", ".ts,.tsx", "-f", "json"], {
    cwd: root,
    encoding: "utf8",
    maxBuffer: 64 * 1024 * 1024,
    stdio: ["ignore", "pipe", "ignore"],
  });
} catch (err) {
  // eslint 有 error 时退出码非 0，但 stdout 仍是合法 JSON
  raw = err.stdout || "";
}

if (!raw.trim()) {
  console.error("ESLint ratchet: 无法获取 eslint JSON 输出");
  process.exit(1);
}

const results = JSON.parse(raw);
const errors = results.reduce((n, r) => n + (r.errorCount || 0), 0);

if (errors > baseline.errors) {
  console.error(
    `❌ ESLint ratchet 失败：当前 ${errors} 个 error > 基线 ${baseline.errors}（新增 ${errors - baseline.errors}）。`,
  );
  console.error("修复新增违规，或若不慎误改，请说明理由后再更新基线。");
  process.exit(1);
}

if (errors < baseline.errors) {
  console.log(
    `✅ ESLint ratchet 通过：${errors} < 基线 ${baseline.errors}。可将 eslint-baseline.json 下调至 ${errors}。`,
  );
} else {
  console.log(`✅ ESLint ratchet 通过：${errors} = 基线 ${baseline.errors}。`);
}
