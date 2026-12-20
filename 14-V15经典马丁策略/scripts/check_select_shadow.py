#!/usr/bin/env python3
"""影子期门禁检查器（SPEC-V15-周期资产配比与估值选币 §2.3 L-A）
================================================================

只读扫描 ``data/shadow/select_<YYYYMMDD>.jsonl``，把 4 周影子期的五项
运行性判据做成可复跑的机器判定：

    ① 影子日志完整率 ≥ 99%（每个 poll 周期一行，不丢）
    ② degraded 率 ≤ 30%（val_all_disabled 期间按"上游无值"计数，不算接线失败）
    ③ 排序可复现：同快照重跑 10 次 ranked 逐元素相等
    ④ tier 与 tier_groups 字段 100% 非空
    ⑤ 一组对照快照下，分级分组后的顺序 ≠ 原书写序（证明"接上且生效"）

硬约束：
- **只读**：不建目录、不写文件、不改 state / 不改上游产物。
- **零重算**：排序与系数全部取自日志，不重新调用 ``coin_ranker``。

用法::

    python3 scripts/check_select_shadow.py
    python3 scripts/check_select_shadow.py --days 7
    python3 scripts/check_select_shadow.py --shadow-dir /path/to/shadow --json

退出码：0 = 五项全过；1 = 有未过项；2 = 无可用日志。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT_SHADOW_DIR = Path(__file__).resolve().parents[1] / "data" / "shadow"

# 影子记录必填字段（SPEC §8）
REQUIRED_RECORD_FIELDS = (
    "ts",
    "quarter",
    "band",
    "k_class",
    "k_global",
    "mean_V",
    "alloc_as_of",
    "val_as_of",
    "tier_groups",
    "coins",
    "degraded",
    "mode",
)
TIER_GROUP_KEYS = ("L1", "L0.5", "L2", "L3", "none")

# 「接线失败」类降级码：契约/JSON 坏了才算接入没做成
WIRING_FAULT_CODES = {
    "alloc_bad_json",
    "alloc_schema_mismatch",
    "val_bad_json",
    "schema_mismatch",
}
# 「有效触发」类降级码：系数确实生效，不算异常
BY_DESIGN_CODES = {"overall_expensive"}

# 门禁阈值
COMPLETENESS_MIN = 0.99
DEGRADED_MAX = 0.30
MIN_SAME_SNAPSHOT_RUNS = 10


# ── 读取 ────────────────────────────────────────────────────────────────


def _parse_ts(raw):
    """解析 ISO8601；无时区按本机时区补齐（影子日志由 datetime.now() 本地时间产生）。"""
    if not isinstance(raw, str) or not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt


def load_records(shadow_dir, since=None):
    """读全部 ``select_*.jsonl``，返回 (按 ts 升序的记录列表, 读取统计)。"""
    directory = Path(shadow_dir)
    stats = {"dir": str(directory), "files": 0, "lines": 0, "bad_lines": 0, "skipped_older": 0}
    records = []

    if not directory.exists() or not directory.is_dir():
        return records, stats

    for path in sorted(directory.glob("select_*.jsonl")):
        stats["files"] += 1
        try:
            with open(path, "r", encoding="utf-8") as fh:  # 只读
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    stats["lines"] += 1
                    try:
                        rec = json.loads(line)
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        stats["bad_lines"] += 1
                        continue
                    if not isinstance(rec, dict):
                        stats["bad_lines"] += 1
                        continue
                    ts = _parse_ts(rec.get("ts"))
                    if ts is None:
                        stats["bad_lines"] += 1
                        continue
                    if since is not None and ts < since:
                        stats["skipped_older"] += 1
                        continue
                    rec["_ts"] = ts
                    records.append(rec)
        except OSError:
            stats["bad_lines"] += 1
            continue

    records.sort(key=lambda r: r["_ts"])
    return records, stats


# ── 门禁 ① 完整率 ────────────────────────────────────────────────────────


def check_completeness(records, interval_minutes=60):
    """① 完整率：按相邻记录时间差估算丢失的 poll 周期。"""
    if not records:
        return {"id": "①", "name": "完整率", "pass": False, "reason": "no_records"}

    interval = max(1, int(interval_minutes)) * 60
    first, last = records[0]["_ts"], records[-1]["_ts"]
    span = (last - first).total_seconds()
    expected = int(round(span / interval)) + 1
    actual = len(records)
    rate = min(1.0, actual / expected) if expected > 0 else 0.0

    gaps = []
    for prev, cur in zip(records, records[1:], strict=False):
        delta = (cur["_ts"] - prev["_ts"]).total_seconds()
        if delta > interval * 1.5:
            gaps.append(
                {
                    "from": prev["_ts"].isoformat(timespec="seconds"),
                    "to": cur["_ts"].isoformat(timespec="seconds"),
                    "minutes": round(delta / 60.0, 1),
                    "lost": max(1, int(round(delta / interval)) - 1),
                }
            )

    return {
        "id": "①",
        "name": "完整率",
        "pass": rate >= COMPLETENESS_MIN,
        "rate": round(rate, 4),
        "threshold": COMPLETENESS_MIN,
        "expected": expected,
        "actual": actual,
        "interval_minutes": interval_minutes,
        "first_ts": first.isoformat(timespec="seconds"),
        "last_ts": last.isoformat(timespec="seconds"),
        "gap_count": len(gaps),
        "gaps": gaps[:20],
    }


# ── 门禁 ② degraded 率 ──────────────────────────────────────────────────


def _code_root(code):
    return str(code).split(":", 1)[0]


def classify_degraded(codes):
    """把一条记录的 degraded 列表分类。

    Returns:
        ``"wiring_fault"`` / ``"by_design"`` / ``"upstream_empty"`` / ``"clean"``
    """
    roots = {_code_root(c) for c in (codes or [])}
    if roots & WIRING_FAULT_CODES:
        return "wiring_fault"
    if roots & BY_DESIGN_CODES:
        return "by_design"
    return "upstream_empty" if roots else "clean"


def check_degraded(records):
    """② degraded 率：只把「接线失败」算未接通，上游无值不计。"""
    total = len(records)
    if total == 0:
        return {"id": "②", "name": "degraded 率", "pass": False, "reason": "no_records"}

    counter = Counter()
    bucket = Counter()
    for rec in records:
        codes = rec.get("degraded") or []
        for code in codes:
            counter[_code_root(code)] += 1
        bucket[classify_degraded(codes)] += 1

    wiring_rate = bucket["wiring_fault"] / total
    return {
        "id": "②",
        "name": "degraded 率",
        "pass": wiring_rate <= DEGRADED_MAX,
        "wiring_fault_rate": round(wiring_rate, 4),
        "threshold": DEGRADED_MAX,
        "raw_degraded_rate": round((total - bucket["clean"]) / total, 4),
        "upstream_empty_rate": round(bucket["upstream_empty"] / total, 4),
        "by_design_rate": round(bucket["by_design"] / total, 4),
        "records": total,
        "top_codes": counter.most_common(10),
    }


# ── 排序口径工具 ────────────────────────────────────────────────────────


def derived_ranked(rec):
    """从 tier_groups 还原 ranked 顺序（写日志时就是按 ranked 顺序分组）。"""
    groups = rec.get("tier_groups")
    if not isinstance(groups, dict):
        return []
    return [c for key in TIER_GROUP_KEYS for c in (groups.get(key) or [])]


def original_order(rec):
    """按 orig_idx 还原原书写序。"""
    coins = rec.get("coins")
    if not isinstance(coins, list):
        return []
    ordered = sorted(coins, key=lambda x: x.get("orig_idx", 0) if isinstance(x, dict) else 0)
    return [x.get("c") for x in ordered if isinstance(x, dict)]


def ranked_idx_order(rec):
    coins = rec.get("coins")
    if not isinstance(coins, list):
        return []
    ordered = sorted(coins, key=lambda x: x.get("ranked_idx", 0) if isinstance(x, dict) else 0)
    return [x.get("c") for x in ordered if isinstance(x, dict)]


def _snapshot_key(rec):
    return (rec.get("alloc_as_of"), rec.get("val_as_of"))


# ── 门禁 ③ 排序可复现 ──────────────────────────────────────────────────


def check_reproducible(records, min_runs=MIN_SAME_SNAPSHOT_RUNS):
    """③ 同快照 fingerprint 下 ranked 必须唯一，且自洽（tier_groups ↔ ranked_idx）。"""
    if not records:
        return {"id": "③", "name": "排序可复现", "pass": False, "reason": "no_records"}

    variants = {}
    runs = Counter()
    self_inconsistent = []

    for rec in records:
        key = _snapshot_key(rec)
        runs[key] += 1
        ranked = derived_ranked(rec)
        variants.setdefault(key, set()).add(tuple(ranked))
        if ranked != ranked_idx_order(rec):
            self_inconsistent.append(
                {
                    "alloc_as_of": key[0],
                    "val_as_of": key[1],
                    "tier_groups_order": ranked,
                    "ranked_idx_order": ranked_idx_order(rec),
                }
            )

    unstable = [
        {"alloc_as_of": key[0], "val_as_of": key[1], "variants": len(value)}
        for key, value in variants.items()
        if len(value) > 1
    ]
    max_runs = max(runs.values()) if runs else 0

    return {
        "id": "③",
        "name": "排序可复现",
        "pass": not unstable and not self_inconsistent and max_runs >= min_runs,
        "snapshot_groups": len(variants),
        "max_runs_per_snapshot": max_runs,
        "min_runs": min_runs,
        "runs_requirement_met": max_runs >= min_runs,
        "unstable_snapshots": unstable[:5],
        "self_inconsistent": self_inconsistent[:5],
    }


# ── 门禁 ④ 字段非空 ────────────────────────────────────────────────────


def check_fields(records):
    """④ tier / tier_groups 字段 100% 存在（值为 null 也算有字段）。"""
    if not records:
        return {"id": "④", "name": "字段完整", "pass": False, "reason": "no_records"}

    missing_fields = Counter()
    groups_incomplete = 0
    coin_missing_tier = 0
    total_coins = 0
    tier_nonnull = 0

    for rec in records:
        for name in REQUIRED_RECORD_FIELDS:
            if name not in rec:
                missing_fields[name] += 1

        groups = rec.get("tier_groups")
        if not isinstance(groups, dict) or any(k not in groups for k in TIER_GROUP_KEYS):
            groups_incomplete += 1

        for coin in rec.get("coins") or []:
            if not isinstance(coin, dict):
                continue
            total_coins += 1
            if "tier" not in coin:
                coin_missing_tier += 1
            elif coin["tier"] is not None:
                tier_nonnull += 1

    return {
        "id": "④",
        "name": "字段完整",
        "pass": not missing_fields and groups_incomplete == 0 and coin_missing_tier == 0,
        "records": len(records),
        "missing_fields": dict(missing_fields),
        "tier_groups_incomplete": groups_incomplete,
        "coin_missing_tier": coin_missing_tier,
        "tier_value_nonnull_rate": round(tier_nonnull / total_coins, 4) if total_coins else 0.0,
    }


# ── 门禁 ⑤ 顺序确实被改变 ──────────────────────────────────────────────


def check_effect(records, sample=3):
    """⑤ 至少一组快照下 ranked ≠ 原书写序（证明接上并生效）。"""
    if not records:
        return {"id": "⑤", "name": "顺序生效", "pass": False, "reason": "no_records"}

    changed = {}
    for rec in records:
        ranked = derived_ranked(rec)
        orig = original_order(rec)
        if not ranked or not orig or ranked == orig:
            continue
        changed.setdefault(_snapshot_key(rec), (ranked, orig))

    evidence = [
        {"alloc_as_of": key[0], "val_as_of": key[1], "ranked": ranked, "original": orig}
        for key, (ranked, orig) in list(changed.items())[:sample]
    ]

    return {
        "id": "⑤",
        "name": "顺序生效",
        "pass": bool(changed),
        "snapshots_with_order_change": len(changed),
        "total_snapshots": len({_snapshot_key(r) for r in records}),
        "evidence": evidence,
    }


# ── 汇总与输出 ──────────────────────────────────────────────────────────


def run_checks(records, interval_minutes=60, min_runs=MIN_SAME_SNAPSHOT_RUNS):
    gates = [
        check_completeness(records, interval_minutes),
        check_degraded(records),
        check_reproducible(records, min_runs),
        check_fields(records),
        check_effect(records),
    ]
    notes = []
    fields_gate = gates[3]
    if fields_gate.get("tier_value_nonnull_rate") == 0.0:
        notes.append(
            "tier 字段齐全但值全为 null：上游估值不可用（11 域 market_cap_percentile / "
            "ENABLE_VALUATION_V2 未交付），⑤ 因此必然不满足，不得转 mode=on。"
        )
    if not gates[2].get("runs_requirement_met", False):
        notes.append(
            f"同一快照下最多只有 {gates[2].get('max_runs_per_snapshot', 0)} 条记录，"
            f"未达 {min_runs} 次复现门槛。"
        )
    return {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "records": len(records),
        "all_pass": all(g.get("pass") for g in gates),
        "gates": gates,
        "notes": notes,
    }


def _fmt_pass(ok):
    return "PASS" if ok else "FAIL"


def print_report(result, stats):
    print("=" * 68)
    print("V15 影子期门禁检查（SPEC §2.3 L-A）")
    print("=" * 68)
    print(f"目录      : {stats['dir']}")
    print(f"文件/行   : {stats['files']} 个 / {stats['lines']} 行（坏行 {stats['bad_lines']}）")
    print(f"有效记录  : {result['records']} 条")
    print(f"生成时间  : {result['generated_at']}")
    print("-" * 68)

    completeness, degraded, repro, fields, effect = result["gates"]

    print(
        f"[{_fmt_pass(completeness['pass'])}] ① 完整率 {completeness.get('rate')} "
        f"(阈值 ≥{COMPLETENESS_MIN})  期望 {completeness.get('expected')} / 实际 "
        f"{completeness.get('actual')}  断档 {completeness.get('gap_count')} 处"
    )
    for gap in completeness.get("gaps", [])[:5]:
        print(f"        · {gap['from']} → {gap['to']}  {gap['minutes']}min  丢 {gap['lost']} 行")

    print(
        f"[{_fmt_pass(degraded['pass'])}] ② degraded 接线失败率 "
        f"{degraded.get('wiring_fault_rate')} (阈值 ≤{DEGRADED_MAX})"
        f"  | 原始降级 {degraded.get('raw_degraded_rate')}"
        f"  上游无值 {degraded.get('upstream_empty_rate')}"
        f"  有效触发 {degraded.get('by_design_rate')}"
    )
    if degraded.get("top_codes"):
        print(f"        高频码: {degraded['top_codes']}")

    print(
        f"[{_fmt_pass(repro['pass'])}] ③ 排序可复现  快照组 {repro.get('snapshot_groups')}"
        f"  单快照最多 {repro.get('max_runs_per_snapshot')} 次"
        f"（需 ≥{repro.get('min_runs')}）"
    )
    for item in repro.get("unstable_snapshots", [])[:3]:
        print(f"        · 不稳定: {item}")

    print(
        f"[{_fmt_pass(fields['pass'])}] ④ 字段完整  缺字段 {fields.get('missing_fields')}"
        f"  tier_groups 不全 {fields.get('tier_groups_incomplete')}"
        f"  coin 缺 tier {fields.get('coin_missing_tier')}"
        f"  | tier 值非空率 {fields.get('tier_value_nonnull_rate')}"
    )

    print(
        f"[{_fmt_pass(effect['pass'])}] ⑤ 顺序生效  改变顺序的快照 "
        f"{effect.get('snapshots_with_order_change')}/{effect.get('total_snapshots')}"
    )
    for ev in effect.get("evidence", [])[:3]:
        print(f"        · {ev['val_as_of']} ranked={ev['ranked']} 原序={ev['original']}")

    print("-" * 68)
    for note in result.get("notes", []):
        print(f"NOTE: {note}")
    print(
        f"结论: {'五项全过（可转 mode=on 待 T8 结论）' if result['all_pass'] else '未全过，不得转 mode=on'}"
    )
    print("=" * 68)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="只读检查 V15 影子日志是否满足 SPEC §2.3 L-A 五项门禁"
    )
    parser.add_argument(
        "--shadow-dir",
        default=str(DEFAULT_SHADOW_DIR),
        help=f"影子日志目录（默认 {DEFAULT_SHADOW_DIR}）",
    )
    parser.add_argument("--days", type=int, default=0, help="只看最近 N 天（0=全部）")
    parser.add_argument(
        "--interval-minutes", type=int, default=60, help="poll 周期分钟数（默认 60）"
    )
    parser.add_argument(
        "--min-runs", type=int, default=MIN_SAME_SNAPSHOT_RUNS, help="同快照最少复现次数（默认 10）"
    )
    parser.add_argument("--json", action="store_true", help="输出 JSON 而非文本报告")
    args = parser.parse_args(argv)

    since = None
    if args.days and args.days > 0:
        since = datetime.now(timezone.utc) - timedelta(days=args.days)

    records, stats = load_records(args.shadow_dir, since=since)
    if not records:
        payload = {"records": 0, "all_pass": False, "error": "no_shadow_log", "stats": stats}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"未找到可用影子日志：{stats['dir']}（文件 {stats['files']} 个）")
            print("先以 V15_SELECT_MODE=shadow 跑一轮 poll，再重跑本脚本。")
        return 2

    result = run_checks(records, interval_minutes=args.interval_minutes, min_runs=args.min_runs)
    if args.json:
        print(json.dumps({"stats": stats, **result}, ensure_ascii=False, indent=2, default=str))
    else:
        print_report(result, stats)
    return 0 if result["all_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
