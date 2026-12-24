# -*- coding: utf-8 -*-
"""测试隔离：pytest 一律连 fis_test 库，绝不碰生产 fis 索引。

背景（2026-12-24 实测事故）：test_core.py 直接以 41 根目录为 root 调 ``api.update()``，
连的是生产 fis 库，于是把 5.5 万条语料索引重建成 184 个代码/文档文件，
chunks 级联删除 → 检索从有结果变成 0 命中，且无明显报错。
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

TEST_DB = "fis_test"
# 必须在 core.db 读取配置前写入环境变量
os.environ["FIS_PG_DB"] = TEST_DB

HOST = os.environ.get("FIS_PG_HOST", "127.0.0.1")
PORT = os.environ.get("FIS_PG_PORT", "5432")
USER = os.environ.get("FIS_PG_USER", "dreambuddy")


def _psql(
    database: str, sql: str, *, file: Path | None = None, user: str | None = None
) -> subprocess.CompletedProcess:
    cmd = ["psql", "-h", HOST, "-p", PORT, "-U", user or USER, "-d", database]
    if file is not None:
        cmd += ["-q", "-f", str(file)]
    else:
        cmd += ["-tAc", sql]
    return subprocess.run(cmd, capture_output=True, text=True)


@pytest.fixture(scope="session", autouse=True)
def _isolated_database() -> None:
    """确保 fis_test 存在且 schema 就绪；库不可用则整体跳过而非污染生产库。"""
    root = Path(__file__).resolve().parent.parent
    probe = _psql("postgres", f"SELECT 1 FROM pg_database WHERE datname='{TEST_DB}'")
    if probe.returncode != 0:
        pytest.exit(f"PostgreSQL 不可用（{probe.stderr.strip()[:120]}），跳过 41 测试")
    if "1" not in probe.stdout:
        created = _psql("postgres", f"CREATE DATABASE {TEST_DB}")
        if created.returncode != 0:
            # 业务角色通常没有 CREATEDB 权限；本机 trust 认证下用超级用户兜底
            created = _psql("postgres", f"CREATE DATABASE {TEST_DB}", user="postgres")
        if created.returncode != 0:
            pytest.exit(f"无法创建测试库 {TEST_DB}: {created.stderr.strip()[:120]}")
    applied = _psql(TEST_DB, "", file=root / "config" / "schema.sql")
    if applied.returncode != 0:
        pytest.exit(f"测试库 schema 初始化失败: {applied.stderr.strip()[:160]}")
