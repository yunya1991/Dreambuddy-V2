"""ctVal 历史盈亏回填脚本测试（幂等 + 缩放正确）。"""

from __future__ import annotations

import importlib.util
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent  # 22-执行引擎中心
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from position_ledger import PositionLedger  # noqa: E402


def _load_script():
    path = HERE / "scripts" / "backfill_ct_val_pnl.py"
    spec = importlib.util.spec_from_file_location("backfill_ct_val_pnl", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_backfill_scales_ct_val_and_is_idempotent(tmp_path):
    db = tmp_path / "ledger.db"
    PositionLedger(db)  # 建表
    conn = sqlite3.connect(db)
    conn.execute(
        "INSERT INTO fills(ts,inst_id,pos_side,action,qty,px,fee,realized_pnl,source,domain)"
        " VALUES ('2026-11-30T02:57:01Z','BNB-USDT-SWAP','short','close',54,558.48,0,"
        "-246.63,'50-nn','50')"
    )
    conn.execute(
        "INSERT INTO positions(inst_id,pos_side,qty,avg_entry,entry_known,realized_pnl,source)"
        " VALUES ('BNB-USDT-SWAP','short',0,0,1,-246.63,'50-nn')"
    )
    conn.execute(
        "INSERT INTO cooldowns(inst_id,pos_side,close_ts,realized_pnl,exit_reason,source)"
        " VALUES ('BNB-USDT-SWAP','short','2026-11-30T02:57:01Z',-246.63,"
        "'exchange_sltp','50-nn')"
    )
    conn.commit()
    conn.close()

    script = _load_script()
    first = script.backfill(db)
    assert first["fills_fixed"] == 1

    conn = sqlite3.connect(db)
    assert abs(conn.execute("SELECT realized_pnl FROM fills").fetchone()[0] + 2.4663) < 1e-6
    assert abs(conn.execute("SELECT realized_pnl FROM positions").fetchone()[0] + 2.4663) < 1e-6
    assert abs(conn.execute("SELECT realized_pnl FROM cooldowns").fetchone()[0] + 2.4663) < 1e-6
    conn.close()

    again = script.backfill(db)
    assert again.get("skipped") == "already_applied"
