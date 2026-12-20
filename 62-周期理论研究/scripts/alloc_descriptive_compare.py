"""M3 · 资产配额 8 类描述性对比（离线只读，不寻优、不做显著性）

配套：15-监控告警系统/docs/SPEC-ALLOC-DRIFT-ALERT-v0.1.md §8.3

输入（只读）：
  * 19 mm_metrics：source=okx、metric_name=close_usd（54 域每日 04:41 回填）
  * 40 allocation_plan.json：saa / target / turnover / as_of_quarter

输出：markdown 报告（stdout 或 --out），含窗口、样本、波动、累计收益、相关性、组合对比、缺失说明与免责。

红线：只读；不写任何产物；不寻优；不做显著性；结论不得表述为「最优/最佳配比」；不进入任何计权。
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
from datetime import date
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = REPO_ROOT / "19-数据访问层" / "data" / "dreambuddy_core.db"
DEFAULT_PLAN = REPO_ROOT / "40-周期神经网络系统" / "allocation_plan.json"
DEFAULT_OUT = REPO_ROOT / "62-周期理论研究" / "docs" / "RESEARCH-62-M3-资产配额描述性对比-v0.1.md"

SOURCE = "okx"
METRIC = "close_usd"
WINDOW_START = "2026-03-10"
WINDOW_END = "2026-12-15"
MIN_CORR_N = 60
TRADING_DAYS = 252

# 8 类 → OKX 代表品种（BOND/US_SEC 无对应，CASH 记零波动）
ASSET_MAP: dict[str, tuple[str, ...]] = {
    "CRYPTO": ("BTC",),
    "GOLD": ("XAU",),
    "COMM": ("XCU",),
    "US_EQ": ("AMD",),
    "CN_EQ": ("XIAOMI",),
    "BOND": (),
    "US_SEC": (),
    "CASH": (),
}
LABELS = {
    "CASH": "现金",
    "CRYPTO": "加密",
    "GOLD": "黄金",
    "US_EQ": "美股",
    "US_SEC": "美债信用",
    "CN_EQ": "A股/港股",
    "BOND": "利率债",
    "COMM": "商品",
}
CASH_CLASS = "CASH"

DISCLAIMER = (
    "本报告为描述性统计，样本不足 1 年，**不构成投资建议**，**不代表最优或最佳份额配比**；"
    "未做显著性检验、未做参数寻优；缺失数据一律显「—」，不补造、不填充。"
)
BANNED = ("最优配比", "最佳配比", "最优份额", "建议买入", "建议卖出")


# ---------------------------------------------------------------- 数据


def load_prices(db: Path, symbols: list[str], start: str, end: str) -> dict[str, dict[date, float]]:
    """读 OKX 日频收盘（每日最后一个值）→ {symbol: {date: close}}。"""
    out: dict[str, dict[date, float]] = {s: {} for s in symbols}
    if not symbols:
        return out
    placeholders = ",".join("?" for _ in symbols)
    sql = (
        "SELECT sub_category, date(timestamp,'unixepoch') AS d, metric_value FROM mm_metrics "
        f"WHERE source=? AND metric_name=? AND sub_category IN ({placeholders}) "
        "AND date(timestamp,'unixepoch') BETWEEN ? AND ? ORDER BY sub_category, timestamp"
    )
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        for symbol, day, value in conn.execute(sql, [SOURCE, METRIC, *symbols, start, end]):
            if value is None:
                continue
            out.setdefault(symbol, {})[date.fromisoformat(day)] = float(value)
    finally:
        conn.close()
    return out


def load_plan(path: Path) -> dict[str, Any]:
    try:
        with path.open(encoding="utf-8") as fh:
            doc = json.load(fh)
        return doc if isinstance(doc, dict) else {}
    except Exception:
        return {}


# ---------------------------------------------------------------- 统计


def daily_returns(series: dict[date, float]) -> dict[date, float]:
    days = sorted(series)
    rets: dict[date, float] = {}
    for prev, curr in zip(days, days[1:], strict=False):
        if series[prev] > 0:
            rets[curr] = series[curr] / series[prev] - 1.0
    return rets


def ann_vol(rets: dict[date, float]) -> float | None:
    if len(rets) < 2:
        return None
    mean = sum(rets.values()) / len(rets)
    var = sum((v - mean) ** 2 for v in rets.values()) / (len(rets) - 1)
    return math.sqrt(var) * math.sqrt(TRADING_DAYS)


def cum_return(series: dict[date, float]) -> float | None:
    days = sorted(series)
    if len(days) < 2 or series[days[0]] <= 0:
        return None
    return series[days[-1]] / series[days[0]] - 1.0


def corr(a: dict[date, float], b: dict[date, float]) -> tuple[float | None, int]:
    common = sorted(set(a) & set(b))
    n = len(common)
    if n < MIN_CORR_N:
        return None, n
    xs = [a[d] for d in common]
    ys = [b[d] for d in common]
    mx, my = sum(xs) / n, sum(ys) / n
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if sx == 0 or sy == 0:
        return None, n
    return cov / (sx * sy), n


def portfolio_returns(
    weights: dict[str, float], rets_by_symbol: dict[str, dict[date, float]], calendar: list[date]
) -> dict[date, float]:
    """固定权重、日再平衡；仅在 calendar 日计算，缺失视为 0（只在已校验为全覆盖的组合上调用）。"""
    out: dict[date, float] = {}
    for day in calendar:
        out[day] = sum(w * rets_by_symbol[sym].get(day, 0.0) for sym, w in weights.items())
    return out


def compound(rets: dict[date, float]) -> float | None:
    if not rets:
        return None
    value = 1.0
    for r in rets.values():
        value *= 1.0 + r
    return value - 1.0


# ---------------------------------------------------------------- 报告


def pct(v: float | None, digits: int = 2) -> str:
    return f"{v * 100:.{digits}f}%" if v is not None else "—"


def build_report(
    plan: dict[str, Any],
    prices: dict[str, dict[date, float]],
    start: str,
    end: str,
) -> str:
    rets = {sym: daily_returns(series) for sym, series in prices.items()}
    lines: list[str] = []
    lines.append("# M3 · 资产配额 8 类描述性对比（自动生成）")
    lines.append("")
    lines.append(f"- 产物期：{plan.get('as_of_quarter') or '—'}（allocation_plan.v1）")
    lines.append(f"- 窗口：{start} ~ {end}（日频；OKX `close_usd`）")
    lines.append("- 生成脚本：`62-周期理论研究/scripts/alloc_descriptive_compare.py`")
    lines.append("")

    # 1 样本与代表品种
    lines.append("## 1 样本与代表品种")
    lines.append("")
    lines.append("| 类别 | OKX 代表 | 起始 | 末日 | 天数 | 日收益样本 | 可用性 |")
    lines.append("|---|---|---|---|---|---|---|")
    for klass, symbols in ASSET_MAP.items():
        if not symbols:
            note = "零波动参照" if klass == CASH_CLASS else "无 OKX 品种，剔除"
            lines.append(f"| {LABELS[klass]} {klass} | — | — | — | — | — | {note} |")
            continue
        symbol = symbols[0]
        series = prices.get(symbol) or {}
        days = sorted(series)
        if not days:
            lines.append(f"| {LABELS[klass]} {klass} | {symbol} | — | — | 0 | 0 | 无数据，剔除 |")
            continue
        n = len(rets.get(symbol) or {})
        usable = "样本不足（<60 日）" if n < MIN_CORR_N else "可用于相关性"
        lines.append(
            f"| {LABELS[klass]} {klass} | {symbol} | {days[0]} | {days[-1]} | {len(days)} | {n} | {usable} |"
        )
    lines.append("")

    # 2 独立统计
    lines.append("## 2 单资产描述性统计（各自样本，不跨资产填充）")
    lines.append("")
    lines.append("| 类别 | 代表 | 累计收益 | 年化波动 | 样本天数 |")
    lines.append("|---|---|---|---|---|")
    for klass, symbols in ASSET_MAP.items():
        if not symbols:
            continue
        symbol = symbols[0]
        series = prices.get(symbol) or {}
        lines.append(
            f"| {LABELS[klass]} | {symbol} | {pct(cum_return(series))} | "
            f"{pct(ann_vol(rets.get(symbol) or {}))} | {len(series)} |"
        )
    lines.append(f"| {LABELS[CASH_CLASS]} | — | 0.00% | 0.00% | — |")
    lines.append("")

    # 3 相关性
    usable_symbols = [
        ASSET_MAP[k][0]
        for k in ("CRYPTO", "GOLD", "COMM", "US_EQ", "CN_EQ")
        if ASSET_MAP[k] and len(rets.get(ASSET_MAP[k][0]) or {}) >= MIN_CORR_N
    ]
    lines.append(f"## 3 日收益相关性（仅两两重叠 ≥ {MIN_CORR_N} 日时给值）")
    lines.append("")
    if len(usable_symbols) >= 2:
        lines.append("| | " + " | ".join(usable_symbols) + " |")
        lines.append("|---|" + "---|" * len(usable_symbols))
        for left in usable_symbols:
            cells = []
            for right in usable_symbols:
                if left == right:
                    cells.append("1")
                    continue
                value, n = corr(rets[left], rets[right])
                cells.append(f"{value:.3f} (n={n})" if value is not None else f"— (n={n})")
            lines.append(f"| **{left}** | " + " | ".join(cells) + " |")
    else:
        lines.append("可用于相关性的资产不足 2 个（样本 <60 日），不做相关性计算。")
    lines.append("")

    # 4 组合对比（仅全覆盖子集）
    lines.append("## 4 当前配额 vs SAA（仅全覆盖子集，日再平衡）")
    lines.append("")
    target = plan.get("target") if isinstance(plan.get("target"), dict) else {}
    saa = plan.get("saa") if isinstance(plan.get("saa"), dict) else {}
    subset = [
        k
        for k in ("CRYPTO", "GOLD", "COMM", "US_EQ")
        if ASSET_MAP[k] and prices.get(ASSET_MAP[k][0])
    ]
    calendars = [set(rets[ASSET_MAP[k][0]]) for k in subset]
    calendar = sorted(set.intersection(*calendars)) if calendars else []

    def weights_of(source: dict[str, Any]) -> tuple[dict[str, float], float]:
        raw = {ASSET_MAP[k][0]: float(source.get(k) or 0.0) for k in subset}
        cash = float(source.get(CASH_CLASS) or 0.0)
        total = sum(raw.values()) + cash
        if total <= 0:
            return {}, 0.0
        return {sym: w / total for sym, w in raw.items()}, cash / total

    if calendar and subset:
        lines.append(f"- 子集：{' / '.join(subset)} + 现金；共同交易日 {len(calendar)} 天")
        lines.append("")
        lines.append("| 组合 | 累计收益 | 年化波动 |")
        lines.append("|---|---|---|")
        cash_weights: dict[str, float] = {}
        for name, source in (("当前配额 target", target), ("SAA 基准", saa)):
            w, cash_w = weights_of(source)
            cash_weights[name] = cash_w
            if not w and cash_w <= 0:
                lines.append(f"| {name} | — | — |")
                continue
            port = portfolio_returns(w, rets, calendar)
            lines.append(f"| {name} | {pct(compound(port))} | {pct(ann_vol(port))} |")
        lines.append(
            f"| 说明 | 剔除：CN_EQ / BOND / US_SEC（数据不足或无对应）；"
            f"现金权重 target {pct(cash_weights.get('当前配额 target'))} · "
            f"SAA {pct(cash_weights.get('SAA 基准'))} | — | — |"
        )
        lines.append("")
    else:
        lines.append("全覆盖子集不足，跳过组合对比。")
        lines.append("")

    turnover = plan.get("turnover") if isinstance(plan.get("turnover"), dict) else {}
    band = plan.get("band") if isinstance(plan.get("band"), dict) else {}
    lines.append("## 5 产物注记（不重算）")
    lines.append("")
    lines.append(
        f"- 折年换手 est_annual_pct = {turnover.get('est_annual_pct', '—')}%（上限 "
        f"{turnover.get('limit_pct', '—')}%）"
    )
    lines.append(
        f"- 带宽命中 band.hit = {band.get('hit', '—')}；status = {band.get('status', '—')}"
    )
    lines.append("")
    lines.append("## 6 免责")
    lines.append("")
    lines.append(DISCLAIMER)
    lines.append("")
    body = "\n".join(lines)
    for word in BANNED:
        if word in body:
            raise ValueError(f"报告含禁用表述：{word}")
    return body


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M3 资产配额 8 类描述性对比（只读）")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--plan", default=str(DEFAULT_PLAN))
    parser.add_argument("--start", default=WINDOW_START)
    parser.add_argument("--end", default=WINDOW_END)
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--stdout", action="store_true", help="只打印，不写文件")
    args = parser.parse_args(argv)

    symbols = [s for group in ASSET_MAP.values() for s in group]
    prices = load_prices(Path(args.db), symbols, args.start, args.end)
    plan = load_plan(Path(args.plan))
    report = build_report(plan, prices, args.start, args.end)
    if args.stdout:
        print(report)
        return 0
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report, encoding="utf-8")
    print(f"written: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
