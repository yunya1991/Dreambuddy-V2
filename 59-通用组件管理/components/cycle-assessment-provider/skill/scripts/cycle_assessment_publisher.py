#!/usr/bin/env python3
"""6T 周期结论发布器（59 域独立组件 cycle-assessment-provider）。

职责（SPEC v15-risk-observability-chain §7）：
- 读取“已评审周期结论源” ``cycle_assessment_source.v1``；
- 做 schema / 时间 / 高低点 / 时间戳 / 布尔门禁校验与 TTL 判定；
- 合法源转换为 ``cycle_assessment.v1``（gate_status=allowed/blocked）；
- 缺失 / 过期 / 非法源原子发布 unavailable envelope（不猜测牛熊结论）。

边界：
- 只使用 Python 标准库，不 import 14-V15 或其他域的模块；
- 不产生周期判断，只校验与发布人工/研究评审后的结论；
- 写盘采用同目录临时文件 + os.replace，并显式设置 0644。

默认路径面向云端服务用户，可被环境变量覆盖：
- 源文件：``CYCLE_SOURCE_FILE``，默认 ``~/.dreambuddy/cycle-assessment/source/crypto_cycle_source.json``
- 产物：``CYCLE_OUTPUT_FILE``，默认 ``~/dreambuddy/14-V15经典马丁策略/data/cycle_assessment.json``
"""

from __future__ import annotations

import argparse
import json
import math
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple

SCHEMA_SOURCE = "cycle_assessment_source.v1"
SCHEMA_OUTPUT = "cycle_assessment.v1"

#: unavailable envelope 中标识发布器身份（SPEC §7.3 示例值）。
PROVIDER_SOURCE = "6t_cycle_component"

ENV_SOURCE_FILE = "CYCLE_SOURCE_FILE"
ENV_OUTPUT_FILE = "CYCLE_OUTPUT_FILE"

DEFAULT_SOURCE_REL = (
    Path(".dreambuddy") / "cycle-assessment" / "source" / "crypto_cycle_source.json"
)
DEFAULT_OUTPUT_REL = Path("dreambuddy") / "14-V15经典马丁策略" / "data" / "cycle_assessment.json"

DEFAULT_TTL_HOURS = 72.0
UNAVAILABLE_TTL_HOURS = 1
UNAVAILABLE_VALIDITY_MS = 60 * 60 * 1000
HOUR_MS = 3_600_000

#: epoch 毫秒下限：2000-01-01T00:00:00Z，用于拦截秒/微秒单位误用。
MIN_EPOCH_MS = 946_684_800_000
#: 允许源时间轻微超前于发布器时钟（时钟偏差），5 分钟。
FUTURE_SKEW_MS = 5 * 60_000

DEFAULT_ASSET_CLASSES = ("crypto",)

# 原因码（主分类 + 细节码）。消费端必须整体透传 reason_codes。
MISSING = "CYCLE_SOURCE_MISSING"
EXPIRED = "CYCLE_SOURCE_EXPIRED"
INVALID = "CYCLE_SOURCE_INVALID"

DETAIL_FILE_NOT_FOUND = "CYCLE_SOURCE_FILE_NOT_FOUND"
DETAIL_UNREADABLE = "CYCLE_SOURCE_UNREADABLE"
DETAIL_INVALID_JSON = "CYCLE_SOURCE_INVALID_JSON"
DETAIL_INVALID_BODY = "CYCLE_SOURCE_INVALID_BODY"
DETAIL_INVALID_SCHEMA = "CYCLE_SOURCE_INVALID_SCHEMA"
DETAIL_INVALID_SOURCE = "CYCLE_SOURCE_INVALID_SOURCE"
DETAIL_INVALID_TIME = "CYCLE_SOURCE_INVALID_TIME"
DETAIL_INVALID_ASSET_CLASSES = "CYCLE_SOURCE_INVALID_ASSET_CLASSES"
DETAIL_INVALID_BOOL = "CYCLE_SOURCE_INVALID_BOOL"
DETAIL_INVALID_DIRECTIONS = "CYCLE_SOURCE_INVALID_DIRECTIONS"
DETAIL_INVALID_HIGH_LOW = "CYCLE_SOURCE_INVALID_HIGH_LOW"
DETAIL_INVALID_TS = "CYCLE_SOURCE_INVALID_TS"
DETAIL_INVALID_TTL = "CYCLE_SOURCE_INVALID_TTL"
DETAIL_INVALID_PHASE = "CYCLE_SOURCE_INVALID_PHASE"
DETAIL_INVALID_EVIDENCE = "CYCLE_SOURCE_INVALID_EVIDENCE"
DETAIL_INVALID_GATE_REASON = "CYCLE_SOURCE_INVALID_GATE_REASON"
DETAIL_TTL_EXPIRED = "CYCLE_SOURCE_TTL_EXPIRED"

ALLOWED_CODE = "CYCLE_GATE_ALLOWED"
BLOCKED_CODE = "CYCLE_GATE_BLOCKED"


# ---------------------------------------------------------------------------
# 路径与参数
# ---------------------------------------------------------------------------


def default_source_path(home: Optional[Path] = None) -> Path:
    base = Path(home) if home is not None else Path.home()
    return base / DEFAULT_SOURCE_REL


def default_output_path(home: Optional[Path] = None) -> Path:
    base = Path(home) if home is not None else Path.home()
    return base / DEFAULT_OUTPUT_REL


def resolve_paths(
    cli_source: Optional[str],
    cli_output: Optional[str],
    environ: Optional[dict] = None,
) -> Tuple[Path, Path]:
    """CLI 显式参数 > 环境变量 > 云端默认（HOME 推导）。"""

    env = os.environ if environ is None else environ
    source_raw = cli_source or env.get(ENV_SOURCE_FILE) or str(default_source_path())
    output_raw = cli_output or env.get(ENV_OUTPUT_FILE) or str(default_output_path())
    return Path(source_raw), Path(output_raw)


def normalize_asset_classes(value: Any = None) -> List[str]:
    """把 CLI 逗号字符串或列表归一化为非空小写代码列表（保序去重）。"""

    if value is None:
        raw_items: Sequence[Any] = list(DEFAULT_ASSET_CLASSES)
    elif isinstance(value, str):
        raw_items = value.split(",")
    elif isinstance(value, (list, tuple, set, frozenset)):
        raw_items = list(value)
    else:
        raw_items = [value]

    classes: List[str] = []
    seen = set()
    for item in raw_items:
        code = str(item).strip().lower()
        if not code or code in seen:
            continue
        seen.add(code)
        classes.append(code)

    return classes or list(DEFAULT_ASSET_CLASSES)


# ---------------------------------------------------------------------------
# 时间 / 数值解析
# ---------------------------------------------------------------------------


def now_epoch_ms() -> int:
    return int(time.time() * 1000)


def _is_real_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _coerce_epoch_ms(value: Any) -> Optional[int]:
    """把 epoch 毫秒（数字或数字字符串）转为 int；无法识别返回 None。"""

    if isinstance(value, bool) or value is None:
        return None

    number: Optional[float] = None
    if _is_real_number(value):
        number = float(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            return None

    if number is None or not math.isfinite(number):
        return None

    ms = int(number)
    if ms < MIN_EPOCH_MS:
        return None
    return ms


def _parse_iso_time(value: Any) -> Optional[int]:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp() * 1000)


def _coerce_price(value: Any):
    """校验价格并尽量保留原始 int 表示；浮点/数字字符串返回 float。"""

    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        number = float(value)
        preserved: Any = value
    elif _is_real_number(value):
        number = float(value)
        preserved = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            return None
        preserved = number
    else:
        return None
    if not math.isfinite(number):
        return None
    return preserved


def _normalize_hours(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not _is_real_number(value):
        return None
    hours = float(value)
    if not math.isfinite(hours) or hours <= 0:
        return None
    return hours


def _hours_for_output(hours: float) -> Any:
    if float(hours).is_integer():
        return int(hours)
    return round(hours, 6)


# ---------------------------------------------------------------------------
# envelope 构造
# ---------------------------------------------------------------------------


def _unavailable_envelope(
    reason_codes: List[str],
    *,
    asset_classes: Sequence[str],
    now_ms: int,
) -> dict:
    return {
        "schema": SCHEMA_OUTPUT,
        "source": PROVIDER_SOURCE,
        "gate_status": "unavailable",
        "martin_open_allowed": None,
        "reason_codes": reason_codes,
        "gate_reason": None,
        "generated_at_ms": now_ms,
        "assessment_as_of_ms": None,
        "valid_until_ms": now_ms + UNAVAILABLE_VALIDITY_MS,
        "ttl_hours": UNAVAILABLE_TTL_HOURS,
        "covered_asset_classes": list(asset_classes),
        "directions": [],
        "cycle_high": None,
        "cycle_low": None,
        "cycle_high_ts": None,
        "cycle_low_ts": None,
        "phase": None,
        "evidence": [],
    }


def _valid_envelope(
    cleaned: dict,
    *,
    gate_allowed: bool,
    reason_codes: List[str],
    assessment_ms: int,
    ttl_hours: float,
    valid_until_ms: int,
    covered_classes: List[str],
) -> dict:
    return {
        "schema": SCHEMA_OUTPUT,
        "source": cleaned["source"],
        "gate_status": "allowed" if gate_allowed else "blocked",
        "martin_open_allowed": gate_allowed,
        "reason_codes": reason_codes,
        "gate_reason": cleaned.get("gate_reason"),
        "generated_at_ms": assessment_ms,
        "assessment_as_of_ms": assessment_ms,
        "valid_until_ms": valid_until_ms,
        "ttl_hours": _hours_for_output(ttl_hours),
        "covered_asset_classes": covered_classes,
        "directions": cleaned.get("directions") or [],
        "cycle_high": cleaned.get("cycle_high"),
        "cycle_low": cleaned.get("cycle_low"),
        "cycle_high_ts": cleaned.get("cycle_high_ts"),
        "cycle_low_ts": cleaned.get("cycle_low_ts"),
        "phase": cleaned.get("phase"),
        "evidence": cleaned.get("evidence") or [],
    }


# ---------------------------------------------------------------------------
# 源读取与校验
# ---------------------------------------------------------------------------


def _read_source(path: Path) -> Tuple[Optional[dict], Optional[str], List[str]]:
    """返回 (data, detail_code, codes_prefix)。

    读取/解析失败时 data=None；primary 分类由调用方按 detail 决定。
    """

    try:
        raw_text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, DETAIL_FILE_NOT_FOUND, [MISSING, DETAIL_FILE_NOT_FOUND]
    except OSError:
        return None, DETAIL_UNREADABLE, [MISSING, DETAIL_UNREADABLE]

    try:
        data = json.loads(raw_text)
    except (json.JSONDecodeError, ValueError):
        return None, DETAIL_INVALID_JSON, [INVALID, DETAIL_INVALID_JSON]

    if not isinstance(data, dict):
        return None, DETAIL_INVALID_BODY, [INVALID, DETAIL_INVALID_BODY]

    return data, None, []


def _validate_source(
    data: dict,
    *,
    now_ms: int,
) -> Tuple[List[str], dict, Optional[int], Optional[float], Optional[List[str]]]:
    """收集全部字段错误；返回 (detail_codes, cleaned, assessment_ms, ttl, source_classes)。"""

    errors: List[str] = []
    cleaned: dict = {}

    if data.get("schema") != SCHEMA_SOURCE:
        errors.append(DETAIL_INVALID_SCHEMA)

    source_value = data.get("source")
    if not isinstance(source_value, str) or not source_value.strip():
        errors.append(DETAIL_INVALID_SOURCE)
    else:
        cleaned["source"] = source_value.strip()

    # 时间：优先 generated_at_ms；显式 null/缺失时回退 generated_at。
    assessment_ms: Optional[int] = None
    raw_ms = data.get("generated_at_ms")
    if raw_ms is not None and raw_ms != "":
        assessment_ms = _coerce_epoch_ms(raw_ms)
        if assessment_ms is None:
            errors.append(DETAIL_INVALID_TIME)
    else:
        assessment_ms = _parse_iso_time(data.get("generated_at"))
        if assessment_ms is None:
            errors.append(DETAIL_INVALID_TIME)

    if assessment_ms is not None and assessment_ms > now_ms + FUTURE_SKEW_MS:
        errors.append(DETAIL_INVALID_TIME)

    # asset_classes（可选；缺失时由 CLI --asset-classes 兜底）。
    source_classes: Optional[List[str]] = None
    raw_classes = data.get("asset_classes")
    if raw_classes is not None:
        if (
            not isinstance(raw_classes, (list, tuple))
            or len(raw_classes) == 0
            or not all(isinstance(item, str) and item.strip() for item in raw_classes)
        ):
            errors.append(DETAIL_INVALID_ASSET_CLASSES)
        else:
            source_classes = [str(item).strip().lower() for item in raw_classes]

    # 布尔总开关：必须是真正的 bool（0/1/"true" 均不接受）。
    gate = data.get("martin_open_allowed")
    gate_allowed: Optional[bool] = None
    if not isinstance(gate, bool):
        errors.append(DETAIL_INVALID_BOOL)
    else:
        gate_allowed = gate

    # directions（可选）：字符串数组。
    directions: List[str] = []
    raw_directions = data.get("directions")
    if raw_directions is not None:
        if not isinstance(raw_directions, (list, tuple)) or not all(
            isinstance(item, str) and item.strip() for item in raw_directions
        ):
            errors.append(DETAIL_INVALID_DIRECTIONS)
        else:
            directions = [str(item) for item in raw_directions]

    # ttl_hours（可选，默认 72；非法值不静默回退）。
    ttl_hours: Optional[float] = None
    raw_ttl = data.get("ttl_hours")
    if raw_ttl is not None:
        ttl_hours = _normalize_hours(raw_ttl)
        if ttl_hours is None:
            errors.append(DETAIL_INVALID_TTL)

    # 周期高低点 + 时间戳：gate-only 模式允许全部为空；
    # 只要提供任一部分，就要求价格与两个时间戳完整且合法。
    high_raw = data.get("cycle_high")
    low_raw = data.get("cycle_low")
    high_ts_raw = data.get("cycle_high_ts")
    low_ts_raw = data.get("cycle_low_ts")
    cycle_values = (high_raw, low_raw, high_ts_raw, low_ts_raw)
    gate_only = all(value is None for value in cycle_values)

    cycle_high: Optional[float] = None
    cycle_low: Optional[float] = None
    high_ts: Optional[int] = None
    low_ts: Optional[int] = None

    if not gate_only:
        cycle_high = _coerce_price(high_raw)
        cycle_low = _coerce_price(low_raw)
        if (
            cycle_high is None
            or cycle_low is None
            or cycle_high <= 0
            or cycle_low <= 0
            or cycle_high <= cycle_low
        ):
            errors.append(DETAIL_INVALID_HIGH_LOW)

        high_ts = _coerce_epoch_ms(high_ts_raw)
        low_ts = _coerce_epoch_ms(low_ts_raw)
        if high_ts is None or low_ts is None:
            errors.append(DETAIL_INVALID_TS)

    # phase / evidence / gate_reason 为可选透传字段，但类型必须正确。
    phase = data.get("phase")
    if phase is not None:
        if not isinstance(phase, str) or not phase.strip():
            errors.append(DETAIL_INVALID_PHASE)
            phase = None
        else:
            phase = phase.strip()

    evidence = data.get("evidence")
    if evidence is not None:
        if not isinstance(evidence, list):
            errors.append(DETAIL_INVALID_EVIDENCE)
            evidence = []
    else:
        evidence = []

    gate_reason_raw = data.get("gate_reason")
    gate_reason: Optional[str] = None
    if gate_reason_raw is not None:
        if not isinstance(gate_reason_raw, str):
            errors.append(DETAIL_INVALID_GATE_REASON)
        elif gate_reason_raw.strip():
            gate_reason = gate_reason_raw.strip()

    cleaned.update(
        {
            "gate_allowed": gate_allowed,
            "directions": directions,
            "ttl_hours": ttl_hours,
            "cycle_high": cycle_high,
            "cycle_low": cycle_low,
            "cycle_high_ts": high_ts,
            "cycle_low_ts": low_ts,
            "phase": phase,
            "evidence": evidence,
            "gate_reason": gate_reason,
        }
    )

    return errors, cleaned, assessment_ms, ttl_hours, source_classes


def evaluate_source_file(
    source_path: os.PathLike | str,
    *,
    asset_classes: Any = None,
    ttl_hours_override: Optional[float] = None,
    now_ms: Optional[int] = None,
) -> dict:
    """读取并评估源文件，始终返回可发布的 envelope dict（不因源问题抛异常）。"""

    current_ms = now_ms if isinstance(now_ms, int) else now_epoch_ms()
    cli_classes = normalize_asset_classes(asset_classes)
    path = Path(source_path)

    if ttl_hours_override is not None:
        override = _normalize_hours(ttl_hours_override)
        if override is None:
            raise ValueError("ttl_hours_override 必须是正数")
        ttl_override = override
    else:
        ttl_override = None

    data, _detail, read_codes = _read_source(path)
    if data is None:
        return _unavailable_envelope(read_codes, asset_classes=cli_classes, now_ms=current_ms)

    errors, cleaned, assessment_ms, source_ttl, source_classes = _validate_source(
        data, now_ms=current_ms
    )

    covered_classes = source_classes if source_classes else cli_classes

    if errors:
        return _unavailable_envelope(
            [INVALID, *errors],
            asset_classes=cli_classes,
            now_ms=current_ms,
        )

    ttl_hours = (
        ttl_override
        if ttl_override is not None
        else (source_ttl if source_ttl is not None else DEFAULT_TTL_HOURS)
    )
    # _validate_source 已保证 source_ttl 合法；override 也已校验。
    assert ttl_hours is not None and ttl_hours > 0
    assert assessment_ms is not None

    valid_until_ms = assessment_ms + int(round(ttl_hours * HOUR_MS))
    if current_ms > valid_until_ms:
        return _unavailable_envelope(
            [EXPIRED, DETAIL_TTL_EXPIRED],
            asset_classes=cli_classes,
            now_ms=current_ms,
        )

    gate_allowed = bool(cleaned["gate_allowed"])
    gate_reason = cleaned.get("gate_reason")
    if gate_reason:
        reason_codes = [str(gate_reason)]
    else:
        reason_codes = [ALLOWED_CODE if gate_allowed else BLOCKED_CODE]

    return _valid_envelope(
        cleaned,
        gate_allowed=gate_allowed,
        reason_codes=reason_codes,
        assessment_ms=assessment_ms,
        ttl_hours=ttl_hours,
        valid_until_ms=valid_until_ms,
        covered_classes=covered_classes,
    )


# ---------------------------------------------------------------------------
# 原子写盘
# ---------------------------------------------------------------------------


def atomic_write_json(output_path: os.PathLike | str, payload: dict) -> None:
    """同目录临时文件 + fsync + os.replace；目录自动创建，文件权限 0644。"""

    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    fd, tmp_name = tempfile.mkstemp(
        prefix=".cycle_assessment.", suffix=".tmp", dir=str(path.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        os.fchmod(fd, 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())

        os.replace(tmp_path, path)

        # best-effort：fsync 目录，保证 rename 落盘（不支持的平台忽略）。
        try:
            dir_fd = os.open(str(path.parent), os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    except BaseException:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _positive_hours(value: str) -> float:
    try:
        hours = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("必须是正数（小时）") from exc
    if not math.isfinite(hours) or hours <= 0:
        raise argparse.ArgumentTypeError("必须是正数（小时）")
    return hours


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "校验已评审的周期结论源并原子发布 cycle_assessment.v1；"
            "源缺失/过期/非法时发布 unavailable envelope。"
        )
    )
    parser.add_argument(
        "--source",
        default=None,
        help=(
            "周期结论源 JSON 路径；未传时读环境变量 "
            "CYCLE_SOURCE_FILE，否则使用当前用户家目录下默认路径。"
        ),
    )
    parser.add_argument(
        "--output",
        default=None,
        help=(
            "发布产物路径；未传时读环境变量 CYCLE_OUTPUT_FILE，"
            "否则使用当前用户家目录下的 V15 data/cycle_assessment.json。"
        ),
    )
    parser.add_argument(
        "--asset-classes",
        default="crypto",
        help="逗号分隔的覆盖资产类别，默认 crypto；源自带 asset_classes 时以源为准。",
    )
    parser.add_argument(
        "--ttl-hours-override",
        type=_positive_hours,
        default=None,
        help="覆盖源 ttl_hours（正数，小时），仅影响有效源的过期判定与发布值。",
    )
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="只评估并把 envelope 打到标准输出，不创建目录或写文件。",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None, *, now_ms: Optional[int] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    source_path, output_path = resolve_paths(args.source, args.output)
    asset_classes = normalize_asset_classes(args.asset_classes)

    envelope = evaluate_source_file(
        source_path,
        asset_classes=asset_classes,
        ttl_hours_override=args.ttl_hours_override,
        now_ms=now_ms,
    )

    rendered = json.dumps(envelope, ensure_ascii=False, indent=2)
    if args.check_only:
        print(rendered)
        return 0

    atomic_write_json(output_path, envelope)
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
