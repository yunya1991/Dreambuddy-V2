# -*- coding: utf-8 -*-
"""GR-F3 增量价值门禁：统计三态裁决 + baseline floor 单向 ratchet。"""

from __future__ import annotations

import copy
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import yaml
from storage.repo import zulu

VERSION = "incremental-value-floor.v1"
REPORT_VERSION = "gr-f3-incremental-value.v1"
SPEC_ID = "GR-F3.incremental-value@1.0.0"
DIRECTIONS = ("gte", "lte")


class IncrementalValueError(ValueError):
    """基线配置、候选证据或基线晋级非法。"""


class BaselineFloorRegistry:
    """单策略基线台账；候选所有登记指标均显著改善才放行。"""

    def __init__(
        self,
        path: Path,
        *,
        strategy_id: str,
        run_id: str,
        registered_at: str,
        approved_by: str,
        metrics: dict[str, dict[str, Any]],
        history: list[dict[str, Any]],
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.path = path
        self.strategy_id = strategy_id
        self.run_id = run_id
        self.registered_at = registered_at
        self.approved_by = approved_by
        self.metrics = metrics
        self.history = history
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    @classmethod
    def load(
        cls, path: str | Path, *, clock: Callable[[], datetime] | None = None
    ) -> "BaselineFloorRegistry":
        config_path = Path(path)
        try:
            raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise IncrementalValueError(f"baseline floor 读取失败：{exc}") from exc
        if not isinstance(raw, dict) or raw.get("version") != VERSION:
            raise IncrementalValueError(f"baseline floor version 必须为 {VERSION}")

        metrics_raw = raw.get("metrics")
        if not isinstance(metrics_raw, dict) or not metrics_raw:
            raise IncrementalValueError("baseline floor metrics 必须是非空映射")
        metrics = {
            str(name): _parse_stats(value, context=f"metrics.{name}", baseline=True)
            for name, value in metrics_raw.items()
        }
        history = raw.get("history", [])
        if not isinstance(history, list):
            raise IncrementalValueError("baseline floor history 必须是列表")
        return cls(
            config_path,
            strategy_id=_required_text(raw, "strategy_id"),
            run_id=_required_text(raw, "run_id"),
            registered_at=_required_text(raw, "registered_at"),
            approved_by=_required_text(raw, "approved_by"),
            metrics=metrics,
            history=copy.deepcopy(history),
            clock=clock,
        )

    @classmethod
    def create(
        cls,
        path: str | Path,
        *,
        strategy_id: str,
        run_id: str,
        approved_by: str,
        metrics: dict[str, dict[str, Any]],
        min_n: int = 100,
        directions: dict[str, str] | None = None,
        audit_note: dict[str, Any] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> "BaselineFloorRegistry":
        """首次登记基线（**不可静默覆盖**；覆盖等价于自废 ratchet，需人工处置旧文件）。"""
        config_path = Path(path)
        if config_path.exists():
            raise IncrementalValueError(
                f"baseline floor 已存在，拒绝覆盖：{config_path}（如需重置请人工归档旧文件）"
            )
        approver = (approved_by or "").strip()
        if not approver:
            raise IncrementalValueError("首次登记必须提供 approved_by（人确认，D2）")
        if not isinstance(metrics, dict) or not metrics:
            raise IncrementalValueError("首次登记 metrics 必须是非空映射")

        normalized: dict[str, dict[str, Any]] = {}
        for name, raw in metrics.items():
            if not isinstance(raw, dict):
                raise IncrementalValueError(f"metrics.{name} 必须是映射")
            item = dict(raw)
            item.setdefault("min_n", min_n)
            item.setdefault("direction", (directions or {}).get(name))
            sample = item.get("n")
            floor_n = item.get("min_n")
            if isinstance(sample, int) and isinstance(floor_n, int) and sample < floor_n:
                raise IncrementalValueError(f"样本不足：{name} n={sample} < min_n={floor_n}")
            normalized[name] = _parse_stats(item, context=f"metrics.{name}", baseline=True)

        registered_at = zulu((clock or (lambda: datetime.now(timezone.utc)))())
        audit = {
            "kind": "initial",
            "run_id": run_id,
            "approved_by": approver,
            "registered_at": registered_at,
            **dict(audit_note or {}),
        }
        document = {
            "version": VERSION,
            "strategy_id": strategy_id,
            "run_id": run_id,
            "registered_at": registered_at,
            "approved_by": approver,
            "metrics": normalized,
            "history": [audit],
        }
        _write_floor(config_path, document)
        return cls(
            config_path,
            strategy_id=strategy_id,
            run_id=run_id,
            registered_at=registered_at,
            approved_by=approver,
            metrics=normalized,
            history=[audit],
            clock=clock,
        )

    def evaluate(self, candidate: dict[str, Any]) -> dict[str, Any]:
        """比较候选与固定基线的指标差 CI；非 pass 一律不允许上线。"""
        if not isinstance(candidate, dict) or not isinstance(candidate.get("metrics"), dict):
            raise IncrementalValueError("candidate 必须包含 metrics 映射")
        candidate_run_id = _required_text(candidate, "run_id")
        candidate_metrics = candidate["metrics"]
        items: dict[str, dict[str, Any]] = {}
        reasons: list[str] = []

        for name, baseline in self.metrics.items():
            raw = candidate_metrics.get(name)
            if raw is None:
                items[name] = {"status": "insufficient-evidence"}
                reasons.append(f"missing_metric:{name}")
                continue
            current = _parse_stats(raw, context=f"candidate.metrics.{name}", baseline=False)
            item = _compare_metric(baseline, current)
            items[name] = item
            if item["status"] == "reject":
                reasons.append(f"not_better_than_baseline:{name}")
            elif item["status"] == "insufficient-evidence":
                if current["n"] < baseline["min_n"]:
                    reasons.append(
                        f"insufficient_samples:{name}:{current['n']}<{baseline['min_n']}"
                    )
                else:
                    reasons.append(f"inconclusive_delta:{name}")

        statuses = {item["status"] for item in items.values()}
        if "reject" in statuses:
            verdict = "reject"
        elif "insufficient-evidence" in statuses:
            verdict = "insufficient-evidence"
        else:
            verdict = "pass"
        return {
            "version": REPORT_VERSION,
            "strategy_id": self.strategy_id,
            "baseline_run_id": self.run_id,
            "candidate_run_id": candidate_run_id,
            "evaluated_at": zulu(self._clock()),
            "verdict": verdict,
            "allowed": verdict == "pass",
            "reasons": reasons,
            "items": items,
            "candidate": copy.deepcopy(candidate),
        }

    def register(
        self,
        report: dict[str, Any],
        *,
        approved_by: str,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        """仅将人工确认的 pass 候选晋升为基线，并保留上一基线审计痕迹。"""
        if report.get("verdict") != "pass":
            raise IncrementalValueError("仅 pass 裁决可晋升为 baseline floor")
        if report.get("strategy_id") != self.strategy_id:
            raise IncrementalValueError("裁决 strategy_id 与 baseline floor 不一致")
        approver = approved_by.strip()
        if not approver:
            raise IncrementalValueError("baseline floor 晋级必须提供 approved_by（人确认）")
        candidate = report.get("candidate")
        if not isinstance(candidate, dict) or not isinstance(candidate.get("metrics"), dict):
            raise IncrementalValueError("pass 裁决缺候选指标，拒绝晋级")

        promoted: dict[str, dict[str, Any]] = {}
        for name, baseline in self.metrics.items():
            raw = candidate["metrics"].get(name)
            if not isinstance(raw, dict):
                raise IncrementalValueError(f"pass 裁决缺指标：{name}")
            value = _number(raw.get("value"), f"candidate.metrics.{name}.value")
            if baseline["direction"] == "gte" and value < baseline["value"]:
                raise IncrementalValueError(f"baseline floor 只升不降：{name}")
            if baseline["direction"] == "lte" and value > baseline["value"]:
                raise IncrementalValueError(
                    f"baseline floor 只升不降（lte 指标数值只降不升）：{name}"
                )
            current = _parse_stats(raw, context=f"candidate.metrics.{name}", baseline=False)
            promoted[name] = {
                **current,
                "min_n": baseline["min_n"],
                "direction": baseline["direction"],
            }

        registered_at = zulu((clock or self._clock)())
        audit = {
            "previous_run_id": self.run_id,
            "previous_values": {name: stats["value"] for name, stats in self.metrics.items()},
            "run_id": _required_text(candidate, "run_id"),
            "approved_by": approver,
            "registered_at": registered_at,
        }
        document = {
            "version": VERSION,
            "strategy_id": self.strategy_id,
            "run_id": audit["run_id"],
            "registered_at": registered_at,
            "approved_by": approver,
            "metrics": promoted,
            "history": [*self.history, audit],
        }
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        _write_floor(self.path, document, temporary=temporary)

        self.run_id = document["run_id"]
        self.registered_at = registered_at
        self.approved_by = approver
        self.metrics = promoted
        self.history = document["history"]


FLOOR_HEADER = """\
# GR-F3 baseline floor（由 45 评测系统登记；晋级须 approved_by，floor 只升不降）
# metric 口径见各指标 def 注释：direction=gte 越大越好 / lte 越小越好
# 修改请走 BaselineFloorRegistry.register（人工确认），禁止手工改 value
"""


def _write_floor(path: Path, document: dict[str, Any], *, temporary: Path | None = None) -> None:
    """原子写 floor；写失败不破坏旧文件。"""
    temp_path = temporary or path.with_suffix(path.suffix + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        body = yaml.safe_dump(document, allow_unicode=True, sort_keys=False)
        temp_path.write_text(FLOOR_HEADER + body, encoding="utf-8")
        temp_path.replace(path)
    except OSError as exc:
        raise IncrementalValueError(f"baseline floor 写入失败：{exc}") from exc


def publish_report(
    repo: Any,
    report: dict[str, Any],
    *,
    eval_id: str | None = None,
    purpose: str = "deploy",
    submitter: str = "value-gate",
    clock: Callable[[], datetime] | None = None,
) -> str:
    """把 GR-F3 裁决落成 45 eval 申请+执行+证据+报告，供 enforce 签凭证。

    没有这一步时，`evalctl enforce --kind deploy` 取不到报告，部署卡点必然
    fail-closed 或（影子模式）空转，等于护栏可绕。eval_id 缺省由裁决内容派生，
    同内容重复 publish 幂等返回同一 id。
    """
    from storage.repo import (
        EvalRunRecord,
        EvidenceRow,
        canonical_json,
        parse_zulu,
        sha256_hex,
    )

    from core.gateway import EvalRequestRecord

    now = (clock or (lambda: datetime.now(timezone.utc)))()
    verdict_map = {"pass": "PASS", "reject": "BLOCK", "insufficient-evidence": "INCONCLUSIVE"}
    verdict = verdict_map.get(report.get("verdict", ""))
    if verdict is None:
        raise IncrementalValueError(f"未知裁决，无法发布：{report.get('verdict')!r}")

    spec_hash = sha256_hex(
        canonical_json(
            {
                "spec": SPEC_ID,
                "strategy_id": report["strategy_id"],
                "baseline_run_id": report["baseline_run_id"],
                "candidate_run_id": report["candidate_run_id"],
                "verdict": verdict,
                "items": report["items"],
            }
        )
    )
    if not eval_id:
        day = now.strftime("%Y%m%d")
        eval_id = f"EV-{day}-{spec_hash[:8]}"
    existing = repo.get_request(eval_id)
    if existing is not None:
        return eval_id

    evidence_text = canonical_json(report)
    evidence_sha = sha256_hex(evidence_text)
    run_id = f"RUN-{eval_id}"
    sample_sizes = [item.get("n") for item in report["items"].values() if item.get("n")]
    repo.insert_request(
        EvalRequestRecord(
            eval_id=eval_id,
            idempotency_key=f"value-gate:{eval_id}",
            object_ref=f"strategy:{report['strategy_id']}",
            category="finance",
            object_type="strategy",
            submitter=submitter,
            purpose=purpose,
            priority="normal",
            spec_id=SPEC_ID,
            env_manifest={},
            spec_hash=spec_hash,
            status="succeeded",
            created_at=now,
        )
    )
    repo.insert_run(
        EvalRunRecord(
            run_id=run_id,
            eval_id=eval_id,
            evaluator_id="GR-F3.incremental-value",
            evaluator_version=REPORT_VERSION,
            scorer_versions=None,
            attempt=1,
            spec_hash=spec_hash,
            code_commit=None,
            env_snapshot=None,
            budget_ms=None,
            degraded=False,
            started_at=now,
            ended_at=now,
            status="succeeded",
        )
    )
    repo.insert_evidence(
        EvidenceRow(
            evidence_id=f"{run_id}-e1",
            run_id=run_id,
            sha256=evidence_sha,
            uri=f"value-gate://{eval_id}/decision.json",
            prev_hash=None,
            hash=evidence_sha,
            signed_by=None,
            created_at=now,
        )
    )
    repo.insert_report(
        {
            "eval_id": eval_id,
            "run_id": run_id,
            "spec_hash": spec_hash,
            "verdict": verdict,
            "score": None,
            "n": min(sample_sizes) if sample_sizes else None,
            "ci": None,
            "thresholds_version": "gr-f3-incremental-value@1",
            "baseline_run_id": report["baseline_run_id"],
            "block_reasons": list(report.get("reasons") or [f"verdict:{report['verdict']}"]),
            "evidence": {"uri": f"value-gate://{eval_id}/decision.json", "sha256": evidence_sha},
            "evaluated_at": zulu(parse_zulu(report["evaluated_at"])),
        }
    )
    return eval_id


def _compare_metric(baseline: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    if candidate["n"] < baseline["min_n"]:
        return {
            "status": "insufficient-evidence",
            "baseline": baseline["value"],
            "candidate": candidate["value"],
            "n": candidate["n"],
            "min_n": baseline["min_n"],
        }

    if baseline["direction"] == "gte":
        delta = candidate["value"] - baseline["value"]
        delta_lower = candidate["ci_lower"] - baseline["ci_upper"]
        delta_upper = candidate["ci_upper"] - baseline["ci_lower"]
    else:
        delta = baseline["value"] - candidate["value"]
        delta_lower = baseline["ci_lower"] - candidate["ci_upper"]
        delta_upper = baseline["ci_upper"] - candidate["ci_lower"]

    if delta_lower > 0:
        status = "pass"
    elif delta_upper <= 0:
        status = "reject"
    else:
        status = "insufficient-evidence"
    return {
        "status": status,
        "direction": baseline["direction"],
        "baseline": baseline["value"],
        "candidate": candidate["value"],
        "delta": delta,
        "delta_ci_lower": delta_lower,
        "delta_ci_upper": delta_upper,
        "n": candidate["n"],
        "min_n": baseline["min_n"],
    }


def _parse_stats(raw: Any, *, context: str, baseline: bool) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise IncrementalValueError(f"{context} 必须是映射")
    result = {
        "value": _number(raw.get("value"), f"{context}.value"),
        "ci_lower": _number(raw.get("ci_lower"), f"{context}.ci_lower"),
        "ci_upper": _number(raw.get("ci_upper"), f"{context}.ci_upper"),
        "n": _integer(raw.get("n"), f"{context}.n", minimum=1),
    }
    if not result["ci_lower"] <= result["value"] <= result["ci_upper"]:
        raise IncrementalValueError(f"{context} 必须满足 ci_lower <= value <= ci_upper")
    if baseline:
        direction = raw.get("direction")
        if direction not in DIRECTIONS:
            raise IncrementalValueError(f"{context}.direction 必须为 gte/lte")
        result["direction"] = direction
        result["min_n"] = _integer(raw.get("min_n"), f"{context}.min_n", minimum=1)
        if result["n"] < result["min_n"]:
            raise IncrementalValueError(f"{context}.n 小于 min_n，基线证据不足")
    return result


def _number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise IncrementalValueError(f"{field} 必须是数值")
    result = float(value)
    if not math.isfinite(result):
        raise IncrementalValueError(f"{field} 必须是有限数值")
    return result


def _integer(value: Any, field: str, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise IncrementalValueError(f"{field} 必须是 >= {minimum} 的整数")
    return value


def _required_text(raw: dict[str, Any], field: str) -> str:
    value = raw.get(field)
    if not isinstance(value, str) or not value.strip():
        raise IncrementalValueError(f"{field} 必须是非空字符串")
    return value.strip()
