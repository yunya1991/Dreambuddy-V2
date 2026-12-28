"""技术指标评级（复用 yijing_bridge 8 维评分，零新增指标计算）。

用途：V15 开仓优先级排序与展示（开关 ``V15_TECH_RATING_ENABLED``）。
输出 0-100 分；权重：technical_score 0.35 / trend_strength 0.25 /
capital_flow_score 0.20 / supply_demand_score 0.20。

设计约束：
- 只做「K线 → 分数」的换算与归一化，不重复实现指标（避免第二套口径）。
- 数据不足/异常一律返回 None（调用方降级为按 conf 排序），绝不影响开仓主流程。
"""

from typing import Dict, List, Optional

WEIGHTS: Dict[str, float] = {
    "technical_score": 0.35,
    "trend_strength": 0.25,
    "capital_flow_score": 0.20,
    "supply_demand_score": 0.20,
}


def _normalize_klines(klines: List[Dict]) -> List[Dict]:
    """把 fetch_candles 的 {c,h,l,vol} 归一成 klines_to_scores 需要的 {c,h,l,v}。"""
    out = []
    for k in klines or []:
        try:
            close = float(k.get("c"))
        except (TypeError, ValueError):
            continue
        vol = k.get("v", k.get("vol", 0))
        try:
            vol = float(vol or 0)
        except (TypeError, ValueError):
            vol = 0.0
        out.append(
            {
                "o": float(k.get("o", close) or close),
                "c": close,
                "h": float(k.get("h", close) or close),
                "l": float(k.get("l", close) or close),
                "v": vol,
            }
        )
    return out


def rate(klines: List[Dict], idx: int = -1) -> Optional[Dict]:
    """K线 → 技术评级（0-100）。数据不足或依赖不可用返回 None。"""
    bars = _normalize_klines(klines)
    if len(bars) < 30:
        return None
    if idx < 0:
        idx = len(bars) + idx
    if idx < 5 or idx >= len(bars):
        return None
    try:
        from yijing_bridge import YijingBridge

        scores = YijingBridge.klines_to_scores(bars, idx)
    except Exception:
        return None
    total = 0.0
    for key, w in WEIGHTS.items():
        total += float(scores.get(key, 0.5) or 0.5) * w
    return {
        "score": round(max(0.0, min(1.0, total)) * 100, 1),
        "technical": scores.get("technical_score"),
        "trend": scores.get("trend_strength"),
        "flow": scores.get("capital_flow_score"),
        "supply_demand": scores.get("supply_demand_score"),
    }
