"""网页千问通道回归：抽答案必须锚定「本轮提问」，且同一条答案不得复用于不同提问。

事故（2026-12-25）：calib.db 里 6 条预标 reasoning 全是第一条（MakerDAO）的答案。
根因：提问气泡还没渲染出来时，``extract_answer`` 兜底 ``idx=0`` 从会话顶部抽取，
把上一轮的答案当成这一轮的答案返回；``wait_reply`` 又因页面仍显示上一条「已完成」
误判为已收口。
"""

from __future__ import annotations

import importlib.util
import io
import json
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parents[1]
ROOT = BASE.parent
CHANNEL = (
    ROOT
    / "59-通用组件管理"
    / "components"
    / "qwen-web-channel"
    / "skill"
    / "scripts"
    / "qwen_web.py"
)


def _load(module_name: str, path: Path):
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def qwen_web():
    return _load("db65_qwen_web_channel", CHANNEL)


@pytest.fixture(scope="module")
def web_qwen_mod():
    return _load("db65_web_qwen", BASE / "core" / "web_qwen.py")


def _vom(*lines: str) -> str:
    return "\n".join(lines)


# ---------------------------------------------------------------- 组件层：锚定本轮提问


def test_extract_answer_without_current_prompt_returns_empty(qwen_web):
    """页面只有上一轮问答时，本轮提问锚不到 → 必须返回空（宁可等，不许串写）。"""
    vom = _vom(
        '@e1 button "事件标题：第一条新闻"',
        '@e2 listitem "第一条答案"',
        '@e3 textbox "向千问提问"',
    )
    assert qwen_web.QwenWeb.extract_answer(vom, "事件标题：第二条新闻") == ""


def test_extract_answer_anchors_latest_prompt(qwen_web):
    vom = _vom(
        '@e1 button "事件标题：第一条新闻"',
        '@e2 listitem "第一条答案"',
        '@e3 button "事件标题：第二条新闻"',
        '@e4 listitem "第二条答案"',
        '@e5 textbox "向千问提问"',
    )
    assert qwen_web.QwenWeb.extract_answer(vom, "事件标题：第二条新闻") == "第二条答案"


def test_extract_answer_falls_back_to_prompt_prefix(qwen_web):
    """气泡标签被页面截断时，用前 12 字定位，仍取该提问之后的答案。"""
    vom = _vom(
        '@e1 button "事件标题：第一条新闻（2024-12-19）"',
        '@e2 listitem "第一条答案"',
        '@e3 button "事件标题：第三条新闻的完整长标题被页面截断"',
        '@e4 listitem "第三条答案"',
        '@e5 textbox "向千问提问"',
    )
    assert qwen_web.QwenWeb.extract_answer(vom, "事件标题：第三条新闻的完整长标题") == "第三条答案"


# ---------------------------------------------------------------- 适配层：串写熔断


class _FakeProc:
    """假常驻会话：按顺序吐出预置 answer，模拟组件逐行 JSON 协议。"""

    def __init__(self, answers: list[str]):
        self.stdin = io.StringIO()
        self.stdout = io.StringIO(
            "".join(json.dumps({"answer": item}, ensure_ascii=False) + "\n" for item in answers)
        )

    def poll(self):
        return None


def test_client_rejects_reused_answer(web_qwen_mod):
    client = web_qwen_mod.WebQwenClient(script=CHANNEL)
    client._proc = _FakeProc(["同一段答案", "同一段答案"])
    assert client("系统", "提问一") == "同一段答案"
    with pytest.raises(RuntimeError, match="串写"):
        client("系统", "提问二")


def test_client_accepts_distinct_answers(web_qwen_mod):
    client = web_qwen_mod.WebQwenClient(script=CHANNEL)
    client._proc = _FakeProc(["答案一", "答案二"])
    assert client("系统", "提问一") == "答案一"
    assert client("系统", "提问二") == "答案二"


# ---------------------------------------------------------------- 会话排他锁


def test_lock_blocks_second_batch(web_qwen_mod, tmp_path, monkeypatch):
    """同一浏览器会话只能有一批在跑：第二批必须快速失败，而不是并行键入串写。"""
    monkeypatch.setattr(web_qwen_mod, "LOCK_PATH", tmp_path / "qwen.lock")
    first = web_qwen_mod.WebQwenClient(script=CHANNEL)
    second = web_qwen_mod.WebQwenClient(script=CHANNEL)
    first._acquire_lock()
    with pytest.raises(RuntimeError, match="被占用"):
        second._start()
    first.close()
    second._acquire_lock()  # 释放后可被下一批拿走
    second.close()
