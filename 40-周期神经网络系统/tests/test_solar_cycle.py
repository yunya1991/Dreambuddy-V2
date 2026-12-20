# -*- coding: utf-8 -*-
"""太阳黑子引擎验收测试（62 SPEC-62-太阳黑子周期板块 v0.5）。

覆盖 AC1（许可四字段）/ AC3（降采样保留极值）/ AC5（偏差可重算）/
AC7（文件隔离）/ AC9（preliminary）/ AC14（判定可重算）/ AC15（预注册族固定 16）/
AC20（M1 双口径）以及 fail-open 降级。
全部使用合成序列，不依赖网络与真实 DAL。
"""

import importlib.util
import json
import math
import sys
from pathlib import Path

import pytest

_DOMAIN = Path(__file__).resolve().parents[1]
_SCRIPTS = _DOMAIN / "scripts"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def solar():
    return _load("solar_cycle", _SCRIPTS / "solar_cycle.py")


@pytest.fixture()
def params(solar):
    return solar.load_params()


def _observed(months: int = 420, start_year: int = 1749) -> list[dict]:
    """合成 11 年周期序列（极小期在 1749-01 起每 132 个月）。"""
    rows = []
    for i in range(months):
        month = _month(start_year * 12 + i)
        value = 100 * (1 + math.sin(2 * math.pi * i / 132 - math.pi / 2))
        rows.append({"time-tag": month, "ssn": round(value, 1), "smoothed_ssn": round(value, 1)})
    return rows


def _month(index: int) -> str:
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def _snapshot(rows: list[dict]) -> dict:
    return {
        "observations": rows,
        "meta": {"retrieved_at": "2026-12-20T01:00:00+00:00", "series_version": "silsov2_swpc"},
    }


def test_normalize_and_smooth(solar):
    rows = [
        {"time-tag": "2020-01", "ssn": "10", "smoothed_ssn": ""},
        {"time-tag": "2020-02", "ssn": 12},
        {"time-tag": "2020-03", "ssn": 14, "f10.7": 90},
    ]
    monthly = solar.normalize_observations(rows)
    assert monthly["2020-01"]["ssn"] == 10.0
    assert "smoothed" not in monthly["2020-01"]
    assert monthly["2020-03"]["f107"] == 90.0
    # 窗口不足（< half+1 个点）不补算，避免伪造平滑值
    assert "2020-02" not in solar.smooth13(monthly)

    wide = [{"time-tag": _month(2020 * 12 + i), "ssn": float(i)} for i in range(15)]
    smoothed = solar.smooth13(solar.normalize_observations(wide))
    assert smoothed[_month(2020 * 12 + 7)] == pytest.approx(7.0)


def test_detect_cycles_and_length(solar, params):
    smoothed = solar.smooth13(solar.normalize_observations(_observed()))
    cycles = solar.detect_cycles(smoothed, params)
    assert len(cycles) >= 2
    for cycle in cycles:
        assert cycle["length_years"] == pytest.approx(11.0, abs=0.2)
        assert cycle["peak_ssn"] == pytest.approx(200.0, abs=1.0)
        assert cycle["start"] < cycle["peak"] < cycle["end"]
        assert cycle["disputed"] is False


def test_current_cycle_and_forecast(solar, params):
    smoothed = solar.smooth13(solar.normalize_observations(_observed()))
    cycles = solar.detect_cycles(smoothed, params)
    current = solar.current_cycle(smoothed, cycles, params)
    assert current is not None
    assert current["status"] in ("ascending", "declining")
    assert current["cycle_elapsed_ratio"] > 0
    forecast = solar.forecast_check(params, current)
    assert forecast["predicted_peak"] == 115.0
    recomputed = (
        (forecast["observed_peak"] - forecast["predicted_peak"]) / forecast["predicted_peak"] * 100
    )
    assert forecast["deviation_pct"] == pytest.approx(recomputed, abs=0.1)
    assert forecast["outside_range"] is True
    # 超上限口径：以 2019 面板（115 / 105–125）对照 SC25 实测 160.9
    sc25 = solar.forecast_check(params, {"peak_ssn_smoothed": 160.9, "peak_month": "2024-10"})
    assert sc25["outside_range"] is True
    assert sc25["above_range_pct"] == pytest.approx(28.7, abs=0.1)
    assert sc25["deviation_pct"] == pytest.approx(39.9, abs=0.1)


def test_downsample_keeps_extrema_and_cap(solar):
    points = [{"t": _month(i), "v": float(i % 97)} for i in range(2000)]
    points[1500]["v"] = 999.0
    points[300]["v"] = -999.0
    out = solar.downsample(points, 600)
    assert len(out) <= 600
    values = [p["v"] for p in out]
    assert max(values) == 999.0
    assert min(values) == -999.0
    assert out == sorted(out, key=lambda p: p["t"])


def test_ar1_effective_n_and_fisher_p(solar):
    values = [math.sin(i / 20) for i in range(400)]
    n_eff = solar.effective_n(values)
    assert 1 <= n_eff <= 400
    p = solar._p_from_fisher(0.5, 50)
    assert p is not None and 0 <= p <= 1


def test_comparison_gates_and_family(solar, params):
    rows = _observed()
    monthly = solar.normalize_observations(rows)
    economic = {"juglar": {row["time-tag"]: row["ssn"] for row in rows}}
    comparison = solar.build_comparison(params, monthly, economic)

    assert comparison["method"]["fdr_family_size"] == 16
    assert len(comparison["method"]["prereg_sha256"]) == 64
    by_map: dict[str, list[dict]] = {}
    for row in comparison["results"]:
        by_map.setdefault(row["mapping_id"], []).append(row)

    # AC20：M1 每个滞后阶两条口径；M2 一条；族 = 8 + 4 + 4 + 4 = 20
    assert len(by_map["M1"]) == 8
    assert {row["period_option"] for row in by_map["M1"]} == {"p55_60", "p80_90"}
    assert len(by_map["M2"]) == 4
    assert len(comparison["results"]) == 20
    for row in by_map["M1"] + by_map["M2"]:
        assert row["verdict"] == "insufficient_n"
        assert row["r_spearman"] is None and row["p_raw"] is None
    # 预注册哈希稳定
    assert solar.prereg_sha256(params) == comparison["method"]["prereg_sha256"]


def test_verdict_rule_recomputable(solar, params):
    cfg = params["comparison"]
    assert solar.verdict_of(0.4, 0.01, 200, 25, cfg) == "candidate"
    assert solar.verdict_of(0.4, 0.01, 60, 25, cfg) == "insufficient_n"
    assert solar.verdict_of(0.1, 0.5, 200, 25, cfg) == "no_robust_evidence"
    assert solar.verdict_of(0.4, 0.01, 200, 3, cfg) == "insufficient_n"


def test_block_contract_and_license(solar, params):
    block = solar.build_solar_block(params, _snapshot(_observed()), "raw.json", economic={})
    for key in ("data_source", "license", "attribution", "retrieved_at"):
        assert key in block and block[key]
    assert block["schema"] == "solar_cycle.v1"
    assert block["direction"] is None
    assert block["counts_weight"] is False
    assert block["degraded"] is None
    assert block["series"]["downsample"]["target_points"] == 600
    assert block["preliminary"]["to"] == block["data_cutoff"]
    assert block["comparison"]["overall"]["verdict"] == "insufficient_n"


def test_degrade_block_has_license_fields(solar, params):
    block = solar.degrade_block(params, "data_not_collected")
    for key in ("data_source", "license", "attribution", "retrieved_at"):
        assert key in block
    assert block["degraded"] == "data_not_collected"
    assert block["direction"] is None
    assert block["comparison"]["overall"]["verdict"] == "not_run"


def test_run_isolation_and_fail_open(solar, tmp_path, params):
    params_path = tmp_path / "params.json"
    params_path.write_text(json.dumps(params, ensure_ascii=False), encoding="utf-8")
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    (raw_dir / "20261220.json").write_text(
        json.dumps(
            {
                "source": "noaa_swpc",
                "retrieved_at": "2026-12-20T01:00:00+00:00",
                "series_version": "silsov2_swpc",
                "observations": _observed(),
            }
        ),
        encoding="utf-8",
    )
    theory = tmp_path / "theory_cycle.json"
    theory.write_text('{"generated_at":"x","cycles":{}}', encoding="utf-8")
    before = theory.read_bytes()

    out = tmp_path / "solar_cycle.json"
    assert (
        solar.run(
            raw_dir=str(raw_dir),
            out_path=str(out),
            params_path=str(params_path),
            dal_path=str(tmp_path / "none.db"),
        )
        == 0
    )
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert list(doc.keys()) == ["solar"]
    assert doc["solar"]["schema"] == "solar_cycle.v1"
    # AC7：solar 产物与 theory_cycle.json 完全隔离（逐字节不变）
    assert theory.read_bytes() == before

    # 无快照 → degraded 产物，退出仍为 0
    empty = tmp_path / "empty"
    empty.mkdir()
    out2 = tmp_path / "solar_cycle_empty.json"
    assert solar.run(raw_dir=str(empty), out_path=str(out2), params_path=str(params_path)) == 0
    doc2 = json.loads(out2.read_text(encoding="utf-8"))
    assert doc2["solar"]["degraded"] == "data_not_collected"


def test_negative_sentinel_is_missing(solar):
    """NOAA 以 -1 表示缺失：SSN/平滑/F10.7 负值必须丢弃；ONI 负值合法保留。"""
    monthly = solar.normalize_observations(
        [
            {"time-tag": "2026-11", "ssn": 67.0, "smoothed_ssn": -1.0, "f10.7": -1.0, "oni": -1.4},
            {"time-tag": "2026-12", "ssn": -1.0, "smoothed_ssn": -1.0},
        ]
    )
    assert monthly["2026-11"]["ssn"] == 67.0
    assert "smoothed" not in monthly["2026-11"]
    assert "f107" not in monthly["2026-11"]
    assert monthly["2026-11"]["oni"] == -1.4
    assert "ssn" not in monthly["2026-12"]


def _paired_series(months: int = 240, start_year: int = 2000):
    """确定性伪随机序列（低自相关，确保 AR(1) 校正后 n_eff 足够算 p 值）。"""
    rows = []
    for i in range(months):
        value = 50 + 30 * (((i * 37) % 23) / 23.0)
        rows.append(
            {
                "time-tag": _month(start_year * 12 + i),
                "ssn": round(value, 1),
                "smoothed_ssn": round(value, 1),
            }
        )
    return rows


def test_comparison_m3_runs_on_clean_ssn(solar, params):
    """M3：13 月平滑序列 + GPDI 经济序列齐全时应出 r（不再 not_run）。"""
    rows = _paired_series()
    monthly = solar.normalize_observations(rows)
    economic = {"juglar": {r["time-tag"]: r["ssn"] for r in rows}}
    comparison = solar.build_comparison(params, monthly, economic)
    m3 = [r for r in comparison["results"] if r["mapping_id"] == "M3" and r["lag_months"] == 0]
    assert m3, "M3 lag=0 结果缺失"
    assert m3[0]["r_spearman"] is not None
    assert m3[0]["n"] >= 12
    assert m3[0]["verdict"] != "not_run"


def test_comparison_m4_runs_with_oni(solar, params):
    """M4：ONI 序列由独立快照提供时应出 r（不再 not_run）。"""
    rows = _paired_series()
    monthly = solar.normalize_observations(rows)
    oni = {r["time-tag"]: round(float(r["ssn"]) / 20, 2) for r in rows}
    economic = {"kitchin": {r["time-tag"]: r["ssn"] for r in rows}}
    comparison = solar.build_comparison(params, monthly, economic, oni)
    m4 = [r for r in comparison["results"] if r["mapping_id"] == "M4" and r["lag_months"] == 0]
    assert m4, "M4 lag=0 结果缺失"
    assert m4[0]["r_spearman"] is not None
    assert m4[0]["verdict"] != "not_run"
    # 未提供 ONI 时保持 not_run（fail-open，不补造）
    without = solar.build_comparison(params, monthly, economic)
    m4_without = [r for r in without["results"] if r["mapping_id"] == "M4" and r["lag_months"] == 0]
    assert m4_without[0]["verdict"] == "not_run"


def test_load_oni_snapshot(solar, tmp_path):
    """ONI 快照独立目录读取；无文件返回空 dict。"""
    assert solar.load_oni(str(tmp_path / "none")) == {}
    oni_dir = tmp_path / "solar_oni"
    oni_dir.mkdir()
    (oni_dir / "20261220.json").write_text(
        json.dumps(
            {
                "source": "noaa_cpc_oni",
                "observations": [
                    {"time-tag": "2026-08", "oni": 0.4},
                    {"time-tag": "2026-09", "oni": 0.2},
                ],
            }
        ),
        encoding="utf-8",
    )
    assert solar.load_oni(str(oni_dir)) == {"2026-08": 0.4, "2026-09": 0.2}


def test_verdict_tiny_eff_n_is_insufficient(solar, params):
    """n_eff 过小导致 p 不可计算时判「样本不足」，不得落成 not_run。"""
    cfg = params["comparison"]
    assert solar.verdict_of(-0.27, None, 2, 25, cfg) == "insufficient_n"
    assert solar.verdict_of(None, None, 500, 25, cfg) == "not_run"
    assert solar.verdict_of(0.5, 0.01, 500, 25, cfg) == "candidate"


def test_collect_oni_parse_centers_season():
    """ONI ascii：季节落中心月（DJF→1 月），非数字行跳过。"""
    collector = _load(
        "collect_solar_oni",
        Path(__file__).resolve().parents[2]
        / "18-数据获取中心"
        / "scripts"
        / "collect_solar_oni.py",
    )
    payload = b"SEAS YR TOTAL ANOM\nDJF 2026 26.1 -0.5\nJFM 2026 26.4 -0.3\nNDJ 2025 25.9 -1.2\nbad-line\n"
    rows = collector.parse_oni(payload)
    assert rows == [
        {"time-tag": "2025-12", "oni": -1.2},
        {"time-tag": "2026-01", "oni": -0.5},
        {"time-tag": "2026-02", "oni": -0.3},
    ]
