# -*- coding: utf-8 -*-
"""GR-F5 写入级准入适配器（DreamOS 案例库共用）。

跨域只走 45 ``evalctl case-admission-gate`` 契约，不 import 45 内部模块。
**fail-closed**：无准入记录、证据不全、reject、insufficient、进程/JSON 异常一律抛
:class:`AdmissionDenied`，调用方不得写入。

准入记录可由入库发起方显式提供，或由 :func:`build_case_admission` 根据内部
一致性、库内查重等可核验事实生成；库级 ``add()`` 不隐式生成，避免绕过发起方
的四禁入声明。自动证据不替代外部成交核对，也不证明四禁入为假。
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional, Tuple

EVAL_DOMAIN = Path(__file__).resolve().parents[3] / "45-评测系统"
FORBIDDEN_KEYS = (
    "base_model_reproducible",
    "ssot_covered",
    "process_trace",
    "reverse_engineerable",
)
DIMENSIONS = ("correctness", "reusability", "incremental", "cost")
_EXPECTED_RC = {"pass": 0, "reject": 2, "insufficient-evidence": 3}

Runner = Callable[[dict, Path], Tuple[int, dict]]


class AdmissionDenied(PermissionError):
    """GR-F5 未通过；exit_code 与 evalctl 对齐（2/3/4）。"""

    def __init__(self, exit_code: int, reasons: list[str], decision: Optional[dict] = None):
        self.exit_code = int(exit_code)
        self.reasons = list(reasons) or ["admission_denied"]
        self.decision = decision or {}
        super().__init__("; ".join(self.reasons))


def build_case_admission(
    case: Any,
    library: Any = None,
    *,
    realized_pnl_pct: Optional[float] = None,
    fill_ref: Optional[str] = None,
    duplicate_distance_threshold: float = 0.05,
    expected_feature_count: int = 13,
) -> dict:
    """从闭环案例与当前库自动生成 GR-F5 准入记录。

    只填充可机器核验的事实，不猜测“跨币种复用价值”或“理论新颖性”：

    * **正确性**：必备字段/时间/标签、reward 与 pnl 一致；若调用方提供
      外部已实现盈亏（成交回执），再核对偏差（≤5bps 视为一致）。
    * **可复用性**：特征完整度 + 关键标识/时间是否齐备。
    * **增量**：相对库内其他案例的最近邻距离；近似重复（默认 <0.05）判低分，
      同 case_id 更新排除自身。
    * **成本**：按序列化字节数评分（≤4KB 为 1.0，≥256KB 为 0）。
    * **四禁入**：自动证据不核验这四项；默认全 False 仅表示未主张禁入，
      不等于已证明不触发。若案例是 SSoT 已承载/可逆向的通用知识或过程轨迹，
      调用方必须显式改 True。

    没有外部成交回执时，正确性最高 0.80（内部一致），但仍可达到默认 0.60
    阈值；提供回执且一致时为 1.0，不一致为 0.0（硬拒）。
    """
    dims: dict[str, tuple[float, str]] = {}

    correctness, correctness_evidence = _correctness_evidence(
        case, realized_pnl_pct=realized_pnl_pct, fill_ref=fill_ref
    )
    dims["correctness"] = (correctness, correctness_evidence)

    reusability, reuse_evidence = _reusability_evidence(case, expected_feature_count)
    dims["reusability"] = (reusability, reuse_evidence)

    incremental, incremental_evidence = _incremental_evidence(
        case, library, duplicate_distance_threshold
    )
    dims["incremental"] = (incremental, incremental_evidence)

    cost, cost_evidence = _cost_evidence(case)
    dims["cost"] = (cost, cost_evidence)

    return build_admission_record(
        str(getattr(case, "case_id", "")), **{key: dims[key] for key in DIMENSIONS}
    )


def _correctness_evidence(
    case: Any, *, realized_pnl_pct: Optional[float], fill_ref: Optional[str]
) -> tuple[float, str]:
    problems: list[str] = []
    required = ("case_id", "coin", "entry_time", "exit_time", "actual_label", "timestamp")
    for field in required:
        value = getattr(case, field, None)
        if not isinstance(value, str) or not value.strip():
            problems.append(f"{field}_missing")

    pnl = getattr(case, "pnl_pct", None)
    reward = getattr(case, "reward", None)
    if isinstance(pnl, bool) or not isinstance(pnl, (int, float)) or not math.isfinite(float(pnl)):
        problems.append("pnl_invalid")
        pnl = None
    if (
        isinstance(reward, bool)
        or not isinstance(reward, (int, float))
        or not math.isfinite(float(reward))
    ):
        problems.append("reward_invalid")
    elif pnl is not None:
        expected_reward = math.tanh(float(pnl) / 0.02)
        if abs(float(reward) - expected_reward) > 1e-6:
            problems.append("reward_pnl_mismatch")

    features = getattr(case, "features_snapshot", None)
    if not isinstance(features, dict):
        problems.append("features_not_object")

    if problems:
        return 0.0, "自动核验失败：" + ",".join(problems)

    if realized_pnl_pct is None:
        return (
            0.80,
            "内部闭环字段完整、reward=pnl 一致；未提供成交回执/外部已实现盈亏，"
            "未完成交易所级核对",
        )

    if (
        isinstance(realized_pnl_pct, bool)
        or not isinstance(realized_pnl_pct, (int, float))
        or not math.isfinite(float(realized_pnl_pct))
    ):
        return 0.0, "外部已实现盈亏非法，无法核对"

    deviation = abs(float(realized_pnl_pct) - float(pnl))
    if deviation > 0.0005:
        return (
            0.0,
            f"外部已实现盈亏不一致：case={float(pnl):.6f} "
            f"realized={float(realized_pnl_pct):.6f} deviation={deviation:.6f}>0.0005",
        )
    ref = f"；回执 {fill_ref}" if isinstance(fill_ref, str) and fill_ref.strip() else ""
    return 1.0, f"外部已实现盈亏一致（偏差 {deviation:.6f}≤0.0005）{ref}"


def _reusability_evidence(case: Any, expected_feature_count: int) -> tuple[float, str]:
    features = getattr(case, "features_snapshot", None)
    features = features if isinstance(features, dict) else {}
    numeric = {
        key: value
        for key, value in features.items()
        if isinstance(key, str)
        and isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    }
    coverage = min(1.0, len(numeric) / max(1, expected_feature_count))
    has_coin = bool(isinstance(getattr(case, "coin", None), str) and case.coin.strip())
    has_window = bool(
        isinstance(getattr(case, "entry_time", None), str)
        and isinstance(getattr(case, "exit_time", None), str)
        and case.entry_time.strip()
        and case.exit_time.strip()
    )
    score = round(0.7 * coverage + 0.15 * float(has_coin) + 0.15 * float(has_window), 6)
    return (
        score,
        f"有效数值特征 {len(numeric)}/{expected_feature_count}，"
        f"标的={'有' if has_coin else '无'}，进出场窗口={'有' if has_window else '无'}",
    )


def _incremental_evidence(case: Any, library: Any, threshold: float) -> tuple[float, str]:
    if library is None or not hasattr(library, "knn_search"):
        return 0.6, "未提供对照案例库，无法查重；仅按新案例保守给最低通过分"

    features = getattr(case, "features_snapshot", None)
    if not isinstance(features, dict):
        return 0.0, "特征缺失，无法进行库内查重"

    case_id = getattr(case, "case_id", "")
    try:
        neighbors = library.knn_search(features, k=5)
    except Exception as exc:  # 查重失败不得伪装成“无重复”
        return 0.0, f"库内查重失败：{type(exc).__name__}:{exc}"

    # knn_search 按约定 FAIL-OPEN 时会吞异常返回 []；库非空却零结果说明查重不可用，
    # 不能据此宣称“无重复”。同 id 更新且库中只有自身属于合法空结果。
    try:
        library_size = len(library)
    except Exception:
        library_size = None
    self_present = False
    try:
        self_present = library.get(case_id) is not None
    except Exception:
        pass
    only_self_update = library_size == 1 and self_present
    if not neighbors and library_size and not only_self_update:
        return 0.0, f"库内查重不可用：非空库（{library_size} 条）KNN 返回零邻居（可能 FAIL-OPEN）"

    rivals = [
        (float(distance), existing)
        for distance, existing in neighbors
        if getattr(existing, "case_id", None) != case_id
    ]
    if not rivals:
        return 0.9, "库内无其他案例，未发现近重复（首条/新象限）"

    nearest, existing = rivals[0]
    if nearest < threshold:
        return (
            0.0,
            f"与既有案例 {getattr(existing, 'case_id', '?')} 近似重复："
            f"特征距离 {nearest:.6f}<{threshold:g}，增量不足",
        )
    score = min(0.9, 0.6 + 0.3 * min(1.0, nearest / (threshold * 4)))
    return (
        score,
        f"最近邻 {getattr(existing, 'case_id', '?')} 距离 {nearest:.6f}≥{threshold:g}，"
        f"未发现近重复",
    )


def _cost_evidence(case: Any) -> tuple[float, str]:
    try:
        payload = json.dumps(
            {key: getattr(case, key) for key in CASE_FIELDS},
            ensure_ascii=False,
            sort_keys=True,
            default=str,
        ).encode("utf-8")
    except (TypeError, ValueError):
        return 0.0, "案例无法序列化，存储成本不可评估"

    size = len(payload)
    if size <= 4096:
        score = 1.0
    elif size >= 262144:
        score = 0.0
    else:
        score = round(1.0 - (size - 4096) / (262144 - 4096), 6)
    return score, f"序列化约 {size} bytes（≤4KB 满分，≥256KB 零分）"


CASE_FIELDS = (
    "case_id",
    "coin",
    "entry_time",
    "exit_time",
    "features_snapshot",
    "actual_label",
    "pnl_pct",
    "reward",
    "timestamp",
)


def build_admission_record(
    case_id: str,
    *,
    correctness: Tuple[float, str],
    reusability: Tuple[float, str],
    incremental: Tuple[float, str],
    cost: Tuple[float, str],
    forbidden: Optional[dict] = None,
    min_scores: Optional[dict] = None,
) -> dict:
    """构造标准准入记录；每个维度为 ``(score, evidence)``。"""
    record = {
        "case_id": case_id,
        "forbidden": dict.fromkeys(FORBIDDEN_KEYS, False),
        "dimensions": {
            "correctness": {"score": correctness[0], "evidence": correctness[1]},
            "reusability": {"score": reusability[0], "evidence": reusability[1]},
            "incremental": {"score": incremental[0], "evidence": incremental[1]},
            "cost": {"score": cost[0], "evidence": cost[1]},
        },
    }
    if forbidden:
        record["forbidden"].update(forbidden)
    if min_scores:
        record["min_scores"] = dict(min_scores)
    return record


def audit_path_for(persist_path: Optional[str]) -> Optional[str]:
    """案例 JSON 旁的准入审计 JSONL（不改变原案例 schema）。"""
    if not persist_path:
        return None
    return str(Path(persist_path).with_suffix(".admission.jsonl"))


def verify_admission(
    record: Any,
    *,
    case_id: Optional[str] = None,
    runner: Optional[Runner] = None,
    eval_root: Optional[str | os.PathLike[str]] = None,
    timeout_s: int = 120,
    audit_path: Optional[str] = None,
) -> dict:
    """校验并裁决一条准入记录；仅 pass 返回 decision，其余抛 AdmissionDenied。"""
    if record is None:
        raise AdmissionDenied(3, ["admission_record_missing"])
    if not isinstance(record, dict):
        raise AdmissionDenied(4, ["admission_record_invalid:root_not_object"])

    rid = record.get("case_id")
    if not isinstance(rid, str) or not rid.strip():
        raise AdmissionDenied(4, ["admission_record_invalid:case_id_missing"])
    if case_id is not None and rid.strip() != str(case_id):
        raise AdmissionDenied(4, [f"case_id_mismatch:{rid}!={case_id}"])

    problems = _validate_record(record)
    if problems:
        raise AdmissionDenied(3, [f"admission_record_invalid:{p}" for p in problems])

    root = Path(eval_root).expanduser() if eval_root else EVAL_DOMAIN
    run = runner or (lambda rec, base: _cli_runner(rec, base, timeout_s))
    try:
        rc, decision = run(record, root)
    except (OSError, subprocess.SubprocessError, ValueError, json.JSONDecodeError) as exc:
        raise AdmissionDenied(4, [f"admission_gate_error:{exc}"]) from exc

    if not isinstance(decision, dict):
        raise AdmissionDenied(4, ["admission_gate_inconsistent:decision_not_object"])
    verdict = str(decision.get("verdict") or "")
    allowed = decision.get("allowed")
    if (
        _EXPECTED_RC.get(verdict) != rc
        or not isinstance(allowed, bool)
        or allowed != (verdict == "pass")
    ):
        raise AdmissionDenied(
            4,
            [f"admission_gate_inconsistent:rc={rc},verdict={verdict},allowed={allowed}"],
            decision,
        )

    if verdict != "pass":
        reasons = decision.get("reasons") or [f"admission_{verdict}"]
        raise AdmissionDenied(rc if rc in (2, 3) else 2, reasons, decision)

    _append_audit(audit_path, record, decision)
    return decision


def _validate_record(record: dict) -> list[str]:
    problems: list[str] = []
    forbidden = record.get("forbidden")
    if not isinstance(forbidden, dict):
        problems.append("forbidden_missing")
    else:
        for key in FORBIDDEN_KEYS:
            if not isinstance(forbidden.get(key), bool):
                problems.append(f"forbidden.{key}_undeclared")

    dimensions = record.get("dimensions")
    if not isinstance(dimensions, dict):
        problems.append("dimensions_missing")
        return problems
    for dim in DIMENSIONS:
        entry = dimensions.get(dim)
        if not isinstance(entry, dict):
            problems.append(f"dim.{dim}_missing")
            continue
        score = entry.get("score")
        if (
            isinstance(score, bool)
            or not isinstance(score, (int, float))
            or not math.isfinite(float(score))
            or not 0.0 <= float(score) <= 1.0
        ):
            problems.append(f"dim.{dim}_score_invalid")
        evidence = entry.get("evidence")
        if not isinstance(evidence, str) or not evidence.strip():
            problems.append(f"dim.{dim}_evidence_missing")
    return problems


def _cli_runner(record: dict, root: Path, timeout_s: int = 120) -> Tuple[int, dict]:
    if not (root / "api" / "cli.py").is_file():
        raise OSError(f"45 评测系统目录不可用：{root}")
    with tempfile.TemporaryDirectory(prefix="gr_f5_") as tmp:
        tmp_dir = Path(tmp)
        record_path = tmp_dir / "record.json"
        decision_path = tmp_dir / "decision.json"
        record_path.write_text(
            json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        env = dict(os.environ)
        env["EVAL_STORE_PATH"] = str(tmp_dir / "eval_store.json")
        env.pop("EVAL_PG_DSN", None)
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "api.cli",
                "case-admission-gate",
                "--record",
                str(record_path),
                "--out",
                str(decision_path),
            ],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        if decision_path.is_file():
            decision = json.loads(decision_path.read_text(encoding="utf-8"))
        else:
            text = (proc.stdout or "").strip() or (proc.stderr or "").strip()
            decision = json.loads(text.splitlines()[-1]) if text else {}
        return proc.returncode, decision


def _append_audit(path: Optional[str], record: dict, decision: dict) -> None:
    if not path:
        return
    try:
        entry = {
            "at": datetime.now(timezone.utc).isoformat(),
            "case_id": record.get("case_id"),
            "verdict": decision.get("verdict"),
            "reasons": decision.get("reasons", []),
            "scores": decision.get("scores", {}),
            "forbidden": record.get("forbidden", {}),
            "dimensions": record.get("dimensions", {}),
        }
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
    except OSError:
        # 审计写盘失败不改变“已裁决 pass”的事实；案例本身的持久化另有错误处理。
        pass
