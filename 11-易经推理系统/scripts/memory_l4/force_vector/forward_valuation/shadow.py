# -*- coding: utf-8 -*-
"""独立影子 artifact 与 CLI；默认不运行、不写数据库、不触网。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from .calculator import calculate_forecast
from .contracts import reject_forbidden_fields_deep, validate_data_quality
from .data_adapter import SQLiteObservationReader, build_market_snapshot
from .errors import ForwardValidationError
from .report import render_markdown
from .sensitivity import implied_holder_revenue, run_sensitivity, transfer_probability

SHADOW_SCHEMA = "valuation_forward.shadow.v1"
ENABLE_ENV = "ENABLE_VALUATION_FORWARD_SHADOW"
_FILENAME_COMPONENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_DIGEST_EXCLUDED_FIELD = "artifact_sha256"


def _canonical_json(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def artifact_digest(payload: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _expected_artifact_digest(artifact: Mapping[str, Any]) -> str:
    content = {key: value for key, value in artifact.items() if key != _DIGEST_EXCLUDED_FIELD}
    return artifact_digest(content)


def _validate_decision_isolation(artifact: Mapping[str, Any]) -> None:
    isolation = artifact.get("decision_isolation")
    expected = {
        "participates_in_v2_composite": False,
        "participates_in_allowed_list": False,
        "emits_trade_action": False,
    }
    if not isinstance(isolation, Mapping) or any(
        isolation.get(key) is not False for key in expected
    ):
        raise ForwardValidationError(
            "artifact.decision_isolation: v2 composite, allowed-list and trade-action "
            "participation must all be false"
        )


def _json_bytes(artifact: Mapping[str, Any]) -> bytes:
    return (
        json.dumps(artifact, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
    ).encode("utf-8")


def _validate_filename_component(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _FILENAME_COMPONENT.fullmatch(value):
        raise ForwardValidationError(
            f"forecast.{field}: invalid filename component {value!r}; expected 1-128 "
            "ASCII letters/digits/._- starting with a letter or digit; '.' and '..' are forbidden"
        )
    if value in {".", ".."}:
        raise ForwardValidationError(f"forecast.{field}: '.' and '..' are forbidden")
    return value


def _open_output_directory(output_dir: Path) -> tuple[int, Path]:
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        root = output_dir.resolve(strict=True)
        if not root.is_dir():
            raise ForwardValidationError(f"output_dir is not a directory: {output_dir}")
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        if hasattr(os, "O_NOFOLLOW"):
            # 最后一级允许是 output_dir 自身的 symlink；先 resolve 再打开真实目录。
            flags |= os.O_NOFOLLOW
        fd = os.open(root, flags)
    except ForwardValidationError:
        raise
    except (OSError, ValueError) as exc:
        raise ForwardValidationError(f"output_dir: cannot open safely: {exc}") from exc
    return fd, root


def _read_existing_at(dir_fd: int, name: str, path: Path) -> Optional[bytes]:
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(name, flags, dir_fd=dir_fd)
    except FileNotFoundError:
        return None
    except OSError as exc:
        if hasattr(os, "ELOOP") and exc.errno == getattr(os, "ELOOP", None):
            raise ForwardValidationError(f"{path}: symbolic link artifacts are forbidden") from exc
        raise ForwardValidationError(f"{path}: cannot verify existing artifact: {exc}") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ForwardValidationError(f"{path}: artifact must be a regular file")
        with os.fdopen(fd, "rb", closefd=False) as handle:
            return handle.read()
    except OSError as exc:
        raise ForwardValidationError(f"{path}: cannot verify existing artifact: {exc}") from exc
    finally:
        os.close(fd)


def _json_object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _same_json_content(raw: bytes, artifact: Mapping[str, Any], path: Path) -> None:
    try:
        existing = json.loads(
            raw.decode("utf-8"), object_pairs_hook=_json_object_without_duplicate_keys
        )
    except (UnicodeDecodeError, ValueError) as exc:
        raise ForwardValidationError(f"{path}: cannot verify immutable artifact: {exc}") from exc
    if not isinstance(existing, Mapping):
        raise ForwardValidationError(f"{path}: existing artifact must be a JSON object")
    reported = existing.get("artifact_sha256")
    if not isinstance(reported, str) or reported != _expected_artifact_digest(existing):
        raise ForwardValidationError(
            f"{path}: existing artifact_sha256 is missing or does not match canonical content"
        )
    if _canonical_json(existing) != _canonical_json(artifact):
        input_digest = existing.get("input_sha256")
        if input_digest != artifact.get("input_sha256"):
            reason = "different input digest; create a new assumption_version"
        else:
            reason = (
                "different data quality or diagnostic content; preserve the old artifact "
                "and create a new assumption_version"
            )
        raise ForwardValidationError(
            f"{path}: immutable assumption version already exists with {reason}"
        )


def _publish_atomic(dir_fd: int, name: str, data: bytes, path: Path) -> None:
    """同目录临时文件 + 硬链接原子发布；EEXIST 时由调用方复核已有内容。"""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    for _ in range(100):
        temporary_name = f".shadow-{os.getpid()}-{os.urandom(12).hex()}.tmp"
        try:
            fd = os.open(temporary_name, flags, 0o600, dir_fd=dir_fd)
            break
        except FileExistsError:
            continue
        except OSError as exc:
            raise ForwardValidationError(
                f"{path}: cannot create temporary artifact: {exc}"
            ) from exc
    else:
        raise ForwardValidationError(f"{path}: cannot allocate unique temporary artifact")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(
                temporary_name, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd, follow_symlinks=False
            )
        except FileExistsError:
            raise
        except OSError as exc:
            raise ForwardValidationError(
                f"{path}: cannot atomically publish artifact: {exc}"
            ) from exc
    finally:
        try:
            os.unlink(temporary_name, dir_fd=dir_fd)
        except FileNotFoundError:
            pass
        except OSError:
            pass


def _write_if_absent(
    dir_fd: int,
    name: str,
    data: bytes,
    path: Path,
    *,
    verify_existing,
) -> None:
    existing = _read_existing_at(dir_fd, name, path)
    if existing is not None:
        verify_existing(existing)
        return
    try:
        _publish_atomic(dir_fd, name, data, path)
    except FileExistsError:
        existing = _read_existing_at(dir_fd, name, path)
        if existing is None:
            raise ForwardValidationError(
                f"{path}: concurrent artifact creation changed unexpectedly"
            ) from None
        verify_existing(existing)


def _sensitivity_diagnostics(
    payload: Mapping[str, Any], forecast: Mapping[str, Any]
) -> dict[str, Any]:
    variations = []
    for item in run_sensitivity(payload):
        result = item["result"]
        variations.append(
            {
                "name": item["name"],
                "status": item["status"],
                "expected_price_return": item["expected_price_return"],
                "target_price_mid": result["probability_weighted"]["target_price_mid"],
                "expected_total_return": item.get(
                    "expected_total_return",
                    result["probability_weighted"]["expected_total_return"],
                ),
                "total_return_note": item.get(
                    "total_return_note", "unchanged_assumption_price_and_components"
                ),
            }
        )
    transfers = []
    probabilities = [item["probability"] for item in forecast["scenarios"]]
    if probabilities and all(value is not None for value in probabilities):
        source = max(
            forecast["scenarios"],
            key=lambda item: item["target_price"]["mid"] / forecast["current_price"],
        )
        target = min(
            forecast["scenarios"],
            key=lambda item: item["target_price"]["mid"] / forecast["current_price"],
        )
        amount = min(0.1, float(source["probability"]))
        if source["name"] != target["name"] and amount > 0:
            shifted = transfer_probability(
                payload, source=source["name"], target=target["name"], amount=amount
            )
            shifted_forecast = calculate_forecast(shifted)
            transfers.append(
                {
                    "source": source["name"],
                    "target": target["name"],
                    "amount": amount,
                    "purpose": "diagnostic_only_not_a_default_probability_recommendation",
                    "expected_price_return_before": forecast["probability_weighted"][
                        "expected_price_return"
                    ],
                    "expected_price_return_after": shifted_forecast["probability_weighted"][
                        "expected_price_return"
                    ],
                }
            )
    return {
        "schema": "valuation_forward.sensitivity.v1",
        "status": "available",
        "variations": variations,
        "probability_transfers": transfers,
    }


def _reverse_valuation(forecast: Mapping[str, Any]) -> dict[str, Any]:
    for scenario in forecast["scenarios"]:
        if scenario["driver_chain_status"] != "recomputed":
            continue
        for driver in scenario["drivers"]:
            if driver.get("formula_id") != "holder_revenue_multiple.v1":
                continue
            inputs = driver["inputs"]
            multiple = inputs["target_multiple"]["mid"]
            registered = inputs["normalized_holder_revenue"]["mid"]
            reverse = implied_holder_revenue(
                current_market_cap=forecast["current_market_cap"],
                target_multiple=multiple,
                registered_normalized_revenue=registered,
            )
            reverse.update(
                {
                    "scenario": scenario["name"],
                    "target_multiple": multiple,
                    "registered_normalized_holder_revenue_mid": registered,
                    "basis": "current selected-supply market cap and scenario midpoint multiple",
                    "not_a_price_prediction": True,
                }
            )
            return reverse
    return {
        "status": "unavailable",
        "reason": "no_recomputed_holder_revenue_multiple_driver",
        "note": "无现金流或货币采用情景不得硬套 holder revenue。",
    }


def build_shadow_artifact(
    payload: Mapping[str, Any], *, data_quality: Optional[Mapping[str, Any]] = None
) -> dict[str, Any]:
    forecast = calculate_forecast(payload)
    sensitivity = _sensitivity_diagnostics(payload, forecast)
    reverse_valuation = _reverse_valuation(forecast)
    validate_data_quality(data_quality or {}, as_of=str(payload.get("as_of", "")) or None)
    quality = dict(data_quality or {})
    degraded = list(forecast["quality"].get("degraded", []))
    degraded.extend(str(item) for item in quality.get("degraded", []))
    if quality.get("strict_pit_eligible") is False:
        degraded.append("strict_pit_not_verified")
    forecast["quality"]["degraded"] = list(dict.fromkeys(degraded))
    forecast["quality"]["complete"] = not degraded
    forecast["quality"]["status"] = "complete_research" if not degraded else "incomplete_research"
    artifact = {
        "schema": SHADOW_SCHEMA,
        "input_sha256": artifact_digest(payload),
        "forecast": forecast,
        "sensitivity": sensitivity,
        "reverse_valuation": reverse_valuation,
        "data_quality": quality,
        "decision_isolation": {
            "participates_in_v2_composite": False,
            "participates_in_allowed_list": False,
            "emits_trade_action": False,
        },
    }
    reject_forbidden_fields_deep(artifact, "artifact")
    artifact["artifact_sha256"] = artifact_digest(artifact)
    return artifact


def write_shadow_artifacts(artifact: Mapping[str, Any], output_dir: Path) -> dict[str, Path]:
    forecast = artifact.get("forecast")
    if not isinstance(forecast, Mapping):
        raise ForwardValidationError("artifact.forecast: must be an object")
    asset = _validate_filename_component(forecast.get("asset"), "asset").lower()
    assumption_version = _validate_filename_component(
        forecast.get("assumption_version"), "assumption_version"
    )
    reported_digest = artifact.get("artifact_sha256")
    if not isinstance(reported_digest, str):
        raise ForwardValidationError(
            "artifact_sha256 is required; build artifact with build_shadow_artifact"
        )
    actual_digest = _expected_artifact_digest(artifact)
    if reported_digest != actual_digest:
        raise ForwardValidationError(
            "artifact_sha256 does not match canonical artifact content; rebuild with "
            "build_shadow_artifact (artifact_sha256 is excluded from the digest)"
        )
    _validate_decision_isolation(artifact)
    reject_forbidden_fields_deep(artifact, "artifact")

    filename_stem = f"{asset}-{assumption_version}"
    json_name = f"{filename_stem}.json"
    md_name = f"{filename_stem}.md"
    dir_fd, root = _open_output_directory(output_dir)
    json_path = root / json_name
    md_path = root / md_name
    for path in (json_path, md_path):
        resolved = path.resolve(strict=False)
        if resolved.parent != root:
            os.close(dir_fd)
            raise ForwardValidationError(f"{path}: escapes output_dir through a symbolic link")
    markdown = render_markdown(
        artifact["forecast"],
        sensitivity=artifact.get("sensitivity"),
        reverse_valuation=artifact.get("reverse_valuation"),
        data_quality=artifact.get("data_quality"),
    ).encode("utf-8")

    def verify_json(raw: bytes) -> None:
        _same_json_content(raw, artifact, json_path)

    def verify_markdown(raw: bytes) -> None:
        if raw != markdown:
            raise ForwardValidationError(
                f"{md_path}: existing markdown differs from the report rendered from this "
                "artifact; immutable artifact content cannot be replaced"
            )

    try:
        # 发布前先验证两个已有文件，避免 JSON 已创建后才发现旧 MD 损坏。
        existing_json = _read_existing_at(dir_fd, json_name, json_path)
        if existing_json is not None:
            verify_json(existing_json)
        existing_markdown = _read_existing_at(dir_fd, md_name, md_path)
        if existing_markdown is not None:
            verify_markdown(existing_markdown)
        if existing_json is None:
            _write_if_absent(
                dir_fd, json_name, _json_bytes(artifact), json_path, verify_existing=verify_json
            )
        if existing_markdown is None:
            _write_if_absent(dir_fd, md_name, markdown, md_path, verify_existing=verify_markdown)
    finally:
        os.close(dir_fd)
    return {"json": json_path, "markdown": md_path}


def _enabled() -> bool:
    return os.environ.get(ENABLE_ENV, "").strip().lower() in {"1", "true", "on"}


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("assumption", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--db-path", help="Optional read-only DAL SQLite path for snapshot quality")
    parser.add_argument(
        "--allow-manual",
        action="store_true",
        help="Explicitly run one local research write without the scheduler enable env",
    )
    parser.add_argument(
        "--require-enabled",
        action="store_true",
        help="Deprecated no-op: shadow runs are disabled unless enabled or manually overridden",
    )
    args = parser.parse_args(argv)

    if not _enabled() and not args.allow_manual:
        print(
            f"SKIP: set {ENABLE_ENV}=1 for scheduled shadow or pass --allow-manual "
            "for one local research run",
            file=sys.stderr,
        )
        return 0
    try:
        payload = json.loads(args.assumption.read_text(encoding="utf-8"))
        quality = None
        if args.db_path:
            snapshot = build_market_snapshot(
                SQLiteObservationReader(args.db_path),
                str(payload["asset"]),
                as_of=str(payload["as_of"]),
            )
            quality = {
                "strict_pit_eligible": snapshot["strict_pit_eligible"],
                "degraded": snapshot["degraded"],
                "source_ids": snapshot["source_ids"],
                "observations": snapshot["observations"],
            }
        artifact = build_shadow_artifact(payload, data_quality=quality)
        paths = write_shadow_artifacts(artifact, args.output_dir)
    except (OSError, json.JSONDecodeError, ForwardValidationError, RuntimeError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({key: str(value) for key, value in paths.items()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
