"""P0-7 验收测试：event_evidence_pack 模块（SPEC-29 §5.5 / §9 P0-7 / 验收 #13）。

覆盖：证据可回溯、as_of 无未来、样本不足标 degraded、token 上限裁剪、
loader/runner 失败 FAIL-OPEN、看板取值、evidence_id 确定性、落盘、真实 54 调用冒烟。
"""

from __future__ import annotations

import json
import math
import random
from datetime import datetime, timedelta, timezone

import pytest
from event_driven import event_evidence_pack as eep
from event_driven.event_evidence_pack import (
    DEFAULT_MIN_EVIDENCE_PER_CLASS,
    DEFAULT_TOKEN_BUDGET,
    GROUP_CROSS_ASSET,
    GROUP_CYCLE_STATE,
    GROUP_EVENT_STUDY,
    GROUP_VOL_LINKAGE,
    EvidencePack,
    build_evidence_pack,
    capability_min_n,
    save_pack,
)

NOW = datetime(2026, 11, 30, 9, 0, 0, tzinfo=timezone.utc)
AS_OF = datetime(2026, 11, 29, 0, 0, 0, tzinfo=timezone.utc)


# ── 测试夹具：合成 loader / runner ────────────────────────────────


def _walk(n: int, start: float = 100.0, drift: float = 0.0005, vol: float = 0.01) -> list[float]:
    rng = random.Random(0)
    out = [start]
    for _ in range(n - 1):
        out.append(out[-1] * math.exp(drift + vol * rng.gauss(0, 1)))
    return out


def _dates(n: int, end: datetime = AS_OF) -> list[str]:
    return [(end - timedelta(days=n - 1 - i)).strftime("%Y-%m-%d") for i in range(n)]


def _synthetic_loader(series: dict[str, tuple[list[str], list[float]]]):
    def loader(symbol: str, as_of):
        return series.get(symbol.upper())

    return loader


# 各能力标量字段（与 54 真实返回一致，见 test 前的探针核对）
_SCALAR_KEY = {
    "D-E04": ("car",),
    "D-G23": ("patell_bmp",),
    "D-A05": ("zscore",),
    "D-A04": ("percentile",),
    "D-A07": ("current_drawdown",),
    "D-J05": ("power_ratio",),
    "D-A11": ("corr",),
    "D-A12": ("best_corr",),
    "D-G04": ("breadth",),
    "D-G09": ("scale",),
}


def _scalar_block(cap: str, value: float) -> dict:
    if cap == "D-E02":
        return {
            "conditional_distribution": {
                "result": {"current_percentile": value, "by_horizon": [{"mean": 0.001}]}
            }
        }
    if cap == "D-E01":
        return {"baseline_t": {"t": value, "mean": 0.001, "n": 300}}
    if cap == "D-E17":
        return {
            "rows": [
                {
                    "symbol": "BTC",
                    "class": "加密",
                    "ret_60": value,
                    "ret_20": 0.02,
                    "status": "lit",
                },
                {"symbol": "ETH", "class": "加密", "ret_60": -0.01, "status": "dim"},
            ]
        }
    return {_SCALAR_KEY[cap][0]: value}


def make_envelope(
    cap: str,
    value: float | None = 0.5,
    *,
    sample_n: int = 300,
    status: str = "good",
    as_of: str | None = None,
) -> dict:
    """构造符合 54 契约的信封。value=None → 块里无标量（模拟计算失败）。"""
    block: dict = {"gate": "ok" if status == "good" else status, "methods": ["X"]}
    if value is not None:
        block.update(_scalar_block(cap, value))
    reason = None if status == "good" else "insufficient_samples"
    return {
        "ok": status != "empty",
        "capability": cap,
        "intent": "x",
        "answer": "ok" if status == "good" else "降级：样本不足",
        "data": {"capabilities": {cap: block}, "as_of": as_of},
        "quality": {
            "status": status,
            "sample_n": sample_n,
            "is_stale": False,
            "degraded_reason": reason,
        },
    }


def _runner(envelopes: dict[str, dict] | None = None, *, default_value: float = 0.5):
    """返回一个 runner：按 cap 取 envelopes，缺省用 default_value 构造 good 信封。"""
    envelopes = envelopes or {}

    def run(cap: str, kw):
        if cap in envelopes:
            return envelopes[cap]
        return make_envelope(cap, default_value)

    return run


def _targets(**kw):
    return dict(kw)


# ── 基础结构 ──────────────────────────────────────────────────────


class TestBasicStructure:
    def test_pack_has_all_four_groups(self):
        series = {"BTC": (_dates(320), _walk(320))}
        pack = build_evidence_pack(
            "evt-1",
            "geopolitical_conflict",
            "escalation",
            _targets(crypto_l1l2=-2),
            as_of=AS_OF,
            now=NOW,
            series_loader=_synthetic_loader(series),
            capability_runner=_runner(),
        )
        groups = {e.group for cls in pack.classes for e in cls.evidence}
        assert groups == {
            GROUP_EVENT_STUDY,
            GROUP_CYCLE_STATE,
            "conditional_forward",
            GROUP_CROSS_ASSET,
            GROUP_VOL_LINKAGE,
        }

    def test_each_class_traceable_to_evidence_ids(self):
        series = {"BTC": (_dates(320), _walk(320))}
        pack = build_evidence_pack(
            "evt-1",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=2, precious_metal=2),
            as_of=AS_OF,
            now=NOW,
            series_loader=_synthetic_loader(series),
            capability_runner=_runner(),
        )
        assert len(pack.classes) == 2
        for cls in pack.classes:
            ids = [e.evidence_id for e in cls.evidence]
            assert len(ids) == len(set(ids)), "evidence_id 必须唯一"
            assert all(i.startswith(f"EV-{pack.pack_hash}:{cls.asset_class}:") for i in ids)

    def test_sufficient_when_at_least_two_usable(self):
        series = {"BTC": (_dates(320), _walk(320))}
        pack = build_evidence_pack(
            "evt-1",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=2),
            as_of=AS_OF,
            now=NOW,
            series_loader=_synthetic_loader(series),
            capability_runner=_runner(),
        )
        cls = pack.classes[0]
        assert cls.sufficient is True
        assert sum(1 for e in cls.evidence if not e.degraded) >= DEFAULT_MIN_EVIDENCE_PER_CLASS

    def test_direction_preserved_from_targets(self):
        series = {"BTC": (_dates(320), _walk(320))}
        pack = build_evidence_pack(
            "evt-1",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=-2),
            as_of=AS_OF,
            now=NOW,
            series_loader=_synthetic_loader(series),
            capability_runner=_runner(),
        )
        assert pack.classes[0].direction == -2


# ── 验收：as_of 无未来 ────────────────────────────────────────────


class TestNoFutureLeakage:
    def test_item_as_of_never_exceeds_pack_as_of(self):
        """runner 返回的 data.as_of 在未来 → 必须被钳制到事件时点。"""
        future = (NOW + timedelta(days=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        envelopes = {
            cap: make_envelope(cap, 0.5, as_of=future)
            for cap in [
                "D-E04",
                "D-G23",
                "D-A05",
                "D-A04",
                "D-A07",
                "D-J05",
                "D-E02",
                "D-E01",
                "D-A11",
                "D-A12",
                "D-E17",
                "D-G04",
            ]
        }
        series = {"BTC": (_dates(320), _walk(320))}
        pack = build_evidence_pack(
            "evt-1",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=2),
            as_of=AS_OF,
            now=NOW,
            series_loader=_synthetic_loader(series),
            capability_runner=_runner(envelopes),
        )
        for cls in pack.classes:
            for ev in cls.evidence:
                assert (
                    ev.as_of <= pack.as_of
                ), f"{ev.capability_id} as_of 泄漏未来: {ev.as_of} > {pack.as_of}"

    def test_to_dict_round_trip_preserves_as_of(self):
        series = {"BTC": (_dates(320), _walk(320))}
        pack = build_evidence_pack(
            "evt-1",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=2),
            as_of=AS_OF,
            now=NOW,
            series_loader=_synthetic_loader(series),
            capability_runner=_runner(),
        )
        raw = pack.to_dict()
        assert raw["as_of"] == "2026-11-29T00:00:00Z"


# ── 验收：样本不足 / 异常 → degraded ──────────────────────────────


class TestDegradedMarking:
    def test_low_sample_marks_degraded(self):
        # D-A05 min_n=30；给 sample_n=10 → degraded
        envelopes = {"D-A05": make_envelope("D-A05", 0.5, sample_n=10, status="partial")}
        series = {"BTC": (_dates(320), _walk(320))}
        pack = build_evidence_pack(
            "evt-1",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=2),
            as_of=AS_OF,
            now=NOW,
            series_loader=_synthetic_loader(series),
            capability_runner=_runner(envelopes),
        )
        a05 = next(e for cls in pack.classes for e in cls.evidence if e.capability_id == "D-A05")
        assert a05.degraded is True
        assert a05.sample_n == 10
        assert a05.min_n == 30
        assert a05.degraded_reason == "insufficient_samples"

    def test_value_none_marks_degraded(self):
        envelopes = {"D-A05": make_envelope("D-A05", None, sample_n=300, status="good")}
        series = {"BTC": (_dates(320), _walk(320))}
        pack = build_evidence_pack(
            "evt-1",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=2),
            as_of=AS_OF,
            now=NOW,
            series_loader=_synthetic_loader(series),
            capability_runner=_runner(envelopes),
        )
        a05 = next(e for cls in pack.classes for e in cls.evidence if e.capability_id == "D-A05")
        assert a05.degraded is True
        assert a05.value is None
        assert a05.degraded_reason == "value_unavailable"

    def test_class_insufficient_when_fewer_than_two_usable(self):
        # 全部能力都给 partial（degraded）→ sufficient=False
        all_caps = [
            "D-E04",
            "D-G23",
            "D-A05",
            "D-A04",
            "D-A07",
            "D-J05",
            "D-E02",
            "D-E01",
            "D-A11",
            "D-A12",
            "D-E17",
            "D-G04",
            "D-G09",
        ]
        envelopes = {c: make_envelope(c, 0.5, sample_n=5, status="partial") for c in all_caps}
        series = {"BTC": (_dates(320), _walk(320))}
        pack = build_evidence_pack(
            "evt-1",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=2),
            as_of=AS_OF,
            now=NOW,
            series_loader=_synthetic_loader(series),
            capability_runner=_runner(envelopes),
        )
        cls = pack.classes[0]
        assert cls.sufficient is False
        assert cls.degraded_count == len(cls.evidence)


# ── 验收：FAIL-OPEN（loader / runner 失败不崩溃）──────────────────


class TestFailOpen:
    def test_loader_returns_none_all_degraded_but_pack_builds(self):
        def loader(symbol, as_of):
            return None

        pack = build_evidence_pack(
            "evt-1",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=2),
            as_of=AS_OF,
            now=NOW,
            series_loader=loader,
            capability_runner=_runner(),
        )
        assert len(pack.classes) == 1
        cls = pack.classes[0]
        assert all(e.degraded for e in cls.evidence)
        assert cls.sufficient is False

    def test_runner_raises_is_caught_and_degraded(self):
        def run(cap, kw):
            raise RuntimeError("54 boom")

        series = {"BTC": (_dates(320), _walk(320))}
        pack = build_evidence_pack(
            "evt-1",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=2),
            as_of=AS_OF,
            now=NOW,
            series_loader=_synthetic_loader(series),
            capability_runner=run,
        )
        assert all(e.degraded for cls in pack.classes for e in cls.evidence)
        reasons = {e.degraded_reason for cls in pack.classes for e in cls.evidence}
        assert any("runner_error" in (r or "") for r in reasons)

    def test_empty_targets_returns_empty_pack(self):
        pack = build_evidence_pack(
            "evt-1",
            "unclassified",
            None,
            _targets(),
            as_of=AS_OF,
            now=NOW,
            series_loader=_synthetic_loader({}),
            capability_runner=_runner(),
        )
        assert pack.classes == []
        assert pack.pack_hash  # 仍可计算 hash


# ── REVIEW P1-4：证据 manifest 指纹 ──────────────────────────────


class TestManifestFingerprint:
    def _pack(self):
        series = {"BTC": (_dates(320), _walk(320))}
        return build_evidence_pack(
            "evt-1",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=2),
            as_of=AS_OF,
            now=NOW,
            series_loader=_synthetic_loader(series),
            capability_runner=_runner(),
        )

    def test_pack_carries_stable_manifest_hash(self):
        first = self._pack()
        second = self._pack()
        assert first.manifest_hash
        assert first.manifest_hash.startswith("sha256:")
        assert first.manifest_hash == second.manifest_hash
        assert first.to_dict()["manifest_hash"] == first.manifest_hash

    def test_manifest_hash_changes_with_capability_spec(self, monkeypatch):
        import event_driven.event_evidence_pack as ep

        first = self._pack()
        baseline = ep.capability_min_n
        monkeypatch.setattr(ep, "capability_min_n", lambda cid: baseline(cid) + 1)
        second = self._pack()
        assert first.manifest_hash != second.manifest_hash


# ── 验收：token 预算裁剪 ──────────────────────────────────────────


class TestTokenBudget:
    def test_over_budget_truncates_and_strips_detail(self):
        series = {"BTC": (_dates(320), _walk(320))}
        # 给 detail 塞大量内容（runner 默认会留 detail），预算极小
        pack = build_evidence_pack(
            "evt-1",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=2),
            as_of=AS_OF,
            now=NOW,
            series_loader=_synthetic_loader(series),
            capability_runner=_runner(),
            token_budget=200,  # 远小于默认 2500
        )
        full = build_evidence_pack(
            "evt-1",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=2),
            as_of=AS_OF,
            now=NOW,
            series_loader=_synthetic_loader(series),
            capability_runner=_runner(),
            token_budget=DEFAULT_TOKEN_BUDGET,
        )
        assert pack.truncated is True
        assert all(e.detail == {} for cls in pack.classes for e in cls.evidence)
        assert pack.token_estimate <= full.token_estimate

    def test_default_budget_not_truncated_for_small_pack(self):
        series = {"BTC": (_dates(320), _walk(320))}
        pack = build_evidence_pack(
            "evt-1",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=2),
            as_of=AS_OF,
            now=NOW,
            series_loader=_synthetic_loader(series),
            capability_runner=_runner(),
        )
        assert pack.token_budget == DEFAULT_TOKEN_BUDGET
        # 小单类包不应超 2500 token
        assert pack.token_estimate <= DEFAULT_TOKEN_BUDGET
        assert pack.truncated is False


# ── 看板 / 截面取值 ───────────────────────────────────────────────


class TestBoardAndCrossAsset:
    def test_d_e17_extracts_representative_symbol_ret(self):
        series = {"BTC": (_dates(320), _walk(320))}
        # D-E17 是全局能力，rows 里 BTC 的 ret_60 = 0.07
        envelopes = {"D-E17": make_envelope("D-E17", 0.07, status="good")}
        pack = build_evidence_pack(
            "evt-1",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=2),
            as_of=AS_OF,
            now=NOW,
            series_loader=_synthetic_loader(series),
            capability_runner=_runner(envelopes),
            bucket_symbols={"crypto_l1l2": ["BTC", "ETH"]},
        )
        e17 = next(e for cls in pack.classes for e in cls.evidence if e.capability_id == "D-E17")
        assert e17.value == pytest.approx(0.07)
        assert e17.degraded is False

    def test_pair_cap_benchmark_missing_degrades(self):
        # BTC 有数据，但基准 US500 loader 返回 None → D-A11/D-A12 缺输入降级
        series = {"BTC": (_dates(320), _walk(320))}
        pack = build_evidence_pack(
            "evt-1",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=2),
            as_of=AS_OF,
            now=NOW,
            series_loader=_synthetic_loader(series),
            capability_runner=_runner(),
        )
        for cap in ("D-A11", "D-A12"):
            item = next(e for cls in pack.classes for e in cls.evidence if e.capability_id == cap)
            assert item.degraded is True
            assert item.degraded_reason == "missing_inputs"


# ── evidence_id 确定性 / min_n ────────────────────────────────────


class TestDeterminism:
    def test_same_inputs_same_pack_hash(self):
        series = {"BTC": (_dates(320), _walk(320))}
        kw = {
            "as_of": AS_OF,
            "now": NOW,
            "series_loader": _synthetic_loader(series),
            "capability_runner": _runner(),
        }
        p1 = build_evidence_pack(
            "evt-1", "monetary_policy", "easing", _targets(crypto_l1l2=2), **kw
        )
        p2 = build_evidence_pack(
            "evt-1", "monetary_policy", "easing", _targets(crypto_l1l2=2), **kw
        )
        assert p1.pack_hash == p2.pack_hash
        assert [e.evidence_id for e in p1.classes[0].evidence] == [
            e.evidence_id for e in p2.classes[0].evidence
        ]

    def test_prediction_market_shadow_is_isolated_from_original_pack(self):
        series = {"BTC": (_dates(320), _walk(320))}
        kw = {
            "as_of": AS_OF,
            "now": NOW,
            "series_loader": _synthetic_loader(series),
            "capability_runner": _runner(),
        }
        original = build_evidence_pack(
            "evt-shadow", "monetary_policy", "easing", _targets(crypto_l1l2=2), **kw
        )
        item = {
            "evidence_id": "shadow-polymarket:1:yes",
            "capability_id": "prediction_market",
            "method_id": "pm_shadow_v1",
            "market_uid": "polymarket:1",
            "outcome_uid": "polymarket:1:yes",
            "value": 0.62,
            "shadow_only": True,
            "eligible_for_stat": False,
        }
        with_shadow = build_evidence_pack(
            "evt-shadow",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=2),
            shadow_prediction_market=[item],
            **kw,
        )

        assert with_shadow.pack_hash == original.pack_hash
        assert [cls.to_dict() for cls in with_shadow.classes] == [
            cls.to_dict() for cls in original.classes
        ]
        assert with_shadow.token_estimate == original.token_estimate
        assert with_shadow.token_budget == original.token_budget
        assert with_shadow.truncated == original.truncated
        assert "shadow_prediction_market" not in original.to_dict()
        shadow = with_shadow.to_dict()["shadow_prediction_market"]
        assert shadow["schema"] == "prediction_market_shadow.1"
        assert shadow["items"] == [item]
        assert len(shadow["shadow_hash"]) == 64
        changed = build_evidence_pack(
            "evt-shadow",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=2),
            shadow_prediction_market=[dict(item, value=0.63)],
            **kw,
        )
        assert changed.pack_hash == original.pack_hash
        assert changed.shadow_prediction_market["shadow_hash"] != shadow["shadow_hash"]

    def test_prediction_market_provider_is_delivered_after_original_pack(self):
        series = {"BTC": (_dates(320), _walk(320))}
        kw = {
            "as_of": AS_OF,
            "now": NOW,
            "series_loader": _synthetic_loader(series),
            "capability_runner": _runner(),
        }
        original = build_evidence_pack(
            "evt-provider", "monetary_policy", "easing", _targets(crypto_l1l2=2), **kw
        )
        item = {
            "evidence_id": "shadow-provider",
            "capability_id": "prediction_market",
            "method_id": "pm_shadow_v1",
            "market_uid": "polymarket:fed",
            "outcome_uid": "polymarket:fed:yes",
            "value": 0.62,
            "shadow_only": True,
            "eligible_for_stat": False,
        }

        class Provider:
            def __init__(self):
                self.calls = []

            def shadow(self, **context):
                self.calls.append(context)
                return [item]

        provider = Provider()
        with_shadow = build_evidence_pack(
            "evt-provider",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=2),
            prediction_market_provider=provider,
            prediction_market_context={"standard_event": "FOMC", "topic": "rates_policy"},
            **kw,
        )

        assert with_shadow.pack_hash == original.pack_hash
        assert with_shadow.token_estimate == original.token_estimate
        assert with_shadow.shadow_prediction_market["items"] == [item]
        assert provider.calls == [
            {
                "intent": "event_analysis",
                "as_of": AS_OF,
                "symbol": "BTC",
                "topic": "rates_policy",
                "standard_event": "FOMC",
            }
        ]

    def test_min_n_matches_manifest(self):
        # 本地 54 可导入 → 读 manifest；否则兜底表也应一致
        assert capability_min_n("D-A05") == 30
        assert capability_min_n("D-A07") == 250
        assert capability_min_n("D-A12") == 120


# ── 落盘 ──────────────────────────────────────────────────────────


class TestSavePack:
    def test_save_writes_loadable_json(self, tmp_path):
        series = {"BTC": (_dates(320), _walk(320))}
        pack = build_evidence_pack(
            "evt-1",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=2),
            as_of=AS_OF,
            now=NOW,
            series_loader=_synthetic_loader(series),
            capability_runner=_runner(),
        )
        path = save_pack(pack, tmp_path)
        assert path.endswith(".json")
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
        assert raw["schema"] == "event_evidence_pack.1"
        assert raw["pack_hash"] == pack.pack_hash
        assert raw["classes"][0]["asset_class"] == "crypto_l1l2"

    def test_shadow_versions_do_not_overwrite_each_other(self, tmp_path):
        series = {"BTC": (_dates(320), _walk(320))}
        kw = {
            "as_of": AS_OF,
            "now": NOW,
            "series_loader": _synthetic_loader(series),
            "capability_runner": _runner(),
        }
        base = {
            "evidence_id": "shadow-versioned",
            "capability_id": "prediction_market",
            "method_id": "pm_shadow_v1",
            "market_uid": "polymarket:fed",
            "outcome_uid": "polymarket:fed:yes",
            "shadow_only": True,
            "eligible_for_stat": False,
        }
        first = build_evidence_pack(
            "evt-versioned",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=2),
            shadow_prediction_market=[dict(base, value=0.62)],
            **kw,
        )
        second = build_evidence_pack(
            "evt-versioned",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=2),
            shadow_prediction_market=[dict(base, value=0.63)],
            **kw,
        )

        first_path = save_pack(first, tmp_path)
        second_path = save_pack(second, tmp_path)

        assert first.pack_id == second.pack_id
        assert first_path != second_path
        assert first.shadow_prediction_market["shadow_hash"][:8] in first_path
        assert second.shadow_prediction_market["shadow_hash"][:8] in second_path
        with open(first_path, encoding="utf-8") as fh:
            assert json.load(fh)["shadow_prediction_market"]["items"][0]["value"] == 0.62


# ── 真实 54 调用冒烟（合成数据，不依赖 L0/DB）─────────────────────


class TestRealRunnerSmoke:
    """用真实 default_capability_runner + 合成 loader，验证 54 接线无回归。"""

    @pytest.fixture(scope="class")
    def pack(self):
        if not eep._ensure_l1agg_path():
            pytest.skip("l1agg 不可用，跳过真实 54 冒烟")
        rng = random.Random(7)

        def walk(n, start=100.0, drift=0.0006, vol=0.012):
            out = [start]
            for _ in range(n - 1):
                out.append(out[-1] * math.exp(drift + vol * rng.gauss(0, 1)))
            return out

        N = 320
        series = {
            "BTC": (_dates(N), walk(N, 40000)),
            "ETH": (_dates(N), walk(N, 2500, drift=0.0008)),
            "US500": (_dates(N), walk(N, 4500, drift=0.0003, vol=0.008)),
        }
        events = [_dates(N)[i] for i in range(40, N - 5, 8)]
        return build_evidence_pack(
            "evt-smoke",
            "monetary_policy",
            "easing",
            _targets(crypto_l1l2=2),
            as_of=AS_OF,
            now=NOW,
            series_loader=_synthetic_loader(series),
            capability_runner=eep.default_capability_runner,
            events=events,
        )

    def test_pack_builds_without_exception(self, pack):
        assert isinstance(pack, EvidencePack)
        assert pack.classes

    def test_cycle_state_caps_return_real_values(self, pack):
        cls = pack.classes[0]
        by_cap = {e.capability_id: e for e in cls.evidence}
        # D-A05 zscore / D-A04 percentile / D-A07 drawdown 在 320 点合成数据上应非降级
        for cap in ("D-A05", "D-A04", "D-A07"):
            item = by_cap[cap]
            assert item.value is not None, f"{cap} value 为 None"
            assert item.sample_n >= 30, f"{cap} sample_n={item.sample_n}"

    def test_all_as_of_within_event_time(self, pack):
        for cls in pack.classes:
            for ev in cls.evidence:
                assert ev.as_of <= pack.as_of

    def test_vol_linkage_d_g09_has_value(self, pack):
        """D-G09 需价格入参；缺失接线会退化成 missing_inputs（P2-2 特征依赖）。"""
        item = next(e for cls in pack.classes for e in cls.evidence if e.capability_id == "D-G09")
        assert item.value is not None
        assert item.sample_n >= item.min_n
