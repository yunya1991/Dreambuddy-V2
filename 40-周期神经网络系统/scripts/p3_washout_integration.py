#!/usr/bin/env python3
"""P3 洗盘识别接入（L4 维度二）：复用 11-易经推理系统 bcrm2 洗盘模块。

对板块传导链资产调用 WashoutDetector 输出 WashoutVerdict：
  washout（洗盘→持有）/ weakness（真弱势→加速离场）/ unknown（未触发或不确定）
触发门仅在『上涨后回调』场景激活（30d 涨幅≥15% + 回撤≥5% + MA200 之上），
未触发返回 unknown 属正常设计。
funding/OI 取自 USDT 本位永续合约；K 线分页拉取 400 根（OKX 单次上限 100 根，
触发门 MA200 检查要求 ≥200 根）。
产出：washout_verdicts.json
"""

import json
import os
import sys
from datetime import datetime, timezone

import pandas as pd

# R-42-04/P1-03：DREAMBUDDY_ROOT 环境变量统一模块根路径；未设置时按 __file__ 推导（仓库内模块同级布局）
_DREAMBUDDY_ROOT = os.environ.get("DREAMBUDDY_ROOT") or os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

BCRM2 = os.path.join(_DREAMBUDDY_ROOT, "11-易经推理系统", "scripts", "memory_l4")
OUT = os.path.join(_DREAMBUDDY_ROOT, "40-周期神经网络系统", "washout_verdicts.json")

sys.path.insert(0, BCRM2)

from bcrm2.washout_classifier import EnhancedWashoutClassifier  # noqa: E402
from bcrm2.washout_detector import WashoutDetector  # noqa: E402
from bcrm2.washout_features import WashoutFeatureExtractor  # noqa: E402
from bcrm2.washout_weakness import (  # noqa: E402
    evaluate_weakness,
    is_weakness_branch_enabled,
)

# G10：价格唯一来源（18 统一价格源，禁止本脚本直连交易所）
sys.path.insert(0, os.path.join(_DREAMBUDDY_ROOT, "18-数据获取中心"))
from data_center.market import price_source  # noqa: E402

# 资产池单一事实源：40/asset_classes.ASSET_CLASSES（覆盖 crypto/贵金属/能源/
# 美股指数/ETF/美股个股/亚太指数/利率等，均为 OKX USDT 永续）
sys.path.insert(0, os.path.join(_DREAMBUDDY_ROOT, "40-周期神经网络系统"))
from asset_classes import ASSET_CLASSES, SYMBOL_CLASS  # noqa: E402

# 无 OKX 永续、暂不纳入日线洗盘的类别：
#   cn_equity → A 股需 akshare/cash session；fx → 仅宏观序列（DXY）
_SKIP_CLASSES = {"cn_equity", "fx"}

# 兼容旧引用：默认加密货币池（实际执行以 asset_universe() 为准）
ASSETS = [
    "BTC/USDT",
    "ETH/USDT",
    "SOL/USDT",
    "AVAX/USDT",
    "LINK/USDT",
    "ADA/USDT",
    "DOGE/USDT",
    "PEPE/USDT",
    "WIF/USDT",
]


def asset_universe() -> list[dict]:
    """从 40/asset_classes 构建洗盘资产池（所有有 OKX 永续的类别）。

    Returns:
        [{"sym": "XAU/USDT", "asset_class": "precious_metal"}, ...]，按类别顺序去重。
    """
    seen: set[str] = set()
    universe: list[dict] = []
    for cls, cfg in ASSET_CLASSES.items():
        if cls in _SKIP_CLASSES or not cfg.get("inst_id"):
            continue
        for member in cfg.get("members") or []:
            base = str(member)
            if base in seen:
                continue
            seen.add(base)
            universe.append(
                {
                    "sym": f"{base}/USDT",
                    "asset_class": SYMBOL_CLASS.get(base, cls),
                }
            )
    return universe


DAY_MS = 86400000


def apply_weakness_branch(verdict: dict, df, enabled: bool) -> dict:
    """SPEC-M5 A1：weakness 影子分支（默认关闭，不改 live 方向）。

    - enabled=False：原样返回，产出与现状字节等价。
    - enabled=True 且判定 unknown：尝试下跌市 weakness；命中则替换 verdict。
    - 其余情况补 source_branch=trigger_gate 便于统计与回滚。
    """
    if not enabled:
        return verdict
    out = dict(verdict)
    if str(out.get("label", "")).lower() == "unknown":
        weak = evaluate_weakness(df)
        if weak is not None:
            out = dict(weak)
            out["source_branch"] = "weakness_branch"
            return out
    out["source_branch"] = "trigger_gate"
    return out


def fetch_ohlcv_all(ex, symbol, total=400, max_retries=3, base_delay=1.0):
    """日线 OHLCV（G10 统一价格源；`ex` 参数保留仅为签名兼容，不再直连交易所）。"""
    try:
        result = price_source.fetch_daily(symbol, days=total)
    except price_source.PriceSourceError as exc:
        print(f"  [fail] {symbol}: {exc}")
        return None
    df = pd.DataFrame(result["bars"])
    return df[["open", "high", "low", "close", "volume"]].astype(float)


def fetch_funding_series(ex, swap_symbol):
    try:
        fr = ex.fetch_funding_rate_history(swap_symbol, limit=90)
        return [r["fundingRate"] for r in fr if r.get("fundingRate") is not None]
    except Exception:
        return None


def fetch_oi_series(ex, swap_symbol):
    try:
        oi = ex.fetch_open_interest_history(swap_symbol, "1d", limit=30)
        return [r.get("openInterestAmount") for r in oi if r.get("openInterestAmount") is not None]
    except Exception:
        return None


def main():
    import ccxt

    ex = ccxt.okx({"enableRateLimit": True})

    detector = WashoutDetector(
        enable=True,
        classifier=EnhancedWashoutClassifier(),
        feature_extractor=WashoutFeatureExtractor(),
    )
    # SPEC-M5 A1：下跌市 weakness 影子分支（默认关闭）
    weakness_enabled = is_weakness_branch_enabled()

    # BTC 收盘序列（供 btc_correlation_30d 特征）
    btc_df = fetch_ohlcv_all(ex, "BTC/USDT")
    btc_close_series = btc_df["close"].tolist() if btc_df is not None else None

    verdicts = {}
    universe = asset_universe()
    print(f"[universe] {len(universe)} 个标的 / {len({u['asset_class'] for u in universe})} 类资产")
    for item in universe:
        sym = item["sym"]
        asset_class = item["asset_class"]
        swap = f"{sym}:USDT"  # USDT 本位永续合约
        try:
            df = fetch_ohlcv_all(ex, sym)
            if df is None or len(df) < 200:
                verdicts[sym] = {
                    "asset_class": asset_class,
                    "error": "insufficient_ohlcv",
                    "samples": 0 if df is None else len(df),
                }
                print(f"{sym:<12} ERROR insufficient_ohlcv ({0 if df is None else len(df)})")
                continue
            macro_data = {
                "btc_close_series": btc_close_series,
                "funding_rate_series": fetch_funding_series(ex, swap),
                "oi_series": fetch_oi_series(ex, swap),
            }
            v = detector.run(sym, df, macro_data)
            d = v.to_dict()
            d = apply_weakness_branch(d, df, weakness_enabled)
            d["asset_class"] = asset_class
            d["samples"] = len(df)
            verdicts[sym] = d
            print(
                f"{sym:<12} {d['label']:<8} conf={d['confidence']:.2f} "
                f"trigger={d['trigger_activated']} reason={d['reason']}"
            )
        except Exception as e:
            verdicts[sym] = {"asset_class": asset_class, "error": str(e)[:120]}
            print(f"{sym:<12} ERROR {e}")

    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "module": "11-易经推理系统/bcrm2/WashoutDetector（复用不复制）",
        "trigger_gate": "30d涨幅>=15% + 距高点回撤>=5% + MA200之上",
        "data_source": "OKX USDT 永续日线 OHLCV（分页 400 根）+ funding/OI；CVD 无数据走中性默认",
        "universe_source": "40-周期神经网络系统/asset_classes.py::ASSET_CLASSES",
        "asset_classes": sorted(
            {v.get("asset_class") for v in verdicts.values() if v.get("asset_class")}
        ),
        "n_assets": len(universe),
        "verdicts": verdicts,
        "note": "unknown 含未触发触发门与信号不足场景（非故障）；washout=洗盘持有，weakness=真弱势",
    }
    with open(OUT, "w") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(f"saved: {OUT}")


if __name__ == "__main__":
    main()
