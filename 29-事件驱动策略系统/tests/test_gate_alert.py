"""test_gate_alert.py — 29 飞书预警渲染（影子/实盘）。

用户要求：影子模式即使不执行，也要把触发原因写清楚并发飞书，供人工参考。
"""

from __future__ import annotations

from event_driven.gate_alert import build_gate_alert


def _state(mode: str = "shadow") -> dict:
    return {
        "schema_version": "1.2",
        "updated_at": "2026-12-01T15:30:00+00:00",
        "mode": mode,
        "state": "active",
        "active_direction": "long",
        "reason": "matrix: crypto_l1l2 long 1.2; stat: usable",
        "thresholds": {"on": 0.75, "off": 0.55, "close": 0.85},
        "targets": [
            {"asset_class": "crypto_l1l2", "direction": "long", "strength": 0.86},
            {"asset_class": "fx", "direction": "short", "strength": 0.78},
        ],
        "sector_targets": [
            {"sector_id": "ai_compute", "direction": "long", "strength": 0.80, "symbols": ["NVDA"]}
        ],
        "components": {
            "news": {
                "window_h": 24,
                "events": [
                    {
                        "event_id": "N-1",
                        "title": "美联储官员释放鹰派信号，市场加息预期升温",
                        "event_type": "monetary_policy",
                        "importance": 91.4,
                        "published_at": "2026-12-01T15:15:51+00:00",
                        "signs": {"crypto_l1l2": -2},
                    },
                    {
                        "event_id": "N-2",
                        "title": "某交易所遭攻击，链上资金异常流出",
                        "event_type": "crypto_specific",
                        "importance": 80.0,
                        "published_at": "2026-12-01T14:00:00+00:00",
                        "signs": {"crypto_l1l2": -2},
                    },
                ],
            },
            "m1": {
                "available": True,
                "shadow_allowed": False,
                "live_allowed": False,
                "probabilities": {"crypto_l1l2": 0.57},
                "shadow_veto": {
                    "crypto_l1l2": {
                        "rule": {"block_short": True, "close_short": False},
                        "model": {"block_short": True, "close_short": False},
                    }
                },
            },
        },
        "audit_id": "EG-20261201-153000-0001",
    }


def test_shadow_alert_states_not_executed_and_reason():
    payload = build_gate_alert(_state("shadow"))
    assert payload["system"] == "event-gate-shadow"
    assert payload["level"] == "warning"
    assert "影子预警" in payload["message"]
    assert "未执行" in payload["message"]
    assert "matrix: crypto_l1l2 long 1.2" in payload["message"]
    assert "美联储官员释放鹰派信号" in payload["message"]

    details = payload["details"]
    assert details["模式"].startswith("影子")
    assert "未拦截开仓" in details["说明"]
    assert details["平仓档"] == "crypto_l1l2:long@0.86"
    assert details["新闻条数"] == "2"
    assert "美联储官员释放鹰派信号" in details["关键新闻"]
    assert "crypto_l1l2空" in details["关键新闻"]
    assert details["M1概率"] == "crypto_l1l2=0.57"
    assert "拦空" in details["M1影子意图"]
    assert details["审计ID"] == "EG-20261201-153000-0001"


def test_live_close_tier_escalates_to_error_without_shadow_wording():
    payload = build_gate_alert(_state("live"))
    assert payload["system"] == "event-gate"
    assert payload["level"] == "error"
    assert "影子" not in payload["message"]
    assert payload["details"]["模式"] == "实盘"


def test_empty_state_is_safe():
    payload = build_gate_alert({})
    assert payload["level"] == "warning"
    assert payload["details"]["风险等级"] == "提示"
    assert payload["details"]["平仓档"] == "未触发"
    assert payload["details"]["M1状态"] == "未启用"
