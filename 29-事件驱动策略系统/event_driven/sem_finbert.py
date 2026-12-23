"""sem_finbert — 中文金融语气模型 → 逐资产方向（SPEC-29 §7.9 Step 1）。

分工（两层，缺一不可）：

1. **语气层**：`yiyanghkust/finbert-tone-chinese`（本机已下载，390MB）对标题输出
   ``Positive/Negative/Neutral`` 与概率。它只判**文本语气**，不判资产方向。
2. **暴露层**：``EXPOSURE`` 把语气映射为各 bucket 的方向——风险资产直连、避险资产
   反转、报价方向有歧义的 ``fx`` 弃权。宏观事件（FOMC/CPI/NFP）另加一条先验：
   语气正（"CPI 上涨"）对风险资产实为利空，故 ``variant="macro_invert"`` 反转。

本模块**不训练**、不写 ``gate``、不改 R2 结论：只产出方向与指标，供 SPEC §7.9 的
4 窗 test 段评估使用（死区/train-only 阈值/事件级 t 全部复用既有实现）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from .m1_model import EMBARGO_DAYS, event_level_split
from .r2_semantic import _signed_stats, build_label_rows, dead_zone_thresholds
from .three_ring import _auc, _window_fractions, _window_slices

__all__ = [
    "EXPOSURE",
    "MACRO_EVENT_TYPES",
    "MODEL_ID",
    "direction_from_tone",
    "evaluate",
    "evaluate_directions",
    "load_model",
    "score_titles",
]

BASE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_SAMPLES = BASE_DIR / "ml_data" / "experiments" / "event_samples_1400d_ev_micro.jsonl"
DEFAULT_OUT = BASE_DIR / "config" / "r2_finbert.json"
MODEL_ID = "yiyanghkust/finbert-tone-chinese"

# bucket → 语气到方向的映射：+1 直连、−1 反转、0 弃权（报价方向歧义，不猜）
EXPOSURE: dict[str, int] = {
    "crypto_l1l2": 1,
    "crypto_l3l4": 1,
    "us_index": 1,
    "us_etf": 1,
    "us_stock": 1,
    "industrial_metal": 1,
    "energy": 1,
    "precious_metal": -1,
    "us_treasury": -1,
    "fx": 0,
}

# 宏观数据类事件：语气正 = 数据"更强" = 风险资产利空（先验，非拟合）
MACRO_EVENT_TYPES: tuple[str, ...] = ("fomc", "cpi", "nfp", "pce", "ppi", "gdp", "retail_sales")

_TONE_SIGN = {"Positive": 1, "Negative": -1, "Neutral": 0}


def direction_from_tone(
    label: str,
    probability: float,
    bucket: str,
    event_type: str | None,
    *,
    variant: str = "direct",
) -> tuple[int, float]:
    """语气 → 该 bucket 的方向与置信度；弃权返回 ``(0, 0.0)``。

    ``variant="direct"``：语气正 → 方向正（风险资产），避险资产按 ``EXPOSURE`` 反转。
    ``variant="macro_invert"``：宏观数据类事件再乘 −1（"CPI 上涨"对风险资产利空）。
    """
    exposure = EXPOSURE.get(str(bucket or ""), 0)
    if exposure == 0:
        return 0, 0.0
    sign = _TONE_SIGN.get(str(label or ""), 0)
    if sign == 0:
        return 0, 0.0
    multiplier = exposure
    if variant == "macro_invert" and str(event_type or "").lower() in MACRO_EVENT_TYPES:
        multiplier = -multiplier
    return (sign * multiplier, float(probability))


def load_model(model_id: str = MODEL_ID) -> tuple[Any, Any, str]:
    """加载本地权重（``local_files_only``，不联网），优先 MPS。"""
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(model_id, local_files_only=True)
    model = AutoModelForSequenceClassification.from_pretrained(model_id, local_files_only=True)
    model.eval()
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    model.to(device)
    return tokenizer, model, device


def score_titles(
    texts: Sequence[str],
    *,
    model_id: str = MODEL_ID,
    batch_size: int = 32,
    max_length: int = 128,
) -> list[dict[str, Any]]:
    """批量打分：返回 ``{label, probability, probs{Positive,Negative,Neutral}}``。"""
    import torch

    tokenizer, model, device = load_model(model_id)
    labels = dict(model.config.id2label or {})
    out: list[dict[str, Any]] = []
    with torch.no_grad():
        for start in range(0, len(texts), batch_size):
            batch = [str(text or "") for text in texts[start : start + batch_size]]
            encoded = tokenizer(
                batch, return_tensors="pt", padding=True, truncation=True, max_length=max_length
            ).to(device)
            probabilities = torch.softmax(model(**encoded).logits, dim=-1).cpu()
            for row in probabilities:
                mapping = {labels[index]: round(float(row[index]), 6) for index in range(len(row))}
                top = max(mapping, key=mapping.get)
                out.append({"label": top, "probability": mapping[top], "probs": mapping})
    return out


def _tone_cache(
    rows: Iterable[Mapping[str, Any]], titles: Mapping[str, tuple[str, float]] | None
) -> Callable[[Mapping[str, Any]], tuple[str, float]]:
    """标题 → (label, probability)；``titles`` 注入时直接查表（测试用，不载模型）。"""
    if titles is not None:
        return lambda row: titles.get(str(row.get("title") or ""), ("Neutral", 0.0))
    unique = sorted({str(row.get("title") or "") for row in rows})
    scored = score_titles(unique)
    mapping = {
        text: (item["label"], item["probability"])
        for text, item in zip(unique, scored, strict=False)
    }
    return lambda row: mapping.get(str(row.get("title") or ""), ("Neutral", 0.0))


def evaluate_directions(
    rows: Sequence[Mapping[str, Any]],
    direction_of: Callable[[Mapping[str, Any]], tuple[int, float]],
    *,
    close_cost: float = 0.001,
) -> dict[str, Any]:
    """通用：``direction_of(row) -> (direction ∈ {-1,0,+1}, confidence)``，其余口径固定。

    死区、train-only 阈值、多数基线、事件级 t、AUC 全部与 R2/SemFinBERT 共用一套，
    保证不同语义来源（语气 / LLM 立场）之间可直接横向比较。
    """
    source = list(rows)
    by_window: list[dict[str, Any]] = []
    for window in _window_slices(source, _window_fractions(4)):
        split = event_level_split(window["rows"], embargo_days=EMBARGO_DAYS)
        train_rows, test_rows = list(split["train"]), list(split["test"])
        thresholds = dead_zone_thresholds(train_rows)
        labeled_train = build_label_rows(train_rows, thresholds)
        labeled_test = build_label_rows(test_rows, thresholds)
        majority: dict[str, list[int]] = {}
        for row in labeled_train:
            if int(row["y"]) == 0:
                continue
            pair = majority.setdefault(str(row["bucket"]), [0, 0])
            pair[0 if int(row["y"]) > 0 else 1] += 1
        majority_sign = {
            key: (1 if value[0] >= value[1] else -1) for key, value in majority.items()
        }

        hits = base_hits = counted = 0
        probabilities: list[float] = []
        labels: list[int] = []
        pairs: list[tuple[str, float]] = []
        for row in labeled_test:
            y = int(row["y"])
            if y == 0 or row.get("ret") is None:
                continue
            counted += 1
            direction, confidence = direction_of(row)
            if direction == 0:
                continue
            hits += 1 if direction * y > 0 else 0
            probabilities.append(float(confidence) * direction)
            labels.append(1 if y > 0 else 0)
            pairs.append((str(row["event_id"]), direction * float(row["ret"])))
            base_sign = majority_sign.get(str(row["bucket"]), 1)
            base_hits += 1 if base_sign * y > 0 else 0
        coverage = len(pairs) / counted if counted else 0.0
        accuracy = hits / len(pairs) if pairs else None
        baseline = base_hits / len(pairs) if pairs else None
        by_window.append(
            {
                "window": window["window"],
                "n_test": counted,
                "n_directional": len(pairs),
                "coverage": round(coverage, 6),
                "accuracy": None if accuracy is None else round(accuracy, 6),
                "baseline_same_rows": None if baseline is None else round(baseline, 6),
                "auc": _auc(probabilities, labels),
                "signed": _signed_stats(pairs, close_cost),
            }
        )
    usable = [row for row in by_window if row["accuracy"] is not None]
    if not usable:
        return {"trained": False, "by_window": by_window}
    accuracies = [float(row["accuracy"]) for row in usable]
    baselines = [float(row["baseline_same_rows"]) for row in usable]
    aucs = [float(row["auc"]) for row in usable if row["auc"]]
    nets = [
        float(row["signed"]["net_bps"]) for row in usable if row["signed"]["net_bps"] is not None
    ]
    t_values = [
        float(row["signed"]["t_net"]) for row in usable if row["signed"]["t_net"] is not None
    ]
    mean_acc = sum(accuracies) / len(accuracies)
    mean_base = sum(baselines) / len(baselines)
    mean_auc = sum(aucs) / len(aucs) if aucs else None
    mean_net = sum(nets) / len(nets) if nets else None
    mean_t = sum(t_values) / len(t_values) if t_values else None
    delta = (mean_acc - mean_base) * 100.0
    windows_positive = sum(
        1 for row in usable if float(row["accuracy"]) > float(row["baseline_same_rows"])
    )
    promising = bool(
        delta >= 1.5
        and mean_auc is not None
        and mean_auc >= 0.53
        and windows_positive >= 3
        and mean_t is not None
        and mean_t > 1.5
    )
    return {
        "trained": True,
        "by_window": by_window,
        "summary": {
            "mean_accuracy": round(mean_acc, 6),
            "mean_baseline": round(mean_base, 6),
            "delta_pp": round(delta, 4),
            "mean_auc": None if mean_auc is None else round(mean_auc, 4),
            "mean_net_bps": None if mean_net is None else round(mean_net, 4),
            "mean_t_net": None if mean_t is None else round(mean_t, 4),
            "windows_positive": windows_positive,
            "n_windows": len(usable),
            "mean_coverage": round(sum(float(row["coverage"]) for row in usable) / len(usable), 6),
            "promising": promising,
        },
    }


def evaluate(
    rows: Sequence[Mapping[str, Any]],
    *,
    variant: str = "direct",
    titles: Mapping[str, tuple[str, float]] | None = None,
    close_cost: float = 0.001,
) -> dict[str, Any]:
    """语气 → 方向的两条先验变体评估（直连 / 宏观反转）。"""
    source = list(rows)
    tone_of = _tone_cache(source, titles)

    def direction_of(row: Mapping[str, Any]) -> tuple[int, float]:
        label, probability = tone_of(row)
        return direction_from_tone(
            label, probability, str(row["bucket"]), row.get("event_type"), variant=variant
        )

    result = evaluate_directions(source, direction_of, close_cost=close_cost)
    result["variant"] = variant
    return result
