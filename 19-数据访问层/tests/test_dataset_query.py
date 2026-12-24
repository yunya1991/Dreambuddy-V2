"""T0.5 验收：19 门面 dataset_query 的 PIT 截断 / 降级 / 注册状态。

对应 PLAN §1.5 T0.5.3 四条验收：
1) fetch 与「直接查 timestamp <= as_of」逐值一致；
2) as_of 之后的行改成极端值，fetch 结果不变（因果）；
3) 41 不可达 → 空 hits + degraded，不抛异常；
4) status 的 coverage_status 与注册表同词同值。
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace

from dreambuddy_dal.models.dataset_registry import DatasetEntry
from dreambuddy_dal.services.dataset_query import DatasetQueryService


class _StubRepo:
    def __init__(self, entries: list[DatasetEntry]) -> None:
        self._entries = entries

    def load(self, dataset_id: str) -> DatasetEntry | None:
        return next((e for e in self._entries if e.dataset_id == dataset_id), None)

    def load_all(self) -> list[DatasetEntry]:
        return list(self._entries)

    def upsert_many(self, entries: list[DatasetEntry]) -> int:
        self._entries = entries
        return len(entries)


def _make_table(path, rows: list[tuple[int, float]]) -> None:
    con = sqlite3.connect(path)
    try:
        con.execute(
            "CREATE TABLE mm_metrics (sub_category TEXT, metric_name TEXT, "
            "timestamp INTEGER, metric_value REAL)"
        )
        con.executemany(
            "INSERT INTO mm_metrics VALUES ('macro', 'us10y', ?, ?)",
            rows,
        )
        con.commit()
    finally:
        con.close()


def _metrics_entry() -> DatasetEntry:
    return DatasetEntry(
        dataset_id="mm.macro.us10y",
        domain="23",
        storage="sqlite_metrics",
        locator="panel.db#mm_metrics",
        owner_domain="18",
        pit_mode="none",
        pit_column="timestamp",
        as_of_support=True,
        coverage_status="available",
        extra={
            "time_column": "timestamp",
            "time_format": "epoch_s",
            "key_filter": {"sub_category": "macro", "metric_name": "us10y"},
            "value_column": "metric_value",
        },
    )


def test_fetch_matches_direct_sql(tmp_path):
    _make_table(tmp_path / "panel.db", [(1000, 1.5), (3000, 9.9)])
    service = DatasetQueryService(_StubRepo([_metrics_entry()]), root=tmp_path)

    got = service.fetch("mm.macro.us10y", as_of=2000)

    con = sqlite3.connect(tmp_path / "panel.db")
    try:
        expected = con.execute(
            "SELECT metric_value FROM mm_metrics WHERE sub_category='macro' "
            "AND metric_name='us10y' AND timestamp <= 2000 "
            "ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()[0]
    finally:
        con.close()
    assert got["values"]["mm.macro.us10y"] == expected == 1.5
    assert got["mask"] == 1
    assert got["degraded"] == []


def test_future_rows_are_truncated_and_not_causal(tmp_path):
    _make_table(tmp_path / "panel.db", [(1000, 1.5), (3000, 9.9)])
    service = DatasetQueryService(_StubRepo([_metrics_entry()]), root=tmp_path)
    before = service.fetch("mm.macro.us10y", as_of=2000)

    # 把 as_of 之后的行改成极端值，不重建 service（避免缓存掩盖问题）
    con = sqlite3.connect(tmp_path / "panel.db")
    try:
        con.execute("UPDATE mm_metrics SET metric_value = -999.0 WHERE timestamp = 3000")
        con.commit()
    finally:
        con.close()
    after = DatasetQueryService(_StubRepo([_metrics_entry()]), root=tmp_path).fetch(
        "mm.macro.us10y", as_of=2000
    )

    assert before["values"] == after["values"] == {"mm.macro.us10y": 1.5}
    assert after["lineage"]["pit_excluded_rows"] == 1
    assert after["lineage"]["truncated_future_rows"] == 0


def test_unknown_dataset_degrades_without_raising(tmp_path):
    service = DatasetQueryService(_StubRepo([]), root=tmp_path)
    got = service.fetch("mm.not.registered", as_of=2000)
    assert got["mask"] == 0
    assert got["values"] == {}
    assert got["degraded"] == ["dataset_not_registered"]


def test_jsonl_fetch_respects_as_of(tmp_path):
    path = tmp_path / "events.jsonl"
    path.write_text(
        "\n".join(
            [
                json.dumps({"event_id": "e1", "ts": "2026-01-01T00:00:00Z", "title": "a"}),
                json.dumps({"event_id": "e2", "ts": "2026-03-01T00:00:00Z", "title": "b"}),
            ]
        ),
        encoding="utf-8",
    )
    entry = DatasetEntry(
        dataset_id="ev.event_samples",
        domain="29",
        storage="jsonl",
        locator="events.jsonl",
        owner_domain="29",
        pit_mode="event_ts",
        pit_column="ts",
        as_of_support=True,
        coverage_status="available",
        extra={"kind": "jsonl_rows", "time_field": "ts", "time_format": "iso8601"},
    )
    got = DatasetQueryService(_StubRepo([entry]), root=tmp_path).fetch(
        "ev.event_samples", as_of="2026-02-01"
    )
    assert set(got["values"]) == {"e1"}
    assert got["lineage"]["pit_excluded_rows"] == 1


def test_text_search_degrades_when_fis_missing(tmp_path):
    service = DatasetQueryService(_StubRepo([]), root=tmp_path, fis_cli=str(tmp_path / "nope.py"))
    got = service.text_search("原油 减产", top_k=5)
    assert got["hits"] == []
    assert got["degraded"] == ["text_search_unavailable"]


def test_sqlite_table_returns_latest_row_as_of(tmp_path):
    """TEXT 型时间列必须按字符串比较（SQLite 的 INTEGER < TEXT 类型序会踩坑）。"""
    path = tmp_path / "core.db"
    con = sqlite3.connect(path)
    try:
        con.execute(
            "CREATE TABLE pm_outcome_quotes (market_id TEXT, available_at TEXT, price REAL)"
        )
        con.executemany(
            "INSERT INTO pm_outcome_quotes VALUES ('m1', ?, ?)",
            [("2026-01-01T00:00:00Z", 0.42), ("2026-03-01T00:00:00Z", 0.91)],
        )
        con.commit()
    finally:
        con.close()
    entry = DatasetEntry(
        dataset_id="pm.outcome_quotes",
        domain="19",
        storage="sqlite_table",
        locator="core.db#pm_outcome_quotes",
        owner_domain="18",
        pit_mode="available_at",
        pit_column="available_at",
        as_of_support=True,
        coverage_status="available",
        extra={"time_column": "available_at", "time_format": "iso8601"},
    )
    got = DatasetQueryService(_StubRepo([entry]), root=tmp_path).fetch(
        "pm.outcome_quotes", as_of="2026-02-01"
    )
    assert got["mask"] == 1
    assert got["values"]["pm.outcome_quotes"]["price"] == 0.42


def test_status_uses_registry_vocabulary(tmp_path):
    service = DatasetQueryService(_StubRepo([_metrics_entry()]), root=tmp_path)
    known = service.status("mm.macro.us10y")
    assert known["registered"] is True
    assert known["coverage_status"] == "available"
    assert known["pit_mode"] == "none"

    unknown = service.status("mm.missing")
    assert unknown["registered"] is False
    assert unknown["coverage_status"] == "no_source"


def test_repo_registry_file_is_valid():
    """真实注册表文件必须能被解析（防手改坏）。"""
    service = DatasetQueryService()
    entries = service.entries()
    assert entries, "registry/datasets.json 为空"
    for entry in entries.values():
        assert entry.dataset_id and entry.owner_domain
        assert entry.coverage_status in ("available", "partial", "missing", "no_source")


def _factor_panel_entry() -> DatasetEntry:
    return DatasetEntry(
        dataset_id="mm.factor.p0",
        domain="23",
        storage="sqlite_metrics",
        locator="panel.db#mm_metrics",
        owner_domain="18",
        pit_mode="none",
        pit_column="timestamp",
        as_of_support=True,
        coverage_status="partial",
        extra={
            "time_column": "timestamp",
            "time_format": "epoch_s",
            "value_column": "metric_value",
            "metric_map": {
                "vix": {"sub_category": "VIXCLS", "metric_name": "value"},
                "mvrv": {"sub_category": "cycle_signals", "metric_name": "bottom_mvrv_value"},
                "liq_long_24h": {
                    "sub_category": "derivatives_spot",
                    "metric_name": "fut_liq_long_24h_usd",
                },
            },
        },
    )


def test_metric_map_fetch_marks_missing_vs_no_source(tmp_path):
    """多键取数：该时点前没值但键存在 → exists=True；键从没出现 → exists=False。"""
    con = sqlite3.connect(tmp_path / "panel.db")
    try:
        con.execute(
            "CREATE TABLE mm_metrics (sub_category TEXT, metric_name TEXT, "
            "timestamp INTEGER, metric_value REAL)"
        )
        con.executemany(
            "INSERT INTO mm_metrics VALUES (?, ?, ?, ?)",
            [
                ("VIXCLS", "value", 1000, 18.5),
                ("VIXCLS", "value", 5000, 99.0),
                ("cycle_signals", "bottom_mvrv_value", 4000, 1.2),
            ],
        )
        con.commit()
    finally:
        con.close()
    service = DatasetQueryService(_StubRepo([_factor_panel_entry()]), root=tmp_path)

    got = service.fetch("mm.factor.p0", as_of=2000, keys=["vix", "mvrv", "liq_long_24h"])

    assert got["values"] == {"vix": 18.5, "mvrv": None, "liq_long_24h": None}
    assert got["lineage"]["per_key"]["vix"] == {"value_at": 1000, "exists": True}
    assert got["lineage"]["per_key"]["mvrv"] == {"value_at": None, "exists": True}
    assert got["lineage"]["per_key"]["liq_long_24h"] == {"value_at": None, "exists": False}
    assert got["lineage"]["pit_excluded_rows"] == 2


def test_series_is_ascending_pit_truncated_and_templated(tmp_path):
    """series 必须升序、按 as_of 截断，并支持 `{symbol}` 模板替换。"""
    con = sqlite3.connect(tmp_path / "panel.db")
    try:
        con.execute(
            "CREATE TABLE mm_metrics (sub_category TEXT, metric_name TEXT, "
            "timestamp INTEGER, metric_value REAL)"
        )
        con.executemany(
            "INSERT INTO mm_metrics VALUES (?, ?, ?, ?)",
            [
                ("BTC/USDT", "close_1d", 100, 1.0),
                ("BTC/USDT", "close_1d", 200, 2.0),
                ("BTC/USDT", "close_1d", 300, 3.0),
                ("ETH/USDT", "close_1d", 100, 9.0),
            ],
        )
        con.commit()
    finally:
        con.close()
    entry = DatasetEntry(
        dataset_id="px.daily_close",
        domain="23",
        storage="sqlite_metrics",
        locator="panel.db#mm_metrics",
        owner_domain="18",
        pit_mode="none",
        pit_column="timestamp",
        as_of_support=True,
        coverage_status="partial",
        extra={
            "time_column": "timestamp",
            "value_column": "metric_value",
            "key_filter": {"sub_category": "{symbol}/USDT", "metric_name": "close_1d"},
        },
    )
    service = DatasetQueryService(_StubRepo([entry]), root=tmp_path)

    got = service.series("px.daily_close", as_of=250, limit=10, params={"symbol": "BTC"})

    assert got["series"] == [[100, 1.0], [200, 2.0]]
    assert got["lineage"]["pit_excluded_rows"] == 1
    assert got["degraded"] == []

    empty = service.series("px.daily_close", as_of=250, params={"symbol": "XAU"})
    assert empty["series"] == []
    assert empty["degraded"] == ["missing_at_as_of"]


# ---------------- T6：注册表探活 / PIT 列校验 / 41 探活 ----------------


def test_probe_reachable_entry_has_no_drift(tmp_path):
    _make_table(tmp_path / "panel.db", [(1000, 1.5)])
    service = DatasetQueryService(_StubRepo([_metrics_entry()]), root=tmp_path)

    probe = service.probe("mm.macro.us10y")

    assert probe["reachable"] is True
    assert probe["checks"]["file"] == "ok"
    assert probe["checks"]["table"] == "ok"
    assert probe["checks"]["pit_column"] == "ok"
    assert probe["drift"] == []
    assert probe["coverage_status_observed"] == "available"


def test_probe_flags_declared_available_but_missing(tmp_path):
    entry = replace(_metrics_entry(), locator="absent.db#mm_metrics")
    service = DatasetQueryService(_StubRepo([entry]), root=tmp_path)

    probe = service.probe("mm.macro.us10y")

    assert probe["reachable"] is False
    assert probe["coverage_status_observed"] == "no_source"
    assert "declared_available_but_missing" in probe["drift"]


def test_probe_flags_pit_column_missing(tmp_path):
    con = sqlite3.connect(tmp_path / "panel.db")
    try:
        con.execute("CREATE TABLE mm_metrics (timestamp INTEGER, metric_value REAL)")
        con.commit()
    finally:
        con.close()
    entry = replace(_metrics_entry(), pit_column="event_time")
    service = DatasetQueryService(_StubRepo([entry]), root=tmp_path)

    probe = service.probe("mm.macro.us10y")

    assert probe["checks"]["table"] == "ok"
    assert probe["checks"]["pit_column"] == "missing"
    assert "pit_column_missing" in probe["drift"]


def test_check_registry_covers_all_registered_entries():
    service = DatasetQueryService()

    report = service.check_registry()

    assert {item["dataset_id"] for item in report["entries"]} == set(service.entries())
    assert report["n_entries"] == len(service.entries())
    assert isinstance(report["drift"], list)


def test_text_search_can_be_disabled_by_env(monkeypatch, tmp_path):
    monkeypatch.setenv("DREAMBUDDY_FIS_DISABLE", "1")
    service = DatasetQueryService(
        _StubRepo([_metrics_entry()]),
        root=tmp_path,
        fis_cli=str(tmp_path / "search_cli.py"),
    )

    assert service.text_search("btc etf") == {"hits": [], "degraded": ["text_search_disabled"]}


def test_status_exposes_fis_probe(tmp_path):
    service = DatasetQueryService(
        _StubRepo([_metrics_entry()]),
        root=tmp_path,
        fis_cli=str(tmp_path / "missing_cli.py"),
    )

    status = service.status("mm.macro.us10y")

    assert status["fis"]["exists"] is False
    assert status["fis"]["disabled"] is False
