# -*- coding: utf-8 -*-
"""独立影子 artifact、开关和旧估值隔离测试。"""

import copy
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import force_vector.forward_valuation.shadow as shadow_module
import pytest
from force_vector.forward_valuation.errors import ForwardValidationError
from force_vector.forward_valuation.shadow import (
    ENABLE_ENV,
    artifact_digest,
    build_shadow_artifact,
    write_shadow_artifacts,
)
from force_vector.forward_valuation.shadow import (
    main as shadow_main,
)
from force_vector.valuation.method_registry import METHOD_WEIGHTS
from force_vector.valuation.orchestrator import (
    build_macro_state,
    build_valuation_snapshot,
    compose_composite,
)
from force_vector.valuation.types import MethodResult
from test_forward_valuation_calculator import _payload


def test_shadow_artifact_is_deterministic_and_separate_from_v2(tmp_path):
    payload = _payload()
    first = build_shadow_artifact(payload)
    second = build_shadow_artifact(copy.deepcopy(payload))

    assert first == second
    assert first["schema"] == "valuation_forward.shadow.v1"
    assert first["forecast"]["schema"] == "valuation_forward.v1"
    assert first["input_sha256"] == artifact_digest(payload)
    assert "undervalued_score" not in json.dumps(first)
    assert first["decision_isolation"]["emits_trade_action"] is False

    paths = write_shadow_artifacts(first, tmp_path)
    assert paths["json"].exists() and paths["markdown"].exists()
    saved = json.loads(paths["json"].read_text(encoding="utf-8"))
    assert saved == first


def test_forward_is_not_registered_in_any_v2_method_weights():
    serialized = json.dumps(METHOD_WEIGHTS)
    assert "forward" not in serialized.lower()
    assert "target_price" not in serialized
    assert "expected_return" not in serialized


def test_readonly_snapshot_quality_is_attached_without_changing_forecast_schema():
    payload = _payload()
    quality = {
        "strict_pit_eligible": False,
        "degraded": ["market_data_stale:price"],
        "source_ids": ["coingecko"],
    }
    artifact = build_shadow_artifact(payload, data_quality=quality)
    assert artifact["data_quality"] == quality
    assert artifact["forecast"]["schema"] == "valuation_forward.v1"


def test_shadow_contains_compact_sensitivity_and_reverse_diagnostics(tmp_path):
    artifact = build_shadow_artifact(_payload())

    diagnostics = artifact["sensitivity"]
    assert diagnostics["schema"] == "valuation_forward.sensitivity.v1"
    assert {item["name"] for item in diagnostics["variations"]} >= {
        "base",
        "market_cap_-10%",
        "market_cap_+10%",
        "supply_-10%",
        "supply_+10%",
        "revenue_-10%",
        "revenue_+10%",
    }
    assert all("result" not in item for item in diagnostics["variations"])
    assert diagnostics["probability_transfers"]
    assert diagnostics["probability_transfers"][0]["source"] == "bull"
    assert diagnostics["probability_transfers"][0]["target"] == "bear"
    assert diagnostics["probability_transfers"][0]["amount"] == 0.1

    reverse = artifact["reverse_valuation"]
    assert reverse["status"] == "available"
    assert reverse["method"] == "current_market_cap / target_multiple"
    assert reverse["target_multiple"] == 150
    assert reverse["required_normalized_holder_revenue"] == pytest.approx(10000 / 150)
    assert reverse["registered_normalized_holder_revenue_mid"] == 100
    assert reverse["revenue_gap"] == pytest.approx(10000 / 150 - 100)

    paths = write_shadow_artifacts(artifact, tmp_path)
    markdown = paths["markdown"].read_text(encoding="utf-8")
    assert "market_cap_-10%" in markdown
    assert "probability:bull->bear:10%" in markdown
    assert "required_normalized_holder_revenue" in markdown
    assert "150" in markdown
    assert json.loads(paths["json"].read_text(encoding="utf-8")) == artifact


def test_markdown_includes_actual_observation_sources_and_pit_status(tmp_path):
    quality = {
        "strict_pit_eligible": False,
        "degraded": ["market_data_stale:price"],
        "source_ids": ["coingecko"],
        "observations": {
            "price": {
                "value": 100,
                "data_at": "2026-12-17",
                "source": "coingecko",
                "stale": True,
                "pit_eligible": False,
            }
        },
    }
    artifact = build_shadow_artifact(_payload(), data_quality=quality)
    paths = write_shadow_artifacts(artifact, tmp_path)
    markdown = paths["markdown"].read_text(encoding="utf-8")
    assert "coingecko" in markdown
    assert "2026-12-17" in markdown
    assert "strict_pit_eligible=False" in markdown
    assert "market_data_stale:price" in markdown


def test_cli_is_disabled_by_default_and_explicit_manual_override_is_auditable(
    tmp_path, monkeypatch
):
    assumption = tmp_path / "assumption.json"
    assumption.write_text(json.dumps(_payload()), encoding="utf-8")
    output = tmp_path / "artifacts"
    monkeypatch.delenv(ENABLE_ENV, raising=False)

    assert shadow_main([str(assumption), "--output-dir", str(output)]) == 0
    assert not output.exists()

    assert shadow_main([str(assumption), "--output-dir", str(output), "--allow-manual"]) == 0
    assert any(output.glob("*.json"))


def test_forward_enabled_or_disabled_does_not_change_existing_v2_snapshot():
    method = MethodResult(
        method="token_holder_p_f",
        available=True,
        raw=12.0,
        vertical_percentile=20.0,
        confidence=0.8,
    )

    def legacy_snapshot():
        composite = compose_composite(
            "crypto.defi",
            [method],
            quality={"score": 0.8, "available": True},
            evidence={"token_holder_p_f": {"data_quality": 0.5, "freshness": 0.9}},
        )
        return build_valuation_snapshot(
            symbol="UNI",
            asset_class="crypto",
            peer_group="crypto.defi",
            leader="UNI",
            as_of="2026-12-13",
            methods=[method],
            composite=composite,
            peer_center={"class_center": 42.0, "members_used": 2},
            macro=build_macro_state(),
            legacy_fundamental_pct=77.0,
            technical_pct=66.0,
            legacy_confidence=0.4,
            enabled=True,
        )

    before = legacy_snapshot()
    build_shadow_artifact(_payload())
    after = legacy_snapshot()
    assert before == after
    assert before["composite"]["composite_allowed"] is True
    assert before["composite"]["undervalued_score"] == pytest.approx(0.6)
    assert before["composite"]["weights"]["token_holder_p_f"] == 1.0
    assert sum(before["composite"]["weights"].values()) == pytest.approx(1.0)
    assert "forward" not in json.dumps(before).lower()


def test_same_input_with_changed_data_quality_cannot_overwrite(tmp_path):
    first = build_shadow_artifact(_payload())
    paths = write_shadow_artifacts(first, tmp_path)
    second = build_shadow_artifact(
        _payload(), data_quality={"strict_pit_eligible": False, "degraded": ["new_conflict"]}
    )

    with pytest.raises(ForwardValidationError, match="immutable"):
        write_shadow_artifacts(second, tmp_path)
    saved = json.loads(paths["json"].read_text(encoding="utf-8"))
    assert saved["data_quality"] == {}
    assert saved["artifact_sha256"] == first["artifact_sha256"]


def test_f1_tampered_decision_isolation_with_original_digest_is_rejected(tmp_path):
    artifact = build_shadow_artifact(_payload())
    tampered = copy.deepcopy(artifact)
    tampered["decision_isolation"]["emits_trade_action"] = True

    with pytest.raises(ForwardValidationError, match="artifact_sha256"):
        write_shadow_artifacts(tampered, tmp_path)

    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "flag",
    ["participates_in_v2_composite", "participates_in_allowed_list", "emits_trade_action"],
)
def test_f1_tampered_decision_isolation_with_recomputed_digest_is_still_rejected(tmp_path, flag):
    artifact = build_shadow_artifact(_payload())
    tampered = copy.deepcopy(artifact)
    tampered["decision_isolation"][flag] = True
    tampered["artifact_sha256"] = artifact_digest(
        {key: value for key, value in tampered.items() if key != "artifact_sha256"}
    )

    with pytest.raises(ForwardValidationError, match="decision_isolation|emits_trade_action"):
        write_shadow_artifacts(tampered, tmp_path)

    assert list(tmp_path.iterdir()) == []


def test_f1_existing_json_tampering_is_rejected_even_with_original_digest(tmp_path):
    artifact = build_shadow_artifact(_payload())
    paths = write_shadow_artifacts(artifact, tmp_path)
    saved = json.loads(paths["json"].read_text(encoding="utf-8"))
    saved["decision_isolation"]["emits_trade_action"] = True
    paths["json"].write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
    original_markdown = paths["markdown"].read_bytes()

    with pytest.raises(ForwardValidationError, match="digest|canonical"):
        write_shadow_artifacts(artifact, tmp_path)

    assert json.loads(paths["json"].read_text(encoding="utf-8")) == saved
    assert paths["markdown"].read_bytes() == original_markdown


def test_f1_existing_markdown_tampering_is_rejected_and_not_replaced(tmp_path):
    artifact = build_shadow_artifact(_payload())
    paths = write_shadow_artifacts(artifact, tmp_path)
    paths["markdown"].write_text("# tampered\n", encoding="utf-8")
    original_json = paths["json"].read_bytes()

    with pytest.raises(ForwardValidationError, match="markdown|Markdown"):
        write_shadow_artifacts(artifact, tmp_path)

    assert paths["markdown"].read_text(encoding="utf-8") == "# tampered\n"
    assert paths["json"].read_bytes() == original_json


def test_f1_identical_repeat_write_is_idempotent_without_replacing_files(tmp_path):
    artifact = build_shadow_artifact(_payload())
    first = write_shadow_artifacts(artifact, tmp_path)
    original = {path: (path.stat().st_ino, path.read_bytes()) for path in first.values()}

    second = write_shadow_artifacts(copy.deepcopy(artifact), tmp_path)

    assert second == first
    for path, (inode, content) in original.items():
        assert path.stat().st_ino == inode
        assert path.read_bytes() == content


def test_f1_concurrent_identical_writes_create_once_and_succeed(tmp_path):
    artifact = build_shadow_artifact(_payload())
    barrier = Barrier(2)

    def concurrent_write():
        barrier.wait(timeout=5)
        return write_shadow_artifacts(artifact, tmp_path)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(concurrent_write) for _ in range(2)]
        results = [future.result(timeout=15) for future in futures]

    assert results[0] == results[1]
    assert len(list(tmp_path.glob("*.json"))) == 1
    assert len(list(tmp_path.glob("*.md"))) == 1


def test_f1_same_canonical_json_with_different_formatting_is_idempotent(tmp_path):
    artifact = build_shadow_artifact(_payload())
    paths = write_shadow_artifacts(artifact, tmp_path)
    compact = json.dumps(artifact, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    paths["json"].write_text(compact, encoding="utf-8")
    inode = paths["json"].stat().st_ino

    result = write_shadow_artifacts(artifact, tmp_path)

    assert result["json"].read_text(encoding="utf-8") == compact
    assert result["json"].stat().st_ino == inode


def test_f1_duplicate_json_keys_cannot_hide_tampered_content(tmp_path):
    artifact = build_shadow_artifact(_payload())
    paths = write_shadow_artifacts(artifact, tmp_path)
    raw = paths["json"].read_text(encoding="utf-8")
    duplicate = raw.replace(
        '"emits_trade_action": false,',
        '"emits_trade_action": true,\n' '    "emits_trade_action": false,',
        1,
    )
    assert duplicate != raw
    paths["json"].write_text(duplicate, encoding="utf-8")

    with pytest.raises(ForwardValidationError, match="duplicate|canonical|immutable"):
        write_shadow_artifacts(artifact, tmp_path)


def test_f1_numeric_type_change_with_recomputed_digest_is_not_canonical_match(tmp_path):
    artifact = build_shadow_artifact(
        _payload(), data_quality={"observations": {"price": {"value": 100}}}
    )
    paths = write_shadow_artifacts(artifact, tmp_path)
    existing = copy.deepcopy(artifact)
    existing["data_quality"]["observations"]["price"]["value"] = 100.0
    existing["artifact_sha256"] = artifact_digest(
        {key: value for key, value in existing.items() if key != "artifact_sha256"}
    )
    paths["json"].write_text(json.dumps(existing, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(ForwardValidationError, match="immutable|different|canonical"):
        write_shadow_artifacts(artifact, tmp_path)

    assert json.loads(paths["json"].read_text(encoding="utf-8")) == existing


def test_f1_concurrent_different_contents_same_version_never_overwrite(tmp_path):
    first = build_shadow_artifact(_payload())
    second = copy.deepcopy(first)
    second["data_quality"] = {"degraded": ["concurrent_different_content"]}
    second["artifact_sha256"] = artifact_digest(
        {key: value for key, value in second.items() if key != "artifact_sha256"}
    )
    barrier = Barrier(2)

    def concurrent_write(artifact):
        barrier.wait(timeout=5)
        try:
            return ("ok", write_shadow_artifacts(artifact, tmp_path))
        except ForwardValidationError as exc:
            return ("rejected", str(exc))

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(concurrent_write, artifact) for artifact in (first, second)]
        results = [future.result(timeout=15) for future in futures]

    assert sorted(status for status, _ in results) == ["ok", "rejected"]
    saved = json.loads(next(tmp_path.glob("*.json")).read_text(encoding="utf-8"))
    assert saved["artifact_sha256"] in {first["artifact_sha256"], second["artifact_sha256"]}
    assert saved["data_quality"] in ({}, {"degraded": ["concurrent_different_content"]})


def test_f1_different_content_cannot_replace_existing_version(tmp_path):
    first = build_shadow_artifact(_payload())
    paths = write_shadow_artifacts(first, tmp_path)
    second = copy.deepcopy(first)
    second["data_quality"] = {"degraded": ["different_content"]}
    second["artifact_sha256"] = artifact_digest(
        {key: value for key, value in second.items() if key != "artifact_sha256"}
    )
    original_json = paths["json"].read_bytes()
    original_markdown = paths["markdown"].read_bytes()

    with pytest.raises(ForwardValidationError, match="immutable|different"):
        write_shadow_artifacts(second, tmp_path)

    assert paths["json"].read_bytes() == original_json
    assert paths["markdown"].read_bytes() == original_markdown


def test_f1_temporary_files_are_cleaned_after_failed_creation(tmp_path):
    artifact = build_shadow_artifact(_payload())
    output = tmp_path / "artifacts"
    output.mkdir()
    target = output / "xmp_hypothetical-assumption-001.json"
    target.write_text("different", encoding="utf-8")

    with pytest.raises(ForwardValidationError):
        write_shadow_artifacts(artifact, output)

    assert sorted(path.name for path in output.iterdir()) == [target.name]
    assert not [path for path in output.iterdir() if path.name.startswith(".")]


@pytest.mark.parametrize("kind", ["json", "markdown"])
def test_f1_existing_symlink_artifact_is_rejected_without_writing_target(tmp_path, kind):
    artifact = build_shadow_artifact(_payload())
    paths = write_shadow_artifacts(artifact, tmp_path)
    target = paths[kind]
    original = target.read_bytes()
    outside = tmp_path / f"outside-{kind}"
    outside.write_bytes(original)
    target.unlink()
    os.symlink(outside, target)

    with pytest.raises(ForwardValidationError, match="symlink|symbolic"):
        write_shadow_artifacts(artifact, tmp_path)

    assert outside.read_bytes() == original


@pytest.mark.parametrize(
    ("field", "unsafe_value"),
    [
        ("asset", "../escaped"),
        ("asset", "/tmp/absolute"),
        ("asset", "nested/asset"),
        ("asset", "back\\slash"),
        ("asset", "bad\x00asset"),
        ("asset", ".hidden"),
        ("asset", "."),
        ("asset", ".."),
        ("asset", ""),
        ("asset", "a" * 129),
        ("asset", "资产"),
        ("assumption_version", "."),
        ("assumption_version", ".."),
        ("assumption_version", "a/../../escape"),
        ("assumption_version", "bad version"),
        ("assumption_version", "nested/version"),
    ],
)
def test_f2_unsafe_filename_components_are_rejected_before_writing(tmp_path, field, unsafe_value):
    artifact = build_shadow_artifact(_payload())
    artifact["forecast"][field] = unsafe_value
    artifact["artifact_sha256"] = artifact_digest(
        {key: value for key, value in artifact.items() if key != "artifact_sha256"}
    )
    output = tmp_path / "artifacts"
    output.mkdir()
    (tmp_path / "nested").mkdir()
    (tmp_path / "a").mkdir()
    absolute_targets = [
        Path("/tmp/absolute-assumption-001.json"),
        Path("/tmp/absolute-assumption-001.md"),
    ]
    existed = {path: path.exists() for path in absolute_targets}

    try:
        with pytest.raises(
            (ForwardValidationError, ValueError), match="filename|asset|assumption_version|path"
        ):
            write_shadow_artifacts(artifact, output)
    finally:
        for path in absolute_targets:
            if not existed[path] and path.is_file():
                path.unlink()

    assert not (tmp_path / "escaped-assumption-001.json").exists()
    assert not (tmp_path / "escaped-assumption-001.md").exists()


def test_f2_valid_hypothetical_name_and_output_root_symlink_are_allowed(tmp_path):
    payload = _payload()
    payload["assumption_version"] = "hypothetical-001"
    artifact = build_shadow_artifact(payload)
    real_output = tmp_path / "real-output"
    real_output.mkdir()
    output_link = tmp_path / "output-link"
    os.symlink(real_output, output_link)

    paths = write_shadow_artifacts(artifact, output_link)

    assert paths["json"].name == "xmp_hypothetical-hypothetical-001.json"
    assert paths["markdown"].name == "xmp_hypothetical-hypothetical-001.md"
    assert paths["json"].parent == real_output.resolve()
    assert paths["json"].is_file() and paths["markdown"].is_file()


def test_f8_nested_forbidden_field_in_data_quality_is_rejected():
    quality = {
        "observations": {
            "price": {
                "value": 100,
                "nested": {"position_size": 10},
            }
        }
    }

    with pytest.raises(ForwardValidationError, match="data_quality|position_size|forbidden"):
        build_shadow_artifact(_payload(), data_quality=quality)


def test_strict_pit_claim_requires_complete_vintage_evidence():
    with pytest.raises(ForwardValidationError, match="strict PIT|vintage"):
        build_shadow_artifact(_payload(), data_quality={"strict_pit_eligible": True})

    quality = {
        "strict_pit_eligible": True,
        "source_ids": ["coingecko"],
        "observations": {
            field: {
                "value": 100,
                "source": "coingecko",
                "pit_eligible": True,
                "vintage_evidence": {
                    "vintage_id": f"vintage-{field}",
                    "source_id": "coingecko",
                    "first_visible_at": "2026-12-02T00:00:00Z",
                    "retrieved_at": "2026-12-03T00:00:00Z",
                    "revision_id": "rev-1",
                },
            }
            for field in ("price", "market_cap", "circulating_supply")
        },
    }
    artifact = build_shadow_artifact(_payload(), data_quality=quality)
    assert artifact["data_quality"]["strict_pit_eligible"] is True

    quality["observations"]["price"]["vintage_evidence"][
        "first_visible_at"
    ] = "2027-01-01T00:00:00Z"
    with pytest.raises(ForwardValidationError, match="after as_of|first_visible"):
        build_shadow_artifact(_payload(), data_quality=quality)


def test_f5_future_observation_business_time_and_quality_identity_are_rejected():
    quality = {
        "strict_pit_eligible": False,
        "as_of": "2026-12-18",
        "observations": {
            "price": {
                "value": 100,
                "data_at": "2026-12-19",
                "provenance": {"business_timestamp": 1797724800},
            }
        },
    }
    with pytest.raises(ForwardValidationError, match="data_at.*after as_of"):
        build_shadow_artifact(_payload(), data_quality=quality)

    quality["observations"]["price"]["data_at"] = "2026-12-18"
    quality["observations"]["price"]["provenance"]["business_timestamp"] = "2026-12-19T00:00:00Z"
    with pytest.raises(ForwardValidationError, match="business_timestamp.*after as_of"):
        build_shadow_artifact(_payload(), data_quality=quality)

    quality["observations"]["price"]["provenance"]["business_timestamp"] = 1797638400
    quality["as_of"] = "2026-12-17"
    with pytest.raises(ForwardValidationError, match="data_quality.as_of.*match"):
        build_shadow_artifact(_payload(), data_quality=quality)

    quality["as_of"] = "2026-12-18"
    quality["snapshot_at"] = "2026-12-19T00:00:00Z"
    with pytest.raises(ForwardValidationError, match="snapshot_at.*after as_of"):
        build_shadow_artifact(_payload(), data_quality=quality)


def test_missing_optional_supply_observation_null_is_preserved():
    quality = {
        "strict_pit_eligible": False,
        "degraded": ["total_supply_unavailable"],
        "observations": {"total_supply": None},
    }
    artifact = build_shadow_artifact(_payload(), data_quality=quality)
    assert artifact["data_quality"]["observations"]["total_supply"] is None
    assert "total_supply_unavailable" in artifact["forecast"]["quality"]["degraded"]


def test_f8_forbidden_field_in_final_diagnostic_artifact_is_rejected(monkeypatch):
    monkeypatch.setattr(
        shadow_module,
        "_reverse_valuation",
        lambda forecast: {"status": "unavailable", "nested": {"exit_rules": []}},
    )

    with pytest.raises(ForwardValidationError, match="artifact|exit_rules|forbidden"):
        build_shadow_artifact(_payload())
