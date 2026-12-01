#!/usr/bin/env python3
"""宏观 surprise 特征的 4H veto 经济验收（规则 vs M1 vs M1+macro）。

前置：样本已用 ``--with-dal`` 构建，且 19 已回填 ``us_macro_calendar``。
口径：
    * baseline M1 = 现有 FEATURE_NAMES（macro 列中性）；
    * macro M1 = FEATURE_NAMES + dal_cpi/nfp/ppi_surprise（缺失中性）；
    * 两者同一 test 集，比较 veto_shadow.compare 的 block/close_tier 净收益；
    * 门禁：macro block 净收益 ≥ 规则，且 ≥ baseline。

用法：
    cd 29-事件驱动策略系统 && python3 scripts/experiments/exp_29_macro_veto.py \
        --samples ml_data/event_samples_365d_ev_micro_dal.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
EXPERIMENTS = Path(__file__).resolve().parent
if str(EXPERIMENTS) not in sys.path:
    sys.path.insert(0, str(EXPERIMENTS))

import exp_29_dal_feature_gain as dal_exp  # noqa: E402
import exp_29_veto_gain as veto_exp  # noqa: E402
from event_driven.m1_model import EMBARGO_DAYS  # noqa: E402

DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "event_samples_365d_ev_micro_dal.jsonl"
DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "exp_29_macro_veto.json"


def _run(rows: list[dict], extra: tuple[str, ...]) -> dict:
    if not extra:
        return veto_exp._variant(rows, horizon="4h", embargo_days=EMBARGO_DAYS)
    dal_exp._patch_feature_names(extra)
    try:
        prepared = [dal_exp._with_features(row, extra) for row in rows]
        return veto_exp._variant(prepared, horizon="4h", embargo_days=EMBARGO_DAYS)
    finally:
        dal_exp._restore_feature_names()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="宏观 surprise 4H veto 经济验收")
    parser.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args(argv)
    path = Path(args.samples)
    if not path.is_file():
        print(f"[ERROR] 样本缺失：{path}", file=sys.stderr)
        return 2
    rows = veto_exp.load_samples(path)
    baseline = _run(rows, ())
    macro = _run(rows, dal_exp.MACRO_FEATURES)
    report = {"samples": str(path), "baseline": baseline, "macro": macro}
    path_out = Path(args.out)
    path_out.parent.mkdir(parents=True, exist_ok=True)
    path_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for name, result in (("baseline", baseline), ("macro", macro)):
        veto = result.get("veto") or {}
        print(
            name,
            "trained",
            result.get("trained"),
            "metrics",
            result.get("metrics"),
            "block",
            veto.get("block"),
            "close",
            veto.get("close_tier"),
        )
    print("out", path_out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
