"""alloc_drift_alert：三口径判定 / 降级分支 / 去重幂等 / 发送通道（mock 飞书）。

加载方式用 importlib 直接加载脚本，不做 sys.path 拼接（护栏 B-003）。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SCRIPT = BASE / "scripts" / "alloc_drift_alert.py"
_spec = importlib.util.spec_from_file_location("alloc_drift_alert", SCRIPT)
mod = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
_spec.loader.exec_module(mod)  # type: ignore[union-attr]


CLASSES = ("CASH", "CRYPTO", "GOLD", "US_EQ", "US_SEC", "CN_EQ", "BOND", "COMM")


class FakeSender:
    CHAT_IDS = {
        "risk": "risk_chat",
        "trading": "trading_chat",
        "management": "mgmt_chat",
        "research": "res_chat",
    }
    CHANNEL_MAP = {"critical": "risk", "error": "risk", "warning": "trading", "info": "management"}

    def __init__(self, fail_times: int = 0) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self.fail_times = fail_times

    def card(self, title: str, level: str, elements: list) -> dict:
        return {"title": title, "level": level, "elements": elements}

    def md(self, text: str) -> dict:
        return {"md": text}

    def send_message(self, chat_id: str, msg_type: str, content: dict) -> dict:
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("feishu down")
        self.calls.append((chat_id, msg_type, content))
        return {"ok": True}


def make_plan(**overrides) -> dict:
    plan = {
        "schema": "allocation_plan.v1",
        "as_of_quarter": "2027-Q1",
        "run_hash": "sha256:abc12345ff",
        "degraded": False,
        "degraded_reasons": [],
        "saa": dict.fromkeys(CLASSES, 12.5),
        "target": dict.fromkeys(CLASSES, 12.5),
        "deltas": dict.fromkeys(CLASSES, 0.0),
        "band": {"trigger_pp": 5.0, "destination_pp": 3.0, "hit": [], "status": "inside_band"},
        "turnover": {"est_annual_pct": 0.0, "limit_pct": 20.0, "alarm": False},
        "constraints": {"clamped": [], "clamped_rel": []},
    }
    plan.update(overrides)
    return plan


def make_history(prev_target: dict, curr_target: dict, conflict: bool = False) -> dict:
    return {
        "schema": "weights_history.v1",
        "history_conflict": conflict,
        "entries": [
            {
                "seq": 2,
                "as_of_quarter": "2026-Q4",
                "target": prev_target,
                "run_hash": "sha256:prev",
            },
            {
                "seq": 3,
                "as_of_quarter": "2027-Q1",
                "target": curr_target,
                "run_hash": "sha256:abc12345ff",
            },
        ],
    }


def empty_ledger() -> dict:
    return {"schema": "alloc_drift_ledger.v1", "entries": []}


# ---------------------------------------------------------------- 判定


def test_plan_missing_is_not_ready():
    result = mod.decide(None, None, empty_ledger())
    assert result["status"] == "not_ready"
    assert result["payloads"] == []


def test_first_period_has_no_baseline():
    plan = make_plan()
    history = {"entries": [{"seq": 1, "as_of_quarter": "2027-Q1", "target": plan["target"]}]}
    result = mod.decide(plan, history, empty_ledger())
    assert result["reasons"]["drift"] == "history_lt_2"
    assert result["status"] == "no_change"


def test_history_out_of_sync_blocks_drift_only():
    plan = make_plan()
    history = make_history(dict.fromkeys(CLASSES, 12.5), dict.fromkeys(CLASSES, 12.5))
    history["entries"][-1]["as_of_quarter"] = "2026-Q4"  # 末条与产物不同步
    result = mod.decide(plan, history, empty_ledger())
    assert result["reasons"]["drift"] == "history_out_of_sync"
    assert all(p["kind"] != "drift" for p in result["payloads"])


def test_drift_payload_rows_and_total():
    prev = dict.fromkeys(CLASSES, 10.0)
    curr = dict(prev)
    curr["GOLD"] = 12.18
    curr["US_EQ"] = 7.79
    plan = make_plan(target=curr)
    result = mod.decide(plan, make_history(prev, curr), empty_ledger())
    drift = [p for p in result["payloads"] if p["kind"] == "drift"]
    assert len(drift) == 1
    payload = drift[0]
    assert payload["level"] == "warning"
    classes = {r["class"]: r for r in payload["rows"]}
    assert classes["GOLD"]["delta_pp"] == 2.18
    assert classes["US_EQ"]["delta_pp"] == -2.21
    # 单类阈值已触发（合计未达 5.0pp 也应出卡）
    assert payload["meta"]["delta_total_pp"] == 4.39


def test_turnover_over_limit():
    plan = make_plan(turnover={"est_annual_pct": 24.6, "limit_pct": 20.0, "alarm": True})
    result = mod.decide(plan, None, empty_ledger())
    turnover = [p for p in result["payloads"] if p["kind"] == "turnover"]
    assert len(turnover) == 1
    assert turnover[0]["level"] == "warning"
    assert turnover[0]["meta"]["over_pp"] == 4.6


def test_band_and_constraint_rows():
    plan = make_plan(
        band={"trigger_pp": 5.0, "destination_pp": 3.0, "hit": ["GOLD"], "status": "triggered"},
        constraints={"clamped": ["COMM"], "clamped_rel": ["CASH"]},
    )
    result = mod.decide(plan, None, empty_ledger())
    band = [p for p in result["payloads"] if p["kind"] == "band"]
    assert len(band) == 1
    assert band[0]["level"] == "info"
    reasons = {r["class"]: r["reason"] for r in band[0]["rows"]}
    assert set(reasons) == {"GOLD", "COMM", "CASH"}
    assert "≥" in reasons["GOLD"]


def test_degraded_only_info():
    plan = make_plan(degraded=True, degraded_reasons=["theory_cycle 相位缺失"])
    result = mod.decide(plan, None, empty_ledger())
    assert result["status"] == "degraded"
    assert len(result["payloads"]) == 1
    payload = result["payloads"][0]
    assert payload["kind"] == "degraded"
    assert payload["level"] == "info"
    assert payload["meta"]["degraded_reasons"] == ["theory_cycle 相位缺失"]


def test_history_conflict_emits_info_and_skips_drift():
    prev = dict.fromkeys(CLASSES, 10.0)
    curr = dict(prev)
    curr["GOLD"] = 20.0
    plan = make_plan(target=curr)
    result = mod.decide(plan, make_history(prev, curr, conflict=True), empty_ledger())
    kinds = {p["kind"] for p in result["payloads"]}
    assert "drift" not in kinds
    assert "conflict" in kinds
    assert result["reasons"]["drift"] == "history_conflict"


# ---------------------------------------------------------------- 去重 / 发送


def test_ledger_dedup_skips_second_run():
    prev = dict.fromkeys(CLASSES, 10.0)
    curr = dict(prev)
    curr["GOLD"] = 15.0
    plan = make_plan(target=curr)
    history = make_history(prev, curr)
    first = mod.decide(plan, history, empty_ledger())
    assert first["status"] == "alert"
    ledger = empty_ledger()
    ledger["entries"] = [
        {
            "key": p["key"],
            "at": "2026-12-20T00:00:00+00:00",
            "as_of_quarter": plan["as_of_quarter"],
            "run_hash": plan["run_hash"],
            "kind": p["kind"],
            "class": "*",
        }
        for p in first["payloads"]
    ]
    second = mod.decide(plan, history, ledger)
    assert second["status"] == "no_change"
    assert {s["reason"] for s in second["skipped"]} == {"duplicate"}


def test_max_three_cards():
    prev = dict.fromkeys(CLASSES, 10.0)
    curr = dict(prev)
    curr["GOLD"] = 20.0
    plan = make_plan(
        target=curr,
        turnover={"est_annual_pct": 30.0, "limit_pct": 20.0, "alarm": True},
        band={"trigger_pp": 5.0, "destination_pp": 3.0, "hit": ["GOLD"], "status": "triggered"},
        constraints={"clamped": ["COMM"], "clamped_rel": []},
    )
    result = mod.decide(plan, make_history(prev, curr), empty_ledger())
    assert len(result["payloads"]) == mod.MAX_CARDS


def test_send_uses_level_channel_and_retries_once():
    prev = dict.fromkeys(CLASSES, 10.0)
    curr = dict(prev)
    curr["GOLD"] = 15.0
    plan = make_plan(target=curr)
    payload = mod.decide(plan, make_history(prev, curr), empty_ledger())["payloads"][0]
    sender = FakeSender(fail_times=1)
    assert mod.send_payload(payload, sender=sender) is True
    assert len(sender.calls) == 1
    chat_id, msg_type, content = sender.calls[0]
    assert chat_id == "trading_chat"  # warning → trading
    assert msg_type == "interactive"
    assert "结论" not in content["title"]  # 标题不含方向词


def test_render_contains_disclaimer_and_no_banned_words():
    prev = dict.fromkeys(CLASSES, 10.0)
    curr = dict(prev)
    curr["GOLD"] = 15.0
    plan = make_plan(target=curr)
    payload = mod.decide(plan, make_history(prev, curr), empty_ledger())["payloads"][0]
    _title, text = mod.render(payload)
    assert "非投资建议" in text
    for word in mod.BANNED_WORDS:
        assert word not in text
