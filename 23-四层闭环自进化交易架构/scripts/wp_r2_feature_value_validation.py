#!/usr/bin/env python3
"""运行冻结 WP-R2 方法的 BTC 分类价值验证（只读数据库）。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dreambuddy_evolution.feature_layer import value_validation as V  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--panel-db", default=str(ROOT / "data" / "factor_panel_v1.db"))
    parser.add_argument(
        "--price-db", default=str(REPO / "19-数据访问层" / "data" / "dreambuddy_core.db")
    )
    parser.add_argument(
        "--out", default=str(ROOT / "reports" / "20261209_r2_feature_value_validation")
    )
    parser.add_argument("--boot", type=int, default=1000)
    args = parser.parse_args()

    report = V.validate_panel(Path(args.panel_db), Path(args.price_db), boot=args.boot)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    (out / "audit.md").write_text(V.render_markdown(report), encoding="utf-8")
    counts: dict[str, int] = {}
    for rec in report["results"]:
        status = rec["value_validation_status"]
        counts[status] = counts.get(status, 0) + 1
    print(json.dumps({"out": str(out), "status_counts": counts}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
