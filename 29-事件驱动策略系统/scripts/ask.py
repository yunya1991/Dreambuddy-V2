#!/usr/bin/env python3
"""ask — 单次问答：自然语言问题 → 证据 → LLM（不可用则确定性摘要）。

只读：19 统一取数（41 检索不可用只降级）→ 29 检索包 → 决策包 → LLM。
输出**一行 JSON**（``reasoning_answer.v1``），供前端 ``/api/visual/chat`` 直读。

用法：
    cd 29-事件驱动策略系统 && python3 -m scripts.ask "CPI 对 BTC 有什么影响"
    cd 29-事件驱动策略系统 && python3 -m scripts.ask --question "非农" --bucket us_index
    cd 29-事件驱动策略系统 && python3 -m scripts.ask --event-id 307000fd --no-text
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from typing import Any

from event_driven.reasoning_chain import (
    ANSWER_SCHEMA,
    answer_question,
    default_forecasts_path,
    load_targets,
)


def _split(text: str) -> list[str]:
    return [item.strip() for item in str(text or "").split(",") if item.strip()]


def _service() -> Any:
    """19 域门面；导入失败（无 DAL/离线）返回 None，由链路记 text_search_unavailable。"""
    try:
        from dreambuddy_dal.services.dataset_query import DatasetQueryService  # noqa: PLC0415

        return DatasetQueryService()
    except Exception as exc:  # noqa: BLE001 — 取数层缺失只降级，不影响证据包其余部分
        logging.getLogger("ask").warning("dataset_query unavailable: %s", exc)
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="事件问答：证据 + LLM（只读）")
    parser.add_argument("question", nargs="?", default=None, help="自然语言问题")
    parser.add_argument("--question", dest="question_opt", default=None, help="同位置参数")
    parser.add_argument("--event-id", default=None, help="直接指定事件（支持前缀）")
    parser.add_argument("--bucket", default=None, help="资产桶，多桶歧义时用于收敛")
    parser.add_argument("--as-of", default=None, help="覆盖决策时点")
    parser.add_argument(
        "--targets", default=None, help=f"事件来源，默认 {default_forecasts_path()}"
    )
    parser.add_argument("--symbols", default=None, help="逗号分隔资产横切面标的")
    parser.add_argument("--text-top-k", type=int, default=3)
    parser.add_argument("--no-text", action="store_true", help="不查 41 检索")
    parser.add_argument("--no-frames", action="store_true", help="不构建资产横切面")
    parser.add_argument("--timeout", type=float, default=None, help="LLM 超时（秒）")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        stream=sys.stderr,
    )
    question = (args.question_opt or args.question or "").strip()
    if not question and not args.event_id:
        parser.error("需要问题（位置参数或 --question）或 --event-id")

    llm = None
    if args.timeout:
        from event_driven.llm_client import LLMClient  # noqa: PLC0415

        llm = LLMClient(timeout_s=args.timeout)

    try:
        result = answer_question(
            question or "请概述该事件",
            event_id=args.event_id,
            bucket=args.bucket,
            as_of=args.as_of,
            targets=load_targets(args.targets),
            service=None if args.no_text else _service(),
            llm=llm,
            symbols=_split(args.symbols or "") or None,
            text_top_k=args.text_top_k,
            with_text=not args.no_text,
            with_frames=not args.no_frames,
        )
    except Exception as exc:  # noqa: BLE001 — CLI 契约：任何失败也输出一行 JSON
        payload = {"schema": ANSWER_SCHEMA, "ok": False, "error": f"{type(exc).__name__}: {exc}"}
        print(json.dumps(payload, ensure_ascii=False))
        return 2

    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
