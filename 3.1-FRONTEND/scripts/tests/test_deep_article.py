# -*- coding: utf-8 -*-
"""SPEC-54e v0.4 深度文章展示执行器测试：多篇观点、排序、去重、FAIL-OPEN。"""

from __future__ import annotations

import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import data_query_executor as dqe  # noqa: E402


def _iso(days_ago: float = 0) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat(timespec="seconds")


def _row(body_id, title, symbols, content_len, days_ago=1, is_article=True):
    return {
        "body_id": body_id,
        "title": title,
        "source": "wallstreetcn",
        "event_time": _iso(days_ago),
        "source_url": f"https://example.com/{body_id}",
        "symbols": symbols,
        "content_text": f"{title} 正文",
        "content_len": content_len,
        "is_article": is_article,
    }


ROWS = [
    _row("b1", "英伟达财报深度解析", ["NVDA"], 900),
    # 标题不含实体但 symbols 命中，且更长：应排在标题命中之后
    _row("b2", "华尔街见闻早餐 FM", ["NVDA"], 3000),
    _row("b3", "英伟达旧文（超出 30d）", ["NVDA"], 900, days_ago=60),
    _row("b4", "美股宏观周报：利率路径", ["US500"], 1200),
    _row("b1", "英伟达财报深度解析（重复）", ["NVDA"], 900),
]


class DeepArticleExecutorTest(unittest.TestCase):
    def test_multi_view_title_first_and_dedup(self):
        with (
            mock.patch.object(dqe, "_deep_index", return_value=ROWS),
            mock.patch.object(
                dqe, "_deep_claim_view", return_value={"text": "标签", "source": "emergence_f3"}
            ),
        ):
            res = dqe.exec_deep_article_search("英伟达深度文章")
        self.assertTrue(res["handled"])
        self.assertFalse(res["degraded"])
        views = res["data"]["core_views"]
        self.assertEqual([v["body_id"] for v in views], ["b1", "b2"])
        self.assertTrue(all(v["view"]["text"] for v in views))

    def test_zero_match_is_handled_not_fabricated(self):
        with mock.patch.object(dqe, "_deep_index", return_value=ROWS):
            res = dqe.exec_deep_article_search("AAPL深度文章")
        self.assertTrue(res["handled"])
        self.assertEqual(res["data"]["matched"], 0)
        self.assertEqual(res["data"]["core_views"], [])

    def test_subject_mode_matches_macro(self):
        with (
            mock.patch.object(dqe, "_deep_index", return_value=ROWS),
            mock.patch.object(dqe, "_deep_claim_view", return_value={}),
        ):
            res = dqe.exec_deep_article_search("美股深度文章")
        self.assertEqual(res["data"]["entity"], "美股")
        self.assertIn("b4", [v["body_id"] for v in res["data"]["core_views"]])

    def test_disabled_switch_fails_open(self):
        with mock.patch.dict(os.environ, {"DEEP_ARTICLE_ENABLED": "0"}):
            res = dqe.exec_deep_article_search("美股深度文章")
        self.assertTrue(res["handled"])
        self.assertTrue(res["degraded"])

    def test_missing_index_fails_open(self):
        with mock.patch.object(dqe, "_deep_index", return_value=[]):
            res = dqe.exec_deep_article_search("美股深度文章")
        self.assertTrue(res["handled"])
        self.assertTrue(res["degraded"])

    def test_availability_facts_entity_level(self):
        with mock.patch.object(dqe, "_deep_index", return_value=ROWS):
            self.assertTrue(dqe._deep_article_facts(symbol="NVDA")["has_recent_article"])
            self.assertTrue(dqe._deep_article_facts(subject="美股")["has_recent_article"])
            self.assertFalse(dqe._deep_article_facts(symbol="AAPL")["has_recent_article"])

    def test_availability_facts_degraded_when_disabled(self):
        with mock.patch.dict(os.environ, {"DEEP_ARTICLE_ENABLED": "0"}):
            self.assertTrue(dqe._deep_article_facts(symbol="NVDA")["degraded"])


if __name__ == "__main__":
    unittest.main()
