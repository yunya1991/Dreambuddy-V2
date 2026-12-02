#!/usr/bin/env python3
"""11 域 K 线 CSV 增量刷新（refresh_klines_csv）单测。

覆盖：只追加更晚 bar、重叠行本地优先（不被他源数值污染）、二次运行幂等、
git 跟踪文件默认跳过、无本地文件时用拉取结果新建。拉取层用 fake 替身，不联网。
"""

import importlib
import sys
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

BASE_DIR = Path(__file__).resolve().parents[2]  # 11-易经推理系统/scripts
sys.path.insert(0, str(BASE_DIR))

COLS = ["open", "high", "low", "close", "volume"]


def _mod():
    try:
        return importlib.import_module("refresh_klines_csv")
    except ModuleNotFoundError:
        return None


def _df(times, closes):
    idx = pd.to_datetime(times, utc=True)
    return pd.DataFrame({c: [float(x) for x in closes] for c in COLS}, index=idx)


T = ["2026-11-27T01:00:00Z", "2026-11-27T02:00:00Z", "2026-11-27T03:00:00Z"]
T_LATE = ["2026-11-27T04:00:00Z", "2026-11-27T05:00:00Z"]


class RefreshKlinesCsvTest(unittest.TestCase):
    def setUp(self):
        self.mod = _mod()
        self.assertIsNotNone(self.mod, "缺少 scripts/refresh_klines_csv.py")
        import tempfile

        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.patch_dir = mock.patch.object(self.mod, "KLINES_DIR", self.dir)
        self.patch_dir.start()

    def tearDown(self):
        self.patch_dir.stop()
        self.tmp.cleanup()

    def _fake_load(self, symbol, timeframe="1H"):
        p = self.dir / f"{symbol.upper()}_{timeframe}.csv"
        if not p.exists():
            return None
        df = pd.read_csv(p, index_col="timestamp")
        df.index = pd.to_datetime(df.index, utc=True)
        return df[COLS]

    def _write_local(self, symbol, df):
        df.index.name = "timestamp"
        df.to_csv(self.dir / f"{symbol}_1H.csv")

    def test_appends_only_newer_and_local_wins_on_overlap(self):
        self._write_local("BNB", _df(T, [100, 101, 102]))
        # fetched 含重叠 T2(=999) 与更晚 T_LATE
        fetched = _df([T[2]] + T_LATE, [999, 104, 105])
        with (
            mock.patch.object(self.mod, "load_kline_from_local", self._fake_load),
            mock.patch.object(self.mod, "fetch_okx_klines", lambda *a, **k: fetched),
            mock.patch.object(self.mod, "_git_tracked", lambda p: False),
        ):
            rec = self.mod.refresh_one("BNB", "1H")
        self.assertEqual(rec["status"], "refreshed")
        self.assertEqual(rec["added"], 2)
        out = self._fake_load("BNB")
        self.assertEqual(len(out), 5)
        # 重叠 T2 保留本地 102，而非 fetched 999
        self.assertEqual(float(out.loc[pd.Timestamp(T[2]), "close"]), 102.0)
        self.assertEqual(float(out.loc[pd.Timestamp(T_LATE[-1]), "close"]), 105.0)

    def test_second_run_is_idempotent(self):
        self._write_local("LINK", _df(T, [10, 11, 12]))
        fetched = _df(T_LATE, [13, 14])
        with (
            mock.patch.object(self.mod, "load_kline_from_local", self._fake_load),
            mock.patch.object(self.mod, "fetch_okx_klines", lambda *a, **k: fetched),
            mock.patch.object(self.mod, "_git_tracked", lambda p: False),
        ):
            r1 = self.mod.refresh_one("LINK", "1H")
            r2 = self.mod.refresh_one("LINK", "1H")
        self.assertEqual(r1["status"], "refreshed")
        self.assertEqual(r1["added"], 2)
        self.assertEqual(r2["status"], "up_to_date")
        self.assertEqual(r2["added"], 0)
        self.assertEqual(len(self._fake_load("LINK")), 5)

    def test_tracked_file_skipped_by_default(self):
        with (
            mock.patch.object(self.mod, "load_kline_from_local", self._fake_load),
            mock.patch.object(self.mod, "fetch_okx_klines", lambda *a, **k: _df(T, [1, 2, 3])),
            mock.patch.object(self.mod, "_git_tracked", lambda p: True),
        ):
            rec = self.mod.refresh_one("UNI", "1H")
        self.assertEqual(rec["status"], "skipped_tracked")
        self.assertFalse((self.dir / "UNI_1H.csv").exists())

    def test_no_local_creates_from_fetch(self):
        fetched = _df(T, [1, 2, 3])
        with (
            mock.patch.object(self.mod, "load_kline_from_local", self._fake_load),
            mock.patch.object(self.mod, "fetch_okx_klines", lambda *a, **k: fetched),
            mock.patch.object(self.mod, "_git_tracked", lambda p: False),
        ):
            rec = self.mod.refresh_one("CRCL", "1H")
        self.assertEqual(rec["status"], "refreshed")
        self.assertEqual(rec["added"], 3)
        self.assertEqual(len(self._fake_load("CRCL")), 3)

    def test_dry_run_does_not_write(self):
        self._write_local("ARB", _df(T, [1, 2, 3]))
        with (
            mock.patch.object(self.mod, "load_kline_from_local", self._fake_load),
            mock.patch.object(self.mod, "fetch_okx_klines", lambda *a, **k: _df(T_LATE, [4, 5])),
            mock.patch.object(self.mod, "_git_tracked", lambda p: False),
        ):
            rec = self.mod.refresh_one("ARB", "1H", dry_run=True)
        self.assertEqual(rec["status"], "would_refresh")
        self.assertEqual(len(self._fake_load("ARB")), 3)


if __name__ == "__main__":
    unittest.main()
