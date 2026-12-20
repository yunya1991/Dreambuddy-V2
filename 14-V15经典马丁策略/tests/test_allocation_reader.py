"""T1.2 RED：allocation_reader 单测（SPEC §4.2 / §6 I1，AC-A1/A6/A7）。

9 条降级与口径断言；实现前必须全红。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=timezone.utc)


def _plan(**over):
    base = {
        "schema": "allocation_plan.v1",
        "as_of_quarter": "2026-Q4",
        "generated_at": (NOW - timedelta(days=1)).isoformat(),
        "saa": {"CRYPTO": 12.0, "GOLD": 12.0},
        "target": {"CRYPTO": 10.97625, "GOLD": 13.71625},
        "rel_delta": {"CRYPTO": -0.0853125, "GOLD": 0.14302083},
        "band": {"trigger_pp": 5.0, "hit": [], "status": "inside_band"},
        "direction": None,
        "prior_level": "P1",
        "acknowledged_by": None,
    }
    base.update(over)
    return base


def _write(tmp_path: Path, payload) -> Path:
    p = tmp_path / "allocation_plan.json"
    if isinstance(payload, str):
        p.write_text(payload, encoding="utf-8")
    else:
        p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return p


# ① 文件不存在
def test_missing_file(tmp_path):
    from lib.allocation_reader import read_allocation

    v = read_allocation(tmp_path / "nope.json", now=NOW)
    assert v.k_class == pytest.approx(1.0)
    assert "alloc_missing" in v.degraded


# ② JSON 损坏
def test_bad_json(tmp_path):
    from lib.allocation_reader import read_allocation

    v = read_allocation(_write(tmp_path, "{not json"), now=NOW)
    assert v.k_class == pytest.approx(1.0)
    assert "alloc_bad_json" in v.degraded


# ③ schema 不符
def test_schema_mismatch(tmp_path):
    from lib.allocation_reader import read_allocation

    v = read_allocation(_write(tmp_path, _plan(schema="allocation_plan.v0")), now=NOW)
    assert v.k_class == pytest.approx(1.0)
    assert "alloc_schema_mismatch" in v.degraded


# ④ 过期 101 天
def test_stale(tmp_path):
    from lib.allocation_reader import read_allocation

    old = (NOW - timedelta(days=101)).isoformat()
    v = read_allocation(_write(tmp_path, _plan(generated_at=old)), now=NOW, max_age_days=100)
    assert v.k_class == pytest.approx(1.0)
    assert "alloc_stale" in v.degraded


# ⑤ inside_band → 不施加（即使 rel_delta 有值）
def test_inside_band_does_not_apply(tmp_path):
    from lib.allocation_reader import read_allocation

    v = read_allocation(_write(tmp_path, _plan()), now=NOW)
    assert v.k_class == pytest.approx(1.0)
    assert v.band_status == "inside_band"
    assert v.rel_delta["CRYPTO"] == pytest.approx(-0.0853125)
    assert v.degraded == ()


# ⑥ 触发带宽 → k_class = 1 + rel_delta
def test_band_triggered_applies():
    from lib.allocation_reader import compute_k_class

    k = compute_k_class(
        rel_delta={"CRYPTO": 0.2167},
        band_status="triggered",
        band_hit=["CRYPTO"],
        class_key="CRYPTO",
    )
    assert k == pytest.approx(1.2167)


# ⑦ 上界夹紧
def test_clamp_upper():
    from lib.allocation_reader import compute_k_class

    k = compute_k_class(
        rel_delta={"CRYPTO": 0.9},
        band_status="triggered",
        band_hit=["CRYPTO"],
        class_key="CRYPTO",
    )
    assert k == pytest.approx(1.3)


def test_clamp_lower():
    from lib.allocation_reader import compute_k_class

    k = compute_k_class(
        rel_delta={"CRYPTO": -0.9},
        band_status="triggered",
        band_hit=["CRYPTO"],
        class_key="CRYPTO",
    )
    assert k == pytest.approx(0.7)


# ⑧ direction 不参与计算、不暴露
def test_direction_not_consumed(tmp_path):
    from lib.allocation_reader import read_allocation

    a = read_allocation(_write(tmp_path, _plan(direction="long")), now=NOW)
    assert a.k_class == pytest.approx(1.0)
    assert not hasattr(a, "direction"), "AllocationView 不得暴露 direction（AC-A1）"


# ⑨ 只读打开
def test_opens_read_only(tmp_path, monkeypatch):
    import builtins

    from lib.allocation_reader import read_allocation

    path = _write(tmp_path, _plan())
    seen = []
    real_open = builtins.open

    def spy(file, mode="r", *a, **kw):
        seen.append(str(mode))
        return real_open(file, mode, *a, **kw)

    monkeypatch.setattr(builtins, "open", spy)
    read_allocation(path, now=NOW)

    assert seen, "未发生任何文件读取"
    assert all(
        ("w" not in m and "a" not in m and "+" not in m) for m in seen
    ), f"出现写模式：{seen}"
