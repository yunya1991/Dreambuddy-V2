"""65 · LLM 校准实验 CLI（sample / label / report）。

用法：
    # 1) 分层抽 100 条并冻结（可选同时建标注任务，供人工标基准）
    python3 scripts/calibrate.py sample --n 100 --make-db

    # 2) 千问 loop（本地 MLX）标注这 100 条
    python3 scripts/calibrate.py label

    # 3) 人工标完后导出 gold，再比对
    python3 scripts/annotate.py export --db runtime/calibration/calib.db --out runtime/calibration/human
    python3 scripts/calibrate.py report --human runtime/calibration/human/gold-news_event_v1-*.jsonl

判据（写入报告）：event_type 一致率 ≥95% 且 direction ≥85% → 可走「LLM 预标 + 人工确认」；
否则 LLM 只做 event_type 预填或完全退回人工。
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "core"
CALIB = ROOT / "runtime" / "calibration"

#: 空话词：命中即说明推理链没落到可复核的中间变量上
CLICHES = (
    "市场情绪",
    "影响较大",
    "不确定性较大",
    "值得关注",
    "具有一定影响",
    "整体利好",
    "整体利空",
)
#: 因果/传导词：推理链的「中间变量」必须落到具体机制
CAUSAL_WORDS = (
    "导致",
    "传导",
    "推高",
    "压低",
    "抬升",
    "下行",
    "上行",
    "收紧",
    "宽松",
    "折现",
    "贴现",
    "流动性",
    "利率",
)


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def _reasoning_quality(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """推理链质量体检：这段文本要拿去蒸馏学生模型，空话等于噪声。"""
    need = 0
    lens: list[float] = []
    seg_ok = 0
    cliche = 0
    missing: list[str] = []
    have = 0
    for row in rows:
        text = str(row.get("reasoning") or "").strip()
        has_impact = (row.get("impact") or {}).get("has_impact")
        if has_impact:
            need += 1
            if not text:
                missing.append(str(row.get("task_id")))
                continue
        if not text:
            continue
        have += 1
        lens.append(float(len(text)))
        arrows = text.count("→")
        clauses = len([part for part in re.split(r"[，。；、]", text) if part.strip()])
        causal = sum(1 for word in CAUSAL_WORDS if word in text)
        if arrows >= 2 or (clauses >= 3 and causal >= 1):
            seg_ok += 1
        if any(word in text for word in CLICHES):
            cliche += 1
    return {
        "n": have,
        "required": need,
        "missing": len(missing),
        "missing_ids": missing[:10],
        "mean_len": round(_mean(lens), 1),
        "four_segment_rate": round(seg_ok / have, 4) if have else 0.0,
        "cliche_rate": round(cliche / have, 4) if have else 0.0,
    }


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, CORE / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


sampler = _load("cal_sampler", "sampler.py")
guard = _load("cal_guard", "schema_guard.py")
store_m = _load("cal_store", "store.py")
llm_labeler = _load("cal_llm", "llm_labeler.py")
agree = _load("cal_agree", "agree.py")
cross_asset = _load("cal_cross", "cross_asset.py")
target_mod = _load("cal_target", "target.py")
claims_mod = _load("cal_claims", "claims.py")


def _sha256_rows(rows: list[dict[str, Any]]) -> str:
    canonical = json.dumps(
        [{"task_id": r["task_id"], "text": r["text"]} for r in rows],
        ensure_ascii=False,
        sort_keys=True,
    )
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8"
    )


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def cmd_sample(args) -> int:
    """分层抽样：按 event_type_hint 比例分配，组内按时间等距取，结果确定性可复算。"""
    groups: dict[str, list[Any]] = defaultdict(list)
    for event in sampler.aggregate(p_mag_path=None):
        hint = str(getattr(event, "event_type", "") or "unknown")
        groups[hint].append(event)
    total = sum(len(items) for items in groups.values())
    if total == 0:
        print("[sample] 事件池为空", file=sys.stderr)
        return 2

    targets = {name: args.n * len(items) / total for name, items in groups.items()}
    quota = {name: int(value) for name, value in targets.items()}
    remainder = args.n - sum(quota.values())
    for name in sorted(targets, key=lambda key: targets[key] - quota[key], reverse=True)[
        :remainder
    ]:
        quota[name] += 1

    picked: list[dict[str, Any]] = []
    for name in sorted(groups):
        items = sorted(groups[name], key=lambda event: str(event.ts))
        want = min(quota[name], len(items))
        if want <= 0:
            continue
        step = len(items) / want
        for index in range(want):
            event = items[min(int(index * step), len(items) - 1)]
            picked.append(
                {
                    "task_id": f"CAL-{len(picked) + 1:04d}",
                    "text": str(event.title),
                    # 事件真实发布时间：只用于跨资产窗口对齐（盘前/盘中→当日，盘后→次日），
                    # 不进 prompt；冻结 hash 只覆盖 task_id+text，所以加它不影响指纹。
                    "ts": str(event.ts),
                    # 校验元数据：只给 verify 用，**不会**进入 prompt / assistant
                    "forward_return_24h": getattr(event, "forward_return_24h", None),
                    "p_mag_oof": getattr(event, "p_mag_oof", None),
                    "context": {"as_of": str(event.ts)[:10], "event_type_group": name},
                }
            )

    picked = sorted(picked, key=lambda row: row["task_id"])
    digest = _sha256_rows(picked)
    out = Path(args.out)
    _write_jsonl(out, picked)
    print(f"[sample] {len(picked)} 条 → {out}")
    print(f"[sample] 冻结 {digest}")
    print(f"[sample] 分层: { {name: quota[name] for name in sorted(quota)} }")

    if args.make_db:
        schema, _ = guard.load_label_schema()
        db = Path(args.db)
        db.parent.mkdir(parents=True, exist_ok=True)
        store = store_m.Store(str(db))
        for row in picked:
            store.create_task(
                {
                    "task_id": row["task_id"],
                    "schema_id": schema["schema_id"],
                    "schema_version": schema["schema_version"],
                    "item": {
                        "item_id": row["task_id"],
                        "source": "calibration",
                        "text": row["text"],
                        "context": {
                            **row["context"],
                            "split": "train",
                            "frame_id": "calibration",
                        },
                        "_calibration_hash": digest,
                    },
                    "assignments": ["A", "B"],
                    "blind": True,
                    "status": "pending",
                    "created_at": "2026-12-25T00:00:00+08:00",
                }
            )
        store.close()
        print(f"[sample] 已建标注任务 {len(picked)} 条 → {db}")
        print(f"[sample] 人工标注: python3 scripts/annotate.py serve --db {db}")
    return 0


def cmd_label(args) -> int:
    rows = _read_jsonl(Path(args.input))
    out = Path(args.out)

    # 断点续跑：网页千问约 4 分钟/条，长任务必然中断；已完成（含逐条落盘）的 task_id 直接跳过
    done_ids: set[str] = set()
    if out.exists():
        for line in out.read_text(encoding="utf-8").splitlines():
            try:
                done_ids.add(str(json.loads(line).get("task_id")))
            except (ValueError, AttributeError):
                continue
    pending = [row for row in rows if str(row.get("task_id")) not in done_ids]
    if done_ids:
        print(f"[label] 断点续跑：已完成 {len(done_ids)}，本次待跑 {len(pending)}")
    if not pending:
        print("[label] 全部已完成，无需重跑")
        return 0

    backend = getattr(args, "backend", "mlx")
    compact = backend == "web"
    if backend == "web":
        web_mod = _load("cal_web_qwen", "web_qwen.py")
        client = web_mod.WebQwenClient(timeout=args.web_timeout)
        print(
            f"[label] 后端=网页千问（常驻 chat 会话，不重开窗）timeout={args.web_timeout}s"
            "｜精简 prompt（逐字符键入，长度即耗时）"
        )
    else:
        client = llm_labeler.LocalMlxClient()
        print(f"[label] 后端=本地 MLX {llm_labeler.MODEL_ID}")

    total_all = len(rows)

    def progress(done: int, total: int) -> None:
        if done % 5 == 0 or done == total:
            print(f"[label] {len(done_ids) + done}/{total_all}")

    # 标一条回填一条：网页千问 4 分钟/条，攒着最后统一导入会让人工裁决队列长时间空着，
    # 中途中断还会丢回填。入库走 core/prelabel_import，与 `annotate.py import-llm` 同一套校验。
    import_db = getattr(args, "import_db", None)
    import_store = None
    import_row = None
    if import_db:
        guard = _load("cal_guard_import", "schema_guard.py")
        enum_reg = _load("cal_enum_import", "enum_registry.py")
        prelabel_import = _load("cal_prelabel_import", "prelabel_import.py")
        schema, _ = guard.load_label_schema()
        import_store = store_m.Store(str(import_db))

        def import_row(item: dict[str, Any]) -> None:
            record_id, reason = prelabel_import.import_item(
                import_store,
                guard,
                enum_reg,
                schema,
                item,
                today=getattr(args, "today", "20261225"),
                extensions=getattr(args, "extensions", None),
                source_file=str(out),
            )
            if record_id:
                print(f"[label] 已回填 {item.get('task_id')} → {record_id}", flush=True)
            else:
                print(f"[label] 回填跳过 {reason}", file=sys.stderr, flush=True)

    # 逐条追加落盘：中断后已完成的不丢，配合上面的 done_ids 实现续跑
    with out.open("a", encoding="utf-8") as handle:

        def on_row(item: dict[str, Any]) -> None:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
            handle.flush()
            if import_row is not None:
                import_row(item)

        try:
            result = llm_labeler.label_many(
                client, pending, progress=progress, compact=compact, on_row=on_row
            )
        finally:
            if hasattr(client, "close"):
                client.close()
            if import_store is not None:
                import_store.close()

    print(f"[label] ok={result['n_ok']} fail={result['n_fail']} → {out}")
    if result["failures"]:
        fail_path = out.with_suffix(".failures.json")
        fail_path.write_text(
            json.dumps(result["failures"], ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"[label] 失败明细 → {fail_path}")
    return 0 if result["n_fail"] == 0 else 1


def cmd_verify(args) -> int:
    """用真实 24h 收益校验 LLM 的方向判断（不需要人工标注）。

    两个口径必须分开看：
    - 「全量准确率」含 neutral，会被大量 neutral 拉高（|fr| < 阈值 即算对）；
    - 「有向准确率」只看 positive/negative 子集，才是真正的方向判断力；
    - 基线：全猜 positive 的准确率（正样本占比）。LLM 必须显著超过基线才有价值。
    """
    llm_rows = _read_jsonl(Path(args.llm))
    meta = {row["task_id"]: row for row in _read_jsonl(Path(args.sample))}
    aligned = [
        (row, meta[row["task_id"]])
        for row in llm_rows
        if row["task_id"] in meta and meta[row["task_id"]].get("forward_return_24h") is not None
    ]
    if not aligned:
        print("[verify] 无可对齐样本（检查 --sample 与 --llm 的 task_id）", file=sys.stderr)
        return 2

    threshold = args.neutral_threshold
    n = len(aligned)
    # 基线与准确率必须同口径：都用「阈值三分」后的实际类别，否则会把 sign 口径的正样本
    # 占比（fr>0）拿去和阈值口径的准确率比，凭空抬高基线、低估模型。
    actuals = [
        (
            "positive"
            if float(m["forward_return_24h"]) > threshold
            else ("negative" if float(m["forward_return_24h"]) < -threshold else "neutral")
        )
        for _, m in aligned
    ]
    actual_dist = Counter(actuals)
    baseline = actual_dist["positive"] / n

    hit_all = 0
    hit_dir = 0
    n_dir = 0
    confusion: Counter = Counter()
    by_conf: dict[str, list[int]] = {"低(<0.6)": [0, 0], "中(0.6-0.8)": [0, 0], "高(>=0.8)": [0, 0]}
    #: 影响裁决的两组「绝对收益」，用来判断 has_impact 是否真有区分度
    by_impact: dict[str, list[float]] = {"有影响": [], "无影响": []}
    impact_dir: dict[str, list[int]] = {"有影响": [0, 0], "无影响": [0, 0]}
    predicted_dist: Counter = Counter()

    for (row, meta_row), actual in zip(aligned, actuals, strict=True):
        fr = float(meta_row["forward_return_24h"])
        direction = row["labels"]["direction"]
        predicted_dist[direction] += 1
        confusion[(direction, actual)] += 1
        ok = direction == actual
        hit_all += int(ok)
        if direction in {"positive", "negative"}:
            n_dir += 1
            hit_dir += int(ok)
            conf = float((row.get("confidence") or {}).get("direction") or 0.0)
            bucket = "低(<0.6)" if conf < 0.6 else ("中(0.6-0.8)" if conf < 0.8 else "高(>=0.8)")
            by_conf[bucket][0] += int(ok)
            by_conf[bucket][1] += 1
        has_impact = (row.get("impact") or {}).get("has_impact")
        if has_impact is not None:
            key = "有影响" if has_impact else "无影响"
            by_impact[key].append(abs(fr))
            impact_dir[key][0] += int(ok)
            impact_dir[key][1] += 1

    acc_all = hit_all / n
    acc_dir = hit_dir / n_dir if n_dir else 0.0
    # 翻转检验：把 positive↔negative 对调后的准确率。若翻转后显著更高，说明模型把符号读反了；
    # 若翻转后更差，说明微弱信息方向是对的，只是被「偏看多」的策略吃掉。
    flip = {"positive": "negative", "negative": "positive", "neutral": "neutral"}
    hit_flip = sum(count for (pred, actual), count in confusion.items() if flip[pred] == actual)
    acc_flip = hit_flip / n

    print(f"[verify] 样本 {n} 条｜基线(全猜 positive) {baseline:.3f}（阈值 ±{threshold:.3f}）")
    print(f"[verify] 全量准确率 {acc_all:.3f}（{hit_all}/{n}）")
    print(f"[verify] 有向准确率 {acc_dir:.3f}（{hit_dir}/{n_dir}，仅 positive/negative）")
    if n_dir:
        print(f"[verify] 有向提升 {acc_dir - baseline:+.3f} vs 基线")
    print(f"[verify] 翻转检验 {acc_flip:.3f}（翻转后应明显低于原始，否则说明方向读反）")

    print("\n| 类别 | LLM 判定 | 实际 | 偏差 |")
    print("|---|---|---|---|")
    for name in ("positive", "negative", "neutral"):
        p = predicted_dist[name]
        a = actual_dist[name]
        print(f"| {name} | {p} | {a} | {p - a:+d} |")

    print("\n| 置信分箱 | 准确 | 条数 | 准确率 |\n|---|---|---|---|")
    for name, (hit, total) in by_conf.items():
        rate = f"{hit / total:.3f}" if total else "—"
        print(f"| {name} | {hit} | {total} | {rate} |")

    abs_true = by_impact["有影响"]
    abs_false = by_impact["无影响"]
    mean_true, mean_false = _mean(abs_true), _mean(abs_false)
    impact_ratio = (mean_true / mean_false) if mean_false > 1e-9 else 0.0
    print("\n| 影响裁决 | 条数 | 平均绝对收益 | 中位绝对收益 | 方向准确率 |")
    print("|---|---|---|---|---|")
    for name in ("有影响", "无影响"):
        values = by_impact[name]
        hit, total = impact_dir[name]
        rate = f"{hit / total:.3f}" if total else "—"
        print(f"| {name} | {len(values)} | {_mean(values):.4f} | {_median(values):.4f} | {rate} |")

    min_group = 10
    if len(abs_true) < min_group or len(abs_false) < min_group:
        impact_verdict = (
            f"不可判：分组过小（有影响 {len(abs_true)} / 无影响 {len(abs_false)}，各需 ≥{min_group}），"
            "模型几乎不判「无影响」，说明影响门几乎不设防"
        )
    elif impact_ratio >= 1.2:
        impact_verdict = f"有区分度：有影响组波动是无影响组的 {impact_ratio:.2f} 倍（≥1.2）"
    elif impact_ratio >= 1.0:
        impact_verdict = f"弱区分度：比值 {impact_ratio:.2f}（1.0-1.2），仅作提示"
    else:
        impact_verdict = f"无区分度：比值 {impact_ratio:.2f} <1.0，被判「无影响」的事件反而波动更大"
    print(f"[verify] 影响裁决：{impact_verdict}")

    # event_type 无金标时，用事件池自带分层（弱监督，二者可能同源偏差）作最低限度的一致性参考
    pool_pairs = []
    for row, meta_row in aligned:
        hint = str((meta_row.get("context") or {}).get("event_type_group") or "")
        if hint:
            pool_pairs.append((row["labels"]["event_type"], hint))
    et_rate = (
        sum(1 for pred, hint in pool_pairs if pred == hint) / len(pool_pairs) if pool_pairs else 0.0
    )
    print(
        f"[verify] event_type 与事件池分层一致率 {et_rate:.3f}"
        f"（{sum(1 for pred, hint in pool_pairs if pred == hint)}/{len(pool_pairs)}，弱监督，非金标）"
    )

    quality = _reasoning_quality(llm_rows)
    print("\n| 推理链质量 | 条数 | 平均字数 | 四段结构率 | 空话命中率 | 有影响却缺推理 |")
    print("|---|---|---|---|---|---|")
    print(
        f"| 全部 | {quality['n']} | {quality['mean_len']} | "
        f"{quality['four_segment_rate']:.3f} | {quality['cliche_rate']:.3f} | {quality['missing']} |"
    )
    if quality["n"] == 0:
        reasoning_verdict = "不可用：完全没有推理链"
    elif quality["missing"]:
        reasoning_verdict = f"不完整：{quality['missing']} 条判「有影响」却没写推理"
    elif quality["four_segment_rate"] >= 0.8 and quality["cliche_rate"] <= 0.1:
        reasoning_verdict = "可用：四段结构完整、空话少，可作学生模型蒸馏语料（仍需抽检）"
    elif quality["four_segment_rate"] >= 0.6:
        reasoning_verdict = "弱可用：结构尚可但需抽检修正，暂不建议直接蒸馏"
    else:
        reasoning_verdict = "不可用：推理空洞，只能当标签用"
    print(f"[verify] 推理链：{reasoning_verdict}")

    print("\n混淆（LLM 判定 → 实际）:")
    for (pred, actual), count in sorted(confusion.items()):
        if pred != actual:
            print(f"  {pred} → {actual}: {count}")

    if n_dir == 0:
        verdict = "不可用：全部判 neutral，没有方向判断力"
    elif acc_dir - baseline >= 0.05:
        verdict = "有信号：可作为 direction 预标注（仍需人工确认）"
    elif acc_dir - baseline >= 0.03:
        verdict = "弱信号：仅作提示，不建议作为预标注"
    else:
        verdict = "无信号：direction 退回人工"
    print(f"\n[verify] 结论：{verdict}")

    # 真实收益裁决推理链：只有「方向与真实收益一致」的推理才是可蒸馏语料。
    # 方向错的推理写得再顺，蒸馏进去就是把错误依据教给学生模型。
    usable = [
        row
        for (row, _meta), actual in zip(aligned, actuals, strict=True)
        if row["labels"]["direction"] == actual
        and actual != "neutral"
        and str(row.get("reasoning") or "").strip()
    ]
    usable_path = Path(args.out).parent / "llm-usable.jsonl"
    _write_jsonl(usable_path, usable)
    print(
        f"[verify] 可蒸馏语料 {len(usable)}/{n} 条（方向与真实收益一致且有推理链）→ {usable_path}"
    )

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {
                "n": n,
                "neutral_threshold": threshold,
                "baseline_all_positive": round(baseline, 4),
                "acc_all": round(acc_all, 4),
                "acc_directional": round(acc_dir, 4),
                "n_directional": n_dir,
                "lift_vs_baseline": round(acc_dir - baseline, 4),
                "acc_after_flip": round(acc_flip, 4),
                "distribution": {
                    "actual": dict(actual_dist),
                    "predicted": dict(predicted_dist),
                },
                "event_type_vs_pool": {
                    "n": len(pool_pairs),
                    "agree_rate": round(et_rate, 4),
                    "note": "事件池分层为弱监督，非金标",
                },
                "by_confidence": {k: {"hit": v[0], "n": v[1]} for k, v in by_conf.items()},
                "impact": {
                    "n_true": len(abs_true),
                    "n_false": len(abs_false),
                    "mean_abs_return_true": round(mean_true, 6),
                    "mean_abs_return_false": round(mean_false, 6),
                    "median_abs_return_true": round(_median(abs_true), 6),
                    "median_abs_return_false": round(_median(abs_false), 6),
                    "ratio": round(impact_ratio, 4),
                    "direction_acc_true": (
                        round(impact_dir["有影响"][0] / impact_dir["有影响"][1], 4)
                        if impact_dir["有影响"][1]
                        else None
                    ),
                    "direction_acc_false": (
                        round(impact_dir["无影响"][0] / impact_dir["无影响"][1], 4)
                        if impact_dir["无影响"][1]
                        else None
                    ),
                    "verdict": impact_verdict,
                },
                "reasoning_quality": {**quality, "verdict": reasoning_verdict},
                "confusion": {f"{p}->{a}": c for (p, a), c in sorted(confusion.items())},
                "verdict": verdict,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"[verify] 报告 → {out}")
    return 0


def cmd_claims(args) -> int:
    """推理链裁决：千问 loop 写 claims，跨资产只当裁判（不预测）。

    判的不是「方向准不准」，而是「推理链声称的传导是否被市场兑现」；兑现率不过半的
    推理链不进蒸馏语料。显著性用「随机重排 expect」的置换检验，防把噪声当结论。
    """
    prices = cross_asset.load_prices(Path(args.cache))
    llm_rows = _read_jsonl(Path(args.llm))
    meta = {row["task_id"]: row for row in _read_jsonl(Path(args.sample))}

    corpus: list[dict[str, Any]] = []
    verdict_dist: Counter = Counter()
    by_asset: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    by_expect: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    by_category: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    hits = verifiable = 0
    pairs: list[tuple[float, str]] = []

    for row in llm_rows:
        info = meta.get(row["task_id"]) or {}
        claims = row.get("claims") or []
        as_of = str((info.get("context") or {}).get("as_of") or "")
        if not as_of:
            verdict_dist["no_as_of"] += 1
            continue
        if not claims:
            verdict_dist["no_claims"] += 1
            continue
        window = cross_asset.session_window(str(info.get("ts") or as_of))
        returns = cross_asset.forward_returns(prices, as_of)[window]
        result = claims_mod.verify_claims(claims, returns, args.flat_tau)
        verdict_dist[result["verdict"]] += 1
        category = str(row.get("category") or (row.get("labels") or {}).get("category") or "other")
        by_category[category][0] += result["n_hit"]
        by_category[category][1] += result["n_verifiable"]
        for item in result["detail"]:
            if item["hit"] is None:
                continue
            hits += int(item["hit"])
            verifiable += 1
            by_asset[item["asset"]][0] += int(item["hit"])
            by_asset[item["asset"]][1] += 1
            by_expect[item["expect"]][0] += int(item["hit"])
            by_expect[item["expect"]][1] += 1
            pairs.append((float(item["ret"]), item["expect"]))
        corpus.append(
            {
                "task_id": row["task_id"],
                "text": info.get("text"),
                "reasoning": row.get("reasoning"),
                "claims": claims,
                "category": category,
                "target_window": window,
                "claim_verdict": result["verdict"],
                "claim_hit_rate": result["hit_rate"],
                "claim_detail": result["detail"],
                "labels": row.get("labels"),
                # 自行分类标记：True 表示 event_type 不在固定枚举，须人工抽检通过才可进 gold
                "event_type_novel": bool(row.get("event_type_novel")),
                "label_source": "llm_coldstart",
                # 训练用标签：推理链是否被市场兑现（不是方向标签）
                "rationale_verified": result["verdict"],
            }
        )

    rate = hits / verifiable if verifiable else 0.0
    total_claims = sum(len(item["claims"]) for item in corpus)
    print(
        f"[claims] 事件 {len(corpus)}｜断言 {total_claims}"
        f"｜可验证 {verifiable}｜兑现 {hits}｜兑现率 {rate:.4f}"
    )
    print(f"[claims] 裁决分布 {dict(verdict_dist)}")

    if verifiable:
        rng = random.Random(args.seed)
        null: list[float] = []
        options = ("up", "down", "flat")
        for _ in range(args.permutations):
            h = 0
            for ret, _ in pairs:
                expect = rng.choice(options)
                if expect == "up":
                    h += int(ret > args.flat_tau)
                elif expect == "down":
                    h += int(ret < -args.flat_tau)
                else:
                    h += int(abs(ret) <= args.flat_tau)
            null.append(h / len(pairs))
        null.sort()
        p_value = sum(1 for value in null if value >= rate) / len(null)
        print(f"[claims] 置换检验 null 均值 {sum(null) / len(null):.4f}｜p={p_value:.4f}")
    else:
        p_value = None

    print("\n| 期望 | 兑现 | 可验证 | 兑现率 |")
    print("|---|---|---|---|")
    for expect, (hit, total) in sorted(by_expect.items(), key=lambda kv: -kv[1][1]):
        print(f"| {expect} | {hit} | {total} | {hit / total:.4f} |")

    print("\n| 资产 | 兑现 | 可验证 | 兑现率 |")
    print("|---|---|---|---|")
    for asset, (hit, total) in sorted(by_asset.items(), key=lambda kv: -kv[1][1]):
        print(f"| {asset} | {hit} | {total} | {hit / total:.4f} |")

    # 按 L1 大类分组：不同类别的验证口径本就不同，混池平均会互相抵消
    if by_category:
        print("\n| 大类 | 兑现 | 可验证 | 兑现率 |")
        print("|---|---|---|---|")
        for kind, (hit, total) in sorted(by_category.items(), key=lambda kv: -kv[1][1]):
            shown = f"{hit / total:.4f}" if total else "不可算"
            print(f"| {kind} | {hit} | {total} | {shown} |")

    if rate >= 0.6 and (p_value is not None and p_value < 0.05):
        verdict = "推理链可用：兑现率 ≥0.60 且置换检验 p<0.05"
    elif rate >= 0.5:
        verdict = "推理链弱可用：兑现率 ≥0.50 但未过显著性，只作候选语料"
    else:
        verdict = "推理链不可用：兑现率 <0.50，不得进蒸馏语料"
    print(f"\n[claims] 结论：{verdict}")

    out = Path(args.out)
    _write_jsonl(out, corpus)

    # 分门别类归档：按 L1 大类各出一份语料，训练/评测按类分开，不合池平均
    # （宏观看跨资产、地缘看避险、单资产看自身，混池必然互相抵消）
    by_cat_files: dict[str, int] = {}
    for kind in sorted({item.get("category") or "other" for item in corpus}):
        subset = [item for item in corpus if (item.get("category") or "other") == kind]
        _write_jsonl(out.with_name(f"corpus-{kind}.jsonl"), subset)
        by_cat_files[kind] = len(subset)
    if by_cat_files:
        print(f"[claims] 分类归档 → {by_cat_files}")

    # 自行分类抽检清单：模型自建类别的每条都必须人核（用户确认的准入路径）
    novel_rows = [item for item in corpus if item.get("event_type_novel")]
    novel_kinds: Counter = Counter(
        (item.get("labels") or {}).get("event_type") for item in novel_rows
    )
    if novel_rows:
        review = out.with_name("novel-review.jsonl")
        _write_jsonl(review, novel_rows)
        print(f"\n[claims] 自行分类 {len(novel_rows)} 条 → 抽检清单 {review}")
        for kind, count in novel_kinds.most_common():
            print(f"  {kind}: {count}")
    else:
        print("\n[claims] 无自行分类（全部落在固定枚举内）")
    report = out.with_name("claims.json")
    report.write_text(
        json.dumps(
            {
                "n_events": len(corpus),
                "n_claims": total_claims,
                "n_verifiable": verifiable,
                "n_hit": hits,
                "hit_rate": round(rate, 4),
                "permutation_p": round(p_value, 4) if p_value is not None else None,
                "flat_tau": args.flat_tau,
                "verdict_dist": dict(verdict_dist),
                "novel_event_types": dict(novel_kinds),
                "by_expect": {k: {"hit": v[0], "n": v[1]} for k, v in by_expect.items()},
                "by_asset": {k: {"hit": v[0], "n": v[1]} for k, v in by_asset.items()},
                "by_category": {
                    k: {"hit": v[0], "n": v[1], "rate": round(v[0] / v[1], 4) if v[1] else None}
                    for k, v in by_category.items()
                },
                "corpus_files": by_cat_files,
                "verdict": verdict,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"[claims] 语料 → {out}")
    print(f"[claims] 报告 → {report}")
    return 0


def cmd_cross(args) -> int:
    """跨资产校验：宏观事件的方向裁决不只看 crypto，而看资产篮子。

    设计要点（为什么不能只看单资产）：
    - 宏观事件先动利率/美元/股指/黄金，crypto 24h 常被自身叙事淹没；
    - 单资产裁决会把「推理正确但 crypto 没跟上」误判成「推理无用」；
    - 所以主指标是风险资产复合（SPY/QQQ/IWM/HYG/BTC/ETH 等权），并要求
      **T0 与 T1 两个窗口同时成立**才算信号，避免挑窗口。
    """
    cache = Path(args.cache)
    if args.refresh:
        counts = cross_asset.fetch_basket_csv(cache, args.start, args.end)
        missing = [symbol for symbol, count in counts.items() if count == 0]
        print(f"[cross] 拉取 {len(counts) - len(missing)}/{len(counts)} 个标的 → {cache}")
        if missing:
            print(f"[cross] 无数据: {missing}", file=sys.stderr)
    prices = cross_asset.load_prices(cache)

    llm_rows = _read_jsonl(Path(args.llm))
    meta = {row["task_id"]: row for row in _read_jsonl(Path(args.sample))}
    threshold = args.neutral_threshold

    basket = list(cross_asset.BASKET)
    windows = list(cross_asset.WINDOWS)
    ro_hit: dict[str, list[int]] = {window: [0, 0] for window in windows}
    ro_base: dict[str, int] = dict.fromkeys(windows, 0)
    ro_total: dict[str, int] = dict.fromkeys(windows, 0)
    per_asset: dict[str, dict[str, list[int]]] = {
        window: {symbol: [0, 0] for symbol in basket} for window in windows
    }
    # 主口径：按事件真实发布时间选窗口（盘前/盘中→当日 T0，盘后→次日 T1）
    primary_hit: dict[str, list[int]] = {symbol: [0, 0] for symbol in basket}
    primary_hit["risk_on"] = [0, 0]
    primary_hit["macro"] = [0, 0]
    primary_window_count: Counter = Counter()
    both_hit = both_n = 0
    crypto_hit = crypto_n = 0
    disagree = agree_n = 0
    impact_abs: dict[str, list[float]] = {"有影响": [], "无影响": []}
    details: list[dict[str, Any]] = []

    for row in llm_rows:
        meta_row = meta.get(row["task_id"])
        if not meta_row:
            continue
        as_of = str((meta_row.get("context") or {}).get("as_of") or "")
        if not as_of:
            continue
        vector = cross_asset.event_vector(prices, as_of)
        direction = row["labels"]["direction"]
        primary = cross_asset.session_window(str(meta_row.get("ts") or as_of))
        primary_window_count[primary] += 1
        detail: dict[str, Any] = {
            "task_id": row["task_id"],
            "as_of": vector["as_of"],
            "ts": meta_row.get("ts"),
            "primary_window": primary,
            "text": meta_row.get("text"),
            "direction": direction,
            "event_type": row["labels"]["event_type"],
            "reasoning": row.get("reasoning"),
            "crypto_24h": meta_row.get("forward_return_24h"),
            **{k: v for k, v in vector.items() if k != "as_of"},
        }
        details.append(detail)

        if direction in {"positive", "negative"}:
            for composite_name in ("risk_on", "macro"):
                value = vector[f"{composite_name}_{primary}"]
                if value is None:
                    continue
                ok = (float(value) > 0) if direction == "positive" else (float(value) < 0)
                primary_hit[composite_name][0] += int(ok)
                primary_hit[composite_name][1] += 1
            for symbol in basket:
                value = vector[f"{symbol}_{primary}"]
                sign = cross_asset.SIGN_MAP.get(symbol, 1)
                if value is None or sign == 0:
                    continue
                adjusted = sign * float(value)  # 美元等反向资产先归一，再判同向
                hit = (adjusted > 0) if direction == "positive" else (adjusted < 0)
                primary_hit[symbol][0] += int(hit)
                primary_hit[symbol][1] += 1

        for window in windows:
            risk_on = vector[f"risk_on_{window}"]
            if risk_on is None:
                continue
            ro_total[window] += 1
            ro_base[window] += int(risk_on > 0)
            if direction in {"positive", "negative"}:
                ok = (risk_on > 0) if direction == "positive" else (risk_on < 0)
                ro_hit[window][0] += int(ok)
                ro_hit[window][1] += 1
                for symbol in basket:
                    value = vector[f"{symbol}_{window}"]
                    sign = cross_asset.SIGN_MAP.get(symbol, 1)
                    if value is None or sign == 0:
                        continue
                    adjusted = sign * float(value)
                    hit = (adjusted > 0) if direction == "positive" else (adjusted < 0)
                    per_asset[window][symbol][0] += int(hit)
                    per_asset[window][symbol][1] += 1

        if direction in {"positive", "negative"}:
            first = vector["risk_on_T0"]
            second = vector["risk_on_T1"]
            if first is not None and second is not None:
                both_n += 1
                ok0 = (first > 0) if direction == "positive" else (first < 0)
                ok1 = (second > 0) if direction == "positive" else (second < 0)
                both_hit += int(ok0 and ok1)

            crypto = meta_row.get("forward_return_24h")
            if crypto is not None:
                crypto = float(crypto)
                crypto_n += 1
                crypto_hit += int(sign_match(direction, crypto, threshold))
                if vector["risk_on_T1"] is not None and abs(crypto) > threshold:
                    agree_n += 1
                    disagree += int(
                        (crypto > 0) != (float(vector["risk_on_T1"]) > 0)  # type: ignore[arg-type]
                    )

        basket_abs = [
            abs(value)
            for window in windows
            for symbol in basket
            if (value := vector.get(f"{symbol}_{window}")) is not None
        ]
        if basket_abs:
            key = "有影响" if (row.get("impact") or {}).get("has_impact") else "无影响"
            impact_abs[key].append(max(basket_abs))

    if not details:
        print("[cross] 无可对齐样本", file=sys.stderr)
        return 2

    base_rate = {
        window: ro_base[window] / ro_total[window] if ro_total[window] else 0.0
        for window in windows
    }
    print(f"[cross] 样本 {len(details)} 条｜篮子 {len(basket)} 个标的")
    span = (min(detail["as_of"] for detail in details), max(detail["as_of"] for detail in details))
    baseline = cross_asset.unconditional_baseline(prices, span[0], span[1])
    print(
        f"[cross] 主窗口分布 {dict(primary_window_count)}｜无条件基线窗口 {span[0]}→{span[1]}"
        f"（risk_on 上涨日占比 {baseline['risk_on']:.3f}）"
    )

    # τ 标定（P0 只输出，不参与门禁）：neutral 占比必须落在 [0.20, 0.40]，否则三分类会塌。
    target_values = [
        float(detail[f"risk_on_{detail['primary_window']}"])
        for detail in details
        if detail.get(f"risk_on_{detail['primary_window']}") is not None
    ]
    tau = target_mod.calibrate_tau(target_values)
    tau_stats = target_mod.tau_report(target_values, tau)
    print(
        f"[cross] tau={tau:.6f}｜neutral 占比 {tau_stats['neutral']:.3f}"
        f"（约束 [0.20, 0.40]）｜桶 positive {tau_stats['positive']:.3f} / "
        f"negative {tau_stats['negative']:.3f} / n {tau_stats['n']}"
    )

    print("\n| 资产 | 语义 | 主窗口命中 | 条数 | 命中率 | 无条件基线 | 提升 |")
    print("|---|---|---|---|---|---|---|")
    labels = {"risk_on": "风险复合(含加密)", "macro": "宏观复合(股/债/金/美元,含符号归一)"}
    for symbol in ["risk_on", "macro", *basket]:
        hit, total = primary_hit[symbol]
        rate = hit / total if total else 0.0
        label = labels.get(symbol) or cross_asset.BASKET[symbol]
        if total == 0:
            print(f"| {symbol} | {label} | — | 0 | — | — | 不计分（无稳定符号） |")
            continue
        print(
            f"| {symbol} | {label} | {hit} | {total} | {rate:.3f} | "
            f"{baseline.get(symbol, 0.0):.3f} | {rate - baseline.get(symbol, 0.0):+.3f} |"
        )

    print("\n| 稳健性：窗口 | 风险复合命中率 | 基线 | 提升 |")
    print("|---|---|---|---|")
    for window in windows:
        hit, total = ro_hit[window]
        rate = hit / total if total else 0.0
        print(
            f"| {window} | {rate:.3f}({total}) | {base_rate[window]:.3f} | "
            f"{rate - base_rate[window]:+.3f} |"
        )

    print(f"\n[cross] 双窗口同时命中 {both_hit}/{both_n}（严格口径）")
    print(f"[cross] crypto 单资产命中 {crypto_hit}/{crypto_n}（对照）")
    if agree_n:
        print(
            f"[cross] crypto 与风险复合方向分歧 {disagree}/{agree_n}"
            f"（{disagree / agree_n:.1%}，分歧越大越说明单资产裁决不可靠）"
        )

    print("\n| 影响裁决 | 条数 | 篮子最大波动中位数 |")
    print("|---|---|---|")
    for key, values in impact_abs.items():
        median = f"{_median(values):.4f}" if values else "—"
        print(f"| {key} | {len(values)} | {median} |")

    lifts = {
        window: (ro_hit[window][0] / ro_hit[window][1] if ro_hit[window][1] else 0.0)
        - base_rate[window]
        for window in windows
    }
    primary_lift = (
        primary_hit["risk_on"][0] / primary_hit["risk_on"][1] - baseline["risk_on"]
        if primary_hit["risk_on"][1]
        else 0.0
    )
    macro_lift = (
        primary_hit["macro"][0] / primary_hit["macro"][1] - baseline.get("macro", 0.0)
        if primary_hit["macro"][1]
        else 0.0
    )
    best_composite, best_lift = (
        ("macro", macro_lift) if macro_lift >= primary_lift else ("risk_on", primary_lift)
    )
    best = max(
        (
            (symbol, primary_hit[symbol][0] / primary_hit[symbol][1] - baseline.get(symbol, 0.0))
            for symbol in basket
            if primary_hit[symbol][1]
        ),
        key=lambda item: item[1],
        default=("", 0.0),
    )
    crypto_rate = crypto_hit / crypto_n if crypto_n else 0.0
    composite_rate = (
        primary_hit[best_composite][0] / primary_hit[best_composite][1]
        if primary_hit[best_composite][1]
        else 0.0
    )
    if best_lift >= 0.05:
        verdict = (
            f"跨资产有信号：{best_composite} 复合提升 {best_lift:+.3f}（≥+0.05）；"
            f"最强单资产 {best[0]} {best[1]:+.3f}"
        )
    elif best_lift >= 0.03:
        verdict = f"跨资产弱信号：{best_composite} 复合提升 {best_lift:+.3f}（≥+0.03），仅作提示"
    else:
        verdict = (
            f"无跨资产信号：{best_composite} 复合提升 {best_lift:+.3f}；"
            f"最强单资产 {best[0]} {best[1]:+.3f}"
        )
    print(f"\n[cross] 结论：{verdict}")
    print(
        f"[cross] 对照：crypto 单资产 {crypto_rate:.3f} vs {best_composite} 复合 {composite_rate:.3f}"
        f"（{composite_rate - crypto_rate:+.3f}）"
    )

    detail_path = Path(args.out).with_name("cross-detail.jsonl")
    _write_jsonl(detail_path, details)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {
                "n": len(details),
                "basket": cross_asset.BASKET,
                "windows": windows,
                "baseline_window": {
                    "start": span[0],
                    "end": span[1],
                    "unconditional": {key: round(value, 4) for key, value in baseline.items()},
                },
                "tau": tau,
                "tau_report": tau_stats,
                "primary_window": {
                    "distribution": dict(primary_window_count),
                    "lift_risk_on": round(primary_lift, 4),
                    "per_asset": {
                        symbol: {
                            "hit": primary_hit[symbol][0],
                            "n": primary_hit[symbol][1],
                            "rate": (
                                round(primary_hit[symbol][0] / primary_hit[symbol][1], 4)
                                if primary_hit[symbol][1]
                                else None
                            ),
                            "baseline": round(baseline.get(symbol, 0.0), 4),
                            "lift": (
                                round(
                                    primary_hit[symbol][0] / primary_hit[symbol][1]
                                    - baseline.get(symbol, 0.0),
                                    4,
                                )
                                if primary_hit[symbol][1]
                                else None
                            ),
                        }
                        for symbol in ["risk_on", *basket]
                    },
                },
                "risk_on_hit": {
                    window: {
                        "hit": ro_hit[window][0],
                        "n": ro_hit[window][1],
                        "rate": (
                            round(ro_hit[window][0] / ro_hit[window][1], 4)
                            if ro_hit[window][1]
                            else None
                        ),
                        "baseline": round(base_rate[window], 4),
                        "lift": round(lifts[window], 4),
                    }
                    for window in windows
                },
                "strict_both_windows": {
                    "hit": both_hit,
                    "n": both_n,
                    "rate": round(both_hit / both_n, 4) if both_n else None,
                },
                "crypto_only": {
                    "hit": crypto_hit,
                    "n": crypto_n,
                    "rate": round(crypto_hit / crypto_n, 4) if crypto_n else None,
                },
                "crypto_vs_risk_on_disagreement": {
                    "n": agree_n,
                    "disagree": disagree,
                    "rate": round(disagree / agree_n, 4) if agree_n else None,
                },
                "per_asset": {
                    window: {
                        symbol: {
                            "hit": per_asset[window][symbol][0],
                            "n": per_asset[window][symbol][1],
                            "rate": (
                                round(
                                    per_asset[window][symbol][0] / per_asset[window][symbol][1], 4
                                )
                                if per_asset[window][symbol][1]
                                else None
                            ),
                        }
                        for symbol in basket
                    }
                    for window in windows
                },
                "has_impact_basket_move": {
                    key: {
                        "n": len(values),
                        "median": round(_median(values), 6) if values else None,
                    }
                    for key, values in impact_abs.items()
                },
                "verdict": verdict,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"[cross] 明细 → {detail_path}")
    print(f"[cross] 报告 → {out}")
    return 0


def sign_match(direction: str, forward_return: float, threshold: float) -> bool:
    """LLM 方向与真实收益是否一致（|收益| ≤ 阈值时只认 neutral）。"""
    if abs(forward_return) <= threshold:
        return direction == "neutral"
    return (forward_return > 0) == (direction == "positive")


def cmd_report(args) -> int:
    human = {row["task_id"]: row for row in _read_jsonl(Path(args.human))}
    llm = {row["task_id"]: row for row in _read_jsonl(Path(args.llm))}
    common = sorted(set(human) & set(llm))
    if not common:
        print("[report] 无重叠样本（检查 task_id 是否一致）", file=sys.stderr)
        return 2

    schema, _ = guard.load_label_schema()
    metric_by_label = {label["name"]: label.get("metric", "nominal") for label in schema["labels"]}
    print(f"[report] 对齐样本 {len(common)} 条（human {len(human)} / llm {len(llm)}）\n")

    summary: dict[str, Any] = {"n": len(common), "per_label": {}}
    lines = ["| 标签 | 一致 | 一致率 | α（human vs llm） | 判据 |", "|---|---|---|---|---|"]
    thresholds = {"event_type": 0.95, "direction": 0.85, "importance": 0.0}

    for label in metric_by_label:
        units = []
        confusion: Counter = Counter()
        for task_id in common:
            hv = human[task_id]["labels"].get(label)
            lv = llm[task_id]["labels"].get(label)
            if hv is None or lv is None:
                continue
            units.append((task_id, str(hv), str(lv)))
            confusion[(str(hv), str(lv))] += 1
        n = len(units)
        hit = sum(1 for _, hv, lv in units if hv == lv)
        rate = hit / n if n else 0.0
        alpha = agree.alpha_nominal(
            {task_id: [hv, lv] for task_id, hv, lv in units}, metric=metric_by_label[label]
        )
        need = thresholds.get(label, 0.0)
        verdict = "通过" if rate >= need else ("不达判据" if need else "参考")
        lines.append(
            f"| `{label}` | {hit}/{n} | {rate:.3f} | "
            f"{'—' if alpha is None else f'{alpha:.3f}'} | {verdict}（≥{need:.2f}） |"
        )
        summary["per_label"][label] = {
            "n": n,
            "hit": hit,
            "agree_rate": round(rate, 4),
            "alpha": None if alpha is None else round(alpha, 4),
            "confusion": {
                f"{hv}->{lv}": c for (hv, lv), c in sorted(confusion.items()) if hv != lv
            },
        }

    print("\n".join(lines))

    low: list[dict[str, Any]] = []
    for task_id in common:
        mismatched = [
            label
            for label in metric_by_label
            if str(human[task_id]["labels"].get(label)) != str(llm[task_id]["labels"].get(label))
        ]
        if not mismatched:
            continue
        conf = llm[task_id].get("confidence") or {}
        avg_conf = sum(conf.values()) / len(conf) if conf else None
        low.append(
            {
                "task_id": task_id,
                "mismatched": mismatched,
                "avg_confidence": None if avg_conf is None else round(avg_conf, 3),
                "human": human[task_id]["labels"],
                "llm": llm[task_id]["labels"],
            }
        )
    low.sort(
        key=lambda item: (item["avg_confidence"] if item["avg_confidence"] is not None else 1.0)
    )
    summary["mismatches"] = low

    if low:
        print(f"\n不一致样本 {len(low)} 条（按 LLM 自评置信从低到高，前 10）：")
        for item in low[:10]:
            print(
                f"  {item['task_id']} 不一致={item['mismatched']} conf={item['avg_confidence']} "
                f"human={item['human']} llm={item['llm']}"
            )

    passed = all(
        summary["per_label"][label]["agree_rate"] >= thresholds.get(label, 0.0)
        for label in ("event_type", "direction")
    )
    summary["verdict"] = (
        "可行：可走 LLM 预标 + 人工确认" if passed else "不达判据：退回人工或仅 event_type 预填"
    )
    print(f"\n[report] 结论：{summary['verdict']}")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[report] 报告 → {out}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="65 LLM 校准实验")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sample = sub.add_parser("sample", help="分层抽样并冻结")
    sample.add_argument("--n", type=int, default=100)
    sample.add_argument("--out", default=str(CALIB / "sample-100.jsonl"))
    sample.add_argument("--make-db", action="store_true", help="同时在独立库建人工标注任务")
    sample.add_argument("--db", default=str(CALIB / "calib.db"))
    sample.set_defaults(func=cmd_sample)

    label = sub.add_parser("label", help="标注抽样集（本地 MLX 或网页千问）")
    label.add_argument("--input", default=str(CALIB / "sample-100.jsonl"))
    label.add_argument("--out", default=str(CALIB / "llm-100.jsonl"))
    label.add_argument(
        "--backend",
        choices=("mlx", "web"),
        default="mlx",
        help="mlx=本地 4B（快、弱，仅调试）；web=网页千问（慢、强，产出训练语料必须用它）",
    )
    label.add_argument("--web-timeout", type=int, default=150, help="网页千问单条超时（秒）")
    label.add_argument(
        "--import-db",
        default=None,
        help="标一条回填一条：给出标注库路径即逐条导入 llm_coldstart（人工裁决队列立即可见）",
    )
    label.add_argument("--today", default="20261225", help="record_id 日期前缀")
    label.add_argument("--extensions", default=None, help="扩展枚举表路径（默认 64 registry）")
    label.set_defaults(func=cmd_label)

    verify = sub.add_parser("verify", help="用真实 24h 收益校验 LLM 方向判断（无需人工）")
    verify.add_argument("--llm", default=str(CALIB / "llm-100.jsonl"))
    verify.add_argument(
        "--sample", default=str(CALIB / "sample-100.jsonl"), help="含 forward_return_24h 的抽样文件"
    )
    verify.add_argument(
        "--neutral-threshold", type=float, default=0.005, help="|收益| 小于此值视为无明显影响"
    )
    verify.add_argument("--out", default=str(CALIB / "verify.json"))
    verify.set_defaults(func=cmd_verify)

    claims = sub.add_parser("claims", help="推理链裁决：LLM 写 claims，跨资产当裁判")
    claims.add_argument("--llm", default=str(CALIB / "llm-100.jsonl"))
    claims.add_argument("--sample", default=str(CALIB / "sample-100.jsonl"))
    claims.add_argument("--cache", default=str(CALIB / "cross-asset-daily.csv"))
    claims.add_argument("--flat-tau", type=float, default=0.002, help="|收益| 小于此值算持平")
    claims.add_argument("--permutations", type=int, default=2000)
    claims.add_argument("--seed", type=int, default=20261225)
    claims.add_argument("--out", default=str(CALIB / "reasoning-corpus.jsonl"))
    claims.set_defaults(func=cmd_claims)

    cross = sub.add_parser("cross", help="跨资产校验：宏观事件的方向裁决看资产篮子")
    cross.add_argument("--llm", default=str(CALIB / "llm-100.jsonl"))
    cross.add_argument("--sample", default=str(CALIB / "sample-100.jsonl"))
    cross.add_argument("--cache", default=str(CALIB / "cross-asset-daily.csv"))
    cross.add_argument("--refresh", action="store_true", help="重新拉取 yfinance 日线缓存")
    cross.add_argument("--start", default="2022-12-01")
    cross.add_argument("--end", default="2027-01-01")
    cross.add_argument(
        "--neutral-threshold", type=float, default=0.005, help="|收益| 小于此值视为无明显影响"
    )
    cross.add_argument("--out", default=str(CALIB / "cross.json"))
    cross.set_defaults(func=cmd_cross)

    report = sub.add_parser("report", help="比对人工基准与 LLM 标注")
    report.add_argument("--human", required=True, help="人工 gold jsonl 路径")
    report.add_argument("--llm", default=str(CALIB / "llm-100.jsonl"))
    report.add_argument("--out", default=str(CALIB / "report.json"))
    report.set_defaults(func=cmd_report)

    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
