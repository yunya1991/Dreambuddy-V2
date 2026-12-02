# -*- coding: utf-8 -*-
"""43 道/天/地独立证据采集（E1）。

只读直连原始源，不消费 40 中间产物：
- 价格源：18 `data_center.market.price_source.fetch_daily`（日线，UTC 已收盘）
- 宏观源：19 DAL `MarketMacroRepository`（mm_metrics：FRED / 稳定币 / 恐惧贪婪）
- 洗盘：11 BCRM2 `WashoutDetector`（复用不复制）

输出 `coin_data`（逐币）与 `source_payloads`（source_id → 值/时间/样本），
交给 `EvidenceProvider` 统一计量 default_ratio。任何采集失败 fail-open 为缺失，
不写 50、不伪造 0；缺失由发布闸门拦截。
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from strategic_extension.macro_algorithms import (
    clock_quadrant,
    latest_common_month,
    pct_rank,
    yoy,
)
from strategic_extension.regime_classifier import classify_market_regime

_REPO_ROOT = Path(__file__).resolve().parents[2]
PRICE_SOURCE = "18-数据获取中心/price_source"
DB_SOURCE = "18-数据获取中心/data_center.db"
KLINE_SOURCE = "11-易经推理系统/scripts/data/klines"

_DAY_SECONDS = 86400
_MIN_BARS = 200
_ATR_WINDOW = 14
_FTD_LOOKBACK = 20
_FTD_MIN_RETURN = 0.015
_FTD_VOLUME_MULT = 1.2

_WASHOUT_REGIME = {"washout": "ranging", "weakness": "trend_down"}


def _to_utc(value: Any) -> Optional[datetime]:
    if value is None or value == "":
        return None
    try:
        if isinstance(value, (int, float)):
            ts = float(value)
            if ts > 1e11:
                ts /= 1000.0
            return datetime.fromtimestamp(ts, timezone.utc)
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:  # noqa: BLE001
        return None


def _bar_ts(bar: Dict[str, Any]) -> Optional[datetime]:
    ts = bar.get("ts_ms") or bar.get("timestamp") or bar.get("ts")
    return _to_utc(ts)


def _atr_pct_series(bars: List[Dict[str, Any]]) -> List[float]:
    trs: List[float] = []
    for i in range(1, len(bars)):
        high = float(bars[i]["high"])
        low = float(bars[i]["low"])
        prev_close = float(bars[i - 1]["close"])
        trs.append(max(high - low, abs(high - prev_close), abs(low - prev_close)))
    out: List[float] = []
    for i in range(_ATR_WINDOW, len(trs) + 1):
        atr = sum(trs[i - _ATR_WINDOW : i]) / _ATR_WINDOW
        close = float(bars[i]["close"])
        if close > 0:
            out.append(atr / close * 100.0)
    return out


def _ftd_signal(bars: List[Dict[str, Any]]) -> int:
    """Follow-Through Day：放量上涨 +1 / 放量下跌 -1 / 其余 0（固定阈值，不猜方向）。"""
    if len(bars) < _FTD_LOOKBACK + 2:
        return 0
    closes = [float(b["close"]) for b in bars]
    vols = [float(b.get("volume") or 0) for b in bars]
    prev_close, last = closes[-2], closes[-1]
    if prev_close <= 0:
        return 0
    avg_vol = sum(vols[-(_FTD_LOOKBACK + 1) : -1]) / _FTD_LOOKBACK
    if avg_vol <= 0:
        return 0
    ret = (last - prev_close) / prev_close
    vol_ok = vols[-1] > _FTD_VOLUME_MULT * avg_vol
    if ret >= _FTD_MIN_RETURN and vol_ok:
        return 1
    if ret <= -_FTD_MIN_RETURN and vol_ok:
        return -1
    return 0


def derive_price_evidence(bars: List[Dict[str, Any]]) -> Dict[str, Any]:
    """从日线推导逐币技术证据（全部可复算；不足样本返回空，不补默认）。"""
    if len(bars) < _MIN_BARS:
        return {}
    closes = [float(b["close"]) for b in bars]
    highs = [float(b["high"]) for b in bars]
    lows = [float(b["low"]) for b in bars]
    last = closes[-1]

    window = closes[-_MIN_BARS:]
    ma200 = sum(window) / _MIN_BARS
    if ma200 <= 0:
        return {}
    pct = (last - ma200) / ma200
    # pct 自带符号：高于 MA200 上行、低于 MA200 下行，统一用 0.5+pct 后截断
    ma200_pctile = min(1.0, max(0.0, 0.5 + pct))

    atr_series = _atr_pct_series(bars)
    atr_latest = atr_series[-1] if atr_series else None
    atr_pctile = pct_rank(atr_series, atr_latest) if atr_latest is not None else None

    amp_window = min(20, len(bars))
    amplitude = (
        sum(
            (highs[i] - lows[i]) / closes[i] * 100.0
            for i in range(len(bars) - amp_window, len(bars))
            if closes[i] > 0
        )
        / amp_window
    )

    cycle_window = closes[-1460:] if len(closes) >= 1460 else closes
    lo, hi = min(cycle_window), max(cycle_window)
    cycle_pos = (last - lo) / (hi - lo) if hi > lo else None

    mas = []
    for w in (30, 65, 128, 200):
        if len(closes) >= w:
            mas.append(sum(closes[-w:]) / w)
    spring = 100.0 * sum(1 for ma in mas if last >= ma) / len(mas) if mas else None

    out: Dict[str, Any] = {
        "ma200_distance_percentile": round(ma200_pctile, 4),
        "price_amplitude": round(amplitude, 4),
    }
    if atr_latest is not None:
        out["atr"] = round(atr_latest, 4)
    if atr_pctile is not None:
        out["atr_percentile"] = round(atr_pctile, 4)
    if cycle_pos is not None:
        out["cycle4y_t_rel"] = round(max(0.0, min(1.0, cycle_pos)), 4)
    if spring is not None:
        out["spring_force_score"] = round(spring, 2)
    out["ftd_signal"] = _ftd_signal(bars)
    return out


def _change_pct(points: List[Any]) -> Optional[float]:
    if not points or len(points) < 2:
        return None
    first = float(points[0][1])
    last = float(points[-1][1])
    if first == 0:
        return None
    return (last - first) / first * 100.0


def build_macro_payload(snapshot: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """把 18/19 宏观快照映射为契约字段；缺什么就不写什么。"""
    if not isinstance(snapshot, dict):
        return {"values": {}, "as_of": None, "samples": 0}
    values: Dict[str, Any] = {}
    fred = snapshot.get("fred") if isinstance(snapshot.get("fred"), dict) else {}

    fedfunds = fred.get("FEDFUNDS") or []
    if fedfunds:
        values["fedfunds_rate"] = float(fedfunds[-1][1])

    total = snapshot.get("stablecoin_total_bln") or []
    if total:
        values["stablecoin_mcap_bln"] = float(total[-1][1])
        if len(total) >= 2 and float(total[0][1]) != 0:
            values["stablecoin_change_rate"] = (float(total[-1][1]) - float(total[0][1])) / float(
                total[0][1]
            )

    fear_greed = snapshot.get("fear_greed")
    if isinstance(fear_greed, (list, tuple)) and len(fear_greed) >= 2:
        try:
            values["policy_sentiment_score"] = float(fear_greed[0]) / 100.0
        except (TypeError, ValueError):
            pass

    indpro = dict(fred.get("INDPRO") or [])
    cpi = dict(fred.get("CPIAUCSL") or [])
    if indpro and cpi:
        month = latest_common_month(indpro, cpi)
        if month:
            phase = clock_quadrant(yoy(indpro, month), yoy(cpi, month))
            if phase:
                values["merrill_phase"] = phase

    walcl_chg = _change_pct(fred.get("WALCL") or [])
    m2_chg = _change_pct(fred.get("M2SL") or [])
    if walcl_chg is not None and m2_chg is not None:
        liquidity = 0.5 + ((walcl_chg + m2_chg) / 2.0) / 20.0
        values["liquidity_score"] = round(max(0.0, min(1.0, liquidity)), 4)

    return {
        "values": values,
        "as_of": snapshot.get("as_of"),
        "samples": len(values),
    }


class MacroMetricReader:
    """19 DAL 只读宏观读取器（生产默认）；任何异常向上抛，由采集器 fail-open。"""

    def __init__(self, repo=None, now: Optional[datetime] = None) -> None:
        self._repo_obj = repo
        self.now = _to_utc(now) or datetime.now(timezone.utc)

    def _repo(self):
        if self._repo_obj is not None:
            return self._repo_obj
        dal_path = str(_REPO_ROOT / "19-数据访问层")
        data_dir = str(_REPO_ROOT / "19-数据访问层" / "data")
        # 本地默认读 19 只读副本；生产已配 DB_BACKEND/DAL_DB_PATH 时保持原值
        os.environ.setdefault("DB_BACKEND", "sqlite_unified")
        os.environ.setdefault("DATA_DIR", data_dir)
        os.environ.setdefault("DAL_DB_PATH", str(Path(data_dir) / "dreambuddy_core.db"))
        if dal_path not in sys.path:
            sys.path.insert(0, dal_path)
        from dreambuddy_dal import get_market_macro_repo

        return get_market_macro_repo()

    def _series(self, repo, sub_category: str, days: int) -> List[Any]:
        start = self.now - timedelta(days=days)
        end = self.now + timedelta(days=1)
        rows = repo.query_metric_by_time(sub_category, "value", start, end)
        return [(ts, float(v)) for _, _, v, ts in rows]

    def snapshot(self) -> Dict[str, Any]:
        repo = self._repo()
        fred: Dict[str, List[Any]] = {}
        for sid in ("FEDFUNDS", "INDPRO", "CPIAUCSL", "WALCL", "M2SL"):
            points = self._series(repo, sid, 1100)
            if points:
                fred[sid] = [(ts.strftime("%Y-%m"), v) for ts, v in points]

        stable = repo.query_metric_by_time(
            "stablecoins_top_10",
            "total_circulating_usd_bln",
            self.now - timedelta(days=14),
            self.now + timedelta(days=1),
        )
        stable_points = [(ts, float(v)) for _, _, v, ts in stable]

        fg = repo.query_latest_metric("crypto_fear_greed", "value")
        fear_greed = (float(fg[1]), fg[2]) if fg else None

        stamps = [ts for ts, _ in stable_points]
        if fred.get("FEDFUNDS"):
            stamps.append(_to_utc(fred["FEDFUNDS"][-1][0]))
        as_of = max([s for s in stamps if s is not None], default=None)
        return {
            "as_of": (as_of or self.now).isoformat(),
            "fred": fred,
            "stablecoin_total_bln": stable_points,
            "fear_greed": fear_greed,
        }


def _default_price_fetcher(symbol: str, days: int = 400) -> List[Dict[str, Any]]:
    price_path = str(_REPO_ROOT / "18-数据获取中心")
    if price_path not in sys.path:
        sys.path.insert(0, price_path)
    from data_center.market import price_source

    return price_source.fetch_daily(symbol, days=days)["bars"]


def _default_washout_reader(symbol: str, bars: List[Dict[str, Any]]) -> Dict[str, Any]:
    """11 BCRM2 WashoutDetector（复用不复制）；失败 → unknown（默认）。"""
    try:
        bcrm2_path = str(_REPO_ROOT / "11-易经推理系统" / "scripts" / "memory_l4")
        if bcrm2_path not in sys.path:
            sys.path.insert(0, bcrm2_path)
        import pandas as pd
        from bcrm2.washout_classifier import EnhancedWashoutClassifier
        from bcrm2.washout_detector import WashoutDetector
        from bcrm2.washout_features import WashoutFeatureExtractor

        df = pd.DataFrame(bars)[["open", "high", "low", "close", "volume"]].astype(float)
        detector = WashoutDetector(
            enable=True,
            classifier=EnhancedWashoutClassifier(),
            feature_extractor=WashoutFeatureExtractor(),
        )
        verdict = detector.run(symbol, df, {})
        return {
            "label": verdict.label.value,
            "confidence": verdict.confidence,
            "as_of": datetime.now(timezone.utc).isoformat(),
        }
    except Exception:  # noqa: BLE001  fail-open：洗盘缺失不阻断
        return {"label": "unknown"}


class MacroEvidenceCollector:
    """道/天/地独立采集器（只读；依赖可注入，便于测试与灰度）。"""

    def __init__(
        self,
        price_fetcher: Optional[Callable[..., List[Dict[str, Any]]]] = None,
        macro_reader: Optional[Any] = None,
        washout_reader: Optional[Callable[..., Dict[str, Any]]] = None,
        now: Optional[datetime] = None,
    ) -> None:
        self._price_fetcher = price_fetcher or _default_price_fetcher
        self._macro_reader = macro_reader or MacroMetricReader(now=now)
        self._washout_reader = washout_reader or _default_washout_reader
        self.now = _to_utc(now) or datetime.now(timezone.utc)

    def collect(self, symbol: str, asset_class: str) -> Dict[str, Any]:
        sym = str(symbol).strip().upper()
        bars: List[Dict[str, Any]] = []
        try:
            bars = list(self._price_fetcher(sym, days=1460) or [])
        except Exception:  # noqa: BLE001
            bars = []

        coin_data: Dict[str, Any] = {}
        payloads: Dict[str, Dict[str, Any]] = {}

        if len(bars) >= _MIN_BARS:
            technicals = derive_price_evidence(bars)
            coin_data.update(technicals)
            last_ts = _bar_ts(bars[-1])
            if "cycle4y_t_rel" in technicals:
                payloads[PRICE_SOURCE] = {
                    "values": {"cycle4y_t_rel": technicals["cycle4y_t_rel"]},
                    "as_of": (last_ts or self.now).isoformat(),
                    "samples": len(bars),
                }
            # 43 独立判定 regime（不调用 23）；洗盘事件命中时覆盖为事件态
            kline_data = {
                "close": [float(b["close"]) for b in bars],
                "high": [float(b["high"]) for b in bars],
                "low": [float(b["low"]) for b in bars],
            }
            base_regime = classify_market_regime(kline_data)
            if base_regime:
                coin_data["regime"] = base_regime
            try:
                verdict = self._washout_reader(sym, bars) or {}
            except Exception:  # noqa: BLE001
                verdict = {}
            washout_regime = _WASHOUT_REGIME.get(verdict.get("label"))
            if washout_regime:
                coin_data["regime"] = washout_regime

        try:
            snapshot = self._macro_reader.snapshot()
        except Exception:  # noqa: BLE001
            snapshot = None
        payloads[DB_SOURCE] = build_macro_payload(snapshot)

        return {
            "symbol": sym,
            "asset_class": asset_class,
            "coin_data": coin_data,
            "source_payloads": payloads,
        }
