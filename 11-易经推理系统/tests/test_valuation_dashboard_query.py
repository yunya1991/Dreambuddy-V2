# -*- coding: utf-8 -*-
"""资产估值只读 dashboard 查询层契约测试。"""

import json
from pathlib import Path

import pytest
from force_vector.valuation import dashboard_query as dq

SCHEMA = "valuation_v2.snapshot.v1"


def _registry(tmp_path: Path) -> Path:
    payload = {
        "schema_version": "1.0",
        "updated_at": "2026-12-14",
        "min_members": 1,
        "peer_groups": [
            {
                "name": "crypto.l1_btc",
                "asset_class": "crypto",
                "leader": "BTC",
                "members": ["BTC", "ETH"],
            },
            {
                "name": "etf.broad",
                "asset_class": "us_etf",
                "leader": "SPY",
                "members": ["SPY"],
            },
        ],
        "pending_registration": [
            {"peer_group": "crypto.defi", "symbols": ["CRV"], "reason": "pending"}
        ],
    }
    path = tmp_path / "peer_groups.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _coverage() -> dict:
    return {
        "schema": "coverage_matrix.v1",
        "generated_at": "2026-12-14T00:00:00+00:00",
        "min_members": 1,
        "g1_close_ratio": 0.6,
        "summary": {},
        "groups": [
            {
                "peer_group": "crypto.l1_btc",
                "asset_class": "crypto",
                "leader": "BTC",
                "member_count": 2,
                "min_members_ok": True,
                "closure_ratio": 0.5,
                "vertical_ratio": 0.0,
                "closed": False,
                "status": "partial",
                "members": {
                    "BTC": {
                        "capabilities": {},
                        "methods": {"nvt": True, "vertical": False},
                        "real_method_count": 1,
                        "has_vertical": False,
                    },
                    "ETH": {
                        "capabilities": {},
                        "methods": {"nvt": False, "vertical": False},
                        "real_method_count": 0,
                        "has_vertical": False,
                    },
                },
            },
            {
                "peer_group": "etf.broad",
                "asset_class": "us_etf",
                "leader": "SPY",
                "member_count": 1,
                "min_members_ok": True,
                "closure_ratio": 0.0,
                "vertical_ratio": 0.0,
                "closed": False,
                "status": "no_source",
                "members": {
                    "SPY": {
                        "capabilities": {},
                        "methods": {"flow": False, "vertical": False},
                        "real_method_count": 0,
                        "has_vertical": False,
                    }
                },
            },
        ],
        "pending": [{"peer_group": "crypto.defi", "symbols": ["CRV"], "reason": "pending"}],
    }


def _v2(*, allowed: bool = True, status: str = "shadow", schema: str = SCHEMA):
    return {
        "schema": schema,
        "status": status,
        "symbol": "BTC",
        "asset_class": "crypto",
        "peer_group": "crypto.l1_btc",
        "leader": "BTC",
        "as_of": "2026-12-14",
        "macro": {"enabled": False, "macro_support": 0.0, "degraded": ["macro_disabled"]},
        "peer_center": {},
        "methods": [],
        "composite": {
            "schema": "valuation_v2.composite.v1",
            "weighted_percentile": 20.0 if allowed else None,
            "undervalued_score": 0.6 if allowed else None,
            "interval": [0.2, 0.8] if allowed else None,
            "interval_basis": "block_bootstrap" if allowed else None,
            "real_weight_ratio": 1.0,
            "post_cap_real_weight_ratio": 1.0,
            "imputed_weight_ratio": 0.0,
            "quality_score": 0.8,
            "quality_gate": 1.0,
            "evidence_confidence": 0.8,
            "composite_allowed": allowed,
            "blockers": [] if allowed else ["real_weight_below_50pct"],
            "degraded": [] if allowed else ["no_usable_percentile"],
            "weights": {},
        },
        "data_quality": "partial",
        "degraded": [],
        "health": {"coverage_ratio": 0.5, "composite_allowed": allowed},
    }


def _write_snapshot(directory: Path, date: str = "20261214", coins=None) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"bdsm_snapshot_{date}.json"
    payload = {
        "snapshot_date": f"{date[:4]}-{date[4:6]}-{date[6:]}",
        "generated_at": f"{date[:4]}-{date[4:6]}-{date[6:]}T01:00:00+00:00",
        "coins": coins if coins is not None else {},
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _overview(tmp_path: Path, **kwargs):
    options = {
        "snapshot_dir": str(tmp_path / "snapshots"),
        "registry_path": str(_registry(tmp_path)),
        "coverage_loader": lambda _dal: _coverage(),
    }
    options.update(kwargs)
    return dq.build_overview(**options)


def test_overview_contains_registered_assets_but_not_pending(tmp_path):
    result = _overview(tmp_path)
    assert [item["symbol"] for item in result["items"]] == ["BTC", "ETH", "SPY"]
    assert result["summary"]["registered_asset_count"] == 3
    assert all(item["symbol"] != "CRV" for item in result["items"])


def test_missing_v2_never_falls_back_to_legacy_50(tmp_path):
    _write_snapshot(
        tmp_path / "snapshots",
        coins={"BTC": {"valuation_percentile": 50.0}, "ETH": {"valuation_percentile": 50.0}},
    )
    result = _overview(tmp_path)
    by_symbol = {item["symbol"]: item for item in result["items"]}
    for symbol in ("BTC", "ETH"):
        assert by_symbol[symbol]["status"] == "not_emitted"
        assert by_symbol[symbol]["weighted_percentile"] is None
        assert by_symbol[symbol]["undervalued_score"] is None
    assert by_symbol["SPY"]["status"] == "method_not_configured"
    assert result["summary"]["allowed_count"] == 0


def test_not_allowed_composite_has_no_official_values(tmp_path):
    _write_snapshot(
        tmp_path / "snapshots",
        coins={"BTC": {"valuation_v2": _v2(allowed=False)}},
    )
    result = _overview(tmp_path)
    btc = next(item for item in result["items"] if item["symbol"] == "BTC")
    assert btc["status"] == "not_allowed"
    assert btc["primary_blocker"] == "real_weight_below_50pct"
    assert btc["weighted_percentile"] is None
    assert btc["undervalued_score"] is None
    assert result["summary"]["allowed_count"] == 0


@pytest.mark.parametrize(
    ("schema", "status", "expected_reason"),
    [
        ("valuation_v2.snapshot.v1", "disabled", "v2_disabled"),
        ("valuation_v0.snapshot.v1", "shadow", "schema_unsupported"),
    ],
)
def test_disabled_and_unsupported_payloads_are_not_allowed(
    tmp_path, schema, status, expected_reason
):
    payload = _v2(schema=schema, status=status)
    _write_snapshot(tmp_path / "snapshots", coins={"BTC": {"valuation_v2": payload}})
    result = _overview(tmp_path)
    btc = next(item for item in result["items"] if item["symbol"] == "BTC")
    assert btc["status"] == "not_allowed"
    assert expected_reason in btc["blockers"]


def test_allowed_shadow_payload_is_counted_and_returned(tmp_path):
    payload = _v2()
    _write_snapshot(tmp_path / "snapshots", coins={"BTC": {"valuation_v2": payload}})
    result = _overview(tmp_path)
    btc = next(item for item in result["items"] if item["symbol"] == "BTC")
    assert btc["status"] == "allowed"
    assert btc["weighted_percentile"] == 20.0
    assert btc["undervalued_score"] == 0.6
    assert btc["interval"] == [0.2, 0.8]
    assert result["summary"]["allowed_count"] == 1


def test_latest_snapshot_selected_by_snapshot_date(tmp_path):
    _write_snapshot(
        tmp_path / "snapshots",
        date="20261213",
        coins={"BTC": {"valuation_v2": _v2()}},
    )
    _write_snapshot(
        tmp_path / "snapshots",
        date="20261214",
        coins={"BTC": {"valuation_percentile": 50.0}},
    )
    result = _overview(tmp_path)
    assert result["source"]["snapshot_date"] == "2026-12-14"
    assert result["summary"]["allowed_count"] == 0


def test_corrupt_latest_snapshot_fails_instead_of_using_old_file(tmp_path):
    snapshots = tmp_path / "snapshots"
    _write_snapshot(snapshots, date="20261213", coins={"BTC": {"valuation_v2": _v2()}})
    latest = snapshots / "bdsm_snapshot_20261214.json"
    latest.write_text("{broken", encoding="utf-8")
    with pytest.raises(dq.DashboardQueryError) as exc:
        _overview(tmp_path)
    assert exc.value.code == "latest_snapshot_invalid"
    assert exc.value.http_status == 503


def test_one_invalid_asset_payload_does_not_block_others(tmp_path):
    good = _v2()
    _write_snapshot(
        tmp_path / "snapshots",
        coins={"BTC": {"valuation_v2": []}, "ETH": {"valuation_v2": good}},
    )
    # ETH payload symbol mismatch must not be trusted as BTC identity.
    result = _overview(tmp_path)
    by_symbol = {item["symbol"]: item for item in result["items"]}
    assert by_symbol["BTC"]["status"] == "not_allowed"
    assert "invalid_v2_payload" in by_symbol["BTC"]["blockers"]
    assert by_symbol["ETH"]["status"] == "not_allowed"
    assert "symbol_mismatch" in by_symbol["ETH"]["blockers"]


def test_coverage_excludes_inapplicable_vertical_and_computes_pending_history(tmp_path):
    result = _overview(tmp_path)
    summary = result["summary"]
    # BTC: nvt true + vertical false; ETH: both false. SPY only flow counts;
    # its vertical check is not applicable. Total = 5, true = 1.
    assert summary["coverage"] == {
        "covered_methods": 1,
        "applicable_methods": 5,
        "ratio": 0.2,
    }
    assert summary["pending_history_count"] == 2
    by_symbol = {item["symbol"]: item for item in result["items"]}
    assert by_symbol["SPY"]["vertical_required"] is False
    assert by_symbol["SPY"]["coverage"]["applicable_methods"] == 1


def test_zero_applicable_checks_have_null_ratio(tmp_path):
    matrix = _coverage()
    for group in matrix["groups"]:
        for member in group["members"].values():
            member["methods"] = {}

    result = dq.build_overview(
        snapshot_dir=str(tmp_path / "none"),
        registry_path=str(_registry(tmp_path)),
        coverage_loader=lambda _dal: matrix,
    )
    assert result["summary"]["coverage"]["ratio"] is None
    assert result["items"][0]["coverage"]["ratio"] is None


def test_empty_coverage_methods_do_not_override_adapter_availability(tmp_path):
    matrix = _coverage()
    for group in matrix["groups"]:
        for member in group["members"].values():
            member["methods"] = {}

    result = dq.build_overview(
        snapshot_dir=str(tmp_path / "none"),
        registry_path=str(_registry(tmp_path)),
        coverage_loader=lambda _dal: matrix,
    )
    by_symbol = {item["symbol"]: item for item in result["items"]}
    assert by_symbol["BTC"]["status"] == "not_emitted"
    assert by_symbol["SPY"]["status"] == "method_not_configured"


def test_overview_filters_and_invalid_status(tmp_path):
    _write_snapshot(tmp_path / "snapshots", coins={"BTC": {"valuation_v2": _v2()}})
    allowed = _overview(tmp_path, status="allowed")
    assert [item["symbol"] for item in allowed["items"]] == ["BTC"]
    assert allowed["summary"]["registered_asset_count"] == 3

    search = _overview(tmp_path, q=" btc ")
    assert [item["symbol"] for item in search["items"]] == ["BTC"]

    etfs = _overview(tmp_path, asset_class="us_etf")
    assert [item["symbol"] for item in etfs["items"]] == ["SPY"]

    with pytest.raises(dq.DashboardQueryError) as exc:
        _overview(tmp_path, status="bogus")
    assert exc.value.code == "invalid_status"
    assert exc.value.http_status == 400

    with pytest.raises(dq.DashboardQueryError):
        _overview(tmp_path, q="x" * 65)


def test_unsupported_backtest_schema_is_invalid(tmp_path):
    path = tmp_path / "report.json"
    path.write_text(
        json.dumps(
            {"schema": "unknown.report.v99", "status": "evaluated"},
        ),
        encoding="utf-8",
    )
    result = dq.build_hypotheses(report_path=str(path))
    assert result["status"] == "report_invalid"


def test_coverage_failure_keeps_items_and_nulls_dependent_kpis(tmp_path):
    def broken(_dal):
        raise dq.DashboardQueryError("dal_unavailable", "read failed", 503)

    result = _overview(tmp_path, coverage_loader=broken)
    assert len(result["items"]) == 3
    assert result["summary"]["coverage"] is None
    assert result["summary"]["pending_history_count"] is None
    assert result["summary"]["coverage_error"] == "dal_unavailable"


def test_detail_requires_registered_symbol_and_returns_full_snapshot(tmp_path):
    _write_snapshot(tmp_path / "snapshots", coins={"BTC": {"valuation_v2": _v2()}})
    detail = dq.build_detail(
        "btc",
        snapshot_dir=str(tmp_path / "snapshots"),
        registry_path=str(_registry(tmp_path)),
        coverage_loader=lambda _dal: _coverage(),
    )
    assert detail["symbol"] == "BTC"
    assert detail["as_of"] == "2026-12-14"
    assert detail["data_quality"] == "partial"
    assert detail["weighted_percentile"] == 20.0
    assert detail["snapshot"]["composite"]["weighted_percentile"] == 20.0

    with pytest.raises(dq.DashboardQueryError) as missing:
        dq.build_detail("UNKNOWN", registry_path=str(_registry(tmp_path)))
    assert missing.value.code == "symbol_not_registered"
    assert missing.value.http_status == 404

    with pytest.raises(dq.DashboardQueryError) as invalid:
        dq.validate_symbol("BTC/../etc")
    assert invalid.value.code == "invalid_symbol"
    assert invalid.value.http_status == 400


def test_detail_adapter_unconfigured_has_consistent_primary_blocker(tmp_path):
    detail = dq.build_detail(
        "SPY",
        snapshot_dir=str(tmp_path / "empty-snapshots"),
        registry_path=str(_registry(tmp_path)),
        coverage_loader=lambda _dal: _coverage(),
    )
    assert detail["status"] == "method_not_configured"
    assert detail["blockers"] == ["asset_adapter_unavailable"]
    assert detail["primary_blocker"] == "asset_adapter_unavailable"


def test_detail_metal_without_snapshot_is_not_emitted_not_unconfigured(tmp_path):
    import json as _json

    registry_path = _registry(tmp_path)
    payload = _json.loads(registry_path.read_text(encoding="utf-8"))
    payload["peer_groups"].append(
        {
            "name": "precious_metal.anchor",
            "asset_class": "precious_metal",
            "leader": "XAU",
            "members": ["XAU", "XAG", "XPT", "XPD"],
        }
    )
    registry_path.write_text(json.dumps(payload), encoding="utf-8")
    detail = dq.build_detail(
        "XAU",
        snapshot_dir=str(tmp_path / "empty-snapshots"),
        registry_path=str(registry_path),
        coverage_loader=lambda _dal: _coverage(),
        on_demand_computer=None,
    )
    assert detail["status"] == "not_emitted"
    assert detail["blockers"] == []


def test_detail_on_demand_traditional_asset_is_not_snapshot_allowed(tmp_path):
    registry_path = _registry(tmp_path)
    payload = json.loads(registry_path.read_text(encoding="utf-8"))
    payload["peer_groups"].append(
        {
            "name": "rates_credit.tlt",
            "asset_class": "rates_credit",
            "leader": "TLT",
            "members": ["TLT"],
        }
    )
    registry_path.write_text(json.dumps(payload), encoding="utf-8")
    computed = {
        "schema": "valuation_v2.snapshot.v1",
        "status": "shadow",
        "symbol": "TLT",
        "asset_class": "rates_credit",
        "as_of": "2026-12-16",
        "methods": [
            {
                "method": "real_rate",
                "available": True,
                "vertical_percentile": 12.5,
                "data_at": "2026-12-15",
            }
        ],
        "composite": {
            "composite_allowed": True,
            "weighted_percentile": 12.5,
            "undervalued_score": 0.7,
            "weights": {"real_rate": 1.0},
            "used_methods": ["real_rate"],
            "blockers": [],
            "degraded": [],
        },
        "data_quality": "partial",
        "degraded": ["short_history"],
        "health": {"available_methods": 1},
    }
    calls = []

    def compute(symbol, **kwargs):
        calls.append((symbol, kwargs))
        return computed

    detail = dq.build_detail(
        "TLT",
        snapshot_dir=str(tmp_path / "empty-snapshots"),
        registry_path=str(registry_path),
        coverage_loader=lambda _dal: _coverage(),
        on_demand_computer=compute,
    )

    assert detail["status"] == "computed_on_demand"
    assert detail["primary_blocker"] is None
    # 试算数值可在详情中展示，但状态不是 allowed，也不进入 overview 计数。
    assert detail["weighted_percentile"] == 12.5
    assert detail["undervalued_score"] == 0.7
    assert detail["composite"]["weighted_percentile"] == 12.5
    assert detail["snapshot"]["computed_on_demand"] is True
    assert detail["source"]["mode"] == "on_demand"
    assert detail["source"]["snapshot_date"] is None
    assert detail["as_of"] == "2026-12-16"
    assert detail["methods"][0]["data_at"] == "2026-12-15"
    assert calls == [
        (
            "TLT",
            {
                "asset_class": "rates_credit",
                "dal_path": dq.DEFAULT_DAL,
                "peer_group": "rates_credit.tlt",
                "leader": "TLT",
            },
        )
    ]


def test_on_demand_missing_quality_evidence_is_partial_and_not_snapshot_sourced(
    tmp_path, monkeypatch
):
    from force_vector.valuation import shadow_adapter
    from force_vector.valuation.types import MethodResult

    method = MethodResult(
        method="real_rate",
        available=True,
        raw=2.0,
        vertical_percentile=20.0,
        confidence=0.8,
        data_at="2026-12-15",
        sample_size=180,
        provenance="FRED.DFII10",
    )
    monkeypatch.setattr(
        shadow_adapter,
        "build_shadow_methods",
        lambda *_args, **_kwargs: ([method], {"quality": {"available": False, "score": None}}),
    )
    payload = dq.compute_on_demand_detail(
        "TLT",
        asset_class="rates_credit",
        dal_path=str(tmp_path / "readonly.db"),
        peer_group="rates_credit.core",
        leader="TLT",
    )
    assert payload is not None
    assert payload["composite"]["composite_allowed"] is True
    assert payload["composite"]["quality_score"] is None
    assert payload["data_quality"] == "partial"

    registry_path = _registry(tmp_path)
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    registry["peer_groups"].append(
        {
            "name": "rates_credit.core",
            "asset_class": "rates_credit",
            "leader": "TLT",
            "members": ["TLT"],
        }
    )
    registry_path.write_text(json.dumps(registry), encoding="utf-8")
    snapshot_file = _write_snapshot(tmp_path / "snapshots", coins={"BTC": _v2()})
    assert snapshot_file.exists()
    detail = dq.build_detail(
        "TLT",
        snapshot_dir=str(snapshot_file.parent),
        registry_path=str(registry_path),
        coverage_loader=lambda _dal: _coverage(),
        on_demand_computer=lambda *_args, **_kwargs: payload,
    )
    assert detail["source"]["mode"] == "on_demand"
    assert detail["source"]["snapshot_date"] is None
    assert detail["source"]["generated_at"] is None
    assert detail["source"]["snapshot_file"] is None


def test_detail_on_demand_failure_falls_back_to_not_emitted(tmp_path):
    registry_path = _registry(tmp_path)
    payload = json.loads(registry_path.read_text(encoding="utf-8"))
    payload["peer_groups"].append(
        {
            "name": "precious_metal.anchor",
            "asset_class": "precious_metal",
            "leader": "XAU",
            "members": ["XAU"],
        }
    )
    registry_path.write_text(json.dumps(payload), encoding="utf-8")

    def fail(_symbol, **_kwargs):
        raise RuntimeError("dal unavailable")

    detail = dq.build_detail(
        "XAU",
        snapshot_dir=str(tmp_path / "empty-snapshots"),
        registry_path=str(registry_path),
        coverage_loader=lambda _dal: _coverage(),
        on_demand_computer=fail,
    )
    assert detail["status"] == "not_emitted"
    assert detail["source"]["mode"] == "snapshot"
    assert "on_demand_unavailable" in detail["degraded"]


def test_hypotheses_distinguishes_missing_unapproved_and_invalid(tmp_path):
    missing = dq.build_hypotheses(report_path=str(tmp_path / "absent.json"))
    assert missing["status"] == "audit_not_generated"

    report = {
        "schema": "valuation_v2.p1_backtest_report.v1",
        "status": "protocol_not_approved",
        "protocol_approved": False,
        "confirmed": False,
        "family": ["H1", "H2", "H3", "H7"],
        "hypotheses": {},
        "data_audit": {"snapshots": {"coin_days": 190}},
    }
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    unapproved = dq.build_hypotheses(report_path=str(path))
    assert unapproved["status"] == "protocol_not_approved"
    assert unapproved["generated_at"] is None
    assert unapproved["data_audit"]["snapshots"]["coin_days"] == 190

    path.write_text("{bad", encoding="utf-8")
    invalid = dq.build_hypotheses(report_path=str(path))
    assert invalid["status"] == "report_invalid"


def test_h9_missing_is_separate_from_p1(tmp_path):
    result = dq.build_hypotheses(
        report_path=str(tmp_path / "missing-p1.json"),
        interval_report_path=str(tmp_path / "missing-h9.json"),
    )
    assert result["h9"]["status"] == "audit_not_generated"


def test_methods_weights_come_from_registry_and_paths_are_redacted(tmp_path):
    result = dq.build_methods(registry_path=str(_registry(tmp_path)))
    assert result["bootstrap"]["min_history"] == 12
    assert result["bootstrap"]["full_history"] == 180
    assert result["bootstrap"]["short_history_confidence_factor"] == 0.7
    assert result["macro"]["min_monthly_observations"] == 60
    assert result["quality"]["weak_gate"] == 0.7
    groups = {group["peer_group"]: group for group in result["peer_groups"]}
    assert "nvt" in groups["crypto.l1_btc"]["configured_weights"]
    serialized = json.dumps(result, ensure_ascii=False)
    assert str(tmp_path) not in serialized
