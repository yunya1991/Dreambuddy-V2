"""阶段 1 步2：杠杆档位灰度模拟（只算档位，不下发交易所）。

用法：
    cd 22-执行引擎中心
    PYTHONPATH=. python3 diagnostics/stage1_leverage_probe.py

对比 fixed（当前线上）与 tiered（灰度）在不同 confidence / 波动状态下的档位，
并校验 probe、未知 tier、高波动降档、非法配置回退 3x 等边界。
"""

from __future__ import annotations

from pathlib import Path

from leverage_tier import resolve_leverage

_FIXED = Path(__file__).resolve().parent.parent / "config" / "leverage_tier_map.json"
_TIERED = Path(__file__).resolve().parent.parent / "config" / "leverage_tier_map.tiered.json"

CONFIDENCES = [None, 0.30, 0.54, 0.55, 0.69, 0.70, 0.85, 0.95]

print(f"{'tier':<10}{'conf':<8}{'vol':<9}{'fixed':<7}{'tiered':<7}")
for tier in ("probe", "standard", "trend"):
    for conf in CONFIDENCES:
        fixed = resolve_leverage(tier, conf, None, config_path=_FIXED)
        tiered = resolve_leverage(tier, conf, None, config_path=_TIERED)
        print(f"{tier:<10}{str(conf):<8}{'normal':<9}{fixed:<7}{tiered:<7}")

print("\n高波动降档（tiered）：")
for tier, conf in (("trend", 0.9), ("standard", 0.9), ("probe", 0.9)):
    base = resolve_leverage(tier, conf, None, config_path=_TIERED)
    down = resolve_leverage(tier, conf, "high", config_path=_TIERED)
    print(f"  {tier:<9} conf={conf} normal={base}x high_vol={down}x")

print("\n边界：")
print("  未知 tier=weird conf=0.9 ->", resolve_leverage("weird", 0.9, None, config_path=_TIERED))
print("  空 tier conf=0.9 ->", resolve_leverage("", 0.9, None, config_path=_TIERED))
print("  缺失配置 ->", resolve_leverage("trend", 0.9, None, config_path=Path("/tmp/none.json")))
print("  NaN confidence ->", resolve_leverage("standard", float("nan"), None, config_path=_TIERED))
