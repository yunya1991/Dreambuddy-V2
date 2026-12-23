"""T5b 离线可测部分：清单解析、稳定性比对、落盘校验。

远端调用不做单测（依赖网络与凭据），但所有"决定成败的判定逻辑"都在这里覆盖。
"""

from __future__ import annotations

import hashlib


def test_parse_manifest_lines(pull_mod):
    text = (
        "23-x/dreambuddy_evolution/data/promotion_gate_report.json|abc123|1700000000 512\n"
        "23-x/dreambuddy_evolution/data/b.training_report.json|def456|1700000100 256\n"
    )
    parsed = pull_mod.parse_manifest(text)
    assert len(parsed) == 2
    assert parsed["23-x/dreambuddy_evolution/data/promotion_gate_report.json"] == {
        "sha256": "abc123",
        "mtime": 1700000000,
        "size": 512,
    }


def test_parse_manifest_skips_banner_and_malformed(pull_mod):
    text = (
        "██████ 登录欢迎横幅 ██████\n"
        "请扫码 https://up.yd.qcloud.com/qr/?m=1&n=abc\n"
        "garbage-line\n"
        "\n"
        "not-23-domain/file.json|abc|1 2\n"
    )
    assert pull_mod.parse_manifest(text) == {}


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


def test_store_payload_verifies_match(pull_mod, tmp_path):
    payload = b'{"ok": true}'
    meta = {
        "sha256": hashlib.sha256(payload).hexdigest(),
        "mtime": 1,
        "size": len(payload),
    }
    record = pull_mod.store_payload(payload, meta, "23-x/data/a.json", tmp_path)
    assert record["verified"] is True
    assert (tmp_path / "23-x" / "data" / "a.json").read_bytes() == payload


def test_store_payload_flags_hash_mismatch(pull_mod, tmp_path):
    payload = b'{"ok": false}'
    meta = {"sha256": "0" * 64, "mtime": 1, "size": len(payload)}
    record = pull_mod.store_payload(payload, meta, "23-x/data/a.json", tmp_path)
    assert record["verified"] is False
