#!/usr/bin/env python3
"""13 域 regime 适配器测试
=========================
覆盖 Task 1（SPEC AC-3）：
  1. 54 域 L1 能力 → 离散离场 regime 标签映射（trend / chop / default）
  2. Hurst 低置信 / 能力缺失时 fail-open 降级 default，不抛错
  3. 缓存 provider 命中 / 未命中 / 过期 / 坏 JSON 行为
  4. resolve_exit_regime 永不抛错（provider 故障 → default）
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from core import regime_adapter as ra  # noqa: E402


def _hurst_block(regime="persistent", confidence="high", displayable=True, n=3000):
    return {
        "hurst": {
            "h": 0.6,
            "regime": regime,
            "confidence": confidence,
            "regime_displayable": displayable,
            "n": n,
            "loglog_r2": 0.9,
        }
    }


def _adx_block(adx14=30.0):
    return {"adx": {"adx": adx14, "plus_di": 25.0, "minus_di": 15.0}}


class TestL1CapsMapping(unittest.TestCase):
    def test_trend_when_hurst_persistent_and_adx_high(self):
        caps = {"T13": _hurst_block("persistent", "high", True), "D-E15": _adx_block(30.0)}
        sig = ra.map_l1_caps_to_regime("BTC", caps)
        self.assertEqual(sig.exit_regime, "trend")
        self.assertEqual(sig.symbol, "BTC")
        self.assertGreater(sig.confidence, 0.5)

    def test_chop_when_hurst_random(self):
        caps = {"T13": _hurst_block("random_walk", "high", True), "D-E15": _adx_block(15.0)}
        sig = ra.map_l1_caps_to_regime("BTC", caps)
        self.assertEqual(sig.exit_regime, "chop")

    def test_chop_when_hurst_anti_persistent(self):
        caps = {"T13": _hurst_block("anti_persistent", "high", True), "D-E15": _adx_block(20.0)}
        sig = ra.map_l1_caps_to_regime("BTC", caps)
        self.assertEqual(sig.exit_regime, "chop")

    def test_adx_only_fallback_to_trend(self):
        # Hurst 不可展示（短序列 n<2000），仅 ADX 判定
        caps = {"T13": _hurst_block("random_walk", "low", False, n=500), "D-E15": _adx_block(35.0)}
        sig = ra.map_l1_caps_to_regime("BTC", caps, adx_trend_threshold=25.0)
        self.assertEqual(sig.exit_regime, "trend")

    def test_adx_only_fallback_to_chop(self):
        caps = {"T13": _hurst_block("persistent", "low", False, n=500), "D-E15": _adx_block(12.0)}
        sig = ra.map_l1_caps_to_regime("BTC", caps)
        self.assertEqual(sig.exit_regime, "chop")

    def test_default_when_empty_caps(self):
        sig = ra.map_l1_caps_to_regime("BTC", {})
        self.assertEqual(sig.exit_regime, "default")
        self.assertEqual(sig.confidence, 0.0)

    def test_default_when_caps_malformed_no_raise(self):
        sig = ra.map_l1_caps_to_regime("BTC", {"T13": "garbage", "D-E15": None})
        self.assertEqual(sig.exit_regime, "default")

    def test_persistent_but_adx_below_threshold_is_chop(self):
        # Hurst 说 persistent 但 ADX 弱 → 不确认趋势，归 chop（避免趋势参数误用于弱趋势）
        caps = {"T13": _hurst_block("persistent", "high", True), "D-E15": _adx_block(10.0)}
        sig = ra.map_l1_caps_to_regime("BTC", caps, adx_trend_threshold=25.0)
        self.assertEqual(sig.exit_regime, "chop")


class TestCachedRegimeProvider(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = Path(self.tmp.name) / "regime_cache.json"

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, data):
        self.cache.write_text(json.dumps(data))

    def test_hit_returns_cached_regime(self):
        self._write(
            {
                "_updated": _iso_now(),
                "BTC": {
                    "exit_regime": "trend",
                    "confidence": 0.9,
                    "source": "l1",
                    "ts": _iso_now(),
                    "raw": {},
                },
            }
        )
        prov = ra.CachedRegimeProvider(self.cache, ttl_sec=3600)
        sig = prov.get("BTC")
        self.assertEqual(sig.exit_regime, "trend")
        self.assertEqual(sig.source, "l1")

    def test_miss_returns_default(self):
        prov = ra.CachedRegimeProvider(self.cache, ttl_sec=3600)
        sig = prov.get("ETH")
        self.assertEqual(sig.exit_regime, "default")

    def test_stale_returns_default(self):
        old = _iso_ago(seconds=7200)
        self._write(
            {
                "_updated": old,
                "BTC": {
                    "exit_regime": "trend",
                    "confidence": 0.9,
                    "source": "l1",
                    "ts": old,
                    "raw": {},
                },
            }
        )
        prov = ra.CachedRegimeProvider(self.cache, ttl_sec=3600)
        sig = prov.get("BTC")
        self.assertEqual(sig.exit_regime, "default")

    def test_bad_json_returns_default_no_raise(self):
        self.cache.write_text("{not valid json")
        prov = ra.CachedRegimeProvider(self.cache, ttl_sec=3600)
        sig = prov.get("BTC")
        self.assertEqual(sig.exit_regime, "default")


class TestResolveFailOpen(unittest.TestCase):
    def test_provider_raises_returns_default(self):
        class Boom:
            def get(self, symbol):
                raise RuntimeError("54域炸了")

        sig = ra.resolve_exit_regime("BTC", provider=Boom())
        self.assertEqual(sig.exit_regime, "default")
        self.assertEqual(sig.confidence, 0.0)

    def test_default_provider_no_cache_returns_default(self):
        # 用一个不存在的缓存路径，确保不抛错
        prov = ra.CachedRegimeProvider(Path("/nonexistent/path/regime_cache.json"), ttl_sec=3600)
        sig = ra.resolve_exit_regime("BTC", provider=prov)
        self.assertEqual(sig.exit_regime, "default")


def _iso_now():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def _iso_ago(seconds):
    from datetime import datetime, timedelta, timezone

    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()


if __name__ == "__main__":
    unittest.main(verbosity=2)
