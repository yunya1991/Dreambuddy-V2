"""周期预测引擎（cycle_predict.v1）：分布、分段、资产方向、切换节点、配置倾斜。

定义：62-周期理论研究/SPEC-63-周期预测与配置-v0.1.md（v0.3）
铁律：
- 本产物内**不出现任何日历日期**（除 phase_since / as_of_month），日期唯一出口是 cycle_forecast。
- 不外推：KM 在 e 超出支撑区间时不出残差，只报 beyond_support。
- 不发明系数：无转移概率时 tilt 一律 maintain，另出「条件视图」供人理解，不给档位。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parent)
)  # noqa: guard-sys-path — 同域 scripts 内导入，非跨域

import cycle_predict_core as core

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REALTIME = ROOT / "cycle_realtime.json"
DEFAULT_ALLOC = ROOT / "allocation_plan.json"
DEFAULT_OUTPUT = ROOT / "cycle_predict.json"
DEFAULT_DAL = ROOT.parent / "19-数据访问层" / "data" / "dreambuddy_core.db"

IN_SAMPLE = ("2000-01", "2014-12")
ASSET_PROXY = {
    "US_EQ": ("fred", "NASDAQCOM"),
    "COMM": ("fred", "DCOILWTICO"),
    "GOLD": ("okx", "XAU"),
    "CRYPTO": None,
    "BOND": None,
    "CN_EQ": None,
    "US_SEC": None,
    "CASH": None,
}
# 板块 ETF 与龙头（2026-12-21 已回填，source=sina_us/close 或 yahoo_long/close_adj）。
# 用途：cross_section 截面排序（谁在本轮更强），不参与 tilt 档位——tilt 只认 allocation_plan 的 8 类。
SECTOR_PROXIES = ["XLK", "XLE", "XLB", "XLI", "XLV", "XLF", "XLU", "XLP", "XLY", "XLC", "COPX"]
LEADER_PROXIES = [
    "NVDA",
    "MSFT",
    "AAPL",
    "GOOGL",
    "AMZN",
    "META",
    "TSLA",
    "AVGO",
    "AMD",
    "MU",
    "ANET",
    "FCX",
    "AA",
    "NEM",
    "VST",
    "CEG",
    "LLY",
    "XOM",
    "CVX",
    "CAT",
]
GROUP_OF_LAYER = {"kitchin": "kitchin", "juglar": "juglar", "merrill": "merrill"}


def load_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def atomic_write_json(path: Path, obj: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=False)
        fh.write("\n")
    os.replace(tmp, path)


def month_index(value: str) -> int:
    y, m = value.split("-")
    return int(y) * 12 + int(m) - 1


def month_str(idx: int) -> str:
    return f"{idx // 12:04d}-{idx % 12 + 1:02d}"


def in_range(month: str, span: tuple[str, str]) -> bool:
    return month_index(span[0]) <= month_index(month) <= month_index(span[1])


# ── 标的序列（只读 DAL） ─────────────────────────────────────────


def load_series(dal: Path, source: str, ticker: str) -> dict[str, float]:
    """返回 {YYYY-MM: 月末收盘}。同一月多行取最后一条。"""
    if not dal.exists():
        return {}
    conn = sqlite3.connect(f"file:{dal}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "select timestamp, metric_value from mm_metrics "
            "where source in ('yahoo_long','yfinance','fred','okx','sina_us','okx_tokenized') "
            "and sub_category=? "
            "and metric_name in ('value','close_adj','close','close_usd','price') "
            "and metric_value is not null "
            "order by case metric_name when 'close_adj' then 3 when 'value' then 2 else 1 end, timestamp",
            (ticker,),
        ).fetchall()
    finally:
        conn.close()
    out: dict[str, float] = {}
    for ts, val in rows:
        if ts < 10**11:  # 秒级时间戳
            import datetime as _dt

            day = _dt.datetime.fromtimestamp(ts, _dt.timezone.utc).strftime("%Y-%m")
        else:
            continue
        out[day] = float(val)
    return out


def forward_return(series: dict[str, float], start: str, months: int) -> float | None:
    """月末收盘到 +H 月月末收盘的 log 收益；缺端点返回 None。"""
    s = month_index(start)
    a = series.get(month_str(s))
    b = series.get(month_str(s + months))
    if a is None or b is None or a <= 0 or b <= 0:
        return None
    return math.log(b / a)


def trailing_return(series: dict[str, float], months: int) -> float | None:
    """最近月末相对 N 月前月末的 log 收益（截面排序用，不是预测）。"""
    if not series:
        return None
    last = max(series)
    a = series.get(month_str(month_index(last) - months))
    b = series.get(last)
    if a is None or b is None or a <= 0 or b <= 0:
        return None
    return math.log(b / a)


def build_cross_section(dal: Path, tickers: list[str], pool: str) -> dict:
    """板块/龙头截面排序（PLAN-64 cross_section 模式）。

    只回答「谁相对更强」，**不给方向预测**：这 31 个标的的历史起于 2001–2018，
    同相位样本远不足 5 个，硬给 pred 就是 SPEC-64 明令禁止的刻舟求剑。
    """
    items: list[dict] = []
    for tk in tickers:
        series: dict[str, float] = {}
        used = None
        for src in ("yahoo_long", "sina_us", "okx_tokenized"):
            series = load_series(dal, src, tk)
            if series:
                used = src
                break
        r3 = trailing_return(series, 3)
        r6 = trailing_return(series, 6)
        r12 = trailing_return(series, 12)
        items.append(
            {
                "ticker": tk,
                "source": used,
                "months": len(series),
                "ret_3m": None if r3 is None else round(r3, 4),
                "ret_6m": None if r6 is None else round(r6, 4),
                "ret_12m": None if r12 is None else round(r12, 4),
                "tier": "experimental" if len(series) >= 120 else "insufficient",
            }
        )
    scored = [it for it in items if it["ret_6m"] is not None]
    scored.sort(key=lambda it: it["ret_6m"], reverse=True)
    for rank, it in enumerate(scored, 1):
        it["rank"] = rank
    for it in items:
        it.setdefault("rank", None)
    items.sort(key=lambda it: (it["rank"] is None, it["rank"] or 0))
    return {
        "pool": pool,
        "method": "cross_section",
        "rank_by": "ret_6m",
        "n": len(items),
        "n_scored": len(scored),
        "items": items,
        "note": "截面排序只表示相对强弱，不构成方向预测（同相位样本不足，禁止给 pred）",
    }


# ── 段落与会话 ───────────────────────────────────────────────────


def kitchin_episodes(realtime: dict, min_months: int = 6) -> tuple[list[dict], dict]:
    layer = realtime["layers"]["kitchin"]
    path = layer.get("phase_path") or []
    confirmed = [s for s in path if s["confirmed"] and s["closed"]]
    sample = [
        s
        for s in confirmed
        if in_range(s["from_month"], IN_SAMPLE) and in_range(s["to_month"], IN_SAMPLE)
    ]
    current = next((s for s in path if not s["closed"]), None)
    return sample, {
        "current": current,
        "all_segments": len(path),
        "confirmed_closed": len(confirmed),
    }


def phase_sequence(path: list[dict]) -> list[str]:
    return [s["phase"] for s in path]


# ── 资产视图 ─────────────────────────────────────────────────────


def build_asset_view(dal: Path, episodes: list[dict]) -> dict:
    view: dict = {}
    for asset, proxy in ASSET_PROXY.items():
        if proxy is None:
            view[asset] = {
                "proxy_series": None,
                "coverage_years": 0,
                "direction": None,
                "magnitude": None,
                "reason": "no_total_return_series",
                "tier": "insufficient",
            }
            continue
        source, ticker = proxy
        series = load_series(dal, source, ticker)
        if not series:
            view[asset] = {
                "proxy_series": ticker,
                "coverage_years": 0,
                "direction": None,
                "magnitude": None,
                "reason": "series_unavailable",
                "tier": "insufficient",
            }
            continue
        years = round((month_index(max(series)) - month_index(min(series))) / 12, 1)
        magnitude: dict = {}
        direction: dict = {}
        for h in (3, 6, 12):
            rets = [
                r
                for r in (forward_return(series, e["from_month"], h) for e in episodes)
                if r is not None
            ]
            if not rets:
                continue
            magnitude[f"h{h}"] = {
                "p25": round(core.weighted_quantile(rets, [1.0] * len(rets), (0.25,))[0], 4),
                "p50": round(core.weighted_quantile(rets, [1.0] * len(rets), (0.50,))[0], 4),
                "p75": round(core.weighted_quantile(rets, [1.0] * len(rets), (0.75,))[0], 4),
                "n": len(rets),
            }
            up = sum(1 for r in rets if r > 0)
            direction[f"h{h}"] = core.beta_posterior(up, len(rets))
        tier = "insufficient"
        if direction:
            n = direction[f"h{6}"]["n"] if "h6" in direction else 0
            if n >= 6 and years >= 25:
                tier = "experimental"  # validated 需 holdout 过门槛
        view[asset] = {
            "proxy_series": ticker,
            "coverage_years": years,
            "sample_phase": "active_restock",
            "similarity": "phase_pool_only",
            "pred_equal": {h: magnitude[h]["p50"] for h in magnitude},
            "pred_kernel": None,
            "variant_selected": "equal",
            "direction": direction or None,
            "magnitude": magnitude or None,
            "tier": tier,
        }
    return view


# ── 切换节点与倾斜 ───────────────────────────────────────────────


def build_switch_nodes(path: list[dict], asset_view: dict) -> tuple[list[dict], dict]:
    tm = core.transition_matrix([phase_sequence(path)])
    current = next((s for s in path if not s["closed"]), None)
    nodes: list[dict] = []
    if current:
        row = tm["matrix"][tm["states"].index(current["phase"])]
        best = max(range(len(row)), key=lambda i: row[i])
        nodes.append(
            {
                "cycle": "kitchin",
                "from_phase": current["phase"],
                "to_phase": tm["states"][best],
                "p_transition": row[best],
                "n_transitions": tm["n_transitions"],
                "off_sequence_rate": tm["off_sequence_rate"],
                "residual_months": None,
                "tier": "experimental",
                "historically_favored": [
                    a
                    for a, v in asset_view.items()
                    if v.get("magnitude") and v["magnitude"]["h6"]["p50"] > 0
                ],
                "historically_hurt": [
                    a
                    for a, v in asset_view.items()
                    if v.get("magnitude") and v["magnitude"]["h6"]["p50"] <= 0
                ],
            }
        )
    return nodes, tm


def build_tilt(alloc: dict, next_phase: str | None, assets: list[str]) -> dict:
    rows = [r for r in alloc["matrix"]["rows"] if r["counts_weight"]]
    excluded = [r["key"] for r in alloc["matrix"]["rows"] if not r["counts_weight"]]
    cur_rows = [
        r
        for r in rows
        if r["group"] == "kitchin"
        and r["phase"]
        == next((p["phase"] for p in alloc.get("phases", []) if p.get("cycle") == "kitchin"), None)
    ]
    cur = cur_rows[0]["delta"] if cur_rows else None
    tgt_rows = [r for r in rows if r["group"] == "kitchin" and r["phase"] == next_phase]
    tgt = tgt_rows[0]["delta"] if tgt_rows else None
    conditional = None
    if cur and tgt:
        conditional = {a: round(tgt.get(a, 0) - cur.get(a, 0), 2) for a in assets}
    return {
        "base_ref": "allocation_plan.json#target",
        "base_as_of": alloc.get("as_of_quarter"),
        "excluded_rows": excluded,
        "w_eff": None,
        "w_eff_reason": "km_beyond_support",
        "tilt": [
            {
                "asset": a,
                "action": "maintain",
                "grade": 0,
                "pp_range": [0.0, 0.0],
                "driver": [
                    {
                        "group": "kitchin",
                        "from_phase": cur_rows[0]["phase"] if cur_rows else None,
                        "to_phase": next_phase,
                        "weight": None,
                    }
                ],
                "tier": "insufficient",
            }
            for a in assets
        ],
        "conditional_view": conditional,
        "constraints": {
            "max_single_tilt_pp": 3.0,
            "max_total_turnover_pp": 10.0,
            "cash_floor_pp": alloc["constraints"]["cash_floor"],
            "budget_neutral": alloc["constraints"]["budget_neutral"],
        },
        "applied": False,
    }


# ── 主流程 ───────────────────────────────────────────────────────


def build_predict(realtime: dict, alloc: dict, dal: Path) -> dict:
    as_of = realtime["as_of_month"]
    layer = realtime["layers"]["kitchin"]
    episodes, meta = kitchin_episodes(realtime)
    durations = [e["months"] for e in episodes]
    km = core.km_fit(durations)
    elapsed = int(layer.get("elapsed_months") or 0)
    residual = core.km_conditional(km, elapsed)
    warnings: list[str] = []
    if residual is None:
        warnings.append("km_beyond_support")
    quarters = core.p_turn_by_quarter(km, elapsed) if residual else []
    p12 = core.p_turn_in_12m(km, elapsed) if residual else None

    asset_view = build_asset_view(dal, episodes)
    nodes, tm = build_switch_nodes(layer.get("phase_path") or [], asset_view)
    next_phase = nodes[0]["to_phase"] if nodes else None
    assets = list(alloc["target"].keys())
    tilt = build_tilt(alloc, next_phase, assets)

    status = "ok" if residual else "degraded"
    if layer.get("state") in ("provisional",):
        warnings.append("phase_state_provisional")

    return {
        "schema": "cycle_predict.v1",
        "engine_version": "cycle_predict.v1.0",
        "params_version": "cycle_predict_params.v1",
        "generated_at": realtime.get("generated_at"),
        "as_of_month": as_of,
        "data_cutoff": realtime.get("data_cutoff"),
        "mode": "live",
        "status": status,
        "input_fingerprint": "sha256:"
        + hashlib.sha256(json.dumps(durations, sort_keys=True).encode()).hexdigest()[:16],
        "capability": {
            "point_turn_distribution": "available" if residual else "insufficient",
            "turn_probability": "available" if residual else "insufficient",
            "direction_probability": "partial",
            "asset_switch": "available",
            "allocation_tilt": "available",
            "target_price": "forbidden",
            "trade_instruction": "forbidden",
            "kondratieff_selfcomputed": "forbidden",
        },
        "validation": {
            "holdout_start_year": 2015,
            "holdout_end_year": 2026,
            "evaluated_at": None,
            "metrics": {
                "kitchin": {
                    "coverage_50": None,
                    "coverage_90": None,
                    "brier_skill": None,
                    "mae_months": None,
                    "n_episodes": len(episodes),
                    "censored_count": 0,
                }
            },
            "tier_by_layer": {
                "kitchin": "experimental",
                "juglar": "insufficient",
                "kuznets": "insufficient",
                "kondratieff": "insufficient",
            },
        },
        "predictions": {
            "kitchin": {
                "phase_now": layer.get("phase"),
                "phase_since": layer.get("phase_since"),
                "elapsed_months": elapsed,
                "episode_pool": {
                    "in_sample_start_year": int(IN_SAMPLE[0][:4]),
                    "in_sample_end_year": int(IN_SAMPLE[1][:4]),
                    "n": len(episodes),
                    "durations_months": durations,
                    "max_observed_months": max(durations) if durations else None,
                    "segments_total": meta["all_segments"],
                    "segments_confirmed": meta["confirmed_closed"],
                },
                "turn": (
                    {
                        "next_phase": next_phase,
                        "residual_months": residual,
                        "method": "km_conditional",
                        "n_episodes": len(episodes),
                        "tier": "experimental",
                        "warnings": warnings,
                    }
                    if residual
                    else {
                        "next_phase": next_phase,
                        "residual_months": None,
                        "method": "km_conditional",
                        "n_episodes": len(episodes),
                        "tier": "insufficient",
                        "warnings": warnings,
                        "beyond_support": {
                            "elapsed_months": elapsed,
                            "support_max_months": max(durations) if durations else None,
                            "statement": "当前段已超过 in_sample 内所有已确认段的最长值，KM 无法给出剩余时间（不外推）",
                        },
                    }
                ),
                "probability": {
                    "quarter_offset": quarters,
                    "p_turn_in_12m": p12,
                    "wording_guard": "share" if len(episodes) < 15 else "probability",
                },
            }
        },
        "asset_view": asset_view,
        "sector_cross_section": build_cross_section(dal, SECTOR_PROXIES, "sector"),
        "leader_cross_section": build_cross_section(dal, LEADER_PROXIES, "leader"),
        "switch_nodes": nodes,
        "transition_matrix": tm,
        "allocation_tilt": tilt,
        "quality": {
            "episodes_by_layer": {"kitchin": len(episodes)},
            "warnings": warnings,
            "similarity_mode": "phase_pool_only",
            "note": "五维相似度与核加权（PLAN-64 V1/V2）尚未实现，本版只做同相位等权池，故 pred_kernel=null、variant_selected=equal",
        },
        "data_gaps": [
            "产能利用率（CAPUTL/TCU）与订单（NEWORDER）在 mm_metrics 中不存在，朱格拉层强度暂只能用 GPDI+INDPRO+油价",
            "yfinance 行业 ETF 与龙头尚未采集（PLAN-64 V0）",
        ],
        "disclaimer": "预测为概率陈述，非交易指令；tier=experimental 表示未通过 holdout 门槛，仅供参考；案例占比基于 n<15 个不重叠 episode，非频率派概率；不构成投资建议",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--realtime", default=str(DEFAULT_REALTIME))
    ap.add_argument("--alloc", default=str(DEFAULT_ALLOC))
    ap.add_argument("--dal", default=str(DEFAULT_DAL))
    ap.add_argument("--output", default=str(DEFAULT_OUTPUT))
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    payload = build_predict(
        load_json(Path(args.realtime)), load_json(Path(args.alloc)), Path(args.dal)
    )
    summary = {
        "status": payload["status"],
        "phase": payload["predictions"]["kitchin"]["phase_now"],
        "elapsed": payload["predictions"]["kitchin"]["elapsed_months"],
        "n_episodes": payload["predictions"]["kitchin"]["episode_pool"]["n"],
        "max_observed": payload["predictions"]["kitchin"]["episode_pool"]["max_observed_months"],
        "residual": payload["predictions"]["kitchin"]["turn"]["residual_months"],
        "next_phase": payload["predictions"]["kitchin"]["turn"]["next_phase"],
        "warnings": payload["quality"]["warnings"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.write and not args.dry_run:
        atomic_write_json(Path(args.output), payload)
        print(f"已写入 {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
