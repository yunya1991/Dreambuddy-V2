#!/usr/bin/env python3
"""13 域 regime 缓存刷新脚本测试
================================
覆盖 SPEC AC-1/AC-3 的离线刷新链路：把 54 域 L1 能力（T13 Hurst + D-E15 ADX）
映射为离散 regime 并写入 `artifacts/regime_cache.json`，供热路径
`CachedRegimeProvider` 消费。

不依赖真实 54 域：通过注入 `fetch_caps` 覆盖映射、fail-open、原子写、provider 回环。
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
sys.path.insert(0, str(BASE_DIR / "scripts"))

import refresh_regime_cache as rrc  # noqa: E402
from core.regime_adapter import CachedRegimeProvider  # noqa: E402

_TREND_CAPS = {
    "T13": {
        "hurst": {
            "regime": "persistent",
            "regime_displayable": True,
            "confidence": "high",
            "h": 0.61,
            "n": 3000,
        }
    },
    "D-E15": {"adx": {"adx": 30.0, "plus_di": 28.0, "minus_di": 12.0}},
}
_CHOP_CAPS = {
    "T13": {
        "hurst": {
            "regime": "anti_persistent",
            "regime_displayable": True,
            "confidence": "high",
            "h": 0.42,
            "n": 3000,
        }
    },
    "D-E15": {"adx": {"adx": 12.0, "plus_di": 15.0, "minus_di": 18.0}},
}


class TestBuildCache(unittest.TestCase):
    def test_maps_regime_via_capabilities(self):
        def fetch(sym):
            return {"BTC": _TREND_CAPS, "ETH": _CHOP_CAPS}.get(sym, {})

        data = rrc.build_cache(["BTC", "ETH", "SOL"], fetch)
        self.assertIn("_updated", data)
        self.assertEqual(data["BTC"]["exit_regime"], "trend")
        self.assertEqual(data["ETH"]["exit_regime"], "chop")
        self.assertEqual(data["SOL"]["exit_regime"], "default")  # 无能力 → fail-open

    def test_fetcher_exception_fail_open(self):
        def fetch(sym):
            raise RuntimeError("54 域不可用")

        data = rrc.build_cache(["BTC"], fetch)
        self.assertEqual(data["BTC"]["exit_regime"], "default")
        self.assertEqual(data["BTC"]["confidence"], 0.0)


class TestWriteAndRoundtrip(unittest.TestCase):
    def test_write_then_cached_provider_reads_same(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "nested" / "regime_cache.json"

            def fetch(sym):
                return _TREND_CAPS if sym == "BTC" else {}

            data = rrc.build_cache(["BTC"], fetch)
            rrc.write_cache(path, data)

            # 文件确实落盘且是合法 JSON
            self.assertTrue(path.exists())
            raw = json.loads(path.read_text())
            self.assertEqual(raw["BTC"]["exit_regime"], "trend")

            # 热路径 provider 回环读到同一 regime
            sig = CachedRegimeProvider(path, ttl_sec=3600).get("BTC")
            self.assertEqual(sig.exit_regime, "trend")

    def test_atomic_write_no_tmp_leftover(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "regime_cache.json"
            rrc.write_cache(path, {"_updated": "x"})
            leftovers = [p.name for p in Path(td).iterdir() if p.name.endswith(".tmp")]
            self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
