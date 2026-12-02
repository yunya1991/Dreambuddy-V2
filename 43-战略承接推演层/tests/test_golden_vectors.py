# -*- coding: utf-8 -*-
"""E0：黄金向量硬门禁框架（固定输入/输出，不一致阻塞合并）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from strategic_extension.golden_vectors import (  # noqa: E402
    GoldenVectorMismatch,
    assert_golden,
    canonical_hash,
    load_golden,
)

_VECTORS_PATH = Path(__file__).resolve().parent / "golden" / "vectors_40.json"


def _write_vectors(tmp_path, functions, params_version="test-v1"):
    body = {"params_version": params_version, "functions": functions}
    body["sha256"] = canonical_hash(body)
    path = tmp_path / "vectors.json"
    path.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    return path


def test_repo_vectors_file_is_loadable():
    vectors = load_golden(_VECTORS_PATH)
    assert vectors["params_version"]
    assert isinstance(vectors["functions"], dict)


def test_tampered_vectors_rejected(tmp_path):
    path = _write_vectors(tmp_path, {"f": {"params_version": "v1", "vectors": []}})
    body = json.loads(path.read_text(encoding="utf-8"))
    body["functions"]["f"]["params_version"] = "v2"
    path.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError):
        load_golden(path)


def test_golden_pass_within_tolerance(tmp_path):
    path = _write_vectors(
        tmp_path,
        {
            "quantile_map": {
                "params_version": "v1",
                "vectors": [
                    {
                        "inputs": {"x": 0.5},
                        "output": {"score": 60.0001},
                        "tolerance": 1e-3,
                    }
                ],
            }
        },
    )
    assert_golden(
        lambda x: {"score": 60.0},
        "quantile_map",
        {"x": 0.5},
        params_version="v1",
        path=path,
    )


def test_golden_mismatch_blocks(tmp_path):
    path = _write_vectors(
        tmp_path,
        {
            "quantile_map": {
                "params_version": "v1",
                "vectors": [{"inputs": {"x": 0.5}, "output": {"score": 60.0}}],
            }
        },
    )
    with pytest.raises(GoldenVectorMismatch):
        assert_golden(
            lambda x: {"score": 61.0},
            "quantile_map",
            {"x": 0.5},
            params_version="v1",
            path=path,
        )


def test_params_version_drift_blocks(tmp_path):
    path = _write_vectors(
        tmp_path,
        {
            "quantile_map": {
                "params_version": "v1",
                "vectors": [{"inputs": {"x": 0.5}, "output": {"score": 60.0}}],
            }
        },
    )
    with pytest.raises(GoldenVectorMismatch):
        assert_golden(
            lambda x: {"score": 60.0},
            "quantile_map",
            {"x": 0.5},
            params_version="v2",
            path=path,
        )
