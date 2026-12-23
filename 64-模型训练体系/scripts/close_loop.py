"""闭环 CLI：域侧只把一次实验的判定输入写成 JSON，由 64 落台账。

用法：
    python3 64-模型训练体系/scripts/close_loop.py --bundle /tmp/exp.json
    python3 64-模型训练体系/scripts/close_loop.py --bundle /tmp/exp.json --dry-run

退出码：0=PASS 并已写入；3=BLOCK/被负向索引阻断；4=INCONCLUSIVE；1=输入错误。

这是 C25/C26 的落地方式：应用域与 64 之间只走「CLI + JSON」，64 不 import 任何应用域。
"""

from __future__ import annotations

import argparse
import json
import sys
from importlib import util as import_util
from pathlib import Path
from typing import Sequence

BASE = Path(__file__).resolve().parents[1]
DEFAULT_LEDGER = BASE / "registry" / "experiment_ledger.jsonl"
DEFAULT_REGISTRY = BASE / "registry" / "model_registry.json"
DEFAULT_NEGATIVE = BASE / "registry" / "negative_index.json"


def _load(name: str, relpath: str):
    spec = import_util.spec_from_file_location(name, BASE / relpath)
    module = import_util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="64 域闭环：查重→判定→台账→登记")
    parser.add_argument("--bundle", required=True, help="实验包 JSON 路径")
    parser.add_argument("--ledger", default=str(DEFAULT_LEDGER))
    parser.add_argument("--registry", default=str(DEFAULT_REGISTRY))
    parser.add_argument("--negative", default=str(DEFAULT_NEGATIVE))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    bundle_path = Path(args.bundle)
    if not bundle_path.is_file():
        print(f"[close-loop] 实验包不存在: {bundle_path}", file=sys.stderr)
        return 1

    loop_mod = _load("db64_loop_cli", "pipeline/loop.py")
    try:
        bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
        result = loop_mod.close_loop(
            bundle,
            ledger_path=Path(args.ledger),
            registry_path=Path(args.registry),
            negative_path=Path(args.negative),
            dry_run=args.dry_run,
        )
    except (ValueError, KeyError, json.JSONDecodeError) as error:
        print(f"[close-loop] 输入不合法: {error}", file=sys.stderr)
        return 1

    if result.get("blocked"):
        print(f"[close-loop] BLOCKED(查重): {result['reasons'][0]}")
        return 3

    admission = result["admission"]
    print(
        f"[close-loop] {admission['verdict']} exp={result['exp_id']} "
        f"imp={admission['improvement']:.4f} win={admission['win_rate']:.3f} "
        f"p_adj={admission['p_adjusted']:.4f} n_trials={admission['n_trials']} "
        f"registered={result['registered']} wrote={result['wrote']}"
    )
    print(f"[close-loop] 依据: {admission['reasons'][0]}")

    if admission["verdict"] == "PASS":
        return 0
    return 4 if admission["verdict"] == "INCONCLUSIVE" else 3


if __name__ == "__main__":
    raise SystemExit(main())
