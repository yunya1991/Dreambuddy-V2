"""29 域薄 adapter 测试。

全部离线：真实训练由 `runner` 注入替身，重点验证「参数映射正确 + 失败不静默 + 能力缺口显式」。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest


def _samples(tmp_path: Path, rows: int = 3) -> Path:
    path = tmp_path / "event_samples.jsonl"
    lines = [json.dumps({"event_id": f"e{i}", "forward_return_24h": 0.01}) for i in range(rows)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _spec(tmp_path: Path, samples: Path, **overrides):
    spec = {
        "data": {
            "samples_path": str(samples),
            "horizon": "24h",
            "label_mode": "excess",
            "artifact_dir": str(tmp_path / "artifact"),
        },
        "split": {"embargo": 5, "embargo_unit": "days"},
        "calibration": {"method": "platt"},
    }
    spec.update(overrides)
    return spec


class _FakeProc:
    def __init__(self, returncode: int = 0, stderr: str = ""):
        self.returncode = returncode
        self.stderr = stderr
        self.stdout = ""


def _runner_writing(out_dir: Path, trained: bool = True, rc: int = 0, stderr: str = ""):
    calls: list[list[str]] = []

    def run(argv, **kwargs):
        calls.append(list(argv))
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "retrain_report.json").write_text(
            json.dumps({"trained": trained, "reason": None if trained else "no_new_events"}),
            encoding="utf-8",
        )
        if trained:
            (out_dir / "model_manifest.json").write_text(
                json.dumps(
                    {
                        "version": 5,
                        "metrics_valid": {"brier_m1_cal": 0.21},
                        "gate": {"live_allowed": False},
                    }
                ),
                encoding="utf-8",
            )
        return _FakeProc(returncode=rc, stderr=stderr)

    return run, calls


# ---------------------------------------------------------------- 契约合规


def test_adapter_satisfies_contract(adapter_mod, domain29_mod):
    adapter = domain29_mod.Domain29Adapter()
    adapter_mod.validate_adapter(adapter)  # 不合规会直接抛 ValueError


def test_adapter_declares_capability_gap(domain29_mod):
    adapter = domain29_mod.Domain29Adapter()
    assert adapter.requires_context == ()
    assert adapter.capability_gaps
    with pytest.raises(NotImplementedError, match="无独立推理 CLI"):
        adapter.predict({"artifact_uri": "x"}, [])


# ---------------------------------------------------------------- prepare


def test_prepare_missing_file_raises(domain29_mod, tmp_path):
    adapter = domain29_mod.Domain29Adapter(repo_root=tmp_path)
    with pytest.raises(ValueError, match="不存在"):
        adapter.prepare({"data": {"samples_path": str(tmp_path / "nope.jsonl")}})


def test_prepare_empty_file_raises(domain29_mod, tmp_path):
    empty = tmp_path / "empty.jsonl"
    empty.write_text("\n\n", encoding="utf-8")
    adapter = domain29_mod.Domain29Adapter(repo_root=tmp_path)
    with pytest.raises(ValueError, match="样本为空"):
        adapter.prepare({"data": {"samples_path": str(empty)}})


def test_prepare_returns_hash_and_rows(domain29_mod, tmp_path):
    samples = _samples(tmp_path, rows=3)
    adapter = domain29_mod.Domain29Adapter(repo_root=tmp_path)
    dataset = adapter.prepare(_spec(tmp_path, samples))
    assert dataset["n_rows"] == 3
    assert len(dataset["sha256"]) == 64
    # 29 CLI 以域目录为 cwd 运行，必须是绝对路径
    assert Path(dataset["samples_path"]).is_absolute()


# ---------------------------------------------------------------- train


def test_build_argv_maps_spec(domain29_mod, tmp_path):
    samples = _samples(tmp_path)
    adapter = domain29_mod.Domain29Adapter(repo_root=tmp_path)
    argv = adapter.build_argv(_spec(tmp_path, samples), {"samples_path": str(samples)})

    assert "--samples" in argv and str(samples) in argv
    assert argv[argv.index("--horizon") + 1] == "24h"
    assert argv[argv.index("--label-mode") + 1] == "excess"
    assert argv[argv.index("--calibrator") + 1] == "platt"
    assert argv[argv.index("--embargo-days") + 1] == "5"
    assert "--force" in argv  # 编排已决定要跑，跳过域内触发检查


def test_build_argv_rejects_unsupported_calibrator(domain29_mod, tmp_path):
    samples = _samples(tmp_path)
    adapter = domain29_mod.Domain29Adapter(repo_root=tmp_path)
    spec = _spec(tmp_path, samples, calibration={"method": "platt_per_regime"})
    with pytest.raises(ValueError, match="不支持校准器"):
        adapter.build_argv(spec, {"samples_path": str(samples)})


def test_build_argv_rejects_bad_horizon(domain29_mod, tmp_path):
    samples = _samples(tmp_path)
    adapter = domain29_mod.Domain29Adapter(repo_root=tmp_path)
    spec = _spec(tmp_path, samples)
    spec["data"]["horizon"] = "1h"
    with pytest.raises(ValueError, match="horizon"):
        adapter.build_argv(spec, {"samples_path": str(samples)})


def test_train_returns_manifest_metrics(domain29_mod, tmp_path):
    samples = _samples(tmp_path)
    out_dir = tmp_path / "artifact"
    runner, calls = _runner_writing(out_dir)
    adapter = domain29_mod.Domain29Adapter(repo_root=tmp_path, runner=runner)

    result = adapter.train(_spec(tmp_path, samples), {"samples_path": str(samples)})

    assert len(calls) == 1
    assert result["trained"] is True
    assert result["metrics"]["brier_m1_cal"] == 0.21
    assert result["gate"]["live_allowed"] is False
    assert Path(result["manifest_path"]).is_file()


def test_train_propagates_failure(domain29_mod, tmp_path):
    samples = _samples(tmp_path)
    runner, _ = _runner_writing(tmp_path / "artifact", rc=2, stderr="lightgbm missing")
    adapter = domain29_mod.Domain29Adapter(repo_root=tmp_path, runner=runner)
    with pytest.raises(RuntimeError, match="29 训练失败"):
        adapter.train(_spec(tmp_path, samples), {"samples_path": str(samples)})


def test_train_reports_skip_without_artifacts(domain29_mod, tmp_path):
    samples = _samples(tmp_path)
    runner, _ = _runner_writing(tmp_path / "artifact", trained=False)
    adapter = domain29_mod.Domain29Adapter(repo_root=tmp_path, runner=runner)

    result = adapter.train(_spec(tmp_path, samples), {"samples_path": str(samples)})

    assert result["trained"] is False
    assert result["skip_reason"] == "no_new_events"
    assert result["metrics"] == {}


# ---------------------------------------------------------------- evaluate


def test_evaluate_uses_shared_metrics(metrics_mod, domain29_mod):
    adapter = domain29_mod.Domain29Adapter()
    predictions = [0.9, 0.8, 0.2, 0.1]
    labels = [1, 1, 0, 0]

    result = adapter.evaluate(predictions, labels)

    assert result["primary"] == "brier"
    assert result["primary_value"] == pytest.approx(metrics_mod.brier(predictions, labels))
    assert result["direction_hit"] == 1.0
