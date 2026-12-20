"""输出消费契约自检：契约文件 ↔ 产物 schema ↔ 真实产物 三方一致。

目的：其他域按 `cycle_forecast.consumer@1.0.0` 接入时，契约不会悄悄漂移。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parents[2]
C62 = BASE / "62-周期理论研究"
CONTRACT_PATH = C62 / "config" / "cycle_forecast_consumer_contract.v1.json"
SCHEMA_PATH = C62 / "schemas" / "cycle_forecast.v1.schema.json"
DOC_PATH = C62 / "CONTRACT-62-cycle_forecast-consumer-v1.md"
ARTIFACT_PATH = BASE / "40-周期神经网络系统" / "cycle_forecast.json"
FRONTEND_LIB = BASE / "3.1-FRONTEND" / "src" / "lib" / "cycle-forecast.ts"

FORBIDDEN_KEYS = ("point_date", "next_turn", "target_price", "expected_return")


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def contract() -> dict:
    assert CONTRACT_PATH.is_file(), "输出契约缺失"
    return _load(CONTRACT_PATH)


@pytest.fixture(scope="module")
def schema() -> dict:
    return _load(SCHEMA_PATH)


def test_contract_identity(contract: dict):
    assert contract["contract_id"] == "cycle_forecast.consumer"
    assert contract["contract_version"] == "1.0.0"
    assert contract["artifact_schema"] == "cycle_forecast.v1"
    assert contract["owner"] == "62-周期理论研究"
    assert DOC_PATH.is_file()
    assert "cycle_forecast.consumer@1.0.0" in DOC_PATH.read_text(encoding="utf-8")


def test_fields_match_schema_exactly(contract: dict, schema: dict):
    """契约字段与产物 schema 的顶层层级一一对应，防止漏字段/多字段。"""
    assert set(contract["fields"]) == set(schema["properties"])
    assert set(contract["required"]) == set(schema["required"])
    for name in schema["required"]:
        assert contract["fields"][name]["stability"] == "stable", f"{name} 应为 stable"


def test_freshness_matches_implementation(contract: dict):
    assert contract["freshness"]["max_age_days"] == 180
    assert contract["freshness"]["expired_reason"] == "artifact_expired"
    src = FRONTEND_LIB.read_text(encoding="utf-8")
    assert "FORECAST_MAX_AGE_DAYS = 180" in src, "前端有效期常量与契约不一致"


def test_access_matrix_red_lines(contract: dict):
    access = {row["consumer"]: row for row in contract["access"]}

    # 3.1 只走 HTTP
    assert access["3.1-FRONTEND"]["allowed"] is True
    assert access["3.1-FRONTEND"]["mode"] == "http"
    assert access["3.1-FRONTEND"]["file_read"] is False

    # 交易/监控域一律禁止
    for domain in ("23-", "11-", "6-TRADING", "15-监控告警系统"):
        assert access[domain]["allowed"] is False, f"{domain} 必须禁止"
        assert access[domain]["file_read"] is False

    # 42/43/50 禁止直读
    for domain in ("42-", "43-", "50-"):
        assert access[domain]["allowed"] is False
        assert access[domain]["file_read"] is False

    # 未知域默认禁止
    assert access["other"]["allowed"] is False


def test_invariants_and_forbidden_keys(contract: dict):
    ids = {item["id"] for item in contract["invariants"]}
    assert ids == {f"I{i}" for i in range(1, 9)}
    blob = json.dumps(contract, ensure_ascii=False)
    for token in ("direction", "target_price", "expected_return", "macro_constraint.caps"):
        assert token in blob, f"契约未固化禁止项：{token}"
    assert contract["compatibility"]["breaking_requires"] == "cycle_forecast.v2"
    assert contract["compatibility"]["consumer_must_ignore_unknown_fields"] is True


def test_enums_cover_api_and_artifact(contract: dict):
    assert contract["enums"]["api.status"] == ["ok", "stale", "not_ready"]
    assert set(contract["enums"]["windows[].status"]) >= {
        "scheduled",
        "open",
        "expired",
        "not_scored",
    }
    assert set(contract["enums"]["allocation.status"]) >= {"available", "unavailable", "stale"}


@pytest.mark.skipif(not ARTIFACT_PATH.exists(), reason="产物未生成（本地未跑引擎）")
def test_artifact_conforms_to_contract(contract: dict, schema: dict):
    import jsonschema

    artifact = _load(ARTIFACT_PATH)
    assert artifact["schema"] == contract["artifact_schema"]

    jsonschema.validate(instance=artifact, schema=schema)

    # 不变量在真实产物上抽样验证
    assert artifact["not_a_forecast"] is True
    assert all(phase.get("direction") is None for phase in artifact["phases"])
    assert artifact["allocation"].get("kondratieff_constraint") is None
    assert all(window["counts_weight"] is False for window in artifact["windows"])
    assert all(row["apply_scope"] == "display_only" for row in artifact["asset_map"])

    blob = json.dumps(artifact, ensure_ascii=False)
    for key in FORBIDDEN_KEYS:
        assert key not in blob, f"产物出现禁止键：{key}"
