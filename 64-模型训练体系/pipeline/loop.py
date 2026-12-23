"""闭环：训练前负向查重 → 准入判定 → 台账追加 → 候选登记。

这是 P0 之后缺的那一环：P0 只做了契约与只读登记，没有任何"写入台账/给判定"的路径。
本模块把 SPEC §6 S5、§7 台账、§9 准入接成一条可复算的链路：

    负向查重（negative_index） → admission_verdict → experiment_ledger → model_registry

边界（C14 / C25 / C26）：
- 只产出**判定输入**，不置位 `live_allowed`、不动 `champion` 别名；
- 只写 64 自己的 registry/，不写任何应用域；
- 与 45 的关系：45 的 gate 结果是独立输入，本模块只做 admission 部分，二者冲突时以 45 为准（见 close_loop 的 gate_verdict 参数）。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from datetime import datetime, timezone
from importlib import util as import_util
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parents[1]

CHANGE_TYPES = ("feature", "split", "criteria", "impl")
CONCLUSIONS = ("positive", "negative", "inconclusive")
VERDICTS = ("PASS", "BLOCK", "INCONCLUSIVE")

LEDGER_REQUIRED = (
    "exp_id",
    "run_id",
    "hypothesis",
    "change_type",
    "verdict",
    "conclusion",
)

DEFAULT_MIN_IMPROVEMENT = 0.05
DEFAULT_ALPHA = 0.05


def _load_local(module_name: str, relpath: str):
    path = BASE / relpath
    if not path.is_file():
        raise FileNotFoundError(f"模块不存在: {path}")
    spec = import_util.spec_from_file_location(module_name, path)
    module = import_util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_hypothesis(text: str) -> str:
    """归一化假设文本，用于跨域查重（忽略大小写、空白与首尾标点）。"""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("hypothesis 不能为空")
    collapsed = " ".join(text.split()).lower()
    return collapsed.strip("。.,，;；:：!！?？ ")


def hypothesis_key(text: str) -> str:
    return hashlib.sha256(normalize_hypothesis(text).encode("utf-8")).hexdigest()[:16]


def find_blocking_entry(negative_index: dict, hypothesis: str) -> dict | None:
    """训练前必查：同一假设已有 negative 结论就阻断，避免重复造轮子。

    双路匹配：先按 hypothesis_key 精确命中，再退回文本归一化比较。
    只比文本会漏掉"key 相同但措辞微调"的条目，只比 key 又会漏掉手写条目。
    """
    target_text = normalize_hypothesis(hypothesis)
    target_key = hypothesis_key(hypothesis)
    for entry in negative_index.get("entries", []):
        if entry.get("hypothesis_key") == target_key:
            return entry
        existing = entry.get("hypothesis") or ""
        if not existing:
            continue
        try:
            existing_norm = normalize_hypothesis(existing)
        except ValueError:
            continue
        if existing_norm == target_text:
            return entry
    return None


def binomial_two_sided_p(wins: int, trials: int) -> float:
    """符号检验双侧 p 值（成对比较的显著性来源）。"""
    if trials <= 0:
        raise ValueError("trials 必须为正")
    if not 0 <= wins <= trials:
        raise ValueError(f"wins 超出范围: {wins}/{trials}")
    tail = sum(math.comb(trials, k) for k in range(wins, trials + 1)) / (2**trials)
    return min(1.0, 2 * tail)


def _improvement(candidate: float, baseline: float, higher_is_better: bool) -> float:
    if baseline == 0:
        raise ValueError("baseline 为 0，相对改善无定义（禁止用零基线造改善）")
    delta = candidate - baseline if higher_is_better else baseline - candidate
    return delta / abs(baseline)


def admission_verdict(
    *,
    candidate: float,
    baseline: float,
    win_rate: float,
    pairs: int,
    n_trials: int = 1,
    cost_delta: float = 0.0,
    cost_tolerance: float = 0.0,
    min_improvement: float = DEFAULT_MIN_IMPROVEMENT,
    alpha: float = DEFAULT_ALPHA,
    higher_is_better: bool = False,
) -> dict:
    """准入判定：主指标改善 + 成本 + 成对胜率 + 多重比较校正。

    判据顺序（任一不过即停，避免"指标改善"掩盖"成对更差"）：
    1) 主指标改善 < min_improvement → BLOCK
    2) 成本恶化 → BLOCK
    3) 成对胜率未过半 → BLOCK
    4) 校正后不显著 → INCONCLUSIVE
    5) PASS
    """
    if not 0.0 <= win_rate <= 1.0:
        raise ValueError(f"win_rate 必须在 [0,1]，当前 {win_rate}")
    if pairs <= 0:
        raise ValueError("pairs 必须为正")
    if n_trials < 1:
        raise ValueError("n_trials 必须 ≥1（多 agent 并行试 K 个变体就必须登记 K）")

    improvement = _improvement(candidate, baseline, higher_is_better)
    wins = round(win_rate * pairs)
    p_value = binomial_two_sided_p(wins, pairs)
    p_adjusted = min(1.0, p_value * n_trials)

    reasons: list[str] = []
    if improvement < min_improvement:
        verdict = "BLOCK"
        reasons.append(f"主指标改善 {improvement:.4f} < 门槛 {min_improvement:.2f}")
    elif cost_delta > cost_tolerance:
        verdict = "BLOCK"
        reasons.append(f"成本恶化 {cost_delta:.4f} > 容差 {cost_tolerance:.4f}")
    elif win_rate < 0.5:
        verdict = "BLOCK"
        reasons.append(f"成对胜率 {win_rate:.3f} 未过半，指标改善不可信")
    elif p_adjusted >= alpha:
        verdict = "INCONCLUSIVE"
        reasons.append(
            f"校正后 p={p_adjusted:.4f} ≥ {alpha}（原始 p={p_value:.4f}，n_trials={n_trials}）"
        )
    else:
        verdict = "PASS"
        reasons.append(f"改善 {improvement:.4f}，胜率 {win_rate:.3f}，校正后 p={p_adjusted:.4f}")

    return {
        "verdict": verdict,
        "improvement": round(improvement, 6),
        "win_rate": round(win_rate, 6),
        "pairs": pairs,
        "wins": wins,
        "p_value": round(p_value, 6),
        "p_adjusted": round(p_adjusted, 6),
        "n_trials": n_trials,
        "higher_is_better": higher_is_better,
        "reasons": reasons,
    }


def validate_ledger_entry(entry: dict) -> None:
    missing = [field for field in LEDGER_REQUIRED if not entry.get(field)]
    if missing:
        raise ValueError(f"台账条目缺必填字段: {missing}")
    if entry["change_type"] not in CHANGE_TYPES:
        raise ValueError(f"change_type 必须是 {CHANGE_TYPES}，当前 {entry['change_type']!r}")
    if entry["conclusion"] not in CONCLUSIONS:
        raise ValueError(f"conclusion 必须是 {CONCLUSIONS}，当前 {entry['conclusion']!r}")
    if entry["verdict"] not in VERDICTS:
        raise ValueError(f"verdict 必须是 {VERDICTS}，当前 {entry['verdict']!r}")


def append_ledger(path: Path | str, entry: dict) -> dict:
    """追加一条台账。只追加不重写，失败也入账（SPEC §5.3）。"""
    validate_ledger_entry(entry)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    record = {**entry, "recorded_at": entry.get("recorded_at") or _now()}
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return record


def record_negative(negative_index: dict, entry: dict) -> bool:
    """只把 negative 结论写进负向索引；其他结论不污染该索引。"""
    validate_ledger_entry(entry)
    if entry["conclusion"] != "negative":
        return False
    negative_index.setdefault("entries", []).append(
        {
            "exp_id": entry["exp_id"],
            "hypothesis": normalize_hypothesis(entry["hypothesis"]),
            "hypothesis_key": entry.get("hypothesis_key") or hypothesis_key(entry["hypothesis"]),
            "reason": entry.get("reusable_note") or entry.get("verdict"),
            "recorded_at": entry.get("recorded_at") or _now(),
        }
    )
    return True


def _conclusion_of(verdict: str) -> str:
    return {"PASS": "positive", "BLOCK": "negative"}.get(verdict, "inconclusive")


def close_loop(
    bundle: dict,
    *,
    ledger_path: Path | str,
    registry_path: Path | str,
    negative_path: Path | str,
    dry_run: bool = False,
    registry_module=None,
    gate_eval_id: str | None = None,
    gate_module=None,
    gate_runner=None,
) -> dict:
    """一次闭环：负向查重 → 判定 → 台账 → 负向索引 → 候选登记。

    `bundle` 必填：exp_id / run_id / hypothesis / change_type / domain / tier /
    model_id / manifest_path / candidate / baseline / win_rate / pairs / n_trials。

    `gate_verdict`（45 结果）若给出且非 PASS，本轮不登记候选——45 是否决位，64 不越权。
    """
    for field in ("exp_id", "run_id", "hypothesis", "change_type", "domain", "model_id", "tier"):
        if not bundle.get(field):
            raise ValueError(f"bundle 缺字段: {field}")
    if not isinstance(bundle.get("win_rate"), (int, float)):
        raise ValueError("bundle 缺 win_rate")
    if not bundle.get("pairs"):
        raise ValueError("bundle 缺 pairs")

    result: dict[str, Any] = {
        "exp_id": bundle["exp_id"],
        "run_id": bundle["run_id"],
        "hypothesis": bundle["hypothesis"],
        "hypothesis_key": hypothesis_key(bundle["hypothesis"]),
        "dry_run": dry_run,
    }

    negative_path = Path(negative_path)
    negative_index = (
        json.loads(negative_path.read_text(encoding="utf-8"))
        if negative_path.is_file()
        else {"version": 1, "entries": []}
    )
    blocked_by = find_blocking_entry(negative_index, bundle["hypothesis"])
    if blocked_by:
        result.update(
            {
                "stage": "precheck",
                "blocked": True,
                "blocked_by": blocked_by.get("exp_id"),
                "reasons": [
                    f"该假设已有 negative 结论（{blocked_by.get('exp_id')}），禁止重复实验"
                ],
            }
        )
        return result

    verdict = admission_verdict(
        candidate=bundle["candidate"],
        baseline=bundle["baseline"],
        win_rate=bundle["win_rate"],
        pairs=bundle["pairs"],
        n_trials=bundle.get("n_trials", 1),
        cost_delta=bundle.get("cost_delta", 0.0),
        cost_tolerance=bundle.get("cost_tolerance", 0.0),
        min_improvement=bundle.get("min_improvement", DEFAULT_MIN_IMPROVEMENT),
        alpha=bundle.get("alpha", DEFAULT_ALPHA),
        higher_is_better=bundle.get("higher_is_better", False),
    )

    gate_verdict = bundle.get("gate_verdict")
    gate_detail = None
    if gate_eval_id:
        gate_module = gate_module or _load_local("db64_gate45", "pipeline/gate45.py")
        gate_result = gate_module.run_gate(
            gate_eval_id,
            runner=gate_runner,
            wait=bool(bundle.get("gate_wait")),
            timeout=int(bundle.get("gate_timeout", 60)),
        )
        gate_verdict = gate_result["verdict"]
        gate_detail = {
            "eval_id": gate_result["eval_id"],
            "exit_code": gate_result["exit_code"],
            "conflict": gate_result["conflict"],
        }

    entry = {
        "exp_id": bundle["exp_id"],
        "run_id": bundle["run_id"],
        "hypothesis": bundle["hypothesis"],
        "hypothesis_key": result["hypothesis_key"],
        "change_type": bundle["change_type"],
        "change_diff_ref": bundle.get("change_diff_ref", "unknown"),
        "verdict": verdict["verdict"],
        "gate_verdict": gate_verdict or "not_run",
        "delta_metrics": {
            "candidate": bundle["candidate"],
            "baseline": bundle["baseline"],
            "improvement": verdict["improvement"],
            "win_rate": verdict["win_rate"],
            "p_adjusted": verdict["p_adjusted"],
            "n_trials": verdict["n_trials"],
        },
        "conclusion": _conclusion_of(verdict["verdict"]),
        "reusable_note": bundle.get("reusable_note", "；".join(verdict["reasons"])),
    }

    registry_module = registry_module or _load_local("db64_registry", "pipeline/registry.py")
    registry_path = Path(registry_path)
    registry = registry_module.load_registry(registry_path)

    registered = False
    if verdict["verdict"] == "PASS" and gate_verdict in (None, "PASS"):
        registry_module.register_model(
            registry,
            bundle["model_id"],
            manifest_path=bundle["manifest_path"],
            domain=bundle["domain"],
            tier=bundle["tier"],
            promotion_state="candidate",
        )
        registered = True
    elif gate_verdict and gate_verdict != "PASS":
        entry["reusable_note"] += f"；45 gate={gate_verdict} 否决晋升"

    result.update(
        {
            "stage": "verdict",
            "blocked": False,
            "admission": verdict,
            "conclusion": entry["conclusion"],
            "registered": registered,
            "gate_verdict": gate_verdict or "not_run",
            "gate_detail": gate_detail,
        }
    )

    if dry_run:
        result["wrote"] = False
        return result

    append_ledger(ledger_path, entry)
    recorded = record_negative(negative_index, entry)
    if recorded:
        negative_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = negative_path.with_suffix(negative_path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(negative_index, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(temporary, negative_path)
    if registered:
        registry_module.save_registry(registry_path, registry)

    result["wrote"] = True
    result["negative_indexed"] = recorded
    return result
