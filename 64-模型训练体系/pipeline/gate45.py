"""接 45 域门禁（判定通道）。

为什么走 CLI 而不是 HTTP：
- 45 的 HTTP 面（`/submit`、`GET /{eval_id}`）只暴露评测任务生命周期，判定结论来自报告；
- 45 的 `api.cli gate` 正是同一 `core.gate` 内核的稳定入口，且**退出码即契约**（0 PASS / 2 BLOCK /
  3 INCONCLUSIVE / 4 ERROR），官方明确要求「禁止解析日志判断」；
- 子进程调用不需要 45 起服务，也不违反 C25/C26（64 不 import 应用域）。

判定权威优先级：**退出码 > 输出里的 verdict**。二者冲突视为 ERROR（fail-closed），
避免"日志/输出说 PASS、退出码说 BLOCK"时误登记。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping

BASE = Path(__file__).resolve().parents[1]
REPO_ROOT = BASE.parent

DOMAIN_DIR = "45-评测系统"
CLI_MODULE = "api.cli"

EXIT_TO_VERDICT = {0: "PASS", 2: "BLOCK", 3: "INCONCLUSIVE", 4: "ERROR"}
KNOWN_VERDICTS = ("PASS", "BLOCK", "INCONCLUSIVE")


def parse_gate_output(stdout: str) -> dict:
    """取最后一行合法 JSON；无法解析时返回 {"error": ...}。"""
    for line in reversed([item.strip() for item in stdout.splitlines() if item.strip()]):
        try:
            payload = json.loads(line)
        except ValueError:
            continue
        if isinstance(payload, dict):
            return payload
    return {"error": "无法解析 45 输出"}


def resolve_verdict(exit_code: int, payload: Mapping[str, Any]) -> tuple[str, str | None]:
    """退出码为准返回 (verdict, 冲突说明)。冲突或越界一律 ERROR（fail-closed）。"""
    by_exit = EXIT_TO_VERDICT.get(exit_code)
    declared = payload.get("verdict")
    if by_exit is None:
        return "ERROR", f"未知退出码 {exit_code}"
    if by_exit == "ERROR":
        return "ERROR", payload.get("error") or f"退出码 {exit_code}"
    if declared and declared != by_exit:
        return "ERROR", f"退出码 {exit_code}→{by_exit} 与输出 verdict={declared} 冲突"
    return by_exit, None


def run_gate(
    eval_id: str,
    *,
    repo_root: Path | str = REPO_ROOT,
    wait: bool = False,
    timeout: int = 60,
    poll_interval: float = 2.0,
    python_bin: str | None = None,
    runner=None,
) -> dict:
    """调用 45 门禁，返回 {verdict, exit_code, conflict, payload}。"""
    if not eval_id:
        raise ValueError("eval_id 不能为空")
    argv: list[str] = [
        python_bin or sys.executable,
        "-m",
        CLI_MODULE,
        "gate",
        "--eval-id",
        eval_id,
    ]
    if wait:
        argv += ["--wait", "--timeout", str(timeout), "--poll-interval", str(poll_interval)]

    proc = (runner or subprocess.run)(
        argv,
        cwd=str(Path(repo_root) / DOMAIN_DIR),
        capture_output=True,
        text=True,
        timeout=timeout + 30,
    )
    payload = parse_gate_output(proc.stdout or "")
    verdict, conflict = resolve_verdict(proc.returncode, payload)
    return {
        "eval_id": eval_id,
        "verdict": verdict,
        "exit_code": proc.returncode,
        "conflict": conflict,
        "payload": payload,
    }


def gate_verdict_only(result: Mapping[str, Any]) -> str:
    return str(result.get("verdict", "ERROR"))
