# -*- coding: utf-8 -*-
"""P1-2：逐币数据装配（19/11 本地 K 线 → 本地 MA200 + 40 washout 回退）。"""

from __future__ import annotations

import csv
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from strategic_extension import per_token_data as ptd  # noqa: E402


def _write_hourly_csv(path: Path, closes, day_start: datetime):
    """写 1H CSV：每天 1 根（00:00 UTC），close 按给定序列。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["timestamp", "open", "high", "low", "close", "volume"])
        for i, close in enumerate(closes):
            ts = int((day_start + timedelta(days=i)).timestamp() * 1000)
            w.writerow([ts, close, close, close, close, 1.0])


def _write_json(path: Path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _builder(tmp_path, now=None, min_bars=200, max_stale_days=3):
    return ptd.PerTokenDataBuilder(
        klines_dir=tmp_path / "klines",
        cycle_state_path=tmp_path / "cycle_state.json",
        washout_path=tmp_path / "washout_verdicts.json",
        min_bars=min_bars,
        max_stale_days=max_stale_days,
        now=now,
    )


def test_local_ma200_from_klines(tmp_path):
    now = datetime(2026, 12, 2, tzinfo=timezone.utc)
    # 240 天，前 40 天后 200 天 close=41..240 → MA200=mean(41..240)=140.5
    _write_hourly_csv(
        tmp_path / "klines" / "AAA_1H.csv", list(range(1, 241)), now - timedelta(days=239)
    )
    result = _builder(tmp_path, now=now).build("AAA", asset_class="crypto_usdt")
    ma = result["inputs"]["ma200"]
    assert ma["available"] is True
    assert ma["source"] == "local_ma200"
    assert ma["bars"] == 200
    assert ma["above"] is True
    assert result["coin_data"]["ma200_distance_percentile"] == 1.0  # 70.8% 距离被上限截断
    assert result["skipped_reason"] is None


def test_prefers_40_technical_anchor(tmp_path):
    now = datetime(2026, 12, 2, tzinfo=timezone.utc)
    _write_json(
        tmp_path / "cycle_state.json",
        {
            "generated_at": (now - timedelta(hours=2)).isoformat(),
            "technical_anchor": {"assets": {"AAA/USDT": {"above": True, "distance_pct": 10.0}}},
        },
    )
    result = _builder(tmp_path, now=now).build("AAA", asset_class="crypto_usdt")
    ma = result["inputs"]["ma200"]
    assert ma["source"] == "40-technical-anchor"
    assert ma["available"] is True
    assert result["coin_data"]["ma200_distance_percentile"] == 0.6


def test_local_ma200_below_ma_scores_below_half(tmp_path):
    """本地 K 线跌破 MA200：分位必须低于 0.5（旧公式会错误地给到 0.5 以上）。"""
    now = datetime(2026, 12, 2, tzinfo=timezone.utc)
    closes = [1000] + [100] * 238 + [70]
    _write_hourly_csv(tmp_path / "klines" / "AAA_1H.csv", closes, now - timedelta(days=239))
    result = _builder(tmp_path, now=now).build("AAA", asset_class="crypto_usdt")
    ma = result["inputs"]["ma200"]
    assert ma["above"] is False
    assert result["coin_data"]["ma200_distance_percentile"] < 0.5


def test_insufficient_history_skipped(tmp_path):
    now = datetime(2026, 12, 2, tzinfo=timezone.utc)
    _write_hourly_csv(
        tmp_path / "klines" / "AAA_1H.csv", list(range(1, 51)), now - timedelta(days=49)
    )
    result = _builder(tmp_path, now=now).build("AAA", asset_class="crypto_usdt")
    assert result["inputs"]["ma200"]["available"] is False
    assert result["skipped_reason"] == "insufficient_history"
    assert "ma200_distance_percentile" not in result["coin_data"]


def test_stale_klines_skipped(tmp_path):
    now = datetime(2026, 12, 20, tzinfo=timezone.utc)
    _write_hourly_csv(
        tmp_path / "klines" / "AAA_1H.csv",
        list(range(1, 241)),
        datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    result = _builder(tmp_path, now=now).build("AAA", asset_class="crypto_usdt")
    assert result["inputs"]["kline"]["stale"] is True
    assert result["skipped_reason"] == "stale_klines"


def test_stale_but_insufficient_history_labels_insufficient(tmp_path):
    """新上市合约：本地 K 线既过期又不足 200 根，应标 insufficient_history 而非 stale_klines。"""
    now = datetime(2026, 12, 20, tzinfo=timezone.utc)
    _write_hourly_csv(
        tmp_path / "klines" / "AAA_1H.csv", list(range(1, 51)), now - timedelta(days=80)
    )
    result = _builder(tmp_path, now=now).build("AAA", asset_class="crypto_usdt")
    assert result["inputs"]["kline"]["stale"] is True
    assert result["skipped_reason"] == "insufficient_history"


def test_technical_anchor_accepts_base_symbol_for_non_crypto(tmp_path):
    """40 对非加密标的写基础符号键（AAA），43 也要能匹配。"""
    now = datetime(2026, 12, 2, tzinfo=timezone.utc)
    _write_json(
        tmp_path / "cycle_state.json",
        {
            "generated_at": (now - timedelta(hours=2)).isoformat(),
            "technical_anchor": {"assets": {"AAA": {"above": False, "distance_pct": -10.0}}},
        },
    )
    result = _builder(tmp_path, now=now).build("AAA", asset_class="us_stock")
    ma = result["inputs"]["ma200"]
    assert ma["source"] == "40-technical-anchor"
    assert ma["available"] is True
    # dist_pct 带符号（-10%）：0.5 + (-0.1) = 0.4，跌破 MA200 分位必须下行
    assert result["coin_data"]["ma200_distance_percentile"] == 0.4


def test_washout_regime_mapping(tmp_path):
    now = datetime(2026, 12, 2, tzinfo=timezone.utc)
    _write_json(
        tmp_path / "washout_verdicts.json",
        {
            "generated_at": (now - timedelta(hours=2)).isoformat(),
            "verdicts": {
                "AAA/USDT": {"label": "washout"},
                "BBB/USDT": {"label": "weakness"},
                "CCC/USDT": {"label": "unknown"},
            },
        },
    )
    b = _builder(tmp_path, now=now)
    a = b.build("AAA", asset_class="crypto_usdt")
    c = b.build("CCC", asset_class="crypto_usdt")
    assert a["coin_data"]["regime"] == "ranging"
    assert a["inputs"]["washout"]["label"] == "washout"
    assert "regime" not in c["coin_data"]
    assert c["inputs"]["washout"]["available"] is False


def test_unknown_asset_class_skipped(tmp_path):
    result = _builder(tmp_path).build("AAA", asset_class="unknown")
    assert result["skipped_reason"] == "no_asset_class"


def test_missing_everything_fail_open(tmp_path):
    result = _builder(tmp_path).build("ZZZ", asset_class="us_stock")
    assert result["symbol"] == "ZZZ"
    assert result["pair"] == "ZZZ/USDT"
    assert result["inputs"]["ma200"]["available"] is False
    assert result["inputs"]["kline"]["available"] is False
    assert result["skipped_reason"] == "insufficient_history"


def test_asset_class_from_universe_when_omitted(tmp_path, monkeypatch):
    monkeypatch.setattr(
        ptd,
        "get_universe",
        lambda force=False: {
            "symbols": ["AAA"],
            "assets": {"AAA": {"category": "crypto", "asset_class": "crypto_usdt"}},
        },
    )
    result = _builder(tmp_path).build("AAA")
    assert result["asset_class"] == "crypto_usdt"
    assert result["skipped_reason"] == "insufficient_history"  # 无 K 线，但资产类已解析
