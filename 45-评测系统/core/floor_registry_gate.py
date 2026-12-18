# -*- coding: utf-8 -*-
"""floor_registry_gate.py — GR-F3 baseline floor 台账完整性门禁（blocking）。

背景：baseline floor 是 GR-F3 / SES value-gate 的信任锚。它一旦被手工调弱
（floor 只升不降的 prose 约束目前无人校验），后续所有"优于基线"的裁决都失真，
等于自废 ratchet。本门禁把该 prose 落成机器判定：

1. 基础字段（version / approved_by / metrics / ci 序 / direction / n>=min_n）
   直接复用 ``core.incremental_value.BaselineFloorRegistry.load``（SSoT，
   不另立口径，漂移由单测守卫）；
2. 审计链：history 非空、每条带 ``approved_by`` 与 ``run_id``、
   顶层 ``approved_by`` 与最后一条一致；
3. floor 只升不降：history 中的 ``previous_values`` 是晋级前旧值，
   当前 metrics 相对任何历史旧值都不得向弱方向变化
   （gte 只增 / lte 只减）——手工改 value 而无审计条目即在此暴露；
4. 跨文件：同一 ``strategy_id`` 不得出现两份 floor（双台账必然互相漂移）。

退出码：0=通过（含目录内无 floor）；1=台账违约（blocking）；
4=参数/IO 错误（目录不存在、JSON 写入失败）。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from core.incremental_value import BaselineFloorRegistry, IncrementalValueError

EXIT_PASS = 0
EXIT_BLOCK = 1
EXIT_ERROR = 4

DEFAULT_DIR = Path(__file__).resolve().parents[1] / "config" / "baseline_floors"
SUFFIXES = (".yaml", ".yml")


def _issue(path: Path, kind: str, detail: str) -> dict[str, Any]:
    return {"file": str(path), "kind": kind, "detail": detail}


def validate_floor(path: Path) -> list[dict[str, Any]]:
    """校验单个 floor 文件，返回违约清单（空列表=通过）。"""
    issues: list[dict[str, Any]] = []
    try:
        registry = BaselineFloorRegistry.load(path)
    except IncrementalValueError as exc:
        return [_issue(path, "invalid_floor", str(exc))]

    history = registry.history
    if not history:
        issues.append(_issue(path, "empty_history", "history 为空，缺审计链"))
    else:
        for index, entry in enumerate(history):
            if not isinstance(entry, dict):
                issues.append(_issue(path, "invalid_history_entry", f"history[{index}] 不是对象"))
                continue
            if not _text(entry.get("approved_by")):
                issues.append(
                    _issue(path, "history_missing_approver", f"history[{index}] 缺 approved_by")
                )
            if not _text(entry.get("run_id")):
                issues.append(_issue(path, "history_missing_run_id", f"history[{index}] 缺 run_id"))

        last = history[-1]
        if isinstance(last, dict) and _text(last.get("approved_by")):
            if last["approved_by"].strip() != registry.approved_by:
                issues.append(
                    _issue(
                        path,
                        "approver_mismatch",
                        f"顶层 approved_by={registry.approved_by!r} 与审计链最后一条 "
                        f"{last['approved_by']!r} 不一致",
                    )
                )

    issues.extend(_check_monotonic(path, registry))
    return issues


def _check_monotonic(path: Path, registry: BaselineFloorRegistry) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for index, entry in enumerate(registry.history):
        if not isinstance(entry, dict):
            continue
        previous = entry.get("previous_values")
        if previous is None:
            continue
        if not isinstance(previous, dict) or not previous:
            issues.append(
                _issue(path, "invalid_previous_values", f"history[{index}].previous_values 非法")
            )
            continue
        for name, old in previous.items():
            current = registry.metrics.get(name)
            if current is None:
                issues.append(
                    _issue(
                        path,
                        "unknown_previous_metric",
                        f"history[{index}] 记录的旧指标 {name!r} 已不在当前 metrics 中",
                    )
                )
                continue
            if not _is_number(old):
                issues.append(
                    _issue(
                        path,
                        "invalid_previous_values",
                        f"history[{index}].previous_values.{name} 不是数值",
                    )
                )
                continue
            direction = current["direction"]
            value = current["value"]
            if direction == "gte" and value < old:
                issues.append(
                    _issue(
                        path,
                        "floor_regression",
                        f"{name} 为 gte（越大越好），floor 由 {old} 调低到 {value}",
                    )
                )
            elif direction == "lte" and value > old:
                issues.append(
                    _issue(
                        path,
                        "floor_regression",
                        f"{name} 为 lte（越小越好），floor 由 {old} 调高到 {value}",
                    )
                )
    return issues


def audit_dir(dir_path: Path) -> list[dict[str, Any]]:
    """扫描目录内全部 floor，返回违约清单（含跨文件 strategy_id 重复）。"""
    issues: list[dict[str, Any]] = []
    seen: dict[str, Path] = {}
    for path in sorted(dir_path.iterdir()):
        if not path.is_file() or path.suffix.lower() not in SUFFIXES:
            continue
        issues.extend(validate_floor(path))
        strategy_id = _strategy_id(path)
        if strategy_id is None:
            continue
        if strategy_id in seen:
            issues.append(
                _issue(
                    path,
                    "duplicate_strategy_id",
                    f"strategy_id={strategy_id!r} 已由 {seen[strategy_id].name} 登记",
                )
            )
        else:
            seen[strategy_id] = path
    return issues


def _strategy_id(path: Path) -> str | None:
    try:
        registry = BaselineFloorRegistry.load(path)
    except IncrementalValueError:
        return None
    return registry.strategy_id


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_number(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GR-F3 baseline floor 台账完整性门禁")
    parser.add_argument("--dir", default=str(DEFAULT_DIR), help="floor 目录")
    parser.add_argument("--json", default=None, help="校验报告输出路径（JSON）")
    args = parser.parse_args(argv)

    dir_path = Path(args.dir)
    if not dir_path.is_dir():
        print(json.dumps({"error": f"floor 目录不存在: {dir_path}"}, ensure_ascii=False))
        return EXIT_ERROR

    issues = audit_dir(dir_path)
    floor_count = sum(
        1 for path in dir_path.iterdir() if path.is_file() and path.suffix.lower() in SUFFIXES
    )
    payload = {
        "ok": not issues,
        "dir": str(dir_path),
        "floor_count": floor_count,
        "issues": issues,
    }
    if args.json:
        out_path = Path(args.json)
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as exc:
            print(json.dumps({"error": f"报告写入失败：{exc}"}, ensure_ascii=False))
            return EXIT_ERROR
    print(json.dumps(payload, ensure_ascii=False))
    return EXIT_PASS if not issues else EXIT_BLOCK


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
