"""新闻链路监控：exporter news_metrics/unit_metrics + watchdog 时间戳解析。

覆盖 2026-11-30 hot_news 静默停摆 2.3 天事故补齐的三类判据：
产物量（空榜）、单元存活、JSON 时间戳新鲜度。
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "scripts"))

import watchdog  # noqa: E402
from exporter.business_metrics_exporter import Collector  # noqa: E402


def _cfg(tmp_path: Path, payload: dict) -> Path:
    path = tmp_path / "monitoring.yaml"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


# ---------- exporter ----------


def test_news_metrics_reads_hot_news_counts(tmp_path: Path) -> None:
    news = tmp_path / "39-金融语义蒸馏系统/hot_news.json"
    news.parent.mkdir(parents=True)
    news.write_text(
        json.dumps(
            {
                "generated_at": "2026-11-30T03:38:37Z",
                "top": [{"rank": i} for i in range(50)],
                "stats": {"high_impact": 9, "total": 110},
            }
        ),
        encoding="utf-8",
    )
    cfg = _cfg(
        tmp_path,
        {
            "artifacts": [
                {
                    "name": "hot_news_39",
                    "path": "39-金融语义蒸馏系统/hot_news.json",
                    "timestamp_field": "generated_at",
                    "ttl_seconds": 3600,
                    "severity": "P1",
                }
            ]
        },
    )

    text = "\n".join(Collector(tmp_path, cfg, BASE / "config/domains.yaml").news_metrics())

    assert "dreambuddy_news_hot_top_count 50" in text
    assert "dreambuddy_news_hot_high_impact 9" in text
    assert "dreambuddy_news_hot_total_events 110" in text


def test_news_metrics_missing_file_is_zero(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path, {"artifacts": [{"name": "hot_news_39", "path": "39/x.json"}]})

    text = "\n".join(Collector(tmp_path, cfg, BASE / "config/domains.yaml").news_metrics())

    assert "dreambuddy_news_hot_top_count 0" in text


def test_unit_metrics_reports_active_state(tmp_path: Path) -> None:
    cfg = _cfg(
        tmp_path,
        {"units": [{"name": "definitely-not-a-real-unit", "severity": "P1"}, {"name": ""}]},
    )

    text = "\n".join(Collector(tmp_path, cfg, BASE / "config/domains.yaml").unit_metrics())

    assert 'dreambuddy_unit_active{unit="definitely-not-a-real-unit",severity="P1"} 0' in text
    # 空 name 被跳过，只产出一条
    assert text.count("dreambuddy_unit_active") == 1


def test_hot_news_artifact_age_uses_generated_at(tmp_path: Path) -> None:
    news = tmp_path / "39-金融语义蒸馏系统/hot_news.json"
    news.parent.mkdir(parents=True)
    old = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
    news.write_text(json.dumps({"generated_at": old, "top": []}), encoding="utf-8")
    cfg = _cfg(
        tmp_path,
        {
            "artifacts": [
                {
                    "name": "hot_news_39",
                    "path": "39-金融语义蒸馏系统/hot_news.json",
                    "timestamp_field": "generated_at",
                    "ttl_seconds": 3600,
                    "severity": "P1",
                }
            ]
        },
    )

    text = "\n".join(Collector(tmp_path, cfg, BASE / "config/domains.yaml").artifact_metrics())
    age = float(
        next(
            line.split()[1]
            for line in text.splitlines()
            if line.startswith("dreambuddy_artifact_age_seconds")
        )
    )
    assert 3 * 3600 - 60 < age < 3 * 3600 + 60, f"应取 generated_at（≈10800s），实际 {age}"


# ---------- watchdog ----------


def test_parse_iso_handles_z_and_naive() -> None:
    assert watchdog._parse_iso("2026-11-30T03:38:37Z") == watchdog._parse_iso(
        "2026-11-30T03:38:37+00:00"
    )
    assert watchdog._parse_iso("2026-11-30T11:38:37") > 0  # naive 按 UTC
    assert watchdog._parse_iso("") == 0.0
    assert watchdog._parse_iso(None) == 0.0
    assert watchdog._parse_iso("not-a-time") == 0.0


def test_json_age_missing_file_is_stale(tmp_path: Path) -> None:
    assert watchdog._json_age(tmp_path / "nope.json", "generated_at") == 10**9


def test_json_age_fresh(tmp_path: Path) -> None:
    path = tmp_path / "hot.json"
    fresh = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    path.write_text(json.dumps({"generated_at": fresh}), encoding="utf-8")

    age = watchdog._json_age(path, "generated_at")

    assert 0 < age < 600, f"应≈300s，实际 {age}"
