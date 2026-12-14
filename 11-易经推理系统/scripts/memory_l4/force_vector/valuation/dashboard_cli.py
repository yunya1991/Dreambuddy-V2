#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""资产估值 dashboard 只读 JSON CLI。

用法（轻量包路径）：``python3 -m valuation.dashboard_cli <command>``。
stdout 永远只有一个 JSON 对象；不写文件、不访问网络、不运行回测。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, Optional, Sequence

from . import dashboard_query as dq


def _env(name: str) -> Optional[str]:
    value = os.environ.get(name)
    return value or None


def _registry_path() -> Optional[str]:
    # peer_groups.load_registry 自身也读取 PEER_GROUPS_PATH；显式传入便于
    # 测试与部署覆盖，不在此解析或打印绝对路径。
    return _env("PEER_GROUPS_PATH")


def _dal_path() -> str:
    return _env("VALUATION_DAL_PATH") or dq.DEFAULT_DAL


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="valuation dashboard read-only query")
    subparsers = parser.add_subparsers(dest="command", required=True)

    overview = subparsers.add_parser("overview")
    overview.add_argument("--asset-class")
    overview.add_argument("--peer-group")
    overview.add_argument("--status")
    overview.add_argument("--allowed-only", action="store_true")
    overview.add_argument("--q")

    detail = subparsers.add_parser("detail")
    detail.add_argument("--symbol", required=True)

    subparsers.add_parser("coverage")
    subparsers.add_parser("hypotheses")
    subparsers.add_parser("methods")
    return parser


def _dispatch(args: argparse.Namespace) -> Dict[str, Any]:
    if args.command == "overview":
        return dq.build_overview(
            snapshot_dir=_env("VALUATION_SNAPSHOT_DIR"),
            registry_path=_registry_path(),
            dal_path=_dal_path(),
            report_path=_env("VALUATION_BACKTEST_REPORT"),
            asset_class=args.asset_class,
            peer_group=args.peer_group,
            status=args.status,
            allowed_only=bool(args.allowed_only),
            q=args.q,
        )
    if args.command == "detail":
        return dq.build_detail(
            args.symbol,
            snapshot_dir=_env("VALUATION_SNAPSHOT_DIR"),
            registry_path=_registry_path(),
            dal_path=_dal_path(),
        )
    if args.command == "coverage":
        return dq.build_coverage(
            registry_path=_registry_path(), dal_path=_dal_path()
        )
    if args.command == "hypotheses":
        return dq.build_hypotheses(
            report_path=_env("VALUATION_BACKTEST_REPORT"),
            interval_report_path=_env("VALUATION_INTERVAL_REPORT"),
        )
    if args.command == "methods":
        return dq.build_methods(registry_path=_registry_path())
    raise dq.DashboardQueryError("unknown_command", "未知查询命令", 400)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0

    try:
        data = _dispatch(args)
    except dq.DashboardQueryError as exc:
        print(
            json.dumps(
                {
                    "success": False,
                    "error": {**exc.as_dict(), "http_status": exc.http_status},
                },
                ensure_ascii=False,
            )
        )
        return 2
    except Exception:
        # 不把异常栈、绝对路径或环境信息返回给前端；详细诊断仅写 stderr。
        print(
            json.dumps(
                {
                    "success": False,
                    "error": {
                        "code": "internal_query_error",
                        "message": "估值查询失败",
                        "http_status": 503,
                    },
                },
                ensure_ascii=False,
            )
        )
        print("valuation dashboard query failed", file=sys.stderr)
        return 2

    print(json.dumps({"success": True, "data": data}, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
