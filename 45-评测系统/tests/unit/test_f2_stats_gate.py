# -*- coding: utf-8 -*-
"""GR-F2 统计门禁强制（TDD）。

缺口（修复前）：金融评测缺 `backtest` 输入时，executor 把 F-H6 标为 SKIPPED，
不阻断裁决；于是策略可以零回测证据拿到 PASS 凭证并部署。F2 要求回测真实性
检验（F-H6 过拟合 / F-H7 显著性）对金融类别为强制：缺输入按 SPEC §8 风险口径
判 insufficient-evidence（INCONCLUSIVE，要求补数据），不得放行。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

# 45-评测系统/conftest.py 已把模块根插入 sys.path[0]，此处不再重复 insert（B-003）
from core.gate import CredentialNotIssuableError, Gate  # noqa: E402
from core.registry import ThresholdRegistry  # noqa: E402
from core.reporter import Reporter  # noqa: E402
from evaluators.executor import E3Executor  # noqa: E402
from storage.repo import (  # noqa: E402
    EvalItemRecord,
    EvalRequestRecord,
    InMemoryRepo,
    sha256_hex,
)

NOW = datetime(2026, 11, 1, 0, 0, 0, tzinfo=timezone.utc)
EVAL_ID = "EV-F2-20261101-0001"
SPEC_HASH = sha256_hex("spec-f2")


class _PassE3Validator:
    """隔离 E3：三层全 PASS，使裁决只由金融专项项决定。"""

    def validate(self, request, context=None):  # noqa: ANN001
        return []

    def build_items(self, run_id: str, issues) -> list[EvalItemRecord]:  # noqa: ANN001
        return [
            EvalItemRecord(
                item_id=f"{run_id}-{layer}",
                run_id=run_id,
                name=f"E3-{layer}",
                kind="hard",
                score=None,
                n=None,
                ci_lower=None,
                ci_upper=None,
                weight=None,
                status="PASS",
                evidence_id=None,
                detail=None,
            )
            for layer in ("network", "content", "cross")
        ]


def _seed(tmp_path: Path) -> tuple[InMemoryRepo, Reporter, Path]:
    repo = InMemoryRepo()
    repo.insert_request(
        EvalRequestRecord(
            eval_id=EVAL_ID,
            idempotency_key="idem-f2",
            object_ref="git://repo/strategy@abc123",
            category="finance",
            object_type="strategy",
            submitter="alice",
            purpose="deploy",
            priority="normal",
            spec_id="EVS-F2-0001",
            env_manifest={"endpoints": [], "resources": []},
            spec_hash=SPEC_HASH,
            status="queued",
            created_at=NOW,
        )
    )
    reporter = Reporter(repo=repo, thresholds=ThresholdRegistry.load(), clock=lambda: NOW)
    inputs_dir = tmp_path / "inputs"
    inputs_dir.mkdir()
    return repo, reporter, inputs_dir


def _run(
    tmp_path: Path, backtest: dict | None = None, chain: str | None = None
) -> tuple[dict, InMemoryRepo]:
    repo, reporter, inputs_dir = _seed(tmp_path)
    payload: dict = {}
    if backtest is not None:
        payload["backtest"] = backtest
    if chain is not None:
        payload["chain"] = chain
    if payload:
        (inputs_dir / f"{EVAL_ID}.json").write_text(json.dumps(payload), encoding="utf-8")
    executor = E3Executor(
        repo=repo,
        reporter=reporter,
        validator=_PassE3Validator(),
        clock=lambda: NOW,
        inputs_dir=inputs_dir,
    )
    return executor(EVAL_ID), repo


def test_finance_without_backtest_stats_is_inconclusive(tmp_path):
    """缺回测统计 → insufficient-evidence，不得 PASS。"""
    report, _ = _run(tmp_path, backtest=None)
    assert report["verdict"] == "INCONCLUSIVE"
    f_h6 = next(i for i in report["items"] if i["name"].startswith("F-H6"))
    assert f_h6["status"] == "INCONCLUSIVE"
    assert "input_missing" in (f_h6["detail"] or "")


def test_finance_without_backtest_stats_cannot_issue_credential(tmp_path):
    """缺回测统计的金融评测不得签发部署凭证（F2 核心：关闭零证据部署）。"""
    repo, reporter, inputs_dir = _seed(tmp_path)
    executor = E3Executor(
        repo=repo,
        reporter=reporter,
        validator=_PassE3Validator(),
        clock=lambda: NOW,
        inputs_dir=inputs_dir,
    )
    executor(EVAL_ID)
    gate = Gate(repo=repo, clock=lambda: NOW)
    with pytest.raises(CredentialNotIssuableError, match="verdict_not_pass"):
        gate.issue(EVAL_ID, purpose="deploy")


def test_finance_with_passing_backtest_stats_issues_credential(tmp_path):
    """正向控制：回测统计达标（DSR 高、PBO 低、样本外充足）→ PASS → 可签发。"""
    backtest = {
        "sharpe": 2.0,
        "n_observations": 500,
        "n_trials": 1,
        "oos_trades": 200,
        "walk_forward_folds": 5,
        "pbo": 0.10,
    }
    report, repo = _run(tmp_path, backtest=backtest)
    assert report["verdict"] == "PASS"
    credential = Gate(repo=repo, clock=lambda: NOW).issue(EVAL_ID, purpose="deploy")
    assert credential.eval_id == EVAL_ID


def test_finance_with_overfit_backtest_is_blocked(tmp_path):
    """过拟合红线：PBO>0.50 → F-H6 BLOCK → 不得签发凭证。"""
    backtest = {
        "sharpe": 2.0,
        "n_observations": 500,
        "n_trials": 10,
        "oos_trades": 200,
        "walk_forward_folds": 5,
        "pbo": 0.60,
    }
    report, _ = _run(tmp_path, backtest=backtest)
    assert report["verdict"] == "BLOCK"
    f_h6 = next(i for i in report["items"] if i["name"] == "F-H6-overfit")
    assert f_h6["status"] == "BLOCK"


# ---------- GR-F2 遗留：NN 链路 purged CV / 成本假设强制 ----------

_PASSING_BACKTEST = {
    "sharpe": 2.0,
    "n_observations": 500,
    "n_trials": 1,
    "oos_trades": 200,
    "walk_forward_folds": 5,
    "pbo": 0.10,
}


def test_nn_chain_without_purged_cv_is_inconclusive(tmp_path):
    """NN 链路缺 purged CV/embargo 声明 → INCONCLUSIVE（GR-F2 加严）。"""
    report, _ = _run(tmp_path, backtest=_PASSING_BACKTEST, chain="nn")
    assert report["verdict"] == "INCONCLUSIVE"
    item = next(i for i in report["items"] if i["name"] == "F-H8-purged-cv")
    assert item["status"] == "INCONCLUSIVE"
    assert "purged_cv" in (item["detail"] or "")


def test_nn_chain_with_weak_embargo_is_inconclusive(tmp_path):
    """embargo < label horizon 视同泄漏风险未消除 → INCONCLUSIVE。"""
    backtest = dict(
        _PASSING_BACKTEST,
        purged_cv={"purged": True, "embargo_bars": 3, "label_horizon_bars": 12},
        cost_model={"fee_bps": 5, "slippage_bps": 2},
    )
    report, _ = _run(tmp_path, backtest=backtest, chain="nn")
    item = next(i for i in report["items"] if i["name"] == "F-H8-purged-cv")
    assert item["status"] == "INCONCLUSIVE"
    assert report["verdict"] == "INCONCLUSIVE"


def test_nn_chain_without_cost_model_is_inconclusive(tmp_path):
    """NN 链路缺成本假设（手续费/滑点）→ INCONCLUSIVE，不得当零成本回测放行。"""
    backtest = dict(
        _PASSING_BACKTEST,
        purged_cv={"purged": True, "embargo_bars": 24, "label_horizon_bars": 12},
    )
    report, _ = _run(tmp_path, backtest=backtest, chain="nn")
    item = next(i for i in report["items"] if i["name"] == "F-H8-cost-model")
    assert item["status"] == "INCONCLUSIVE"
    assert report["verdict"] == "INCONCLUSIVE"


def test_nn_chain_with_purged_cv_and_cost_model_passes(tmp_path):
    """正向控制：purged CV 合法 + 成本假设齐全 → PASS 且可签发部署凭证。"""
    backtest = dict(
        _PASSING_BACKTEST,
        purged_cv={"purged": True, "embargo_bars": 24, "label_horizon_bars": 12},
        cost_model={"fee_bps": 5, "slippage_bps": 2},
    )
    report, repo = _run(tmp_path, backtest=backtest, chain="nn")
    assert report["verdict"] == "PASS"
    names = {i["name"]: i["status"] for i in report["items"]}
    assert names["F-H8-purged-cv"] == "PASS"
    assert names["F-H8-cost-model"] == "PASS"
    credential = Gate(repo=repo, clock=lambda: NOW).issue(EVAL_ID, purpose="deploy")
    assert credential.eval_id == EVAL_ID


def test_non_nn_chain_does_not_require_purged_cv(tmp_path):
    """回归保护：非 NN 链路保持原口径，不因新增 NN 门禁误杀。"""
    report, _ = _run(tmp_path, backtest=_PASSING_BACKTEST, chain="rule")
    assert report["verdict"] == "PASS"
    assert all(not i["name"].startswith("F-H8") for i in report["items"])
