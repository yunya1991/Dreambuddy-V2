#!/usr/bin/env python3
"""千问网页端通道（bsk / 腾讯 BrowserSkill 驱动）。

为什么需要它：千问网页端编辑器只认**真实键盘事件**，JS 直接写 DOM（execCommand /
InputEvent）只会改显示、不会激活发送按钮；因此本通道用 `bsk press <单字>`（非 ASCII
字符会走 Input.insertText）逐字键入，再用 `bsk step --action click` 点发送。

关键约束（踩坑结论，勿改）：
1. bsk 的 session 只在**同一进程**内有效，因此 open/输入/发送/读取必须在一个 Python 进程里串起来；
2. 弹窗/轮播让页面持续变化，`--observation` 会频繁失效，统一改用 `--expect` 做前置校验；
3. 写 prompt 用「先 press 首字符落位光标 → 整段 `bsk fill`」：直接 fill 报 `fill_focus_lost`
   （rc=3），先落位后 2226 字/0.57s 一次写入（2026-12-26 实测），比逐字符快 1000 倍；
4. 合成 ⌘V（粘贴）在 Chromium 被视为不可信事件，rc=0 但输入框不变化，不能当主路径；
5. `sync` 默认输出增量 diff，读页面必须加 `--full`。

用法：
  python3 qwen_web.py ask "问题1" "问题2"        # 同一标签页内多轮（一次调用）
  python3 qwen_web.py ask "问题" --json
  python3 qwen_web.py chat                      # 常驻进程，逐行读 stdin 提问，:q 退出
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

DEFAULT_URL = "https://www.qianwen.com/"
DEFAULT_SCOPE = "qwen"

# bsk key spec 里空格要写成 Space
KEY_ALIASES = {" ": "Space"}

# VOM 里属于正文的行前缀
CONTENT_PREFIXES = (
    "listitem ",
    "paragraph ",
    "StaticText ",
    "strong ",
    "heading ",
    "text ",
    "blockquote ",
    "code ",
    "generic ",
    "markdown ",
    "ListMarker ",
    "math ",
)

_CJK = re.compile(r"[\u4e00-\u9fff]")


def _looks_like_prose(line: str) -> bool:
    """未知前缀的正文行：长文本回答里常被包成 generic/code 等，不认就丢片段。"""
    if len(line) < 10 or not _CJK.search(line):
        return False
    if line.startswith("button ") or "textbox" in line or "qwpcicon" in line:
        return False
    return not line.startswith(("image ", "link ", "checkbox ", "tab "))


# 页面功能按钮（短回复兜底时会误收，需排除）
BTN_BLOCK = (
    "发送消息",
    "新对话",
    "千问",
    "搜索",
    "收起侧边栏",
    "添加附件",
    "思考研究",
    "千问Go! 工作",
    "AI生视频",
    "PPT创作",
    "AI生图",
    "更多",
    "下载电脑版",
    "Token Plan",
    "立即参与",
    "关闭",
    "新分组",
    "云空间",
    "千问创作 HappyWan",
    "开启自动朗读",
    "管理定时任务",
    "新定时任务",
    "快速",
    "千问Go!",
    "Qwen-快速",
    "Qwen6278",
)

# 界面噪声（记忆面板、浏览器扩展状态条等）行首
NOISE_PREFIXES = (
    "管理记忆信息",
    "：你可以补充更多信息",
    "查看与清除已保存的记忆",
    "已完成",
    "正在",
    "用时",
)


def _strip_quotes(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return s[1:-1]
    return s


_STATUS_RE = re.compile(r"^(正在处理|正在思考|正在生成|已完成|处理中)")


_PLACEHOLDER = ("我会先理解", "正在思考", "正在分析", "正在生成", "正在联网", "马上为你", "稍等")


def _is_status_text(text: str) -> bool:
    """扩展/页面状态条（"正在处理中 · 用时8秒"）与思考占位语不是回答。"""
    flat = (text or "").strip()
    if not flat:
        return True
    if _STATUS_RE.match(flat):
        return True
    if any(marker in flat for marker in _PLACEHOLDER):
        return True
    return bool(re.fullmatch(r"用时\s*\d+\s*秒", flat))


def _is_echo(text: str, prompt: str) -> bool:
    """把提问原样回显（含附件 chip 前缀）不当作回答：说明答案区还没生成。"""
    flat = (text or "").strip()
    head = (prompt or "").strip()[:28]
    return bool(head) and head in flat


def _is_blank_chat(text: str) -> bool:
    """页面是否被重置回空对话落地页（回答已不可能再来）。

    判据要组合：落地页的能力入口「AI生视频 / PPT创作 / 千问Go!」同时出现两条以上，
    且页面没有「已完成」标记。只看单个词会误判——会话页底部也有「内容由AI生成」提示。
    """
    marks = ("AI生视频", "PPT创作", "千问Go!")
    hit = sum(1 for marker in marks if marker in (text or ""))
    return hit >= 2 and "已完成" not in (text or "")


#: 提问气泡在 VOM 里会被截断（约 250 字），长 prompt 无法整段命中；靠「与 prompt 的
#: 公共前缀」锚定本轮提问。低于此长度视为页面噪声（logo/按钮文案），不作锚点。
MIN_ANCHOR_PREFIX = 40


def _bubble_text(line: str) -> str | None:
    """取 VOM 行里 ``button "…"`` 的气泡正文（VOM 把正文内的引号转义成 ``\\"``）。"""
    marker = 'button "'
    pos = line.find(marker)
    if pos < 0:
        return None
    return line[pos + len(marker) :].replace('\\"', '"')


def _common_prefix_len(text: str, prompt: str) -> int:
    n = 0
    for left, right in zip(text, prompt, strict=False):
        if left != right:
            break
        n += 1
    return n


def _bsk_bin() -> str:
    """定位 bsk。launchd/子进程 PATH 常缺 ~/.local/bin，且 bsk 自更新会短暂替换可执行文件。"""
    return (
        os.environ.get("BSK_BIN")
        or shutil.which("bsk")
        or str(Path.home() / ".local" / "bin" / "bsk")
    )


class QwenWeb:
    def __init__(
        self,
        url: str = DEFAULT_URL,
        scope: str = DEFAULT_SCOPE,
        verbose: bool = False,
        input_mode: str = "fill",
    ):
        self.url = url
        self.scope = scope
        self.verbose = verbose
        #: 输入方式：fill（整段写入，默认，秒级）/ paste（剪贴板粘贴）/ type（逐字符）
        self.input_mode = input_mode
        self.box_ref: str | None = None
        #: 最近一次失败原因（页面重置/未拿到回答），调用方可据此落日志
        self.last_error = ""
        #: 每条提问前是否先点「新对话」（默认开：同一对话标第二条会拿不到答案正文）
        self.reset_each = True
        self.last_vom = ""
        self.last_vom_path = ""

    # ---------- bsk 基础调用 ----------
    def _bsk(self, *args: str, timeout: int = 180) -> dict:
        cmd = [_bsk_bin(), *args, "--scope", self.scope, "--json"]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except FileNotFoundError:
            # bsk 自更新会短暂替换 ~/.local/bin/bsk，重解析一次路径再试
            time.sleep(1.0)
            proc = subprocess.run(
                [_bsk_bin(), *args, "--scope", self.scope, "--json"],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        raw = (proc.stdout or "").strip()
        try:
            data = json.loads(raw or "{}")
        except json.JSONDecodeError:
            data = {"_raw": raw[-800:]}
        data["_exit"] = proc.returncode
        if self.verbose and proc.returncode != 0:
            print(
                "[bsk %s] exit=%s %s" % (args[0], proc.returncode, str(data)[:200]), file=sys.stderr
            )
        return data

    @staticmethod
    def _vom(data: dict) -> str:
        return (data.get("observation") or {}).get("text") or data.get("text") or ""

    def _sync(self) -> str:
        return self._vom(self._bsk("sync", "--full"))

    @staticmethod
    def _line(text: str, label: str) -> str:
        return next((ln.strip() for ln in text.splitlines() if label in ln), "")

    def _ref(self, text: str, label: str) -> str | None:
        match = re.search(r"@(e\d+)", self._line(text, label))
        return "@" + match.group(1) if match else None

    def _expect(self, ref: str) -> str:
        return json.dumps([{"target": ref, "field": "exists", "equals": True}])

    def _reuse(self) -> str | None:
        """复用同 scope 的现存会话（同一个窗口/标签页），可用时返回 VOM 文本。

        为什么必须先试复用：每批标注都 ``close`` + ``open``，bsk 会新开一个 Agent Window，
        跑一晚上就在桌面上堆出一排千问窗口（2026-12-26 用户实测反馈）。
        判据不只看「有输入框」——别的站点也有——还要求页面出现千问界面文案，
        避免复用到跑偏的标签页。
        """
        data = self._bsk("sync", "--full")
        if data.get("_exit") != 0:
            return None
        text = self._vom(data)
        if not self._ref(text, "textbox"):
            return None
        if not any(mark in text for mark in ("千问", "发送消息")):
            return None
        return text

    def new_chat(self) -> bool:
        """回到新对话首页：点左上角「千问」logo（同一窗口、同一标签页，不新开窗口）。

        为什么不用页面上的「新对话」按钮：`button "新对话" [ctx: 云空间 千问创作 HappyWan]`
        属于云空间/千问创作功能区（2026-12-26 用户指认），点它会把对话切走。
        点 logo 实测：tab_id 不变、url 仍是 qianwen.com、页面回到「你好，我是千问」+空输入框。
        点完要等落地页渲染完成再返回，否则后面的 fill 会落进被替换的旧编辑器。
        """
        text = self._sync()
        ref = self._ref(text, 'button "千问"')
        if not ref:
            return False
        res = self._bsk("step", "--action", "click", "--params", json.dumps({"ref": ref}))
        if res.get("_exit") != 0:
            return False
        for _ in range(12):
            time.sleep(0.5)
            landed = self._sync()
            box = self._ref(landed, "textbox")
            if box and _is_blank_chat(landed):
                self.box_ref = box
                return True
        return False

    def _send_state(self, text: str) -> dict:
        """发送按钮状态：文案有「发送消息/发送任务」两版，disabled 表示输入没被编辑器接收。"""
        label = "发送消息" if "发送消息" in text else "发送任务"
        ref = self._ref(text, label)
        line = self._line(text, label)
        return {"ref": ref, "label": label, "ok": bool(ref) and "disabled" not in (line or "")}

    # ---------- 会话操作 ----------
    def open(self) -> None:
        text = self._reuse()
        if text is None:
            print("[session] 新建千问窗口（复用不可用）", file=sys.stderr, flush=True)
            # 同 scope 上一轮可能残留未收口的 task，bsk 会拒绝新动作；先关掉残留会话
            self._bsk("close")
            data = self._bsk("open", self.url, "--timeout-ms", "30000")
            text = self._vom(data)
            self.box_ref = self._ref(text, "textbox")
            # 千问改版后首页常先停在落地页，open 时输入框还没渲染；轮询等它出现（最多 ~24s）。
            # 早前只 sync 一次就判失败，正式轮次会频繁“未找到输入框”。
            for _ in range(12):
                if self.box_ref:
                    break
                time.sleep(2)
                text = self._sync()
                self.box_ref = self._ref(text, "textbox")
        else:
            print("[session] 复用现有千问窗口（点新对话清上下文）", file=sys.stderr, flush=True)
            self.box_ref = self._ref(text, "textbox")
        if not self.box_ref:
            raise RuntimeError("未找到输入框，open 返回: %s" % str(text)[:400])

    def _focus(self) -> None:
        self._bsk(
            "step",
            "--action",
            "click",
            "--params",
            json.dumps({"ref": self.box_ref}),
            "--expect",
            self._expect(self.box_ref),
        )

    def _refresh_box(self) -> str | None:
        """重取输入框 ref：上传附件后页面会重渲染，旧 ref 会失效（表现为大量字符键入失败）。"""
        text = self._sync()
        box = self._ref(text, "textbox")
        if box:
            self.box_ref = box
        return self.box_ref

    def _clear_box(self) -> None:
        """清空输入框：fill 失败要回退逐字符键入，不先清会出现重复 prompt。"""
        if not self._refresh_box():
            return
        self._bsk("press", "Meta+A", self.box_ref, timeout=60)
        self._bsk("press", "Backspace", self.box_ref, timeout=60)

    def fill_text(self, text: str) -> bool:
        """整段写入输入框（一次 bsk fill，实测 2226 字 / 0.57 秒）。

        为什么要先按一个字符：直接 fill 会报 ``fill_focus_lost``（光标没落进 contenteditable），
        先 press 首字符把 caret 落位，fill 就能整段覆盖写入并顶替掉那个字符（2026-12-26 实测）。
        校验看 bsk 回传的 ``value_length`` 而不是 VOM 文本：长 prompt 的 VOM 会被截断，
        用文本比对会误判失败，进而回退逐字符键入（实测白烧 3 分钟）。
        """
        if not text or not self.box_ref:
            return False
        head = KEY_ALIASES.get(text[0], text[0])
        primed = (
            self._bsk(
                "press", head, self.box_ref, "--expect", self._expect(self.box_ref), timeout=60
            ).get("_exit")
            == 0
        )
        res = self._bsk(
            "step", "--action", "fill", "--params", json.dumps({"ref": self.box_ref, "value": text})
        )
        result = (res.get("action") or {}).get("result") or {}
        if res.get("_exit") == 0 and int(result.get("value_length") or 0) == len(text):
            return True
        if primed:
            # 撤掉为落位按下的那个字符，避免回退逐字符键入时出现重复首字
            self._bsk("press", "Backspace", self.box_ref, timeout=60)
        return False

    def paste_text(self, text: str) -> bool:
        """剪贴板粘贴：pbcopy 写入 → 聚焦输入框 → Meta+V，一次灌入整段 prompt。

        为什么默认走粘贴：千问的 contenteditable 不吃 ``bsk fill``（rc=3），逐字符 press
        实测约 4 字/秒，一条 2500 字 prompt 要 10 分钟；粘贴是秒级（2026-12-26 实测瓶颈）。
        校验不可省：粘贴可能落在错误焦点，不校验就会发出空消息。
        代价：会覆盖系统剪贴板文本（用户已确认可接受）。
        """
        try:
            proc = subprocess.run(["pbcopy"], input=text, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return False
        if proc.returncode != 0:
            return False
        self._focus()
        res = self._bsk(
            "press",
            "Meta+V",
            self.box_ref,
            "--expect",
            self._expect(self.box_ref),
            timeout=60,
        )
        if res.get("_exit") != 0:
            return False
        try:
            return text[:12] in self._sync()
        except Exception:
            return False

    def input_text(self, text: str) -> list[str]:
        """按 ``input_mode`` 写入 prompt，失败逐级回退，返回仍未键入的字符（空=成功）。

        默认 fill（一次整段写入，秒级，不碰系统剪贴板）；paste 需要环境允许合成 ⌘V
        （Chromium 实测丢弃，rc=0 但输入框不变），只作特定环境备用；最后才逐字符键入。
        """
        for mode in {"fill": ["fill"], "paste": ["paste", "fill"], "type": []}[self.input_mode]:
            if mode == "fill" and self.fill_text(text):
                return []
            if mode == "paste" and self.paste_text(text):
                return []
        # 回退逐字符前先清空：fill 可能已写入半段，直接追加会拼出重复 prompt
        self._clear_box()
        return self.type_text(text)

    def type_text(self, text: str) -> list[str]:
        """逐字真实键入，返回仍失败的字符列表。

        每个字符最多两次机会：失败先重新解析输入框 ref 再试。附件上传后页面重渲染会让
        旧 ref 失效，早前实现直接记失败，导致长句几乎全丢、发送按钮保持 disabled。
        """
        failed = []
        for ch in text:
            key = KEY_ALIASES.get(ch, ch)
            ok = False
            for _ in range(2):
                res = self._bsk(
                    "press", key, self.box_ref, "--expect", self._expect(self.box_ref), timeout=60
                )
                if res["_exit"] == 0:
                    ok = True
                    break
                if not self._refresh_box():
                    break
            if not ok:
                failed.append(ch)
        return failed

    def send(self) -> None:
        state = self._send_state(self._sync())
        if not state["ref"]:
            raise RuntimeError("未找到发送按钮")
        if not state["ok"]:
            raise RuntimeError("发送按钮仍为 disabled：输入未被编辑器接收")
        res = {}
        for attempt in (1, 2):
            res = self._bsk(
                "step",
                "--action",
                "click",
                "--params",
                json.dumps({"ref": state["ref"]}),
                "--expect",
                self._expect(state["ref"]),
                "--wait-timeout-ms",
                "8000",
            )
            if res.get("_exit") == 0:
                return
            # bsk 偶发 permission_denied（借页瞬间的竞态），重取 ref 再点一次即可
            print(
                "[warn] 第%d次点击发送失败：%s" % (attempt, str(res)[:160]),
                file=sys.stderr,
                flush=True,
            )
            time.sleep(1)
            state = self._send_state(self._sync())
            if not state["ref"] or not state["ok"]:
                break
        raise RuntimeError("点击发送失败: %s" % str(res)[:300])

    @staticmethod
    def _box_is_empty(line: str) -> bool:
        """输入框是否为空：VOM 对空框也会标 ``[filled]``，真值要看 ``="…"`` 里是不是占位符。"""
        pos = line.find('="')
        if pos < 0:
            return True
        value = line[pos + 2 :]
        return value.startswith("向千问提问") or value.startswith('"')

    def _wait_sent(self, prompt: str, before: int, timeout_s: float = 30.0) -> bool:
        """本轮提问是否真的落地：输入框清空 且 提问气泡比发送前多一条。

        千问偶发「发送按钮已启用但点击无效」：此时会话里仍是上一轮问答，直接进
        wait_reply 会把上一条答案当本轮答案返回（2026-12-27 实测连续串写）。
        宁可判失败，也不抽旧答案。
        """
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            text = self._sync()
            if not self._box_is_empty(self._line(text, "textbox")):
                time.sleep(1.0)
                continue
            if len(self._anchor_indexes(text, prompt)) > before:
                return True
            time.sleep(1.0)
        return False

    def wait_reply(self, prompt: str, timeout_s: int = 120, poll_s: int = 3) -> str:
        """等流式输出稳定后，从 VOM 抽取回答案文本。

        「思考研究」模式下页面会先长时间停在"正在处理中 · 用时N秒"，此时 VOM 长度不变但答案
        还没出现；早前按长度判稳会立刻收口，把状态条当成回答（调研轮候选 0 条就是这么来的）。
        现在改为按**抽取到的答案**判稳，状态文本一律视为"还没好"。

        页面被重置回空对话时要**立刻**收口：2026-12-26 实测一次页面重置后干等满 240s
        超时，白烧 4 分钟还占着千问会话；连续两次看到空对话落地页即判失败。
        """
        prev: str | None = None
        stable = 0
        blank = 0
        answer = ""
        best = ""
        text = ""
        self.last_error = ""
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            time.sleep(poll_s)
            text = self._sync()
            if _is_blank_chat(text):
                blank += 1
                if blank >= 2:
                    self.last_error = "页面被重置为空对话（未拿到回答）"
                    print("[warn] %s" % self.last_error, file=sys.stderr, flush=True)
                    break
                continue
            blank = 0
            candidate = self.extract_answer(text, prompt)
            if not candidate or _is_status_text(candidate) or _is_echo(candidate, prompt):
                prev, stable = None, 0
                continue
            # 页面未显示"已完成"且文本还很短 → 大概率仍是思考占位，继续等
            if "已完成" not in text and len(candidate) < 120:
                prev, stable = None, 0
                continue
            # 标注答案是一整段 JSON（实测 900-1100 字）：短于 80 字且不是完整对象，
            # 说明只抽到被折叠/截断的残片，接受它只会让解析失败白跑一轮（2026-12-26 实测）
            if len(candidate) < 80 and not candidate.strip().endswith("}"):
                prev, stable = None, 0
                continue
            # 长回答在"已完成"后可能被折叠成单个节点（节点名只导出前 ~250 字），
            # 折叠版会把已流式渲染出的全文覆盖掉，因此整轮保留**最长**一次抽取结果
            if len(candidate) > len(best):
                best = candidate
            if candidate == prev:
                stable += 1
                # "已完成"可能只是联网检索那一步完成，答案还在流式续写；
                # 因此有完成标记时 2 次稳定即可，否则要连续 4 次（≈12s）不再变化才收口
                if stable >= (2 if "已完成" in text else 4):
                    break
            else:
                prev, stable = candidate, 0
            answer = candidate
        self.last_vom = text
        return best or answer

    @staticmethod
    def _anchor_indexes(vom: str, prompt: str) -> list[int]:
        """本轮提问气泡所在行号：整段精确命中，或（长 prompt 被 VOM 截断时）公共前缀达标。"""
        hits: list[int] = []
        for index, line in enumerate(vom.splitlines()):
            if "textbox" in line:
                continue
            body = _bubble_text(line)
            if body is None:
                continue
            if body.startswith(prompt) or _common_prefix_len(body, prompt) >= MIN_ANCHOR_PREFIX:
                hits.append(index)
        return hits

    @staticmethod
    def extract_answer(vom: str, prompt: str) -> str:
        lines = vom.splitlines()
        hits = QwenWeb._anchor_indexes(vom, prompt)
        # 从最后一个锚点往前找「其后确实跟着答案块」的那一处：
        # ①不能直接取第一个锚点——点 logo 回首页时历史会话可能仍在页面上，
        #   第一条是上一轮的提问，取它会把上一条旧答案当本轮答案
        #   （2026-12-27 实测：连续 7 条预标全是同一条 PPI 答案）。
        # ②也不能直接取最后一个锚点——会话尾部有提问气泡的重复渲染（分支重影），
        #   其后没有答案区，取它会把答案切掉抽空（2026-12-25 实测）。
        for idx in reversed(hits):
            text = QwenWeb._extract_after(lines, idx, prompt)
            if text:
                return text
        # 锚不到（或锚点后都没有答案）就返回空交由调用方继续等，宁缺勿错。
        return ""

    @staticmethod
    def _extract_after(lines: list[str], idx: int, prompt: str) -> str:
        """抽取第 idx 行（提问气泡）之后到输入框之前的答案块。"""
        block, inline, short = [], [], []
        for raw in lines[idx + 1 :]:
            ln = raw.strip()
            if not ln or "qwpcicon" in ln or "Notifications" in ln:
                continue
            # 输入框行是回答区结束标志（其后是工具栏与页脚）
            if "textbox" in ln:
                break
            # 形如 "@e161 listitem \"...\"" 的行先剥掉 ref 前缀，只留语义前缀
            if ln.startswith("@e"):
                parts = ln.split(" ", 1)
                if len(parts) < 2:
                    continue
                ln = parts[1].strip()
            btn = re.match(r'button "([^"]{1,300})"(\s*\[ctx: (.+)\])?', ln)
            if btn:
                label = btn.group(1)
                if (
                    label not in BTN_BLOCK
                    and label != prompt
                    and not _is_status_text(label)
                    and not any(label.startswith(p) for p in NOISE_PREFIXES)
                ):
                    short.append(label)
                continue
            matched = next((p for p in CONTENT_PREFIXES if ln.startswith(p)), None)
            if not matched:
                if _looks_like_prose(ln):
                    inline.append(ln)
                continue
            content = _strip_quotes(ln[len(matched) :])
            if not content or re.fullmatch(r"[\d.\s]+", content):
                continue
            # 会话区结束标志：页脚标题 / 免责声明
            if content in ("向千问提问", "千问 - 阿里旗下全能AI助手") or content.startswith(
                "内容由AI生成"
            ):
                break
            # 记忆面板等界面噪声 / 附件 chip（"context.md"、"qtl_xxx.md < 1KB"）不算正文
            if any(content.startswith(p) for p in NOISE_PREFIXES):
                continue
            if re.fullmatch(r"[\w.\-]+\.(md|txt|pdf|csv|json|docx|xlsx)", content):
                continue
            if re.fullmatch(r".+\s*<\s*[\d.]+\s*[KMG]B", content):
                continue
            target = inline if matched in ("StaticText ", "strong ", "text ") else block
            if target and target[-1] == content:
                continue
            target.append(content)
        # 块级节点（listitem/paragraph/heading）完整度高，优先；内联碎片次之；短回复落到第一个按钮文本
        chosen = block or inline or short[:1]
        merged: list[str] = []
        for item in chosen:
            if merged and re.fullmatch(r"[，。；：、）】」”%]+", item):
                merged[-1] += item
            else:
                merged.append(item)
        return "\n".join(merged).strip()

    def attach(self, paths: list[str]) -> str:
        """把本地文件挂到当前会话（等价于点"+"上传）。

        实测口径（2026-12-23，勿改）：千问没有可直接命中的 `input[type=file]`；
        往编辑器投放文件会**先唤出自己的上传浮层**（"拖拽文件或图片到此处完成上传"，
        全屏遮罩，ESC/点遮罩都关不掉），必须再往浮层里的投放区丢一次文件，
        浮层才会收口并出现附件 chip。因此上传是「编辑器投放 → 浮层投放」两步一次成功，
        不要试图先点"+"菜单（点 上传文档 不会稳定唤出浮层，且之前打开的遮罩会把输入框挡住）。
        """
        missing = [p for p in paths if not Path(p).is_file()]
        if missing:
            raise RuntimeError("附件不存在: %r" % missing)
        for path in paths:
            name = Path(path).name
            # 第一步：投放编辑器，唤出千问自己的上传浮层
            res = self._bsk("upload", "--file", path, "--mode", "drop", self.box_ref, timeout=180)
            if res["_exit"] != 0:
                raise RuntimeError("唤醒上传浮层失败: %s" % str(res)[:200])
            time.sleep(2.0)
            text = self._sync()
            zone = self._ref(text, "拖拽文件或图片")
            if not zone:
                raise RuntimeError("上传浮层未出现（文件可能被拒收）")
            # 第二步：投放浮层投放区，成功后遮罩自动收起
            res = self._bsk("upload", "--file", path, "--mode", "drop", zone, timeout=180)
            if res["_exit"] != 0:
                raise RuntimeError("浮层投放失败: %s" % str(res)[:200])
            time.sleep(2.5)
            text = self._sync()
            if name not in text:
                raise RuntimeError("会话里看不到附件 chip：%s" % name)
        return "ok"

    def set_mode(self, name: str) -> str:
        """切模型模式：research=思考研究（会联网检索），fast=快速。

        为什么需要：默认"快速"模式不会主动检索外部资料，研究轮必须切到"思考研究"，
        否则千问只会在已有上下文里打转。
        """
        text = self._sync()
        if name == "research":
            # 千问改版：联网研究模式落在 tab “千问Go!”上；页面另有 button "思考研究"
            # 同名按钮，实测点它不会改变 tab 的 selected（无效），必须精确点 tab 形态。
            ref = None
            for label in ('tab "思考研究"', 'tab "千问Go!"', 'tab "深度思考"', 'tab "深度研究"'):
                ref = self._ref(text, label)
                if ref:
                    break
        elif name == "fast":
            ref = self._ref(text, 'tab "快速"') or self._ref(text, "快速")
        else:
            raise RuntimeError("未知模式: %s" % name)
        if not ref:
            raise RuntimeError("页面上找不到模式开关: %s" % name)
        res = self._bsk(
            "step",
            "--action",
            "click",
            "--params",
            json.dumps({"ref": ref}),
            "--wait-timeout-ms",
            "8000",
        )
        if res["_exit"] != 0:
            raise RuntimeError("切换模式失败: %s" % str(res)[:200])
        return "ok"

    def save_vom(self, text: str, tag: str = "") -> str:
        """把完整 VOM 原样落盘：长回答抽取必然有损，原文必须留证，供离线解析/人工核对。"""
        target_dir = Path(
            os.environ.get("QWEN_VOM_DIR") or (Path.home() / ".cache" / "qwen-web-channel" / "vom")
        )
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%dT%H%M%S")
            path = target_dir / f"{stamp}{('-' + tag) if tag else ''}.txt"
            path.write_text(text or "", encoding="utf-8")
            self.last_vom_path = str(path)
            return str(path)
        except OSError:
            return ""

    def ask(self, prompt: str, timeout_s: int = 120, tag: str = "") -> str:
        # 每条先回新对话首页（点左上「千问」logo，同窗口同标签页）：
        # 既避免页面上的「新对话」按钮（属云空间功能区）把对话切走，也让每条都从干净态开始。
        if self.reset_each and not self.new_chat():
            print("[warn] 未能回到新对话首页，继续当前会话", file=sys.stderr, flush=True)
        # 输入后必须校验「发送按钮已启用」才算填进去了：页面重渲染会静默吞掉 fill，
        # 灰按钮发出去只会空等超时（生产 16 分钟只标 1 条就是这条路径）。
        for attempt in (1, 2, 3):
            # 每轮都要重新取输入框 ref：发送后页面切到会话态，旧 ref 会失效
            text = self._sync()
            box = self._ref(text, "textbox")
            if not box:
                time.sleep(1)
                continue
            self.box_ref = box
            self._focus()
            failed = self.input_text(prompt)
            if failed:
                print("[warn] 以下字符未能键入: %r" % failed, file=sys.stderr)
            if self._send_state(self._sync())["ok"]:
                break
            print(
                "[warn] 第%d次输入后发送按钮仍 disabled，重取输入框再试" % attempt,
                file=sys.stderr,
                flush=True,
            )
        else:
            raise RuntimeError("输入三次后发送按钮仍为 disabled，放弃本条")
        before = len(self._anchor_indexes(self._sync(), prompt))
        self.send()
        if not self._wait_sent(prompt, before):
            self.last_error = (
                "发送后未出现本轮提问气泡（提问未真正发出），本条丢弃避免抽取上一条答案"
            )
            print("[warn] %s" % self.last_error, file=sys.stderr, flush=True)
            return ""
        answer = self.wait_reply(prompt, timeout_s=timeout_s)
        self.save_vom(self.last_vom, tag=tag)
        if not answer:
            # 页面被重置就重建会话：留着这个坏标签页，下一条只会继续串写同一个答案
            print(
                "[warn] 本条未拿到回答（%s），重建千问会话" % (self.last_error or "超时"),
                file=sys.stderr,
                flush=True,
            )
            self._bsk("close")
            self.open()
        return answer


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="千问网页端对话通道（bsk 驱动）")
    parser.add_argument(
        "action",
        choices=["ask", "chat"],
        help="ask: 一次性发送多条提问；chat: 常驻进程，从 stdin 逐条问答",
    )
    parser.add_argument("prompts", nargs="*", help="ask 模式下按顺序在同一会话内发送的提问")
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--scope", default=DEFAULT_SCOPE)
    parser.add_argument("--timeout", type=int, default=120, help="单条回复最长等待秒数")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--dump-vom", help="把最后一轮 VOM 文本落盘，便于排查抽取问题")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument(
        "--input-mode",
        choices=("fill", "paste", "type"),
        default="fill",
        help="prompt 写入方式：fill=整段写入（默认，秒级）/ paste=剪贴板 / type=逐字符",
    )
    args = parser.parse_args(argv)

    if args.action == "ask" and not args.prompts:
        parser.error("ask 模式至少需要一个提问")

    client = QwenWeb(
        url=args.url, scope=args.scope, verbose=args.verbose, input_mode=args.input_mode
    )
    client.open()

    if args.action == "chat":
        # 常驻模式：一条进程内保持同一个会话，逐行读入提问，边问边答
        print("[chat] 已进入千问会话；逐行输入提问，:q 退出", file=sys.stderr, flush=True)
        for line in sys.stdin:
            prompt = line.strip()
            if not prompt:
                continue
            if prompt in (":q", ":quit", "exit"):
                break
            if prompt.startswith(":mode "):
                # `:mode research`（联网研究）/ `:mode fast`
                try:
                    client.set_mode(prompt[len(":mode ") :].strip())
                    print("[mode] ok", file=sys.stderr, flush=True)
                except Exception as exc:
                    print("[error] mode: %s" % exc, file=sys.stderr, flush=True)
                continue
            if prompt.startswith(":attach "):
                # 常驻模式下挂附件：`:attach /abs/path/a.md [/abs/path/b.md]`
                try:
                    import shlex

                    client.attach(shlex.split(prompt[len(":attach ") :]))
                    print("[attach] ok", file=sys.stderr, flush=True)
                except Exception as exc:  # 附件失败不该终止会话
                    print("[error] attach: %s" % exc, file=sys.stderr, flush=True)
                continue
            try:
                answer = client.ask(prompt, timeout_s=args.timeout)
            except Exception as exc:  # 单轮失败不退出，便于继续追问
                print("[error] %s" % exc, file=sys.stderr, flush=True)
                continue
            if args.json:
                print(
                    json.dumps(
                        {"question": prompt, "answer": answer, "vom": client.last_vom_path},
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
            else:
                print("\n===== Q: %s" % prompt, flush=True)
                print(answer, flush=True)
        if args.dump_vom:
            with open(args.dump_vom, "w", encoding="utf-8") as fh:
                fh.write(client.last_vom)
        return 0

    results = []
    for prompt in args.prompts:
        answer = client.ask(prompt, timeout_s=args.timeout)
        results.append({"question": prompt, "answer": answer})
        if not args.json:
            print("\n===== Q: %s" % prompt)
            print(answer)
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    if args.dump_vom:
        with open(args.dump_vom, "w", encoding="utf-8") as fh:
            fh.write(client.last_vom)
    return 0


if __name__ == "__main__":
    sys.exit(main())
