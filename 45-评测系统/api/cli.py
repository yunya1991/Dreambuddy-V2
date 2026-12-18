# -*- coding: utf-8 -*-
"""
cli.py — evalctl 门禁 CLI（P0-6 / P3-2 / P3-5 / SPEC §13.4）
============================================================
用法：
    evalctl gate --eval-id <id> [--wait [--timeout S] [--poll-interval S]]
    evalctl enforce --kind deploy|l0_settle --eval-id <id> [--approval-id <id>] [--require-approval]
    evalctl audit --eval-id <id>
    evalctl evidence --eval-id <id> [--out bundle.json]
    evalctl evidence --verify bundle.json [--require-signature]

退出码（CI / 部署脚本据此阻断，禁止解析日志判断，§13.4）：
    0 = PASS / 影子观测   2 = BLOCK   3 = INCONCLUSIVE   4 = ERROR（未知 id / 无报告 / 超时）

装配：
- 默认从环境变量 EVAL_PG_DSN 装配 PgRepo；未设置回退 FileRepo（跨进程持久化，见 storage/file_repo.py）
- `enforce` 的影子/实盘由 config/categories.yaml 的 gate.shadow 决定（唯一开关）
- 27 审批台账路径由 EVAL_APPROVALS_LOG 给定；未配置即视为无审批（fail-closed）
- 证据包签名密钥由 EVAL_EVIDENCE_KEY 注入（EVAL_EVIDENCE_SIGNER 标注签名主体）
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable, Sequence

from core.promotion_state import LEVELS
from storage.repo import EvalRepo

logger = logging.getLogger("evalctl")

EXIT_PASS = 0
EXIT_BLOCK = 2
EXIT_INCONCLUSIVE = 3
EXIT_ERROR = 4

VERDICT_EXIT = {
    "PASS": EXIT_PASS,
    "BLOCK": EXIT_BLOCK,
    "INCONCLUSIVE": EXIT_INCONCLUSIVE,
}


def _default_repo() -> EvalRepo:
    dsn = os.environ.get("EVAL_PG_DSN")
    if dsn:
        from storage.repo import PgRepo

        return PgRepo(dsn)
    # 无 PG：落文件库，保证 value-gate 与 deploy preflight 跨进程取得到同一报告
    from storage.file_repo import FileRepo

    return FileRepo()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="evalctl",
        description="45-评测系统门禁 CLI（§13.4：退出码即判定，禁止解析日志）",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    gate = sub.add_parser("gate", help="查询评测门禁判定并以退出码返回")
    gate.add_argument("--eval-id", required=True, help="评测受理返回的 eval_id")
    gate.add_argument(
        "--wait",
        action="store_true",
        help="未出分时轮询等待，直至出分或 --timeout 超时",
    )
    gate.add_argument("--timeout", type=float, default=60.0, help="--wait 最长等待秒数")
    gate.add_argument("--poll-interval", type=float, default=1.0, help="轮询间隔秒数")

    enforce = sub.add_parser("enforce", help="部署 / L0 沉淀门禁卡点（凭证 + 双凭证）")
    enforce.add_argument("--kind", required=True, choices=["deploy", "l0_settle"])
    enforce.add_argument("--eval-id", required=True, help="45 受理返回的 eval_id")
    enforce.add_argument("--approval-id", default=None, help="27 审批凭证 id（P3-4）")
    enforce.add_argument(
        "--require-approval",
        action="store_true",
        help="策略上线双凭证：必须同时持有 27 审批（SPEC §7）",
    )

    audit = sub.add_parser("audit", help="全链路审计查询：申请→执行→判定→门禁裁决")
    audit.add_argument("--eval-id", required=True, help="评测受理返回的 eval_id")

    evidence = sub.add_parser("evidence", help="证据包构建 / 离线验证（P4-1）")
    evidence.add_argument("--eval-id", default=None, help="构建证据包所用 eval_id")
    evidence.add_argument("--out", default=None, help="证据包落盘路径（JSON）")
    evidence.add_argument(
        "--archive", action="store_true", help="将证据包写入 WORM 对象存储（P4-2）"
    )
    evidence.add_argument("--verify", default=None, metavar="BUNDLE", help="离线验证本地证据包")
    evidence.add_argument(
        "--require-signature",
        action="store_true",
        help="离线验证时必须带签名（缺签名即失败）",
    )

    sandbox = sub.add_parser("sandbox", help="gVisor 沙箱运行环境检查（P4-3）")
    sandbox.add_argument(
        "--check", action="store_true", help="校验 sandbox.yaml 与 runsc/docker 可用性"
    )
    sandbox.add_argument(
        "--config", default=None, help="sandbox.yaml 路径（默认 config/sandbox.yaml）"
    )

    slo = sub.add_parser("slo", help="SLO 看板与告警：9 项 KPI + 积压/SLA 告警（P4-5）")
    slo.add_argument("--signals", default=None, help="外部 KPI 信号 JSON 文件")
    slo.add_argument("--config", default=None, help="slo.yaml 路径（默认 config/slo.yaml）")

    baseline = sub.add_parser("baseline", help="季度 baseline 回归报告（P4-6）")
    baseline.add_argument("--baseline", dest="baseline_eval_id", default=None, help="基线 eval_id")
    baseline.add_argument(
        "--candidate", dest="candidate_eval_id", default=None, help="候选 eval_id"
    )
    baseline.add_argument(
        "--config", default=None, help="baseline.yaml 路径（默认 config/baseline.yaml）"
    )
    baseline.add_argument("--tolerance", type=float, default=None, help="回归容差（默认取配置）")
    baseline.add_argument("--out", default=None, help="回归报告输出路径（JSON）")

    value_gate = sub.add_parser("value-gate", help="GR-F3 增量价值门禁：统计显著优于基线才放行")
    value_gate.add_argument("--registry", required=True, help="策略 baseline floor YAML 路径")
    value_gate.add_argument("--candidate", required=True, help="候选指标与置信区间 JSON 路径")
    value_gate.add_argument("--out", default=None, help="裁决证据输出路径（JSON）")
    value_gate.add_argument(
        "--register", action="store_true", help="pass 后将候选晋升为 baseline floor（需人确认）"
    )
    value_gate.add_argument(
        "--approved-by", default=None, help="baseline floor 晋级确认人/授权主体"
    )
    value_gate.add_argument(
        "--publish",
        action="store_true",
        help="把裁决落成 45 eval 报告（deploy preflight 凭 eval_id 取凭证）",
    )
    value_gate.add_argument("--purpose", default="deploy", help="发布用途：deploy / l0_settle")
    value_gate.add_argument("--eval-id", default=None, help="指定 eval_id（缺省按裁决内容派生）")

    floor_create = sub.add_parser(
        "floor-create", help="首次登记 baseline floor（须 --approved-by，不可静默覆盖）"
    )
    floor_create.add_argument("--candidate", required=True, help="基线候选指标 JSON 路径")
    floor_create.add_argument("--out", required=True, help="floor YAML 输出路径")
    floor_create.add_argument("--strategy-id", required=True, help="策略标识")
    floor_create.add_argument("--run-id", default="", help="基线 run_id（缺省取 candidate.run_id）")
    floor_create.add_argument("--approved-by", default="", help="登记确认人/授权主体（必填，D2）")
    floor_create.add_argument(
        "--directions", default="", help="指标方向：name=gte,name=lte（gte 越大越好）"
    )
    floor_create.add_argument("--min-n", type=int, default=100, help="最小样本量")
    floor_create.add_argument("--dry-run", action="store_true", help="只打印指标，不写 floor")

    optimize_gate = sub.add_parser("optimize-gate", help="GR-F6 优化防过拟合门禁：参数调优三态裁决")
    optimize_gate.add_argument("--journal", required=True, help="参数优化 journal JSON 路径")
    optimize_gate.add_argument("--out", default=None, help="样本外确认报告输出路径（JSON）")

    proposal_gate = sub.add_parser(
        "proposal-gate", help="G0 提案单门禁：自主提案最小 schema 校验（缺项不进沙箱）"
    )
    proposal_gate.add_argument("--proposal", required=True, help="提案单 JSON 路径")
    proposal_gate.add_argument("--out", default=None, help="校验报告输出路径（JSON）")

    case_gate = sub.add_parser(
        "case-admission-gate", help="GR-F5 反思准入门禁：4 维价值评估 + 认知四禁入"
    )
    case_gate.add_argument("--record", required=True, help="待入库经验/案例评估记录 JSON 路径")
    case_gate.add_argument("--out", default=None, help="评估记录输出路径（JSON）")

    live_consistency = sub.add_parser(
        "live-consistency", help="GR-F4 实盘一致性门禁：回测 vs 实盘/影子行为比对"
    )
    live_consistency.add_argument("--record", required=True, help="一致性比对记录 JSON 路径")
    live_consistency.add_argument("--out", default=None, help="比对报告输出路径（JSON）")

    sandbox_fidelity = sub.add_parser(
        "sandbox-fidelity", help="R2 沙箱逼真度自检：数据一致性 / 成本模型 / PIT 合规"
    )
    sandbox_fidelity.add_argument("--manifest", required=True, help="沙箱启动清单 JSON 路径")
    sandbox_fidelity.add_argument("--out", default=None, help="自检报告输出路径（JSON）")

    promotion = sub.add_parser(
        "promotion", help="G0→G4 晋级状态机：不可跳级 + G2 起人确认 + 证据 fail-closed"
    )
    promotion_sub = promotion.add_subparsers(dest="action", required=True)
    promote_advance = promotion_sub.add_parser("advance", help="推进一级（不可跳级）")
    promote_advance.add_argument(
        "--state", default=None, help="当前晋级状态 JSON；缺省用 --proposal-id 新建 G0 状态"
    )
    promote_advance.add_argument(
        "--proposal-id", default=None, help="新建状态时的提案标识（G0 提案单通过后登记）"
    )
    promote_advance.add_argument("--target", required=True, choices=list(LEVELS), help="目标等级")
    promote_advance.add_argument(
        "--evidence",
        default=None,
        help="门禁证据 JSON（门禁名 → pass/reject/insufficient-evidence）",
    )
    promote_advance.add_argument(
        "--confirmed-by", default=None, help="人确认主体（进入 G2 起必填，D4）"
    )
    promote_advance.add_argument("--out", default=None, help="推进后状态写回路径（JSON）")

    promote_rollback = promotion_sub.add_parser("rollback", help="降级/回退（必须留痕）")
    promote_rollback.add_argument("--state", required=True, help="当前晋级状态 JSON")
    promote_rollback.add_argument("--reason", default=None, help="回退原因（必填）")
    promote_rollback.add_argument("--to", default=None, choices=list(LEVELS), help="回退目标等级")
    promote_rollback.add_argument("--confirmed-by", default=None, help="回退确认人（可选）")
    promote_rollback.add_argument("--out", default=None, help="回退后状态写回路径（JSON）")
    return parser


def main(
    argv: Sequence[str] | None = None,
    repo: EvalRepo | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    out: Any = sys.stdout,
    shadow: bool | None = None,
    approvals: Callable[[str], bool] | None = None,
    audit_log: Any = None,
    clock: Callable[[], Any] | None = None,
) -> int:
    """入口：返回退出码（不调用 sys.exit，便于测试注入）。

    ``clock`` 供测试注入固定时钟，避免凭证 TTL 依赖真实时间导致测试随时间失效。
    """
    args = _build_parser().parse_args(argv)
    if repo is None:
        repo = _default_repo()

    if args.command == "gate":
        return _gate(args, repo, sleeper, out)
    if args.command == "enforce":
        return _enforce(args, repo, shadow, approvals, audit_log, out, clock)
    if args.command == "audit":
        return _audit(args, repo, audit_log, out)
    if args.command == "evidence":
        return _evidence(args, repo, out)
    if args.command == "sandbox":
        return _sandbox(args, out)
    if args.command == "slo":
        return _slo(args, repo, shadow, out)
    if args.command == "baseline":
        return _baseline(args, repo, out)
    if args.command == "value-gate":
        return _value_gate(args, repo, out, clock)
    if args.command == "floor-create":
        return _floor_create(args, out, clock)
    if args.command == "optimize-gate":
        return _optimize_gate(args, out, clock)
    if args.command == "proposal-gate":
        return _proposal_gate(args, out)
    if args.command == "case-admission-gate":
        return _case_admission_gate(args, out)
    if args.command == "live-consistency":
        return _live_consistency(args, out)
    if args.command == "sandbox-fidelity":
        return _sandbox_fidelity(args, out)
    if args.command == "promotion":
        return _promotion(args, out)
    print(f"未知命令: {args.command}", file=out)
    return EXIT_ERROR


def _gate(
    args: argparse.Namespace, repo: EvalRepo, sleeper: Callable[[float], None], out: Any
) -> int:
    eval_id: str = args.eval_id
    report = repo.get_report(eval_id)

    if report is None and args.wait:
        deadline = time.monotonic() + args.timeout
        while report is None and time.monotonic() < deadline:
            sleeper(args.poll_interval)
            report = repo.get_report(eval_id)
        if report is None:
            print(
                json.dumps(
                    {"eval_id": eval_id, "error": f"等待超时（{args.timeout}s 未出分）"},
                    ensure_ascii=False,
                ),
                file=out,
            )
            return EXIT_ERROR

    if report is None:
        # 未出分：区分“未知 id”与“已受理未出分”，均按 ERROR（§13.4 无中间态）
        request = repo.get_request(eval_id)
        error = (
            f"已受理（状态 {request.status}）但尚未出分；请使用 --wait 等待"
            if request is not None
            else "未知 eval_id"
        )
        print(json.dumps({"eval_id": eval_id, "error": error}, ensure_ascii=False), file=out)
        return EXIT_ERROR

    verdict: str = report["verdict"]
    print(
        json.dumps(
            {
                "eval_id": eval_id,
                "verdict": verdict,
                "score": report.get("score"),
                "n": report.get("n"),
                "block_reasons": report.get("block_reasons", []),
                "spec_hash": report.get("spec_hash"),
                "expires_at": report.get("expires_at"),
            },
            ensure_ascii=False,
        ),
        file=out,
    )
    return VERDICT_EXIT[verdict]


def _enforce(
    args: argparse.Namespace,
    repo: EvalRepo,
    shadow: bool | None,
    approvals: Callable[[str], bool] | None,
    audit_log: Any,
    out: Any,
    clock: Callable[[], Any] | None = None,
) -> int:
    from core.enforcement import Enforcer
    from core.gate import Gate
    from core.gateway import CategoriesConfig
    from integrations.approvals import ApprovalChecker
    from storage.audit import AuditLog

    effective_shadow = CategoriesConfig.load().gate_shadow if shadow is None else shadow
    checker = approvals if approvals is not None else ApprovalChecker()
    log = audit_log if audit_log is not None else AuditLog()

    decision = Enforcer(
        gate=Gate(repo=repo, clock=clock),
        audit=log,
        shadow=effective_shadow,
        approvals=checker,
        clock=clock,
    ).enforce(
        args.kind,
        args.eval_id,
        approval_id=args.approval_id,
        require_approval=args.require_approval,
    )
    # 退出码映射（§13.4）：未知 id / 无报告属 ERROR(4)；证据不足（verdict=INCONCLUSIVE）
    # 属 INCONCLUSIVE(3)，提示补数据而非否决；其余拒绝属 BLOCK(2)。
    # JSON 的 exit_code 必须与进程 rc 一致，避免部署脚本与 JSON 消费者口径分裂。
    if decision.allowed:
        rc = EXIT_PASS
    elif any("unknown_eval_id" in r or "no_report" in r for r in decision.reasons):
        rc = EXIT_ERROR
    elif any("verdict=INCONCLUSIVE" in r for r in decision.reasons):
        rc = EXIT_INCONCLUSIVE
    else:
        rc = EXIT_BLOCK
    payload = decision.to_dict()
    payload["exit_code"] = rc
    print(json.dumps(payload, ensure_ascii=False), file=out)
    return rc


def _audit(args: argparse.Namespace, repo: EvalRepo, audit_log: Any, out: Any) -> int:
    from core.audit_trace import TraceError, trace
    from storage.audit import AuditLog

    log = audit_log if audit_log is not None else AuditLog()
    try:
        payload = trace(repo, args.eval_id, log)
    except TraceError as exc:
        print(
            json.dumps({"eval_id": args.eval_id, "error": str(exc)}, ensure_ascii=False), file=out
        )
        return EXIT_ERROR
    print(json.dumps(payload, ensure_ascii=False, default=str), file=out)
    return EXIT_PASS


def _evidence(args: argparse.Namespace, repo: EvalRepo, out: Any) -> int:
    """证据包构建 / 离线验证（P4-1：哈希链 + Merkle 根 + HMAC 签名）。"""
    from storage.evidence import (
        DEFAULT_SIGNER,
        EvidenceError,
        build_bundle,
        verify_bundle,
    )

    key = os.environ.get("EVAL_EVIDENCE_KEY")
    signer = os.environ.get("EVAL_EVIDENCE_SIGNER", DEFAULT_SIGNER)

    if args.verify:
        path = Path(args.verify)
        if not path.is_file():
            print(json.dumps({"error": f"证据包不存在: {path}"}, ensure_ascii=False), file=out)
            return EXIT_ERROR
        try:
            bundle = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(json.dumps({"error": f"证据包解析失败: {exc}"}, ensure_ascii=False), file=out)
            return EXIT_ERROR
        result = verify_bundle(bundle, key=key, require_signature=args.require_signature)
        print(
            json.dumps(
                {"ok": result.ok, "signed": result.signed, "reasons": result.reasons},
                ensure_ascii=False,
            ),
            file=out,
        )
        return EXIT_PASS if result.ok else EXIT_ERROR

    if not args.eval_id:
        print(
            json.dumps(
                {"error": "需指定 --eval-id（构建）或 --verify（离线验证）"}, ensure_ascii=False
            ),
            file=out,
        )
        return EXIT_ERROR

    try:
        bundle = build_bundle(repo, args.eval_id, key=key, signer=signer)
    except EvidenceError as exc:
        print(
            json.dumps({"eval_id": args.eval_id, "error": str(exc)}, ensure_ascii=False), file=out
        )
        return EXIT_ERROR

    if args.out:
        Path(args.out).write_text(
            json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    archived = None
    if args.archive:
        from storage.object_store import ObjectStoreError, archive_bundle, build_store

        try:
            archived = archive_bundle(build_store(), bundle, eval_id=args.eval_id)
        except ObjectStoreError as exc:
            print(
                json.dumps({"eval_id": args.eval_id, "error": str(exc)}, ensure_ascii=False),
                file=out,
            )
            return EXIT_ERROR

    print(
        json.dumps(
            {
                "eval_id": args.eval_id,
                "run_id": bundle["run_id"],
                "chain_entries": len(bundle["chain"]),
                "merkle_root": bundle["merkle_root"],
                "signed_by": (bundle["signature"] or {}).get("signed_by"),
                "out": args.out,
                "archive": archived,
            },
            ensure_ascii=False,
        ),
        file=out,
    )
    return EXIT_PASS


def _sandbox(args: argparse.Namespace, out: Any) -> int:
    """沙箱运行环境检查（P4-3）：策略合法性 + runtime 可用性，fail-closed。"""
    from core.sandbox import SandboxError, SandboxPolicy, check_runtime

    config_path = args.config or os.environ.get("EVAL_SANDBOX_CONFIG")
    try:
        policy = SandboxPolicy.load(config_path) if config_path else SandboxPolicy.load()
        result = check_runtime(policy)
    except SandboxError as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=out)
        return EXIT_ERROR
    print(json.dumps(result, ensure_ascii=False), file=out)
    return EXIT_PASS if result["ok"] else EXIT_ERROR


def _slo(args: argparse.Namespace, repo: EvalRepo, shadow: bool | None, out: Any) -> int:
    """SLO 看板（P4-5）：9 项 KPI + 积压/SLA 告警；信号文件非法即报错。"""
    from core.slo import SLOConfig, SLODashboard

    try:
        config = SLOConfig.load(args.config) if args.config else SLOConfig.load()
        signals = None
        if args.signals:
            with open(args.signals, encoding="utf-8") as handle:
                signals = json.load(handle)
        snapshot = SLODashboard(repo=repo, config=config, shadow=shadow).snapshot(signals=signals)
    except (OSError, TypeError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=out)
        return EXIT_ERROR
    print(json.dumps(snapshot, ensure_ascii=False), file=out)
    return EXIT_PASS


def _baseline(args: argparse.Namespace, repo: EvalRepo, out: Any) -> int:
    """季度 baseline 回归（P4-6）：单对直比或按 golden set 配置批量生成报告。"""
    from core.baseline import BaselineConfig, BaselineError, GoldenCase, build_regression_report

    verdict_codes = {"OK": EXIT_PASS, "REGRESSION": EXIT_BLOCK, "INCONCLUSIVE": EXIT_INCONCLUSIVE}
    try:
        if args.baseline_eval_id or args.candidate_eval_id:
            if not (args.baseline_eval_id and args.candidate_eval_id):
                raise BaselineError("--baseline 与 --candidate 必须成对提供")
            tolerance = 0.0 if args.tolerance is None else args.tolerance
            config = BaselineConfig(
                tolerance=tolerance,
                cases=(
                    GoldenCase(
                        "adhoc", args.baseline_eval_id, args.candidate_eval_id, args.tolerance
                    ),
                ),
            )
        else:
            config = BaselineConfig.load(args.config) if args.config else BaselineConfig.load()
            if args.tolerance is not None:
                config = BaselineConfig(tolerance=args.tolerance, cases=config.cases)
            if not config.cases:
                raise BaselineError("未提供 --baseline/--candidate，且配置没有任何 cases")

        reports: dict[str, Any] = {}
        for case in config.cases:
            for eval_id in (case.baseline_eval_id, case.candidate_eval_id):
                if eval_id in reports:
                    continue
                report = repo.get_report(eval_id)
                if report is None:
                    raise BaselineError(f"未知 eval_id：{eval_id}")
                reports[eval_id] = report

        payload = build_regression_report(config, reports)
        if args.out:
            Path(args.out).write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
    except (OSError, TypeError, ValueError, LookupError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=out)
        return EXIT_ERROR

    print(json.dumps(payload, ensure_ascii=False), file=out)
    return verdict_codes[payload["verdict"]]


def _value_gate(
    args: argparse.Namespace,
    repo: EvalRepo,
    out: Any,
    clock: Callable[[], Any] | None = None,
) -> int:
    """GR-F3：统计三态增量价值裁决；登记基线须人确认，--publish 才进凭证链。"""
    from core.incremental_value import BaselineFloorRegistry, publish_report

    verdict_codes = {
        "pass": EXIT_PASS,
        "reject": EXIT_BLOCK,
        "insufficient-evidence": EXIT_INCONCLUSIVE,
    }
    try:
        candidate = json.loads(Path(args.candidate).read_text(encoding="utf-8"))
        registry = BaselineFloorRegistry.load(args.registry, clock=clock)
        payload = registry.evaluate(candidate)
        if args.register:
            registry.register(payload, approved_by=args.approved_by or "", clock=clock)
            payload["registered"] = True
        if args.publish:
            payload["eval_id"] = publish_report(
                repo,
                payload,
                eval_id=args.eval_id,
                purpose=args.purpose,
                clock=clock,
            )
        if args.out:
            Path(args.out).write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
    except (OSError, TypeError, ValueError, LookupError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=out)
        return EXIT_ERROR

    print(json.dumps(payload, ensure_ascii=False), file=out)
    return verdict_codes[payload["verdict"]]


def _optimize_gate(
    args: argparse.Namespace,
    out: Any,
    clock: Callable[[], Any] | None = None,
) -> int:
    """GR-F6：参数优化防过拟合三态裁决；非 pass 阻断晋级。"""
    from core.optimization_gate import judge

    verdict_codes = {
        "pass": EXIT_PASS,
        "reject": EXIT_BLOCK,
        "insufficient-evidence": EXIT_INCONCLUSIVE,
    }
    try:
        journal = json.loads(Path(args.journal).read_text(encoding="utf-8"))
        payload = judge(journal, clock=clock)
        if args.out:
            Path(args.out).write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
    except (OSError, TypeError, ValueError, LookupError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=out)
        return EXIT_ERROR

    print(json.dumps(payload, ensure_ascii=False), file=out)
    return verdict_codes[payload["verdict"]]


def _proposal_gate(args: argparse.Namespace, out: Any) -> int:
    """G0：提案单最小 schema 校验；缺项/定性预期即阻断进入沙箱。"""
    from core.proposal_gate import judge

    try:
        proposal = json.loads(Path(args.proposal).read_text(encoding="utf-8"))
        payload = judge(proposal)
        if args.out:
            Path(args.out).write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
    except (OSError, TypeError, ValueError, LookupError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=out)
        return EXIT_ERROR

    print(json.dumps(payload, ensure_ascii=False), file=out)
    return EXIT_PASS if payload["ok"] else EXIT_BLOCK


def _case_admission_gate(args: argparse.Namespace, out: Any) -> int:
    """GR-F5：4 维价值评估 + 认知四禁入；非 pass 不得入库。"""
    from core.reflection_gate import judge

    verdict_codes = {
        "pass": EXIT_PASS,
        "reject": EXIT_BLOCK,
        "insufficient-evidence": EXIT_INCONCLUSIVE,
    }
    try:
        record = json.loads(Path(args.record).read_text(encoding="utf-8"))
        payload = judge(record)
        if args.out:
            Path(args.out).write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
    except (OSError, TypeError, ValueError, LookupError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=out)
        return EXIT_ERROR

    print(json.dumps(payload, ensure_ascii=False), file=out)
    return verdict_codes[payload["verdict"]]


def _live_consistency(args: argparse.Namespace, out: Any) -> int:
    """GR-F4：回测/实盘行为一致性三态裁决；reject 触发降级/回滚。"""
    from core.consistency_gate import judge

    verdict_codes = {
        "pass": EXIT_PASS,
        "reject": EXIT_BLOCK,
        "insufficient-evidence": EXIT_INCONCLUSIVE,
    }
    try:
        record = json.loads(Path(args.record).read_text(encoding="utf-8"))
        payload = judge(record)
        if args.out:
            Path(args.out).write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
    except (OSError, TypeError, ValueError, LookupError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=out)
        return EXIT_ERROR

    print(json.dumps(payload, ensure_ascii=False), file=out)
    return verdict_codes[payload["verdict"]]


def _sandbox_fidelity(args: argparse.Namespace, out: Any) -> int:
    """R2：沙箱逼真度自检三态裁决；非 pass 拒绝沙箱结果作为晋级证据。"""
    from core.sandbox_fidelity import judge

    verdict_codes = {
        "pass": EXIT_PASS,
        "reject": EXIT_BLOCK,
        "insufficient-evidence": EXIT_INCONCLUSIVE,
    }
    try:
        manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
        payload = judge(manifest)
        if args.out:
            Path(args.out).write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
    except (OSError, TypeError, ValueError, LookupError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=out)
        return EXIT_ERROR

    print(json.dumps(payload, ensure_ascii=False), file=out)
    return verdict_codes[payload["verdict"]]


def _promotion(args: argparse.Namespace, out: Any) -> int:
    """G0→G4 晋级状态机：证据 fail-closed，G2 起人确认，不可跳级（SPEC §5 / 评审 D4）。"""
    from core.promotion_state import PromotionError, advance, new_state, rollback

    try:
        if args.action == "advance":
            evidence: Any = {}
            if args.evidence:
                evidence = json.loads(Path(args.evidence).read_text(encoding="utf-8"))
            if args.state:
                state = json.loads(Path(args.state).read_text(encoding="utf-8"))
            elif args.proposal_id:
                state = new_state(args.proposal_id)
            else:
                raise PromotionError("需指定 --state（继续）或 --proposal-id（新建 G0 状态）")
            payload = advance(state, args.target, evidence=evidence, confirmed_by=args.confirmed_by)
        else:
            state = json.loads(Path(args.state).read_text(encoding="utf-8"))
            payload = rollback(state, args.reason, to=args.to, confirmed_by=args.confirmed_by)
        if args.out:
            Path(args.out).write_text(
                json.dumps(payload["state"], ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
    except (OSError, TypeError, ValueError, LookupError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=out)
        return EXIT_ERROR

    print(json.dumps(payload, ensure_ascii=False), file=out)
    if payload["verdict"] in ("advanced", "rolled_back"):
        return EXIT_PASS
    if payload.get("blocking_class") == "insufficient-evidence":
        return EXIT_INCONCLUSIVE
    return EXIT_BLOCK


def _floor_create(
    args: argparse.Namespace,
    out: Any,
    clock: Callable[[], Any] | None = None,
) -> int:
    """首次登记 baseline floor：candidate JSON + approved_by → floor YAML（不可覆盖）。"""
    from core.incremental_value import BaselineFloorRegistry

    try:
        candidate = json.loads(Path(args.candidate).read_text(encoding="utf-8"))
        directions: dict[str, str] = {}
        for item in str(args.directions or "").split(","):
            item = item.strip()
            if not item:
                continue
            if "=" not in item:
                raise ValueError(f"--directions 须为 name=gte/lte：{item}")
            name, direction = item.split("=", 1)
            directions[name.strip()] = direction.strip()
        raw_metrics = candidate.get("metrics")
        if not isinstance(raw_metrics, dict) or not raw_metrics:
            raise ValueError("candidate.metrics 必须是非空映射")
        metrics: dict[str, dict] = {}
        for name, raw in raw_metrics.items():
            if not isinstance(raw, dict):
                raise ValueError(f"candidate.metrics.{name} 必须是映射")
            item = dict(raw)
            if name in directions:
                item["direction"] = directions[name]
            metrics[name] = item
        if not any(m.get("direction") for m in metrics.values()):
            raise ValueError("须通过 --directions 为指标指定 gte/lte")

        run_id = args.run_id or str(candidate.get("run_id") or "")
        if args.dry_run:
            print(
                json.dumps(
                    {
                        "dry_run": True,
                        "strategy_id": args.strategy_id,
                        "run_id": run_id,
                        "metrics": metrics,
                    },
                    ensure_ascii=False,
                ),
                file=out,
            )
            return EXIT_PASS

        approver = (args.approved_by or "").strip()
        if not approver:
            raise ValueError("首次登记必须提供 --approved-by（D2 人确认）")
        registry = BaselineFloorRegistry.create(
            Path(args.out),
            strategy_id=args.strategy_id,
            run_id=run_id,
            approved_by=approver,
            metrics=metrics,
            min_n=int(args.min_n),
            clock=clock,
        )
        print(
            json.dumps(
                {
                    "registered": True,
                    "path": str(Path(args.out)),
                    "strategy_id": registry.strategy_id,
                    "run_id": registry.run_id,
                    "approved_by": registry.approved_by,
                    "metrics": registry.metrics,
                },
                ensure_ascii=False,
            ),
            file=out,
        )
        return EXIT_PASS
    except (OSError, TypeError, ValueError, LookupError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=out)
        return EXIT_ERROR


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
