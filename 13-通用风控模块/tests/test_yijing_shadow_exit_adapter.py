#!/usr/bin/env python3
"""13 风控侧：11 域 shadow 离场信号只读适配器测试。

契约（11 侧生产）：`11-易经推理系统/runtime/exit_shadow_decisions-YYYYMMDD.jsonl`
每行 {ts, kind, shadow, symbol, pos_side, action, qty, reason, source, cycle, authority, extra}。

只读约束：本适配器不执行交易、不写账本；缺文件/坏行一律 FAIL-OPEN。
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # noqa: guard-sys-path

from core.yijing_shadow_exit import (  # noqa: E402
    count_by,
    latest_by_symbol,
    load_shadow_exits,
)

NOW = 1_797_560_000.0


def _write(tmp_path, name, records):
    p = tmp_path / name
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", "utf-8")
    return p


def _rec(symbol, action, ts, **kw):
    base = {
        "ts": ts,
        "kind": "shadow_exit",
        "shadow": True,
        "symbol": symbol,
        "pos_side": kw.pop("pos_side", "long"),
        "action": action,
        "qty": None,
        "reason": kw.pop("reason", "unit"),
        "source": kw.pop("source", "11-yijing"),
        "cycle": 1,
        "authority": "evolution_only",
    }
    base.update(kw)
    return base


def test_load_reads_dated_files_and_skips_bad_lines(tmp_path):
    _write(
        tmp_path,
        "exit_shadow_decisions-20261218.jsonl",
        [_rec("UNI-USDT-SWAP", "ranked_tp_close", "2026-12-18T01:00:00+00:00")],
    )
    (tmp_path / "exit_shadow_decisions-20261217.jsonl").write_text(
        '{"broken": \n\n{"symbol": "X", "action": "no_ts"}\n', "utf-8"
    )

    recs = load_shadow_exits(days=2, base_dir=tmp_path)

    # 坏行被跳过；缺 ts 的记录仍在（无 max_age_sec 过滤时不过滤）
    assert [r["action"] for r in recs] == ["no_ts", "ranked_tp_close"]


def test_load_missing_dir_is_fail_open(tmp_path):
    assert load_shadow_exits(days=2, base_dir=tmp_path / "not-exist") == []


def test_load_filters_by_symbol_action_and_age(tmp_path):
    _write(
        tmp_path,
        "exit_shadow_decisions-20261218.jsonl",
        [
            _rec("UNI-USDT-SWAP", "ranked_tp_close", "2026-12-18T01:00:00+00:00"),
            _rec("BTC-USDT-SWAP", "soft_stop_loss_close", "2026-12-18T01:00:00+00:00"),
            _rec("BTC-USDT-SWAP", "sltp_reconcile", "2026-12-15T01:00:00+00:00"),
        ],
    )

    only_btc = load_shadow_exits(days=2, symbols=["BTC-USDT-SWAP"], base_dir=tmp_path)
    assert {r["symbol"] for r in only_btc} == {"BTC-USDT-SWAP"}

    only_soft = load_shadow_exits(days=2, actions=["soft_stop_loss_close"], base_dir=tmp_path)
    assert [r["action"] for r in only_soft] == ["soft_stop_loss_close"]

    # 只保留 1 小时内（NOW 为 2026-12-18T02:00 左右 → 01:00 那条过期，15 号更过期）
    fresh = load_shadow_exits(days=2, max_age_sec=3600, now_ts=NOW, base_dir=tmp_path)
    assert fresh == []


def test_latest_by_symbol_and_count(tmp_path):
    _write(
        tmp_path,
        "exit_shadow_decisions-20261218.jsonl",
        [
            _rec("UNI-USDT-SWAP", "ranked_tp_close", "2026-12-18T01:00:00+00:00"),
            _rec("UNI-USDT-SWAP", "soft_stop_loss_close", "2026-12-18T01:30:00+00:00"),
            _rec("BTC-USDT-SWAP", "s3_prep_exit", "2026-12-18T01:10:00+00:00"),
        ],
    )
    recs = load_shadow_exits(days=1, base_dir=tmp_path)

    latest = latest_by_symbol(recs)
    assert latest["UNI-USDT-SWAP"]["action"] == "soft_stop_loss_close"
    assert latest["BTC-USDT-SWAP"]["action"] == "s3_prep_exit"
    assert count_by(recs) == {"ranked_tp_close": 1, "soft_stop_loss_close": 1, "s3_prep_exit": 1}
