"""网页千问通道适配（59 域 qwen-web-channel 的 CLI 调用封装）。

为什么用网页千问当教师：
- 蒸馏语料的价值上限 = 教师模型质量；本地 4B 实测把 98/100 事件判成同一语义通道、
  方向 lift ≈ 0，它的推理链即使「碰巧兑现」也不该进训练集。
- 网页端千问（带联网与历史会话）语义能力强得多，且复用登录态零额外额度。

为什么走 subprocess 而不是 import：跨域调用规范（B-001）禁止直接 import 别的域的
scripts；组件已声明 ``skill/scripts/qwen_web.py`` 为 entrypoint，按 CLI 契约调用。

已知坑（来自组件注释，此处做兜底）：
- 首屏弹窗/轮播会让「取回回复」偶发为空 → 空回复重试一次；
- 逐字键入，单条 30–90 秒，**不适合大批量**；100 条预计 1.5–2.5 小时。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

#: 组件脚本默认位置（相对本文件：65/core → 仓库根 → 59 域组件）
DEFAULT_SCRIPT = (
    Path(__file__).resolve().parents[2]
    / "59-通用组件管理"
    / "components"
    / "qwen-web-channel"
    / "skill"
    / "scripts"
    / "qwen_web.py"
)


class WebQwenClient:
    """把 ``client(system, user) -> str`` 契约适配到网页千问。"""

    def __init__(
        self,
        script: str | Path = DEFAULT_SCRIPT,
        timeout: int = 120,
        retries: int = 1,
        url: str | None = None,
    ):
        self.script = Path(script)
        self.timeout = timeout
        self.retries = retries
        self.url = url
        if not self.script.is_file():
            raise FileNotFoundError(f"qwen-web-channel 脚本不存在: {self.script}")

    def _ask_once(self, prompt: str) -> str:
        command = [
            sys.executable,
            "-B",
            str(self.script),
            "ask",
            prompt,
            "--json",
            "--timeout",
            str(self.timeout),
        ]
        if self.url:
            command += ["--url", self.url]
        completed = subprocess.run(  # noqa: S603 — 入参固定，无 shell
            command,
            capture_output=True,
            text=True,
            timeout=self.timeout + 90,
        )
        payload = (completed.stdout or "").strip()
        if not payload:
            return ""
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            return ""
        if isinstance(data, list) and data:
            return str(data[0].get("answer") or "").strip()
        if isinstance(data, dict):
            return str(data.get("answer") or "").strip()
        return ""

    def __call__(self, system: str, user: str) -> str:
        prompt = f"{system}\n\n{user}"
        for attempt in range(self.retries + 1):
            answer = self._ask_once(prompt)
            if answer:
                return answer
            if attempt < self.retries:
                continue
        raise RuntimeError("网页千问返回空回复（可能首屏弹窗或登录态失效）")
