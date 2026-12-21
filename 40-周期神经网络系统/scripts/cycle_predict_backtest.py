"""转折时点回测（PLAN-63 V5）：holdout 逐月滚动，每月只用 ≤t 数据重估。

口径（与生产端同一目标量，禁止第二套定义）：
- 事件 = `cycle_realtime.json#layers.kitchin.phase_path` 中 confirmed 段的起点（与前向回测同一提取函数）。
- 事件间隔 = 相邻 confirmed 事件起点之差 = 「从一个确认转折到下一个确认转折」的月数。
- 时点 t 上**只能看到** t 之前已确认的事件：s + MIN_PHASE_MONTHS ≤ t 才算已知（无前视）。
- 查询点 e = t − 最近一次已知事件起点；用已知事件间隔拟合 KM，求 e 之后的残差分位。
- 真值 = 下一个 confirmed 事件起点 − t（评估用，可看真值；预测侧不看）。
- KM 超支撑（e 超出「已知事件间隔」最大值）→ 记 skip，不出数字（不外推）。

产物：docs/BACKTEST-63-cycle-predict-{in_sample,holdout}.json / .md
红线：只读 phase_path；不写 DB；不产方向/价格/交易指令。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parent)
)  # noqa: guard-sys-path — 同域 scripts 内导入，非跨域

import cycle_predict as cp
import cycle_predict_core as core

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REALTIME = ROOT / "cycle_realtime.json"
DEFAULT_OUT_DIR = ROOT / "docs"
HOLDOUT_START = "2015-01"
MIN_PHASE_MONTHS = cp.MIN_PHASE_MONTHS
MIN_DURATIONS = 4


def _episodes(realtime: dict) -> list[int]:
    return cp.kitchin_turns(realtime)["starts"]


def rolling_records(realtime: dict, *, start: str, end: str) -> list[dict]:
    starts = _episodes(realtime)
    if len(starts) < MIN_DURATIONS + 1:
        return []
    records: list[dict] = []
    for t in range(cp.month_index(start), cp.month_index(end) + 1):
        known = [s for s in starts if s + MIN_PHASE_MONTHS <= t]
        if len(known) < MIN_DURATIONS + 1:
            continue
        last = max(known)
        e = t - last
        if e < 1:
            continue
        durations = [b - a for a, b in zip(known, known[1:], strict=False)]
        km = core.km_fit(durations)
        residual = core.km_conditional(km, e)
        base = {
            "month": cp.month_str(t),
            "elapsed_months": e,
            "anchor_month": cp.month_str(last),
            "n_durations": len(durations),
            "support_max_months": max(durations),
        }
        if residual is None:
            records.append({**base, "status": "skipped_beyond_support"})
            continue
        later = [s for s in starts if s > t]
        if not later:
            records.append({**base, "status": "censored"})
            continue
        actual = min(later) - t
        p12 = core.p_turn_in_12m(km, e)
        records.append(
            {
                **base,
                "status": "scored",
                "pred": residual,
                "p_turn_in_12m": p12,
                "actual_months": actual,
                "hit50": residual["p25"] <= actual <= residual["p75"],
                "hit90": residual["p05"] <= actual <= residual["p95"],
                "abs_err": abs(residual["p50"] - actual),
            }
        )
    return records


def _mean(xs: list[float]) -> float | None:
    return round(sum(xs) / len(xs), 4) if xs else None


def aggregate(records: list[dict]) -> dict:
    scored = [r for r in records if r["status"] == "scored"]
    n = len(scored)
    out = {
        "n_month_obs": n,
        "n_episodes": len({r["anchor_month"] for r in scored}),
        "n_skipped_beyond_support": sum(
            1 for r in records if r["status"] == "skipped_beyond_support"
        ),
        "n_censored": sum(1 for r in records if r["status"] == "censored"),
        "coverage_50": _mean([1.0 if r["hit50"] else 0.0 for r in scored]) if n else None,
        "coverage_90": _mean([1.0 if r["hit90"] else 0.0 for r in scored]) if n else None,
        "mae_months": _mean([float(r["abs_err"]) for r in scored]) if n else None,
        "residual_p50_mean": _mean([float(r["pred"]["p50"]) for r in scored]) if n else None,
        "actual_median_months": (sorted(r["actual_months"] for r in scored)[n // 2] if n else None),
    }
    with_p12 = [r for r in scored if r["p_turn_in_12m"] is not None]
    if with_p12:
        base_rate = sum(1 for r in with_p12 if r["actual_months"] <= 12) / len(with_p12)
        brier = sum(
            (r["p_turn_in_12m"] - (1.0 if r["actual_months"] <= 12 else 0.0)) ** 2 for r in with_p12
        ) / len(with_p12)
        brier_ref = sum(
            (base_rate - (1.0 if r["actual_months"] <= 12 else 0.0)) ** 2 for r in with_p12
        ) / len(with_p12)
        out.update(
            {
                "n_brier": len(with_p12),
                "brier": round(brier, 4),
                "brier_ref": round(brier_ref, 4),
                "base_rate_12m": round(base_rate, 4),
                "brier_skill": round(1 - brier / brier_ref, 4) if brier_ref > 0 else None,
            }
        )
    else:
        out.update(
            {
                "n_brier": 0,
                "brier": None,
                "brier_ref": None,
                "base_rate_12m": None,
                "brier_skill": None,
            }
        )
    out["tier"] = cp.tier_of_metrics(out)
    return out


def _md_section(name: str, agg: dict) -> str:
    return "\n".join(
        [
            f"### {name}",
            "",
            "| 指标 | 值 |",
            "|---|---|",
            f"| 逐月观测数 | {agg['n_month_obs']} |",
            f"| 覆盖 episode 数（有效样本） | {agg['n_episodes']} |",
            f"| 超支撑跳过 | {agg['n_skipped_beyond_support']} |",
            f"| 右删失（无后续转折） | {agg['n_censored']} |",
            f"| coverage_50 | {agg['coverage_50']} |",
            f"| coverage_90 | {agg['coverage_90']} |",
            f"| MAE（月） | {agg['mae_months']} |",
            f"| 残差 p50 均值（月） | {agg['residual_p50_mean']} |",
            f"| 真实转折中位（月） | {agg['actual_median_months']} |",
            f"| Brier / 基准 | {agg['brier']} / {agg['brier_ref']} |",
            f"| Brier skill | {agg['brier_skill']} |",
            f"| 12 月基率 | {agg['base_rate_12m']} |",
            f"| tier | **{agg['tier']}** |",
            "",
        ]
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--realtime", default=str(DEFAULT_REALTIME))
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)

    realtime = cp.load_json(Path(args.realtime))
    end = realtime.get("as_of_month") or realtime.get("data_cutoff", "")[:7]
    first = min(_episodes(realtime))
    start = cp.month_str(first + MIN_PHASE_MONTHS + 1)

    records = rolling_records(realtime, start=start, end=end)
    in_sample = aggregate([r for r in records if r["month"] < HOLDOUT_START])
    holdout = aggregate([r for r in records if r["month"] >= HOLDOUT_START])

    turns = cp.kitchin_turns(realtime)
    payload = {
        "schema": "cycle_predict_backtest.v1",
        "generated_at": realtime.get("generated_at"),
        "as_of_month": end,
        "params_version": "cycle_predict_params.v1",
        "method": {
            "rolling": "按月滚动，只用 ≤t 且已确认（s+6≤t）的事件",
            "event": "confirmed 段起点",
            "duration": "相邻 confirmed 事件起点之差",
            "anchor": "最近一次已确认事件起点",
            "no_lookahead": True,
            "km_beyond_support": "skip（不外推）",
        },
        "coverage": {
            "start": start,
            "end": end,
            "holdout": ["2015-01", end],
            "events_total": turns["segments_confirmed"],
            "durations_total": len(turns["durations"]),
        },
        "aggregates": {"in_sample": in_sample, "holdout": holdout},
        "records": records,
    }

    if args.write:
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        json_path = out_dir / "BACKTEST-63-cycle-predict-holdout.json"
        cp.atomic_write_json(json_path, payload)
        md = "\n".join(
            [
                "# BACKTEST-63 · 周期转折时点（cycle_predict 转折链）",
                "",
                f"> 生成：{payload['generated_at']}　as_of：{end}　区间：{start} → {end}（holdout 自 {HOLDOUT_START}）",
                "> 数据源：`40/cycle_realtime.json#layers.kitchin.phase_path`（只读）；不写 DB、不产方向票。",
                "",
                "## 口径",
                "",
                "- 事件 = confirmed（≥6 月）四象限段起点；事件间隔 = 相邻起点之差。",
                "- 逐月滚动，t 时刻只使用 `s+6≤t` 的已确认事件，禁止前视。",
                "- 查询点 e = t − 最近一次已确认事件起点；残差分位为「自 t 起的剩余月数」。",
                "- KM 超支撑即 skip，不外推；真值 = 下一个 confirmed 事件起点 − t。",
                "",
                "## 结论摘要",
                "",
                f"- holdout 有效 episode：{holdout['n_episodes']}，逐月观测：{holdout['n_month_obs']}。",
                f"- coverage_50 = {holdout['coverage_50']}，coverage_90 = {holdout['coverage_90']}"
                f"（门槛 0.40–0.60 / 0.80–0.97 为 validated）。",
                f"- MAE = {holdout['mae_months']} 月；Brier skill = {holdout['brier_skill']}。",
                f"- 定档：**{holdout['tier']}**（n_episodes<8 只允许到 experimental）。",
                "",
                "**读法**：50% 带覆盖率落在 validated 区间（区间可用），但 12 月转折占比的 Brier skill < 0",
                "（劣于无条件基率）——**区间能说「大概什么时候」，概率表说不出「未来 12 月会不会转」**。",
                "定档因此取 insufficient，但数字仍展示并强制标注（用户决策 P3）。",
                "",
                "## 指标（按区间）",
                "",
                _md_section("holdout（验证结论）", holdout),
                _md_section("in_sample（仅参照，不作验证结论）", in_sample),
                "## 已知局限",
                "",
                "- episode 数少（holdout 6 个），逐月观测高度重叠，有效样本按 episode 计，不按月计。",
                "- 相位起点本身存在三跑分歧（见 `cycle_predict.json#predictions.kitchin.turn.disagreement`），",
                "  回测沿用 B 跑起点，故分歧未被回测覆盖。",
                "- 事件间隔含噪音抖动月，故 p05/p25 可能相等、p75/p95 可能相等（离散事件格点所致，非精度伪造）。",
                "",
            ]
        )
        (out_dir / "BACKTEST-63-cycle-predict-holdout.md").write_text(md, encoding="utf-8")
        print(f"已写入 {json_path}")

    print(
        json.dumps(
            {"in_sample": in_sample, "holdout": holdout, "range": [start, end]},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
