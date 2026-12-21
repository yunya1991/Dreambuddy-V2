"""40 域资产宇宙导出产物（config/asset_universe.json）的契约测试。

产物是 14 域动态币池的唯一跨域输入（B-001 不允许 14 域 import 本域 Python），
因此这里锁死：schema、字段一致性、与源码的漂移检测。
"""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARTIFACT = ROOT / "config" / "asset_universe.json"
SCRIPT = ROOT / "scripts" / "export_asset_universe.py"


def _load() -> dict:
    return json.loads(ARTIFACT.read_text(encoding="utf-8"))


def test_artifact_exists_and_schema():
    assert ARTIFACT.exists(), "缺少 config/asset_universe.json，先跑 export_asset_universe.py"
    data = _load()
    assert data["schema"] == "asset_universe.v1"
    assert data["source"].endswith("asset_classes.py")
    assert len(data["source_sha256"]) == 64


def test_member_counts_match_members():
    data = _load()
    for name, entry in data["classes"].items():
        members = entry.get("members")
        if isinstance(members, list):
            assert data["member_counts"][name] == len(members), f"{name} 计数与 members 不一致"


def test_crypto_members_cover_v15_pool():
    """V15 交易池的每个币都必须在 40 域 crypto.members 内（越界即失去研究覆盖）。"""
    members = set(_load()["classes"]["crypto"]["members"])
    for symbol in ("BTC", "ETH", "SOL", "LINK", "HYPE", "UNI", "ZEC", "AVAX", "ADA"):
        assert symbol in members, f"{symbol} 不在 40 域 crypto.members"


def test_crypto_layers_are_subset_of_members():
    crypto = _load()["classes"]["crypto"]
    members = set(crypto["members"])
    for layer, coins in crypto["layers"].items():
        for coin in coins:
            assert coin in members, f"{layer} 的 {coin} 不在 members"


def test_check_mode_reports_fresh_artifact():
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--check"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, f"产物与源码漂移: {result.stdout}{result.stderr}"
