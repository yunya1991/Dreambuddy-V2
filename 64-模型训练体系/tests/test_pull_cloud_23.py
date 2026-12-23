"""T5b 离线可测部分：清单解析、稳定性比对、本地校验。

远端调用不做单测（依赖网络与凭据），但所有"决定成败的判定逻辑"都在这里覆盖。
"""

from __future__ import annotations

import hashlib
from pathlib import Path


def test_parse_manifest_lines(pull_mod):
    text = (
        "23-x/dreambuddy_evolution/data/promotion_gate_report.json|abc123|1700000000 512\n"
        "\n"
        "23-x/dreambuddy_evolution/data/b.training_report.json|def456|1700000100 256\n"
    )
    parsed = pull_mod.parse_manifest(text)
    assert len(parsed) == 2
    assert parsed["23-x/dreambuddy_evolution/data/promotion_gate_report.json"] == {
        "sha256": "abc123",
        "mtime": 1700000000,
        "size": 512,
    }


def test_parse_manifest_skips_malformed(pull_mod):
    assert pull_mod.parse_manifest("garbage-line\n\n") == {}


def test_diff_manifests_detects_change(pull_mod):
    before = {"a": {"sha256": "1", "mtime": 1, "size": 1}}
    after = {"a": {"sha256": "2", "mtime": 2, "size": 1}}
    result = pull_mod.diff_manifests(before, after)
    assert result["stable"] is False
    assert result["changed"] == ["a"]


def test_diff_manifests_detects_added_and_removed(pull_mod):
    before = {"a": {"sha256": "1", "mtime": 1, "size": 1}}
    after = {"b": {"sha256": "1", "mtime": 1, "size": 1}}
    result = pull_mod.diff_manifests(before, after)
    assert result["stable"] is False
    assert result["added"] == ["b"] and result["removed"] == ["a"]


def test_diff_manifests_stable(pull_mod):
    same = {"a": {"sha256": "1", "mtime": 1, "size": 1}}
    assert pull_mod.diff_manifests(same, dict(same))["stable"] is True


def test_fetch_files_verifies_hash(pull_mod, tmp_path, monkeypatch):
    """用本地 cp 冒充 scp，验证"本地 hash 与远端清单不一致即 verified=False"。"""
    source = tmp_path / "remote.json"
    source.write_text('{"ok": true}', encoding="utf-8")
    real_sha = hashlib.sha256(source.read_bytes()).hexdigest()

    def fake_run(args, **kwargs):
        class Result:
            returncode = 0
            stderr = ""

        Path(args[-1]).write_bytes(source.read_bytes())
        return Result()

    monkeypatch.setattr(pull_mod.subprocess, "run", fake_run)
    manifest = {
        "23-x/data/a.json": {"sha256": real_sha, "mtime": 1, "size": 11},
        "23-x/data/b.json": {"sha256": "0" * 64, "mtime": 1, "size": 11},
    }
    records = pull_mod.fetch_files("host", "/root", manifest, tmp_path / "local")

    first, second = records
    assert first["verified"] is True
    assert second["verified"] is False
