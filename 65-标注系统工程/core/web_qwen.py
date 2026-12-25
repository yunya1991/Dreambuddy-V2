"""网页千问通道适配（59 域 qwen-web-channel，常驻 chat 会话）。

为什么用网页千问当教师：蒸馏语料的价值上限 = 教师模型质量。本地 4B 实测把 98/100 事件
判成同一语义通道、方向 lift ≈ 0，它的推理链即使碰巧兑现也不该进训练集。

为什么必须用 **chat 常驻模式**（血泪教训，2026-12-25）：
- ``ask`` 模式每次调用都 `open` 一次页面 → 每条一个**新会话窗口**，旧窗口连同已键入内容作废；
- 脚本是**逐字符键入**（``bsk press`` 每字符一次进程调用），2500 字符 prompt 要 4 分钟；
- 若再叠加超时重试，等于把 4 分钟的键入白做一遍、再换一个新窗口。

所以本适配器：①起一个常驻 chat 子进程，全程同一会话；②**不重试**（失败即记录，由上层
跳过）；③prompt 必须是**单行**（chat 按行读入，多行会被拆成多条提问）且用精简规则。

已知瓶颈：逐字符键入不可绕过（``fill`` 对千问的 contenteditable 无效，实测回退），
故 prompt 长度直接等于耗时，标注侧一律用 ``build_user_prompt(..., compact=True)``。
"""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

#: 组件脚本默认位置（65/core → 仓库根 → 59 域组件）
DEFAULT_SCRIPT = (
    Path(__file__).resolve().parents[2]
    / "59-通用组件管理"
    / "components"
    / "qwen-web-channel"
    / "skill"
    / "scripts"
    / "qwen_web.py"
)

#: 网页千问只有一个浏览器会话：两批标注同时驱动会互相插入字符，产出「答案与提问不匹配」
#: 的脏预标（2026-12-25 实测：6 条预标全是同一次回答）。这里用文件锁把同一会话串行化。
LOCK_PATH = Path(
    os.environ.get("DB65_QWEN_LOCK") or (Path(tempfile.gettempdir()) / "db65-qwen-web.lock")
)


class WebQwenClient:
    """把 ``client(system, user) -> str`` 契约适配到网页千问常驻会话。"""

    def __init__(
        self,
        script: str | Path = DEFAULT_SCRIPT,
        timeout: int = 240,
        url: str | None = None,
    ):
        self.script = Path(script)
        self.timeout = timeout
        self.url = url
        if not self.script.is_file():
            raise FileNotFoundError(f"qwen-web-channel 脚本不存在: {self.script}")
        self._proc: subprocess.Popen[str] | None = None
        #: 上一条 (prompt, answer)。串写熔断用：常驻会话里组件层若锚错本轮提问，
        #: 会把上一条答案原样返回；这类「同一段答案复用于不同提问」必须丢弃而不是入库。
        self._last: tuple[str, str] | None = None
        self._lock_fh: Any = None

    # ---------------------------------------------------------------- 生命周期

    def _acquire_lock(self) -> None:
        """独占网页千问会话；抢不到直接失败，绝不与另一批并行键入。"""
        handle = LOCK_PATH.open("a+")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.seek(0)
            owner = handle.read().strip() or "未知进程"
            handle.close()
            raise RuntimeError(
                f"千问网页会话被占用（{LOCK_PATH}，持有者 pid={owner}）："
                "另一批标注正在驱动同一页面，并行会产出串写答案，本轮放弃"
            ) from None
        handle.seek(0)
        handle.truncate()
        handle.write(f"{os.getpid()}\n")
        handle.flush()
        self._lock_fh = handle

    def _start(self) -> subprocess.Popen[str]:
        if self._lock_fh is None:
            self._acquire_lock()
        command = [
            sys.executable,
            "-B",
            str(self.script),
            "chat",
            "--json",
            "--timeout",
            str(self.timeout),
        ]
        if self.url:
            command += ["--url", self.url]
        # stderr 丢弃：组件会在 stderr 打进度/警告，混进 stdout 会破坏逐行 JSON 解析
        return subprocess.Popen(  # noqa: S603 — 入参固定，无 shell
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )

    def close(self) -> None:
        proc, self._proc = self._proc, None
        lock_fh, self._lock_fh = self._lock_fh, None
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.write(":q\n")
                    proc.stdin.flush()
            except (BrokenPipeError, ValueError):
                pass
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        if lock_fh is not None:
            try:
                fcntl.flock(lock_fh, fcntl.LOCK_UN)
            finally:
                lock_fh.close()

    def __enter__(self) -> WebQwenClient:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ---------------------------------------------------------------- 调用

    @staticmethod
    def _one_line(text: str) -> str:
        """chat 模式按行读入：把换行压成空格，否则一条提问会被拆成多条。"""
        return " ".join(line.strip() for line in str(text).splitlines() if line.strip())

    def __call__(self, system: str, user: str) -> str:
        if self._proc is None or self._proc.poll() is not None:
            self._proc = self._start()
        prompt = self._one_line(f"{system}\n\n{user}")
        assert self._proc.stdin and self._proc.stdout
        self._proc.stdin.write(prompt + "\n")
        self._proc.stdin.flush()
        line = self._proc.stdout.readline()
        if not line:
            raise RuntimeError("千问会话已断开（常驻进程退出）")
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"千问返回非 JSON 行: {line[:120]!r}") from exc
        answer = str(payload.get("answer") or "").strip()
        if not answer:
            raise RuntimeError("千问返回空回复")
        if self._last is not None and answer == self._last[1] and prompt != self._last[0]:
            raise RuntimeError("千问复用了上一条回答（串写），本条丢弃")
        self._last = (prompt, answer)
        return answer
