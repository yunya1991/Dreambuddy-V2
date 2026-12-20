"""M3 描述性对比：窗口过滤 / 缺失剔除 / 样本不足标注 / 相关性门槛 / 禁词自检（全离线）。"""

from __future__ import annotations

import importlib.util
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
SCRIPT = BASE / "scripts" / "alloc_descriptive_compare.py"
_spec = importlib.util.spec_from_file_location("alloc_descriptive_compare", SCRIPT)
mod = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
_spec.loader.exec_module(mod)  # type: ignore[union-attr]

DDL = (
    "CREATE TABLE mm_metrics (source TEXT, sub_category TEXT, metric_name TEXT, "
    "metric_value REAL, timestamp INTEGER, PRIMARY KEY (source, sub_category, metric_name, timestamp))"
)


def _ts(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())


def _business_days(start: str, n: int) -> list[date]:
    out: list[date] = []
    cur = date.fromisoformat(start)
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur)
        cur += timedelta(days=1)
    return out


def build_db(tmp_path: Path) -> Path:
    db = tmp_path / "core.db"
    conn = sqlite3.connect(db)
    conn.execute(DDL)
    days = _business_days("2026-03-10", 80)
    plan = {
        "BTC": 100.0,
        "XAU": 50.0,
        "XCU": 20.0,
        "AMD": 10.0,
        "XIAOMI": 5.0,
    }
    rows = []
    for symbol, base in plan.items():
        series_days = days if symbol != "XIAOMI" else days[-30:]
        for i, day in enumerate(series_days):
            rows.append(("okx", symbol, "close_usd", base * (1 + 0.002 * i), _ts(day)))
    # 窗口外数据：不应进入报告
    rows.append(("okx", "BTC", "close_usd", 1.0, _ts(date(2025, 1, 2))))
    conn.executemany("INSERT OR REPLACE INTO mm_metrics VALUES (?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    return db


def make_plan() -> dict:
    return {
        "as_of_quarter": "2026-Q4",
        "saa": {
            "CASH": 12.0,
            "CRYPTO": 10.0,
            "GOLD": 10.0,
            "US_EQ": 18.0,
            "US_SEC": 12.0,
            "CN_EQ": 8.0,
            "BOND": 20.0,
            "COMM": 10.0,
        },
        "target": {
            "CASH": 12.0,
            "CRYPTO": 11.7,
            "GOLD": 13.7,
            "US_EQ": 16.3,
            "US_SEC": 12.0,
            "CN_EQ": 8.0,
            "BOND": 16.6,
            "COMM": 9.7,
        },
        "turnover": {"est_annual_pct": 9.3, "limit_pct": 20.0},
        "band": {"hit": [], "status": "inside_band"},
    }


def test_report_window_missing_and_cash(tmp_path):
    prices = mod.load_prices(
        build_db(tmp_path), ["BTC", "XAU", "XCU", "AMD", "XIAOMI"], "2026-03-10", "2026-12-15"
    )
    report = mod.build_report(make_plan(), prices, "2026-03-10", "2026-12-15")

    assert "窗口：2026-03-10 ~ 2026-12-15" in report
    assert "无 OKX 品种，剔除" in report  # BOND / US_SEC
    assert "零波动参照" in report  # CASH
    assert "样本不足（<60 日）" in report  # XIAOMI 30 天
    # 窗口外 2025-01-02 不应计入（BTC 起始仍为 2026-03-10）
    assert "2025-01-02" not in report.split("## 2")[0]


def test_stats_and_correlation_gate(tmp_path):
    prices = mod.load_prices(
        build_db(tmp_path), ["BTC", "XAU", "XCU", "AMD", "XIAOMI"], "2026-03-10", "2026-12-15"
    )
    report = mod.build_report(make_plan(), prices, "2026-03-10", "2026-12-15")

    assert "-100.00%" not in report  # 价格持续上行，累计收益应为正
    assert "年化波动" in report
    # BTC 与 XAU 完全同向 → 相关系数 1.000；XIAOMI 不足 60 日 → 不进入矩阵
    assert "1.000 (n=" in report
    matrix = report.split("## 3")[1].split("## 4")[0]
    assert "XIAOMI" not in matrix


def test_portfolio_subset_and_exclusions(tmp_path):
    prices = mod.load_prices(
        build_db(tmp_path), ["BTC", "XAU", "XCU", "AMD", "XIAOMI"], "2026-03-10", "2026-12-15"
    )
    report = mod.build_report(make_plan(), prices, "2026-03-10", "2026-12-15")

    assert "当前配额 target" in report
    assert "SAA 基准" in report
    assert "剔除：CN_EQ / BOND / US_SEC" in report
    assert "共同交易日" in report


def test_no_banned_wording(tmp_path):
    prices = mod.load_prices(
        build_db(tmp_path), ["BTC", "XAU", "XCU", "AMD", "XIAOMI"], "2026-03-10", "2026-12-15"
    )
    report = mod.build_report(make_plan(), prices, "2026-03-10", "2026-12-15")
    for word in mod.BANNED:
        assert word not in report
    assert "不构成投资建议" in report


def test_main_stdout_mode(tmp_path, capsys):
    db = build_db(tmp_path)
    rc = mod.main(
        [
            "--db",
            str(db),
            "--plan",
            str(tmp_path / "missing_plan.json"),
            "--start",
            "2026-03-10",
            "--end",
            "2026-12-15",
            "--stdout",
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "# M3 · 资产配额 8 类描述性对比" in out
    assert "allocation_plan.v1" in out
