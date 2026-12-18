# -*- coding: utf-8 -*-
"""独立前瞻情景估值卫星层；不参与 valuation_v2 分位合成或交易决策。"""

from .calculator import calculate_forecast
from .errors import ForwardValidationError

__all__ = ["calculate_forecast", "ForwardValidationError"]
