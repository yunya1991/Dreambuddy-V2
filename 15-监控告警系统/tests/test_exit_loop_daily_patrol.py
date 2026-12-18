"""13 域离场闭环每日巡检（exit_loop_daily_patrol）单测。

覆盖：水位缺失时只建基线（存量不报 P1）、建基线后按增量告警且幂等、
params_source=snapshot 首次消费告警、active 晋升告警、每日汇总恒发、
--dry-run 不写水位。全部走 tmp 路径 + 捕获 _alert，不联网、不碰真实文件。
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]  # 15-监控告警系统
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))


def _mod():
    spec = importlib.util.spec_from_file_location(
        "exit_loop_daily_patrol", HERE / "scripts" / "exit_loop_daily_patrol.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _setup(tmp_path, mod):
    mod.TRAIN_SUMMARY = tmp_path / "last_train_summary.json"
    mod.SNAP_STATE = tmp_path / "state.json"
    mod.EXIT_AUDIT = tmp_path / "exit_authority.jsonl"
    mod.LEDGER = tmp_path / "position_ledger.db"
    mod.PATROL_STATE = tmp_path / "patrol_state.json"
    mod.REPORT = tmp_path / "patrol_latest.json"
    captured = []
    mod._alert = lambda level, message, details, dry_run: captured.append(
        {"level": level, "message": message, "details": details}
    )
    return captured


def _seed_ledger(path, n_13=0):
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE fills (id INTEGER, ts TEXT, inst_id TEXT, pos_side TEXT, "
        "action TEXT, qty REAL, px REAL, source TEXT)"
    )
    for i in range(n_13):
        conn.execute(
            "INSERT INTO fills VALUES (?,?,?,?,?,?,?,?)",
            (
                i,
                "2026-12-02T00:00:00Z",
                "BNB-USDT-SWAP",
                "short",
                "close",
                1.0,
                100.0,
                "13-exit-authority",
            ),
        )
    conn.commit()
    conn.close()


def _append_fill(path, row_id):
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO fills VALUES (?,?,?,?,?,?,?,?)",
        (
            row_id,
            "2026-12-03T00:00:00Z",
            "BNB-USDT-SWAP",
            "short",
            "close",
            1.0,
            100.0,
            "13-exit-authority",
        ),
    )
    conn.commit()
    conn.close()


def _seed_train(path, closed=10, ctx="50-nn|BNB-USDT-SWAP|short|trend"):
    path.write_text(
        json.dumps(
            {
                "ts": "2026-12-02T03:00:00Z",
                "attempted": 9,
                "shadow_started": 0,
                "runs": [{"context_key": ctx, "closed": closed, "status": "rejected"}],
            }
        ),
        encoding="utf-8",
    )


def test_first_run_establishes_baseline(tmp_path):
    mod = _mod()
    captured = _setup(tmp_path, mod)
    _seed_ledger(mod.LEDGER, n_13=2)
    _seed_train(mod.TRAIN_SUMMARY)

    report = mod.run(dry_run=False)
    assert report["state_rebuilt"] is True
    assert not [a for a in captured if "真实执行新增" in a["message"]], "水位缺失时存量不得报新增"
    summary = [a for a in captured if "离场闭环日巡" in a["message"]]
    assert summary, "每日汇总应恒发"
    assert "水位重建" in summary[0]["message"]
    assert json.loads(mod.PATROL_STATE.read_text(encoding="utf-8"))["exec_count"] == 2


def test_increment_after_baseline_alerts_once(tmp_path):
    mod = _mod()
    captured = _setup(tmp_path, mod)
    _seed_ledger(mod.LEDGER, n_13=2)
    _seed_train(mod.TRAIN_SUMMARY)
    mod.run(dry_run=False)  # 建基线（2 笔存量）

    _append_fill(mod.LEDGER, row_id=2)
    captured.clear()
    report = mod.run(dry_run=False)
    assert report["state_rebuilt"] is False
    exec_alerts = [a for a in captured if "真实执行新增" in a["message"]]
    assert exec_alerts, "基线之后真实新增应报警"
    assert exec_alerts[0]["level"] == "P1"
    assert "2→3" in exec_alerts[0]["message"]

    captured.clear()
    mod.run(dry_run=False)
    assert not [a for a in captured if "真实执行新增" in a["message"]], "同一水位不应重复报警"


def test_params_snapshot_alert_once(tmp_path):
    mod = _mod()
    captured = _setup(tmp_path, mod)
    _seed_train(mod.TRAIN_SUMMARY)
    mod.run(dry_run=False)  # 首次建基线（审计为空）

    mod.EXIT_AUDIT.write_text(
        json.dumps({"event": "decision", "params_source": "snapshot", "ts": "2026-12-02T00:00:00Z"})
        + "\n",
        encoding="utf-8",
    )

    captured.clear()
    mod.run(dry_run=False)
    assert [a for a in captured if "首次被实盘消费" in a["message"]]

    captured.clear()
    mod.run(dry_run=False)
    assert not [a for a in captured if "首次被实盘消费" in a["message"]]


def test_promoted_and_daily_summary(tmp_path):
    mod = _mod()
    captured = _setup(tmp_path, mod)
    _seed_train(mod.TRAIN_SUMMARY)
    mod.run(dry_run=False)  # 首次建基线（active 为空）

    mod.SNAP_STATE.write_text(
        json.dumps(
            {"active": {"50-nn|BNB-USDT-SWAP|short|trend": {"snapshot_id": "x"}}, "shadow": {}}
        ),
        encoding="utf-8",
    )

    captured.clear()
    mod.run(dry_run=False)
    assert [a for a in captured if "active 快照" in a["message"]]
    assert [a for a in captured if "离场闭环日巡" in a["message"]], "每日汇总应恒发"


def test_dry_run_does_not_write_state(tmp_path):
    mod = _mod()
    _setup(tmp_path, mod)
    _seed_train(mod.TRAIN_SUMMARY)
    mod.run(dry_run=True)
    assert not mod.PATROL_STATE.exists()
    assert not mod.REPORT.exists()
