# -*- coding: utf-8 -*-
"""逐币发布 CLI：summary 的 skipped 为 int 时不得再 len() 崩溃。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

_BASE = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location(
    "pub_cli", _BASE / "scripts" / "publish_per_token.py"
)
pub_cli = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(pub_cli)


def test_cli_accepts_int_skipped(monkeypatch, capsys):
    monkeypatch.setattr(
        pub_cli,
        "publish_per_token_with_evidence",
        lambda: {
            "published": 2,
            "skipped": 1,
            "by_reason": {"insufficient_history": 1},
            "output_path": "x.jsonl",
        },
    )
    assert pub_cli.main() == 0
    out = json.loads(capsys.readouterr().out)
    assert out["published"] == 2
    assert out["skipped"] == 1
    assert out["by_reason"] == {"insufficient_history": 1}
