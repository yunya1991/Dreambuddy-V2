"""T2 验收：RetrievalPacket v1（SPEC-20261224 §3.2 / PLAN §4）。

覆盖：analog 与 cycle_prior 并列不融合、池过小必带 degraded、缺维映射、
text_evidence 的 body_available 分层、41 不可达降级、market_implied 缺 PM、
asset_frames 走 40 域 leader + bucket 归一、同输入字节一致。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from event_driven.retrieval_packet import build_retrieval_packet

UTC = timezone.utc
AS_OF = datetime(2020, 1, 1, tzinfo=timezone.utc)
_QUADRANTS = ("reflation", "recovery", "overheat", "stagflation")


def _case(
    idx: str,
    *,
    days_old: int = 100,
    event_type: str = "other",
    bucket: str = "us_index",
    quadrant: str = "recovery",
    ma200: float = 0.1,
    vol: float = 0.5,
    car20: float = 0.02,
    pm: float | None = None,
) -> dict:
    release = AS_OF - timedelta(days=days_old)
    return {
        "case_id": idx,
        "event_type": event_type,
        "event_subtype": None,
        "bucket": bucket,
        "release_at": release.isoformat(),
        "available_at": release.isoformat(),
        "phase": "pre",
        "consensus": None,
        "actual": None,
        "surprise": None,
        "surprise_z": None,
        "pm_implied_bps": pm,
        "features": {"ma200_dev_pct": ma200, "vol_20d_pct_rank": vol, "corr_cluster": None},
        "regime": {
            "quadrant": quadrant,
            "prob": {q: float(q == quadrant) for q in _QUADRANTS},
        },
        "outcome": {
            "car_1d": car20 / 5,
            "car_5d": car20 / 2,
            "car_20d": car20,
            "car_60d": car20 * 2,
        },
        "meta": {"as_of": (AS_OF - timedelta(days=5)).isoformat(), "features_as_of": None},
    }


def _pool(n: int = 12, **kwargs) -> list[dict]:
    return [
        _case(f"hist-{i}", days_old=200 + i * 30, ma200=0.05 + i * 0.01, **kwargs) for i in range(n)
    ]


def _target(**kwargs) -> dict:
    target = _case("target-1", days_old=0, **kwargs)
    target["meta"]["features_as_of"] = (AS_OF - timedelta(days=2)).date().isoformat()
    return target


class _StubService:
    def __init__(self, payload: dict) -> None:
        self._payload = payload
        self.calls: list[tuple] = []

    def text_search(self, query, as_of=None, top_k=20, filters=None):
        self.calls.append((query, as_of, top_k))
        return self._payload


def test_sections_parallel_never_fused():
    packet = build_retrieval_packet(
        _target(), _pool(), as_of=AS_OF, with_frames=False, service=None
    )
    assert packet["schema"] == "retrieval_packet.v1"
    assert packet["analog"]["method"] == "analog"
    assert packet["cycle_prior"]["method"] == "cycle_prior"
    # 不允许出现把两条基线合成单值的字段（AC-3）
    forbidden = {"forecast", "fused", "combined", "ensemble", "direction_final"}
    assert not (forbidden & set(packet))
    assert "current" not in packet
    for key in ("event_id", "as_of", "target", "market_implied", "text_evidence", "asset_frames"):
        assert key in packet


def test_small_pool_always_degrades():
    packet = build_retrieval_packet(
        _target(), _pool(3), as_of=AS_OF, with_frames=False, service=None
    )
    assert packet["analog"]["n_pool"] < 20
    assert "pool_too_small" in packet["degraded"]
    assert packet["degraded"], "池过小的包必须有非空 degraded"


def test_missing_dims_mapped_from_analog():
    packet = build_retrieval_packet(
        _target(), _pool(), as_of=AS_OF, with_frames=False, service=None
    )
    assert "missing_dim:surprise_z" in packet["degraded"]
    assert "missing_dim:pm_implied_bps" in packet["degraded"]


def test_text_evidence_body_layering(tmp_path):
    newsflash = tmp_path / "newsflash_refresh_365d.jsonl"
    record = {"id": 1, "title": "n", "description": "<p>贝莱德 <b>ETF</b> 流入</p>" + "字" * 800}
    newsflash.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")
    payload = {
        "hits": [
            # 41 的 line 是 chunk 序号而非物理行号 → 正文改取 snippet（原文窗口）
            {
                "path": str(newsflash),
                "line": 1,
                "score": 9.5,
                "snippet": "<p>贝莱德 <b>ETF</b> 流入</p>",
            },
            {"path": str(tmp_path / "doc.md"), "line": 12, "score": 1.0, "snippet": "s2"},
        ],
        "degraded": [],
    }
    packet = build_retrieval_packet(
        _target(),
        _pool(),
        as_of=AS_OF,
        with_frames=False,
        service=_StubService(payload),
        newsflash_path=newsflash,
    )
    hits = packet["text_evidence"]["hits"]
    assert len(hits) == 2
    assert hits[0]["body_available"] is True
    assert hits[0]["body_status"] == "fis_snippet"
    assert "<" not in hits[0]["body"] and "贝莱德 ETF 流入" in hits[0]["body"]
    assert len(hits[0]["body"]) <= 500
    assert hits[1]["body_available"] is False
    assert hits[1]["body"] is None
    assert hits[1]["body_status"] == "no_body_source"
    # AC-9：报告可按 body_available 拆两行
    assert packet["text_evidence"]["bodies_available"] == 1


def test_text_search_unavailable_degrades_without_scan():
    service = _StubService({"hits": [], "degraded": ["text_search_unavailable"]})
    packet = build_retrieval_packet(
        _target(), _pool(), as_of=AS_OF, with_frames=False, service=service
    )
    assert packet["text_evidence"]["hits"] == []
    assert "text_search_unavailable" in packet["text_evidence"]["degraded"]
    assert "text_search_unavailable" in packet["degraded"]


def test_market_implied_missing_pm(tmp_path):
    packet = build_retrieval_packet(
        _target(),
        _pool(),
        as_of=AS_OF,
        with_frames=False,
        service=None,
        pm_db_path=tmp_path / "absent.db",
    )
    block = packet["market_implied"]
    assert block["pm_implied_bps"] is None
    assert "pm_missing" in block["degraded"]
    assert "pm_tables_missing" in block["degraded"]


def test_asset_frames_use_leader_and_bucket_alias():
    calls: list[dict] = []

    def _builder(symbol, as_of, **kwargs):
        calls.append({"symbol": symbol, "as_of": as_of, **kwargs})
        return {
            "schema": "asset_frame.v1",
            "frame_id": f"{symbol}@x",
            "symbol": symbol,
            "bucket": kwargs.get("bucket"),
            "mask": {"C1": 1},
            "degraded": [],
        }

    packet = build_retrieval_packet(
        _target(bucket="crypto_l1l2"),
        _pool(),
        as_of=AS_OF,
        service=None,
        frame_builder=_builder,
    )
    assert calls and calls[0]["symbol"] == "BTC"
    assert calls[0]["bucket"] == "crypto"
    assert packet["asset_frames"]["frames"][0]["frame_id"] == "BTC@x"


def test_packet_is_deterministic():
    first = build_retrieval_packet(_target(), _pool(), as_of=AS_OF, with_frames=False, service=None)
    second = build_retrieval_packet(
        _target(), _pool(), as_of=AS_OF, with_frames=False, service=None
    )
    assert json.dumps(first, sort_keys=True, ensure_ascii=False) == json.dumps(
        second, sort_keys=True, ensure_ascii=False
    )


def test_as_of_prefers_decision_time_never_after_release():
    target = _target()
    packet = build_retrieval_packet(target, _pool(), with_frames=False, service=None)
    # 事件未发生：决策时点 = meta.as_of（特征快照墙钟），早于 release_at
    assert packet["as_of"].startswith((AS_OF - timedelta(days=5)).date().isoformat())
    assert packet["target"]["event_type"] == "other"
