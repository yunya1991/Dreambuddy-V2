"""WashoutTriggerGate — 洗盘判定触发门.

Spec: docs/superpowers/specs/2026-09-21-washout-detector-design.md §4.3

触发条件（全部满足才激活）：
  1. 过去 N 天（默认 30d）内涨幅 >= min_runup_pct（默认 0.15，即 15%）
     —— 涨幅 = (peak_Nd - start_Nd) / start_Nd，从窗口起点到峰值
  2. 当前价格较 N 天高点回撤 >= min_drawdown_from_high（默认 0.05，即 5%）
  3. 价格仍在 MA200 之上（避免熊市假信号，require_above_ma200=True 时）

FAIL-OPEN: 任何异常 → 返回 False（不触发），绝不阻塞交易。
"""

from __future__ import annotations  # noqa: I001


import pandas as pd

__all__ = ["WashoutTriggerGate"]


class WashoutTriggerGate:
    """洗盘判定触发门：仅在「上涨后回调」场景激活，非全程运行。"""

    def __init__(
        self,
        min_runup_pct: float = 0.15,
        min_drawdown_from_high: float = 0.05,
        runup_lookback_days: int = 30,
        require_above_ma200: bool = True,
    ):
        self.min_runup_pct = float(min_runup_pct)
        self.min_drawdown_from_high = float(min_drawdown_from_high)
        self.runup_lookback_days = int(runup_lookback_days)
        self.require_above_ma200 = bool(require_above_ma200)

    def diagnose(self, df: pd.DataFrame) -> dict:
        """返回触发门逐条判定明细（不改变是否触发的语义）。

        Returns:
            dict: activated / runup / drawdown / above_ma200 / ma200 /
                  start_price / peak / end_price / thresholds / fail_reasons
        """
        diag: dict = {
            "activated": False,
            "runup": None,
            "drawdown": None,
            "above_ma200": None,
            "ma200": None,
            "start_price": None,
            "peak": None,
            "end_price": None,
            "thresholds": {
                "min_runup_pct": self.min_runup_pct,
                "min_drawdown_from_high": self.min_drawdown_from_high,
                "runup_lookback_days": self.runup_lookback_days,
                "require_above_ma200": self.require_above_ma200,
            },
            "fail_reasons": [],
        }
        try:
            if df is None or not isinstance(df, pd.DataFrame):
                diag["fail_reasons"].append("invalid_dataframe")
                return diag
            if len(df) < self.runup_lookback_days + 1:
                diag["fail_reasons"].append("insufficient_rows")
                return diag
            if "close" not in df.columns or "high" not in df.columns:
                diag["fail_reasons"].append("missing_columns")
                return diag

            close = df["close"].astype(float)
            high = df["high"].astype(float)
            n = len(df)
            lookback = self.runup_lookback_days

            start_price = float(close.iloc[-(lookback + 1)])
            peak = float(high.iloc[-lookback:].max())
            end_price = float(close.iloc[-1])
            diag.update({"start_price": start_price, "peak": peak, "end_price": end_price})
            if start_price <= 0:
                diag["fail_reasons"].append("invalid_start_price")
                return diag
            if peak <= 0:
                diag["fail_reasons"].append("invalid_peak")
                return diag

            runup = peak / start_price - 1.0
            drawdown = 1.0 - end_price / peak
            diag["runup"] = runup
            diag["drawdown"] = drawdown
            if runup < self.min_runup_pct:
                diag["fail_reasons"].append("runup")
            if drawdown < self.min_drawdown_from_high:
                diag["fail_reasons"].append("drawdown")

            if self.require_above_ma200:
                if n < 200:
                    diag["fail_reasons"].append("insufficient_for_ma200")
                else:
                    ma200 = close.rolling(200, min_periods=100).mean().iloc[-1]
                    if not pd.isna(ma200):
                        diag["ma200"] = float(ma200)
                        diag["above_ma200"] = bool(end_price > float(ma200))
                    if pd.isna(ma200) or end_price <= float(ma200):
                        diag["fail_reasons"].append("ma200")

            diag["activated"] = not diag["fail_reasons"]
            return diag
        except Exception:
            diag["fail_reasons"].append("exception")
            diag["activated"] = False
            return diag

    def should_activate(self, df: pd.DataFrame) -> bool:
        """检测是否满足触发条件。

        Args:
            df: OHLCV DataFrame，至少有 close/high 列，长度 >= runup_lookback_days+1。

        Returns:
            True 如果满足「上涨后回调 + 价格在 MA200 之上」三个条件。
            任何异常 → False（FAIL-OPEN，不阻塞）。
        """
        return bool(self.diagnose(df)["activated"])
