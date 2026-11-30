"""G-07 vol_state 证据（IV/RV/VRP/期限结构）单元测试。

口径（RESEARCH-统计镜像 §3 / 波动联动 §7）：
    * 证据包新增 per-class ``vol_state``，字段齐全：rv / iv / vrp / term_structure；
    * RV 走 54 D-A06（价格序列），IV/期限结构由可选 ``vol_loader`` 提供；
    * 任一字段缺失 → ``degraded=True`` 并标 missing，但**不阻塞**证据包构建；
    * as_of ≤ 事件时点，禁止未来数据；loader/runner 异常 FAIL-OPEN。

本文件为 RED 阶段：字段/接线不存在时全部测试应失败。
"""

from __future__ import annotations  # noqa: I001

import math
from datetime import datetime, timedelta, timezone

AS_OF = datetime(2026, 11, 30, 5, 0, tzinfo=timezone.utc)
NOW = datetime(2026, 11, 30, 6, 0, tzinfo=timezone.utc)


def _mod():
    import event_driven.event_evidence_pack as m

    return m


def _series(n: int = 320, start: float = 100.0) -> tuple[list[str], list[float]]:
    dates = [(AS_OF - timedelta(days=n - 1 - i)).strftime("%Y-%m-%d") for i in range(n)]
    values = [start * math.exp(0.01 * math.sin(i / 7.0)) for i in range(n)]
    return dates, values


def _loader(series):
    def load(symbol: str, as_of):
        return series.get(symbol.upper())

    return load


def _envelope(cap: str, block: dict, *, status: str = "good", sample_n: int = 300) -> dict:
    return {
        "ok": status != "empty",
        "capability": cap,
        "intent": "x",
        "answer": "ok",
        "data": {"capabilities": {cap: block}, "as_of": None},
        "quality": {
            "status": status,
            "sample_n": sample_n,
            "is_stale": False,
            "degraded_reason": None if status == "good" else status,
        },
    }


def _runner(rv: float | None = 0.42):
    def run(cap: str, kw):
        if cap == "D-A06":
            block = {"volatility": rv} if rv is not None else {}
            return _envelope(cap, block, status="good" if rv is not None else "empty")
        # 其他能力给一个通用标量，保证证据包可构建
        return _envelope(cap, {"car": 0.1, "scale": 1.0, "zscore": 0.2, "percentile": 0.5})

    return run


def _pack(**kwargs):
    return _mod().build_evidence_pack(
        "evt-vol",
        "monetary_policy",
        "easing",
        {"crypto_l1l2": 2},
        as_of=AS_OF,
        now=NOW,
        **kwargs,
    )


# ================================================================
# A. 字段齐全与降级
# ================================================================


def test_vol_state_fields_present_and_rv_from_d_a06():
    pack = _pack(series_loader=_loader({"BTC": _series()}), capability_runner=_runner(rv=0.42))
    vol = pack.classes[0].vol_state
    assert set(vol) >= {"rv", "iv", "vrp", "term_structure", "degraded", "as_of"}
    assert vol["rv"] == 0.42
    assert vol["iv"] is None
    assert vol["vrp"] is None
    assert vol["term_structure"] is None
    assert vol["degraded"] is True
    assert vol["available"] is True
    assert "iv" in vol["reason"]


def test_vol_state_full_when_iv_loader_supplies_iv():
    def iv_loader(symbol, as_of):
        return {"iv": 0.55, "iv_front": 0.50, "iv_back": 0.60}

    pack = _pack(
        series_loader=_loader({"BTC": _series()}),
        capability_runner=_runner(rv=0.42),
        vol_loader=iv_loader,
    )
    vol = pack.classes[0].vol_state
    assert vol["rv"] == 0.42
    assert vol["iv"] == 0.55
    assert vol["vrp"] == round(0.55 - 0.42, 6)
    assert vol["term_structure"] == round(0.50 / 0.60 - 1.0, 6)
    assert vol["degraded"] is False
    assert vol["missing"] == []


def test_vol_state_missing_series_degrades_without_blocking():
    pack = _pack(series_loader=_loader({}), capability_runner=_runner())
    cls = pack.classes[0]
    vol = cls.vol_state
    assert vol["rv"] is None
    assert vol["degraded"] is True
    assert vol["available"] is False
    # 证据包仍然构建，类照常存在
    assert cls.asset_class == "crypto_l1l2"


def test_vol_state_runner_failure_degrades_only_vol_state():
    def boom(cap, kw):
        raise RuntimeError("54 down")

    pack = _pack(series_loader=_loader({"BTC": _series()}), capability_runner=boom)
    vol = pack.classes[0].vol_state
    assert vol["rv"] is None
    assert vol["degraded"] is True
    assert pack.classes[0].asset_class == "crypto_l1l2"


def test_vol_state_iv_loader_exception_fails_open():
    def boom(symbol, as_of):
        raise RuntimeError("iv source down")

    pack = _pack(
        series_loader=_loader({"BTC": _series()}),
        capability_runner=_runner(rv=0.42),
        vol_loader=boom,
    )
    vol = pack.classes[0].vol_state
    assert vol["rv"] == 0.42
    assert vol["iv"] is None
    assert vol["degraded"] is True


def test_vol_state_as_of_not_after_event():
    pack = _pack(series_loader=_loader({"BTC": _series()}), capability_runner=_runner())
    assert pack.classes[0].vol_state["as_of"] <= pack.as_of


# ================================================================
# B. 不改变既有证据语义
# ================================================================


def test_vol_state_does_not_add_evidence_items_or_groups():
    pack = _pack(series_loader=_loader({"BTC": _series()}), capability_runner=_runner())
    groups = {e.group for cls in pack.classes for e in cls.evidence}
    assert "vol_state" not in groups  # vol_state 是类级摘要，不是新证据组
    assert all(e.capability_id != "D-A06" for cls in pack.classes for e in cls.evidence)


def test_vol_state_serialized_in_to_dict():
    pack = _pack(series_loader=_loader({"BTC": _series()}), capability_runner=_runner())
    raw = pack.classes[0].to_dict()
    assert "vol_state" in raw
    assert raw["vol_state"]["rv"] == 0.42
