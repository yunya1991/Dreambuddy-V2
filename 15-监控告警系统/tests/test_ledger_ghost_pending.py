"""P0-A 状态式幽灵仓监控：verified_at 过期仍未平仓 → ledger_ghost_pending。

现有 ghost 指标取自 cooldowns（仅在平仓成功落库时写入），无法发现
「reconcile 计了 closed 但 record_fill 被 exchange_fill_id 去重吞掉、仓量不减」
的故障。该指标直接读 positions.verified_at，跨进程重启有效。
"""

from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from exporter.business_metrics_exporter import Collector  # noqa: E402


def _iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


def _make_ledger(root: Path, rows: list[tuple[str, float, str | None]]) -> None:
    runtime = root / "22-执行引擎中心/runtime"
    runtime.mkdir(parents=True)
    conn = sqlite3.connect(runtime / "position_ledger.db")
    conn.executescript("""
        CREATE TABLE positions (
            inst_id TEXT, pos_side TEXT, qty REAL, status TEXT, verified_at TEXT
        );
        CREATE TABLE fills (ts TEXT, action TEXT);
        CREATE TABLE cooldowns (inst_id TEXT, exit_reason TEXT, close_ts TEXT);
        CREATE TABLE ledger_settings (key TEXT PRIMARY KEY, value TEXT);
        """)
    conn.execute("INSERT INTO fills VALUES ('2026-12-06T00:00:00Z','close')")
    conn.execute("INSERT INTO ledger_settings VALUES ('close_after_seconds','3600')")
    conn.executemany(
        "INSERT INTO positions VALUES (?, 'long', ?, 'open', ?)",
        rows,
    )
    conn.commit()
    conn.close()


def test_stale_verified_at_counts_as_pending_ghost(tmp_path: Path) -> None:
    now = datetime.now(timezone.utc)
    _make_ledger(
        tmp_path,
        [
            ("HYPE-USDT-SWAP", 38.0, _iso(now - timedelta(hours=2))),  # 超 TTL → pending
            ("CRCL-USDT-SWAP", 4.1, _iso(now - timedelta(minutes=5))),  # 正常刷新 → 不计
            ("XAU-USDT-SWAP", 1.0, None),  # 从未交易所确认 → 不计
            ("BNB-USDT-SWAP", 0.0, _iso(now - timedelta(hours=5))),  # 已归零 → 不计
        ],
    )
    collector = Collector(tmp_path, BASE / "config/monitoring.yaml", BASE / "config/domains.yaml")
    text = "\n".join(collector.execution_metrics())

    assert "dreambuddy_ledger_ghost_pending 1" in text
    age_line = next(
        line
        for line in text.splitlines()
        if line.startswith("dreambuddy_ledger_ghost_pending_max_age_seconds")
    )
    age = float(age_line.split()[-1])
    assert 7000 <= age <= 7300


def test_no_ledger_reports_zero_pending(tmp_path: Path) -> None:
    collector = Collector(tmp_path, BASE / "config/monitoring.yaml", BASE / "config/domains.yaml")
    text = "\n".join(collector.execution_metrics())

    assert "dreambuddy_ledger_ghost_pending 0" in text
    assert "dreambuddy_ledger_ghost_pending_max_age_seconds 0" in text
