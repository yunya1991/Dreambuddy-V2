"""WP-R2B 技术化方法分类价值验证（只读）。

关联结果只决定视觉特征是否激活，不反向修改 R2A 方法表。价格原始点为 16:00，
映射到 EOD 标签后，状态端点截至前一价格点、前瞻端点从下一价格点开始。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np
from scipy.stats import spearmanr

from . import materializer as M
from . import processing_registry as PR
from . import registry as R
from .processing_registry import ProcessingSpec

R2A_COMMIT = "4981338078"
R2A_REGISTRY_HASH = "cb205cf7872f5f076ebda61f60f6e88061cbc4d62021bb12cbf9b7bb455bf883"
MIN_N = 250
MIN_FOLD_N = 60
FDR_Q = 0.10


def _ic(x: np.ndarray, y: np.ndarray) -> float | None:
    if len(x) < 3 or np.std(x) == 0 or np.std(y) == 0:
        return None
    value = spearmanr(x, y).statistic
    return float(value) if np.isfinite(value) else None


def bh_fdr(pvals: list[float | None]) -> list[float | None]:
    """Benjamini-Hochberg 校正；None 不参与检验家族。"""
    valid = [i for i, p in enumerate(pvals) if p is not None and np.isfinite(p)]
    q: list[float | None] = [None] * len(pvals)
    if not valid:
        return q
    order = sorted(valid, key=lambda i: pvals[i])
    running = 1.0
    for rank in range(len(order), 0, -1):
        i = order[rank - 1]
        running = min(running, float(pvals[i]) * len(order) / rank)
        q[i] = min(1.0, running)
    return q


def _circular_blocks(x: np.ndarray, rng: np.random.Generator, block: int) -> np.ndarray:
    n = len(x)
    pieces = []
    for _ in range(int(np.ceil(n / block))):
        start = int(rng.integers(0, n))
        pieces.append(x[(start + np.arange(block)) % n])
    return np.concatenate(pieces)[:n]


def block_bootstrap_null(
    x,
    y,
    boot: int = 1000,
    block: int = 20,
    seed: int = 42,
) -> dict:
    """双侧零假设 bootstrap：独立重采样 x/y 块以断开原有配对。"""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    mask = np.isfinite(x) & np.isfinite(y)
    xs, ys = x[mask], y[mask]
    observed = _ic(xs, ys)
    if len(xs) < 30 or observed is None:
        return {"n": int(len(xs)), "ic": observed, "p": None, "mde": None, "bootstrap_se": None}
    rng = np.random.default_rng(seed)
    null_ics = []
    for _ in range(int(boot)):
        bx = _circular_blocks(xs, rng, int(block))
        by = _circular_blocks(ys, rng, int(block))
        value = _ic(bx, by)
        if value is not None:
            null_ics.append(value)
    values = np.asarray(null_ics, dtype=float)
    if values.size == 0:
        return {"n": int(len(xs)), "ic": observed, "p": None, "mde": None, "bootstrap_se": None}
    p = (1 + int(np.sum(np.abs(values) >= abs(observed)))) / (values.size + 1)
    se = float(np.std(values, ddof=1)) if values.size > 1 else None
    return {
        "n": int(len(xs)),
        "ic": observed,
        "p": float(p),
        "bootstrap_se": se,
        "mde": 2.8 * se if se is not None else None,
        "bootstrap_replicates": int(values.size),
    }


def temporal_folds(x, y, n_folds: int = 3) -> tuple[list[float | None], list[int]]:
    """按时间顺序折分有效配对；不在折内重排。"""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    mask = np.isfinite(x) & np.isfinite(y)
    xs, ys = x[mask], y[mask]
    ics: list[float | None] = []
    ns: list[int] = []
    for idx in np.array_split(np.arange(len(xs)), int(n_folds)):
        ns.append(int(len(idx)))
        ics.append(_ic(xs[idx], ys[idx]))
    return ics, ns


def endpoint_values(endpoint: str, eods: list[int], closes: np.ndarray) -> np.ndarray:
    """构造保守端点；决策点 i 的状态最多用到 i-1，前瞻从 i+1 开始。"""
    closes = np.asarray(closes, dtype=float)
    out = np.full(len(eods), np.nan)
    is_forward = endpoint.startswith("btc_forward_")
    is_abs = endpoint.startswith("btc_abs_")
    horizon = int(endpoint.split("_")[2].removesuffix("d"))
    for i in range(len(eods)):
        if is_forward:
            start, end = i + 1, i + 1 + horizon
            if end >= len(closes):
                continue
            value = np.log(closes[end] / closes[start])
        else:
            end = i - 1
            start = end - horizon
            if start < 0:
                continue
            value = np.log(closes[end] / closes[start])
        out[i] = abs(value) if is_abs else value
    return out


def state_quality(transform, anchor, native_frequency: str, ema_window: int = 20) -> dict:
    """EMA 曲线须降低二阶差分粗糙度，且理论滞后不超过登记上限。"""
    transform = np.asarray(transform, dtype=float)
    anchor = np.asarray(anchor, dtype=float)

    def roughness(values):
        diffs = []
        for i in range(2, len(values)):
            if np.all(np.isfinite(values[i - 2 : i + 1])):
                diffs.append(values[i] - 2 * values[i - 1] + values[i - 2])
        return float(np.std(diffs, ddof=1)) if len(diffs) > 1 else None

    raw_rough = roughness(transform)
    smooth_rough = roughness(anchor)
    ratio = None
    if raw_rough is not None and smooth_rough is not None:
        ratio = (
            smooth_rough / raw_rough if raw_rough > 0 else (1.0 if smooth_rough == 0 else np.inf)
        )
    period_days = 30 if native_frequency == "1M" else 7 if native_frequency == "1w" else 1
    return {
        "transform_roughness": raw_rough,
        "anchor_roughness": smooth_rough,
        "roughness_ratio": ratio,
        "lag_days": (int(ema_window) - 1) / 2.0 * period_days,
    }


def finalize_statuses(records: list[dict], specs: list[ProcessingSpec]) -> list[dict]:
    """先全局 BH-FDR，再按功效、折间稳定性和角色质量门禁判定。"""
    q_values = bh_fdr([r.get("p") for r in records])
    out = []
    for record, spec, q in zip(records, specs, q_values, strict=True):
        rec = dict(record)
        rec["q"] = q
        rec["delta_min"] = spec.delta_min
        rec["feature_role"] = spec.feature_role
        rec["leader_asset"] = spec.leader_asset
        rec["primary_endpoint"] = spec.primary_endpoint
        status = "value_rejected"
        reason = "primary_endpoint_fdr"
        fold_ns = rec.get("fold_ns") or []
        fold_ics = rec.get("fold_ics") or []
        if rec.get("n", 0) < MIN_N:
            status, reason = "insufficient", "n_below_250"
        elif len(fold_ns) != 3 or any(n < MIN_FOLD_N for n in fold_ns):
            status, reason = "insufficient", "fold_below_60"
        elif rec.get("pit_unsafe") and spec.feature_role == "forward":
            status, reason = "insufficient", "pit_unsafe"
        elif spec.feature_role == "state" and (
            rec.get("roughness_ratio") is None
            or rec["roughness_ratio"] >= 1.0
            or rec.get("lag_days", np.inf) > spec.lag_max_days
        ):
            status, reason = "value_rejected", "state_quality_failed"
        elif rec.get("mde") is None or rec["mde"] > spec.delta_min:
            status, reason = "insufficient", "mde_above_delta_min"
        elif q is None or q > FDR_Q:
            status, reason = "value_rejected", "primary_endpoint_fdr"
        else:
            sign = np.sign(rec.get("ic") or 0.0)
            agreeing = sum(
                value is not None and np.sign(value) == sign and value != 0 for value in fold_ics
            )
            if sign == 0 or agreeing < 2:
                status, reason = "value_rejected", "fold_sign_unstable"
            else:
                status = (
                    "state_validated"
                    if spec.feature_role == "state"
                    else "forward_validated_historical"
                )
                reason = ""
        rec["value_validation_status"] = status
        rec["reason"] = reason
        out.append(rec)
    return out


def load_btc_price_eod(db_path: Path) -> tuple[list[int], np.ndarray]:
    """读取 OKX BTC close，并按 UTC 日映射到 EOD 标签。"""
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT timestamp,metric_value FROM mm_metrics WHERE source='okx' "
            "AND sub_category='candles_btc' AND metric_name='close' ORDER BY timestamp"
        ).fetchall()
    finally:
        con.close()
    by_day: dict[int, tuple[int, float]] = {}
    for ts, value in rows:
        if value is None or float(value) <= 0:
            continue
        day = int(ts) // 86400
        if day not in by_day or int(ts) > by_day[day][0]:
            by_day[day] = (int(ts), float(value))
    days = sorted(by_day)
    return (
        [day * 86400 + 86399 for day in days],
        np.asarray([by_day[day][1] for day in days], dtype=float),
    )


def validate_panel(panel_db: Path, price_db: Path, boot: int = 1000) -> dict:
    """运行全部冻结候选；返回全量记录，不筛掉负结果。"""
    if PR.processing_registry_hash() != R2A_REGISTRY_HASH:
        raise RuntimeError("R2A processing registry hash differs from frozen commit")
    eods, closes = load_btc_price_eod(price_db)
    records: list[dict] = []
    specs: list[ProcessingSpec] = []
    for fd in R.list_definitions():
        if not fd.input_schema.get("candidate_eligible"):
            continue
        spec = PR.get_processing(fd.metric_name)
        materialized = M.materialize_with_metadata(panel_db, fd, as_of=eods[-1])
        points = materialized.points
        by_t = {p.t: p for p in points}
        x = np.asarray(
            [
                by_t[t].deviation if t in by_t and by_t[t].deviation is not None else np.nan
                for t in eods
            ],
            dtype=float,
        )
        y = endpoint_values(spec.primary_endpoint, eods, closes)
        mask = np.isfinite(x) & np.isfinite(y)
        rec = {
            "factor_name": fd.metric_name,
            "feature_method_id": fd.input_schema["feature_method_id"],
            "feature_definition_id": fd.feature_definition_id,
            "params_hash": fd.params_hash,
            "data_status": materialized.metadata["status"],
            "data_n_points": materialized.metadata["n_points"],
            "degenerate_ratio": materialized.metadata["degenerate_ratio"],
            "pit_unsafe": materialized.metadata["pit_unsafe"],
            "n": int(mask.sum()),
            "ic": None,
            "p": None,
            "mde": None,
        }
        rec["fold_ics"], rec["fold_ns"] = temporal_folds(x, y)
        rec.update(
            state_quality(
                [
                    (
                        by_t[t].transform_value
                        if t in by_t and by_t[t].transform_value is not None
                        else np.nan
                    )
                    for t in eods
                ],
                [
                    (
                        by_t[t].anchor_value
                        if t in by_t and by_t[t].anchor_value is not None
                        else np.nan
                    )
                    for t in eods
                ],
                fd.native_frequency,
                int(fd.anchor.params.get("window", 20)),
            )
        )
        if rec["n"] >= MIN_N and materialized.metadata["degenerate_ratio"] <= 0.05:
            rec.update(block_bootstrap_null(x, y, boot=boot))
        records.append(rec)
        specs.append(spec)
    results = finalize_statuses(records, specs)
    return {
        "protocol": {
            "r2a_commit": R2A_COMMIT,
            "processing_registry_hash": R2A_REGISTRY_HASH,
            "min_n": MIN_N,
            "folds": 3,
            "min_fold_n": MIN_FOLD_N,
            "fdr_q": FDR_Q,
            "bootstrap": {
                "replicates": int(boot),
                "block": 20,
                "seed": 42,
                "alternative": "two_sided_null",
            },
            "price_alignment": "state ends at previous 16:00 price; forward starts at next 16:00 price",
            "historical_only": True,
        },
        "price": {"n_days": len(eods), "first_eod": eods[0], "last_eod": eods[-1]},
        "results": results,
    }


def render_markdown(report: dict) -> str:
    """全量公开通过、失败与不足结果，禁止只展示显著因子。"""
    results = report["results"]
    counts: dict[str, int] = {}
    for rec in results:
        status = rec["value_validation_status"]
        counts[status] = counts.get(status, 0) + 1

    def fmt(value, digits=4):
        return (
            "—"
            if value is None
            else f"{value:.{digits}f}" if isinstance(value, float) else str(value)
        )

    lines = [
        "# WP-R2 技术化方法 BTC 分类价值验证",
        "",
        f"- R2A 冻结提交：`{report['protocol']['r2a_commit']}`",
        f"- 方法表哈希：`{report['protocol']['processing_registry_hash']}`",
        f"- BTC 价格日数：{report['price']['n_days']}；价格原始点 16:00 UTC，采用保守非重叠端点。",
        "- 检验：双侧零假设 block bootstrap + 全候选 BH-FDR + 3 折时序稳定性 + 功效/状态质量门禁。",
        "- 本报告仅验证视觉特征的历史关联价值，**不构成交易或生产评分依据**；负结果与样本不足全量公开。",
        "",
        "## 状态汇总",
        "",
        "| 状态 | 数量 |",
        "|---|---:|",
    ]
    for status in sorted(counts):
        lines.append(f"| {status} | {counts[status]} |")
    lines.extend(
        [
            "",
            "## 全量结果",
            "",
            "| 因子 | 角色 | 主端点 | n | IC | p | q | MDE | 折 IC | 状态 | 原因 |",
            "|---|---|---|---:|---:|---:|---:|---:|---|---|---|",
        ]
    )
    for rec in results:
        folds = "/".join(fmt(v, 3) for v in rec.get("fold_ics", []))
        lines.append(
            f"| {rec['factor_name']} | {rec['feature_role']} | {rec['primary_endpoint']} "
            f"| {rec.get('n', 0)} | {fmt(rec.get('ic'))} | {fmt(rec.get('p'))} | {fmt(rec.get('q'))} "
            f"| {fmt(rec.get('mde'))} | {folds} | {rec['value_validation_status']} | {rec.get('reason', '')} |"
        )
    lines.extend(["", "## 结果判读", ""])
    if not any(
        r["value_validation_status"] in {"state_validated", "forward_validated_historical"}
        for r in results
    ):
        lines.append("- 没有技术化方法获准激活；原始轨迹继续保留。")
    for rec in results:
        if (
            rec["value_validation_status"] == "insufficient"
            and rec.get("reason") == "mde_above_delta_min"
            and rec.get("q") is not None
            and rec["q"] <= FDR_Q
        ):
            lines.append(
                f"- {rec['factor_name']}：显著关联仍未满足预注册功效门槛，只能列为扩样候选。"
            )
    lines.extend(
        [
            "",
            "## 处置",
            "",
            "- `state_validated`：仅可声明状态描述价值，不得宣称预测。",
            "- `forward_validated_historical`：仅历史视觉关联，仍需新样本持续确认。",
            "- `value_rejected`：保留原始轨迹，停用技术化特征，不进入 WP-W1。",
            "- `insufficient`：扩展样本或等待新数据，禁止通过调参把不足改成通过。",
            "- 若需替代方法，只能依据传统金融经济逻辑登记新版本，并重新执行全家族验证。",
            "",
        ]
    )
    return "\n".join(lines)
