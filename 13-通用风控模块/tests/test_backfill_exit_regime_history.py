#!/usr/bin/env python3
"""历史离场 regime 回填（backfill_exit_regime_history）单测。

核心断言：as-of 无未来函数 —— 每个 opened_at 只用「完全收于该时点之前」的日线
bar，且受 trailing lookback 窗口约束；样本不足降级 default；输出按 inst_id 键、
ts 升序。数据层与统计用 fake 替身，不依赖 54 域在本地可导入。
"""

import importlib
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
sys.path.insert(0, str(BASE_DIR / "scripts"))

DAY = 86400
T0 = 1_700_000_000  # 任意固定起点（整数日线 epoch）


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat().replace("+00:00", "Z")


def _mod():
    try:
        return importlib.import_module("backfill_exit_regime_history")
    except ModuleNotFoundError:
        return None


class BackfillTestCase(unittest.TestCase):
    def setUp(self):
        self.mod = _mod()
        self.assertIsNotNone(self.mod, "缺少 scripts/backfill_exit_regime_history.py")

    def _series(self, n):
        ts = [T0 + i * DAY for i in range(n)]
        close = [float(i) for i in range(n)]
        high = [float(i) for i in range(n)]
        low = [float(i) for i in range(n)]
        return ts, close, high, low

    def _patch(self, series, captured):
        ts, close, high, low = series

        def fake_daily(symbol, *, days=365):
            captured["symbol"] = symbol
            return ts, close, high, low

        def fake_caps(close_arg, highs, lows, symbol):
            return {"c": list(close_arg)}

        def fake_map(symbol, caps, adx_trend_threshold=25.0):
            return SimpleNamespace(exit_regime=str(len(caps["c"])), confidence=0.5)

        return (
            mock.patch.object(self.mod, "_daily_arrays", fake_daily),
            mock.patch.object(self.mod, "_caps_from_ohlc", fake_caps),
            mock.patch.object(self.mod, "map_l1_caps_to_regime", fake_map),
        )

    def test_asof_uses_only_bars_closed_before_open(self):
        # 400 根日线；opened_at 落在第 200/250 根当日 00:00。
        series = self._series(400)
        captured = {}
        opened_index = {"BNB-USDT-SWAP": [_iso(T0 + 200 * DAY), _iso(T0 + 250 * DAY)]}
        p1, p2, p3 = self._patch(series, captured)
        with p1, p2, p3:
            hist = self.mod.build_history(opened_index, lookback_days=365, min_bars=30)
        entries = hist["BNB-USDT-SWAP"]
        # 数据层收到 base 币种（与 live 一致），而非 inst_id。
        self.assertEqual(captured["symbol"], "BNB")
        # day200：hi=day199，可用 0..199 共 200 根（day200 当根被排除，无未来）。
        self.assertEqual(entries[0]["exit_regime"], "200")
        self.assertEqual(entries[1]["exit_regime"], "250")
        self.assertEqual([e["ts"] for e in entries], opened_index["BNB-USDT-SWAP"])

    def test_trailing_window_limits_history(self):
        series = self._series(400)
        captured = {}
        # opened 在第 399 根；lookback=100 → hi=day398, lo=day299 → 100 根。
        opened_index = {"ETH-USDT-SWAP": [_iso(T0 + 399 * DAY)]}
        p1, p2, p3 = self._patch(series, captured)
        with p1, p2, p3:
            hist = self.mod.build_history(opened_index, lookback_days=100, min_bars=30)
        self.assertEqual(hist["ETH-USDT-SWAP"][0]["exit_regime"], "100")

    def test_insufficient_bars_default_and_no_map_call(self):
        series = self._series(20)
        captured = {}
        opened_index = {"SOL-USDT-SWAP": [_iso(T0 + 19 * DAY)]}
        p1, p2, _ = self._patch(series, captured)
        map_mock = mock.Mock()
        with p1, p2, mock.patch.object(self.mod, "map_l1_caps_to_regime", map_mock):
            hist = self.mod.build_history(opened_index, lookback_days=365, min_bars=30)
        entry = hist["SOL-USDT-SWAP"][0]
        self.assertEqual(entry["exit_regime"], "default")
        self.assertEqual(entry["confidence"], 0.0)
        map_mock.assert_not_called()

    def test_opened_index_is_read_only_grouped_sorted(self):
        # load_opened_index 的 SQL 读取在云端验证；此处验证 build_history 输出结构。
        series = self._series(400)
        captured = {}
        opened_index = {
            "BNB-USDT-SWAP": [_iso(T0 + 100 * DAY), _iso(T0 + 120 * DAY)],
            "NVDA-USDT-SWAP": [_iso(T0 + 110 * DAY)],
        }
        p1, p2, p3 = self._patch(series, captured)
        with p1, p2, p3:
            hist = self.mod.build_history(opened_index, lookback_days=365, min_bars=30)
        self.assertEqual(set(hist.keys()), {"BNB-USDT-SWAP", "NVDA-USDT-SWAP"})
        for entries in hist.values():
            self.assertEqual([e["ts"] for e in entries], sorted(e["ts"] for e in entries))
            for e in entries:
                self.assertIn("exit_regime", e)
                self.assertIn("ts", e)


if __name__ == "__main__":
    unittest.main()
