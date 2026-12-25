"""推理链裁决（core/claims.py）单测。

定位：LLM 写 claims，跨资产结果当裁判；判「传导是否兑现」，不判方向预测。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]


def _load(name: str, rel: str):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, BASE / rel)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


claims_mod = _load("t_claims", "core/claims.py")
labeler = _load("t_labeler_claims", "core/llm_labeler.py")
cross = _load("t_cross_claims", "core/cross_asset.py")


def test_all_claims_hit_is_verified():
    claims = [
        {"asset": "TLT", "expect": "down"},
        {"asset": "UUP", "expect": "up"},
    ]
    result = claims_mod.verify_claims(claims, {"TLT": -0.01, "UUP": 0.004})
    assert result["verdict"] == "verified"
    assert result["hit_rate"] == 1.0


def test_half_hit_is_partially_verified():
    claims = [
        {"asset": "TLT", "expect": "down"},
        {"asset": "UUP", "expect": "up"},
    ]
    result = claims_mod.verify_claims(claims, {"TLT": 0.01, "UUP": 0.004})
    assert result["verdict"] == "partially_verified"
    assert result["hit_rate"] == 0.5


def test_below_half_is_unverified():
    claims = [
        {"asset": "TLT", "expect": "down"},
        {"asset": "GLD", "expect": "down"},
        {"asset": "UUP", "expect": "up"},
    ]
    result = claims_mod.verify_claims(claims, {"TLT": 0.02, "GLD": 0.01, "UUP": -0.001})
    assert result["verdict"] == "unverified"


def test_missing_asset_is_not_counted_as_failure():
    claims = [
        {"asset": "TLT", "expect": "down"},
        {"asset": "GLD", "expect": "up"},
    ]
    result = claims_mod.verify_claims(claims, {"TLT": -0.01, "GLD": None})
    assert result["n_verifiable"] == 1
    assert result["verdict"] == "verified"


def test_all_missing_is_not_verifiable():
    result = claims_mod.verify_claims([{"asset": "TLT", "expect": "down"}], {"TLT": None})
    assert result["verdict"] == "not_verifiable"
    assert result["hit_rate"] is None


def test_flat_respects_tolerance():
    claim = [{"asset": "SPY", "expect": "flat"}]
    assert claims_mod.verify_claims(claim, {"SPY": 0.001})["verdict"] == "verified"
    assert claims_mod.verify_claims(claim, {"SPY": 0.02})["verdict"] == "unverified"


# ---------------------------------------------------------------- 解析与口径同步


def test_parse_keeps_valid_claims_and_drops_bad_ones():
    raw = """{"category":"macro_policy","event_type":"monetary_policy","direction":"negative","importance":4,
    "impact":{"has_impact":true,"scope":"multi_asset","channel":"liquidity","horizon":"hours"},
    "reasoning":"加息 → 利率上行 → 久期资产承压 → 数小时",
    "claims":[{"asset":"tlt","expect":"down","mechanism":"实际利率上行","horizon":"hours"},
              {"asset":"DOGE","expect":"up","mechanism":"非法标的","horizon":"hours"},
              {"asset":"UUP","expect":"moon","mechanism":"非法方向","horizon":"hours"}],
    "rationale":{"event_type":"央行工具","direction":"紧缩","importance":"多资产"},
    "confidence":{"event_type":0.9,"direction":0.6,"impact":0.8}}"""
    parsed = labeler.parse_label_json(raw)
    assert parsed["ok"] is True
    assert len(parsed["claims"]) == 1
    assert parsed["claims"][0]["asset"] == "TLT"  # 小写归一
    assert parsed["claims"][0]["expect"] == "down"


def test_claim_assets_match_basket():
    """断言的资产取值域必须与篮子单一来源一致，防两套口径漂移。"""
    assert set(labeler.CLAIM_ASSETS) == set(cross.BASKET)


def test_claims_capped():
    many = ",".join(
        f'{{"asset":"SPY","expect":"up","mechanism":"m{i}","horizon":"hours"}}' for i in range(10)
    )
    raw = (
        '{"category":"macro_data","event_type":"macro_data","direction":"positive","importance":3,'
        '"impact":{"has_impact":true,"scope":"market_wide","channel":"risk_appetite","horizon":"hours"},'
        '"reasoning":"x","claims":[' + many + "],"
        '"rationale":{},"confidence":{}}'
    )
    parsed = labeler.parse_label_json(raw)
    assert len(parsed["claims"]) == labeler.MAX_CLAIMS


def test_prompt_dispatches_macro_vs_single_asset():
    """作用对象分派必须写在 prompt 里：宏观强制跨资产，单类别（量子攻击 BTC）不硬套宏观。"""
    prompt = labeler.build_user_prompt("量子计算威胁比特币安全", {"as_of": "2026-01-05"})
    assert "宏观型" in prompt and "单类别型" in prompt
    assert "量子计算威胁比特币" in prompt
    assert "不要硬套宏观资产" in prompt


# ---------------------------------------------------------------- 自行分类（unknown 放开）


def _payload(event_type: str) -> str:
    return (
        f'{{"category":"tech_innovation","event_type":"{event_type}",'
        '"direction":"negative","importance":3,'
        '"impact":{"has_impact":true,"scope":"single_asset","channel":"technicals","horizon":"days"},'
        '"reasoning":"量子计算进展 → 加密资产安全性担忧 → BTC 承压 → 数日",'
        '"claims":[{"asset":"BTC-USD","expect":"down","mechanism":"安全性折价","horizon":"days"}],'
        '"rationale":{"category":"技术风险","event_type":"技术风险类"},'
        '"confidence":{"category":0.9,"event_type":0.8}}'
    )


def test_novel_event_type_is_accepted_and_flagged():
    parsed = labeler.parse_label_json(_payload("tech_risk"))
    assert parsed["ok"] is True
    assert parsed["labels"]["event_type"] == "tech_risk"
    assert parsed["event_type_novel"] is True


def test_known_event_type_is_not_flagged_novel():
    parsed = labeler.parse_label_json(_payload("monetary_policy"))
    assert parsed["ok"] is True
    assert parsed["event_type_novel"] is False


def test_illegal_event_type_name_is_rejected():
    for bad in ("技术风险", "Tech Risk", "TECH_RISK", "a" * 30):
        assert labeler.parse_label_json(_payload(bad))["ok"] is False, bad


def test_unknown_still_allowed_for_true_noise():
    parsed = labeler.parse_label_json(_payload("unknown"))
    assert parsed["ok"] is True
    assert parsed["event_type_novel"] is False


def test_escaped_json_from_web_qwen_is_parsed():
    """网页千问会把整个 JSON 放进字符串再转义（``{\\"a\\":1}``），必须能解析。"""
    raw = _payload("tech_risk").replace('"', '\\"')
    parsed = labeler.parse_label_json(raw)
    assert parsed["ok"] is True
    assert parsed["labels"]["event_type"] == "tech_risk"
