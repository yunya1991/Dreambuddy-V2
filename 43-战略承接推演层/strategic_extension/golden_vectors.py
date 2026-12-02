# -*- coding: utf-8 -*-
"""黄金向量硬门禁框架（E0）。

43 移植 40 的算法函数必须通过固定输入/输出向量比对；不一致阻塞合并。
未来专属调参必须显式升 `params_version` 并更新向量，禁止未声明漂移。

向量文件：`tests/golden/vectors_40.json`
```json
{
  "params_version": "e0-2026-12-02",
  "functions": {
    "函数名": {
      "params_version": "v1",
      "vectors": [{"inputs": {...}, "output": {...}, "tolerance": 1e-9}]
    }
  },
  "sha256": "..."
}
```
`sha256` 为除该字段外整个 JSON 的规范化哈希，任何手工改动都会被检出。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, Optional

_REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_VECTORS_PATH = _REPO_ROOT / "tests" / "golden" / "vectors_40.json"


class GoldenVectorMismatch(AssertionError):
    """黄金向量不一致：阻塞合并。"""


def canonical_hash(payload: Dict[str, Any]) -> str:
    body = {k: v for k, v in payload.items() if k != "sha256"}
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def load_golden(path: Optional[Path] = None) -> Dict[str, Any]:
    """读取向量文件并校验哈希；篡改/漂移直接报错。"""
    vector_path = Path(path or DEFAULT_VECTORS_PATH)
    with open(vector_path, encoding="utf-8") as fh:
        data = json.load(fh)
    expected = data.get("sha256")
    if not expected:
        raise ValueError("golden vectors missing sha256")
    if canonical_hash(data) != expected:
        raise ValueError("golden vectors hash mismatch (file was modified without updating sha256)")
    if not isinstance(data.get("functions"), dict):
        raise ValueError("golden vectors functions must be an object")
    return data


def _approx_equal(actual: Any, expected: Any, tolerance: float) -> bool:
    if isinstance(expected, dict):
        return (
            isinstance(actual, dict)
            and set(actual) == set(expected)
            and all(_approx_equal(actual[k], expected[k], tolerance) for k in expected)
        )
    if isinstance(expected, (list, tuple)):
        return (
            isinstance(actual, (list, tuple))
            and len(actual) == len(expected)
            and all(_approx_equal(a, e, tolerance) for a, e in zip(actual, expected, strict=False))
        )
    if isinstance(expected, bool) or isinstance(actual, bool):
        return actual == expected
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        return abs(float(actual) - float(expected)) <= tolerance
    return actual == expected


def assert_golden(
    fn,
    name: str,
    inputs: Dict[str, Any],
    params_version: str,
    path: Optional[Path] = None,
) -> Any:
    """执行固定输入并与向量输出比对；任何漂移抛 GoldenVectorMismatch。"""
    vectors = load_golden(path)
    entry = vectors["functions"].get(name)
    if not entry:
        raise GoldenVectorMismatch(f"no golden vectors registered for {name!r}")
    if entry.get("params_version") != params_version:
        raise GoldenVectorMismatch(
            f"params_version drift for {name!r}: "
            f"vectors={entry.get('params_version')!r} runtime={params_version!r}"
        )

    vector = next((v for v in entry.get("vectors", []) if v.get("inputs") == inputs), None)
    if vector is None:
        raise GoldenVectorMismatch(f"no golden vector for {name!r} inputs={inputs!r}")

    output = fn(**inputs)
    tolerance = float(vector.get("tolerance", 1e-9))
    if not _approx_equal(output, vector.get("output"), tolerance):
        raise GoldenVectorMismatch(
            f"golden mismatch for {name!r}: expected={vector.get('output')!r} actual={output!r}"
        )
    return output
