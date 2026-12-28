"""V15 重启留痕（P2）单测：启动时记录代码版本并追加审计行。

2026-12-28 事故：白天 16:40/17:00/17:06/17:09 四次 systemd 重启没有任何留痕，
事后无法判断是“改代码重启”还是“无变更重启”。
"""

import json
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (os.path.join(BASE, "scripts"), os.path.join(BASE, "core"), os.path.join(BASE, "lib")):
    if p not in sys.path:
        # 理由：14-V15 子目录非合法包名（中文编号），测试按路径导入 core/v15_trader
        sys.path.insert(0, p)  # noqa: guard-sys-path

import importlib  # noqa: E402


def _vt():
    """按 call-time 取模块实例（既有用例会 del sys.modules 重建 v15_trader）。"""
    return importlib.import_module("v15_trader")


def test_code_version_info_shape():
    info = _vt()._code_version_info()
    assert set(info) == {"sha", "branch", "dirty"}
    assert isinstance(info["sha"], str) and info["sha"]
    assert isinstance(info["branch"], str) and info["branch"]
    assert info["dirty"] in (True, False, None)


def test_append_restart_audit_writes_one_line(tmp_path):
    vt = _vt()
    p = tmp_path / "restart_audit.jsonl"
    rec = vt._append_restart_audit({"sha": "abc1234", "branch": "main", "dirty": False}, path=p)

    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
    assert len(rows) == 1
    assert rows[0]["sha"] == "abc1234"
    assert rows[0]["branch"] == "main"
    assert rows[0]["dirty"] is False
    assert rows[0]["pid"] == os.getpid()
    assert rec["ts"]


def test_append_restart_audit_bad_path_does_not_raise(tmp_path):
    vt = _vt()
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")  # 用文件当目录 → mkdir 失败
    rec = vt._append_restart_audit({"sha": "x"}, path=blocker / "sub" / "a.jsonl")
    assert rec["sha"] == "x"
