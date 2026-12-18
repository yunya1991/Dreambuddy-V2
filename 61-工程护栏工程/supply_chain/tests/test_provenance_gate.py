"""GR-L2-005 / E-H3 证据绑定校验器单测。

用 importlib 按文件路径加载被测模块（61 域测试统一约定，避免 sys.path.insert）。
测试不依赖真实 cosign：签名进程边界用临时可执行脚本替代；真实 cosign 离线
签名/验证的实测证据见 acceptance/20261214_gr_l2_005_sbom_toolchain/。
"""

from __future__ import annotations

import base64
import importlib.util
import json
from pathlib import Path

import pytest

SUPPLY_CHAIN_DIR = Path(__file__).resolve().parents[1]
MODULE_PATH = SUPPLY_CHAIN_DIR / "provenance_gate.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("provenance_gate", MODULE_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gate = _load_module()

COMMIT = "7ae08d411d38159522619345c81237cafe8b99c2"
OTHER_COMMIT = "0" * 40
ARTIFACT_DIGEST = "sha256:" + "a" * 64
OTHER_DIGEST = "sha256:" + "b" * 64
SBOM_DIGEST = "sha256:" + "c" * 64
OTHER_SBOM_DIGEST = "sha256:" + "d" * 64


def _sbom(subject: str | None = ARTIFACT_DIGEST, *, with_subject: bool = True) -> dict:
    component = {"type": "file", "name": "source.tar"}
    if with_subject:
        component["version"] = subject
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.7",
        "metadata": {"component": component},
        "components": [{"type": "library", "name": "fixture-dep", "version": "1.0.0"}],
    }


def _statement(
    *,
    commit: str = COMMIT,
    artifact_digest: str = ARTIFACT_DIGEST,
    sbom_digest: str = SBOM_DIGEST,
    predicate_type: str = gate.PREDICATE_TYPE,
    subject_digest: str = ARTIFACT_DIGEST,
) -> dict:
    return {
        "_type": "https://in-toto.io/Statement/v0.1",
        "subject": [
            {"name": "source.tar", "digest": {"sha256": subject_digest.removeprefix("sha256:")}}
        ],
        "predicateType": predicate_type,
        "predicate": {
            "commit_sha": commit,
            "artifact_digest": artifact_digest,
            "sbom_digest": sbom_digest,
            "builder": "dreambuddy-61-provenance-gate",
        },
    }


def _judge(**overrides):
    statement = overrides.pop("statement", _statement())
    params = {
        "expected_commit": COMMIT,
        "artifact_digest": ARTIFACT_DIGEST,
        "sbom_doc": _sbom(),
        "sbom_digest": SBOM_DIGEST,
        "predicate": statement["predicate"],
        "predicate_type": gate.PREDICATE_TYPE,
        "attested_subject_digest": gate.statement_subject_digest(statement),
        "check_subject": False,
        "signature_verified": True,
    }
    params.update(overrides)
    return gate.judge_binding(**params)


def _codes(issues: list[dict]) -> set[str]:
    return {issue["code"] for issue in issues}


# ── 摘要与 predicate 生成 ─────────────────────────────────────────
def test_sha256_file_known_vector(tmp_path):
    path = tmp_path / "artifact.tar"
    path.write_bytes(b"abc")
    assert (
        gate.sha256_file(path)
        == "sha256:ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )


def test_build_predicate_binds_commit_artifact_and_sbom():
    predicate = gate.build_predicate(COMMIT, ARTIFACT_DIGEST, SBOM_DIGEST)
    assert predicate["commit_sha"] == COMMIT
    assert predicate["artifact_digest"] == ARTIFACT_DIGEST
    assert predicate["sbom_digest"] == SBOM_DIGEST
    assert predicate["predicate_version"] == 1
    # 可复现：不含时间戳等易变字段
    assert predicate == gate.build_predicate(COMMIT, ARTIFACT_DIGEST, SBOM_DIGEST)


@pytest.mark.parametrize("commit", ["", "abc123", "g" * 40, "a" * 39])
def test_build_predicate_rejects_invalid_commit(commit):
    with pytest.raises(gate.EvidenceError):
        gate.build_predicate(commit, ARTIFACT_DIGEST, SBOM_DIGEST)


@pytest.mark.parametrize("digest", ["", "aaa", "sha256:abc", "sha512:" + "a" * 128])
def test_build_predicate_rejects_non_sha256_digest(digest):
    with pytest.raises(gate.EvidenceError):
        gate.build_predicate(COMMIT, digest, SBOM_DIGEST)


# ── SBOM subject 解析 ─────────────────────────────────────────────
def test_sbom_subject_reads_syft_metadata_version():
    assert gate.sbom_subject_digest(_sbom()) == ARTIFACT_DIGEST


def test_sbom_subject_reads_hashes_fallback():
    doc = {
        "metadata": {
            "component": {
                "type": "file",
                "hashes": [{"alg": "SHA-256", "content": "a" * 64}],
            }
        }
    }
    assert gate.sbom_subject_digest(doc) == ARTIFACT_DIGEST


def test_sbom_subject_missing_raises():
    with pytest.raises(gate.EvidenceError, match="subject"):
        gate.sbom_subject_digest(_sbom(with_subject=False))


# ── 三方绑定判定（负向全覆盖） ─────────────────────────────────────
def test_valid_chain_passes():
    assert _judge() == []


def test_sbom_subject_mismatch_blocks():
    issues = _judge(sbom_doc=_sbom(OTHER_DIGEST))
    assert "PROV_SBOM_SUBJECT_MISMATCH" in _codes(issues)


def test_missing_sbom_subject_blocks():
    issues = _judge(sbom_doc=_sbom(with_subject=False))
    assert "PROV_SBOM_SUBJECT_MISSING" in _codes(issues)


def test_attestation_subject_mismatch_blocks():
    issues = _judge(statement=_statement(subject_digest=OTHER_DIGEST), check_subject=True)
    assert "PROV_ATTESTATION_SUBJECT_MISMATCH" in _codes(issues)


def test_commit_mismatch_blocks():
    issues = _judge(statement=_statement(commit=OTHER_COMMIT))
    assert "PROV_COMMIT_MISMATCH" in _codes(issues)


def test_invalid_expected_commit_blocks():
    issues = _judge(expected_commit="abc123")
    assert "PROV_COMMIT_INVALID" in _codes(issues)


def test_sbom_digest_mismatch_blocks_tampered_sbom():
    issues = _judge(sbom_digest=OTHER_SBOM_DIGEST)
    assert "PROV_SBOM_DIGEST_MISMATCH" in _codes(issues)


def test_predicate_artifact_mismatch_blocks():
    issues = _judge(statement=_statement(artifact_digest=OTHER_DIGEST))
    assert "PROV_PREDICATE_ARTIFACT_MISMATCH" in _codes(issues)


def test_predicate_type_mismatch_blocks():
    issues = _judge(
        statement=_statement(predicate_type="https://example.com/wrong/v1"),
        predicate_type="https://example.com/wrong/v1",
    )
    assert "PROV_PREDICATE_TYPE_MISMATCH" in _codes(issues)


def test_signature_not_verified_blocks():
    issues = _judge(signature_verified=False)
    assert "PROV_ATTESTATION_INVALID" in _codes(issues)


def test_empty_sbom_blocks_even_if_subject_binding_valid():
    issues = _judge(sbom_doc={**_sbom(), "components": []})
    assert "PROV_SBOM_EMPTY" in _codes(issues)


def test_sbom_min_component_threshold_blocks():
    doc = {**_sbom(), "components": [{"type": "library", "name": "only-one", "version": "1.0"}]}
    issues = _judge(sbom_doc=doc, min_components=2)
    assert "PROV_SBOM_TOO_FEW_COMPONENTS" in _codes(issues)


def test_sbom_min_component_threshold_not_met_by_default_for_real_sbom():
    # 默认阈值 1：至少 1 个组件，防止“扫描器零发现”被当成完整 SBOM
    issues = _judge(sbom_doc={**_sbom(), "components": [{"type": "library", "name": "x"}]})
    assert "PROV_SBOM_EMPTY" not in _codes(issues)


# ── DSSE bundle 解析 ──────────────────────────────────────────────
def _bundle(statement: dict) -> dict:
    payload = base64.b64encode(json.dumps(statement).encode("utf-8")).decode("ascii")
    return {
        "mediaType": "application/vnd.dev.sigstore.bundle.v0.3+json",
        "dsseEnvelope": {"payloadType": "application/vnd.in-toto+json", "payload": payload},
        "verificationMaterial": {},
    }


def test_decode_statement_from_sigstore_bundle():
    statement = gate.decode_attestation_statement(_bundle(_statement()))
    assert statement["predicate"]["commit_sha"] == COMMIT


def test_decode_rejects_malformed_payload():
    bundle = _bundle(_statement())
    bundle["dsseEnvelope"]["payload"] = "not-base64!!"
    with pytest.raises(gate.EvidenceError):
        gate.decode_attestation_statement(bundle)


# ── cosign 进程边界 ───────────────────────────────────────────────
def _fake_cosign(tmp_path: Path, exit_code: int) -> Path:
    executable = tmp_path / f"fake-cosign-{exit_code}"
    executable.write_text(f"#!/bin/sh\necho fake-cosign\n exit {exit_code}\n", encoding="utf-8")
    executable.chmod(0o755)
    return executable


def test_verify_signature_adapter_returns_true_on_zero_exit(tmp_path):
    artifact = tmp_path / "predicate.json"
    artifact.write_bytes(b"{}")
    ok, detail = gate.verify_cosign_signature(
        cosign_bin=_fake_cosign(tmp_path, 0),
        public_key=tmp_path / "cosign.pub",
        signed_file=artifact,
        bundle=tmp_path / "predicate.sigstore.json",
    )
    assert ok is True
    assert "fake-cosign" in detail


def test_verify_signature_adapter_returns_false_on_nonzero_exit(tmp_path):
    artifact = tmp_path / "predicate.json"
    artifact.write_bytes(b"{}")
    ok, _ = gate.verify_cosign_signature(
        cosign_bin=_fake_cosign(tmp_path, 1),
        public_key=tmp_path / "cosign.pub",
        signed_file=artifact,
        bundle=tmp_path / "predicate.sigstore.json",
    )
    assert ok is False


def test_verify_signature_adapter_in_toto_mode_uses_attestation_command(tmp_path):
    artifact = tmp_path / "source.tar"
    artifact.write_bytes(b"x")
    fake = tmp_path / "capture-cosign"
    capture = tmp_path / "args.txt"
    fake.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > {capture}\nexit 0\n", encoding="utf-8")
    fake.chmod(0o755)
    ok, _ = gate.verify_cosign_signature(
        cosign_bin=fake,
        public_key=tmp_path / "cosign.pub",
        signed_file=artifact,
        bundle=tmp_path / "a.bundle.json",
        mode="in-toto",
    )
    assert ok is True
    args = capture.read_text(encoding="utf-8")
    assert "verify-blob-attestation" in args


# ── CLI 端到端（真实文件 + DSSE bundle + 假 cosign 进程） ──────────
def _write_evidence_files(tmp_path: Path):
    artifact = tmp_path / "source.tar"
    artifact.write_bytes(b"source archive")
    artifact_digest = gate.sha256_file(artifact)

    sbom = tmp_path / "sbom.cdx.json"
    sbom.write_text(json.dumps(_sbom(artifact_digest)), encoding="utf-8")
    sbom_digest = gate.sha256_file(sbom)

    predicate = gate.build_predicate(COMMIT, artifact_digest, sbom_digest)
    predicate_path = tmp_path / "predicate.json"
    predicate_path.write_text(json.dumps(predicate, indent=2, sort_keys=True), encoding="utf-8")

    statement = _statement(
        artifact_digest=artifact_digest,
        subject_digest=artifact_digest,
        sbom_digest=sbom_digest,
        commit=COMMIT,
    )
    statement["predicate"] = predicate
    bundle = tmp_path / "attestation.bundle.json"
    bundle.write_text(json.dumps(_bundle(statement)), encoding="utf-8")

    pub = tmp_path / "cosign.pub"
    pub.write_text("fake-public-key", encoding="utf-8")
    return artifact, sbom, bundle, pub, predicate_path, artifact_digest, sbom_digest


def test_cli_verify_valid_chain_writes_evidence(tmp_path, capsys):
    artifact, sbom, bundle, pub, predicate, _, _ = _write_evidence_files(tmp_path)
    evidence_out = tmp_path / "evidence.json"
    rc = gate.main(
        [
            "verify",
            "--commit",
            COMMIT,
            "--artifact",
            str(artifact),
            "--sbom",
            str(sbom),
            "--predicate",
            str(predicate),
            "--attestation",
            str(bundle),
            "--public-key",
            str(pub),
            "--cosign",
            str(_fake_cosign(tmp_path, 0)),
            "--evidence-out",
            str(evidence_out),
        ]
    )
    assert rc == 0
    output = json.loads(capsys.readouterr().out)
    assert output["ok"] is True
    assert output["signature_verified"] is True
    evidence = json.loads(evidence_out.read_text(encoding="utf-8"))
    assert evidence["schema"] == gate.EVIDENCE_SCHEMA
    assert evidence["commit_sha"] == COMMIT


def test_cli_verify_tampered_sbom_returns_1(tmp_path, capsys):
    artifact, sbom, bundle, pub, predicate, _, _ = _write_evidence_files(tmp_path)
    # 保持 JSON 合法但改动内容：文件 sha256 变化 → 与签名 predicate 中的 sbom_digest 不符
    doc = json.loads(sbom.read_text(encoding="utf-8"))
    doc["specVersion"] = "1.6"
    sbom.write_text(json.dumps(doc), encoding="utf-8")
    rc = gate.main(
        [
            "verify",
            "--commit",
            COMMIT,
            "--artifact",
            str(artifact),
            "--sbom",
            str(sbom),
            "--predicate",
            str(predicate),
            "--attestation",
            str(bundle),
            "--public-key",
            str(pub),
            "--cosign",
            str(_fake_cosign(tmp_path, 0)),
        ]
    )
    assert rc == 1
    output = json.loads(capsys.readouterr().out)
    assert output["ok"] is False
    assert "PROV_SBOM_DIGEST_MISMATCH" in _codes(output["issues"])


def test_cli_invalid_json_returns_2(tmp_path, capsys):
    artifact, sbom, bundle, pub, predicate, _, _ = _write_evidence_files(tmp_path)
    sbom.write_text("{not json", encoding="utf-8")
    rc = gate.main(
        [
            "verify",
            "--commit",
            COMMIT,
            "--artifact",
            str(artifact),
            "--sbom",
            str(sbom),
            "--predicate",
            str(predicate),
            "--attestation",
            str(bundle),
            "--public-key",
            str(pub),
            "--cosign",
            str(_fake_cosign(tmp_path, 0)),
        ]
    )
    assert rc == 2
    assert json.loads(capsys.readouterr().err)["ok"] is False


def test_cli_build_predicate_writes_bindings(tmp_path, capsys):
    artifact = tmp_path / "a.tar"
    artifact.write_bytes(b"abc")
    sbom = tmp_path / "a.cdx.json"
    sbom.write_text(json.dumps(_sbom(gate.sha256_file(artifact))), encoding="utf-8")
    out = tmp_path / "predicate.json"
    rc = gate.main(
        [
            "build-predicate",
            "--commit",
            COMMIT,
            "--artifact",
            str(artifact),
            "--sbom",
            str(sbom),
            "--out",
            str(out),
        ]
    )
    assert rc == 0
    predicate = json.loads(out.read_text(encoding="utf-8"))
    assert predicate["commit_sha"] == COMMIT
    assert predicate["artifact_digest"] == gate.sha256_file(artifact)
    assert predicate["sbom_digest"] == gate.sha256_file(sbom)
    stdout = json.loads(capsys.readouterr().out)
    assert stdout["ok"] is True and stdout["out"] == str(out)


def test_cli_missing_file_returns_2(tmp_path, capsys):
    rc = gate.main(
        [
            "verify",
            "--commit",
            COMMIT,
            "--artifact",
            str(tmp_path / "missing.tar"),
            "--sbom",
            str(tmp_path / "missing.json"),
            "--predicate",
            str(tmp_path / "missing-predicate.json"),
            "--attestation",
            str(tmp_path / "missing.bundle.json"),
            "--public-key",
            str(tmp_path / "missing.pub"),
            "--cosign",
            str(_fake_cosign(tmp_path, 0)),
        ]
    )
    assert rc == 2
    assert json.loads(capsys.readouterr().err)["ok"] is False
