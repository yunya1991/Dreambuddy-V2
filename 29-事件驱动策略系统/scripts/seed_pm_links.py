#!/usr/bin/env python3
"""PM 种子映射 CLI：把预测市场文本按确定性规则写成 ``pm_market_links``（SPEC-29 v0.2 §17.5）。

口径
    * 只写 ``target_type=topic``（29 资产桶），``method=rules:v1:keyword``；
    * ``confidence >= 0.8`` → ``active``，``0.6~0.8`` → ``candidate``，其余不写；
    * 全部写入经 19 公共 Repository；``valid_from`` 取 UTC 当日零点，重跑幂等；
    * ``available_at`` 取本次运行时刻（遵守 18 SPEC §7.7，不得回填为过去）。

用法
    cd 29-事件驱动策略系统
    python3 scripts/seed_pm_links.py --db ../19-数据访问层/data/dreambuddy_core.db --dry-run
    python3 scripts/seed_pm_links.py --db ../19-数据访问层/data/dreambuddy_core.db
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
DAL_ROOT = BASE_DIR.parent / "19-数据访问层"
for _path in (BASE_DIR, DAL_ROOT):
    if _path.is_dir() and str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from event_driven.pm_market_linker import build_link_specs, market_text  # noqa: E402

DEFAULT_OUT = BASE_DIR / "ml_data" / "experiments" / "seed_pm_links.json"


def _load_markets(as_of: datetime):
    from dreambuddy_dal import get_prediction_market_repo
    from dreambuddy_dal.models.prediction_market import MarketViewQuery

    repo = get_prediction_market_repo()
    batch = repo.load_market_view(MarketViewQuery(as_of=as_of))
    return repo, list(batch.items)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="预测市场 → 29 资产桶种子映射")
    parser.add_argument("--db", default="", help="覆盖 DAL_DB_PATH")
    parser.add_argument("--dry-run", action="store_true", help="只报结果，不写库")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args(argv)

    if args.db:
        import os

        os.environ["DAL_DB_PATH"] = args.db

    now = datetime.now(timezone.utc).replace(microsecond=0)
    valid_from = now.replace(hour=0, minute=0, second=0)

    try:
        repo, markets = _load_markets(now)
    except Exception as exc:  # noqa: BLE001 — CLI 需要把失败翻译成人话
        print(f"[seed] 读取市场失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    from dreambuddy_dal.models.prediction_market import MarketLinkRecord

    records: list[MarketLinkRecord] = []
    report: list[dict] = []
    for market in markets:
        text = market_text(
            market.question, market.event_title, market.description, market.source_category
        )
        specs = build_link_specs(market.market_uid, text, valid_from=valid_from)
        report.append(
            {
                "market_uid": market.market_uid,
                "question": market.question,
                "targets": [
                    {
                        "topic": spec["target_id"],
                        "confidence": spec["confidence"],
                        "status": spec["status"],
                    }
                    for spec in specs
                ],
            }
        )
        for spec in specs:
            records.append(
                MarketLinkRecord(
                    venue=market.venue,
                    source_market_id=market.source_market_id,
                    target_type=spec["target_type"],
                    target_id=spec["target_id"],
                    relation=spec["relation"],
                    confidence=Decimal(str(spec["confidence"])),
                    method=spec["method"],
                    status=spec["status"],
                    valid_from=valid_from,
                    received_at=now,
                    available_at=now,
                    dedupe_key=spec["dedupe_key"],
                    payload_hash=spec["payload_hash"],
                )
            )

    written = 0
    if records and not args.dry_run:
        batch_id = f"pm-links:{now.strftime('%Y%m%dT%H%M%SZ')}"
        result = repo.write_market_links(records, batch_id=batch_id)
        written = result.written_count

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {
                "as_of": now.isoformat(),
                "dry_run": bool(args.dry_run),
                "markets": len(markets),
                "link_records": len(records),
                "written": written,
                "items": report,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    active = sum(1 for record in records if record.status == "active")
    candidate = len(records) - active
    unmatched = [item["market_uid"] for item in report if not item["targets"]]
    print(
        f"[seed] markets={len(markets)} links={len(records)} "
        f"active={active} candidate={candidate} written={written} dry_run={args.dry_run}"
    )
    if unmatched:
        print(f"[seed] 未命中资产桶（不计入消融）：{', '.join(unmatched)}")
    print(f"[seed] 报告 → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
