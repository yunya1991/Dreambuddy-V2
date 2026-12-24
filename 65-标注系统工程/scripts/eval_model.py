"""65 标注系统 · 模型评测脚本（SPEC I-08）。

口径（详见 docs/EVAL-65-模型评测协议.md）：
- 评测对象是**模型**，与标注一致性（α/κ）分离：α 管数据质量，F1/MAE 管模型性能；
- held-out 只允许 I-05 embargo 之后的 ``split=test`` 且已进 gold 的样本；
- 基线（DeepSeek 零样本）与候选（微调 4B）必须用**同一 prompt 模板**、同一 gold 快照；
- 预测文件缺失的样本计 missing 并降 coverage，**不静默丢弃**；
- 全部指标纯标准库实现，可复算；bootstrap 固定随机种子。

用法：
    # 1) 生成基线预测（需要 DEEPSEEK_API_KEY，缺失则退出码 2，绝不伪造）
    python3 scripts/eval_model.py predict --gold runtime/gold.jsonl --out pred-base.jsonl
    # 2) 对照评测（基线 vs 微调）
    python3 scripts/eval_model.py eval --gold runtime/gold.jsonl \
        --baseline pred-base.jsonl --candidate pred-ft.jsonl --out runtime/eval/report.json
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable

LABEL_NAMES: tuple[str, ...] = ("event_type", "direction", "importance")
ORDINAL_LABELS: frozenset[str] = frozenset({"importance"})
DIRECTION_ORDER: tuple[str, ...] = ("positive", "neutral", "negative")

DEFAULT_SCHEMA = (
    Path(__file__).resolve().parents[2]
    / "64-模型训练体系"
    / "registry"
    / "label_schema_active.json"
)
DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"


# ---------------------------------------------------------------- 数据加载


def load_jsonl(path: str | Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def write_jsonl(path: str | Path, rows: Iterable[dict[str, Any]]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def index_by_task(records: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    table: dict[str, dict[str, Any]] = {}
    for record in records:
        task_id = str(record.get("task_id") or "")
        if task_id:
            table[task_id] = record
    return table


def _labels(record: dict[str, Any]) -> dict[str, Any]:
    value = record.get("labels")
    return value if isinstance(value, dict) else {}


# ---------------------------------------------------------------- 指标（纯函数）


def classification_metrics(
    pairs: list[tuple[str, str]], ordered: tuple[str, ...] | None = None
) -> dict[str, Any]:
    """单标签多类指标：per-class P/R/F1 + macro/micro F1 + accuracy + 混淆矩阵。"""
    total = len(pairs)
    if total == 0:
        return {"n": 0}

    labels = list(ordered) if ordered else sorted({g for g, _ in pairs} | {p for _, p in pairs})
    confusion = {gold: dict.fromkeys(labels, 0) for gold in labels}
    for gold, pred in pairs:
        if gold in confusion and pred in confusion[gold]:
            confusion[gold][pred] += 1

    per_class: dict[str, dict[str, float]] = {}
    for name in labels:
        true_positive = sum(1 for g, p in pairs if g == name and p == name)
        false_negative = sum(1 for g, p in pairs if g == name and p != name)
        false_positive = sum(1 for g, p in pairs if g != name and p == name)
        precision = (
            true_positive / (true_positive + false_positive)
            if true_positive + false_positive
            else 0.0
        )
        recall = (
            true_positive / (true_positive + false_negative)
            if true_positive + false_negative
            else 0.0
        )
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        per_class[name] = {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "support": true_positive + false_negative,
        }

    scored = [name for name in labels if per_class[name]["support"] > 0]
    macro_f1 = sum(per_class[name]["f1"] for name in scored) / len(scored) if scored else 0.0
    accuracy = sum(1 for g, p in pairs if g == p) / total

    return {
        "n": total,
        "accuracy": round(accuracy, 4),
        "macro_f1": round(macro_f1, 4),
        "micro_f1": round(accuracy, 4),
        "per_class": per_class,
        "confusion": confusion,
    }


def ordinal_metrics(pairs: list[tuple[str, str]]) -> dict[str, Any]:
    """有序标签：MAE（主指标）+ 完全命中率；非数值预测计入 invalid 并从 MAE 剔除。"""
    values: list[tuple[int, int]] = []
    invalid = 0
    for gold, pred in pairs:
        try:
            values.append((int(float(gold)), int(float(pred))))
        except (TypeError, ValueError):
            invalid += 1
    if not values:
        return {"n": 0, "invalid": invalid}
    mae = sum(abs(g - p) for g, p in values) / len(values)
    exact = sum(1 for g, p in values if g == p) / len(values)
    return {
        "n": len(values),
        "invalid": invalid,
        "mae": round(mae, 4),
        "exact_match": round(exact, 4),
    }


def _pairs_for(
    evaluated: list[tuple[str, dict[str, Any]]], pred_index: dict[str, dict[str, Any]], label: str
) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for task_id, gold_record in evaluated:
        gold_value = _labels(gold_record).get(label)
        pred_value = _labels(pred_index[task_id]).get(label)
        if gold_value is None or pred_value is None:
            continue
        pairs.append((str(gold_value), str(pred_value)))
    return pairs


def compute_metrics(
    gold_records: list[dict[str, Any]], pred_records: list[dict[str, Any]]
) -> dict[str, Any]:
    """按 task_id 对齐后计算全量指标；missing/extra 显式统计。"""
    gold_index = index_by_task(gold_records)
    pred_index = index_by_task(pred_records)
    evaluated = [
        (task_id, record) for task_id, record in gold_index.items() if task_id in pred_index
    ]
    missing = sorted(set(gold_index) - set(pred_index))
    extra = sorted(set(pred_index) - set(gold_index))

    result: dict[str, Any] = {
        "n_gold": len(gold_index),
        "n_pred": len(pred_index),
        "n_evaluated": len(evaluated),
        "n_missing": len(missing),
        "n_extra": len(extra),
        "missing_sample": missing[:20],
        "extra_sample": extra[:20],
        "coverage": round(len(evaluated) / len(gold_index), 4) if gold_index else 0.0,
    }
    for label in LABEL_NAMES:
        pairs = _pairs_for(evaluated, pred_index, label)
        if label in ORDINAL_LABELS:
            result[label] = ordinal_metrics(pairs)
        else:
            ordered = DIRECTION_ORDER if label == "direction" else None
            result[label] = classification_metrics(pairs, ordered)
    return result


def bootstrap_ci(
    pairs: list[tuple[str, str]],
    metric_fn: Callable[[list[tuple[str, str]]], float | None],
    iterations: int = 1000,
    seed: int = 42,
) -> dict[str, float] | None:
    """bootstrap 95% 置信区间；固定种子保证可复算。样本 <2 时返回 None。"""
    if len(pairs) < 2 or iterations <= 0:
        return None
    rng = random.Random(seed)
    values: list[float] = []
    for _ in range(iterations):
        sample = [pairs[rng.randrange(len(pairs))] for _ in range(len(pairs))]
        value = metric_fn(sample)
        if value is not None:
            values.append(value)
    if not values:
        return None
    values.sort()
    low = values[int(round(0.025 * (len(values) - 1)))]
    high = values[int(round(0.975 * (len(values) - 1)))]
    return {"low": round(low, 4), "high": round(high, 4), "iterations": len(values)}


# ---------------------------------------------------------------- 对照表


def _metric_rows(metrics: dict[str, Any]) -> dict[str, float | None]:
    event_type = metrics.get("event_type") or {}
    importance = metrics.get("importance") or {}
    direction = metrics.get("direction") or {}
    return {
        "event_type macro_f1": event_type.get("macro_f1"),
        "event_type micro_f1": event_type.get("micro_f1"),
        "importance MAE": importance.get("mae"),
        "importance exact": importance.get("exact_match"),
        "direction accuracy": direction.get("accuracy"),
        "coverage": metrics.get("coverage"),
    }


def compare(
    baseline: dict[str, Any], candidate: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """生成并排对照行；Δ = 候选 − 基线（MAE 越低越好，不翻转符号，由报告注明）。"""
    base_rows = _metric_rows(baseline)
    candidate_rows = _metric_rows(candidate) if candidate else {}
    rows: list[dict[str, Any]] = []
    for name, base_value in base_rows.items():
        cand_value = candidate_rows.get(name)
        delta = None
        if base_value is not None and cand_value is not None:
            delta = round(float(cand_value) - float(base_value), 4)
        rows.append(
            {"metric": name, "baseline": base_value, "candidate": cand_value, "delta": delta}
        )
    return rows


def render_table(rows: list[dict[str, Any]], candidate_label: str = "候选") -> str:
    header = f"{'指标':<26}{'基线':>12}{candidate_label:>14}{'Δ':>10}"
    lines = [header, "-" * len(header)]
    for row in rows:
        base = "—" if row["baseline"] is None else f"{float(row['baseline']):.3f}"
        cand = "—" if row["candidate"] is None else f"{float(row['candidate']):.3f}"
        delta = "—" if row["delta"] is None else f"{float(row['delta']):+.3f}"
        lines.append(f"{row['metric']:<26}{base:>12}{cand:>14}{delta:>10}")
    return "\n".join(lines)


# ---------------------------------------------------------------- prompt 与推理


def load_schema(path: str | Path = DEFAULT_SCHEMA) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def build_prompt(record: dict[str, Any], schema: dict[str, Any]) -> str:
    """同一模板供基线与候选共用。**只放 title/text，禁止放 objective_hint**（防泄漏）。"""
    spec_lines = []
    for label in schema.get("labels", []):
        values = " | ".join(str(value) for value in label.get("values", []))
        spec_lines.append(f"- {label['name']}（{label.get('metric', 'nominal')}）：{values}")
    return (
        "你是金融事件标注员。阅读事件后输出结构化判断，必须为每个标签给出理由。\n\n"
        f"标签定义：\n{chr(10).join(spec_lines)}\n\n"
        f"事件：{record.get('text') or record.get('title') or ''}\n\n"
        "只输出一个 JSON 对象，格式：\n"
        '{"labels": {"event_type": "...", "direction": "...", "importance": "1-5"},'
        ' "rationale": {"event_type": "...", "direction": "...", "importance": "..."}}'
    )


def parse_response(text: str) -> dict[str, Any]:
    """从模型响应提取 JSON；容忍 ```json 围栏与前后废话。"""
    cleaned = text.strip()
    cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("响应中未找到 JSON 对象")
    payload = json.loads(cleaned[start : end + 1])
    labels = payload.get("labels") or {}
    if not isinstance(labels, dict):
        raise ValueError("labels 必须是对象")
    return {
        "labels": {str(key): str(value) for key, value in labels.items()},
        "rationale": payload.get("rationale") or {},
    }


def call_deepseek(prompt: str, base_url: str, model: str, api_key: str) -> str:
    payload = json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
            "response_format": {"type": "json_object"},
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/chat/completions",
        data=payload,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310 - 固定 https 端点
        body = json.loads(response.read().decode("utf-8"))
    return body["choices"][0]["message"]["content"]


def predict(
    records: list[dict[str, Any]],
    schema: dict[str, Any],
    generate: Callable[[str], str],
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """逐条预测，失败单条记 error 不中断整批（否则一次超时就丢掉全部结果）。"""
    outputs: list[dict[str, Any]] = []
    for record in records[: limit if limit else len(records)]:
        prompt = build_prompt(record, schema)
        row: dict[str, Any] = {"task_id": record.get("task_id"), "labels": {}}
        try:
            row.update(parse_response(generate(prompt)))
        except (ValueError, KeyError, json.JSONDecodeError) as error:
            row["error"] = str(error)[:200]
        outputs.append(row)
    return outputs


def run_predict(args: argparse.Namespace) -> int:
    schema = load_schema(args.schema)
    gold = load_jsonl(args.gold)
    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        print("缺少 DEEPSEEK_API_KEY：拒绝生成基线预测（不伪造数据）", file=sys.stderr)
        return 2
    base_url = os.environ.get("DEEPSEEK_BASE_URL", DEFAULT_BASE_URL)

    def generate(prompt: str) -> str:
        return call_deepseek(prompt, base_url, args.model, api_key)

    rows = predict(gold, schema, generate, args.limit)
    write_jsonl(args.out, rows)
    failed = sum(1 for row in rows if row.get("error"))
    print(f"已写入 {len(rows)} 条预测 → {args.out}（失败 {failed} 条）")
    return 0


def run_eval(args: argparse.Namespace) -> int:
    gold = load_jsonl(args.gold)
    baseline = compute_metrics(gold, load_jsonl(args.baseline))
    candidate = compute_metrics(gold, load_jsonl(args.candidate)) if args.candidate else None
    rows = compare(baseline, candidate)
    label = args.candidate_label if candidate else "候选"
    print(render_table(rows, label))

    report: dict[str, Any] = {
        "gold": str(args.gold),
        "baseline": {"file": str(args.baseline), "metrics": baseline},
        "candidate": ({"file": str(args.candidate), "metrics": candidate} if candidate else None),
        "table": rows,
        "note": "MAE 越低越好；Δ = 候选 − 基线，故 MAE 的 Δ 为负才是改善。",
    }
    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"报告已写入 {target}")
    failure = baseline.get("coverage", 0) < 0.95
    return 0 if not failure else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="65 模型评测（SPEC I-08）")
    sub = parser.add_subparsers(dest="command", required=True)

    predict_parser = sub.add_parser("predict", help="调用 DeepSeek 生成基线预测")
    predict_parser.add_argument("--gold", required=True)
    predict_parser.add_argument("--out", required=True)
    predict_parser.add_argument("--schema", default=str(DEFAULT_SCHEMA))
    predict_parser.add_argument("--model", default=DEFAULT_MODEL)
    predict_parser.add_argument("--limit", type=int, default=None)
    predict_parser.set_defaults(func=run_predict)

    eval_parser = sub.add_parser("eval", help="基线 vs 候选 对照评测")
    eval_parser.add_argument("--gold", required=True)
    eval_parser.add_argument("--baseline", required=True)
    eval_parser.add_argument("--candidate", default=None)
    eval_parser.add_argument("--candidate-label", default="候选")
    eval_parser.add_argument("--out", default=None)
    eval_parser.set_defaults(func=run_eval)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
