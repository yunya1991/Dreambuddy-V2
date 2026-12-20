"""方向敞口闸门测试：43 包络计数上限 + net_bias + fail-open。"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

from adapters.direction_gate import evaluate, load_envelope, load_open_positions


def _env(direction=None, short=1, long=2, asset=3, bias=-0.2):
    return {
        "direction": direction,
        "short_count_cap": short,
        "long_count_cap": long,
        "asset_count_cap": asset,
        "net_bias": bias,
        "tier": "light_defense",
    }


def _ledger(tmp_path, rows, stale_inst_ids=None):
    """构造与生产一致的账本：positions 表 + ledger_settings + v_effective_positions 视图。

    rows: (inst_id, pos_side, source)
    stale_inst_ids: 这些 inst_id 写入 10h 前的 verified_at（模拟「交易所已平但账本
        残留」的幽灵仓，超过 effective_ttl=7200s 会被视图排除）；其余写入当前时间，
        视为新鲜真实持仓，被视图正常计入。
    """
    stale_inst_ids = set(stale_inst_ids or [])
    now = datetime.now(timezone.utc)
    fresh = now.strftime("%Y-%m-%d %H:%M:%S")
    stale = (now - timedelta(hours=10)).strftime("%Y-%m-%d %H:%M:%S")
    path = tmp_path / "position_ledger.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE positions (inst_id TEXT, pos_side TEXT, source TEXT, status TEXT, "
        "qty REAL, verified_at TEXT)"
    )
    conn.execute("CREATE TABLE ledger_settings (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("INSERT INTO ledger_settings VALUES ('effective_ttl_seconds', '7200')")
    # 与生产 22 账本完全一致的视图定义（qty>0 + status=open + verified_at 在 TTL 内）
    conn.execute(
        "CREATE VIEW v_effective_positions AS "
        "SELECT p.* FROM positions p "
        "JOIN ledger_settings s ON s.key = 'effective_ttl_seconds' "
        "WHERE p.qty > 1e-9 AND p.status = 'open' AND p.verified_at IS NOT NULL "
        "AND (julianday('now') - julianday(p.verified_at)) * 86400.0 <= CAST(s.value AS REAL)"
    )
    for inst, side, src in rows:
        conn.execute(
            "INSERT INTO positions (inst_id, pos_side, source, status, qty, verified_at) "
            "VALUES (?, ?, ?, 'open', 1.0, ?)",
            (inst, side, src, stale if inst in stale_inst_ids else fresh),
        )
    conn.commit()
    conn.close()
    return str(path)


def _cls(inst_ids, cls="crypto_usdt"):
    return dict.fromkeys(inst_ids, cls)


CRYPTO = ["BNB-USDT-SWAP", "UNI-USDT-SWAP", "COIN-USDT-SWAP", "LINK-USDT-SWAP", "HYPE-USDT-SWAP"]


def test_short_count_cap_blocks_new_short(tmp_path):
    """已开空数达到 short_count_cap 时，新空单被拦截。"""
    db = _ledger(tmp_path, [(s, "short", "50-nn") for s in CRYPTO])
    positions = load_open_positions(db)
    out = evaluate(
        "XAG-USDT-SWAP",
        "crypto_usdt",
        "short",
        _env(direction=None, short=1),
        positions,
        inst_to_class=_cls(CRYPTO),
    )
    assert out["allowed"] is False
    assert out["reason"] == "short_count_cap"
    assert out["stats"]["class_shorts"] == 5


def test_short_count_cap_allows_when_under(tmp_path):
    db = _ledger(tmp_path, [])
    positions = load_open_positions(db)
    out = evaluate(
        "XAG-USDT-SWAP",
        "crypto_usdt",
        "short",
        _env(direction=None, short=1),
        positions,
        inst_to_class={},
    )
    assert out["allowed"] is True
    assert out["reason"] == "within_limits"


def test_asset_count_cap_blocks_new_symbol(tmp_path):
    db = _ledger(tmp_path, [(s, "short", "50-nn") for s in CRYPTO[:3]])
    positions = load_open_positions(db)
    out = evaluate(
        "NEW-USDT-SWAP",
        "crypto_usdt",
        "short",
        _env(direction=None, short=10, asset=3),
        positions,
        inst_to_class=_cls(CRYPTO[:3]),
    )
    assert out["allowed"] is False
    assert out["reason"] == "asset_count_cap"


def test_net_bias_blocks_disfavored_short(tmp_path):
    """43 方向为 long、net_bias=-0.2：逆向（空）敞口占比超 20% 即拦截。"""
    db = _ledger(tmp_path, [(s, "short", "50-nn") for s in CRYPTO[:2]])
    positions = load_open_positions(db)
    out = evaluate(
        "NEW-USDT-SWAP",
        "crypto_usdt",
        "short",
        _env(direction="long", short=10, asset=10),
        positions,
        inst_to_class=_cls(CRYPTO[:2]),
    )
    assert out["allowed"] is False
    assert out["reason"] == "net_bias"


def test_net_bias_allows_favored_long(tmp_path):
    db = _ledger(tmp_path, [(s, "short", "50-nn") for s in CRYPTO[:5]])
    positions = load_open_positions(db)
    out = evaluate(
        "NEW-USDT-SWAP",
        "crypto_usdt",
        "long",
        _env(direction="long", short=1, long=10, asset=10),
        positions,
        inst_to_class=_cls(CRYPTO[:5]),
    )
    assert out["allowed"] is True


def test_net_bias_allows_first_disfavored_short(tmp_path):
    """空仓且 43 方向=long / net_bias=-0.2：应允许先开第 1 个逆向空单。

    占比（1/1=100%）是收敛目标而非首单禁令，数量由 short_count_cap 兜底；
    后续靠加多头把空头占比压回 20%。
    """
    db = _ledger(tmp_path, [])
    positions = load_open_positions(db)
    out = evaluate(
        "XAG-USDT-SWAP",
        "crypto_usdt",
        "short",
        _env(direction="long", short=1, asset=3, bias=-0.2),
        positions,
        inst_to_class={},
    )
    assert out["allowed"] is True
    assert out["reason"] == "within_limits"


def test_net_bias_blocks_second_disfavored_short(tmp_path):
    """已有 1 个空单后，再加空使占比超 20% 应被 net_bias 拦截，须先加多头收敛。"""
    db = _ledger(tmp_path, [(CRYPTO[0], "short", "50-nn")])
    positions = load_open_positions(db)
    out = evaluate(
        "NEW-USDT-SWAP",
        "crypto_usdt",
        "short",
        _env(direction="long", short=5, asset=10, bias=-0.2),
        positions,
        inst_to_class=_cls([CRYPTO[0]]),
    )
    assert out["allowed"] is False
    assert out["reason"] == "net_bias"


def test_net_bias_allows_short_after_long_convergence(tmp_path):
    """1 空 + 9 多 = 10 标的（空占比 10%）；再加 1 空 → 2/11≈18% ≤ 20%，应放行。"""
    rows = [(CRYPTO[0], "short", "50-nn")] + [
        (f"L{i}-USDT-SWAP", "long", "50-nn") for i in range(9)
    ]
    db = _ledger(tmp_path, rows)
    positions = load_open_positions(db)
    inst_to_class = dict.fromkeys([CRYPTO[0]] + [f"L{i}-USDT-SWAP" for i in range(9)])
    out = evaluate(
        "NEW-USDT-SWAP",
        "crypto_usdt",
        "short",
        _env(direction="long", short=2, long=20, asset=20, bias=-0.2),
        positions,
        inst_to_class=inst_to_class,
    )
    assert out["allowed"] is True
    assert out["reason"] == "within_limits"


def test_fail_open_without_envelope(tmp_path):
    db = _ledger(tmp_path, [(CRYPTO[0], "short", "50-nn")])
    positions = load_open_positions(db)
    out = evaluate("X", "crypto_usdt", "short", None, positions)
    assert out["allowed"] is True
    assert out["degraded"] == "envelope_missing"


def test_fail_open_without_ledger():
    out = evaluate("X", "crypto_usdt", "short", _env(), None)
    assert out["allowed"] is True
    assert out["degraded"] == "ledger_unavailable"


def test_other_domain_positions_excluded(tmp_path):
    """只统计 source=50-nn 的本域持仓，其他域空单不占本域额度。"""
    db = _ledger(tmp_path, [(CRYPTO[0], "short", "23-evolution")])
    positions = load_open_positions(db)
    out = evaluate(
        "XAG-USDT-SWAP",
        "crypto_usdt",
        "short",
        _env(direction=None, short=1),
        positions,
        inst_to_class=_cls(CRYPTO),
    )
    assert out["allowed"] is True
    assert out["stats"]["class_shorts"] == 0


def test_load_envelope_from_signal_file(tmp_path):
    p = tmp_path / "strategic_extension_signal.json"
    p.write_text(
        json.dumps(
            {
                "payload": {
                    "per_asset_class": {
                        "crypto_usdt": {
                            "direction": "long",
                            "short_count_cap": 1,
                            "long_count_cap": 2,
                            "asset_count_cap": 3,
                            "net_bias": -0.2,
                            "tier": "light_defense",
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    env = load_envelope("crypto_usdt", signal_path=p, bus_path=tmp_path / "none.json")
    assert env == {
        "short_count_cap": 1,
        "long_count_cap": 2,
        "asset_count_cap": 3,
        "net_bias": -0.2,
        "direction": "long",
        "tier": "light_defense",
    }


def test_load_envelope_bus_fallback(tmp_path):
    bus = tmp_path / "bus_state.json"
    bus.write_text(
        json.dumps(
            {
                "signals": [
                    {
                        "source": "strategic_extension",
                        "payload": {
                            "per_asset_class": {
                                "crypto_usdt": {
                                    "direction": "long",
                                    "short_count_cap": 1,
                                    "long_count_cap": 2,
                                    "asset_count_cap": 3,
                                    "net_bias": -0.2,
                                }
                            }
                        },
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    env = load_envelope("crypto_usdt", signal_path=tmp_path / "none.json", bus_path=bus)
    assert env["short_count_cap"] == 1
    assert env["direction"] == "long"


def _write_signal(tmp_path, **extra):
    payload = {
        "per_asset_class": {
            "crypto_usdt": {
                "direction": "long",
                "short_count_cap": 0,
                "long_count_cap": 0,
                "asset_count_cap": 0,
                "net_bias": 0.0,
            }
        }
    }
    p = tmp_path / "strategic_extension_signal.json"
    p.write_text(json.dumps({"payload": payload, **extra}), encoding="utf-8")
    return p


def test_load_envelope_ignores_shadow_signal(tmp_path):
    """方案 A：43 shadow=true 的影子信号不得作为实盘约束源。"""
    p = _write_signal(tmp_path, shadow=True)
    env, reason = load_envelope(
        "crypto_usdt", signal_path=p, bus_path=tmp_path / "none.json", return_reason=True
    )
    assert env is None
    assert reason == "strategic_shadow_ignored"


def test_load_envelope_ignores_expired_signal(tmp_path):
    p = _write_signal(tmp_path, shadow=False, expires_at="2020-01-01T00:00:00+00:00")
    env, reason = load_envelope(
        "crypto_usdt", signal_path=p, bus_path=tmp_path / "none.json", return_reason=True
    )
    assert env is None
    assert reason == "strategic_expired"


def test_load_envelope_accepts_live_unexpired_signal(tmp_path):
    future = (datetime.now(timezone.utc) + timedelta(hours=6)).isoformat()
    p = _write_signal(tmp_path, shadow=False, expires_at=future)
    env, reason = load_envelope(
        "crypto_usdt", signal_path=p, bus_path=tmp_path / "none.json", return_reason=True
    )
    assert env is not None and reason == ""
    assert env["short_count_cap"] == 0


def test_evaluate_fail_open_reports_shadow_reason():
    gate = evaluate(
        "BTC-USDT-SWAP",
        "crypto_usdt",
        "long",
        None,
        [],
        envelope_reason="strategic_shadow_ignored",
    )
    assert gate["allowed"] is True
    assert gate["degraded"] == "strategic_shadow_ignored"


def test_class_alias_crypto_reads_crypto_usdt_envelope(tmp_path):
    """22 注册表用 crypto，43 包络用 crypto_usdt，读取需归一。"""
    p = tmp_path / "strategic_extension_signal.json"
    p.write_text(
        json.dumps(
            {
                "payload": {
                    "per_asset_class": {
                        "crypto_usdt": {
                            "direction": "long",
                            "short_count_cap": 1,
                            "long_count_cap": 2,
                            "asset_count_cap": 3,
                            "net_bias": -0.2,
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    env = load_envelope("crypto", signal_path=p, bus_path=tmp_path / "none.json")
    assert env is not None
    assert env["short_count_cap"] == 1


def test_evaluate_groups_crypto_alias_together(tmp_path):
    """crypto 与 crypto_usdt 归一到同一资产类计数，避免拆组漏计。"""
    db = _ledger(
        tmp_path,
        [(CRYPTO[0], "short", "50-nn"), (CRYPTO[1], "short", "50-nn")],
    )
    positions = load_open_positions(db)
    # 现有两仓在注册表里是 crypto，评估时传入 crypto，包络是 crypto_usdt
    out = evaluate(
        "NEW-USDT-SWAP",
        "crypto",
        "short",
        _env(direction=None, short=1),
        positions,
        inst_to_class=_cls(CRYPTO[:2], cls="crypto"),
    )
    assert out["allowed"] is False
    assert out["reason"] == "short_count_cap"
    assert out["stats"]["class_shorts"] == 2
    assert out["stats"]["asset_class"] == "crypto_usdt"


def test_ghost_stale_positions_excluded_from_long_cap(tmp_path):
    """幽灵仓（交易所已平但账本残留，verified_at 超过 effective_ttl=2h）必须被
    v_effective_positions 视图排除，不得占满 long_count_cap 误拦截新仓。

    复现 2026-12-06 实盘事故：BNB/UNI/HYPE 幽灵多仓占满 crypto long_count_cap=2，
    50 域 18h 无法开新仓。修复后 stale verified_at 的持仓不计入 cap。
    """
    db = _ledger(
        tmp_path,
        [(s, "long", "50-nn") for s in CRYPTO[:2]],
        stale_inst_ids=set(CRYPTO[:2]),
    )
    positions = load_open_positions(db)
    # 两个幽灵仓均被视图排除
    assert positions == []
    out = evaluate(
        "NEW-USDT-SWAP",
        "crypto_usdt",
        "long",
        _env(direction=None, short=1, long=2, asset=3),
        positions,
        inst_to_class=_cls(CRYPTO[:2]),
    )
    assert out["allowed"] is True
    assert out["stats"]["class_longs"] == 0


def test_fresh_positions_still_counted_in_cap(tmp_path):
    """新鲜（verified_at 在 TTL 内）的真实持仓必须正常计入 long_count_cap，
    确保视图修复不削弱闸门对真实敞口的计数。"""
    db = _ledger(tmp_path, [(s, "long", "50-nn") for s in CRYPTO[:2]])
    positions = load_open_positions(db)
    assert len(positions) == 2
    out = evaluate(
        "NEW-USDT-SWAP",
        "crypto_usdt",
        "long",
        _env(direction=None, short=1, long=2, asset=3),
        positions,
        inst_to_class=_cls(CRYPTO[:2]),
    )
    assert out["allowed"] is False
    assert out["reason"] == "long_count_cap"
    assert out["stats"]["class_longs"] == 2
