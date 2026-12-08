"""challenger_quantile — C1 区间头：正则化分位回归（单调不交叉）。

* horizon ∈ {1,5,20,60} × τ ∈ {0.10,0.25,0.50,0.75,0.90} 训练 QuantileRegressor（L1 正则）；
* 预测后用重排（rearrangement）强制 p10≤p25≤p50≤p75≤p90，消除分位交叉；
* CRPS = 2*mean(pinball) 复用 forecast_calibration.pinball_loss；80% coverage 用 p10–p90。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.linear_model import QuantileRegressor
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from event_driven.forecast_calibration import pinball_loss

__all__ = [
    "QUANTILE_TAUS",
    "HORIZONS",
    "enforce_monotone",
    "quantile_crps",
    "coverage_80",
    "QuantileIntervalHead",
]

QUANTILE_TAUS: tuple[tuple[str, float], ...] = (
    ("p10", 0.10),
    ("p25", 0.25),
    ("p50", 0.50),
    ("p75", 0.75),
    ("p90", 0.90),
)
HORIZONS: tuple[int, ...] = (1, 5, 20, 60)
_QUANTILE_KEYS = tuple(key for key, _ in QUANTILE_TAUS)


def enforce_monotone(quantiles: dict[str, float]) -> dict[str, float]:
    """重排修正分位交叉：把 5 个分位值升序后按 p10…p90 归位。"""
    present = [k for k in _QUANTILE_KEYS if k in quantiles and quantiles[k] is not None]
    if not present:
        return dict(quantiles)
    ordered_keys = sorted(present, key=lambda k: _QUANTILE_KEYS.index(k))
    ordered_vals = sorted(float(quantiles[k]) for k in ordered_keys)
    fixed = dict(quantiles)
    for key, val in zip(ordered_keys, ordered_vals, strict=False):
        fixed[key] = val
    return fixed


def quantile_crps(actual: float, forecast: dict[str, float]) -> float:
    losses = [
        pinball_loss(float(actual), float(forecast[key]), tau)
        for key, tau in QUANTILE_TAUS
        if key in forecast
    ]
    if not losses:
        return float("nan")
    return 2.0 * float(np.mean(losses))


def coverage_80(actual: float, forecast: dict[str, float]) -> float | None:
    if forecast.get("p10") is None or forecast.get("p90") is None:
        return None
    return 1.0 if float(forecast["p10"]) <= float(actual) <= float(forecast["p90"]) else 0.0


def _make_qr(tau: float, alpha: float = 0.1, random_state: int = 42) -> Pipeline:
    return Pipeline(
        [
            ("scaler", StandardScaler()),
            ("qr", QuantileRegressor(quantile=tau, alpha=alpha, solver="highs")),
        ]
    )


class QuantileIntervalHead:
    def __init__(self, alpha: float = 0.1, random_state: int = 42) -> None:
        self.alpha = alpha
        self.random_state = random_state
        self.models_: dict[tuple[int, float], Pipeline] = {}

    def fit(self, X: pd.DataFrame, y_returns: pd.DataFrame) -> "QuantileIntervalHead":
        for horizon in HORIZONS:
            col = f"car_{horizon}d"
            if col not in y_returns.columns:
                continue
            mask = y_returns[col].notna()
            X_h = X.loc[mask]
            y_h = y_returns.loc[mask, col]
            if len(X_h) < 5:
                continue
            for _key, tau in QUANTILE_TAUS:
                model = _make_qr(tau, alpha=self.alpha)
                model.fit(X_h, y_h)
                self.models_[(horizon, tau)] = model
        return self

    def predict(self, X: pd.DataFrame) -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {}
        for horizon in HORIZONS:
            quantiles: dict[str, float] = {}
            for key, tau in QUANTILE_TAUS:
                model = self.models_.get((horizon, tau))
                if model is None:
                    quantiles[key] = float("nan")
                    continue
                pred = model.predict(X)
                quantiles[key] = float(np.asarray(pred).ravel()[0])
            out[f"{horizon}d"] = enforce_monotone(quantiles)
        return out
