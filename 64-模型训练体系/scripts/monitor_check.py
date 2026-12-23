"""三层监控 CLI：读指标快照 → 分层判定 + 开验证单（不重训、不告警外发）。

用法：
    python3 64-模型训练体系/scripts/monitor_check.py --metrics /tmp/monitor_metrics.json
    python3 64-模型训练体系/scripts/monitor_check.py --metrics /tmp/m.json --json

退出码：0=三层全绿；2=有工单（含 system 降级）；1=输入/阈值错误。
system 层工单动作是 ``fallback``（保命优先），data/model 层是 ``open_ticket``（人工确认后才重训）。
"""

from __future__ import annotations

import argparse
import json
import sys
from importlib import util as import_util
from pathlib import Path
from typing import Sequence

BASE = Path(__file__).resolve().parents[1]
DEFAULT_THRESHOLDS = BASE / "registry" / "criteria.lock.json"


def _load(name: str, relpath: str):
    spec = import_util.spec_from_file_location(name, BASE / relpath)
    module = import_util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="64 域三层监控：system/data/model")
    parser.add_argument("--metrics", required=True, help="指标快照 JSON 路径")
    parser.add_argument("--thresholds", default=str(DEFAULT_THRESHOLDS))
    parser.add_argument("--json", action="store_true", help="输出完整判定 JSON")
    args = parser.parse_args(argv)

    metrics_path = Path(args.metrics)
    if not metrics_path.is_file():
        print(f"[monitor] 指标文件不存在: {metrics_path}", file=sys.stderr)
        return 1

    mon_mod = _load("db64_monitor_cli", "pipeline/monitor.py")
    try:
        metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
        thresholds = mon_mod.load_thresholds(args.thresholds)
        result = mon_mod.evaluate(metrics, thresholds)
    except (ValueError, json.JSONDecodeError, FileNotFoundError) as error:
        print(f"[monitor] 输入不合法: {error}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        state = "OK" if result["ok"] else "TICKET"
        print(
            f"[monitor] {state} layers="
            + ",".join(
                f"{name}:{'ok' if layer['ok'] else 'breach'}"
                for name, layer in result["layers"].items()
            )
            + f" actions={result['actions'] or '-'} thresholds_v={result['thresholds_version']}"
        )
        for ticket in result["tickets"]:
            human = "需人工确认" if ticket["requires_human_confirmation"] else "自动"
            print(
                f"[monitor]   工单 {ticket['layer']}.{ticket['metric']} "
                f"value={ticket['value']} threshold={ticket['threshold']} "
                f"action={ticket['action']} ({human})"
            )

    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
