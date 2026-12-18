"""
项目级 pytest 配置 - 统一测试框架入口
支持多子系统测试发现和运行
"""

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).parent

SUBMODULES = [
    "14-V15经典马丁策略",
    "13-通用风控模块",
    "12-三屏趋势系统",
    "11-易经推理系统",
    "10-经典指标系统",  # 根 collect 需要 classic_pipeline 可导入
    "19-数据访问层",  # DAL 统一数据访问层（P0 新加入，便于全局 pytest 发现 import dreambuddy_dal）
]

for submodule in SUBMODULES:
    submodule_path = ROOT_DIR / submodule
    if submodule_path.exists():
        lib_path = submodule_path / "lib"
        core_path = submodule_path / "core"
        if lib_path.exists():
            sys.path.insert(0, str(lib_path))
        if core_path.exists():
            sys.path.insert(0, str(core_path))
        sys.path.insert(0, str(submodule_path))


_last_core_top = None


def _isolate_core_package(node_path) -> None:
    """在导入某个子模块的测试前，把该模块根目录置顶，并在切换子模块时清空 `core` 缓存。

    12/13/14 三个子模块各有顶层 `core` 包；单进程收集时 `sys.modules` 缓存会让
    后收集者复用先收集者的 `core`（P0-地基：根 collect 23 错之一）。

    关键：只在"当前子模块切换"时清空一次，不能在每个收集节点都清空——否则同一
    进程内 `core` 会被反复重新导入，导致 `isinstance` 跨模块身份校验失败
    （如 32-对抗性辩论Bot 的 5 条 isinstance 断言）。
    """
    global _last_core_top
    try:
        rel = Path(node_path).resolve().relative_to(ROOT_DIR)
    except (ValueError, OSError):
        return
    if not rel.parts:
        return
    top = ROOT_DIR / rel.parts[0]
    if not (top / "core").is_dir():
        return
    top_str = str(top)
    if top_str in sys.path:
        sys.path.remove(top_str)
    sys.path.insert(0, top_str)
    if _last_core_top != top.name:
        for name in [m for m in sys.modules if m == "core" or m.startswith("core.")]:
            del sys.modules[name]
        _last_core_top = top.name


def pytest_collectstart(collector):
    path = getattr(collector, "path", None)
    if path is not None:
        _isolate_core_package(path)


def pytest_configure(config):
    """pytest 配置钩子 - 注册自定义标记"""
    config.addinivalue_line(
        "markers", "slow: marks tests as slow (deselect with '-m \"not slow\"')"
    )
    config.addinivalue_line("markers", "integration: marks tests as integration tests")
    config.addinivalue_line("markers", "e2e: marks tests as end-to-end tests")
    config.addinivalue_line("markers", "stress: marks tests as stress tests")
