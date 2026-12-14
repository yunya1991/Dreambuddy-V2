"""news_items.py 只读查询测试：分页、过滤、窗口与降级回退。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import news_items  # noqa: E402


def _iso(hours_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat(timespec="seconds")


def _digest_payload() -> dict:
    return {
        "generated_at": _iso(0.1),
        "stats": {"total": 3, "dedup_saved": 1},
        "coverage": {"zero_days": 0},
        "items": [
            {
                "id": "a",
                "ts": _iso(1),
                "title": "BTC ETF 单日流入创新高",
                "topic": "crypto_reg",
                "event_type": "flow",
                "sentiment": {"label": "利好", "score": 0.8},
                "importance": 90,
                "origin": "odaily",
                "source_url": "https://example.com/a",
            },
            {
                "id": "b",
                "ts": _iso(72),
                "title": "美联储官员发表讲话",
                "topic": "rates_policy",
                "event_type": "speech",
                "sentiment": {"label": "中性", "score": 0.0},
                "importance": 70,
                "origin": "cls",
                "source_url": "https://example.com/b",
            },
            {
                "id": "c",
                "ts": _iso(240),
                "title": "旧新闻：交易所储备下降",
                "topic": "crypto_reg",
                "event_type": "exchange",
                "sentiment": {"label": "利空", "score": -0.6},
                "importance": 60,
                "origin": "wublock",
                "source_url": "https://example.com/c",
            },
        ],
    }


class NewsItemsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.digest = Path(self.temp.name) / "news_digest.json"
        self.hot = Path(self.temp.name) / "hot_news.json"
        self.digest.write_text(json.dumps(_digest_payload(), ensure_ascii=False), encoding="utf-8")
        self.patches = [
            mock.patch.object(news_items, "DIGEST_PATH", self.digest),
            mock.patch.object(news_items, "HOT_PATH", self.hot),
        ]
        for patcher in self.patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_window_slices_digest(self):
        self.assertEqual(news_items.query("24h")["total"], 1)
        self.assertEqual(news_items.query("7d")["total"], 2)
        self.assertEqual(news_items.query("30d")["total"], 3)

    def test_filters_and_pagination(self):
        result = news_items.query("30d", topic="crypto_reg", q="btc", min_importance=50)
        self.assertEqual(result["matched"], 1)
        self.assertEqual(result["items"][0]["event_id"], "a")
        page = news_items.query("30d", limit=1, offset=1)
        self.assertEqual(page["returned"], 1)
        self.assertTrue(page["has_more"])
        self.assertEqual(page["items"][0]["event_id"], "b")

    def test_sentiment_filter(self):
        result = news_items.query("30d", sentiment="利空")
        self.assertEqual(result["matched"], 1)
        self.assertEqual(result["items"][0]["event_id"], "c")

    def test_rich_fields_region_entity_keyword_and_facets(self):
        payload = _digest_payload()
        item = payload["items"][0]
        item.update(
            {
                "event_class": "corporate",
                "tags": {
                    "actor": "贝莱德",
                    "region": ["US"],
                    "asset_class": ["equity_us"],
                    "confidence": 0.91,
                    "capacity": 0.8,
                },
                "entities": [
                    {
                        "symbol": "IBIT",
                        "name": "贝莱德比特币ETF",
                        "asset_class": "equity_us",
                        "exchange": "NASDAQ",
                        "role": "subject",
                        "confidence": 0.9,
                    }
                ],
                "parts": {"type": 0.4, "corroboration": 0.815},
                "dup_count": 4,
                "recomputed": False,
            }
        )
        self.digest.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

        result = news_items.query("24h", region="us", q="贝莱德")
        self.assertEqual(result["matched"], 1)
        normalized = result["items"][0]
        self.assertEqual(normalized["tags"]["actor"], "贝莱德")
        self.assertEqual(normalized["entities"][0]["exchange"], "NASDAQ")
        self.assertEqual(normalized["parts"]["corroboration"], 0.815)
        self.assertEqual(normalized["sentiment"]["confidence"], None)
        self.assertEqual(result["facets"]["region"]["US"], 1)
        self.assertEqual(result["facets"]["asset_class"]["equity_us"], 1)

        by_entity = news_items.query("24h", q="IBIT")
        self.assertEqual(by_entity["matched"], 1)
        # 选择 US 后，地区分面仍保留其他地区选项（忽略自身筛选）。
        self.assertIn("US", news_items.query("24h", region="US")["facets"]["region"])

    def test_enrich_29_failure_degrades_only_annotation(self):
        with mock.patch.object(news_items, "enrich_items_with_event29") as enrich:
            enrich.side_effect = RuntimeError("must not escape")
            result = news_items.query("24h", enrich_29=True)
            self.assertEqual(result["matched"], 1)
            self.assertFalse(result["event29"]["available"])
            self.assertIsNone(result["items"][0]["event29"])

        # 子进程失败的真实路径在 enrich_items_with_event29 内部捕获。
        with mock.patch.object(news_items.subprocess, "run", side_effect=OSError("no python")):
            items, meta = news_items.enrich_items_with_event29([{"title": "x"}])
        self.assertIsNone(items[0]["event29"])
        self.assertFalse(meta["available"])
        self.assertIn("OSError", meta["reason"])

    def test_legacy_digest_coverage_and_topics_recomputed_from_retained_items(self):
        result = news_items.query("30d")
        self.assertEqual(result["coverage_basis"], "retained_items_recomputed")
        self.assertEqual(sum(result["coverage"].values()), 3)
        self.assertEqual(result["topic_dist"]["crypto_reg"], 2)
        self.assertEqual(len(result["coverage"]), 30)

    def test_stored_retained_distributions_take_precedence_over_legacy_window_stats(self):
        payload = _digest_payload()
        payload["coverage"] = {"2026-11-15": 99}
        payload["topic_dist"] = {"other": 99, "crypto_reg": 1}
        payload["retained_coverage"] = {"2026-11-15": 1}
        payload["retained_topic_dist"] = {"crypto_reg": 1}
        payload["retained_dist_basis"] = "retained_items"
        self.digest.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

        result = news_items.query("24h")
        self.assertEqual(result["coverage"], payload["retained_coverage"])
        self.assertEqual(result["topic_dist"], {"crypto_reg": 1})
        self.assertEqual(result["coverage_basis"], "retained_items")

    def test_fallback_to_hot(self):
        self.digest.unlink()
        self.hot.write_text(
            json.dumps(
                {
                    "generated_at": _iso(0.2),
                    "stats": {"total": 1},
                    "top": [
                        {
                            "event_id": "h1",
                            "title": "热点新闻",
                            "topic": "macro",
                            "sentiment": {"label": "中性", "score": 0},
                            "importance": 66,
                            "published_at": _iso(1),
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        result = news_items.query("24h")
        self.assertEqual(result["source"], "hot_news")
        self.assertTrue(result["degraded"])
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["event_id"], "h1")

    def test_missing_sources_is_degraded_empty(self):
        self.digest.unlink()
        result = news_items.query("24h")
        self.assertTrue(result["degraded"])
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["items"], [])

    def test_default_query_is_chinese_and_language_can_be_explicit(self):
        payload = _digest_payload()
        payload["items"].append(
            {
                "id": "en",
                "ts": _iso(1),
                "title": "Bitcoin drops amid market selloff",
                "topic": "crypto_reg",
                "sentiment": {"label": "利空", "score": -0.6},
                "importance": 95,
                "origin": "coindesk",
                "lang": "en",
            }
        )
        payload["items"].append(
            {
                "id": "old-en",
                "ts": _iso(1),
                "title": "Ethereum fees spike amid market selloff",
                "topic": "crypto_reg",
                "sentiment": {"label": "利空", "score": -0.4},
                "importance": 94,
                "origin": "theblock",
            }
        )
        self.digest.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

        default = news_items.query("24h")
        self.assertEqual(default["total"], 1)
        self.assertEqual([item["event_id"] for item in default["items"]], ["a"])

        english = news_items.query("24h", lang="en")
        self.assertEqual({item["event_id"] for item in english["items"]}, {"en", "old-en"})

        all_items = news_items.query("24h", lang="all")
        self.assertEqual({item["event_id"] for item in all_items["items"]}, {"a", "en", "old-en"})


if __name__ == "__main__":
    unittest.main()
