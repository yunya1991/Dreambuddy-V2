"""29 域薄 adapter：只做「定位域内入口 + 参数映射 + 统一产物」，不写训练算法（C14）。

为什么走子进程而不 import：
- C25/C26 禁止 64 在运行时依赖应用域；29 也不是合法包（中文目录名）；
- 29 已有成熟 CLI `scripts/retrain_m1_monthly.py`（训练→校准→评估→写 manifest，且不自动晋升），
  直接复用它是「不重复造轮子」的正确做法。

能力缺口（显式登记，不臆造实现）：
- ``predict``：29 无独立推理 CLI（推理在域内 run.py 中完成），P1 只支持 train/evaluate；
  成对比较所需的候选分数待 29 暴露推理入口后再接。
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

BASE = Path(__file__).resolve().parents[1]
REPO_ROOT = BASE.parent

DOMAIN_DIR = "29-事件驱动策略系统"
TRAIN_SCRIPT = "scripts/retrain_m1_monthly.py"
DEFAULT_ARTIFACT_DIR = BASE / "runtime" / "artifacts" / "29"

# 29 CLI 支持的校准器（与 64 契约 7 种枚举的交集，不做隐式换算）
CALIBRATORS_29 = ("isotonic", "platt", "shrink", "none")
HORIZONS = ("4h", "24h")
LABEL_MODES = ("raw", "excess")


def _get(spec: Mapping[str, Any], dotted: str, default: Any = None) -> Any:
    node: Any = spec
    for part in dotted.split("."):
        if not isinstance(node, Mapping) or part not in node:
            return default
        node = node[part]
    return node


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


class Domain29Adapter:
    """29 事件驱动 M1 的薄适配器。"""

    domain = "29"
    adapter_id = "29-event-m1"
    requires_context: tuple[str, ...] = ()
    capability_gaps = (
        "predict: 29 无独立推理 CLI，推理在域内 run.py 完成；P1 仅支持 train/evaluate",
    )

    def __init__(
        self,
        repo_root: Path | str = REPO_ROOT,
        python_bin: str | None = None,
        runner=None,
        timeout: int = 1800,
    ) -> None:
        self.repo_root = Path(repo_root)
        self.domain_root = self.repo_root / DOMAIN_DIR
        self.python_bin = python_bin or sys.executable
        self._runner = runner or subprocess.run
        self.timeout = timeout

    # ---------------------------------------------------------------- prepare

    def prepare(self, spec: Mapping[str, Any]) -> dict:
        samples = _get(spec, "data.samples_path")
        if not samples:
            raise ValueError("spec.data.samples_path 缺失")
        path = Path(samples)
        if not path.is_file():
            raise ValueError(f"样本文件不存在: {path}")
        rows = 0
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    rows += 1
        if rows == 0:
            raise ValueError(f"样本为空，拒绝训练（不造数据）: {path}")
        return {
            # 必须绝对路径：29 CLI 以域目录为 cwd 运行，相对路径会解析失败
            "samples_path": str(path.resolve()),
            "n_rows": rows,
            "sha256": _sha256(path),
            "horizon": _get(spec, "data.horizon", "24h"),
        }

    # ---------------------------------------------------------------- train

    def _calibrator(self, spec: Mapping[str, Any]) -> str:
        method = _get(spec, "calibration.method", "platt")
        if method not in CALIBRATORS_29:
            raise ValueError(
                f"29 不支持校准器 {method!r}（支持 {CALIBRATORS_29}）；"
                "契约枚举到域能力的映射缺失，需显式声明而不是隐式降级"
            )
        return method

    def build_argv(self, spec: Mapping[str, Any], dataset: Mapping[str, Any]) -> list[str]:
        horizon = _get(spec, "data.horizon", "24h")
        if horizon not in HORIZONS:
            raise ValueError(f"29 不支持 horizon={horizon!r}（支持 {HORIZONS}）")
        label_mode = _get(spec, "data.label_mode", "excess")
        if label_mode not in LABEL_MODES:
            raise ValueError(f"29 不支持 label_mode={label_mode!r}（支持 {LABEL_MODES}）")

        out_dir = Path(_get(spec, "data.artifact_dir") or DEFAULT_ARTIFACT_DIR)
        report = out_dir / "retrain_report.json"
        embargo = _get(spec, "split.embargo")
        argv = [
            self.python_bin,
            str(self.domain_root / TRAIN_SCRIPT),
            "--samples",
            dataset["samples_path"],
            "--out",
            str(out_dir),
            "--horizon",
            horizon,
            "--label-mode",
            label_mode,
            "--calibrator",
            self._calibrator(spec),
            "--report",
            str(report),
            # 64 已决定本次要跑（编排职责在上层），故跳过域内增量触发检查
            "--force",
        ]
        if embargo:
            argv += ["--embargo-days", str(int(embargo))]
        return argv

    def train(self, spec: Mapping[str, Any], dataset: Mapping[str, Any]) -> dict:
        argv = self.build_argv(spec, dataset)
        out_dir = Path(_get(spec, "data.artifact_dir") or DEFAULT_ARTIFACT_DIR)
        proc = self._runner(argv, cwd=str(self.domain_root), timeout=self.timeout)
        if getattr(proc, "returncode", 1) != 0:
            stderr = (getattr(proc, "stderr", "") or "").strip()[:400]
            raise RuntimeError(f"29 训练失败(rc={proc.returncode}): {stderr}")

        report_path = out_dir / "retrain_report.json"
        report = (
            json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else {}
        )
        manifest_path = out_dir / "model_manifest.json"
        manifest = (
            json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
        )
        return {
            "artifact_uri": str(out_dir),
            "artifact_format": "lgbm_txt+json",
            "manifest_path": str(manifest_path),
            "report_path": str(report_path),
            "trained": bool(report.get("trained")),
            "skip_reason": report.get("reason"),
            "metrics": manifest.get("metrics_valid") or {},
            "gate": manifest.get("gate") or {},
        }

    # ---------------------------------------------------------------- predict

    def predict(self, artifact: Mapping[str, Any], rows: Sequence[Mapping]) -> Sequence[float]:
        raise NotImplementedError("29 adapter 暂不提供 predict：" + self.capability_gaps[0])

    # ---------------------------------------------------------------- evaluate

    def evaluate(self, predictions: Sequence[float], labels: Sequence[int]) -> Mapping[str, Any]:
        from importlib import util as import_util

        spec = import_util.spec_from_file_location(
            "db64_metrics_for_adapter", BASE / "pipeline" / "metrics.py"
        )
        metrics = import_util.module_from_spec(spec)
        spec.loader.exec_module(metrics)
        return {
            "primary": "brier",
            "primary_value": metrics.brier(predictions, labels),
            "direction_hit": metrics.direction_hit(predictions, labels, threshold=0.5),
        }
