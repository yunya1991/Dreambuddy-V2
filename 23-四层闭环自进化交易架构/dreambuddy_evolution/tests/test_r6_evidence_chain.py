"""R6 生产证据链路回归测试.

R6a: Q1 报告生产调度（systemd timer 接通 cv_q1_readiness），报告缺失不再是"根本没调度"。
R6b: quality_change_log 写入健壮性（自动建父目录 + 写失败不静默吞错，必须 WARNING 可见）。
R6c: SPRT 真实降级一致率样本采集（degraded 模式下每次 SPRT 更新落盘，persist=False 不写）。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEPLOY_DIR = ROOT / "deploy"
SCRIPTS_DIR = ROOT / "scripts"


def _make_contradictions(dim: str, strength: float, direction: str = "bull"):
    return [
        {
            "dimension": dim,
            "timeframe": "short",
            "direction": direction,
            "normalized_strength": strength,
        },
        {
            "dimension": "technical",
            "timeframe": "short",
            "direction": "bull",
            "normalized_strength": 0.2,
        },
    ]


# ── R6a: Q1 报告生产调度 ────────────────────────────────────────


class TestQ1ReportProductionScheduling:
    def test_timer_and_service_units_exist_and_reference_script(self):
        service = DEPLOY_DIR / "dreambuddy-cv-q1.service"
        timer = DEPLOY_DIR / "dreambuddy-cv-q1.timer"
        assert service.exists(), "缺少 dreambuddy-cv-q1.service"
        assert timer.exists(), "缺少 dreambuddy-cv-q1.timer"

        svc_text = service.read_text(encoding="utf-8")
        assert "cv_q1_readiness.py" in svc_text, "service ExecStart 必须调用 cv_q1_readiness.py"
        assert "WorkingDirectory" in svc_text, "service 必须设置 WorkingDirectory"

        timer_text = timer.read_text(encoding="utf-8")
        assert "OnCalendar" in timer_text, "timer 必须有 OnCalendar 调度"
        assert "dreambuddy-cv-q1.service" in timer_text

    def test_q1_report_written_even_with_empty_log(self, tmp_path):
        """调度跑起来后，即使还没有质变事件，也应产出报告文件（证明链路接通）."""
        from runpy import run_path

        script = SCRIPTS_DIR / "cv_q1_readiness.py"
        main = run_path(str(script))["main"]
        import sys

        log = tmp_path / "no_such_log.jsonl"
        out = tmp_path / "data" / "cv_q1_readiness.json"
        argv = sys.argv
        sys.argv = ["cv_q1_readiness.py", "--log", str(log), "--out", str(out)]
        try:
            main()
        finally:
            sys.argv = argv

        assert out.exists(), "空日志下也必须生成 cv_q1_readiness.json"
        report = json.loads(out.read_text(encoding="utf-8"))
        assert report["n_events"] == 0
        assert report["ready"] is False
        assert report["recommended_threshold"] is None


# ── R6b: quality_change_log 写入健壮性 ──────────────────────────


class TestQualityChangeLogRobustness:
    def test_log_creates_missing_parent_directory(self, tmp_path):
        from dreambuddy_evolution.core.contradiction_shift_accumulator import (
            ContradictionShiftAccumulator,
        )

        log = tmp_path / "nested" / "deep" / "quality_change_log.jsonl"
        acc = ContradictionShiftAccumulator(persistence=5, quality_change_log_path=str(log))
        acc.record(_make_contradictions("technical", 0.8))
        for _ in range(4):
            acc.record(_make_contradictions("fundamental", 0.9, "bear"))

        result = acc.detect_shift({"volatility_regime_shift": {"detected": True}})
        assert result is not None
        assert log.exists(), "父目录不存在时必须自动创建并写入"
        record = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
        assert record["primary_dim_confirmed"] == "fundamental"

    def test_log_write_failure_is_non_fatal_and_visible(self, tmp_path, caplog):
        """写失败不得抛错（FAIL-OPEN），且必须以 WARNING 可见，不能静默吞掉."""
        from dreambuddy_evolution.core.contradiction_shift_accumulator import (
            ContradictionShiftAccumulator,
        )

        # 用一个普通文件充当父目录 → mkdir 必然失败 → 写失败
        blocker = tmp_path / "blocker"
        blocker.write_text("x", encoding="utf-8")
        log = blocker / "sub" / "quality_change_log.jsonl"
        acc = ContradictionShiftAccumulator(persistence=5, quality_change_log_path=str(log))
        acc.record(_make_contradictions("technical", 0.8))
        for _ in range(4):
            acc.record(_make_contradictions("fundamental", 0.9, "bear"))

        with caplog.at_level(
            logging.WARNING, logger="dreambuddy_evolution.core.contradiction_shift_accumulator"
        ):
            result = acc.detect_shift({"volatility_regime_shift": {"detected": True}})

        assert result is not None, "写失败不得影响检测结果返回（FAIL-OPEN）"
        warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
        assert any(
            "quality_change_log" in r.getMessage() for r in warnings
        ), "写失败必须以 WARNING 可见，不得静默吞错"


# ── R6c: SPRT 真实降级一致率样本采集 ─────────────────────────────


class TestSprtDegradedSampleCollection:
    def _gate(self, state_root: Path):
        from dreambuddy_evolution.core.cross_validation_gate import CrossValidationGate

        return CrossValidationGate(
            persistence_threshold=5,
            state_path=str(state_root / "cv_gate_state.json"),
            enable_degraded_mode=True,
        )

    def test_degraded_sample_written_under_state_root(self, tmp_path):
        state_root = tmp_path / "state"
        state_root.mkdir()
        gate = self._gate(state_root)
        # 先建立 baseline = technical
        gate.compare(
            G_dim="technical",
            G_conf=0.9,
            A_dim="technical",
            A_strength=0.9,
            symbol="BTC",
            persist=True,
        )
        # 单链路降级：A 维度 != baseline → SPRT 更新一次 → 落样本
        gate.compare(
            G_dim=None, G_conf=None, A_dim="fundamental", A_strength=0.9, symbol="BTC", persist=True
        )

        sample_path = state_root / "sprt_agreement_samples.jsonl"
        assert sample_path.exists(), "degraded 模式下必须落 SPRT 一致率样本"
        lines = sample_path.read_text(encoding="utf-8").splitlines()
        assert lines
        rec = json.loads(lines[-1])
        assert rec["symbol"] == "BTC"
        assert rec["baseline_dim"] == "technical"
        assert rec["primary_dim"] == "fundamental"
        assert rec["is_consistent"] is False
        assert rec["degraded_mode"] in {"attention_only", "granger_only", "no_reliable_link"}
        assert "timestamp" in rec
        assert "sprt_n" in rec and "sprt_k" in rec

    def test_degraded_sample_not_written_when_persist_false(self, tmp_path):
        state_root = tmp_path / "state"
        state_root.mkdir()
        gate = self._gate(state_root)
        gate.compare(
            G_dim="technical",
            G_conf=0.9,
            A_dim="technical",
            A_strength=0.9,
            symbol="BTC",
            persist=True,
        )
        gate.compare(
            G_dim=None,
            G_conf=None,
            A_dim="fundamental",
            A_strength=0.9,
            symbol="BTC",
            persist=False,
        )

        sample_path = state_root / "sprt_agreement_samples.jsonl"
        assert not sample_path.exists(), "persist=False 回放不得写 SPRT 样本（R2 隔离）"

    def test_sample_goes_to_state_root_not_gene_root(self, tmp_path):
        gene_root = tmp_path / "gene"
        gene_root.mkdir()
        state_root = tmp_path / "state"
        state_root.mkdir()
        gate = self._gate(state_root)
        gate.compare(
            G_dim="technical",
            G_conf=0.9,
            A_dim="technical",
            A_strength=0.9,
            symbol="ETH",
            persist=True,
        )
        gate.compare(
            G_dim=None, G_conf=None, A_dim="fundamental", A_strength=0.9, symbol="ETH", persist=True
        )

        assert (state_root / "sprt_agreement_samples.jsonl").exists()
        assert not (gene_root / "sprt_agreement_samples.jsonl").exists()
