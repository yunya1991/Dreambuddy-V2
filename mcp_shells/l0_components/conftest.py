"""确保本目录可作为顶层模块导入（test_http_server.py 使用 `import http_server`）。

根 pyproject 启用 `--import-mode=importlib`，不会自动把测试文件所在目录加入
sys.path；此 conftest 显式补上，使 MCP shell 契约测试可被仓库级 pytest 收集。
"""

import sys
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
