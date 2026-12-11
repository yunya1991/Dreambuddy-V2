"""61 B-003 规则单测：no_sys_path_insert。

用 importlib 按文件路径加载被测模块（不依赖包结构，也避免测试自身 sys.path.insert）。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

RULES_DIR = Path(__file__).resolve().parents[1]
MODULE_PATH = RULES_DIR / "no_sys_path_insert.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("no_sys_path_insert", MODULE_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rule = _load_module()


# ── check_text 单元级 ──────────────────────────────────────────────
def test_detects_sys_path_insert_call():
    src = "import sys\nsys.path.insert(0, '/x')\n"
    v = rule.check_text(src, filename="f.py")
    assert len(v) == 1
    assert v[0]["line"] == 2
    assert v[0]["rule"] == "B-003"


def test_clean_file_no_violation():
    src = "import os\nprint('hello')\n"
    assert rule.check_text(src, filename="f.py") == []


def test_same_line_noqa_exempts():
    src = "import sys\nsys.path.insert(0, '/x')  # noqa: guard-sys-path\n"
    assert rule.check_text(src, filename="f.py") == []


def test_multiline_call_noqa_on_end_line_exempts():
    src = "import sys\n" "sys.path.insert(\n" "    0, '/x'\n" ")  # noqa: guard-sys-path\n"
    assert rule.check_text(src, filename="f.py") == []


def test_multiline_call_without_noqa_flagged():
    src = "import sys\nsys.path.insert(\n    0, '/x'\n)\n"
    v = rule.check_text(src, filename="f.py")
    assert len(v) == 1


def test_sys_path_append_not_flagged():
    """B-003 仅约束 insert，append 不在范围。"""
    src = "import sys\nsys.path.append('/x')\n"
    assert rule.check_text(src, filename="f.py") == []


def test_other_insert_not_flagged():
    """非 sys.path 的 .insert 调用不触发（如 list.insert）。"""
    src = "a = [1, 2]\na.insert(0, 0)\n"
    assert rule.check_text(src, filename="f.py") == []


def test_syntax_error_returns_empty_no_crash():
    src = "def broken(:\n"
    assert rule.check_text(src, filename="f.py") == []


def test_unrelated_noqa_tag_does_not_exempt():
    src = "import sys\nsys.path.insert(0, '/x')  # noqa: E501 line too long\n"
    v = rule.check_text(src, filename="f.py")
    assert len(v) == 1


# ── scan_path 集成级 ───────────────────────────────────────────────
def test_scan_path_mixed_dir(tmp_path: Path):
    bad = tmp_path / "bad.py"
    bad.write_text("import sys\nsys.path.insert(0, '/x')\n")
    good = tmp_path / "good.py"
    good.write_text("x = 1\n")
    exempt = tmp_path / "exempt.py"
    exempt.write_text("import sys\nsys.path.insert(0, '/x')  # noqa: guard-sys-path\n")
    (tmp_path / "not_py.txt").write_text("sys.path.insert(0, '/x')\n")

    v = rule.scan_path(tmp_path)
    paths = {x["path"] for x in v}
    # 仅 bad 被命中；good/exempt/.txt 不命中
    assert any("bad.py" in p for p in paths)
    assert not any("good.py" in p for p in paths)
    assert not any("exempt.py" in p for p in paths)
    assert not any(".txt" in p for p in paths)
    assert len(v) == 1


def test_main_exit_code_violation(tmp_path: Path, capsys):
    bad = tmp_path / "bad.py"
    bad.write_text("import sys\nsys.path.insert(0, '/x')\n")
    rc = rule.main([str(bad)])
    assert rc == 1


def test_main_exit_code_clean(tmp_path: Path):
    good = tmp_path / "good.py"
    good.write_text("x = 1\n")
    rc = rule.main([str(good)])
    assert rc == 0


def test_main_json_output(tmp_path: Path, capsys):
    import json as _json

    bad = tmp_path / "bad.py"
    bad.write_text("import sys\nsys.path.insert(0, '/x')\n")
    rc = rule.main(["--json", str(bad)])
    assert rc == 1
    captured = capsys.readouterr()
    payload = _json.loads(captured.out)
    assert payload["rule"] == "B-003"
    assert payload["count"] == 1


# ── C10 同构白名单 ratchet ─────────────────────────────────────────
def _violations(*specs):
    """specs: (path, count) → 违规列表（模拟 scan 输出）。"""
    return [
        {"rule": "B-003", "path": p, "line": i + 1, "message": "m"}
        for p, n in specs
        for i in range(n)
    ]


def test_write_and_load_whitelist_roundtrip(tmp_path: Path):
    wl = tmp_path / "wl.tsv"
    n = rule.write_whitelist(_violations(("a.py", 2), ("b.py", 1)), wl)
    assert n == 2
    loaded = rule.load_whitelist(wl)
    assert loaded == {"a.py": 2, "b.py": 1}


def test_load_whitelist_missing_file_returns_empty(tmp_path: Path):
    assert rule.load_whitelist(tmp_path / "nope.tsv") == {}


def test_ratchet_new_file_flagged():
    v = rule.ratchet_check(_violations(("new.py", 1)), {"old.py": 3})
    assert len(v) == 1 and v[0]["type"] == "new_file" and v[0]["path"] == "new.py"


def test_ratchet_count_exceeded_flagged():
    v = rule.ratchet_check(_violations(("a.py", 3)), {"a.py": 2})
    assert len(v) == 1 and v[0]["type"] == "count_exceeded"
    assert v[0]["count"] == 3 and v[0]["allowed"] == 2


def test_ratchet_equal_and_decrease_allowed():
    assert rule.ratchet_check(_violations(("a.py", 2)), {"a.py": 2}) == []
    assert rule.ratchet_check(_violations(("a.py", 1)), {"a.py": 2}) == []
    # 白名单内文件已收编（当前 0 违规）→ 通过
    assert rule.ratchet_check([], {"a.py": 2}) == []


def test_ratchet_noqa_not_counted(tmp_path: Path):
    """noqa 豁免行被 check_text 扣除后，ratchet 不应计为新增。"""
    f = tmp_path / "e.py"
    f.write_text("import sys\nsys.path.insert(0, '/x')  # noqa: guard-sys-path\n")
    violations = rule.scan_path(tmp_path)
    assert rule.ratchet_check(violations, {}) == []


def test_main_write_whitelist_then_ratchet_pass(tmp_path: Path):
    bad = tmp_path / "bad.py"
    bad.write_text("import sys\nsys.path.insert(0, '/x')\n")
    wl = tmp_path / "wl.tsv"
    assert rule.main(["--write-whitelist", "--whitelist", str(wl), str(bad)]) == 0
    assert rule.main(["--ratchet", "--whitelist", str(wl), str(bad)]) == 0


def test_main_ratchet_blocks_new_file(tmp_path: Path):
    bad = tmp_path / "bad.py"
    bad.write_text("import sys\nsys.path.insert(0, '/x')\n")
    empty_wl = tmp_path / "wl.tsv"
    empty_wl.write_text("# empty\n")
    assert rule.main(["--ratchet", "--whitelist", str(empty_wl), str(bad)]) == 1


def test_main_ratchet_blocks_growth_after_baseline(tmp_path: Path):
    """收编后同文件新增 insert → 超量拦截。"""
    bad = tmp_path / "bad.py"
    bad.write_text("import sys\nsys.path.insert(0, '/x')\n")
    wl = tmp_path / "wl.tsv"
    rule.main(["--write-whitelist", "--whitelist", str(wl), str(bad)])
    bad.write_text("import sys\nsys.path.insert(0, '/x')\nsys.path.insert(0, '/y')\n")
    assert rule.main(["--ratchet", "--whitelist", str(wl), str(bad)]) == 1
