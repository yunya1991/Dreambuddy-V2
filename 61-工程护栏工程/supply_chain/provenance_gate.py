#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""provenance_gate.py — GR-L2-005 / E-H3 供应链三方绑定证据门禁。

口径（45 SPEC §5.3 E-H3）：
    commit_sha ↔ build_digest ↔ SBOM subject digest 一致，且 attestation 可验证。

本模块是**证据绑定校验器**，不重新实现 45 的 E-H3 裁决，也不信任调用方自报的
`attestation_verified=true`：
  1. 现场重算制品与 SBOM 文件 sha256（不信任传入 digest）；
  2. 从 CycloneDX `metadata.component` 读取 SBOM 所描述的 subject digest
     （Syft 写入 version=sha256:<artifact>，兼容 hashes 字段）；
  3. 从 Sigstore bundle 的 DSSE envelope 解出 in-toto statement，核对
     subject / predicateType / commit_sha / artifact_digest / sbom_digest；
  4. 调 cosign 验证签名：默认 `blob` 模式验 **predicate 文件**（`verify-blob`），
     也支持 `in-toto` 模式验制品 attestation（`verify-blob-attestation`）；
     cosign 缺失、超时、非零退出一律 fail-closed（signature_verified=False）。

为什么签名 predicate 而非直接签 529MB 制品（2026-12-14 实测）：
  cosign v3.1.6 `verify-blob-attestation` 对 >128MiB 制品报
  `size of layer exceeded the limit (134217728)`；`verify-blob` 无此限制且实测
  529MB 通过。签名 predicate（含 artifact_digest/sbom_digest/commit_sha）在密码学上
  等价绑定三方，制品与 SBOM 本身仍由门禁现场重算 sha256 比对，完整性不降级。

工具链选型（2026-12-14 实测，详见 acceptance/20261214_gr_l2_005_sbom_toolchain/）：
  - SBOM：Syft CycloneDX JSON（多生态；但 range requirements 不解析，需 CI 先
    生成可解析依赖源或对解析覆盖率做单独门禁，不能把空 SBOM 当完整）；
  - 签名：cosign 本地密钥 + 无 Rekor signing-config（私有非 Enterprise 仓库
    不可用 GitHub Artifact Attestations，API 404 实测；公钥/私钥托管属人工决策）。

退出码：0=绑定与验签通过；1=证据不满足（阻断）；2=输入/解析/IO 错误（fail-closed）。
"""

from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PREDICATE_TYPE = "https://dreambuddy.dev/provenance/v1"
EVIDENCE_SCHEMA = "dreambuddy.provenance-evidence.v1"
PREDICATE_VERSION = 1
BUILDER = "dreambuddy-61-provenance-gate"

COMMIT_RE = re.compile(r"^[0-9a-fA-F]{40}$")
SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")

# 判定码与 45 E-H3 的三种失败语义保持可映射（commit/digest/attestation）
PROV_COMMIT_INVALID = "PROV_COMMIT_INVALID"
PROV_COMMIT_MISMATCH = "PROV_COMMIT_MISMATCH"
PROV_SBOM_SUBJECT_MISSING = "PROV_SBOM_SUBJECT_MISSING"
PROV_SBOM_SUBJECT_MISMATCH = "PROV_SBOM_SUBJECT_MISMATCH"
PROV_SBOM_DIGEST_MISMATCH = "PROV_SBOM_DIGEST_MISMATCH"
PROV_SBOM_EMPTY = "PROV_SBOM_EMPTY"
PROV_SBOM_TOO_FEW_COMPONENTS = "PROV_SBOM_TOO_FEW_COMPONENTS"
PROV_ATTESTATION_SUBJECT_MISMATCH = "PROV_ATTESTATION_SUBJECT_MISMATCH"
PROV_PREDICATE_ARTIFACT_MISMATCH = "PROV_PREDICATE_ARTIFACT_MISMATCH"
PROV_PREDICATE_TYPE_MISMATCH = "PROV_PREDICATE_TYPE_MISMATCH"
PROV_ATTESTATION_INVALID = "PROV_ATTESTATION_INVALID"


class EvidenceError(ValueError):
    """证据文件/字段缺失或格式非法；调用方按 rc=2 处理（fail-closed）。"""

    def __init__(self, message: str, *, code: str = "PROV_EVIDENCE_INVALID") -> None:
        super().__init__(message)
        self.code = code


def _normalize_sha256(value: Any) -> str:
    """接受 `sha256:<hex>` 或裸 64-hex，统一为小写 `sha256:<hex>`；非法抛错。"""
    if not isinstance(value, str):
        raise EvidenceError("digest 必须是字符串")
    raw = value.strip().lower()
    if raw.startswith("sha256:"):
        raw = raw[len("sha256:") :]
    if not re.fullmatch(r"[0-9a-f]{64}", raw):
        raise EvidenceError(f"非法 sha256 digest: {value!r}")
    return f"sha256:{raw}"


def sha256_file(path: str | Path, *, chunk_size: int = 1024 * 1024) -> str:
    """流式计算文件 sha256，返回 `sha256:<hex>`。"""
    file_path = Path(path)
    digest = hashlib.sha256()
    try:
        with file_path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(chunk_size), b""):
                digest.update(chunk)
    except OSError as exc:
        raise EvidenceError(f"无法读取制品 {file_path}: {exc}") from exc
    return f"sha256:{digest.hexdigest()}"


def build_predicate(commit_sha: str, artifact_digest: str, sbom_digest: str) -> dict[str, Any]:
    """构造确定性 in-toto predicate（不含时间戳，便于复现与审查）。"""
    if not isinstance(commit_sha, str) or not COMMIT_RE.fullmatch(commit_sha.strip()):
        raise EvidenceError(f"commit_sha 必须是 40 位十六进制 SHA，得到 {commit_sha!r}")
    artifact = _normalize_sha256(artifact_digest)
    sbom = _normalize_sha256(sbom_digest)
    return {
        "predicate_version": PREDICATE_VERSION,
        "commit_sha": commit_sha.strip().lower(),
        "artifact_digest": artifact,
        "sbom_digest": sbom,
        "builder": BUILDER,
    }


def _component_subject(component: Any) -> str | None:
    if not isinstance(component, dict):
        return None
    version = component.get("version")
    if isinstance(version, str) and version.strip():
        try:
            return _normalize_sha256(version)
        except EvidenceError:
            pass
    hashes = component.get("hashes")
    if isinstance(hashes, list):
        for item in hashes:
            if not isinstance(item, dict):
                continue
            alg = str(item.get("alg") or "").upper().replace("-", "")
            content = item.get("content")
            if alg == "SHA256" and isinstance(content, str):
                try:
                    return _normalize_sha256(content)
                except EvidenceError:
                    continue
    return None


def sbom_subject_digest(sbom_doc: dict[str, Any]) -> str:
    """提取 SBOM 所描述制品的 digest。

    Syft 对文件/目录归档扫描时写入 `metadata.component.version = sha256:<hex>`；
    标准 CycloneDX 也可能使用 `metadata.component.hashes[]`。
    """
    if not isinstance(sbom_doc, dict):
        raise EvidenceError("SBOM 根节点必须是 JSON 对象")
    metadata = sbom_doc.get("metadata")
    component = metadata.get("component") if isinstance(metadata, dict) else None
    subject = _component_subject(component)
    if subject:
        return subject
    raise EvidenceError(
        "SBOM 缺少 metadata.component.version/hashes 中的 subject digest；"
        "请用 syft 直接扫描制品文件（而非仅扫描目录）",
        code=PROV_SBOM_SUBJECT_MISSING,
    )


def decode_attestation_statement(bundle: dict[str, Any]) -> dict[str, Any]:
    """从 Sigstore bundle（DSSE envelope）解出 in-toto Statement；也接受裸 statement。"""
    if not isinstance(bundle, dict):
        raise EvidenceError("attestation bundle 必须是 JSON 对象")
    if str(bundle.get("_type", "")).startswith("https://in-toto.io/Statement"):
        return bundle
    envelope = bundle.get("dsseEnvelope")
    if not isinstance(envelope, dict):
        raise EvidenceError("bundle 缺少 dsseEnvelope（既不是 Sigstore bundle 也不是裸 statement）")
    if envelope.get("payloadType") not in (None, "application/vnd.in-toto+json"):
        raise EvidenceError(f"不支持的 DSSE payloadType: {envelope.get('payloadType')!r}")
    payload = envelope.get("payload")
    if not isinstance(payload, str):
        raise EvidenceError("dsseEnvelope.payload 缺失")
    try:
        raw = base64.b64decode(payload, validate=True)
        statement = json.loads(raw.decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvidenceError(f"DSSE payload 解码失败: {exc}") from exc
    if not isinstance(statement, dict) or "subject" not in statement:
        raise EvidenceError("DSSE payload 不是合法 in-toto statement（缺少 subject）")
    return statement


def statement_subject_digest(statement: dict[str, Any]) -> str | None:
    """提取 in-toto statement 首个 subject 的 sha256；blob 模式无 subject 返回 None。"""
    subjects = statement.get("subject")
    if not isinstance(subjects, list) or not subjects:
        return None
    first = subjects[0]
    if not isinstance(first, dict):
        return None
    digests = first.get("digest")
    if not isinstance(digests, dict):
        return None
    value = digests.get("sha256")
    if not isinstance(value, str):
        return None
    try:
        return _normalize_sha256(value)
    except EvidenceError:
        return None


def _issue(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


def judge_binding(
    *,
    expected_commit: str,
    artifact_digest: str,
    sbom_doc: dict[str, Any],
    sbom_digest: str,
    predicate: dict[str, Any],
    predicate_type: str | None = PREDICATE_TYPE,
    attested_subject_digest: str | None = None,
    check_subject: bool = False,
    min_components: int = 1,
    signature_verified: bool,
) -> list[dict[str, str]]:
    """核对三方绑定，返回问题列表；空列表 = 通过。纯函数，便于测试与复用。

    `predicate` 在 blob 模式来自签名的 predicate.json；in-toto 模式来自 DSSE statement。
    `check_subject=True` 时额外核对 in-toto subject（blob 模式无 subject，不检查）。
    """
    issues: list[dict[str, str]] = []

    if not isinstance(expected_commit, str) or not COMMIT_RE.fullmatch(expected_commit.strip()):
        issues.append(_issue(PROV_COMMIT_INVALID, "expected commit_sha 必须是 40 位十六进制 SHA"))
    else:
        attested_commit = str(predicate.get("commit_sha") or "").lower()
        if attested_commit != expected_commit.strip().lower():
            issues.append(
                _issue(
                    PROV_COMMIT_MISMATCH,
                    f"attestation commit={attested_commit!r} != 期望 {expected_commit!r}",
                )
            )

    if predicate_type != PREDICATE_TYPE:
        issues.append(
            _issue(
                PROV_PREDICATE_TYPE_MISMATCH,
                f"predicateType={predicate_type!r} != {PREDICATE_TYPE!r}",
            )
        )

    try:
        actual_artifact = _normalize_sha256(artifact_digest)
    except EvidenceError:
        actual_artifact = ""
        issues.append(_issue(PROV_ATTESTATION_SUBJECT_MISMATCH, "制品 sha256 无法解析"))

    try:
        sbom_subject = sbom_subject_digest(sbom_doc)
    except EvidenceError as exc:
        code = exc.code if exc.code == PROV_SBOM_SUBJECT_MISSING else PROV_SBOM_SUBJECT_MISMATCH
        issues.append(_issue(code, str(exc)))
        sbom_subject = None
    if sbom_subject and actual_artifact and sbom_subject != actual_artifact:
        issues.append(
            _issue(
                PROV_SBOM_SUBJECT_MISMATCH,
                f"SBOM subject={sbom_subject} != 制品 digest={actual_artifact}",
            )
        )

    components = sbom_doc.get("components")
    component_count = len(components) if isinstance(components, list) else 0
    if component_count == 0:
        issues.append(
            _issue(
                PROV_SBOM_EMPTY,
                "SBOM components 为空：扫描器零发现（range 依赖/错误扫描范围均会导致），不得视为完整 SBOM",
            )
        )
    elif component_count < min_components:
        issues.append(
            _issue(
                PROV_SBOM_TOO_FEW_COMPONENTS,
                f"SBOM 组件数 {component_count} < 下限 {min_components}（完整性存疑，需人工核查扫描范围）",
            )
        )

    if check_subject and actual_artifact and attested_subject_digest != actual_artifact:
        issues.append(
            _issue(
                PROV_ATTESTATION_SUBJECT_MISMATCH,
                f"attestation subject={attested_subject_digest!r} != 制品 digest={actual_artifact}",
            )
        )

    if actual_artifact and predicate.get("artifact_digest") != actual_artifact:
        issues.append(
            _issue(
                PROV_PREDICATE_ARTIFACT_MISMATCH,
                f"predicate.artifact_digest={predicate.get('artifact_digest')!r} != {actual_artifact}",
            )
        )

    try:
        actual_sbom_digest = _normalize_sha256(sbom_digest)
    except EvidenceError:
        actual_sbom_digest = ""
    if not actual_sbom_digest or predicate.get("sbom_digest") != actual_sbom_digest:
        issues.append(
            _issue(
                PROV_SBOM_DIGEST_MISMATCH,
                "predicate.sbom_digest 与现场重算的 SBOM 文件 sha256 不一致",
            )
        )

    if not signature_verified:
        issues.append(
            _issue(PROV_ATTESTATION_INVALID, "cosign attestation 验签失败或无法验证（fail-closed）")
        )

    return issues


def verify_cosign_signature(
    *,
    cosign_bin: str | Path,
    public_key: str | Path,
    signed_file: str | Path,
    bundle: str | Path,
    mode: str = "blob",
    trusted_root: str | Path | None = None,
    timeout: float = 120.0,
) -> tuple[bool, str]:
    """调 cosign 验签；任何异常都返回 (False, detail)。

    mode=blob：`verify-blob` 验证 predicate 文件（推荐，无制品大小限制）；
    mode=in-toto：`verify-blob-attestation --type <PREDICATE_TYPE>` 验证制品 attestation。
    """
    if mode not in ("blob", "in-toto"):
        return False, f"未知验签模式: {mode}"
    command = [
        str(cosign_bin),
        "verify-blob" if mode == "blob" else "verify-blob-attestation",
        "--key",
        str(public_key),
        "--bundle",
        str(bundle),
        "--insecure-ignore-tlog",
    ]
    if mode == "in-toto":
        command.extend(["--type", PREDICATE_TYPE])
    if trusted_root is not None:
        command.extend(["--trusted-root", str(trusted_root)])
    command.append(str(signed_file))
    try:
        completed = subprocess.run(  # noqa: S603 — 参数数组，无 shell；二进制路径由 CI 固定
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        return False, f"cosign 不存在: {cosign_bin}"
    except subprocess.TimeoutExpired:
        return False, f"cosign 验证超时（{timeout}s）"
    except OSError as exc:
        return False, f"cosign 调用失败: {exc}"
    detail = (completed.stdout or "") + (completed.stderr or "")
    detail = detail.strip()[-2000:]
    return completed.returncode == 0, detail


def _load_json(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise EvidenceError(f"无法读取{label} {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise EvidenceError(f"{label} 不是合法 JSON {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise EvidenceError(f"{label} 根节点必须是 JSON 对象: {path}")
    return value


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="GR-L2-005 E-H3 三方绑定证据门禁")
    sub = parser.add_subparsers(dest="command", required=True)
    verify = sub.add_parser("verify", help="验证 commit↔artifact↔SBOM↔attestation 绑定")
    verify.add_argument("--commit", required=True, help="期望的 commit SHA（40 位）")
    verify.add_argument("--artifact", required=True, help="构建制品文件（如 git archive tar）")
    verify.add_argument("--sbom", required=True, help="CycloneDX SBOM JSON")
    verify.add_argument(
        "--predicate",
        required=True,
        help="签名的 provenance predicate JSON（blob 模式即被签文件）",
    )
    verify.add_argument("--attestation", required=True, help="cosign Sigstore bundle JSON")
    verify.add_argument("--public-key", required=True, help="cosign 公钥文件（cosign.pub）")
    verify.add_argument(
        "--cosign", default="cosign", help="cosign 可执行文件（默认 PATH 中的 cosign）"
    )
    verify.add_argument(
        "--mode",
        choices=("blob", "in-toto"),
        default="blob",
        help="blob=验 predicate 文件（推荐）；in-toto=验制品 attestation（大制品有 128MiB 限制）",
    )
    verify.add_argument("--trusted-root", default=None, help="可选：离线 trusted_root.jsonl")
    verify.add_argument(
        "--min-components",
        type=int,
        default=1,
        help="SBOM 最少组件数（默认 1，仅防零发现；完整性下限需按基线另行标定）",
    )
    verify.add_argument(
        "--evidence-out",
        default=None,
        help="可选：证据 JSON 写出路径",
    )

    build = sub.add_parser("build-predicate", help="现场重算 artifact/SBOM digest 并生成 predicate")
    build.add_argument("--commit", required=True, help="commit SHA（40 位）")
    build.add_argument("--artifact", required=True, help="构建制品文件")
    build.add_argument("--sbom", required=True, help="CycloneDX SBOM JSON")
    build.add_argument("--out", required=True, help="predicate.json 写出路径")
    return parser


def _run_build_predicate(args: argparse.Namespace) -> int:
    try:
        artifact_path = Path(args.artifact)
        sbom_path = Path(args.sbom)
        if not artifact_path.is_file():
            raise EvidenceError(f"制品文件不存在: {artifact_path}")
        if not sbom_path.is_file():
            raise EvidenceError(f"SBOM 文件不存在: {sbom_path}")
        predicate = build_predicate(
            args.commit,
            sha256_file(artifact_path),
            sha256_file(sbom_path),
        )
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(predicate, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
    except (EvidenceError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(
        json.dumps({"ok": True, "out": str(out_path), "predicate": predicate}, ensure_ascii=False)
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "build-predicate":
        return _run_build_predicate(args)
    if args.command != "verify":  # pragma: no cover - argparse 已限制
        return 2

    try:
        artifact_path = Path(args.artifact)
        sbom_path = Path(args.sbom)
        predicate_path = Path(args.predicate)
        bundle_path = Path(args.attestation)
        for path, label in (
            (artifact_path, "制品"),
            (sbom_path, "SBOM"),
            (predicate_path, "predicate"),
            (bundle_path, "attestation"),
            (Path(args.public_key), "cosign 公钥"),
        ):
            if not path.is_file():
                raise EvidenceError(f"{label}文件不存在: {path}")

        artifact_digest = sha256_file(artifact_path)
        sbom_digest = sha256_file(sbom_path)
        sbom_doc = _load_json(sbom_path, "SBOM")
        predicate_doc = _load_json(predicate_path, "predicate")
        if args.mode == "in-toto":
            bundle = _load_json(bundle_path, "attestation bundle")
            statement = decode_attestation_statement(bundle)
            predicate = statement.get("predicate")
            if not isinstance(predicate, dict):
                raise EvidenceError("in-toto statement 缺少 predicate 对象")
            predicate_type = statement.get("predicateType")
            attested_subject = statement_subject_digest(statement)
            # 签名的是 statement 内 predicate；磁盘 --predicate 必须与其一致（防替换）
            if predicate != predicate_doc:
                raise EvidenceError("--predicate 与 attestation 内 predicate 不一致")
            signed_file = artifact_path
        else:
            predicate = predicate_doc
            predicate_type = PREDICATE_TYPE  # blob 模式无 predicateType 字段，由本门禁 schema 固定
            attested_subject = None
            signed_file = predicate_path
    except EvidenceError as exc:
        print(
            json.dumps({"ok": False, "error": str(exc), "code": exc.code}, ensure_ascii=False),
            file=sys.stderr,
        )
        return 2

    signature_verified, cosign_detail = verify_cosign_signature(
        cosign_bin=args.cosign,
        public_key=args.public_key,
        signed_file=signed_file,
        bundle=bundle_path,
        mode=args.mode,
        trusted_root=args.trusted_root,
    )
    issues = judge_binding(
        expected_commit=args.commit,
        artifact_digest=artifact_digest,
        sbom_doc=sbom_doc,
        sbom_digest=sbom_digest,
        predicate=predicate,
        predicate_type=predicate_type,
        attested_subject_digest=attested_subject,
        check_subject=args.mode == "in-toto",
        min_components=args.min_components,
        signature_verified=signature_verified,
    )
    components = sbom_doc.get("components")
    result = {
        "schema": EVIDENCE_SCHEMA,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ok": not issues,
        "mode": args.mode,
        "commit_sha": args.commit.strip().lower(),
        "artifact": artifact_path.name,
        "artifact_digest": artifact_digest,
        "sbom": sbom_path.name,
        "sbom_digest": sbom_digest,
        "sbom_component_count": len(components) if isinstance(components, list) else 0,
        "predicate_digest": sha256_file(predicate_path),
        "predicate_type": PREDICATE_TYPE,
        "signature_verified": signature_verified,
        "issues": issues,
        "cosign_detail": cosign_detail if not signature_verified else "",
    }
    if args.evidence_out:
        try:
            evidence_path = Path(args.evidence_out)
            evidence_path.parent.mkdir(parents=True, exist_ok=True)
            evidence_path.write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except OSError as exc:
            print(
                json.dumps({"ok": False, "error": f"证据写出失败: {exc}"}, ensure_ascii=False),
                file=sys.stderr,
            )
            return 2

    print(json.dumps(result, ensure_ascii=False))
    return 0 if not issues else 1


if __name__ == "__main__":
    sys.exit(main())
