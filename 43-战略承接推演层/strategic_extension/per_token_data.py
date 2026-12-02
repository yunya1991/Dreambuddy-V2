# -*- coding: utf-8 -*-
"""43 逐币数据装配（P1-2）。

把 11/19 本地 K 线与 40 产出物装配为五维计算的逐币输入：
- MA200：优先 40 `cycle_state.json` technical_anchor（按 pair 精确匹配）；
  缺失时由本地 1H K 线聚合成日线后自算（`source=local_ma200`）。
- 洗盘回退：读 40 `washout_verdicts.json` 的逐币判定，映射为地维 regime。
- 缺失不伪装中性：所有缺失写入 `inputs` 与 `skipped_reason`，由发布闸门决定是否发信号。

只读：绝不写 40 系统与 11 K 线文件。
"""

from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from strategic_extension.token_universe import get_universe

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_KLINES_DIR = _REPO_ROOT / "11-易经推理系统" / "scripts" / "data" / "klines"
DEFAULT_CYCLE_STATE_PATH = _REPO_ROOT / "40-周期神经网络系统" / "cycle_state.json"
DEFAULT_WASHOUT_PATH = _REPO_ROOT / "40-周期神经网络系统" / "washout_verdicts.json"

_MAX_40_AGE_SECONDS = 7 * 24 * 3600
_DAY_SECONDS = 86400

# 洗盘判定 → 地维 regime（与 cycle_state_adapter 口径一致；unknown 不注入）
_WASHOUT_REGIME_MAP = {"washout": "ranging", "weakness": "trend_down"}


def _to_utc(dt: Optional[datetime], default_now: bool = True) -> Optional[datetime]:
    if dt is None:
        return datetime.now(timezone.utc) if default_now else None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _load_json(path: Path) -> Dict[str, Any]:
    try:
        if not path.exists():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001  fail-open
        return {}


def _fresh_seconds(payload: Dict[str, Any], now: datetime) -> Optional[float]:
    """返回 payload.generated_at 距 now 的秒数；无时间戳/解析失败返回 None。"""
    gen = payload.get("generated_at") if isinstance(payload, dict) else None
    if not gen:
        return None
    try:
        if isinstance(gen, (int, float)):
            ts = float(gen)
            if ts > 1e11:  # 毫秒
                ts /= 1000.0
            return now.timestamp() - ts
        dt = datetime.fromisoformat(str(gen))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (now - dt.astimezone(timezone.utc)).total_seconds()
    except Exception:  # noqa: BLE001
        return None


def _is_fresh(payload: Dict[str, Any], now: datetime) -> bool:
    age = _fresh_seconds(payload, now)
    return age is not None and 0 <= age <= _MAX_40_AGE_SECONDS


def _parse_ts(value: Any) -> Optional[float]:
    """解析时间戳：毫秒/秒整数，或 ISO 字符串；失败返回 None。"""
    if value is None or value == "":
        return None
    try:
        num = float(str(value).strip())
        return num / 1000.0 if num > 1e11 else num
    except (TypeError, ValueError):
        pass
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:  # noqa: BLE001
        return None


def _read_daily_closes(path: Path) -> list:
    """读 1H CSV → [(day_unix, last_ts, close)] 升序（同日取最后一根收盘）。"""
    if not path.exists():
        return []
    by_day: Dict[int, tuple] = {}
    try:
        with path.open(newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                if not isinstance(row, dict):
                    continue
                ts_raw = row.get("timestamp") or row.get("ts")
                if ts_raw is None and row:
                    ts_raw = next(iter(row.values()))
                ts = _parse_ts(ts_raw)
                try:
                    close = float(row.get("close"))
                except (TypeError, ValueError):
                    continue
                if ts is None or close <= 0:
                    continue
                day = int(ts // _DAY_SECONDS * _DAY_SECONDS)
                prev = by_day.get(day)
                if prev is None or ts >= prev[0]:
                    by_day[day] = (ts, close)
    except Exception:  # noqa: BLE001  fail-open
        return []
    return [(day, ts, close) for day, (ts, close) in sorted(by_day.items())]


class PerTokenDataBuilder:
    """逐币输入装配器（只读、可注入路径，便于测试与灰度）。"""

    def __init__(
        self,
        klines_dir: Optional[Path] = None,
        cycle_state_path: Optional[Path] = None,
        washout_path: Optional[Path] = None,
        min_bars: int = 200,
        max_stale_days: int = 3,
        now: Optional[datetime] = None,
    ) -> None:
        self.klines_dir = Path(klines_dir or DEFAULT_KLINES_DIR)
        self.cycle_state_path = Path(cycle_state_path or DEFAULT_CYCLE_STATE_PATH)
        self.washout_path = Path(washout_path or DEFAULT_WASHOUT_PATH)
        self.min_bars = int(min_bars)
        self.max_stale_days = int(max_stale_days)
        self.now = _to_utc(now)

    def build(self, symbol: str, asset_class: Optional[str] = None) -> Dict[str, Any]:
        sym = str(symbol).strip().upper()
        pair = f"{sym}/USDT"
        now = self.now

        if asset_class is None:
            universe = get_universe()
            meta = (universe.get("assets") or {}).get(sym) or {}
            asset_class = meta.get("asset_class") or "unknown"

        result: Dict[str, Any] = {
            "symbol": sym,
            "pair": pair,
            "asset_class": asset_class,
            "coin_data": {},
            "inputs": {
                "ma200": {"available": False, "source": "missing", "bars": 0, "as_of": None},
                "washout": {"available": False, "source": "missing", "label": None, "regime": None},
                "kline": {
                    "available": False,
                    "path": str(self.klines_dir / f"{sym}_1H.csv"),
                    "bars": 0,
                    "last_ts": None,
                    "stale": False,
                },
            },
            "skipped_reason": None,
            "generated_at": now.isoformat(),
        }
        if asset_class == "unknown":
            result["skipped_reason"] = "no_asset_class"

        self._apply_ma200(result, sym, pair, now)
        self._apply_washout(result, pair, now)

        if result["skipped_reason"] is None and not result["inputs"]["ma200"]["available"]:
            kline = result["inputs"]["kline"]
            # 先判样本不足：即使本地 K 线已过期，若历史长度本就不足 200 根，
            # 刷新也补不出 MA200，标 stale_klines 会误导排查（如新上市合约）。
            result["skipped_reason"] = (
                "stale_klines"
                if kline["stale"] and kline["bars"] >= self.min_bars
                else "insufficient_history"
            )
        return result

    def _apply_ma200(self, result: Dict[str, Any], sym: str, pair: str, now: datetime) -> None:
        # 1) 40 technical_anchor（按 pair 精确匹配）
        cs = _load_json(self.cycle_state_path)
        if cs and _is_fresh(cs, now):
            assets = (cs.get("technical_anchor") or {}).get("assets") or {}
            # 40 对加密写 "X/USDT"，对非加密写基础符号 "X"；两种键都要兼容
            asset = assets.get(pair) or assets.get(sym) or {}
            above = asset.get("above")
            dist_pct = asset.get("distance_pct")
            if isinstance(above, bool) and isinstance(dist_pct, (int, float)):
                pct = float(dist_pct) / 100.0
                # dist_pct 为带符号距离：跌破 MA200 时为负，分位必须同步下行
                percentile = min(1.0, max(0.0, 0.5 + pct))
                result["coin_data"]["ma200_distance_percentile"] = round(percentile, 4)
                result["inputs"]["ma200"] = {
                    "available": True,
                    "source": "40-technical-anchor",
                    "bars": 0,
                    "as_of": (cs.get("generated_at") or now.isoformat()),
                    "above": above,
                    "distance_pct": float(dist_pct),
                }
                return

        # 2) 本地 1H K 线 → 日线 → MA200
        bars = _read_daily_closes(self.klines_dir / f"{sym}_1H.csv")
        kline_info = result["inputs"]["kline"]
        kline_info["available"] = bool(bars)
        kline_info["bars"] = len(bars)
        if bars:
            kline_info["last_ts"] = int(bars[-1][1])
            stale_days = (now.timestamp() - bars[-1][1]) / _DAY_SECONDS
            kline_info["stale"] = stale_days > self.max_stale_days
        if kline_info["stale"] or len(bars) < self.min_bars:
            return

        closes = [b[2] for b in bars[-self.min_bars :]]
        ma200 = sum(closes) / len(closes)
        last = closes[-1]
        if ma200 <= 0:
            return
        above = last >= ma200
        pct = (last - ma200) / ma200
        # pct 自带符号：高于 MA200 上行、低于 MA200 下行，统一用 0.5+pct 后截断
        percentile = min(1.0, max(0.0, 0.5 + pct))
        result["coin_data"]["ma200_distance_percentile"] = round(percentile, 4)
        result["inputs"]["ma200"] = {
            "available": True,
            "source": "local_ma200",
            "bars": len(closes),
            "as_of": datetime.fromtimestamp(bars[-1][1], timezone.utc).isoformat(),
            "above": above,
            "distance_pct": round(pct * 100.0, 4),
            "close": round(last, 8),
            "ma200": round(ma200, 8),
        }

    def _apply_washout(self, result: Dict[str, Any], pair: str, now: datetime) -> None:
        wv = _load_json(self.washout_path)
        if not (wv and _is_fresh(wv, now)):
            return
        verdict = ((wv.get("verdicts") or {}).get(pair)) or {}
        label = verdict.get("label")
        regime = _WASHOUT_REGIME_MAP.get(label)
        result["inputs"]["washout"] = {
            "available": regime is not None,
            "source": "40-washout",
            "label": label,
            "regime": regime,
            "as_of": wv.get("generated_at"),
        }
        if regime is not None:
            result["coin_data"]["regime"] = regime


def build_all(symbols=None, builder: Optional[PerTokenDataBuilder] = None) -> list:
    """按币种池逐币装配（默认读 11 共享池）。"""
    if symbols is None:
        symbols = get_universe().get("symbols") or []
    b = builder or PerTokenDataBuilder()
    return [b.build(s) for s in symbols]
