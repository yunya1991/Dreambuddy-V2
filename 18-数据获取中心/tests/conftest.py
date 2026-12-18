"""18 域测试会话隔离。

运行时状态（prediction watchlist、占位 DB 等）属于本机采集产物，不得注入用例断言：
- `PREDICTION_WATCHLIST_PATH` 默认指向真实 runtime 文件（本机 2026-12-09 已写入 6 个市场），
  会让“显式 watchlist / 空 watchlist”用例拿到额外 id，造成与环境相关的假红。
  这里统一指向不存在的临时文件；需要验证 watchlist 行为的用例自行 monkeypatch 覆盖。
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _isolate_prediction_watchlist(monkeypatch, tmp_path_factory):
    path = tmp_path_factory.mktemp("prediction_watchlist") / "prediction_watchlist.json"
    monkeypatch.setenv("PREDICTION_WATCHLIST_PATH", str(path))
