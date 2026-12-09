"""预测市场索引自修复测试：文件缺失 → 真实刷新重建；失败显式降级不伪造。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import fundamental_snapshot  # noqa: E402

INDEX_NAME = "pm_markets_active_filtered_local.json"


def _write_index(td: str, markets=None) -> Path:
    p = Path(td) / INDEX_NAME
    p.write_text(
        json.dumps(markets or [{"market_uid": "polymarket:1", "calendar": {"event_id": "evt1"}}]),
        encoding="utf-8",
    )
    return p


class LoadPmIndexSelfHealTest(unittest.TestCase):
    def test_present_does_not_trigger_self_heal(self):
        """索引存在时不触发自修复，正常读取。"""
        with tempfile.TemporaryDirectory() as td:
            _write_index(td)
            with (
                mock.patch.object(fundamental_snapshot, "_resolve_29_ml_dir", return_value=td),
                mock.patch.object(fundamental_snapshot, "_self_heal_pm_index") as heal,
            ):
                index, meta = fundamental_snapshot._load_pm_market_index()
            self.assertEqual(meta["self_healed"], False)
            self.assertEqual(meta["heal_status"], "none")
            self.assertEqual(index, {"evt1": [mock.ANY]})
            heal.assert_not_called()

    def test_missing_heal_success_reads_rebuilt_index(self):
        """文件缺失 + 自修复成功 → 读取重建后的索引，meta 标记已自愈。"""
        with tempfile.TemporaryDirectory() as td:
            # 模拟自修复在调用期间把文件写出来
            def _fake_heal():
                _write_index(td, [{"market_uid": "polymarket:2", "calendar": {"event_id": "evt2"}}])
                return True, "healed"

            with (
                mock.patch.object(fundamental_snapshot, "_resolve_29_ml_dir", return_value=td),
                mock.patch.object(
                    fundamental_snapshot, "_self_heal_pm_index", side_effect=_fake_heal
                ) as heal,
            ):
                index, meta = fundamental_snapshot._load_pm_market_index()
            self.assertTrue(meta["self_healed"])
            self.assertEqual(meta["heal_status"], "ok")
            self.assertEqual(meta["heal_reason"], "healed")
            self.assertIn("evt2", index)
            heal.assert_called_once_with()

    def test_missing_heal_failed_degrades_without_fabrication(self):
        """自修复失败 → 空索引 + 失败标记，绝不伪造数据。"""
        with tempfile.TemporaryDirectory() as td:
            with (
                mock.patch.object(fundamental_snapshot, "_resolve_29_ml_dir", return_value=td),
                mock.patch.object(
                    fundamental_snapshot,
                    "_self_heal_pm_index",
                    return_value=(False, "refresh_timeout"),
                ) as heal,
            ):
                index, meta = fundamental_snapshot._load_pm_market_index()
            self.assertEqual(index, {})
            self.assertTrue(meta["self_healed"])
            self.assertEqual(meta["heal_status"], "failed")
            self.assertEqual(meta["heal_reason"], "refresh_timeout")
            # 目录里不应残留伪造的索引文件
            self.assertFalse((Path(td) / INDEX_NAME).exists())
            heal.assert_called_once_with()

    def test_missing_heal_returns_ok_but_no_file_still_degrades(self):
        """自修复报成功但文件实际没写出 → 仍降级（防御性，不信口头成功）。"""
        with tempfile.TemporaryDirectory() as td:
            with (
                mock.patch.object(fundamental_snapshot, "_resolve_29_ml_dir", return_value=td),
                mock.patch.object(
                    fundamental_snapshot, "_self_heal_pm_index", return_value=(True, "healed")
                ),
            ):
                index, meta = fundamental_snapshot._load_pm_market_index()
            self.assertEqual(index, {})
            self.assertEqual(meta["heal_status"], "failed")


class SelfHealOrchestrationTest(unittest.TestCase):
    """验证 _self_heal_pm_index 的编排：调用参数、stdout 保护、返回值。"""

    def _patched(self, td, fake_main):
        fake_mod = mock.MagicMock()
        fake_mod.main = fake_main
        return mock.patch.object(
            fundamental_snapshot, "_resolve_29_ml_dir", return_value=td
        ), mock.patch.dict(sys.modules, {"pm_n6_market_refresh": fake_mod})

    def test_invokes_refresh_with_dal_source_and_detects_output(self):
        with tempfile.TemporaryDirectory() as td:

            def _main(argv):
                self.assertEqual(argv, ["--source", "dal"])
                (Path(td) / INDEX_NAME).write_text("[]", encoding="utf-8")
                return 0

            p1, p2 = self._patched(td, mock.MagicMock(side_effect=_main, return_value=0))
            with p1, p2:
                ok, reason = fundamental_snapshot._self_heal_pm_index()
            self.assertTrue(ok)
            self.assertEqual(reason, "healed")

    def test_refresh_nonzero_rc_is_failure(self):
        with tempfile.TemporaryDirectory() as td:
            p1, p2 = self._patched(td, mock.MagicMock(return_value=1))
            with p1, p2:
                ok, reason = fundamental_snapshot._self_heal_pm_index()
            self.assertFalse(ok)
            self.assertEqual(reason, "refresh_rc_1")
            self.assertFalse((Path(td) / INDEX_NAME).exists())

    def test_refresh_raises_is_failure(self):
        with tempfile.TemporaryDirectory() as td:

            def _boom(_argv):
                raise RuntimeError("network down")

            p1, p2 = self._patched(td, mock.MagicMock(side_effect=_boom))
            with p1, p2:
                ok, reason = fundamental_snapshot._self_heal_pm_index()
            self.assertFalse(ok)
            self.assertTrue(reason.startswith("refresh_error:RuntimeError"))

    def test_refresh_zero_but_no_output_is_failure(self):
        with tempfile.TemporaryDirectory() as td:
            p1, p2 = self._patched(td, mock.MagicMock(return_value=0))
            with p1, p2:
                ok, reason = fundamental_snapshot._self_heal_pm_index()
            self.assertFalse(ok)
            self.assertEqual(reason, "refresh_no_output")

    def test_file_appears_while_waiting_lock_reports_healed(self):
        """双检：拿到锁时文件已被其它进程生成 → already_healed，不再调刷新。"""
        with tempfile.TemporaryDirectory() as td:
            _write_index(td)  # 文件在获取锁前就存在
            fake_main = mock.MagicMock()
            p1, p2 = self._patched(td, fake_main)
            with p1, p2:
                ok, reason = fundamental_snapshot._self_heal_pm_index()
            self.assertTrue(ok)
            self.assertEqual(reason, "already_healed")
            fake_main.assert_not_called()


if __name__ == "__main__":
    unittest.main()
