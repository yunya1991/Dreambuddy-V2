"""B-001 检查器单测：tmp 迷你仓场景，覆盖判定算法与 CLI。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "checkers" / "check_cross_domain_scripts.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("check_cross_domain_scripts", MODULE_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


chk = _load_module()


def _touch(root: Path, rel: str, content: str = ""):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


def _mini_repo(root: Path):
    """11-域A 持有 scripts/memory_l4 实体；各域不同引用形式。"""
    _touch(root, "11-域A/scripts/memory_l4/trade_event.py", "X = 1\n")
    _touch(root, "18-域C/scripts/backfill.py", "Y = 1\n")
    _touch(root, "23-域D/dreambuddy_evolution/__init__.py")
    _touch(root, "23-域D/dreambuddy_evolution/scripts/entry_runner.py", "Z = 1\n")
    _touch(root, "54-域G/scripts/memory_l4/trade_event.py", "X = 2\n")
    _touch(root, "20-域H/corex/__init__.py")
    _touch(root, "20-域H/corex/_internal.py", "I = 1\n")


# ── resolve_module 单元级 ──────────────────────────────────────────
def test_cross_domain_scripts_import_flagged(tmp_path: Path):
    _mini_repo(tmp_path)
    verdict, ev = chk.resolve_module("scripts.memory_l4.trade_event", "16-域B", tmp_path)
    assert verdict == "cross"
    assert ev == ["11-域A/scripts/memory_l4/trade_event", "54-域G/scripts/memory_l4/trade_event"]


def test_same_domain_scripts_import_allowed(tmp_path: Path):
    _mini_repo(tmp_path)
    verdict, _ = chk.resolve_module("scripts.backfill", "18-域C", tmp_path)
    assert verdict == "local"


def test_home_domain_shadowing_allowed(tmp_path: Path):
    """本域也有同名模块时本域优先，不误报跨域。"""
    _mini_repo(tmp_path)
    verdict, _ = chk.resolve_module("scripts.memory_l4.trade_event", "54-域G", tmp_path)
    assert verdict == "local"


def test_own_package_scripts_import_allowed(tmp_path: Path):
    _mini_repo(tmp_path)
    verdict, _ = chk.resolve_module("dreambuddy_evolution.scripts.entry_runner", "23-域D", tmp_path)
    assert verdict == "local"


def test_cross_package_scripts_import_flagged(tmp_path: Path):
    _mini_repo(tmp_path)
    verdict, ev = chk.resolve_module(
        "dreambuddy_evolution.scripts.entry_runner", "29-域E", tmp_path
    )
    assert verdict == "cross"
    assert ev == ["23-域D/dreambuddy_evolution"]


def test_unresolvable_not_reported(tmp_path: Path):
    _mini_repo(tmp_path)
    verdict, _ = chk.resolve_module("scripts.notexist.anywhere", "41-域F", tmp_path)
    assert verdict == "unknown"


def test_internal_cross_flagged_and_same_domain_allowed(tmp_path: Path):
    _mini_repo(tmp_path)
    verdict, _ = chk.resolve_module("corex._internal", "34-域I", tmp_path)
    assert verdict == "cross"
    verdict, _ = chk.resolve_module("corex._internal", "20-域H", tmp_path)
    assert verdict == "local"


def test_irrelevant_import_ignored(tmp_path: Path):
    _mini_repo(tmp_path)
    assert chk.resolve_module("os", "16-域B", tmp_path)[0] == "irrelevant"
    assert chk.resolve_module("json.decoder", "16-域B", tmp_path)[0] == "irrelevant"


# ── check_file / scan / main 集成级 ────────────────────────────────
def test_check_file_reports_cross_with_evidence(tmp_path: Path):
    _mini_repo(tmp_path)
    f = tmp_path / "16-域B/core/exit_executor.py"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("from scripts.memory_l4.trade_event import X\n", encoding="utf-8")
    v = chk.check_file(f, tmp_path)
    assert len(v) == 1
    assert v[0]["home_domain"] == "16-域B"
    assert v[0]["module"] == "scripts.memory_l4.trade_event"
    assert v[0]["line"] == 1


def test_scan_full_mini_repo(tmp_path: Path):
    _mini_repo(tmp_path)
    _touch(
        tmp_path, "16-域B/core/exit_executor.py", "from scripts.memory_l4.trade_event import X\n"
    )
    _touch(tmp_path, "18-域C/scripts/build.py", "from scripts.backfill import Y\n")  # 同域合法
    _touch(
        tmp_path,
        "23-域D/tests/test_x.py",
        "from dreambuddy_evolution.scripts.entry_runner import Z\n",
    )  # 本域包合法
    _touch(
        tmp_path, "29-域E/app/main.py", "from dreambuddy_evolution.scripts.entry_runner import Z\n"
    )  # 跨域违规
    _touch(tmp_path, "41-域F/x.py", "from scripts.notexist.anywhere import q\n")  # unknown 不报
    v = chk.scan(tmp_path)
    assert len(v) == 2
    paths = {x["path"] for x in v}
    assert paths == {"16-域B/core/exit_executor.py", "29-域E/app/main.py"}


def test_main_report_only_exit0_and_enforce_exit1(tmp_path: Path, capsys):
    _mini_repo(tmp_path)
    _touch(
        tmp_path, "16-域B/core/exit_executor.py", "from scripts.memory_l4.trade_event import X\n"
    )
    assert chk.main(["--root", str(tmp_path)]) == 0  # report-only 恒 0
    capsys.readouterr()
    assert chk.main(["--root", str(tmp_path), "--enforce"]) == 1
    capsys.readouterr()
    assert chk.main(["--root", str(tmp_path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["rule"] == "B-001" and payload["count"] == 1


def test_main_clean_repo_enforce_exit0(tmp_path: Path):
    _mini_repo(tmp_path)
    _touch(tmp_path, "18-域C/scripts/build.py", "from scripts.backfill import Y\n")
    assert chk.main(["--root", str(tmp_path), "--enforce"]) == 0


# ── 白名单 ratchet ────────────────────────────────────────────────
def _cross_violations(*specs):
    """specs: (path, module, count)。"""
    return [
        {
            "rule": "B-001",
            "path": p,
            "module": m,
            "line": i + 1,
            "home_domain": p.split("/")[0],
            "evidence": ["x"],
            "message": "m",
        }
        for p, m, n in specs
        for i in range(n)
    ]


def test_whitelist_roundtrip(tmp_path: Path):
    wl = tmp_path / "wl.tsv"
    n = chk.write_whitelist(
        _cross_violations(("a/x.py", "scripts.m", 2), ("b/y.py", "p.scripts.q", 1)), wl
    )
    assert n == 2
    assert chk.load_whitelist(wl) == {("a/x.py", "scripts.m"): 2, ("b/y.py", "p.scripts.q"): 1}


def test_ratchet_new_import_flagged():
    v = chk.ratchet_check(_cross_violations(("a/x.py", "scripts.m", 1)), {})
    assert len(v) == 1 and v[0]["type"] == "new_import"


def test_ratchet_count_exceeded_and_decrease():
    wl = {("a/x.py", "scripts.m"): 2}
    assert (
        chk.ratchet_check(_cross_violations(("a/x.py", "scripts.m", 3)), wl)[0]["type"]
        == "count_exceeded"
    )
    assert chk.ratchet_check(_cross_violations(("a/x.py", "scripts.m", 2)), wl) == []
    assert chk.ratchet_check(_cross_violations(("a/x.py", "scripts.m", 1)), wl) == []
    assert chk.ratchet_check([], wl) == []


def test_main_write_whitelist_then_ratchet_blocks_new(tmp_path: Path):
    _mini_repo(tmp_path)
    _touch(
        tmp_path, "16-域B/core/exit_executor.py", "from scripts.memory_l4.trade_event import X\n"
    )
    wl = tmp_path / "wl.tsv"
    assert chk.main(["--root", str(tmp_path), "--write-whitelist", "--whitelist", str(wl)]) == 0
    # 收编后同存量 → ratchet 通过
    assert chk.main(["--root", str(tmp_path), "--ratchet", "--whitelist", str(wl)]) == 0
    # 新增一个跨域 import 文件 → 拦截
    _touch(
        tmp_path, "29-域E/app/main.py", "from dreambuddy_evolution.scripts.entry_runner import Z\n"
    )
    assert chk.main(["--root", str(tmp_path), "--ratchet", "--whitelist", str(wl)]) == 1


# ── pre-commit 场景：只检查指定文件 ────────────────────────────────
def test_scan_files_only_checks_given_files(tmp_path: Path):
    _mini_repo(tmp_path)
    _touch(
        tmp_path, "16-域B/core/exit_executor.py", "from scripts.memory_l4.trade_event import X\n"
    )
    _touch(
        tmp_path, "29-域E/app/main.py", "from dreambuddy_evolution.scripts.entry_runner import Z\n"
    )
    only_one = chk.scan_files([str(tmp_path / "16-域B/core/exit_executor.py")], tmp_path)
    assert len(only_one) == 1
    assert only_one[0]["path"] == "16-域B/core/exit_executor.py"


def test_scan_files_skips_non_py_and_root_files(tmp_path: Path):
    _mini_repo(tmp_path)
    _touch(tmp_path, "setup.py", "from scripts.memory_l4.trade_event import X\n")
    _touch(tmp_path, "16-域B/notes.txt", "from scripts.memory_l4 import y\n")
    assert (
        chk.scan_files([str(tmp_path / "setup.py"), str(tmp_path / "16-域B/notes.txt")], tmp_path)
        == []
    )


def test_main_paths_with_ratchet_blocks_new_file(tmp_path: Path, capsys):
    """模拟 pre-commit：传单个暂存文件，白名单外 → exit 1。"""
    _mini_repo(tmp_path)
    f = tmp_path / "16-域B/core/exit_executor.py"
    _touch(
        tmp_path, "16-域B/core/exit_executor.py", "from scripts.memory_l4.trade_event import X\n"
    )
    empty = tmp_path / "wl.tsv"
    empty.write_text("# empty\n")
    assert chk.main(["--root", str(tmp_path), "--ratchet", "--whitelist", str(empty), str(f)]) == 1
    capsys.readouterr()
    # 同文件被白名单登记后放行
    chk.main(["--root", str(tmp_path), "--write-whitelist", "--whitelist", str(empty), str(f)])
    assert chk.main(["--root", str(tmp_path), "--ratchet", "--whitelist", str(empty), str(f)]) == 0
