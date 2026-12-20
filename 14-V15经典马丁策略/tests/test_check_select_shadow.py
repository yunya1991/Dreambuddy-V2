"""scripts/check_select_shadow.py 的五项门禁判定单测（SPEC §2.3 L-A）。

只测判定函数与退出码，不依赖真实影子日志：
- ①完整率 / ②degraded 只算接线失败 / ③同快照可复现 / ④字段非空 / ⑤顺序生效
- 只读性：跑完不新增任何文件
"""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parents[1]
SCRIPT = BASE_DIR / "scripts" / "check_select_shadow.py"

_spec = importlib.util.spec_from_file_location("check_select_shadow", SCRIPT)
cs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cs)

ALLOC = "2026-12-21T00:00:00+08:00"
VAL = "2026-12-21"


def _groups(ranked, tiers):
    groups = {"L1": [], "L0.5": [], "L2": [], "L3": [], "none": []}
    for c in ranked:
        tier = tiers.get(c)
        groups["none" if tier is None else tier].append(c)
    return groups


def _record(
    ts,
    ranked,
    orig,
    *,
    tiers=None,
    degraded=(),
    alloc_as_of=ALLOC,
    val_as_of=VAL,
    mode="shadow",
):
    tiers = tiers or {}
    coins = [
        {
            "c": c,
            "tier": tiers.get(c),
            "V": None,
            "k": 1.0,
            "orig_idx": idx,
            "ranked_idx": ranked.index(c),
        }
        for idx, c in enumerate(orig)
    ]
    return {
        "ts": ts,
        "quarter": "2026-Q4",
        "band": "inside_band",
        "k_class": 1.0,
        "k_global": 1.0,
        "mean_V": None,
        "alloc_as_of": alloc_as_of,
        "val_as_of": val_as_of,
        "tier_groups": _groups(ranked, tiers),
        "coins": coins,
        "degraded": list(degraded),
        "mode": mode,
    }


def _write(tmp_path, records):
    path = tmp_path / "select_20261221.jsonl"
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
        encoding="utf-8",
    )
    return path


def _hour(i):
    base = datetime(2026, 12, 21, 0, 0, tzinfo=timezone(timedelta(hours=8)))
    return (base + timedelta(hours=i)).isoformat(timespec="seconds")


# ── ① 完整率 ──────────────────────────────────────────────────────────


def test_completeness_detects_gap(tmp_path):
    records = [
        _record(_hour(0), ["BTC", "ETH"], ["BTC", "ETH"]),
        _record(_hour(1), ["BTC", "ETH"], ["BTC", "ETH"]),
        _record(_hour(3), ["BTC", "ETH"], ["BTC", "ETH"]),
    ]
    _write(tmp_path, records)
    loaded, stats = cs.load_records(tmp_path)

    gate = cs.check_completeness(loaded, interval_minutes=60)
    assert gate["expected"] == 4
    assert gate["actual"] == 3
    assert gate["rate"] == pytest.approx(0.75)
    assert gate["gap_count"] == 1
    assert gate["gaps"][0]["lost"] == 1
    assert gate["pass"] is False
    assert stats["bad_lines"] == 0


def test_completeness_full_run_passes(tmp_path):
    records = [_record(_hour(i), ["BTC", "ETH"], ["BTC", "ETH"]) for i in range(12)]
    _write(tmp_path, records)
    loaded, _ = cs.load_records(tmp_path)

    gate = cs.check_completeness(loaded, interval_minutes=60)
    assert gate["rate"] == 1.0
    assert gate["pass"] is True


# ── ② degraded 率 ─────────────────────────────────────────────────────


def test_degraded_upstream_empty_is_not_failure(tmp_path):
    """val_all_disabled / key_missing 属"上游无值"，不算接线失败。"""
    records = [
        _record(
            _hour(i),
            ["BTC", "ETH"],
            ["BTC", "ETH"],
            degraded=["val_all_disabled", "key_missing", "insufficient_for_mean"],
        )
        for i in range(4)
    ]
    _write(tmp_path, records)
    loaded, _ = cs.load_records(tmp_path)

    gate = cs.check_degraded(loaded)
    assert gate["pass"] is True
    assert gate["wiring_fault_rate"] == 0.0
    assert gate["raw_degraded_rate"] == 1.0
    assert gate["upstream_empty_rate"] == 1.0


def test_degraded_wiring_fault_fails(tmp_path):
    good = _record(_hour(0), ["BTC"], ["BTC"])
    bad = _record(_hour(1), ["BTC"], ["BTC"], degraded=["val_bad_json"])
    _write(tmp_path, [good, bad])
    loaded, _ = cs.load_records(tmp_path)

    gate = cs.check_degraded(loaded)
    assert gate["wiring_fault_rate"] == pytest.approx(0.5)
    assert gate["pass"] is False


def test_degraded_by_design_not_counted(tmp_path):
    records = [_record(_hour(0), ["BTC"], ["BTC"], degraded=["overall_expensive"])]
    _write(tmp_path, records)
    loaded, _ = cs.load_records(tmp_path)

    gate = cs.check_degraded(loaded)
    assert gate["pass"] is True
    assert gate["by_design_rate"] == 1.0


# ── ③ 排序可复现 ──────────────────────────────────────────────────────


def test_reproducible_detects_order_flip(tmp_path):
    records = [
        _record(_hour(0), ["BTC", "ETH"], ["BTC", "ETH"]),
        _record(_hour(1), ["ETH", "BTC"], ["BTC", "ETH"]),
    ]
    _write(tmp_path, records)
    loaded, _ = cs.load_records(tmp_path)

    gate = cs.check_reproducible(loaded, min_runs=10)
    assert gate["pass"] is False
    assert gate["unstable_snapshots"][0]["variants"] == 2


def test_reproducible_requires_ten_runs(tmp_path):
    records = [_record(_hour(i), ["ETH", "BTC"], ["BTC", "ETH"]) for i in range(3)]
    _write(tmp_path, records)
    loaded, _ = cs.load_records(tmp_path)

    gate = cs.check_reproducible(loaded, min_runs=10)
    assert gate["unstable_snapshots"] == []
    assert gate["max_runs_per_snapshot"] == 3
    assert gate["runs_requirement_met"] is False
    assert gate["pass"] is False


def test_reproducible_detects_self_inconsistency(tmp_path):
    rec = _record(_hour(0), ["BTC", "ETH"], ["BTC", "ETH"])
    rec["coins"][0]["ranked_idx"] = 1  # 与 tier_groups 顺序矛盾
    rec["coins"][1]["ranked_idx"] = 0
    _write(tmp_path, [rec])
    loaded, _ = cs.load_records(tmp_path)

    gate = cs.check_reproducible(loaded, min_runs=1)
    assert gate["self_inconsistent"]
    assert gate["pass"] is False


# ── ④ 字段非空 ────────────────────────────────────────────────────────


def test_fields_require_tier_key(tmp_path):
    rec = _record(_hour(0), ["BTC"], ["BTC"])
    del rec["coins"][0]["tier"]
    _write(tmp_path, [rec])
    loaded, _ = cs.load_records(tmp_path)

    gate = cs.check_fields(loaded)
    assert gate["coin_missing_tier"] == 1
    assert gate["pass"] is False


def test_fields_null_tier_still_passes(tmp_path):
    """tier 值为 null 但字段存在 → 字段门禁通过（值非空率单独报告）。"""
    rec = _record(_hour(0), ["BTC", "ETH"], ["BTC", "ETH"], tiers={})
    _write(tmp_path, [rec])
    loaded, _ = cs.load_records(tmp_path)

    gate = cs.check_fields(loaded)
    assert gate["pass"] is True
    assert gate["tier_value_nonnull_rate"] == 0.0


# ── ⑤ 顺序生效 ────────────────────────────────────────────────────────


def test_effect_requires_order_change(tmp_path):
    same = [_record(_hour(i), ["BTC", "ETH"], ["BTC", "ETH"]) for i in range(2)]
    _write(tmp_path, same)
    loaded, _ = cs.load_records(tmp_path)
    assert cs.check_effect(loaded)["pass"] is False

    flipped = [_record(_hour(0), ["ETH", "BTC"], ["BTC", "ETH"], tiers={"ETH": "L1"})]
    _write(tmp_path, flipped)
    loaded, _ = cs.load_records(tmp_path)
    gate = cs.check_effect(loaded)
    assert gate["pass"] is True
    assert gate["evidence"][0]["ranked"] == ["ETH", "BTC"]


# ── 端到端：五项全过 / 退出码 / 只读 ─────────────────────────────────


def test_end_to_end_all_pass_exit_zero(tmp_path, capsys):
    records = [
        _record(
            _hour(i),
            ["ETH", "BTC"],
            ["BTC", "ETH"],
            tiers={"ETH": "L1"},
            degraded=["val_all_disabled", "key_missing", "insufficient_for_mean"],
        )
        for i in range(12)
    ]
    _write(tmp_path, records)
    before = sorted(p.name for p in tmp_path.iterdir())

    code = cs.main(["--shadow-dir", str(tmp_path), "--json"])
    out = json.loads(capsys.readouterr().out)

    assert code == 0
    assert out["all_pass"] is True
    assert len(out["gates"]) == 5
    assert [g["pass"] for g in out["gates"]] == [True] * 5
    # 只读：不新增文件
    assert sorted(p.name for p in tmp_path.iterdir()) == before


def test_end_to_end_fails_on_gate_five(tmp_path, capsys):
    records = [_record(_hour(i), ["BTC", "ETH"], ["BTC", "ETH"]) for i in range(12)]
    _write(tmp_path, records)

    code = cs.main(["--shadow-dir", str(tmp_path), "--json"])
    out = json.loads(capsys.readouterr().out)

    assert code == 1
    assert out["all_pass"] is False
    assert out["gates"][4]["pass"] is False
    assert any("tier 字段齐全但值全为 null" in n for n in out["notes"])


def test_no_log_dir_exit_two(tmp_path, capsys):
    code = cs.main(["--shadow-dir", str(tmp_path / "missing"), "--json"])
    out = json.loads(capsys.readouterr().out)

    assert code == 2
    assert out["error"] == "no_shadow_log"


def test_days_filter_skips_old_records(tmp_path):
    old = _record("2026-01-01T00:00:00+08:00", ["BTC"], ["BTC"])
    new = _record(_hour(0), ["BTC"], ["BTC"])
    _write(tmp_path, [old, new])

    since = datetime(2026, 12, 1, tzinfo=timezone.utc)
    loaded, stats = cs.load_records(tmp_path, since=since)
    assert len(loaded) == 1
    assert stats["skipped_older"] == 1
