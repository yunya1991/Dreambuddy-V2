"""T1 验收：AssetFrame v1 横切面（SPEC-20261224 §3.1 / PLAN §3.3）。

覆盖：35 键双向差集、PIT 因果前缀、mask 三态、含 `/` 符号落盘、
同标的同日缓存、c6_cycle_pos 双因子门槛、价格派生。
"""

from __future__ import annotations

import ast
import json
import math
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from event_driven.asset_frame import (
    FRAME_FACTOR_NAMES,
    build_asset_frame,
    frame_cutoff,
)

_ROOT = Path(__file__).resolve().parents[2]
_REGISTRY = _ROOT / "19-数据访问层" / "registry" / "datasets.json"
_P0_FILE = (
    _ROOT
    / "23-四层闭环自进化交易架构"
    / "dreambuddy_evolution"
    / "core"
    / "exogenous_data_bridge.py"
)
_AS_OF = "2026-12-01"


class _StubRepo:
    def __init__(self, entries: list) -> None:
        self._entries = list(entries)

    def load_all(self) -> list:
        return list(self._entries)


def _p0_factor_names() -> set[str]:
    """从 23 域常量源码取值（不 import，避免拉 torch）。"""
    tree = ast.parse(_P0_FILE.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        targets = []
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            targets = [node.target.id]
        if "CROSS_ATTENTION_FACTOR_METRICS_P0" in targets:
            return {entry[2] for entry in ast.literal_eval(node.value)}
    raise AssertionError("CROSS_ATTENTION_FACTOR_METRICS_P0 未找到")


def _service(tmp_path: Path):
    """用真实注册表条目（校验 metric_map 拼写），只把 locator 换到临时面板。

    DAL 的 import 放在函数内：``event_driven.asset_frame`` 在模块导入时已把
    19/40 两个 SSoT 目录挂上 sys.path（B-003 豁免行），依赖顺序必须保持。
    """
    from dreambuddy_dal.models.dataset_registry import DatasetEntry
    from dreambuddy_dal.services.dataset_query import DatasetQueryService

    payload = json.loads(_REGISTRY.read_text(encoding="utf-8"))
    entries = []
    for item in payload["datasets"]:
        if item["dataset_id"] in {"mm.factor.p0", "px.daily_close"}:
            item = dict(item)
            item["locator"] = "panel.db#mm_metrics"
            entries.append(DatasetEntry.from_dict(item))
    return DatasetQueryService(_StubRepo(entries), root=tmp_path, fis_cli=str(tmp_path / "none.py"))


def _make_panel(tmp_path: Path, *, days: int = 400) -> Path:
    """构造与 23 面板同构的临时长表：每日一行，时间全部早于 as_of 截断点。"""
    _, cutoff = frame_cutoff(_AS_OF)
    db = tmp_path / "panel.db"
    con = sqlite3.connect(db)
    try:
        con.execute(
            "CREATE TABLE mm_metrics (sub_category TEXT, metric_name TEXT, "
            "timestamp INTEGER, metric_value REAL)"
        )
        rows: list[tuple[str, str, int, float]] = []
        for index in range(days, 0, -1):
            ts = cutoff - index * 86400
            rows += [
                ("VIXCLS", "value", ts, 18.0 + index * 0.01),
                ("cycle_signals", "bottom_mvrv_value", ts, 1.0 + index * 0.001),
                ("cycle_signals", "bottom_nupl_value", ts, 0.3 + index * 0.0005),
                ("BTC/USDT", "close_1d", ts, 30000.0 + (days - index) * 10.0),
            ]
        # us10y：只有 400 天前一条 → 超过 30 天新鲜度窗口，应判 missing_at_as_of
        rows.append(("DGS10", "value", cutoff - days * 86400, 4.2))
        con.executemany("INSERT INTO mm_metrics VALUES (?, ?, ?, ?)", rows)
        con.commit()
    finally:
        con.close()
    return db


def test_dims_has_35_keys_and_matches_p0_registry():
    """dims 键集合 = 23 域 P0 常量去掉日历派生量 days_to_fomc（35 键，双向差集为空）。"""
    expected = _p0_factor_names() - {"days_to_fomc"}
    assert len(FRAME_FACTOR_NAMES) == 35
    assert set(FRAME_FACTOR_NAMES) == expected
    assert len(set(FRAME_FACTOR_NAMES)) == 35


def test_frame_dim_keys_and_byte_stability(tmp_path):
    _make_panel(tmp_path)
    service = _service(tmp_path)
    first = build_asset_frame(
        "BTC", _AS_OF, bucket="crypto", service=service, cache_dir=tmp_path / "frames", force=True
    )
    second = build_asset_frame(
        "BTC", _AS_OF, bucket="crypto", service=service, cache_dir=tmp_path / "frames", force=True
    )

    dims = first["dims"]
    flat = [name for block in dims.values() for name in block]
    assert len(flat) == 35
    assert set(flat) == set(FRAME_FACTOR_NAMES)
    assert set(first["mask"]) >= {"C1", "C2", "C3", "C4", "C6", "C7", "C8", "news"}
    assert first["frame_id"] == "BTC@2026-12-01"
    assert first["schema"] == "asset_frame.v1"
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def test_same_day_events_share_frame_id_and_cache(tmp_path):
    """AC-7：同一事件日（UTC+8）20 个时点 → 同一 frame_id，且第二次命中缓存。"""
    _make_panel(tmp_path)
    service = _service(tmp_path)
    cn = timezone(timedelta(hours=8))
    day = datetime(2026, 12, 1, tzinfo=cn)
    frame_ids = set()
    last = None
    for hour in range(20):
        last = build_asset_frame(
            "BTC",
            day + timedelta(hours=hour),
            bucket="crypto",
            service=service,
            cache_dir=tmp_path / "frames",
        )
        frame_ids.add(last["frame_id"])
    assert frame_ids == {"BTC@2026-12-01"}
    assert last is not None and last["lineage"]["cache_hit"] is True


def test_leader_layer_within_row_budget():
    """AC-6：龙头层（每桶 1 个 leader）行数 ÷ 理论全量 ≤ 0.15。"""
    import asset_classes

    classes = asset_classes.ASSET_CLASSES
    total = sum(len(info.get("members") or {}) for info in classes.values())
    leaders = sum(1 for info in classes.values() if info.get("leader"))
    assert total > 0
    assert leaders / total <= 0.15


def test_future_rows_are_truncated_and_do_not_change_output(tmp_path):
    db = _make_panel(tmp_path)
    service = _service(tmp_path)
    before = build_asset_frame(
        "BTC", _AS_OF, bucket="crypto", service=service, cache_dir=tmp_path / "frames", force=True
    )

    _, cutoff = frame_cutoff(_AS_OF)
    con = sqlite3.connect(db)
    try:
        con.executemany(
            "INSERT INTO mm_metrics VALUES (?, ?, ?, ?)",
            [
                ("VIXCLS", "value", cutoff + 86400, 999.0),
                ("BTC/USDT", "close_1d", cutoff + 86400, 1.0),
            ],
        )
        con.commit()
    finally:
        con.close()

    after = build_asset_frame(
        "BTC", _AS_OF, bucket="crypto", service=service, cache_dir=tmp_path / "frames", force=True
    )

    assert before["dims"] == after["dims"]
    assert before["price"] == after["price"]
    assert after["lineage"]["pit_excluded_rows"] > before["lineage"]["pit_excluded_rows"]


def test_missing_semantics_three_states(tmp_path):
    _make_panel(tmp_path)
    service = _service(tmp_path)
    frame = build_asset_frame(
        "BTC", _AS_OF, bucket="crypto", service=service, cache_dir=tmp_path / "frames", force=True
    )
    reasons = frame["reasons"]

    assert frame["dims"]["C8"]["vix"] == pytest.approx(18.0 + 1 * 0.01, abs=0.02)
    assert "vix" not in reasons
    assert frame["mask"]["C8"] == 1

    # 有源但超出 30 天新鲜度窗口
    assert frame["dims"]["C8"]["us10y"] is None
    assert reasons["us10y"] == "missing_at_as_of"
    # 键从未出现过
    assert frame["dims"]["C1"]["funding_rate"] is None
    assert reasons["funding_rate"] == "no_source"

    # 非 crypto 桶：crypto 专属因子一律 not_applicable
    other = build_asset_frame(
        "US500",
        _AS_OF,
        bucket="us_index",
        service=service,
        cache_dir=tmp_path / "frames",
        force=True,
    )
    assert other["dims"]["C6"]["mvrv"] is None
    assert other["reasons"]["mvrv"] == "not_applicable"
    assert other["dims"]["C8"]["us10y"] is None
    assert other["dim_reasons"]["C6"] == "not_applicable"
    # C6 链上估值只对 crypto 有语义，非 crypto 桶不借 BTC 代理
    assert other["cycle"]["c6_cycle_pos"] is None
    assert other["mask"]["cycle"] == 0
    assert "c6_not_applicable" in other["degraded"]


def test_symbol_with_slash_keeps_raw_name_and_safe_filename(tmp_path):
    _make_panel(tmp_path)
    service = _service(tmp_path)
    frame = build_asset_frame(
        "XAU/USD", _AS_OF, bucket="fx", service=service, cache_dir=tmp_path / "frames", force=True
    )

    assert frame["symbol"] == "XAU/USD"
    assert frame["frame_id"] == "XAU/USD@2026-12-01"
    written = tmp_path / "frames" / "2026-12-01" / "XAU_USD@2026-12-01.json"
    assert written.is_file()
    assert not (tmp_path / "frames" / "2026-12-01" / "XAU").exists()


def test_same_symbol_same_day_hits_cache(tmp_path):
    _make_panel(tmp_path)
    service = _service(tmp_path)
    cache = tmp_path / "frames"
    first = build_asset_frame("BTC", _AS_OF, bucket="crypto", service=service, cache_dir=cache)
    second = build_asset_frame(
        "BTC",
        _AS_OF,
        bucket="crypto",
        service=service,
        cache_dir=cache,
        raw_as_of="2026-12-01T13:30:00Z",
    )
    third = build_asset_frame(
        "BTC",
        _AS_OF,
        bucket="crypto",
        service=service,
        cache_dir=cache,
        raw_as_of="2026-12-01T23:10:00Z",
    )

    assert first["lineage"]["cache_hit"] is False
    assert second["lineage"]["cache_hit"] is True
    assert third["lineage"]["cache_hit"] is True
    assert {first["frame_id"], second["frame_id"], third["frame_id"]} == {"BTC@2026-12-01"}
    assert len(list((cache / "2026-12-01").glob("*.json"))) == 1


def test_c6_cycle_pos_requires_two_factors(tmp_path):
    _make_panel(tmp_path)
    service = _service(tmp_path)
    frame = build_asset_frame(
        "BTC", _AS_OF, bucket="crypto", service=service, cache_dir=tmp_path / "frames", force=True
    )
    pos = frame["cycle"]["c6_cycle_pos"]
    assert pos is not None
    assert 0.0 <= pos <= 1.0
    assert frame["mask"]["cycle"] == 1

    # 只剩 1 个因子可用 → 不出值、mask=0
    db = tmp_path / "panel.db"
    con = sqlite3.connect(db)
    try:
        con.execute(
            "DELETE FROM mm_metrics WHERE sub_category='cycle_signals' "
            "AND metric_name IN ('bottom_nupl_value','bottom_puell-multiple_value')"
        )
        con.commit()
    finally:
        con.close()
    sparse = build_asset_frame(
        "BTC", _AS_OF, bucket="crypto", service=service, cache_dir=tmp_path / "frames", force=True
    )
    assert sparse["cycle"]["c6_cycle_pos"] is None
    assert sparse["mask"]["cycle"] == 0


def test_price_derivatives_from_series(tmp_path):
    _make_panel(tmp_path, days=400)
    service = _service(tmp_path)
    frame = build_asset_frame(
        "BTC", _AS_OF, bucket="crypto", service=service, cache_dir=tmp_path / "frames", force=True
    )
    price = frame["price"]

    assert frame["mask"]["price"] == 1
    assert price["close"] == pytest.approx(30000.0 + 399 * 10.0, rel=1e-9)
    assert price["ret_1d"] == pytest.approx(10.0 / (30000.0 + 398 * 10.0), abs=1e-8)
    assert price["ret_5d"] == pytest.approx(10.0 * 5 / (30000.0 + 394 * 10.0), abs=1e-8)
    assert price["ret_20d"] is not None
    assert price["ma200_dev_pct"] is not None
    assert 0.0 <= price["vol_20d_pct_rank"] <= 1.0
    assert math.isfinite(price["ma200_dev_pct"])


def test_degraded_is_always_explicit(tmp_path):
    _make_panel(tmp_path)
    service = _service(tmp_path)
    frame = build_asset_frame(
        "BTC", _AS_OF, bucket="crypto", service=service, cache_dir=tmp_path / "frames", force=True
    )
    assert frame["degraded"]
    assert frame["layer"] == "anchor"
    assert frame["same_cluster"] is True
    assert frame["market_implied"]["pm_implied_bps"] is None
    assert frame["mask"]["market_implied"] == 0

    # 非龙头成员：3.1 快照不在 → 明确降级，不自行算相关、不 subprocess 调脚本
    member = build_asset_frame(
        "ETH", _AS_OF, bucket="crypto", service=service, cache_dir=tmp_path / "frames", force=True
    )
    assert member["layer"] == "member"
    assert member["same_cluster"] is None
    assert "pool_analysis_unavailable" in member["degraded"]
    assert "price_source_unavailable" in member["degraded"]
    assert member["mask"]["price"] == 0


def test_bare_date_and_datetime_normalize_to_same_frame(tmp_path):
    _make_panel(tmp_path)
    service = _service(tmp_path)
    cache = tmp_path / "frames"
    plain = build_asset_frame(
        "BTC", "2026-12-01", bucket="crypto", service=service, cache_dir=cache
    )
    moment = build_asset_frame(
        "BTC",
        datetime(2026, 12, 1, 5, 0, tzinfo=timezone(timedelta(hours=8))),
        bucket="crypto",
        service=service,
        cache_dir=cache,
    )
    assert plain["frame_id"] == moment["frame_id"] == "BTC@2026-12-01"
    assert moment["lineage"]["cache_hit"] is True
