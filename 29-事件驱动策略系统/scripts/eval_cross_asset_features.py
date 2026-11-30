#!/usr/bin/env python3
"""离线消融：跨资产证据特征（D-A11/D-A12/D-G04/D-E17）对 M1 的增益。

用法：
    python3 scripts/eval_cross_asset_features.py --limit 1500
    python3 scripts/eval_cross_asset_features.py --samples ml_data/event_samples_365d_ev_micro.jsonl

约定：
    * 基线 = 现有样本（8 维 ev_* + 13 维微观 + 价格/事件编码）；
    * 实验组 = 同一批样本追加 4 维跨资产特征（只增不改）；
    * 两组用 ``train_m1`` 同一时间切分训练，比较 Brier / improvement；
    * 54 不可用 → 该维 0（FAIL-OPEN），并报告非零覆盖率；
    * 不写模型、不联网（model_dir=None dry-run），只输出对比 JSON。
"""

from __future__ import annotations

# ruff: noqa: E402 — 需先把仓库根加入 sys.path 才能导入 event_driven
import argparse
import copy
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from event_driven.abc_sample_builder import parse_ts
from event_driven.event_evidence_pack import GROUP_CROSS_ASSET
from event_driven.evidence_features import (
    EVIDENCE_CAPABILITIES as ALL_CAPS,
)
from event_driven.evidence_features import (
    EVIDENCE_FEATURE_NAMES,
    EvidenceFeatureBuilder,
)
from event_driven.m1_model import train_m1

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro.jsonl"
CROSS_KEYS = (
    "ev_x_corr",
    "ev_x_best_corr",
    "ev_x_breadth",
    "ev_x_ret60",
    "ev_x_matrix_corr",
    "ev_x_dir_score",
    "ev_x_core_mom20",
)
CROSS_CAPS = {GROUP_CROSS_ASSET: ("D-A11", "D-A12", "D-G04", "D-E17")}


def load_rows(path: Path) -> list[dict]:
    rows: list[dict] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                item = json.loads(text)
            except ValueError:
                continue
            if isinstance(item, dict):
                rows.append(item)
    return rows


def _load_series() -> tuple[dict, list[str]]:
    scripts_dir = str(Path(__file__).resolve().parent)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from shadow_replay import load_price_series  # noqa: PLC0415

    return load_price_series()


def enrich(rows: list[dict], builder: EvidenceFeatureBuilder) -> tuple[list[dict], dict]:
    enriched: list[dict] = []
    covered = 0
    zero_by_key = dict.fromkeys(CROSS_KEYS, 0)
    for row in rows:
        item = copy.deepcopy(row)
        bucket = str(item.get("asset_class") or "")
        t0 = parse_ts(item.get("ts"))
        values = dict.fromkeys(CROSS_KEYS, 0.0)
        if bucket and t0 is not None:
            try:
                feats = builder.features(
                    bucket,
                    t0,
                    event_type=str(item.get("event_type") or ""),
                    capabilities=CROSS_CAPS,
                )
                values = {key: float(feats.get(key) or 0.0) for key in CROSS_KEYS}
            except Exception as exc:  # noqa: BLE001 — 单行失败 FAIL-OPEN
                print(f"[warn] cross features fail {bucket} {t0}: {exc}", file=sys.stderr)
        ev = dict(item.get("evidence_features") or {})
        ev.update(values)
        item["evidence_features"] = ev
        enriched.append(item)
        if any(abs(values[key]) > 1e-12 for key in CROSS_KEYS):
            covered += 1
        for key in CROSS_KEYS:
            if abs(values[key]) <= 1e-12:
                zero_by_key[key] += 1
    total = len(enriched) or 1
    coverage = {
        "rows": len(enriched),
        "covered_rows": covered,
        "covered_ratio": round(covered / total, 4),
        "zero_counts": zero_by_key,
        "feature_names": list(EVIDENCE_FEATURE_NAMES),
        "capabilities": {k: list(v) for k, v in ALL_CAPS.items()},
    }
    return enriched, coverage


def _metrics(result: dict) -> dict:
    manifest = result.get("manifest") or {}
    metrics = manifest.get("metrics") or {}
    return {
        "trained": result.get("trained"),
        "reason": result.get("reason"),
        "n_events": manifest.get("n_events"),
        "n_samples": manifest.get("n_samples"),
        "feature_count": len(manifest.get("feature_names") or []),
        "brier_m0": metrics.get("brier_m0"),
        "brier_m1_raw": metrics.get("brier_m1_raw"),
        "brier_m1_cal": metrics.get("brier_m1_cal"),
        "brier_base": metrics.get("brier_base"),
        "edge_vs_base": metrics.get("edge_vs_base"),
        "hit_rate": metrics.get("hit_rate"),
        "balanced_acc_test": metrics.get("balanced_acc_test"),
        "shadow_allowed": metrics.get("shadow_allowed"),
        "improvement": metrics.get("improvement"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="跨资产特征离线消融")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--limit", type=int, default=1500, help="取时间最新 N 条；<=0 全量")
    parser.add_argument("--label-horizon", default="24h", choices=["4h", "24h"])
    parser.add_argument("--out", default=str(BASE_DIR / "ml_data" / "cross_asset_ablation.json"))
    parser.add_argument("--dump", default="", help="把扩展后的样本写入该 jsonl（供云端训练）")
    parser.add_argument("--train-out", default="", help="把实验组真实训练到该模型目录")
    args = parser.parse_args(argv)

    path = Path(args.samples)
    if not path.is_file():
        print(f"[ERROR] 样本缺失：{path}", file=sys.stderr)
        return 2
    rows = load_rows(path)
    if not rows:
        print(f"[ERROR] 样本为空：{path}", file=sys.stderr)
        return 2
    rows.sort(key=lambda row: str(row.get("ts") or ""))
    if args.limit and args.limit > 0:
        rows = rows[-args.limit :]

    series_by_bucket, missing = _load_series()
    builder = EvidenceFeatureBuilder(series_by_bucket)
    enriched, coverage = enrich(rows, builder)
    coverage["missing_price_buckets"] = sorted(missing)

    baseline = train_m1(copy.deepcopy(rows), model_dir=None, label_horizon=args.label_horizon)
    candidate = train_m1(
        copy.deepcopy(enriched),
        model_dir=args.train_out or None,
        label_horizon=args.label_horizon,
    )

    if args.dump:
        dump_path = Path(args.dump)
        dump_path.parent.mkdir(parents=True, exist_ok=True)
        with dump_path.open("w", encoding="utf-8") as handle:
            for row in enriched:
                handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")

    payload = {
        "samples": str(path),
        "rows": len(rows),
        "label_horizon": args.label_horizon,
        "coverage": coverage,
        "baseline": _metrics(baseline),
        "candidate": _metrics(candidate),
    }
    b, c = payload["baseline"], payload["candidate"]
    delta = None
    if isinstance(b.get("improvement"), (int, float)) and isinstance(
        c.get("improvement"), (int, float)
    ):
        delta = round(float(c["improvement"]) - float(b["improvement"]), 6)
    payload["improvement_delta"] = delta

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if c.get("trained") else 1


if __name__ == "__main__":
    raise SystemExit(main())
