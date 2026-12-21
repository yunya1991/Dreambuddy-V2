"""backfill_yahoo_series_to_dal：解析口径 / 幂等写入 / 备份 / 失败分支（全离线 mock）。

加载方式用 importlib 直接加载脚本，不做 sys.path 拼接（护栏 B-003）。
"""

from __future__ import annotations

import importlib.util
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
SCRIPT = BASE / "data_center" / "cli" / "backfill_yahoo_series_to_dal.py"
_spec = importlib.util.spec_from_file_location("backfill_yahoo_series_to_dal", SCRIPT)
mod = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
_spec.loader.exec_module(mod)  # type: ignore[union-attr]

DDL = (
    "CREATE TABLE mm_metrics ("
    "source TEXT, sub_category TEXT, metric_name TEXT, metric_value REAL, timestamp INTEGER, "
    "PRIMARY KEY (source, sub_category, metric_name, timestamp))"
)


def _ts(y: int, m: int, d: int) -> int:
    return int(datetime(y, m, d, tzinfo=timezone.utc).timestamp())


def make_db(tmp_path: Path) -> Path:
    dst = tmp_path / "core.db"
    conn = sqlite3.connect(dst)
    conn.execute(DDL)
    conn.commit()
    conn.close()
    return dst


def test_fetch_aligns_midnight_and_skips_none(monkeypatch):
    import pandas as pd
    import yfinance as yf

    idx = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"])
    df = pd.DataFrame({"Close": [100.0, 101.5, None]}, index=idx)
    monkeypatch.setattr(yf, "download", lambda *a, **k: df)

    rows = mod._fetch("SPY")
    assert rows == [(_ts(2024, 1, 2), 100.0), (_ts(2024, 1, 3), 101.5)]


def test_apply_rows_idempotent_with_backup(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "BACKUP_DIR", tmp_path / "backups")
    dst = make_db(tmp_path)
    rows = {"SPY": [(_ts(2024, 1, 2), 100.0), (_ts(2024, 1, 3), 101.0)]}

    first = mod.apply_rows(dst, ["SPY"], rows, backup=True)
    second = mod.apply_rows(dst, ["SPY"], rows, backup=False)

    assert first["SPY"]["after"] == 2
    assert second["SPY"]["after"] == 2  # 幂等：不重复插入
    assert second["SPY"]["min_ts"] == _ts(2024, 1, 2)
    assert second["SPY"]["max_ts"] == _ts(2024, 1, 3)
    assert any((tmp_path / "backups").glob("dreambuddy_core-yahoo_long_backfill_*.db"))

    conn = sqlite3.connect(dst)
    row = conn.execute(
        "SELECT metric_name, metric_value FROM mm_metrics WHERE source=? AND sub_category=?",
        (mod.SOURCE, "SPY"),
    ).fetchone()
    conn.close()
    assert row == ("close_adj", 100.0)


def test_apply_rows_keeps_other_sources(tmp_path):
    dst = make_db(tmp_path)
    conn = sqlite3.connect(dst)
    conn.execute(
        "INSERT INTO mm_metrics VALUES (?,?,?,?,?)",
        ("yfinance", "SPY", "close", 99.0, _ts(2024, 1, 2)),
    )
    conn.commit()
    conn.close()

    mod.apply_rows(dst, ["SPY"], {"SPY": [(_ts(2024, 1, 2), 100.0)]}, backup=False)

    conn = sqlite3.connect(dst)
    sources = {
        r[0]
        for r in conn.execute("SELECT source FROM mm_metrics WHERE sub_category='SPY'").fetchall()
    }
    conn.close()
    assert sources == {"yfinance", "yahoo_long"}


def test_main_all_failed_returns_nonzero(tmp_path, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("network down")

    # 三源兜底链全部打挂（只看 yahoo 已不足以表达「全失败」）
    monkeypatch.setattr(mod, "_fetch", boom)
    monkeypatch.setattr(mod, "_fetch_sina", boom)
    monkeypatch.setattr(mod, "_fetch_okx", boom)
    dst = make_db(tmp_path)
    rc = mod.main(
        ["--symbols", "SPY", "GLD", "--apply", "--no-backup", "--dst", str(dst), "--sleep", "0"]
    )
    assert rc == 1
    conn = sqlite3.connect(dst)
    assert conn.execute("SELECT COUNT(*) FROM mm_metrics").fetchone()[0] == 0
    conn.close()


def test_main_partial_failure_writes_success(tmp_path, monkeypatch):
    def fake_fetch(symbol: str, range_: str = "10y", timeout: int = 20):
        if symbol == "GLD":
            raise RuntimeError("bad payload")
        return [(_ts(2024, 1, 2), 100.0)]

    monkeypatch.setattr(mod, "_fetch", fake_fetch)
    dst = make_db(tmp_path)
    rc = mod.main(
        ["--symbols", "SPY", "GLD", "--apply", "--no-backup", "--dst", str(dst), "--sleep", "0"]
    )
    assert rc == 0
    conn = sqlite3.connect(dst)
    count = conn.execute(
        "SELECT COUNT(*) FROM mm_metrics WHERE source=? AND sub_category='SPY'", (mod.SOURCE,)
    ).fetchone()[0]
    conn.close()
    assert count == 1


def test_source_has_no_sys_path_insert():
    assert "sys.path.insert" not in SCRIPT.read_text(encoding="utf-8")
