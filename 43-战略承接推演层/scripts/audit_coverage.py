#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P1-6：43 逐币宏观因子覆盖率/默认值审计。

读取 43 发布产物（逐币信号 JSONL + 跳过记录 JSONL），统计：
- 可发布率（published / (published + skipped)），下限 0.80（BCRM2 共享池口径）
- skipped_reason 分布
- default_ratio 分布（仅已发布信号），上限 0.40（P0 冻结，禁止放宽）

用法：
    python3 43-战略承接推演层/scripts/audit_coverage.py --universe bcrm2
    python3 43-战略承接推演层/scripts/audit_coverage.py --json

退出码：0 通过；1 门禁不通过；2 产物缺失（尚未发布过逐币信号）。
"""

import argparse
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DEFAULT_SIGNALS = os.path.join(_ROOT, "runtime", "strategic_extension_signals.jsonl")
_DEFAULT_SKIPPED = os.path.join(_ROOT, "runtime", "strategic_extension_signals_skipped.jsonl")
_MIN_PUBLISH_RATE = 0.80
_MAX_DEFAULT_RATIO = 0.40


def _read_jsonl(path):
    records = []
    try:
        if not os.path.exists(path):
            return records
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if isinstance(item, dict):
                    records.append(item)
    except Exception:  # noqa: BLE001  fail-open：审计不抛错
        return records
    return records


def audit(
    signals_path=None,
    skipped_path=None,
    min_rate=_MIN_PUBLISH_RATE,
    max_default_ratio=_MAX_DEFAULT_RATIO,
    universe="bcrm2",
):
    signals = _read_jsonl(signals_path or _DEFAULT_SIGNALS)
    skipped = _read_jsonl(skipped_path or _DEFAULT_SKIPPED)
    total = len(signals) + len(skipped)
    if total == 0:
        return {
            "available": False,
            "universe": universe,
            "note": "尚无逐币发布产物（先运行 python -m strategic_extension.signal_publisher）",
        }

    by_reason = {}
    for record in skipped:
        reason = record.get("skipped_reason") or "unknown"
        by_reason[reason] = by_reason.get(reason, 0) + 1

    ratios = []
    for sig in signals:
        payload = sig.get("payload") or {}
        try:
            ratios.append(float(payload.get("default_ratio") or 0.0))
        except (TypeError, ValueError):
            continue

    publish_rate = round(len(signals) / total, 4)
    gate = {
        "min_publish_rate": min_rate,
        "publish_rate_ok": bool(publish_rate >= min_rate),
        "max_default_ratio": max_default_ratio,
        "default_ratio_ok": bool(ratios and max(ratios) <= max_default_ratio),
    }
    gate["ok"] = bool(gate["publish_rate_ok"] and gate["default_ratio_ok"])
    return {
        "available": True,
        "universe": universe,
        "total": total,
        "published": len(signals),
        "skipped": len(skipped),
        "publish_rate": publish_rate,
        "by_reason": by_reason,
        "default_ratio": {
            "count": len(ratios),
            "min": round(min(ratios), 4) if ratios else None,
            "max": round(max(ratios), 4) if ratios else None,
            "mean": round(sum(ratios) / len(ratios), 4) if ratios else None,
        },
        "gate": gate,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="43 逐币覆盖率/默认值审计")
    parser.add_argument("--signals", default=None, help="逐币信号 JSONL 路径")
    parser.add_argument("--skipped", default=None, help="跳过记录 JSONL 路径")
    parser.add_argument("--universe", default="bcrm2", help="币种池口径（默认 bcrm2）")
    parser.add_argument("--min-rate", type=float, default=_MIN_PUBLISH_RATE)
    parser.add_argument("--max-default-ratio", type=float, default=_MAX_DEFAULT_RATIO)
    parser.add_argument("--json", action="store_true", help="仅输出 JSON")
    args = parser.parse_args(argv)

    report = audit(
        args.signals,
        args.skipped,
        min_rate=args.min_rate,
        max_default_ratio=args.max_default_ratio,
        universe=args.universe,
    )
    if args.json or not report.get("available"):
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(
            "[43 coverage] universe={universe} published={published}/{total} "
            "rate={publish_rate} default_ratio(max)={max_ratio} gate={ok}".format(
                universe=report["universe"],
                published=report["published"],
                total=report["total"],
                publish_rate=report["publish_rate"],
                max_ratio=report["default_ratio"]["max"],
                ok="PASS" if report["gate"]["ok"] else "FAIL",
            )
        )
        if report["by_reason"]:
            print("  skipped_reason: " + json.dumps(report["by_reason"], ensure_ascii=False))

    if not report.get("available"):
        return 2
    return 0 if report["gate"]["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
