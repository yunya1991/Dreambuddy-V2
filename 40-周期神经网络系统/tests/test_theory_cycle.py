# -*- coding: utf-8 -*-
"""P1b 理论周期引擎测试（不新增 sys.path.insert）。

覆盖设计文档 §7.5 五条门禁：康波永无方向量、基钦四阶段全覆盖、样本不足降级、
原子写不留半文件、输入缺失 fail-open 且退出 0。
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
def p1b():
    # p1b 以文件方式加载时，同目录 halving_theory 需先进 sys.modules 供其 import
    _load("halving_theory", _SCRIPTS / "halving_theory.py")
    return _load("p1b_theory_cycle", _SCRIPTS / "p1b_theory_cycle.py")


@pytest.fixture()
def params(p1b):
    return p1b.load_params()


def _contract_file(tmp_path: Path, reviewed_at: str = "2026-12-18") -> Path:
    contract = {
        "schema": "theory_contract.v1",
        "version": "0.4.0",
        "reviewed_by": "zhangjiangtao",
        "reviewed_at": reviewed_at,
        "cycles": {
            "kondratieff": {
                "phase_table_version": "kd.v1",
                "phase_table": {
                    "disputed": True,
                    "phases": [
                        {"phase": "recovery", "from": "1982", "to": "1991"},
                        {"phase": "prosperity", "from": "1991", "to": "2004"},
                        {"phase": "recession", "from": "2005", "to": "2019"},
                        {"phase": "depression", "from": "2019", "to": "2030"},
                    ],
                },
            },
            "kuznets": {"compute_policy": {"allowed": ["phase_prior"]}},
            "juglar": {"compute_policy": {"allowed": ["phase_prior"]}},
            "kitchin": {"compute_policy": {"allowed": ["background_label", "shadow_record_only"]}},
            "halving": {
                "parent_cycle": "kitchin",
                "is_branch": True,
                "canonical_source": {
                    "domain": "40-周期神经网络系统",
                    "module": "scripts/halving_theory.py::cycle4y_theory",
                    "artifact": "40-周期神经网络系统/theory_cycle.json#halving",
                },
            },
        },
    }
    path = tmp_path / "theory_contract.v1.json"
    path.write_text(json.dumps(contract), encoding="utf-8")
    return path


def _sine_series(years: int = 60, period_years: int = 10, base: float = 100.0) -> dict[str, float]:
    out: dict[str, float] = {}
    for i in range(years * 12):
        year = 1960 + i // 12
        month = i % 12 + 1
        out[f"{year:04d}-{month:02d}"] = base * (
            1.0 + 0.3 * math.sin(2 * math.pi * i / (period_years * 12))
        )
    return out


def test_kitchin_phase_mapping_covers_four_combos(p1b):
    assert p1b.kitchin_phase_of(2.0, 1.0) == "active_restock"
    assert p1b.kitchin_phase_of(2.0, -1.0) == "passive_restock"
    assert p1b.kitchin_phase_of(-2.0, 1.0) == "passive_destock"
    assert p1b.kitchin_phase_of(-2.0, -1.0) == "active_destock"
    assert p1b.kitchin_phase_of(None, 1.0) is None


def test_kondratieff_always_background_without_direction(p1b, params, tmp_path):
    contract, reason = p1b.load_contract(_contract_file(tmp_path), 180)
    assert reason is None
    artifact = p1b.build_artifact(params, contract, {}, None, {})

    kd = artifact["cycles"]["kondratieff"]
    assert kd["gate"] == "background_only"
    assert kd["mode"] == "background_label"
    assert kd["direction"] is None
    assert kd["disputed"] is True
    assert kd["phase"] in p1b.KONDRATIEFF_PHASES
    for block in artifact["cycles"].values():
        assert block["direction"] is None
    assert artifact["direction_policy"]


def test_contract_missing_outputs_no_phase(p1b, params):
    artifact = p1b.build_artifact(params, None, {}, "contract_missing", {})
    assert artifact["contract_ok"] is False
    assert artifact["degraded"] is True
    assert "contract_missing" in artifact["data_quality"]["degraded"]
    for block in artifact["cycles"].values():
        assert block["phase"] is None


def test_contract_stale_is_rejected(p1b, tmp_path):
    path = _contract_file(tmp_path, reviewed_at="2020-01-01")
    contract, reason = p1b.load_contract(path, 180)
    assert contract is None
    assert reason.startswith("contract_stale")


def test_short_series_degrades_gate(p1b, params):
    series = {f"{1960 + i // 12:04d}-{i % 12 + 1:02d}": 100.0 for i in range(60)}
    block = p1b.bandpass_layer("juglar", series, params["juglar"], params)
    assert block["gate"] == "degraded"
    assert block["degraded"] == "insufficient_span"
    assert block["phase"] is None
    assert block["direction"] is None


def test_bandpass_detects_cycles_and_phase(p1b, params):
    block = p1b.bandpass_layer("juglar", _sine_series(60, 10), params["juglar"], params)
    assert block["gate"] == "ok"
    assert block["n_cycles"] >= params["juglar"]["gate_n_cycles"]
    assert block["phase"] in ("expansion", "contraction")
    assert block["last_confirmed_phase"] == block["phase"]
    assert block["mean_cycle_years"] == pytest.approx(10.0, abs=1.0)
    assert block["endpoint_low_conf"] is False  # 末段转折点已被端点保护挡在识别区外
    assert block["series"]


def test_turning_points_endpoint_guard_both_ends(p1b):
    """端点伪信号：首点必为窗口最大 / 末点必为窗口最小，两者都不得成为转折点。"""
    keys = [f"{2000 + i // 12:04d}-{i % 12 + 1:02d}" for i in range(240)]
    cyc = {k: math.cos(2 * math.pi * i / 40) for i, k in enumerate(keys)}
    for i in range(0, 20):  # 首端单调下行：首点必然是窗口最大值
        cyc[keys[i]] = 5.0 - 0.1 * i
    for i in range(200, 240):  # 末端单调下行至全局最小：末点必然是窗口最小值
        cyc[keys[i]] = 1.0 - 0.05 * (i - 200)

    tps = p1b.turning_points(cyc, 9, 11, 4)
    months = [tp["t"] for tp in tps]
    assert months, "合成序列必须仍有转折点"
    assert keys[0] not in months
    assert keys[-1] not in months
    # 末端伪谷被挡住后，最后一个确认转折点是 200 的峰 → 相位只能是收缩
    assert tps[-1] == {"t": keys[200], "type": "peak"}


def test_endpoint_phase_degrades_when_turn_in_guard_zone(p1b, params, monkeypatch):
    """方案2：转折点落在末端低置信区时，相位不得写 expansion/contraction。"""
    keys = [f"{2000 + i // 12:04d}-{i % 12 + 1:02d}" for i in range(120)]
    # 峰在 i=46、谷在 i=106（距末端 13 个观测 = guard，落在相位确认窗口内）
    cyc = {k: math.cos(2 * math.pi * (i - 46) / 120) for i, k in enumerate(keys)}
    monkeypatch.setattr(p1b, "bandpass", lambda *_a, **_kw: cyc)

    block = p1b.bandpass_layer("juglar", dict.fromkeys(keys, 1.0), params["juglar"], params)
    assert block["last_confirmed_turning_point"] == keys[106]
    assert block["phase"] == "undetermined_endpoint"
    assert block["last_confirmed_phase"] == "expansion"
    assert block["last_confirmed_turning_point"] == block["turning_point"]
    assert block["endpoint_low_conf"] is True
    assert block["confidence"] == "low"


def test_turning_points_rejects_sub_half_period_reversal(p1b):
    """方案3：峰谷距短于半周期且振幅未扩大 → 视为同一相位内噪声，拒绝该转折。"""
    keys = [f"{2000 + i // 12:04d}-{i % 12 + 1:02d}" for i in range(120)]
    cyc = {k: math.cos(2 * math.pi * i / 40) for i, k in enumerate(keys)}
    # 在峰 40 之后插入 50 的浅坑：峰谷距 10 < min_half=11，振幅 0.05 远小于前一轮 2.0
    cyc[keys[50]] = cyc[keys[20]] + 0.05
    tps = p1b.turning_points(cyc, 9, 11, 4)
    months = [tp["t"] for tp in tps]
    assert keys[50] not in months
    assert months == [keys[i] for i in (20, 40, 60, 80, 100)]


def test_kitchin_layer_shadow_without_weight(p1b, params):
    months = {}
    ratio = {}
    for i in range(200):
        month = f"{2000 + i // 12:04d}-{i % 12 + 1:02d}"
        months[month] = 1_000.0 + 40.0 * math.sin(2 * math.pi * i / 48)
        ratio[month] = 1.30 + 0.05 * math.cos(2 * math.pi * i / 48)
    block = p1b.kitchin_layer(months, ratio, params["kitchin"], params)
    assert block["mode"] == "shadow_record_only"
    assert block["counts_weight"] is False
    assert block["direction"] is None
    assert block["phase"] in (
        "active_restock",
        "passive_restock",
        "passive_destock",
        "active_destock",
    )
    assert block["as_of_period"]


def test_atomic_write_leaves_no_partial_file(p1b, tmp_path, monkeypatch):
    target = tmp_path / "theory_cycle.json"
    p1b.atomic_write_json(target, {"schema": "theory_cycle.v1"})
    assert json.loads(target.read_text(encoding="utf-8"))["schema"] == "theory_cycle.v1"
    assert not list(tmp_path.glob("*.tmp.*"))

    def _boom(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(p1b.json, "dump", _boom)
    with pytest.raises(OSError):
        p1b.atomic_write_json(target, {"schema": "x"})
    assert not list(tmp_path.glob("*.tmp.*"))
    assert json.loads(target.read_text(encoding="utf-8"))["schema"] == "theory_cycle.v1"


def test_run_fail_open_on_missing_dal(p1b, tmp_path):
    out = tmp_path / "theory_cycle.json"
    rc = p1b.run(
        dal_path=tmp_path / "no-such.db",
        out_path=out,
        params_path=_DOMAIN / "config" / "theory_cycle_params.json",
        contract_path=_contract_file(tmp_path),
    )
    assert rc == 0
    artifact = json.loads(out.read_text(encoding="utf-8"))
    assert artifact["degraded"] is True
    assert artifact["cycles"]["kuznets"]["degraded"] == "data_not_collected"
    assert artifact["cycles"]["kitchin"]["degraded"] == "data_not_collected"


def test_periods_per_year_detects_quarterly(p1b):
    monthly = [f"2000-{m:02d}" for m in range(1, 13)]
    quarterly = [f"{2000 + i // 4:04d}-{(i % 4) * 3 + 1:02d}" for i in range(40)]
    assert p1b.periods_per_year(monthly) == 12
    assert p1b.periods_per_year(quarterly) == 4


def test_quarterly_series_keeps_declared_band(p1b, params):
    """季频序列（GPDI）必须按观测数换通带，否则 7–11y 会退化为 21–33y。"""
    series: dict[str, float] = {}
    for i in range(80 * 4):
        year = 1947 + i // 4
        month = (i % 4) * 3 + 1
        series[f"{year:04d}-{month:02d}"] = 100.0 * (
            1.0 + 0.3 * math.sin(2 * math.pi * i / (9 * 4))
        )
    block = p1b.bandpass_layer("juglar", series, params["juglar"], params)
    assert block["periods_per_year"] == 4
    assert block["mean_cycle_years"] == pytest.approx(9.0, abs=1.5)
    assert block["gate"] == "ok"


def test_projection_is_time_window_only(p1b, params):
    """P4 投影只允许时间窗口：不计权、晚于锚点、不含价格字段。"""
    monthly = p1b.bandpass_layer("juglar", _sine_series(60, 10), params["juglar"], params)
    monthly_proj = monthly["projection"]
    assert monthly_proj["counts_weight"] is False
    assert len(monthly_proj["window"]) == 2
    assert monthly_proj["window"][0] <= monthly_proj["window"][1]
    assert monthly_proj["window"][0] > monthly_proj["anchor"]
    assert not any("price" in key for key in monthly_proj)

    months = {}
    ratio = {}
    for i in range(200):
        month = f"{2000 + i // 12:04d}-{i % 12 + 1:02d}"
        months[month] = 1_000.0 + 40.0 * math.sin(2 * math.pi * i / 48)
        ratio[month] = 1.30 + 0.05 * math.cos(2 * math.pi * i / 48)
    kitchin = p1b.kitchin_layer(months, ratio, params["kitchin"], params)
    assert kitchin["projection"]["counts_weight"] is False
    assert kitchin["projection"]["window"][0] > kitchin["projection"]["anchor"]
