#!/usr/bin/env python3
"""65 标注台 CLI：init / gen / serve / status。

用法：
    python3 65-标注系统工程/scripts/annotate.py init
    python3 65-标注系统工程/scripts/annotate.py gen --quota 1500
    python3 65-标注系统工程/scripts/annotate.py serve --port 8098
    python3 65-标注系统工程/scripts/annotate.py status

退出码：0 成功 / 1 输入错误 / 2 口径缺失或非法 / 3 配额门禁失败
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
DEFAULT_DB = BASE / "runtime" / "annotation.db"
DEFAULT_FRAMES = BASE.parent / "29-事件驱动策略系统" / "runtime" / "packets"


def _parse_strata(text: str) -> dict[str, int]:
    """解析 ``hit:900,rest:600``；键只允许 hit/rest，值必须是非负整数。"""
    result: dict[str, int] = {}
    for part in str(text or "").split(","):
        part = part.strip()
        if not part:
            continue
        key, _, value = part.partition(":")
        key = key.strip()
        value = value.strip()
        if key not in {"hit", "rest"} or not value.isdigit():
            raise ValueError(f"非法分层配额: {part!r}（形如 hit:900,rest:600）")
        result[key] = int(value)
    if not result:
        raise ValueError("分层配额为空")
    return result


def _load_frames(directory: str | None) -> dict[str, str]:
    """从检索包目录取 ``event_id → frame_id``；缺包/缺帧跳过，不伪造。"""
    base = Path(directory) if directory else DEFAULT_FRAMES
    frames: dict[str, str] = {}
    if not base.is_dir():
        return frames
    for path in sorted(base.glob("*.json")):
        try:
            packet = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        items = (packet.get("asset_frames") or {}).get("frames") or []
        frame_id = next((item.get("frame_id") for item in items if item.get("frame_id")), None)
        if frame_id:
            frames.setdefault(path.stem, str(frame_id))
    return frames


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, BASE / rel)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _open(db_path: Path):
    store_mod = _load("db65_store_cli", "core/store.py")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return store_mod, store_mod.Store(str(db_path))


def _write_decision(same_version: int, other_version: int, force: bool) -> tuple[str, str]:
    """gen 的写入守卫（SPEC §8「幂等，同 schema 版本已存在则跳过」）。

    返回 (action, message)，action ∈ {"skip", "write"}：
    - 同口径已存在且未 --force → skip（幂等，不重复追加）；
    - 只有旧口径任务 → write，并提示旧任务已按 version 隔离；
    - --force → write（显式追加）。
    """
    if force:
        return "write", f"[gen] --force：同口径已有 {same_version} 条任务，仍然追加"
    if same_version:
        message = f"[gen] 同口径已有 {same_version} 条任务，跳过（幂等；加 --force 可强制追加）"
        if other_version:
            message += f"；另有 {other_version} 条旧口径任务，已按 schema_version 隔离"
        return "skip", message
    if other_version:
        return (
            "write",
            f"[gen] 库中 {other_version} 条任务属其他口径，已按 schema_version 隔离，本次写入新口径",
        )
    return "write", "[gen] 库中暂无任务"


def cmd_init(args) -> int:
    store_mod, store = _open(Path(args.db))
    print(f"[init] 库就绪: {args.db}")
    print(f"[init] 表: {sorted(store.table_names())}")
    print(f"[init] journal_mode: {store.journal_mode()}")
    store.close()
    return 0


def cmd_gen(args) -> int:
    guard = _load("db65_guard_cli", "core/schema_guard.py")
    sampler = _load("db65_sampler_cli", "core/sampler.py")
    taskgen = _load("db65_taskgen_cli", "core/taskgen.py")

    try:
        schema, digest = guard.load_label_schema()
    except (guard.SchemaMissing, guard.SchemaInvalid) as exc:
        print(f"[gen] 口径不可用: {exc}", file=sys.stderr)
        return 2

    # 写入守卫前置：幂等命中时不做聚合与抽样（全量聚合约 14s，白跑没意义）
    store_mod, store = _open(Path(args.db))
    same_version = store.count_tasks(
        schema_id=schema["schema_id"], schema_version=schema["schema_version"]
    )
    other_version = store.count_tasks(schema_id=schema["schema_id"]) - same_version
    action, message = _write_decision(same_version, other_version, args.force)
    print(message, file=sys.stderr if action == "skip" else sys.stdout)
    if action == "skip":
        store.close()
        return 0

    events = sampler.aggregate()
    train = sampler.filter_split(events, "train")
    print(f"[gen] 事件 {len(events)}  train {len(train)}  test {len(events) - len(train)}")
    print(f"[gen] 口径 {schema['schema_id']} v{schema['schema_version']}  {digest[:20]}…")

    strata = None
    if args.strata:
        try:
            strata = _parse_strata(args.strata)
        except ValueError as exc:
            print(f"[gen] {exc}", file=sys.stderr)
            return 1

    result = taskgen.build_tasks(
        events,
        schema,
        quota_total=args.quota,
        today=args.today,
        strata=strata,
        body_strata=args.body_strata,
        tau_hi=args.tau_hi,
        frames=_load_frames(args.frames_dir),
    )
    if result["blocked"]:
        print("[gen] 门禁未过，不生成任务：", file=sys.stderr)
        for reason in result["reasons"]:
            print(f"  - {reason}", file=sys.stderr)
        return 3
    for reason in result["reasons"]:
        print(f"[gen] 警告: {reason}", file=sys.stderr)

    for task in result["tasks"]:
        try:
            store.create_task(task)
        except Exception as exc:  # 主键冲突说明已生成过
            print(f"[gen] 跳过已存在任务 {task['task_id']}: {exc}", file=sys.stderr)

    print(f"[gen] 写入任务 {len(result['tasks'])} 条  shortfall={result['shortfall']}")
    print(f"[gen] 配额分配: {result['allocation']}")
    print(f"[gen] train 池: {result['pool']}")
    store.close()
    return 0


def cmd_audit(args) -> int:
    guard = _load("db65_guard_audit", "core/schema_guard.py")
    agree = _load("db65_agree_audit", "core/agree.py")
    gate = _load("db65_gate_audit", "core/gate.py")

    try:
        schema, digest = guard.load_label_schema()
    except (guard.SchemaMissing, guard.SchemaInvalid) as exc:
        print(f"[audit] 口径不可用: {exc}", file=sys.stderr)
        return 2

    _, store = _open(Path(args.db))
    metrics = {label["name"]: label.get("metric", "nominal") for label in schema["labels"]}
    summary = agree.summarize(store, metrics, metrics, schema_version=schema["schema_version"])
    result = gate.evaluate(store, schema, summary)

    print(f"[audit] 口径 {schema['schema_id']} v{schema['schema_version']}  {digest[:20]}…")
    print(
        f"[audit] 任务 {summary['n_units']}  多标注任务 {summary['n_multi_annotator_units']}  记录 {summary['n_records']}"
    )
    print("[audit] α:")
    for label, value in summary["per_label"].items():
        shown = "不可算" if value is None else f"{value:.3f}"
        print(f"  {label:<14}{shown}")
    if summary["insufficient"]:
        print(f"[audit] 不可算标签: {', '.join(summary['insufficient'])}")
    print(f"[audit] 金标条数 {result['gold_count']}  未入金标 {len(result['skipped'])}")
    print("[audit] 门禁:")
    for check in result["checks"]:
        flag = "PASS" if check["pass"] else "FAIL"
        if not check["applicable"]:
            flag = "N/A "
        print(f"  [{flag}] {check['name']:<9} {check['detail']}")
    print(f"[audit] 总判定: {'PASS' if result['pass'] else 'FAIL'}")
    store.close()
    return 0


def cmd_export(args) -> int:
    guard = _load("db65_guard_export", "core/schema_guard.py")
    agree = _load("db65_agree_export", "core/agree.py")
    gate = _load("db65_gate_export", "core/gate.py")
    exporter = _load("db65_export_export", "core/export.py")

    try:
        schema, digest = guard.load_label_schema()
    except (guard.SchemaMissing, guard.SchemaInvalid) as exc:
        print(f"[export] 口径不可用: {exc}", file=sys.stderr)
        return 2

    _, store = _open(Path(args.db))
    metrics = {label["name"]: label.get("metric", "nominal") for label in schema["labels"]}
    summary = agree.summarize(store, metrics, metrics, schema_version=schema["schema_version"])
    # 先派生 target 再判门禁：G-target-coverage 与落盘 gold 用同一份数值，不重算两次
    targets = None
    if exporter.declares_targets(schema):
        gold_candidates, _ = gate.gold_records(store, schema_version=schema["schema_version"])
        targets = exporter.derive_targets(store, gold_candidates)
    result = gate.evaluate(store, schema, summary, targets)
    written = exporter.export(
        store,
        schema,
        digest,
        result,
        result["gold"],
        args.out,
        dataset_id=args.dataset_id,
        targets=targets,
    )

    print(f"[export] 金标 {result['gold_count']} 条  门禁 {'PASS' if result['pass'] else 'FAIL'}")
    if written["gold_path"]:
        print(f"[export] gold: {written['gold_path']}")
    else:
        print("[export] 门禁未过，仅写 manifest，不产出 gold", file=sys.stderr)
    print(f"[export] manifest: {written['manifest_path']}")
    store.close()
    return int(written["exit_code"])


def cmd_import_llm(args) -> int:
    """把千问标注结果落库为机器预标（label_source=llm_coldstart）。

    预标不进 gold、不进 α（gate.GOLD_SOURCES / agree.HUMAN_SOURCES 均排除），
    人工在标注台采纳或改判后才成为人工记录。
    """
    guard = _load("db65_guard_import", "core/schema_guard.py")
    enum_reg = _load("db65_enum_import", "core/enum_registry.py")
    try:
        schema, _ = guard.load_label_schema()
    except (guard.SchemaMissing, guard.SchemaInvalid) as exc:
        print(f"[import-llm] 口径不可用: {exc}", file=sys.stderr)
        return 2

    source = Path(args.llm)
    if not source.is_file():
        print(f"[import-llm] 文件不存在: {source}", file=sys.stderr)
        return 1
    rows = [
        json.loads(line) for line in source.read_text(encoding="utf-8").splitlines() if line.strip()
    ]

    _, store = _open(Path(args.db))
    ok = 0
    skipped: list[str] = []
    for item in rows:
        task_id = str(item.get("task_id") or "")
        labels_all = item.get("labels") or {}
        # 契约 v1.2.0：direction 为派生标签（来源仅 market_outcome/rule），预标不得写入
        human = guard.human_label_names(schema)
        labels = {k: v for k, v in labels_all.items() if k in human}
        # 千问自建分类 → 自动注册进扩展枚举（pending_review），**不降级**为 unknown。
        # 契约版本不动，避免 bump 版本导致存量任务跨版本不可写。
        et_values = next(
            (set(lab["values"]) for lab in schema["labels"] if lab["name"] == "event_type"),
            set(),
        )
        et = labels.get("event_type")
        if et and et not in et_values:
            new_types = enum_reg.ensure_types(
                [et],
                schema_id=schema["schema_id"],
                task_id=task_id,
                path=args.extensions,
            )
            if new_types:
                print(
                    f"[import-llm] 新增枚举类别: {', '.join(new_types)}（pending_review，需抽检）"
                )
        rationale_all = dict(item.get("rationale") or {})
        rationale = {k: v for k, v in rationale_all.items() if k in human}
        errors = guard.validate_labels(
            schema, labels, {"event_type": enum_reg.usable_values(args.extensions)}
        )
        errors += guard.validate_rationale(schema, labels, rationale)
        if errors:
            skipped.append(f"{task_id}: {errors}")
            continue
        raw_conf = item.get("confidence")
        if isinstance(raw_conf, dict):
            values = [float(v) for v in raw_conf.values() if isinstance(v, (int, float))]
            confidence = sum(values) / len(values) if values else 0.6
        else:
            try:
                confidence = float(raw_conf)
            except (TypeError, ValueError):
                confidence = 0.6
        try:
            store.submit_record(
                args.today,
                {
                    "task_id": task_id,
                    "annotator": args.annotator,
                    "labels": labels,
                    "rationale": rationale,
                    "confidence": max(0.0, min(1.0, confidence)),
                    "elapsed_ms": 0,
                    "label_source": "llm_coldstart",
                    "provenance": {
                        "category": item.get("category"),
                        "impact": item.get("impact"),
                        "reasoning": item.get("reasoning"),
                        "claims": item.get("claims"),
                        "claims_verdict": item.get("claims_verdict"),
                        "event_type_novel": item.get("event_type_novel"),
                        "labels_all": labels_all,
                        "rationale_all": rationale_all,
                        "source_file": str(source),
                    },
                },
                expected_schema=(schema["schema_id"], schema["schema_version"]),
            )
            ok += 1
        except Exception as exc:  # noqa: BLE001 — 单条失败继续导入其余
            skipped.append(f"{task_id}: {type(exc).__name__}: {exc}")

    print(f"[import-llm] 导入 {ok} 条，跳过 {len(skipped)} 条 → {args.db}")
    for line in skipped[:10]:
        print(f"  - {line}", file=sys.stderr)
    store.close()
    return 0


def cmd_purge_llm(args) -> int:
    """清理错配的机器预标（只删 llm_coldstart；人工/仲裁来源一律拒绝）。

    为什么需要它：预标是「教师模型的产出」，质量事故（串写、口径跑偏）必须先撤下再重跑，
    否则人工裁决队列会把错答案当待裁决对象。删除走 store 受控入口，audit_log 留整行快照。
    """
    _, store = _open(Path(args.db))
    try:
        result = store.delete_records(
            args.task_id,
            label_source=args.source,
            actor=args.actor,
            reason=args.reason,
        )
    except (PermissionError, ValueError) as exc:
        print(f"[purge-llm] 拒绝执行: {exc}", file=sys.stderr)
        store.close()
        return 2
    store.close()
    print(f"[purge-llm] 删除 {len(result['deleted'])} 条 → {args.db}")
    for record_id in result["deleted"]:
        print(f"  - {record_id}")
    if result["skipped"]:
        print(f"[purge-llm] 未命中 {len(result['skipped'])} 个 task_id（无该来源记录）")
        for task_id in result["skipped"]:
            print(f"  - {task_id}")
    return 0


def cmd_enum(args) -> int:
    """扩展枚举治理：千问自建类别的抽检结论（approve/reject）。

    pending_review 的类别可入库但不进 gold；approve 后成为正式可用类别，
    reject 后不再接受新数据（存量记录保留，不回滚）。
    """
    enum_reg = _load("db65_enum_cli", "core/enum_registry.py")
    path = args.extensions
    if args.action == "seed":
        stats = enum_reg.seed(path)
        total = sum(len(names) for names in enum_reg.CATEGORY_SEED.values())
        print(
            f"[enum] 预置六大类体系：共 {total} 个细类"
            f"｜新增 {stats['added']}｜已存在 {stats['kept']}｜非法 {stats['skipped']}"
        )
        print("[enum] 明细: python3 scripts/annotate.py enum list")
        return 0
    if args.action == "list":
        items = enum_reg.list_items(path)
        if not items:
            print("[enum] 扩展表为空（尚无千问自建类别）")
            return 0
        print(f"[enum] 共 {len(items)} 个扩展类别")
        for item in items:
            print(
                f"  {item['name']:<24}{item.get('status'):<15}"
                f"used={item.get('n_used')}  first={item.get('first_task_id')}"
            )
        return 0
    if not args.name:
        print(f"[enum] {args.action} 需要指定类别名", file=sys.stderr)
        return 1
    status = "active" if args.action == "approve" else "rejected"
    try:
        item = enum_reg.set_status(args.name, status, path)
    except KeyError as exc:
        print(f"[enum] {exc}", file=sys.stderr)
        return 1
    print(f"[enum] {args.name} → {item['status']}")
    return 0


def cmd_status(args) -> int:
    store_mod, store = _open(Path(args.db))
    tasks = store.list_tasks(limit=100000)
    if not tasks:
        print("[status] 库中暂无任务，先执行 gen")
        store.close()
        return 0
    by_status = Counter(task["status"] for task in tasks)
    print(f"[status] 任务总数 {len(tasks)}")
    for status, count in sorted(by_status.items()):
        print(f"  {status}: {count}")
    for annotator in ("A", "B", "C", "D"):
        stats = store.stats_for_annotator(annotator)
        if stats["total"]:
            print(
                f"  {annotator}: 指派 {stats['total']}  已完成 {stats['done']}  "
                f"平均耗时 {stats['avg_elapsed_ms'] / 1000:.1f}s"
            )
    store.close()
    return 0


def cmd_serve(args) -> int:
    api_mod = _load("db65_api_cli", "api/server.py")
    db_path = Path(args.db)
    try:
        _, store = _open(db_path)
        store.close()
    except Exception as exc:
        print(f"[serve] 无法打开库: {exc}", file=sys.stderr)
        return 2
    try:
        app = api_mod.create_app(db_path=str(db_path), auth_path=args.auth)
    except FileNotFoundError as exc:
        print(f"[serve] auth 文件不存在: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"[serve] 口径不可用，拒绝启动（exit 2）: {exc}", file=sys.stderr)
        return 2

    import uvicorn

    auth_note = f"  鉴权: {args.auth}" if args.auth else "  鉴权: 关闭（开发模式，勿用于真实开标）"
    print(f"[serve] http://127.0.0.1:{args.port}  库: {db_path}{auth_note}")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="65 标注台")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="SQLite 路径")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="初始化库").set_defaults(func=cmd_init)

    imp = sub.add_parser("import-llm", help="导入千问预标（llm_coldstart，不进 gold/α）")
    imp.add_argument("--llm", required=True, help="千问标注结果 jsonl")
    imp.add_argument("--annotator", default="LLM", help="预标记录署名（默认 LLM）")
    imp.add_argument("--today", default="20261225", help="record_id 日期前缀")
    imp.add_argument("--extensions", default=None, help="扩展枚举表路径（默认 64 registry）")
    imp.set_defaults(func=cmd_import_llm)

    purge = sub.add_parser(
        "purge-llm", help="删除错配的机器预标（仅 llm_coldstart，写 audit 快照）"
    )
    purge.add_argument("--task-id", action="append", required=True, help="要删的 task_id，可重复")
    purge.add_argument("--source", default="llm_coldstart", help="要删的来源（人工/仲裁来源拒绝）")
    purge.add_argument("--actor", default="admin", help="审计署名")
    purge.add_argument("--reason", required=True, help="删除原因（写 audit，必填）")
    purge.set_defaults(func=cmd_purge_llm)

    ext = sub.add_parser("enum", help="扩展枚举治理：seed / list / approve / reject")
    ext.add_argument("action", choices=["seed", "list", "approve", "reject"])
    ext.add_argument("name", nargs="?", default=None, help="approve/reject 时的类别名")
    ext.add_argument("--extensions", default=None, help="扩展枚举表路径")
    ext.set_defaults(func=cmd_enum)

    gen = sub.add_parser("gen", help="生成标注任务")
    gen.add_argument("--quota", type=int, default=1500)
    gen.add_argument("--today", default="20261224")
    gen.add_argument("--force", action="store_true")
    gen.add_argument("--strata", default=None, help='分层配额，如 "hit:900,rest:600"')
    gen.add_argument("--body-strata", action="store_true", help="层内优先有正文的事件")
    gen.add_argument("--tau-hi", type=float, default=None, help="覆盖 R1 门控阈值")
    gen.add_argument("--frames-dir", default=None, help=f"检索包目录，默认 {DEFAULT_FRAMES}")
    gen.set_defaults(func=cmd_gen)

    serve = sub.add_parser("serve", help="启动标注台")
    serve.add_argument("--port", type=int, default=8098)
    serve.add_argument(
        "--auth",
        default=None,
        help="annotators.json 路径；给出即对写操作校验 token（真实开标必须传）",
    )
    serve.set_defaults(func=cmd_serve)

    sub.add_parser("status", help="查看进度").set_defaults(func=cmd_status)
    sub.add_parser("audit", help="一致性 + 门禁体检").set_defaults(func=cmd_audit)

    exp = sub.add_parser("export", help="过门禁并导出 gold")
    exp.add_argument("--out", default=str(BASE / "out"))
    exp.add_argument("--dataset-id", default="gold_news_event")
    exp.set_defaults(func=cmd_export)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
