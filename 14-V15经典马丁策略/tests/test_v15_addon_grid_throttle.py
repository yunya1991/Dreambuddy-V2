"""test_v15_addon_grid_throttle.py — T8 加仓网格下单节流 + 50011 退避重试.

Bug 背景（2026-12-21 云端 SOL 实盘 round-trip，demo 账户 `run.py poll_once`）：
一轮内连续挂 4 档加仓网格，前 3 档成功，第 4 档被 OKX 拒绝：

    [SOL] 加仓网格#4 挂单失败: {'sCode': '50011',
        'sMsg': 'Rate limit reached. Refer to API documentation and throttle requests accordingly.'}

根因假设：`_place_addon_grid_orders` 逐档串行 place_order，档间无间隔、无针对
50011 的重试，击穿 OKX 单合约下单频率上限（约 10 req/2s）。

修复要求（见 docs/PLAN-V15-下单链路修复-T8T9.md T8）：
1. 档间最小间隔 ≥ 350ms（`V15_ADDON_GRID_INTERVAL_MS`，默认 350）
2. 仅对 50011 / 429 退避重试，最多 2 次（退避 0.5s / 1.5s）
3. 单档失败只记 WARN + `addon_grid_failed`，不中断后续档位、不抛异常
"""

from __future__ import annotations  # noqa: I001

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

_HERE = Path(__file__).resolve().parent
_V15_ROOT = _HERE.parent
if str(_V15_ROOT) not in sys.path:
    sys.path.insert(0, str(_V15_ROOT))  # noqa: guard-sys-path
if str(_V15_ROOT / "core") not in sys.path:
    sys.path.insert(0, str(_V15_ROOT / "core"))  # noqa: guard-sys-path
if str(_V15_ROOT / "lib") not in sys.path:
    sys.path.insert(0, str(_V15_ROOT / "lib"))  # noqa: guard-sys-path


def _ok(ord_id: str) -> dict:
    return {"ok": True, "ord_id": ord_id, "dry_run": False, "raw": {"code": "0"}}


def _rate_limit_error() -> dict:
    """模拟 okx_client.place_order 的 50011 失败返回结构。"""
    return {
        "ok": False,
        "dry_run": False,
        "ord_id": None,
        "raw": {
            "code": "1",
            "msg": "All operations failed",
            "data": [
                {
                    "sCode": "50011",
                    "sMsg": "Rate limit reached. Refer to API documentation "
                    "and throttle requests accordingly.",
                }
            ],
        },
    }


def _insufficient_balance_error() -> dict:
    return {
        "ok": False,
        "dry_run": False,
        "ord_id": None,
        "error": "51008 Order failed. Insufficient USDT margin",
    }


def _make_pos(direction: str = "LONG") -> dict:
    return {
        "inst_id": "SOL-USDT-SWAP",
        "direction": direction,
        "open_price": 57.81,
        "addon_pct": 0.08,
        "addon1_usd": 5.0,
        "addon2_usd": 10.0,
        "addon3_usd": 20.0,
        "addon4_usd": 35.0,
        "vol_mult": 1.0,
        "timing_mult": 1.0,
        "ai_effective_max_addons": 4,
    }


def _run(client, pos, coin="SOL"):
    from v15_trader import _place_addon_grid_orders

    with (
        patch("v15_trader.AUTO_EXECUTE", True),
        patch("v15_trader._RAW_COINS", ["BTC", "ETH", "SOL"]),
        patch("v15_trader._cancel_addon_grid_orders"),
        patch("v15_trader.get_contract_info", return_value=(1.0, 1.0)),
        patch("v15_trader.calc_lot_sz", return_value=10.0),
        patch("v15_trader.LEVERAGE", 5),
        patch("v15_trader.MAX_ADDONS", 4),
        patch("v15_trader.ADDON_PCT", 0.08),
    ):
        _place_addon_grid_orders(client, coin, pos)


class TestAddonGridThrottle:
    def test_t8_1_retry_after_50011_then_all_four_tiers_succeed(self):
        """T8-1: 前 3 档成功、第 4 档首次 50011 后重试成功 → 4 档全成，重试计数=1。"""
        client = MagicMock()
        client.place_order = MagicMock(
            side_effect=[_ok("o1"), _ok("o2"), _ok("o3"), _rate_limit_error(), _ok("o4")]
        )
        pos = _make_pos()

        with patch("v15_trader.time.sleep") as sleep:
            _run(client, pos)

        assert (
            client.place_order.call_count == 5
        ), f"第 4 档应重试 1 次（共 5 次下单调用），实际 {client.place_order.call_count}"
        grid = pos["addon_grid"]
        assert [g["tier"] for g in grid] == [1, 2, 3, 4]
        assert all(g["status"] == "pending" for g in grid), f"4 档应全部挂单成功: {grid}"
        assert grid[3]["ord_id"] == "o4"
        assert grid[3]["retries"] == 1, f"第 4 档重试次数应为 1，实际 {grid[3].get('retries')}"

        # 档间节流：至少 3 次 350ms 间隔
        slept = [c.args[0] for c in sleep.call_args_list if c.args]
        assert slept.count(0.35) >= 3, f"档间应至少有 3 次 350ms 间隔，实际 slept={slept}"
        assert 0.5 in slept, f"50011 首次退避应为 0.5s，实际 slept={slept}"

    def test_t8_2_persistent_50011_fails_only_that_tier(self):
        """T8-2: 第 4 档连续 3 次 50011 → 记 addon_grid_failed，前 3 档与底仓不受影响。"""
        client = MagicMock()
        client.place_order = MagicMock(
            side_effect=[
                _ok("o1"),
                _ok("o2"),
                _ok("o3"),
                _rate_limit_error(),
                _rate_limit_error(),
                _rate_limit_error(),
            ]
        )
        pos = _make_pos()

        with patch("v15_trader.time.sleep"):
            _run(client, pos)  # 不应抛异常

        assert (
            client.place_order.call_count == 6
        ), f"首次 + 2 次重试 = 3 次尝试，共 6 次调用，实际 {client.place_order.call_count}"
        grid = pos["addon_grid"]
        assert len(grid) == 4
        assert [g["status"] for g in grid[:3]] == ["pending"] * 3
        assert grid[3]["status"] == "failed"
        assert grid[3]["retries"] == 2, f"重试次数应为 2，实际 {grid[3].get('retries')}"
        assert grid[3].get("event") == "addon_grid_failed"
        assert "50011" in str(
            grid[3].get("error", "")
        ), f"失败档应记录错误码 50011，实际 {grid[3].get('error')}"

    def test_t8_3_non_rate_limit_error_not_retried(self):
        """T8-3: 非 50011（如 51008 余额不足）→ 不重试，立即记失败。"""
        client = MagicMock()
        client.place_order = MagicMock(
            side_effect=[
                _ok("o1"),
                _ok("o2"),
                _ok("o3"),
                _insufficient_balance_error(),
            ]
        )
        pos = _make_pos()

        with patch("v15_trader.time.sleep") as sleep:
            _run(client, pos)

        assert (
            client.place_order.call_count == 4
        ), f"非 50011 不应重试（共 4 次调用），实际 {client.place_order.call_count}"
        grid = pos["addon_grid"]
        assert grid[3]["status"] == "failed"
        assert grid[3].get("retries", 0) == 0
        slept = [c.args[0] for c in sleep.call_args_list if c.args]
        assert 0.5 not in slept and 1.5 not in slept, f"非 50011 不应退避，实际 slept={slept}"

    def test_interval_is_configurable(self):
        """档间间隔可配（V15_ADDON_GRID_INTERVAL_MS），未配置时默认 350ms。"""
        from v15_trader import V15_ADDON_GRID_INTERVAL_MS

        assert (
            V15_ADDON_GRID_INTERVAL_MS == 350
        ), f"默认档间间隔应为 350ms，实际 {V15_ADDON_GRID_INTERVAL_MS}"
