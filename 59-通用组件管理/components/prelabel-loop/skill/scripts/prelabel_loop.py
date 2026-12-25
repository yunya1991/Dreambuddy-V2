#!/usr/bin/env python3
"""prelabel_loop — 65 标注任务的持续预标注守护（夜间无人值守）。

一轮闭环（每次唤醒循环执行，直到配额/窗口/无活可干）：
    S0 STOP 检查 + 单实例锁
    S1 增量建任务   → 65 `annotate.py gen --incremental`（只给库里没有的事件建任务）
    S2 导出待标     → 65 `annotate.py export-llm-input --skip-prelabeled --order oldest`
    S3 千问逐条标注 → 65 `calibrate.py label --backend web --import-db`（标一条回填一条）
    S4 质量门       → 跨轮重复答案 → purge + 黑名单；主体词不在标题 → 待复核
    S5 记账         → state.json（当日配额）+ LEDGER.jsonl

硬约束：
- 只调 65 的 CLI（子进程），不 import 别的域的 scripts/*_internal（护栏 B-001）；
- 不写 65 的库表结构、不碰人工/仲裁记录（purge 只允许 llm_coldstart，65 侧自己拦）；
- 千问网页会话独占：与 qwen-train-loop / 人工标同一浏览器，抢不到锁就退避重试，不硬抢；
- 日配额与夜间窗口双闸，任一用尽即退出，第二天 launchd 再唤醒（新增事件自然继续被标）。

用法：
    python3 prelabel_loop.py run                 # LaunchAgent 每日 23:00 唤醒，跑 ≤8 小时
    python3 prelabel_loop.py run --dry-run --max-runtime-min 1
    python3 prelabel_loop.py once --limit 2      # 手动跑一轮（调试链路）
    python3 prelabel_loop.py status              # 看配额/台账/黑名单/STOP/锁
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

COMP_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = COMP_DIR.parents[2]
DOMAIN65 = REPO_ROOT / "65-标注系统工程"
ANNOTATE = DOMAIN65 / "scripts" / "annotate.py"
CALIBRATE = DOMAIN65 / "scripts" / "calibrate.py"
ANNOTATION_DB = DOMAIN65 / "runtime" / "annotation.db"

RUNTIME_DIR = COMP_DIR / "runtime"
BATCH_DIR = RUNTIME_DIR / "batches"
RESULT_DIR = RUNTIME_DIR / "results"
LOG_DIR = COMP_DIR / "logs"
STATE_FILE = RUNTIME_DIR / "state.json"
LEDGER_FILE = RUNTIME_DIR / "LEDGER.jsonl"
LOCK_FILE = RUNTIME_DIR / "loop.lock"
STOP_FILE = RUNTIME_DIR / "STOP"
BLOCK_FILE = RUNTIME_DIR / "blocked.json"
ANSWER_INDEX_FILE = RUNTIME_DIR / "answer_index.json"
REVIEW_QUEUE_FILE = RUNTIME_DIR / "review_queue.jsonl"
LOG_FILE = LOG_DIR / "prelabel-loop.log"

#: 千问网页单条 4 分钟量级（实测），batch 太大会让「标一条回填一条」的体感变差
DEFAULT_BATCH = 5
#: 日配额：夜间 8h 窗口按 4min/条 实跑约 80-120 条，取保守值
DEFAULT_DAILY_QUOTA = 80
#: 无活可干时的休眠：新事件是陆续产生的，睡一会儿再看，不要空转烧 CPU
DEFAULT_IDLE_SLEEP = 1800
#: 千问被占用/超时后的退避
DEFAULT_BACKOFF = 300


# ---------------------------------------------------------------- 基础 I/O


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _today() -> str:
    return datetime.now().strftime("%Y%m%d")


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _append_jsonl(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False) + "\n")


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def log(message: str) -> None:
    line = f"[{_now()}] {message}"
    print(line, flush=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with LOG_FILE.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


class Lock:
    """单实例锁：已存活实例存在时直接放弃本次唤醒（照搬 qwen-train-loop 口径）。"""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or LOCK_FILE
        self.acquired = False

    @staticmethod
    def _alive(pid: int) -> bool:
        if pid <= 0:
            return False
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            try:
                pid = int(self.path.read_text(encoding="utf-8").strip() or "0")
            except (OSError, ValueError):
                pid = 0
            if self._alive(pid):
                return False
            self.path.write_text(str(os.getpid()), encoding="utf-8")
            self.acquired = True
            return True
        with os.fdopen(fd, "w") as handle:
            handle.write(str(os.getpid()))
        self.acquired = True
        return True

    def release(self) -> None:
        if self.acquired:
            self.path.unlink(missing_ok=True)
            self.acquired = False


# ---------------------------------------------------------------- 状态与配额


def load_state(daily_quota: int) -> dict[str, Any]:
    """当日配额台账；跨天自动归零（不删历史 run 记录，便于复盘）。"""
    state = _read_json(STATE_FILE, {}) or {}
    today = _today()
    if state.get("date") != today:
        state = {"date": today, "used": 0, "runs": [], "results_file": "", "results_offset": 0}
    state["quota"] = int(daily_quota)
    state.setdefault("used", 0)
    state.setdefault("runs", [])
    return state


def save_state(state: dict[str, Any]) -> None:
    state["last_used"] = int(state.get("used", 0))
    state["updated_at"] = _now()
    _write_json(STATE_FILE, state)


def results_file_of(state: dict[str, Any], day: str) -> Path:
    current = str(state.get("results_file") or "")
    path = Path(current) if current else RESULT_DIR / f"labeled-{day}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    state["results_file"] = str(path)
    return path


# ---------------------------------------------------------------- 65 CLI 调用


def run_cli(args: list[str], *, timeout: int) -> tuple[int, str]:
    """子进程调 65 CLI；cwd=65 域根，保证其内部相对路径（runtime/…）口径不变。"""
    cmd = [sys.executable, *args]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(DOMAIN65),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return 124, f"超时（>{timeout}s）: {' '.join(args)}"
    output = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode, output


def step_gen(remaining: int, day: str, dry_run: bool) -> dict[str, Any]:
    """增量建任务：只给库里没有的事件建任务，同日可多次追加。"""
    if remaining <= 0:
        return {"ok": True, "created": 0, "detail": "当日配额已用尽"}
    if dry_run:
        return {"ok": True, "created": 0, "detail": "dry-run 不建任务"}
    code, output = run_cli(
        [str(ANNOTATE), "gen", "--incremental", "--quota", str(remaining), "--today", day],
        timeout=600,
    )
    created = 0
    match = re.search(r"写入任务 (\d+) 条", output)
    if match:
        created = int(match.group(1))
    if code != 0:
        return {"ok": False, "created": 0, "detail": output[-500:]}
    return {"ok": True, "created": created, "detail": output[-500:]}


def step_export(batch: int, day: str, dry_run: bool) -> dict[str, Any]:
    """导出待标任务（跳过已预标，最旧优先），并剔出黑名单任务。"""
    path = BATCH_DIR / f"batch-{day}-{datetime.now().strftime('%H%M%S')}.jsonl"
    if dry_run:
        return {"ok": True, "path": None, "count": 0, "detail": "dry-run 不导出"}
    code, output = run_cli(
        [
            str(ANNOTATE),
            "export-llm-input",
            "--out",
            str(path),
            "--n",
            str(batch),
            "--skip-prelabeled",
            "--order",
            "oldest",
        ],
        timeout=300,
    )
    if code == 2:
        return {"ok": True, "path": None, "count": 0, "detail": "没有待标任务"}
    if code != 0:
        return {"ok": False, "path": None, "count": 0, "detail": output[-500:]}

    rows = _read_jsonl(path)
    blocked = set((_read_json(BLOCK_FILE, {}) or {}).keys())
    kept = [row for row in rows if str(row.get("task_id")) not in blocked]
    if len(kept) != len(rows):
        path.write_text(
            "\n".join(json.dumps(row, ensure_ascii=False) for row in kept) + "\n",
            encoding="utf-8",
        )
    if not kept:
        return {"ok": True, "path": None, "count": 0, "detail": "待标任务全在黑名单"}
    return {"ok": True, "path": path, "count": len(kept), "detail": output[-300:]}


def run_cli_stream(args: list[str], *, timeout: int, log_path: Path) -> tuple[int, str]:
    """子进程调 65 CLI，并把输出**实时**落日志（长任务必须能看见进度）。

    为什么不能像短任务那样 capture：单条网页千问要约 10 分钟，全 capture 意味着
    这 10 分钟里日志一片空白，人会以为「没在干活」；逐行透传后
    `tail -f logs/label-<day>.log` 就能看到「已回填 T-… → R-…」。
    """
    cmd = [sys.executable, *args]
    log_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    lines: list[str] = []
    with log_path.open("a", encoding="utf-8") as handle:
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(DOMAIN65),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
        except OSError as exc:
            return 127, f"启动失败: {exc}"
        assert proc.stdout is not None
        for line in proc.stdout:
            handle.write(line)
            handle.flush()
            lines.append(line)
            if time.monotonic() > deadline:
                proc.kill()
                lines.append(f"[loop] 超时（>{timeout}s），已终止子进程\n")
                break
        proc.wait()
    return proc.returncode, "".join(lines)


def step_label(path: Path, day: str, state: dict[str, Any]) -> dict[str, Any]:
    """千问网页逐条标注 + 逐条回填（标一条进一条人工裁决队列）。"""
    results = results_file_of(state, day)
    code, output = run_cli_stream(
        [
            str(CALIBRATE),
            "label",
            "--backend",
            "web",
            "--web-timeout",
            "240",
            "--input",
            str(path),
            "--out",
            str(results),
            "--import-db",
            str(ANNOTATION_DB),
            "--today",
            day,
        ],
        timeout=3600,
        log_path=LOG_DIR / f"label-{day}.log",
    )
    ok = fail = 0
    match = re.search(r"ok=(\d+) fail=(\d+)", output)
    if match:
        ok, fail = int(match.group(1)), int(match.group(2))
    occupied = "被占用" in output
    return {
        "ok": code == 0,
        "code": code,
        "labeled": ok,
        "failed": fail,
        "occupied": occupied,
        "results": results,
        "detail": output[-800:],
    }


# ---------------------------------------------------------------- 质量门


def _normalize(text: str) -> str:
    return re.sub(r"[\s，。；、,.;:：（）()【】\[\]“”\"'—\-→]+", "", text or "")


def subject_in_title(title: str, reasoning: str) -> bool:
    """推理链首段（主体+工具）必须与标题有共同片段，否则疑似答错了题。

    取 2 字滑窗重叠而不是整段包含：千问会把标题改写（「美联储降息25bp」→「美联储降息」）。
    """
    subject = re.split(r"[→，,。；;]", str(reasoning or "").strip())[0]
    subject_n, title_n = _normalize(subject), _normalize(title)
    if not subject_n or not title_n:
        return True
    if len(subject_n) < 2:
        return subject_n in title_n
    return any(subject_n[i : i + 2] in title_n for i in range(len(subject_n) - 1))


def _answer_fingerprint(row: Mapping[str, Any]) -> str:
    payload = [row.get("labels"), row.get("impact"), row.get("reasoning")]
    return hashlib.sha1(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def quality_gate(rows: list[dict[str, Any]], index: dict[str, str], titles: dict[str, str]):
    """跨轮串写 + 主体错位体检。

    返回 (duplicates, reviews, index)：
    - duplicates：与历史某条答案字字相同 → 必须删除（脏数据不能进人工裁决队列）；
    - reviews：主体词不与标题重叠 → 只挂待复核，不删（可能是合理改写，交人判）。
    """
    duplicates: list[dict[str, Any]] = []
    reviews: list[dict[str, Any]] = []
    for row in rows:
        task_id = str(row.get("task_id") or "")
        if not str(row.get("reasoning") or "").strip():
            continue
        fingerprint = _answer_fingerprint(row)
        owner = index.get(fingerprint)
        if owner and owner != task_id:
            duplicates.append({"task_id": task_id, "duplicate_of": owner})
            continue
        index[fingerprint] = task_id
        if not subject_in_title(titles.get(task_id, ""), str(row.get("reasoning"))):
            reviews.append({"task_id": task_id, "reason": "reasoning_subject_mismatch"})
    return duplicates, reviews, index


def _task_titles() -> dict[str, str]:
    """从 65 库取 task_id → 标题（质量门要知道「答的是不是这道题」）。"""
    import sqlite3

    titles: dict[str, str] = {}
    try:
        conn = sqlite3.connect(f"file:{ANNOTATION_DB}?mode=ro", uri=True)
    except sqlite3.Error:
        return titles
    try:
        for task_id, item_json in conn.execute("SELECT task_id, item_json FROM tasks"):
            try:
                titles[str(task_id)] = str(json.loads(item_json).get("text") or "")
            except ValueError:
                continue
    except sqlite3.Error:
        return titles
    finally:
        conn.close()
    return titles


def apply_gate(duplicates, reviews) -> dict[str, Any]:
    """重复答案落 65 的受控删除 + 黑名单；主体错位只排队待复核。"""
    purged: list[str] = []
    if duplicates:
        blocked = _read_json(BLOCK_FILE, {}) or {}
        for item in duplicates:
            code, output = run_cli(
                [
                    str(ANNOTATE),
                    "purge-llm",
                    "--task-id",
                    item["task_id"],
                    "--actor",
                    "prelabel-loop",
                    "--reason",
                    f"duplicate_answer：与 {item['duplicate_of']} 的标签+推理完全一致（疑似串写）",
                ],
                timeout=120,
            )
            if code == 0:
                purged.append(item["task_id"])
                blocked[item["task_id"]] = {
                    "reason": "duplicate_answer",
                    "duplicate_of": item["duplicate_of"],
                    "at": _now(),
                }
            else:
                log(f"[gate] purge 失败 {item['task_id']}: {output[-200:]}")
        _write_json(BLOCK_FILE, blocked)
        for item in duplicates:
            _append_jsonl(REVIEW_QUEUE_FILE, {**item, "gate": "duplicate_answer", "at": _now()})
    for item in reviews:
        _append_jsonl(REVIEW_QUEUE_FILE, {**item, "gate": "subject_mismatch", "at": _now()})
    return {"purged": purged, "reviews": len(reviews)}


# ---------------------------------------------------------------- 主循环


def run_iteration(
    *, batch: int, day: str, dry_run: bool, daily_quota: int = DEFAULT_DAILY_QUOTA
) -> dict[str, Any]:
    """一轮：建任务 → 导出 → 标注 → 质量门 → 记账。"""
    state = load_state(daily_quota)
    remaining = max(int(state.get("quota", daily_quota)) - int(state.get("used", 0)), 0)
    if remaining <= 0:
        return {"status": "quota_exhausted", "labeled": 0}

    # 先导出、后建任务：只有「待标缓冲」不足一批时才补建，避免每晚无条件堆任务
    # （库里已有上千条未标任务时，再按配额建 80 条只会把积压做大，不会提高产能）
    exported = step_export(min(batch, remaining), day, dry_run)
    if not exported["ok"]:
        log(f"[export] 失败：{exported['detail']}")
        return {"status": "export_failed", "labeled": 0}

    gen: dict[str, Any] = {"ok": True, "created": 0, "detail": "待标缓冲充足，本次不建任务"}
    if exported["count"] < min(batch, remaining):
        # 只补一批：增量建任务是为了让「新事件」进队列，不是给积压扩容
        gen = step_gen(min(batch, remaining), day, dry_run)
        if not gen["ok"]:
            log(f"[gen] 失败：{gen['detail']}")
            return {"status": "gen_failed", "labeled": 0, "detail": gen["detail"]}
        if gen["created"]:
            exported = step_export(min(batch, remaining), day, dry_run)

    if not exported["path"]:
        return {"status": "no_work", "labeled": 0, "gen_created": gen["created"]}

    log(
        f"[label] 批次 {exported['path'].name} 共 {exported['count']} 条（新增任务 {gen['created']}）"
    )
    labeled = step_label(exported["path"], day, state)
    if labeled["occupied"] or (not labeled["ok"] and labeled["labeled"] == 0):
        log(f"[label] 千问不可用/失败，退避：{labeled['detail'][-300:]}")
        return {"status": "backend_busy", "labeled": 0, "detail": labeled["detail"]}

    rows = _read_jsonl(results_file_of(state, day))
    offset = int(state.get("results_offset", 0))
    new_rows = rows[offset:]
    state["results_offset"] = len(rows)

    index = _read_json(ANSWER_INDEX_FILE, {}) or {}
    duplicates, reviews, index = quality_gate(new_rows, index, _task_titles())
    _write_json(ANSWER_INDEX_FILE, index)
    gate = apply_gate(duplicates, reviews)

    state["used"] = int(state.get("used", 0)) + int(labeled["labeled"])
    state["runs"].append(
        {
            "at": _now(),
            "batch": exported["path"].name,
            "labeled": labeled["labeled"],
            "failed": labeled["failed"],
            "gen_created": gen["created"],
            "purged": len(gate["purged"]),
            "reviews": gate["reviews"],
        }
    )
    save_state(state)

    record = {
        "at": _now(),
        "day": day,
        "batch": exported["path"].name,
        "labeled": labeled["labeled"],
        "failed": labeled["failed"],
        "gen_created": gen["created"],
        "purged": gate["purged"],
        "reviews": gate["reviews"],
        "used": state["used"],
        "quota": state["quota"],
    }
    if not dry_run:
        _append_jsonl(LEDGER_FILE, record)
    log(
        f"[round] 标注 {record['labeled']} 条（失败 {record['failed']}），"
        f"配额 {record['used']}/{record['quota']}，清理 {len(gate['purged'])}，待复核 {gate['reviews']}"
    )
    return {"status": "labeled", "labeled": labeled["labeled"], **record}


def cmd_run(args: argparse.Namespace) -> int:
    if STOP_FILE.exists():
        log(f"[loop] STOP 哨兵存在，跳过本次唤醒：{STOP_FILE}")
        return 0
    lock = Lock()
    if not lock.acquire():
        log("[loop] 已有实例在跑，本次唤醒退出")
        return 0
    deadline = time.monotonic() + max(args.max_runtime_min, 1) * 60
    day = _today()
    rounds = 0
    try:
        while time.monotonic() < deadline:
            if STOP_FILE.exists():
                log("[loop] 检测到 STOP，收工")
                break
            result = run_iteration(
                batch=args.batch_size,
                day=day,
                dry_run=args.dry_run,
                daily_quota=args.daily_quota,
            )
            rounds += 1
            if result["status"] == "quota_exhausted":
                log("[loop] 当日配额用尽，收工")
                break
            if result["status"] in {"backend_busy", "gen_failed", "export_failed"}:
                time.sleep(min(args.backoff, max(deadline - time.monotonic(), 1)))
                continue
            if result["status"] == "no_work":
                wait = min(args.idle_sleep, max(deadline - time.monotonic(), 1))
                log(f"[loop] 暂无新事件可标，休眠 {int(wait)}s 后再看")
                time.sleep(wait)
                continue
            time.sleep(1)
        log(f"[loop] 结束：本轮 {rounds} 个批次")
    finally:
        lock.release()
    return 0


def cmd_once(args: argparse.Namespace) -> int:
    day = _today()
    if STOP_FILE.exists() and not args.force:
        log(f"[once] STOP 哨兵存在（{STOP_FILE}），加 --force 可强制跑一轮")
        return 0
    result = run_iteration(
        batch=args.limit, day=day, dry_run=args.dry_run, daily_quota=args.daily_quota
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] in {"labeled", "no_work", "quota_exhausted"} else 1


def cmd_status(args: argparse.Namespace) -> int:
    state = _read_json(STATE_FILE, {}) or {}
    blocked = _read_json(BLOCK_FILE, {}) or {}
    reviews = _read_jsonl(REVIEW_QUEUE_FILE)
    recent = _read_jsonl(LEDGER_FILE)[-8:]
    print(
        json.dumps(
            {
                "state": state,
                "stop": STOP_FILE.exists(),
                "lock": LOCK_FILE.exists(),
                "blocked": len(blocked),
                "review_queue": len(reviews),
                "ledger_tail": recent,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="65 持续预标注守护（夜间无人值守）")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="LaunchAgent 唤醒主循环")
    run.add_argument(
        "--max-runtime-min", type=int, default=480, help="单次最长分钟数（默认 480=8h）"
    )
    run.add_argument("--batch-size", type=int, default=DEFAULT_BATCH, help="每批标注条数")
    run.add_argument(
        "--daily-quota", type=int, default=DEFAULT_DAILY_QUOTA, help="每日标注条数上限"
    )
    run.add_argument(
        "--idle-sleep", type=int, default=DEFAULT_IDLE_SLEEP, help="无新事件时休眠秒数"
    )
    run.add_argument("--backoff", type=int, default=DEFAULT_BACKOFF, help="千问不可用后的退避秒数")
    run.add_argument("--dry-run", action="store_true", help="只走流程不调 65 CLI")
    run.set_defaults(func=cmd_run)

    once = sub.add_parser("once", help="手动跑一轮（调试链路）")
    once.add_argument("--limit", type=int, default=1, help="本轮标注条数")
    once.add_argument(
        "--daily-quota", type=int, default=DEFAULT_DAILY_QUOTA, help="每日标注条数上限"
    )
    once.add_argument("--dry-run", action="store_true")
    once.add_argument("--force", action="store_true", help="忽略 STOP 哨兵")
    once.set_defaults(func=cmd_once)

    sub.add_parser("status", help="查看配额/台账/黑名单/STOP/锁").set_defaults(func=cmd_status)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
