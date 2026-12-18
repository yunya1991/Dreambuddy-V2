#!/usr/bin/env python3
"""23 离场链路侧：11 域 shadow 离场信号只读适配器测试。

只读约束：不执行、不写账本；缺文件/坏行 FAIL-OPEN。
与 13 域同名适配器各自独立实现（遵守 B-001 跨域边界）。
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # noqa: guard-sys-path

from dreambuddy_evolution.adapters.yijing_shadow_exit import (  # noqa: E402
    latest_by_symbol,
    load_shadow_exits,
    summarize,
)

NOW = 1_797_560_000.0


def _write(tmp_path, name, records):
    (tmp_path / name).write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", "utf-8"
    )


def _rec(symbol, action, ts, source="11-yijing", pos_side="long"):
    return {
        "ts": ts,
        "kind": "shadow_exit",
        "shadow": True,
        "symbol": symbol,
        "pos_side": pos_side,
        "action": action,
        "qty": None,
        "reason": "unit",
        "source": source,
        "cycle": 3,
        "authority": "evolution_only",
    }


def test_load_and_filter(tmp_path):
    _write(
        tmp_path,
        "exit_shadow_decisions-20261218.jsonl",
        [
            _rec("UNI-USDT-SWAP", "ranked_tp_close", "2026-12-18T01:00:00+00:00"),
            _rec("ETH-USDT-SWAP", "yijing_force_close", "2026-12-18T01:05:00+00:00"),
        ],
    )

    assert len(load_shadow_exits(days=1, base_dir=tmp_path)) == 2
    assert [
        r["symbol"] for r in load_shadow_exits(days=1, symbols=["ETH-USDT-SWAP"], base_dir=tmp_path)
    ] == ["ETH-USDT-SWAP"]
    assert load_shadow_exits(days=1, max_age_sec=60, now_ts=NOW, base_dir=tmp_path) == []


def test_latest_and_summary(tmp_path):
    _write(
        tmp_path,
        "exit_shadow_decisions-20261218.jsonl",
        [
            _rec("UNI-USDT-SWAP", "ranked_tp_close", "2026-12-18T01:00:00+00:00"),
            _rec(
                "UNI-USDT-SWAP",
                "ev_force_close",
                "2026-12-18T01:20:00+00:00",
                source="ev_radar",
            ),
            _rec(
                "ETH-USDT-SWAP",
                "sltp_reconcile",
                "2026-12-18T01:10:00+00:00",
                source="sltp_reconcile",
            ),
        ],
    )
    recs = load_shadow_exits(days=1, base_dir=tmp_path)

    assert latest_by_symbol(recs)["UNI-USDT-SWAP"]["action"] == "ev_force_close"
    summary = summarize(recs)
    assert summary["total"] == 3
    assert summary["by_action"] == {
        "ranked_tp_close": 1,
        "ev_force_close": 1,
        "sltp_reconcile": 1,
    }
    assert summary["by_source"]["ev_radar"] == 1


def test_missing_dir_and_bad_lines_are_fail_open(tmp_path):
    assert load_shadow_exits(days=2, base_dir=tmp_path / "missing") == []

    (tmp_path / "exit_shadow_decisions-20261218.jsonl").write_text(
        'not-json\n{"symbol": "X"}\n', "utf-8"
    )
    # 坏行 + 缺 action 的记录全部被跳过
    assert load_shadow_exits(days=1, base_dir=tmp_path) == []
